# -*- coding: utf-8 -*-
"""tests/test_196_system_updater.py — Patch 196 系统更新（Gitee 单向拉取 + 三道安全闸门 + 离线兜底）回归测试。"""
import hashlib
import importlib.util
import io
import json
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _login_admin(client):
    with client.session_transaction() as sess:
        sess['user_id'] = 1
        sess['username'] = 'admin'
        sess['role'] = 'admin'


def test_default_repo_and_version_comparison():
    from utils.system_updater import DEFAULT_UPDATE_REPO, compare_versions, parse_gitee_release_payload

    assert DEFAULT_UPDATE_REPO == 'twz4532/server-setup'
    assert compare_versions('2.46.0', '2.45.3') == 1
    assert compare_versions('v2.45.3', '2.45.3') == 0
    assert compare_versions('2.45.2', '2.45.3') == -1

    fake_sha = 'a' * 64
    release = {
        'tag_name': 'v2.46.0',
        'name': 'v2.46.0 民生办事指南与党员发展Word专区',
        'created_at': '2026-12-15T12:00:00+08:00',
        'body': f'1. 新增民生保障办事指南中心\n2. 新增党员发展Word模板\nSHA256: {fake_sha}',
        'assets': [
            {
                'name': '村务系统服务端_Setup.exe',
                'size': 62914560,
                'browser_download_url': 'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/setup.exe',
            }
        ],
    }
    parsed = parse_gitee_release_payload(release)
    assert parsed['has_update'] is True
    assert parsed['latest_version'] == '2.46.0'
    assert parsed['sha256'] == fake_sha
    assert parsed['filename'] == '村务系统服务端_Setup.exe'
    assert len(parsed['changelog']) == 2
    assert parsed['security_ready'] is True


def test_verify_installer_gates_mz_and_sha256(tmp_path):
    from utils.system_updater import verify_windows_installer

    # Gate 1: reject Gitee login HTML masquerading as .exe
    html_file = tmp_path / 'fake_setup.exe'
    html_file.write_bytes(b'<!DOCTYPE html><html><body>Gitee Login</body></html>' + b' ' * 100)
    with pytest.raises(ValueError, match='非 Windows 可执行程序'):
        verify_windows_installer(str(html_file))

    # Gate 2: valid MZ header + SHA256 check
    valid_bytes = b'MZ' + b'\x90' * 2048
    expected_sha = hashlib.sha256(valid_bytes).hexdigest()
    good_file = tmp_path / 'real_setup.exe'
    good_file.write_bytes(valid_bytes)

    meta = verify_windows_installer(str(good_file), expected_sha256=expected_sha)
    assert meta['sha256'] == expected_sha
    assert meta['size_bytes'] == len(valid_bytes)

    with pytest.raises(ValueError, match='SHA256 校验不匹配'):
        verify_windows_installer(str(good_file), expected_sha256='0' * 64)

    with pytest.raises(ValueError, match='缺少有效的 SHA256'):
        verify_windows_installer(str(good_file))

    with pytest.raises(ValueError, match='大小校验不匹配'):
        verify_windows_installer(
            str(good_file),
            expected_sha256=expected_sha,
            expected_size_bytes=len(valid_bytes) + 1,
        )


def test_manifest_channel_and_security_fields_are_enforced():
    from utils.system_updater import parse_gitee_release_payload

    valid = {
        'version': '2.46.0',
        'channel': 'beta',
        'download_url': 'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/setup.exe',
        'sha256': 'a' * 64,
        'size_bytes': 1024,
        'changelog': ['beta 测试版本'],
    }
    mismatch = parse_gitee_release_payload({}, channel='stable', manifest_override=valid)
    assert mismatch['channel'] == 'beta'
    assert mismatch['channel_match'] is False
    assert mismatch['has_update'] is False
    assert mismatch['security_ready'] is True

    missing_hash = dict(valid, channel='stable', sha256='')
    blocked = parse_gitee_release_payload({}, channel='stable', manifest_override=missing_hash)
    assert blocked['has_update'] is True
    assert blocked['security_ready'] is False
    assert 'SHA256' in blocked['security_error']

    missing_channel = dict(valid, sha256='a' * 64)
    missing_channel.pop('channel')
    blocked_channel = parse_gitee_release_payload(
        {}, channel='stable', manifest_override=missing_channel
    )
    assert blocked_channel['security_ready'] is False
    assert 'channel' in blocked_channel['security_error']

    non_gitee = dict(valid, channel='stable', download_url='http://127.0.0.1/setup.exe')
    blocked_url = parse_gitee_release_payload({}, channel='stable', manifest_override=non_gitee)
    assert blocked_url['security_ready'] is False
    assert 'Gitee HTTPS' in blocked_url['security_error']


