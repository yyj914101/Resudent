# -*- coding: utf-8 -*-
"""routes/sanitation.py — 环卫工作（168 升级：清洁工花名册 + 垃圾桶点位双物理表 + 软表 V2 扩展）。

- 清洁工花名册及路段（8 真实列）落物理表 sanitation_cleaners（身份证/电话 R12 加密）；
- 垃圾桶点位以及负责人（6 真实列）落物理表 sanitation_bins（电话 R12 加密 + 自动解析箱数）；
- 环卫整治记录及其他专项表统一由软表 V2 挂载至 sanitation；
- 保留 /sanitation/roster/<code>/ 兼容路由并补懒自愈（零 404），M-01/M-02 指标同源 MetricsEngine。
"""
import io
import re
from flask import Blueprint, render_template, request, session, send_file

from models import db, SanitationCleaner, SanitationBin, User
from utils.decorators import login_required
from utils.helpers import json_response, log_operation, export_excel
from utils.metrics import MetricsEngine
from utils.crypto import key_holder, sha256_hash
from utils.sensitive_fields import make_sensitive_helpers
from utils.masking import mask_id_card, mask_phone, user_can_view_sensitive
from utils.phone_utils import normalize_phones

sanitation_bp = Blueprint('sanitation', __name__)

SANITATION_TEAM_CODE = 'sanitation_team'
SANITATION_SITE_CODE = 'sanitation_site'
SANITATION_CLEANUP_CODE = 'sanitation_cleanup'

_SANITATION_TABLES = (
    (SANITATION_TEAM_CODE, '环卫保洁队伍'),
    (SANITATION_SITE_CODE, '环卫设施点位'),
    (SANITATION_CLEANUP_CODE, '环卫整治记录'),
)

TEAM_CANONICAL_COLUMNS = ['路段保洁人', '身份证号码', '联系电话', '路段', '工资标准', '路段负责人', '备注']
SITE_CANONICAL_COLUMNS = ['居民小组', '清理责任人', '负责街段垃圾箱及个数', '电话', '备注']
CLEANUP_CANONICAL_COLUMNS = ['整治日期', '整治地点/片区', '整治类型', '参与人数', '整治内容', '记录人']

_CLEANER_SENS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
}
_cl_dec, _cl_enc, _ = make_sensitive_helpers(SanitationCleaner, _CLEANER_SENS, key_holder)

_BIN_SENS = {
    'phone': ('phone_enc', 'phone_hash', None),
}
_bn_dec, _bn_enc, _ = make_sensitive_helpers(SanitationBin, _BIN_SENS, key_holder)


def _can_view_sensitive():
    uid = session.get('user_id')
    user = db.session.get(User, uid) if uid else None
    return user_can_view_sensitive(user)


def _parse_bin_count(desc):
    s = str(desc or '')
    m = re.search(r'(\d+)\s*(?:个|只|组|桶)', s)
    if m:
        return int(m.group(1))
    m2 = re.search(r'(\d+)', s)
    return int(m2.group(1)) if m2 else 0


def _serialize_cleaner(r, mask_sens=False):
    raw_id = _cl_dec(r, 'id_card')
    raw_phone = _cl_dec(r, 'phone')
    return {
        'id': r.id,
        'serial_no': r.serial_no,
        'name': r.name or '',
        'id_card': mask_id_card(raw_id) if mask_sens else raw_id,
        'phone': mask_phone(raw_phone) if mask_sens else raw_phone,
        'road_section': r.road_section or '',
        'salary_standard': float(r.salary_standard or 0),
        'road_leader': r.road_leader or '',
        'remark': r.remark or '',
    }


def _serialize_bin(r, mask_sens=False):
    raw_phone = _bn_dec(r, 'phone')
    return {
        'id': r.id,
        'serial_no': r.serial_no,
        'village_group': r.village_group or '',
        'manager_name': r.manager_name or '',
        'street_bins_desc': r.street_bins_desc or '',
        'bin_count': int(r.bin_count or 0),
        'phone': mask_phone(raw_phone) if mask_sens else raw_phone,
        'remark': r.remark or '',
    }


