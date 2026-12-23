# -*- coding: utf-8 -*-
"""utils.dynatable_modules — 软表「菜单归属」模块键 ↔ 中文标签、二级胶囊锚点与权限映射真源（2026-11-16 / 184 方案C）。

背景：`dynamic_table.module_key` 是持久化值 + 后端校验白名单（routes/dynatable.py 建表时
按它校验），**键名不得翻译、不得改名**，否则历史台账归属失效、门面层
（utils/roster_facade.get_table(module_key, code)）失效。

但一线使用人员不读英文，界面一律经 `label_for()` 展示中文：键 = 值，中文 = 展示。
新增业务模块时只改本文件的 `MODULE_LABELS`、`TAB_GROUP_CONFIG` 与 `ANCHOR_OPTIONS`，
页面/接口/名册页/页头专属软表条自动跟随。
"""

# 键顺序即「菜单归属」下拉顺序（沿用 078 上线时的顺序，不随新增模块打乱既有位置）
MODULE_LABELS = {
    'pension': '养老保险',        # 社会保障 → 养老保险（/pension/）
    'shop': '店铺信息',           # 居民管理 → 店铺信息（/shop/）
    'safety': '安全工作',         # 社区治理 → 安全工作（/safety/）
    'governance': '综治管理',     # 社区治理 → 综治管理（/mediation/）
    'sanitation': '环卫工作',     # 社区治理 → 环卫工作（/sanitation/）
    'civilization': '文明实践站',  # 党建工作 → 文明实践站（/civilization/）
    'organization': '机构管理',   # 党建/组织架构（/organization/）
    'election': '选举管理',       # 党建工作 → 选举管理（/election/）
    'civil': '民政对象管理',      # 民生保障 → 民政对象管理（/dibao/ 等）
    'veteran': '退役军人服务',    # 民生保障 → 退役军人服务（/veteran/）
    'demand': '民生诉求',         # 民生服务 → 民生诉求（/demand/）
    'dynatable': '自定义台账',     # 不挂业务页，仅在「台账建表」中维护
}

# 合法的归属键（建表校验白名单；顺序与下拉一致）
MODULE_KEYS = tuple(MODULE_LABELS)

# 软表 module_key → 对应业务权限位（供 permissions.py 与 list_dynamic_tabs 单一真源复用）
MODULE_PERM_MAP = {
    'pension': 'pension',
    'shop': 'shop',
    'safety': 'safety',
    'governance': 'mediation',
    'sanitation': 'sanitation',
    'civilization': 'civilization',
    'organization': 'organization',
    'election': 'election',
    'civil': 'dibao',
    'veteran': 'veteran',
    'demand': 'demand',
    'dynatable': 'dynatable',
}

# 页内胶囊组（module_tabs 的 module_key） ↔ 软表 module_key 挂载映射真源：
# - exclude_codes：m031 预置且已有固定入口的内置台账，不重复追加为动态胶囊；
# - row_label：多行带标签栅格组（governance / civil）追加新行时的行标签，单行组为 None；
# - overview：原无胶囊条的独立模块页，存在动态台账时首枚自动补「概览」返回胶囊。
# 注：safety 由第二批安全工作目录树承载（folder + file + table），此处不追加页内胶囊。
TAB_GROUP_CONFIG = {
    'social': {
        'module_key': 'pension',
        'endpoint': 'pension.roster_page',
        'exclude_codes': frozenset({'pension_roster'}),
        'row_label': None,
        'overview': None,
    },
    'resident': {
        'module_key': 'shop',
        'endpoint': 'shop.roster_page',
        'exclude_codes': frozenset({'shop_facility', 'shop_annual_fee'}),
        'row_label': None,
        'overview': None,
    },
    'governance': {
        'module_key': 'governance',
        'endpoint': 'governance.roster_page',
        'exclude_codes': frozenset({
            'gov_special_visit', 'gov_stability_risk', 'gov_mental_health',
            'gov_security_committee', 'gov_criminal', 'gov_road_hazard',
            'gov_key_vehicle', 'gov_guide_station',
        }),
        'row_label': '扩展台账',
        'overview': None,
    },
    'sanitation': {
        'module_key': 'sanitation',
        'endpoint': 'sanitation.roster_page',
        'exclude_codes': frozenset({'sanitation_team', 'sanitation_site', 'sanitation_cleanup'}),
        'row_label': None,
        'overview': {
            'key': 'index',
            'label': '环卫概览',
            'title': '环卫工作概览',
            'endpoint': 'sanitation.index',
        },
    },
    'org': {
        'module_key': 'organization',
        'endpoint': 'dynatable.list_page',
        'exclude_codes': frozenset(),
        'row_label': None,
        'overview': None,
    },
    'civil': {
        'module_key': 'civil',
        'endpoint': 'dynatable.list_page',
        'exclude_codes': frozenset(),
        'row_label': '扩展台账',
        'overview': None,
    },
    'election': {
        'module_key': 'election',
        'endpoint': 'dynatable.list_page',
        'exclude_codes': frozenset({
            'election_fl_reps',
            'election_fl_candidates',
            'election_fl_committee',
            'election_cx_review',
        }),
        'row_label': None,
        'overview': {
            'key': 'index',
            'label': '选举概览',
            'title': '选举管理概览',
            'endpoint': 'election.index',
        },
    },
    'civilization': {
        'module_key': 'civilization',
        'endpoint': 'civilization.roster_page',
        'exclude_codes': frozenset({
            'civilization_activity',
            'civilization_plan',
            'civilization_team_roster',
            'civilization_volunteers',
        }),
        'row_label': None,
        'overview': {
            'key': 'index',
            'label': '实践站概览',
            'title': '文明实践站概览',
            'endpoint': 'civilization.index',
        },
    },
}

