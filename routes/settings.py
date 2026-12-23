from flask import Blueprint, g, render_template, request, session, url_for
from models import db, DictCategory, DictItem
from models.todo import TodoItem
from utils.decorators import login_required, admin_required
from utils.helpers import json_response, log_operation, get_dict_items, get_dict_value
from utils.permissions import SETTINGS_HUB_ITEM_PERMISSIONS

settings_bp = Blueprint('settings', __name__)

# Settings use DictCategory '系统设置' to store key-value config


def _get_setting(key, default=''):
    """Get a setting value from the 系统设置 category."""
    cat = DictCategory.query.filter_by(name='系统设置').first()
    if not cat:
        return default
    item = DictItem.query.filter_by(category_id=cat.id, label=key).first()
    return item.value if item else default


def _set_setting(key, value, description=''):
    """Set a setting value in the 系统设置 category."""
    cat = DictCategory.query.filter_by(name='系统设置').first()
    if not cat:
        cat = DictCategory(name='系统设置', description='系统配置参数')
        db.session.add(cat)
        db.session.flush()

    item = DictItem.query.filter_by(category_id=cat.id, label=key).first()
    if item:
        item.value = str(value)
    else:
        item = DictItem(
            category_id=cat.id,
            label=key,
            value=str(value),
            sort_order=0
        )
        db.session.add(item)
    db.session.commit()
    # Patch 215：系统设置进入 30 秒进程缓存，保存后立即失效，避免标题/村名/Logo 短暂回显旧值
    try:
        from app import invalidate_settings_cache
        invalidate_settings_cache()
    except Exception:
        pass


@settings_bp.route('/branding')
@login_required
def branding():
    return render_template('settings/branding.html')


@settings_bp.route('/api/branding', methods=['POST'])
@login_required
def api_branding():
    system_title = request.form.get('system_title', '').strip()

    if not system_title:
        return json_response(False, '系统标题不能为空')

    _set_setting('system_title', system_title, '系统标题')

    # 075 RC-02（Q1 裁定）：村名独立设置项；可空，空时页头副标题回退不带村名口径
    village_name = request.form.get('village_name', '').strip()
    _set_setting('village_name', village_name, '社区名称')
    
    # Handle logo upload
    logo_file = request.files.get('logo_file')
    if logo_file and logo_file.filename:
        ext = logo_file.filename.rsplit('.', 1)[1].lower() if '.' in logo_file.filename else 'png'
        if ext not in ('png','jpg','jpeg','gif','webp'):
            return json_response(False, '仅支持 png/jpg/gif/webp 格式')
        import uuid, os
        from config import Config
        fname = f'logo_{uuid.uuid4().hex[:8]}.{ext}'
        logo_dir = os.path.join(Config.UPLOAD_FOLDER, 'logos')
        os.makedirs(logo_dir, exist_ok=True)
        logo_file.save(os.path.join(logo_dir, fname))
        logo_url = '/uploads/logos/' + fname
        _set_setting('logo_url', logo_url, 'Logo地址')
    elif 'logo_url' in request.form:
        _set_setting('logo_url', request.form.get('logo_url', '').strip(), 'Logo地址')
    
    # Patch 228：仅超级管理员可变更「授权账号界面默认明文展示」开关
    current_user = getattr(g, 'current_user', None)
    if (
        current_user
        and getattr(current_user, 'role_id', None) == 1
        and 'plain_display_mode' in request.form
    ):
        raw_plain = str(request.form.get('plain_display_mode', '0')).strip().lower()
        val_plain = '1' if raw_plain in ('1', 'true', 'yes', 'on') else '0'
        _set_setting('plain_display_mode', val_plain, '授权账号界面默认明文展示')
        if hasattr(g, '_plain_display_mode'):
            g._plain_display_mode = (val_plain == '1')

    log_operation(session.get('username'), '系统设置', 'edit', '更新界面设置', result='success')
    return json_response(True, '保存成功')


