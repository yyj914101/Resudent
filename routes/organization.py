from utils.header_aliases import normalize_yes_no
import io
import json as _json
import re
from datetime import datetime
from flask import Blueprint, g, render_template, request, session, jsonify
from sqlalchemy import func
from models import db, OrganizationMember
from utils.decorators import login_required
from utils.helpers import paginate_query, json_response, log_operation, export_excel
from utils.crypto import key_holder, sha256_hash
from utils.masking import log_plaintext_access, user_should_default_plain
from utils.sensitive_fields import make_sensitive_helpers

org_bp = Blueprint('organization', __name__)

# R12 字段级加密管线（复用 utils.sensitive_fields，消除组织成员台账明文孤岛）
_ORG_SENS_FIELDS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
}
_decrypt, _set_enc, _clause = make_sensitive_helpers(OrganizationMember, _ORG_SENS_FIELDS, key_holder)

# 180：三委花名册规范机构分类（顺序与 5 个工作表一致）与民兵隔离集合
ORG_CANONICAL_TYPES = ['党委成员', '居委成员', '居务监督委员会', '居民小组长', '居民代表']
MILITIA_ORG_TYPES = ('普通民兵', '基干民兵', '民兵', '民兵连')

_GROUP_A_TYPES = {'党委成员', '居委成员'}

_HEADER_ALIAS_MAP = {
    '序号': 'serial_no',
    '编号': 'serial_no',
    '姓名': 'name',
    '性别': 'gender',
    '年龄': 'age',
    '文化': 'education',
    '文化程度': 'education',
    '学历': 'education',
    '入党时间': 'join_party_date',
    '入党日期': 'join_party_date',
    '身份证号码': 'id_card',
    '身份证号': 'id_card',
    '公民身份号码': 'id_card',
    '职位': 'position',
    '职务': 'position',
    '电话号码': 'phone',
    '联系电话': 'phone',
    '电话': 'phone',
    '手机': 'phone',
    '手机号': 'phone',
    '分工': 'division',
    '工作分工': 'division',
    '所在小组': 'village_group',
    '小组': 'village_group',
    '社别': 'village_group',
    '组别': 'village_group',
    '政治面貌': 'politics_status',
    '备注': 'remark',
}


def _clean_cell(val):
    if val is None:
        return ''
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    s = str(val).strip()
    if s.lower() in ('none', 'nan'):
        return ''
    return s


def _map_sheet_to_org_type(sheet_name):
    s = (sheet_name or '').strip()
    if not s:
        return ''
    if '党委' in s or '党支' in s or '支部' in s:
        return '党委成员'
    if '监督' in s or '监委' in s:
        return '居务监督委员会'
    if '居委' in s or '村委' in s:
        return '居委成员'
    if '小组长' in s or '社长' in s:
        return '居民小组长'
    if '代表' in s:
        return '居民代表'
    return s[:50]


def _read_workbook_sheets(file_bytes, filename=''):
    """读取 .xlsx / .xls 全部工作表为 {sheet_name: [[cell, ...], ...]}。"""
    ext = (filename or '').lower().rsplit('.', 1)[-1] if '.' in (filename or '') else 'xlsx'
    sheets = []
    if ext == 'xls':
        import xlrd
        book = xlrd.open_workbook(file_contents=file_bytes)
        for sh in book.sheets():
            rows = []
            for r in range(sh.nrows):
                rows.append([_clean_cell(sh.cell_value(r, c)) for c in range(sh.ncols)])
            sheets.append((sh.name, rows))
    else:
        from utils.spreadsheet_reader import (
            _load_openpyxl_safe, _scan_xlsx_hidden_row_nums, _sheet_part_path, iter_xlsx_visible_rows,
        )   # 185+212：兼容 WPS 文本筛选器并默认跳过隐藏行
        wb = _load_openpyxl_safe(file_bytes, read_only=False, data_only=True)
        hidden_map = _scan_xlsx_hidden_row_nums(file_bytes)
        for name in wb.sheetnames:
            ws = wb[name]
            rows = []
            for row in iter_xlsx_visible_rows(ws, hidden_map.get(_sheet_part_path(ws)), skip_hidden=True):
                rows.append([_clean_cell(v) for v in row])
            sheets.append((name, rows))
    return sheets