def test_check_gitee_latest_uses_readonly_token_for_latest_json(monkeypatch):
    from utils import system_updater as su

    calls = []
    release = {
        'tag_name': 'v2.46.0',
        'name': 'v2.46.0',
        'body': '',
        'assets': [
            {
                'name': 'latest.json',
                'browser_download_url': 'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/latest.json',
            }
        ],
    }
    manifest = {
        'version': '2.46.0',
        'channel': 'stable',
        'download_url': 'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/村务系统服务端_Setup.exe',
        'sha256': 'c' * 64,
        'size_bytes': 2048,
        'changelog': ['系统更新'],
    }

    def fake_get(url, timeout=15, token=''):
        calls.append((url, token))
        if url.endswith('/latest.json'):
            return manifest
        return release

    monkeypatch.setattr(su, '_http_get_json', fake_get)
    info = su.check_gitee_latest({
        'repo': 'twz4532/server-setup',
        'channel': 'stable',
        'token': 'readonly-token',
        'manifest_url': '',
        'deploy_role': 'primary',
    })
    assert info['has_update'] is True
    assert info['security_ready'] is True
    assert info['deploy_role'] == 'primary'
    assert 'access_token=readonly-token' in calls[0][0]
    assert calls[1][1] == 'readonly-token'


def test_check_gitee_latest_requires_release_latest_json(monkeypatch):
    from utils import system_updater as su

    release = {
        'tag_name': 'v2.46.0',
        'name': 'v2.46.0',
        'body': 'SHA256: ' + ('d' * 64),
        'assets': [
            {
                'name': '村务系统服务端_Setup.exe',
                'size': 2048,
                'browser_download_url': 'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/setup.exe',
            }
        ],
    }
    monkeypatch.setattr(su, '_http_get_json', lambda *a, **k: release)
    info = su.check_gitee_latest({
        'repo': 'twz4532/server-setup',
        'channel': 'stable',
        'token': '',
        'manifest_url': '',
        'deploy_role': 'standalone',
    })
    assert info['has_update'] is True
    assert info['security_ready'] is False
    assert 'latest.json' in info['manifest_error']


def test_download_installer_rejects_non_gitee_and_missing_hash(tmp_path):
    from utils.system_updater import download_installer

    with pytest.raises(ValueError, match='Gitee HTTPS'):
        download_installer('http://127.0.0.1/setup.exe', str(tmp_path), 'setup.exe', expected_sha256='a' * 64)
    with pytest.raises(ValueError, match='缺少有效的 SHA256'):
        download_installer(
            'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/setup.exe',
            str(tmp_path),
            'setup.exe',
        )


def test_update_http_is_gitee_only_get_without_request_body(monkeypatch):
    from utils import system_updater as su

    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self, size=-1):
            return b'{"version":"2.46.0"}'

    def fake_open(req, timeout):
        captured['method'] = req.get_method()
        captured['body'] = req.data
        captured['timeout'] = timeout
        return FakeResponse()

    monkeypatch.setattr(su, '_open_gitee_request', fake_open)
    assert su._http_get_json(
        'https://gitee.com/twz4532/server-setup/raw/master/latest.json',
        token='readonly-token',
        timeout=7,
    ) == {'version': '2.46.0'}
    assert captured == {'method': 'GET', 'body': None, 'timeout': 7}

    called = []
    monkeypatch.setattr(su, '_open_gitee_request', lambda *a, **k: called.append(1))
    with pytest.raises(ValueError, match='Gitee HTTPS'):
        su._http_get_json('https://updates.example.com/latest.json')
    assert called == []


def test_update_redirects_cannot_escape_gitee():
    from utils import system_updater as su

    assert su._validate_gitee_redirect(
        'https://gitee.com/twz4532/server-setup/releases/latest',
        '/twz4532/server-setup/raw/master/latest.json',
    ) == 'https://gitee.com/twz4532/server-setup/raw/master/latest.json'
    with pytest.raises(ValueError, match='非 Gitee'):
        su._validate_gitee_redirect(
            'https://gitee.com/twz4532/server-setup/releases/latest',
            'https://updates.example.com/latest.json',
        )


