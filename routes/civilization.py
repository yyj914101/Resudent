# -*- coding: utf-8 -*-
"""routes/civilization.py — 089 文明实践站（civilization 新蓝图 + 公约固定表 + 软表活动记录）。

参照 088 pension 的「门面页 + 软表挂载门面」薄路由范式（ADR-027：固定菜单组 →
module_key → dynamic_table.code）与 083A party 的固定表 CRUD：
- 数据层 ADR-028 三分法：活动记录走软表 civilization_activity（m031 已预置元数据行，
  字段由首次上传引导确认生成，ADR-025 决策 3，零物理 DDL）；居民公约走固定小表
  civ_convention（m040 建表，「同一时刻仅一个现行」= 部分唯一索引 + 应用层换版
  同事务互斥双保险）。
- 本文件只做「参数提取 → 转调门面/引擎 → JSON / 渲染」：加密/指纹/字段推断全部在
  utils/roster_facade.py 与 utils/softtable_engine.py（零平行实现）；
- 两指标（年度场次 civilization_sessions / 年度人次 civilization_person_visits）
  唯一取数入口 MetricsEngine.query（utils/metrics.py 注册表），页面代理 /api/stats
  与统一统计入口 /api/stats/query、引擎直调三处同值；
- 权限走业务模块位 BLUEPRINT_MODULES['civilization'] + 视图命名关键字
  （list/add/edit/delete/upload/create/export）由 enforce_role_permissions 自动推断；
- 公约/活动附件走 092 module_attachment（module_key='civilization'），
  收口 utils/attachment_service.py，禁复制实现。
"""
import json
import os
import secrets

from flask import Blueprint, abort, jsonify, render_template, request, send_file, session

from models import CivConvention, db
from utils.decorators import login_required
from utils.helpers import json_response, log_operation, export_excel
from utils.metrics import MetricsEngine

civilization_bp = Blueprint('civilization', __name__)

# ================================================================== 门面页 + 指标代理

# 软表承载的文明实践活动记录（m031 预置行；字段由首次上传引导确认生成，ADR-025 决策 3）
CIV_ACTIVITY_CODE = 'civilization_activity'
CIV_PLAN_CODE = 'civilization_plan'
CIV_TEAM_CODE = 'civilization_team_roster'
CIV_VOLUNTEER_CODE = 'civilization_volunteers'

# 一页纸 v1.2 §1 活动记录 8 列规范列（引导文案；A-001~A-008 人工核对全确认，无待确认列）
CIV_CANONICAL_COLUMNS = ['活动日期', '活动主题', '活动类型', '参与人数',
                         '活动地点', '活动内容', '照片', '记录人']

CIV_ACTIVITY_CLEAN_HEADERS = [
    '活动日期', '活动主题', '活动类型', '参与人数',
    '活动地点', '参与人员', '活动内容', '活动效果', '备注', '来源文件',
]


@civilization_bp.route('/')
@login_required
def index():
    """门面页：年度场次/人次汇总卡 + 公约卡（现行版本 + 历史列表）+ 活动记录入口。"""
    from utils import roster_facade as facade
    table = facade.get_table('civilization', CIV_ACTIVITY_CODE)
    roster = {
        'code': CIV_ACTIVITY_CODE,
        'name': table.name if table else '文明实践活动记录',
        'built': bool(table and facade.is_built(table)),
    }
    return render_template('civilization/index.html', roster=roster,
                           canonical_columns=CIV_CANONICAL_COLUMNS)


@civilization_bp.route('/api/stats')
@login_required
def api_stats():
    """指标查询代理：唯一取数入口 MetricsEngine.query（页面/看板/引擎三处同值）。

    可选 year 查询参数（默认自然年口径由前端传入当前年份；不带 year = 全部年度）。
    """
    filters = {}
    year = (request.args.get('year') or '').strip()
    if year:
        filters['year'] = year
    try:
        sessions = MetricsEngine.query('civilization_sessions', filters=filters)
        person_visits = MetricsEngine.query('civilization_person_visits', filters=filters)
    except ValueError as exc:
        return json_response(False, str(exc)), 400
    return json_response(True, '', data={
        'sessions': {'total': sessions['total'], 'data': sessions['data'],
                     'buckets': sessions['buckets'], 'label': sessions['label']},
        'person_visits': {'total': person_visits['total'], 'data': person_visits['data'],
                          'buckets': person_visits['buckets'],
                          'label': person_visits['label']},
    })


# ================================================================== 居民公约（固定表 CRUD + 换版流）
# 唯一现行约束双保险：m040 部分唯一索引（DB 兜底）+ 本段换版同事务互斥（应用层）。

def _convention_to_dict(row):
    att = row.attachment_path or ''
    word_tpl_id = att[len('word_form:'):] if att.startswith('word_form:') else ''
    return {
        'id': row.id,
        'title': row.title or '',
        'content': row.content or '',
        'attachment_path': att,
        'word_template_id': word_tpl_id,
        'is_current': bool(row.is_current),
        'created_by': row.created_by or '',
        'created_at': row.created_at.strftime('%Y-%m-%d %H:%M') if row.created_at else '',
        'updated_at': row.updated_at.strftime('%Y-%m-%d %H:%M') if row.updated_at else '',
    }


