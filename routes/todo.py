from flask import Blueprint, render_template, request, session, jsonify
from models import db, TodoItem, Resident, DictCategory, DictItem, User
from utils.decorators import login_required
from utils.helpers import json_response, paginate_query, log_operation, export_excel
import calendar
import json
import re
import threading
from datetime import datetime, timedelta, date
from sqlalchemy import case, extract, text, func

todo_bp = Blueprint('todo', __name__)


AGE_REMINDER_CONFIG = [7, 18, 60, 70, 80, 90, 100]
# Patch 235：自动巡检已从 /todo/ 页面请求移出，由 app.py 周期任务调用；
# 6 小时一次 + 进程锁，页面只读。
AUTO_REMINDER_INTERVAL_SECONDS = 6 * 3600
_REMINDER_LOCK = threading.Lock()


def _get_system_setting(key, default=''):
    cat = DictCategory.query.filter_by(name='系统设置').first()
    if not cat:
        return default
    item = DictItem.query.filter_by(category_id=cat.id, label=key).first()
    return item.value if item else default


def _load_system_settings():
    """Patch 235：一次性加载「系统设置」字典为 dict，避免巡检循环内逐项查库。"""
    cat = DictCategory.query.filter_by(name='系统设置').first()
    if not cat:
        return {}
    rows = DictItem.query.filter_by(category_id=cat.id).with_entities(
        DictItem.label, DictItem.value
    ).all()
    return {label: value for label, value in rows if label}


def _ensure_todo_columns():
    """P2-4 整改：复用 utils.schema_ensure 幂等补列（消除散落 PRAGMA+ALTER 样板）。"""
    from utils.schema_ensure import ensure_columns
    ensure_columns('todo_items', {
        'completed_by': 'VARCHAR(50)',
        'completed_at': 'DATETIME',
    })


def _current_operator():
    user = User.query.get(session.get('user_id')) if session.get('user_id') else None
    return (user.real_name or user.username) if user else (session.get('username') or '')


def _todo_type_label(todo_type):
    type_map = {'birthday': '生日', 'age_reminder': '年龄到期', 'care_visit': '走访提醒',
                'warn': '到期预警', 'reconcile': '对账提醒', 'backup': '备份提醒',  # T20-3：备份惰性提醒
                'custom': '自定义'}
    return type_map.get(todo_type, todo_type or '')


def _is_auto_reminder(item):
    return item and item.todo_type in ('birthday', 'age_reminder', 'care_visit', 'warn') and item.related_id


def _sync_warn_handled(item):
    """warn 类 todo 处置（done/dismiss）时同步 warn_record（T19，幂等：仅未处置生效）。"""
    if item and item.todo_type == 'warn' and item.related_id:
        from utils.warn_service import handle_warning
        handle_warning(item.related_id, result='待办区处置',
                       operator_id=session.get('user_id'))


def _dismiss_auto_reminder(item):
    item.status = 'dismissed'
    item.completed_by = _current_operator()
    item.completed_at = datetime.now()


@todo_bp.route('/')
@login_required
def list():
    """待办提醒页（Patch 235：只读渲染）。

    自动巡检（生日/年龄/走访）已迁至周期任务 `run_auto_reminders`，
    页面仅统计当前待办总数/未办结数，不再触发任何写库或 O(N) 查询。
    """
    total, pending = db.session.query(
        func.count(TodoItem.id),
        func.coalesce(func.sum(case((TodoItem.status == 'todo', 1), else_=0)), 0),
    ).one()
    # 075 RC-19：副标题「共 N 条 · 待办 M 条」
    return render_template('todo/list.html', head_total=int(total or 0),
                           head_current=int(pending or 0))


