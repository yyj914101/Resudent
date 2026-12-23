# -*- coding: utf-8 -*-
"""Patch 193B~193E 回归测试：WebView2 现代前端 + Canvas 精修 Tkinter 兜底 + 异步快探测 + 双视图/双色图标。"""
import inspect
import re
import sqlite3
import sys
import types
from pathlib import Path


class _FakeWindow:
    def __init__(self):
        self.resized = None
        self.loaded_url = None

    def resize(self, w, h):
        self.resized = (w, h)

    def load_url(self, url):
        self.loaded_url = url


def test_desktop_ui_html_templates_are_offline_and_complete():
    import desktop_ui

    for name, html in [("CLIENT_HTML", desktop_ui.CLIENT_HTML), ("LAUNCHER_HTML", desktop_ui.LAUNCHER_HTML)]:
        assert "<!DOCTYPE html>" in html, f"{name} missing DOCTYPE"
        assert not re.search(r"https?://", html), f"{name} must be 100% offline with zero external URLs"
        assert "window.pywebview.api" in html

    assert "本机机器码" in desktop_ui.CLIENT_HTML
    assert "高级设置" in desktop_ui.CLIENT_HTML
    assert "备用服务器" in desktop_ui.CLIENT_HTML
    assert "连接并打开系统" in desktop_ui.CLIENT_HTML
    assert "probe_servers" in desktop_ui.CLIENT_HTML

    assert "一键拉回最新数据" in desktop_ui.LAUNCHER_HTML
    assert "本机独立启动口令" in desktop_ui.LAUNCHER_HTML
    assert "解锁并进入系统" in desktop_ui.LAUNCHER_HTML
    assert "probe_startup_state" in desktop_ui.LAUNCHER_HTML
    assert "st.role === 'standby'" in desktop_ui.LAUNCHER_HTML


def test_client_web_bridge_instant_init_and_async_probe_and_failover(tmp_path, monkeypatch):
    import shucun_client

    monkeypatch.setattr(shucun_client, "CLIENT_DIR", str(tmp_path))
    monkeypatch.setattr(shucun_client, "CONFIG_FILE", str(tmp_path / "client_config.ini"))
    monkeypatch.setattr(shucun_client, "CREDENTIAL_FILE", str(tmp_path / "device_credential.json"))

    probe_calls = []

    def fake_check(h, p, timeout=0.8):
        probe_calls.append((h, p))
        return h == "192.168.1.101"

    monkeypatch.setattr(shucun_client, "check_server", fake_check)
    monkeypatch.setattr(
        shucun_client,
        "handshake",
        lambda host, port, mc, cred, label="": ("approved", {"token": "tok_xyz_123"}, ""),
    )

    bridge = shucun_client.ClientWebBridge()
    win = _FakeWindow()
    bridge._window = win

    # get_init_state 必须零阻塞（不触发任何网络探测）
    st = bridge.get_init_state()
    assert probe_calls == []
    assert st["host"] == "192.168.1.100"
    assert st["backup_host"] == "192.168.1.101"
    assert st["checking"] is True

    # probe_servers 异步探测主备在线状态
    pr = bridge.probe_servers(st["host"], st["backup_host"], st["port"])
    assert pr["primary_online"] is False
    assert pr["backup_online"] is True

    res = bridge.connect("192.168.1.100", "192.168.1.101", "5000", "")
    assert res["ok"] is True
    assert res["status"] == "approved"
    assert "192.168.1.101:5000/auth/login?device_token=tok_xyz_123" in res["url"]
    assert win.loaded_url == res["url"]
    # Patch 215：窗口放大/居中由 navigate_webview_after_ready 在目标页 loaded 后完成，
    # 不再由 load_url 同步 resize（专项覆盖见 test_215_desktop_ux_spa_fragment_and_perf.py）。


