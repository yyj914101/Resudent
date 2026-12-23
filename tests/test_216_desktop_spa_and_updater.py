# -*- coding: utf-8 -*-
"""Patch 216 回归测试：桌面启动、SPA/权限缓存与系统更新全链路。"""
import json
import os
import re
import sys
import types

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel_path):
    with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as f:
        return f.read()


class _FakeUrlResp:
    def __init__(self, payload):
        self._buf = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._buf

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_quick_probe_uses_250ms_loopback_and_blocks_dual_roles(monkeypatch):
    import launcher

    calls = []

    class _Opener:
        def open(self, req, timeout=0):
            calls.append(timeout)
            return _FakeUrlResp({"unlocked": True})

    monkeypatch.setattr(
        launcher.urllib.request,
        "build_opener",
        lambda handlers: _Opener(),
    )
    assert launcher.quick_probe_unlocked_url(5000, {"role": "standalone"}) == "http://127.0.0.1:5000"
    assert calls == [0.25]

    calls.clear()
    assert launcher.quick_probe_unlocked_url(
        5000, {"role": "primary", "peer_ip": "192.168.1.101"}
    ) == ""
    assert launcher.quick_probe_unlocked_url(
        5000, {"role": "standby", "peer_ip": "192.168.1.100"}
    ) == ""
    assert calls == []

    assert launcher.quick_probe_unlocked_url(5000, {"role": "primary", "peer_ip": ""}) == \
        "http://127.0.0.1:5000"
    assert calls[-1] == 0.25


def test_navigate_waits_transition_frame_before_resize_and_load(monkeypatch):
    import launcher

    events = []

    class _FakeWin:
        def evaluate_js(self, js, callback=None):
            events.append(("eval", "正在进入系统" in js))
            if callback:
                callback(True)

        def resize(self, w, h):
            events.append(("resize", w, h))

        def move(self, x, y):
            events.append(("move", x, y))

        def load_url(self, url):
            events.append(("load_url", url))

    monkeypatch.setattr(launcher.desktop_ui, "get_centered_window_pos", lambda w, h: (120, 80))
    bridge = launcher.LauncherWebBridge()
    bridge._window = _FakeWin()
    assert bridge._navigate_in_window("http://127.0.0.1:5000") is True
    assert [e[0] for e in events] == ["eval", "resize", "move", "load_url"]
    assert events[0] == ("eval", True)
    assert events[1] == ("resize", 1360, 860)
    assert events[3] == ("load_url", "http://127.0.0.1:5000")


def test_all_webview_windows_set_background_and_bridge_exists():
    launcher_src = _read("launcher.py")
    client_src = _read("shucun_client.py")
    assert launcher_src.count('"background_color": "#f1f5f9"') >= 3
    assert client_src.count('"background_color": "#f1f5f9"') >= 2
    assert "def arm_upgrade_relaunch(self, target_version=\"\", attempt_id=\"\", progress_path=\"\"," in launcher_src
    assert "def prepare_webview_transition(" in _read("desktop_ui.py")


def test_permissions_request_cache_and_invalidation(isolated_app_factory, monkeypatch):
    from flask import g, session
    from models import Role, User, db
    import utils.permissions as perm_mod

    app = isolated_app_factory()
    with app.app_context():
        role = Role.query.filter(Role.id != 1).first()
        if role is None:
            role = Role(
                name="p216_cache_role",
                permissions=json.dumps({"residents.view": True, "special": {}}),
            )
            db.session.add(role)
            db.session.commit()
        user = User.query.filter_by(role_id=role.id).first()
        if user is None:
            user = User(
                username="p216_cache_user",
                password_hash="x",
                real_name="测试",
                role_id=role.id,
            )
            db.session.add(user)
            db.session.commit()

        norm_calls = {"count": 0}
        orig_norm = perm_mod.normalize_role_permissions

        def _counting_norm(*args, **kwargs):
            norm_calls["count"] += 1
            return orig_norm(*args, **kwargs)

        monkeypatch.setattr(perm_mod, "normalize_role_permissions", _counting_norm)
        with app.test_request_context("/"):
            session["user_id"] = user.id
            g.current_user = user
            for _ in range(15):
                perm_mod.current_user_has_permission("residents.view")
                perm_mod.current_user_has_permission("special.view_sensitive")
            assert norm_calls["count"] == 1
            perm_mod.invalidate_request_permission_cache()
            perm_mod.current_user_has_permission("residents.view")
            perm_mod.current_user_has_permission("residents.view")
            assert norm_calls["count"] == 2

    # 每个真实请求拥有独立应用上下文；这里显式新建上下文，验证 g 缓存不会跨请求残留。
    with app.app_context():
        with app.test_request_context("/"):
            session["user_id"] = user.id
            perm_mod.current_user_has_permission("residents.view")
    assert norm_calls["count"] == 3


