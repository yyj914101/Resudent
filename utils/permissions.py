import json

from flask import g, has_request_context, request, session

from models import Role, User


PERMISSION_SCHEMA_KEY = '__schema_version__'
PERMISSION_SCHEMA_VERSION = 3
PERMISSION_ACTIONS = ('view', 'add', 'edit', 'delete', 'export')
SPECIAL_KEYS = ('view_sensitive', 'death_confirm', 'import_batch', 'backup_restore', 'mask_config')
LEGACY_OPEN_MODULES = {'medical_insurance'}

# Patch 219：设置中心可下放项的唯一权限目录。前端角色编辑器从该目录渲染，
# 请求鉴权、设置中心卡片和侧栏入口也共用同一口径，避免“界面能勾、后端不认”或
# “前端隐藏、API 仍可绕过”的漂移。
SETTINGS_PERMISSION_CATALOG = {
    'dict': {
        'label': '字典管理',
        'actions': ('view', 'add', 'edit', 'delete'),
        'action_labels': {'view': '查看', 'add': '新增', 'edit': '编辑', 'delete': '删除'},
        'hint': '系统内部保留分类不通过字典接口开放。',
        'hub_endpoint': 'dict_mgmt.list',
    },
    'import_registry': {
        'label': '字段注册审批',
        'actions': ('view', 'edit'),
        'action_labels': {'view': '查看', 'edit': '审批'},
        'hint': '负责导入扩展字段的查看、批准与拒绝。',
        'hub_endpoint': 'resident_enhance.import_registry',
    },
    'linkage_config': {
        'label': '数据联动与补贴口径',
        'actions': ('view', 'edit'),
        'action_labels': {'view': '查看', 'edit': '保存/重置'},
        'hint': '编辑权限同时包含保存配置与恢复出厂默认。',
        'hub_endpoint': 'settings.linkage_config',
    },
    'branding': {
        'label': '界面设置',
        'actions': ('view', 'edit'),
        'action_labels': {'view': '查看', 'edit': '保存'},
        'hint': '控制系统标题、社区名称与 Logo。',
        'hub_endpoint': 'settings.branding',
    },
    'notification': {
        'label': '通知配置',
        'actions': ('view', 'edit'),
        'action_labels': {'view': '查看', 'edit': '保存'},
        'hint': '控制生日与年龄提醒的开关和时间。',
        'hub_endpoint': 'settings.notification',
    },
    'screen_admin': {
        'label': '大屏管理',
        'actions': ('view', 'add', 'edit', 'delete'),
        'action_labels': {'view': '查看/复制凭证', 'add': '新增终端', 'edit': '改配置/轮换/撤销', 'delete': '删除终端'},
        'hint': '查看权限即可看到投屏地址与访问凭证；凭证操作随本页一起下放。',
        'hub_endpoint': 'screen_admin.manage',
    },
    'db_admin': {
        'label': '数据库管理',
        'actions': ('view', 'add', 'edit'),
        'action_labels': {'view': '查看/体检', 'add': '建表/加字段', 'edit': '改表/维护'},
        'hint': '红级改列、清空表与删表永久仅超级管理员。',
        'hub_endpoint': 'db_admin.index',
    },
}

SETTINGS_HUB_ITEM_PERMISSIONS = {
    spec['hub_endpoint']: f'{module}.view'
    for module, spec in SETTINGS_PERMISSION_CATALOG.items()
}
SETTINGS_DELEGATABLE_PERMISSIONS = frozenset(
    f'{module}.{action}'
    for module, spec in SETTINGS_PERMISSION_CATALOG.items()
    for action in spec['actions']
)
SETTINGS_KNOWN_PERMISSIONS = frozenset(
    f'{module}.{action}'
    for module in SETTINGS_PERMISSION_CATALOG
    for action in PERMISSION_ACTIONS
)
SETTINGS_NON_DELEGATABLE_PERMISSIONS = SETTINGS_KNOWN_PERMISSIONS - SETTINGS_DELEGATABLE_PERMISSIONS

