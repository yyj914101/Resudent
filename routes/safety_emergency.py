import os
# -*- coding: utf-8 -*-
"""routes/safety_emergency.py — 应急管理 + 综合安全检查结构化闭环（087）

固定蓝图门面扩展：路由挂在与档案共用的 safety_bp 上（「并入 safety」菜单树 v4 口径），
鉴权零新增登记——ADR-016 BLUEPRINT_MODULES['safety']='safety' 已覆盖：
GET→safety.view / POST→safety.edit 自动映射，漏归/无权一律 403（默认拒绝）。

三边界（动态台账设计 §十.6，不混）：
  应急工作方案 → safety 档案树（m028 守卫种子「应急工作方案」根目录，页内直达）；
  工作队伍 / 储备物资 → 软表名册（095 接入：078 dynamic_table 只读查询，
  module_key='safety' + group_name='应急管理'，点入 /dynatable/t/<code>，无表空态不伪造）；
  综合安全检查 → 本模块固定结构化闭环（检查单 1:N 隐患行，B-10）。

整改闭环状态机（唯一真源 models/safety_check.HAZARD_STATUSES）：
  待整改 → 待复核（上报整改情况）→ 已闭环（复核通过）；
  待复核 --驳回--> 待整改（留 review_note）。检查单状态为派生值，不落库。
"""
from datetime import datetime

from flask import render_template, request
from sqlalchemy import case, func, text

from models import db
from models.dynamic_table import DynamicRecord, DynamicTable
from models.safety import SafetyNode
from models.safety_check import SafetyCheck, SafetyCheckHazard
from routes.safety import safety_bp, ROOT_NAME
from utils.decorators import login_required
from utils.helpers import get_dict_items, json_response, log_operation, paginate_query

_M028_PATH_SEGMENT = ('scripts', 'migrations', 'm028_emergency_safety_check.sql')


def _apply_m028():
    """幂等执行 m028（建表 IF NOT EXISTS + 枚举/档案种子守卫，可重跑）。"""
    import os
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        *_M028_PATH_SEGMENT)
    with open(path, encoding='utf-8') as f:
        sql = f.read()
    raw = db.engine.raw_connection()
    try:
        raw.executescript(sql)
        raw.commit()
    finally:
        raw.close()


def _ensure_emergency_seed():
    """应用层幂等种子（087）：枚举分类或档案目录缺失时补跑 m028（幂等可重跑）。

    放在蓝图级：无权限请求被 app 级 enforce_role_permissions 提前拦截，不会触发。
    R-087-08 收口：三条件并成一条标量子查询（原每请求 3 次），全就位零开销跳过。
    """
    row = db.session.execute(text(
        "SELECT (SELECT COUNT(*) FROM dict_categories WHERE name IN "
        "('综合安全检查类型', '安全隐患等级')) AS cats, "
        "(SELECT COUNT(*) FROM safety_nodes WHERE parent_id IS NULL "
        "AND name = '应急工作方案') AS folders"
    )).one()
    if row.cats == 2 and row.folders == 1:
        return
    _apply_m028()


# ── 页面（GET → safety.view） ─────────────────────────────────────────────

# 095 名册归属：078 软表中 module_key='safety' 且 group_name='应急管理' 的台账；
# 两卡按表名关键词分流（含「队伍」→ 工作队伍卡 / 含「物资」→ 储备物资卡），
# 其余组内表仍在 /dynatable/ 总览可见。只读复用 078（不改引擎/端点，零 DDL）。
ROSTER_MODULE_KEY = 'safety'
ROSTER_GROUP_NAME = '应急管理'


def _collect_subtree_table_nodes(root_folder_id):
    """收集应急工作方案目录子树下的全部 table 节点。"""
    if not root_folder_id:
        return []
    found = []
    queue = [root_folder_id]
    seen = set()
    while queue:
        pid = queue.pop(0)
        if pid in seen:
            continue
        seen.add(pid)
        for ch in (SafetyNode.query.filter_by(parent_id=pid)
                   .order_by(SafetyNode.sort_order.asc(), SafetyNode.id.asc()).all()):
            if ch.node_type == 'folder':
                queue.append(ch.id)
            elif ch.node_type == 'table' and ch.table_code:
                found.append(ch)
    return found


def _emergency_roster(folder_id=None):
    """应急名册：优先从「应急工作方案」目录树取挂载的台账（走 /safety/roster/<code>/），
    并向下兼容历史仅按 group_name='应急管理' 建表的遗留软表（按 code 去重）。"""
    tree_nodes = _collect_subtree_table_nodes(folder_id)
    tree_by_code = {n.table_code: n for n in tree_nodes}
    legacy_tables = (DynamicTable.query
                     .filter_by(module_key=ROSTER_MODULE_KEY, group_name=ROSTER_GROUP_NAME)
                     .order_by(DynamicTable.id.asc()).all())
    ordered_tables = []
    seen_codes = set()
    if tree_by_code:
        mounted = {t.code: t for t in DynamicTable.query.filter(
            DynamicTable.code.in_(list(tree_by_code.keys())), DynamicTable.module_key == ROSTER_MODULE_KEY
        ).all()}
        for n in tree_nodes:
            t = mounted.get(n.table_code)
            if t and t.code not in seen_codes:
                seen_codes.add(t.code)
                ordered_tables.append((t, n))
    for t in legacy_tables:
        if t.code not in seen_codes:
            seen_codes.add(t.code)
            ordered_tables.append((t, None))
    counts = {}
    if ordered_tables:
        rows = (db.session.query(DynamicRecord.table_id, func.count(DynamicRecord.id))
                .filter(DynamicRecord.table_id.in_([t.id for t, _ in ordered_tables]))
                .group_by(DynamicRecord.table_id).all())
        counts = dict(rows)
    roster = []
    for t, node in ordered_tables:
        from_tree = node is not None
        url = (f'/safety/roster/{t.code}/?from_node={node.parent_id or folder_id}'
               if from_tree else f'/dynatable/t/{t.code}')
        roster.append({
            'code': t.code,
            'name': node.name if from_tree else t.name,
            'records': counts.get(t.id, 0),
            'updated': t.updated_at.strftime('%Y-%m-%d %H:%M') if t.updated_at else '',
            'from_tree': from_tree,
            'url': url,
        })
    team = [t for t in roster if '队伍' in t['name']]
    supply = [t for t in roster if '物资' in t['name']]
    other = [t for t in roster if t['from_tree'] and '队伍' not in t['name'] and '物资' not in t['name']]
    return {'team': team, 'supply': supply, 'other': other}


