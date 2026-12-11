# -*- coding: utf-8 -*-
"""routes/elder_subsidy.py — 高龄补贴明细物理表（167，民政对象管理第 7 类）。

口径：
- 按 (id_card_hash, subsidy_month) 联合唯一，支持多月留存与年度累计核算；
- 列表默认锁定展示最新补贴月份；传 subsidy_month=ALL 时展示全部月份并按 DISTINCT id_card_hash 去重统计人数；
- 身份证号与联系电话走 R12 字段级 Fernet 加密，列表/导出按 view_sensitive 权限脱敏；
- 清空重导支持 scope=month（仅清空指定月份）与 scope=all（清空全表）；
- 权限（ADR-016）：BLUEPRINT_MODULES['elder_subsidy'] = 'dibao'（复用低保模块位）。
"""
import io
import re
from datetime import date, datetime
from flask import Blueprint, render_template, request, session, send_file

from models import db, ElderSubsidy, Resident, User
from utils.decorators import login_required
from utils.helpers import paginate_query, json_response, log_operation, export_excel
from utils.crypto import key_holder, sha256_hash
from utils.sensitive_fields import make_sensitive_helpers
from utils.masking import mask_id_card, mask_phone, user_can_view_sensitive
from utils.tag_backfill import sync_resident_tags
from utils.phone_utils import normalize_phones

elder_subsidy_bp = Blueprint('elder_subsidy', __name__)

_ES_SENS_FIELDS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
}
_es_decrypt, _es_set_enc, _es_clause = make_sensitive_helpers(
    ElderSubsidy, _ES_SENS_FIELDS, key_holder
)

ISSUE_STATUSES = ('已发放', '正常发放', '待发放', '停发')

ELDER_SUBSIDY_TEMPLATE_HEADERS = [
    '姓名', '性别名称', '年龄', '身份证号', '区划编码',
    '户籍地址', '户籍详细地址', '联系电话', '补贴总额',
    '补发金额', '补贴标准', '补贴月份', '发放状态',
]


def _can_view_sensitive():
    uid = session.get('user_id')
    user = db.session.get(User, uid) if uid else None
    return user_can_view_sensitive(user)


def _normalize_month(raw):
    s = ('' if raw is None else str(raw)).strip()
    if not s:
        return ''
    m = re.match(r'^(\d{4})[-/.年]?(\d{1,2})', s)
    if m:
        return f'{m.group(1)}-{int(m.group(2)):02d}'
    return s[:20]


def _derive_from_id_card(id_card):
    idc = (id_card or '').strip().upper()
    gender = ''
    age = None
    if len(idc) == 18 and idc[:17].isdigit():
        try:
            gender = '男' if int(idc[16]) % 2 == 1 else '女'
            by, bm, bd = int(idc[6:10]), int(idc[10:12]), int(idc[12:14])
            today = date.today()
            age = today.year - by - ((today.month, today.day) < (bm, bd))
        except Exception:
            pass
    return gender, age


def _resident_hash_set():
    try:
        rows = db.session.query(Resident.id_card_hash).filter(
            Resident.id_card_hash.isnot(None)
        ).all()
        return {r[0] for r in rows if r[0]}
    except Exception:
        return set()


def _available_months():
    rows = db.session.query(ElderSubsidy.subsidy_month).filter(
        ElderSubsidy.status == '有效',
        ElderSubsidy.subsidy_month.isnot(None),
        ElderSubsidy.subsidy_month != '',
    ).distinct().all()
    return sorted({r[0] for r in rows if r[0]}, reverse=True)


def _filtered_query(args, resolved_month):
    q = (args.get('q') or '').strip()
    age_band = (args.get('age_band') or '').strip()
    issue_status = (args.get('issue_status') or '').strip()

    query = ElderSubsidy.query.filter(ElderSubsidy.status == '有效')
    if resolved_month and resolved_month != 'ALL':
        query = query.filter(ElderSubsidy.subsidy_month == resolved_month)
    if q:
        conds = [
            ElderSubsidy.name.like(f'%{q}%'),
            ElderSubsidy.registered_address.like(f'%{q}%'),
            ElderSubsidy.registered_detail_address.like(f'%{q}%'),
            ElderSubsidy.region_code.like(f'%{q}%'),
        ]
        probe = q.upper()
        if len(probe) >= 15 and probe[:-1].isdigit() and probe[-1] in '0123456789X':
            conds.append(ElderSubsidy.id_card_hash == sha256_hash(probe))
        query = query.filter(db.or_(*conds))
    if age_band == '80-89':
        query = query.filter(ElderSubsidy.age >= 80, ElderSubsidy.age <= 89)
    elif age_band == '90-99':
        query = query.filter(ElderSubsidy.age >= 90, ElderSubsidy.age <= 99)
    elif age_band == '100+':
        query = query.filter(ElderSubsidy.age >= 100)
    if issue_status:
        query = query.filter(ElderSubsidy.issue_status == issue_status)
    return query.order_by(ElderSubsidy.subsidy_month.desc(), ElderSubsidy.id.desc())