@sanitation_bp.route('/')
@login_required
def index():
    """环卫工作主页：4 卡指标条 + 清洁工花名册/垃圾桶点位双物理台账 + 软表 V2 扩展。"""
    from utils import roster_facade as facade
    rosters = []
    for code, fallback_name in _SANITATION_TABLES:
        table = facade.get_table('sanitation', code)
        rosters.append({
            'code': code,
            'name': table.name if table else fallback_name,
            'built': bool(table and facade.is_built(table)),
        })
    return render_template('sanitation/index.html', rosters=rosters,
                           team_columns=TEAM_CANONICAL_COLUMNS,
                           site_columns=SITE_CANONICAL_COLUMNS,
                           cleanup_columns=CLEANUP_CANONICAL_COLUMNS)


@sanitation_bp.route('/api/stats')
@login_required
def api_stats():
    """指标查询代理：唯一取数入口 MetricsEngine.query + 工资标准/垃圾箱个数汇总。"""
    try:
        headcount = MetricsEngine.query('sanitation_team_headcount')
        site_count = MetricsEngine.query('sanitation_site_count')
    except ValueError as exc:
        return json_response(False, str(exc)), 400
    cleaners = SanitationCleaner.query.filter_by(status='有效').all()
    bins = SanitationBin.query.filter_by(status='有效').all()
    salary_total = round(sum(float(c.salary_standard or 0) for c in cleaners), 2)
    bins_total = sum(int(b.bin_count or 0) for b in bins)
    return json_response(True, '', data={
        'headcount': {'total': headcount['total'], 'data': headcount['data'],
                      'label': headcount['label']},
        'site_count': {'total': site_count['total'], 'data': site_count['data'],
                       'label': site_count['label']},
        'salary_total': salary_total,
        'bins_total': bins_total,
        'cleaner_count': len(cleaners),
        'bin_site_count': len(bins),
    })


# ================================================================== 物理表 1：清洁工花名册及路段

@sanitation_bp.route('/api/cleaners/list')
@login_required
def api_cleaners_list():
    q = (request.args.get('q') or '').strip()
    leader = (request.args.get('road_leader') or '').strip()
    query = SanitationCleaner.query.filter_by(status='有效')
    if q:
        conds = [
            SanitationCleaner.name.like(f'%{q}%'),
            SanitationCleaner.road_section.like(f'%{q}%'),
            SanitationCleaner.road_leader.like(f'%{q}%'),
        ]
        probe = q.upper()
        if len(probe) >= 15 and probe[:-1].isdigit() and probe[-1] in '0123456789X':
            conds.append(SanitationCleaner.id_card_hash == sha256_hash(probe))
        query = query.filter(db.or_(*conds))
    if leader:
        query = query.filter(SanitationCleaner.road_leader == leader)
    items = query.order_by(SanitationCleaner.serial_no.asc(), SanitationCleaner.id.asc()).all()
    mask_sens = not _can_view_sensitive()
    all_leaders = sorted({
        r[0] for r in db.session.query(SanitationCleaner.road_leader)
        .filter(SanitationCleaner.status == '有效', SanitationCleaner.road_leader.isnot(None), SanitationCleaner.road_leader != '')
        .distinct().all()
    })
    return json_response(True, data={
        'data': [_serialize_cleaner(r, mask_sens=mask_sens) for r in items],
        'total': len(items),
        'salary_total': round(sum(float(r.salary_standard or 0) for r in items), 2),
        'leaders': all_leaders,
    })


@sanitation_bp.route('/api/cleaners/save', methods=['POST'])
@login_required
def api_cleaners_save():
    form = request.form if request.form else (request.json or {})
    cid = form.get('id', type=int) if request.form else (int(form.get('id')) if form.get('id') else None)
    name = (form.get('name') or '').strip()
    if not name:
        return json_response(False, '请填写路段保洁人姓名')
    id_card = (form.get('id_card') or '').strip().upper()

    if cid:
        r = db.session.get(SanitationCleaner, cid)
        if not r:
            return json_response(False, '记录不存在')
    else:
        r = SanitationCleaner()
        max_sn = db.session.query(db.func.max(SanitationCleaner.serial_no)).scalar() or 0
        r.serial_no = max_sn + 1
        db.session.add(r)

    r.name = name
    if id_card and '*' not in id_card:
        _cl_enc(r, 'id_card', id_card)
    elif not cid and not id_card:
        _cl_enc(r, 'id_card', '')
    phone_val = (form.get('phone') or '').strip()
    if '*' not in phone_val:
        _cl_enc(r, 'phone', normalize_phones(phone_val))
    r.road_section = (form.get('road_section') or '').strip()
    try:
        r.salary_standard = float(form.get('salary_standard') or 0)
    except (TypeError, ValueError):
        r.salary_standard = 0.0
    r.road_leader = (form.get('road_leader') or '').strip()
    r.remark = (form.get('remark') or '').strip()

    db.session.commit()
    log_operation(session.get('username', ''), '环卫工作', 'edit' if cid else 'add', f'保存清洁工: {r.name}')
    return json_response(True, '保存成功', data={'id': r.id})


