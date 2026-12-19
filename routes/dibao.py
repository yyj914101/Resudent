import io
import json
import os
from flask import Blueprint, render_template, request, session, jsonify, send_file
from models import db, Dibao, Resident
from utils.decorators import login_required
from utils.helpers import paginate_query, json_response, log_operation, export_excel
from utils.tag_backfill import sync_resident_tags
from utils.crypto import key_holder, sha256_hash
from utils.sensitive_fields import make_sensitive_helpers
from datetime import datetime, date

dibao_bp = Blueprint('dibao', __name__)

# R12 字段级加密管线（复用 utils.sensitive_fields；P1-1 同类整改扩展：消除低保台账明文孤岛）
_DIBAO_SENS_FIELDS = {
    'household_id_card': ('household_id_card_enc', 'household_id_card_hash', None),
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'account_holder_id_card': ('account_holder_id_card_enc', 'account_holder_id_card_hash', None),
    'bank_card': ('bank_card_enc', 'bank_card_hash', None),
}
_dibao_decrypt, _dibao_set_enc, _dibao_clause = make_sensitive_helpers(
    Dibao, _DIBAO_SENS_FIELDS, key_holder)

# 162：真实低保《人员档案2025》30 个业务字段（表头第 2 行 · 36 列中的有效业务列）
DIBAO_REAL_30_HEADERS = [
    '家庭编号', '成员姓名', '性别', '身份证号', '年龄', '出生日期',
    '家庭关系', '户主姓名', '户主身份证', '开户人', '银行', '银行账号',
    '保障人口数', '保障金额', '申请类别', '分类施保', '分类施保金额',
    '民族', '联系电话', '健康状况', '文化程度', '个人月收入',
    '居住地址', '详细地址', '残疾等级', '残疾类型', '重病名称',
    '参保类型', '录入时间', '始发年月',
]
_DIBAO_EXT_PLAIN_KEYS = (
    'serial_no', 'family_code', 'gender', 'age', 'birth_date', 'sub_amount',
    'nation', 'education', 'monthly_income', 'disability_level',
    'serious_disease', 'insurance_type_ext',
)
_DIBAO_EXT_HEADER_MAP = {
    '序号': 'serial_no',
    '家庭编号': 'family_code',
    '性别': 'gender',
    '年龄': 'age',
    '出生日期': 'birth_date',
    '分类施保金额': 'sub_amount',
    '民族': 'nation',
    '文化程度': 'education',
    '个人月收入': 'monthly_income',
    '残疾等级': 'disability_level',
    '重病名称': 'serious_disease',
    '参保类型': 'insurance_type_ext',
}


def _ensure_dibao_columns():
    """162：幂等补列 ext_data，零破坏性迁移。"""
    from utils.schema_ensure import ensure_columns, table_columns
    if not table_columns('dibao'):
        db.create_all()
    ensure_columns('dibao', {'ext_data': 'TEXT'})


def _read_dibao_ext(raw):
    if not raw:
        return {}
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        return {}


def _write_dibao_ext(d):
    clean = {k: v for k, v in (d or {}).items() if v is not None and v != ''}
    return json.dumps(clean, ensure_ascii=False) if clean else None


def _enc_ext_phone(phone_raw):
    p = (phone_raw or '').strip()
    if not p or p in ('无', '空', '-', '--', '/', '暂无'):
        return ''
    if key_holder.is_initialized:
        try:
            return key_holder.encrypt(p)
        except Exception:
            return ''
    return ''


def _dec_ext_phone(ext):
    enc = (ext or {}).get('phone_enc') or ''
    if not enc or not key_holder.is_initialized:
        return ''
    try:
        return key_holder.decrypt(enc) or ''
    except Exception:
        return ''