@safety_bp.route('/emergency')
@login_required
def emergency():
    """应急管理页（表 10 门面）：方案→档案 / 目录挂载台账+历史名册 + 检查闭环概览。"""
    folder = SafetyNode.query.filter_by(parent_id=None, name='应急工作方案').first()
    folder_id = folder.id if folder else None
    roster = _emergency_roster(folder_id=folder_id)
    return render_template(
        'safety/emergency.html',
        archive_folder_id=folder_id,
        roster_team=roster['team'],
        roster_supply=roster['supply'],
        roster_other=roster['other'],
    )


@safety_bp.route('/checks')
@login_required
def checks_page():
    """综合安全检查列表页（B-10）：列表 + 录入 + 闭环操作台。"""
    return render_template(
        'safety/checks.html',
        check_types=get_dict_items('综合安全检查类型'),
        hazard_levels=get_dict_items('安全隐患等级'),
    )


# ── 检查单 API ────────────────────────────────────────────────────────────

def _check_dto(c, hazard_total=None, hazard_open=None):
    """检查单 DTO。hazard_total/hazard_open 可传预聚合值（R-087-10 列表单查询），
    不传时逐项派生（详情/保存单记录场景）。

    status 为数据口径（087 验收语义：无隐患或全闭环 → 已闭环）；
    status_display 为展示口径（R-087-07：hazard_total==0 单列「无隐患」，不冒充闭环）。
    """
    total = c.hazard_total if hazard_total is None else hazard_total
    open_n = c.hazard_open if hazard_open is None else hazard_open
    status = '已闭环' if open_n == 0 else '整改中'
    return {
        'id': c.id,
        'title': c.title,
        'check_date': c.check_date.strftime('%Y-%m-%d') if c.check_date else '',
        'check_type': c.check_type or '',
        'location': c.location or '',
        'checker': c.checker or '',
        'remark': c.remark or '',
        'hazard_total': total,
        'hazard_open': open_n,
        'status': status,                                          # 派生：已闭环 | 整改中
        'status_display': '无隐患' if total == 0 else status,       # 展示：空隐患单不冒充闭环
    }


def _hazard_counts(check_ids):
    """隐患计数单查询聚合：{check_id: (total, open)}（R-087-10，替代每行 2 次 count）。"""
    if not check_ids:
        return {}
    rows = (db.session.query(
                SafetyCheckHazard.check_id,
                func.count(SafetyCheckHazard.id),
                func.coalesce(func.sum(case(
                    (SafetyCheckHazard.status != '已闭环', 1), else_=0)), 0))
            .filter(SafetyCheckHazard.check_id.in_(check_ids))
            .group_by(SafetyCheckHazard.check_id).all())
    return {cid: (n, int(open_n)) for cid, n, open_n in rows}


def _hazard_dto(h):
    return {
        'id': h.id,
        'description': h.description,
        'level': h.level or '一般',
        'location': h.location or '',
        'rectify_owner': h.rectify_owner or '',
        'rectify_deadline': h.rectify_deadline.strftime('%Y-%m-%d') if h.rectify_deadline else '',
        'status': h.status,
        'rectify_note': h.rectify_note or '',
        'rectified_at': h.rectified_at.strftime('%Y-%m-%d %H:%M') if h.rectified_at else '',
        'review_note': h.review_note or '',
        'reviewed_at': h.reviewed_at.strftime('%Y-%m-%d %H:%M') if h.reviewed_at else '',
    }


@safety_bp.route('/api/checks')
@login_required
def api_checks():
    """检查单分页列表（title 模糊筛 + 派生状态；隐患计数单查询聚合，R-087-10）。"""
    q = SafetyCheck.query
    title = (request.args.get('title') or '').strip()
    if title:
        q = q.filter(SafetyCheck.title.contains(title))
    q = q.order_by(SafetyCheck.check_date.desc(), SafetyCheck.id.desc())
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 15, type=int)
    items, total, _pages = paginate_query(q, page, per_page)
    counts = _hazard_counts([c.id for c in items])
    data = []
    for c in items:
        hazard_total, hazard_open = counts.get(c.id, (0, 0))
        data.append(_check_dto(c, hazard_total=hazard_total, hazard_open=hazard_open))
    return json_response(True, data=data, total=total)


