# -*- coding: utf-8 -*-
"""Patch 209：安装包及内部 exe 必须携带统一文件版本。"""
import re
import subprocess
import sys
from pathlib import Path

import pytest


BASE = Path(__file__).resolve().parent.parent


def test_version_tuple_uses_single_app_version():
    from utils.version import APP_VERSION
    from utils.version_info import version_tuple

    expected = tuple(int(part) for part in APP_VERSION.split(".")) + (0,)

    assert version_tuple() == expected
    assert version_tuple(f"v{APP_VERSION}") == expected


@pytest.mark.parametrize("bad", ["", "v", "2.45.7-beta", "2.45.7.1.2", "70000.1"])
def test_version_tuple_rejects_invalid_windows_versions(bad):
    from utils.version_info import version_tuple

    with pytest.raises(ValueError):
        version_tuple(bad)


def test_pyinstaller_version_resource_contains_all_details():
    from utils.version import APP_VERSION
    from utils.version_info import build_version_info

    numeric = tuple(int(part) for part in APP_VERSION.split(".")) + (0,)
    info = build_version_info(
        description="测试程序",
        internal_name="TestProgram",
        original_filename="TestProgram.exe",
    )
    text = str(info)

    assert f"filevers={numeric}" in text
    assert f"prodvers={numeric}" in text
    for token in (
        "FileDescription', '测试程序'",
        f"FileVersion', '{APP_VERSION}'",
        "InternalName', 'TestProgram'",
        "OriginalFilename', 'TestProgram.exe'",
        "ProductName', '社区综合管理系统'",
        f"ProductVersion', '{APP_VERSION}'",
    ):
        assert token in text


def test_all_pyinstaller_entries_use_version_resources():
    server_spec = (BASE / "deploy" / "server.spec").read_text(encoding="utf-8")
    client_spec = (BASE / "deploy" / "client.spec").read_text(encoding="utf-8")

    assert server_spec.count("version=build_version_info(") == 3
    assert client_spec.count("version=build_version_info(") == 1
    for exe_name in (
        "ShuCunManagementService.exe",
        "ShuCunSyncAgent.exe",
        "ShuCunDesktop.exe",
    ):
        assert exe_name in server_spec
    assert "ShuCunClient.exe" in client_spec


def test_build_script_runs_post_build_version_gate():
    bat = (BASE / "deploy" / "build_windows.bat").read_text(encoding="utf-8")

    assert bat.count("python scripts\\verify_binary_versions.py") == 2
    assert bat.count("if errorlevel 1 goto :fail") >= 5


def test_build_and_installer_fallbacks_match_single_version_source():
    from utils.version import APP_VERSION

    bat = (BASE / "deploy" / "build_windows.bat").read_text(encoding="utf-8")
    assert f'if not defined APP_VER set "APP_VER={APP_VERSION}"' in bat

    for iss_name in ("server_setup.iss", "client_setup.iss"):
        iss = (BASE / "deploy" / iss_name).read_text(encoding="utf-8")
        match = re.search(r'#define MyAppVersion "([^"]+)"', iss)
        assert match and match.group(1) == APP_VERSION


@pytest.mark.parametrize("iss_name", ["server_setup.iss", "client_setup.iss"])
def test_inno_installers_set_numeric_and_text_versions(iss_name):
    iss = (BASE / "deploy" / iss_name).read_text(encoding="utf-8")

    for directive in (
        "VersionInfoVersion={#MyAppVersion}",
        "VersionInfoTextVersion={#MyAppVersion}",
        "VersionInfoProductVersion={#MyAppVersion}",
        "VersionInfoProductTextVersion={#MyAppVersion}",
    ):
        assert directive in iss


def test_version_reader_returns_empty_for_missing_resource(tmp_path):
    from scripts.verify_binary_versions import read_file_version

    exe = tmp_path / "empty.exe"
    exe.write_bytes(b"MZ" + b"\x00" * 1024)
    assert read_file_version(exe) == ""


def test_version_reader_handles_non_ascii_path(tmp_path):
    from scripts.verify_binary_versions import read_file_version

    exe = tmp_path / "村务系统安装包.exe"
    exe.write_bytes(b"MZ" + b"\x00" * 1024)
    assert read_file_version(exe) == ""


def test_version_reader_script_rejects_missing_file(tmp_path):
    script = BASE / "scripts" / "verify_binary_versions.py"
    missing = tmp_path / "missing.exe"
    result = subprocess.run(
        [sys.executable, str(script), str(missing)],
        cwd=BASE,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode != 0


def test_version_reader_script_reports_missing_file_as_validation_failure(tmp_path):
    script = BASE / "scripts" / "verify_binary_versions.py"
    missing = tmp_path / "missing.exe"
    result = subprocess.run(
        [sys.executable, str(script), str(missing)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert result.returncode != 0
    assert "ModuleNotFoundError" not in result.stderr