# 数据库管理面板黄级动作拆成精确动作位：新增类只要求 db_admin.add，
# 原有结构维护只要求 db_admin.edit；红级端点不进入可下放目录。
DB_ADMIN_ADD_ACTIONS = frozenset({'create_table', 'add_column', 'create_index'})
DB_ADMIN_EDIT_ACTIONS = frozenset({'drop_index', 'rename_table', 'copy_table', 'analyze', 'vacuum'})
DB_ADMIN_YELLOW_ACTIONS = DB_ADMIN_ADD_ACTIONS | DB_ADMIN_EDIT_ACTIONS
DB_ADMIN_YELLOW_SENTINEL = '__db_admin_yellow__'
DICT_SAVE_SENTINEL = '__dict_save__'


PUBLIC_ENDPOINTS = {
    # 语义：enforce_role_permissions 不注入权限判定；豁免端点的登录/权限由端点自身
    # 装饰器或体内自校验负责（021 API-01 起本表是「enforce 豁免白名单」而非仅「免登录表」）。
    'auth.login',
    'auth.logout',
    # P1-2 整改：强制改密（登录后访问，端点内自校验 session）
    'auth.change_password',
    # B13 口令通道（T05）：启动必经，免登录但仅回环（端点内自校验）
    'auth.bootstrap_key',
    'auth.bootstrap_token_issue',
    'auth.unlock',
    'auth.key_status',
    'auth.passphrase_slot',  # 193A：仅回环 + 已解锁自校验，添加备用机独立启动口令信封
    'auth.recovery',  # 灾备恢复页：端点内回环 + 备份口令双自校验（021 API-01 归类）
    'static',
    # serve_upload 已移除（T07）：改为端点内自校验子目录权限
    'serve_upload',  # app 级端点：函数体内自校验子目录权限（021 API-01 归类）
    'root',  # app 级 '/'：redirect 目标 dashboard.index 有 @login_required 兜底
    # dashboard 聚合页：全体登录角色可见（@login_required 自校验；数据组装侧已脱敏）
    'dashboard.index',
    'dashboard.dashboard_stats',
    # 大屏展示端（048）：公开投屏免登录，端点内 token 自校验（_valid_token + 403）
    'screen.page',
    'screen.api_overview',
    # 设备准入（049）：客户端握手，免登录；端点内 Ed25519 验签 + 白名单 + 状态机自校验
    'device_handshake.handshake',
    'device_handshake.status',
    'device_handshake.peer_handshake',
    # 057b：心跳/在线人数——全体登录角色可见（@login_required 端点内自校验，
    # 同 dashboard.index 先例）；漏归 = 默认拒绝 403（ADR-016）
    'presence.heartbeat',
    'presence.online_count',
}

