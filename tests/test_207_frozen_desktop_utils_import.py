# -*- coding: utf-8 -*-
"""Patch 207：桌面端与局域网客户端不得因导入版本号而拉起 Flask。"""
import subprocess
import sys
from pathlib import Path


BASE = Path(__file__).resolve().parent.parent


def _run_python(code):
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=BASE,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def test_utils_version_import_does_not_load_flask():
    proc = _run_python(
        "import sys; import utils.version; "
        "assert 'flask' not in sys.modules, sorted(k for k in sys.modules if k == 'flask'); "
        "assert 'sqlalchemy' not in sys.modules"
    )
    assert proc.returncode == 0, proc.stderr


def test_desktop_and_client_imports_survive_without_flask():
    proc = _run_python(
        "import sys; sys.modules['flask'] = None; "
        "import desktop_ui, shucun_client, launcher; "
        "from utils.version import VERSION; "
        "assert VERSION == desktop_ui.VERSION == shucun_client.VERSION == launcher.VERSION"
    )
    assert proc.returncode == 0, proc.stderr


def test_legacy_utils_exports_remain_lazy_compatible():
    import utils

    assert callable(utils.login_required)
    assert callable(utils.json_response)
    assert utils.login_required is utils.__dict__["login_required"]


def test_frozen_specs_collect_utils_and_do_not_exclude_flask():
    server = (BASE / "deploy" / "server.spec").read_text(encoding="utf-8")
    client = (BASE / "deploy" / "client.spec").read_text(encoding="utf-8")

    desktop_hidden = server.split("hidden_desktop = [", 1)[1].split("]", 1)[0]
    assert '"utils.version"' in desktop_hidden
    desktop_analysis = server.split("a_desktop = Analysis(", 1)[1].split("noarchive=False", 1)[0]
    assert '"flask"' not in desktop_analysis

    client_hidden = client.split("hidden_client = [", 1)[1].split("]", 1)[0]
    assert '"utils.version"' in client_hidden
    client_analysis = client.split("a = Analysis(", 1)[1].split("noarchive=False", 1)[0]
    assert '"flask"' not in client_analysis


def test_frozen_client_stages_tcl_tk_outside_temp(monkeypatch, tmp_path):
    import shucun_client

    meipass = tmp_path / "_MEI123"
    for name in ("_tcl_data", "_tk_data", "tcl8"):
        (meipass / name).mkdir(parents=True)
    (meipass / "_tcl_data" / "init.tcl").write_text("package require Tcl", encoding="utf-8")
    (meipass / "_tk_data" / "tk.tcl").write_text("package require Tk", encoding="utf-8")

    monkeypatch.setattr(shucun_client.sys, "frozen", True, raising=False)
    monkeypatch.setattr(shucun_client.sys, "_MEIPASS", str(meipass), raising=False)
    exe = tmp_path / "app" / "ShuCunClient.exe"
    exe.parent.mkdir()
    exe.touch()
    monkeypatch.setattr(shucun_client.sys, "executable", str(exe))
    assert shucun_client.prepare_tk_runtime() is True

    runtime = tmp_path / "app" / "runtime" / "tk"
    assert (runtime / "_tcl_data" / "init.tcl").is_file()
    assert (runtime / "_tk_data" / "tk.tcl").is_file()
    assert shucun_client.os.environ["TCL_LIBRARY"] == str(runtime / "_tcl_data")
    assert shucun_client.os.environ["TK_LIBRARY"] == str(runtime / "_tk_data")
