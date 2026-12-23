from flask import Blueprint, render_template, request, session, jsonify, send_file, g
from models import db, SpecialSupport, UnsupportedChild, CareTarget, ElderServiceRecord, Resident
from utils.decorators import login_required
from utils.helpers import paginate_query, json_response, log_operation, export_excel
from utils.masking import child_rows_guard, filter_child_rows, mask_id_card, mask_phone, user_should_default_plain
from utils.care_age import classify_age, parse_override
from utils.tag_backfill import sync_resident_tags, invalidate_tag, _tag_for_care_target
from utils.crypto import key_holder, sha256_hash
from utils.sensitive_fields import make_sensitive_helpers
from datetime import datetime, date
import json
from utils.schema_ensure import ensure_columns
# 092 模板附件区：服务收口（三蓝图唯一真源，禁复制实现）
from utils import attachment_service
from utils.attachment_service import attachment_api

care_bp = Blueprint('care', __name__)

# R12 字段级加密管线（复用 utils.sensitive_fields，消除特困/孤儿/关爱台账明文孤岛）
_SPECIAL_SENS_FIELDS = {
    'household_id_card': ('household_id_card_enc', 'household_id_card_hash', None),
    'bank_card': ('bank_card_enc', 'bank_card_hash', None),
    'account_holder_id_card': ('account_holder_id_card_enc', 'account_holder_id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
}
_special_decrypt, _special_set_enc, _special_clause = make_sensitive_helpers(SpecialSupport, _SPECIAL_SENS_FIELDS, key_holder)

_CHILD_SENS_FIELDS = {
    'id_card': ('id_card_enc', 'id_card_hash', None),
    'phone': ('phone_enc', 'phone_hash', None),
}
_child_decrypt, _child_set_enc, _child_clause = make_sensitive_helpers(UnsupportedChild, _CHILD_SENS_FIELDS, key_holder)

_TARGET_SENS_FIELDS = {
    'guardian_phone': ('guardian_phone_enc', 'guardian_phone_hash', None),
    'id_card': ('id_card_enc', 'id_card_hash', None),
}
_target_decrypt, _target_set_enc, _target_clause = make_sensitive_helpers(CareTarget, _TARGET_SENS_FIELDS, key_holder)




# 164：4 类独立分类台账真实表头定义（零混列模板与导出）
CARE_CATEGORY_HEADERS = {
    'elder': ['姓名', '性别', '年龄', '身份证号码', '村（社区）', '家庭住址', '联系电话', '对象类型', '能力程度', '经济情况', '是否为重点对象', '走访次数', '备注'],
    'dilemma': ['姓名', '性别', '身份证号码', '出生年月', '儿童类别', '网格员走访（监委主任）', '儿童主任走访', '户籍地址', '联系电话', '备注'],
    'migrant': [
        '儿童姓名', '身份证号', '儿童性别', '民族', '居住登记', '共同居住人', '户籍地址', '现住址',
        '居住类型', '离开户籍地日期', '搬入居住地日期', '儿童现状', '就读学校', '健康状况', '学业状况',
        '就学状况（小学/初中/高中）', '是否学校寄宿', '0-6岁儿童健康管理服务', '0-36个月儿童中医药健康管理服务',
        '纳入医保情况', '家庭生活情况', '救助措施',
        '父亲姓名', '父亲身份证号', '父亲_联系电话', '父亲_现住址', '父亲_目前状况', '父亲_是否外出务工',
        '母亲姓名', '母亲身份证件号', '母亲_联系电话', '母亲_现住址', '母亲_目前状况', '母亲_是否外出务工',
        '委托照料人_委托照料情况', '委托照料人_照料人姓名', '委托照料人_照料人身份证号',
        '委托照料人_联系电话', '委托照料人_与儿童关系', '委托照料人_健康状况',
    ],
    'leftbehind': [
        '姓名', '身份证', '性别', '户籍地址', '居住地址',
        '父亲_姓名', '父亲_现状况', '父亲_身份证件号', '父亲_联系方式', '父亲_户籍地地址',
        '母亲_姓名', '母亲_现状况', '母亲_身份证件类型', '母亲_身份证件号', '母亲_联系方式', '母亲_户籍地地址',
        '监护人_姓名', '监护人_身份证件号', '监护人_性别', '监护人_联系电话', '监护人_与儿童关系',
    ],
}

_CARE_SENS_EXT_KEYS = {
    'father_id_card', 'mother_id_card', 'guardian_id_card', 'caregiver_id_card',
    'father_phone', 'mother_phone', 'caregiver_phone', 'contact_phone',
}

_TARGET_EXT_HEADER_MAP = {
    '性别': 'gender', '儿童性别': 'gender', '民族': 'nation', '出生年月': 'birth_ym',
    '儿童类别': 'child_cat', '网格员走访 （监委主任）': 'grid_worker', '网格员走访（监委主任）': 'grid_worker',
    '儿童主任走访': 'child_director', '户籍地址': 'reg_address', '居住地址': 'residence_address',
    '现住址': 'residence_address', '家庭住址': 'residence_address', '详细居住地址': 'residence_address',
    '村（社区）': 'village_group_ext', '对象类型': 'obj_type', '能力程度': 'ability_level',
    '经济情况': 'economy_status', '是否为重点对象': 'is_key_target', '走访次数': 'visit_count',
    '居住登记': 'reg_status', '共同居住人': 'cohabitant', '居住类型': 'live_type',
    '离开户籍地日期': 'leave_date', '搬入居住地日期': 'move_date', '儿童现状': 'child_status',
    '健康状况': 'health_status', '学业状况': 'study_status', '就学状况（小学/初中/高中）': 'edu_stage',
    '是否学校寄宿': 'is_boarding', '0-6岁儿童健康管理服务': 'health_0_6',
    '0-36个月儿童中医药健康管理服务': 'tcm_0_36', '纳入医保情况': 'medical_insured',
    '父亲姓名': 'father_name', '父亲_姓名': 'father_name',
    '父亲身份证号': 'father_id_card', '父亲_身份证件号': 'father_id_card',
    '父亲_联系电话': 'father_phone', '父亲_联系方式': 'father_phone',
    '父亲_现住址': 'father_address', '父亲_户籍地地址': 'father_reg_address',
    '父亲_目前状况': 'father_status', '父亲_现状况': 'father_status', '父亲_是否外出务工': 'father_migrant',
    '母亲姓名': 'mother_name', '母亲_姓名': 'mother_name',
    '母亲身份证件号': 'mother_id_card', '母亲_身份证件号': 'mother_id_card', '母亲_身份证件类型': 'mother_id_type',
    '母亲_联系电话': 'mother_phone', '母亲_联系方式': 'mother_phone',
    '母亲_现住址': 'mother_address', '母亲_户籍地地址': 'mother_reg_address',
    '母亲_目前状况': 'mother_status', '母亲_现状况': 'mother_status', '母亲_是否外出务工': 'mother_migrant',
    '委托照料人_委托照料情况': 'caregiver_cond', '委托照料人_照料人姓名': 'caregiver_name',
    '委托照料人_照料人身份证号': 'caregiver_id_card', '委托照料人_联系电话': 'caregiver_phone',
    '委托照料人_与儿童关系': 'caregiver_relation', '委托照料人_健康状况': 'caregiver_health',
    '监护人_姓名': 'guardian_name_ext', '监护人_身份证件号': 'guardian_id_card',
    '监护人_性别': 'guardian_gender', '监护人_联系电话': 'contact_phone', '联系电话': 'contact_phone',
    '监护人_与儿童关系': 'guardian_relation',
    '年龄': 'age', '备注': 'remark', '村(社区)': 'village_group_ext',
    '家庭生活情况': 'family_life', '救助措施': 'rescue_measure',
    '父亲_身份证号': 'father_id_card', '母亲_身份证号': 'mother_id_card',
}


def _ensure_care_columns():
    try:
        ensure_columns('care_targets', {'ext_data': 'TEXT', 'id_card_enc': 'TEXT', 'id_card_hash': 'VARCHAR(64)'})
        ensure_columns('special_support', {'ext_data': 'TEXT'})
        ensure_columns('unsupported_children', {'ext_data': 'TEXT'})
    except Exception:
        pass


def _read_care_ext(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _write_care_ext(d):
    clean = {k: v for k, v in (d or {}).items() if v not in (None, '')}
    return json.dumps(clean, ensure_ascii=False) if clean else None


def _care_enc_str(val):
    s = (val or '').strip()
    if not s or not key_holder.is_initialized:
        return ''
    try:
        return key_holder.encrypt(s)
    except Exception:
        return ''


def _care_dec_str(enc):
    if not enc or not key_holder.is_initialized:
        return ''
    try:
        return str(key_holder.decrypt(enc) or '')
    except Exception:
        return ''


def _compute_cross_badges_map(id_hashes, exclude_kind=None):
    """164：按 id_card_hash 批量查询特困供养 / 重度残疾 / 困境儿童 / 特殊困难老人跨账重叠身份徽章。"""
    hashes = {h for h in (id_hashes or []) if h}
    out = {h: [] for h in hashes}
    if not hashes:
        return out
    from models import Disabled
    if exclude_kind != 'special':
        for sp in SpecialSupport.query.filter(SpecialSupport.household_id_card_hash.in_(hashes), SpecialSupport.status != '失效').all():
            out.setdefault(sp.household_id_card_hash, []).append('特困供养')
    for dis in Disabled.query.filter(Disabled.id_card_hash.in_(hashes), Disabled.status != '失效').all():
        lbl = '重度残疾' if dis.disability_level in ('一级', '二级') else '持证残疾'
        if lbl not in out.setdefault(dis.id_card_hash, []):
            out[dis.id_card_hash].append(lbl)
    if exclude_kind != 'target':
        # 同时检查关联居民 hash 与 CareTarget.id_card_hash
        res_by_hash = {r.id: r.id_card_hash for r in Resident.query.filter(Resident.id_card_hash.in_(hashes)).all()}
        q = CareTarget.query.filter(CareTarget.status == '有效').filter(
            db.or_(CareTarget.id_card_hash.in_(hashes), CareTarget.resident_id.in_(list(res_by_hash.keys()) or [-1]))
        ).all()
        for ct in q:
            ch = ct.id_card_hash or res_by_hash.get(ct.resident_id)
            if not ch or ch not in out:
                continue
            lbl = '特殊困难老人' if ct.target_type == '老人' else ((ct.child_type or '') + '儿童')
            if lbl and lbl not in out[ch]:
                out[ch].append(lbl)
    return out


def _serialize_special(r):
    """特困供养序列化（敏感字段走解密）。"""
    return {
        'id': r.id, 'village_group': r.village_group or '',
        'household_name': r.household_name or '',
        'household_id_card': _special_decrypt(r, 'household_id_card'),
        'beneficiary_count': r.beneficiary_count or 1,
        'guarantee_amount': r.guarantee_amount or 0,
        'support_mode': r.support_mode or '',
        'support_institution': r.support_institution or '',
        'start_date': r.start_date,
        'change_time': r.change_time,
        'bank_card': _special_decrypt(r, 'bank_card'),
        'payment_month': r.payment_month or '',
        'account_holder': r.account_holder or '',
        'account_holder_identity': r.account_holder_identity or '',
        'account_holder_id_card': _special_decrypt(r, 'account_holder_id_card'),
        'bank_type': r.bank_type or '',
        'address': r.address or '',
        'registered_address': r.registered_address or '',
        'phone': _special_decrypt(r, 'phone'),
        'self_care_ability': r.self_care_ability or '',
    }


def _serialize_child(r):
    """事实无人抚养儿童序列化（敏感字段走解密；身份证推导性别）。"""
    idc = _child_decrypt(r, 'id_card')
    gender = r.gender or ''
    if not gender and idc and len(idc) >= 18:
        try:
            gender = '男' if int(idc[16]) % 2 == 1 else '女'
        except Exception:
            gender = ''
    return {
        'id': r.id, 'village_group': r.village_group or '',
        'amount': r.amount or 0,
        'name': r.name or '',
        'id_card': idc,
        'gender': gender,
        # GLB-46：详情弹窗渲染出生日期，序列化必须回传（原缺失导致恒显示空）
        'birth_date': r.birth_date.strftime('%Y-%m-%d') if r.birth_date else '',
        'father_status': r.father_status or '',
        'mother_status': r.mother_status or '',
        'health_status': r.health_status or '',
        'cardholder_relation': r.cardholder_relation or '',
        'phone': _child_decrypt(r, 'phone'),
        'address': r.address or '',
    }


def _special_filtered_query(args):
    name = args.get('name', '').strip()
    id_card = args.get('id_card', '').strip()
    query = SpecialSupport.query.order_by(SpecialSupport.id.desc())
    if name:
        query = query.filter(db.or_(SpecialSupport.household_name.like(f'%{name}%'), SpecialSupport.account_holder.like(f'%{name}%')))
    if id_card:
        v = id_card.strip().upper()
        query = query.filter(db.or_(
            SpecialSupport.household_id_card_hash == sha256_hash(v),
            SpecialSupport.account_holder_id_card_hash == sha256_hash(v),
        ))
    return query


def _child_filtered_query(args):
    name = args.get('name', '').strip()
    id_card = args.get('id_card', '').strip()
    query = UnsupportedChild.query.order_by(UnsupportedChild.id.desc())
    if name:
        query = query.filter(UnsupportedChild.name.like(f'%{name}%'))
    if id_card:
        query = query.filter(UnsupportedChild.id_card_hash == sha256_hash(id_card.strip().upper()))
    return query

@care_bp.route('/')
@login_required
def care_list():
    # D-21 C：取消关爱对象入口页，单页 + 3 子类胶囊，默认落特困供养
    # 075 RC-06：副标题「村名 · 10 类民政对象 · 在册 N 人」
    from utils.agg_cache import get_civil_objects_count
    return render_template('care/special_list.html', civil_headcount=get_civil_objects_count())

# ═══════════════════ 特困供养人员 ═══════════════════

@care_bp.route('/special')
@login_required
def special_list():
    _ensure_care_columns()  # 164b：存量库幂等补列（作者侧 fresh 库 create_all 自带，门面页首查防 no such column）
    from utils.agg_cache import get_civil_objects_count
    return render_template('care/special_list.html', civil_headcount=get_civil_objects_count())

@care_bp.route('/api/special/list')
@login_required
def api_special_list():
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    query = _special_filtered_query(request.args)
    items, total, pages = paginate_query(query, page, limit)
    badge_map = _compute_cross_badges_map([r.household_id_card_hash for r in items], exclude_kind='special')
    data = []
    for r in items:
        d = _serialize_special(r)
        d['cross_badges'] = badge_map.get(r.household_id_card_hash, []) if r.household_id_card_hash else []
        d['ext'] = _read_care_ext(getattr(r, 'ext_data', None))
        data.append(d)
    for d in data:
        sd = d.get('start_date')
        if isinstance(sd, (datetime, date)):
            d['start_date'] = sd.strftime('%Y/%m/%d')
        ct = d.get('change_time')
        if isinstance(ct, (datetime, date)):
            d['change_time'] = ct.strftime('%Y/%m/%d')
    return json_response(success=True, data={'data': data, 'total': total, 'pages': pages, 'page': page, 'limit': limit})

@care_bp.route('/api/special/detail/<int:did>')
@login_required
def api_special_detail(did):
    r = SpecialSupport.query.get(did)
    if not r: return json_response(False, '记录不存在')
    data = _serialize_special(r)
    sd = data.get('start_date')
    if isinstance(sd, (datetime, date)):
        data['start_date'] = sd.strftime('%Y/%m/%d')
    ct = data.get('change_time')
    if isinstance(ct, (datetime, date)):
        data['change_time'] = ct.strftime('%Y/%m/%d')
    # B13 权限口径：身份证类字段仅启动口令解锁后展示（与 dibao 详情一致）
    data['unlocked'] = key_holder.is_initialized
    return json_response(success=True, data=data)

@care_bp.route('/api/special/save', methods=['POST'])
@login_required
def api_special_save():
    form = request.form; did = form.get('id', type=int)
    r = SpecialSupport.query.get(did) if did else SpecialSupport()
    if not did: db.session.add(r)
    for f in ['village_group','household_name','support_mode','support_institution','payment_month','account_holder','account_holder_identity','bank_type','address','registered_address','self_care_ability']:
        setattr(r, f, form.get(f, '').strip())
    for f in ['household_id_card', 'bank_card', 'account_holder_id_card', 'phone']:
        _special_set_enc(r, f, form.get(f, ''))
    r.beneficiary_count = form.get('beneficiary_count', 1, type=int)
    r.guarantee_amount = form.get('guarantee_amount', 0, type=float)
    try: r.start_date = datetime.strptime(form.get('start_date').strip(), '%Y-%m-%d').date() if form.get('start_date') else None
    except Exception: r.start_date = None
    try: r.change_time = datetime.strptime(form.get('change_time').strip(), '%Y-%m-%d').date() if form.get('change_time') else None
    except Exception: r.change_time = None
    try:
        # T16-2 事件驱动：保存时自动回填「特困供养」标签（R3-E2，household_id_card hash 匹配，幂等）
        sync_resident_tags(r, 'special_support')
        db.session.commit(); log_operation(session.get('username',''), '特困供养', 'save', f'保存: {r.household_name}'); return json_response(True, '保存成功', data={'id': r.id})
    except Exception as e: db.session.rollback(); return json_response(False, f'保存失败: {str(e)}')

@care_bp.route('/api/special/delete/<int:did>', methods=['POST'])
@login_required
def api_special_delete(did):
    r = SpecialSupport.query.get(did)
    if not r: return json_response(False, '记录不存在')
    try: db.session.delete(r); db.session.commit(); return json_response(True, '删除成功')
    except Exception: db.session.rollback(); return json_response(False, '删除失败')

@care_bp.route('/api/special/template')
@login_required
def api_special_template():
    import openpyxl; from openpyxl.styles import Font, PatternFill; from openpyxl.utils import get_column_letter; import io
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = '特困供养导入模板'
    headers = [
        '姓名', '身份证号码', '性别', '所在组', '家庭住址', '联系电话',
        '对象类型', '能力程度', '经济情况', '是否为重点对象', '走访次数',
        '发放人数', '保障金额', '供养方式', '供养机构', '开始享受时间',
        '变更时间', '银行账号', '发放月份', '开户人', '开户人身份',
        '开户人身份证号', '开户银行种类', '户籍地址',
    ]
    ws.append(headers)
    for ci in range(1, len(headers)+1):
        cell = ws.cell(row=1, column=ci); cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill(start_color='1a73e8', end_color='1a73e8', fill_type='solid')
        ws.column_dimensions[get_column_letter(ci)].width = max(14, len(headers[ci-1])*2+2)
    from utils.a4_print_setup import apply_workbook_a4_setup; apply_workbook_a4_setup(wb)
    output = io.BytesIO(); wb.save(output); output.seek(0)
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name='特困供养导入模板.xlsx')

@care_bp.route('/api/special/import', methods=['POST'])
@login_required
def api_special_import():
    file = request.files.get('file'); mode = request.form.get('mode', 'append')
    try:
        from utils.spreadsheet_reader import read_spreadsheet_table
        headers_list, rows = read_spreadsheet_table((file.filename if file else '') or 'upload.xlsx', file)
    except Exception as e: return json_response(False, '文件解析失败')
    from utils.header_aliases import build_header_index
    col = build_header_index(headers_list, domain='care_special')
    def gv(cn): idx = col.get(cn); return str(rows[ri][idx]).strip() if idx is not None and rows[ri][idx] is not None else ''
    imported=0; updated=0; skipped=0; errors=[]
    for ri, row in enumerate(rows):
        if not row or all(c is None for c in row): continue
        hn = gv('户主姓名')
        if not hn: errors.append(f'第{ri+2}行: 户主姓名空'); continue
        existing = SpecialSupport.query.filter_by(household_name=hn, household_id_card_hash=sha256_hash(gv('户主身份证号').upper())).first() if gv('户主身份证号') else None
        if existing and mode == 'append': skipped+=1; continue
        r = existing if existing and mode=='overwrite' else SpecialSupport()
        if not existing or mode!='overwrite': db.session.add(r)
        r.village_group=gv('所在组'); r.household_name=hn; _special_set_enc(r, 'household_id_card', gv('户主身份证号'))
        try: r.beneficiary_count=int(gv('发放人数')) if gv('发放人数') else 1
        except Exception: r.beneficiary_count=1
        _ga = gv('保障金额')
        if _ga:
            try: r.guarantee_amount = float(_ga)
            except Exception: pass
        elif r.guarantee_amount is None:
            r.guarantee_amount = 0
        r.support_mode=gv('供养方式'); r.support_institution=gv('供养机构')
        def _pd(v):
            if not v: return None
            from datetime import date as dt_date
            if isinstance(v, datetime): return v.date()
            if isinstance(v, dt_date): return v
            s=str(v).strip()
            for fmt in ('%Y-%m-%d','%Y/%m/%d','%Y.%m.%d','%Y年%m月%d日'):
                try: return datetime.strptime(s,fmt).date()
                except Exception: pass
            return None
        r.start_date=_pd(rows[ri][col.get('开始享受时间')] if col.get('开始享受时间') is not None else None)
        r.change_time=_pd(rows[ri][col.get('变更时间')] if col.get('变更时间') is not None else None)
        _special_set_enc(r, 'bank_card', gv('银行账号'))
        r.payment_month=gv('发放月份')
        r.account_holder=gv('开户人'); r.account_holder_identity=gv('开户人身份')
        _special_set_enc(r, 'account_holder_id_card', gv('开户人身份证号'))
        r.bank_type=gv('开户银行种类'); r.address=gv('家庭地址'); r.registered_address=gv('户籍地址')
        _special_set_enc(r, 'phone', gv('联系电话')); r.self_care_ability=gv('自理能力')
        try: db.session.flush()
        except Exception as e: db.session.rollback(); errors.append(f'第{ri+2}行: {str(e)}'); continue
        if existing and mode=='overwrite': updated+=1
        else: imported+=1
    try: db.session.commit()
    except Exception: db.session.rollback(); return json_response(False,'导入失败')
    msg=f'新增{imported}条'; 
    if updated: msg+=f', 更新{updated}条'
    if skipped: msg+=f', 跳过{skipped}条'
    if errors: msg+='<br>失败'+str(len(errors))+'条:<br>'+'<br>'.join(errors[:10])
    log_operation(session.get('username',''), '特困供养', 'import', msg)
    return json_response(success=len(errors)==0, msg=msg)

@care_bp.route('/api/special/export')
@login_required
def api_special_export():
    headers = ['所在组','户主姓名','户主身份证号','发放人数','保障金额','供养方式','供养机构','开始享受时间','变更时间','银行账号','发放月份','开户人','开户人身份','开户人身份证号','开户银行种类','家庭地址','户籍地址','联系电话','自理能力']
    rows = [[getattr(r, 'village_group',''),getattr(r,'household_name',''),_special_decrypt(r,'household_id_card'),getattr(r,'beneficiary_count',1),getattr(r,'guarantee_amount',0),getattr(r,'support_mode',''),getattr(r,'support_institution',''),(r.start_date.strftime('%Y/%m/%d') if r.start_date else ''),(r.change_time.strftime('%Y/%m/%d') if r.change_time else ''),_special_decrypt(r,'bank_card'),getattr(r,'payment_month',''),getattr(r,'account_holder',''),getattr(r,'account_holder_identity',''),_special_decrypt(r,'account_holder_id_card'),getattr(r,'bank_type',''),getattr(r,'address',''),getattr(r,'registered_address',''),_special_decrypt(r,'phone'),getattr(r,'self_care_ability','')] for r in _special_filtered_query(request.args).all()]
    return export_excel(headers, rows, '特困供养人员.xlsx')

# ═══════════════════ 事实无人抚养儿童 ═══════════════════

@care_bp.route('/child')
@login_required
def child_list():
    _ensure_care_columns()  # 164b：存量库幂等补列
    from utils.agg_cache import get_civil_objects_count
    return render_template('care/child_list.html', civil_headcount=get_civil_objects_count())

@care_bp.route('/api/child/list')
@login_required
def api_child_list():
    page = request.args.get('page', 1, type=int); limit = request.args.get('limit', 15, type=int)
    query = _child_filtered_query(request.args)
    items, total, pages = paginate_query(query, page, limit)
    badge_map = _compute_cross_badges_map([r.id_card_hash for r in items], exclude_kind='child')
    data = []
    for r in items:
        d = _serialize_child(r)
        d['cross_badges'] = badge_map.get(r.id_card_hash, []) if r.id_card_hash else []
        data.append(d)
    return json_response(success=True, data={'data': data, 'total': total, 'pages': pages, 'page': page, 'limit': limit})

@care_bp.route('/api/child/detail/<int:did>')
@login_required
def api_child_detail(did):
    r = UnsupportedChild.query.get(did)
    if not r: return json_response(False, '记录不存在')
    d = _serialize_child(r)
    # B13 权限口径：身份证类字段仅启动口令解锁后展示（与 dibao 详情一致）
    d['unlocked'] = key_holder.is_initialized
    return json_response(success=True, data=d)

@care_bp.route('/api/child/save', methods=['POST'])
@login_required
def api_child_save():
    form = request.form; did = form.get('id', type=int)
    r = UnsupportedChild.query.get(did) if did else UnsupportedChild()
    if not did: db.session.add(r)
    for f in ['village_group','name','gender','father_status','mother_status','health_status','cardholder_relation','address']:
        setattr(r, f, form.get(f, '').strip())
    _child_set_enc(r, 'id_card', form.get('id_card', ''))
    _child_set_enc(r, 'phone', form.get('phone', ''))
    r.amount = form.get('amount', 0, type=float)
    try: r.birth_date = datetime.strptime(form.get('birth_date').strip(), '%Y-%m-%d').date() if form.get('birth_date') else None
    except Exception: r.birth_date = None
    try: db.session.commit(); log_operation(session.get('username',''), '事实无人抚养儿童', 'save', f'保存: {r.name}'); return json_response(True, '保存成功', data={'id': r.id})
    except Exception as e: db.session.rollback(); return json_response(False, f'保存失败: {str(e)}')

@care_bp.route('/api/child/delete/<int:did>', methods=['POST'])
@login_required
def api_child_delete(did):
    r = UnsupportedChild.query.get(did)
    if not r: return json_response(False, '记录不存在')
    try: db.session.delete(r); db.session.commit(); return json_response(True, '删除成功')
    except Exception: db.session.rollback(); return json_response(False, '删除失败')

@care_bp.route('/api/child/template')
@login_required
def api_child_template():
    import openpyxl; from openpyxl.styles import Font, PatternFill; from openpyxl.utils import get_column_letter; import io
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = '事实无人抚养儿童导入模板'
    headers = ['所在组','发放金额（元）','儿童姓名','身份证号码','性别','出生日期','父亲情况','母亲情况','儿童身体情况','持卡人与本人关系','联系电话','家庭地址']
    ws.append(headers)
    for ci in range(1, len(headers)+1):
        cell = ws.cell(row=1, column=ci); cell.font = Font(bold=True, color='FFFFFF'); cell.fill = PatternFill(start_color='1a73e8', end_color='1a73e8', fill_type='solid')
        ws.column_dimensions[get_column_letter(ci)].width = max(14, len(headers[ci-1])*2+2)
    from utils.a4_print_setup import apply_workbook_a4_setup; apply_workbook_a4_setup(wb)
    output = io.BytesIO(); wb.save(output); output.seek(0)
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name='事实无人抚养儿童导入模板.xlsx')

