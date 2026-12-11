# -*- coding: utf-8 -*-
"""routes/veteran.py — 退役军人服务 · 人员档案管理（166 适配《建档立卡花名册》13 核心列）。"""
import json
from datetime import datetime
from flask import Blueprint, render_template, request, session

from models import db, Veteran, Resident, Youshu, User
from utils.decorators import login_required
from utils.helpers import json_response, paginate_query, log_operation, export_excel
from utils.crypto import key_holder, sha256_hash
from utils.sensitive_fields import make_sensitive_helpers
from utils.dict_enum import get_enum
from utils.masking import mask_id_card, mask_phone, user_can_view_sensitive
from utils.schema_ensure import ensure_columns
from utils.tag_backfill import sync_resident_tags
from utils.phone_utils import normalize_phones

veteran_bp = Blueprint('veteran', __name__, template_folder='../templates')

_VETERAN_SENS_FIELDS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
    'relative_phone': ('relative_phone_enc', 'relative_phone_hash', None),
}
_decrypt, _set_enc, _clause = make_sensitive_helpers(Veteran, _VETERAN_SENS_FIELDS, key_holder)
_VET_COL_ENSURED = False


def _ensure_veteran_columns():
    global _VET_COL_ENSURED
    if _VET_COL_ENSURED:
        return
    try:
        ensure_columns('veteran', {'ext_data': 'TEXT'})
        _VET_COL_ENSURED = True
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


def _calc_service_years(enlist_date, discharge_date):
    if not enlist_date or not discharge_date:
        return None
    try:
        years = discharge_date.year - enlist_date.year
        if (discharge_date.month, discharge_date.day) < (enlist_date.month, enlist_date.day):
            years -= 1
        return max(years, 0)
    except Exception:
        return None


def _parse_date(val):
    if not val:
        return None
    s = str(val).strip()
    for fmt in ('%Y-%m-%d', '%Y-%m', '%Y/%m/%d', '%Y/%m', '%Y.%m.%d', '%Y.%m', '%Y%m%d'):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    return None


def _id_card_to_gender(id_card):
    if not id_card or len(id_card) < 18:
        return ''
    try:
        return '男' if int(id_card[16]) % 2 == 1 else '女'
    except Exception:
        return ''


def _id_card_to_birth_str(id_card):
    if not id_card or len(id_card) < 14 or not id_card[6:14].isdigit():
        return ''
    return f'{id_card[6:10]}-{id_card[10:12]}-{id_card[12:14]}'


def _get_max_serial():
    result = db.session.query(db.func.max(Veteran.serial_no)).scalar()
    return result if result else 0


def _youshu_hash_set():
    try:
        rows = db.session.query(Youshu.id_card_hash).filter(
            Youshu.status == '有效', Youshu.id_card_hash.isnot(None)
        ).all()
        return {r[0] for r in rows if r[0]}
    except Exception:
        return set()