def test_client_web_bridge_pending_saves_credential(tmp_path, monkeypatch):
    import shucun_client

    monkeypatch.setattr(shucun_client, "CLIENT_DIR", str(tmp_path))
    monkeypatch.setattr(shucun_client, "CONFIG_FILE", str(tmp_path / "client_config.ini"))
    monkeypatch.setattr(shucun_client, "CREDENTIAL_FILE", str(tmp_path / "device_credential.json"))
    monkeypatch.setattr(shucun_client, "resolve_active_host", lambda p, b, port: ("192.168.1.100", False))
    monkeypatch.setattr(
        shucun_client,
        "handshake",
        lambda host, port, mc, cred, label="": (
            "pending",
            {"credential": {"payload": "abc", "signature": "sig"}},
            "",
        ),
    )

    bridge = shucun_client.ClientWebBridge()
    res = bridge.connect("192.168.1.100", "192.168.1.101", "5000", "")
    assert res["ok"] is False
    assert res["status"] == "pending"
    assert "payload" in res["credential_json"]
    assert (tmp_path / "device_credential.json").exists()


def test_launcher_web_bridge_standby_direct_and_peer_busy_pullback_and_unlock(tmp_path, monkeypatch):
    import launcher
    import sync_agent

    # 1. 主机 2（server_setup.iss 写入 role=standby）探测到主机 1 在线 -> 自动直连主机 1
    monkeypatch.setattr(
        sync_agent,
        "load_sync_config",
        lambda: {"role": "standby", "peer_ip": "192.168.1.100", "data_dir": str(tmp_path)},
    )
    monkeypatch.setattr(launcher, "is_port_open", lambda port, host="127.0.0.1", timeout=0.8: host == "192.168.1.100")

    b_sec = launcher.LauncherWebBridge()
    win_sec = _FakeWindow()
    b_sec._window = win_sec
    init_sec = b_sec.get_init_state()
    assert init_sec["role_label"] == "备用机"
    probe_sec = b_sec.probe_startup_state()
    assert probe_sec["auto_action"] == "direct_host1"
    b_sec.open_host1_direct()
    assert win_sec.loaded_url == f"http://192.168.1.100:{b_sec.port}"

    # 2. 主机 1（primary）检测到主机 2 误启动 5000 -> 只远程停服，禁止拉库覆盖
    primary_dir = tmp_path / "primary"
    standby_dir = tmp_path / "standby"
    primary_db = primary_dir / "data" / "shucun.db"
    standby_db = standby_dir / "data" / "shucun.db"
    for db_path, residents in ((primary_db, 20), (standby_db, 22)):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(db_path) as conn:
            conn.execute("CREATE TABLE residents (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT)")
            conn.execute("CREATE TABLE roles (id INTEGER PRIMARY KEY, name TEXT)")
            conn.execute("CREATE TABLE operation_logs (id INTEGER PRIMARY KEY, action TEXT)")
            conn.executemany(
                "INSERT INTO residents VALUES (?, ?)",
                [(i, f"居民{i}") for i in range(1, residents + 1)],
            )
            conn.execute("INSERT INTO users VALUES (1, 'user_1')")
            conn.executemany(
                "INSERT INTO roles VALUES (?, ?)",
                [(i, f"role_{i}") for i in range(1, 3)],
            )

    import sync_agent as _sync_agent
    local_summary = _sync_agent.collect_db_summary(str(primary_dir))
    standby_summary = _sync_agent.collect_db_summary(str(standby_dir))
    monkeypatch.setattr(
        sync_agent,
        "load_sync_config",
        lambda: {"role": "primary", "peer_ip": "192.168.1.101", "data_dir": str(tmp_path)},
    )
    monkeypatch.setattr(
        launcher,
        "query_peer_status",
        lambda cfg: {
            "biz_running": True,
            "emergency_active": False,
            "epoch": 0,
            "db_mtime": standby_summary["db_mtime"],
            "db_summary": standby_summary,
        },
    )
    stop_called = []
    monkeypatch.setattr(launcher, "request_peer_stop", lambda cfg: (stop_called.append(True) or True, "stopped"))
    monkeypatch.setattr(launcher, "request_local_pullback", lambda cfg: (True, "已成功从主机 2 拉回最新数据"))
    monkeypatch.setattr(launcher.time, "sleep", lambda _s: None)

    b_pri = launcher.LauncherWebBridge()
    win_pri = _FakeWindow()
    b_pri._window = win_pri
    probe_pri = b_pri.probe_startup_state()
    assert probe_pri["need_stop_peer"] is True
    assert probe_pri["need_pullback"] is False
    assert probe_pri["pullback_action"] == "stop_only"
    stop_res = b_pri.stop_peer_only()
    assert stop_res["ok"] is True
    assert stop_called == [True]
    pull_called = []
    monkeypatch.setattr(
        launcher,
        "request_local_pullback",
        lambda cfg: (pull_called.append(True) or True, "不应触发拉库"),
    )

    # 2b. 主机 2 为真实应急且快照完整时，才允许先停备机再回迁
    monkeypatch.setattr(
        launcher,
        "query_peer_status",
        lambda cfg: {
            "biz_running": True,
            "emergency_active": True,
            "epoch": 1,
            "last_synced_fingerprint": local_summary["biz_fingerprint"],
            "db_mtime": standby_summary["db_mtime"],
            "db_summary": standby_summary,
        },
    )
    probe_pullback = b_pri.probe_startup_state()
    assert probe_pullback["need_stop_peer"] is True
    assert probe_pullback["need_pullback"] is True
    assert probe_pullback["pullback_action"] == "pullback"
    pb_res = b_pri.do_pullback()
    assert pb_res["ok"] is True
    assert stop_called == [True, True]
    assert pull_called == [True]

    # 3. 口令解锁并同窗进入系统
    monkeypatch.setattr(launcher, "is_port_open", lambda port, host="127.0.0.1", timeout=0.8: True)
    monkeypatch.setattr(launcher, "request_key_status", lambda port: {"unlocked": False, "initialized": False})
    monkeypatch.setattr(launcher, "request_bootstrap_token", lambda port: "tok_boot_1")
    monkeypatch.setattr(launcher, "request_bootstrap_key", lambda port, tok, pwd: (True, "ok"))

    bad = b_pri.unlock_and_start("short")
    assert bad["ok"] is False
    good = b_pri.unlock_and_start("OfficePass2026")
    assert good["ok"] is True
    assert win_pri.resized == (1360, 860)
    assert win_pri.loaded_url == f"http://127.0.0.1:{b_pri.port}"


