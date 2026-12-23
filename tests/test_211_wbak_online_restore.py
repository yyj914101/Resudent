"""211：Windows 活库在线恢复与附件一致性回归。"""
import hashlib
import io
import json
import os
import sqlite3
import threading
import zipfile

import pytest

from utils import backup_crypto
from utils.crypto import generate_salt, key_holder


@pytest.fixture(autouse=True)
def _unlock_backup_key():
    key_holder.lock()
    key_holder.initialize('测试口令123', salt=generate_salt())
    yield
    key_holder.lock()


def _make_db(db_path):
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT)')
    conn.execute("INSERT INTO items(name) VALUES ('A')")
    conn.commit()
    return conn


def _append_marker(db_path, marker):
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute('INSERT INTO items(name) VALUES (?)', (marker,))
    conn.commit()
    return conn


def _names(db_path):
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        return [row[0] for row in conn.execute('SELECT name FROM items ORDER BY id')]
    finally:
        conn.close()


def _write_file(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(content)


def _rebuild_wbak(source_path, target_path, mutate_files, mutate_meta=None):
    with open(source_path, 'rb') as f:
        raw = backup_crypto.decrypt_from_wbak(f.read())
    with zipfile.ZipFile(io.BytesIO(raw), 'r') as zf:
        files = {name: zf.read(name) for name in zf.namelist()}
    mutate_files(files)
    if mutate_meta:
        meta = json.loads(files['meta.json'].decode('utf-8'))
        mutate_meta(meta)
        files['meta.json'] = json.dumps(meta, ensure_ascii=False).encode('utf-8')
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    with open(target_path, 'wb') as f:
        f.write(backup_crypto.encrypt_to_wbak(out.getvalue()))


def test_restore_online_with_open_connection_and_wal_snapshot(tmp_path):
    db_path = str(tmp_path / 'data' / 'shucun.db')
    uploads_dir = str(tmp_path / 'uploads')
    backup_dir = str(tmp_path / 'backups')
    os.makedirs(os.path.dirname(db_path))
    conn = _make_db(db_path)
    try:
        wbak_path, _meta = backup_crypto.create_wbak(db_path, uploads_dir, backup_dir)

        live_conn = _append_marker(db_path, 'B')
        try:
            assert os.path.getsize(db_path + '-wal') > 0
            stale = db_path + '.restore.tmp'
            _write_file(stale, b'stale')

            backup_crypto.restore_from_wbak(wbak_path, db_path, uploads_dir, backup_dir)

            assert not os.path.exists(stale)
        finally:
            live_conn.close()

        assert _names(db_path) == ['A']
        check = sqlite3.connect(db_path, timeout=30)
        try:
            assert check.execute('PRAGMA quick_check').fetchone()[0].lower() == 'ok'
        finally:
            check.close()

        pre_restore = [
            name for name in os.listdir(backup_dir)
            if name.startswith('pre_restore_') and name.endswith('.db')
        ]
        assert len(pre_restore) == 1
        assert _names(os.path.join(backup_dir, pre_restore[0])) == ['A', 'B']
    finally:
        conn.close()


def test_create_wbak_includes_uncheckpointed_wal_rows(tmp_path):
    db_path = str(tmp_path / 'data' / 'shucun.db')
    uploads_dir = str(tmp_path / 'uploads')
    backup_dir = str(tmp_path / 'backups')
    os.makedirs(os.path.dirname(db_path))
    conn = _make_db(db_path)
    try:
        conn.close()
        conn = sqlite3.connect(db_path, timeout=30)
        live_conn = _append_marker(db_path, 'WAL_ONLY')
        try:
            assert os.path.getsize(db_path + '-wal') > 0
            wbak_path, _meta = backup_crypto.create_wbak(
                db_path, uploads_dir, backup_dir)
        finally:
            live_conn.close()

        _meta, db_bytes, _uploads = backup_crypto.extract_wbak(
            wbak_path, str(tmp_path / 'extract'))
        restored_db = str(tmp_path / 'restored.db')
        _write_file(restored_db, db_bytes)
        assert _names(restored_db) == ['A', 'WAL_ONLY']
    finally:
        conn.close()


def test_restore_replaces_uploads_and_clears_stale_files(tmp_path):
    db_path = str(tmp_path / 'data' / 'shucun.db')
    uploads_dir = str(tmp_path / 'uploads')
    backup_dir = str(tmp_path / 'backups')
    os.makedirs(os.path.dirname(db_path))
    conn = _make_db(db_path)
    conn.close()
    _write_file(os.path.join(uploads_dir, 'nested', 'keep.txt'), b'backup')
    wbak_path, _meta = backup_crypto.create_wbak(db_path, uploads_dir, backup_dir)

    _write_file(os.path.join(uploads_dir, 'stale.txt'), b'stale')
    _write_file(os.path.join(uploads_dir, 'nested', 'keep.txt'), b'changed')
    backup_crypto.restore_from_wbak(wbak_path, db_path, uploads_dir, backup_dir)

    assert not os.path.exists(os.path.join(uploads_dir, 'stale.txt'))
    with open(os.path.join(uploads_dir, 'nested', 'keep.txt'), 'rb') as f:
        assert f.read() == b'backup'

    empty_dir = str(tmp_path / 'empty_uploads')
    os.makedirs(empty_dir)
    empty_wbak, _meta = backup_crypto.create_wbak(db_path, empty_dir, backup_dir)
    backup_crypto.restore_from_wbak(empty_wbak, db_path, uploads_dir, backup_dir)

    live_files = []
    for root, _dirs, files in os.walk(uploads_dir):
        for fn in files:
            live_files.append(os.path.relpath(os.path.join(root, fn), uploads_dir))
    assert live_files == []


def test_uploads_fallback_when_directory_rename_is_denied(tmp_path, monkeypatch):
    db_path = str(tmp_path / 'data' / 'shucun.db')
    uploads_dir = str(tmp_path / 'uploads')
    backup_dir = str(tmp_path / 'backups')
    os.makedirs(os.path.dirname(db_path))
    conn = _make_db(db_path)
    conn.close()
    _write_file(os.path.join(uploads_dir, 'keep.txt'), b'backup')
    wbak_path, _meta = backup_crypto.create_wbak(db_path, uploads_dir, backup_dir)

    _write_file(os.path.join(uploads_dir, 'old.txt'), b'old')
    _write_file(os.path.join(uploads_dir, 'keep.txt'), b'changed')
    real_rename = os.rename
    uploads_abs = os.path.abspath(uploads_dir)

    def deny_uploads_rename(src, dst):
        if os.path.abspath(src) == uploads_abs:
            raise PermissionError('simulated share violation')
        return real_rename(src, dst)

    monkeypatch.setattr(backup_crypto.os, 'rename', deny_uploads_rename)
    backup_crypto.restore_from_wbak(wbak_path, db_path, uploads_dir, backup_dir)

    assert not os.path.exists(os.path.join(uploads_dir, 'old.txt'))
    with open(os.path.join(uploads_dir, 'keep.txt'), 'rb') as f:
        assert f.read() == b'backup'
    preserved = [
        name for name in os.listdir(tmp_path)
        if name.startswith('uploads.pre_restore_')
    ]
    assert len(preserved) == 1
    assert os.path.isfile(os.path.join(tmp_path, preserved[0], 'old.txt'))


def test_malicious_upload_path_is_rejected_without_touching_live_db(tmp_path):
    db_path = str(tmp_path / 'data' / 'shucun.db')
    uploads_dir = str(tmp_path / 'uploads')
    backup_dir = str(tmp_path / 'backups')
    os.makedirs(os.path.dirname(db_path))
    conn = _make_db(db_path)
    conn.close()
    wbak_path, _meta = backup_crypto.create_wbak(db_path, uploads_dir, backup_dir)
    bad_path = str(tmp_path / 'bad.wbak')

    def add_traversal(files):
        files['uploads/../escape.txt'] = b'escape'

    _rebuild_wbak(wbak_path, bad_path, add_traversal)
    with pytest.raises(ValueError, match='附件路径非法'):
        backup_crypto.extract_wbak(bad_path, str(tmp_path / 'extract_bad'))
    assert not os.path.exists(tmp_path / 'escape.txt')
    assert _names(db_path) == ['A']


def test_invalid_sqlite_in_package_leaves_live_db_and_uploads_unchanged(tmp_path):
    db_path = str(tmp_path / 'data' / 'shucun.db')
    uploads_dir = str(tmp_path / 'uploads')
    backup_dir = str(tmp_path / 'backups')
    os.makedirs(os.path.dirname(db_path))
    conn = _make_db(db_path)
    conn.close()
    _write_file(os.path.join(uploads_dir, 'keep.txt'), b'old')
    wbak_path, _meta = backup_crypto.create_wbak(db_path, uploads_dir, backup_dir)
    bad_path = str(tmp_path / 'bad_db.wbak')

    def corrupt_db(files):
        files['shucun.db'] = b'SQLite format 3\x00' + b'\x00' * 100

    def fix_hash(meta):
        meta['db_sha256'] = hashlib.sha256(
            b'SQLite format 3\x00' + b'\x00' * 100).hexdigest()

    _rebuild_wbak(wbak_path, bad_path, corrupt_db, fix_hash)
    with pytest.raises(ValueError, match='完整性检查失败'):
        backup_crypto.restore_from_wbak(
            bad_path, db_path, uploads_dir, backup_dir)

    assert _names(db_path) == ['A']
    with open(os.path.join(uploads_dir, 'keep.txt'), 'rb') as f:
        assert f.read() == b'old'


def test_concurrent_restore_is_rejected(tmp_path, monkeypatch):
    db_path = str(tmp_path / 'data' / 'shucun.db')
    uploads_dir = str(tmp_path / 'uploads')
    backup_dir = str(tmp_path / 'backups')
    os.makedirs(os.path.dirname(db_path))
    conn = _make_db(db_path)
    conn.close()
    wbak_path, _meta = backup_crypto.create_wbak(db_path, uploads_dir, backup_dir)

    entered = threading.Event()
    release = threading.Event()
    original = backup_crypto._restore_from_wbak_locked

    def slow_restore(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(backup_crypto, '_restore_from_wbak_locked', slow_restore)
    errors = []

    def first_restore():
        try:
            backup_crypto.restore_from_wbak(
                wbak_path, db_path, uploads_dir, backup_dir)
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=first_restore)
    thread.start()
    assert entered.wait(5)
    try:
        with pytest.raises(ValueError, match='已有恢复任务正在执行'):
            backup_crypto.restore_from_wbak(
                wbak_path, db_path, uploads_dir, backup_dir)
    finally:
        release.set()
        thread.join(5)
    assert not errors