# 方案 C（Patch 184）：一级模块 → 可精准挂载的二级业务胶囊锚点真源（零 DDL，写入 LayoutSpec.anchor_tab_key）
# 每项包含 key（锚点标识）、label（展示名）、url（规范页路径，用于返回锚点与页头自动注入匹配）、perm（可选覆写权限位）
ANCHOR_OPTIONS = {
    'civil': [
        {'key': 'elder-subsidy', 'label': '高龄补贴', 'url': '/elder-subsidy/', 'perm': 'dibao'},
        {'key': 'care', 'label': '关爱对象', 'url': '/care/', 'perm': 'care'},
        {'key': 'disabled', 'label': '残疾查询', 'url': '/disabled/', 'perm': 'disabled'},
        {'key': 'dibao', 'label': '低保查询', 'url': '/dibao/', 'perm': 'dibao'},
        {'key': 'youshu', 'label': '优抚对象', 'url': '/youshu/', 'perm': 'dibao'},
        {'key': 'welfare', 'label': '公益岗查询', 'url': '/welfare/', 'perm': 'welfare'},
        {'key': 'vulnerable', 'label': '弱势群体查询', 'url': '/resident/vulnerable', 'perm': 'resident'},
    ],
    'organization': [
        {'key': 'structure', 'label': '组织架构', 'url': '/organization/', 'perm': 'organization'},
        {'key': 'militia', 'label': '民兵管理', 'url': '/organization/militia', 'perm': 'organization'},
        {'key': 'party', 'label': '党员管理', 'url': '/party/', 'perm': 'party'},
        {'key': 'party-development', 'label': '党员发展', 'url': '/party/development', 'perm': 'party'},
        {'key': 'party-activity', 'label': '党务活动', 'url': '/party/activity', 'perm': 'party'},
        {'key': 'dues', 'label': '党费缴纳', 'url': '/party/dues', 'perm': 'party'},
    ],
    'governance': [
        {'key': 'mediation', 'label': '矛盾纠纷化解', 'url': '/mediation/', 'perm': 'mediation'},
        {'key': 'petition', 'label': '信访维稳', 'url': '/governance/petition/', 'perm': 'mediation'},
    ],
    'pension': [
        {'key': 'pension', 'label': '养老保险', 'url': '/pension/', 'perm': 'pension'},
        {'key': 'medical-insurance', 'label': '医保参保管理', 'url': '/medical-insurance/', 'perm': 'medical_insurance'},
        {'key': 'employment', 'label': '就业服务', 'url': '/welfare/employment/', 'perm': 'welfare'},
        {'key': 'retired', 'label': '退休人员', 'url': '/pension/retired/', 'perm': 'pension'},
    ],
    'shop': [
        {'key': 'shop', 'label': '店铺信息', 'url': '/shop/', 'perm': 'shop'},
        {'key': 'query', 'label': '居民查询', 'url': '/resident/', 'perm': 'resident'},
    ],
    'veteran': [
        {'key': 'veteran', 'label': '退伍军人档案', 'url': '/veteran/', 'perm': 'veteran'},
    ],
    'sanitation': [
        {'key': 'index', 'label': '环卫工作', 'url': '/sanitation/', 'perm': 'sanitation'},
    ],
    'civilization': [
        {'key': 'index', 'label': '文明实践站', 'url': '/civilization/', 'perm': 'civilization'},
    ],
    'election': [
        {'key': 'index', 'label': '选举管理', 'url': '/election/', 'perm': 'election'},
    ],
    'demand': [
        {'key': 'demand', 'label': '民生诉求', 'url': '/demand/', 'perm': 'demand'},
    ],
}

