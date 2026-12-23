# -*- coding: utf-8 -*-
"""Patch 215 回归测试：
1. 桌面壳层：WebView2 持久化（private_mode=False + 独立 storage_path）、窗口居中、先 load_url 后 resize+居中、启动页防横向拉伸
2. 指引向导：服务端 /auth/tour-done 持久化 + base.html 注入 window.__SC_TOUR_DONE__，避免清缓存/重启反复弹出
3. 侧栏去噪：移除 #menu dblclick 与底部重命名按钮，入口迁至顶栏用户下拉 #btnCustomNavLabels
4. 后端性能止血：无模块级双 create_app()、真实实例 SEND_FILE_MAX_AGE_DEFAULT=604800、skip_startup_hooks 不起周期线程、
   mask_json_response 管理员不调用 get_json()、SQLite 关闭 pool_pre_ping、Waitress threads=16、server.spec upx=False
5. SPA 单文件碎片渲染与零闪烁：X-SPA-Fragment 返回轻量碎片（无壳层/无 adminlte.min.css，含 #contentArea/extra_css/extra_js，
   带 Vary: X-SPA-Fragment 与 Cache-Control: no-store），整页访问仍含完整壳层与 Vary: X-SPA-Fragment
"""
import inspect
import os
import sys
import types
import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


# ------------------------------------------------------------------ 1. 桌面壳层与持久化

def test_start_webview_with_icon_enables_persistent_storage(tmp_path, monkeypatch):
    import desktop_ui

    captured = {}

    class FakeWebview:
        @staticmethod
        def start(gui=None, icon=None, func=None, private_mode=True, storage_path=None):
            captured["gui"] = gui
            captured["icon"] = icon
            captured["private_mode"] = private_mode
            captured["storage_path"] = storage_path
            return "started"

    storage_dir = tmp_path / "wv_profile"
    monkeypatch.setenv("SHUCUN_WEBVIEW_STORAGE_DIR", str(storage_dir))
    res = desktop_ui.start_webview_with_icon(
        FakeWebview,
        window=None,
        app_dir=ROOT_DIR,
        app_id="ShucunManagement.Server",
        title="Test",
    )
    assert res == "started"
    assert captured["private_mode"] is False
    assert captured["storage_path"] == str(storage_dir.resolve())
    assert storage_dir.is_dir()


def test_launcher_navigate_loads_url_before_resize_and_centers(monkeypatch):
    import launcher
    import desktop_ui

    calls = []

    class FakeWindow:
        def evaluate_js(self, js):
            calls.append(("eval", js))

        def load_url(self, url):
            calls.append(("load_url", url))

    monkeypatch.setattr(
        desktop_ui,
        "center_webview_window",
        lambda window, width, height: calls.append(("center", width, height)) or True,
    )
    bridge = launcher.LauncherWebBridge()
    fake_window = FakeWindow()
    bridge._window = fake_window
    ok = bridge._navigate_in_window("http://127.0.0.1:5000")
    assert ok is True
    assert [c[0] for c in calls] == ["eval", "center", "load_url"]
    assert calls[1] == ("center", 1360, 860)
    assert calls[2] == ("load_url", "http://127.0.0.1:5000")


def test_webview_navigation_waits_for_loaded_before_resize(monkeypatch):
    import desktop_ui

    events = []

    class FakeLoaded:
        def clear(self):
            events.append("clear")

        def wait(self, timeout):
            events.append(("wait", timeout))
            return True

    class FakeEvents:
        loaded = FakeLoaded()

    class FakeWindow:
        events = FakeEvents()

        def evaluate_js(self, script):
            events.append("prepare")
            return True

        def load_url(self, url):
            events.append(("load_url", url))

    monkeypatch.setattr(
        desktop_ui,
        "center_webview_window",
        lambda window, width, height: events.append(("center", width, height)),
    )
    real_thread = desktop_ui.threading.Thread

    class ImmediateThread:
        def __init__(self, target, daemon, name):
            self._target = target

        def start(self):
            self._target()

    monkeypatch.setattr(desktop_ui.threading, "Thread", ImmediateThread)
    assert desktop_ui.navigate_webview_after_ready(
        FakeWindow(), "http://127.0.0.1:5000", 1360, 860, ready_timeout=2, settle_delay=0
    ) is True
    assert events[0] == "prepare"
    assert events[1] == "clear"
    assert events[2] == ("load_url", "http://127.0.0.1:5000")
    assert events[3] == ("wait", 2)
    assert events[4] == ("center", 1360, 860)


def test_launcher_and_client_html_prevent_horizontal_stretch():
    import desktop_ui

    assert "max-width: 470px" in desktop_ui.LAUNCHER_HTML
    assert "max-width: 460px" in desktop_ui.CLIENT_HTML


# ------------------------------------------------------------------ 2. 侧栏去噪 & 前端零闪烁源码契约