def test_spa_content_links_preserve_query_and_exclude_non_page_actions():
    spa_js = _read("static/js/spa.js")
    assert ".sidebar-menu a.nav-link[href], #contentArea a[href]" in spa_js
    assert "function _isSpaNavigableLink(" in spa_js
    for token in (
        "e.isDefaultPrevented",
        "ctrlKey || e.metaKey",
        "[aria-disabled=\"true\"]",
        "download|export|print",
        "parser.hash",
        "format|output",
        "data-no-spa",
    ):
        assert token in spa_js
    assert "var localUrl = pathname + (a.search || '');" in spa_js
    assert "history.pushState({ path: localUrl }, '', localUrl);" in spa_js
    m = re.search(r"\$\.ajax\(\{[\s\S]*?X-SPA-Fragment[\s\S]*?\}\)", spa_js)
    assert m is not None
    assert "cache: false" not in m.group(0)


def test_upgrade_runner_scripts_scope_services_and_processes(tmp_path):
    from utils.system_updater import (
        build_upgrade_runner_ps1,
        build_upgrade_runner_script,
        launch_silent_installer,
        read_last_install_result,
    )

    fake_exe = tmp_path / "Setup.exe"
    fake_exe.write_bytes(b"MZ" + b"\x00" * 64)
    install_dir = str(tmp_path / "app")
    log_dir = str(tmp_path / "logs")
    attempt_id = "p216-runner-12345678"

    res = launch_silent_installer(
        str(fake_exe),
        dry_run=True,
        install_dir=install_dir,
        log_dir=log_dir,
        target_version="2.45.8",
        attempt_id=attempt_id,
    )
    assert res["dry_run"] is True
    assert res["launched"] is False
    assert res["attempt_id"] == attempt_id
    assert f"/DIR={install_dir}" in res["cmd"]
    assert any(arg.startswith("/LOG=") for arg in res["cmd"])
    assert "/FORCECLOSEAPPLICATIONS" in res["cmd"]

    cmd = build_upgrade_runner_script()
    ps1 = build_upgrade_runner_ps1(
        installer_path=str(fake_exe),
        install_dir=install_dir,
        log_path=res["log_path"],
        result_path=res["result_path"],
        target_version="2.45.8",
        attempt_id=attempt_id,
    )
    assert "\r\n" in cmd and "upgrade_runner.ps1" in cmd
    assert "\r\n" in ps1
    assert "$bizWasRunning = Test-ServiceRunning 'ShuCunManagementService'" in ps1
    assert "$syncWasRunning = Test-ServiceRunning 'ShuCunSyncAgent'" in ps1
    assert "if ($exitCode -ne 0)" in ps1
    assert "if ($bizWasRunning)" in ps1
    assert "if ($syncWasRunning)" in ps1
    assert "ExecutablePath.StartsWith($dirPrefix" in ps1
    assert "Stop-Process -Id $_.ProcessId -Force" in ps1
    assert "taskkill" not in ps1
    assert "attempt_id = $attemptId" in ps1
    assert "recovered_services = @($recovered)" in ps1
    assert "schema_version = 2" in ps1

    with open(res["log_path"], "w", encoding="utf-8") as lf:
        lf.write("line1\nAccess denied on _internal\\python311.dll\n")
    with open(res["result_path"], "w", encoding="utf-8") as rf:
        json.dump({
            "schema_version": 2,
            "attempt_id": attempt_id,
            "exit_code": 5,
            "succeeded": False,
            "status": "failed",
            "target_version": "2.45.8",
            "log_path": res["log_path"],
        }, rf)
    diag = read_last_install_result(log_dir=log_dir, attempt_id=attempt_id)
    assert diag["exit_code"] == 5
    assert any("python311.dll" in ln for ln in diag["log_tail"])
    assert read_last_install_result(log_dir=log_dir, attempt_id="other-attempt-123") is None