def test_fast_lan_timeouts_and_no_tcl_pruning_in_specs():
    import launcher
    import shucun_client

    assert inspect.signature(shucun_client.check_server).parameters["timeout"].default <= 1.0
    assert inspect.signature(launcher.is_port_open).parameters["timeout"].default <= 1.0

    root = Path(__file__).resolve().parent.parent
    assert not (root / "deploy" / "tcl_data_prune.py").exists()
    for spec_name in ("server.spec", "client.spec"):
        src = (root / "deploy" / spec_name).read_text(encoding="utf-8")
        assert "tcl_data_prune" not in src
        assert "prune_tcl_tk_datas" not in src


def test_main_fallback_routing_when_webview2_absent(monkeypatch):
    import desktop_ui
    import launcher
    import shucun_client

    called = []
    monkeypatch.setattr(desktop_ui, "enable_windows_dpi_awareness", lambda: True)
    monkeypatch.setattr(desktop_ui, "has_webview2_runtime", lambda: False)
    monkeypatch.setattr(shucun_client, "ClientApp", lambda: called.append("tk_client"))
    monkeypatch.setattr(launcher, "Launcher", lambda: types.SimpleNamespace(run=lambda: called.append("tk_launcher")))

    shucun_client.main()
    launcher.main()
    assert called == ["tk_client", "tk_launcher"]