# 模块默认返回路径（用于删表回跳或无 anchor_tab_key 时回退）
MODULE_HOME_URLS = {
    'pension': '/pension/',
    'shop': '/shop/',
    'safety': '/safety/',
    'governance': '/mediation/',
    'sanitation': '/sanitation/',
    'civilization': '/civilization/',
    'organization': '/organization/',
    'election': '/election/',
    'civil': '/dibao/',
    'veteran': '/veteran/',
    'demand': '/demand/',
    'dynatable': '/dynatable/',
}

_MODULE_TO_TAB_GROUP = {cfg['module_key']: tg for tg, cfg in TAB_GROUP_CONFIG.items()}


def _norm_path(path):
    p = (path or '').split('?', 1)[0].split('#', 1)[0].strip()
    if not p:
        return '/'
    if p != '/' and p.endswith('/'):
        p = p.rstrip('/')
    return p


_PATH_TO_ANCHOR = {}
for _mk, _opts in ANCHOR_OPTIONS.items():
    for _opt in _opts:
        _PATH_TO_ANCHOR[_norm_path(_opt['url'])] = {
            'module_key': _mk,
            'anchor_key': _opt['key'],
            'label': _opt['label'],
            'url': _opt['url'],
            'perm': _opt.get('perm') or MODULE_PERM_MAP.get(_mk, 'dynatable'),
        }


def permission_module_for(module_key, anchor_key=''):
    """将软表 (module_key, anchor_key) 映射为系统权限模块位。"""
    mk = (module_key or '').strip()
    ak = (anchor_key or '').strip()
    if mk and ak:
        meta = anchor_meta_for(mk, ak)
        if meta and meta.get('perm'):
            return meta['perm']
    return MODULE_PERM_MAP.get(mk, 'dynatable')


def anchor_options_map():
    """返回前端两级联动下拉所需的全部锚点映射。"""
    return {
        mk: [{'key': o['key'], 'label': o['label'], 'url': o['url']} for o in opts]
        for mk, opts in ANCHOR_OPTIONS.items()
    }


def anchor_meta_for(module_key, anchor_key):
    """按 (module_key, anchor_key) 查询二级锚点元数据；无效返回 None。"""
    mk = (module_key or '').strip()
    ak = (anchor_key or '').strip()
    if not mk or not ak:
        return None
    for opt in ANCHOR_OPTIONS.get(mk, ()):
        if opt['key'] == ak:
            return dict(opt, module_key=mk)
    return None


def default_anchor_for(module_key):
    """模块的默认锚点：无公共「扩展台账」行可挂的模块（无 TAB_GROUP_CONFIG，如 veteran）默认挂主页面页头。

    184 套打复核：上传页对 veteran 承诺「（默认）挂退役军人主页面页头」，但原补丁未选锚点时落空值——
    该模块既无公共行又无锚点，建出的表全站无入口。有页内胶囊组的模块仍返回 ''（走公共扩展行）。
    """
    mk = (module_key or '').strip()
    if tab_group_for(mk):
        return ''
    opts = ANCHOR_OPTIONS.get(mk) or []
    return opts[0]['key'] if len(opts) == 1 else ''


def effective_anchor_key(module_key, anchor_key=''):
    """表的生效锚点：显式合法锚点优先，否则模块默认锚点（权限位/页头条/返回锚点统一走这里）。"""
    ak = (anchor_key or '').strip()
    if ak and anchor_meta_for(module_key, ak):
        return ak
    return default_anchor_for(module_key)


def resolve_anchor_by_path(path):
    """按页面路径反查命中的二级胶囊锚点（供页头自动注入条使用）。"""
    return _PATH_TO_ANCHOR.get(_norm_path(path))


def home_url_for(module_key, anchor_key=''):
    """返回软表关联的宿主页 URL（优先二级锚点页，其次一级模块首页）。"""
    meta = anchor_meta_for(module_key, anchor_key)
    if meta:
        return meta['url']
    return MODULE_HOME_URLS.get((module_key or '').strip(), '/dynatable/')


def tab_group_for(module_key):
    """软表 module_key → 对应的页内胶囊组名（无挂载映射则返回 None）。"""
    return _MODULE_TO_TAB_GROUP.get((module_key or '').strip())


def is_builtin_roster_code(module_key, code):
    """判断 code 是否属于该模块已具备固定入口的内置预置台账。"""
    tg = tab_group_for(module_key)
    if not tg:
        return False
    return (code or '').strip() in TAB_GROUP_CONFIG[tg]['exclude_codes']


def label_for(module_key):
    """键 → 中文标签；空值给占位符，未知键原样回显（不静默吞掉异常数据）。"""
    key = (module_key or '').strip()
    if not key:
        return '未指定'
    return MODULE_LABELS.get(key, key)


def module_options():
    """下拉选项：[{'value': 键, 'label': 中文}]。值必须是键，提交给后端仍是英文键。"""
    return [{'value': key, 'label': label} for key, label in MODULE_LABELS.items()]