ENDPOINT_MODULES = {
    # ADR-023（063）：端点级归类——同一蓝图内允许不同端点归不同权限。
    # 键 = 完整 endpoint，值 = 模块键（按 action_for_request 推动作位）| None。
    # None 语义 =「登录即可」：enforce 不注入权限判定，登录由端点 @login_required 自校验，
    # 可见性/数据范围由端点内自证。None 条目**严禁**用于未挂 @login_required 的端点。
    # 判定优先级：PUBLIC_ENDPOINTS → 本表 → ADMIN_BLUEPRINTS → BLUEPRINT_MODULES → 默认拒绝。
    'settings.center': None,  # 057a hub：非 admin 可达，卡片的按项可见性由 _HUB_ITEM_PERM 过滤
    # Patch 219：设置中心只逐接口开放目录中的七项业务配置；其余 settings
    # 端点仍落在 ADMIN_BLUEPRINTS，保持启动口令、系统更新等管理员红线。
    'settings.branding': 'branding.view',
    'settings.api_branding_data': 'branding.view',
    'settings.api_branding': 'branding.edit',
    'settings.notification': 'notification.view',
    'settings.api_notification_data': 'notification.view',
    'settings.api_notification': 'notification.edit',
    'settings.linkage_config': 'linkage_config.view',
    'settings.api_linkage_data': 'linkage_config.view',
    'settings.api_linkage_save_policy': 'linkage_config.edit',
    'settings.api_linkage_save_sync': 'linkage_config.edit',
    'settings.api_linkage_reset': 'linkage_config.edit',
    'resident_enhance.import_registry': 'import_registry.view',
    'resident_enhance.import_registry_approve': 'import_registry.edit',
    'resident_enhance.import_registry_reject': 'import_registry.edit',
    # 字典管理：按端点精确授权；保存端点按表单 id 区分新增/编辑。
    'dict_mgmt.api_categories': 'dict.view',
    'dict_mgmt.api_category_save': DICT_SAVE_SENTINEL,
    'dict_mgmt.api_category_delete': 'dict.delete',
    'dict_mgmt.api_items': 'dict.view',
    'dict_mgmt.api_item_save': DICT_SAVE_SENTINEL,
    'dict_mgmt.api_item_toggle': 'dict.edit',
    'dict_mgmt.api_item_delete': 'dict.delete',
    # 大屏管理整页下放；查看权限包含投屏地址/凭证可见，动作逐项区分。
    'screen_admin.manage': 'screen_admin.view',
    'screen_admin.api_config': 'screen_admin.view',
    'screen_admin.api_screens': 'screen_admin.view',
    'screen_admin.api_screen_create': 'screen_admin.add',
    'screen_admin.api_screen_rotate': 'screen_admin.edit',
    'screen_admin.api_screen_revoke': 'screen_admin.edit',
    'screen_admin.api_screen_delete': 'screen_admin.delete',
    'screen_admin.api_screen_qr': 'screen_admin.view',
    'screen_admin.api_config_save': 'screen_admin.edit',
    'screen_admin.api_token_rotate': 'screen_admin.edit',
    # 数据库管理只读 + 黄级动态授权；红级端点刻意缺省，回落到 ADMIN_BLUEPRINTS。
    'db_admin.index': 'db_admin.view',
    'db_admin.api_overview': 'db_admin.view',
    'db_admin.api_tables': 'db_admin.view',
    'db_admin.api_table_detail': 'db_admin.view',
    'db_admin.api_check': 'db_admin.view',
    'db_admin.api_reconcile': 'db_admin.view',
    'db_admin.api_audit': 'db_admin.view',
    'db_admin.api_preview': DB_ADMIN_YELLOW_SENTINEL,
    'db_admin.api_execute': DB_ADMIN_YELLOW_SENTINEL,
    # 081：统一统计端点——端点内按指标 permission 二次校验（f'{permission}.view'）；
    # None 仅表示「登录即可」，登录已由端点 @login_required 自校验（对齐 063/ADR-023 约束）。
    'metrics.query': None,
}

ADMIN_BLUEPRINTS = {
    'backup',
    'db_admin',  # 025 数据库管理面板：admin 专属（ADR-016 归类）
    # 027：'dict_mgmt' 移至 BLUEPRINT_MODULES（'dict' 模块键）——字典 Bundle 端点按 dict.view 授权，
    # 管理端点仍由端点级 @admin_required 锁定；分类变化不放开任何既有端点。
    'log',
    'role_mgmt',
    'settings',  # 063：仅 settings.center 由 ENDPOINT_MODULES 端点级豁免，其余端点仍 admin 专属
    'screen_admin',  # 048：大屏管理端（admin 专属配置）
    'device_mgmt',  # 049：设备准入白名单管理（admin 专属：审批即放行一台设备）
    'user_mgmt',
}

