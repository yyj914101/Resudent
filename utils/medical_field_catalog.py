# -*- coding: utf-8 -*-
"""utils.medical_field_catalog — 医保缴费三分类字段目录（054-B 唯一真源）。

设计（对齐 utils.certificate_catalog 的单一定义源模式）：
- INSURANCE_TYPES：三分类枚举（resident 居民 / employee 职工 / other 其他）
- COMMON_FIELDS：三 tab 通用字段（映射 MedicalInsurance 模型列）
- TYPE_FIELDS：各分类专属字段；resident 映射模型列，employee/other 存 ext_data JSON
- EXT_DATA_KEYS：需要走 ext_data 的字段 key 集合（非模型列）

口径（任务书 §约束 2）：模型/模板/JS/导入表头**均从本目录派生**，禁止硬编码字段。
外部表格结构变化 → 只改本目录 + 注册，不动代码。
"""
import json
import re

INSURANCE_TYPES = [
    {'value': 'resident', 'label': '居民医保'},
    {'value': 'employee', 'label': '职工医保'},
    {'value': 'other', 'label': '其他'},
]
INSURANCE_TYPE_VALUES = {t['value'] for t in INSURANCE_TYPES}
DEFAULT_INSURANCE_TYPE = 'resident'
# 农保（城乡居民养老保险）标记类型：复用医保物理大表与字段口径，仅以 insurance_type 严格隔离
PENSION_INSURANCE_TYPE = 'rural_pension'
PENSION_INSURANCE_LABEL = '城乡居民养老（农保）'


YES_NO = ['是', '否']


def _f(key, label, type_='string', required=False, sensitive=None, dict_=None,
       aliases=None, options=None, default='', in_list=False):
    """字段定义。

    dict_   —— 字典分类名（走 dictStore，需库里有该分类）
    options —— 静态选项（无需字典分类，如「是/否」；优先于 dict）
    aliases —— 旧模板/外部表格的表头别名（导入时按 label 映射，别名一并认）
    """
    return {'key': key, 'label': label, 'type': type_, 'required': required,
            'sensitive': sensitive, 'dict': dict_, 'aliases': list(aliases or []),
            'options': list(options or []), 'default': default, 'in_list': in_list}


# 公共字段（映射模型列）
COMMON_FIELDS = [
    _f('seq_no', '序号', 'int'),
    _f('name', '姓名', required=True, in_list=True),
    _f('id_card', '身份证号', required=True, sensitive='id_card',
       aliases=['身份证号码'], in_list=True),
    _f('gender', '性别', options=['男', '女'], in_list=True),
    _f('contact_phone', '联系电话', sensitive='phone'),
    _f('mobile_phone', '手机号码', sensitive='phone'),
    _f('payment_year', '缴费年度', 'int', in_list=True),
    _f('data_source', '数据来源', dict_='医保数据来源', in_list=True),
    _f('link_status', '关联状态', dict_='医保关联状态', in_list=True),
    _f('verify_status', '核对状态', dict_='医保核对状态', in_list=True),
    _f('import_batch', '导入批次'),
    _f('exception_note', '异常说明'),
    _f('remark', '备注', 'text'),
]

# 居民医保专属（映射模型列 + 160 ext_data 扩展列，兼容真实整合表全部 14 列）
RESIDENT_EXT_FIELDS = [
    _f('retire_type', '退休性质'),
    _f('is_local_hukou', '是否本地户籍', options=YES_NO),
    _f('paid_history', '历年缴费情况', 'json'),
]

RESIDENT_FIELDS = [
    _f('village_group', '所在组', dict_='村组', aliases=['社（组）', '社(组)', '组别'], in_list=True),
    _f('address', '住址', aliases=['户籍住址', '现住址', '居住地址']),
    _f('household_name', '户主姓名'),
    _f('household_property', '户属性', dict_='户属性', aliases=['人员类型']),
    _f('insurance_status', '参保情况', dict_='医保参保情况', aliases=['居民医保参保状态', '参保状态'], in_list=True),
    _f('benefit_cert_status', '待遇认证状态', dict_='医保待遇认证状态', in_list=True),
    _f('is_paid', '是否已缴', options=YES_NO, default='否', aliases=['是否已缴纳', '缴费状态', '医保缴费状态', '缴费情况', '是否缴费', '是否交费', '参保缴费状态'], in_list=True),
    _f('is_state_paid', '是否国家代缴', options=YES_NO, default='否', in_list=True),
    _f('state_paid_identity', '国家代缴身份', dict_='医保国家代缴身份'),
    _f('is_deductible', '是否可核减', options=YES_NO, default='否', in_list=True),
    _f('deduction_reason', '核减原因', dict_='医保核减原因'),
    _f('is_relocated', '是否异地搬迁', options=YES_NO, default='否'),
] + RESIDENT_EXT_FIELDS

# 160 农保专属扩展列（存 ext_data JSON，与医保解耦，支持动态历年认证轨迹）
PENSION_EXT_FIELDS = [
    _f('person_type', '人员类型'),
    _f('is_local_hukou', '是否本地户籍', options=YES_NO),
    _f('hukou_address', '户籍住址'),
    _f('health_status', '健康状况'),
    _f('cert_history', '历年认证轨迹', 'json'),
]

# 职工医保专属（存 ext_data JSON）
EMPLOYEE_FIELDS = [
    _f('work_unit', '工作单位', in_list=True),
    _f('insured_place', '参保地', in_list=True),
    _f('payment_base', '缴费基数', 'float', in_list=True),
    _f('personal_payment', '个人缴费金额', 'float', in_list=True),
    _f('employer_payment', '单位缴费金额', 'float', in_list=True),
    _f('employee_status', '职工医保状态', dict_='职工医保状态', in_list=True),
]