@safety_bp.route('/api/checks', methods=['POST'])
@login_required
def api_check_save():
    """新增/编辑检查单基本信息（隐患行走独立端点，录入后按需追加）。"""
    payload = request.get_json(silent=True) or request.form
    check_id = int(payload.get('id') or 0)
    title = (payload.get('title') or '').strip()
    check_date = (payload.get('check_date') or '').strip()
    if not title:
        return json_response(False, '检查名称不能为空')
    if not check_date:
        return json_response(False, '检查日期不能为空')
    try:
        check_dt = datetime.strptime(check_date, '%Y-%m-%d').date()
    except ValueError:
        return json_response(False, '检查日期格式应为 YYYY-MM-DD')
    check_type = (payload.get('check_type') or '').strip() or ''
    # R-087-06 顺手收口（返工单 §六）：与隐患等级同口径，枚举外取值拒绝
    if check_type and check_type not in {it.value for it in get_dict_items('综合安全检查类型')}:
        return json_response(False, '检查类型不在枚举内')

    check = SafetyCheck.query.get(check_id) if check_id else None
    if check_id and not check:
        return json_response(False, '检查单不存在')
    is_new = check is None
    if is_new:
        check = SafetyCheck()
        check.created_by = session_username()
        db.session.add(check)
    check.title = title
    check.check_date = check_dt
    check.check_type = check_type
    check.location = (payload.get('location') or '').strip() or ''
    check.checker = (payload.get('checker') or '').strip() or ''
    check.remark = (payload.get('remark') or '').strip() or ''
    db.session.commit()
    log_operation(session_username(), '安全工作', 'add' if is_new else 'edit',
                  f'综合安全检查单: {check.title}')
    return json_response(True, '保存成功', data=_check_dto(check))


def session_username():
    from flask import session
    return session.get('username', '')


@safety_bp.route('/api/checks/<int:check_id>', methods=['DELETE'])
@login_required
def api_check_delete(check_id):
    """删除检查单（级联删隐患行；写 OperationLog）。"""
    check = SafetyCheck.query.get(check_id)
    if not check:
        return json_response(False, '检查单不存在')
    title = check.title
    db.session.delete(check)
    db.session.commit()
    log_operation(session_username(), '安全工作', 'delete', f'删除综合安全检查单: {title}')
    return json_response(True, '删除成功')


@safety_bp.route('/api/checks/<int:check_id>')
@login_required
def api_check_detail(check_id):
    """检查单详情：基本信息 + 隐患行（闭环操作台数据源）。"""
    check = SafetyCheck.query.get(check_id)
    if not check:
        return json_response(False, '检查单不存在')
    data = _check_dto(check)
    data['hazards'] = [_hazard_dto(h) for h in check.hazards]
    return json_response(True, data=data)


# ── 隐患行 + 闭环状态机 API ───────────────────────────────────────────────

@safety_bp.route('/api/checks/<int:check_id>/hazards', methods=['POST'])
@login_required
def api_hazard_add(check_id):
    """新增隐患行（初始态 = 待整改）。"""
    check = SafetyCheck.query.get(check_id)
    if not check:
        return json_response(False, '检查单不存在')
    payload = request.get_json(silent=True) or request.form
    description = (payload.get('description') or '').strip()
    if not description:
        return json_response(False, '隐患描述不能为空')
    level = (payload.get('level') or '').strip()
    if level and level not in {it.value for it in get_dict_items('安全隐患等级')}:
        return json_response(False, '隐患等级不在枚举内')
    deadline = (payload.get('rectify_deadline') or '').strip()
    if deadline:
        try:
            deadline = datetime.strptime(deadline, '%Y-%m-%d').date()
        except ValueError:
            return json_response(False, '整改期限格式应为 YYYY-MM-DD')
    else:
        deadline = None
    hazard = SafetyCheckHazard(
        check_id=check.id,
        description=description,
        level=level or '一般',
        location=(payload.get('location') or '').strip() or '',
        rectify_owner=(payload.get('rectify_owner') or '').strip() or '',
        rectify_deadline=deadline,
        status='待整改',
    )
    db.session.add(hazard)
    db.session.commit()
    log_operation(session_username(), '安全工作', 'add',
                  f'隐患登记: {check.title} / {description[:30]}')
    return json_response(True, '隐患已登记', data=_hazard_dto(hazard))


def _get_hazard_or_none(hazard_id):
    return SafetyCheckHazard.query.get(hazard_id)


@safety_bp.route('/api/hazards/<int:hazard_id>/rectify', methods=['POST'])
@login_required
def api_hazard_rectify(hazard_id):
    """上报整改：待整改 → 待复核（整改情况必填）。"""
    hazard = _get_hazard_or_none(hazard_id)
    if not hazard:
        return json_response(False, '隐患记录不存在')
    if hazard.status != '待整改':
        return json_response(False, f'当前状态「{hazard.status}」不可上报整改')
    payload = request.get_json(silent=True) or request.form
    note = (payload.get('rectify_note') or '').strip()
    if not note:
        return json_response(False, '整改情况不能为空')
    hazard.status = '待复核'
    hazard.rectify_note = note
    hazard.rectified_at = datetime.now()
    db.session.commit()
    log_operation(session_username(), '安全工作', 'edit', f'整改上报: 隐患#{hazard.id}')
    return json_response(True, '整改情况已上报，待复核', data=_hazard_dto(hazard))