@todo_bp.route('/api/list')
@login_required
def api_list():
    _ensure_todo_columns()
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    status = request.args.get('status', '').strip()
    keyword = request.args.get('keyword', '').strip()

    query = TodoItem.query
    if status:
        query = query.filter(TodoItem.status == status)
    else:
        query = query.filter(TodoItem.status != 'dismissed')
    if keyword: query = query.filter(db.or_(TodoItem.title.contains(keyword), TodoItem.content.contains(keyword)))
    # T19：warn 类 7 日未处置置顶标红（US-1 二期口径）
    from utils.warn_service import overdue_warn_todo_ids
    overdue_ids = overdue_warn_todo_ids()
    if overdue_ids:
        query = query.order_by(
            case((TodoItem.id.in_(overdue_ids), 0), else_=1),
            TodoItem.created_at.desc(),
        )
    else:
        query = query.order_by(TodoItem.created_at.desc())
    items, total, pages = paginate_query(query, page, limit)
    data = [{
        'id': i.id,
        'title': i.title,
        'content': i.content or '',
        'todo_type': i.todo_type or '',
        'todo_type_label': _todo_type_label(i.todo_type),
        'status': i.status,
        'overdue': i.id in overdue_ids,
        'remind_time': i.remind_time.strftime('%Y-%m-%d %H:%M') if i.remind_time else '',
        'related_id': i.related_id,
        'completed_by': i.completed_by or '',
        'completed_at': i.completed_at.strftime('%Y-%m-%d %H:%M') if i.completed_at else '',
        'created_at': i.created_at.strftime('%Y-%m-%d %H:%M') if i.created_at else ''
    } for i in items]
    return json_response(success=True, data={'data':data,'total':total,'pages':pages,'page':page,'limit':limit})


@todo_bp.route('/api/types')
@login_required
def api_types():
    cat = DictCategory.query.filter_by(name='待办事项类型').first()
    values = []
    if cat:
        values = [item.value or item.label for item in cat.items.filter_by(is_active=True).all()]
    defaults = ['日常工作', '群众诉求', '资料办理', '走访核查', '会议安排', '其他']
    merged = []
    for val in values + defaults:
        if val and val not in merged:
            merged.append(val)
    return json_response(True, data=merged)


@todo_bp.route('/api/export')
@login_required
def api_export():
    """Export todo items to Excel."""
    _ensure_todo_columns()
    status = request.args.get('status', '').strip()
    keyword = request.args.get('keyword', '').strip()

    query = TodoItem.query
    if status:
        query = query.filter(TodoItem.status == status)
    else:
        query = query.filter(TodoItem.status != 'dismissed')
    if keyword: query = query.filter(db.or_(TodoItem.title.contains(keyword), TodoItem.content.contains(keyword)))
    query = query.order_by(TodoItem.created_at.desc())
    items = query.all()

    status_map = {'todo': '待办', 'done': '已完成'}

    headers = ['序号', '标题', '内容', '类型', '状态', '完成人', '完成时间', '创建时间']
    rows = []
    for i, item in enumerate(items, 1):
        rows.append([
            i,
            item.title or '',
            item.content or '',
            _todo_type_label(item.todo_type),
            status_map.get(item.status, item.status or ''),
            item.completed_by or '',
            item.completed_at.strftime('%Y-%m-%d %H:%M') if item.completed_at else '',
            item.created_at.strftime('%Y-%m-%d %H:%M') if item.created_at else '',
        ])

    return export_excel(headers, rows, '待办事项.xlsx')


@todo_bp.route('/api/save', methods=['POST'])
@login_required
def api_save():
    _ensure_todo_columns()
    f=request.form; title=f.get('title','').strip()
    if not title: return json_response(False,'标题不能为空')
    todo_type = f.get('todo_type', '').strip() or '自定义'
    t=TodoItem(title=title,content=f.get('content','').strip(),todo_type=todo_type,status='todo')
    try:
        if f.get('remind_time'):
            from datetime import datetime as dt
            t.remind_time = dt.strptime(f.get('remind_time').strip(), '%Y-%m-%dT%H:%M')
    except Exception: pass
    db.session.add(t)
    try: db.session.commit();log_operation(session.get('username',''),'待办','add',f'新增待办: {title}');return json_response(True,'保存成功',data={'id':t.id})
    except Exception: db.session.rollback();return json_response(False,'保存失败')