# 其他（灵活兜底，存 ext_data JSON）
OTHER_FIELDS = [
    _f('insurance_desc', '医保类型说明', 'text', in_list=True),
]

TYPE_FIELDS = {
    'resident': RESIDENT_FIELDS,
    'employee': EMPLOYEE_FIELDS,
    'other': OTHER_FIELDS,
}

# 走 ext_data 的字段 key（非模型列，零数据库迁移）
EXT_DATA_KEYS = frozenset(
    f['key'] for f in (EMPLOYEE_FIELDS + OTHER_FIELDS + RESIDENT_EXT_FIELDS + PENSION_EXT_FIELDS)
)

# 需要按年份字典增量合并的 ext_data JSON 字段
EXT_DICT_MERGE_KEYS = frozenset({'paid_history', 'cert_history'})

# 160 真实整合表业务导入模板表头
REAL_MEDICAL_TEMPLATE_HEADERS = [
    '社（组）', '姓名', '身份证号', '性别', '联系电话', '缴费年度',
    '人员类型', '2026年医保缴费情况', '居民医保参保状态', '退休性质',
    '医保类别', '是否本地户籍', '户籍住址', '备注',
]
REAL_PENSION_TEMPLATE_HEADERS = [
    '姓名', '身份证号', '性别', '联系电话', '人员类型', '待遇认证状态',
    '是否本地户籍', '户籍住址', '住址', '健康状况',
    '认证2018', '认证2019', '认证2020', '认证2021', '认证2022', '备注',
]

_CERT_YEAR_RE_1 = re.compile(r'^(?:待遇)?认证[\s_\-]*(\d{4})年?$')
_CERT_YEAR_RE_2 = re.compile(r'^(\d{4})年?[\s_\-]*(?:待遇)?认证$')
_MED_PAID_YEAR_RE = re.compile(r'^(\d{4})年?(?:医保)?缴费(?:情况|状态)$')


def match_cert_year_header(header):
    """动态匹配任意年份农保认证列（如 认证2018 / 2023认证 / 2026年认证）。"""
    h = (header or '').strip()
    if not h:
        return None
    m = _CERT_YEAR_RE_1.match(h) or _CERT_YEAR_RE_2.match(h)
    return m.group(1) if m else None


def match_med_paid_year_header(header):
    """动态匹配任意年份医保缴费列（如 2026年医保缴费情况 / 2027医保缴费情况）。"""
    h = (header or '').strip()
    if not h:
        return None
    m = _MED_PAID_YEAR_RE.match(h)
    return m.group(1) if m else None


# 所有字段 key（用于导入表头/序列化兜底）
ALL_FIELD_KEYS = frozenset(
    f['key'] for f in (COMMON_FIELDS + RESIDENT_FIELDS + EMPLOYEE_FIELDS + OTHER_FIELDS + PENSION_EXT_FIELDS)
)

# ext_data 里声明为 sensitive 的字段 → 加密类型（P2-7：动态字段不得绕过 R12）
SENSITIVE_EXT_KEYS = {
    f['key']: f['sensitive']
    for f in (EMPLOYEE_FIELDS + OTHER_FIELDS) if f.get('sensitive')
}


def fields_for(insurance_type):
    """某分类的完整字段列表（公共 + 专属），按展示顺序。"""
    return COMMON_FIELDS + TYPE_FIELDS.get(insurance_type, RESIDENT_FIELDS)


def field_map(insurance_type):
    return {f['key']: f for f in fields_for(insurance_type)}


def label_to_key_map(insurance_type):
    """表头 label → 字段 key，含旧模板别名（054 复核 P1-4：旧表头不得被静默丢弃）。"""
    out = {}
    for f in fields_for(insurance_type):
        out[f['label']] = f['key']
        for alias in f['aliases']:
            out[alias] = f['key']
    return out


def read_ext_data(ext_data):
    """ext_data JSON → dict（容错）。"""
    if not ext_data:
        return {}
    try:
        v = json.loads(ext_data)
        return v if isinstance(v, dict) else {}
    except (ValueError, TypeError):
        return {}


def write_ext_data(mapping):
    """dict → ext_data JSON 字符串（空 dict 返回 None）。"""
    return json.dumps(mapping, ensure_ascii=False) if mapping else None


def pension_fields():
    """160 农保（城乡居民养老）独立字段清单（含人员类型/户籍/健康/动态历年认证轨迹）。"""
    base_res = [f for f in RESIDENT_FIELDS if f['key'] not in {'retire_type', 'is_local_hukou', 'paid_history'}]
    out = []
    for f in (COMMON_FIELDS + base_res + PENSION_EXT_FIELDS):
        if f['key'] == 'insurance_status':
            f = dict(f, dict='养老保险参保状态')
        elif f['key'] == 'benefit_cert_status':
            f = dict(f, dict='养老待遇认证状态')
        out.append(f)
    return out


def pension_label_to_key_map():
    """160 农保导入表头映射（住址→address，户籍住址→hukou_address，人员类型→person_type）。"""
    out = {}
    for f in pension_fields():
        out[f['label']] = f['key']
        for alias in f['aliases']:
            out[alias] = f['key']
    out['户籍住址'] = 'hukou_address'
    out['住址'] = 'address'
    out['人员类型'] = 'person_type'
    return out
