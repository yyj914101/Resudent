# -*- coding: utf-8 -*-
"""routes/pension_retired.py — 社会保障第 4 胶囊「退休人员」（Patch 171）。

挂载于 pension_bp（/pension/retired/...），自动复用 BLUEPRINT_MODULES['pension'] = 'pension'
权限位，零角色迁移。

核心契约：
- 独立物理表 retired_persons（按 id_card_hash 唯一去重）；
- 身份证号与联系电话走 R12 字段级 Fernet 加密（明文列置 NULL）；
- 所在组统一规范为「1组 / 2组 / 3组 / 4组」；
- 17 位异常身份证容错入库并标记 verify_status='身份证异常'；编辑补全 18 位后自动重算哈希并清除异常；
- 三层轻耦合重关联机制：写入单行自动关联 + 显式一键同步按钮 + 列表页只读防遗忘横幅（need_relink_hint）。
"""
import io
import json
import re
from datetime import datetime

from flask import jsonify, render_template, request, session
from utils.header_aliases import normalize_yes_no
from sqlalchemy import or_

from models import MedicalInsurance, Resident, RetiredPerson, User, db
from routes.pension import pension_bp
from utils.crypto import key_holder, sha256_hash
from utils.decorators import login_required
from utils.helpers import export_excel, json_response, log_operation, paginate_query
from utils.masking import mask_id_card, mask_phone, user_can_view_sensitive
from utils.phone_utils import normalize_phones
from utils.sensitive_fields import make_sensitive_helpers

_RP_SENS_FIELDS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
}
_rp_decrypt, _rp_set_enc, _rp_clause = make_sensitive_helpers(
    RetiredPerson, _RP_SENS_FIELDS, key_holder
)

UNIT_TYPES = (
    '失地农民', '企业', '教育系统', '机关事业单位', '农业系统',
    '农保', '个体经营', '医疗卫生', '其他', '其他（非单位名）',
)

RETIRED_TEMPLATE_HEADERS = [
    '序号', '姓名', '性别', '身份证号', '联系电话', '退休性质', '单位类型',
    '家庭住址', '户籍地址', '所在组', '户口类型', '是否在户籍表', '是否在医保表', '备注',
]

_HEADER_MAP = {
    '姓名': 'name',
    '性别': 'gender',
    '身份证号': 'id_card',
    '身份证号码': 'id_card',
    '证件号码': 'id_card',
    '联系电话': 'phone',
    '电话': 'phone',
    '手机号': 'phone',
    '手机号码': 'phone',
    '退休性质': 'retire_nature',
    '原单位': 'retire_nature',
    '单位类型': 'unit_type',
    '家庭住址': 'home_address',
    '现住址': 'home_address',
    '住址': 'home_address',
    '户籍地址': 'hukou_address',
    '所在组': 'village_group',
    '村组': 'village_group',
    '社别': 'village_group',
    '户口类型': 'household_type',
    '是否在户籍表': 'snap_in_resident',
    '是否在医保表': 'snap_in_medical',
    '备注': 'remark',
}

_SKIP_SHEET_NAMES = {'统计', '汇总', '说明', '填表说明'}


def _ensure_table():
    """确保存量库首次访问时自动建表（幂等）。"""
    RetiredPerson.__table__.create(bind=db.engine, checkfirst=True)
    from sqlalchemy import inspect as _sqla_inspect, text as _sqla_text
    cols = {c['name'] for c in _sqla_inspect(db.engine).get_columns('retired_persons')}
    if 'status' not in cols:
        db.session.execute(_sqla_text("ALTER TABLE retired_persons ADD COLUMN status VARCHAR(10) NOT NULL DEFAULT '有效'"))
    if 'invalid_reason' not in cols:
        db.session.execute(_sqla_text("ALTER TABLE retired_persons ADD COLUMN invalid_reason VARCHAR(100)"))
    if 'status' not in cols or 'invalid_reason' not in cols:
        db.session.commit()

def _clean(val) -> str:
    if val is None:
        return ''
    s = str(val).strip()
    if s.lower() in ('none', 'nan', 'null'):
        return ''
    return s


def normalize_village_group(raw) -> str:
    """统一将纯数字组别（如 '1'、'2.0'、'3组'）规范为 '1组' / '2组' / '3组' / '4组'。"""
    s = _clean(raw)
    if not s:
        return ''
    m = re.match(r'^(\d+)(?:\.0+)?(?:组|社)?$', s)
    if m:
        return f'{int(m.group(1))}组'
    return s