def _parse_sheet_rows(sheet_name, raw_rows):
    """定位含「姓名」的表头行并提取规范字段记录。"""
    header_idx = None
    col_map = {}
    raw_headers = []
    for idx, row in enumerate(raw_rows[:12]):
        norm = [re.sub(r'\s+', '', c) for c in row]
        if any(c in ('姓名', '成员姓名') for c in norm):
            header_idx = idx
            raw_headers = [c for c in norm if c]
            for c_idx, h in enumerate(norm):
                if h == '成员姓名':
                    col_map[c_idx] = 'name'
                elif h in _HEADER_ALIAS_MAP:
                    col_map[c_idx] = _HEADER_ALIAS_MAP[h]
            break

    org_type = _map_sheet_to_org_type(sheet_name)
    group = 'A组' if org_type in _GROUP_A_TYPES else 'B组'
    if header_idx is None:
        return {
            'sheet_name': sheet_name,
            'org_type': org_type,
            'group': group,
            'headers': [],
            'records': [],
        }

    records = []
    for row in raw_rows[header_idx + 1:]:
        if not any(row):
            continue
        rec = {}
        for c_idx, field in col_map.items():
            if c_idx < len(row):
                rec[field] = row[c_idx]
        name = re.sub(r'\s+', '', rec.get('name', ''))
        if not name or name in ('姓名', '合计', '总计', '小计') or len(name) > 20:
            continue
        rec['name'] = name
        # 身份证与手机号去空白
        if rec.get('id_card'):
            rec['id_card'] = re.sub(r'\s+', '', rec['id_card']).upper()
        if rec.get('phone'):
            rec['phone'] = re.sub(r'\s+', '', rec['phone'])
        # 党委成员默认政治面貌补全
        if org_type == '党委成员' and not rec.get('politics_status'):
            rec['politics_status'] = '中共党员'
        rec['org_type'] = org_type
        rec['source_table_code'] = sheet_name[:60]
        records.append(rec)

    return {
        'sheet_name': sheet_name,
        'org_type': org_type,
        'group': group,
        'headers': raw_headers,
        'records': records,
    }


def _collect_org_types(scope='org'):
    """180：纯物理表口径收集机构分类（scope=org 严格排除民兵，优先按规范 5 类排序）。"""
    q = (OrganizationMember.query
         .with_entities(OrganizationMember.org_type, func.min(OrganizationMember.id))
         .filter(OrganizationMember.org_type != ''))
    if scope == 'org':
        q = q.filter(~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))
    elif scope == 'militia':
        q = q.filter(OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))
    rows = q.group_by(OrganizationMember.org_type).order_by(func.min(OrganizationMember.id)).all()

    seen = set()
    result = []
    if scope == 'org':
        for t in ORG_CANONICAL_TYPES:
            seen.add(t)
            result.append(t)
    for ot, _min_id in rows:
        t = str(ot or '').strip()
        if t and t not in seen:
            seen.add(t)
            result.append(t)
    return result


def _org_counts_by_type():
    """统计组织架构（不含民兵）各分类人数。"""
    rows = (OrganizationMember.query
            .with_entities(OrganizationMember.org_type, func.count(OrganizationMember.id))
            .filter(~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))
            .group_by(OrganizationMember.org_type)
            .all())
    counts = {t: 0 for t in ORG_CANONICAL_TYPES}
    total = 0
    for ot, cnt in rows:
        c = int(cnt or 0)
        total += c
        if ot:
            counts[ot] = c
    counts['ALL'] = total
    return counts