@settings_bp.route('/api/branding/data')
@login_required
def api_branding_data():
    current_user = getattr(g, 'current_user', None)
    is_admin = bool(current_user and getattr(current_user, 'role_id', None) == 1)
    data = {
        'system_title': _get_setting('system_title', '社区综合管理系统'),
        'village_name': _get_setting('village_name', ''),
        'logo_url': _get_setting('logo_url', ''),
        'is_admin': is_admin,
    }
    if is_admin:
        data['plain_display_mode'] = _get_setting('plain_display_mode', '0')
    return json_response(True, data=data)


@settings_bp.route('/api/display-policy', methods=['GET', 'POST'])
@login_required
@admin_required
def api_display_policy():
    """Patch 228：超管专属界面明文展示策略读写接口（不改 R12 落盘加密与大屏脱敏）。"""
    if request.method == 'POST':
        payload = request.get_json(silent=True) or {}
        raw = payload.get('plain_display_mode', request.form.get('plain_display_mode', '0'))
        val = '1' if str(raw).strip().lower() in ('1', 'true', 'yes', 'on') else '0'
        _set_setting('plain_display_mode', val, '授权账号界面默认明文展示')
        if hasattr(g, '_plain_display_mode'):
            g._plain_display_mode = (val == '1')
        log_operation(
            session.get('username', ''),
            '系统设置',
            'edit',
            f'更新界面明文展示模式：{"开启" if val == "1" else "关闭"}',
            result='success',
        )
        return json_response(True, '保存成功', data={'plain_display_mode': val == '1'})
    cur = str(_get_setting('plain_display_mode', '0')).strip().lower() in ('1', 'true', 'yes', 'on')
    return json_response(True, data={'plain_display_mode': cur})


@settings_bp.route('/notification')
@login_required
def notification():
    return render_template('settings/notification.html')


@settings_bp.route('/api/notification', methods=['POST'])
@login_required
def api_notification():
    enable_birthday_reminder = request.form.get('enable_birthday_reminder', '0').strip()
    send_time = request.form.get('send_time', '08:00').strip()
    
    _set_setting('enable_birthday_reminder', enable_birthday_reminder, '启用生日提醒')
    _set_setting('send_time', send_time, '提醒发送时间')
    if enable_birthday_reminder == '0':
        TodoItem.query.filter(
            TodoItem.todo_type == 'birthday',
            TodoItem.status == 'todo',
            TodoItem.related_id.isnot(None)
        ).delete(synchronize_session=False)
    
    # Age-based thresholds (default: enabled with 30 days notice)
    for age in [7, 18, 60, 70, 80, 90, 100]:
        enabled = request.form.get(f'enable_age_{age}', '0').strip()
        advance = request.form.get(f'age_{age}_advance', '30').strip()
        _set_setting(f'enable_age_{age}', enabled, f'{age}岁提醒启用')
        _set_setting(f'age_{age}_advance', advance, f'{age}岁提前天数')
        if enabled == '0':
            TodoItem.query.filter(
                TodoItem.todo_type == 'age_reminder',
                TodoItem.status == 'todo',
                TodoItem.related_id.isnot(None),
                TodoItem.title.contains(f'年满{age}岁')
            ).delete(synchronize_session=False)
    db.session.commit()
    
    log_operation(session.get('username'), '系统设置', 'edit', '更新通知配置', result='success')
    return json_response(True, '保存成功')


@settings_bp.route('/api/notification/data')
@login_required
def api_notification_data():
    data = {
        'enable_birthday_reminder': _get_setting('enable_birthday_reminder', '1'),
        'send_time': _get_setting('send_time', '08:00'),
    }
    age_labels = {
        7: '年满7岁(适龄入学)',
        18: '年满18岁(成年/兵役登记)',
        60: '年满60岁(办理养老退休)',
        70: '年满70岁(高龄提醒)',
        80: '年满80岁(办理高龄补贴)',
        90: '年满90岁(办理高龄补贴)',
        100: '年满100岁(办理高龄补贴)',
    }
    for age in [7, 18, 60, 70, 80, 90, 100]:
        data[f'enable_age_{age}'] = _get_setting(f'enable_age_{age}', '1')
        data[f'age_{age}_advance'] = _get_setting(f'age_{age}_advance', '30')
        data[f'age_{age}_label'] = age_labels.get(age, f'年满{age}岁')
    return json_response(True, data=data)


