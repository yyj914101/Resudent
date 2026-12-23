# -*- coding: utf-8 -*-
"""tests/test_239_install_startup_wins.py — Patch 239 安装/启动 quick wins 守卫。"""
import builtins
import os
import types
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def test_server_iss_fast_compression_sc_register_and_unchecked_verify():
    iss = (ROOT / 'deploy' / 'server_setup.iss').read_text(encoding='utf-8')
    assert 'Compression=lzma2/fast' in iss
    assert 'SolidCompression=no' in iss
    assert 'Compression=lzma2/max' not in iss
    # 安装阶段优先 sc create/config 直接注册，保留旧 --startup 回退兼容既有契约
    assert "sc.exe" in iss and "create ShuCunManagementService binPath=" in iss
    assert "config ShuCunManagementService binPath=" in iss
    assert "--startup manual install" in iss and "--startup auto install" in iss
    assert "ServiceStart := 'demand'" in iss and "ServiceStart := 'auto'" in iss
    # 核验 bat 不再默认勾选
    run_line = [ln for ln in iss.splitlines() if 'verify_server_deploy.bat' in ln and ln.strip().startswith('Filename:')][0]
    assert 'unchecked' in run_line
    assert 'postinstall' in run_line and 'skipifsilent' in run_line


def test_load_config_skips_rewrite_when_unchanged(tmp_path, monkeypatch):
    import run_server
    cfg = tmp_path / 'config.ini'
    cfg.write_text(
        '[server]\nhost = 0.0.0.0\nport = 5000\ndebug = false\n'
        'data_dir = D:\\ShucunManagementData\n'
        '[update]\nrepo = twz4532/server-setup\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(run_server, 'CONFIG_FILE', str(cfg))
    real_open = builtins.open
    writes = []
    def spy_open(file, mode='r', *args, **kwargs):
        if 'w' in str(mode):
            writes.append(str(file))
        return real_open(file, mode, *args, **kwargs)
    monkeypatch.setattr(run_server, 'open', spy_open, raising=False)
    first = run_server.load_config()
    assert first.get('server', 'data_dir') == 'D:\\ShucunManagementData'
    writes_after_first = len(writes)
    second = run_server.load_config()
    assert second.get('server', 'data_dir') == 'D:\\ShucunManagementData'
    assert len(writes) == writes_after_first, '配置内容未变时不应重写 config.ini'
    # 变更数据目录 → 再次调用必须回写
    cfg.write_text(cfg.read_text(encoding='utf-8') + '', encoding='utf-8')
    with real_open(cfg, 'w', encoding='utf-8') as f:
        f.write(cfg.read_text(encoding='utf-8') if False else
                '[server]\nhost = 0.0.0.0\nport = 5000\ndebug = false\n')
    run_server.load_config()
    assert len(writes) > writes_after_first


def test_has_webview2_checks_registry_before_importing_webview(monkeypatch):
    import desktop_ui
    monkeypatch.setattr(desktop_ui, 'os', types.SimpleNamespace(name='nt', environ={}))
    monkeypatch.setattr(desktop_ui, '_windows_webview2_runtime_present', lambda: False)

    real_import = builtins.__import__
    def guarded_import(name, *args, **kwargs):
        if name == 'webview':
            raise AssertionError('无 WebView2 Runtime 时不应导入 webview')
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', guarded_import)
    assert desktop_ui.has_webview2_runtime() is False


def test_has_webview2_true_when_registry_and_module_present(monkeypatch):
    import sys
    import desktop_ui
    monkeypatch.setattr(desktop_ui, 'os', types.SimpleNamespace(name='nt', environ={}))
    monkeypatch.setattr(desktop_ui, '_windows_webview2_runtime_present', lambda: True)
    monkeypatch.setitem(sys.modules, 'webview', types.SimpleNamespace())
    assert desktop_ui.has_webview2_runtime() is True


def test_startup_stage_logs_write_to_override_path(tmp_path, monkeypatch):
    import run_server
    import shucun_client
    srv_log = tmp_path / 'server_startup.log'
    cli_log = tmp_path / 'client_startup.log'
    monkeypatch.setenv('SHUCUN_SERVER_START_LOG', str(srv_log))
    monkeypatch.setenv('SHUCUN_CLIENT_LOG_PATH', str(cli_log))
    run_server._log_startup('test_server_stage', 'detail=1', elapsed=1.25)
    shucun_client._log_client_startup('test_client_stage', 'detail=2', elapsed=0.5)
    st = srv_log.read_text(encoding='utf-8')
    ct = cli_log.read_text(encoding='utf-8')
    assert 'test_server_stage' in st and 'elapsed=1.25s' in st
    assert 'test_client_stage' in ct and 'elapsed=0.50s' in ct
    # 源码中埋点阶段存在（供现场排查对照）
    srv_src = (ROOT / 'run_server.py').read_text(encoding='utf-8')
    cli_src = (ROOT / 'shucun_client.py').read_text(encoding='utf-8')
    for stage in ('server_begin', 'config_loaded', 'env_ready', 'app_created', 'waitress_listen'):
        assert stage in srv_src
    for stage in ('client_begin', 'webview2_check', 'webview_start', 'tk_fallback'):
        assert stage in cli_src