def test_force_tk_switch_skips_webview2_detection(monkeypatch):
    """SHUCUN_FORCE_TK=1 必须让真实冻结 exe 走 Tk 兜底，且不改任何系统状态。"""
    import desktop_ui

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    monkeypatch.setenv("SHUCUN_FORCE_TK", "1")
    assert desktop_ui.has_webview2_runtime() is False

    monkeypatch.delenv("SHUCUN_FORCE_TK")
    monkeypatch.setattr(desktop_ui, "os", types.SimpleNamespace(name="posix", environ={}))
    assert desktop_ui.has_webview2_runtime() is True


def test_all_tkinter_windows_in_repo_use_modern_canvas_ui_standards():
    """全仓扫描：确保所有 Tkinter 窗口均已去除原生黑框、应用自定义图标、高分屏字体与 Canvas 圆角组件。"""
    import desktop_ui

    for fn in ("create_hero_header", "create_card", "create_rounded_button", "create_styled_entry", "create_styled_text"):
        assert hasattr(desktop_ui, fn), f"desktop_ui missing {fn}"

    root = Path(__file__).resolve().parent.parent
    tk_window_files = []
    for py in root.rglob("*.py"):
        if "tests" in py.parts or ".venv" in py.parts or "desktop_ui.py" == py.name:
            continue
        src = py.read_text(encoding="utf-8", errors="ignore")
        if "tk.Tk(" in src or "tk.Toplevel(" in src:
            tk_window_files.append((py.name, src))

    assert {name for name, _ in tk_window_files} == {"shucun_client.py", "launcher.py"}
    for name, src in tk_window_files:
        assert "desktop_ui.enable_windows_dpi_awareness()" in src, f"{name} missing DPI awareness"
        assert "desktop_ui.apply_window_icon(" in src, f"{name} missing custom window icon"
        assert "desktop_ui.create_hero_header(" in src, f"{name} missing Canvas hero header"
        assert "desktop_ui.create_rounded_button(" in src, f"{name} missing Canvas rounded button"
        assert "relief=tk.SOLID" not in src, f"{name} still has raw black-bordered SOLID widget"
        assert '"Microsoft YaHei",' not in src, f"{name} still uses legacy non-UI YaHei font"


def test_193d_client_dual_view_advanced_settings_zero_scrollbar_and_save(tmp_path, monkeypatch):
    """Patch 193D：高级设置采用同窗独立子页，零滚动条，支持保存校验与持久化。"""
    import desktop_ui
    import shucun_client

    # WebView2 HTML 具备主连接页/高级设置双视图与零滚动条样式
    assert 'id="viewMain"' in desktop_ui.CLIENT_HTML
    assert 'id="viewAdv"' in desktop_ui.CLIENT_HTML
    assert "overflow: hidden;" in desktop_ui.CLIENT_HTML
    assert "保存并返回" in desktop_ui.CLIENT_HTML
    assert "恢复默认" in desktop_ui.CLIENT_HTML
    assert "← 返回连接" in desktop_ui.CLIENT_HTML

    # Tkinter 兜底也已改造为 main_view / adv_view 同窗切换，不再拉高窗口
    client_src = (Path(__file__).resolve().parent.parent / "shucun_client.py").read_text(encoding="utf-8")
    assert "self.main_view" in client_src and "self.adv_view" in client_src
    assert "def show_view(" in client_src
    assert "665" not in client_src

    # 验证 ClientWebBridge.save_advanced_settings 校验与持久化
    monkeypatch.setattr(shucun_client, "CLIENT_DIR", str(tmp_path))
    monkeypatch.setattr(shucun_client, "CONFIG_FILE", str(tmp_path / "client_config.ini"))
    monkeypatch.setattr(shucun_client, "CREDENTIAL_FILE", str(tmp_path / "device_credential.json"))

    bridge = shucun_client.ClientWebBridge()
    bad_port = bridge.save_advanced_settings("192.168.1.100", "192.168.1.101", "99999", "")
    assert bad_port["ok"] is False

    bad_cred = bridge.save_advanced_settings("192.168.1.100", "192.168.1.101", "5000", "not-json")
    assert bad_cred["ok"] is False

    ok_res = bridge.save_advanced_settings(
        "192.168.1.100",
        "192.168.1.108",
        "5002",
        '{"machine_code": "C41F75D8B34079F7", "sign": "s1"}',
    )
    assert ok_res["ok"] is True
    cfg = shucun_client.load_config()
    assert cfg.get("client", "backup_host") == "192.168.1.108"
    assert cfg.get("client", "port") == "5002"
    assert shucun_client.load_credential() == {"machine_code": "C41F75D8B34079F7", "sign": "s1"}