@todo_bp.route('/api/done/<int:tid>', methods=['POST'])
@login_required
def api_done(tid):
    _ensure_todo_columns()
    t=TodoItem.query.get(tid)
    if not t: return json_response(False,'记录不存在')
    if t.status == 'todo':
        t.status = 'done'
        t.completed_by = _current_operator()
        t.completed_at = datetime.now()
        _sync_warn_handled(t)
    else:
        t.status = 'todo'
        t.completed_by = ''
        t.completed_at = None
    try: db.session.commit();return json_response(True,'操作成功')
    except Exception: db.session.rollback();return json_response(False,'操作失败')


@todo_bp.route('/api/batch-done', methods=['POST'])
@login_required
def api_batch_done():
    _ensure_todo_columns()
    ids=request.form.getlist('ids[]') or (request.json or {}).get('ids',[])
    count=0
    operator = _current_operator()
    for tid in ids:
        t=TodoItem.query.get(int(tid))
        if t:
            t.status='done'
            t.completed_by = operator
            t.completed_at = datetime.now()
            _sync_warn_handled(t)
            count+=1
    try: db.session.commit();return json_response(True,f'已完成{count}条')
    except Exception: db.session.rollback();return json_response(False,'操作失败')


@todo_bp.route('/api/delete/<int:tid>', methods=['POST'])
@login_required
def api_delete(tid):
    _ensure_todo_columns()
    t=TodoItem.query.get(tid)
    if not t: return json_response(False,'记录不存在')
    try:
        if _is_auto_reminder(t):
            _dismiss_auto_reminder(t)
            _sync_warn_handled(t)
        else:
            db.session.delete(t)
        db.session.commit()
        return json_response(True,'删除成功')
    except Exception: db.session.rollback();return json_response(False,'删除失败')


@todo_bp.route('/api/batch-delete', methods=['POST'])
@login_required
def api_batch_delete():
    _ensure_todo_columns()
    ids=request.form.getlist('ids[]') or (request.json or {}).get('ids',[])
    count=0
    for tid in ids:
        t=TodoItem.query.get(int(tid))
        if t:
            if _is_auto_reminder(t):
                _dismiss_auto_reminder(t)
                _sync_warn_handled(t)
            else:
                db.session.delete(t)
            count+=1
    try: db.session.commit();return json_response(True,f'已删除{count}条')
    except Exception: db.session.rollback();return json_response(False,'操作失败')


def check_birthday_reminders(today=None, settings=None):
    """Check birthdays and auto-create TODO items (Patch 235：集合判重 + 批量插入)。"""
    try:
        today = today or date.today()
        settings = _load_system_settings() if settings is None else settings
        if settings.get('enable_birthday_reminder', '1') == '0':
            return 0
        advance_days = 7
        try:
            advance_days = int(settings.get('birthday_advance_days', '7'))
        except Exception:
            pass
        end_date = today + timedelta(days=advance_days)
        year_start = datetime(today.year, 1, 1)
        next_year_start = datetime(today.year + 1, 1, 1)
        existing_ids = {
            rid for (rid,) in TodoItem.query.filter(
                TodoItem.todo_type == 'birthday',
                TodoItem.created_at >= year_start,
                TodoItem.created_at < next_year_start,
            ).with_entities(TodoItem.related_id).all()
        }
        residents = Resident.query.filter(
            Resident.status == 'normal', Resident.birth_date.isnot(None)
        ).with_entities(
            Resident.id, Resident.name, Resident.birth_date, Resident.id_card
        ).all()
        now = datetime.now()
        new_rows = []
        for rid, name, birth_date, id_card in residents:
            if not birth_date:
                continue
            try:
                bd_this = date(today.year, birth_date.month, birth_date.day)
            except ValueError:
                bd_this = date(today.year, 2, 28)
            if today <= bd_this <= end_date and rid not in existing_ids:
                age = today.year - birth_date.year
                new_rows.append({
                    'title': '%s 生日(%s岁)' % (name, age),
                    'content': '%s(身份证:%s)将于%s年%s月%s日过%s岁生日' % (
                        name, id_card, today.year, birth_date.month, birth_date.day, age),
                    'todo_type': 'birthday', 'status': 'todo', 'related_id': rid,
                    'created_at': now,
                })
                existing_ids.add(rid)
        if new_rows:
            db.session.bulk_insert_mappings(TodoItem, new_rows)
            db.session.commit()
        return len(new_rows)
    except Exception as e:
        db.session.rollback()
        print('[Todo] birthday error: %s' % e)
        return 0