# ─── 设置中心 hub（057a · A 方案 §四 S1 入口页） ─────────────────────────
# 定位：底部「设置」的落点，4 组 × 3 项入口卡，点卡跳原页面（不做无刷新容器）。
# 权限：本蓝图在 ADMIN_BLUEPRINTS（ADMIN 专属），当前产品侧栏设置入口也仅 role_id==1 渲染；
#       分组按项过滤 + 空组整组隐藏（A 方案 §4.3 推论 2/3），为将来放开非 admin 留好结构。
_SETTINGS_HUB = (
    ('账号与权限', (
        ('用户管理', '账号、所属角色与状态', 'user_mgmt.list', 'users'),
        ('角色管理', '角色与权限位分配', 'role_mgmt.list', 'shield-check'),
        ('本机启动口令', '主机1/主机2各自独立口令', 'settings.startup_passphrase', 'key'),
    )),
    ('数据与规则', (
        ('字典管理', '字典分类与字典项', 'dict_mgmt.list', 'book-open'),
        ('字段注册审批', '导入扩展字段的准入', 'resident_enhance.import_registry', 'list-checks'),
        ('数据联动与补贴口径', '可视化配置主档联动与政策性补贴', 'settings.linkage_config', 'settings'),
        ('数据库安全', '备份、恢复与校验', 'backup.index', 'database'),
    )),
    ('界面与展示', (
        ('界面设置', '系统名称与 Logo', 'settings.branding', 'palette'),
        ('通知配置', '提醒渠道与开关', 'settings.notification', 'bell'),
        ('大屏管理', '投屏页面与访问凭证', 'screen_admin.manage', 'monitor'),
    )),
    ('系统与审计', (
        ('设备管理', '机器码准入与解绑', 'device_mgmt.index', 'hard-drive'),
        ('操作日志', '全站操作留痕', 'log.list', 'scroll-text'),
        ('数据库管理面板', '在线 DDL 与体检', 'db_admin.index', 'database-zap'),
        ('系统更新', 'Gitee 单向拉取与离线升级包', 'settings.system_update', 'inbox'),
    )),
)

# Patch 219：七个可下放设置页统一使用权限目录中的 view 权限位。
_HUB_ITEM_PERM = SETTINGS_HUB_ITEM_PERMISSIONS


def _visible_hub_groups(is_admin, has_perm):
    """按权限过滤 hub 入口项；可见项为 0 的分组整组丢弃（A 方案 §4.3 推论 2/3）。

    抽成纯函数（060）：路由只取 g.current_user 与权限判定，过滤规则可单测，
    不依赖请求上下文（url_for 除外，单测在 app context 内调用）。
    """
    groups = []
    for label, items in _SETTINGS_HUB:
        visible = []
        for title, desc, endpoint, icon_name in items:
            perm = _HUB_ITEM_PERM.get(endpoint)
            if not is_admin and not (perm and has_perm(perm)):
                continue
            visible.append({
                'title': title,
                'desc': desc,
                'icon': icon_name,
                'href': url_for(endpoint),
            })
        if visible:
            groups.append({'label': label, 'items': visible})
    return groups


@settings_bp.route('/center')
@login_required
def center():
    """设置中心入口页（hub）。"""
    from flask import g
    from utils.permissions import current_user_has_permission as _has_perm

    user = getattr(g, 'current_user', None)
    is_admin = bool(user and getattr(user, 'role_id', None) == 1)
    return render_template('settings/index.html', groups=_visible_hub_groups(is_admin, _has_perm))


@settings_bp.route('/startup-passphrase')
@login_required
@admin_required
def startup_passphrase():
    """193A：本机独立启动口令管理页（仅本机回环可提交，页面本身 admin 可见）。"""
    from flask import request as _req
    is_local = (_req.remote_addr or '') in ('127.0.0.1', '::1', 'localhost')
    return render_template('settings/startup_passphrase.html', is_local=is_local)


# ─── 数据联动与补贴口径可视化配置（零迁移，存系统设置 JSON） ──────────────
@settings_bp.route('/linkage')
@login_required
def linkage_config():
    """设置中心 → 数据联动与补贴口径可视化配置页。"""
    return render_template('settings/linkage.html')