def _filtered_query(args):
    """列表与导出共用筛选（含组合搜索框 q、身份类别、工作情况、退役类别与全部历史参数）。"""
    _ensure_veteran_columns()
    name = (args.get('name') or '').strip()
    id_card = (args.get('id_card') or '').strip()
    service_branch = (args.get('service_branch') or '').strip()
    politics_status = (args.get('politics_status') or '').strip()
    placement_status = (args.get('placement_status') or '').strip()
    key_group_category = (args.get('key_group_category') or '').strip()
    grid = (args.get('grid') or '').strip()
    enlist_date_from = (args.get('enlist_date_from') or '').strip()
    enlist_date_to = (args.get('enlist_date_to') or '').strip()
    discharge_date_from = (args.get('discharge_date_from') or '').strip()
    discharge_date_to = (args.get('discharge_date_to') or '').strip()
    service_years_min = args.get('service_years_min', type=int)
    service_years_max = args.get('service_years_max', type=int)
    retire_category = (args.get('retire_category') or '').strip()
    identity_category = (args.get('identity_category') or '').strip()
    work_status = (args.get('work_status') or '').strip()

    query = Veteran.query
    q = (args.get('q') or '').strip()
    if q:
        conds = [
            Veteran.name.like(f'%{q}%'),
            Veteran.politics_status.like(f'%{q}%'),
            Veteran.service_branch.like(f'%{q}%'),
            Veteran.grid.like(f'%{q}%'),
            Veteran.ext_data.like(f'%{q}%'),
        ]
        probe = q.upper()
        if len(probe) >= 15 and probe[:-1].isdigit() and probe[-1] in '0123456789X':
            conds.append(Veteran.id_card_hash == sha256_hash(probe))
        query = query.filter(db.or_(*conds))

    if name:
        query = query.filter(Veteran.name.like(f'%{name}%'))
    if id_card:
        query = query.filter(Veteran.id_card_hash == sha256_hash(id_card.strip().upper()))
    if service_branch:
        query = query.filter(Veteran.service_branch == service_branch)
    if politics_status:
        query = query.filter(Veteran.politics_status == politics_status)
    if placement_status:
        query = query.filter(Veteran.placement_status == placement_status)
    if retire_category:
        query = query.filter(Veteran.retire_category == retire_category)
    if key_group_category:
        query = query.filter(Veteran.key_group_category == key_group_category)
    if grid:
        query = query.filter(Veteran.grid == grid)
    if identity_category:
        query = query.filter(Veteran.ext_data.like(f'%"identity_category": "{identity_category}"%'))
    if work_status:
        query = query.filter(Veteran.ext_data.like(f'%"work_status": "{work_status}"%'))
    if enlist_date_from:
        query = query.filter(Veteran.enlist_date >= _parse_date(enlist_date_from))
    if enlist_date_to:
        query = query.filter(Veteran.enlist_date <= _parse_date(enlist_date_to))
    if discharge_date_from:
        query = query.filter(Veteran.discharge_date >= _parse_date(discharge_date_from))
    if discharge_date_to:
        query = query.filter(Veteran.discharge_date <= _parse_date(discharge_date_to))
    if service_years_min is not None:
        query = query.filter(Veteran.service_years >= service_years_min)
    if service_years_max is not None:
        query = query.filter(Veteran.service_years <= service_years_max)

    return query.order_by(Veteran.serial_no.asc(), Veteran.id.asc())


def _serialize_veteran(v, mask_sensitive=True, ys_hashes=None):
    ext = _read_ext(getattr(v, 'ext_data', None))
    raw_id = _decrypt(v, 'id_card')
    raw_phone = _decrypt(v, 'phone')
    raw_rel_phone = _decrypt(v, 'relative_phone')
    birth_date = ext.get('birth_date') or _id_card_to_birth_str(raw_id)
    work_status = ext.get('work_status') or ''
    identity_category = ext.get('identity_category') or v.retire_category or ''
    y_set = ys_hashes if ys_hashes is not None else set()
    return {
        'id': v.id,
        'serial_no': v.serial_no,
        'name': v.name or '',
        'id_card': mask_id_card(raw_id) if mask_sensitive else raw_id,
        'gender': v.gender or '',
        'nation': v.nation or '',
        'birth_date': birth_date,
        'politics_status': v.politics_status or '',
        'education': v.education or '',
        'registered_residence': v.registered_residence or '',
        'grid': v.grid or '',
        'home_address': v.home_address or '',
        'phone': mask_phone(raw_phone) if mask_sensitive else raw_phone,
        'work_status': work_status,
        'identity_category': identity_category,
        'relative_name': v.relative_name or '',
        'relative_phone': mask_phone(raw_rel_phone) if mask_sensitive else raw_rel_phone,
        'enlist_date': v.enlist_date.strftime('%Y-%m') if v.enlist_date else '',
        'discharge_date': v.discharge_date.strftime('%Y-%m') if v.discharge_date else '',
        'service_years': v.service_years,
        'service_unit': v.service_unit or '',
        'service_branch': v.service_branch or '',
        'service_rank': v.service_rank or '',
        'discharge_cert_no': v.discharge_cert_no or '',
        'household_reg_type': v.household_reg_type or '',
        'placement_status': v.placement_status or '',
        'retire_category': v.retire_category or '',
        'key_group_category': v.key_group_category or '',
        'remark': v.remark or '',
        'has_youshu': bool(v.id_card_hash and v.id_card_hash in y_set),
        'created_at': v.created_at.strftime('%Y-%m-%d %H:%M') if v.created_at else '',
    }


@veteran_bp.route('/')
@login_required
def page_list():
    _ensure_veteran_columns()
    return render_template('veteran/list.html')


