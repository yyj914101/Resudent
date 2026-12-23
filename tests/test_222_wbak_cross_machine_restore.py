# -*- coding: utf-8 -*-
"""Patch 222: .wbak v2 跨机恢复、key_meta.json 原子接管、旧版 SCWNBK01 兜底与 /auth/recovery 无盐恢复回归测试。"""
import io
import json
import os
import struct
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_t20_backup import _backup_dir, _make_app_t20, _make_upload, _uploads_dir
from test_t15_cascade import _admin_client


def _setup_isolated_env(tmp_path, monkeypatch):
    """隔离 DB、backups、uploads 与 key_meta.json（SHUCUN_DATA_DIR）。"""
    app = _make_app_t20(tmp_path, monkeypatch)
    data_dir = str(tmp_path / 'data_dir')
    os.makedirs(data_dir, exist_ok=True)
    monkeypatch.setenv('SHUCUN_DATA_DIR', data_dir)
    return app, os.path.join(data_dir, 'key_meta.json')


def _init_machine(password, meta_path, extra_envelope=None):
    from utils.crypto import generate_salt, key_holder, save_key_meta

    key_holder.lock()
    meta = key_holder.initialize(password, salt=generate_salt())
    if extra_envelope:
        label, env_pwd = extra_envelope
        meta = key_holder.add_passphrase_envelope(meta, env_pwd, label=label)
    save_key_meta(meta, meta_path=meta_path)
    return meta