BLUEPRINT_MODULES = {
    'care': 'care',
    'demand': 'demand',  # 090A：民生诉求（demand 新蓝图，登记→办结两跳状态机）
    'certificate': 'certificate',
    'civilization': 'civilization',  # 089：文明实践站（civilization 门面 + 软表活动记录 + 公约固定表）
    'death_report': 'death_report',
    'dibao': 'dibao',
    # 优抚对象（2026-11-16）：民政对象第 6 类台账，复用低保模块位——同一批经办人，
    # 既有角色权限设置零变化（无需补授权）；若后续需要独立授权粒度，另派单拆键。
    'youshu': 'dibao',
    'elder_subsidy': 'dibao',  # 167：高龄补贴物理表，同民政对象组复用低保模块位
    'dict_mgmt': 'dict',  # 027：字典模块位——Bundle GET 归 dict.view；管理端点另挂 @admin_required
    'dynatable': 'dynatable',  # 078：软表引擎（首期统一模块键，表级权限二期）
    'disabled': 'disabled',
    'election': 'election',  # 090B：公共事务·选举（届次状态机 + 选民名册 + 结果；动作位自动映射）
    'governance': 'mediation',  # 综治管理 4 台账复用 mediation 权限位（对齐 exe 先例）
    'mediation': 'mediation',
    'medical_insurance': 'medical_insurance',
    'notice': 'notice',  # 045：补贴公示（模板 6 端点 + 记录 8 端点，动作位自动映射）
    'word_form': 'notice',  # 通用 Word (.docx) 表单中心（复用 notice 权限位，零角色迁移）
    'organization': 'organization',
    'party': 'party',
    'pension': 'pension',  # 088：养老保险（pension 门面 + 软表参保名册 + 两指标）
    'report': 'report',  # T17-3/4（详细设计 §4.1 report.* 权限键；stats_table/roster_view→view、export_*→export）
    'reconcile': 'reconcile',  # T15-4（详细设计 §4.1 L843-851：reconcile.* 新增模块位，公安/殡葬对账）
    'resident': 'resident',
    'resident_enhance': 'resident',
    'sanitation': 'sanitation',  # 090C：环卫工作（sanitation 门面 + 三软表 + 两指标 + 092 照片附件）
    'safety': 'safety',  # 030：安全工作模块（档案目录树+上传下载+搜索），GET→view / POST→edit 自动映射
    'shop': 'shop',  # 店铺信息（居民管理组；view/add/edit/delete/export 动作位自动映射）
    'subsidy': 'subsidy',
    'todo': 'todo',
    'veteran': 'veteran',
    'visit': 'visit',  # T18-1（详细设计 §1.1 L55：visit.* 新增模块位）
    'warn': 'warn',  # T19（详细设计 §1.1：warn.* 新增模块位，R8 到期预警）
    'welfare': 'welfare',
}


def _default_special_for_role(role_name=''):
    """内置角色默认 special 权限（Patch 214：用于存量脏数据自愈兜底）。"""
    base = {key: False for key in SPECIAL_KEYS}
    if (role_name or '').strip() == '民政主任':
        base['view_sensitive'] = True
        base['death_confirm'] = True
    return base


def normalize_role_permissions(permissions, role_name=''):
    """v2→v3 继承（D8）：既有 module.action 键逐位不变；special 键缺省全 false（民政主任例外由种子写入）。

    Patch 214 容错自愈：若存量库中 `special` 被旧前端写坏为布尔值 `True` 或非字典，
    不再抛 AttributeError 导致全站 500，而是安全还原为合法字典。
    """
    normalized = dict(permissions) if isinstance(permissions, dict) else {}
    # Patch 219：已知设置模块中不属于允许动作的权限键（如 db_admin.delete）不参与运行时判定。
    for blocked_key in SETTINGS_NON_DELEGATABLE_PERMISSIONS:
        normalized.pop(blocked_key, None)
    raw_ver = normalized.get(PERMISSION_SCHEMA_KEY, 0)
    if isinstance(raw_ver, bool):
        schema_version = 0
    else:
        try:
            schema_version = int(raw_ver or 0)
        except (TypeError, ValueError):
            schema_version = 0
    if schema_version < PERMISSION_SCHEMA_VERSION:
        for module in LEGACY_OPEN_MODULES:
            for action in PERMISSION_ACTIONS:
                normalized.setdefault(f'{module}.{action}', True)
    # v3 新增：special 键强制为 dict；非 dict（如损坏的 True）按角色默认安全自愈
    raw_special = normalized.get('special')
    if isinstance(raw_special, dict):
        special = {key: bool(raw_special.get(key, False)) for key in SPECIAL_KEYS}
        for k, v in raw_special.items():
            if k not in special:
                special[k] = bool(v)
    else:
        special = _default_special_for_role(role_name=role_name)
    normalized['special'] = special
    normalized[PERMISSION_SCHEMA_KEY] = PERMISSION_SCHEMA_VERSION
    return normalized