@safety_bp.route('/api/hazards/<int:hazard_id>/review', methods=['POST'])
@login_required
def api_hazard_review(hazard_id):
    """复核：通过 → 已闭环；驳回 → 回到待整改（复核意见必填）。"""
    hazard = _get_hazard_or_none(hazard_id)
    if not hazard:
        return json_response(False, '隐患记录不存在')
    if hazard.status != '待复核':
        return json_response(False, f'当前状态「{hazard.status}」不可复核')
    payload = request.get_json(silent=True) or request.form
    action = (payload.get('action') or '').strip()
    note = (payload.get('review_note') or '').strip()
    if action not in ('pass', 'reject'):
        return json_response(False, '复核动作应为 pass 或 reject')
    if not note:
        return json_response(False, '复核意见不能为空')
    if action == 'pass':
        hazard.status = '已闭环'
    else:
        hazard.status = '待整改'      # 驳回：整改人重报，闭环被拒记录留痕
    hazard.review_note = note
    hazard.reviewed_at = datetime.now()
    db.session.commit()
    log_operation(session_username(), '安全工作', 'edit',
                  f'隐患复核{"通过" if action == "pass" else "驳回"}: 隐患#{hazard.id}')
    return json_response(True, '复核完成' if action == 'pass' else '已驳回，退回整改',
                         data=_hazard_dto(hazard))


# ══════════════════════════════════════════════════════════════════════════════
# 169：应急管理三张核心物理台账（应急分队 / 物资总账 / 防汛劝导值班表）
# ══════════════════════════════════════════════════════════════════════════════
from models.emergency import EmergencyTeam, EmergencySupply, EmergencyDutySchedule
from utils.crypto import key_holder
from flask import g
from utils.masking import mask_phone, user_can_view_sensitive

def _em_can_plain():
    return user_can_view_sensitive(getattr(g, 'current_user', None))
from utils.sensitive_fields import make_sensitive_helpers
from utils.helpers import export_excel
from utils.spreadsheet_reader import is_allowed_spreadsheet, read_spreadsheet_table, SPREADSHEET_ERR_MSG

_EM_TEAM_SENS = {'phone': ('phone_enc', 'phone_hash', None)}
_em_team_dec, _em_team_set, _em_team_clause = make_sensitive_helpers(EmergencyTeam, _EM_TEAM_SENS, key_holder)

_EM_DUTY_SENS = {'phone': ('phone_enc', 'phone_hash', None)}
_em_duty_dec, _em_duty_set, _em_duty_clause = make_sensitive_helpers(EmergencyDutySchedule, _EM_DUTY_SENS, key_holder)


def _em_text(val):
    if val is None:
        return ''
    return str(val).strip()


def _em_int(val, default=0):
    s = _em_text(val)
    if not s:
        return default
    try:
        return int(float(s))
    except (ValueError, TypeError):
        return default


def _em_norm_date(val):
    if val is None:
        return ''
    if hasattr(val, 'strftime'):
        return val.strftime('%Y-%m-%d')
    s = str(val).strip().replace('/', '-').replace('.', '-')
    return s[:10] if len(s) >= 10 else s


def _team_dto(item, plain=False):
    raw_phone = _em_team_dec(item, 'phone')
    return {
        'id': item.id,
        'seq_no': item.seq_no or '',
        'name': item.name or '',
        'gender': item.gender or '',
        'team_role': item.team_role or '',
        'town': item.town or '',
        'village': item.village or '',
        'phone': raw_phone if plain else mask_phone(raw_phone),
        'unit_role': item.unit_role or '',
        'address': item.address or '',
        'rescue_skill': item.rescue_skill or '',
    }


def _supply_dto(item):
    return {
        'id': item.id,
        'category': item.category or '应急物资',
        'seq_no': item.seq_no or '',
        'name': item.name or '',
        'quantity': int(item.quantity or 0),
        'is_normal': item.is_normal or '是',
        'need_refill': item.need_refill or '否',
        'storage_location': item.storage_location or '',
        'remark': item.remark or '',
    }


def _duty_dto(item, plain=False):
    raw_phone = _em_duty_dec(item, 'phone')
    today_str = datetime.now().strftime('%Y-%m-%d')
    return {
        'id': item.id,
        'duty_type': item.duty_type or '防汛减灾',
        'duty_year': item.duty_year or '',
        'duty_date': item.duty_date or '',
        'week_label': item.week_label or '',
        'staff_name': item.staff_name or '',
        'phone': raw_phone if plain else mask_phone(raw_phone),
        'is_today': (item.duty_date or '') == today_str,
    }


@safety_bp.route('/api/emergency/summary')
@login_required
def api_emergency_summary():
    """应急管理页概览：检查/隐患计数 + 三物理台账 KPI 汇总 + 档案目录节点。"""
    total_checks = SafetyCheck.query.count()
    open_hazards = SafetyCheckHazard.query.filter(SafetyCheckHazard.status != '已闭环').count()
    closed_hazards = SafetyCheckHazard.query.filter_by(status='已闭环').count()
    folder = SafetyNode.query.filter_by(parent_id=None, name='应急工作方案').first()

    team_count = EmergencyTeam.query.count()
    supplies = EmergencySupply.query.all()
    supply_total_qty = sum(int(s.quantity or 0) for s in supplies)
    supply_warn_count = sum(1 for s in supplies if (s.is_normal or '是') != '是' or (s.need_refill or '否') == '是')

    today_str = datetime.now().strftime('%Y-%m-%d')
    today_rec = (EmergencyDutySchedule.query
                 .filter_by(duty_type='防汛减灾', duty_date=today_str).first()
                 or EmergencyDutySchedule.query.filter_by(duty_type='防汛减灾')
                 .order_by(EmergencyDutySchedule.duty_date.desc()).first())
    plain = _em_can_plain()
    today_duty = _duty_dto(today_rec, plain=plain) if today_rec else None

    return json_response(True, data={
        'total_checks': total_checks,
        'open_hazards': open_hazards,
        'closed_hazards': closed_hazards,
        'archive_folder_id': folder.id if folder else None,
        'root_name': ROOT_NAME,
        'team_count': team_count,
        'supply_count': len(supplies),
        'supply_total_qty': supply_total_qty,
        'supply_warn_count': supply_warn_count,
        'today_duty': today_duty,
    })


