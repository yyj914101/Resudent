# -*- coding: utf-8 -*-
"""Patch 218 回归测试：静态版本戳、Win32 后台标志与进度窗启动加固。

覆盖：
1. 所有 static URL 自动带 APP_VERSION，保留调用方自定义 v 与 7 天静态缓存。
2. 整页与 X-SPA-Fragment 的静态资源均带版本戳，模板无新的 /static/ 硬编码。
3. 快照归一化只删除 /static/ 查询串中的 v，不影响非静态 URL。
4. 后台进程标志仅使用 CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW，并可由
   Windows CreateProcessW 实际接受。
5. 进度窗必须严格匹配 attempt_id；旧调用只在 10 秒内活动进度匹配时绑定。
6. 进度窗脚本 BOM/CRLF、独立错误日志、Popen 失败留痕及前端继续轮询。
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel_path):
    with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as f:
        return f.read()


def _assert_powershell_syntax(script, tmp_path):
    exe = shutil.which("powershell.exe")
    if not exe:
        pytest.skip("当前环境没有 Windows PowerShell，跳过脚本语法解析")
    path = tmp_path / "patch218_progress_script.ps1"
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(script)
    escaped = str(path).replace("'", "''")
    command = (
        "$tokens=$null;$errors=$null;"
        f"[System.Management.Automation.Language.Parser]::ParseFile('{escaped}',"
        "[ref]$tokens,[ref]$errors)|Out-Null;"
        "if($errors.Count -gt 0){"
        "$errors|ForEach-Object{[Console]::Error.WriteLine($_.Message)};exit 1}"
    )
    proc = subprocess.run(
        [exe, "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True,
        timeout=20,
    )
    stderr = (proc.stderr or b"").decode("utf-8", "replace")
    stdout = (proc.stdout or b"").decode("utf-8", "replace")
    assert proc.returncode == 0, stderr or stdout or "PowerShell AST 解析失败"


@pytest.fixture()
def p218_client(isolated_app_factory):
    from models import Role, User, db
    from werkzeug.security import generate_password_hash

    app = isolated_app_factory()
    with app.app_context():
        role = db.session.get(Role, 1)
        if role is None:
            role = Role(
                id=1,
                name="超级管理员",
                permissions=json.dumps({"special": {"view_sensitive": True}}),
            )
            db.session.add(role)
            db.session.flush()
        admin = User.query.filter_by(username="admin").first()
        if admin is None:
            admin = User(
                username="admin",
                real_name="系统管理员",
                password_hash=generate_password_hash("P218-test-pass"),
                role_id=role.id,
                is_active=True,
                must_change_password=False,
            )
            db.session.add(admin)
            db.session.commit()
        admin_id = admin.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user_id"] = admin_id
        sess["username"] = "admin"
    return app, client


def test_static_url_defaults_inject_version_and_preserve_custom(isolated_app_factory):
    from flask import url_for
    from utils.version import APP_VERSION

    app = isolated_app_factory()
    with app.test_request_context("/"):
        plain = url_for("static", filename="js/app.js")
        parsed = urllib.parse.urlsplit(plain)
        assert parsed.path == "/static/js/app.js"
        assert urllib.parse.parse_qs(parsed.query) == {"v": [APP_VERSION]}

        custom = url_for("static", filename="js/app.js", v="custom-build")
        custom_parsed = urllib.parse.urlsplit(custom)
        assert urllib.parse.parse_qs(custom_parsed.query) == {"v": ["custom-build"]}

    response = app.test_client().get("/static/js/app.js")
    assert response.status_code == 200
    assert "max-age=604800" in (response.headers.get("Cache-Control") or "").lower()
    response.close()


def test_static_version_applies_to_full_page_and_spa_fragment(p218_client):
    from utils.version import APP_VERSION

    _app, client = p218_client
    css_url = f"/static/css/pages/resident_list.css?v={APP_VERSION}"
    js_url = f"/static/js/pages/resident_list.js?v={APP_VERSION}"

    full = client.get("/resident/")
    assert full.status_code == 200
    full_html = full.get_data(as_text=True)
    assert css_url in full_html
    assert js_url in full_html

    fragment = client.get("/resident/", headers={"X-SPA-Fragment": "1"})
    assert fragment.status_code == 200
    fragment_html = fragment.get_data(as_text=True)
    assert "<!DOCTYPE html>" not in fragment_html
    assert css_url in fragment_html
    assert js_url in fragment_html
    assert "X-SPA-Fragment" in (fragment.headers.get("Vary") or "")
    assert "no-store" in (fragment.headers.get("Cache-Control") or "")


def test_templates_have_no_hardcoded_static_urls_and_sprite_reuses_version():
    hardcoded = []
    templates_root = os.path.join(REPO_ROOT, "templates")
    for root, _dirs, files in os.walk(templates_root):
        for name in files:
            if not name.lower().endswith((".html", ".htm")):
                continue
            path = os.path.join(root, name)
            with open(path, "r", encoding="utf-8") as fh:
                text = fh.read()
            if re.search(r"""["']/static/""", text):
                hardcoded.append(os.path.relpath(path, REPO_ROOT).replace("\\", "/"))
    assert hardcoded == []

    for rel_path in (
        "templates/care/child_list.html",
        "templates/care/special_list.html",
        "templates/dibao/detail_modal.html",
        "templates/disabled/list.html",
    ):
        assert "url_for('static', filename='js/detail_v2.js')" in _read(rel_path)

    app_js = _read("static/js/app.js")
    assert """document.querySelector('script[src*="/static/js/app.js"]')""" in app_js
    assert "new URL(src, window.location.href).searchParams.get('v')" in app_js
    assert (
        "'/static/lib/lucide/sprite.svg' + (version ? '?v=' + "
        "encodeURIComponent(version) : '')"
    ) in app_js