def _derive_gender(id_card: str, current: str = '') -> str:
    g = _clean(current)
    if g in ('男', '女'):
        return g
    ic = _clean(id_card).upper()
    if len(ic) == 18 and ic[16].isdigit():
        return '男' if int(ic[16]) % 2 == 1 else '女'
    return g


def _verify_status_for_id(id_card: str) -> str:
    ic = _clean(id_card).upper()
    if re.match(r'^\d{17}[\dX]$', ic):
        return '正常'
    return '身份证异常'


def _can_view_sensitive() -> bool:
    uid = session.get('user_id')
    user = db.session.get(User, uid) if uid else None
    return user_can_view_sensitive(user)


def _link_single_record(item: RetiredPerson, resident_map=None, medical_hashes=None) -> tuple:
    """按 id_card_hash 单行关联居民主档与医保库。返回 (link_changed_to_linked, is_name_mismatch, is_medical_active)。"""
    h = item.id_card_hash or ''
    prev_link = item.link_status or '未关联居民'
    newly_linked = False
    name_mismatch = False

    res = None
    if h:
        if resident_map is not None:
            res = resident_map.get(h)
        else:
            res = Resident.query.filter(Resident.id_card_hash == h).first()

    if res is None:
        item.resident_id = None
        item.link_status = '未关联居民'
    else:
        item.resident_id = res.id
        if item.name and res.name and item.name.strip() != res.name.strip():
            item.link_status = '姓名不一致'
            name_mismatch = True
        else:
            item.link_status = '已关联居民'
            if prev_link != '已关联居民':
                newly_linked = True

    is_med = False
    if h:
        if medical_hashes is not None:
            is_med = h in medical_hashes
        else:
            is_med = db.session.query(MedicalInsurance.id).filter(
                MedicalInsurance.id_card_hash == h,
                MedicalInsurance.insurance_type != 'rural_pension',
            ).first() is not None
    item.in_medical_insurance = '在保' if is_med else '未参保'
    return newly_linked, name_mismatch, is_med


def _serialize(item: RetiredPerson, reveal_sensitive: bool = False) -> dict:
    id_plain = _rp_decrypt(item, 'id_card') or ''
    phone_plain = _rp_decrypt(item, 'phone') or ''
    id_disp = id_plain if reveal_sensitive else mask_id_card(id_plain)
    phone_disp = phone_plain if reveal_sensitive else mask_phone(phone_plain)
    return {
        'id': item.id,
        'name': item.name or '',
        'gender': item.gender or '',
        'id_card': id_disp,
        'id_card_plain': id_plain if reveal_sensitive else '',
        'id_card_len': len(id_plain),
        'phone': phone_disp,
        'phone_plain': phone_plain if reveal_sensitive else '',
        'retire_nature': item.retire_nature or '',
        'unit_type': item.unit_type or '',
        'home_address': item.home_address or '',
        'hukou_address': item.hukou_address or '',
        'village_group': item.village_group or '',
        'household_type': item.household_type or '',
        'snap_in_resident': item.snap_in_resident or '',
        'snap_in_medical': item.snap_in_medical or '',
        'resident_id': item.resident_id,
        'link_status': item.link_status or '未关联居民',
        'in_medical_insurance': item.in_medical_insurance or '未核验',
        'verify_status': item.verify_status or '正常',
        'remark': item.remark or '',
        'import_batch': item.import_batch or '',
        'updated_at': item.updated_at.strftime('%Y-%m-%d %H:%M') if item.updated_at else '',
    }


def _build_query():
    q = RetiredPerson.query
    keyword = _clean(request.args.get('keyword'))
    unit_type = _clean(request.args.get('unit_type'))
    village_group = _clean(request.args.get('village_group'))
    link_status = _clean(request.args.get('link_status'))
    verify_status = _clean(request.args.get('verify_status'))
    kpi_filter = _clean(request.args.get('kpi_filter'))

    if keyword:
        like = f'%{keyword}%'
        q = q.filter(or_(
            RetiredPerson.name.like(like),
            RetiredPerson.retire_nature.like(like),
            RetiredPerson.unit_type.like(like),
            RetiredPerson.id_card_hash == sha256_hash(keyword.upper()),
        ))
    if unit_type and unit_type != '全部':
        q = q.filter(RetiredPerson.unit_type == unit_type)
    if village_group == '__empty__':
        q = q.filter(or_(RetiredPerson.village_group.is_(None), RetiredPerson.village_group == ''))
    elif village_group:
        q = q.filter(RetiredPerson.village_group == normalize_village_group(village_group))
    if link_status:
        q = q.filter(RetiredPerson.link_status == link_status)
    if verify_status:
        q = q.filter(RetiredPerson.verify_status == verify_status)

    if kpi_filter == 'unlinked':
        q = q.filter(RetiredPerson.link_status == '未关联居民')
    elif kpi_filter == 'medical':
        q = q.filter(RetiredPerson.in_medical_insurance == '在保')
    elif kpi_filter == 'anomaly':
        q = q.filter(or_(
            RetiredPerson.verify_status == '身份证异常',
            RetiredPerson.link_status == '姓名不一致',
        ))
    return q