def _serialize_member(m):
    extra = {}
    raw_extra = getattr(m, 'extra_info', None)
    if raw_extra:
        try:
            parsed = _json.loads(raw_extra)
            if isinstance(parsed, dict):
                extra = parsed
        except (TypeError, ValueError):
            extra = {}
    return {
        'id': m.id,
        'org_type': m.org_type or '',
        'serial_no': getattr(m, 'serial_no', None) or '',
        'name': m.name or '',
        'gender': getattr(m, 'gender', None) or '',
        'age': getattr(m, 'age', None) or '',
        'education': getattr(m, 'education', None) or '',
        'join_party_date': getattr(m, 'join_party_date', None) or '',
        'position': m.position or '',
        'division': getattr(m, 'division', None) or '',
        'village_group': getattr(m, 'village_group', None) or '',
        'id_card': _decrypt(m, 'id_card'),
        'phone': _decrypt(m, 'phone'),
        'politics_status': m.politics_status or '',
        'start_date': m.start_date.strftime('%Y-%m-%d') if m.start_date else '',
        'end_date': m.end_date.strftime('%Y-%m-%d') if m.end_date else '',
        'is_current': bool(m.is_current),
        'remark': getattr(m, 'remark', None) or '',
        'extra_info': extra,
        'source_table_code': getattr(m, 'source_table_code', None) or '',
    }


@org_bp.route('/')
@login_required
def list():
    """组织架构独立物理表主页（自动排除民兵，保留 5 大规范分类分栏）。"""
    q = OrganizationMember.query.filter(~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))
    total = q.count()
    current = q.filter(OrganizationMember.is_current == True).count()  # noqa: E712
    return render_template(
        'organization/list.html',
        head_total=total,
        head_current=current,
        org_types=_collect_org_types('org'),
        org_counts=_org_counts_by_type(),
    )


@org_bp.route('/militia')
@login_required
def militia_page():
    """180：民兵管理独立胶囊页（与组织架构三委花名册完全隔离）。"""
    q = OrganizationMember.query.filter(OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))
    total = q.count()
    current = q.filter(OrganizationMember.is_current == True).count()  # noqa: E712
    return render_template(
        'organization/militia.html',
        head_total=total,
        head_current=current,
    )


@org_bp.route('/api/org-types')
@login_required
def api_org_types():
    scope = request.args.get('scope', 'org').strip() or 'org'
    dynamic_types = _collect_org_types(scope)
    return json_response(True, '', {
        'types': dynamic_types,
        'form_types': dynamic_types,
        'counts': _org_counts_by_type() if scope == 'org' else {},
    })


@org_bp.route('/api/list')
@login_required
def api_list():
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    scope = request.args.get('scope', '').strip()
    org_type = request.args.get('org_type', '').strip()
    is_current = request.args.get('is_current', '').strip()
    name = request.args.get('name', '').strip()

    query = OrganizationMember.query.order_by(OrganizationMember.is_current.desc(), OrganizationMember.id.asc())

    if scope == 'org':
        query = query.filter(~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))
    elif scope == 'militia':
        query = query.filter(OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))

    if org_type:
        query = query.filter(OrganizationMember.org_type == org_type)
    if is_current != '':
        val = True if is_current in ('1', 'true', 'True') else False
        query = query.filter(OrganizationMember.is_current == val)
    if name:
        like_kw = f'%{name}%'
        query = query.filter(
            db.or_(
                OrganizationMember.name.like(like_kw),
                OrganizationMember.position.like(like_kw),
                OrganizationMember.division.like(like_kw),
                OrganizationMember.village_group.like(like_kw),
                OrganizationMember.extra_info.like(like_kw),
            )
        )

    items, total, pages = paginate_query(query, page, limit)
    data = [_serialize_member(m) for m in items]

    eff_scope = scope or ('militia' if org_type in MILITIA_ORG_TYPES else 'org')
    if data and user_should_default_plain(g.get('current_user')):
        log_plaintext_access(
            g.get('current_user'),
            'militia' if eff_scope == 'militia' else 'organization',
            'default',
            count=len(data),
        )
    return jsonify({
        'success': True,
        'data': data,
        'total': total,
        'page': page,
        'limit': limit,
        'pages': pages,
        'org_types': _collect_org_types(eff_scope),
        'counts': _org_counts_by_type() if eff_scope == 'org' else {},
    })


