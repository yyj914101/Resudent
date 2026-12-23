# -*- coding: utf-8 -*-
"""Patch 223: 外来上传恢复默认保留本机 users/roles，可选保留本机启动口令信封。"""
import io
import os
import sqlite3
import sys

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_t15_cascade import _admin_client
from test_t20_backup import _backup_dir, _make_app_t20, _make_upload, _uploads_dir


DEV_ADMIN_PASSWORD = 'dev-admin-test-223'
WRONG_LOCAL_PASSWORD = 'wrong-local-test-223'


def _setup_isolated_env(tmp_path, monkeypatch):
    app = _make_app_t20(tmp_path, monkeypatch)
    data_dir = str(tmp_path / 'data_dir')
    os.makedirs(data_dir, exist_ok=True)
    monkeypatch.setenv('SHUCUN_DATA_DIR', data_dir)
    return app, os.path.join(data_dir, 'key_meta.json')


def _init_machine(password, meta_path):
    from utils.crypto import generate_salt, key_holder, save_key_meta

    key_holder.lock()
    meta = key_holder.initialize(password, salt=generate_salt())
    save_key_meta(meta, meta_path=meta_path)
    return meta


def _upload_restore(client, wbak_bytes, **form):
    data = {'file': (io.BytesIO(wbak_bytes), 'foreign.wbak')}
    data.update(form)
    return client.post(
        '/backup/api/restore-upload',
        data=data,
        content_type='multipart/form-data',
    ).get_json()


def _make_source_backup(
    app, meta_path, boot_password, *, resident_name, issuer=False, upload=None
):
    from models import Resident, User, db
    from models.certificate import CertificateIssue
    from utils.crypto import key_holder, sha256_hash

    _init_machine(boot_password, meta_path)
    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
        admin.password_hash = generate_password_hash(DEV_ADMIN_PASSWORD)
        dev_user = User(
            id=99,
            username='dev_ops',
            password_hash=generate_password_hash('DevOps#223'),
            real_name='开发操作员',
            role_id=admin.role_id,
            is_active=True,
        )
        db.session.add(dev_user)
        db.session.flush()
        db.session.add(Resident(
            name=resident_name,
            id_card_enc=key_holder.encrypt('110101199102021234'),
            id_card_hash=sha256_hash('110101199102021234'),
        ))
        if issuer:
            db.session.add(CertificateIssue(
                serial_no='CERT-PATCH223-001',
                template_name='居住证明',
                subject_name=resident_name,
                issuer_id=99,
                issuer_name='开发操作员',
                status='issued',
            ))
        db.session.commit()

    if upload:
        _make_upload(app, upload[0], upload[1])
    client = _admin_client(app)
    resp = client.post('/backup/api/backup').get_json()
    assert resp['success'] is True, resp
    path = os.path.join(_backup_dir(app), resp['data']['filename'])
    with open(path, 'rb') as handle:
        return client, handle.read()


def _prepare_target_accounts(app):
    from models import Role, User, db

    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
        admin.password_hash = generate_password_hash('CustomerProd#223')
        User.query.filter(User.username != 'admin').delete()
        target_role = Role(
            name='村会计',
            description='客户自建角色',
            permissions='{"__schema_version__": 3, "resident.view": true}',
        )
        db.session.add(target_role)
        db.session.flush()
        db.session.add(User(
            username='cun_kuaiji',
            password_hash=generate_password_hash('Kuaiji#223'),
            real_name='王会计',
            role_id=target_role.id,
            is_active=True,
        ))
        db.session.commit()


