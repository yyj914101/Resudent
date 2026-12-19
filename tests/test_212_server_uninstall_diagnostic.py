import base64
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_server_uninstall_bat_is_ascii_and_embeds_powershell():
    path = ROOT / "deploy" / "uninstall_server_services.bat"
    raw = path.read_bytes()
    text = raw.decode("ascii")

    assert b"\r\n" in raw
    assert "uninstall_server_services.ps1" not in text
    assert "#__PS1_BASE64_" in text
    assert b"/diagnose" in raw
    assert b"/stop" in raw
    assert b"/remove" in raw
    assert b"/force-remove" in raw


def test_server_uninstall_embedded_module_is_complete_and_safe():
    text = (ROOT / "deploy" / "uninstall_server_services.bat").read_text(
        encoding="ascii"
    )
    match = re.search(
        r"rem #__PS1_BASE64_BEGIN__\r?\n(.*?)\r?\nrem #__PS1_BASE64_END__",
        text,
        flags=re.S,
    )
    assert match, "BAT must contain an embedded PowerShell module"

    encoded = "".join(
        line.removeprefix("rem ").strip()
        for line in match.group(1).splitlines()
        if line.startswith("rem ")
    )
    raw = base64.b64decode(encoded, validate=True)
    module = raw.decode("utf-8-sig")

    assert raw.startswith(b"\xef\xbb\xbf")
    assert "param(" in module
    assert "ShuCunManagementService" in module
    assert "ShuCunSyncAgent" in module
    assert "sc.exe delete ShuCunSyncAgent" in module
    assert "sc.exe delete ShuCunManagementService" in module
    assert "Remove-Item" not in module
    assert "shucun.db" in module  # inspect only, never delete business data


def test_server_uninstall_diagnostic_distinguishes_source_tree_and_install():
    bat = (ROOT / "deploy" / "uninstall_server_services.bat").read_text(
        encoding="ascii"
    )
    match = re.search(
        r"rem #__PS1_BASE64_BEGIN__\r?\n(.*?)\r?\nrem #__PS1_BASE64_END__",
        bat,
        flags=re.S,
    )
    encoded = "".join(
        line.removeprefix("rem ").strip()
        for line in match.group(1).splitlines()
        if line.startswith("rem ")
    )
    text = base64.b64decode(encoded, validate=True).decode("utf-8-sig")

    assert "service_wrapper.py" in text
    assert "源码目录" in text
    assert "安装目录: 未发现" in text
    assert "当前 sync_agent 的 /sync/status 未返回该字段" in text
    assert "biz_running" in text
    assert "emergency_active" in text


def test_server_installer_ships_diagnostic_scripts_and_shortcut():
    text = (ROOT / "deploy" / "server_setup.iss").read_text(encoding="utf-8")

    assert 'Source: "uninstall_server_services.bat"' in text
    assert 'Source: "uninstall_server_services.ps1"' not in text
    assert "服务端残留诊断与安全卸载" in text