def _dibao_filtered_query(args):
    name = args.get('name', '').strip()
    id_card = args.get('id_card', '').strip()
    dibao_type = args.get('dibao_type', '').strip()
    support_status = args.get('support_status', '').strip()

    query = Dibao.query.order_by(Dibao.id.desc())
    if name:
        query = query.filter(db.or_(Dibao.name.like(f'%{name}%'), Dibao.household_name.like(f'%{name}%')))
    if id_card:
        # P1-1 同类整改：身份证检索改走 sha256 等值（消除明文 LIKE）
        v = id_card.strip().upper()
        query = query.filter(db.or_(
            Dibao.id_card_hash == sha256_hash(v),
            Dibao.household_id_card_hash == sha256_hash(v),
        ))
    if dibao_type:
        # 179 P1（三.1.1）：兼容字典基础类（如「A类」）与实际业务复合值（如「城保A类」/「农村低保」），
        # 同时覆盖 dibao_type 与 sub_category，避免字典选项与实测导入值失配。
        like_pat = f'%{dibao_type}%'
        query = query.filter(db.or_(
            Dibao.dibao_type == dibao_type,
            Dibao.sub_category == dibao_type,
            Dibao.dibao_type.like(like_pat),
            Dibao.sub_category.like(like_pat),
        ))
    if support_status:
        query = query.filter(Dibao.support_status == support_status)
    return query


def _dibao_master_phone(r):
    """主档优先读取联系电话（保护 test_114 主档联动契约）；主档无电话时回退读 ext_data 加密电话。"""
    res = r.resident
    if res is None and r.id_card_hash:
        res = Resident.query.filter_by(id_card_hash=r.id_card_hash).first()
    if res is not None:
        if res.phone_enc and key_holder.is_initialized:
            try:
                p = key_holder.decrypt(res.phone_enc) or ''
                if p:
                    return p
            except Exception:
                pass
        if res.phone:
            return res.phone
    return _dec_ext_phone(_read_dibao_ext(r.ext_data))


def _serialize_dibao(r):
    """低保记录序列化（含 19 物理列 + 11 ext_data 扩展列；敏感字段走 R12 解密）。"""
    ext = _read_dibao_ext(r.ext_data)
    ext_out = {k: ext.get(k, '') for k in _DIBAO_EXT_PLAIN_KEYS}
    if not ext_out['age'] and r.age != '':
        ext_out['age'] = r.age
    return {
        'id': r.id, 'region': r.region or '',
        'phone': _dibao_master_phone(r),
        'household_name': r.household_name or '', 'household_id_card': _dibao_decrypt(r, 'household_id_card'),
        'name': r.name or '', 'id_card': _dibao_decrypt(r, 'id_card'),
        'is_head': r.is_head or '', 'relationship': r.relationship or '',
        'start_date': r.start_date.strftime('%Y-%m-%d') if r.start_date else '',
        'change_time': r.change_time.strftime('%Y-%m-%d') if r.change_time else '',
        'dibao_type': r.dibao_type or '', 'sub_category': r.sub_category or '',
        'beneficiary_count': r.beneficiary_count or 1,
        'household_amount': r.household_amount or 0,
        'payment_month': r.payment_month or '',
        'account_holder': r.account_holder or '',
        'account_holder_identity': r.account_holder_identity or '',
        'account_holder_id_card': _dibao_decrypt(r, 'account_holder_id_card'),
        'bank_card': _dibao_decrypt(r, 'bank_card'), 'bank_type': r.bank_type or '',
        'address': r.address or '', 'registered_address': r.registered_address or '',
        'health_status': r.health_status or '', 'disability_type': r.disability_type or '',
        'poverty_registered': r.poverty_registered or '',
        'is_deceased': r.is_deceased or '',
        'support_status': r.support_status or '已认定',
        'remark': r.remark or '',
        'ext_data': ext_out,
        **ext_out,
    }


@dibao_bp.route('/')
@login_required
def dibao_list():
    _ensure_dibao_columns()
    # 075 RC-06：副标题「村名 · 10 类民政对象 · 在册 N 人」，计数走 agg_cache 去重口径
    from utils.agg_cache import get_civil_objects_count
    return render_template('dibao/list.html', civil_headcount=get_civil_objects_count())

@dibao_bp.route('/api/list')
@login_required
def api_list():
    _ensure_dibao_columns()
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    query = _dibao_filtered_query(request.args)

    items, total, pages = paginate_query(query, page, limit)
    data = [_serialize_dibao(r) for r in items]
    return json_response(success=True, data={
        'data': data, 'total': total, 'pages': pages, 'page': page, 'limit': limit,
    })