def _convention_payload(payload):
    """表单载荷 → (title, content, attachment_path)；标题必填 ≤100 字（V-06）。"""
    title = (payload.get('title') or '').strip()
    if not title:
        return None, None, None, '请填写公约标题'
    if len(title) > 100:
        return None, None, None, '公约标题不能超过 100 字'
    content = (payload.get('content') or '').strip() or None
    attachment_path = (payload.get('attachment_path') or '').strip() or None
    if attachment_path and len(attachment_path) > 255:
        return None, None, None, '附件引用过长（上限 255 字符）'
    return title, content, attachment_path, None


@civilization_bp.route('/api/conventions', methods=['GET'])
@login_required
def api_conventions():
    """公约列表：current（现行，可 None）+ history（历史按创建时间倒序）。"""
    current = CivConvention.query.filter_by(is_current=True).first()
    history = (CivConvention.query.filter_by(is_current=False)
               .order_by(CivConvention.created_at.desc(), CivConvention.id.desc()).all())
    return json_response(True, '', data={
        'current': _convention_to_dict(current) if current else None,
        'history': [_convention_to_dict(row) for row in history],
    })


@civilization_bp.route('/api/conventions', methods=['POST'])
@login_required
def api_convention_create():
    """新增公约版本（换版流）：新版本置为现行，旧现行同事务自动置历史。

    顺序：先 UPDATE 降旧现行、后 INSERT 新现行（同一事务），任一语句违反
    uq_civ_convention_current 部分唯一索引即整体回滚（并发竞态被捕获）。
    """
    payload = request.get_json(silent=True) or {}
    title, content, attachment_path, err = _convention_payload(payload)
    if err:
        return json_response(False, err)
    CivConvention.query.filter(CivConvention.is_current.is_(True)).update(
        {'is_current': False}, synchronize_session=False)
    row = CivConvention(title=title, content=content,
                        attachment_path=attachment_path,
                        is_current=True, created_by=session.get('username', ''))
    db.session.add(row)
    db.session.commit()
    log_operation(session.get('username', ''), '文明实践', 'add',
                  '新增公约版本 #%s「%s」（旧现行已自动转历史）' % (row.id, title))
    return json_response(True, '已保存，新版本为现行', data=_convention_to_dict(row))


@civilization_bp.route('/api/conventions/<int:cid>', methods=['POST'])
@login_required
def api_convention_edit(cid):
    """编辑公约：仅现行版本可编辑；历史版本只读 → 403（任务书验收 2）。"""
    row = CivConvention.query.get(cid)
    if row is None:
        return json_response(False, '公约版本不存在'), 404
    if not row.is_current:
        return json_response(False, '历史版本只读，不可编辑'), 403
    payload = request.get_json(silent=True) or {}
    title, content, attachment_path, err = _convention_payload(payload)
    if err:
        return json_response(False, err)
    row.title = title
    row.content = content
    row.attachment_path = attachment_path
    db.session.commit()
    log_operation(session.get('username', ''), '文明实践', 'edit',
                  '编辑现行公约 #%s「%s」' % (row.id, title))
    return json_response(True, '已保存', data=_convention_to_dict(row))


@civilization_bp.route('/api/conventions/<int:cid>/delete', methods=['POST'])
@login_required
def api_convention_delete(cid):
    """删除公约版本：仅历史版本可删（清错行）；现行版本不可删，须先新增版本转历史。"""
    row = CivConvention.query.get(cid)
    if row is None:
        return json_response(False, '公约版本不存在'), 404
    if row.is_current:
        return json_response(False, '现行版本不可删除，请先新增版本将其转为历史'), 400
    db.session.delete(row)
    db.session.commit()
    log_operation(session.get('username', ''), '文明实践', 'delete',
                  '删除历史公约 #%s「%s」' % (cid, row.title))
    return json_response(True, '已删除')


# ================================================================== 089 软表挂载门面（薄路由，088 pension 同款）
# 业务判断全部收口在 utils/roster_facade.py；本段只做「参数提取 → 转调门面 → 包装」。

import config  # noqa: E402  （与 shop.py / pension.py 门面段同款：临时目录归属 config）

from utils import roster_facade as facade  # noqa: E402
from utils import softtable_engine as eng  # noqa: E402

from utils.roster_routes import register_roster_routes as _register_roster_routes  # noqa: E402
_register_roster_routes(civilization_bp, module_key='civilization', group_name='人口与台账',
                        log_module='文明实践', nav_module='civilization')


# ═══════════════════ 092 模板附件区（收口 utils/attachment_service，禁复制实现） ═══════════════════
# 公约附件与活动照片统一挂 module_key='civilization'；正文 Text 兜底 + 附件引用为增强。

from utils import attachment_service  # noqa: E402
from utils.attachment_service import attachment_api  # noqa: E402


from utils.attachment_service import register_attachment_routes as _register_attachment_routes  # noqa: E402
_register_attachment_routes(civilization_bp, 'civilization')


# ═══════════════════ 155 文明实践站扩展：Word 公约换版 + KV 单页批量抽取 + 活动图片相册 ═══════════════════

def _word_store():
    from utils.docx_form_engine import WordFormStore
    return WordFormStore(os.path.join(config.DATA_DIR, 'word_forms'))


