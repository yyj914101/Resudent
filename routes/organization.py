from flask import Blueprint, render_template, request, session, jsonify
from models import db, OrganizationMember
from utils.decorators import login_required
from utils.helpers import paginate_query, json_response, log_operation, export_excel
from utils.crypto import key_holder, sha256_hash
from utils.sensitive_fields import make_sensitive_helpers
from datetime import datetime

org_bp = Blueprint('organization', __name__)

# R12 字段级加密管线（复用 utils.sensitive_fields，消除组织成员台账明文孤岛）
_ORG_SENS_FIELDS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
}
_decrypt, _set_enc, _clause = make_sensitive_helpers(OrganizationMember, _ORG_SENS_FIELDS, key_holder)


def _collect_org_types():
    """147/151：收集动态机构分类（挂入 organization 的软表名推断 + 成员库实际 org_type 去重）。

    彻底移除静态「机构类型」字典兜底依赖：空库返回空列表，不泄露字典分类；
    dict_seed.py 种子原样保留（test_080 字典契约不回退，仅本页不再消费）。
    """
    from sqlalchemy import func
    from models import DynamicTable
    from utils.org_sync import infer_org_type

    seen = set()
    dynamic_types = []

    def _add(t):
        t = str(t or '').strip()
        if t and t not in seen:
            seen.add(t)
            dynamic_types.append(t)

    tables = (DynamicTable.query.filter_by(module_key='organization')
              .order_by(DynamicTable.id.asc()).all())
    for t in tables:
        _add(infer_org_type(t.name))

    rows = (OrganizationMember.query
            .with_entities(OrganizationMember.org_type, func.min(OrganizationMember.id))
            .filter(OrganizationMember.org_type != '')
            .group_by(OrganizationMember.org_type)
            .order_by(func.min(OrganizationMember.id)).all())
    for ot, _min_id in rows:
        _add(ot)
    return dynamic_types


@org_bp.route('/')
@login_required
def list():
    # 075 RC-19：副标题「共 N 人 · 现任 M 人」（is_current 为现任口径）
    total = OrganizationMember.query.count()
    current = OrganizationMember.query.filter(OrganizationMember.is_current == True).count()  # noqa: E712
    # 151：首屏 SSR 直接注入动态 org_types，确保筛选框与 datalist 零延迟有值
    return render_template('organization/list.html', head_total=total, head_current=current,
                           org_types=_collect_org_types())


@org_bp.route('/api/org-types')
@login_required
def api_org_types():
    """147/151：动态机构分类列表——按已同步的机构软表与成员库实际 org_type 驱动，不再写死字典。"""
    dynamic_types = _collect_org_types()
    return json_response(True, '', {'types': dynamic_types, 'form_types': dynamic_types})


@org_bp.route('/api/list')
@login_required
def api_list():
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 20, type=int)
    org_type = request.args.get('org_type', '').strip()
    is_current = request.args.get('is_current', '').strip()
    name = request.args.get('name', '').strip()

    query = OrganizationMember.query.order_by(OrganizationMember.is_current.desc(), OrganizationMember.id.desc())

    if org_type:
        query = query.filter(OrganizationMember.org_type == org_type)
    if is_current != '':
        val = True if is_current in ('1', 'true', 'True') else False
        query = query.filter(OrganizationMember.is_current == val)
    if name:
        query = query.filter(OrganizationMember.name.like(f'%{name}%'))

    items, total, pages = paginate_query(query, page, limit)
    import json as _json
    from models import DynamicTable
    src_codes = {getattr(m, 'source_table_code', None) for m in items if getattr(m, 'source_table_code', None)}
    src_map = {}
    if src_codes:
        for dt in DynamicTable.query.filter(DynamicTable.code.in_(src_codes)).all():
            src_map[dt.code] = dt.name

    data = []
    for m in items:
        extra = {}
        raw_extra = getattr(m, 'extra_info', None)
        if raw_extra:
            try:
                parsed_extra = _json.loads(raw_extra)
                if isinstance(parsed_extra, dict):
                    extra = parsed_extra
            except (TypeError, ValueError):
                extra = {}
        sc = getattr(m, 'source_table_code', None) or ''
        valid_sc = sc if sc in src_map else ''
        data.append({
            'id': m.id,
            'org_type': m.org_type or '',
            'name': m.name or '',
            'position': m.position or '',
            'id_card': _decrypt(m, 'id_card'),
            'phone': _decrypt(m, 'phone'),
            'politics_status': m.politics_status or '',
            'start_date': m.start_date.strftime('%Y-%m-%d') if m.start_date else '',
            'end_date': m.end_date.strftime('%Y-%m-%d') if m.end_date else '',
            'is_current': m.is_current,
            'extra_info': extra,
            'source_table_code': valid_sc,
            'source_table_name': src_map.get(valid_sc, ''),
        })

    return jsonify({
        'success': True,
        'data': data,
        'total': total,
        'page': page,
        'limit': limit,
        'pages': pages,
        # 151：api_list 顺带回传动态 org_types（三重保障之二——前端任一时机都能拿到最新分类）
        'org_types': _collect_org_types(),
    })