def test_193e_app_icon_assets_installers_and_webview_wiring(tmp_path):
    """Patch 193E：双色应用图标（多分辨率 ICO / spec / iss / 窗口 / WebView / 模板 favicon）全链路。"""
    import desktop_ui

    root = Path(__file__).resolve().parent.parent

    def _ico_sizes(path):
        raw = path.read_bytes()
        assert raw[:4] == b"\x00\x00\x01\x00", f"{path} is not a valid ICO"
        count = int.from_bytes(raw[4:6], "little")
        sizes = set()
        for i in range(count):
            off = 6 + i * 16
            width = raw[off] or 256
            height = raw[off + 1] or 256
            sizes.add((width, height))
        return sizes

    server_ico = root / "static" / "favicon.ico"
    client_ico = root / "static" / "client_icon.ico"
    expected_sizes = {(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)}
    for ico in (server_ico, client_ico):
        assert ico.is_file() and ico.stat().st_size > 10000
        assert _ico_sizes(ico) == expected_sizes
    assert server_ico.read_bytes() != client_ico.read_bytes()

    from PIL import Image
    for name in ("app_icon.png", "client_icon.png"):
        img = Image.open(root / "static" / "img" / name)
        assert img.size == (512, 512) and img.mode == "RGBA"
        assert img.getpixel((0, 0))[3] == 0
        assert img.getpixel((256, 256))[3] == 255

    server_spec = (root / "deploy" / "server.spec").read_text(encoding="utf-8")
    client_spec = (root / "deploy" / "client.spec").read_text(encoding="utf-8")
    assert '"static", "favicon.ico"' in server_spec
    assert '"static", "client_icon.ico"' in client_spec

    server_iss = (root / "deploy" / "server_setup.iss").read_text(encoding="utf-8")
    client_iss = (root / "deploy" / "client_setup.iss").read_text(encoding="utf-8")
    assert r"SetupIconFile=..\static\favicon.ico" in server_iss
    assert r"UninstallDisplayIcon={app}\{#MyAppExeName}" in server_iss
    assert r"SetupIconFile=..\static\client_icon.ico" in client_iss
    assert r"UninstallDisplayIcon={app}\{#MyClientExe}" in client_iss

    fake_app = tmp_path / "app"
    internal_static = fake_app / "_internal" / "static"
    internal_static.mkdir(parents=True)
    (internal_static / "favicon.ico").write_bytes(server_ico.read_bytes())
    found = desktop_ui.find_icon_path(str(fake_app), "favicon.ico")
    assert Path(found) == internal_static / "favicon.ico"

    for name in ("shucun_client.py", "launcher.py"):
        src = (root / name).read_text(encoding="utf-8")
        assert "webview.start(" not in src
        assert "start_webview_with_icon(" in src

    for fn in ("set_windows_app_id", "apply_webview_window_icon", "start_webview_with_icon"):
        assert callable(getattr(desktop_ui, fn))
    assert "icon_name" in inspect.signature(desktop_ui.find_icon_path).parameters
    assert "icon_name" in inspect.signature(desktop_ui.apply_window_icon).parameters

    templates = [
        "templates/base.html",
        "templates/auth/login.html",
        "templates/auth/unlock.html",
        "templates/auth/change_password.html",
        "templates/auth/recovery.html",
        "templates/device/denied.html",
        "templates/screen/screen.html",
        "templates/screen/unavailable.html",
    ]
    for rel in templates:
        html = (root / rel).read_text(encoding="utf-8")
        assert 'rel="icon"' in html and "favicon.ico" in html, f"{rel} missing favicon link"