# ================================================================== 页面与查询 API


@pension_bp.route('/retired/')
@login_required
def retired_page():
    """社会保障第 4 胶囊：退休人员独立物理台账页。"""
    _ensure_table()
    return render_template('pension/retired.html')


@pension_bp.route('/retired/api/stats')
@login_required
def api_retired_stats():
    _ensure_table()
    total = RetiredPerson.query.count()
    linked = RetiredPerson.query.filter(RetiredPerson.link_status == '已关联居民').count()
    unlinked = RetiredPerson.query.filter(RetiredPerson.link_status == '未关联居民').count()
    medical_active = RetiredPerson.query.filter(RetiredPerson.in_medical_insurance == '在保').count()
    anomaly = RetiredPerson.query.filter(or_(
        RetiredPerson.verify_status == '身份证异常',
        RetiredPerson.link_status == '姓名不一致',
    )).count()

    rows = db.session.query(RetiredPerson.unit_type, db.func.count(RetiredPerson.id)).group_by(
        RetiredPerson.unit_type
    ).all()
    unit_counts = {'全部': total}
    for ut, cnt in rows:
        key = ut or '其他'
        unit_counts[key] = unit_counts.get(key, 0) + cnt

    has_residents = db.session.query(Resident.id).first() is not None
    need_relink_hint = bool(unlinked > 0 and has_residents)

    raw_groups = (
        db.session.query(RetiredPerson.village_group)
        .filter(RetiredPerson.village_group.isnot(None), RetiredPerson.village_group != '')
        .distinct().all()
    )
    def _rp_grp_key(g):
        m = re.match(r'^(\d+)', str(g or ''))
        return (0, int(m.group(1)), str(g)) if m else (1, 0, str(g))
    village_groups = sorted({r[0].strip() for r in raw_groups if r[0] and r[0].strip()}, key=_rp_grp_key)
    has_empty_group = RetiredPerson.query.filter(or_(
        RetiredPerson.village_group.is_(None), RetiredPerson.village_group == ''
    )).count() > 0

    return json_response(True, data={
        'total': total,
        'linked': linked,
        'unlinked': unlinked,
        'link_rate': round(linked / total * 100, 1) if total else 0.0,
        'medical_active': medical_active,
        'anomaly': anomaly,
        'unit_counts': unit_counts,
        'unit_types': list(UNIT_TYPES),
        'village_groups': village_groups,
        'has_empty_group': has_empty_group,
        'need_relink_hint': need_relink_hint,
    })


@pension_bp.route('/retired/api/list')
@login_required
def api_retired_list():
    _ensure_table()
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    reveal = _can_view_sensitive() and request.args.get('reveal') == '1'
    items, total, pages = paginate_query(
        _build_query().order_by(RetiredPerson.id.desc()),
        page=page,
        per_page=limit,
    )
    return jsonify({
        'success': True,
        'data': [_serialize(it, reveal_sensitive=reveal) for it in items],
        'total': total,
        'page': page,
        'pages': pages,
    })


@pension_bp.route('/retired/api/detail/<int:item_id>')
@login_required
def api_retired_detail(item_id):
    _ensure_table()
    item = db.session.get(RetiredPerson, item_id)
    if not item:
        return json_response(False, '退休人员记录不存在'), 404
    return json_response(True, data=_serialize(item, reveal_sensitive=_can_view_sensitive()))


# ================================================================== 增删改与一键重关联 API


