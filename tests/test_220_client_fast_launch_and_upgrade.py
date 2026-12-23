# -*- coding: utf-8 -*-
"""Patch 220 回归测试：客户端秒开（--onedir/无 UPX/快装）、无闪变切换与路径限定覆盖升级。"""
import ast
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent


def _read(rel_path: str) -> str:
    return (ROOT / rel_path).read_text(encoding="utf-8")


def test_client_spec_uses_onedir_without_upx_and_collects_tk_fallback():
    spec = _read("deploy/client.spec")
    assert "exclude_binaries=True" in spec
    assert "COLLECT(" in spec
    assert 'name="ShucunClient"' in spec
    assert 'original_filename="ShuCunClient.exe"' in spec
    assert "upx=False" in spec
    assert "upx=True" not in spec
    assert '"tkinter"' in spec
    assert '"tkinter.messagebox"' in spec
    exe_block = spec.split("exe = EXE(", 1)[1].split("coll = COLLECT(", 1)[0]
    assert "a.binaries" not in exe_block
    assert "a.datas" not in exe_block


def test_client_setup_iss_fast_launch_upgrade_and_path_scoped_cleanup():
    iss = _read("deploy/client_setup.iss")
    assert "Compression=lzma2/fast" in iss
    assert "SolidCompression=no" in iss
    assert "AppId={{9E3A4C10-5B21-48F7-A211-8892C7A1F402}" in iss
    assert "UsePreviousAppDir=yes" in iss
    assert "UsePreviousGroup=yes" in iss
    assert "UsePreviousTasks=yes" in iss
    assert "PrivilegesRequired=lowest" in iss
    assert "ArchitecturesAllowed=x64compatible" in iss
    assert "ArchitecturesInstallIn64BitMode=x64compatible" in iss
    assert "CloseApplications=yes" in iss
    assert "CloseApplicationsFilter=*.exe,*.dll" in iss
    assert "WizardStyle=modern" in iss
    assert r'Source: "..\dist\ShucunClient\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs' in iss

    assert "procedure StopClientProcesses();" in iss
    assert "Get-CimInstance Win32_Process" in iss
    assert "$_.ExecutablePath.StartsWith($prefix" in iss
    assert "taskkill.exe /F /T /PID $_.ProcessId" in iss
    assert "/F /T /IM" not in iss
    assert "[UninstallRun]" not in iss
    assert "procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);" in iss
    assert "CurUninstallStep = usUninstall" in iss
    assert "[System.IO.File]::Open($exe, ''Open'', ''ReadWrite'', ''None'')" in iss

    assert "procedure CurPageChanged(CurPageID: Integer);" in iss
    assert "ServerIpPrefilledFromExisting" in iss
    assert "function NextButtonClick(CurPageID: Integer): Boolean;" in iss
    assert "StrToIntDef(PortStr, -1)" in iss
    assert "(PortNum < 1) or (PortNum > 65535)" in iss
    assert "if WizardSilent() and FileExists(CfgPath) then" in iss
    assert "SetIniString('client', 'host', HostVal, CfgPath);" in iss


def test_build_windows_bat_cleans_legacy_onefile_and_uses_onedir_path():
    bat = _read("deploy/build_windows.bat")
    assert r"--onedir: ShucunClient\ShuCunClient.exe" in bat
    assert r'if exist "dist\ShuCunClient.exe" del /f /q "dist\ShuCunClient.exe"' in bat
    assert r"dist\ShucunClient\ShuCunClient.exe" in bat
    verify_line = next(
        line for line in bat.splitlines()
        if "verify_binary_versions.py" in line and "ShucunServer" in line
    )
    assert r"dist\ShucunClient\ShuCunClient.exe" in verify_line
    assert r"dist\ShuCunClient.exe" not in verify_line


def test_client_navigate_in_window_uses_zero_glitch_transition_sequence(monkeypatch):
    import desktop_ui
    import shucun_client

    events = []

    def fake_prepare(win, timeout=0.25):
        events.append(("prepare", timeout))
        return True

    def fake_center(win, width, height):
        events.append(("center", width, height))
        return True

    win = MagicMock()
    win.load_url.side_effect = lambda u: events.append(("load_url", u))

    monkeypatch.setattr(desktop_ui, "prepare_webview_transition", fake_prepare)
    monkeypatch.setattr(desktop_ui, "center_webview_window", fake_center)
    monkeypatch.setattr(
        desktop_ui,
        "navigate_webview_after_ready",
        MagicMock(side_effect=AssertionError("过渡可用时不应走旧导航路径")),
    )

    bridge = shucun_client.ClientWebBridge()
    bridge._window = win
    ok = bridge._navigate_in_window("http://192.168.1.100:5000/auth/login?token=abc")

    assert ok is True
    assert events == [
        ("prepare", 0.25),
        ("center", 1360, 860),
        ("load_url", "http://192.168.1.100:5000/auth/login?token=abc"),
    ]


