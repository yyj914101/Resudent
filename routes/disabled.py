from flask import Blueprint, render_template, request, session, jsonify, send_file
from models import db, Disabled, DisabledServiceRecord
from utils.decorators import login_required
from utils.helpers import paginate_query, json_response, log_operation, export_excel
from utils.tag_backfill import sync_resident_tags
from utils.crypto import key_holder, sha256_hash
from utils.dict_enum import get_enum
from utils.sensitive_fields import make_sensitive_helpers
from utils.schema_ensure import ensure_columns
from datetime import datetime
import json
# 092 模板附件区：服务收口（三蓝图唯一真源，禁复制实现）
from utils import attachment_service
from utils.attachment_service import attachment_api

disabled_bp = Blueprint('disabled', __name__)

# R12 字段级加密管线（复用 utils.sensitive_fields，消除残疾人台账明文孤岛）
_DISABLED_SENS_FIELDS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
    'guardian_phone': ('guardian_phone_enc', 'guardian_phone_hash', None),
}
_decrypt, _set_enc, _clause = make_sensitive_helpers(Disabled, _DISABLED_SENS_FIELDS, key_holder)
from utils.masking import mask_id_card, mask_phone  # R12：列表/导出恒打码

# 163：残联导出的真实 36 列持证表头（《民政-字段清单-v2.txt》[石垭社区] 第 1 行表头）
DISABLED_REAL_36_HEADERS = [
    '姓名', '身份证号', '性别', '民族', '文化程度', '婚姻状况', '户口类型',
    '固话', '手机', '街道区划', '社区区划', '居住地地址', '户籍地地址',
    '监护人姓名', '监护人与残疾人关系', '监护人固话', '监护人手机',
    '残疾证号', '残疾类别', '残疾等级', '残疾详情',
    '有效期开始时间', '持证状态', '批准时间', '是否目测评定',
    '视力是否目测评定', '听力是否目测评定', '言语是否目测评定',
    '肢体是否目测评定', '智力是否目测评定', '精神是否目测评定',
    '注销时间', '注销原因', '最后操作类型', '最后操作时间', '初次发证时间',
]

# 163：20 个无损入 ext_data 的非加密扩展字段（固话/监护人固话单独走 R12 加密）
_DISABLED_EXT_HEADER_MAP = {
    '序号': 'serial_no',
    '婚姻状况': 'marital_status',
    '户口类型': 'hukou_type',
    '街道区划': 'street_area',
    '社区区划': 'community_area',
    '居住地地址': 'residence_address',
    '有效期开始时间': 'valid_start_date',
    '持证状态': 'cert_status',
    '批准时间': 'approve_date',
    '是否目测评定': 'is_visual_eval',
    '视力是否目测评定': 'eval_vision',
    '听力是否目测评定': 'eval_hearing',
    '言语是否目测评定': 'eval_speech',
    '肢体是否目测评定': 'eval_limb',
    '智力是否目测评定': 'eval_intel',
    '精神是否目测评定': 'eval_mental',
    '注销时间': 'cancel_date',
    '注销原因': 'cancel_reason',
    '最后操作类型': 'last_op_type',
    '最后操作时间': 'last_op_time',
    '初次发证时间': 'first_issue_date',
}


def _ensure_disabled_columns():
    try:
        ensure_columns('disabled_persons', {'ext_data': 'TEXT'})
    except Exception:
        pass