@veteran_bp.route('/api/list')
@login_required
def api_list():
    _ensure_veteran_columns()
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    query = _filtered_query(request.args)
    items, total, pages = paginate_query(query, page, limit)
    ys_hashes = _youshu_hash_set()

    all_rows = Veteran.query.all()
    id_cats = set()
    work_stats = set()
    party_cnt = 0
    linked_ys = 0
    for r in all_rows:
        if r.politics_status == '中共党员':
            party_cnt += 1
        if r.id_card_hash and r.id_card_hash in ys_hashes:
            linked_ys += 1
        ext = _read_ext(getattr(r, 'ext_data', None))
        ic = ext.get('identity_category') or r.retire_category
        if ic:
            id_cats.add(ic)
        if ext.get('work_status'):
            work_stats.add(ext['work_status'])

    return json_response(success=True, data={
        'data': [_serialize_veteran(v, mask_sensitive=True, ys_hashes=ys_hashes) for v in items],
        'total': total, 'pages': pages, 'page': page, 'limit': limit,
        'summary': {
            'total_count': len(all_rows),
            'party_count': party_cnt,
            'linked_youshu_count': linked_ys,
            'identity_categories': sorted(id_cats),
            'work_statuses': sorted(work_stats),
        },
    })


@veteran_bp.route('/api/detail/<int:vid>')
@login_required
def api_detail(vid):
    _ensure_veteran_columns()
    v = db.session.get(Veteran, vid)
    if not v:
        return json_response(False, '记录不存在')
    return json_response(success=True, data=_serialize_veteran(
        v, mask_sensitive=False, ys_hashes=_youshu_hash_set()
    ))


@veteran_bp.route('/api/save', methods=['POST'])
@login_required
def api_save():
    _ensure_veteran_columns()
    form = request.form if request.form else (request.json or {})
    vid = form.get('id', type=int) if request.form else (int(form.get('id')) if form.get('id') else None)

    name = (form.get('name') or '').strip()
    id_card = (form.get('id_card') or '').strip().upper()
    if not name:
        return json_response(False, '姓名不能为空')
    if not id_card:
        return json_response(False, '身份证号码不能为空')
    if len(id_card) != 18 or (not id_card[:-1].isdigit()) or (id_card[-1] not in '0123456789X'):
        return json_response(False, '身份证号码必须为18位')

    # 093 B-8 契约保护：显式传入 retire_category 时仍按字典枚举校验
    retire_category = (form.get('retire_category') or '').strip()
    valid_retire_enum = get_enum('退役类别')
    if retire_category and retire_category not in valid_retire_enum:
        return json_response(False, '退役类别取值不合法')

    identity_category = (form.get('identity_category') or '').strip()
    if not retire_category and identity_category and identity_category in valid_retire_enum:
        retire_category = identity_category

    phone = normalize_phones((form.get('phone') or '').strip())
    rel_phone = normalize_phones((form.get('relative_phone') or '').strip())

    try:
        if vid:
            v = db.session.get(Veteran, vid)
            if not v:
                return json_response(False, '记录不存在')
        else:
            dup = Veteran.query.filter_by(id_card_hash=sha256_hash(id_card)).first()
            if dup:
                return json_response(False, '该身份证号码已在退役军人档案中存在')
            v = Veteran()
            v.serial_no = _get_max_serial() + 1
            db.session.add(v)

        v.name = name
        _set_enc(v, 'id_card', id_card)
        v.gender = (form.get('gender') or '').strip() or _id_card_to_gender(id_card)
        v.nation = (form.get('nation') or '汉族').strip() or '汉族'
        v.politics_status = (form.get('politics_status') or '').strip()
        v.education = (form.get('education') or '').strip()
        v.registered_residence = (form.get('registered_residence') or '').strip()
        v.grid = (form.get('grid') or '').strip()
        v.home_address = (form.get('home_address') or '').strip()
        _set_enc(v, 'phone', phone)
        v.relative_name = (form.get('relative_name') or '').strip()
        _set_enc(v, 'relative_phone', rel_phone)

        enlist_date = _parse_date(form.get('enlist_date'))
        discharge_date = _parse_date(form.get('discharge_date'))
        v.enlist_date = enlist_date
        v.discharge_date = discharge_date

        raw_sy = form.get('service_years')
        try:
            v.service_years = int(raw_sy) if raw_sy not in (None, '') else _calc_service_years(enlist_date, discharge_date)
        except (TypeError, ValueError):
            v.service_years = _calc_service_years(enlist_date, discharge_date)

        v.service_unit = (form.get('service_unit') or '').strip()
        v.service_branch = (form.get('service_branch') or '').strip()
        v.service_rank = (form.get('service_rank') or '').strip()
        v.discharge_cert_no = (form.get('discharge_cert_no') or '').strip()
        v.household_reg_type = (form.get('household_reg_type') or '').strip()
        v.placement_status = (form.get('placement_status') or '').strip()
        v.retire_category = retire_category
        v.key_group_category = (form.get('key_group_category') or '').strip()
        v.remark = (form.get('remark') or '').strip()

        ext = _read_ext(getattr(v, 'ext_data', None))
        if 'birth_date' in form:
            bd = (form.get('birth_date') or '').strip()
            if bd:
                ext['birth_date'] = bd
            else:
                ext.pop('birth_date', None)
        elif not ext.get('birth_date'):
            derived_bd = _id_card_to_birth_str(id_card)
            if derived_bd:
                ext['birth_date'] = derived_bd
        if 'work_status' in form:
            ws = (form.get('work_status') or '').strip()
            if ws:
                ext['work_status'] = ws
            else:
                ext.pop('work_status', None)
        if 'identity_category' in form:
            if identity_category:
                ext['identity_category'] = identity_category
            else:
                ext.pop('identity_category', None)
        v.ext_data = _write_ext(ext)

        db.session.flush()
        try:
            sync_resident_tags(v, 'veteran')
        except Exception:
            pass
        db.session.commit()
        action = 'edit' if vid else 'add'
        log_operation(
            user_name=session.get('username', ''),
            module='退伍军人管理',
            action=action,
            summary=f"{'编辑' if vid else '新增'}退伍军人: {v.name}",
        )
        return json_response(True, '保存成功', data={'id': v.id})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'保存失败: {str(e)}')