def _album_store():
    from utils.album_store import AlbumStore
    return AlbumStore(config.DATA_DIR, config.Config.UPLOAD_FOLDER, 'civilization')


@civilization_bp.route('/api/overview', methods=['GET'])
@login_required
def api_overview():
    """门面页综合概览：返回挂载在 civilization 下的所有软表台账、Word 公文数及相册统计。"""
    from models import DynamicRecord, DynamicTable
    tables = (DynamicTable.query
              .filter_by(module_key='civilization')
              .order_by(DynamicTable.id.asc()).all())
    rosters = []
    for t in tables:
        cnt = DynamicRecord.query.filter_by(table_id=t.id).count()
        rosters.append({
            'code': t.code,
            'name': t.name,
            'built': bool(facade.is_built(t)),
            'row_count': cnt,
            'url': f'/civilization/roster/{t.code}/' if t.code == CIV_ACTIVITY_CODE else f'/dynatable/t/{t.code}',
        })
    docs = _word_store().list_templates(module_key='civilization')
    folders = _album_store().list_folders()
    photo_total = sum(len(f.get('photos', [])) for f in folders)
    return json_response(True, '', data={
        'rosters': rosters,
        'word_docs_count': len(docs),
        'album_folders_count': len(folders),
        'album_photos_count': photo_total,
    })


@civilization_bp.route('/api/conventions/upload-docx', methods=['POST'])
@login_required
def api_convention_upload_docx():
    """上传居民公约 .docx：存入 Word 通用引擎（module_key=civilization, category=convention）并换版为现行。"""
    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择居民公约 .docx 文件'), 400
    if not f.filename.lower().endswith('.docx'):
        return json_response(False, '居民公约仅支持 .docx 格式'), 400
    raw = f.read()
    if len(raw) > 10 * 1024 * 1024:
        return json_response(False, '文件大小超过 10MB 限制'), 400
    custom_title = (request.form.get('title') or '').strip()
    try:
        tpl = _word_store().create_template_from_docx(
            raw,
            filename=f.filename,
            title=custom_title or None,
            created_by=session.get('username', ''),
            module_key='civilization',
            category='convention',
        )
    except Exception as exc:
        return json_response(False, f'解析居民公约 .docx 失败：{exc}'), 400

    # 提取全部非空段落作为公约正文展示（保留 Word 引擎原件用于在线编辑与原位导出）
    paras = [
        (b.get('text') or '').strip()
        for b in tpl.get('blocks', [])
        if b.get('type') == 'paragraph' and (b.get('text') or '').strip()
    ]
    title = (custom_title or tpl.get('title') or os.path.splitext(f.filename)[0])[:100]
    content = '\n'.join(paras) if paras else None

    CivConvention.query.filter(CivConvention.is_current.is_(True)).update(
        {'is_current': False}, synchronize_session=False)
    row = CivConvention(
        title=title,
        content=content,
        attachment_path='word_form:' + tpl['id'],
        is_current=True,
        created_by=session.get('username', ''),
    )
    db.session.add(row)
    db.session.commit()
    log_operation(session.get('username', ''), '文明实践', 'add',
                  '上传居民公约 Word 版本 #%s「%s」' % (row.id, title))
    return json_response(True, '已上传新版居民公约 .docx 并设为现行', data=_convention_to_dict(row))


@civilization_bp.route('/api/activities/kv-preview', methods=['POST'])
@login_required
def api_activities_kv_preview():
    """预览批量上传的单页 KV 活动记录（支持多选 .xlsx 或 .zip 压缩包）。"""
    from utils.kv_sheet_extractor import extract_kv_batch
    uploads = request.files.getlist('files') or ([request.files['file']] if 'file' in request.files else [])
    pairs = []
    for f in uploads:
        if f and f.filename:
            pairs.append((f.filename, f.read()))
    if not pairs:
        return json_response(False, '请选择至少一个 .xlsx 或 .zip 文件'), 400
    res = extract_kv_batch(pairs, domain='civilization')
    return json_response(True, '', data={
        'headers': res['headers'],
        'rows': res['rows'],
        'skipped': res['skipped'],
        'total_files': res['total_files'],
        'matched_count': len(res['rows']),
    })