def test_client_navigate_falls_back_to_legacy_ready_navigation(monkeypatch):
    import desktop_ui
    import shucun_client

    events = []

    monkeypatch.setattr(
        desktop_ui,
        "prepare_webview_transition",
        lambda win, timeout=0.25: events.append(("prepare", timeout)) or False,
    )
    monkeypatch.setattr(
        desktop_ui,
        "center_webview_window",
        MagicMock(side_effect=AssertionError("过渡失败时不得先放大再加载")),
    )
    monkeypatch.setattr(
        desktop_ui,
        "navigate_webview_after_ready",
        lambda win, url, width, height: events.append(("legacy", url, width, height)) or True,
    )

    win = MagicMock()
    win.load_url.side_effect = AssertionError("不应绕过旧导航器直接加载")
    bridge = shucun_client.ClientWebBridge()
    bridge._window = win

    ok = bridge._navigate_in_window("http://192.168.1.100:5000")

    assert ok is True
    assert events == [
        ("prepare", 0.25),
        ("legacy", "http://192.168.1.100:5000", 1360, 860),
    ]


def test_client_navigate_in_window_falls_back_to_browser_on_failure(monkeypatch):
    import desktop_ui
    import shucun_client

    opened = []
    monkeypatch.setattr(shucun_client.webbrowser, "open", lambda u: opened.append(u))
    monkeypatch.setattr(desktop_ui, "prepare_webview_transition", lambda w, timeout=0.25: True)
    monkeypatch.setattr(desktop_ui, "center_webview_window", lambda w, w_, h_: True)

    win = MagicMock()
    win.load_url.side_effect = RuntimeError("webview closed")

    bridge = shucun_client.ClientWebBridge()
    bridge._window = win
    ok = bridge._navigate_in_window("http://192.168.1.100:5000")

    assert ok is False
    assert opened == ["http://192.168.1.100:5000"]


def test_webview_import_does_not_load_tkinter_or_desktop_tk_runtime():
    code = (
        "import sys; import shucun_client; "
        "assert 'desktop_ui' in sys.modules; "
        "assert 'tkinter' not in sys.modules, 'tkinter should stay lazy'; "
        "print('ok')"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"

    for rel_path in ("shucun_client.py", "desktop_ui.py"):
        tree = ast.parse(_read(rel_path))
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name for alias in getattr(node, "names", [])]
                module = getattr(node, "module", "") or ""
                assert module != "tkinter"
                assert "tkinter" not in names


def test_onedir_tk_fallback_helpers_remain_available():
    import desktop_ui

    for name in (
        "_ensure_tk",
        "create_hero_header",
        "create_card",
        "create_rounded_button",
        "create_styled_entry",
        "create_styled_text",
    ):
        assert callable(getattr(desktop_ui, name))
    assert "class RoundedButton" in _read("desktop_ui.py")
    assert "def __new__(cls, *args, **kwargs)" in _read("desktop_ui.py")


def test_prepare_tk_runtime_skips_onedir_internal_tree(monkeypatch, tmp_path):
    import shucun_client

    meipass = tmp_path / "app" / "_internal"
    for name in ("_tcl_data", "_tk_data", "tcl8"):
        (meipass / name).mkdir(parents=True)
    (meipass / "_tcl_data" / "init.tcl").write_text("package require Tcl", encoding="utf-8")
    (meipass / "_tk_data" / "tk.tcl").write_text("package require Tk", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
    exe = tmp_path / "app" / "ShuCunClient.exe"
    exe.touch()
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.delenv("TCL_LIBRARY", raising=False)
    monkeypatch.delenv("TK_LIBRARY", raising=False)

    assert shucun_client.prepare_tk_runtime() is False
    assert not (tmp_path / "app" / "runtime" / "tk").exists()


def test_async_temp_cleanup_is_daemon_and_swallows_failures(monkeypatch):
    import shucun_client

    original_cleanup = shucun_client.cleanup_pyinstaller_temp
    ran = threading.Event()

    def boom():
        ran.set()
        raise OSError("temp unavailable")

    monkeypatch.setattr(shucun_client, "cleanup_pyinstaller_temp", boom)
    t = shucun_client.cleanup_pyinstaller_temp_async()
    assert t is not None
    assert t.daemon is True
    assert ran.wait(timeout=2.0)
    t.join(timeout=2.0)
    assert not t.is_alive()

    monkeypatch.setattr(shucun_client, "cleanup_pyinstaller_temp", original_cleanup)
    monkeypatch.setattr(shucun_client.os, "listdir", lambda _: (_ for _ in ()).throw(PermissionError("denied")))
    shucun_client.cleanup_pyinstaller_temp()


def test_patch_220_release_version_is_24513():
    assert 'APP_VERSION = "2.45.15"' in _read("utils/version.py")
    assert '#define MyAppVersion "2.45.15"' in _read("deploy/server_setup.iss")
    assert '#define MyAppVersion "2.45.15"' in _read("deploy/client_setup.iss")
    assert 'APP_VER=2.45.15' in _read("deploy/build_windows.bat")