def test_upload_restore_defaults_to_preserving_local_accounts_and_roles(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    dev_boot_pwd = 'DevBoot#223'
    client, wbak_bytes = _make_source_backup(
        app,
        meta_path,
        dev_boot_pwd,
        resident_name='开发机业务居民',
        issuer=True,
    )

    from models import Resident, Role, User, db
    from models.certificate import CertificateIssue
    from routes.backup import get_db_path
    from utils.crypto import derive_dek_from_meta, key_holder, load_key_meta, sha256_hash

    # 目标机：不同盐、不同管理员密码、自建角色与账号，并切换到待覆盖状态。
    _init_machine('CustomerBoot#223', meta_path)
    with app.app_context():
        CertificateIssue.query.delete()
        Resident.query.delete()
        db.session.commit()
    _prepare_target_accounts(app)
    with app.app_context():
        db.session.add(Resident(
            name='目标机恢复前居民',
            id_card_enc=key_holder.encrypt('310101198808081234'),
            id_card_hash=sha256_hash('310101198808081234'),
        ))
        db.session.commit()

    # 不传 preserve_local_accounts，验证接口默认开启。
    resp = _upload_restore(client, wbak_bytes, source_password=dev_boot_pwd)
    assert resp['success'] is True, resp
    assert resp['data']['accounts_requested'] is True
    assert resp['data']['accounts_preserved'] is True
    assert resp['data']['key_meta_adopted'] is True
    assert resp['data']['local_passphrase_preserved'] is False
    assert '已保留本机登录账号与角色' in resp['msg']
    assert 'key_meta.json' in resp['msg']

    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
        assert check_password_hash(admin.password_hash, 'CustomerProd#223')
        assert not check_password_hash(admin.password_hash, DEV_ADMIN_PASSWORD)
        assert User.query.filter_by(username='dev_ops').first() is None
        kuaiji = User.query.filter_by(username='cun_kuaiji').first()
        assert kuaiji is not None
        assert check_password_hash(kuaiji.password_hash, 'Kuaiji#223')
        target_role = Role.query.filter_by(name='村会计').first()
        assert target_role is not None and kuaiji.role_id == target_role.id

        restored = Resident.query.filter_by(name='开发机业务居民').first()
        assert restored is not None
        assert Resident.query.filter_by(name='目标机恢复前居民').first() is None
        assert key_holder.decrypt(restored.id_card_enc) == '110101199102021234'

        cert = CertificateIssue.query.filter_by(serial_no='CERT-PATCH223-001').first()
        assert cert is not None
        assert cert.issuer_id is None
        assert cert.issuer_name == '开发操作员'
        cert.status = 'voided'
        db.session.commit()

    conn = sqlite3.connect(get_db_path())
    try:
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
    finally:
        conn.close()

    adopted = load_key_meta(meta_path)
    assert derive_dek_from_meta('CustomerBoot#223', adopted) is None
    assert derive_dek_from_meta(dev_boot_pwd, adopted) is not None


def test_upload_restore_can_explicitly_overwrite_local_accounts(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    dev_boot_pwd = 'DevBoot#OptOut'
    client, wbak_bytes = _make_source_backup(
        app,
        meta_path,
        dev_boot_pwd,
        resident_name='覆盖账号测试居民',
    )

    from models import User

    _init_machine('CustomerBoot#OptOut', meta_path)
    _prepare_target_accounts(app)

    resp = _upload_restore(
        client,
        wbak_bytes,
        source_password=dev_boot_pwd,
        preserve_local_accounts='0',
    )
    assert resp['success'] is True, resp
    assert resp['data']['accounts_requested'] is False
    assert resp['data']['accounts_preserved'] is False

    with app.app_context():
        admin = User.query.filter_by(username='admin').first()
        assert check_password_hash(admin.password_hash, DEV_ADMIN_PASSWORD)
        assert not check_password_hash(admin.password_hash, 'CustomerProd#223')
        assert User.query.filter_by(username='cun_kuaiji').first() is None


def test_upload_restore_preserves_local_startup_passphrase_as_envelope(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    dev_boot_pwd = 'DevBoot#Envelope'
    customer_boot_pwd = 'CustomerBoot#Envelope'
    client, wbak_bytes = _make_source_backup(
        app,
        meta_path,
        dev_boot_pwd,
        resident_name='信封测试居民',
    )

    from models import Resident
    from utils.crypto import derive_dek_from_meta, key_holder, load_key_meta

    _init_machine(customer_boot_pwd, meta_path)
    _prepare_target_accounts(app)
    prev_key = key_holder.get_key_bytes()

    resp = _upload_restore(
        client,
        wbak_bytes,
        source_password=dev_boot_pwd,
        local_password=customer_boot_pwd,
    )
    assert resp['success'] is True, resp
    assert resp['data']['local_passphrase_preserved'] is True
    assert '保留本机原启动口令' in resp['msg']

    adopted = load_key_meta(meta_path)
    envelopes = adopted.get('envelopes') or []
    assert any(item.get('label') == '本机保留口令' for item in envelopes)
    raw_meta = open(meta_path, 'rb').read()
    assert customer_boot_pwd.encode('utf-8') not in raw_meta
    assert dev_boot_pwd.encode('utf-8') not in raw_meta
    assert derive_dek_from_meta(customer_boot_pwd, adopted) != prev_key
    assert derive_dek_from_meta(customer_boot_pwd, adopted) is not None
    assert derive_dek_from_meta(dev_boot_pwd, adopted) is not None

    key_holder.lock()
    assert key_holder.unlock(
        customer_boot_pwd,
        bytes.fromhex(adopted['salt_hex']),
        int(adopted['iterations']),
        check_token=adopted.get('check_token', ''),
        envelopes=adopted.get('envelopes'),
    ) is True
    with app.app_context():
        restored = Resident.query.filter_by(name='信封测试居民').first()
        assert restored is not None
        assert key_holder.decrypt(restored.id_card_enc) == '110101199102021234'

    key_holder.lock()
    assert key_holder.unlock(
        dev_boot_pwd,
        bytes.fromhex(adopted['salt_hex']),
        int(adopted['iterations']),
        check_token=adopted.get('check_token', ''),
        envelopes=adopted.get('envelopes'),
    ) is True


def test_upload_restore_rejects_wrong_local_passphrase_without_mutation(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    dev_boot_pwd = 'DevBoot#WrongLocal'
    client, wbak_bytes = _make_source_backup(
        app,
        meta_path,
        dev_boot_pwd,
        resident_name='不应写入的开发居民',
    )

    from models import Resident, User, db
    from utils.crypto import key_holder, load_key_meta

    _init_machine('CustomerBoot#Local', meta_path)
    _prepare_target_accounts(app)
    with app.app_context():
        Resident.query.delete()
        db.session.add(Resident(name='目标机原样居民'))
        db.session.commit()
        admin_before = User.query.filter_by(username='admin').first().password_hash

    meta_before = open(meta_path, 'rb').read()
    meta_obj_before = load_key_meta(meta_path)
    key_before = key_holder.get_key_bytes()
    resp = _upload_restore(
        client,
        wbak_bytes,
        source_password=dev_boot_pwd,
        local_password=WRONG_LOCAL_PASSWORD,
    )
    assert resp['success'] is False
    assert resp['data']['error_code'] == 'WRONG_LOCAL_PASSPHRASE'
    assert '本机原启动口令不正确' in resp['msg']
    assert open(meta_path, 'rb').read() == meta_before
    assert key_holder.get_key_bytes() == key_before
    assert load_key_meta(meta_path)['salt_hex'] == meta_obj_before['salt_hex']

    with app.app_context():
        assert Resident.query.filter_by(name='目标机原样居民').first() is not None
        assert Resident.query.filter_by(name='不应写入的开发居民').first() is None
        assert User.query.filter_by(username='admin').first().password_hash == admin_before
        assert User.query.filter_by(username='cun_kuaiji').first() is not None


def test_upload_restore_rolls_back_accounts_and_envelope_on_write_failure(tmp_path, monkeypatch):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    dev_boot_pwd = 'DevBoot#Rollback'
    customer_boot_pwd = 'CustomerBoot#Rollback'
    client, wbak_bytes = _make_source_backup(
        app,
        meta_path,
        dev_boot_pwd,
        resident_name='回滚测试开发居民',
        upload=('source-223.txt', 'source-223'),
    )

    from models import Resident, User, db
    from utils.crypto import key_holder

    _init_machine(customer_boot_pwd, meta_path)
    _prepare_target_accounts(app)
    with app.app_context():
        Resident.query.delete()
        db.session.add(Resident(name='回滚测试目标居民'))
        db.session.commit()
        admin_before = User.query.filter_by(username='admin').first().password_hash
    source_upload = os.path.join(_uploads_dir(app), 'source-223.txt')
    if os.path.exists(source_upload):
        os.remove(source_upload)
    _make_upload(app, 'target-223.txt', 'target-223')

    meta_before = open(meta_path, 'rb').read()
    key_before = key_holder.get_key_bytes()

    def fail_save(*_args, **_kwargs):
        raise RuntimeError('simulated key_meta save failure')

    monkeypatch.setattr('utils.crypto.save_key_meta', fail_save)
    resp = _upload_restore(
        client,
        wbak_bytes,
        source_password=dev_boot_pwd,
        local_password=customer_boot_pwd,
    )
    assert resp['success'] is False
    assert 'simulated key_meta save failure' in resp['msg']
    assert open(meta_path, 'rb').read() == meta_before
    assert key_holder.get_key_bytes() == key_before

    with app.app_context():
        assert Resident.query.filter_by(name='回滚测试目标居民').first() is not None
        assert Resident.query.filter_by(name='回滚测试开发居民').first() is None
        assert User.query.filter_by(username='admin').first().password_hash == admin_before
        assert User.query.filter_by(username='cun_kuaiji').first() is not None
    uploads_dir = _uploads_dir(app)
    source_upload = os.path.join(uploads_dir, 'source-223.txt')
    target_upload = os.path.join(uploads_dir, 'target-223.txt')
    assert os.path.isfile(target_upload)
    assert not os.path.exists(source_upload)


def test_backup_ui_defaults_to_preserve_accounts_and_exposes_local_passphrase(
    tmp_path, monkeypatch
):
    app, meta_path = _setup_isolated_env(tmp_path, monkeypatch)
    _init_machine('UiBoot#223', meta_path)
    client = _admin_client(app)
    html = client.get('/backup/').get_data(as_text=True)
    assert 'id="restorePreserveAccounts" checked' in html
    assert 'id="restoreLocalPassword"' in html
    assert '保留本机登录账号与角色' in html
    assert '写入 key_meta.json 信封' in html

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(
        os.path.join(root, 'static', 'js', 'pages', 'backup_list.js'),
        encoding='utf-8',
    ) as handle:
        js_text = handle.read()
    assert "fd.append('preserve_local_accounts'" in js_text
    assert "fd.append('local_password'" in js_text
    assert "code === 'WRONG_LOCAL_PASSPHRASE'" in js_text
    assert "$('#restoreLocalPassword').val('')" in js_text