def _serialize(r, mask_sensitive=False, res_hashes=None):
    raw_id = _es_decrypt(r, 'id_card')
    raw_phone = _es_decrypt(r, 'phone')
    r_set = res_hashes if res_hashes is not None else set()
    return {
        'id': r.id,
        'name': r.name or '',
        'gender': r.gender or '',
        'age': r.age,
        'id_card': mask_id_card(raw_id) if mask_sensitive else raw_id,
        'region_code': r.region_code or '',
        'registered_address': r.registered_address or '',
        'registered_detail_address': r.registered_detail_address or '',
        'phone': mask_phone(raw_phone) if mask_sensitive else raw_phone,
        'total_amount': float(r.total_amount or 0),
        'reissue_amount': float(r.reissue_amount or 0),
        'standard_amount': float(r.standard_amount or 0),
        'subsidy_month': r.subsidy_month or '',
        'issue_status': r.issue_status or '正常发放',
        'remark': r.remark or '',
        'resident_linked': bool(r.id_card_hash and r.id_card_hash in r_set),
    }


def _upsert_elder_subsidy_from_dict(row_dict, mode='append'):
    """按 (id_card_hash, subsidy_month) 联合唯一落库 + 覆盖非空保护 + 标签回填。"""
    name = (row_dict.get('name') or '').strip()
    id_card = (row_dict.get('id_card') or '').strip().upper()
    month = _normalize_month(row_dict.get('subsidy_month'))
    if not name:
        return 'error', '姓名为空'
    if not id_card:
        return 'error', '身份证号为空'
    if not month:
        month = date.today().strftime('%Y-%m')

    id_hash = sha256_hash(id_card)
    existing = ElderSubsidy.query.filter_by(
        id_card_hash=id_hash, subsidy_month=month, status='有效'
    ).first()
    if existing and mode == 'append':
        return 'skipped', None

    is_ov = bool(existing and mode == 'overwrite')
    item = existing if existing else ElderSubsidy()
    if not existing:
        db.session.add(item)

    item.name = name
    _es_set_enc(item, 'id_card', id_card)
    item.subsidy_month = month

    d_gender, d_age = _derive_from_id_card(id_card)
    g_val = (row_dict.get('gender') or '').strip()
    if not is_ov or g_val:
        item.gender = g_val or d_gender

    age_raw = str(row_dict.get('age') if row_dict.get('age') is not None else '').strip()
    if age_raw:
        try:
            item.age = int(float(age_raw))
        except ValueError:
            if not is_ov:
                item.age = d_age
    elif not is_ov and item.age is None:
        item.age = d_age

    for fk, attr in (
        ('region_code', 'region_code'),
        ('registered_address', 'registered_address'),
        ('registered_detail_address', 'registered_detail_address'),
        ('issue_status', 'issue_status'),
        ('remark', 'remark'),
    ):
        val = (row_dict.get(fk) or '').strip()
        if not is_ov or val:
            if val or not is_ov:
                setattr(item, attr, val or ('正常发放' if attr == 'issue_status' else ''))

    phone_val = normalize_phones(row_dict.get('phone') or '')
    if not is_ov or phone_val:
        if phone_val:
            _es_set_enc(item, 'phone', phone_val)

    def _to_float(key):
        raw = str(row_dict.get(key) if row_dict.get(key) is not None else '').strip()
        if not raw:
            return None
        try:
            return float(raw)
        except ValueError:
            return None

    std_v = _to_float('standard_amount')
    rei_v = _to_float('reissue_amount')
    tot_v = _to_float('total_amount')
    if std_v is not None:
        item.standard_amount = std_v
    elif not is_ov and item.standard_amount is None:
        item.standard_amount = 0.0
    if rei_v is not None:
        item.reissue_amount = rei_v
    elif not is_ov and item.reissue_amount is None:
        item.reissue_amount = 0.0
    if tot_v is not None:
        item.total_amount = tot_v
    elif not is_ov or (std_v is not None or rei_v is not None):
        item.total_amount = round(float(item.standard_amount or 0) + float(item.reissue_amount or 0), 2)

    db.session.flush()
    try:
        sync_resident_tags(item, 'elder_subsidy')
    except Exception:
        pass
    return ('updated' if is_ov else 'imported'), None