@care_bp.route('/api/child/import', methods=['POST'])
@login_required
def api_child_import():
    file = request.files.get('file'); mode = request.form.get('mode', 'append')
    try:
        from utils.spreadsheet_reader import read_spreadsheet_table
        headers_list, rows = read_spreadsheet_table((file.filename if file else '') or 'upload.xlsx', file)
    except Exception: return json_response(False, '文件解析失败')
    from utils.header_aliases import build_header_index
    col = build_header_index(headers_list, domain='care_child')
    def gv(cn): idx = col.get(cn); return str(rows[ri][idx]).strip() if idx is not None and rows[ri][idx] is not None else ''
    imported=0; updated=0; skipped=0; errors=[]
    for ri, row in enumerate(rows):
        if not row or all(c is None for c in row): continue
        nm = gv('儿童姓名')
        if not nm: errors.append(f'第{ri+2}行: 姓名空'); continue
        idc = gv('身份证号码')
        existing = UnsupportedChild.query.filter_by(name=nm, id_card_hash=sha256_hash(idc.upper())).first() if idc else None
        if existing and mode=='append': skipped+=1; continue
        r = existing if existing and mode=='overwrite' else UnsupportedChild()
        if not existing or mode!='overwrite': db.session.add(r)
        r.village_group=gv('所在组'); r.name=nm; _child_set_enc(r, 'id_card', idc); r.gender=gv('性别')
        _ca = gv('发放金额（元）')
        if _ca:
            try: r.amount = float(_ca)
            except Exception: pass
        elif r.amount is None:
            r.amount = 0
        try: r.birth_date=datetime.strptime(gv('出生日期'),'%Y-%m-%d').date() if gv('出生日期') else None
        except Exception: r.birth_date=None
        r.father_status=gv('父亲情况'); r.mother_status=gv('母亲情况'); r.health_status=gv('儿童身体情况')
        r.cardholder_relation=gv('持卡人与本人关系'); _child_set_enc(r, 'phone', gv('联系电话')); r.address=gv('家庭地址')
        try: db.session.flush()
        except Exception as e: db.session.rollback(); errors.append(f'第{ri+2}行: {str(e)}'); continue
        if existing and mode=='overwrite': updated+=1
        else: imported+=1
    try: db.session.commit()
    except Exception: db.session.rollback(); return json_response(False,'导入失败')
    msg=f'新增{imported}条'
    if updated: msg+=f', 更新{updated}条'
    if skipped: msg+=f', 跳过{skipped}条'
    if errors: msg+='<br>失败'+str(len(errors))+'条'
    log_operation(session.get('username',''), '事实无人抚养儿童', 'import', msg)
    return json_response(success=len(errors)==0, msg=msg)