def sanitize_role_permissions_for_save(permissions, existing_permissions=None, role_name=''):
    """Patch 214：保存角色权限前的强 Schema 归一化，禁止把 special 拍平为布尔值落库。"""
    incoming = dict(permissions) if isinstance(permissions, dict) else {}
    raw_special = incoming.get('special')
    if not isinstance(raw_special, dict):
        # 若提交端未传合法 special 字典（例如旧前端或被拍平的 true），保留既有合法 special 或默认项
        prev = existing_permissions if isinstance(existing_permissions, dict) else {}
        prev_special = prev.get('special')
        if isinstance(prev_special, dict):
            incoming['special'] = dict(prev_special)
        else:
            incoming['special'] = _default_special_for_role(role_name=role_name)
    cleaned = {}
    for k, v in incoming.items():
        if k == 'special':
            cleaned['special'] = v
        elif k == PERMISSION_SCHEMA_KEY:
            cleaned[k] = PERMISSION_SCHEMA_VERSION
        elif k == '*' or '.' in str(k):
            if v:
                cleaned[str(k)] = True
    cleaned[PERMISSION_SCHEMA_KEY] = PERMISSION_SCHEMA_VERSION
    return normalize_role_permissions(cleaned, role_name=role_name)


def settings_permission_catalog_payload():
    """返回可直接嵌入角色管理页的 JSON 权限目录（Patch 219）。"""
    modules = {}
    for module, spec in SETTINGS_PERMISSION_CATALOG.items():
        modules[module] = {
            'label': spec['label'],
            'actions': list(spec['actions']),
            'action_labels': dict(spec.get('action_labels') or {}),
            'hint': spec.get('hint') or '',
        }
    return {
        'modules': modules,
        'action_order': list(PERMISSION_ACTIONS),
        'delegatable_keys': sorted(SETTINGS_DELEGATABLE_PERMISSIONS),
    }


def non_delegatable_settings_permissions(permissions):
    """列出提交数据中命中设置模块红线/无效动作的权限键（供角色保存 400 使用）。"""
    if not isinstance(permissions, dict):
        return []
    return sorted(
        str(key) for key, enabled in permissions.items()
        if enabled and str(key) in SETTINGS_NON_DELEGATABLE_PERMISSIONS
    )


def can_access_settings_center(user=None):
    """拥有任一已下放设置页 view 权限时才显示侧栏设置入口（超级管理员恒可见）。"""
    if user is None and has_request_context():
        user = getattr(g, 'current_user', None)
    if not user:
        return False
    if getattr(user, 'role_id', None) == 1:
        return True
    return any(
        user_has_permission(user, f'{module}.view')
        for module in SETTINGS_PERMISSION_CATALOG
    )


def _load_permissions(user):
    if not user:
        return {}
    if user.role_id == 1:
        return {'*': True}
    cache_key = getattr(user, 'role_id', None)
    if has_request_context():
        cache = getattr(g, '_sc_perm_cache', None)
        if cache is None:
            cache = {}
            g._sc_perm_cache = cache
        if cache_key in cache:
            return cache[cache_key]
    role = Role.query.get(user.role_id)
    if not role:
        perms = {}
    else:
        try:
            raw = json.loads(role.permissions or '{}')
            perms = normalize_role_permissions(raw, role_name=role.name)
        except (TypeError, ValueError, AttributeError):
            perms = normalize_role_permissions({}, role_name=role.name)
    if has_request_context():
        g._sc_perm_cache[cache_key] = perms
    return perms