@elder_subsidy_bp.route('/')
@login_required
def list_page():
    months = _available_months()
    latest = months[0] if months else ''
    latest_cnt = (
        ElderSubsidy.query.filter_by(status='有效', subsidy_month=latest).count()
        if latest else 0
    )
    return render_template(
        'elder_subsidy/list.html',
        latest_month=latest,
        latest_count=latest_cnt,
        issue_statuses=ISSUE_STATUSES,
    )


@elder_subsidy_bp.route('/api/list')
@login_required
def api_list():
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    months = _available_months()
    req_month = (request.args.get('subsidy_month') or '').strip()
    if not req_month:
        resolved_month = months[0] if months else 'ALL'
    else:
        resolved_month = req_month

    query = _filtered_query(request.args, resolved_month)
    all_filtered = query.all()
    items, total, pages = paginate_query(query, page, limit)
    mask_sens = not _can_view_sensitive()
    res_hashes = _resident_hash_set()

    # 去重统计人数与年龄档分布，总额按当前筛选明细累加
    uniq_by_person = {}
    for r in all_filtered:
        key = r.id_card_hash or f'id:{r.id}'
        if key not in uniq_by_person:
            uniq_by_person[key] = r
    uniq_list = list(uniq_by_person.values())
    b80 = sum(1 for r in uniq_list if r.age is not None and 80 <= r.age <= 89)
    b90 = sum(1 for r in uniq_list if r.age is not None and 90 <= r.age <= 99)
    b100 = sum(1 for r in uniq_list if r.age is not None and r.age >= 100)
    total_amt = round(sum(float(r.total_amount or 0) for r in all_filtered), 2)
    reissue_amt = round(sum(float(r.reissue_amount or 0) for r in all_filtered), 2)

    return json_response(success=True, data={
        'data': [_serialize(r, mask_sensitive=mask_sens, res_hashes=res_hashes) for r in items],
        'total': total, 'pages': pages, 'page': page, 'limit': limit,
        'resolved_month': resolved_month,
        'months': months,
        'summary': {
            'distinct_people': len(uniq_list),
            'total_rows': len(all_filtered),
            'total_amount': total_amt,
            'reissue_amount': reissue_amt,
            'band_80_89': b80,
            'band_90_99': b90,
            'band_100_plus': b100,
        },
    })


@elder_subsidy_bp.route('/api/detail/<int:rid>')
@login_required
def api_detail(rid):
    """详情接口：返回当前记录 + 该老人全部历月发放流水。"""
    r = db.session.get(ElderSubsidy, rid)
    if not r or r.status != '有效':
        return json_response(False, '记录不存在')
    mask_sens = not _can_view_sensitive()
    res_hashes = _resident_hash_set()
    data = _serialize(r, mask_sensitive=mask_sens, res_hashes=res_hashes)
    hist_rows = []
    if r.id_card_hash:
        h_list = ElderSubsidy.query.filter_by(
            id_card_hash=r.id_card_hash, status='有效'
        ).order_by(ElderSubsidy.subsidy_month.desc(), ElderSubsidy.id.desc()).all()
        for h in h_list:
            hist_rows.append({
                'id': h.id,
                'subsidy_month': h.subsidy_month or '',
                'standard_amount': float(h.standard_amount or 0),
                'reissue_amount': float(h.reissue_amount or 0),
                'total_amount': float(h.total_amount or 0),
                'issue_status': h.issue_status or '正常发放',
                'remark': h.remark or '',
            })
    data['history'] = hist_rows
    data['history_total_amount'] = round(sum(x['total_amount'] for x in hist_rows), 2)
    return json_response(success=True, data=data)


