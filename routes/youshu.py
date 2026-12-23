# -*- coding: utf-8 -*-
"""routes/youshu.py — 优抚对象台账（民政对象管理第 6 类，166 适配真实 12 列花名册）。

字段口径：12 真实业务列（服务事项/乡镇/村/应付年月/身份证号/姓名/人员类别/申报金额/
发放批次/银行账号/发放银行/联系方式）+ 保障状态/是否死亡/备注。
身份证号、联系方式与 ext_data 内银行账号均按 R12 字段级 Fernet 加密，列表与导出按权限脱敏。
权限（ADR-016）：`BLUEPRINT_MODULES['youshu'] = 'dibao'` —— 复用低保模块位。
"""
import io
import json
from flask import Blueprint, render_template, request, session, send_file

from models import db, Youshu, Veteran, User
from utils.decorators import login_required
from utils.helpers import paginate_query, json_response, log_operation, export_excel
from utils.crypto import key_holder, sha256_hash
from utils.sensitive_fields import make_sensitive_helpers
from utils.masking import mask_id_card, mask_phone, mask_bank_card, user_can_view_sensitive
from utils.schema_ensure import ensure_columns
from utils.tag_backfill import sync_resident_tags
from utils.phone_utils import normalize_phones

youshu_bp = Blueprint('youshu', __name__)

_YOUSHU_SENS_FIELDS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
}
_youshu_decrypt, _youshu_set_enc, _youshu_clause = make_sensitive_helpers(
    Youshu, _YOUSHU_SENS_FIELDS, key_holder)

SUPPORT_STATUSES = ('已认定', '复审中', '待核实')
DECEASED_VALUES = ('是', '否')
_EXT_PLAIN_KEYS = ('service_item', 'township', 'village', 'pay_month', 'pay_batch', 'pay_bank')
_YOUSHU_COL_ENSURED = False


def _ensure_youshu_columns():
    global _YOUSHU_COL_ENSURED
    if _YOUSHU_COL_ENSURED:
        return
    try:
        ensure_columns('youshu', {'ext_data': 'TEXT'})
        _YOUSHU_COL_ENSURED = True
    except Exception:
        pass


def _read_ext(raw):
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _write_ext(ext):
    cleaned = {k: v for k, v in (ext or {}).items() if v not in (None, '')}
    return json.dumps(cleaned, ensure_ascii=False) if cleaned else None


def _enc_bank(val):
    s = (val or '').strip()
    if not s:
        return ''
    return key_holder.encrypt(s) if key_holder.is_initialized else s


def _dec_bank(ext):
    enc = (ext or {}).get('bank_account_enc') or ''
    if not enc:
        return ''
    if key_holder.is_initialized:
        try:
            return key_holder.decrypt(enc)
        except Exception:
            return ''
    return ''


def _can_view_sensitive():
    uid = session.get('user_id')
    user = db.session.get(User, uid) if uid else None
    return user_can_view_sensitive(user)


def _veteran_hash_set():
    try:
        rows = db.session.query(Veteran.id_card_hash).filter(Veteran.id_card_hash.isnot(None)).all()
        return {r[0] for r in rows if r[0]}
    except Exception:
        return set()


def _filtered_query(args):
    """列表与导出共用筛选（支持 q 组合搜索 + 应付年月 + 人员类别 + 保障状态 + 是否死亡）。"""
    _ensure_youshu_columns()
    q = (args.get('q') or '').strip()
    name = (args.get('name') or '').strip()
    id_card = (args.get('id_card') or '').strip()
    care_category = (args.get('care_category') or '').strip()
    pay_month = (args.get('pay_month') or '').strip()
    support_status = (args.get('support_status') or '').strip()
    is_deceased = (args.get('is_deceased') or '').strip()

    query = Youshu.query.filter(Youshu.status == '有效').order_by(Youshu.id.desc())
    if q:
        conds = [
            Youshu.name.like(f'%{q}%'),
            Youshu.care_category.like(f'%{q}%'),
            Youshu.ext_data.like(f'%{q}%'),
        ]
        probe = q.upper()
        if len(probe) >= 15 and probe[:-1].isdigit() and probe[-1] in '0123456789X':
            conds.append(Youshu.id_card_hash == sha256_hash(probe))
        query = query.filter(db.or_(*conds))
    if name:
        query = query.filter(Youshu.name.like(f'%{name}%'))
    if id_card:
        query = query.filter(Youshu.id_card_hash == sha256_hash(id_card.upper()))
    if care_category:
        query = query.filter(Youshu.care_category == care_category)
    if pay_month:
        query = query.filter(Youshu.ext_data.like(f'%"pay_month": "{pay_month}"%'))
    if support_status:
        query = query.filter(Youshu.support_status == support_status)
    if is_deceased:
        query = query.filter(Youshu.is_deceased == is_deceased)
    return query