@org_bp.route('/api/save', methods=['POST'])
@login_required
def api_save():
    record_id = request.form.get('id', type=int)
    org_type = request.form.get('org_type', '').strip()
    serial_no = request.form.get('serial_no', '').strip()
    name = request.form.get('name', '').strip()
    gender = request.form.get('gender', '').strip()
    age = request.form.get('age', '').strip()
    education = request.form.get('education', '').strip()
    join_party_date = request.form.get('join_party_date', '').strip()
    position = request.form.get('position', '').strip()
    division = request.form.get('division', '').strip()
    village_group = request.form.get('village_group', '').strip()
    id_card = request.form.get('id_card', '').strip()
    phone = request.form.get('phone', '').strip()
    politics_status = request.form.get('politics_status', '').strip()
    start_date_str = request.form.get('start_date', '').strip()
    end_date_str = request.form.get('end_date', '').strip()
    remark = request.form.get('remark', '').strip()
    is_current = request.form.get('is_current', '0') in ('1', 'true', 'True', 'on')

    if not org_type or not name:
        return json_response(False, '机构分类和姓名为必填项')

    start_date = None
    if start_date_str:
        try:
            start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
        except ValueError:
            return json_response(False, '开始日期格式错误')

    end_date = None
    if end_date_str:
        try:
            end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
        except ValueError:
            return json_response(False, '结束日期格式错误')

    # 民兵专项扩展字段支持（是否为退役军人 / 工作单位及职务 / 是否为两委成员）
    extra_updates = {}
    for form_k, json_k in (
        ('is_veteran', '是否为退役军人'),
        ('work_unit', '工作单位及职务'),
        ('is_two_committee', '是否为“两委”成员'),
    ):
        if form_k in request.form:
            _raw_v = request.form.get(form_k, '').strip()
            extra_updates[json_k] = normalize_yes_no(_raw_v, default=_raw_v) if form_k in ('is_veteran', 'is_two_committee') else _raw_v

    try:
        if record_id:
            record = OrganizationMember.query.get(record_id)
            if not record:
                return json_response(False, '记录不存在')
            record.org_type = org_type
            record.serial_no = serial_no
            record.name = name
            record.gender = gender
            record.age = age
            record.education = education
            record.join_party_date = join_party_date
            record.position = position
            record.division = division
            record.village_group = village_group
            _set_enc(record, 'id_card', id_card)
            _set_enc(record, 'phone', phone)
            record.politics_status = politics_status
            record.start_date = start_date
            record.end_date = end_date
            record.remark = remark
            record.is_current = is_current
            if extra_updates:
                cur_extra = {}
                if record.extra_info:
                    try:
                        cur_extra = _json.loads(record.extra_info) or {}
                    except (TypeError, ValueError):
                        cur_extra = {}
                cur_extra.update(extra_updates)
                record.extra_info = _json.dumps(cur_extra, ensure_ascii=False)
            log_operation(session.get('username', ''), '组织管理', '编辑', f'编辑成员: {name}（{org_type}）')
        else:
            record = OrganizationMember(
                org_type=org_type,
                serial_no=serial_no,
                name=name,
                gender=gender,
                age=age,
                education=education,
                join_party_date=join_party_date,
                position=position,
                division=division,
                village_group=village_group,
                politics_status=politics_status,
                start_date=start_date,
                end_date=end_date,
                remark=remark,
                is_current=is_current,
                extra_info=_json.dumps(extra_updates, ensure_ascii=False) if extra_updates else None,
            )
            _set_enc(record, 'id_card', id_card)
            _set_enc(record, 'phone', phone)
            db.session.add(record)
            log_operation(session.get('username', ''), '组织管理', '新增', f'新增成员: {name}（{org_type}）')

        db.session.commit()
        return json_response(True, '保存成功')
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'保存失败: {str(e)}')


@org_bp.route('/api/delete/<int:record_id>', methods=['POST'])
@login_required
def api_delete(record_id):
    record = OrganizationMember.query.get(record_id)
    if not record:
        return json_response(False, '记录不存在')
    try:
        name = record.name
        db.session.delete(record)
        db.session.commit()
        log_operation(session.get('username', ''), '组织管理', '删除', f'删除组织成员: {name}')
        return json_response(True, '删除成功')
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'删除失败: {str(e)}')