def test_download_installer_is_gitee_get_without_request_body(monkeypatch, tmp_path):
    from utils import system_updater as su

    payload = b'MZ' + b'\x90' * 512
    expected_sha = hashlib.sha256(payload).hexdigest()
    captured = {}

    class FakeResponse:
        headers = {
            'Content-Type': 'application/octet-stream',
            'Content-Length': str(len(payload)),
        }

        def __init__(self):
            self._stream = io.BytesIO(payload)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self, size=-1):
            return self._stream.read(size)

    def fake_open(req, timeout):
        captured['method'] = req.get_method()
        captured['body'] = req.data
        return FakeResponse()

    monkeypatch.setattr(su, '_open_gitee_request', fake_open)
    result = su.download_installer(
        'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/setup.exe',
        str(tmp_path),
        'setup.exe',
        expected_sha256=expected_sha,
        expected_size_bytes=len(payload),
    )
    assert captured == {'method': 'GET', 'body': None}
    assert result['sha256'] == expected_sha
    assert result['size_bytes'] == len(payload)
    assert result['filename'] == 'setup.exe'


def test_silent_upgrade_does_not_reenable_firewall_task(tmp_path):
    from utils.system_updater import launch_silent_installer

    installer = tmp_path / 'ServerSetup.exe'
    installer.write_bytes(b'MZ')
    launched = launch_silent_installer(str(installer), dry_run=True)
    assert '/MERGETASKS=!firewall' in launched['cmd']