@dibao_bp.route('/api/detail/<int:did>')
@login_required
def api_detail(did):
    """Get full detail of a dibao record."""
    r = Dibao.query.get(did)
    if not r:
        return json_response(False, '记录不存在')
    data = _serialize_dibao(r)
    # B13 权限口径：身份证类字段仅在启动口令解锁（key_holder 持钥）后展示，
    # 测试通道/锁定态由前端隐藏字段本体（非置空），unlocked 标志随详情下发。
    data['unlocked'] = key_holder.is_initialized
    return json_response(success=True, data=data)

@dibao_bp.route('/api/save', methods=['POST'])
@login_required
def api_save():
    _ensure_dibao_columns()
    form = request.form if request.form else (request.json or {})
    did = form.get('id', type=int)

    def parse_date(v):
        if not v: return None
        try: return datetime.strptime(v.strip(), '%Y-%m-%d').date()
        except Exception: return None

    if did:
        r = Dibao.query.get(did)
        if not r: return json_response(False, '记录不存在')
    else:
        r = Dibao()

    for f in ['region','household_name','name','is_head','relationship',
              'dibao_type','sub_category','payment_month','account_holder','account_holder_identity',
              'bank_type','address','registered_address',
              'health_status','disability_type','poverty_registered','is_deceased','remark',
              'support_status']:
        setattr(r, f, form.get(f, '').strip())
    # 敏感字段走字段级加密（P1-1 同类整改：消除低保台账明文孤岛）
    for f in ['household_id_card', 'id_card', 'account_holder_id_card', 'bank_card']:
        _dibao_set_enc(r, f, form.get(f, ''))
    _ic = (form.get('id_card') or '').strip()
    if _ic and not r.resident_id:
        _m = Resident.query.filter_by(id_card_hash=sha256_hash(_ic.upper())).first()
        if _m:
            r.resident_id = _m.id

    r.beneficiary_count = form.get('beneficiary_count', 1, type=int)
    r.household_amount = form.get('household_amount', 0, type=float)
    r.start_date = parse_date(form.get('start_date'))
    r.change_time = parse_date(form.get('change_time'))
    ext = _read_dibao_ext(r.ext_data)
    for ek in _DIBAO_EXT_PLAIN_KEYS:
        if ek in form:
            val = str(form.get(ek) or '').strip()
            if val:
                ext[ek] = val
            else:
                ext.pop(ek, None)
    if 'phone' in form:
        p_enc = _enc_ext_phone(form.get('phone'))
        if p_enc:
            ext['phone_enc'] = p_enc
        else:
            ext.pop('phone_enc', None)
    r.ext_data = _write_dibao_ext(ext)

    if not did: db.session.add(r)
    try:
        # T16-2 事件驱动：保存时自动回填「低保」标签（R3-E2，幂等）
        sync_resident_tags(r, 'dibao')
        db.session.commit()
        log_operation(session.get('username',''), '低保管理', 'add' if not did else 'edit', f'保存低保: {r.name}')
        return json_response(True, '保存成功', data={'id': r.id})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'保存失败: {str(e)}')

@dibao_bp.route('/api/delete/<int:did>', methods=['POST'])
@login_required
def api_delete(did):
    r = Dibao.query.get(did)
    if not r: return json_response(False, '记录不存在')
    try:
        db.session.delete(r); db.session.commit()
        log_operation(session.get('username',''), '低保管理', 'delete', f'删除低保 ID:{did}')
        return json_response(True, '删除成功')
    except Exception:
        db.session.rollback()
        return json_response(False, '删除失败')