# ── 1. 应急分队花名册 API ────────────────────────────────────────────────────
@safety_bp.route('/api/emergency/teams')
@login_required
def api_emergency_teams_list():
    q = _em_text(request.args.get('q'))
    skill = _em_text(request.args.get('skill'))
    query = EmergencyTeam.query
    if skill:
        query = query.filter(EmergencyTeam.rescue_skill == skill)
    if q:
        like = f'%{q}%'
        query = query.filter(db.or_(
            EmergencyTeam.name.like(like),
            EmergencyTeam.team_role.like(like),
            EmergencyTeam.unit_role.like(like),
            EmergencyTeam.rescue_skill.like(like),
            EmergencyTeam.address.like(like),
        ))
    items = query.order_by(EmergencyTeam.id.asc()).all()
    plain = _em_can_plain()
    skills = sorted({r[0] for r in db.session.query(EmergencyTeam.rescue_skill).distinct().all() if r[0]})
    return json_response(True, data={
        'items': [_team_dto(x, plain=plain) for x in items],
        'total': len(items),
        'skills': skills,
    })


@safety_bp.route('/api/emergency/teams', methods=['POST'])
@login_required
def api_emergency_teams_save():
    p = request.get_json(silent=True) or request.form
    name = _em_text(p.get('name'))
    if not name:
        return json_response(False, '队员姓名不能为空')
    item_id = p.get('id')
    item = EmergencyTeam.query.get(int(item_id)) if item_id else None
    if item is None:
        item = EmergencyTeam(created_by=session_username())
        db.session.add(item)
    item.seq_no = _em_text(p.get('seq_no'))
    item.name = name
    item.gender = _em_text(p.get('gender'))
    item.team_role = _em_text(p.get('team_role'))
    item.town = _em_text(p.get('town'))
    item.village = _em_text(p.get('village'))
    item.unit_role = _em_text(p.get('unit_role'))
    item.address = _em_text(p.get('address'))
    item.rescue_skill = _em_text(p.get('rescue_skill'))
    phone = _em_text(p.get('phone'))
    if phone and '*' not in phone:
        _em_team_set(item, 'phone', phone)
    db.session.commit()
    log_operation(session_username(), '安全工作', 'edit' if item_id else 'add', f'应急分队: {name}')
    return json_response(True, '保存成功', data=_team_dto(item, plain=_em_can_plain()))


@safety_bp.route('/api/emergency/teams/<int:item_id>', methods=['DELETE'])
@login_required
def api_emergency_teams_delete(item_id):
    item = EmergencyTeam.query.get(item_id)
    if not item:
        return json_response(False, '记录不存在')
    name = item.name
    db.session.delete(item)
    db.session.commit()
    log_operation(session_username(), '安全工作', 'delete', f'删除应急队员: {name}')
    return json_response(True, '已删除')


@safety_bp.route('/api/emergency/teams/import', methods=['POST'])
@login_required
def api_emergency_teams_import():
    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择要导入的表格文件')
    if not is_allowed_spreadsheet(f.filename):
        return json_response(False, SPREADSHEET_ERR_MSG)
    mode = _em_text(request.form.get('mode') or 'append')
    headers, rows = read_spreadsheet_table(f.filename, f.stream)
    if not headers:
        return json_response(False, '未识别到有效表头')
    hmap = {str(h).strip(): idx for idx, h in enumerate(headers)}

    def _pick(row, *names):
        for n in names:
            for hk, idx in hmap.items():
                if n in hk and idx < len(row):
                    val = _em_text(row[idx])
                    if val:
                        return val
        return ''

    added, updated, skipped, dup_skipped = 0, 0, 0, 0
    for row in rows:
        name = _pick(row, '姓名')
        if not name or name in ('姓名', '合计'):
            skipped += 1
            continue
        phone = _pick(row, '联系电话', '电话', '手机')
        existing = EmergencyTeam.query.filter_by(name=name).first()
        if existing and mode != 'overwrite':
            skipped += 1
            dup_skipped += 1
            continue
        rec = existing or EmergencyTeam(created_by=session_username())
        if not existing:
            db.session.add(rec)
            added += 1
        else:
            updated += 1
        rec.seq_no = _pick(row, '序号') or rec.seq_no or ''
        rec.name = name
        rec.gender = _pick(row, '性别') or rec.gender or ''
        rec.team_role = _pick(row, '队内职务') or rec.team_role or ''
        rec.town = _pick(row, '乡镇') or rec.town or ''
        rec.village = _pick(row, '村', '社区') or rec.village or ''
        rec.unit_role = _pick(row, '单位职务') or rec.unit_role or ''
        rec.address = _pick(row, '家庭住址', '住址') or rec.address or ''
        rec.rescue_skill = _pick(row, '救援特长', '特长') or rec.rescue_skill or ''
        if phone:
            _em_team_set(rec, 'phone', phone)
    if added == 0 and updated == 0 and dup_skipped == 0:
        return json_response(False, '未导入任何队员：未识别到有效「姓名」列或数据行，请确认上传的是应急分队花名册（非标名册请前往「智能传表建账」）',
                             data={'added': 0, 'updated': 0, 'skipped': skipped})
    db.session.commit()
    log_operation(session_username(), '安全工作', 'add', f'导入应急分队: 新增{added}/更新{updated}')
    return json_response(True, f'导入完成：新增 {added} 条，更新 {updated} 条，跳过 {skipped} 条',
                         data={'added': added, 'updated': updated, 'skipped': skipped})