@sanitation_bp.route('/api/cleaners/delete/<int:cid>', methods=['POST'])
@login_required
def api_cleaners_delete(cid):
    r = db.session.get(SanitationCleaner, cid)
    if not r:
        return json_response(False, '记录不存在')
    db.session.delete(r)
    db.session.commit()
    log_operation(session.get('username', ''), '环卫工作', 'delete', f'删除清洁工 ID:{cid}')
    return json_response(True, '删除成功')


@sanitation_bp.route('/api/cleaners/clear', methods=['POST'])
@login_required
def api_cleaners_clear():
    deleted = SanitationCleaner.query.delete(synchronize_session=False)
    db.session.commit()
    log_operation(session.get('username', ''), '环卫工作', 'clear', f'清空清洁工花名册 {deleted} 条')
    return json_response(True, f'已清空清洁工花名册 {deleted} 条', data={'deleted': deleted})


@sanitation_bp.route('/api/cleaners/template')
@login_required
def api_cleaners_template():
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '清洁工花名册及路段'
    headers = ['序号', '路段保洁人', '身份证号码', '联系电话', '路段', '工资标准', '路段负责人', '备注']
    ws.append(headers)
    for ci, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=ci)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill(start_color='171717', end_color='171717', fill_type='solid')
        ws.column_dimensions[get_column_letter(ci)].width = max(14, len(h) * 2 + 2)
    out = io.BytesIO()
    from utils.a4_print_setup import apply_workbook_a4_setup; apply_workbook_a4_setup(wb)
    wb.save(out)
    out.seek(0)
    return send_file(out, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='清洁工花名册及路段导入模板.xlsx')


@sanitation_bp.route('/api/cleaners/export')
@login_required
def api_cleaners_export():
    items = SanitationCleaner.query.filter_by(status='有效').order_by(SanitationCleaner.serial_no.asc(), SanitationCleaner.id.asc()).all()
    headers = ['序号', '路段保洁人', '身份证号码', '联系电话', '路段', '工资标准（元/月）', '路段负责人', '备注']
    rows = []
    for idx, r in enumerate(items, 1):
        d = _serialize_cleaner(r, mask_sens=False)
        rows.append([idx, d['name'], d['id_card'], d['phone'], d['road_section'], d['salary_standard'], d['road_leader'], d['remark']])
    return export_excel(headers, rows, '清洁工花名册及路段.xlsx')


@sanitation_bp.route('/api/cleaners/import', methods=['POST'])
@login_required
def api_cleaners_import():
    from utils.spreadsheet_reader import read_spreadsheet_table
    from utils.header_aliases import build_header_index

    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择导入文件')
    mode = request.form.get('mode', 'append')
    try:
        headers_list, rows = read_spreadsheet_table(file.filename or 'upload.xlsx', file)
    except Exception as exc:
        return json_response(False, f'文件解析失败: {exc}')

    col = build_header_index(headers_list, domain='sanitation_cleaner')
    if '路段保洁人' not in col:
        return json_response(False, '缺少必要列：路段保洁人')

    def gv(row, key):
        idx = col.get(key)
        if idx is None or idx >= len(row) or row[idx] is None:
            return ''
        v = row[idx]
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return str(v).strip()

    imported = updated = skipped = 0
    max_sn = db.session.query(db.func.max(SanitationCleaner.serial_no)).scalar() or 0
    for row in rows:
        if not row or all(c is None or str(c).strip() == '' for c in row):
            continue
        name = gv(row, '路段保洁人')
        if not name:
            continue
        idc = gv(row, '身份证号码').upper()
        existing = None
        if idc:
            existing = SanitationCleaner.query.filter_by(id_card_hash=sha256_hash(idc), status='有效').first()
        if not existing:
            existing = SanitationCleaner.query.filter_by(name=name, road_section=gv(row, '路段'), status='有效').first()
        if existing and mode == 'append':
            skipped += 1
            continue
        is_ov = bool(existing and mode == 'overwrite')
        item = existing if existing else SanitationCleaner()
        if not existing:
            max_sn += 1
            item.serial_no = max_sn
            db.session.add(item)
        item.name = name
        if idc:
            _cl_enc(item, 'id_card', idc)
        ph = normalize_phones(gv(row, '联系电话'))
        if ph or not is_ov:
            if ph:
                _cl_enc(item, 'phone', ph)
        rd = gv(row, '路段')
        if rd or not is_ov:
            item.road_section = rd
        sal_raw = gv(row, '工资标准')
        if sal_raw:
            try:
                item.salary_standard = float(sal_raw)
            except ValueError:
                pass
        ld = gv(row, '路段负责人')
        if ld or not is_ov:
            item.road_leader = ld
        rem = gv(row, '备注')
        if rem or not is_ov:
            item.remark = rem
        if is_ov:
            updated += 1
        else:
            imported += 1

    db.session.commit()
    log_operation(session.get('username', ''), '环卫工作', 'import',
                  f'导入清洁工花名册：新增{imported}、更新{updated}、跳过{skipped}')
    return json_response(True, f'导入完成：新增 {imported} 条，更新 {updated} 条，跳过 {skipped} 条', {
        'imported': imported, 'updated': updated, 'skipped': skipped,
    })