@dibao_bp.route('/api/batch-delete', methods=['POST'])
@login_required
def api_batch_delete():
    """162：批量删除勾选的低保记录。"""
    payload = request.get_json(silent=True) or {}
    raw_ids = request.form.getlist('ids[]') or request.form.getlist('ids') or payload.get('ids') or []
    clean_ids = []
    for raw in raw_ids:
        try:
            clean_ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not clean_ids:
        return json_response(False, '请先勾选需要删除的记录')
    deleted = Dibao.query.filter(Dibao.id.in_(clean_ids)).delete(synchronize_session=False)
    db.session.commit()
    log_operation(session.get('username', ''), '低保管理', 'batch_delete', f'批量删除低保 {deleted} 条')
    return json_response(True, f'已批量删除 {deleted} 条低保记录', data={'deleted': deleted})


@dibao_bp.route('/api/clear', methods=['POST'])
@login_required
def api_clear():
    """162：清空低保台账以便重新导入。"""
    deleted = Dibao.query.delete(synchronize_session=False)
    from utils.domain_batch import clear_domain_batches
    clear_domain_batches('dibao')
    db.session.commit()
    log_operation(session.get('username', ''), '低保管理', 'clear', f'清空低保台账 {deleted} 条')
    return json_response(True, f'已清空低保台账 {deleted} 条', data={'deleted': deleted})


@dibao_bp.route('/api/template')
@login_required
def api_template():
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    import io
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '人员档案2025'
    headers = list(DIBAO_REAL_30_HEADERS)
    ws.append(headers)
    for ci in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=ci)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill(start_color='111827', end_color='111827', fill_type='solid')
        ws.column_dimensions[get_column_letter(ci)].width = max(12, len(headers[ci - 1]) * 2 + 2)
    output = io.BytesIO()
    from utils.a4_print_setup import apply_workbook_a4_setup; apply_workbook_a4_setup(wb)
    wb.save(output)
    output.seek(0)
    log_operation(session.get('username', ''), '低保管理', 'template', '下载低保30列真实业务模板')
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    as_attachment=True, download_name='低保导入模板.xlsx')

def _dibao_parse_date(v):
    if v is None or v == '':
        return None
    from datetime import date as dt_date, timedelta
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, dt_date):
        return v
    if isinstance(v, (int, float)) and v > 1:
        try:
            return (datetime(1899, 12, 30) + timedelta(days=int(v))).date()
        except Exception:
            pass
    s = str(v).strip().split(' ')[0]
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%Y年%m月%d日', '%Y-%m', '%Y/%m', '%Y.%m', '%Y年%m月', '%Y%m'):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    return None