def _exact_age(birth_date, ref_date):
    return ref_date.year - birth_date.year - (
        (ref_date.month, ref_date.day) < (birth_date.month, birth_date.day)
    )


def _birthday_in_year(birth_date, year):
    try:
        return date(year, birth_date.month, birth_date.day)
    except ValueError:
        return date(year, 2, 28)


_CN_NUM_MAP = {
    '一': 1, '二': 2, '两': 2, '三': 3, '四': 4,
    '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
}


def _parse_cn_or_int(token):
    token = (token or '').strip()
    if not token:
        return 0
    if token.isdigit():
        return int(token)
    if token in _CN_NUM_MAP:
        return _CN_NUM_MAP[token]
    if token.startswith('十') and len(token) == 2 and token[1] in _CN_NUM_MAP:
        return 10 + _CN_NUM_MAP[token[1]]
    if len(token) == 2 and token[0] in _CN_NUM_MAP and token[1] == '十':
        return _CN_NUM_MAP[token[0]] * 10
    if len(token) == 3 and token[0] in _CN_NUM_MAP and token[1] == '十' and token[2] in _CN_NUM_MAP:
        return _CN_NUM_MAP[token[0]] * 10 + _CN_NUM_MAP[token[2]]
    return 0


def _parse_monthly_visit_target(text):
    """从走访要求文案中解析每月应访次数（如「一月两次」「一月四次」「每月2次」「半月一次」「每周一次」）。"""
    raw = str(text or '').strip()
    if not raw:
        return 0
    best = 0
    for m in re.finditer(r'(?:每|一)个?月(?:至少|不少于)?\s*([一二两三四五六七八九十\d]+)\s*次', raw):
        best = max(best, _parse_cn_or_int(m.group(1)))
    for m in re.finditer(r'月均(?:至少|不少于)?\s*([一二两三四五六七八九十\d]+)\s*次', raw):
        best = max(best, _parse_cn_or_int(m.group(1)))
    for m in re.finditer(r'(?:每|一)?半月(?:至少|不少于)?\s*([一二两三四五六七八九十\d]*)\s*次', raw):
        n = _parse_cn_or_int(m.group(1)) or 1
        best = max(best, 2 * n)
    for m in re.finditer(r'(?:每|一)周(?:至少|不少于)?\s*([一二两三四五六七八九十\d]*)\s*次', raw):
        n = _parse_cn_or_int(m.group(1)) or 1
        best = max(best, 4 * n)
    return best