# ================================================================== 物理表 2：垃圾桶点位以及负责人

@sanitation_bp.route('/api/bins/list')
@login_required
def api_bins_list():
    q = (request.args.get('q') or '').strip()
    vg = (request.args.get('village_group') or '').strip()
    query = SanitationBin.query.filter_by(status='有效')
    if q:
        query = query.filter(db.or_(
            SanitationBin.village_group.like(f'%{q}%'),
            SanitationBin.manager_name.like(f'%{q}%'),
            SanitationBin.street_bins_desc.like(f'%{q}%'),
        ))
    if vg:
        query = query.filter(SanitationBin.village_group == vg)
    items = query.order_by(SanitationBin.serial_no.asc(), SanitationBin.id.asc()).all()
    mask_sens = not _can_view_sensitive()
    groups = sorted({
        r[0] for r in db.session.query(SanitationBin.village_group)
        .filter(SanitationBin.status == '有效', SanitationBin.village_group.isnot(None), SanitationBin.village_group != '')
        .distinct().all()
    })
    return json_response(True, data={
        'data': [_serialize_bin(r, mask_sens=mask_sens) for r in items],
        'total': len(items),
        'bins_total': sum(int(r.bin_count or 0) for r in items),
        'groups': groups,
    })


@sanitation_bp.route('/api/bins/save', methods=['POST'])
@login_required
def api_bins_save():
    form = request.form if request.form else (request.json or {})
    bid = form.get('id', type=int) if request.form else (int(form.get('id')) if form.get('id') else None)
    manager = (form.get('manager_name') or '').strip()
    if not manager:
        return json_response(False, '请填写清理责任人')
    if bid:
        r = db.session.get(SanitationBin, bid)
        if not r:
            return json_response(False, '记录不存在')
    else:
        r = SanitationBin()
        max_sn = db.session.query(db.func.max(SanitationBin.serial_no)).scalar() or 0
        r.serial_no = max_sn + 1
        db.session.add(r)

    r.village_group = (form.get('village_group') or '').strip()
    r.manager_name = manager
    r.street_bins_desc = (form.get('street_bins_desc') or '').strip()
    r.bin_count = _parse_bin_count(r.street_bins_desc)
    phone_val = (form.get('phone') or '').strip()
    if '*' not in phone_val:
        _bn_enc(r, 'phone', normalize_phones(phone_val))
    r.remark = (form.get('remark') or '').strip()

    db.session.commit()
    log_operation(session.get('username', ''), '环卫工作', 'edit' if bid else 'add', f'保存垃圾桶点位: {r.village_group}-{r.manager_name}')
    return json_response(True, '保存成功', data={'id': r.id})


@sanitation_bp.route('/api/bins/delete/<int:bid>', methods=['POST'])
@login_required
def api_bins_delete(bid):
    r = db.session.get(SanitationBin, bid)
    if not r:
        return json_response(False, '记录不存在')
    db.session.delete(r)
    db.session.commit()
    log_operation(session.get('username', ''), '环卫工作', 'delete', f'删除垃圾桶点位 ID:{bid}')
    return json_response(True, '删除成功')


@sanitation_bp.route('/api/bins/clear', methods=['POST'])
@login_required
def api_bins_clear():
    deleted = SanitationBin.query.delete(synchronize_session=False)
    db.session.commit()
    log_operation(session.get('username', ''), '环卫工作', 'clear', f'清空垃圾桶点位 {deleted} 条')
    return json_response(True, f'已清空垃圾桶点位 {deleted} 条', data={'deleted': deleted})