@veteran_bp.route('/api/delete/<int:vid>', methods=['POST'])
@login_required
def api_delete(vid):
    v = db.session.get(Veteran, vid)
    if not v:
        return json_response(False, '记录不存在')
    name = v.name
    try:
        db.session.delete(v)
        db.session.commit()
        log_operation(
            user_name=session.get('username', ''),
            module='退伍军人管理',
            action='delete',
            summary=f'删除退伍军人: {name}',
        )
        return json_response(True, '删除成功')
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'删除失败: {str(e)}')


@veteran_bp.route('/api/clear', methods=['POST'])
@login_required
def api_clear():
    """166：清空退役军人档案以便重新导入。"""
    _ensure_veteran_columns()
    try:
        deleted = Veteran.query.delete(synchronize_session=False)
        db.session.commit()
        log_operation(session.get('username', ''), '退伍军人管理', 'clear', f'清空退役军人档案 {deleted} 条')
        return json_response(True, f'已清空退役军人档案 {deleted} 条记录', data={'deleted': deleted})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'清空失败: {str(e)}')


@veteran_bp.route('/api/lookup')
@login_required
def api_lookup():
    """Look up resident by name or id_card for auto-fill (R12 权限脱敏)."""
    name = (request.args.get('name') or '').strip()
    id_card = (request.args.get('id_card') or '').strip()
    if not name and not id_card:
        return json_response(success=True, data=[])
    q = Resident.query
    if name:
        q = q.filter(Resident.name.like(f'%{name}%'))
    if id_card:
        q = q.filter(Resident.id_card_hash == sha256_hash(id_card.upper()))
    items = q.limit(10).all()
    uid = session.get('user_id')
    user = db.session.get(User, uid) if uid else None
    can_view = user_can_view_sensitive(user)
    data = []
    for r in items:
        raw_id = key_holder.decrypt(r.id_card_enc) if getattr(r, 'id_card_enc', None) else ''
        raw_phone = key_holder.decrypt(r.phone_enc) if getattr(r, 'phone_enc', None) else ''
        data.append({
            'id': r.id, 'name': r.name or '',
            'id_card': raw_id if can_view else mask_id_card(raw_id),
            'gender': r.gender or '', 'nation': r.nation or '',
            'phone': raw_phone if can_view else mask_phone(raw_phone),
            'address': r.address or '',
            'grid': getattr(r, 'village_group', '') or '',
        })
    return json_response(success=True, data=data)