def test_uac_fallback_elevates_verified_installer_not_runner(tmp_path, monkeypatch):
    import utils.system_updater as su

    installer = tmp_path / "Setup.exe"
    installer.write_bytes(b"MZ" + b"\x00" * 128)
    captured = {}

    class _FakeShell:
        @staticmethod
        def ShellExecuteW(hwnd, verb, file_path, params, cwd, show):
            captured.update({
                "verb": verb,
                "file": file_path,
                "params": params,
            })
            return 42

    fake_ctypes = types.SimpleNamespace(
        windll=types.SimpleNamespace(shell32=_FakeShell)
    )
    monkeypatch.setitem(sys.modules, "ctypes", fake_ctypes)
    monkeypatch.setattr(su.os, "name", "nt", raising=False)
    monkeypatch.setattr(su, "is_windows_admin", lambda: False)

    res = su.launch_silent_installer(
        str(installer),
        install_dir=str(tmp_path / "app with spaces"),
        log_dir=str(tmp_path / "logs"),
        target_version="2.45.8",
        attempt_id="p216-uac-12345678",
    )
    assert res["transport"] == "uac-installer"
    assert captured["verb"] == "runas"
    assert captured["file"] == str(installer)
    assert "/ATTEMPTID=p216-uac-12345678" in captured["params"]
    assert "/TARGETVER=2.45.8" in captured["params"]
    assert "upgrade_runner.cmd" not in captured["params"]
    assert not (tmp_path / "upgrade_runner.cmd").exists()

    class _DeniedShell:
        @staticmethod
        def ShellExecuteW(*args):
            return 5

    monkeypatch.setitem(sys.modules, "ctypes", types.SimpleNamespace(
        windll=types.SimpleNamespace(shell32=_DeniedShell)
    ))
    with pytest.raises(ValueError, match="以管理员身份运行"):
        su.launch_silent_installer(
            str(installer),
            install_dir=str(tmp_path / "app"),
            log_dir=str(tmp_path / "logs"),
            target_version="2.45.8",
            attempt_id="p216-uac-denied-123",
        )


def test_session1_watcher_requires_matching_attempt_result():
    from launcher import _build_upgrade_relaunch_ps

    script = _build_upgrade_relaunch_ps(
        r"C:\Shucun\ShuCunDesktop.exe",
        "http://127.0.0.1:5000/auth/key-status",
        r"D:\ShucunManagementData\logs\update_last_result.json",
        "p216-watch-12345678",
    )
    assert "p216-watch-12345678" in script
    assert "[string]$obj.attempt_id -eq $attemptId" in script
    assert "if (-not $matched) { exit 0 }" in script
    assert script.index("if (-not $matched)") < script.index("Start-Process -FilePath $exe")


def test_inno_frontend_and_routes_updater_contract():
    iss = _read("deploy/server_setup.iss")
    assert "StopInstallDirProcesses();" in iss
    assert "taskkill.exe" not in iss
    assert "procedure CaptureUpgradeContext();" in iss
    assert "procedure DeinitializeSetup();" in iss
    assert "if UpgradePreBizRunning then" in iss
    assert "if UpgradePreSyncRunning then" in iss
    assert "update_last_result.json" in iss
    assert "{param:ATTEMPTID|}" in iss

    js = _read("static/js/pages/system_update.js")
    assert "function makeAttemptId()" in js
    assert "attempt_id: attemptId" in js
    assert "fd.append('attempt_id', offlineAttemptId)" in js
    assert "startReconnectPolling('', offlineAttemptId)" in js
    assert "function buildInstallDiagnostic(lastRes)" in js
    assert "系统更新未完成" in js
    assert "安装退出码" in js
    assert "lastRes.log_tail.slice(-4).join" in js

    routes_src = _read("routes/settings.py")
    assert "normalize_attempt_id(payload.get('attempt_id'))" in routes_src
    assert "normalize_attempt_id(requested_attempt_id)" in routes_src
    assert "read_last_install_result(attempt_id=attempt_id)" in routes_src


def test_release_version_is_24513():
    assert 'APP_VERSION = "2.45.15"' in _read("utils/version.py")
    assert '#define MyAppVersion "2.45.15"' in _read("deploy/server_setup.iss")
    assert '#define MyAppVersion "2.45.15"' in _read("deploy/client_setup.iss")
    assert 'APP_VER=2.45.15' in _read("deploy/build_windows.bat")