def _upsert_dibao_from_dict(raw_row, mode='append'):
    """162：同步导入与 A1 异步批导入共用的 30 字段统一落库函数（含别名映射、ext_data 与居民标签回填）。"""
    from utils.header_aliases import build_header_index, normalize_yes_no
    headers = list((raw_row or {}).keys())
    vals = [raw_row[h] for h in headers]
    if not any(v is not None and str(v).strip() != '' for v in vals):
        return 'skipped'

    col = build_header_index(headers, domain='dibao')
    raw_by_trim = {(h or '').strip(): raw_row[h] for h in headers if (h or '').strip()}

    def raw_get(*names):
        for n in names:
            if n in raw_by_trim and raw_by_trim[n] is not None and str(raw_by_trim[n]).strip() != '':
                return raw_by_trim[n]
            idx = col.get(n)
            if idx is not None and vals[idx] is not None and str(vals[idx]).strip() != '':
                return vals[idx]
        return None

    def gv(*names):
        v = raw_get(*names)
        return str(v).strip() if v is not None else ''

    name = gv('成员姓名')
    if not name:
        raise ValueError('成员姓名不能为空')
    id_card = gv('成员身份证号', '身份证号')

    existing = None
    if id_card:
        existing = Dibao.query.filter_by(id_card_hash=sha256_hash(id_card.upper())).first()
    if existing and mode == 'append':
        return 'skipped'

    r = existing if (existing and mode == 'overwrite') else Dibao()
    if not existing or mode != 'overwrite':
        db.session.add(r)

    family_code = gv('家庭编号')
    region_val = gv('所属所在组', '所属地区')
    r.region = region_val if region_val and region_val != family_code else (r.region or family_code)
    r.household_name = gv('户主姓名') or r.household_name
    _dibao_set_enc(r, 'household_id_card', gv('户主身份证号', '户主身份证'))
    r.name = name
    _dibao_set_enc(r, 'id_card', id_card)
    if id_card and not r.resident_id:
        _m = Resident.query.filter_by(id_card_hash=sha256_hash(id_card.upper())).first()
        if _m:
            r.resident_id = _m.id

    rel = gv('与户主关系', '家庭关系')
    r.relationship = rel
    is_head_val = gv('是否户主')
    if not is_head_val and rel in ('户主', '本人', '户主本人'):
        is_head_val = '是'
    r.is_head = normalize_yes_no(is_head_val) or r.is_head or '否'

    r.start_date = _dibao_parse_date(raw_get('开始享受时间', '始发年月')) or r.start_date
    r.change_time = _dibao_parse_date(raw_get('变更时间', '录入时间')) or r.change_time
    r.dibao_type = gv('救助类别', '申请类别') or r.dibao_type
    r.sub_category = gv('救助细类', '分类施保') or r.sub_category
    try:
        r.beneficiary_count = int(float(gv('享受人口数', '保障人口数'))) if gv('享受人口数', '保障人口数') else (r.beneficiary_count or 1)
    except Exception:
        r.beneficiary_count = 1
    try:
        r.household_amount = float(gv('户救助金额', '保障金额')) if gv('户救助金额', '保障金额') else (r.household_amount or 0)
    except Exception:
        r.household_amount = 0

    pm = gv('发放月份')
    if pm and '-' in pm:
        parts = pm.split('-')
        if len(parts) >= 2:
            pm = parts[0] + '-' + parts[1].zfill(2)
    r.payment_month = pm or r.payment_month
    r.account_holder = gv('开户人') or r.account_holder
    r.account_holder_identity = gv('开户人身份') or r.account_holder_identity
    _dibao_set_enc(r, 'account_holder_id_card', gv('开户人身份证号'))
    _dibao_set_enc(r, 'bank_card', gv('银行账号'))
    r.bank_type = gv('开户银行种类', '银行') or r.bank_type
    r.address = gv('居住地址', '家庭地址') or r.address
    r.registered_address = gv('详细地址', '户籍地址') or r.registered_address
    r.health_status = gv('健康状况') or r.health_status
    r.disability_type = gv('残疾类型') or r.disability_type
    r.poverty_registered = normalize_yes_no(gv('建档立卡贫困对象')) or gv('建档立卡贫困对象') or r.poverty_registered
    r.is_deceased = normalize_yes_no(gv('是否死亡成员')) or r.is_deceased or '否'
    if gv('保障状态'):
        r.support_status = gv('保障状态')

    # 11 个真实业务扩展字段无损入 ext_data（联系电话走 R12 加密）
    ext = _read_dibao_ext(r.ext_data)
    for h_cn, ek in _DIBAO_EXT_HEADER_MAP.items():
        v_raw = raw_get(h_cn)
        if ek == 'birth_date' and v_raw is not None:
            bd = _dibao_parse_date(v_raw)
            v_str = bd.strftime('%Y-%m-%d') if bd else str(v_raw).strip()
        else:
            v_str = str(v_raw).strip() if v_raw is not None else ''
        if v_str:
            ext[ek] = v_str
    phone_val = gv('联系电话')
    if phone_val:
        p_enc = _enc_ext_phone(phone_val)
        if p_enc:
            ext['phone_enc'] = p_enc
    r.ext_data = _write_dibao_ext(ext)

    sync_resident_tags(r, 'dibao')
    db.session.flush()
    return 'updated' if (existing and mode == 'overwrite') else 'inserted'