def _read_disabled_ext(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _write_disabled_ext(d):
    clean = {k: v for k, v in (d or {}).items() if v not in (None, '')}
    return json.dumps(clean, ensure_ascii=False) if clean else None


def _enc_ext_phone(val):
    s = (val or '').strip()
    if not s or not key_holder.is_initialized:
        return ''
    try:
        return key_holder.encrypt(s)
    except Exception:
        return ''


def _dec_ext_phone(enc):
    if not enc or not key_holder.is_initialized:
        return ''
    try:
        return str(key_holder.decrypt(enc) or '')
    except Exception:
        return ''


def _fmt_date_str(v):
    if v is None:
        return ''
    if hasattr(v, 'strftime'):
        return v.strftime('%Y-%m-%d')
    s = str(v).strip()
    if not s:
        return ''
    return s.split(' ')[0] if (' ' in s and len(s.split(' ')[0]) >= 8) else s


def _serialize_disabled(r, mask_sensitive=True):
    ext = _read_disabled_ext(getattr(r, 'ext_data', None))
    raw_id = _decrypt(r, 'id_card')
    raw_phone = _decrypt(r, 'phone')
    raw_gphone = _decrypt(r, 'guardian_phone')
    raw_landline = _dec_ext_phone(ext.get('landline_enc'))
    raw_glandline = _dec_ext_phone(ext.get('guardian_landline_enc'))

    row = {
        'id': r.id,
        'village_group': r.village_group or '',
        'name': r.name or '',
        'id_card': mask_id_card(raw_id) if mask_sensitive else raw_id,
        'gender': r.gender or '',
        'nation': r.nation or '',
        'education': r.education or '',
        'phone': mask_phone(raw_phone) if mask_sensitive else raw_phone,
        'landline': mask_phone(raw_landline) if mask_sensitive else raw_landline,
        'registered_address': r.registered_address or '',
        'guardian_name': r.guardian_name or '',
        'guardian_relation': r.guardian_relation or '',
        'guardian_phone': mask_phone(raw_gphone) if mask_sensitive else raw_gphone,
        'guardian_landline': mask_phone(raw_glandline) if mask_sensitive else raw_glandline,
        'cert_no': r.cert_no or '',
        'disability_type': r.disability_type or '',
        'disability_level': r.disability_level or '',
        'disability_detail': r.disability_detail or '',
        'subsidy_living': r.subsidy_living or 0,
        'subsidy_nursing': r.subsidy_nursing or 0,
        'status': getattr(r, 'status', '有效') or '有效',
    }
    for ek in _DISABLED_EXT_HEADER_MAP.values():
        row[ek] = ext.get(ek) or ''
    if not row['cert_status']:
        row['cert_status'] = '注销' if row['status'] == '失效' else '持证'
    return row


_SERVICE_SUMMARY_DEFAULTS = {
    'service_item': '', 'service_status': '', 'service_progress': '',
    'service_owner': '', 'service_date': '', 'service_count': 0,
}


def _service_fields(s):
    """单条服务记录展示字段：空值统一 ''，日期输出 ISO 文本。"""
    return {
        'service_item': s.service_item or '',
        'service_status': s.service_status or '',
        'service_progress': s.service_progress or '',
        'service_owner': s.service_owner or '',
        'service_date': s.service_date.strftime('%Y-%m-%d') if s.service_date else '',
    }


def _service_row(s):
    row = {'id': s.id}
    row.update(_service_fields(s))
    row['remark'] = s.remark or ''
    return row


def _empty_service_summary():
    return dict(_SERVICE_SUMMARY_DEFAULTS)


def _service_summary(disabled_ids):
    """一次批量查询：disabled_id -> 最近一条服务记录汇总 + 条数（避免 N+1）。

    最近一条 = service_date 最大、同日 id 最大；service_date 为 NULL 的排最后
    （NULL 不作为最近记录）。空值统一输出 ''。
    """
    summary = {did: _empty_service_summary() for did in disabled_ids}
    if not disabled_ids:
        return summary
    records = (DisabledServiceRecord.query
               .filter(DisabledServiceRecord.disabled_id.in_(disabled_ids))
               .order_by(DisabledServiceRecord.service_date.is_(None),
                         DisabledServiceRecord.service_date.desc(),
                         DisabledServiceRecord.id.desc())
               .all())
    for s in records:
        entry = summary.get(s.disabled_id)
        if entry is None:
            continue
        entry['service_count'] += 1
        if entry['service_count'] == 1:
            entry.update(_service_fields(s))
    return summary


def _service_records_query(did):
    return (DisabledServiceRecord.query
            .filter_by(disabled_id=did)
            .order_by(DisabledServiceRecord.service_date.is_(None),
                      DisabledServiceRecord.service_date.desc(),
                      DisabledServiceRecord.id.desc()))


def _disabled_filtered_query(args):
    name = args.get('name', '').strip()
    id_card = args.get('id_card', '').strip()
    village = args.get('village', '').strip()
    dtype = args.get('dtype', '').strip()
    dlevel = args.get('dlevel', '').strip()
    cert_status = args.get('cert_status', '').strip()
    service_item = args.get('service_item', '').strip()
    service_status = args.get('service_status', '').strip()

    query = Disabled.query.order_by(Disabled.id.desc())
    if name:
        query = query.filter(Disabled.name.like(f'%{name}%'))
    if id_card:
        query = query.filter(Disabled.id_card_hash == sha256_hash(id_card.strip().upper()))
    if village:
        query = query.filter(Disabled.village_group == village)
    if dtype:
        query = query.filter(Disabled.disability_type == dtype)
    if dlevel:
        query = query.filter(Disabled.disability_level == dlevel)
    if cert_status == '注销':
        query = query.filter(db.or_(
            Disabled.status == '失效',
            Disabled.ext_data.like('%"cert_status": "注销"%'),
        ))
    elif cert_status == '持证':
        query = query.filter(
            Disabled.status != '失效',
            db.or_(Disabled.ext_data.is_(None), ~Disabled.ext_data.like('%"cert_status": "注销"%')),
        )
    if service_item:
        query = query.filter(db.exists().where(
            DisabledServiceRecord.disabled_id == Disabled.id,
            DisabledServiceRecord.service_item == service_item))
    if service_status:
        query = query.filter(db.exists().where(
            DisabledServiceRecord.disabled_id == Disabled.id,
            DisabledServiceRecord.service_status == service_status))
    return query


@disabled_bp.route('/')
@login_required
def disabled_list():
    _ensure_disabled_columns()
    # 075 RC-06：副标题「村名 · 10 类民政对象 · 在册 N 人」
    from utils.agg_cache import get_civil_objects_count
    return render_template('disabled/list.html', civil_headcount=get_civil_objects_count())


@disabled_bp.route('/api/list')
@login_required
def api_list():
    _ensure_disabled_columns()
    page = max(request.args.get('page', 1, type=int), 1)
    limit = min(max(request.args.get('limit', 15, type=int), 1), 100)
    query = _disabled_filtered_query(request.args)

    items, total, pages = paginate_query(query, page, limit)
    if pages and page > pages:
        page = pages
        items, total, pages = paginate_query(query, page, limit)
    summaries = _service_summary([r.id for r in items])
    data = []
    for r in items:
        row = _serialize_disabled(r, mask_sensitive=True)
        row.update(summaries.get(r.id) or _empty_service_summary())
        data.append(row)
    return json_response(success=True, data={
        'data': data, 'total': total, 'pages': pages, 'page': page, 'limit': limit,
    })


@disabled_bp.route('/api/detail/<int:did>')
@login_required
def api_detail(did):
    _ensure_disabled_columns()
    r = Disabled.query.get(did)
    if not r:
        return json_response(False, '记录不存在')
    data = _serialize_disabled(r, mask_sensitive=False)
    data.update(_service_summary([did]).get(did) or _empty_service_summary())
    data['services'] = [_service_row(s) for s in _service_records_query(did).all()]
    # B13 权限口径：身份证类字段仅启动口令解锁后展示（与 dibao 详情一致）
    data['unlocked'] = key_holder.is_initialized
    return json_response(success=True, data=data)


@disabled_bp.route('/api/services/<int:did>')
@login_required
def api_services(did):
    if not Disabled.query.get(did):
        return json_response(False, '记录不存在')
    return json_response(True, '', [_service_row(s) for s in _service_records_query(did).all()])


@disabled_bp.route('/api/services/<int:did>/save', methods=['POST'])
@login_required
def api_service_save(did):
    if not Disabled.query.get(did):
        return json_response(False, '记录不存在')
    form = request.form if request.form else (request.json or {})
    sid = form.get('id')
    try:
        sid = int(sid) if sid not in (None, '') else None
    except (TypeError, ValueError):
        return json_response(False, '服务记录不合法')

    service_item = (form.get('service_item') or '').strip()
    service_status = (form.get('service_status') or '').strip() or '待受理'
    service_progress = (form.get('service_progress') or '').strip()
    service_owner = (form.get('service_owner') or '').strip()
    service_date_text = (form.get('service_date') or '').strip()
    remark = (form.get('remark') or '').strip()

    if service_item not in get_enum('残疾人服务事项'):
        return json_response(False, '服务事项不合法')
    if service_status not in get_enum('服务办理状态'):
        return json_response(False, '办理状态不合法')

    service_date = None
    if service_date_text:
        try:
            service_date = datetime.strptime(service_date_text, '%Y-%m-%d').date()
        except (TypeError, ValueError):
            return json_response(False, '服务日期格式不正确')

    if sid is not None:
        r = DisabledServiceRecord.query.filter_by(id=sid, disabled_id=did).first()
        if not r:
            return json_response(False, '服务记录不存在')
    else:
        r = DisabledServiceRecord(disabled_id=did)
        db.session.add(r)

    r.service_item = service_item
    r.service_status = service_status
    r.service_progress = service_progress
    r.service_owner = service_owner
    r.service_date = service_date
    r.remark = remark
    try:
        db.session.commit()
        log_operation(session.get('username', ''), '残疾人服务',
                      'edit' if sid is not None else 'add', f'{service_item} / {service_status}')
        return json_response(True, '保存成功')
    except Exception:
        db.session.rollback()
        return json_response(False, '保存失败')


@disabled_bp.route('/api/services/<int:did>/delete/<int:sid>', methods=['POST'])
@login_required
def api_service_delete(did, sid):
    r = DisabledServiceRecord.query.filter_by(id=sid, disabled_id=did).first()
    if not r:
        return json_response(False, '服务记录不存在')
    try:
        db.session.delete(r)
        db.session.commit()
        log_operation(session.get('username', ''), '残疾人服务', 'delete', f'删除服务记录 ID:{sid}')
        return json_response(True, '删除成功')
    except Exception:
        db.session.rollback()
        return json_response(False, '删除失败')


@disabled_bp.route('/api/save', methods=['POST'])
@login_required
def api_save():
    _ensure_disabled_columns()
    form = request.form if request.form else (request.json or {})
    raw_id = form.get('id')
    try:
        did = int(raw_id) if raw_id not in (None, '') else None
    except (TypeError, ValueError):
        did = None
    if did:
        r = Disabled.query.get(did)
        if not r:
            return json_response(False, '记录不存在')
    else:
        r = Disabled()

    fields = ['village_group', 'name', 'gender', 'nation', 'education',
              'registered_address', 'guardian_name', 'guardian_relation',
              'cert_no', 'disability_type', 'disability_level', 'disability_detail']
    for f in fields:
        setattr(r, f, str(form.get(f, '') or '').strip())
    # 敏感字段走字段级加密（R12，消除残疾人台账明文孤岛）
    for f in ['id_card', 'phone', 'guardian_phone']:
        _set_enc(r, f, str(form.get(f, '') or ''))
    try:
        r.subsidy_living = float(form.get('subsidy_living', 0) or 0)
    except Exception:
        r.subsidy_living = 0
    try:
        r.subsidy_nursing = float(form.get('subsidy_nursing', 0) or 0)
    except Exception:
        r.subsidy_nursing = 0

    # 163：保存 ext_data 扩展字段（含固话/监护人固话 R12 加密）
    ext = _read_disabled_ext(getattr(r, 'ext_data', None))
    for ek in _DISABLED_EXT_HEADER_MAP.values():
        if ek in form:
            ext[ek] = str(form.get(ek, '') or '').strip()
    if 'landline' in form:
        lv = str(form.get('landline', '') or '').strip()
        if lv:
            ext['landline_enc'] = _enc_ext_phone(lv)
        else:
            ext.pop('landline_enc', None)
    if 'guardian_landline' in form:
        glv = str(form.get('guardian_landline', '') or '').strip()
        if glv:
            ext['guardian_landline_enc'] = _enc_ext_phone(glv)
        else:
            ext.pop('guardian_landline_enc', None)
    r.ext_data = _write_disabled_ext(ext)

    if not did:
        db.session.add(r)
    try:
        # T16-2 事件驱动：保存时自动回填「残疾」标签（R3-E2，幂等）
        sync_resident_tags(r, 'disabled')
        db.session.commit()
        log_operation(session.get('username', ''), '残疾人管理', 'add' if not did else 'edit', f'保存: {r.name}')
        return json_response(True, '保存成功', data={'id': r.id})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'保存失败: {str(e)}')