def invalidate_request_permission_cache():
    """使当前请求内的用户/角色权限缓存立即失效（请求外调用为空操作）。"""
    if not has_request_context():
        return
    for attr in ('_sc_perm_cache', '_sc_perm_user_cache'):
        try:
            delattr(g, attr)
        except AttributeError:
            pass


def user_has_permission(user, perm_key):
    if not user:
        return False
    if user.role_id == 1:
        return True
    perms = _load_permissions(user)
    # Patch 219：历史通配符只覆盖既有业务权限，不自动扩权到新下放的设置项；
    # 设置项必须由管理员在角色页显式勾选对应 module.action。
    if perm_key in SETTINGS_DELEGATABLE_PERMISSIONS:
        return bool(perms.get(perm_key))
    if perm_key.startswith('special.'):
        raw_special = perms.get('special')
        special = raw_special if isinstance(raw_special, dict) else {}
        return bool(perms.get('*') or special.get(perm_key.split('.', 1)[1]))
    return bool(perms.get('*') or perms.get(perm_key))


def user_has_special(user, special_key):
    """special 位查询（显式装饰器用）：@permission_required('special.death_confirm')。"""
    return user_has_permission(user, f'special.{special_key}')


def current_user_has_permission(perm_key):
    user_id = session.get('user_id')
    if not user_id:
        return False
    user = None
    if has_request_context():
        g_user = getattr(g, 'current_user', None)
        if g_user is not None and getattr(g_user, 'id', None) == user_id:
            user = g_user
        else:
            u_cache = getattr(g, '_sc_perm_user_cache', None)
            if u_cache is None:
                u_cache = {}
                g._sc_perm_user_cache = u_cache
            if user_id in u_cache:
                user = u_cache[user_id]
            else:
                user = User.query.get(user_id)
                u_cache[user_id] = user
    else:
        user = User.query.get(user_id)
    return user_has_permission(user, perm_key)


def response_wants_json():
    return (
        request.is_json
        or request.path.startswith('/api/')
        or '/api/' in request.path
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    )


def module_for_endpoint(endpoint):
    if not endpoint or '.' not in endpoint:
        return None
    blueprint = endpoint.rsplit('.', 1)[0]
    return BLUEPRINT_MODULES.get(blueprint)


def action_for_request(endpoint):
    view_name = endpoint.rsplit('.', 1)[-1] if endpoint else ''
    path = request.path.lower()
    method = request.method.upper()

    if 'export' in view_name or '/export' in path or 'word' in view_name:
        return 'export'
    if 'delete' in view_name or '/delete' in path or method == 'DELETE':
        return 'delete'
    if method == 'POST':
        if any(token in view_name for token in ('save', 'add', 'import', 'upload', 'create', 'auto_create')):
            return 'add'
        if any(token in view_name for token in ('edit', 'update', 'status', 'done', 'approve', 'reject', 'cancel', 'close', 'return', 'execute', 'restore', 'clear')):
            return 'edit'
        # T20-4：查询/预览类 POST 归 view（自定义查询构建器，非写操作）。
        # 021 API-02：移到写判定之后——写 token 优先，避免未来名字含
        # view/preview/query 的写 POST 被降级为 view（现命中 4 处均为纯只读，行为不变）。
        if 'query' in view_name or 'preview' in view_name or 'view' in view_name:
            return 'view'
        return 'edit'
    return 'view'



_WORD_FORM_MODULE_MAP = {
    'governance': 'mediation',
    'safety': 'safety',
    'emergency': 'safety',
    'party': 'party',
    'civilization': 'civilization',
    'election': 'election',
    'sanitation': 'sanitation',
    'pension': 'pension',
    'shop': 'shop',
    'organization': 'organization',
    'disabled': 'disabled',
    'veteran': 'veteran',
    'civil': 'dibao',
    'notice': 'notice',
}


