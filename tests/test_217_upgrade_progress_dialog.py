# -*- coding: utf-8 -*-
"""Patch 217 回归测试：Session 1 升级进度窗与 attempt_id 加固。

覆盖：
1. 真实拉起前清理旧结果、写入匹配 attempt_id 的初始进度；dry-run 不改文件。
2. 管理员跳板分阶段写 stopping/installing/restarting/failed，且只恢复升级前运行的服务。
3. Session 1 WinForms 进度窗零文件锁、无系统代理、严格匹配 attempt_id、备机不误判服务超时。
4. 非管理员 UAC 路径由 Inno 写入同构进度 JSON。
5. 前端仅在后端确认 launched 后拉起进度窗，并在网络断开时携带本次 attempt_id。
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel_path):
    with open(os.path.join(REPO_ROOT, rel_path), "r", encoding="utf-8") as f:
        return f.read()


def _assert_powershell_syntax(script, tmp_path):
    exe = shutil.which("powershell.exe")
    if not exe:
        pytest.skip("当前环境没有 Windows PowerShell，跳过脚本语法解析")
    path = tmp_path / "generated_upgrade_script.ps1"
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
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


def test_launch_cleans_old_state_and_writes_attempt_progress(tmp_path, monkeypatch):
    import utils.system_updater as su

    installer = tmp_path / "Setup.exe"
    installer.write_bytes(b"MZ" + b"\x00" * 128)
    log_dir = tmp_path / "logs"
    progress_path = tmp_path / "logs" / "update_progress.json"
    result_path = tmp_path / "logs" / "update_last_result.json"
    log_dir.mkdir()
    progress_path.write_text(json.dumps({
        "schema_version": 1,
        "attempt_id": "old-attempt",
        "stage": "failed",
    }), encoding="utf-8")
    result_path.write_text(json.dumps({
        "schema_version": 2,
        "attempt_id": "old-attempt",
        "exit_code": 9,
    }), encoding="utf-8")

    attempt_id = "p217-launch-12345678"
    dry = su.launch_silent_installer(
        str(installer),
        dry_run=True,
        install_dir=str(tmp_path / "app"),
        log_dir=str(log_dir),
        target_version="2.45.9",
        attempt_id=attempt_id,
    )
    assert dry["progress_path"] == str(progress_path)
    assert json.loads(progress_path.read_text(encoding="utf-8"))["attempt_id"] == "old-attempt"
    assert result_path.exists()

    popen_calls = []

    class _FakeProc:
        pass

    def _fake_popen(args, **kwargs):
        popen_calls.append((args, kwargs))
        return _FakeProc()

    monkeypatch.setattr(su, "is_windows_admin", lambda: True)
    monkeypatch.setattr(su.subprocess, "Popen", _fake_popen)

    res = su.launch_silent_installer(
        str(installer),
        dry_run=False,
        install_dir=str(tmp_path / "app"),
        log_dir=str(log_dir),
        target_version="2.45.9",
        attempt_id=attempt_id,
    )
    assert res["launched"] is True
    assert res["transport"] == "upgrade_runner"
    assert res["progress_path"] == str(progress_path)
    assert result_path.exists() is False
    initial = json.loads(progress_path.read_text(encoding="utf-8"))
    assert initial["schema_version"] == 2
    assert initial["attempt_id"] == attempt_id
    assert initial["stage"] == "stopping"
    assert initial["percent"] == 20
    assert initial["target_version"] == "2.45.9"
    assert popen_calls and popen_calls[0][0][0:2] == ["cmd.exe", "/c"]
    assert popen_calls[0][1]["creationflags"] == su._windows_background_creation_flags()
    with open(res["runner_ps1"], "r", encoding="utf-8-sig") as f:
        runner_ps1 = f.read()
    assert attempt_id in runner_ps1
    assert str(progress_path) in runner_ps1


def test_runner_ps1_writes_progress_and_restores_only_pre_running_services(tmp_path):
    from utils.system_updater import build_upgrade_runner_ps1

    progress_path = str(tmp_path / "logs" / "update_progress.json")
    result_path = str(tmp_path / "logs" / "update_last_result.json")
    log_path = str(tmp_path / "logs" / "update_install.log")
    attempt_id = "p217-runner-12345678"
    script = build_upgrade_runner_ps1(
        installer_path=r"D:\Temp\Setup.exe",
        install_dir=r"D:\ShucunManagement",
        log_path=log_path,
        result_path=result_path,
        target_version="2.45.9",
        attempt_id=attempt_id,
        progress_path=progress_path,
    )
    assert "\r\n" in script
    assert f"$attemptId = '{attempt_id}'" in script
    assert f"$progressPath = '{progress_path}'" in script
    assert "Write-ProgressState -Stage 'stopping' -Percent 20" in script
    assert "Write-ProgressState -Stage 'installing' -Percent 45" in script
    assert "Write-ProgressState -Stage 'restarting' -Percent 90" in script
    assert "Write-ProgressState -Stage 'failed' -Percent 62" in script
    assert "attempt_id = $attemptId" in script
    assert "if ($bizWasRunning)" in script
    assert "if ($syncWasRunning)" in script
    assert "net start" not in script
    assert script.index("$bizWasRunning = Test-ServiceRunning") < script.index(
        "Stop-ServiceSafe 'ShuCunManagementService'"
    )
    assert script.index("Write-ProgressState -Stage 'stopping'") < script.index(
        "Stop-ServiceSafe 'ShuCunManagementService'"
    )
    assert script.index("Start-Sleep -Milliseconds 1800") < script.index(
        "Stop-ServiceSafe 'ShuCunManagementService'"
    )
    _assert_powershell_syntax(script, tmp_path)


def test_progress_reader_requires_matching_attempt_id(tmp_path):
    from utils.system_updater import read_update_progress, update_progress_path

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    path = update_progress_path(log_dir=str(log_dir))
    with open(path, "w", encoding="utf-8") as f:
        json.dump({
            "schema_version": 2,
            "attempt_id": "p217-reader-12345678",
            "stage": "installing",
            "percent": 45,
            "target_version": "2.45.9",
        }, f, ensure_ascii=False)

    matched = read_update_progress(log_dir=str(log_dir), attempt_id="p217-reader-12345678")
    assert matched["stage"] == "installing"
    assert matched["percent"] == 45
    assert read_update_progress(
        log_dir=str(log_dir), attempt_id="p217-other-12345678"
    ) is None

    with open(path, "w", encoding="utf-8") as f:
        f.write("{broken")
    assert read_update_progress(log_dir=str(log_dir)) is None


def test_build_upgrade_progress_ps1_ui_contract_and_attempt_guard(tmp_path):
    import launcher

    attempt_id = "p217-ui-12345678"
    ps1_primary = launcher.build_upgrade_progress_ps1(
        exe_path=r"C:\Program Files\ShucunManagement\ShuCunDesktop.exe",
        port=5000,
        progress_path=r"D:\ShucunData\logs\update_progress.json",
        result_path=r"D:\ShucunData\logs\update_last_result.json",
        log_path=r"D:\ShucunData\logs\update_install.log",
        target_version="2.45.9",
        current_version="V2.45.8",
        deploy_role="primary",
        icon_path=r"C:\Program Files\ShucunManagement\favicon.ico",
        attempt_id=attempt_id,
    )
    assert "\r\n" in ps1_primary
    assert "System.Windows.Forms" in ps1_primary
    assert "MemoryStream" in ps1_primary
    assert "$form.ControlBox = $false" in ps1_primary
    assert "$form.ControlBox = $true" in ps1_primary
    assert "立即打开系统" in ps1_primary
    assert "稍后再说" in ps1_primary
    assert "查看安装日志" in ps1_primary
    assert "打开原版系统" in ps1_primary
    assert f"$attemptId = '{attempt_id}'" in ps1_primary
    assert "if ([string]$candidate.attempt_id -eq $attemptId)" in ps1_primary
    assert "if ([string]$candidateProgress.attempt_id -eq $attemptId)" in ps1_primary
    assert "[System.Net.HttpWebRequest]::Create($probeUrl)" in ps1_primary
    assert "$req.Proxy = $null" in ps1_primary
    assert "Invoke-WebRequest" not in ps1_primary
    assert "本次更新未完成，已按升级前状态处理后台服务" in ps1_primary
    assert "旧版后台服务已自动恢复运行" not in ps1_primary
    assert "已自动回退并拉回旧版服务" not in ps1_primary
    assert "$isPrimary = $true" in ps1_primary
    assert "$isStandby = $false" in ps1_primary
    assert "双机提示：本机为主用机" in ps1_primary
    assert "http://127.0.0.1:5000/auth/key-status" in ps1_primary
    _assert_powershell_syntax(ps1_primary, tmp_path)

    ps1_standby = launcher.build_upgrade_progress_ps1(
        exe_path=r"C:\App\ShuCunDesktop.exe",
        port=5000,
        progress_path=r"D:\logs\update_progress.json",
        result_path=r"D:\logs\update_last_result.json",
        log_path=r"D:\logs\update_install.log",
        target_version="offline",
        deploy_role="standby",
        attempt_id="p217-standby-12345678",
    )
    assert "$isStandby = $true" in ps1_standby
    assert "$isPrimary = $false" in ps1_standby
    assert "$displayTarget = '新版本'" in ps1_standby
    assert "if ($isStandby -and $resultSucceeded) { Set-DoneState; return }" in ps1_standby


def test_arm_upgrade_relaunch_launches_temp_session1_progress_script(tmp_path, monkeypatch):
    import launcher

    (tmp_path / "ShuCunDesktop.exe").write_bytes(b"MZ")
    (tmp_path / "favicon.ico").write_bytes(b"ico")
    bridge = launcher.LauncherWebBridge()
    bridge.app_dir = str(tmp_path)
    attempt_id = "p217-arm-12345678"
    progress_path = str(tmp_path / "logs" / "update_progress.json")
    result_path = str(tmp_path / "logs" / "update_last_result.json")
    log_path = str(tmp_path / "logs" / "update_install.log")
    popen_calls = []

    def _fake_popen(args, **kwargs):
        popen_calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(launcher.subprocess, "Popen", _fake_popen)
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))

    res = bridge.arm_upgrade_relaunch(
        target_version="2.45.9",
        attempt_id=attempt_id,
        progress_path=progress_path,
        result_path=result_path,
        log_path=log_path,
    )
    assert res["ok"] is True
    assert res["armed"] is True
    assert res["attempt_id"] == attempt_id
    assert res["ui_script"].endswith(f"shucun_upgrade_ui_{attempt_id}.ps1")
    assert res["progress_path"] == progress_path
    assert res["result_path"] == result_path
    assert res["log_path"] == log_path
    assert res["err_log"].endswith(f"shucun_upgrade_ui_{attempt_id}.err.log")
    with open(res["ui_script"], "r", encoding="utf-8-sig") as f:
        embedded = f.read()
    assert attempt_id in embedded
    assert progress_path in embedded
    args, kwargs = popen_calls[0]
    assert args[0] == "powershell.exe"
    assert "-STA" in args
    assert "-File" in args
    assert "-EncodedCommand" not in args
    from utils.system_updater import _windows_background_creation_flags
    assert kwargs["creationflags"] == _windows_background_creation_flags()
    assert kwargs["stderr"] is not subprocess.DEVNULL

    invalid = bridge.arm_upgrade_relaunch(target_version="2.45.9", attempt_id="bad id")
    assert invalid["ok"] is False
    assert invalid["reason"] == "invalid-attempt-id"


def test_frontend_and_routes_pass_attempt_and_progress_paths():
    js = _read("static/js/pages/system_update.js")
    routes = _read("routes/settings.py")

    assert "'progress_path': launch.get('progress_path', '')" in routes
    assert "'result_path': launch.get('result_path', '')" in routes
    assert "'log_path': launch.get('log_path', '')" in routes
    assert "update_progress = read_update_progress(attempt_id=attempt_id)" in routes

    assert "function armDesktopUpgradeRelaunch(targetVer, attemptId, launchData)" in js
    assert "global.pywebview.api.arm_upgrade_relaunch(" in js
    assert "d.progress_path || ''" in js
    assert "d.result_path || ''" in js
    assert "d.log_path || ''" in js
    assert "function reportUpgradeWindowLaunch(armPromise)" in js
    assert "errLog ? ('，启动日志：' + errLog) : ''" in js
    assert "后台仍在静默升级并继续在此轮询状态" in js

    m_online = re.search(
        r"applyOnlineBtn\.addEventListener\('click'[\s\S]*?apiFetch\('/settings/api/update/apply-online'",
        js,
    )
    assert m_online is not None
    assert "armDesktopUpgradeRelaunch(" not in m_online.group(0)

    m_offline = re.search(
        r"offlineForm\.addEventListener\('submit'[\s\S]*?apiFetch\('/settings/api/update/apply-offline'",
        js,
    )
    assert m_offline is not None
    assert "armDesktopUpgradeRelaunch(" not in m_offline.group(0)

    compact = re.sub(r"\s+", " ", js)
    assert (
        "reportUpgradeWindowLaunch( "
        "armDesktopUpgradeRelaunch(latestInfo.latest_version, pollAttemptId, resp.data) );"
        in compact
    )
    assert (
        "reportUpgradeWindowLaunch( "
        "armDesktopUpgradeRelaunch(latestInfo.latest_version, attemptId, null) );"
        in compact
    )
    assert (
        "reportUpgradeWindowLaunch( "
        "armDesktopUpgradeRelaunch('offline', offlinePollAttemptId, resp.data) );"
        in compact
    )
    assert (
        "reportUpgradeWindowLaunch( "
        "armDesktopUpgradeRelaunch('offline', offlineAttemptId, null) );"
        in compact
    )
    assert js.count("reportUpgradeWindowLaunch(") == 5
    assert "独立更新进度窗" in js


def test_inno_uac_upgrade_writes_matching_progress_without_unconditional_service_start():
    iss = _read("deploy/server_setup.iss")
    assert "UpgradeProgressPath := UpgradeDataDir + '\\logs\\update_progress.json';" in iss
    assert "procedure WriteUpgradeProgress(" in iss
    assert '"attempt_id":"' in iss
    assert 'JsonEscape(UpgradeAttemptId)' in iss
    assert '"stage":"' in iss
    assert 'JsonEscape(Stage)' in iss
    assert "WriteUpgradeProgress('stopping', 20" in iss
    assert "WriteUpgradeProgress('installing', 45" in iss
    assert "WriteUpgradeProgress('restarting', 90" in iss
    assert "WriteUpgradeProgress('failed', 62" in iss
    assert "Sleep(2000)" in iss
    assert "if UpgradePreBizRunning then" in iss
    assert "if UpgradePreSyncRunning then" in iss
    assert "net start ShuCunManagementService" not in iss