@dibao_bp.route('/api/filter-options')
@login_required
def api_filter_options():
    """179 P1（三.1.1）：合并【字典管理·救助类别】与低保库中实际业务值（如「城保A类」），供筛选下拉联动。"""
    _ensure_dibao_columns()
    from utils.helpers import get_dict_items
    dict_items = []
    for d in (get_dict_items('救助类别') or []):
        v = (getattr(d, 'value', None) or getattr(d, 'label', None) or '').strip()
        if v:
            dict_items.append(v)
    db_types = [
        (row[0] or '').strip()
        for row in db.session.query(Dibao.dibao_type).distinct().all()
        if (row[0] or '').strip()
    ]
    db_subs = [
        (row[0] or '').strip()
        for row in db.session.query(Dibao.sub_category).distinct().all()
        if (row[0] or '').strip()
    ]
    merged = []
    seen = set()
    # 先列库内实际业务值（按字典序稳定），再补齐字典管理中尚未入库的类别，确保两边联动且不丢任何业务项
    for val in sorted(db_types) + sorted(db_subs) + dict_items:
        if val and val not in seen:
            seen.add(val)
            merged.append(val)
    return json_response(True, data={
        'dibao_types': merged,
        'dict_items': dict_items,
        'db_values': sorted(set(db_types + db_subs)),
    })


def _extract_dibao_sheets(filename, raw_bytes):
    """读取工作簿内所有工作表（支持 .xlsx/.xlsm/.xls/.csv），返回 [(sheet_name, headers_list, rows), ...]。"""
    from utils.spreadsheet_reader import (
        get_ext, _trim_trailing_empty, _detect_header_row_index, _pick_header, read_spreadsheet_table
    )
    from utils.header_aliases import clean_header_text
    ext = get_ext(filename or 'upload.xlsx')
    sheets_out = []

    if ext in ('.xlsx', '.xlsm'):
        from utils.spreadsheet_reader import (
            _load_openpyxl_safe, _scan_xlsx_hidden_row_nums, _sheet_part_path, iter_xlsx_visible_rows,
        )
        wb = _load_openpyxl_safe(raw_bytes, read_only=True, data_only=True)
        hidden_map = _scan_xlsx_hidden_row_nums(raw_bytes)
        try:
            for sn in wb.sheetnames[:30]:
                ws = wb[sn]
                non_empty = []
                for raw in iter_xlsx_visible_rows(ws, hidden_map.get(_sheet_part_path(ws)), skip_hidden=True):
                    trimmed = _trim_trailing_empty(raw)
                    if trimmed:
                        non_empty.append(trimmed)
                if not non_empty:
                    sheets_out.append((sn, [], []))
                    continue
                hdr_cells, data_start = _pick_header(non_empty, _detect_header_row_index(non_empty))
                headers = [clean_header_text('' if c is None else str(c)) for c in hdr_cells]
                while headers and not headers[-1]:
                    headers.pop()
                width = len(headers)
                rows = [r[:width] for r in non_empty[data_start:]] if width else []
                sheets_out.append((sn, headers, rows))
        finally:
            wb.close()
        return sheets_out

    if ext == '.xls':
        try:
            import xlrd
            wb = xlrd.open_workbook(file_contents=raw_bytes)
            for sn in wb.sheet_names()[:30]:
                ws = wb.sheet_by_name(sn)
                non_empty = []
                for rx in range(ws.nrows):
                    trimmed = _trim_trailing_empty(ws.row_values(rx))
                    if trimmed:
                        non_empty.append(trimmed)
                if not non_empty:
                    sheets_out.append((sn, [], []))
                    continue
                hdr_idx = _detect_header_row_index(non_empty)
                headers = [clean_header_text('' if c is None else str(c)) for c in non_empty[hdr_idx]]
                while headers and not headers[-1]:
                    headers.pop()
                width = len(headers)
                rows = [r[:width] for r in non_empty[hdr_idx + 1:]] if width else []
                sheets_out.append((sn, headers, rows))
            return sheets_out
        except Exception:
            pass

    headers_list, rows = read_spreadsheet_table(filename or 'upload.xlsx', io.BytesIO(raw_bytes))
    sheets_out.append((os.path.splitext(filename or 'Sheet1')[0] or 'Sheet1', headers_list, rows))
    return sheets_out