@care_bp.route('/api/child/export')
@login_required
def api_child_export():
    headers = ['所在组','发放金额（元）','儿童姓名','身份证号码','性别','出生日期','父亲情况','母亲情况','儿童身体情况','持卡人与本人关系','联系电话','家庭地址']
    rows = [[getattr(r,'village_group',''),getattr(r,'amount',0),getattr(r,'name',''),_child_decrypt(r,'id_card'),getattr(r,'gender',''),(r.birth_date.strftime('%Y-%m-%d') if r.birth_date else ''),getattr(r,'father_status',''),getattr(r,'mother_status',''),getattr(r,'health_status',''),getattr(r,'cardholder_relation',''),_child_decrypt(r,'phone'),getattr(r,'address','')] for r in _child_filtered_query(request.args).all()]
    return export_excel(headers, rows, '事实无人抚养儿童.xlsx')


# ═══════════════════ 一老一小关怀台账（CareTarget，T13） ═══════════════════

def _target_filtered_query(args):
    """CareTarget 分页查询（outerjoin residents 兼容未入户籍库流动儿童；支持 category 4 类独立分账筛选）。"""
    _ensure_care_columns()
    query = CareTarget.query.outerjoin(Resident, CareTarget.resident_id == Resident.id)
    if not args.get('include_invalid'):
        query = query.filter(CareTarget.status == '有效')
    cat = (args.get('category') or '').strip()
    if cat == 'elder':
        query = query.filter(CareTarget.target_type == '老人')
    elif cat == 'dilemma':
        query = query.filter(CareTarget.target_type == '儿童', CareTarget.child_type == '困境')
    elif cat == 'migrant':
        query = query.filter(CareTarget.target_type == '儿童', CareTarget.child_type == '流动')
    elif cat == 'leftbehind':
        query = query.filter(CareTarget.target_type == '儿童', CareTarget.child_type == '留守')
    tt = args.get('target_type', '').strip()
    if tt:
        query = query.filter(CareTarget.target_type == tt)
    vg = args.get('village_group', '').strip()
    if vg:
        query = query.filter(db.or_(Resident.village_group == vg, CareTarget.ext_data.like(f'%{vg}%')))
    name = args.get('name', '').strip()
    if name:
        query = query.filter(db.or_(Resident.name.like(f'%{name}%'), CareTarget.name.like(f'%{name}%')))
    # 儿童类型/老人类型
    ct = args.get('child_type', '').strip()
    if ct:
        query = query.filter(CareTarget.child_type == ct)
    et = args.get('elder_type', '').strip()
    if et:
        query = query.filter(CareTarget.elder_type == et)
    # B-7 服务事项/办理状态（EXISTS 子查询，叠加既有筛选；儿童无记录自然被过滤）
    si = args.get('service_item', '').strip()
    if si:
        query = query.filter(db.exists().where(db.and_(
            ElderServiceRecord.care_target_id == CareTarget.id,
            ElderServiceRecord.service_item == si)))
    ss = args.get('service_status', '').strip()
    if ss:
        query = query.filter(db.exists().where(db.and_(
            ElderServiceRecord.care_target_id == CareTarget.id,
            ElderServiceRecord.service_status == ss)))
    return query.order_by(CareTarget.id.desc())