def _serialize(r, mask_sensitive=False, vet_hashes=None):
    ext = _read_ext(getattr(r, 'ext_data', None))
    raw_id = _youshu_decrypt(r, 'id_card')
    raw_phone = _youshu_decrypt(r, 'phone')
    raw_bank = _dec_bank(ext)
    v_set = vet_hashes if vet_hashes is not None else set()
    return {
        'id': r.id,
        'name': r.name or '',
        'id_card': mask_id_card(raw_id) if mask_sensitive else raw_id,
        'phone': mask_phone(raw_phone) if mask_sensitive else raw_phone,
        'care_category': r.care_category or '',
        'amount': float(r.amount or 0),
        'is_deceased': r.is_deceased or '否',
        'support_status': r.support_status or '已认定',
        'remark': r.remark or '',
        'service_item': ext.get('service_item', ''),
        'township': ext.get('township', ''),
        'village': ext.get('village', ''),
        'pay_month': ext.get('pay_month', ''),
        'pay_batch': ext.get('pay_batch', ''),
        'pay_bank': ext.get('pay_bank', ''),
        'bank_account': mask_bank_card(raw_bank) if mask_sensitive else raw_bank,
        'has_veteran': bool(r.id_card_hash and r.id_card_hash in v_set),
    }


def _upsert_youshu_from_dict(row_dict, mode='append'):
    """166：统一 12 列落库函数（覆盖模式非空保护 + 银行账号 Fernet 加密 + 居民标签回填）。"""
    from utils.header_aliases import normalize_yes_no

    name = (row_dict.get('name') or '').strip()
    id_card = (row_dict.get('id_card') or '').strip().upper()
    if not name:
        return 'error', '姓名为空'

    existing = (
        Youshu.query.filter_by(id_card_hash=sha256_hash(id_card), status='有效').first()
        if id_card else None
    )
    if existing and mode == 'append':
        return 'skipped', None

    is_ov = bool(existing and mode == 'overwrite')
    item = existing if existing else Youshu()
    if not existing:
        db.session.add(item)

    item.name = name
    if id_card:
        _youshu_set_enc(item, 'id_card', id_card)

    phone_val = normalize_phones(row_dict.get('phone') or '')
    if not is_ov or phone_val:
        if phone_val:
            _youshu_set_enc(item, 'phone', phone_val)

    cat = (row_dict.get('care_category') or '').strip()
    if not is_ov or cat:
        if cat:
            item.care_category = cat

    amt_raw = str(row_dict.get('amount') if row_dict.get('amount') is not None else '').strip()
    if amt_raw:
        try:
            item.amount = float(amt_raw)
        except ValueError:
            pass
    elif not is_ov and item.amount is None:
        item.amount = 0.0

    rem = (row_dict.get('remark') or '').strip()
    if not is_ov or rem:
        if rem:
            item.remark = rem

    deceased = normalize_yes_no(row_dict.get('is_deceased'))
    if deceased:
        item.is_deceased = deceased
    elif not is_ov and not item.is_deceased:
        item.is_deceased = '否'

    ext = _read_ext(getattr(item, 'ext_data', None))
    for k in _EXT_PLAIN_KEYS:
        val = (row_dict.get(k) or '').strip()
        if not is_ov or val:
            if val:
                ext[k] = val
    bank_raw = (row_dict.get('bank_account') or '').strip()
    if bank_raw:
        ext['bank_account_enc'] = _enc_bank(bank_raw)
    item.ext_data = _write_ext(ext)

    db.session.flush()
    try:
        sync_resident_tags(item, 'youshu')
    except Exception:
        pass
    return ('updated' if is_ov else 'imported'), None


@youshu_bp.route('/')
@login_required
def list_page():
    _ensure_youshu_columns()
    return render_template('youshu/list.html',
                           youshu_count=Youshu.query.filter(Youshu.status == '有效').count(),
                           support_statuses=SUPPORT_STATUSES)


@youshu_bp.route('/api/list')
@login_required
def api_list():
    _ensure_youshu_columns()
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    query = _filtered_query(request.args)
    all_filtered = query.all()
    items, total, pages = paginate_query(query, page, limit)
    mask_sens = not _can_view_sensitive()
    vet_hashes = _veteran_hash_set()

    # 汇总统计条与动态筛选项
    all_valid = Youshu.query.filter(Youshu.status == '有效').all()
    months = set()
    cats = set()
    linked_total = 0
    for r in all_valid:
        ext = _read_ext(getattr(r, 'ext_data', None))
        if ext.get('pay_month'):
            months.add(ext['pay_month'])
        if r.care_category:
            cats.add(r.care_category)
        if r.id_card_hash and r.id_card_hash in vet_hashes:
            linked_total += 1
    filtered_amount = round(sum(float(r.amount or 0) for r in all_filtered), 2)
    sorted_months = sorted(months, reverse=True)

    return json_response(success=True, data={
        'data': [_serialize(r, mask_sensitive=mask_sens, vet_hashes=vet_hashes) for r in items],
        'total': total, 'pages': pages, 'page': page, 'limit': limit,
        'summary': {
            'total_valid': len(all_valid),
            'filtered_amount': filtered_amount,
            'linked_veteran_count': linked_total,
            'latest_month': sorted_months[0] if sorted_months else '',
            'months': sorted_months,
            'categories': sorted(cats),
        },
    })