@civilization_bp.route('/api/activities/kv-import', methods=['POST'])
@login_required
def api_activities_kv_import():
    """将单页 KV 活动记录批量写入软表 civilization_activity（未建表则自动建表）。"""
    from utils.kv_sheet_extractor import extract_kv_batch

    if request.is_json:
        payload = request.get_json(silent=True) or {}
        headers = payload.get('headers') or []
        rows = payload.get('rows') or []
        skipped = payload.get('skipped') or []
    else:
        uploads = request.files.getlist('files') or ([request.files['file']] if 'file' in request.files else [])
        pairs = [(f.filename, f.read()) for f in uploads if f and f.filename]
        if not pairs:
            return json_response(False, '请选择至少一个 .xlsx 或 .zip 文件'), 400
        res = extract_kv_batch(pairs, domain='civilization')
        headers, rows, skipped = res['headers'], res['rows'], res['skipped']

    if not headers or not rows:
        return json_response(False, '未抽取到可导入的活动记录行'), 400

    operator = session.get('username', '')
    table = facade.get_table('civilization', CIV_ACTIVITY_CODE)
    if table is None or not facade.is_built(table):
        # 首次导入：自动用规范列 + 抽取列初始化 civilization_activity 软表字段
        merged_headers = list(CIV_CANONICAL_COLUMNS)
        for h in headers:
            if h not in merged_headers:
                merged_headers.append(h)
        suggested = eng.suggest_fields(merged_headers, [])
        table = facade.create_table(
            module_key='civilization',
            code=CIV_ACTIVITY_CODE,
            name=(table.name if table else '文明实践活动记录'),
            group_name='人口与台账',
            fields=suggested,
            created_by=operator,
        )

    table = _heal_polluted_activity_schema(table, operator=operator)
    specs = facade.field_specs(table)
    matched_map = facade.match_append_headers(specs, headers)
    projected = facade.project_rows_by_map(specs, headers, rows, matched_map)
    report = facade.import_records(table, specs, projected, skip_error_rows=True, created_by=operator)
    imported = int(report.get('imported', len(projected))) if isinstance(report, dict) else len(projected)
    log_operation(operator, '文明实践', 'add',
                  'KV 单页表批量抽取导入活动记录 %d 条（跳过 %d 份）' % (imported, len(skipped)))
    return json_response(True, f'已成功批量导入 {imported} 条活动记录', data={
        'imported': imported,
        'skipped': skipped,
        'table_code': CIV_ACTIVITY_CODE,
    })


def _normalize_row_by_label(specs, row):
    """将软表内部字段 code 映射为「显示名 → 值」字典，同时保留 id。"""
    out = {'id': row.get('id')}
    for sp in specs:
        label = (sp.get('display_name') or sp.get('name') or sp.get('code') or '').strip()
        if label:
            out[label] = row.get(sp['code'], '')
    return out


def _pick_first(mapping, keys):
    for k in keys:
        v = mapping.get(k)
        if v not in (None, ''):
            return str(v).strip()
    return ''


def _heal_polluted_activity_schema(table, operator=''):
    """自愈清理历史误导造成的超宽脏字段表（如 154 列），无损迁回 10 列规范结构。"""
    if table is None or not facade.is_built(table):
        return table
    specs = facade.field_specs(table)
    if len(specs) <= 20:
        return table
    from models import DynamicField, DynamicRecord
    _, all_raw = _list_all_rows(table)
    preserved = []
    for raw in all_raw:
        m = _normalize_row_by_label(specs, raw)
        row_vals = [
            _pick_first(m, ('活动日期', '活动时间', '开展时间', '时间')),
            _pick_first(m, ('活动主题', '活动名称', '主题')),
            _pick_first(m, ('活动类型', '类型')),
            _pick_first(m, ('参与人数', '人数')),
            _pick_first(m, ('活动地点', '地点', '开展地点')),
            _pick_first(m, ('参与人员', '参加人员', '参与对象', '记录人')),
            _pick_first(m, ('活动内容', '内容', '活动简要内容')),
            _pick_first(m, ('活动效果', '成效', '效果')),
            _pick_first(m, ('备注',)),
            _pick_first(m, ('来源文件',)),
        ]
        if any(row_vals):
            preserved.append(row_vals)
    DynamicRecord.query.filter_by(table_id=table.id).delete(synchronize_session=False)
    DynamicField.query.filter_by(table_id=table.id).delete(synchronize_session=False)
    db.session.commit()
    suggested = eng.suggest_fields(CIV_ACTIVITY_CLEAN_HEADERS, [])
    for idx, fdef in enumerate(suggested, 1):
        db.session.add(DynamicField(
            table_id=table.id,
            code=fdef['code'],
            display_name=fdef.get('display_name') or fdef.get('name') or fdef['code'],
            data_type=fdef.get('data_type', 'text'),
            sensitivity=fdef.get('sensitivity', 'none'),
            is_required=bool(fdef.get('is_required', False)),
            sort_order=idx,
        ))
    db.session.commit()
    if preserved:
        new_specs = facade.field_specs(table)
        cmap = facade.match_append_headers(new_specs, CIV_ACTIVITY_CLEAN_HEADERS)
        proj = facade.project_rows_by_map(new_specs, CIV_ACTIVITY_CLEAN_HEADERS, preserved, cmap)
        facade.import_records(table, new_specs, proj, skip_error_rows=True, created_by=operator)
    return table


@civilization_bp.route('/api/activities/rows', methods=['GET'])
@login_required
def api_activities_rows():
    """内联活动记录台账取数（直接渲染原型 Tab 1 活动记录表，并自动自愈 154 列脏结构）。"""
    table = facade.get_table('civilization', CIV_ACTIVITY_CODE)
    if table is None or not facade.is_built(table):
        return json_response(True, '', data={'built': False, 'rows': [], 'total': 0})
    table = _heal_polluted_activity_schema(table, operator=session.get('username', ''))
    specs = facade.field_specs(table)
    res = facade.list_rows(table, page=1, limit=200)
    rows = []
    for raw in res.get('data', []):
        m = _normalize_row_by_label(specs, raw)
        rows.append({
            'id': raw.get('id'),
            'date': _pick_first(m, ('活动日期', '活动时间', '开展时间', '时间')),
            'theme': _pick_first(m, ('活动主题', '活动名称', '主题')),
            'type': _pick_first(m, ('活动类型', '类型')),
            'place': _pick_first(m, ('活动地点', '地点', '开展地点')),
            'people': _pick_first(m, ('参与人员', '参加人员', '参与对象', '记录人')),
            'participants': _pick_first(m, ('参与人数', '人数')),
            'content': _pick_first(m, ('活动内容', '内容', '活动简要内容')),
            'effect': _pick_first(m, ('活动效果', '成效', '效果')),
            'source': _pick_first(m, ('来源文件',)) or '台账记录',
        })
    return json_response(True, '', data={
        'built': True,
        'rows': rows,
        'total': res.get('total', len(rows)),
    })