@sanitation_bp.route('/api/bins/template')
@login_required
def api_bins_template():
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '垃圾桶点位以及负责人'
    headers = ['序号', '居民小组', '清理责任人', '负责街段垃圾箱及个数', '电话', '备注']
    ws.append(headers)
    for ci, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=ci)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill(start_color='171717', end_color='171717', fill_type='solid')
        ws.column_dimensions[get_column_letter(ci)].width = max(16, len(h) * 2 + 2)
    out = io.BytesIO()
    from utils.a4_print_setup import apply_workbook_a4_setup; apply_workbook_a4_setup(wb)
    wb.save(out)
    out.seek(0)
    return send_file(out, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='垃圾桶点位及负责人导入模板.xlsx')


@sanitation_bp.route('/api/bins/export')
@login_required
def api_bins_export():
    items = SanitationBin.query.filter_by(status='有效').order_by(SanitationBin.serial_no.asc(), SanitationBin.id.asc()).all()
    headers = ['序号', '居民小组', '清理责任人', '负责街段垃圾箱及个数', '解析箱数', '电话', '备注']
    rows = []
    for idx, r in enumerate(items, 1):
        d = _serialize_bin(r, mask_sens=False)
        rows.append([idx, d['village_group'], d['manager_name'], d['street_bins_desc'], d['bin_count'], d['phone'], d['remark']])
    return export_excel(headers, rows, '垃圾桶点位以及负责人.xlsx')


@sanitation_bp.route('/api/bins/import', methods=['POST'])
@login_required
def api_bins_import():
    from utils.spreadsheet_reader import read_spreadsheet_table
    from utils.header_aliases import build_header_index

    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择导入文件')
    mode = request.form.get('mode', 'append')
    try:
        headers_list, rows = read_spreadsheet_table(file.filename or 'upload.xlsx', file)
    except Exception as exc:
        return json_response(False, f'文件解析失败: {exc}')

    col = build_header_index(headers_list, domain='sanitation_bin')
    if '清理责任人' not in col and '负责街段垃圾箱及个数' not in col:
        return json_response(False, '缺少必要列：清理责任人 或 负责街段垃圾箱及个数')

    def gv(row, key):
        idx = col.get(key)
        if idx is None or idx >= len(row) or row[idx] is None:
            return ''
        v = row[idx]
        if isinstance(v, float) and v.is_integer():
            return str(int(v))
        return str(v).strip()

    imported = updated = skipped = 0
    max_sn = db.session.query(db.func.max(SanitationBin.serial_no)).scalar() or 0
    for row in rows:
        if not row or all(c is None or str(c).strip() == '' for c in row):
            continue
        vg = gv(row, '居民小组')
        mgr = gv(row, '清理责任人')
        desc = gv(row, '负责街段垃圾箱及个数')
        if not mgr and not desc:
            continue
        existing = SanitationBin.query.filter_by(village_group=vg, manager_name=mgr, street_bins_desc=desc, status='有效').first()
        if existing and mode == 'append':
            skipped += 1
            continue
        is_ov = bool(existing and mode == 'overwrite')
        item = existing if existing else SanitationBin()
        if not existing:
            max_sn += 1
            item.serial_no = max_sn
            db.session.add(item)
        item.village_group = vg
        item.manager_name = mgr or '未指定'
        item.street_bins_desc = desc
        item.bin_count = _parse_bin_count(desc)
        ph = normalize_phones(gv(row, '电话'))
        if ph or not is_ov:
            if ph:
                _bn_enc(item, 'phone', ph)
        rem = gv(row, '备注')
        if rem or not is_ov:
            item.remark = rem
        if is_ov:
            updated += 1
        else:
            imported += 1

    db.session.commit()
    log_operation(session.get('username', ''), '环卫工作', 'import',
                  f'导入垃圾桶点位：新增{imported}、更新{updated}、跳过{skipped}')
    return json_response(True, f'导入完成：新增 {imported} 条，更新 {updated} 条，跳过 {skipped} 条', {
        'imported': imported, 'updated': updated, 'skipped': skipped,
    })


# ================================================================== 保留软表挂载路由（已补懒自愈，零 404）
from utils.roster_routes import register_roster_routes as _register_roster_routes  # noqa: E402
_register_roster_routes(sanitation_bp, module_key='sanitation', group_name='民生服务',
                        log_module='环卫工作', nav_module='sanitation')