@settings_bp.route('/api/linkage/data')
@login_required
def api_linkage_data():
    from utils.linkage_config import build_config_view_data
    return json_response(True, data=build_config_view_data())


@settings_bp.route('/api/linkage/policy', methods=['POST'])
@login_required
def api_linkage_save_policy():
    from utils.linkage_config import save_policy_config
    payload = request.get_json(silent=True) or {}
    try:
        save_policy_config(payload)
    except ValueError as e:
        return json_response(False, str(e), code=400)
    log_operation(session.get('username', ''), 'settings', 'update', '更新政策性补贴聚合口径配置')
    return json_response(True, '政策性补贴口径已保存并实时生效')


@settings_bp.route('/api/linkage/sync', methods=['POST'])
@login_required
def api_linkage_save_sync():
    from utils.linkage_config import save_sync_config
    payload = request.get_json(silent=True) or {}
    try:
        save_sync_config(payload)
    except ValueError as e:
        return json_response(False, str(e), code=400)
    log_operation(session.get('username', ''), 'settings', 'update', '更新居民主档跨模块联动字段配置')
    return json_response(True, '居民主档联动配置已保存并实时生效')


@settings_bp.route('/api/linkage/reset', methods=['POST'])
@login_required
def api_linkage_reset():
    from utils.linkage_config import reset_linkage_config
    payload = request.get_json(silent=True) or {}
    scope = (payload.get('scope') or 'all').strip()
    if scope not in ('policy', 'sync', 'all'):
        return json_response(False, '无效的重置范围', code=400)
    reset_linkage_config(scope)
    log_operation(session.get('username', ''), 'settings', 'reset', f'恢复数据联动与补贴口径出厂默认（{scope}）')
    return json_response(True, '已恢复出厂默认配置')


# ─── Patch 196：系统更新（Gitee 单向拉取 + 离线升级包兜底 + SQLite 在线热备） ────
_DEPLOY_ROLE_LABELS = {
    'primary': '办公楼主用机（主机1）',
    'standby': '服务大厅备用机（主机2）',
    'standalone': '单机部署',
}


@settings_bp.route('/system-update')
@login_required
@admin_required
def system_update():
    """设置中心 → 系统更新页。"""
    from utils.system_updater import APP_VERSION, load_update_config
    cfg = load_update_config()
    role = cfg.get('deploy_role', 'standalone')
    return render_template(
        'settings/system_update.html',
        current_version=APP_VERSION,
        repo=cfg.get('repo'),
        channel=cfg.get('channel'),
        deploy_role=role,
        deploy_role_label=_DEPLOY_ROLE_LABELS.get(role, '单机部署'),
    )


@settings_bp.route('/api/update/version')
@login_required
def api_update_version():
    """轻量版本号探活接口（供升级重启后前端自动重连轮询）。"""
    from utils.system_updater import (
        APP_VERSION,
        PROCESS_BOOT_ID,
        read_last_install_result,
        read_update_progress,
    )
    attempt_id = (request.args.get('attempt_id') or '').strip() or None
    current = getattr(g, 'current_user', None)
    last_result = None
    update_progress = None
    if current and getattr(current, 'role_id', None) == 1:
        last_result = read_last_install_result(attempt_id=attempt_id)
        update_progress = read_update_progress(attempt_id=attempt_id)
    return json_response(True, data={
        'version': APP_VERSION,
        'boot_id': PROCESS_BOOT_ID,
        'status': 'ok',
        'last_install_result': last_result,
        'update_progress': update_progress,
    })


@settings_bp.route('/api/update/status')
@login_required
@admin_required
def api_update_status():
    from config import BACKUP_DIR
    from utils.system_updater import (
        APP_VERSION,
        PROCESS_BOOT_ID,
        list_pre_upgrade_backups,
        load_update_config,
        read_last_install_result,
        read_update_progress,
    )
    cfg = load_update_config()
    attempt_id = (request.args.get('attempt_id') or '').strip() or None
    return json_response(True, data={
        'current_version': APP_VERSION,
        'boot_id': PROCESS_BOOT_ID,
        'repo': cfg.get('repo'),
        'channel': cfg.get('channel'),
        'deploy_role': cfg.get('deploy_role', 'standalone'),
        'backups': list_pre_upgrade_backups(BACKUP_DIR),
        'last_install_result': read_last_install_result(attempt_id=attempt_id),
        'update_progress': read_update_progress(attempt_id=attempt_id),
    })