@elder_subsidy_bp.route('/api/save', methods=['POST'])
@login_required
def api_save():
    form = request.form if request.form else (request.json or {})
    rid = form.get('id', type=int) if request.form else (int(form.get('id')) if form.get('id') else None)

    name = (form.get('name') or '').strip()
    id_card = (form.get('id_card') or '').strip().upper()
    month = _normalize_month(form.get('subsidy_month'))
    if not name:
        return json_response(False, '请填写姓名')
    if not id_card:
        return json_response(False, '请填写身份证号')
    if not month:
        return json_response(False, '请选择补贴月份')

    existing = db.session.get(ElderSubsidy, rid) if rid else None
    if rid and not existing:
        return json_response(False, '记录不存在')
    if existing and '*' in id_card:
        id_card = _es_decrypt(existing, 'id_card') or id_card

    id_hash = sha256_hash(id_card)
    dup_q = ElderSubsidy.query.filter(
        ElderSubsidy.id_card_hash == id_hash,
        ElderSubsidy.subsidy_month == month,
        ElderSubsidy.status == '有效',
    )
    if rid:
        dup_q = dup_q.filter(ElderSubsidy.id != rid)
    if dup_q.first():
        return json_response(False, f'该老人在 {month} 已有高龄补贴记录')

    if existing:
        r = existing
    else:
        r = ElderSubsidy()
        db.session.add(r)

    d_gender, d_age = _derive_from_id_card(id_card)
    r.name = name
    _es_set_enc(r, 'id_card', id_card)
    r.gender = (form.get('gender') or '').strip() or d_gender
    age_raw = str(form.get('age') if form.get('age') is not None else '').strip()
    try:
        r.age = int(float(age_raw)) if age_raw else d_age
    except ValueError:
        r.age = d_age
    r.region_code = (form.get('region_code') or '').strip()
    r.registered_address = (form.get('registered_address') or '').strip()
    r.registered_detail_address = (form.get('registered_detail_address') or '').strip()
    raw_phone = (form.get('phone') or '').strip()
    if existing and '*' in raw_phone:
        raw_phone = _es_decrypt(existing, 'phone') or ''
    _es_set_enc(r, 'phone', normalize_phones(raw_phone))
    r.subsidy_month = month
    try:
        r.standard_amount = float(form.get('standard_amount') or 0)
    except (TypeError, ValueError):
        r.standard_amount = 0.0
    try:
        r.reissue_amount = float(form.get('reissue_amount') or 0)
    except (TypeError, ValueError):
        r.reissue_amount = 0.0
    tot_raw = str(form.get('total_amount') if form.get('total_amount') is not None else '').strip()
    try:
        r.total_amount = float(tot_raw) if tot_raw else round(r.standard_amount + r.reissue_amount, 2)
    except ValueError:
        r.total_amount = round(r.standard_amount + r.reissue_amount, 2)
    r.issue_status = (form.get('issue_status') or '正常发放').strip() or '正常发放'
    r.remark = (form.get('remark') or '').strip()

    try:
        db.session.flush()
        try:
            sync_resident_tags(r, 'elder_subsidy')
        except Exception:
            pass
        db.session.commit()
        log_operation(session.get('username', ''), '高龄补贴',
                      'edit' if rid else 'add', f'保存高龄补贴: {r.name} ({r.subsidy_month})')
        return json_response(True, '保存成功', data={'id': r.id})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'保存失败: {str(e)}')


@elder_subsidy_bp.route('/api/delete/<int:rid>', methods=['POST'])
@login_required
def api_delete(rid):
    r = db.session.get(ElderSubsidy, rid)
    if not r:
        return json_response(False, '记录不存在')
    try:
        db.session.delete(r)
        db.session.commit()
        log_operation(session.get('username', ''), '高龄补贴', 'delete', f'删除高龄补贴 ID:{rid}')
        return json_response(True, '删除成功')
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'删除失败: {str(e)}')


@elder_subsidy_bp.route('/api/clear', methods=['POST'])
@login_required
def api_clear():
    """清空高龄补贴明细：scope=month 仅清空指定月份，scope=all 清空全表。"""
    payload = request.get_json(silent=True) or request.form or {}
    scope = (payload.get('scope') or 'month').strip()
    month = _normalize_month(payload.get('subsidy_month'))
    try:
        if scope == 'all':
            deleted = ElderSubsidy.query.delete(synchronize_session=False)
            note = f'清空全部月份高龄补贴 {deleted} 条'
        else:
            if not month:
                return json_response(False, '请指定要清空的补贴月份')
            deleted = ElderSubsidy.query.filter_by(subsidy_month=month).delete(synchronize_session=False)
            note = f'清空 {month} 高龄补贴 {deleted} 条'
        db.session.commit()
        log_operation(session.get('username', ''), '高龄补贴', 'clear', note)
        return json_response(True, f'已{note}', data={'deleted': deleted})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'清空失败: {str(e)}')


@elder_subsidy_bp.route('/api/export')
@login_required
def api_export():
    months = _available_months()
    req_month = (request.args.get('subsidy_month') or '').strip()
    resolved_month = req_month if req_month else (months[0] if months else 'ALL')
    headers = ['序号'] + ELDER_SUBSIDY_TEMPLATE_HEADERS + ['备注']
    rows = []
    for idx, r in enumerate(_filtered_query(request.args, resolved_month).all(), 1):
        d = _serialize(r, mask_sensitive=False)
        rows.append([
            idx, d['name'], d['gender'], d['age'] if d['age'] is not None else '',
            d['id_card'], d['region_code'], d['registered_address'], d['registered_detail_address'],
            d['phone'], d['total_amount'], d['reissue_amount'], d['standard_amount'],
            d['subsidy_month'], d['issue_status'], d['remark'],
        ])
    return export_excel(headers, rows, '高龄补贴明细.xlsx')