def _service_summary(target_ids):
    """批量取各关爱对象最近一条服务记录与记录数（避免列表 N+1）。

    最近一条规则：service_date 倒序、同日 id 倒序（B-7 同 B-6）。
    """
    ids = {tid for tid in (target_ids or []) if tid}
    latest, counts = {}, {}
    if not ids:
        return latest, counts
    rows = (ElderServiceRecord.query
            .filter(ElderServiceRecord.care_target_id.in_(ids))
            .order_by(ElderServiceRecord.care_target_id.asc(),
                      ElderServiceRecord.service_date.desc(),
                      ElderServiceRecord.id.desc())
            .all())
    for s in rows:
        counts[s.care_target_id] = counts.get(s.care_target_id, 0) + 1
        latest.setdefault(s.care_target_id, s)
    return latest, counts


def _service_row_dict(s):
    """老年人服务事项记录序列化。"""
    return {
        'id': s.id,
        'service_item': s.service_item or '',
        'service_status': s.service_status or '',
        'service_progress': s.service_progress or '',
        'service_owner': s.service_owner or '',
        'service_date': s.service_date.strftime('%Y-%m-%d') if s.service_date else '',
        'remark': s.remark or '',
    }


def _elder_target_or_error(did):
    """取老年人关爱对象；不存在/非老人返回 (None, 错误响应)。"""
    r = CareTarget.query.get(did)
    if not r:
        return None, json_response(False, '记录不存在')
    if r.target_type != '老人':
        return None, json_response(False, '仅老年人可登记服务事项')
    return r, None


def _target_row_dict(r, latest_service=None, service_count=0):
    """CareTarget 序列化（含动态归类 dynamic_class + 关联居民基础信息 + B-7 服务摘要）。"""
    resident = r.resident
    birth_date = resident.birth_date if resident else None
    info = classify_age(birth_date, parse_override(r.age_class_override))
    svc = latest_service if r.target_type == '老人' else None
    svc_d = _service_row_dict(svc) if svc else {}
    plain_mode = user_should_default_plain(g.get('current_user'))
    raw_ext = _read_care_ext(getattr(r, 'ext_data', None))
    ext_clean = {}
    for k, v in raw_ext.items():
        if k.endswith('_enc'):
            base_k = k[:-4]
            dec = _care_dec_str(v)
            if 'phone' in base_k or 'tel' in base_k:
                ext_clean[base_k] = (dec if plain_mode else mask_phone(dec)) if dec else ''
            elif 'id_card' in base_k or base_k.endswith('_id'):
                ext_clean[base_k] = (dec if plain_mode else mask_id_card(dec)) if dec else ''
            else:
                ext_clean[base_k] = dec
        else:
            ext_clean[k] = v
    raw_phone = _target_decrypt(r, 'guardian_phone') or ext_clean.get('guardian_phone') or ext_clean.get('phone') or ''
    raw_idc = _target_decrypt(r, 'id_card')
    return {
        'id': r.id,
        'resident_id': r.resident_id,
        'name': resident.name if resident else (r.name or ''),
        'gender': (resident.gender if resident else '') or ext_clean.get('gender') or '',
        'id_card': (raw_idc if plain_mode else mask_id_card(raw_idc)) if raw_idc else '',
        'phone': (raw_phone if plain_mode else mask_phone(raw_phone)) if raw_phone else '',
        'village_group': (resident.village_group if resident else '') or ext_clean.get('village_group_ext') or '',
        'grid': resident.grid if resident else '',
        'birth_date': birth_date.strftime('%Y-%m-%d') if birth_date else (ext_clean.get('birth_ym') or ''),
        'age': info['age'] if info['age'] is not None else ext_clean.get('age'),
        'dynamic_class': info['class'],          # 动态归类（不落库）
        'target_type': r.target_type or '',
        'elder_type': r.elder_type or '',
        'child_type': r.child_type or '',
        'source': r.source or '',
        'guardian_consent': r.guardian_consent or '',
        'difficulty_reason': r.difficulty_reason or '',
        'need': r.need or '',
        'status': r.status or '有效',
        # B-7 服务摘要（非老人行一律空值/0）
        'service_item': svc_d.get('service_item', ''),
        'service_status': svc_d.get('service_status', ''),
        'service_progress': svc_d.get('service_progress', ''),
        'service_owner': svc_d.get('service_owner', ''),
        'service_date': svc_d.get('service_date', ''),
        'service_count': int(service_count or 0) if r.target_type == '老人' else 0,
        'linked_resident': bool(r.resident_id),
        'guardian': r.guardian or '',
        'school': r.school or '',
        'ext': ext_clean,
    }


@care_bp.route('/target')
@login_required
def target_list():
    _ensure_care_columns()  # 164b：存量库幂等补列
    from utils.agg_cache import get_civil_objects_count
    cat = (request.args.get('cat') or 'elder').strip()
    if cat not in ('elder', 'dilemma', 'migrant', 'leftbehind', 'all'):
        cat = 'elder'
    return render_template('care/target_list.html', civil_headcount=get_civil_objects_count(), initial_cat=cat)