@disabled_bp.route('/api/delete/<int:did>', methods=['POST'])
@login_required
def api_delete(did):
    r = Disabled.query.get(did)
    if not r:
        return json_response(False, '记录不存在')
    try:
        # 093 B-6：同一事务先清子表服务记录再删父记录，避免孤儿数据
        DisabledServiceRecord.query.filter_by(disabled_id=did).delete(synchronize_session=False)
        db.session.delete(r)
        db.session.commit()
        log_operation(session.get('username', ''), '残疾人管理', 'delete', f'删除 ID:{did}')
        return json_response(True, '删除成功')
    except Exception:
        db.session.rollback()
        return json_response(False, '删除失败')


@disabled_bp.route('/api/batch-delete', methods=['POST'])
@login_required
def api_batch_delete():
    payload = request.get_json(silent=True) or {}
    ids = [int(x) for x in (payload.get('ids') or []) if str(x).isdigit()]
    if not ids:
        return json_response(False, '请先勾选要删除的记录')
    try:
        DisabledServiceRecord.query.filter(DisabledServiceRecord.disabled_id.in_(ids)).delete(synchronize_session=False)
        deleted = Disabled.query.filter(Disabled.id.in_(ids)).delete(synchronize_session=False)
        db.session.commit()
        log_operation(session.get('username', ''), '残疾人管理', 'batch_delete', f'批量删除{deleted}条')
        return json_response(True, f'已删除 {deleted} 条记录', data={'deleted': deleted})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'批量删除失败: {e}')