@elder_subsidy_bp.route('/api/template')
@login_required
def api_template():
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '高龄补贴导入模板'
    ws.append(ELDER_SUBSIDY_TEMPLATE_HEADERS)
    for ci, h in enumerate(ELDER_SUBSIDY_TEMPLATE_HEADERS, 1):
        cell = ws.cell(row=1, column=ci)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill(start_color='171717', end_color='171717', fill_type='solid')
        ws.column_dimensions[get_column_letter(ci)].width = max(14, len(h) * 2 + 2)
    out = io.BytesIO()
    from utils.a4_print_setup import apply_workbook_a4_setup; apply_workbook_a4_setup(wb)
    wb.save(out)
    out.seek(0)
    log_operation(session.get('username', ''), '高龄补贴', 'template', '下载高龄补贴13列导入模板')
    return send_file(
        out,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name='高龄补贴明细导入模板.xlsx',
    )


@elder_subsidy_bp.route('/api/import', methods=['POST'])
@login_required
def api_import():
    """批量导入《2026年高龄补贴明细》13 列（5 格式 + 联合去重 + 覆盖非空保护 + R12 加密）。"""
    from utils.spreadsheet_reader import read_spreadsheet_table
    from utils.header_aliases import build_header_index

    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择导入文件')
    mode = request.form.get('mode', 'append')
    default_month = _normalize_month(request.form.get('subsidy_month'))

    try:
        headers_list, rows = read_spreadsheet_table(file.filename or 'upload.xlsx', file)
    except Exception as exc:
        return json_response(False, f'文件解析失败: {exc}')

    col = build_header_index(headers_list, domain='elder_subsidy')
    if '姓名' not in col:
        return json_response(False, '缺少必要列：姓名')
    if '身份证号' not in col:
        return json_response(False, '缺少必要列：身份证号')

    def gv(row, key):
        idx = col.get(key)
        if idx is None or idx >= len(row) or row[idx] is None:
            return ''
        v = row[idx]
        if isinstance(v, datetime):
            return v.strftime('%Y-%m')
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return str(v).strip()

    imported = updated = skipped = 0
    errors = []
    skipped_details = []
    for ri, row in enumerate(rows, 2):
        if not row or all(c is None or str(c).strip() == '' for c in row):
            continue
        payload = {
            'name': gv(row, '姓名'),
            'gender': gv(row, '性别名称'),
            'age': gv(row, '年龄'),
            'id_card': gv(row, '身份证号'),
            'region_code': gv(row, '区划编码'),
            'registered_address': gv(row, '户籍地址'),
            'registered_detail_address': gv(row, '户籍详细地址'),
            'phone': gv(row, '联系电话'),
            'total_amount': gv(row, '补贴总额'),
            'reissue_amount': gv(row, '补发金额'),
            'standard_amount': gv(row, '补贴标准'),
            'subsidy_month': gv(row, '补贴月份') or default_month,
            'issue_status': gv(row, '发放状态'),
            'remark': gv(row, '备注'),
        }
        try:
            with db.session.begin_nested():
                st, err = _upsert_elder_subsidy_from_dict(payload, mode=mode)
            if st == 'imported':
                imported += 1
            elif st == 'updated':
                updated += 1
            elif st == 'skipped':
                skipped += 1
                if len(skipped_details) < 30:
                    skipped_details.append(
                        f"第{ri}行: 同人同月去重跳过（{payload['name']} / {payload['subsidy_month'] or date.today().strftime('%Y-%m')}）"
                    )
            else:
                errors.append(f'第{ri}行: {err}')
        except Exception as exc:
            errors.append(f'第{ri}行: {exc}')

    db.session.commit()
    log_operation(session.get('username', ''), '高龄补贴', 'import',
                  f'批量导入高龄补贴：新增{imported}条、更新{updated}条、跳过{skipped}条')
    skip_hint = '（按「身份证号+补贴月份」联合去重，重复行已跳过；如需覆盖更新请选覆盖模式）' if skipped else ''
    return json_response(True, f'导入完成：新增 {imported} 条，更新 {updated} 条，跳过 {skipped} 条{skip_hint}', {
        'imported': imported, 'updated': updated, 'skipped': skipped,
        'errors': errors[:20], 'skipped_details': skipped_details,
    })