@dibao_bp.route('/api/import/sheets', methods=['POST'])
@login_required
def api_import_sheets():
    """179 P1（三.1.4）：预解析上传工作簿的所有 Sheet，返回各 Sheet 名称、数据行数与是否包含「成员姓名」列。"""
    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择文件')
    raw_bytes = file.read()
    if not raw_bytes:
        return json_response(False, '文件内容为空')
    try:
        sheets_raw = _extract_dibao_sheets(file.filename or 'upload.xlsx', raw_bytes)
    except Exception as e:
        return json_response(False, '文件解析失败: ' + str(e))

    from utils.header_aliases import build_header_index
    items = []
    for sn, headers_list, rows in sheets_raw:
        col = build_header_index(headers_list, domain='dibao') if headers_list else {}
        valid = '成员姓名' in col
        non_blank_rows = sum(1 for r in rows if r and any(c is not None and str(c).strip() != '' for c in r))
        items.append({
            'name': sn,
            'row_count': non_blank_rows,
            'valid': valid,
            'reason': '' if valid else ('空表' if not headers_list else '缺少必要列：成员姓名'),
        })
    return json_response(True, data={'sheets': items, 'multi': len(items) > 1})


@dibao_bp.route('/api/import', methods=['POST'])
@login_required
def api_import():
    _ensure_dibao_columns()
    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择文件')
    mode = request.form.get('mode', 'append')
    raw_sheet_names = (request.form.get('sheet_names') or '').strip()
    selected_sheets = None
    if raw_sheet_names:
        try:
            parsed = json.loads(raw_sheet_names)
            if isinstance(parsed, list):
                selected_sheets = [str(x).strip() for x in parsed if str(x).strip()]
        except (ValueError, TypeError):
            selected_sheets = [s.strip() for s in raw_sheet_names.split(',') if s.strip()]

    raw_bytes = file.read()
    if not raw_bytes:
        return json_response(False, '文件内容为空')
    try:
        sheets_raw = _extract_dibao_sheets(file.filename or 'upload.xlsx', raw_bytes)
    except Exception as e:
        return json_response(False, '文件解析失败: ' + str(e))
    # 185：源表筛选/隐藏行提示——WPS 里被筛掉的行仍在文件中，导入按表内全部行处理，须在回执里说明
    try:
        from utils.spreadsheet_reader import spreadsheet_filter_notes
        filter_notes = spreadsheet_filter_notes(file.filename or 'upload.xlsx', io.BytesIO(raw_bytes))
    except Exception:
        filter_notes = {}

    from utils.header_aliases import build_header_index
    target_sheets = []
    if selected_sheets:
        sel_set = set(selected_sheets)
        for item in sheets_raw:
            if item[0] in sel_set:
                target_sheets.append(item)
        if not target_sheets:
            return json_response(False, '未匹配到所选工作表，请重新选择')
    else:
        # 未指定时：自动选取所有包含「成员姓名」的有效工作表；若全无则报缺列
        for item in sheets_raw:
            col = build_header_index(item[1], domain='dibao') if item[1] else {}
            if '成员姓名' in col:
                target_sheets.append(item)
        if not target_sheets:
            return json_response(False, '缺少必要列: 成员姓名')

    imported = updated = skipped = 0
    errors = []
    imported_sheets = []
    multi_prefix = len(target_sheets) > 1

    for sn, headers_list, rows in target_sheets:
        col = build_header_index(headers_list, domain='dibao') if headers_list else {}
        if '成员姓名' not in col:
            errors.append(f'[{sn}] 缺少必要列: 成员姓名')
            continue
        imported_sheets.append(sn)
        for row_idx, row in enumerate(rows):
            if not row or all(c is None for c in row):
                continue
            row_dict = {headers_list[i]: (row[i] if i < len(row) else None)
                        for i in range(len(headers_list)) if headers_list[i]}
            try:
                res = _upsert_dibao_from_dict(row_dict, mode=mode)
                if res == 'inserted':
                    imported += 1
                elif res == 'updated':
                    updated += 1
                else:
                    skipped += 1
            except Exception as e:
                db.session.rollback()
                prefix = f'[{sn}] ' if multi_prefix else ''
                errors.append(f'{prefix}第{row_idx + 2}行: {str(e)}')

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
    if len(imported_sheets) > 1:
        msg = f'已导入 {len(imported_sheets)} 个工作表（{"、".join(imported_sheets[:5])}{"等" if len(imported_sheets) > 5 else ""}）：' + msg
    elif len(imported_sheets) == 1 and selected_sheets:
        msg = f'工作表「{imported_sheets[0]}」：' + msg
    if errors:
        msg += '<br>失败' + str(len(errors)) + '条:<br>' + '<br>'.join(errors[:10])
    notes = [f'[{sn}] {filter_notes[sn]}' if multi_prefix else filter_notes[sn]
             for sn in imported_sheets if filter_notes.get(sn)]
    if notes:
        msg += '<br>' + '<br>'.join(notes)
    log_operation(session.get('username', ''), '低保管理', 'import', msg)
    unknown_headers = []
    for _sn, _headers, _rows in target_sheets:
        _unknown = _dibao_inspect_headers(_headers, {}).get('unknown_headers') or []
        for _h in _unknown:
            if _h not in unknown_headers:
                unknown_headers.append(_h)
    return json_response(success=len(errors) == 0, msg=msg, data={
        'imported': imported, 'updated': updated, 'skipped': skipped,
        'errors': errors[:30], 'imported_sheets': imported_sheets,
        'unknown_headers': unknown_headers[:50],
    })


