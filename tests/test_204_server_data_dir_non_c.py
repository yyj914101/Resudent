#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Patch 204 回归测试：非 C 盘数据根目录、单分区回退与旧目录升级迁移。"""
import os
from pathlib import Path
import sqlite3

import pytest

import data_dir_resolver
import run_server
import sync_agent


def _touch_sqlite(db_path: Path, marker: str = "ok"):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)")
    conn.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('marker', ?)", (marker,))
    conn.commit()
    conn.close()


def _read_marker(db_path: Path) -> str:
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute("SELECT v FROM meta WHERE k='marker'").fetchone()
        return row[0] if row else ""
    finally:
        conn.close()


def test_resolve_priority_env_over_config_over_auto_detect(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "config.ini").write_text(
        "[server]\nhost = 0.0.0.0\nport = 5000\ndata_dir = E:\\FromConfig\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SHUCUN_DATA_DIR", str(tmp_path / "FromEnv"))
    result = data_dir_resolver.resolve_server_data_dir(
        app_dir=str(app_dir),
        platform_name="win32",
        drive_type_fn=lambda r: 3 if r == "D:\\" else 0,
        writable_fn=lambda r: True,
    )
    assert result == os.path.normpath(str(tmp_path / "FromEnv"))

    monkeypatch.delenv("SHUCUN_DATA_DIR", raising=False)
    result = data_dir_resolver.resolve_server_data_dir(
        app_dir=str(app_dir),
        platform_name="win32",
        drive_type_fn=lambda r: 3 if r == "D:\\" else 0,
        writable_fn=lambda r: True,
    )
    assert result == os.path.normpath("E:\\FromConfig")


def test_windows_non_c_fixed_drive_skips_cdrom_usb_and_unusable_partitions(tmp_path, monkeypatch):
    monkeypatch.delenv("SHUCUN_DATA_DIR", raising=False)
    app_dir = tmp_path / "empty_app"
    app_dir.mkdir()
    drive_types = {"D:\\": 5, "E:\\": 2, "F:\\": 3, "G:\\": 3}
    writable = {"F:\\": False, "G:\\": True}

    result = data_dir_resolver.resolve_server_data_dir(
        app_dir=str(app_dir),
        platform_name="win32",
        drive_type_fn=lambda root: drive_types.get(root, 0),
        writable_fn=lambda root: writable.get(root, False),
    )
    assert result == os.path.join("G:\\", "ShucunManagementData")


def test_non_c_drive_accepts_usable_fixed_partition():
    result = data_dir_resolver.detect_non_c_fixed_data_dir(
        drive_type_fn=lambda root: 3 if root == "D:\\" else 0,
        writable_fn=lambda root: True,
    )
    assert result == os.path.join("D:\\", "ShucunManagementData")


def test_204_server_spec_bundles_resolver_for_all_three_entries():
    spec = Path("deploy/server.spec").read_text(encoding="utf-8")
    assert spec.count('"data_dir_resolver"') == 3


def test_single_partition_pc_falls_back_to_programdata(tmp_path, monkeypatch):
    monkeypatch.delenv("SHUCUN_DATA_DIR", raising=False)
    prog_dir = tmp_path / "ProgramData"
    monkeypatch.setenv("PROGRAMDATA", str(prog_dir))
    app_dir = tmp_path / "empty_app"
    app_dir.mkdir()

    result = data_dir_resolver.resolve_server_data_dir(
        app_dir=str(app_dir),
        platform_name="win32",
        drive_type_fn=lambda root: 0,
        writable_fn=lambda root: False,
    )
    assert result == os.path.join(str(prog_dir), "ShucunManagement")