def test_shell_js_removes_sidebar_dblclick_and_uses_topbar_menu():
    with open(os.path.join(ROOT_DIR, "static/js/shell.js"), "r", encoding="utf-8") as f:
        shell_js = f.read()
    assert "addEventListener('dblclick'" not in shell_js
    assert "sc-nav-edit-entry" not in shell_js
    assert "btnCustomNavLabels" in shell_js

    with open(os.path.join(ROOT_DIR, "templates/base.html"), "r", encoding="utf-8") as f:
        base_html = f.read()
    assert 'id="btnCustomNavLabels"' in base_html


def test_spa_js_uses_fragment_header_and_zero_fouc_css_preload():
    with open(os.path.join(ROOT_DIR, "static/js/spa.js"), "r", encoding="utf-8") as f:
        spa_js = f.read()
    assert "'X-SPA-Fragment': '1'" in spa_js
    assert "preparePageStyles(" in spa_js
    assert "isCurrentRequest" in spa_js
    assert "}, function() { return seq === SPA_NAV_SEQ; });" in spa_js
    assert "scSpaProgressBar" in spa_js
    assert "setTimeout(next, 10)" not in spa_js
    for css_name in (
        "css/shell.css",
        "css/components.css",
        "css/components/word_workbench.css",
        "css/components/softtable_anchor_bar.css",
        "css/components/simple_import_modal.css",
    ):
        assert css_name in spa_js, f"SPA_GLOBAL_STYLES missing {css_name}"


# ------------------------------------------------------------------ 3. 后端性能止血与配置核验

def test_perf_static_config_and_packaging_hardening():
    from config import Config

    assert "pool_pre_ping" not in Config.SQLALCHEMY_ENGINE_OPTIONS

    with open(os.path.join(ROOT_DIR, "run_server.py"), "r", encoding="utf-8") as f:
        run_server_src = f.read()
    assert "threads=16" in run_server_src

    with open(os.path.join(ROOT_DIR, "deploy/server.spec"), "r", encoding="utf-8") as f:
        spec_src = f.read()
    assert "upx=True" not in spec_src
    assert spec_src.count("upx=False") == 4

    with open(os.path.join(ROOT_DIR, "app.py"), "r", encoding="utf-8") as f:
        app_src = f.read()
    assert "\napp = create_app()\n" not in app_src


def test_skip_startup_hooks_does_not_spawn_periodic_threads(tmp_path, monkeypatch):
    import utils.async_tasks as async_tasks
    from config import Config
    from app import create_app

    called = []
    monkeypatch.setattr(async_tasks, "register_periodic", lambda *a, **kw: called.append(a[0]))
    db_uri = f"sqlite:///{tmp_path / 'p215_hooks.db'}?check_same_thread=False"
    monkeypatch.setattr(Config, "SQLALCHEMY_DATABASE_URI", db_uri)
    app = create_app(skip_startup_hooks=True)
    assert called == []
    assert app.config.get("SEND_FILE_MAX_AGE_DEFAULT") == 604800


def test_disable_periodic_env_blocks_all_periodic_threads(tmp_path, monkeypatch):
    import utils.async_tasks as async_tasks
    from config import Config
    from app import create_app

    called = []
    monkeypatch.setenv("SHUCUN_DISABLE_PERIODIC", "1")
    monkeypatch.setattr(async_tasks, "register_periodic", lambda *a, **kw: called.append(a[0]))
    db_uri = f"sqlite:///{tmp_path / 'p215_periodic_off.db'}?check_same_thread=False"
    monkeypatch.setattr(Config, "SQLALCHEMY_DATABASE_URI", db_uri)
    create_app(skip_startup_hooks=False)
    assert called == []


# ------------------------------------------------------------------ 4. SPA 碎片渲染、缓存头、指引持久化端到端测试

@pytest.fixture
def p215_client(tmp_path, monkeypatch):
    monkeypatch.setenv("SHUCUN_DISABLE_PERIODIC", "1")
    db_path = tmp_path / "p215_e2e.db"
    from config import Config
    monkeypatch.setattr(Config, "SQLALCHEMY_DATABASE_URI", f"sqlite:///{db_path}?check_same_thread=False")

    from app import create_app, invalidate_settings_cache
    from models import db, User, Role
    from werkzeug.security import generate_password_hash

    invalidate_settings_cache()
    app = create_app(skip_startup_hooks=True)
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False

    with app.app_context():
        role = Role.query.get(1)
        if not role:
            role = Role(id=1, name="超级管理员", permissions='{"special": {"view_sensitive": true}}')
            db.session.add(role)
            db.session.flush()
        admin = User.query.filter_by(username="admin").first()
        if not admin:
            admin = User(
                username="admin",
                real_name="系统管理员",
                password_hash=generate_password_hash("Admin@123456"),
                role_id=1,
                is_active=True,
                must_change_password=False,
            )
            db.session.add(admin)
        else:
            admin.must_change_password = False
        db.session.commit()
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = admin_id
        sess["username"] = "admin"
    return app, client


