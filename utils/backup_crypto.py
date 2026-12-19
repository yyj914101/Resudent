# -*- coding: utf-8 -*-
"""T20-1/2 .wbak 加密备份管线（R9-E1~E4/R12-E5/E7，owner=utils/）。

容器格式：
    .wbak = 8B 魔数 b'SCWNBK01' + 分块 Fernet 密文
    密文内 zip：shucun.db（SQLite 在线一致快照）+ uploads/（整体）+ meta.json
    meta.json = {format_version, created_at, db_sha256, uploads_sha256,
                 file_count, app_version}

    uploads 相对路径在哈希与 ZIP 中统一使用正斜杠；恢复时兼容旧版 Windows
    按反斜杠相对路径计算 uploads_sha256 的包。

要点：
- 密钥 = 启动口令 PBKDF2 派生（key_holder 内存密钥）；口令遗忘则备份不可解（= 设计意图，R12 态④）
- 原子写入：同目录 .tmp → os.replace；失败清理无半成品（R9-E3）
- 预检：disk_usage 余量 ≥1.5x + os.access(W_OK) + 写探针（R9-E3）
- 滚动保留：保留最近 N 份 .wbak（默认 10），删最旧；旧 .db 不参与（R1 兼容）
"""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import datetime

MAGIC = b'SCWNBK01'
FORMAT_VERSION = 1
DEFAULT_RETENTION = 10
_RESTORE_LOCK = threading.Lock()

# 应用版本（展示用，读 app 版本锚点）
APP_VERSION = 'V2.45-K3'


def _now_str():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ============ 分块加解密（封装 key_holder） ============

def encrypt_to_wbak(raw: bytes) -> bytes:
    """原始打包 bytes → 魔数 + 密文 bytes。"""
    from utils.crypto import key_holder
    if not key_holder.is_initialized:
        raise ValueError('密钥未解锁，无法加密备份（请先输入启动口令）')
    return MAGIC + key_holder.encrypt_bytes(raw)


def decrypt_from_wbak(data: bytes) -> bytes:
    """.wbak bytes → 原始打包 bytes。魔数不符/口令错抛异常。"""
    from utils.crypto import key_holder
    if not data[:len(MAGIC)] == MAGIC:
        raise ValueError('不是有效的 .wbak 加密备份包（魔数不符）')
    if not key_holder.is_initialized:
        raise ValueError('密钥未解锁，无法解密备份（请先输入启动口令）')
    return key_holder.decrypt_bytes(data[len(MAGIC):])


# ============ 打包 / 解包 ============