@disabled_bp.route('/api/clear', methods=['POST'])
@login_required
def api_clear():
    try:
        DisabledServiceRecord.query.delete(synchronize_session=False)
        deleted = Disabled.query.delete(synchronize_session=False)
        from utils.domain_batch import clear_domain_batches
        clear_domain_batches('disabled')
        db.session.commit()
        log_operation(session.get('username', ''), '残疾人管理', 'clear', f'清空重导删除{deleted}条')
        return json_response(True, f'已清空 {deleted} 条残疾档案', data={'deleted': deleted})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'清空失败: {e}')


@disabled_bp.route('/api/template')
@login_required
def api_template():
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    import io
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '残疾持证导入模板'
    headers = list(DISABLED_REAL_36_HEADERS) + ['困难生活补贴', '重度护理补贴']
    ws.append(headers)
    for ci in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=ci)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill(start_color='1a73e8', end_color='1a73e8', fill_type='solid')
        ws.column_dimensions[get_column_letter(ci)].width = max(14, len(headers[ci - 1]) * 2 + 2)
    output = io.BytesIO()
    from utils.a4_print_setup import apply_workbook_a4_setup; apply_workbook_a4_setup(wb)
    wb.save(output)
    output.seek(0)
    log_operation(session.get('username', ''), '残疾人管理', 'template', '下载38列导入模板')
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='残疾人员导入模板.xlsx')