@civilization_bp.route('/api/activities/save', methods=['POST'])
@login_required
def api_activities_save():
    """内联手工登记 / 编辑单条活动记录（原型 Tab 1 弹窗直接落库 civilization_activity）。"""
    payload = request.get_json(silent=True) or {}
    theme = (payload.get('theme') or '').strip()
    if not theme:
        return json_response(False, '请填写活动主题'), 400
    operator = session.get('username', '')
    table = facade.get_table('civilization', CIV_ACTIVITY_CODE)
    if table is None or not facade.is_built(table):
        merged = list(CIV_CANONICAL_COLUMNS)
        if '参与人员' not in merged:
            merged.append('参与人员')
        suggested = eng.suggest_fields(merged, [])
        table = facade.create_table(
            module_key='civilization',
            code=CIV_ACTIVITY_CODE,
            name=(table.name if table else '文明实践活动记录'),
            group_name='人口与台账',
            fields=suggested,
            created_by=operator,
        )
    specs = facade.field_specs(table)
    label_to_code = {
        (sp.get('display_name') or sp.get('name') or '').strip(): sp['code']
        for sp in specs
    }
    values = {}
    field_candidates = [
        (('活动日期', '活动时间', '时间'), (payload.get('date') or '').strip()),
        (('活动主题', '活动名称', '主题'), theme),
        (('活动地点', '地点'), (payload.get('place') or '').strip()),
        (('参与人员', '参加人员', '记录人'), (payload.get('people') or '').strip()),
        (('参与人数', '人数'), (payload.get('participants') or '').strip()),
        (('活动类型', '类型'), (payload.get('type') or '').strip()),
        (('活动内容', '内容'), (payload.get('content') or '').strip()),
        (('活动效果', '成效', '效果'), (payload.get('effect') or '').strip()),
    ]
    for labels, val in field_candidates:
        for lb in labels:
            if lb in label_to_code:
                if val or payload.get('id'):
                    values[label_to_code[lb]] = val
                break
    rid = payload.get('id')
    rid = int(rid) if rid not in (None, '', 0, '0') else None
    try:
        saved = facade.save_row(table, rid, values, created_by=operator)
    except eng.SoftTableError as exc:
        return json_response(False, str(exc)), 400
    log_operation(operator, '文明实践', 'edit' if rid else 'add',
                  '%s活动记录「%s」' % ('编辑' if rid else '手工登记', theme))
    return json_response(True, '已保存活动记录', data={'id': saved.get('id')})


def _ensure_builtin_soft_table(code, name, headers, operator=''):
    table = facade.get_table('civilization', code)
    if table is None or not facade.is_built(table):
        suggested = eng.suggest_fields(headers, [])
        table = facade.create_table(
            module_key='civilization',
            code=code,
            name=(table.name if table else name),
            group_name='人口与台账',
            fields=suggested,
            created_by=operator,
        )
    return table


def _clear_soft_table_rows(table):
    from models import DynamicRecord
    if table is None:
        return 0
    deleted = DynamicRecord.query.filter_by(table_id=table.id).delete(synchronize_session=False)
    db.session.commit()
    return int(deleted or 0)


def _list_all_rows(table):
    """拉取软表全部脱敏行（不截断在 200 行，避免大花名册漏人）。"""
    specs = facade.field_specs(table)
    out = []
    page = 1
    while True:
        res = facade.list_rows(table, page=page, limit=200)
        batch = res.get('data', [])
        out.extend(batch)
        if len(batch) < 200 or len(out) >= res.get('total', 0):
            break
        page += 1
    return specs, out


@civilization_bp.route('/api/activities/<int:rid>/delete', methods=['POST'])
@login_required
def api_activity_delete(rid):
    """删除单条活动记录。"""
    from models import DynamicRecord
    table = facade.get_table('civilization', CIV_ACTIVITY_CODE)
    if table is None:
        return json_response(False, '活动记录台账不存在'), 404
    rec = DynamicRecord.query.filter_by(id=rid, table_id=table.id).first()
    if rec is None:
        return json_response(False, '活动记录不存在'), 404
    db.session.delete(rec)
    db.session.commit()
    log_operation(session.get('username', ''), '文明实践', 'delete', f'删除活动记录 #{rid}')
    return json_response(True, '已删除活动记录')


