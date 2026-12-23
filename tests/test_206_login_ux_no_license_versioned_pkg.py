# -*- coding: utf-8 -*-
"""tests/test_206_login_ux_no_license_versioned_pkg.py — Patch 206 综合回归测试。

覆盖：
1. 登录页双眼睛修复（隐藏 ::-ms-reveal / ::-ms-clear）+ 记住登录状态（30 天持久化 HttpOnly Cookie）+ 不存明文密码；
2. 【设置】-【授权管理】前后端彻底移除：/license/ 返回 404、设置中心不含授权管理、无 enforce_lan_license 拦截；
3. 打包版本管理：全仓唯一版本源 utils/version.py，服务端/客户端 Inno Setup 脚本输出文件名携带 _V{#MyAppVersion}，
   且 build_windows.bat 自动注入 /DMyAppVersion。
"""
import os
import sys
from datetime import timedelta
from pathlib import Path

import pytest

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))


def test_login_page_hides_ms_reveal_and_renders_remember_me():
    css = (BASE / 'static' / 'css' / 'auth_common.css').read_text(encoding='utf-8')
    assert '::-ms-reveal' in css and '::-ms-clear' in css

    html = (BASE / 'templates' / 'auth' / 'login.html').read_text(encoding='utf-8')
    assert 'name="remember_me"' in html
    assert '记住登录状态（30天免输密码）' in html
    # 严禁在前端 localStorage 写入明文密码
    assert 'password' not in html.split('shucun_last_username')[1].split('if (btn && pwd)')[0].lower()


def test_remember_me_controls_session_permanence(isolated_app_factory):
    app = isolated_app_factory({
        'SHUCUN_DISABLE_CSRF': '1',
        'SHUCUN_DISABLE_PASSWORD_CHANGE': '1',
    })
    assert app.config['PERMANENT_SESSION_LIFETIME'] == timedelta(days=30)

    # 1. 勾选 remember_me=1 -> 持久化 30 天 Cookie（Set-Cookie 带 Expires / Max-Age）
    c1 = app.test_client()
    r1 = c1.post('/auth/login', data={
        'username': 'admin', 'password': 'admin123', 'remember_me': '1'
    })
    assert r1.status_code == 302
    set_cookies_1 = ' '.join(r1.headers.getlist('Set-Cookie'))
    assert 'HttpOnly' in set_cookies_1
    assert ('Expires=' in set_cookies_1 or 'Max-Age=' in set_cookies_1)

    # 2. 不勾选 remember_me -> 仅本次会话 Cookie（不带 Max-Age/Expires）
    c2 = app.test_client()
    r2 = c2.post('/auth/login', data={
        'username': 'admin', 'password': 'admin123'
    })
    assert r2.status_code == 302
    set_cookies_2 = ' '.join(r2.headers.getlist('Set-Cookie'))
    assert 'HttpOnly' in set_cookies_2
    assert 'Max-Age=' not in set_cookies_2 and 'Expires=' not in set_cookies_2


def test_license_module_completely_removed(isolated_app_factory):
    assert not (BASE / 'routes' / 'license_mgmt.py').exists()
    assert not (BASE / 'utils' / 'license.py').exists()
    assert not (BASE / 'gen_license.py').exists()
    assert not (BASE / 'templates' / 'settings' / 'license.html').exists()
    assert not (BASE / 'static' / 'js' / 'pages' / 'settings_license.js').exists()

    app = isolated_app_factory({'SHUCUN_DEVICE_ADMISSION': '0'})
    assert 'license' not in app.blueprints

    c = app.test_client()
    with c.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
    # /license/ 不再存在
    assert c.get('/license/').status_code == 404
    # 设置中心不再包含授权管理卡片
    hub = c.get('/settings/center')
    assert hub.status_code == 200
    assert '授权管理' not in hub.get_data(as_text=True)
    # 局域网非回环请求不再被局域网授权 403 拦截
    c_lan = app.test_client()
    r_lan = c_lan.get('/dashboard/', environ_base={'REMOTE_ADDR': '192.168.1.66'})
    assert r_lan.status_code in (302, 401)


def test_single_version_source_and_versioned_installer_filenames():
    from utils.version import APP_VERSION, VERSION
    from utils.system_updater import APP_VERSION as UPDATER_VER
    import launcher
    import run_server
    import shucun_client
    import desktop_ui

    assert VERSION == f'V{APP_VERSION}'
    assert UPDATER_VER == APP_VERSION
    assert launcher.VERSION == VERSION
    assert run_server.VERSION == VERSION
    assert shucun_client.VERSION == VERSION
    assert VERSION in desktop_ui.CLIENT_HTML

    srv_iss = (BASE / 'deploy' / 'server_setup.iss').read_text(encoding='utf-8')
    cli_iss = (BASE / 'deploy' / 'client_setup.iss').read_text(encoding='utf-8')
    bat = (BASE / 'deploy' / 'build_windows.bat').read_text(encoding='utf-8')

    assert 'OutputBaseFilename=社区综合管理系统服务端_Setup_V{#MyAppVersion}' in srv_iss
    assert 'OutputBaseFilename=社区综合管理系统客户端_Setup_V{#MyAppVersion}' in cli_iss
    assert '#ifndef MyAppVersion' in srv_iss and '#ifndef MyAppVersion' in cli_iss
    assert '/DMyAppVersion=%APP_VER% deploy\\server_setup.iss' in bat
    assert '/DMyAppVersion=%APP_VER% deploy\\client_setup.iss' in bat
    assert 'from utils.version import APP_VERSION' in bat