def check_care_visit_reminders(today=None, settings=None):
    """Patch 198：按困境儿童等关爱对象花名册的月度走访频次要求，对比本月已访次数，幂等生成/更新走访待办。

    Patch 235：一次加载目标/居民姓名/本月走访计数/当月待办，批量写入，消除逐人 N+1。
    """
    try:
        from models import CareTarget, VisitRecord
        today = today or date.today()
        month_start = date(today.year, today.month, 1)
        month_end = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
        ym_label = f'{today.year}年{today.month}月'

        target_info = []
        resident_ids = set()
        for care in CareTarget.query.filter(CareTarget.status == '有效').all():
            ext = {}
            if care.ext_data:
                try:
                    ext = json.loads(care.ext_data) if isinstance(care.ext_data, str) else dict(care.ext_data)
                except Exception:
                    ext = {}
            req_parts = []
            req_count = 0
            for key, label in (
                ('grid_worker', '网格员走访'),
                ('child_director', '儿童主任走访'),
                ('visit_requirement', '走访要求'),
                ('visit_freq', '走访频次'),
            ):
                val = str(ext.get(key) or '').strip()
                if not val:
                    continue
                cnt = _parse_monthly_visit_target(val)
                if cnt > 0:
                    req_count = max(req_count, cnt)
                    req_parts.append(f'{label}：{val}')
            if req_count <= 0:
                continue
            target_info.append((care, req_count, req_parts, ext))
            if care.resident_id:
                resident_ids.add(care.resident_id)
        if not target_info:
            return 0

        resident_names = {}
        if resident_ids:
            for rid, name in Resident.query.filter(
                Resident.id.in_(resident_ids)
            ).with_entities(Resident.id, Resident.name).all():
                resident_names[rid] = name or ''

        visit_counts = {}
        if resident_ids:
            rows = db.session.query(
                VisitRecord.resident_id, func.count(VisitRecord.id)
            ).filter(
                VisitRecord.resident_id.in_(resident_ids),
                VisitRecord.visit_date >= month_start,
                VisitRecord.visit_date <= month_end,
            ).group_by(VisitRecord.resident_id).all()
            visit_counts = {rid: int(cnt or 0) for rid, cnt in rows}

        care_ids = [care.id for care, _, _, _ in target_info]
        month_start_dt = datetime(today.year, today.month, 1)
        if today.month == 12:
            next_month_dt = datetime(today.year + 1, 1, 1)
        else:
            next_month_dt = datetime(today.year, today.month + 1, 1)
        existing_by_care = {}
        if care_ids:
            existing_rows = TodoItem.query.filter(
                TodoItem.todo_type == 'care_visit',
                TodoItem.related_id.in_(care_ids),
                TodoItem.created_at >= month_start_dt,
                TodoItem.created_at < next_month_dt,
            ).order_by(TodoItem.id.asc()).all()
            for t in existing_rows:
                existing_by_care.setdefault(t.related_id, t)

        new_rows = []
        changed = False
        now = datetime.now()
        for care, req_count, req_parts, ext in target_info:
            res_name = resident_names.get(care.resident_id, '') or f'关爱对象#{care.id}'
            cat_label = str(ext.get('child_cat') or care.target_type or '关爱对象').strip()
            req_desc = '；'.join(req_parts)
            visited_count = visit_counts.get(care.resident_id, 0) if care.resident_id else 0
            existing = existing_by_care.get(care.id)

            if visited_count >= req_count:
                if existing is not None and existing.status == 'todo':
                    existing.status = 'done'
                    existing.completed_by = '系统自动销号'
                    existing.completed_at = now
                    existing.title = f'{res_name} {ym_label}走访已完成（{visited_count}/{req_count}次）'
                    changed = True
                continue

            remain = req_count - visited_count
            title = f'{res_name} {ym_label}走访提醒（已访{visited_count}/{req_count}次）'
            content = (
                f'关爱对象 {res_name}（{cat_label}）走访要求：{req_desc}。'
                f'本月要求走访 {req_count} 次，已完成 {visited_count} 次，还需走访 {remain} 次，请及时安排入户或电话走访。'
            )
            if existing is None:
                new_rows.append({
                    'title': title, 'content': content, 'todo_type': 'care_visit',
                    'status': 'todo', 'related_id': care.id, 'created_at': now,
                })
            elif existing.status == 'todo':
                existing.title = title
                existing.content = content
                changed = True
        if new_rows or changed:
            if new_rows:
                db.session.bulk_insert_mappings(TodoItem, new_rows)
            db.session.commit()
        return len(new_rows) + (1 if changed else 0)
    except Exception as e:
        db.session.rollback()
        print(f'[Todo] care_visit error: {e}')
        return 0