def _upsert_disabled_from_dict(raw_row, mode='append'):
    """163：同步导入与 A1 异步批导入共用的 36 字段统一落库函数（含补贴保护、ext_data 与居民标签回填）。"""
    from utils.header_aliases import build_header_index, normalize_yes_no
    headers = list((raw_row or {}).keys())
    vals = [raw_row[h] for h in headers]
    if not any(v is not None and str(v).strip() != '' for v in vals):
        return 'skipped'

    col = build_header_index(headers, domain='disabled')
    raw_by_trim = {(h or '').strip(): raw_row[h] for h in headers if (h or '').strip()}

    def raw_get(*names):
        for n in names:
            if n in raw_by_trim and raw_by_trim[n] is not None and str(raw_by_trim[n]).strip() != '':
                return raw_by_trim[n]
            idx = col.get(n)
            if idx is not None and vals[idx] is not None and str(vals[idx]).strip() != '':
                return vals[idx]
        return None

    def exact_get(*names):
        for n in names:
            if n in raw_by_trim and raw_by_trim[n] is not None and str(raw_by_trim[n]).strip() != '':
                return raw_by_trim[n]
        return None

    def gv(*names):
        v = raw_get(*names)
        return str(v).strip() if v is not None else ''

    name = gv('姓名')
    if not name:
        raise ValueError('姓名不能为空')
    id_card = gv('身份证号', '身份证')

    existing = None
    if id_card:
        existing = Disabled.query.filter_by(id_card_hash=sha256_hash(id_card.upper())).first()
    if existing and mode == 'append':
        return 'skipped'

    r = existing if (existing and mode == 'overwrite') else Disabled()
    if not existing or mode != 'overwrite':
        db.session.add(r)

    r.name = name
    _set_enc(r, 'id_card', id_card)
    if id_card and not r.resident_id:
        from models import Resident as _Res
        _m = _Res.query.filter_by(id_card_hash=sha256_hash(id_card.upper())).first()
        if _m:
            r.resident_id = _m.id

    # 优先用精确列，避免固话/居住地地址/街道区划反向覆盖手机/户籍地/所在组
    vg = str(exact_get('所在组', '所属所在组', '社区区划') or '').strip() or gv('所在组')
    r.village_group = vg or r.village_group
    r.gender = gv('性别') or r.gender
    r.nation = gv('民族') or r.nation
    r.education = gv('文化程度') or r.education

    phone_v = str(exact_get('手机', '手机号码', '手机号', '联系电话') or '').strip() or gv('手机')
    if phone_v:
        _set_enc(r, 'phone', phone_v)
    reg_addr = str(exact_get('户籍地地址', '户籍地址') or '').strip() or gv('户籍地地址')
    if reg_addr:
        r.registered_address = reg_addr

    r.guardian_name = gv('监护人姓名') or r.guardian_name
    r.guardian_relation = gv('监护人与残疾人关系', '监护关系') or r.guardian_relation
    gphone_v = str(exact_get('监护人手机', '监护人联系方式') or '').strip() or gv('监护人手机')
    if gphone_v:
        _set_enc(r, 'guardian_phone', gphone_v)

    r.cert_no = gv('残疾证号') or r.cert_no
    r.disability_type = gv('残疾类别') or r.disability_type
    r.disability_level = gv('残疾等级') or r.disability_level
    r.disability_detail = gv('残疾详情') or r.disability_detail

    # 163 补贴保护：仅当导入表包含补贴列且单元格非空时更新，否则保留原有金额（绝不在 overwrite 时清零）
    liv_raw = exact_get('困难生活补贴', '生活补贴')
    if liv_raw is not None:
        try:
            r.subsidy_living = float(str(liv_raw).strip())
        except Exception:
            pass
    elif r.subsidy_living is None:
        r.subsidy_living = 0

    nur_raw = exact_get('重度护理补贴', '护理补贴')
    if nur_raw is not None:
        try:
            r.subsidy_nursing = float(str(nur_raw).strip())
        except Exception:
            pass
    elif r.subsidy_nursing is None:
        r.subsidy_nursing = 0

    # 163：20 个非加密扩展字段 + 2 个 R12 加密固话无损落 ext_data
    ext = _read_disabled_ext(getattr(r, 'ext_data', None))
    for h_cn, ek in _DISABLED_EXT_HEADER_MAP.items():
        v_raw = exact_get(h_cn)
        if v_raw is not None:
            v_str = _fmt_date_str(v_raw) if ('时间' in h_cn or '日期' in h_cn) else str(v_raw).strip()
            if '是否' in h_cn:
                v_str = normalize_yes_no(v_str) or v_str
            if v_str:
                ext[ek] = v_str
    landline_v = str(exact_get('固话') or '').strip()
    if landline_v:
        enc_l = _enc_ext_phone(landline_v)
        if enc_l:
            ext['landline_enc'] = enc_l
    glandline_v = str(exact_get('监护人固话') or '').strip()
    if glandline_v:
        enc_gl = _enc_ext_phone(glandline_v)
        if enc_gl:
            ext['guardian_landline_enc'] = enc_gl
    r.ext_data = _write_disabled_ext(ext)

    sync_resident_tags(r, 'disabled')
    db.session.flush()
    return 'updated' if (existing and mode == 'overwrite') else 'inserted'