@pension_bp.route('/retired/api/save', methods=['POST'])
@login_required
def api_retired_save():
    _ensure_table()
    payload = request.get_json(silent=True) or request.form
    item_id = int(payload.get('id') or 0)
    name = _clean(payload.get('name'))
    id_card_raw = _clean(payload.get('id_card')).upper()
    if not name:
        return json_response(False, '姓名不能为空'), 400
    if not id_card_raw:
        return json_response(False, '身份证号不能为空'), 400

    new_hash = sha256_hash(id_card_raw)
    if item_id:
        item = db.session.get(RetiredPerson, item_id)
        if not item:
            return json_response(False, '退休人员记录不存在'), 404
        dup = RetiredPerson.query.filter(
            RetiredPerson.id_card_hash == new_hash,
            RetiredPerson.id != item.id,
        ).first()
        if dup:
            return json_response(False, f'该身份证号已存在于退休人员「{dup.name}」记录中，请勿重复录入'), 400
    else:
        dup = RetiredPerson.query.filter(RetiredPerson.id_card_hash == new_hash).first()
        if dup:
            return json_response(False, f'该身份证号已存在于退休人员「{dup.name}」记录中'), 400
        item = RetiredPerson(snap_in_resident='手工新增', snap_in_medical='-')

    item.name = name
    item.gender = _derive_gender(id_card_raw, payload.get('gender'))
    _rp_set_enc(item, 'id_card', id_card_raw)
    item.id_card = None  # R12：明文列严格置 NULL

    phone_norm = normalize_phones(payload.get('phone'))
    _rp_set_enc(item, 'phone', phone_norm)
    item.phone = None

    item.unit_type = _clean(payload.get('unit_type'))
    item.retire_nature = _clean(payload.get('retire_nature'))
    item.home_address = _clean(payload.get('home_address'))
    item.hukou_address = _clean(payload.get('hukou_address'))
    item.village_group = normalize_village_group(payload.get('village_group'))
    item.household_type = _clean(payload.get('household_type'))
    item.remark = _clean(payload.get('remark'))
    item.verify_status = _verify_status_for_id(id_card_raw)

    _link_single_record(item)
    db.session.add(item)
    db.session.commit()

    action = 'edit' if item_id else 'add'
    log_operation(session.get('username', ''), '退休人员管理', action, f'保存退休人员：{item.name}（{item.verify_status}）')
    return json_response(True, '保存成功', data=_serialize(item, reveal_sensitive=_can_view_sensitive()))


@pension_bp.route('/retired/api/delete/<int:item_id>', methods=['POST'])
@login_required
def api_retired_delete(item_id):
    _ensure_table()
    item = db.session.get(RetiredPerson, item_id)
    if not item:
        return json_response(False, '退休人员记录不存在'), 404
    name = item.name
    db.session.delete(item)
    db.session.commit()
    log_operation(session.get('username', ''), '退休人员管理', 'delete', f'删除退休人员：{name}')
    return json_response(True, '已删除')


@pension_bp.route('/retired/api/batch-delete', methods=['POST'])
@login_required
def api_retired_batch_delete():
    _ensure_table()
    payload = request.get_json(silent=True) or {}
    raw_ids = request.form.getlist('ids[]') or request.form.getlist('ids') or payload.get('ids') or []
    clean_ids = []
    for v in raw_ids:
        try:
            clean_ids.append(int(v))
        except (TypeError, ValueError):
            continue
    if not clean_ids:
        return json_response(False, '请先勾选需要删除的记录'), 400
    deleted = RetiredPerson.query.filter(RetiredPerson.id.in_(clean_ids)).delete(synchronize_session=False)
    db.session.commit()
    log_operation(session.get('username', ''), '退休人员管理', 'batch_delete', f'批量删除退休人员 {deleted} 条')
    return json_response(True, f'已批量删除 {deleted} 条退休人员记录', data={'deleted': deleted})