@dibao_bp.route('/api/export')
@login_required
def api_export():
    _ensure_dibao_columns()
    items = _dibao_filtered_query(request.args).all()
    headers = list(DIBAO_REAL_30_HEADERS) + ['保障状态']
    rows = []
    for r in items:
        s = _serialize_dibao(r)
        rows.append([
            s.get('family_code') or s.get('region') or '',
            s.get('name', ''), s.get('gender', ''), s.get('id_card', ''),
            s.get('age', ''), s.get('birth_date', ''), s.get('relationship', ''),
            s.get('household_name', ''), s.get('household_id_card', ''),
            s.get('account_holder', ''), s.get('bank_type', ''), s.get('bank_card', ''),
            s.get('beneficiary_count', 1), s.get('household_amount', 0),
            s.get('dibao_type', ''), s.get('sub_category', ''), s.get('sub_amount', ''),
            s.get('nation', ''), s.get('phone', ''), s.get('health_status', ''),
            s.get('education', ''), s.get('monthly_income', ''),
            s.get('address', ''), s.get('registered_address', ''),
            s.get('disability_level', ''), s.get('disability_type', ''),
            s.get('serious_disease', ''), s.get('insurance_type_ext', ''),
            s.get('change_time', ''), s.get('start_date', ''),
            s.get('support_status', '已认定'),
        ])
    log_operation(session.get('username', ''), '低保管理', 'export', f'导出{len(rows)}条')
    return export_excel(headers, rows, '低保数据.xlsx')


# ================================================================== 第三批-下：低保 A1 异步分批导入
from utils.domain_batch import register_domain_batch_routes as _register_domain_batch_routes  # noqa: E402


def _dibao_inspect_headers(headers, form):
    from utils.header_aliases import unknown_headers
    known = set(DIBAO_REAL_30_HEADERS) | set(_DIBAO_EXT_HEADER_MAP.keys()) | {
        '所属所在组', '所属地区', '户主身份证号', '成员身份证号', '是否户主', '与户主关系',
        '开始享受时间', '变更时间', '救助类别', '救助细类', '享受人口数', '户救助金额',
        '发放月份', '开户人身份', '开户人身份证号', '开户银行种类', '家庭地址', '户籍地址',
        '建档立卡贫困对象', '是否死亡成员', '保障状态', '备注', '序号',
    }
    unknown = unknown_headers(headers, domain='dibao', extra_known=known)
    return {'unknown_headers': unknown}


def _dibao_batch_pre_run(batch, headers, ctx):
    _ensure_dibao_columns()


def _dibao_row_handler(raw_row, ctx):
    return _upsert_dibao_from_dict(raw_row, mode=(ctx.get('mode') or 'append'))


_register_domain_batch_routes(
    dibao_bp, domain='dibao', log_module='低保管理',
    pre_run=_dibao_batch_pre_run,
    row_handler=_dibao_row_handler,
    inspect_headers=_dibao_inspect_headers,
)