@disabled_bp.route('/api/import/sheets', methods=['POST'])
@login_required
def api_import_sheets():
    """185A：枚举残疾导入文件工作表，支持多 Sheet 精准勾选防全县数据误入。"""
    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择文件')
    try:
        from utils.spreadsheet_reader import list_spreadsheet_sheets
        sheets = list_spreadsheet_sheets(file.filename or 'upload.xlsx', file)
    except Exception as e:
        return json_response(False, '文件解析失败: ' + str(e))
    return json_response(True, '', data={'sheets': sheets})


@disabled_bp.route('/api/import', methods=['POST'])
@login_required
def api_import():
    from utils.decorators import check_crypto_unlocked
    locked = check_crypto_unlocked()
    if locked is not None:
        return locked
    _ensure_disabled_columns()
    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择文件')
    mode = request.form.get('mode', 'append')
    sheet_name = (request.form.get('sheet_name') or '').strip() or None
    notes = []   # 185：源表筛选/隐藏行提示，拼进回执

    try:
        from utils.spreadsheet_reader import read_spreadsheet_table
        headers_list, rows = read_spreadsheet_table(
            file.filename or 'upload.xlsx', file, sheet_name=sheet_name, notes=notes
        )
    except Exception as e:
        return json_response(False, '文件解析失败: ' + str(e))

    from utils.header_aliases import build_header_index
    col = build_header_index(headers_list, domain='disabled')
    if '姓名' not in col:
        return json_response(False, '缺少"姓名"列')

    imported = updated = skipped = 0
    errors = []
    for ri, row in enumerate(rows):
        if not row or all(c is None for c in row):
            continue
        row_dict = {headers_list[i]: (row[i] if i < len(row) else None)
                    for i in range(len(headers_list)) if headers_list[i]}
        try:
            res = _upsert_disabled_from_dict(row_dict, mode=mode)
            if res == 'inserted':
                imported += 1
            elif res == 'updated':
                updated += 1
            else:
                skipped += 1
        except Exception as e:
            db.session.rollback()
            errors.append(f'第{ri + 2}行: {str(e)}')

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        return json_response(False, '导入失败')

    msg = f'新增{imported}条'
    if updated:
        msg += f', 更新{updated}条'
    if skipped:
        msg += f', 跳过{skipped}条'
    if errors:
        msg += '<br>失败' + str(len(errors)) + '条:<br>' + '<br>'.join(errors[:10])
    if notes:
        msg += '<br>' + '<br>'.join(notes)
    log_operation(session.get('username', ''), '残疾人管理', 'import', msg)
    unknown_headers = _disabled_inspect_headers(headers_list, {}).get('unknown_headers') or []
    return json_response(success=len(errors) == 0, msg=msg, data={
        'imported': imported, 'updated': updated, 'skipped': skipped, 'errors': errors[:30],
        'notes': notes, 'unknown_headers': unknown_headers[:50],
    })