@org_bp.route('/api/import-roster/sheets', methods=['POST'])
@login_required
def api_import_roster_sheets():
    """180：预解析《社区三委、小组长、居民代表成员花名册》多工作表清单。"""
    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择三委花名册 Excel 文件（.xlsx / .xls）'), 400
    if not f.filename.lower().endswith(('.xlsx', '.xls')):
        return json_response(False, '仅支持 .xlsx 或 .xls 格式'), 400
    try:
        raw_sheets = _read_workbook_sheets(f.read(), f.filename)
    except Exception as exc:
        return json_response(False, f'解析工作簿失败：{exc}'), 400

    sheets_meta = []
    for sh_name, rows in raw_sheets:
        parsed = _parse_sheet_rows(sh_name, rows)
        sheets_meta.append({
            'sheet_name': parsed['sheet_name'],
            'org_type': parsed['org_type'],
            'group': parsed['group'],
            'row_count': len(parsed['records']),
            'headers': parsed['headers'],
        })
    return json_response(True, f'已识别 {len(sheets_meta)} 个工作表', data={'sheets': sheets_meta})


@org_bp.route('/api/import-roster', methods=['POST'])
@login_required
def api_import_roster():
    """180：多 Sheet 勾选直导《三委花名册》至物理表 organization_members（零软表 V2 依赖）。"""
    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择三委花名册 Excel 文件'), 400
    if not f.filename.lower().endswith(('.xlsx', '.xls')):
        return json_response(False, '仅支持 .xlsx 或 .xls 格式'), 400

    picked_raw = request.form.get('sheet_names', '').strip()
    picked_set = None
    if picked_raw:
        try:
            arr = _json.loads(picked_raw)
            if isinstance(arr, (tuple, type([]))) and arr:
                picked_set = {str(x) for x in arr}
        except (TypeError, ValueError):
            picked_set = {s.strip() for s in picked_raw.split(',') if s.strip()}

    try:
        raw_sheets = _read_workbook_sheets(f.read(), f.filename)
    except Exception as exc:
        return json_response(False, f'解析工作簿失败：{exc}'), 400

    inserted, updated, sheet_done = 0, 0, 0
    per_sheet = []
    try:
        for sh_name, rows in raw_sheets:
            if picked_set is not None and sh_name not in picked_set:
                continue
            parsed = _parse_sheet_rows(sh_name, rows)
            if not parsed['records']:
                continue
            sheet_done += 1
            org_type = parsed['org_type']
            existing_rows = OrganizationMember.query.filter_by(org_type=org_type).all()
            by_hash = {m.id_card_hash: m for m in existing_rows if m.id_card_hash}
            by_name = {m.name: m for m in existing_rows if m.name}

            s_ins, s_upd = 0, 0
            for item in parsed['records']:
                id_card = item.get('id_card') or ''
                id_h = sha256_hash(id_card) if id_card else None
                rec = (by_hash.get(id_h) if id_h else None) or by_name.get(item['name'])
                if rec is None:
                    rec = OrganizationMember(
                        org_type=org_type,
                        serial_no=item.get('serial_no') or '',
                        name=item['name'],
                        gender=item.get('gender') or '',
                        age=item.get('age') or '',
                        education=item.get('education') or '',
                        join_party_date=item.get('join_party_date') or '',
                        position=item.get('position') or '',
                        division=item.get('division') or '',
                        village_group=item.get('village_group') or '',
                        politics_status=item.get('politics_status') or '',
                        remark=item.get('remark') or '',
                        source_table_code=item.get('source_table_code') or sh_name[:60],
                        is_current=True,
                    )
                    db.session.add(rec)
                    by_name[item['name']] = rec
                    if id_h:
                        by_hash[id_h] = rec
                    inserted += 1
                    s_ins += 1
                else:
                    for attr in ('serial_no', 'gender', 'age', 'education', 'join_party_date',
                                 'position', 'division', 'village_group', 'politics_status', 'remark'):
                        val = item.get(attr)
                        if val:
                            setattr(rec, attr, val)
                    rec.source_table_code = item.get('source_table_code') or sh_name[:60]
                    rec.is_current = True
                    updated += 1
                    s_upd += 1
                if id_card:
                    _set_enc(rec, 'id_card', id_card)
                if item.get('phone'):
                    _set_enc(rec, 'phone', item['phone'])
            per_sheet.append({'sheet_name': sh_name, 'org_type': org_type, 'inserted': s_ins, 'updated': s_upd})

        db.session.commit()
        total_now = OrganizationMember.query.filter(~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES)).count()
        cur_now = OrganizationMember.query.filter(
            ~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES),
            OrganizationMember.is_current == True,  # noqa: E712
        ).count()
        log_operation(
            session.get('username', ''), '组织管理', '导入',
            f'多 Sheet 直导三委花名册：{sheet_done} 个工作表，新增 {inserted} 人、更新 {updated} 人'
        )
        return json_response(
            True,
            f'已导入 {sheet_done} 个工作表：新增 {inserted} 人、更新 {updated} 人',
            data={
                'sheets': sheet_done,
                'inserted': inserted,
                'updated': updated,
                'details': per_sheet,
                'total': total_now,
                'current': cur_now,
                'counts': _org_counts_by_type(),
            },
        )
    except Exception as exc:
        db.session.rollback()
        return json_response(False, f'导入失败：{exc}'), 400