@pension_bp.route('/retired/api/relink', methods=['POST'])
@login_required
def api_retired_relink():
    """显式一键同步关联居民主档与医保库（批量扫描并记录审计日志）。"""
    _ensure_table()
    items = RetiredPerson.query.all()
    if not items:
        return json_response(True, '当前暂无退休人员记录', data={
            'total': 0, 'newly_linked': 0, 'name_mismatch': 0, 'medical_active': 0,
        })

    hashes = [it.id_card_hash for it in items if it.id_card_hash]
    resident_map = {}
    if hashes:
        for r in Resident.query.filter(Resident.id_card_hash.in_(hashes)).all():
            if r.id_card_hash:
                resident_map[r.id_card_hash] = r

    medical_hashes = set()
    if hashes:
        rows = db.session.query(MedicalInsurance.id_card_hash).filter(
            MedicalInsurance.id_card_hash.in_(hashes),
            MedicalInsurance.insurance_type != 'rural_pension',
        ).distinct().all()
        medical_hashes = {row[0] for row in rows if row[0]}

    newly_linked = 0
    name_mismatch = 0
    medical_active = 0
    for it in items:
        nl, nm, med = _link_single_record(it, resident_map=resident_map, medical_hashes=medical_hashes)
        if nl:
            newly_linked += 1
        if nm:
            name_mismatch += 1
        if med:
            medical_active += 1

    db.session.commit()
    summary = (
        f'同步关联完成：共扫描 {len(items)} 人，新关联居民 {newly_linked} 人，'
        f'姓名不一致 {name_mismatch} 人，医保实时在保 {medical_active} 人'
    )
    log_operation(session.get('username', ''), '退休人员管理', 'relink', summary)
    return json_response(True, summary, data={
        'total': len(items),
        'newly_linked': newly_linked,
        'name_mismatch': name_mismatch,
        'medical_active': medical_active,
    })


# ================================================================== 导入 / 模板 / 导出 API


def _pick_retired_sheet(wb):
    """自动定位「退休人员台账」Sheet，跳过「统计」等汇总页。"""
    if '退休人员台账' in wb.sheetnames:
        return wb['退休人员台账']
    for sname in wb.sheetnames:
        if sname.strip() in _SKIP_SHEET_NAMES:
            continue
        ws = wb[sname]
        first_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), None) or ()
        headers = {_clean(c) for c in first_row}
        if '姓名' in headers and ('身份证号' in headers or '身份证号码' in headers):
            return ws
    return wb.active


@pension_bp.route('/retired/api/template')
@login_required
def api_retired_template():
    return export_excel(RETIRED_TEMPLATE_HEADERS, [], '退休人员导入模板.xlsx')