def test_snapshot_normalizer_removes_only_static_v_parameter():
    module_path = os.path.join(REPO_ROOT, "tests", "test_template_smoke.py")
    spec = importlib.util.spec_from_file_location("p218_template_smoke", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    sample = (
        '<script src="/static/js/app.js?v=2.45.10"></script>'
        '<link href="/static/css/site.css?theme=dark&amp;v=2.45.10&amp;lang=zh">'
        '<img src="/static/img/logo.png?x=1&v=2.45.10&y=2">'
        '<a href="/page?v=2.45.10">keep</a>'
    )
    normalized = module._normalize(sample, None)
    assert '/static/js/app.js"' in normalized
    assert 'href="/static/css/site.css?theme=dark&amp;lang=zh"' in normalized
    assert 'src="/static/img/logo.png?x=1&y=2"' in normalized
    assert 'href="/page?v=2.45.10"' in normalized


def test_windows_background_flags_are_compatible_and_not_detached():
    import utils.system_updater as su

    flags = su._windows_background_creation_flags()
    expected = (
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    )
    detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
    assert flags == expected
    assert not (flags & detached)

    updater_src = _read("utils/system_updater.py")
    launcher_src = _read("launcher.py")
    assert "flags = _windows_background_creation_flags()" in updater_src
    assert "flags = _windows_background_creation_flags()" in launcher_src
    assert "getattr(subprocess, 'DETACHED_PROCESS'" not in updater_src
    assert "getattr(subprocess, \"DETACHED_PROCESS\"" not in launcher_src

    if sys.platform != "win32":
        pytest.skip("仅 Windows 需验证 CreateProcessW creationflags 组合")
    proc = subprocess.run(
        [sys.executable, "-c", "pass"],
        creationflags=flags,
        capture_output=True,
        timeout=20,
    )
    assert proc.returncode == 0


def test_progress_dialog_script_has_strict_attempt_and_failure_log_contract(tmp_path):
    import launcher

    attempt_id = "p218-ui-12345678"
    launch_log = r"D:\Temp\shucun_upgrade_ui_p218-ui-12345678.err.log"
    script = launcher.build_upgrade_progress_ps1(
        exe_path=r"C:\Program Files\ShucunManagement\ShuCunDesktop.exe",
        port=5000,
        progress_path=r"D:\ShucunData\logs\update_progress.json",
        result_path=r"D:\ShucunData\logs\update_last_result.json",
        log_path=r"D:\ShucunData\logs\update_install.log",
        target_version="2.45.10",
        current_version="V2.45.9",
        deploy_role="primary",
        attempt_id=attempt_id,
        launch_log_path=launch_log,
    )
    assert "\r\n" in script
    assert "\r\r\n" not in script
    assert "\n" not in script.replace("\r\n", "")
    assert f"$attemptId = '{attempt_id}'" in script
    assert "if (-not $attemptId) { exit 2 }" in script
    assert "if ([string]$candidate.attempt_id -eq $attemptId)" in script
    assert "if ([string]$candidateProgress.attempt_id -eq $attemptId)" in script
    assert "LastWriteTime" not in script
    assert f"$launchLogPath = '{launch_log}'" in script
    assert "function Get-FailureLogPath" in script
    assert "if ($logPath -and (Test-Path -LiteralPath $logPath)) { return $logPath }" in script
    assert (
        "if ($launchLogPath -and (Test-Path -LiteralPath $launchLogPath)) "
        "{ return $launchLogPath }"
    ) in script
    assert "if ($logPath) { return (Split-Path -Parent $logPath) }" in script
    assert "$logBtn.Visible = [bool]$failureLog" in script
    assert "'查看安装日志'" in script
    assert "'查看启动日志'" in script
    assert "'打开日志目录'" in script
    assert "Start-Process explorer.exe" in script
    assert "Start-Process notepad.exe" in script
    _assert_powershell_syntax(script, tmp_path)


def test_arm_relaunch_writes_bom_crlf_and_attempt_scoped_error_log(tmp_path, monkeypatch):
    import launcher
    from utils.system_updater import _windows_background_creation_flags

    (tmp_path / "ShuCunDesktop.exe").write_bytes(b"MZ")
    (tmp_path / "favicon.ico").write_bytes(b"ico")
    bridge = launcher.LauncherWebBridge()
    bridge.app_dir = str(tmp_path)
    calls = []

    def _fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    first = bridge.arm_upgrade_relaunch(
        target_version="2.45.10",
        attempt_id="p218-arm-first-12345678",
        progress_path=str(tmp_path / "logs" / "update_progress.json"),
        result_path=str(tmp_path / "logs" / "update_last_result.json"),
        log_path=str(tmp_path / "logs" / "update_install.log"),
    )
    second = bridge.arm_upgrade_relaunch(
        target_version="2.45.10",
        attempt_id="p218-arm-second-12345678",
        progress_path=str(tmp_path / "logs" / "update_progress.json"),
        result_path=str(tmp_path / "logs" / "update_last_result.json"),
        log_path=str(tmp_path / "logs" / "update_install.log"),
    )
    assert first["armed"] is True and second["armed"] is True
    assert first["ui_script"] != second["ui_script"]
    assert first["err_log"] != second["err_log"]
    assert first["err_log"].endswith("shucun_upgrade_ui_p218-arm-first-12345678.err.log")
    assert os.path.isfile(first["err_log"])

    with open(first["ui_script"], "rb") as fh:
        raw = fh.read()
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    assert "\r\n" in text
    assert "\r\r\n" not in text
    assert "\n" not in text.replace("\r\n", "")

    assert len(calls) == 2
    _args, kwargs = calls[0]
    assert kwargs["creationflags"] == _windows_background_creation_flags()
    assert kwargs["stderr"] is not subprocess.DEVNULL
    assert kwargs["stderr"].name == first["err_log"]


def test_arm_relaunch_popen_failure_writes_error_log(tmp_path, monkeypatch):
    import launcher

    (tmp_path / "ShuCunDesktop.exe").write_bytes(b"MZ")
    (tmp_path / "favicon.ico").write_bytes(b"ico")
    bridge = launcher.LauncherWebBridge()
    bridge.app_dir = str(tmp_path)
    attempt_id = "p218-popen-fail-12345678"

    def _broken_popen(*args, **kwargs):
        raise OSError("CreateProcessW rejected creation flags")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(launcher.subprocess, "Popen", _broken_popen)
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    result = bridge.arm_upgrade_relaunch(
        target_version="2.45.10",
        attempt_id=attempt_id,
        progress_path=str(tmp_path / "logs" / "update_progress.json"),
        result_path=str(tmp_path / "logs" / "update_last_result.json"),
        log_path=str(tmp_path / "logs" / "update_install.log"),
    )
    assert result["ok"] is False
    assert result["armed"] is False
    assert "CreateProcessW rejected creation flags" in result["reason"]
    assert result["attempt_id"] == attempt_id
    assert result["err_log"].endswith(f"shucun_upgrade_ui_{attempt_id}.err.log")
    assert os.path.isfile(result["err_log"])
    with open(result["err_log"], "r", encoding="utf-8") as fh:
        log_text = fh.read()
    assert "OSError" in log_text
    assert "CreateProcessW rejected creation flags" in log_text


def test_empty_attempt_id_only_binds_fresh_matching_active_progress(tmp_path, monkeypatch):
    import launcher

    (tmp_path / "ShuCunDesktop.exe").write_bytes(b"MZ")
    (tmp_path / "favicon.ico").write_bytes(b"ico")
    bridge = launcher.LauncherWebBridge()
    bridge.app_dir = str(tmp_path)
    progress_path = tmp_path / "logs" / "update_progress.json"
    progress_path.parent.mkdir(parents=True)
    calls = []

    def _fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    def _write_progress(payload):
        progress_path.write_text(
            payload if isinstance(payload, str) else json.dumps(payload),
            encoding="utf-8",
        )

    legacy_attempt = "p218-legacy-12345678"
    _write_progress({
        "schema_version": 2,
        "attempt_id": legacy_attempt,
        "stage": "installing",
        "target_version": "2.45.10",
    })
    bound = bridge.arm_upgrade_relaunch(
        target_version="2.45.10",
        attempt_id="",
        progress_path=str(progress_path),
        result_path=str(tmp_path / "logs" / "update_last_result.json"),
        log_path=str(tmp_path / "logs" / "update_install.log"),
    )
    assert bound["ok"] is True
    assert bound["armed"] is True
    assert bound["attempt_id"] == legacy_attempt
    assert len(calls) == 1

    invalid_cases = [
        ({}, "wrong-target"),
        ({"stage": "done"}, "stage-done"),
        ({"stage": "failed"}, "stage-failed"),
        ({"attempt_id": "bad id"}, "invalid-id"),
        ("{broken-json", "broken-json"),
    ]
    for patch, label in invalid_cases:
        payload = {
            "schema_version": 2,
            "attempt_id": "p218-legacy-12345678",
            "stage": "installing",
            "target_version": "2.45.10",
        }
        target_version = "2.45.10"
        if label == "wrong-target":
            payload["target_version"] = "2.45.9"
            target_version = "2.45.10"
        elif isinstance(patch, dict):
            payload.update(patch)
        else:
            payload = patch
        _write_progress(payload)
        rejected = bridge.arm_upgrade_relaunch(
            target_version=target_version,
            attempt_id="",
            progress_path=str(progress_path),
            result_path=str(tmp_path / "logs" / "update_last_result.json"),
            log_path=str(tmp_path / "logs" / "update_install.log"),
        )
        assert rejected["ok"] is False, label
        assert rejected["armed"] is False, label
        assert rejected["reason"] == "attempt-id-required", label
    assert len(calls) == 1

    _write_progress({
        "schema_version": 2,
        "attempt_id": legacy_attempt,
        "stage": "restarting",
        "target_version": "2.45.10",
    })
    old = time.time() - 30
    os.utime(progress_path, (old, old))
    stale = bridge.arm_upgrade_relaunch(
        target_version="2.45.10",
        attempt_id="",
        progress_path=str(progress_path),
        result_path=str(tmp_path / "logs" / "update_last_result.json"),
        log_path=str(tmp_path / "logs" / "update_install.log"),
    )
    assert stale["ok"] is False
    assert stale["armed"] is False
    assert stale["reason"] == "attempt-id-required"
    assert len(calls) == 1


def test_frontend_strict_result_matching_and_no_duplicate_window():
    js = _read("static/js/pages/system_update.js")

    matched = re.search(r"var matchedResult = Boolean\(([\s\S]*?)\n\s*\);", js)
    assert matched is not None
    matched_expr = matched.group(1)
    assert "attemptId &&" in matched_expr
    assert "(!attemptId ||" not in matched_expr
    assert "String(lastRes.attempt_id || '') === String(attemptId)" in matched_expr

    start = js.index("function reportUpgradeWindowLaunch")
    end = js.index("var applyOnlineBtn", start)
    report_fn = js[start:end]
    assert "detailEl.textContent" in report_fn
    assert "innerHTML" not in report_fn
    assert "window.open" not in report_fn
    assert "armDesktopUpgradeRelaunch(" not in report_fn
    assert "startReconnectPolling(" not in report_fn
    assert "独立更新进度窗已打开" in report_fn
    assert "未能拉起独立进度窗" in report_fn
    assert "bridge-failed" in report_fn
    assert "err_log" in report_fn
    assert "后台仍在静默升级并继续在此轮询状态" in report_fn

    compact = re.sub(r"\s+", " ", js)
    expected_sequences = (
        (
            "reportUpgradeWindowLaunch( "
            "armDesktopUpgradeRelaunch(latestInfo.latest_version, attemptId, null) ); "
            "startReconnectPolling(latestInfo.latest_version, attemptId);"
        ),
        (
            "reportUpgradeWindowLaunch( "
            "armDesktopUpgradeRelaunch(latestInfo.latest_version, pollAttemptId, resp.data) ); "
            "startReconnectPolling(latestInfo.latest_version, pollAttemptId);"
        ),
        (
            "reportUpgradeWindowLaunch( "
            "armDesktopUpgradeRelaunch('offline', offlineAttemptId, null) ); "
            "startReconnectPolling('', offlineAttemptId);"
        ),
        (
            "reportUpgradeWindowLaunch( "
            "armDesktopUpgradeRelaunch('offline', offlinePollAttemptId, resp.data) ); "
            "startReconnectPolling('', offlinePollAttemptId);"
        ),
    )
    for sequence in expected_sequences:
        assert sequence in compact
    assert js.count("reportUpgradeWindowLaunch(") == 5