@veteran_bp.route('/api/export')
@login_required
def api_export():
    _ensure_veteran_columns()
    items = _filtered_query(request.args).all()

    headers = [
        '序号', '姓名', '性别', '民族', '出生日期', '政治面貌', '身份证号码',
        '联系电话', '工作情况', '身份类别', '户籍地', '村居', '户籍地详细地址',
        '文化程度', '主要亲属姓名', '主要亲属联系方式', '入伍年月', '退役年月', '服役年限',
        '原服役部队', '原服役兵种', '原服役职务/军衔', '退伍证件编号', '户籍性质',
        '安置情况', '重点群体类别', '备注', '退役类别',
    ]
    rows = []
    for v in items:
        d = _serialize_veteran(v, mask_sensitive=True)
        rows.append([
            d['serial_no'] or '', d['name'], d['gender'], d['nation'], d['birth_date'],
            d['politics_status'], d['id_card'], d['phone'], d['work_status'], d['identity_category'],
            d['registered_residence'], d['grid'], d['home_address'], d['education'],
            d['relative_name'], d['relative_phone'], d['enlist_date'], d['discharge_date'],
            d['service_years'] if d['service_years'] is not None else '',
            d['service_unit'], d['service_branch'], d['service_rank'], d['discharge_cert_no'],
            d['household_reg_type'], d['placement_status'], d['key_group_category'],
            d['remark'], d['retire_category'],
        ])

    log_operation(
        user_name=session.get('username', ''),
        module='退伍军人管理',
        action='export',
        summary=f'导出退伍军人数据 {len(items)}条',
    )
    return export_excel(headers, rows, '退伍军人信息.xlsx', already_masked=True)


@veteran_bp.route('/api/template')
@login_required
def api_template():
    from utils.helpers import import_excel_template_year
    field_map = [
        {'label': '姓名', 'key': 'name', 'dict': None, 'required': True},
        {'label': '性别', 'key': 'gender', 'dict': '性别', 'required': False},
        {'label': '民族', 'key': 'nation', 'dict': '民族', 'required': False},
        {'label': '出生日期', 'key': 'birth_date', 'dict': None, 'required': False},
        {'label': '政治面貌', 'key': 'politics_status', 'dict': '政治面貌', 'required': False},
        {'label': '身份证号', 'key': 'id_card', 'dict': None, 'required': True},
        {'label': '联系电话', 'key': 'phone', 'dict': None, 'required': False},
        {'label': '工作情况', 'key': 'placement_status', 'dict': '安置情况', 'required': False},
        {'label': '身份类别', 'key': 'retire_category', 'dict': '退役类别', 'required': False},
        {'label': '户籍地', 'key': 'registered_residence', 'dict': None, 'required': False},
        {'label': '村居', 'key': 'grid', 'dict': '网格', 'required': False},
        {'label': '户籍地详细地址', 'key': 'home_address', 'dict': None, 'required': False},
        {'label': '文化程度', 'key': 'education', 'dict': '学历', 'required': False},
        {'label': '主要亲属姓名', 'key': 'relative_name', 'dict': None, 'required': False},
        {'label': '主要亲属联系方式', 'key': 'relative_phone', 'dict': None, 'required': False},
        {'label': '入伍年月', 'key': 'enlist_date', 'dict': None, 'required': False},
        {'label': '退役年月', 'key': 'discharge_date', 'dict': None, 'required': False},
        {'label': '服役年限', 'key': 'service_years', 'dict': None, 'required': False},
        {'label': '原服役部队', 'key': 'service_unit', 'dict': None, 'required': False},
        {'label': '原服役兵种', 'key': 'service_branch', 'dict': '原服役兵种', 'required': False},
        {'label': '原服役职务/军衔', 'key': 'service_rank', 'dict': None, 'required': False},
        {'label': '退伍证件编号', 'key': 'discharge_cert_no', 'dict': None, 'required': False},
        {'label': '户籍性质', 'key': 'household_reg_type', 'dict': '户籍性质', 'required': False},
        {'label': '重点群体类别', 'key': 'key_group_category', 'dict': '退役重点群体', 'required': False},
        {'label': '备注', 'key': 'remark', 'dict': None, 'required': False},
    ]
    return import_excel_template_year(field_map, '退伍军人导入模板.xlsx')