@care_bp.route('/api/target/list')
@login_required
@child_rows_guard
def api_target_list():
    page = request.args.get('page', 1, type=int)
    limit = request.args.get('limit', 15, type=int)
    query = _target_filtered_query(request.args)
    items, total, pages = paginate_query(query, page, limit)
    # 儿童行级可见过滤（非民政主任/admin 过滤留守/困境儿童明细）
    items = filter_child_rows(items, g.get('can_see_children', False))
    latest, counts = _service_summary([r.id for r in items])
    hashes = [(r.id_card_hash or (r.resident.id_card_hash if r.resident else None)) for r in items]
    badge_map = _compute_cross_badges_map(hashes, exclude_kind='target')
    data = []
    for r in items:
        d = _target_row_dict(r, latest.get(r.id), counts.get(r.id, 0))
        rh = r.id_card_hash or (r.resident.id_card_hash if r.resident else None)
        d['cross_badges'] = badge_map.get(rh, []) if rh else []
        if not d['village_group']:
            d['village_group'] = (d.get('ext') or {}).get('village_group_ext') or ''
        data.append(d)
    if data and user_should_default_plain(g.get('current_user')):
        from utils.masking import log_plaintext_access
        log_plaintext_access(
            g.get('current_user'),
            'care',
            'default',
            count=len(data),
        )
    return json_response(success=True, data={'data': data, 'total': total, 'pages': pages, 'page': page, 'limit': limit})


def _is_child_row(r):
    """CareTarget 是否为留守/困境儿童行（行级可见判定）。"""
    return r.target_type == '儿童' and r.child_type in CareTarget.POLICY_CHILD_TYPES


def _claimed_class(target_type, elder_type):
    """镇级名单声称的归类（用于冲突检测），返回 高龄/儿童/None。"""
    if elder_type == '高龄':
        return '高龄'
    if target_type == '儿童':
        return '儿童'
    return None


@care_bp.route('/api/target/save', methods=['POST'])
@login_required
def api_target_save():
    form = request.form
    did = form.get('id', type=int)
    r = CareTarget.query.get(did) if did else CareTarget()
    if not did:
        db.session.add(r)

    target_type = form.get('target_type', '').strip()
    child_type = form.get('child_type', '').strip()
    # 儿童仅政策性入册（业务规则下沉模型静态方法）
    _entry_err = CareTarget.validate_child_entry(target_type, child_type)
    if _entry_err:
        return json_response(False, _entry_err)

    resident_id = form.get('resident_id', type=int)
    if not resident_id:
        return json_response(False, '请选择关联居民')

    r.resident_id = resident_id
    r.target_type = target_type
    r.elder_type = form.get('elder_type', '').strip()
    r.child_type = child_type
    r.source = form.get('source', '').strip()
    r.guardian = form.get('guardian', '').strip()
    _target_set_enc(r, 'guardian_phone', form.get('guardian_phone', ''))
    r.difficulty_reason = form.get('difficulty_reason', '').strip()
    r.need = form.get('need', '').strip()
    r.main_difficulty = form.get('main_difficulty', '').strip()

    # guardian_consent 待补录：不阻断（缺省视为待补录）
    consent = form.get('guardian_consent', '').strip()
    r.guardian_consent = consent if consent else '待补录'

    # 冲突检测（T13-4）：镇级名单声称归类与动态计算不符 → 提示人工确认
    resident = Resident.query.get(resident_id)
    if resident and r.source == '镇级名单':
        info = classify_age(resident.birth_date, None)
        claimed = _claimed_class(target_type, r.elder_type)
        if claimed and claimed != info['class']:
            # 不落库，返回冲突提示（前端确认后走 override 端点）
            db.session.rollback()
            return json_response(True, '检测到归类冲突，需人工确认', data={
                'conflict': True,
                'computed': info['class'],
                'claimed': claimed,
                'age': info['age'],
            })

    try:
        db.session.flush()
        # T16-2 事件驱动：保存时自动回填「困难老人/留守儿童/困境儿童」标签（R3-E2，幂等）
        sync_resident_tags(r, 'care_target')
        db.session.commit()
        log_operation(session.get('username', ''), '关爱对象', 'save', f'保存: {r.target_type}')
        return json_response(True, '保存成功', data={'id': r.id, 'conflict': False})
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'保存失败: {str(e)}')


@care_bp.route('/api/target/delete/<int:did>', methods=['POST'])
@login_required
def api_target_delete(did):
    r = CareTarget.query.get(did)
    if not r:
        return json_response(False, '记录不存在')
    r.status = '失效'
    r.invalid_reason = request.form.get('reason', '').strip() or '手工失效'
    # T16-2 事件驱动：软失效联动标签软失效（R3-E4，对齐 /api/tag/remove 语义）
    tag = _tag_for_care_target(r)
    if tag and r.resident_id:
        invalidate_tag(r.resident_id, tag, reason=r.invalid_reason)
    db.session.commit()
    log_operation(session.get('username', ''), '关爱对象', 'delete', f'失效: {r.id}')
    return json_response(True, '已失效')


# ── B-7 老年人服务事项（elder_service_records，仅 target_type='老人'） ──

@care_bp.route('/api/target/services/<int:did>')
@login_required
def api_target_services(did):
    """老年人服务事项列表（service_date 倒序，同日 id 倒序）。"""
    r, err = _elder_target_or_error(did)
    if err:
        return err
    rows = (ElderServiceRecord.query
            .filter_by(care_target_id=did)
            .order_by(ElderServiceRecord.service_date.desc(),
                      ElderServiceRecord.id.desc())
            .all())
    return json_response(success=True, data=[_service_row_dict(s) for s in rows])


@care_bp.route('/api/target/services/<int:did>/save', methods=['POST'])
@login_required
def api_target_service_save(did):
    """登记/编辑老年人服务事项（枚举校验，非法值零写库）。"""
    from utils.dict_enum import get_enum
    r, err = _elder_target_or_error(did)
    if err:
        return err
    form = request.form
    sid = form.get('id', type=int)
    item = form.get('service_item', '').strip()
    status_v = form.get('service_status', '').strip() or '待受理'
    if not item:
        return json_response(False, '请选择服务事项')
    if item not in get_enum('老年人服务事项'):
        return json_response(False, '服务事项不合法')
    if status_v not in get_enum('服务办理状态'):
        return json_response(False, '办理状态不合法')
    service_date = None
    raw_date = form.get('service_date', '').strip()
    if raw_date:
        try:
            service_date = datetime.strptime(raw_date, '%Y-%m-%d').date()
        except ValueError:
            return json_response(False, '服务日期格式不正确（应为 YYYY-MM-DD）')
    s = None
    if sid:
        s = ElderServiceRecord.query.get(sid)
        if not s or s.care_target_id != did:
            return json_response(False, '记录不存在')
    else:
        s = ElderServiceRecord(care_target_id=did)
        db.session.add(s)
    s.service_item = item
    s.service_status = status_v
    s.service_progress = form.get('service_progress', '').strip()
    s.service_owner = form.get('service_owner', '').strip()
    s.service_date = service_date
    s.remark = form.get('remark', '').strip()
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return json_response(False, f'保存失败: {str(e)}')
    log_operation(session.get('username', ''), '关爱对象', 'service_save', f'服务事项: {r.id}/{s.id}')
    return json_response(True, '保存成功', data={'id': s.id})


@care_bp.route('/api/target/services/<int:did>/delete/<int:sid>', methods=['POST'])
@login_required
def api_target_service_delete(did, sid):
    """删除老年人服务事项（校验归属后物理删除）。"""
    r, err = _elder_target_or_error(did)
    if err:
        return err
    s = ElderServiceRecord.query.get(sid)
    if not s or s.care_target_id != did:
        return json_response(False, '记录不存在')
    try:
        db.session.delete(s)
        db.session.commit()
    except Exception:
        db.session.rollback()
        return json_response(False, '删除失败')
    log_operation(session.get('username', ''), '关爱对象', 'service_delete', f'删除服务事项: {r.id}/{sid}')
    return json_response(True, '删除成功')


@care_bp.route('/api/target/template')
@login_required
def api_target_template():
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    import io
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '一老一小导入模板'
    cat = (request.args.get('category') or '').strip()
    headers = list(CARE_CATEGORY_HEADERS.get(cat) or ['姓名', '身份证号', '目标类型', '老人类型', '儿童类型', '来源', '困难原因', '需求', '监护人', '监护人同意'])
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
    return send_file(output, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name='一老一小导入模板.xlsx')