@safety_bp.route('/api/emergency/teams/export')
@login_required
def api_emergency_teams_export():
    items = EmergencyTeam.query.order_by(EmergencyTeam.id.asc()).all()
    cols = ['序号', '姓名', '性别', '队内职务', '乡镇（街道）', '村（社区）', '联系电话', '单位职务', '家庭住址', '救援特长']
    rows = []
    for i, x in enumerate(items, 1):
        d = _team_dto(x, plain=False)  # T06：导出恒脱敏
        rows.append([d['seq_no'] or str(i), d['name'], d['gender'], d['team_role'],
                     d['town'], d['village'], d['phone'], d['unit_role'], d['address'], d['rescue_skill']])
    return export_excel(rows, cols, '应急分队队员花名册')


# ── 2. 应急与消防物资总账 API ────────────────────────────────────────────────
@safety_bp.route('/api/emergency/supplies')
@login_required
def api_emergency_supplies_list():
    q = _em_text(request.args.get('q'))
    cat = _em_text(request.args.get('category'))
    status = _em_text(request.args.get('status'))
    query = EmergencySupply.query
    if cat:
        query = query.filter(EmergencySupply.category == cat)
    if status == '正常':
        query = query.filter(EmergencySupply.is_normal == '是', EmergencySupply.need_refill != '是')
    elif status == '异常':
        query = query.filter(db.or_(EmergencySupply.is_normal != '是', EmergencySupply.need_refill == '是'))
    if q:
        like = f'%{q}%'
        query = query.filter(db.or_(
            EmergencySupply.name.like(like),
            EmergencySupply.storage_location.like(like),
            EmergencySupply.remark.like(like),
        ))
    items = query.order_by(EmergencySupply.id.asc()).all()
    categories = sorted({r[0].strip() for r in db.session.query(EmergencySupply.category).distinct().all() if r[0] and r[0].strip()})
    return json_response(True, data={'items': [_supply_dto(x) for x in items], 'total': len(items), 'categories': categories})


@safety_bp.route('/api/emergency/supplies', methods=['POST'])
@login_required
def api_emergency_supplies_save():
    p = request.get_json(silent=True) or request.form
    name = _em_text(p.get('name'))
    if not name:
        return json_response(False, '物资名称不能为空')
    item_id = p.get('id')
    item = EmergencySupply.query.get(int(item_id)) if item_id else None
    if item is None:
        item = EmergencySupply(created_by=session_username())
        db.session.add(item)
    item.category = _em_text(p.get('category')) or '应急物资'
    item.seq_no = _em_text(p.get('seq_no'))
    item.name = name
    item.quantity = _em_int(p.get('quantity'), 0)
    item.is_normal = _em_text(p.get('is_normal')) or '是'
    item.need_refill = _em_text(p.get('need_refill')) or '否'
    item.storage_location = _em_text(p.get('storage_location'))
    item.remark = _em_text(p.get('remark'))
    db.session.commit()
    log_operation(session_username(), '安全工作', 'edit' if item_id else 'add', f'应急物资: {name}')
    return json_response(True, '保存成功', data=_supply_dto(item))


@safety_bp.route('/api/emergency/supplies/<int:item_id>/toggle', methods=['POST'])
@login_required
def api_emergency_supplies_toggle(item_id):
    item = EmergencySupply.query.get(item_id)
    if not item:
        return json_response(False, '物资记录不存在')
    was_bad = (item.is_normal != '是' or item.need_refill == '是')
    item.is_normal = '是' if was_bad else '否'
    item.need_refill = '否' if was_bad else '是'
    db.session.commit()
    return json_response(True, '状态已更新', data=_supply_dto(item))


@safety_bp.route('/api/emergency/supplies/<int:item_id>', methods=['DELETE'])
@login_required
def api_emergency_supplies_delete(item_id):
    item = EmergencySupply.query.get(item_id)
    if not item:
        return json_response(False, '记录不存在')
    name = item.name
    db.session.delete(item)
    db.session.commit()
    log_operation(session_username(), '安全工作', 'delete', f'删除应急物资: {name}')
    return json_response(True, '已删除')