@disabled_bp.route('/api/export')
@login_required
def api_export():
    _ensure_disabled_columns()
    items = _disabled_filtered_query(request.args).all()
    headers = list(DISABLED_REAL_36_HEADERS) + [
        '困难生活补贴', '重度护理补贴', '服务事项', '办理状态', '办理进度', '责任人', '服务日期',
    ]
    summaries = _service_summary([r.id for r in items])
    rows = []
    for r in items:
        s = _serialize_disabled(r, mask_sensitive=True)
        svc = summaries.get(r.id) or _empty_service_summary()
        rows.append([
            s['name'], s['id_card'], s['gender'], s['nation'], s['education'],
            s['marital_status'], s['hukou_type'], s['landline'], s['phone'],
            s['street_area'], s['community_area'] or s['village_group'],
            s['residence_address'], s['registered_address'],
            s['guardian_name'], s['guardian_relation'], s['guardian_landline'], s['guardian_phone'],
            s['cert_no'], s['disability_type'], s['disability_level'], s['disability_detail'],
            s['valid_start_date'], s['cert_status'], s['approve_date'], s['is_visual_eval'],
            s['eval_vision'], s['eval_hearing'], s['eval_speech'],
            s['eval_limb'], s['eval_intel'], s['eval_mental'],
            s['cancel_date'], s['cancel_reason'], s['last_op_type'], s['last_op_time'], s['first_issue_date'],
            s['subsidy_living'], s['subsidy_nursing'],
            svc['service_item'], svc['service_status'], svc['service_progress'],
            svc['service_owner'], svc['service_date'],
        ])
    log_operation(session.get('username', ''), '残疾人管理', 'export', f'导出{len(rows)}条')
    return export_excel(headers, rows, '残疾人员数据.xlsx')