@care_bp.route('/api/target/import', methods=['POST'])
@login_required
def api_target_import():
    """T13-1 / 185A：镇级名单导入建档（解锁预检 + 显式 category / 表头特征优先 + 禁止静默落老人）。"""
    from utils.decorators import check_crypto_unlocked
    locked = check_crypto_unlocked()
    if locked is not None:
        return locked
    from utils.crypto import sha256_hash
    file = request.files.get('file')
    if not file:
        return json_response(False, '请选择导入文件')
    req_cat = (request.form.get('category') or request.args.get('category') or '').strip().lower()
    if req_cat == 'left_behind':
        req_cat = 'leftbehind'
    notes = []   # 185：源表筛选/隐藏行提示，拼进回执
    try:
        from utils.spreadsheet_reader import read_spreadsheet_table
        headers_list, rows = read_spreadsheet_table(
            (file.filename if file else '') or 'upload.xlsx', file, notes=notes
        )
    except Exception as e:
        return json_response(False, f'文件解析失败: {e}')
    from utils.header_aliases import build_header_index
    col = build_header_index(headers_list, domain='care_target')
    hdr_blob = ' '.join(str(h) for h in (headers_list or []) if h)
    fname = (file.filename if file else '') or ''

    # 185A：表头特征嗅探（对齐 164 引擎，避免英文/拼音文件名时误落入老人）
    # 185：补齐 164 引擎的表头键（两级合并表头合成「父亲_户籍地地址」等复合列名后，拼音文件名也能认出留守/困境）
    hdr_inferred_cat = ''
    if any(k in hdr_blob for k in ('居住登记', '共同居住人', '离开户籍地日期', '搬入居住地日期', '就学状况')):
        hdr_inferred_cat = 'migrant'
    elif ('留守' in hdr_blob or '父母外出' in hdr_blob
          or any(k in hdr_blob for k in ('监护人_与儿童关系', '父亲_户籍地地址', '母亲_身份证件类型'))):
        hdr_inferred_cat = 'leftbehind'
    elif '困境' in hdr_blob or '儿童主任走访' in hdr_blob or '网格员走访' in hdr_blob:
        hdr_inferred_cat = 'dilemma'
    elif any(k in hdr_blob for k in ('能力程度', '对象类型', '老人类型', '独居', '空巢', '是否为重点对象', '经济情况')):
        hdr_inferred_cat = 'elder'

    effective_cat = req_cat if req_cat in ('elder', 'dilemma', 'migrant', 'leftbehind') else hdr_inferred_cat

    def _gv(cn, ri):
        idx = col.get(cn)
        if idx is None:
            # 185：两级合并表头的复合列（父亲_姓名 / 监护人_联系电话…）按「列名_」取第一个子列
            for i, h in enumerate(headers_list or []):
                if str(h).startswith(cn + '_'):
                    idx = i
                    break
        return str(rows[ri][idx]).strip() if idx is not None and ri < len(rows) and idx < len(rows[ri]) and rows[ri][idx] is not None else ''

    # 若既无显式分类、无表头特征、无文件名关键词，且表内无目标/儿童/老人类型列，直接拒收防跨类污染
    has_type_col = any(k in col for k in ('目标类型', '儿童类型', '老人类型'))
    has_fname_hint = any(k in fname for k in ('流动', '留守', '困境', '老人', '特困', '独居'))
    if not effective_cat and not has_type_col and not has_fname_hint:
        return json_response(False, '无法自动识别关爱对象分类，请先切换到对应分类（老人/困境/流动/留守）后再导入'), 400

    _ensure_care_columns()
    mode = (request.form.get('mode') or request.args.get('mode') or 'append').strip().lower()
    raw_hdr_idx = {str(h or '').strip(): i for i, h in enumerate(headers_list or []) if str(h or '').strip()}

    def _raw_gv(row_vals, *keys):
        for k in keys:
            idx = raw_hdr_idx.get(k)
            if idx is not None and idx < len(row_vals) and row_vals[idx] is not None:
                s = str(row_vals[idx]).strip()
                if s:
                    return s
        return ''

    imported = 0
    updated = 0
    skipped = 0
    errors = []
    for ri, row in enumerate(rows):
        if not row or all(c is None or str(c).strip() == '' for c in row):
            continue
        id_card = _gv('身份证号', ri) or _raw_gv(row, '身份证号', '身份证号码', '身份证')
        name = _gv('姓名', ri) or _raw_gv(row, '姓名', '儿童姓名')
        if not id_card and not name:
            errors.append(f'第{ri + 2}行: 姓名/身份证均空')
            continue
        # 213：仅按身份证 hash 关联居民主档，禁止按姓名盲配串人；未命中则保持 resident_id=None 独立建档
        resident = None
        if id_card:
            h = sha256_hash(id_card.upper())
            resident = Resident.query.filter_by(id_card_hash=h).first()
        raw_ct = _gv('儿童类型', ri) or _raw_gv(row, '儿童类型', '儿童类别')
        if effective_cat == 'migrant' or '流动' in raw_ct or (not raw_ct and '流动' in fname):
            norm_ct = '流动'
        elif effective_cat == 'leftbehind' or '留守' in raw_ct or (not raw_ct and '留守' in fname):
            norm_ct = '留守'
        elif effective_cat == 'dilemma' or '困境' in raw_ct or (not raw_ct and '困境' in fname):
            norm_ct = '困境'
        else:
            norm_ct = raw_ct
        # 185：儿童只认政策性入册类型（留守/困境/流动，与 CareTarget.POLICY_CHILD_TYPES 同口径）。
        # 「其他低保儿童」这类子类型既不在任何分类下可见、又违反入册口径 → 明确拒行并指引切换分类，
        # 不再原样入库（首轮生产实测 43 条困境儿童因此全部不可见）。
        if norm_ct and norm_ct not in CareTarget.POLICY_CHILD_TYPES:
            errors.append(f'第{ri + 2}行: 儿童类型「{norm_ct}」不在政策性入册类型内（留守/困境/流动），'
                          f'请切换到对应分类后重新导入')
            continue

        target_type = _gv('目标类型', ri) or ('儿童' if norm_ct else ('老人' if (effective_cat == 'elder' or _gv('老人类型', ri) or any(k in fname for k in ('老人', '特困', '独居'))) else '老人'))
        # 177 P0：解除居民主档强校验，允许未入户籍库对象独立建档（与 _care_target_row_handler 口径一致）
        id_hash = sha256_hash(id_card.upper()) if id_card else None
        existing = None
        if resident:
            existing = CareTarget.query.filter_by(resident_id=resident.id, target_type=target_type, status='有效').first()
        elif id_hash:
            existing = CareTarget.query.filter_by(id_card_hash=id_hash, target_type=target_type, status='有效').first()
        elif name:
            # 213：无身份证行仅与同姓名且同样无身份证的记录去重，避免把不同身份的同名人员合并吞掉
            existing = CareTarget.query.filter_by(name=name, target_type=target_type, id_card_hash=None, status='有效').first()
        if existing and mode != 'overwrite':
            skipped += 1
            continue

        r = existing if (existing and mode == 'overwrite') else CareTarget()
        r.resident_id = resident.id if resident else r.resident_id
        r.name = (resident.name if resident else name) or r.name or ''
        r.target_type = target_type
        r.elder_type = _gv('老人类型', ri) or r.elder_type or ('困难' if target_type == '老人' else '')
        r.child_type = norm_ct or r.child_type or ''
        r.source = _gv('来源', ri) or r.source or '镇级名单'
        r.guardian = (_gv('监护人', ri)
                      or _raw_gv(row, '监护人', '监护人_姓名', '委托照料人_照料人姓名', '父亲姓名', '父亲_姓名', '母亲姓名', '母亲_姓名')
                      or r.guardian or '')
        r.school = _gv('就读学校', ri) or _raw_gv(row, '就读学校') or r.school or ''
        r.difficulty_reason = (_gv('困难原因', ri)
                               or _raw_gv(row, '困难原因', '家庭生活情况', '儿童现状')
                               or r.difficulty_reason or '')
        r.need = _gv('需求', ri) or _raw_gv(row, '需求', '救助措施') or r.need or ''
        r.guardian_consent = _gv('监护人同意', ri) or r.guardian_consent or '待补录'
        if id_card:
            _target_set_enc(r, 'id_card', id_card)
        g_phone = _raw_gv(row, '监护人电话', '监护人_联系电话', '委托照料人_联系电话', '联系电话')
        if g_phone:
            _target_set_enc(r, 'guardian_phone', g_phone)

        # 213：与 _care_target_row_handler 统一口径——41/21/11 扩展字段及备注无损写入 ext_data（敏感项 R12 加密）
        ext = _read_care_ext(getattr(r, 'ext_data', None))
        for h_cn, ek in _TARGET_EXT_HEADER_MAP.items():
            v_s = _raw_gv(row, h_cn)
            if not v_s:
                continue
            if ek in _CARE_SENS_EXT_KEYS:
                enc = _care_enc_str(v_s)
                if enc:
                    ext[ek + '_enc'] = enc
            else:
                ext[ek] = v_s
        r.ext_data = _write_care_ext(ext)

        try:
            with db.session.begin_nested():
                if not (existing and mode == 'overwrite'):
                    db.session.add(r)
                db.session.flush()
            if existing and mode == 'overwrite':
                updated += 1
            else:
                imported += 1
        except Exception as e:
            errors.append(f'第{ri + 2}行: {str(e)}')
            continue
    db.session.commit()
    if imported == 0 and updated == 0 and skipped == 0 and not errors:
        return json_response(False, '未识别到有效业务数据行，请确认表格非空且表头与当前台账匹配')
    msg = f'新增{imported}条'
    if updated:
        msg += f', 更新{updated}条'
    if skipped:
        msg += f', 跳过{skipped}条'
    if errors:
        msg += f'<br>失败{len(errors)}条:<br>' + '<br>'.join(errors[:10])
    if notes:
        msg += '<br>' + '<br>'.join(notes)
    log_operation(session.get('username', ''), '关爱对象', 'import', msg)
    return json_response(success=len(errors) == 0, msg=msg,
                         data={'imported': imported, 'updated': updated, 'skipped': skipped, 'notes': notes})


@care_bp.route('/api/target/export')
@login_required
@child_rows_guard
def api_target_export():
    """导出（待补录标注「监护人同意待补录」）。"""
    items = _target_filtered_query(request.args).all()
    items = filter_child_rows(items, g.get('can_see_children', False))
    latest, counts = _service_summary([r.id for r in items])
    headers = ['姓名', '目标类型', '老人类型', '儿童类型', '动态归类', '年龄', '所在组', '网格', '来源', '困难原因', '需求', '监护人', '监护人同意', '服务事项', '办理状态', '办理进度', '责任人', '服务日期']
    rows = []
    for r in items:
        d = _target_row_dict(r, latest.get(r.id), counts.get(r.id, 0))
        consent = '监护人同意待补录' if d['guardian_consent'] == '待补录' else d['guardian_consent']
        rows.append([d['name'], d['target_type'], d['elder_type'], d['child_type'],
                     d['dynamic_class'], d['age'], d['village_group'], d['grid'],
                     d['source'], d['difficulty_reason'], d['need'], r.guardian or '', consent,
                     d['service_item'], d['service_status'], d['service_progress'],
                     d['service_owner'], d['service_date']])
    return export_excel(headers, rows, '一老一小关怀台账.xlsx')


# ═══════════════════ 092 模板附件区（收口 utils/attachment_service，禁复制实现） ═══════════════════

from utils.attachment_service import register_attachment_routes as _register_attachment_routes  # noqa: E402
_register_attachment_routes(care_bp, 'care')