@org_bp.route('/api/export')
@login_required
def api_export():
    scope = request.args.get('scope', 'org').strip() or 'org'
    org_type = request.args.get('org_type', '').strip()
    is_current = request.args.get('is_current', '').strip()

    query = OrganizationMember.query.order_by(OrganizationMember.is_current.desc(), OrganizationMember.id.asc())
    if scope == 'militia':
        query = query.filter(OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))
    elif scope == 'org':
        query = query.filter(~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES))
    if org_type:
        query = query.filter(OrganizationMember.org_type == org_type)
    if is_current != '':
        val = True if is_current in ('1', 'true', 'True') else False
        query = query.filter(OrganizationMember.is_current == val)

    items = query.all()
    if scope == 'militia':
        headers = ['序号', '姓名', '职务', '政治面貌', '身份证号', '联系电话', '是否为退役军人', '工作单位及职务', '是否为两委成员', '状态']
        rows = []
        for idx, m in enumerate(items, 1):
            ex = {}
            if m.extra_info:
                try:
                    ex = _json.loads(m.extra_info) or {}
                except (TypeError, ValueError):
                    ex = {}
            rows.append([
                m.serial_no or str(idx), m.name or '', m.position or '', m.politics_status or '',
                _decrypt(m, 'id_card'), _decrypt(m, 'phone'),
                ex.get('是否为退役军人', ''), ex.get('工作单位及职务', ''), ex.get('是否为“两委”成员', ''),
                '在编' if m.is_current else '离编',
            ])
        return export_excel(headers, rows, filename='民兵花名册.xlsx')

    headers = ['机构分类', '序号', '姓名', '性别', '年龄', '文化程度', '入党时间',
               '职务/职位', '分工', '所在小组', '政治面貌', '身份证号', '联系电话', '备注', '是否现任']
    rows = []
    for m in items:
        rows.append([
            m.org_type or '', m.serial_no or '', m.name or '', m.gender or '', m.age or '',
            m.education or '', m.join_party_date or '', m.position or '', m.division or '',
            m.village_group or '', m.politics_status or '', _decrypt(m, 'id_card'),
            _decrypt(m, 'phone'), m.remark or '', '是' if m.is_current else '否',
        ])
    return export_excel(headers, rows, filename='组织架构花名册.xlsx')


@org_bp.route('/api/sync-from-softtables', methods=['POST'])
@login_required
def api_sync_from_softtables():
    """保留接口向后兼容，提示已升级为物理表多 Sheet 直导。"""
    from utils.org_sync import sync_all_org_tables_to_members
    res = sync_all_org_tables_to_members()
    total = OrganizationMember.query.filter(~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES)).count()
    current = OrganizationMember.query.filter(
        ~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES),
        OrganizationMember.is_current == True,  # noqa: E712
    ).count()
    res['total'] = total
    res['current'] = current
    return json_response(True, f'已扫描 {res["tables"]} 张表：新增 {res["inserted"]} 人、更新 {res["updated"]} 人', res)