@settings_bp.route('/api/update/check', methods=['POST'])
@login_required
@admin_required
def api_update_check():
    """仅在管理员点击时按需向 Gitee 发起单向 HTTPS GET 检查更新。"""
    from utils.system_updater import PROCESS_BOOT_ID, check_gitee_latest
    try:
        info = check_gitee_latest()
    except ValueError as exc:
        return json_response(False, str(exc))
    except Exception as exc:
        return json_response(False, f'检查更新失败：{exc}')
    info['boot_id'] = PROCESS_BOOT_ID
    return json_response(True, data=info)


@settings_bp.route('/api/update/apply-online', methods=['POST'])
@login_required
@admin_required
def api_update_apply_online():
    import os as _os
    from flask import session as _session
    from config import BACKUP_DIR, DB_PATH, TEMP_DIR
    from utils.helpers import log_operation
    from utils.system_updater import (
        APP_VERSION,
        PROCESS_BOOT_ID,
        check_gitee_latest,
        download_installer,
        hot_backup_sqlite,
        launch_silent_installer,
        load_update_config,
        normalize_attempt_id,
    )

    payload = request.get_json(silent=True) or {}
    requested_version = (payload.get('target_version') or '').strip().lstrip('vV')
    dry_run = bool(payload.get('dry_run'))

    cfg = load_update_config()
    update_dir = _os.path.join(TEMP_DIR, 'updates')
    downloaded_path = ''
    try:
        attempt_id = normalize_attempt_id(payload.get('attempt_id'))
        info = check_gitee_latest(cfg)
        if not info.get('has_update'):
            if info.get('channel_match') is False:
                return json_response(False, (
                    f"当前配置为 {info.get('requested_channel')} 通道，"
                    f"仓库最新发布属于 {info.get('channel')} 通道，未执行升级"
                ))
            return json_response(False, f"当前已是最新版本（v{info.get('current_version')}）")
        if not info.get('security_ready'):
            return json_response(False, (
                f"更新清单未通过安全校验：{info.get('security_error') or '清单字段不完整'}"
            ))

        target_version = (info.get('latest_version') or '').strip()
        if requested_version and requested_version != target_version:
            return json_response(False, '更新清单已变化，请重新点击「检查更新」后再升级')

        download_url = (info.get('download_url') or '').strip()
        filename = (info.get('filename') or '社区综合管理系统服务端_Setup.exe').strip()
        sha256 = (info.get('sha256') or '').strip()
        size_bytes = info.get('size_bytes') or 0
        dl = download_installer(
            download_url,
            update_dir,
            filename=filename,
            expected_sha256=sha256,
            expected_size_bytes=size_bytes,
            token=cfg.get('token', ''),
        )
        downloaded_path = dl.get('path') or ''
        bk = hot_backup_sqlite(DB_PATH, BACKUP_DIR, old_ver=APP_VERSION, new_ver=target_version)
        launch = launch_silent_installer(
            dl['path'],
            dry_run=dry_run,
            target_version=target_version,
            attempt_id=attempt_id,
        )
    except ValueError as exc:
        keep_for_manual = '以管理员身份运行' in str(exc)
        if not keep_for_manual and downloaded_path and _os.path.isfile(downloaded_path):
            try:
                _os.remove(downloaded_path)
            except OSError:
                pass
        return json_response(False, str(exc))
    except Exception as exc:
        if downloaded_path and _os.path.isfile(downloaded_path):
            try:
                _os.remove(downloaded_path)
            except OSError:
                pass
        return json_response(False, f'在线升级准备失败：{exc}')

    if dry_run and downloaded_path and _os.path.isfile(downloaded_path):
        try:
            _os.remove(downloaded_path)
        except OSError:
            pass

    log_operation(_session.get('username') or '', '系统更新', 'edit',
                  f'执行在线升级至 v{target_version}', detail=f"热备={bk['filename']}")
    return json_response(True, '已完成校验与数据库热备，正在执行静默覆盖升级', data={
        'backup_filename': bk['filename'],
        'sha256': dl['sha256'],
        'launched': launch.get('launched', False),
        'current_version': APP_VERSION,
        'boot_id': PROCESS_BOOT_ID,
        'deploy_role': cfg.get('deploy_role', 'standalone'),
        'attempt_id': attempt_id,
        'transport': launch.get('transport', ''),
        'progress_path': launch.get('progress_path', ''),
        'result_path': launch.get('result_path', ''),
        'log_path': launch.get('log_path', ''),
    })