def _resolve_word_form_module():
    """169/183：通用 Word 引擎按 module_key / tpl_id / template_id / rec_id 解耦权限位，默认回退 notice。

    183：模板/记录可解析时以其真实归属（服务端真值）为准——客户端自报的 module_key 只在
    无模板引用的端点（列表筛选/上传/居民回填）生效，杜绝改参越权读写他模块 Word 数据。
    """
    body = {}
    if request.is_json:
        raw_body = request.get_json(silent=True)
        if isinstance(raw_body, dict):
            body = raw_body
    mk = (
        request.args.get('module_key')
        or request.form.get('module_key')
        or str(body.get('module_key') or '')
    ).strip()
    va = request.view_args or {}
    tpl_id = (
        va.get('tpl_id')
        or request.args.get('tpl_id')
        or request.args.get('template_id')
        or request.form.get('template_id')
        or body.get('template_id')
        or body.get('tpl_id')
    )
    rec_id = va.get('rec_id') or request.args.get('rec_id') or body.get('id')
    try:
        from routes.word_form import _get_store
        store = _get_store()
        if not tpl_id and rec_id:
            rec = store.get_record(str(rec_id))
            if rec:
                tpl_id = rec.get('template_id')
        if tpl_id:
            tpl = store.get_template(str(tpl_id))
            if tpl:
                mk = str(tpl.get('module_key') or '').strip()
    except Exception:
        mk = ''
    return _WORD_FORM_MODULE_MAP.get(mk, 'notice')

def required_permission_for_request():
    """端点级权限判定的单一出口（ADR-016 + ADR-023）。

    优先级固定（063 验收 1）：
    1. PUBLIC_ENDPOINTS   → None（登录+权限双豁免，端点内自证）
    2. ENDPOINT_MODULES   → 模块键.动作位；值为 None 时返回 None（登录即可，@login_required 自校验）
    3. ADMIN_BLUEPRINTS   → '__admin__'
    4. BLUEPRINT_MODULES  → 模块键.动作位
    5. 默认拒绝           → '__admin__'（漏归 = 403，红线不放松）
    """
    endpoint = request.endpoint
    if endpoint in PUBLIC_ENDPOINTS:
        return None

    if endpoint in ENDPOINT_MODULES:
        spec = ENDPOINT_MODULES[endpoint]
        if spec is None:
            return None
        if spec == DB_ADMIN_YELLOW_SENTINEL:
            return _db_admin_yellow_permission_for_request()
        if spec == DICT_SAVE_SENTINEL:
            return _dict_save_permission_for_request()
        if '.' in spec:
            return spec
        return f'{spec}.{action_for_request(endpoint)}'

    blueprint = endpoint.rsplit('.', 1)[0] if endpoint and '.' in endpoint else None
    if blueprint in ADMIN_BLUEPRINTS:
        return '__admin__'

    if blueprint == 'word_form':
        wf_mod = _resolve_word_form_module()
        return f'{wf_mod}.{action_for_request(endpoint)}'

    if blueprint == 'dynatable':
        if endpoint == 'dynatable.api_anchored_tables':
            return None
        dt_act = action_for_request(endpoint)
        dt_mod = _resolve_dynatable_module(dt_act)
        return None if dt_mod is None else f'{dt_mod}.{dt_act}'

    module = module_for_endpoint(endpoint)
    if not module:
        # 021 API-01：默认拒绝。未登记进 BLUEPRINT_MODULES/ADMIN_BLUEPRINTS、
        # 也未显式列入 PUBLIC_ENDPOINTS 的端点一律按 __admin__ 处理——
        # 新蓝图忘归类即被锁死（暴露于测试），而非静默绕过权限强制。
        return '__admin__'
    return f'{module}.{action_for_request(endpoint)}'