@safety_bp.route('/api/emergency/supplies/import', methods=['POST'])
@login_required
def api_emergency_supplies_import():
    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择要导入的物资清单')
    if not is_allowed_spreadsheet(f.filename):
        return json_response(False, SPREADSHEET_ERR_MSG)
    category = _em_text(request.form.get('category'))
    if not category:
        if '消防' in f.filename:
            category = '消防物资'
        elif '防汛' in f.filename:
            category = '防汛减灾'
        else:
            category = '应急物资'
    mode = _em_text(request.form.get('mode') or 'append')
    headers, rows = read_spreadsheet_table(f.filename, f.stream)
    if not headers:
        return json_response(False, '未识别到有效表头')
    hmap = {str(h).strip(): idx for idx, h in enumerate(headers)}

    def _pick(row, *names):
        for n in names:
            for hk, idx in hmap.items():
                if n in hk and idx < len(row):
                    val = _em_text(row[idx])
                    if val:
                        return val
        return ''

    added, updated, skipped, dup_skipped = 0, 0, 0, 0
    for row in rows:
        name = _pick(row, '名称', '物资')
        if not name or name in ('名称', '合计'):
            skipped += 1
            continue
        existing = EmergencySupply.query.filter_by(category=category, name=name).first()
        if existing and mode != 'overwrite':
            skipped += 1
            dup_skipped += 1
            continue
        rec = existing or EmergencySupply(category=category, created_by=session_username())
        if not existing:
            db.session.add(rec)
            added += 1
        else:
            updated += 1
        rec.seq_no = _pick(row, '序号') or rec.seq_no or ''
        rec.name = name
        rec.quantity = _em_int(_pick(row, '数量'), rec.quantity or 0)
        rec.is_normal = _pick(row, '是否正常') or '是'
        rec.need_refill = _pick(row, '是否增补') or '否'
        rec.storage_location = _pick(row, '存放地点', '地点') or rec.storage_location or ''
        rec.remark = _pick(row, '备注') or rec.remark or ''
    if added == 0 and updated == 0 and dup_skipped == 0:
        return json_response(False, f'未导入任何物资（{category}）：未识别到有效「名称/物资」列或数据行，请确认表头格式（如《应急消防器材存放点》等非标名册请前往「智能传表建账」）',
                             data={'added': 0, 'updated': 0, 'skipped': skipped, 'category': category})
    db.session.commit()
    log_operation(session_username(), '安全工作', 'add', f'导入{category}: 新增{added}/更新{updated}')
    return json_response(True, f'导入完成（{category}）：新增 {added} 条，更新 {updated} 条，跳过 {skipped} 条',
                         data={'added': added, 'updated': updated, 'skipped': skipped, 'category': category})


@safety_bp.route('/api/emergency/supplies/export')
@login_required
def api_emergency_supplies_export():
    items = EmergencySupply.query.order_by(EmergencySupply.category.asc(), EmergencySupply.id.asc()).all()
    cols = ['序号', '物资类别', '名称', '数量', '是否正常', '是否增补', '存放地点', '备注']
    rows = [[x.seq_no or str(i), x.category, x.name, x.quantity, x.is_normal, x.need_refill, x.storage_location, x.remark]
            for i, x in enumerate(items, 1)]
    return export_excel(rows, cols, '应急与消防物资总账')


# ── 3. 防汛/劝导值班表 API（支持双年度多 Sheet .xlsm/.xlsx 自动导入） ─────────
@safety_bp.route('/api/emergency/duty')
@login_required
def api_emergency_duty_list():
    duty_type = _em_text(request.args.get('duty_type'))
    duty_year = _em_text(request.args.get('duty_year'))
    query = EmergencyDutySchedule.query
    if duty_type:
        query = query.filter(EmergencyDutySchedule.duty_type == duty_type)
    if duty_year:
        query = query.filter(EmergencyDutySchedule.duty_year == duty_year)
    items = query.order_by(EmergencyDutySchedule.duty_date.asc(), EmergencyDutySchedule.id.asc()).all()
    plain = _em_can_plain()
    years = sorted({r[0] for r in db.session.query(EmergencyDutySchedule.duty_year).distinct().all() if r[0]}, reverse=True)
    duty_types = sorted({r[0].strip() for r in db.session.query(EmergencyDutySchedule.duty_type).distinct().all() if r[0] and r[0].strip()})
    return json_response(True, data={'items': [_duty_dto(x, plain=plain) for x in items], 'total': len(items), 'years': years, 'duty_types': duty_types})


@safety_bp.route('/api/emergency/duty', methods=['POST'])
@login_required
def api_emergency_duty_save():
    p = request.get_json(silent=True) or request.form
    duty_date = _em_norm_date(p.get('duty_date'))
    staff_name = _em_text(p.get('staff_name'))
    if not duty_date or not staff_name:
        return json_response(False, '日期与值班人员不能为空')
    item_id = p.get('id')
    item = EmergencyDutySchedule.query.get(int(item_id)) if item_id else None
    if item is None:
        item = EmergencyDutySchedule(created_by=session_username())
        db.session.add(item)
    item.duty_type = _em_text(p.get('duty_type')) or '防汛减灾'
    item.duty_date = duty_date
    item.duty_year = _em_text(p.get('duty_year')) or duty_date[:4]
    item.week_label = _em_text(p.get('week_label'))
    item.staff_name = staff_name
    phone = _em_text(p.get('phone'))
    if phone and '*' not in phone:
        _em_duty_set(item, 'phone', phone)
    db.session.commit()
    log_operation(session_username(), '安全工作', 'edit' if item_id else 'add', f'值班登记: {duty_date} {staff_name}')
    return json_response(True, '保存成功', data=_duty_dto(item, plain=_em_can_plain()))


@safety_bp.route('/api/emergency/duty/<int:item_id>', methods=['DELETE'])
@login_required
def api_emergency_duty_delete(item_id):
    item = EmergencyDutySchedule.query.get(item_id)
    if not item:
        return json_response(False, '记录不存在')
    db.session.delete(item)
    db.session.commit()
    return json_response(True, '已删除')