@settings_bp.route('/api/update/apply-offline', methods=['POST'])
@login_required
@admin_required
def api_update_apply_offline():
    import os as _os
    import re as _re
    from flask import session as _session
    from config import BACKUP_DIR, DB_PATH, TEMP_DIR
    from utils.helpers import log_operation
    from utils.system_updater import (
        APP_VERSION,
        PROCESS_BOOT_ID,
        hot_backup_sqlite,
        launch_silent_installer,
        normalize_attempt_id,
        verify_windows_installer,
    )

    f = request.files.get('file')
    if not f or not f.filename:
        return json_response(False, '请选择 .exe 服务端安装包')
    if not f.filename.lower().endswith('.exe'):
        return json_response(False, '离线升级包仅支持 .exe 服务端安装程序')
    expected_sha256 = (request.form.get('sha256') or '').strip()
    dry_run = (request.form.get('dry_run') or '').strip() == '1'
    requested_attempt_id = request.form.get('attempt_id')

    update_dir = _os.path.join(TEMP_DIR, 'updates')
    _os.makedirs(update_dir, exist_ok=True)
    safe_name = _re.sub(r'[\\/:*?"<>|]+', '_', f.filename.strip())
    safe_name = safe_name.strip(' .')
    if not safe_name:
        safe_name = 'ServerSetup.exe'
    if not safe_name.lower().endswith('.exe'):
        safe_name += '.exe'
    dest_path = _os.path.join(update_dir, safe_name)
    try:
        f.save(dest_path)
    except Exception as exc:
        try:
            if _os.path.isfile(dest_path):
                _os.remove(dest_path)
        except OSError:
            pass
        return json_response(False, f'保存离线升级包失败：{exc}')

    try:
        attempt_id = normalize_attempt_id(requested_attempt_id)
        meta = verify_windows_installer(dest_path, expected_sha256=expected_sha256)
        bk = hot_backup_sqlite(DB_PATH, BACKUP_DIR, old_ver=APP_VERSION, new_ver='offline')
        launch = launch_silent_installer(
            dest_path,
            dry_run=dry_run,
            target_version='offline',
            attempt_id=attempt_id,
        )
    except ValueError as exc:
        if '以管理员身份运行' not in str(exc):
            try:
                if _os.path.isfile(dest_path):
                    _os.remove(dest_path)
            except OSError:
                pass
        return json_response(False, str(exc))
    except Exception as exc:
        try:
            if _os.path.isfile(dest_path):
                _os.remove(dest_path)
        except OSError:
            pass
        return json_response(False, f'离线升级准备失败：{exc}')

    if dry_run:
        try:
            if _os.path.isfile(dest_path):
                _os.remove(dest_path)
        except OSError:
            pass

    log_operation(_session.get('username') or '', '系统更新', 'edit',
                  f'执行离线安装包升级（{safe_name}）', detail=f"热备={bk['filename']}")
    return json_response(True, '离线包校验通过并已完成数据库热备，正在执行静默覆盖升级', data={
        'backup_filename': bk['filename'],
        'sha256': meta['sha256'],
        'launched': launch.get('launched', False),
        'current_version': APP_VERSION,
        'boot_id': PROCESS_BOOT_ID,
        'attempt_id': attempt_id,
        'transport': launch.get('transport', ''),
        'progress_path': launch.get('progress_path', ''),
        'result_path': launch.get('result_path', ''),
        'log_path': launch.get('log_path', ''),
    })