# ================================================================== 第三批-下：关爱对象三类 A1 异步分批导入
from utils.domain_batch import register_domain_batch_routes as _register_domain_batch_routes  # noqa: E402


def _care_parse_date(v):
    if v is None or v == '':
        return None
    from datetime import date as dt_date
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, dt_date):
        return v
    s = str(v).strip().split(' ')[0]
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%Y年%m月%d日'):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            pass
    return None


def _care_special_row_handler(raw_row, ctx):
    _ensure_care_columns()
    def gv(k):
        val = raw_row.get(k)
        return str(val).strip() if val is not None else ''

    if not any(gv(k) for k in raw_row):
        return 'skipped'
    hn = gv('户主姓名') or gv('姓名')
    if not hn:
        raise ValueError('户主姓名不能为空')
    hid = gv('户主身份证号') or gv('身份证号码') or gv('身份证号')
    mode = ctx.get('mode') or 'append'
    existing = (SpecialSupport.query.filter_by(
        household_name=hn, household_id_card_hash=sha256_hash(hid.upper())).first()
        if hid else None)
    if existing and mode == 'append':
        return 'skipped'
    r = existing if (existing and mode == 'overwrite') else SpecialSupport()
    if not existing or mode != 'overwrite':
        db.session.add(r)
    r.village_group = gv('所在组') or r.village_group
    r.household_name = hn
    _special_set_enc(r, 'household_id_card', hid)
    if gv('发放人数'):
        try:
            r.beneficiary_count = int(float(gv('发放人数')))
        except Exception:
            pass
    elif r.beneficiary_count is None:
        r.beneficiary_count = 1
    if gv('保障金额'):
        try:
            r.guarantee_amount = float(gv('保障金额'))
        except Exception:
            pass
    elif r.guarantee_amount is None:
        r.guarantee_amount = 0
    r.support_mode = gv('供养方式') or r.support_mode
    r.support_institution = gv('供养机构') or r.support_institution
    r.start_date = _care_parse_date(raw_row.get('开始享受时间')) or r.start_date
    r.change_time = _care_parse_date(raw_row.get('变更时间')) or r.change_time
    if gv('银行账号'):
        _special_set_enc(r, 'bank_card', gv('银行账号'))
    r.payment_month = gv('发放月份') or r.payment_month
    r.account_holder = gv('开户人') or r.account_holder
    r.account_holder_identity = gv('开户人身份') or r.account_holder_identity
    if gv('开户人身份证号'):
        _special_set_enc(r, 'account_holder_id_card', gv('开户人身份证号'))
    r.bank_type = gv('开户银行种类') or r.bank_type
    r.address = gv('家庭地址') or r.address
    r.registered_address = gv('户籍地址') or r.registered_address
    if gv('联系电话'):
        _special_set_enc(r, 'phone', gv('联系电话'))
    r.self_care_ability = gv('自理能力') or r.self_care_ability

    # 164：特殊困难老人摸排/基础台账扩展字段无损入 ext_data
    ext = _read_care_ext(getattr(r, 'ext_data', None))
    for cn, ek in (('性别', 'gender'), ('年龄', 'age'), ('对象类型', 'obj_type'),
                   ('能力程度', 'ability_level'), ('经济情况', 'economy_status'),
                   ('是否为重点对象', 'is_key_target'), ('走访次数', 'visit_count')):
        v = gv(cn)
        if v:
            ext[ek] = v
    r.ext_data = _write_care_ext(ext)
    sync_resident_tags(r, 'special_support')
    db.session.flush()
    return 'updated' if (existing and mode == 'overwrite') else 'inserted'


def _care_child_row_handler(raw_row, ctx):
    _ensure_care_columns()
    def gv(k):
        val = raw_row.get(k)
        return str(val).strip() if val is not None else ''

    if not any(gv(k) for k in raw_row):
        return 'skipped'
    nm = gv('儿童姓名') or gv('姓名')
    if not nm:
        raise ValueError('儿童姓名不能为空')
    idc = gv('身份证号码') or gv('身份证号')
    mode = ctx.get('mode') or 'append'
    existing = (UnsupportedChild.query.filter_by(
        name=nm, id_card_hash=sha256_hash(idc.upper())).first()
        if idc else None)
    if existing and mode == 'append':
        return 'skipped'
    r = existing if (existing and mode == 'overwrite') else UnsupportedChild()
    if not existing or mode != 'overwrite':
        db.session.add(r)
    r.village_group = gv('所在组') or r.village_group
    r.name = nm
    _child_set_enc(r, 'id_card', idc)
    r.gender = gv('性别') or r.gender
    if gv('发放金额（元）'):
        try:
            r.amount = float(gv('发放金额（元）'))
        except Exception:
            pass
    elif r.amount is None:
        r.amount = 0
    r.birth_date = _care_parse_date(raw_row.get('出生日期')) or r.birth_date
    r.father_status = gv('父亲情况') or r.father_status
    r.mother_status = gv('母亲情况') or r.mother_status
    r.health_status = gv('儿童身体情况') or r.health_status
    r.cardholder_relation = gv('持卡人与本人关系') or r.cardholder_relation
    if gv('联系电话'):
        _child_set_enc(r, 'phone', gv('联系电话'))
    r.address = gv('家庭地址') or r.address
    db.session.flush()
    return 'updated' if (existing and mode == 'overwrite') else 'inserted'


def _care_target_row_handler(raw_row, ctx):
    """164：修复原 sub_type/care_level/remark 必崩 Bug；支持 4 分类（elder/dilemma/migrant/leftbehind）、41 列流动儿童独立建档与 R12 加密扩展字段。"""
    _ensure_care_columns()
    def gv(*keys):
        for k in keys:
            val = raw_row.get(k)
            if val is not None and str(val).strip() != '':
                return str(val).strip()
        return ''

    if not any(v is not None and str(v).strip() != '' for v in (raw_row or {}).values()):
        return 'skipped'

    id_card = gv('身份证号', '身份证号码', '身份证')
    name = gv('姓名', '儿童姓名')
    if not id_card and not name:
        raise ValueError('姓名与身份证号均为空')

    # 213：仅按身份证 hash 关联居民主档，禁止按姓名盲配串人
    resident = (Resident.query.filter_by(id_card_hash=sha256_hash(id_card.upper())).first()
                if id_card else None)

    cat = (ctx.get('category') or '').strip()
    fname = str(ctx.get('filename') or '')
    hdr_keys = {(k or '').strip() for k in (raw_row or {}).keys()}
    raw_ct = gv('儿童类型', '儿童类别')
    if (cat == 'migrant' or '流动' in raw_ct or (not raw_ct and '流动' in fname)
            or bool(hdr_keys & {'离开户籍地日期', '搬入居住地日期', '居住登记', '委托照料人_委托照料情况'})):
        norm_ct = '流动'
    elif (cat == 'leftbehind' or '留守' in raw_ct or (not raw_ct and '留守' in fname)
          or bool(hdr_keys & {'监护人_与儿童关系', '父亲_户籍地地址', '母亲_身份证件类型'})):
        norm_ct = '留守'
    elif (cat == 'dilemma' or '困境' in raw_ct or (not raw_ct and '困境' in fname)
          or bool(hdr_keys & {'儿童主任走访', '网格员走访（监委主任）', '网格员走访 （监委主任）'})):
        norm_ct = '困境'
    else:
        norm_ct = raw_ct if raw_ct in CareTarget.POLICY_CHILD_TYPES else ''

    if (cat == 'elder' or gv('对象类型', '能力程度', '经济情况', '是否为重点对象')
            or bool(hdr_keys & {'能力程度', '是否为重点对象', '走访次数'})):
        target_type = '老人'
        elder_type = gv('老人类型') or '困难'
        norm_ct = ''
    else:
        target_type = gv('目标类型') or ('儿童' if norm_ct else ('老人' if gv('老人类型') else '老人'))
        elder_type = gv('老人类型') or ('困难' if target_type == '老人' else '')

    mode = ctx.get('mode') or 'append'
    id_hash = sha256_hash(id_card.upper()) if id_card else None
    existing = None
    if resident:
        existing = CareTarget.query.filter_by(resident_id=resident.id, target_type=target_type, status='有效').first()
    elif id_hash:
        existing = CareTarget.query.filter_by(id_card_hash=id_hash, target_type=target_type, status='有效').first()

    if existing and mode == 'append':
        return 'skipped'

    ct = existing if (existing and mode == 'overwrite') else CareTarget()
    if not existing or mode != 'overwrite':
        db.session.add(ct)

    ct.resident_id = resident.id if resident else ct.resident_id
    ct.name = (resident.name if resident else name) or ct.name
    if id_card:
        _target_set_enc(ct, 'id_card', id_card)
    ct.target_type = target_type
    ct.elder_type = elder_type
    ct.child_type = norm_ct
    ct.source = gv('来源') or '镇级名单'
    ct.guardian = gv('监护人', '监护人_姓名', '委托照料人_照料人姓名', '父亲姓名', '父亲_姓名', '母亲姓名', '母亲_姓名') or ct.guardian
    g_phone = gv('监护人电话', '监护人_联系电话', '委托照料人_联系电话', '联系电话')
    if g_phone:
        _target_set_enc(ct, 'guardian_phone', g_phone)
    ct.school = gv('就读学校') or ct.school
    ct.difficulty_reason = gv('困难原因', '家庭生活情况', '儿童现状') or ct.difficulty_reason
    ct.need = gv('需求', '救助措施') or ct.need
    ct.guardian_consent = gv('监护人同意') or ct.guardian_consent or '待补录'

    # 164：全部 41/21/11 扩展字段无损入 ext_data（敏感证件与电话 R12 加密）
    ext = _read_care_ext(getattr(ct, 'ext_data', None))
    for h_cn, ek in _TARGET_EXT_HEADER_MAP.items():
        v = raw_row.get(h_cn)
        v_s = str(v).strip() if v is not None else ''
        if not v_s:
            continue
        if ek in _CARE_SENS_EXT_KEYS:
            enc = _care_enc_str(v_s)
            if enc:
                ext[ek + '_enc'] = enc
        else:
            ext[ek] = v_s
    ct.ext_data = _write_care_ext(ext)

    if ct.resident_id:
        sync_resident_tags(ct, 'care_target')
    db.session.flush()
    return 'updated' if (existing and mode == 'overwrite') else 'inserted'