@civilization_bp.route('/api/activities/clear', methods=['POST'])
@login_required
def api_activities_clear():
    """清空活动记录台账（方便清掉误导数据后重新导入）。"""
    table = facade.get_table('civilization', CIV_ACTIVITY_CODE)
    deleted = _clear_soft_table_rows(table)
    _heal_polluted_activity_schema(table, operator=session.get('username', ''))
    log_operation(session.get('username', ''), '文明实践', 'delete', f'清空活动记录台账（共 {deleted} 条）')
    return json_response(True, f'已清空活动记录台账（共 {deleted} 条）', data={'deleted': deleted})


@civilization_bp.route('/api/plans/rows', methods=['GET'])
@login_required
def api_plans_rows():
    """内联年度计划清单取数（优先读专属 civilization_plan，兼容存量含「计划」软表）。"""
    from models import DynamicTable
    tables = (DynamicTable.query
              .filter_by(module_key='civilization')
              .order_by(DynamicTable.id.asc()).all())
    plan_tables = [
        t for t in tables
        if facade.is_built(t) and (t.code == CIV_PLAN_CODE or '计划' in (t.name or ''))
    ]
    rows = []
    for t in plan_tables:
        specs, all_raw = _list_all_rows(t)
        for raw in all_raw:
            m = _normalize_row_by_label(specs, raw)
            rows.append({
                'table_name': t.name,
                'month': _pick_first(m, ('月度主题', '月份', '分节', '阶段')) or t.name,
                'date': _pick_first(m, ('计划时间', '时间', '活动日期', '日期')),
                'place': _pick_first(m, ('地点', '活动地点')),
                'content': _pick_first(m, ('活动主题及内容', '活动内容', '活动主题', '内容')),
                'type': _pick_first(m, ('活动类型', '类型', '分类')),
            })
    return json_response(True, '', data={
        'rows': rows,
        'total': len(rows),
        'tables': [{'code': t.code, 'name': t.name} for t in plan_tables],
    })


@civilization_bp.route('/api/plans/import', methods=['POST'])
@login_required
def api_plans_import():
    """站内直导年度计划清单 .xlsx（自动识别公示版与月度分节，写入 civilization_plan，不冒顶部杂胶囊）。"""
    from utils.kv_sheet_extractor import PLAN_CANONICAL_HEADERS, extract_civilization_plan
    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择计划清单 .xlsx 文件'), 400
    if not f.filename.lower().endswith('.xlsx'):
        return json_response(False, '计划清单仅支持 .xlsx 格式'), 400
    try:
        parsed = extract_civilization_plan(f.read())
    except Exception as exc:
        return json_response(False, f'解析计划清单失败：{exc}'), 400
    if not parsed['rows']:
        return json_response(False, '未在文件中识别到有效的活动计划行'), 400

    operator = session.get('username', '')
    table = _ensure_builtin_soft_table(CIV_PLAN_CODE, '文明实践年度计划清单', PLAN_CANONICAL_HEADERS, operator)
    _clear_soft_table_rows(table)
    specs = facade.field_specs(table)
    matched_map = facade.match_append_headers(specs, parsed['headers'])
    projected = facade.project_rows_by_map(specs, parsed['headers'], parsed['rows'], matched_map)
    try:
        facade.import_records(table, specs, projected, skip_error_rows=True, created_by=operator)
    except eng.SoftTableError as exc:
        return json_response(False, str(exc)), 400
    log_operation(operator, '文明实践', 'add',
                  f"直导年度计划清单（{parsed['sheet_name']}，共 {len(projected)} 项）")
    return json_response(True, f"已成功导入年度计划清单 {len(projected)} 项（来源 Sheet：{parsed['sheet_name']}）", data={
        'imported': len(projected),
        'sheet_name': parsed['sheet_name'],
    })


@civilization_bp.route('/api/plans/clear', methods=['POST'])
@login_required
def api_plans_clear():
    """清空年度计划清单。"""
    from models import DynamicTable
    tables = DynamicTable.query.filter_by(module_key='civilization').all()
    deleted = 0
    for t in tables:
        if t.code == CIV_PLAN_CODE or '计划' in (t.name or ''):
            deleted += _clear_soft_table_rows(t)
    log_operation(session.get('username', ''), '文明实践', 'delete', f'清空年度计划清单（共 {deleted} 项）')
    return json_response(True, f'已清空年度计划清单（共 {deleted} 项）', data={'deleted': deleted})


def _looks_like_roster_table(specs):
    labels = {(sp.get('display_name') or sp.get('name') or '').strip() for sp in specs}
    return '姓名' in labels and bool(labels & {'个人特长', '从事行业', '居住地', '政治面貌', '整治面貌'})