@org_bp.route('/api/import-militia', methods=['POST'])
@login_required
def api_import_militia():
    """站内直导《普通民兵花名册.xlsx》入民兵独立台账（org_type 默认「普通民兵」，R12 加密）。"""
    from utils.kv_sheet_extractor import extract_militia_roster
    from utils.header_aliases import normalize_yes_no

    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择普通民兵花名册 .xlsx 文件'), 400
    if not f.filename.lower().endswith('.xlsx'):
        return json_response(False, '仅支持 .xlsx 格式'), 400
    org_type = (request.form.get('org_type') or '普通民兵').strip()[:50] or '普通民兵'
    try:
        items = extract_militia_roster(f.read())
    except Exception as exc:
        return json_response(False, f'解析花名册失败：{exc}'), 400
    if not items:
        return json_response(False, '未识别到有效民兵记录（请确认表头含「姓名」列）'), 400

    existing = {
        m.name: m
        for m in OrganizationMember.query.filter_by(org_type=org_type).all()
        if m.name
    }
    imported, updated = 0, 0
    try:
        for idx, row in enumerate(items, 1):
            name = row['name']
            rec = existing.get(name)
            extra = row.get('extra') or {}
            for _yn_key in ('是否为退役军人', '是否为“两委”成员', '是否为"两委"成员'):
                if _yn_key in extra:
                    _nv = normalize_yes_no(extra.get(_yn_key))
                    if _nv:
                        extra[_yn_key] = _nv
            serial_no = str(extra.get('序号') or idx)
            if rec is None:
                rec = OrganizationMember(
                    org_type=org_type,
                    serial_no=serial_no,
                    name=name,
                    position=row.get('position') or '',
                    politics_status=row.get('politics_status') or '',
                    is_current=True,
                )
                db.session.add(rec)
                existing[name] = rec
                imported += 1
            else:
                if serial_no:
                    rec.serial_no = serial_no
                if row.get('position'):
                    rec.position = row['position']
                if row.get('politics_status'):
                    rec.politics_status = row['politics_status']
                rec.is_current = True
                updated += 1
            if row.get('id_card'):
                _set_enc(rec, 'id_card', row['id_card'])
            if row.get('phone'):
                _set_enc(rec, 'phone', row['phone'])
            if extra and hasattr(rec, 'extra_info'):
                rec.extra_info = _json.dumps(extra, ensure_ascii=False)
        db.session.commit()
        active_total = OrganizationMember.query.filter_by(org_type=org_type, is_current=True).count()
        log_operation(session.get('username', ''), '民兵管理', '导入',
                      f'站内直导「{org_type}」：新增 {imported} 人，更新 {updated} 条（当前在册共 {active_total} 人）')
        return json_response(True, f'已成功导入「{org_type}」：新增 {imported} 人，更新 {updated} 条（当前在册共 {active_total} 人）', data={
            'imported': imported,
            'updated': updated,
            'total': active_total,
            'active_total': active_total,
            'org_type': org_type,
        })
    except Exception as exc:
        db.session.rollback()
        return json_response(False, f'导入失败：{exc}'), 400


@org_bp.route('/api/clear-by-type', methods=['POST'])
@login_required
def api_clear_by_type():
    """按机构分类清空成员（__ORG_ALL__ 清空全部三委成员且严格保护民兵；指定分类仅清空该分类）。"""
    payload = request.get_json(silent=True) or {}
    org_type = (payload.get('org_type') or '普通民兵').strip()
    if not org_type:
        return json_response(False, '请指定要清空的机构分类'), 400
    if org_type == '__ORG_ALL__':
        deleted = OrganizationMember.query.filter(
            ~OrganizationMember.org_type.in_(MILITIA_ORG_TYPES)
        ).delete(synchronize_session=False)
        db.session.commit()
        log_operation(session.get('username', ''), '组织管理', '删除',
                      f'清空全部组织架构成员（不含民兵，共 {deleted} 人）')
        return json_response(True, f'已清空组织架构共 {deleted} 人（民兵台账不受影响）',
                             data={'deleted': int(deleted or 0), 'counts': _org_counts_by_type()})

    deleted = OrganizationMember.query.filter_by(org_type=org_type).delete(synchronize_session=False)
    db.session.commit()
    log_operation(session.get('username', ''), '组织管理', '删除',
                  f'清空机构分类「{org_type}」（共 {deleted} 人）')
    return json_response(True, f'已清空「{org_type}」共 {deleted} 人',
                         data={'deleted': int(deleted or 0), 'counts': _org_counts_by_type()})