# ═══════════════════ 092 模板附件区（收口 utils/attachment_service，禁复制实现） ═══════════════════

from utils.attachment_service import register_attachment_routes as _register_attachment_routes  # noqa: E402
_register_attachment_routes(disabled_bp, 'disabled')

# ================================================================== 第三批-下：残疾人 A1 异步分批导入
from utils.domain_batch import register_domain_batch_routes as _register_domain_batch_routes  # noqa: E402


def _disabled_inspect_headers(headers, form):
    from utils.header_aliases import unknown_headers
    known = set(DISABLED_REAL_36_HEADERS) | set(_DISABLED_EXT_HEADER_MAP.keys()) | {
        '所在组', '所属所在组', '监护关系', '困难生活补贴', '生活补贴', '重度护理补贴', '护理补贴', '序号', '备注',
    }
    unknown = unknown_headers(headers, domain='disabled', extra_known=known)
    return {'unknown_headers': unknown}


def _disabled_batch_pre_run(batch, headers, ctx):
    _ensure_disabled_columns()


def _disabled_row_handler(raw_row, ctx):
    return _upsert_disabled_from_dict(raw_row, mode=(ctx.get('mode') or 'append'))


_register_domain_batch_routes(
    disabled_bp, domain='disabled', log_module='残疾人管理',
    pre_run=_disabled_batch_pre_run,
    row_handler=_disabled_row_handler,
    inspect_headers=_disabled_inspect_headers,
)