def check_age_reminders(today=None, settings=None):
    """Check residents approaching milestone ages (60/70/80/90/100).

    Patch 198：80 岁高龄补贴提醒默认提前期收紧为「未来一周（7天）」；
    同时扫描已满 80 岁及以上但尚未在高龄补贴台账登记的在册居民，按人严格去重（绝不每天重复刷屏），
    一旦补录进高龄补贴台账自动销号。

    Patch 235：预加载已有 age_reminder 待办/高龄补贴登记集合，一次 SQL 过滤候选居民
    （80+ 用生日上界；其余年龄按出生年份范围），循环内零查询，批量插入。
    """
    try:
        from models import ElderSubsidy
        today = today or date.today()
        settings = _load_system_settings() if settings is None else settings

        # 已有 age_reminder 待办（任意年份/状态；用于 80+ 跨年严格去重与当年去重）
        age_todos = TodoItem.query.filter(
            TodoItem.todo_type == 'age_reminder'
        ).order_by(TodoItem.id.asc()).all()
        existing_year_ids = set()
        first_80_by_res = {}
        for t in age_todos:
            if t.related_id is None:
                continue
            if t.created_at is not None and t.created_at.year == today.year:
                existing_year_ids.add(t.related_id)
            title = t.title or ''
            if ('高龄补贴' in title or '80岁' in title) and t.related_id not in first_80_by_res:
                first_80_by_res[t.related_id] = t

        # 80 岁及以上高龄补贴已登记集合（按 id_card_hash 精准比对，无哈希时按姓名兜底）
        registered_hashes = set()
        registered_names = set()
        for id_card_hash, name in ElderSubsidy.query.filter(
            ElderSubsidy.status == '有效'
        ).with_entities(ElderSubsidy.id_card_hash, ElderSubsidy.name).all():
            if id_card_hash:
                registered_hashes.add(id_card_hash)
            if name:
                registered_names.add(name.strip())

        new_rows = []
        changed = False
        now = datetime.now()
        for target_age in AGE_REMINDER_CONFIG:
            if settings.get(f'enable_age_{target_age}', '1') == '0':
                continue
            default_adv = '7' if target_age == 80 else '30'
            try:
                advance_days = int(settings.get(f'age_{target_age}_advance', default_adv))
            except Exception:
                advance_days = 7 if target_age == 80 else 30
            end_date = today + timedelta(days=advance_days)

            if target_age == 80:
                # 需要检查的居民 = 已满 80 岁（逾期未登记）∪ 在窗口内将满 80 岁
                # 两者均等价于 birth_date <= end_date 往前推 80 年。
                try:
                    cutoff_80 = end_date.replace(year=end_date.year - 80)
                except ValueError:
                    cutoff_80 = date(end_date.year - 80, 2, 28)
                residents = Resident.query.filter(
                    Resident.status == 'normal',
                    Resident.birth_date.isnot(None),
                    Resident.birth_date <= cutoff_80,
                ).with_entities(
                    Resident.id, Resident.name, Resident.birth_date, Resident.id_card_hash
                ).all()
                for rid, name, birth_date, id_card_hash in residents:
                    if not birth_date:
                        continue
                    age_today = _exact_age(birth_date, today)
                    bd_80 = _birthday_in_year(birth_date, birth_date.year + 80)
                    is_registered = bool(
                        (id_card_hash and id_card_hash in registered_hashes)
                        or (not id_card_hash and (name or '').strip() in registered_names)
                    )
                    existing_80 = first_80_by_res.get(rid)
                    if is_registered:
                        if existing_80 is not None and existing_80.status == 'todo':
                            existing_80.status = 'done'
                            existing_80.completed_by = '系统自动销号'
                            existing_80.completed_at = now
                            changed = True
                        continue

                    upcoming_in_week = today <= bd_80 <= end_date
                    overdue_unregistered = age_today >= 80
                    if not (upcoming_in_week or overdue_unregistered):
                        continue
                    if existing_80 is not None:
                        continue

                    if upcoming_in_week and bd_80 > today:
                        title = f'{name} 即将年满80岁(办理高龄补贴)'
                        content = (
                            f'{name} 将于 {bd_80.year}年{bd_80.month}月{bd_80.day}日年满80岁'
                            f'（未来{advance_days}天内），请提前通知其办理高龄补贴。'
                        )
                    else:
                        title = f'{name} 年满{age_today}岁未登记(办理高龄补贴)'
                        content = (
                            f'{name} 现年 {age_today} 岁，尚未在高龄补贴台账中登记，'
                            f'请及时核实并通知办理高龄补贴。'
                        )
                    new_rows.append({
                        'title': title, 'content': content, 'todo_type': 'age_reminder',
                        'status': 'todo', 'related_id': rid, 'created_at': now,
                    })
                    first_80_by_res[rid] = None  # 本轮已生成，避免同轮重复
                continue

            # 其余目标年龄：age_at_end == target_age 等价于出生年份 = end_date.year - target_age
            birth_year = end_date.year - target_age
            residents = Resident.query.filter(
                Resident.status == 'normal',
                Resident.birth_date.isnot(None),
                Resident.birth_date >= date(birth_year, 1, 1),
                Resident.birth_date <= date(birth_year, 12, 31),
            ).with_entities(Resident.id, Resident.name, Resident.birth_date).all()
            for rid, name, birth_date in residents:
                if not birth_date:
                    continue
                age_at_end = end_date.year - birth_date.year
                if age_at_end != target_age:
                    continue
                bd_check = _birthday_in_year(birth_date, end_date.year)
                if today <= bd_check <= end_date:
                    if rid in existing_year_ids:
                        continue
                    label = f'年满{target_age}岁'
                    if target_age == 60:
                        label += '(办理养老退休)'
                    elif target_age == 70:
                        label += '(高龄提醒)'
                    elif target_age >= 80:
                        label += '(办理高龄补贴)'
                    new_rows.append({
                        'title': f'{name} {label}',
                        'content': f'{name} 将于{end_date.year}年{birth_date.month}月{birth_date.day}日{label}，请提前办理相关手续。',
                        'todo_type': 'age_reminder', 'status': 'todo',
                        'related_id': rid, 'created_at': now,
                    })
                    existing_year_ids.add(rid)
        if new_rows or changed:
            if new_rows:
                db.session.bulk_insert_mappings(TodoItem, new_rows)
            db.session.commit()
        return len(new_rows) + (1 if changed else 0)
    except Exception as e:
        db.session.rollback()
        print(f'[Todo] age error: {e}')
        return 0


def run_auto_reminders(today=None, settings=None):
    """Patch 235：周期任务入口——统一执行三类自动巡检（进程内互斥，幂等）。

    由 app.py 的 `todo_auto_reminders` 周期任务调用，不再挂到 `/todo/` 请求链上。
    返回各巡检新增/更新条数；重入时直接跳过。
    """
    if not _REMINDER_LOCK.acquire(blocking=False):
        return {'skipped': 'busy'}
    try:
        today = today or date.today()
        if settings is None:
            settings = _load_system_settings()
        return {
            'birthday': check_birthday_reminders(today=today, settings=settings),
            'age': check_age_reminders(today=today, settings=settings),
            'care_visit': check_care_visit_reminders(today=today),
        }
    finally:
        _REMINDER_LOCK.release()