def create_wbak(db_path, uploads_dir, backup_dir, meta_extra=None):
    """创建 .wbak 加密备份包（原子落盘）。返回 (wbak_path, meta)。

    流程：SQLite 在线一致快照 → 收集 db+uploads → 双 sha256 →
    zip 打包 → 魔数+Fernet 加密 → 临时文件 + os.replace 原子落盘。
    """
    import io as _io

    if not os.path.isfile(db_path):
        raise ValueError('数据库文件不存在，无法备份')

    work_dir = tempfile.mkdtemp(prefix='wbak_create_')
    try:
        # ① 在线一致快照：包含 WAL 中已提交但未 checkpoint 的事务
        snapshot_db = os.path.join(work_dir, 'shucun.db')
        _snapshot_sqlite(db_path, snapshot_db)

        # ② 收集 uploads 文件清单
        uploads_entries = []
        if uploads_dir and os.path.isdir(uploads_dir):
            for root, _dirs, files in os.walk(uploads_dir):
                for fn in files:
                    full = os.path.join(root, fn)
                    rel = _canonical_upload_rel(os.path.relpath(full, uploads_dir))
                    uploads_entries.append((rel, full))
        uploads_entries.sort()

        # ③ 双 sha256（db / uploads 整体）
        db_sha = _sha256_file(snapshot_db)
        uploads_sha = _sha256_entries(uploads_entries)

        meta = {
            'format_version': FORMAT_VERSION,
            'created_at': _now_str(),
            'db_sha256': db_sha,
            'uploads_sha256': uploads_sha,
            'file_count': len(uploads_entries),
            'app_version': APP_VERSION,
        }
        if meta_extra:
            meta.update(meta_extra)

        # ④ zip 打包（内存 BytesIO；uploads 按相对路径归档）
        buf = _io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.write(snapshot_db, arcname='shucun.db')
            zf.writestr('meta.json', json.dumps(meta, ensure_ascii=False))
            for rel, full in uploads_entries:
                zf.write(full, arcname='uploads/' + rel)
        raw = buf.getvalue()
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    # ⑤ 加密 + 原子落盘
    os.makedirs(backup_dir, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    wbak_path = os.path.join(backup_dir, f'shucun_backup_{timestamp}.wbak')
    tmp_path = wbak_path + '.tmp'
    try:
        with open(tmp_path, 'wb') as f:
            f.write(encrypt_to_wbak(raw))
        os.replace(tmp_path, wbak_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)  # 失败清理，无半成品（R9-E3）

    return wbak_path, meta


def extract_wbak(wbak_path, dest_dir):
    """解包 .wbak → 临时目录，返回 (meta, db_bytes, uploads_map)。

    校验：魔数 → 解密（口令错抛 InvalidToken）→ meta 双 sha256 核对。
    uploads_map = {相对路径: bytes}（整体替换用）。
    """
    if not os.path.isfile(wbak_path):
        raise ValueError('备份文件不存在')

    with open(wbak_path, 'rb') as f:
        raw = decrypt_from_wbak(f.read())

    os.makedirs(dest_dir, exist_ok=True)
    zip_path = os.path.join(dest_dir, '_pkg.zip')
    try:
        with open(zip_path, 'wb') as f:
            f.write(raw)
        with zipfile.ZipFile(zip_path, 'r') as zf:
            names = zf.namelist()
            if 'shucun.db' not in names or 'meta.json' not in names:
                raise ValueError('备份包缺少关键文件（shucun.db / meta.json）')
            db_bytes = zf.read('shucun.db')
            meta = json.loads(zf.read('meta.json').decode('utf-8'))
            uploads_map = {}
            for n in names:
                if not n.startswith('uploads/') or n.endswith('/'):
                    continue
                rel = _safe_upload_rel(n[len('uploads/'):])
                uploads_map[rel] = zf.read(n)
    finally:
        if os.path.exists(zip_path):
            os.remove(zip_path)

    # 校验值核对（损坏包拒绝）
    if meta.get('db_sha256'):
        if hashlib.sha256(db_bytes).hexdigest() != meta['db_sha256']:
            raise ValueError('备份包校验失败：数据库内容与元信息不符（包可能损坏）')
    if meta.get('uploads_sha256'):
        if not _uploads_hash_matches(meta['uploads_sha256'], uploads_map):
            raise ValueError('备份包校验失败：附件内容与元信息不符（包可能损坏）')

    return meta, db_bytes, uploads_map


# ============ 预检 / 保留 / 恢复 ============

def preflight_dir(dest_dir, estimated_size):
    """目标目录可写 + 空间预检（R9-E3：不可写/空间不足提示并中止）。

    estimated_size 为预估备份包大小；余量需 ≥1.5 倍。
    """
    os.makedirs(dest_dir, exist_ok=True)
    if not os.access(dest_dir, os.W_OK):
        raise ValueError(f'目标目录不可写：{dest_dir}（请检查 U 盘/目录权限）')

    # 写探针：建删 .probe
    probe = os.path.join(dest_dir, '.wbak_probe')
    try:
        with open(probe, 'wb') as f:
            f.write(b'ok')
        os.remove(probe)
    except OSError:
        raise ValueError(f'目标目录不可写（写探针失败）：{dest_dir}')

    try:
        usage = shutil.disk_usage(dest_dir)
    except OSError:
        raise ValueError('无法读取目标目录空间信息')
    if usage.free < estimated_size * 1.5:
        raise ValueError(f'目标目录空间不足（需要约 {estimated_size // (1024*1024)}MB，'
                         f'可用 {usage.free // (1024*1024)}MB），已中止，无半成品产生')


def enforce_retention(backup_dir, count=None):
    """滚动保留：保留最近 N 份 .wbak，删除最旧（.db 不参与，R1 兼容）。返回删除数。"""
    if count is None:
        count = DEFAULT_RETENTION
    if count <= 0:
        return 0
    os.makedirs(backup_dir, exist_ok=True)
    wbaks = sorted(
        (os.path.join(backup_dir, f) for f in os.listdir(backup_dir) if f.endswith('.wbak')),
        key=os.path.getmtime, reverse=True,
    )
    removed = 0
    for old in wbaks[count:]:
        try:
            os.remove(old)
            removed += 1
        except OSError:
            pass
    return removed


def latest_wbak(backup_dir):
    """最近一份 .wbak 的 (path, mtime)；无则 None。"""
    os.makedirs(backup_dir, exist_ok=True)
    wbaks = [os.path.join(backup_dir, f) for f in os.listdir(backup_dir) if f.endswith('.wbak')]
    if not wbaks:
        return None
    wbaks.sort(key=os.path.getmtime, reverse=True)
    p = wbaks[0]
    return p, os.path.getmtime(p)


def restore_from_wbak(wbak_path, db_path, uploads_dir, backup_dir):
    """从 .wbak 完整恢复：解密校验 → pre_restore 快照 → 在线恢复 db + uploads。

    调用方需先 db.session.remove() + db.engine.dispose()（恢复纪律）。
    返回 meta（供提示）。
    """
    if not _RESTORE_LOCK.acquire(blocking=False):
        raise ValueError('已有恢复任务正在执行，请稍后重试')
    try:
        return _restore_from_wbak_locked(wbak_path, db_path, uploads_dir, backup_dir)
    finally:
        _RESTORE_LOCK.release()


def _restore_from_wbak_locked(wbak_path, db_path, uploads_dir, backup_dir):
    dest = tempfile.mkdtemp(prefix='wbak_restore_')
    stage_dir = ''
    db_existed = os.path.exists(db_path)
    try:
        meta, db_bytes, uploads_map = extract_wbak(wbak_path, dest)
        for rel in uploads_map:
            _safe_upload_rel(rel)

        # SQLite header 核对（恢复前校验包完整性）
        if db_bytes[:16] != b'SQLite format 3\x00':
            raise ValueError('备份包中的数据库文件不是有效的 SQLite 数据库（包可能损坏）')

        source_db = os.path.join(dest, 'restore_source.db')
        with open(source_db, 'wb') as f:
            f.write(db_bytes)
        source_conn = sqlite3.connect(source_db, timeout=30)
        try:
            _sqlite_quick_check(source_conn, '备份包中的数据库完整性检查失败')
        finally:
            source_conn.close()

        # pre_restore 快照（可回退）
        os.makedirs(backup_dir, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        snapshot_path = ''
        if db_existed:
            snapshot_path = os.path.join(backup_dir, f'pre_restore_{ts}.db')
            _snapshot_sqlite(db_path, snapshot_path)

        try:
            stage_dir = _stage_uploads(uploads_dir, uploads_map, ts)

            # 在线覆盖活库：Windows 下不替换文件、不删除运行中连接的 WAL/SHM
            _sqlite_online_backup(source_db, db_path)
            restored_conn = sqlite3.connect(db_path, timeout=30)
            try:
                _sqlite_quick_check(restored_conn, '恢复后的数据库完整性检查失败')
            finally:
                restored_conn.close()

            _install_uploads_stage(uploads_dir, stage_dir, ts)
            stage_dir = ''
        except Exception:
            if stage_dir and os.path.isdir(stage_dir):
                shutil.rmtree(stage_dir, ignore_errors=True)
            if snapshot_path and os.path.exists(snapshot_path):
                try:
                    _sqlite_online_backup(snapshot_path, db_path)
                except Exception:
                    pass
            elif not db_existed:
                for suffix in ('', '-wal', '-shm'):
                    path = db_path + suffix
                    if os.path.exists(path):
                        try:
                            os.remove(path)
                        except OSError:
                            pass
            raise

        stale_tmp = db_path + '.restore.tmp'
        if os.path.exists(stale_tmp):
            try:
                os.remove(stale_tmp)
            except OSError:
                pass
        return meta
    finally:
        if stage_dir and os.path.isdir(stage_dir):
            shutil.rmtree(stage_dir, ignore_errors=True)
        shutil.rmtree(dest, ignore_errors=True)


# ============ 内部工具 ============

def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def _sha256_entries(entries):
    h = hashlib.sha256()
    normalized = sorted(
        ((_canonical_upload_rel(rel), full) for rel, full in entries),
        key=lambda item: item[0],
    )
    for rel, full in normalized:
        h.update(rel.encode('utf-8'))
        with open(full, 'rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(chunk)
    return h.hexdigest()


def _canonical_upload_rel(rel):
    """统一 uploads 相对路径分隔符为 `/`（ZIP 与哈希使用同一规范）。"""
    rel = rel.replace(os.sep, '/')
    if os.altsep:
        rel = rel.replace(os.altsep, '/')
    return rel


def _uploads_hash_matches(expected, uploads_map):
    """校验附件哈希；兼容旧版 Windows 包按反斜杠路径计算的元信息。"""
    for sep in ('/', '\\'):
        h = hashlib.sha256()
        items = sorted(
            ((rel.replace('/', sep), content) for rel, content in uploads_map.items()),
            key=lambda item: item[0],
        )
        for rel, content in items:
            h.update(rel.encode('utf-8'))
            h.update(content)
        if h.hexdigest() == expected:
            return True
    return False


def _sqlite_quick_check(conn, message):
    try:
        rows = conn.execute('PRAGMA quick_check').fetchall()
    except sqlite3.DatabaseError as exc:
        raise ValueError(f'{message}：{exc}') from exc
    if len(rows) != 1 or str(rows[0][0]).lower() != 'ok':
        detail = rows[0][0] if rows else '未知错误'
        raise ValueError(f'{message}：{detail}')


def _sqlite_online_backup(source_db, target_db):
    """使用 SQLite 在线 backup API 写入目标库，不替换目标文件。"""
    src = sqlite3.connect(source_db, timeout=30)
    dst = sqlite3.connect(target_db, timeout=30)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()


def _snapshot_sqlite(source_db, snapshot_db):
    """生成包含 WAL 已提交事务的一致快照，再原子落到快照路径。"""
    tmp = snapshot_db + '.tmp'
    if os.path.exists(tmp):
        os.remove(tmp)
    try:
        _sqlite_online_backup(source_db, tmp)
        conn = sqlite3.connect(tmp, timeout=30)
        try:
            _sqlite_quick_check(conn, '数据库快照完整性检查失败')
        finally:
            conn.close()
        os.replace(tmp, snapshot_db)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _safe_upload_rel(rel):
    rel = str(rel or '').replace('\\', '/')
    parts = [p for p in rel.split('/') if p not in ('', '.')]
    if not parts or any(p == '..' for p in parts):
        raise ValueError('备份包附件路径非法')
    return '/'.join(parts)


def _replace_file_with_retry(tmp, target, attempts=20):
    for i in range(attempts):
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.25)


def _write_uploads(uploads_dir, uploads_map):
    for rel, content in uploads_map.items():
        safe_rel = _safe_upload_rel(rel)
        full = os.path.join(uploads_dir, *safe_rel.split('/'))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        tmp = full + '.restore.tmp'
        try:
            with open(tmp, 'wb') as f:
                f.write(content)
            _replace_file_with_retry(tmp, full)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass


def _stage_uploads(uploads_dir, uploads_map, ts):
    uploads_dir = os.path.abspath(uploads_dir)
    parent = os.path.dirname(uploads_dir)
    os.makedirs(parent, exist_ok=True)
    stage_dir = os.path.join(parent, f'.uploads_restore_stage_{ts}')
    if os.path.exists(stage_dir):
        shutil.rmtree(stage_dir)
    os.makedirs(stage_dir)
    _write_uploads(stage_dir, uploads_map)
    return stage_dir


def _install_uploads_stage(uploads_dir, stage_dir, ts):
    uploads_dir = os.path.abspath(uploads_dir)
    parent = os.path.dirname(uploads_dir)
    os.makedirs(parent, exist_ok=True)
    old_dir = f'{uploads_dir}.pre_restore_{ts}'
    if os.path.exists(old_dir):
        old_dir = f'{old_dir}_{os.getpid()}'

    if not os.path.isdir(uploads_dir):
        os.replace(stage_dir, uploads_dir)
        return

    try:
        os.rename(uploads_dir, old_dir)
    except OSError:
        shutil.copytree(uploads_dir, old_dir)
        try:
            _sync_uploads_from_stage(stage_dir, uploads_dir)
        except Exception:
            try:
                _sync_uploads_from_stage(old_dir, uploads_dir)
            except Exception:
                pass
            raise
        shutil.rmtree(stage_dir, ignore_errors=True)
        return

    try:
        os.replace(stage_dir, uploads_dir)
    except Exception:
        try:
            os.replace(old_dir, uploads_dir)
        except OSError:
            pass
        raise


def _sync_uploads_from_stage(stage_dir, uploads_dir):
    wanted = set()
    for root, _dirs, files in os.walk(stage_dir):
        for fn in files:
            full = os.path.join(root, fn)
            rel = _safe_upload_rel(os.path.relpath(full, stage_dir))
            wanted.add(rel)
            target = os.path.join(uploads_dir, *rel.split('/'))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            tmp = target + '.restore.tmp'
            try:
                shutil.copyfile(full, tmp)
                _replace_file_with_retry(tmp, target)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass

    for root, _dirs, files in os.walk(uploads_dir):
        for fn in files:
            full = os.path.join(root, fn)
            rel = _safe_upload_rel(os.path.relpath(full, uploads_dir))
            if rel in wanted:
                continue
            try:
                os.remove(full)
            except PermissionError:
                raise