@pension_bp.route('/retired/api/import', methods=['POST'])
@login_required
def api_retired_import():
    """多 Sheet 批量导入（自动跳过统计页、按身份证 Upsert 去重、17位身份证容错标异常）。"""
    _ensure_table()
    up = request.files.get('file')
    if not up or not up.filename:
        return json_response(False, '请先选择需要导入的 .xlsx 文件'), 400
    if not up.filename.lower().endswith('.xlsx'):
        return json_response(False, '仅支持 .xlsx 格式（旧版 .xls/.et 请先线下另存为 .xlsx）'), 400

    raw_bytes = up.read()
    try:
        from utils.spreadsheet_reader import (
            _load_openpyxl_safe, _scan_xlsx_hidden_row_nums, _sheet_part_path, iter_xlsx_visible_rows,
        )   # 185+212：兼容 WPS 文本筛选器并默认跳过隐藏行
        wb = _load_openpyxl_safe(raw_bytes, read_only=False, data_only=True)
        hidden_map = _scan_xlsx_hidden_row_nums(raw_bytes)
    except Exception as exc:
        return json_response(False, f'Excel 解析失败：{exc}'), 400

    ws = _pick_retired_sheet(wb)
    sheet_used = ws.title
    rows = list(iter_xlsx_visible_rows(ws, hidden_map.get(_sheet_part_path(ws)), skip_hidden=True))
    if not rows:
        return json_response(False, f'工作表「{sheet_used}」为空'), 400

    raw_headers = [_clean(c) for c in rows[0]]
    col_map = {}
    extra_cols = []
    for idx, h in enumerate(raw_headers):
        if not h or h == '序号':
            continue
        if h in _HEADER_MAP:
            col_map[idx] = _HEADER_MAP[h]
        else:
            extra_cols.append((idx, h))

    if 'name' not in col_map.values() or 'id_card' not in col_map.values():
        return json_response(False, f'工作表「{sheet_used}」缺少必填列「姓名」或「身份证号」'), 400

    batch_label = _clean(request.form.get('import_batch')) or f'{datetime.now().strftime("%Y%m%d_%H%M")}_{up.filename}'

    # 预加载关联索引
    parsed_rows = []
    hashes_in_file = set()
    skipped = 0
    for r in rows[1:]:
        if not any(_clean(v) for v in r):
            continue
        rec = {}
        ext = {}
        for idx, field in col_map.items():
            rec[field] = _clean(r[idx]) if idx < len(r) else ''
        for idx, h in extra_cols:
            v = _clean(r[idx]) if idx < len(r) else ''
            if v:
                ext[h] = v
        name = rec.get('name', '')
        id_card_raw = rec.get('id_card', '').upper()
        if not name or not id_card_raw:
            skipped += 1
            continue
        h = sha256_hash(id_card_raw)
        hashes_in_file.add(h)
        parsed_rows.append((rec, ext, id_card_raw, h))

    existing_map = {}
    resident_map = {}
    medical_hashes = set()
    if hashes_in_file:
        h_list = list(hashes_in_file)
        for ex in RetiredPerson.query.filter(RetiredPerson.id_card_hash.in_(h_list)).all():
            existing_map[ex.id_card_hash] = ex
        for res in Resident.query.filter(Resident.id_card_hash.in_(h_list)).all():
            resident_map[res.id_card_hash] = res
        for (mh,) in db.session.query(MedicalInsurance.id_card_hash).filter(
            MedicalInsurance.id_card_hash.in_(h_list),
            MedicalInsurance.insurance_type != 'rural_pension',
        ).distinct().all():
            if mh:
                medical_hashes.add(mh)

    inserted = 0
    updated = 0
    anomaly_count = 0
    for rec, ext, id_card_raw, h in parsed_rows:
        item = existing_map.get(h)
        if item is None:
            item = RetiredPerson()
            existing_map[h] = item
            inserted += 1
        else:
            updated += 1

        item.name = rec['name']
        item.gender = _derive_gender(id_card_raw, rec.get('gender', ''))
        _rp_set_enc(item, 'id_card', id_card_raw)
        item.id_card = None

        phone_norm = normalize_phones(rec.get('phone', ''))
        _rp_set_enc(item, 'phone', phone_norm)
        item.phone = None

        item.retire_nature = rec.get('retire_nature', '')
        item.unit_type = rec.get('unit_type', '')
        item.home_address = rec.get('home_address', '')
        item.hukou_address = rec.get('hukou_address', '')
        item.village_group = normalize_village_group(rec.get('village_group', ''))
        item.household_type = rec.get('household_type', '')
        if rec.get('snap_in_resident'):
            item.snap_in_resident = normalize_yes_no(rec['snap_in_resident'], default=rec['snap_in_resident'])
        if rec.get('snap_in_medical'):
            item.snap_in_medical = normalize_yes_no(rec['snap_in_medical'], default=rec['snap_in_medical'])
        item.remark = rec.get('remark', '')
        item.import_batch = batch_label
        item.verify_status = _verify_status_for_id(id_card_raw)
        if item.verify_status == '身份证异常':
            anomaly_count += 1
        if ext:
            item.ext_data = json.dumps(ext, ensure_ascii=False)

        _link_single_record(item, resident_map=resident_map, medical_hashes=medical_hashes)
        db.session.add(item)

    db.session.commit()
    msg = (
        f'导入完成（工作表：{sheet_used}）：新增 {inserted} 条、更新去重 {updated} 条、'
        f'跳过空/残缺 {skipped} 条，其中身份证异常 {anomaly_count} 条'
    )
    log_operation(session.get('username', ''), '退休人员管理', 'import', msg)
    return json_response(True, msg, data={
        'sheet_used': sheet_used,
        'inserted': inserted,
        'updated': updated,
        'skipped': skipped,
        'anomaly_count': anomaly_count,
    })


@pension_bp.route('/retired/api/export')
@login_required
def api_retired_export():
    _ensure_table()
    items = _build_query().order_by(RetiredPerson.id.desc()).all()
    headers = [
        '序号', '姓名', '性别', '身份证号', '联系电话', '单位类型', '退休性质',
        '所在组', '户口类型', '家庭住址', '户籍地址',
        '系统居民关联', '原表是否在户籍表', '系统医保状态', '原表是否在医保表',
        '核查状态', '备注',
    ]
    rows = []
    for idx, it in enumerate(items, start=1):
        s = _serialize(it, reveal_sensitive=False)  # 导出默认强制脱敏
        rows.append([
            idx, s['name'], s['gender'], s['id_card'], s['phone'],
            s['unit_type'], s['retire_nature'], s['village_group'], s['household_type'],
            s['home_address'], s['hukou_address'],
            s['link_status'], s['snap_in_resident'], s['in_medical_insurance'], s['snap_in_medical'],
            s['verify_status'], s['remark'],
        ])
    log_operation(session.get('username', ''), '退休人员管理', 'export', f'导出退休人员台账（脱敏）{len(rows)} 条')
    return export_excel(headers, rows, '退休人员台账.xlsx')