def test_spa_fragment_vs_full_page_and_vary_headers(p215_client):
    _app, client = p215_client

    # 1. 整页请求：返回完整 HTML 壳层 + Vary: X-SPA-Fragment
    r_full = client.get("/resident/")
    assert r_full.status_code == 200
    full_html = r_full.get_data(as_text=True)
    assert "<!DOCTYPE html>" in full_html
    assert "adminlte.min.css" in full_html
    assert 'id="sidebar"' in full_html
    assert 'id="contentArea"' in full_html
    assert "X-SPA-Fragment" in (r_full.headers.get("Vary") or "")

    # 2. SPA 碎片请求：不含壳层、不含 adminlte.min.css，保留 #contentArea 与 #pageTitle，且带 no-store
    r_frag = client.get("/resident/", headers={"X-SPA-Fragment": "1"})
    assert r_frag.status_code == 200
    frag_html = r_frag.get_data(as_text=True)
    assert "<!DOCTYPE html>" not in frag_html
    assert "adminlte.min.css" not in frag_html
    assert 'id="sidebar"' not in frag_html
    assert 'id="contentArea"' in frag_html
    assert 'id="pageTitle"' in frag_html
    assert "X-SPA-Fragment" in (r_frag.headers.get("Vary") or "")
    assert "no-store" in (r_frag.headers.get("Cache-Control") or "")
    # 碎片大小应显著小于整页
    assert len(frag_html) < len(full_html)


def test_tour_done_persists_server_side_and_injects_into_base(p215_client):
    _app, client = p215_client

    r0 = client.get("/resident/")
    assert r0.status_code == 200
    html0 = r0.get_data(as_text=True)
    assert "window.__SC_TOUR_DONE__ = []" in html0

    # 提交完成 shell_overview 引导
    r_post = client.post("/auth/tour-done", json={"tour_id": "shell_overview"})
    assert r_post.status_code == 200
    assert r_post.get_json()["success"] is True

    # 再次整页加载，服务端已注入 ["shell_overview"]，即便无 localStorage 也不再弹出
    r1 = client.get("/resident/")
    assert r1.status_code == 200
    html1 = r1.get_data(as_text=True)
    assert 'window.__SC_TOUR_DONE__ = ["shell_overview"]' in html1


def test_mask_json_response_skips_get_json_for_admin(p215_client, monkeypatch):
    app, client = p215_client
    get_json_called = {"count": 0}
    orig_get_json = app.response_class.get_json

    def spy_get_json(self, *args, **kwargs):
        get_json_called["count"] += 1
        return orig_get_json(self, *args, **kwargs)

    monkeypatch.setattr(app.response_class, "get_json", spy_get_json)
    r = client.get("/auth/key-status")
    assert r.status_code == 200
    # 管理员具备 view_sensitive，after_request 的 mask_json_response 不应白调 get_json()
    assert get_json_called["count"] == 0


def test_spa_fragment_core_routes_render_without_undefined_errors(p215_client):
    """验证核心业务页在 X-SPA-Fragment 模式下均正常 200 且仍可读取 village_name / can_view_sensitive 等全局上下文。"""
    _app, client = p215_client
    for route in ("/dashboard/", "/resident/", "/care/", "/dibao/", "/safety/", "/role-mgmt/", "/user-mgmt/"):
        resp = client.get(route, headers={"X-SPA-Fragment": "1"})
        assert resp.status_code == 200, f"{route} returned {resp.status_code}"
        body = resp.get_data(as_text=True)
        assert "<!DOCTYPE html>" not in body
        assert 'id="contentArea"' in body
        assert "X-SPA-Fragment" in (resp.headers.get("Vary") or "")
        assert "no-store" in (resp.headers.get("Cache-Control") or "")


def test_branding_save_invalidates_process_settings_cache(p215_client):
    app, client = p215_client
    from app import _SYS_SETTING_CACHE, _get_system_title

    with app.app_context():
        assert _get_system_title()
        assert _SYS_SETTING_CACHE
        r = client.post(
            "/settings/api/branding",
            data={"system_title": "Patch215新标题", "village_name": "测试社区"},
        )
        assert r.status_code == 200
        assert r.get_json()["success"] is True
        assert not _SYS_SETTING_CACHE
        assert _get_system_title() == "Patch215新标题"


def test_tour_preferences_are_not_exposed_as_business_dictionaries(p215_client):
    app, client = p215_client

    marked = client.post("/auth/tour-done", json={"tour_id": "shell_overview"})
    assert marked.status_code == 200
    assert marked.get_json()["success"] is True

    bundle = client.get("/dict/api/bundle")
    assert bundle.status_code == 200
    assert "用户界面偏好" not in bundle.get_json()["data"]["bundle"]

    categories = client.get("/dict/api/categories")
    assert categories.status_code == 200
    names = {item["name"] for item in categories.get_json()["data"]}
    assert "用户界面偏好" not in names