def test_wbak_v2_header_contains_non_secret_key_meta_only(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    meta_a = _init_machine('DevSecretPass#222', meta_path)
    _make_upload(app, 'doc.txt', 'hello-v2')

    client = _admin_client(app)
    resp = client.post('/backup/api/backup').get_json()
    assert resp['success'] is True, resp
    wbak_path = os.path.join(_backup_dir(app), resp['data']['filename'])
    raw = open(wbak_path, 'rb').read()

    from utils.backup_crypto import MAGIC_V2, inspect_wbak_header
    from utils.crypto import key_holder

    assert raw[:8] == MAGIC_V2
    hdr = inspect_wbak_header(raw)
    assert hdr['format'] == 'v2'
    assert hdr['key_meta']['salt_hex'] == meta_a['salt_hex']
    assert hdr['key_meta']['iterations'] == meta_a['iterations']
    assert hdr['key_meta']['check_token'] == meta_a['check_token']
    # 严禁明文口令、明文 DEK 或明文 SQLite 出现在 .wbak 文件中
    assert b'DevSecretPass#222' not in raw
    assert key_holder.get_key_bytes() not in raw
    assert b'SQLite format 3' not in raw


def test_cross_machine_v2_restore_same_passphrase_different_salt(tmp_path, monkeypatch):
    """开发机与用户机即使设置相同启动口令，因盐不同也需凭源口令解密并同步接管 key_meta.json，恢复后密文字段立即可读。"""
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    same_pwd = 'Shucun@2026'
    plain_id = '110101199001011234'

    # 1) 模拟开发机（Machine A）写入加密居民记录并导出 .wbak v2
    meta_a = _init_machine(same_pwd, meta_path)
    from models import Resident, db
    from utils.crypto import key_holder, load_key_meta, sha256_hash

    with app.app_context():
        r = Resident(
            name='开发机加密居民',
            id_card_enc=key_holder.encrypt(plain_id),
            id_card_hash=sha256_hash(plain_id),
        )
        db.session.add(r)
        db.session.commit()
    _make_upload(app, 'from_dev.txt', 'dev-attachment-222')

    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True, r_bk
    dev_wbak_bytes = open(os.path.join(_backup_dir(app), r_bk['data']['filename']), 'rb').read()

    # 2) 模拟用户机（Machine B）：不同随机盐 + 清空业务数据
    meta_b = _init_machine(same_pwd, meta_path)
    assert meta_b['salt_hex'] != meta_a['salt_hex']
    with app.app_context():
        Resident.query.delete()
        db.session.commit()

    # 2a) 不填源口令直接上传 → 返回 NEED_SOURCE_PASSPHRASE 且消息非空可读
    r_no_pwd = client.post(
        '/backup/api/restore-upload',
        data={'file': (io.BytesIO(dev_wbak_bytes), 'dev_backup.wbak')},
        content_type='multipart/form-data',
    ).get_json()
    assert r_no_pwd['success'] is False
    assert r_no_pwd['data']['error_code'] == 'NEED_SOURCE_PASSPHRASE'
    assert r_no_pwd['msg'].strip()
    assert '恢复失败：。' not in r_no_pwd['msg']
    assert '源备份包启动口令' in r_no_pwd['msg']

    # 2b) 填错源口令 → 返回 WRONG_SOURCE_PASSPHRASE，且用户机 key_meta.json 未被污染
    r_bad_pwd = client.post(
        '/backup/api/restore-upload',
        data={
            'file': (io.BytesIO(dev_wbak_bytes), 'dev_backup.wbak'),
            'source_password': 'WrongPassword!999',
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_bad_pwd['success'] is False
    assert r_bad_pwd['data']['error_code'] == 'WRONG_SOURCE_PASSPHRASE'
    assert r_bad_pwd['msg'].strip()
    assert '恢复失败：。' not in r_bad_pwd['msg']
    assert load_key_meta(meta_path)['salt_hex'] == meta_b['salt_hex']

    # 2c) 填对源口令 → 恢复成功，自动接管 key_meta.json 并保留 pre_restore 备份，加密字段立即可解
    original_meta_bytes = open(meta_path, 'rb').read()
    r_ok = client.post(
        '/backup/api/restore-upload',
        data={
            'file': (io.BytesIO(dev_wbak_bytes), 'dev_backup.wbak'),
            'source_password': same_pwd,
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_ok['success'] is True, r_ok
    assert r_ok['data']['key_meta_adopted'] is True
    assert 'key_meta.json' in r_ok['msg']

    adopted = load_key_meta(meta_path)
    assert adopted['salt_hex'] == meta_a['salt_hex']
    assert not [
        fn for fn in os.listdir(os.path.dirname(meta_path))
        if fn.endswith('.tmp')
    ]
    pre_meta_backups = [
        fn for fn in os.listdir(_backup_dir(app))
        if fn.startswith('key_meta_pre_restore_') and fn.endswith('.json')
    ]
    assert len(pre_meta_backups) >= 1
    pre_meta_path = os.path.join(_backup_dir(app), pre_meta_backups[0])
    assert open(pre_meta_path, 'rb').read() == original_meta_bytes

    with app.app_context():
        restored_r = Resident.query.filter_by(name='开发机加密居民').first()
        assert restored_r is not None
        assert key_holder.decrypt(restored_r.id_card_enc) == plain_id

    # 2d) 模拟重启：清空内存密钥后按新 key_meta.json 重新解锁，依然能解密所有加密字段
    key_holder.lock()
    unlocked = key_holder.unlock(
        same_pwd,
        bytes.fromhex(adopted['salt_hex']),
        int(adopted['iterations']),
        check_token=adopted.get('check_token', ''),
        envelopes=adopted.get('envelopes'),
    )
    assert unlocked is True
    with app.app_context():
        restored_r = Resident.query.filter_by(name='开发机加密居民').first()
        assert key_holder.decrypt(restored_r.id_card_enc) == plain_id
    assert os.path.isfile(os.path.join(_uploads_dir(app), 'from_dev.txt'))


def test_cross_machine_v2_restore_with_envelope_passphrase(tmp_path, monkeypatch):
    """支持使用多口令信封（如备用主机独立口令）解密跨机 .wbak v2 包。"""
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    meta_a = _init_machine('PrimaryHost#1', meta_path, extra_envelope=('备用主机', 'SecondaryHost#2'))
    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True
    wbak_bytes = open(os.path.join(_backup_dir(app), r_bk['data']['filename']), 'rb').read()

    # 切换到另一台主机（不同盐）
    _init_machine('TargetHost#3', meta_path)
    r_ok = client.post(
        '/backup/api/restore-upload',
        data={
            'file': (io.BytesIO(wbak_bytes), 'env_backup.wbak'),
            'source_password': 'SecondaryHost#2',
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_ok['success'] is True, r_ok
    from utils.crypto import load_key_meta
    adopted = load_key_meta(meta_path)
    assert adopted['salt_hex'] == meta_a['salt_hex']
    assert any(e.get('label') == '备用主机' for e in (adopted.get('envelopes') or []))


def test_legacy_scwnbk01_cross_machine_restore_with_key_meta_file(tmp_path, monkeypatch):
    """旧版 SCWNBK01 .wbak 跨机恢复：无 key_meta 时明确提示 LEGACY_NEED_KEY_META；搭配上传源 key_meta.json + 源口令可完整恢复。"""
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    dev_pwd = 'LegacyDev#2026'
    plain_id = '320102198505051234'
    meta_a = _init_machine(dev_pwd, meta_path)

    from models import Resident, db
    from utils.backup_crypto import MAGIC_V1, decrypt_from_wbak
    from utils.crypto import key_holder, load_key_meta, sha256_hash

    with app.app_context():
        db.session.add(Resident(
            name='旧包加密居民',
            id_card_enc=key_holder.encrypt(plain_id),
            id_card_hash=sha256_hash(plain_id),
        ))
        db.session.commit()

    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True
    v2_bytes = open(os.path.join(_backup_dir(app), r_bk['data']['filename']), 'rb').read()
    # 构造真实的旧版 SCWNBK01 包（无包头，仅 MAGIC_V1 + 源机 DEK 密文）
    raw_zip = decrypt_from_wbak(v2_bytes)
    legacy_v1_bytes = MAGIC_V1 + key_holder.encrypt_bytes(raw_zip)

    # 切到目标机（不同盐、清空居民）
    meta_b = _init_machine('TargetMachine#999', meta_path)
    with app.app_context():
        Resident.query.delete()
        db.session.commit()

    # 1) 仅上传旧版 SCWNBK01 → 明确返回 LEGACY_NEED_KEY_META
    r_need_meta = client.post(
        '/backup/api/restore-upload',
        data={'file': (io.BytesIO(legacy_v1_bytes), 'legacy_dev.wbak')},
        content_type='multipart/form-data',
    ).get_json()
    assert r_need_meta['success'] is False
    assert r_need_meta['data']['error_code'] == 'LEGACY_NEED_KEY_META'
    assert r_need_meta['msg'].strip()
    assert '恢复失败：。' not in r_need_meta['msg']
    assert 'key_meta.json' in r_need_meta['msg']

    # 2) 上传损坏的 key_meta.json → INVALID_KEY_META
    r_bad_json = client.post(
        '/backup/api/restore-upload',
        data={
            'file': (io.BytesIO(legacy_v1_bytes), 'legacy_dev.wbak'),
            'source_password': dev_pwd,
            'key_meta_file': (io.BytesIO(b'{not-json'), 'key_meta.json'),
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_bad_json['success'] is False
    assert r_bad_json['data']['error_code'] == 'INVALID_KEY_META'
    assert r_bad_json['msg'].strip()
    assert '恢复失败：。' not in r_bad_json['msg']

    # 2b) 正确 key_meta.json + 错误源口令 → WRONG_SOURCE_PASSPHRASE，且不污染目标机
    meta_a_bytes = json.dumps(meta_a, ensure_ascii=False).encode('utf-8')
    r_bad_pwd = client.post(
        '/backup/api/restore-upload',
        data={
            'file': (io.BytesIO(legacy_v1_bytes), 'legacy_dev.wbak'),
            'source_password': 'WrongLegacyPass#999',
            'key_meta_file': (io.BytesIO(meta_a_bytes), 'key_meta.json'),
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_bad_pwd['success'] is False
    assert r_bad_pwd['data']['error_code'] == 'WRONG_SOURCE_PASSPHRASE'
    assert r_bad_pwd['msg'].strip()
    assert '恢复失败：。' not in r_bad_pwd['msg']
    assert load_key_meta(meta_path)['salt_hex'] == meta_b['salt_hex']

    # 2c) 源口令正确但与源 key_meta.json 不匹配 → 同样拒绝且不污染目标机
    meta_b_bytes = json.dumps(meta_b, ensure_ascii=False).encode('utf-8')
    r_wrong_meta = client.post(
        '/backup/api/restore-upload',
        data={
            'file': (io.BytesIO(legacy_v1_bytes), 'legacy_dev.wbak'),
            'source_password': dev_pwd,
            'key_meta_file': (io.BytesIO(meta_b_bytes), 'key_meta.json'),
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_wrong_meta['success'] is False
    assert r_wrong_meta['data']['error_code'] == 'WRONG_SOURCE_PASSPHRASE'
    assert r_wrong_meta['msg'].strip()
    assert load_key_meta(meta_path)['salt_hex'] == meta_b['salt_hex']

    # 3) 搭配源主机 key_meta.json + 源启动口令 → 完整恢复并接管 key_meta.json
    r_ok = client.post(
        '/backup/api/restore-upload',
        data={
            'file': (io.BytesIO(legacy_v1_bytes), 'legacy_dev.wbak'),
            'source_password': dev_pwd,
            'key_meta_file': (io.BytesIO(meta_a_bytes), 'key_meta.json'),
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_ok['success'] is True, r_ok
    assert r_ok['data']['key_meta_adopted'] is True
    assert load_key_meta(meta_path)['salt_hex'] == meta_a['salt_hex']
    with app.app_context():
        restored = Resident.query.filter_by(name='旧包加密居民').first()
        assert restored is not None
        assert key_holder.decrypt(restored.id_card_enc) == plain_id


def test_auth_recovery_without_key_meta_json_restores_v2_wbak(tmp_path, monkeypatch):
    """key_meta.json 完全丢失场景：/auth/recovery 应从 .wbak v2 包头恢复密钥元信息，口令错时不污染磁盘。"""
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    pwd = 'DisasterPass@2026'
    plain_id = '440101197812121234'
    meta_a = _init_machine(pwd, meta_path)

    from models import Resident, db
    from utils.crypto import key_holder, load_key_meta, sha256_hash

    with app.app_context():
        db.session.add(Resident(
            name='灾备恢复居民',
            id_card_enc=key_holder.encrypt(plain_id),
            id_card_hash=sha256_hash(plain_id),
        ))
        db.session.commit()

    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True
    wbak_path = os.path.join(_backup_dir(app), r_bk['data']['filename'])

    # 模拟灾难：删除 key_meta.json + 锁定密钥 + 删除居民
    os.remove(meta_path)
    key_holder.lock()
    with app.app_context():
        Resident.query.delete()
        db.session.commit()

    local_client = app.test_client()
    # 1) 错误口令：恢复失败且不生成虚假 key_meta.json
    r_wrong = local_client.post(
        '/auth/recovery',
        data={'password': 'WrongDisasterPass', 'wbak_path': wbak_path},
        environ_base={'REMOTE_ADDR': '127.0.0.1'},
    )
    assert r_wrong.status_code == 200
    assert not os.path.exists(meta_path)
    assert not key_holder.is_initialized
    wrong_html = r_wrong.get_data(as_text=True)
    assert '恢复失败' in wrong_html
    assert '恢复失败：。' not in wrong_html

    # 2) 正确口令：恢复 DB 并重建原始 key_meta.json
    r_right = local_client.post(
        '/auth/recovery',
        data={'password': pwd, 'wbak_path': wbak_path},
        environ_base={'REMOTE_ADDR': '127.0.0.1'},
    )
    assert r_right.status_code == 200
    assert os.path.isfile(meta_path)
    assert load_key_meta(meta_path)['salt_hex'] == meta_a['salt_hex']
    assert key_holder.is_initialized
    with app.app_context():
        restored = Resident.query.filter_by(name='灾备恢复居民').first()
        assert restored is not None
        assert key_holder.decrypt(restored.id_card_enc) == plain_id


def test_backup_ui_contract_has_source_password_and_legacy_key_meta(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    _init_machine('UiContract#222', meta_path)
    client = _admin_client(app)
    html = client.get('/backup/').get_data(as_text=True)
    assert 'id="restoreSourcePassword"' in html
    assert 'id="legacyKeyMetaDetails"' in html
    assert 'id="restoreKeyMetaFile"' in html

    js_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'static', 'js', 'pages', 'backup_list.js')
    js_text = open(js_path, encoding='utf-8').read()
    assert 'NEED_SOURCE_PASSPHRASE' in js_text
    assert 'LEGACY_NEED_KEY_META' in js_text
    assert 'WRONG_SOURCE_PASSPHRASE' in js_text
    assert 'source_password' in js_text
    assert 'key_meta_file' in js_text
    assert "restoreSourcePassword').val('')" in js_text
    assert "legacyKeyMetaDetails').prop('open', true)" in js_text


def _pack_v2_header(header_obj, payload):
    header_bytes = json.dumps(
        header_obj, ensure_ascii=False, separators=(',', ':'),
    ).encode('utf-8')
    return b'SCWNBK02' + struct.pack('>I', len(header_bytes)) + header_bytes + payload


def _make_v1_backup(v2_path, v1_path):
    from utils.backup_crypto import MAGIC_V1, decrypt_from_wbak
    from utils.crypto import key_holder

    with open(v2_path, 'rb') as f:
        raw_zip = decrypt_from_wbak(f.read())
    with open(v1_path, 'wb') as f:
        f.write(MAGIC_V1 + key_holder.encrypt_bytes(raw_zip))


def test_wbak_v2_header_rejects_unknown_and_invalid_key_meta(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    _init_machine('HeaderMeta#222', meta_path)
    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True, r_bk
    wbak_path = os.path.join(_backup_dir(app), r_bk['data']['filename'])

    from utils.backup_crypto import WbakDecryptError, inspect_wbak_header

    with open(wbak_path, 'rb') as f:
        raw = f.read()
    hdr = inspect_wbak_header(raw)
    valid_meta = hdr['key_meta']
    payload = hdr['payload']

    invalid_cases = [
        {'version': 2, 'key_meta': valid_meta, 'password': 'must-not-leak'},
        {'version': 2, 'key_meta': dict(valid_meta, password='must-not-leak')},
        {'version': 2, 'key_meta': dict(valid_meta, iterations=999)},
        {'version': 2, 'key_meta': dict(valid_meta, iterations=5_000_001)},
        {'version': 2, 'key_meta': dict(valid_meta, salt_hex='abcd')},
        {'version': 2, 'key_meta': dict(valid_meta, salt_hex='zz' * 8)},
        {'version': 2, 'key_meta': {k: v for k, v in valid_meta.items() if k != 'salt_hex'}},
        {
            'version': 2,
            'key_meta': dict(
                valid_meta,
                envelopes=[{
                    'label': 'bad',
                    'salt_hex': '00' * 16,
                    'iterations': 1000,
                    'wrapped_key': valid_meta['check_token'],
                    'unknown': 1,
                }],
            ),
        },
        {'version': 2},
    ]
    for header_obj in invalid_cases:
        with pytest.raises(WbakDecryptError) as exc:
            inspect_wbak_header(_pack_v2_header(header_obj, payload))
        assert exc.value.code == 'INVALID_KEY_META'


def test_wbak_v2_header_prefers_live_memory_meta_over_disk_copy(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    meta_a = _init_machine('MemoryMeta#222', meta_path)
    disk_meta = dict(meta_a)
    disk_meta['salt_hex'] = '11' * 16
    disk_meta['iterations'] = 1000
    disk_meta['check_token'] = ''

    from utils.backup_crypto import (
        WbakDecryptError, decrypt_from_wbak, encrypt_to_wbak, inspect_wbak_header,
    )
    from utils.crypto import key_holder, save_key_meta

    save_key_meta(disk_meta, meta_path=meta_path)
    raw = b'memory-meta-payload'
    wbak = encrypt_to_wbak(raw)
    hdr = inspect_wbak_header(wbak)
    assert hdr['key_meta']['salt_hex'] == meta_a['salt_hex']
    assert hdr['key_meta']['iterations'] == meta_a['iterations']
    assert decrypt_from_wbak(wbak) == raw

    # 内存元信息损坏时不能静默回退到可能对应另一把密钥的磁盘副本。
    key_holder._meta = {'salt_hex': 'bad'}
    with pytest.raises(WbakDecryptError) as exc:
        encrypt_to_wbak(raw)
    assert exc.value.code == 'INVALID_KEY_META'


def test_cross_machine_key_meta_takeover_failure_rolls_back_all_state(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    dev_pwd = 'RollbackDev#222'
    _init_machine(dev_pwd, meta_path)

    from models import Resident, db
    from utils import backup_crypto
    from utils.crypto import key_holder

    with app.app_context():
        Resident.query.delete()
        db.session.add(Resident(name='开发机回滚居民'))
        db.session.commit()
    _make_upload(app, 'dev.txt', 'dev-upload')

    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True, r_bk
    dev_wbak_path = os.path.join(_backup_dir(app), r_bk['data']['filename'])

    _init_machine('RollbackTarget#333', meta_path)
    with app.app_context():
        Resident.query.delete()
        db.session.add(Resident(name='目标机回滚居民'))
        db.session.commit()
    dev_upload = os.path.join(_uploads_dir(app), 'dev.txt')
    if os.path.exists(dev_upload):
        os.remove(dev_upload)
    _make_upload(app, 'target.txt', 'target-upload')

    original_meta_bytes = open(meta_path, 'rb').read()
    prev_key = key_holder.get_key_bytes()
    from routes.backup import get_db_path

    with app.app_context():
        db.session.remove()
        db.engine.dispose()

    def fail_adopt(*_args, **_kwargs):
        raise RuntimeError('simulated key_meta adopt failure')

    monkeypatch.setattr(key_holder, 'adopt_key', fail_adopt)
    with pytest.raises(RuntimeError, match='simulated key_meta adopt failure'):
        backup_crypto.restore_from_wbak(
            dev_wbak_path,
            get_db_path(),
            _uploads_dir(app),
            _backup_dir(app),
            source_password=dev_pwd,
        )

    assert key_holder.get_key_bytes() == prev_key
    assert open(meta_path, 'rb').read() == original_meta_bytes
    with app.app_context():
        assert Resident.query.filter_by(name='目标机回滚居民').first() is not None
        assert Resident.query.filter_by(name='开发机回滚居民').first() is None
    assert os.path.isfile(os.path.join(_uploads_dir(app), 'target.txt'))
    assert not os.path.exists(os.path.join(_uploads_dir(app), 'dev.txt'))


def test_auth_recovery_legacy_v1_same_machine_and_wrong_password_ignores_stale_key(
    tmp_path, monkeypatch
):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    pwd = 'RecoveryLegacy#222'
    plain_id = '370102198808081234'
    _init_machine(pwd, meta_path)

    from models import Resident, db
    from utils.crypto import key_holder, sha256_hash

    with app.app_context():
        Resident.query.delete()
        db.session.add(Resident(
            name='旧版同机恢复居民',
            id_card_enc=key_holder.encrypt(plain_id),
            id_card_hash=sha256_hash(plain_id),
        ))
        db.session.commit()

    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True, r_bk
    v2_path = os.path.join(_backup_dir(app), r_bk['data']['filename'])
    v1_path = os.path.join(_backup_dir(app), 'legacy_same_machine.wbak')
    _make_v1_backup(v2_path, v1_path)

    with app.app_context():
        Resident.query.delete()
        db.session.commit()
    assert key_holder.is_initialized

    local_client = app.test_client()
    r_wrong = local_client.post(
        '/auth/recovery',
        data={'password': 'WrongRecoveryPass#999', 'wbak_path': v1_path},
        environ_base={'REMOTE_ADDR': '127.0.0.1'},
    )
    assert r_wrong.status_code == 200
    wrong_html = r_wrong.get_data(as_text=True)
    assert '恢复失败' in wrong_html
    assert '恢复失败：。' not in wrong_html
    with app.app_context():
        assert Resident.query.count() == 0

    r_ok = local_client.post(
        '/auth/recovery',
        data={'password': pwd, 'wbak_path': v1_path},
        environ_base={'REMOTE_ADDR': '127.0.0.1'},
    )
    assert r_ok.status_code == 200
    assert '已从备份恢复' in r_ok.get_data(as_text=True)
    with app.app_context():
        restored = Resident.query.filter_by(name='旧版同机恢复居民').first()
        assert restored is not None
        assert key_holder.decrypt(restored.id_card_enc) == plain_id


def test_auth_recovery_v2_foreign_with_existing_local_meta_adopts_source_meta(
    tmp_path, monkeypatch
):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    dev_pwd = 'RecoveryDev#222'
    plain_id = '510101199101011234'
    meta_a = _init_machine(dev_pwd, meta_path)

    from models import Resident, db
    from utils.crypto import key_holder, load_key_meta, sha256_hash

    with app.app_context():
        Resident.query.delete()
        db.session.add(Resident(
            name='跨机灾备居民',
            id_card_enc=key_holder.encrypt(plain_id),
            id_card_hash=sha256_hash(plain_id),
        ))
        db.session.commit()

    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True, r_bk
    wbak_path = os.path.join(_backup_dir(app), r_bk['data']['filename'])

    meta_b = _init_machine('RecoveryTarget#333', meta_path)
    assert meta_b['salt_hex'] != meta_a['salt_hex']
    with app.app_context():
        Resident.query.delete()
        db.session.commit()

    local_client = app.test_client()
    r_ok = local_client.post(
        '/auth/recovery',
        data={'password': dev_pwd, 'wbak_path': wbak_path},
        environ_base={'REMOTE_ADDR': '127.0.0.1'},
    )
    assert r_ok.status_code == 200
    assert '已从备份恢复' in r_ok.get_data(as_text=True)
    adopted = load_key_meta(meta_path)
    assert adopted['salt_hex'] == meta_a['salt_hex']
    with app.app_context():
        restored = Resident.query.filter_by(name='跨机灾备居民').first()
        assert restored is not None
        assert key_holder.decrypt(restored.id_card_enc) == plain_id


def test_auth_recovery_missing_key_meta_legacy_v1_does_not_write_fake_salt(
    tmp_path, monkeypatch
):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    pwd = 'LegacyNoMeta#222'
    _init_machine(pwd, meta_path)
    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True, r_bk
    v2_path = os.path.join(_backup_dir(app), r_bk['data']['filename'])
    v1_path = os.path.join(_backup_dir(app), 'legacy_without_meta.wbak')
    _make_v1_backup(v2_path, v1_path)

    from models import Resident, db
    from utils.crypto import key_holder

    with app.app_context():
        Resident.query.delete()
        db.session.commit()
    os.remove(meta_path)
    key_holder.lock()

    local_client = app.test_client()
    r_legacy = local_client.post(
        '/auth/recovery',
        data={'password': pwd, 'wbak_path': v1_path},
        environ_base={'REMOTE_ADDR': '127.0.0.1'},
    )
    assert r_legacy.status_code == 200
    html = r_legacy.get_data(as_text=True)
    assert '恢复失败' in html
    assert 'key_meta.json' in html
    assert not os.path.exists(meta_path)
    assert not key_holder.is_initialized


def test_corrupted_v2_ciphertext_returns_decrypt_failed(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    pwd = 'CorruptPayload#222'
    _init_machine(pwd, meta_path)
    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True, r_bk
    wbak_path = os.path.join(_backup_dir(app), r_bk['data']['filename'])

    from utils.backup_crypto import (
        WbakDecryptError, decrypt_from_wbak, inspect_wbak_header,
    )

    raw = bytearray(open(wbak_path, 'rb').read())
    header_len = struct.unpack('>I', raw[8:12])[0]
    payload_start = 12 + header_len
    assert inspect_wbak_header(bytes(raw))['format'] == 'v2'
    raw[-1] ^= 0xFF
    with pytest.raises(WbakDecryptError) as exc:
        decrypt_from_wbak(bytes(raw), source_password=pwd)
    assert exc.value.code == 'DECRYPT_FAILED'
    assert str(exc.value).strip()
    assert payload_start > 12


def test_v2_embedded_key_meta_wins_over_invalid_uploaded_legacy_meta(
    tmp_path, monkeypatch
):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    pwd = 'V2EmbeddedWins#222'
    _init_machine(pwd, meta_path)
    client = _admin_client(app)
    r_bk = client.post('/backup/api/backup').get_json()
    assert r_bk['success'] is True, r_bk
    wbak_path = os.path.join(_backup_dir(app), r_bk['data']['filename'])

    from utils.backup_crypto import decrypt_from_wbak

    with open(wbak_path, 'rb') as f:
        raw_wbak = f.read()
    # 旧版附件即使格式非法，也不得覆盖 v2 包头内嵌的 key_meta。
    raw_zip = decrypt_from_wbak(
        raw_wbak,
        source_password=pwd,
        source_key_meta={'not': 'valid'},
    )
    assert raw_zip.startswith(b'PK')

    r_api = client.post(
        '/backup/api/restore-upload',
        data={
            'file': (io.BytesIO(raw_wbak), 'v2_backup.wbak'),
            'source_password': pwd,
            'key_meta_file': (io.BytesIO(b'{not-json'), 'key_meta.json'),
        },
        content_type='multipart/form-data',
    ).get_json()
    assert r_api['success'] is True, r_api