@safety_bp.route('/api/emergency/duty/import', methods=['POST'])
@login_required
def api_emergency_duty_import():
    import io
    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择值班表文件')
    if not is_allowed_spreadsheet(f.filename):
        return json_response(False, SPREADSHEET_ERR_MSG)
    duty_type = _em_text(request.form.get('duty_type')) or ('交通劝导' if '交通' in f.filename or '劝导' in f.filename else '防汛减灾')
    mode = _em_text(request.form.get('mode') or 'append')
    raw_bytes = f.read()

    # 多 Sheet（如 2025 / 2026 双年度 .xlsm）逐页解析（213：统一走 iter_xlsx_visible_rows 默认跳过隐藏行）
    sheet_batches = []
    notes = []
    ext = os.path.splitext(f.filename)[1].lower()
    if ext in ('.xlsx', '.xlsm'):
        from utils.spreadsheet_reader import (
            _detect_header_row_index, _trim_trailing_empty, _load_openpyxl_safe,
            _pick_header, _scan_xlsx_hidden_row_nums, _sheet_part_path, iter_xlsx_visible_rows,
            spreadsheet_filter_notes,
        )
        hidden_by_part = _scan_xlsx_hidden_row_nums(raw_bytes)
        for sn, note_txt in spreadsheet_filter_notes(f.filename, io.BytesIO(raw_bytes)).items():
            notes.append(f'[{sn}] {note_txt}')
        wb = _load_openpyxl_safe(raw_bytes, read_only=True, data_only=True)   # 185+213：兼容 WPS 文本筛选器并默认跳过隐藏行
        for sname in wb.sheetnames:
            ws = wb[sname]
            non_empty = []
            for row in iter_xlsx_visible_rows(ws, hidden_rows=hidden_by_part.get(_sheet_part_path(ws)), skip_hidden=True):
                vals = _trim_trailing_empty(list(row))
                if any(v is not None and str(v).strip() != '' for v in vals):
                    non_empty.append(vals)
            if len(non_empty) < 2:
                continue
            hi = _detect_header_row_index(non_empty)
            hdr_cells, data_start = _pick_header(non_empty, hi)
            hdrs = [str(c or '').strip().replace(' ', '') for c in hdr_cells]
            sheet_batches.append((sname, hdrs, non_empty[data_start:]))
        wb.close()
    else:
        hdrs, rws = read_spreadsheet_table(f.filename, io.BytesIO(raw_bytes), notes=notes)
        sheet_batches.append(('Sheet1', [str(c or '').strip().replace(' ', '') for c in hdrs], rws))

    added, updated, skipped, dup_skipped = 0, 0, 0, 0
    for sname, hdrs, rws in sheet_batches:
        hmap = {h: idx for idx, h in enumerate(hdrs)}

        def _pick(row, *names):
            for n in names:
                for hk, idx in hmap.items():
                    if n in hk and idx < len(row):
                        val = row[idx]
                        if val is not None and str(val).strip() != '':
                            return val
            return ''

        sname_year = sname.strip() if sname.strip().isdigit() and len(sname.strip()) == 4 else ''
        for row in rws:
            dt = _em_norm_date(_pick(row, '日期', '时间'))
            # 213：兼容《春节交通劝导人员安排表模板》的「带班人员 + 劝导人员」双列形态
            leader = _em_text(_pick(row, '带班人员', '带班领导'))
            persuader = _em_text(_pick(row, '劝导人员'))
            if leader and persuader and leader != persuader:
                staff = f'带班:{leader} / 劝导:{persuader}'
            else:
                staff = _em_text(_pick(row, '值班人员', '带班人员', '劝导人员', '人员', '姓名'))
            if not dt or not staff:
                skipped += 1
                continue
            yr = sname_year or (dt[:4] if len(dt) >= 4 and dt[:4].isdigit() else '')
            existing = EmergencyDutySchedule.query.filter_by(duty_type=duty_type, duty_date=dt, staff_name=staff).first()
            if existing and mode != 'overwrite':
                skipped += 1
                dup_skipped += 1
                continue
            rec = existing or EmergencyDutySchedule(created_by=session_username())
            if not existing:
                db.session.add(rec)
                added += 1
            else:
                updated += 1
            rec.duty_type = duty_type
            rec.duty_year = yr
            rec.duty_date = dt
            rec.week_label = _em_text(_pick(row, '周数', '星期', '值勤点位', '点位'))
            rec.staff_name = staff
            phone = _em_text(_pick(row, '值班电话', '电话', '手机'))
            if phone:
                _em_duty_set(rec, 'phone', phone)
    if added == 0 and updated == 0 and dup_skipped == 0:
        return json_response(False, f'未导入任何排班记录（{duty_type}）：未识别到有效「日期/时间」与「值班/劝导人员」列或数据行',
                             data={'added': 0, 'updated': 0, 'skipped': skipped, 'sheets': len(sheet_batches), 'duty_type': duty_type})
    db.session.commit()
    log_operation(session_username(), '安全工作', 'add', f'导入{duty_type}值班表: 新增{added}/更新{updated}')
    msg = f'导入完成（{duty_type}）：新增 {added} 条，更新 {updated} 条，跳过 {skipped} 条'
    if notes:
        msg += '<br>' + '<br>'.join(notes)
    return json_response(True, msg,
                         data={'added': added, 'updated': updated, 'skipped': skipped, 'sheets': len(sheet_batches), 'duty_type': duty_type, 'notes': notes})


@safety_bp.route('/api/emergency/duty/export')
@login_required
def api_emergency_duty_export():
    items = EmergencyDutySchedule.query.order_by(EmergencyDutySchedule.duty_date.asc()).all()
    cols = ['值班类型', '年度', '日期', '周数', '值班人员', '值班电话']
    rows = []
    for x in items:
        d = _duty_dto(x, plain=False)  # T06：导出恒脱敏
        rows.append([d['duty_type'], d['duty_year'], d['duty_date'], d['week_label'], d['staff_name'], d['phone']])
    return export_excel(rows, cols, '防汛与劝导值班表')