@veteran_bp.route('/api/import', methods=['POST'])
@login_required
def api_import():
    from utils.decorators import check_crypto_unlocked
    locked = check_crypto_unlocked()
    if locked is not None:
        return locked
    _ensure_veteran_columns()
    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择文件')
    mode = request.form.get('mode', 'append')
    header_row = request.form.get('header_row', type=int)
    notes = []   # 185：源表筛选/隐藏行提示，拼进回执

    try:
        from utils.spreadsheet_reader import read_spreadsheet_table
        headers, _rows = read_spreadsheet_table(
            file.filename or 'upload.xlsx', file, header_row=header_row, notes=notes
        )
        rows_iter = iter(_rows)
    except Exception as e:
        return json_response(False, f'文件解析失败: {str(e)}')

    from utils.header_aliases import build_header_index, clean_header_text
    raw_headers = {clean_header_text(h): idx for idx, h in enumerate(headers or []) if clean_header_text(h)}
    header_idx = build_header_index(headers, domain='veteran')
    has_explicit_retire_col = '退役类别' in raw_headers
    has_identity_col = '身份类别' in raw_headers
    has_work_col = '工作情况' in raw_headers
    has_explicit_placement_col = '安置情况' in raw_headers

    col_map = {
        'name': '姓名', 'id_card': '身份证号码', 'gender': '性别',
        'nation': '民族', 'birth_date': '出生日期', 'politics_status': '政治面貌',
        'education': '文化程度', 'registered_residence': '户口所在地', 'grid': '所在网格',
        'home_address': '家庭详细地址', 'phone': '本人联系方式', 'relative_name': '主要亲属姓名',
        'relative_phone': '主要亲属联系方式', 'enlist_date': '入伍年月',
        'discharge_date': '退役年月', 'service_years': '服役年限',
        'service_unit': '原服役部队', 'service_branch': '原服役兵种',
        'service_rank': '原服役职务/军衔', 'discharge_cert_no': '退伍证件编号',
        'household_reg_type': '户籍性质', 'placement_status': '安置情况',
        'retire_category': '退役类别', 'key_group_category': '重点群体类别', 'remark': '备注',
    }

    def _cell_str(row, idx):
        if idx is None or idx >= len(row) or row[idx] is None:
            return ''
        val = row[idx]
        if isinstance(val, datetime):
            return val.strftime('%Y-%m-%d')
        if isinstance(val, float) and val.is_integer():
            return str(int(val))
        return str(val).strip()

    def has_col(field_key):
        label = col_map.get(field_key)
        return label is not None and label in header_idx

    def get_val(row, field_key):
        label = col_map.get(field_key)
        if label is None or label not in header_idx:
            return ''
        return _cell_str(row, header_idx[label])

    valid_retire_enum = get_enum('退役类别')
    valid_placement_enum = get_enum('安置情况')
    imported = updated = skipped = 0
    errors = []
    max_serial = _get_max_serial()

    for row_idx, raw_row in enumerate(rows_iter, start=2):
        row = list(raw_row)
        if all(cell is None or str(cell).strip() == '' for cell in row):
            continue

        name = get_val(row, 'name')
        id_card = get_val(row, 'id_card').upper()
        if not name:
            errors.append(f'第{row_idx}行: 姓名不能为空')
            continue
        if not id_card:
            errors.append(f'第{row_idx}行: 身份证号码不能为空')
            continue

        # 语义解耦：显式「退役类别」严格按 B-8 字典校验；真实建档立卡「身份类别」无损入 ext_data 不拒导
        explicit_retire = _cell_str(row, raw_headers.get('退役类别')) if has_explicit_retire_col else ''
        identity_val = _cell_str(row, raw_headers.get('身份类别')) if has_identity_col else ''
        if explicit_retire and explicit_retire not in valid_retire_enum:
            errors.append(f'第{row_idx}行: 退役类别取值不合法')
            continue
        retire_category = explicit_retire or (identity_val if identity_val in valid_retire_enum else '')

        work_val = _cell_str(row, raw_headers.get('工作情况')) if has_work_col else ''
        explicit_placement = _cell_str(row, raw_headers.get('安置情况')) if has_explicit_placement_col else ''
        placement_val = explicit_placement or (work_val if work_val in valid_placement_enum else '')

        existing = Veteran.query.filter_by(id_card_hash=sha256_hash(id_card)).first()
        if existing:
            if mode == 'append':
                skipped += 1
                continue
            elif mode == 'overwrite':
                v = existing
            else:
                skipped += 1
                continue
        else:
            v = Veteran()
            max_serial += 1
            v.serial_no = max_serial

        is_ov = bool(existing and mode == 'overwrite')
        try:
            with db.session.begin_nested():
                if not existing:
                    db.session.add(v)
                v.name = name
                _set_enc(v, 'id_card', id_card)
                g_val = get_val(row, 'gender')
                if not is_ov or g_val:
                    v.gender = g_val or _id_card_to_gender(id_card)
                n_val = get_val(row, 'nation')
                if not is_ov or n_val:
                    v.nation = n_val or '汉族'

                for fk, attr in (
                    ('politics_status', 'politics_status'),
                    ('education', 'education'),
                    ('registered_residence', 'registered_residence'),
                    ('grid', 'grid'),
                    ('home_address', 'home_address'),
                    ('relative_name', 'relative_name'),
                    ('service_unit', 'service_unit'),
                    ('service_branch', 'service_branch'),
                    ('service_rank', 'service_rank'),
                    ('discharge_cert_no', 'discharge_cert_no'),
                    ('household_reg_type', 'household_reg_type'),
                    ('key_group_category', 'key_group_category'),
                    ('remark', 'remark'),
                ):
                    val = get_val(row, fk)
                    if not is_ov or (has_col(fk) and val):
                        setattr(v, attr, val)

                if not is_ov or placement_val:
                    if placement_val or not is_ov:
                        v.placement_status = placement_val
                if not is_ov or retire_category:
                    if retire_category or not is_ov:
                        v.retire_category = retire_category

                phone_val = normalize_phones(get_val(row, 'phone'))
                if not is_ov or (has_col('phone') and phone_val):
                    _set_enc(v, 'phone', phone_val)
                rel_phone_val = normalize_phones(get_val(row, 'relative_phone'))
                if not is_ov or (has_col('relative_phone') and rel_phone_val):
                    _set_enc(v, 'relative_phone', rel_phone_val)

                enlist_dt = _parse_date(get_val(row, 'enlist_date'))
                if not is_ov or (has_col('enlist_date') and enlist_dt):
                    v.enlist_date = enlist_dt
                disch_dt = _parse_date(get_val(row, 'discharge_date'))
                if not is_ov or (has_col('discharge_date') and disch_dt):
                    v.discharge_date = disch_dt
                raw_years = get_val(row, 'service_years')
                if not is_ov or (has_col('service_years') and raw_years) or (enlist_dt and disch_dt):
                    try:
                        v.service_years = int(raw_years) if raw_years else _calc_service_years(v.enlist_date, v.discharge_date)
                    except Exception:
                        v.service_years = _calc_service_years(v.enlist_date, v.discharge_date)

                # 建档立卡扩展字段无损入 ext_data
                ext = _read_ext(getattr(v, 'ext_data', None))
                bd_val = get_val(row, 'birth_date') or _id_card_to_birth_str(id_card)
                if bd_val and (not is_ov or has_col('birth_date') or not ext.get('birth_date')):
                    ext['birth_date'] = bd_val
                if work_val:
                    ext['work_status'] = work_val
                if identity_val:
                    ext['identity_category'] = identity_val
                elif explicit_retire and not ext.get('identity_category'):
                    ext['identity_category'] = explicit_retire
                v.ext_data = _write_ext(ext)

                db.session.flush()
                try:
                    sync_resident_tags(v, 'veteran')
                except Exception:
                    pass
            if is_ov:
                updated += 1
            else:
                imported += 1
        except Exception as e:
            errors.append(f'第{row_idx}行 ({name}): {str(e)}')
            continue

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'导入失败: {str(e)}')

    log_operation(
        user_name=session.get('username', ''),
        module='退伍军人管理',
        action='import',
        summary=f'导入退伍军人 {imported}条新增, {updated}条更新, {skipped}条跳过',
    )

    msg_parts = []
    if imported:
        msg_parts.append(f'新增 {imported} 条')
    if updated:
        msg_parts.append(f'覆盖更新 {updated} 条')
    if skipped:
        msg_parts.append(f'跳过(重复) {skipped} 条')
    msg = '、'.join(msg_parts) if msg_parts else '无变更'
    if errors:
        msg += f'<br>失败 {len(errors)} 条:<br>' + '<br>'.join(errors[:20])
        if len(errors) > 20:
            msg += f'<br>...等共{len(errors)}条错误'
    if notes:
        msg += '<br>' + '<br>'.join(notes)

    return json_response(success=(len(errors) == 0), msg=msg, data={
        'imported': imported, 'updated': updated, 'skipped': skipped, 'errors': errors[:50],
        'notes': notes,
    })