@care_bp.route('/api/special/batch-delete', methods=['POST'])
@login_required
def api_special_batch_delete():
    ids = [int(x) for x in ((request.get_json(silent=True) or {}).get('ids') or []) if str(x).isdigit()]
    if not ids:
        return json_response(False, '请先勾选记录')
    deleted = SpecialSupport.query.filter(SpecialSupport.id.in_(ids)).delete(synchronize_session=False)
    db.session.commit()
    return json_response(True, f'已删除 {deleted} 条', data={'deleted': deleted})


@care_bp.route('/api/special/clear', methods=['POST'])
@login_required
def api_special_clear():
    deleted = SpecialSupport.query.delete(synchronize_session=False)
    from utils.domain_batch import clear_domain_batches
    clear_domain_batches('care_special')
    db.session.commit()
    return json_response(True, f'已清空 {deleted} 条特困供养记录', data={'deleted': deleted})


@care_bp.route('/api/child/batch-delete', methods=['POST'])
@login_required
def api_child_batch_delete():
    ids = [int(x) for x in ((request.get_json(silent=True) or {}).get('ids') or []) if str(x).isdigit()]
    if not ids:
        return json_response(False, '请先勾选记录')
    deleted = UnsupportedChild.query.filter(UnsupportedChild.id.in_(ids)).delete(synchronize_session=False)
    db.session.commit()
    return json_response(True, f'已删除 {deleted} 条', data={'deleted': deleted})


@care_bp.route('/api/child/clear', methods=['POST'])
@login_required
def api_child_clear():
    deleted = UnsupportedChild.query.delete(synchronize_session=False)
    from utils.domain_batch import clear_domain_batches
    clear_domain_batches('care_child')
    db.session.commit()
    return json_response(True, f'已清空 {deleted} 条事实无人抚养儿童记录', data={'deleted': deleted})


@care_bp.route('/api/target/batch-delete', methods=['POST'])
@login_required
def api_target_batch_delete():
    ids = [int(x) for x in ((request.get_json(silent=True) or {}).get('ids') or []) if str(x).isdigit()]
    if not ids:
        return json_response(False, '请先勾选记录')
    ElderServiceRecord.query.filter(ElderServiceRecord.care_target_id.in_(ids)).delete(synchronize_session=False)
    deleted = CareTarget.query.filter(CareTarget.id.in_(ids)).delete(synchronize_session=False)
    db.session.commit()
    return json_response(True, f'已删除 {deleted} 条', data={'deleted': deleted})


@care_bp.route('/api/target/clear', methods=['POST'])
@login_required
@child_rows_guard
def api_target_clear():
    cat = ((request.get_json(silent=True) or {}).get('category') or request.args.get('category') or '').strip()
    q = CareTarget.query
    if cat == 'elder':
        q = q.filter(CareTarget.target_type == '老人')
    elif cat == 'dilemma':
        q = q.filter(CareTarget.target_type == '儿童', CareTarget.child_type == '困境')
    elif cat == 'migrant':
        q = q.filter(CareTarget.target_type == '儿童', CareTarget.child_type == '流动')
    elif cat == 'leftbehind':
        q = q.filter(CareTarget.target_type == '儿童', CareTarget.child_type == '留守')
    ids = [r.id for r in q.all()]
    if ids:
        ElderServiceRecord.query.filter(ElderServiceRecord.care_target_id.in_(ids)).delete(synchronize_session=False)
        deleted = CareTarget.query.filter(CareTarget.id.in_(ids)).delete(synchronize_session=False)
    else:
        deleted = 0
    from utils.domain_batch import clear_domain_batches
    clear_domain_batches('care_target')
    db.session.commit()
    return json_response(True, f'已清空 {deleted} 条记录', data={'deleted': deleted})


def _age_from_id_card(idc: str):
    """从18位身份证号解析周岁年龄；无法解析时返回 None。"""
    if not idc or len(idc) < 14 or not idc[6:14].isdigit():
        return None
    try:
        today = date.today()
        by, bm, bd = int(idc[6:10]), int(idc[10:12]), int(idc[12:14])
        return today.year - by - ((today.month, today.day) < (bm, bd))
    except Exception:
        return None


@care_bp.route('/api/target/pull-special-elders', methods=['POST'])
@login_required
def api_target_pull_special_elders():
    """164：从特困供养中一键引入 60 岁以上老人至特殊困难老人台账（幂等去重，保留跨账身份关联）。"""
    _ensure_care_columns()
    today = date.today()
    inserted = skipped = 0
    for sp in SpecialSupport.query.filter(SpecialSupport.status != '失效').all():
        idc = _special_decrypt(sp, 'household_id_card')
        age = None
        if idc and len(idc) >= 14 and idc[6:14].isdigit():
            try:
                by, bm, bd = int(idc[6:10]), int(idc[10:12]), int(idc[12:14])
                age = today.year - by - ((today.month, today.day) < (bm, bd))
            except Exception:
                pass
        if age is None or age < 60:
            continue
        h = sp.household_id_card_hash or (sha256_hash(idc.upper()) if idc else None)
        res = Resident.query.filter_by(id_card_hash=h).first() if h else None
        dup = None
        if res:
            dup = CareTarget.query.filter_by(resident_id=res.id, target_type='老人', status='有效').first()
        if not dup and h:
            dup = CareTarget.query.filter_by(id_card_hash=h, target_type='老人', status='有效').first()
        if dup:
            skipped += 1
            continue
        ct = CareTarget(
            resident_id=res.id if res else None,
            name=sp.household_name or (res.name if res else ''),
            target_type='老人',
            elder_type='困难',
            source='特困供养引入',
            guardian_consent='已同意',
            ext_data=_write_care_ext({
                'obj_type': (sp.support_mode or '') + '特困老人',
                'ability_level': sp.self_care_ability or '',
                'economy_status': '特困',
                'is_key_target': '是',
                'village_group_ext': sp.village_group or '',
                'residence_address': sp.address or '',
            }),
        )
        if idc:
            _target_set_enc(ct, 'id_card', idc)
        sp_phone = _special_decrypt(sp, 'phone')
        if sp_phone:
            _target_set_enc(ct, 'guardian_phone', sp_phone)
        db.session.add(ct)
        if ct.resident_id:
            sync_resident_tags(ct, 'care_target')
        inserted += 1
    db.session.commit()
    return json_response(True, f'已一键引入 {inserted} 位 60 岁以上特困老人（跳过已存在 {skipped} 人）', data={
        'inserted': inserted, 'skipped': skipped,
    })


@care_bp.route('/api/global-stats')
@login_required
@child_rows_guard
def api_care_global_stats():
    """182：按身份证哈希跨 6 类台账全局去重统计 + 6 分类独立计数 + 待引入 60+ 特困老人预览。"""
    _ensure_care_columns()
    seen = set()
    raw_total = 0
    special_rows = SpecialSupport.query.filter(SpecialSupport.status != '失效').all()
    child_rows = UnsupportedChild.query.all()
    target_rows = CareTarget.query.filter(CareTarget.status == '有效').all()

    elder_hashes = set()
    elder_cnt = dilemma_cnt = migrant_cnt = leftbehind_cnt = 0

    for sp in special_rows:
        raw_total += 1
        seen.add(sp.household_id_card_hash or f'sp:{sp.id}')
    for ch in child_rows:
        raw_total += 1
        seen.add(ch.id_card_hash or f'ch:{ch.id}')
    for ct in target_rows:
        raw_total += 1
        h = ct.id_card_hash or (ct.resident.id_card_hash if ct.resident else None)
        seen.add(h or f'ct:{ct.id}')
        if ct.target_type == '老人':
            elder_cnt += 1
            if h:
                elder_hashes.add(h)
        elif ct.child_type == '困境':
            dilemma_cnt += 1
        elif ct.child_type == '流动':
            migrant_cnt += 1
        elif ct.child_type == '留守':
            leftbehind_cnt += 1

    pending_elders = []
    for sp in special_rows:
        if not sp.household_id_card_hash or sp.household_id_card_hash in elder_hashes:
            continue
        idc = _special_decrypt(sp, 'household_id_card')
        age_val = _age_from_id_card(idc)
        if age_val is not None and age_val >= 60:
            mode_lbl = sp.support_mode or '分散供养'
            pending_elders.append(f'{sp.household_name}（{age_val}岁·{mode_lbl}）')

    return json_response(True, data={
        'unique_persons': len(seen),
        'raw_records': raw_total,
        'overlap_count': max(0, raw_total - len(seen)),
        'counts': {
            'special': len(special_rows),
            'child': len(child_rows),
            'elder': elder_cnt,
            'dilemma': dilemma_cnt,
            'migrant': migrant_cnt,
            'leftbehind': leftbehind_cnt,
        },
        'pending_special_elders_count': len(pending_elders),
        'pending_special_elders_preview': '、'.join(pending_elders[:5]) + (' 等' if len(pending_elders) > 5 else ''),
    })


_register_domain_batch_routes(care_bp, domain='care_special', log_module='特困人员',
                              url_prefix='/special', row_handler=_care_special_row_handler)
_register_domain_batch_routes(care_bp, domain='care_child', log_module='困境儿童',
                              url_prefix='/child', row_handler=_care_child_row_handler)
_register_domain_batch_routes(care_bp, domain='care_target', log_module='关爱对象',
                              url_prefix='/target', row_handler=_care_target_row_handler)