def test_run_server_load_config_preserves_data_dir(tmp_path, monkeypatch):
    cfg_file = tmp_path / "config.ini"
    cfg_file.write_text(
        "[server]\nhost = 0.0.0.0\nport = 5000\ndebug = false\n"
        "data_dir = D:\\ShucunManagementData\n"
        "[update]\nrepo = twz4532/server-setup\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(run_server, "CONFIG_FILE", str(cfg_file))
    cfg = run_server.load_config()
    assert cfg.get("server", "data_dir") == "D:\\ShucunManagementData"
    assert "data_dir = D:\\ShucunManagementData" in cfg_file.read_text(encoding="utf-8")


def test_sync_agent_and_run_server_share_installer_config(tmp_path, monkeypatch):
    monkeypatch.delenv("SHUCUN_DATA_DIR", raising=False)
    app_dir = tmp_path / "install_dir"
    app_dir.mkdir()
    target_data = tmp_path / "D_ShucunManagementData"
    (app_dir / "config.ini").write_text(
        f"[server]\nhost = 0.0.0.0\nport = 5000\ndata_dir = {target_data}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(run_server, "APP_DIR", str(app_dir))
    monkeypatch.setattr(data_dir_resolver, "get_app_dir", lambda: str(app_dir))

    assert run_server.get_user_data_dir() == os.path.normpath(str(target_data))
    assert sync_agent.get_data_dir() == os.path.normpath(str(target_data))


def test_migrate_programdata_copies_all_runtime_data_and_preserves_old(tmp_path, monkeypatch):
    prog_base = tmp_path / "ProgramData"
    local_base = tmp_path / "LocalAppData"
    monkeypatch.setenv("PROGRAMDATA", str(prog_base))
    monkeypatch.setenv("LOCALAPPDATA", str(local_base))

    legacy = prog_base / "ShucunManagement"
    _touch_sqlite(legacy / "data" / "shucun.db", marker="from_programdata")
    (legacy / "data" / "shucun.db-wal").write_bytes(b"stale-wal")
    for sub in (
        "uploads/cert",
        "backups",
        "logs",
        "temp/imports",
        "albums/civilization",
        "word_forms/templates/wf_test",
        "softtable_layouts",
    ):
        (legacy / sub).mkdir(parents=True, exist_ok=True)
    (legacy / "uploads" / "cert" / "doc.txt").write_text("attachment", encoding="utf-8")
    (legacy / "albums" / "civilization" / "folders.json").write_text("{}", encoding="utf-8")
    (legacy / "word_forms" / "templates" / "wf_test" / "schema.json").write_text("{}", encoding="utf-8")
    (legacy / "softtable_layouts" / "demo.json").write_text("{}", encoding="utf-8")
    (legacy / "secret.key").write_text("secret-123", encoding="utf-8")
    (legacy / "license.key").write_text("lic-456", encoding="utf-8")
    (legacy / "license_state.json").write_text("{}", encoding="utf-8")
    (legacy / "sync_config.ini").write_text("[sync]\nrole = primary\n", encoding="utf-8")

    target = tmp_path / "D_ShucunManagementData"
    paths = {
        "data_dir": str(target),
        "db_dir": str(target / "data"),
        "uploads": str(target / "uploads"),
        "backups": str(target / "backups"),
        "logs": str(target / "logs"),
        "temp": str(target / "temp"),
    }
    for path in paths.values():
        os.makedirs(path, exist_ok=True)

    # 新安装器已写的新 sync_config 优先保留，旧角色由安装器在静默升级时显式搬运。
    (target / "sync_config.ini").write_text(
        "[sync]\nrole = standalone\n", encoding="utf-8"
    )

    assert run_server.migrate_legacy_data_dir(paths) is True
    assert _read_marker(target / "data" / "shucun.db") == "from_programdata"
    assert not (target / "data" / "shucun.db-wal").exists()
    assert (target / "uploads" / "cert" / "doc.txt").read_text(encoding="utf-8") == "attachment"
    assert (target / "albums" / "civilization" / "folders.json").exists()
    assert (target / "word_forms" / "templates" / "wf_test" / "schema.json").exists()
    assert (target / "softtable_layouts" / "demo.json").exists()
    assert (target / "secret.key").read_text(encoding="utf-8") == "secret-123"
    assert (target / "license.key").read_text(encoding="utf-8") == "lic-456"
    assert (target / "license_state.json").exists()
    assert "role = standalone" in (target / "sync_config.ini").read_text(encoding="utf-8")
    assert (legacy / "data" / "shucun.db").exists()

    _touch_sqlite(target / "data" / "shucun.db", marker="already_live")
    assert run_server.migrate_legacy_data_dir(paths) is False
    assert _read_marker(target / "data" / "shucun.db") == "already_live"


def test_migrate_database_failure_blocks_empty_db_start(tmp_path, monkeypatch):
    prog_base = tmp_path / "ProgramData"
    monkeypatch.setenv("PROGRAMDATA", str(prog_base))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    legacy_db = prog_base / "ShucunManagement" / "data" / "shucun.db"
    _touch_sqlite(legacy_db)

    target = tmp_path / "target"
    paths = {
        "data_dir": str(target),
        "db_dir": str(target / "data"),
        "uploads": str(target / "uploads"),
        "backups": str(target / "backups"),
        "logs": str(target / "logs"),
        "temp": str(target / "temp"),
    }
    for path in paths.values():
        os.makedirs(path, exist_ok=True)

    def fail_snapshot(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(run_server, "_snapshot_legacy_database", fail_snapshot)
    with pytest.raises(RuntimeError, match="阻止使用空库启动"):
        run_server.migrate_legacy_data_dir(paths)
    assert not (target / "data" / "shucun.db").exists()


def test_system_updater_prefers_active_data_dir_sync_config(tmp_path, monkeypatch):
    import config as app_config
    from utils import system_updater

    active_dir = tmp_path / "D_ShucunManagementData"
    active_dir.mkdir()
    (active_dir / "sync_config.ini").write_text("[sync]\nrole = primary\n", encoding="utf-8")
    prog_base = tmp_path / "ProgramData"
    legacy_dir = prog_base / "ShucunManagement"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "sync_config.ini").write_text("[sync]\nrole = standby\n", encoding="utf-8")

    monkeypatch.setenv("PROGRAMDATA", str(prog_base))
    monkeypatch.setattr(app_config, "DATA_DIR", str(active_dir))
    monkeypatch.setattr(app_config, "BASE_DIR", str(tmp_path / "app"))
    cfg = system_updater.load_update_config()
    assert cfg["deploy_role"] == "primary"


def test_server_setup_iss_contains_non_c_data_dir_wizard_and_silent_compat():
    iss = Path("deploy/server_setup.iss").read_text(encoding="utf-8")
    assert "GetDriveTypeW@kernel32.dll stdcall" in iss
    assert "DetectDefaultDataDir" in iss
    assert "DataDirPage: TInputDirWizardPage" in iss
    assert "SetIniString('server', 'data_dir', DataDir, AppCfgPath)" in iss
    assert "WizardSilent()" in iss
    assert "{commonappdata}\\ShucunManagement" in iss
    assert "#ifndef MyAppVersion" in iss
    assert "OutputBaseFilename=社区综合管理系统服务端_Setup_V{#MyAppVersion}" in iss
    assert "ExistingSyncPath := LegacyDataDir + '\\sync_config.ini'" in iss