def test_prepare_gitee_release_generates_complete_manifest(tmp_path, monkeypatch):
    script_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        'scripts', 'prepare_gitee_release.py',
    )
    spec = importlib.util.spec_from_file_location('prepare_gitee_release', script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    installer = tmp_path / '村务系统服务端_Setup.exe'
    installer.write_bytes(b'MZ' + b'\x00' * 128)
    monkeypatch.setattr(sys, 'argv', [
        'prepare_gitee_release.py',
        '--version', '2.46.0',
        '--tag', 'release-2.46.0',
        '--installer', str(installer),
        '--note', '系统更新',
    ])
    mod.main()

    manifest = json.loads((tmp_path / 'latest.json').read_text(encoding='utf-8'))
    assert manifest['version'] == '2.46.0'
    assert manifest['channel'] == 'stable'
    assert manifest['size_bytes'] == installer.stat().st_size
    assert len(manifest['sha256']) == 64
    assert '/releases/download/release-2.46.0/' in manifest['download_url']


def test_hot_backup_sqlite_wal_safe(tmp_path):
    from utils.system_updater import hot_backup_sqlite, list_pre_upgrade_backups

    db_path = tmp_path / 'shucun.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute('PRAGMA journal_mode=WAL;')
    conn.execute('CREATE TABLE demo (id INTEGER PRIMARY KEY, name TEXT)')
    conn.execute("INSERT INTO demo (name) VALUES ('社区居民张三')")
    conn.commit()
    conn.close()

    backup_dir = tmp_path / 'backups'
    bk = hot_backup_sqlite(str(db_path), str(backup_dir), old_ver='2.45.3', new_ver='2.46.0')
    assert bk['filename'].startswith('pre_upgrade_v2.45.3_to_v2.46.0_')
    assert bk['size_bytes'] > 0

    # Verify backed-up database actually contains committed WAL row
    bconn = sqlite3.connect(bk['path'])
    rows = bconn.execute('SELECT name FROM demo').fetchall()
    bconn.close()
    assert rows == [('社区居民张三',)]

    listed = list_pre_upgrade_backups(str(backup_dir))
    assert len(listed) == 1
    assert listed[0]['filename'] == bk['filename']


def test_settings_update_page_and_offline_apply_dry_run(isolated_app_factory, tmp_path, monkeypatch):
    import config

    db_path = tmp_path / 'shucun.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute('CREATE TABLE ping (id INTEGER PRIMARY KEY)')
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, 'DB_PATH', str(db_path))
    monkeypatch.setattr(config, 'BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))

    app = isolated_app_factory({'SHUCUN_LAN_AUTHORIZED': '1'})
    client = app.test_client()
    _login_admin(client)

    # 1. Settings center includes 系统更新 card
    hub = client.get('/settings/center')
    assert hub.status_code == 200
    assert '/settings/system-update' in hub.get_data(as_text=True)

    # 2. System update page renders 200 with twz4532/server-setup default repo
    page = client.get('/settings/system-update')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'twz4532/server-setup' in html
    assert 'suOfflineForm' in html

    # 3. Version probe endpoint works
    ver = client.get('/settings/api/update/version').get_json()
    assert ver['success'] is True
    assert ver['data']['status'] == 'ok'

    # 4. Offline apply rejects non-MZ file
    bad = client.post(
        '/settings/api/update/apply-offline',
        data={'file': (io.BytesIO(b'<html>not an exe</html>' * 10), 'bad.exe'), 'dry_run': '1'},
        content_type='multipart/form-data',
    ).get_json()
    assert bad['success'] is False
    assert '非 Windows 可执行程序' in bad['msg']

    no_hash_bytes = b'MZ' + b'\x01' * 1024
    no_hash = client.post(
        '/settings/api/update/apply-offline',
        data={
            'file': (io.BytesIO(no_hash_bytes), '村务系统服务端_Setup.exe'),
            'dry_run': '1',
        },
        content_type='multipart/form-data',
    ).get_json()
    assert no_hash['success'] is False
    assert 'SHA256' in no_hash['msg']

    # 5. Offline apply succeeds with valid MZ + matching SHA256 + hot backup (dry_run=1)
    good_bytes = b'MZ' + b'\x00' * 1024
    good_sha = hashlib.sha256(good_bytes).hexdigest()
    ok = client.post(
        '/settings/api/update/apply-offline',
        data={
            'file': (io.BytesIO(good_bytes), '村务系统服务端_Setup.exe'),
            'sha256': good_sha,
            'dry_run': '1',
        },
        content_type='multipart/form-data',
    ).get_json()
    assert ok['success'] is True
    assert ok['data']['sha256'] == good_sha
    assert ok['data']['backup_filename'].startswith('pre_upgrade_')


def test_online_apply_uses_server_manifest_not_client_payload(isolated_app_factory, tmp_path, monkeypatch):
    import config
    from utils import system_updater as su

    db_path = tmp_path / 'shucun.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute('CREATE TABLE ping (id INTEGER PRIMARY KEY)')
    conn.commit()
    conn.close()

    monkeypatch.setattr(config, 'DB_PATH', str(db_path))
    monkeypatch.setattr(config, 'BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))

    trusted_manifest = {
        'latest_version': '2.46.0',
        'has_update': True,
        'security_ready': True,
        'download_url': 'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/trusted.exe',
        'filename': 'trusted.exe',
        'sha256': 'b' * 64,
        'size_bytes': 2048,
    }
    download_calls = []

    monkeypatch.setattr(su, 'check_gitee_latest', lambda cfg=None: trusted_manifest)

    def fake_download(url, dest_dir, filename, expected_sha256='', token='', timeout=180, expected_size_bytes=None):
        download_calls.append({
            'url': url,
            'filename': filename,
            'sha256': expected_sha256,
            'size_bytes': expected_size_bytes,
        })
        return {'path': str(tmp_path / 'trusted.exe'), 'sha256': expected_sha256, 'filename': filename}

    monkeypatch.setattr(su, 'download_installer', fake_download)
    monkeypatch.setattr(su, 'hot_backup_sqlite', lambda *a, **k: {'filename': 'pre_upgrade_test.db'})
    monkeypatch.setattr(
        su, 'launch_silent_installer',
        lambda path, dry_run=False, **kwargs: {'launched': True},
    )

    app = isolated_app_factory({'SHUCUN_LAN_AUTHORIZED': '1'})
    client = app.test_client()
    _login_admin(client)
    res = client.post('/settings/api/update/apply-online', json={
        'download_url': 'https://evil.example/setup.exe',
        'sha256': '',
        'target_version': '2.46.0',
    }).get_json()
    assert res['success'] is True
    assert download_calls == [{
        'url': trusted_manifest['download_url'],
        'filename': 'trusted.exe',
        'sha256': 'b' * 64,
        'size_bytes': 2048,
    }]
    assert res['data']['boot_id']


def test_online_apply_cleans_downloaded_installer_on_dry_run_and_failure(
    isolated_app_factory, tmp_path, monkeypatch
):
    import config
    from utils import system_updater as su

    monkeypatch.setattr(config, 'DB_PATH', str(tmp_path / 'shucun.db'))
    monkeypatch.setattr(config, 'BACKUP_DIR', str(tmp_path / 'backups'))
    monkeypatch.setattr(config, 'TEMP_DIR', str(tmp_path / 'temp'))

    trusted_manifest = {
        'latest_version': '2.46.0',
        'has_update': True,
        'security_ready': True,
        'download_url': 'https://gitee.com/twz4532/server-setup/releases/download/v2.46.0/trusted.exe',
        'filename': 'trusted.exe',
        'sha256': 'b' * 64,
        'size_bytes': 2048,
        'deploy_role': 'standalone',
    }
    downloaded = tmp_path / 'trusted.exe'

    monkeypatch.setattr(su, 'check_gitee_latest', lambda cfg=None: trusted_manifest)
    monkeypatch.setattr(
        su,
        'download_installer',
        lambda *a, **k: {'path': str(downloaded), 'sha256': 'b' * 64, 'filename': 'trusted.exe'},
    )
    monkeypatch.setattr(su, 'hot_backup_sqlite', lambda *a, **k: {'filename': 'pre_upgrade_test.db'})
    monkeypatch.setattr(
        su,
        'launch_silent_installer',
        lambda path, dry_run=False, **kwargs: {'launched': False, 'dry_run': True},
    )

    app = isolated_app_factory({'SHUCUN_LAN_AUTHORIZED': '1'})
    client = app.test_client()
    _login_admin(client)

    downloaded.write_bytes(b'MZ' + b'\x00' * 1024)
    dry = client.post('/settings/api/update/apply-online', json={
        'target_version': '2.46.0',
        'dry_run': True,
    }).get_json()
    assert dry['success'] is True
    assert not downloaded.exists()

    downloaded.write_bytes(b'MZ' + b'\x00' * 1024)

    def fail_backup(*a, **k):
        raise ValueError('升级前数据库热备校验失败，已中止升级')

    monkeypatch.setattr(su, 'hot_backup_sqlite', fail_backup)
    failed = client.post('/settings/api/update/apply-online', json={
        'target_version': '2.46.0',
    }).get_json()
    assert failed['success'] is False
    assert '热备校验失败' in failed['msg']
    assert not downloaded.exists()


def test_run_server_preserves_update_config_section(tmp_path, monkeypatch):
    import run_server
    from configparser import ConfigParser

    cfg_path = tmp_path / 'config.ini'
    cfg_path.write_text(
        '[server]\nhost = 0.0.0.0\nport = 5000\ndebug = false\n\n'
        '[update]\nrepo = twz4532/server-setup\nchannel = beta\n'
        'token = readonly-token\nmanifest_url = https://gitee.com/twz4532/server-setup/raw/master/latest.json\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(run_server, 'CONFIG_FILE', str(cfg_path))
    run_server.load_config()

    cp = ConfigParser()
    cp.read(str(cfg_path), encoding='utf-8')
    assert cp.get('update', 'repo') == 'twz4532/server-setup'
    assert cp.get('update', 'channel') == 'beta'
    assert cp.get('update', 'token') == 'readonly-token'
    assert cp.get('update', 'manifest_url').startswith('https://gitee.com/')


def test_server_setup_iss_preserves_sync_config_on_silent_upgrade():
    iss_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        'deploy', 'server_setup.iss',
    )
    txt = open(iss_path, encoding='utf-8').read()
    assert 'if CurStep = ssInstall then' in txt
    assert 'net.exe' in txt and 'stop ShuCunManagementService /y' in txt
    assert 'if WizardSilent() and FileExists(ExistingSyncPath) then' in txt
    assert "ExistingSyncPath := LegacyDataDir + '\\sync_config.ini'" in txt
    assert "if ExistingRole = 'secondary' then" in txt
    assert 'PeerIpEffective := ExistingPeer;' in txt
    assert 'if IsDualEffective and (PeerIpEffective <> \'\') then' in txt
    assert "if WizardIsTaskSelected('firewall') then" in txt
    assert "WizardIsTaskSelected('firewall') or WizardSilent()" not in txt


def test_update_frontend_requires_hash_and_never_false_reports_timeout():
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(base, 'static', 'js', 'pages', 'system_update.js'), encoding='utf-8').read()
    html = open(os.path.join(base, 'templates', 'settings', 'system_update.html'), encoding='utf-8').read()
    assert 'MAX_POLL_ATTEMPTS = 100' in js
    assert "finishPolling(false" in js
    assert "catch(function () {\n                    nextAttempt();" in js
    assert 'attempts >= 10' not in js
    assert "cache: 'no-store'" in js
    assert "sha256: latestInfo.sha256" not in js
    assert '/^[0-9a-fA-F]{64}$/.test(shaValue)' in js
    assert 'id="suOfflineSha256"' in html and 'required pattern="[0-9a-fA-F]{64}"' in html
    assert 'display:none;margin-top:12px;padding-top:12px;border-top:1px solid var(--c-line-2);display:flex' not in html
    assert '不新开入站端口' in html
    assert '不上传居民或业务数据' in html
    assert '不开放入站端口' not in html