@youshu_bp.route('/api/save', methods=['POST'])
@login_required
def api_save():
    _ensure_youshu_columns()
    form = request.form if request.form else (request.json or {})
    rid = form.get('id', type=int) if hasattr(form, 'get') and request.form else (int(form.get('id')) if form.get('id') else None)
    if rid:
        r = db.session.get(Youshu, rid)
        if not r:
            return json_response(False, '记录不存在')
    else:
        r = Youshu()

    name = (form.get('name') or '').strip()
    id_card = (form.get('id_card') or '').strip().upper()
    if not name:
        return json_response(False, '请填写姓名')
    if not id_card:
        return json_response(False, '请填写身份证号')

    id_hash = sha256_hash(id_card)
    dup_q = Youshu.query.filter(Youshu.id_card_hash == id_hash, Youshu.status == '有效')
    if rid:
        dup_q = dup_q.filter(Youshu.id != rid)
    if dup_q.first():
        return json_response(False, '该身份证号已在优抚对象台账中存在')

    r.name = name
    _youshu_set_enc(r, 'id_card', id_card)
    _youshu_set_enc(r, 'phone', normalize_phones((form.get('phone') or '').strip()))
    r.care_category = (form.get('care_category') or '').strip()
    try:
        r.amount = float(form.get('amount') or 0)
    except (TypeError, ValueError):
        r.amount = 0.0
    deceased = (form.get('is_deceased') or '否').strip()
    r.is_deceased = deceased if deceased in DECEASED_VALUES else '否'
    status = (form.get('support_status') or '已认定').strip()
    r.support_status = status if status in SUPPORT_STATUSES else '已认定'
    r.remark = (form.get('remark') or '').strip()

    ext = _read_ext(getattr(r, 'ext_data', None))
    for k in _EXT_PLAIN_KEYS:
        if k in form:
            val = (form.get(k) or '').strip()
            if val:
                ext[k] = val
            else:
                ext.pop(k, None)
    if 'bank_account' in form:
        bank_val = (form.get('bank_account') or '').strip()
        if bank_val and '*' not in bank_val:
            ext['bank_account_enc'] = _enc_bank(bank_val)
        elif not bank_val:
            ext.pop('bank_account_enc', None)
    r.ext_data = _write_ext(ext)

    if not rid:
        db.session.add(r)
    try:
        db.session.flush()
        try:
            sync_resident_tags(r, 'youshu')
        except Exception:
            pass
        db.session.commit()
        log_operation(session.get('username', ''), '优抚对象',
                      'edit' if rid else 'add', f'保存优抚对象: {r.name}')
        return json_response(True, '保存成功', data={'id': r.id})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'保存失败: {str(e)}')


@youshu_bp.route('/api/delete/<int:rid>', methods=['POST'])
@login_required
def api_delete(rid):
    r = db.session.get(Youshu, rid)
    if not r:
        return json_response(False, '记录不存在')
    try:
        db.session.delete(r)
        db.session.commit()
        log_operation(session.get('username', ''), '优抚对象', 'delete', f'删除优抚对象 ID:{rid}')
        return json_response(True, '删除成功')
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'删除失败: {str(e)}')


@youshu_bp.route('/api/clear', methods=['POST'])
@login_required
def api_clear():
    """166：清空优抚对象台账以便重新导入。"""
    _ensure_youshu_columns()
    try:
        deleted = Youshu.query.delete(synchronize_session=False)
        db.session.commit()
        log_operation(session.get('username', ''), '优抚对象', 'clear', f'清空优抚对象台账 {deleted} 条')
        return json_response(True, f'已清空优抚台账 {deleted} 条记录', data={'deleted': deleted})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'清空失败: {str(e)}')