@org_bp.route('/api/save', methods=['POST'])
@login_required
def api_save():
    record_id = request.form.get('id', type=int)
    org_type = request.form.get('org_type', '').strip()
    name = request.form.get('name', '').strip()
    position = request.form.get('position', '').strip()
    id_card = request.form.get('id_card', '').strip()
    phone = request.form.get('phone', '').strip()
    politics_status = request.form.get('politics_status', '').strip()
    start_date_str = request.form.get('start_date', '').strip()
    end_date_str = request.form.get('end_date', '').strip()
    is_current = request.form.get('is_current', '0') in ('1', 'true', 'True')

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

    try:
        if record_id:
            record = OrganizationMember.query.get(record_id)
            if not record:
                return json_response(False, '记录不存在')
            record.org_type = org_type
            record.name = name
            record.position = position
            _set_enc(record, 'id_card', id_card)
            _set_enc(record, 'phone', phone)
            record.politics_status = politics_status
            record.start_date = start_date
            record.end_date = end_date
            record.is_current = is_current
            log_operation(session.get('username', ''), '组织管理', '编辑', f'编辑组织成员: {name}')
        else:
            record = OrganizationMember(
                org_type=org_type, name=name, position=position,
                politics_status=politics_status,
                start_date=start_date, end_date=end_date, is_current=is_current,
            )
            _set_enc(record, 'id_card', id_card)
            _set_enc(record, 'phone', phone)
            db.session.add(record)
            log_operation(session.get('username', ''), '组织管理', '新增', f'新增组织成员: {name}')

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


@org_bp.route('/api/export')
@login_required
def api_export():
    org_type = request.args.get('org_type', '').strip()
    is_current = request.args.get('is_current', '').strip()

    query = OrganizationMember.query.order_by(OrganizationMember.is_current.desc(), OrganizationMember.id.desc())
    if org_type:
        query = query.filter(OrganizationMember.org_type == org_type)
    if is_current != '':
        val = True if is_current in ('1', 'true', 'True') else False
        query = query.filter(OrganizationMember.is_current == val)

    items = query.all()
    headers = ['机构分类', '姓名', '职务', '身份证号', '电话',
               '政治面貌', '任职开始日期', '任职结束日期', '是否现任']
    rows = []
    for m in items:
        rows.append([
            m.org_type or '', m.name or '', m.position or '',
            _decrypt(m, 'id_card'), _decrypt(m, 'phone'), m.politics_status or '',
            m.start_date.strftime('%Y-%m-%d') if m.start_date else '',
            m.end_date.strftime('%Y-%m-%d') if m.end_date else '',
            '是' if m.is_current else '否',
        ])

    return export_excel(headers, rows, filename='组织成员.xlsx')


@org_bp.route('/api/sync-from-softtables', methods=['POST'])
@login_required
def api_sync_from_softtables():
    """146：从所有挂入机构管理（organization）的软表一键全量同步至组织架构成员名册。"""
    from utils.org_sync import sync_all_org_tables_to_members
    res = sync_all_org_tables_to_members()
    total = OrganizationMember.query.count()
    current = OrganizationMember.query.filter(OrganizationMember.is_current == True).count()  # noqa: E712
    res['total'] = total
    res['current'] = current
    log_operation(
        session.get('username', ''), '组织管理', '同步',
        f'从机构软表反哺组织架构：扫描 {res["tables"]} 张表，新增 {res["inserted"]} 人，更新 {res["updated"]} 人，跳过 {res["skipped"]} 行'
    )
    if res['tables'] == 0:
        return json_response(True, '当前尚无挂入「机构管理」的花名册软表', res)
    msg = f'已扫描 {res["tables"]} 张花名册：新增 {res["inserted"]} 人、更新 {res["updated"]} 人'
    if res['skipped']:
        msg += f'（跳过空/非人名行 {res["skipped"]} 条）'
    if res['errors']:
        msg += f'，{len(res["errors"])} 张表同步失败'
    return json_response(True, msg, res)


@org_bp.route('/api/import-militia', methods=['POST'])
@login_required
def api_import_militia():
    """站内直导《普通民兵花名册.xlsx》入组织管理主库（org_type 默认「普通民兵」，核心列 + extra_info JSON + R12 加密）。"""
    import json as _json
    from utils.kv_sheet_extractor import extract_militia_roster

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
        for row in items:
            name = row['name']
            rec = existing.get(name)
            if rec is None:
                rec = OrganizationMember(
                    org_type=org_type,
                    name=name,
                    position=row.get('position') or '',
                    politics_status=row.get('politics_status') or '',
                    is_current=True,
                )
                db.session.add(rec)
                existing[name] = rec
                imported += 1
            else:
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
            if row.get('extra') and hasattr(rec, 'extra_info'):
                rec.extra_info = _json.dumps(row['extra'], ensure_ascii=False)
        db.session.commit()
        log_operation(session.get('username', ''), '组织管理', '导入',
                      f'站内直导「{org_type}」共 {imported + updated} 人（新增 {imported}，更新 {updated}）')
        return json_response(True, f'已成功导入「{org_type}」共 {imported + updated} 人（新增 {imported}，更新 {updated}）', data={
            'imported': imported,
            'updated': updated,
            'total': imported + updated,
            'org_type': org_type,
        })
    except Exception as exc:
        db.session.rollback()
        return json_response(False, f'导入失败：{exc}'), 400


@org_bp.route('/api/clear-by-type', methods=['POST'])
@login_required
def api_clear_by_type():
    """按机构分类清空成员（方便民兵等专项花名册一键清空重导）。"""
    payload = request.get_json(silent=True) or {}
    org_type = (payload.get('org_type') or '普通民兵').strip()
    if not org_type:
        return json_response(False, '请指定要清空的机构分类'), 400
    deleted = OrganizationMember.query.filter_by(org_type=org_type).delete(synchronize_session=False)
    db.session.commit()
    log_operation(session.get('username', ''), '组织管理', '删除',
                  f'清空机构分类「{org_type}」（共 {deleted} 人）')
    return json_response(True, f'已清空「{org_type}」共 {deleted} 人', data={'deleted': int(deleted or 0)})