def _dict_save_permission_for_request():
    """字典保存按严格正整数 id 区分新增/编辑，非法 id 交给路由返回 400。"""
    raw_id = request.form.get('id')
    raw_text = str(raw_id).strip() if raw_id is not None else ''
    if not raw_text:
        return 'dict.add'
    try:
        value = int(raw_text)
    except (TypeError, ValueError):
        return None
    return 'dict.edit' if value > 0 else None


def _db_admin_yellow_permission_for_request():
    """数据库黄级 preview/execute 按 JSON action 精确映射 add/edit。"""
    payload = request.get_json(silent=True)
    action = str(payload.get('action') or '').strip() if isinstance(payload, dict) else ''
    if action in DB_ADMIN_ADD_ACTIONS:
        return 'db_admin.add'
    if action in DB_ADMIN_EDIT_ACTIONS:
        return 'db_admin.edit'
    # 未知/缺失动作不进入权限判定，由路由返回明确的 400；这是参数错误，
    # 不应误报成 403，也不会命中任何执行分支。
    return None


def _dynatable_table_anchor(tbl):
    """软表的生效二级锚点（LayoutSpec.anchor_tab_key，经 effective_anchor_key 收敛模块默认锚点）。"""
    try:
        import os
        import config
        from utils.dynatable_modules import effective_anchor_key
        from utils.softtable_layout import SoftTableLayoutStore
        store = SoftTableLayoutStore(os.path.join(config.DATA_DIR, 'softtable_layouts'))
        lay = {}
        if store.exists(tbl.code):
            lay = store.get_layout(tbl.code, fallback_title=tbl.name, col_count=1) or {}
        return effective_anchor_key(tbl.module_key, str(lay.get('anchor_tab_key') or '').strip())
    except Exception:
        return ''


def _resolve_dynatable_module(action='view'):
    """184：软表 V2 按表归属 module_key / 二级锚点解耦权限位，并兼容旧 dynatable 角色。

    套打复核：路由自带 <code> / <group_name> 时以表的真实归属（服务端真值）为准——客户端自报的
    module_key / anchor_tab_key（query / form / JSON body）只对无表引用的端点（上传页 / 解析 / 建表声明）
    生效，杜绝给民政表带 ?module_key=governance 这类改参越权（183 _resolve_word_form_module 同族）。
    """
    from utils.dynatable_modules import permission_module_for

    va = request.view_args or {}
    code = (va.get('code') or '').strip()
    group_name = (va.get('group_name') or '').strip()
    mk = ak = ''
    if code or group_name:
        try:
            from models import DynamicTable
            if code:
                tbl = DynamicTable.query.filter_by(code=code).first()
            else:
                tbl = (DynamicTable.query.filter_by(group_name=group_name)
                       .order_by(DynamicTable.id.asc()).first())
            if tbl is not None:
                mk = (tbl.module_key or '').strip()
                ak = _dynatable_table_anchor(tbl)
        except Exception:
            mk = ak = ''
    else:
        mk = (
            request.args.get('module_key')
            or request.args.get('module')
            or request.form.get('module_key')
            or request.form.get('module')
            or ''
        ).strip()
        ak = (
            request.args.get('anchor_tab_key')
            or request.args.get('anchor')
            or request.form.get('anchor_tab_key')
            or ''
        ).strip()
        if not mk and request.is_json:
            body = request.get_json(silent=True) or {}
            if isinstance(body, dict):
                mk = str(body.get('module_key') or '').strip()
                if not ak:
                    ak = str(body.get('anchor_tab_key') or '').strip()

    biz_mod = permission_module_for(mk, ak) if mk else 'dynatable'
    if biz_mod == 'dynatable':
        return 'dynatable'

    # 双兼容：拥有业务模块权限位放行；若旧角色仅授予 dynatable 权限位也兼容放行
    user_id = session.get('user_id')
    if user_id:
        user = User.query.get(user_id)
        if user and user.role_id != 1:
            if user_has_permission(user, f'{biz_mod}.{action}'):
                return biz_mod
            if user_has_permission(user, f'dynatable.{action}'):
                return 'dynatable'
    return biz_mod