@civilization_bp.route('/api/teams/rows', methods=['GET'])
@login_required
def api_teams_rows():
    """内联队伍花名册与志愿者报名表取数（R12 自动脱敏，支持专属多 Sheet 合并表 + 兼容存量 Sheet1 软表）。"""
    from models import DynamicTable
    tables = (DynamicTable.query
              .filter_by(module_key='civilization')
              .order_by(DynamicTable.id.asc()).all())
    team_members = []
    volunteers = []
    team_count_map = {}
    team_order = []

    for t in tables:
        if t.code in (CIV_ACTIVITY_CODE, CIV_PLAN_CODE) or not facade.is_built(t):
            continue
        name = t.name or ''
        gname = t.group_name or ''
        specs, all_raw = _list_all_rows(t)

        if t.code == CIV_TEAM_CODE:
            target = 'team'
        elif t.code == CIV_VOLUNTEER_CODE:
            target = 'volunteer'
        elif ('志愿者报名' in name) or ('报名登记' in name) or ('志愿者报名' in gname) or ('报名登记' in gname):
            target = 'volunteer'
        elif any(k in (name + gname) for k in ('花名册', '队伍', '领导小组', '专家', '五老', '宣讲', '文艺')):
            target = 'team'
        elif _looks_like_roster_table(specs):
            # 兼容用户此前通过软表 V2 上传的 Sheet1（列指纹命中人员名册）
            target = 'volunteer'
        else:
            continue

        fallback_team = '报名登记表' if target == 'volunteer' else (name.split('·')[-1].split('-')[-1].strip() or name)
        for raw in all_raw:
            m = _normalize_row_by_label(specs, raw)
            person_name = _pick_first(m, ('姓名', '名称'))
            if not person_name:
                continue
            row_team = _pick_first(m, ('所属队伍', '队伍', '分组')) or fallback_team
            item = {
                'team': row_team,
                'name': person_name,
                'gender': _pick_first(m, ('性别',)),
                'age': _pick_first(m, ('年龄',)),
                'edu': _pick_first(m, ('文化程度', '文化 程度', '学历')),
                'id_card': _pick_first(m, ('身份证号', '身份证号码')),
                'phone': _pick_first(m, ('联系电话', '手机号码', '电话')),
                'addr': _pick_first(m, ('居住地', '现居住址', '家庭地址', '住址')),
                'politics': _pick_first(m, ('政治面貌', '整治面貌')),
                'job': _pick_first(m, ('从事行业', '职业', '职务')),
                'skill': _pick_first(m, ('个人特长', '特长', '备注')),
            }
            if target == 'volunteer':
                volunteers.append(item)
            else:
                team_members.append(item)
                if row_team not in team_count_map:
                    team_count_map[row_team] = 0
                    team_order.append(row_team)
                team_count_map[row_team] += 1

    team_counts = [{'name': k, 'count': team_count_map[k]} for k in team_order]
    return json_response(True, '', data={
        'team_counts': team_counts,
        'team_members': team_members,
        'volunteers': volunteers,
        'team_total': len(team_members),
        'volunteer_total': len(volunteers),
    })


@civilization_bp.route('/api/teams/import', methods=['POST'])
@login_required
def api_teams_import():
    """站内直导实践队伍花名册（多 Sheet 自动合并 7 支队伍）或志愿者报名登记表 .xlsx。"""
    from utils.kv_sheet_extractor import ROSTER_CANONICAL_HEADERS, extract_multi_sheet_roster
    kind = (request.form.get('kind') or request.args.get('kind') or 'team').strip().lower()
    if kind not in ('team', 'volunteer'):
        return json_response(False, '非法的名册类型'), 400
    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择 .xlsx 花名册文件'), 400
    if not f.filename.lower().endswith('.xlsx'):
        return json_response(False, '仅支持 .xlsx 格式'), 400
    try:
        default_team = '报名登记表' if kind == 'volunteer' else '实践队伍'
        parsed = extract_multi_sheet_roster(f.read(), default_team=default_team)
    except Exception as exc:
        return json_response(False, f'解析花名册失败：{exc}'), 400
    if not parsed['rows']:
        return json_response(False, '未识别到有效人员记录（请确认表头包含「姓名」列）'), 400

    operator = session.get('username', '')
    code = CIV_VOLUNTEER_CODE if kind == 'volunteer' else CIV_TEAM_CODE
    tname = '志愿者报名登记表' if kind == 'volunteer' else '新时代文明实践站队伍花名册'
    table = _ensure_builtin_soft_table(code, tname, ROSTER_CANONICAL_HEADERS, operator)
    _clear_soft_table_rows(table)
    specs = facade.field_specs(table)
    matched_map = facade.match_append_headers(specs, parsed['headers'])
    projected = facade.project_rows_by_map(specs, parsed['headers'], parsed['rows'], matched_map)
    try:
        facade.import_records(table, specs, projected, skip_error_rows=True, created_by=operator)
    except eng.SoftTableError as exc:
        return json_response(False, str(exc)), 400
    sheets_desc = '、'.join(f"{s['sheet']}({s['count']})" for s in parsed['sheets'][:8])
    log_operation(operator, '文明实践', 'add',
                  f'直导{tname}共 {len(projected)} 人（{sheets_desc}）')
    return json_response(True, f'已成功导入{tname} {len(projected)} 人（{sheets_desc}）', data={
        'imported': len(projected),
        'sheets': parsed['sheets'],
    })