@youshu_bp.route('/api/export')
@login_required
def api_export():
    """按当前筛选导出全部 12 真实业务列 + 状态/备注；身份证/电话/银行账号经 export_excel T06 脱敏。"""
    _ensure_youshu_columns()
    headers = [
        '序号', '姓名', '身份证号', '联系方式', '人员类别', '服务事项',
        '应付年月', '申报金额（元）', '发放批次', '发放银行', '银行账号',
        '乡镇', '村', '是否死亡', '保障状态', '备注',
    ]
    rows = []
    for idx, r in enumerate(_filtered_query(request.args).all(), 1):
        d = _serialize(r, mask_sensitive=False)
        rows.append([
            idx, d['name'], d['id_card'], d['phone'], d['care_category'], d['service_item'],
            d['pay_month'], d['amount'], d['pay_batch'], d['pay_bank'], d['bank_account'],
            d['township'], d['village'], d['is_deceased'], d['support_status'], d['remark'],
        ])
    return export_excel(headers, rows, '优抚对象名单.xlsx')


YOUSHU_TEMPLATE_HEADERS = [
    '服务事项', '乡镇', '村', '应付年月', '身份证号', '姓名',
    '人员类别', '申报金额', '发放批次', '银行账号', '发放银行', '联系方式',
]


@youshu_bp.route('/api/template')
@login_required
def api_template():
    """下载优抚对象 12 列标准导入模板（对齐真实优抚对象花名册表头顺序）。"""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '优抚对象导入模板'
    ws.append(YOUSHU_TEMPLATE_HEADERS)
    for ci, h in enumerate(YOUSHU_TEMPLATE_HEADERS, 1):
        cell = ws.cell(row=1, column=ci)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill(start_color='171717', end_color='171717', fill_type='solid')
        ws.column_dimensions[get_column_letter(ci)].width = max(14, len(h) * 2 + 2)
    out = io.BytesIO()
    from utils.a4_print_setup import apply_workbook_a4_setup; apply_workbook_a4_setup(wb)
    wb.save(out)
    out.seek(0)
    log_operation(session.get('username', ''), '优抚对象', 'template', '下载优抚对象导入模板')
    return send_file(
        out,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name='优抚对象导入模板.xlsx',
    )


@youshu_bp.route('/api/import', methods=['POST'])
@login_required
def api_import():
    """166：批量导入优抚对象 12 真实业务列（支持 5 格式 + 表头别名 + 银行账号 R12 加密 + 覆盖非空保护）。"""
    _ensure_youshu_columns()
    from utils.spreadsheet_reader import read_spreadsheet_table
    from utils.header_aliases import build_header_index, unknown_headers

    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择导入文件')
    mode = request.form.get('mode', 'append')
    notes = []   # 185：源表筛选/隐藏行提示，拼进回执
    try:
        headers_list, rows = read_spreadsheet_table(file.filename or 'upload.xlsx', file, notes=notes)
    except Exception as exc:
        return json_response(False, f'文件解析失败: {exc}')

    col = build_header_index(headers_list, domain='youshu')
    if '姓名' not in col:
        return json_response(False, '缺少必要列：姓名')

    def gv(row, key):
        idx = col.get(key)
        if idx is None or idx >= len(row) or row[idx] is None:
            return ''
        v = row[idx]
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return str(v).strip()

    imported = updated = skipped = 0
    errors = []
    for ri, row in enumerate(rows, 2):
        if not row or all(c is None or str(c).strip() == '' for c in row):
            continue
        payload = {
            'name': gv(row, '姓名'),
            'id_card': gv(row, '身份证号'),
            'phone': gv(row, '联系方式'),
            'care_category': gv(row, '人员类别'),
            'amount': gv(row, '申报金额'),
            'service_item': gv(row, '服务事项'),
            'township': gv(row, '乡镇'),
            'village': gv(row, '村'),
            'pay_month': gv(row, '应付年月'),
            'pay_batch': gv(row, '发放批次'),
            'pay_bank': gv(row, '发放银行'),
            'bank_account': gv(row, '银行账号'),
            'is_deceased': gv(row, '是否死亡') or gv(row, '是否死亡成员'),
            'remark': gv(row, '备注'),
        }
        try:
            with db.session.begin_nested():
                st, err = _upsert_youshu_from_dict(payload, mode=mode)
            if st == 'imported':
                imported += 1
            elif st == 'updated':
                updated += 1
            elif st == 'skipped':
                skipped += 1
            else:
                errors.append(f'第{ri}行: {err}')
        except Exception as exc:
            errors.append(f'第{ri}行: {exc}')

    db.session.commit()
    log_operation(session.get('username', ''), '优抚对象', 'import',
                  f'批量导入优抚对象：新增{imported}条、更新{updated}条、跳过{skipped}条')
    unknown = unknown_headers(headers_list, domain='youshu')
    msg = f'导入完成：新增 {imported} 条，更新 {updated} 条，跳过 {skipped} 条'
    if notes:
        msg += '<br>' + '<br>'.join(notes)
    return json_response(True, msg, {
        'imported': imported, 'updated': updated, 'skipped': skipped, 'errors': errors[:20], 'notes': notes,
        'unknown_headers': unknown[:50],
    })