@civilization_bp.route('/api/teams/clear', methods=['POST'])
@login_required
def api_teams_clear():
    """清空实践队伍花名册或志愿者报名登记表（同时清理此前通过软表 V2 遗留的杂表如 Sheet1）。"""
    from models import DynamicField, DynamicRecord, DynamicTable
    payload = request.get_json(silent=True) or {}
    kind = (payload.get('kind') or 'team').strip().lower()
    if kind not in ('team', 'volunteer'):
        return json_response(False, '非法的名册类型'), 400

    target_code = CIV_VOLUNTEER_CODE if kind == 'volunteer' else CIV_TEAM_CODE
    deleted = 0
    tables = DynamicTable.query.filter_by(module_key='civilization').all()
    for t in tables:
        if t.code in (CIV_ACTIVITY_CODE, CIV_PLAN_CODE):
            continue
        if t.code == target_code:
            deleted += _clear_soft_table_rows(t)
        elif t.code not in (CIV_TEAM_CODE, CIV_VOLUNTEER_CODE):
            # 清理此前误通过通用软表 V2 导入的同类名册（含 Sheet1 残留胶囊）
            specs = facade.field_specs(t) if facade.is_built(t) else []
            name_all = (t.name or '') + (t.group_name or '')
            is_vol_legacy = ('志愿者报名' in name_all) or ('报名登记' in name_all) or (
                _looks_like_roster_table(specs) and not any(k in name_all for k in ('花名册', '队伍'))
            )
            is_team_legacy = (not is_vol_legacy) and any(k in name_all for k in ('花名册', '队伍', '领导小组', '专家', '五老', '宣讲', '文艺'))
            if (kind == 'volunteer' and is_vol_legacy) or (kind == 'team' and is_team_legacy):
                deleted += DynamicRecord.query.filter_by(table_id=t.id).delete(synchronize_session=False)
                DynamicField.query.filter_by(table_id=t.id).delete(synchronize_session=False)
                db.session.delete(t)
    db.session.commit()
    label = '志愿者报名登记表' if kind == 'volunteer' else '实践队伍花名册'
    log_operation(session.get('username', ''), '文明实践', 'delete', f'清空{label}（共 {deleted} 条）')
    return json_response(True, f'已清空{label}（共 {deleted} 条）', data={'deleted': deleted})


@civilization_bp.route('/api/albums/folders', methods=['GET'])
@login_required
def api_album_folders():
    return json_response(True, '', data={'folders': _album_store().list_folders()})


@civilization_bp.route('/api/albums/folders', methods=['POST'])
@login_required
def api_album_folder_create():
    payload = request.get_json(silent=True) or {}
    try:
        folder = _album_store().create_folder(
            name=payload.get('name', ''),
            activity_date=payload.get('activity_date', ''),
            created_by=session.get('username', ''),
        )
    except ValueError as exc:
        return json_response(False, str(exc)), 400
    log_operation(session.get('username', ''), '文明实践', 'add',
                  '新建活动相册文件夹「%s」' % folder['name'])
    return json_response(True, '已创建活动文件夹', data=folder)


@civilization_bp.route('/api/albums/folders/<folder_id>/rename', methods=['POST'])
@login_required
def api_album_folder_rename(folder_id):
    payload = request.get_json(silent=True) or {}
    try:
        folder = _album_store().rename_folder(
            folder_id,
            new_name=payload.get('name', ''),
            activity_date=payload.get('activity_date'),
        )
    except ValueError as exc:
        return json_response(False, str(exc)), 400
    return json_response(True, '已更新文件夹名称', data=folder)


@civilization_bp.route('/api/albums/folders/<folder_id>/delete', methods=['POST'])
@login_required
def api_album_folder_delete(folder_id):
    try:
        name = _album_store().delete_folder(folder_id)
    except ValueError as exc:
        return json_response(False, str(exc)), 400
    log_operation(session.get('username', ''), '文明实践', 'delete',
                  '删除活动相册文件夹「%s」' % name)
    return json_response(True, '已删除文件夹')


@civilization_bp.route('/api/albums/folders/<folder_id>/upload', methods=['POST'])
@login_required
def api_album_folder_upload(folder_id):
    files = request.files.getlist('files') or ([request.files['file']] if 'file' in request.files else [])
    if not files:
        return json_response(False, '请选择要上传的活动照片'), 400
    store = _album_store()
    uploaded = []
    errors = []
    operator = session.get('username', '')
    for f in files:
        if not f or not f.filename:
            continue
        try:
            photo = store.add_photo(folder_id, f.filename, f.read(), uploaded_by=operator)
            uploaded.append(photo)
        except ValueError as exc:
            errors.append(f'{f.filename}: {exc}')
    if not uploaded:
        return json_response(False, '；'.join(errors) or '上传失败'), 400
    log_operation(operator, '文明实践', 'add',
                  '向活动相册上传照片 %d 张' % len(uploaded))
    return json_response(True, f'已上传 {len(uploaded)} 张照片', data={
        'uploaded': uploaded,
        'errors': errors,
    })


@civilization_bp.route('/api/albums/photos/<photo_id>/download', methods=['GET'])
@login_required
def api_album_photo_download(photo_id):
    try:
        photo, abs_path = _album_store().resolve_photo(photo_id)
    except ValueError as exc:
        return json_response(False, str(exc)), 404
    return send_file(abs_path, mimetype=photo.get('mime', 'image/jpeg'),
                     download_name=photo.get('original_name', 'photo.jpg'))


@civilization_bp.route('/api/albums/photos/<photo_id>/delete', methods=['POST'])
@login_required
def api_album_photo_delete(photo_id):
    try:
        name = _album_store().delete_photo(photo_id)
    except ValueError as exc:
        return json_response(False, str(exc)), 400
    log_operation(session.get('username', ''), '文明实践', 'delete',
                  '删除活动照片「%s」' % name)
    return json_response(True, '已删除照片')
