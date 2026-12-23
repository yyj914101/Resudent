# -*- coding: utf-8 -*-
"""T20-1/2 .wbak 加密备份管线（R9-E1~E4/R12-E5/E7，owner=utils/）。

容器格式：
    v2 = 8B 魔数 b'SCWNBK02' + 4B 包头长度 + 非机密 key_meta JSON + 分块 Fernet 密文
    v1 = 8B 魔数 b'SCWNBK01' + 分块 Fernet 密文（只读兼容）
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
import hmac
import json
import os
import shutil
import sqlite3
import struct
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from typing import Optional

from cryptography.fernet import InvalidToken

MAGIC_V1 = b'SCWNBK01'
MAGIC_V2 = b'SCWNBK02'
MAGIC = MAGIC_V1  # 向下兼容旧引用
FORMAT_VERSION = 2
_MAX_HEADER_BYTES = 1024 * 1024
_MAX_ENVELOPES = 32
_MAX_CHECK_TOKEN_LEN = 8192
_MAX_WRAPPED_KEY_LEN = 8192
DEFAULT_RETENTION = 10
_RESTORE_LOCK = threading.Lock()


class WbakDecryptError(ValueError):
    """带有结构化错误码与中文可读提示的 .wbak 解密错误（避免 InvalidToken 空消息）。"""

    def __init__(self, message: str, code: str = 'DECRYPT_FAILED'):
        super().__init__(message)
        self.code = code


class WbakRestoreError(ValueError):
    """带结构化错误码的恢复校验错误（账号保留、本机口令校验等）。"""

    def __init__(self, message: str, code: str = 'RESTORE_FAILED'):
        super().__init__(message)
        self.code = code


def _quote_ident(name) -> str:
    return '"' + str(name).replace('"', '""') + '"'

# 应用版本（展示用，读 app 版本锚点）
APP_VERSION = 'V2.45-K3'


def _now_str():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ============ 非机密 key_meta 清洗与包头解析 ============

def _clean_salt_hex(value) -> Optional[str]:
    if not isinstance(value, str) or not (16 <= len(value) <= 512) or len(value) % 2:
        return None
    if any(ch not in '0123456789abcdefABCDEF' for ch in value):
        return None
    try:
        raw = bytes.fromhex(value)
    except ValueError:
        return None
    if len(raw) < 8 or len(raw) > 256:
        return None
    return value.lower()


def _clean_iterations(value) -> Optional[int]:
    from utils.crypto import (
        PBKDF2_ITERATIONS_DEFAULT,
        PBKDF2_ITERATIONS_MAX,
        PBKDF2_ITERATIONS_MIN,
    )
    if value is None:
        return PBKDF2_ITERATIONS_DEFAULT
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        iterations = value
    elif isinstance(value, str):
        text = value.strip()
        if (not text or len(text) > 10
                or any(ch < '0' or ch > '9' for ch in text)):
            return None
        iterations = int(text)
    else:
        return None
    if not (PBKDF2_ITERATIONS_MIN <= iterations <= PBKDF2_ITERATIONS_MAX):
        return None
    return iterations


_ALLOWED_KEY_META_FIELDS = {
    'version', 'salt_hex', 'iterations', 'check_token', 'created_at', 'envelopes',
}
_ALLOWED_ENVELOPE_FIELDS = {
    'label', 'salt_hex', 'iterations', 'wrapped_key', 'updated_at',
}
_FERNET_TOKEN_CHARS = set(
    'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_='
)


def _is_safe_fernet_token(value, allow_empty: bool = False) -> bool:
    if not isinstance(value, str):
        return False
    if not value:
        return allow_empty
    if len(value) > _MAX_CHECK_TOKEN_LEN or not value.isascii():
        return False
    return all(ch in _FERNET_TOKEN_CHARS for ch in value)


def sanitize_key_meta(meta: Optional[dict]) -> Optional[dict]:
    """清洗并校验非机密 key_meta（仅保留盐/迭代次数/校验令牌/信封，绝不含明文密钥或口令）。"""
    if not isinstance(meta, dict):
        return None
    if any(key not in _ALLOWED_KEY_META_FIELDS for key in meta):
        return None
    salt_hex = _clean_salt_hex(meta.get('salt_hex'))
    if salt_hex is None:
        return None
    iterations = _clean_iterations(meta.get('iterations'))
    if iterations is None:
        return None
    version = meta.get('version', 1)
    if isinstance(version, bool) or not isinstance(version, int):
        return None
    if version < 1 or version > 10:
        return None
    raw_check = meta.get('check_token')
    if raw_check is None:
        check_token = ''
    elif not _is_safe_fernet_token(raw_check, allow_empty=True):
        return None
    else:
        check_token = raw_check
    clean = {
        'version': version,
        'salt_hex': salt_hex,
        'iterations': iterations,
        'check_token': check_token,
    }
    created_at = meta.get('created_at')
    if created_at is not None:
        if not isinstance(created_at, str) or not (0 < len(created_at) <= 64):
            return None
        clean['created_at'] = created_at
    raw_envelopes = meta.get('envelopes')
    if raw_envelopes is not None:
        if not isinstance(raw_envelopes, list) or len(raw_envelopes) > _MAX_ENVELOPES:
            return None
    if raw_envelopes:
        envelopes = []
        for env in raw_envelopes:
            if not isinstance(env, dict):
                return None
            if any(key not in _ALLOWED_ENVELOPE_FIELDS for key in env):
                return None
            esalt = _clean_salt_hex(env.get('salt_hex'))
            ewrap = env.get('wrapped_key')
            if (esalt is None or not isinstance(ewrap, str)
                    or not (16 <= len(ewrap) <= _MAX_WRAPPED_KEY_LEN)
                    or not _is_safe_fernet_token(ewrap)):
                return None
            eiter = _clean_iterations(env.get('iterations'))
            if eiter is None:
                return None
            label = env.get('label', '')
            if not isinstance(label, str) or len(label) > 80:
                return None
            item = {
                'label': label,
                'salt_hex': esalt,
                'iterations': eiter,
                'wrapped_key': ewrap,
            }
            updated_at = env.get('updated_at')
            if updated_at is not None:
                if not isinstance(updated_at, str) or not (0 < len(updated_at) <= 64):
                    return None
                item['updated_at'] = updated_at
            envelopes.append(item)
        if envelopes:
            clean['envelopes'] = envelopes
    return clean


def inspect_wbak_header(data: bytes) -> dict:
    """解析 .wbak 头部，支持 v2 (SCWNBK02 + 非机密 key_meta JSON) 与旧版 v1 (SCWNBK01)。"""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 8:
        raise ValueError('不是有效的 .wbak 加密备份包（文件长度不足）')
    magic = bytes(data[:8])
    if magic == MAGIC_V2:
        if len(data) < 12:
            raise WbakDecryptError(
                '不是有效的 .wbak v2 加密备份包（包头截断）',
                code='DECRYPT_FAILED',
            )
        header_len = struct.unpack('>I', data[8:12])[0]
        if header_len <= 0 or header_len > _MAX_HEADER_BYTES or len(data) < 12 + header_len:
            raise WbakDecryptError(
                '不是有效的 .wbak v2 加密备份包（包头长度异常）',
                code='DECRYPT_FAILED',
            )
        try:
            header_obj = json.loads(bytes(data[12:12 + header_len]).decode('utf-8'))
        except Exception as exc:
            raise WbakDecryptError(
                f'不是有效的 .wbak v2 加密备份包（包头解析失败：{exc}）',
                code='DECRYPT_FAILED',
            ) from exc
        if not isinstance(header_obj, dict):
            raise WbakDecryptError(
                '不是有效的 .wbak v2 加密备份包（包头格式非法）',
                code='INVALID_KEY_META',
            )
        if any(key not in {'version', 'key_meta'} for key in header_obj):
            raise WbakDecryptError(
                '.wbak v2 包头包含不允许的未知字段',
                code='INVALID_KEY_META',
            )
        header_version = header_obj.get('version')
        if header_version != 2:
            raise WbakDecryptError(
                '不是有效的 .wbak v2 加密备份包（不支持的包头版本）',
                code='INVALID_KEY_META',
            )
        raw_key_meta = header_obj.get('key_meta')
        key_meta = sanitize_key_meta(raw_key_meta)
        if key_meta is None:
            raise WbakDecryptError(
                '.wbak v2 包头中的 key_meta 无效或超出安全范围，无法用于跨机恢复',
                code='INVALID_KEY_META',
            )
        return {
            'format': 'v2',
            'key_meta': key_meta,
            'payload': bytes(data[12 + header_len:]),
        }
    if magic == MAGIC_V1:
        return {
            'format': 'v1',
            'key_meta': None,
            'payload': bytes(data[8:]),
        }
    raise ValueError('不是有效的 .wbak 加密备份包（魔数不符）')


# ============ 分块加解密（封装 key_holder） ============

def _resolve_key_meta(key_meta: Optional[dict] = None) -> Optional[dict]:
    from utils.crypto import key_holder, load_key_meta
    if key_meta is not None:
        clean = sanitize_key_meta(key_meta)
        if clean is None:
            raise WbakDecryptError('指定的 key_meta 元信息无效，无法写入 .wbak v2 包头',
                                   code='INVALID_KEY_META')
        return clean
    # 内存元信息与当前 DEK 严格对应，优先于可能被外部改写的磁盘副本。
    memory_meta = key_holder.get_meta()
    if memory_meta is not None:
        clean = sanitize_key_meta(memory_meta)
        if clean is None:
            raise WbakDecryptError(
                '当前内存密钥元信息无效，已拒绝生成与密文不匹配的 .wbak v2 包头',
                code='INVALID_KEY_META',
            )
        return clean
    disk_meta = load_key_meta()
    if disk_meta is not None:
        clean = sanitize_key_meta(disk_meta)
        if clean is None:
            raise WbakDecryptError(
                '磁盘 key_meta.json 元信息无效，已拒绝生成 .wbak v2 包头',
                code='INVALID_KEY_META',
            )
        return clean
    return None


def encrypt_to_wbak(raw: bytes, key_meta: Optional[dict] = None) -> bytes:
    """原始打包 bytes → .wbak v2 (SCWNBK02 + 非机密 key_meta 头 + 密文)，无元信息时降级 v1。"""
    from utils.crypto import key_holder
    if not key_holder.is_initialized:
        raise ValueError('密钥未解锁，无法加密备份（请先输入启动口令）')
    effective_meta = _resolve_key_meta(key_meta)
    cipher = key_holder.encrypt_bytes(raw)
    if effective_meta:
        header_bytes = json.dumps(
            {'version': 2, 'key_meta': effective_meta},
            ensure_ascii=False,
            separators=(',', ':'),
        ).encode('utf-8')
        return MAGIC_V2 + struct.pack('>I', len(header_bytes)) + header_bytes + cipher
    return MAGIC_V1 + cipher


def decrypt_from_wbak(
    data: bytes,
    source_password: Optional[str] = None,
    source_key_meta: Optional[dict] = None,
    return_key_info: bool = False,
):
    """.wbak bytes → 原始打包 bytes（支持同机直解、v2 跨机源口令解密、旧版 v1 搭配 key_meta.json 解密）。"""
    from utils.crypto import decrypt_bytes_stream, derive_dek_from_meta, key_holder

    try:
        hdr = inspect_wbak_header(data)
    except WbakDecryptError:
        raise
    except ValueError as exc:
        raise WbakDecryptError(
            str(exc).strip() or '不是有效的 .wbak 加密备份包',
            code='DECRYPT_FAILED',
        ) from exc
    payload = hdr['payload']
    embedded_meta = hdr['key_meta']

    external_meta = None
    # v2 包头自带可信非机密元信息，忽略附加的旧版 key_meta.json；
    # 只有旧版 SCWNBK01（或缺少内嵌元信息的包）才校验上传文件。
    if embedded_meta is None and source_key_meta is not None:
        external_meta = sanitize_key_meta(source_key_meta)
        if external_meta is None:
            raise WbakDecryptError(
                '上传的 key_meta.json 格式无效（缺少有效的 salt_hex 或 iterations 字段）',
                code='INVALID_KEY_META',
            )

    effective_meta = embedded_meta or external_meta
    src_pwd = source_password if isinstance(source_password, str) else ''
    local_dek = key_holder.get_key_bytes() if key_holder.is_initialized else None

    # 1) 同机快速通道：未指定源口令，或旧版包没有可用元信息时，先尝试本机 DEK
    if local_dek is not None and (not src_pwd or effective_meta is None):
        try:
            raw = decrypt_bytes_stream(local_dek, payload)
            if return_key_info:
                return raw, {'cross_machine': False, 'dek': local_dek, 'key_meta': None}
            return raw
        except InvalidToken:
            pass

    # 2) 跨机 / 灾难恢复通道：使用源口令 + 非机密 key_meta 派生 DEK 解密
    if src_pwd:
        if effective_meta is None:
            if hdr['format'] == 'v1':
                raise WbakDecryptError(
                    '该 .wbak 为旧版格式（SCWNBK01），未内嵌源主机密钥盐；跨机恢复请同时上传源主机的 key_meta.json，或在源主机更新后重新导出 .wbak',
                    code='LEGACY_NEED_KEY_META',
                )
            raise WbakDecryptError(
                '备份包缺少密钥元信息，无法通过源口令解密（请检查包是否完整）',
                code='DECRYPT_FAILED',
            )
        dek = derive_dek_from_meta(src_pwd, effective_meta)
        if dek is None:
            raise WbakDecryptError(
                '源备份包启动口令不正确，无法解密该 .wbak 备份包',
                code='WRONG_SOURCE_PASSPHRASE',
            )
        try:
            raw = decrypt_bytes_stream(dek, payload)
        except InvalidToken as exc:
            if effective_meta.get('check_token'):
                raise WbakDecryptError(
                    '解密失败：源启动口令已验证，但备份密文损坏或与 key_meta.json 不匹配',
                    code='DECRYPT_FAILED',
                ) from exc
            raise WbakDecryptError(
                '解密失败：源启动口令或 key_meta.json 与该 .wbak 备份包不匹配，或备份文件已损坏',
                code='WRONG_SOURCE_PASSPHRASE',
            ) from exc
        cross_machine = (local_dek is None) or (dek != local_dek)
        if return_key_info:
            return raw, {'cross_machine': cross_machine, 'dek': dek, 'key_meta': effective_meta}
        return raw

    # 3) 未提供源口令且本机密钥无法解密 → 给出明确可执行的中文指引
    if hdr['format'] == 'v2' and effective_meta is not None:
        raise WbakDecryptError(
            '检测到该备份包来自其他主机（或不同密钥盐环境），请在「源备份包启动口令」中输入制作此备份时的启动口令后再恢复',
            code='NEED_SOURCE_PASSPHRASE',
        )
    if hdr['format'] == 'v1':
        if external_meta is not None:
            raise WbakDecryptError(
                '已读取源主机 key_meta.json，请在「源备份包启动口令」中输入制作此备份时的启动口令以完成恢复',
                code='NEED_SOURCE_PASSPHRASE',
            )
        raise WbakDecryptError(
            '当前主机密钥无法解密该旧版 .wbak 备份包（SCWNBK01）：若为跨机迁移，请同时上传源主机的 key_meta.json 并输入源主机启动口令，或在源主机更新后重新导出 .wbak',
            code='LEGACY_NEED_KEY_META',
        )
    if not key_holder.is_initialized:
        raise WbakDecryptError('密钥未解锁，无法解密备份（请先输入启动口令）', code='DECRYPT_FAILED')
    raise WbakDecryptError('解密失败：当前启动口令与备份包不匹配，或备份文件已损坏', code='DECRYPT_FAILED')


# ============ 打包 / 解包 ============

def create_wbak(db_path, uploads_dir, backup_dir, meta_extra=None):
    """创建 .wbak 加密备份包（原子落盘）。返回 (wbak_path, meta)。

    流程：SQLite 在线一致快照 → 收集 db+uploads → 双 sha256 →
    zip 打包 → 魔数+Fernet 加密 → 临时文件 + os.replace 原子落盘。
    """
    import io as _io

    if not os.path.isfile(db_path):
        raise ValueError('数据库文件不存在，无法备份')

    from utils.crypto import key_holder
    if not key_holder.is_initialized:
        raise ValueError('密钥未解锁，无法加密备份（请先输入启动口令）')
    key_meta_for_header = _resolve_key_meta()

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
            'format_version': 2 if key_meta_for_header else 1,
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
            f.write(encrypt_to_wbak(raw, key_meta=key_meta_for_header))
        os.replace(tmp_path, wbak_path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)  # 失败清理，无半成品（R9-E3）

    return wbak_path, meta


def extract_wbak(
    wbak_path,
    dest_dir,
    source_password: Optional[str] = None,
    source_key_meta: Optional[dict] = None,
    return_key_info: bool = False,
):
    """解包 .wbak → 临时目录，返回 (meta, db_bytes, uploads_map) 或附带 key_info。

    校验：魔数 → 解密（支持同机/跨机源口令/旧版+key_meta.json）→ meta 双 sha256 核对。
    uploads_map = {相对路径: bytes}（整体替换用）。
    """
    if not os.path.isfile(wbak_path):
        raise ValueError('备份文件不存在')

    with open(wbak_path, 'rb') as f:
        raw, key_info = decrypt_from_wbak(
            f.read(),
            source_password=source_password,
            source_key_meta=source_key_meta,
            return_key_info=True,
        )

    os.makedirs(dest_dir, exist_ok=True)
    zip_path = os.path.join(dest_dir, '_pkg.zip')
    try:
        with open(zip_path, 'wb') as f:
            f.write(raw)
        try:
            with zipfile.ZipFile(zip_path, 'r') as zf:
                names = zf.namelist()
                if 'shucun.db' not in names or 'meta.json' not in names:
                    raise ValueError('备份包缺少关键文件（shucun.db / meta.json）')
                db_bytes = zf.read('shucun.db')
                meta = json.loads(zf.read('meta.json').decode('utf-8'))
                if not isinstance(meta, dict):
                    raise ValueError('备份包 meta.json 格式非法')
                uploads_map = {}
                for n in names:
                    if not n.startswith('uploads/') or n.endswith('/'):
                        continue
                    rel = _safe_upload_rel(n[len('uploads/'):])
                    uploads_map[rel] = zf.read(n)
        except WbakDecryptError:
            raise
        except Exception as exc:
            raise WbakDecryptError(
                f'备份包内容损坏或格式非法：{exc}',
                code='DECRYPT_FAILED',
            ) from exc
    finally:
        if os.path.exists(zip_path):
            os.remove(zip_path)

    # 校验值核对（损坏包拒绝）
    if meta.get('db_sha256'):
        if hashlib.sha256(db_bytes).hexdigest() != meta['db_sha256']:
            raise WbakDecryptError(
                '备份包校验失败：数据库内容与元信息不符（包可能损坏）',
                code='DECRYPT_FAILED',
            )
    if meta.get('uploads_sha256'):
        if not _uploads_hash_matches(meta['uploads_sha256'], uploads_map):
            raise WbakDecryptError(
                '备份包校验失败：附件内容与元信息不符（包可能损坏）',
                code='DECRYPT_FAILED',
            )

    if return_key_info:
        return meta, db_bytes, uploads_map, key_info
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


def restore_from_wbak(
    wbak_path,
    db_path,
    uploads_dir,
    backup_dir,
    source_password: Optional[str] = None,
    source_key_meta: Optional[dict] = None,
    key_meta_path: Optional[str] = None,
    preserve_local_accounts: bool = False,
    local_password: Optional[str] = None,
):
    """从 .wbak 完整恢复：解密校验 → pre_restore 快照 → 在线恢复 db + uploads → 可选账号/口令接管。

    调用方需先 db.session.remove() + db.engine.dispose()（恢复纪律）。
    返回 meta（含 key_meta_adopted / accounts_preserved / local_passphrase_preserved）。
    """
    if not _RESTORE_LOCK.acquire(blocking=False):
        raise ValueError('已有恢复任务正在执行，请稍后重试')
    try:
        return _restore_from_wbak_locked(
            wbak_path,
            db_path,
            uploads_dir,
            backup_dir,
            source_password=source_password,
            source_key_meta=source_key_meta,
            key_meta_path=key_meta_path,
            preserve_local_accounts=preserve_local_accounts,
            local_password=local_password,
        )
    finally:
        _RESTORE_LOCK.release()


def _restore_from_wbak_locked(
    wbak_path,
    db_path,
    uploads_dir,
    backup_dir,
    source_password: Optional[str] = None,
    source_key_meta: Optional[dict] = None,
    key_meta_path: Optional[str] = None,
    preserve_local_accounts: bool = False,
    local_password: Optional[str] = None,
):
    dest = tempfile.mkdtemp(prefix='wbak_restore_')
    stage_dir = ''
    db_existed = os.path.exists(db_path)
    try:
        meta, db_bytes, uploads_map, key_info = extract_wbak(
            wbak_path,
            dest,
            source_password=source_password,
            source_key_meta=source_key_meta,
            return_key_info=True,
        )
        for rel in uploads_map:
            _safe_upload_rel(rel)

        # SQLite header 核对（恢复前校验包完整性）
        if db_bytes[:16] != b'SQLite format 3\x00':
            raise WbakDecryptError(
                '备份包中的数据库文件不是有效的 SQLite 数据库（包可能损坏）',
                code='DECRYPT_FAILED',
            )

        source_db = os.path.join(dest, 'restore_source.db')
        with open(source_db, 'wb') as f:
            f.write(db_bytes)
        source_conn = sqlite3.connect(source_db, timeout=30)
        try:
            try:
                _sqlite_quick_check(source_conn, '备份包中的数据库完整性检查失败')
            except ValueError as exc:
                raise WbakDecryptError(str(exc), code='DECRYPT_FAILED') from exc
        finally:
            source_conn.close()

        # pre_restore 快照（可回退）
        os.makedirs(backup_dir, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        snapshot_path = ''
        local_accounts_snapshot = None
        if db_existed:
            snapshot_path = os.path.join(backup_dir, f'pre_restore_{ts}.db')
            _snapshot_sqlite(db_path, snapshot_path)
            if preserve_local_accounts:
                local_accounts_snapshot = _snapshot_local_accounts(snapshot_path)

        key_meta_adoption = None
        key_meta_final = None
        target_meta_path = ''
        original_meta_bytes = None
        prev_key = None
        prev_meta = None
        if key_info.get('cross_machine') and key_info.get('key_meta') and key_info.get('dek'):
            from utils.crypto import _default_meta_path, key_holder
            target_meta_path = key_meta_path or _default_meta_path()
            original_meta_bytes = _read_optional_bytes(target_meta_path)
            prev_key = key_holder.get_key_bytes() if key_holder.is_initialized else None
            prev_meta = key_holder.get_meta()
            key_meta_adoption = dict(key_info['key_meta'])

        # 本机原口令必须在恢复前通过当前本机密钥环境校验，避免误输入后把错误口令写进信封。
        if key_meta_adoption and local_password:
            _validate_local_startup_passphrase(
                local_password,
                prev_key,
                prev_meta,
                original_meta_bytes,
            )

        meta['accounts_requested'] = bool(preserve_local_accounts)
        meta['accounts_preserved'] = False
        meta['local_passphrase_preserved'] = False
        if key_meta_adoption:
            key_meta_final = dict(key_meta_adoption)
            if local_password:
                from utils.crypto import add_passphrase_envelope_to_meta

                key_meta_final = add_passphrase_envelope_to_meta(
                    key_meta_final,
                    key_info['dek'],
                    local_password,
                    label='本机保留口令',
                )
                meta['local_passphrase_preserved'] = True
        uploads_rollback = None
        key_meta_written = False
        key_holder_changed = False
        try:
            stage_dir = _stage_uploads(uploads_dir, uploads_map, ts)

            # 在线覆盖活库：Windows 下不替换文件、不删除运行中连接的 WAL/SHM
            _sqlite_online_backup(source_db, db_path)
            accounts_preserved = False
            if preserve_local_accounts and local_accounts_snapshot is not None:
                accounts_preserved = _restore_local_accounts_and_heal_fks(
                    db_path,
                    local_accounts_snapshot,
                )
                if not accounts_preserved:
                    raise WbakRestoreError(
                        '恢复包缺少可保留的 users/roles 表结构，已中止恢复',
                        code='ACCOUNT_PRESERVE_FAILED',
                    )
            restored_conn = sqlite3.connect(db_path, timeout=30)
            try:
                _sqlite_quick_check(restored_conn, '恢复后的数据库完整性检查失败')
            finally:
                restored_conn.close()
            meta['accounts_preserved'] = bool(accounts_preserved)

            uploads_rollback = _install_uploads_stage(uploads_dir, stage_dir, ts)
            stage_dir = ''
            if key_meta_adoption:
                if original_meta_bytes is not None:
                    try:
                        _restore_optional_file(
                            os.path.join(backup_dir, f'key_meta_pre_restore_{ts}.json'),
                            original_meta_bytes,
                        )
                    except Exception as exc:
                        raise OSError('无法保存 key_meta.json 恢复前备份，已中止恢复') from exc
                from utils.crypto import key_holder, save_key_meta
                save_key_meta(key_meta_final, meta_path=target_meta_path)
                key_meta_written = True
                key_holder.adopt_key(key_info['dek'], key_meta_final)
                key_holder_changed = True
                meta['key_meta_adopted'] = True
        except Exception:
            if key_holder_changed:
                try:
                    from utils.crypto import key_holder
                    if prev_key is not None:
                        key_holder.adopt_key(prev_key, prev_meta)
                    else:
                        key_holder.lock()
                except Exception:
                    pass
            if key_meta_written:
                try:
                    _restore_optional_file(target_meta_path, original_meta_bytes)
                except Exception:
                    pass
            if uploads_rollback:
                try:
                    _rollback_uploads_install(uploads_dir, uploads_rollback)
                except Exception:
                    pass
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


def _validate_local_startup_passphrase(local_password, prev_key, prev_meta, original_meta_bytes):
    """确认用户输入的确是当前本机启动口令；不修改内存密钥或磁盘元信息。"""
    if not local_password:
        return
    if not isinstance(local_password, str):
        raise WbakRestoreError(
            '本机原启动口令格式非法',
            code='WRONG_LOCAL_PASSPHRASE',
        )
    current_meta = prev_meta
    if not current_meta and original_meta_bytes:
        try:
            current_meta = sanitize_key_meta(
                json.loads(original_meta_bytes.decode('utf-8-sig'))
            )
        except Exception:
            current_meta = None
    from utils.crypto import derive_dek_from_meta

    derived = derive_dek_from_meta(local_password, current_meta or {})
    if derived is None:
        raise WbakRestoreError(
            '本机原启动口令不正确，未执行恢复；请重新输入，或留空以沿用源备份包口令',
            code='WRONG_LOCAL_PASSPHRASE',
        )
    if prev_key is not None and not hmac.compare_digest(derived, prev_key):
        raise WbakRestoreError(
            '本机原启动口令与当前密钥不匹配，未执行恢复；请重新输入，或留空以沿用源备份包口令',
            code='WRONG_LOCAL_PASSPHRASE',
        )
    if prev_key is None and not (current_meta or {}).get('check_token'):
        raise WbakRestoreError(
            '当前本机 key_meta.json 缺少校验令牌，无法确认原启动口令；请留空或先完成本机解锁',
            code='WRONG_LOCAL_PASSPHRASE',
        )


def _snapshot_local_accounts(db_path):
    """读取目标机当前 roles 与 users 快照；没有有效启用账号时返回 None，避免空账号锁死。"""
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        tables = {
            str(row[0]).lower()
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND lower(name) IN ('roles', 'users')"
            ).fetchall()
        }
        if 'roles' not in tables or 'users' not in tables:
            return None
        role_cols = [
            row[1] for row in conn.execute('PRAGMA table_info("roles")').fetchall()
        ]
        user_cols = [
            row[1] for row in conn.execute('PRAGMA table_info("users")').fetchall()
        ]
        if not role_cols or not user_cols:
            return None
        role_rows = conn.execute(
            'SELECT ' + ', '.join(_quote_ident(col) for col in role_cols) + ' FROM "roles"'
        ).fetchall()
        user_rows = conn.execute(
            'SELECT ' + ', '.join(_quote_ident(col) for col in user_cols) + ' FROM "users"'
        ).fetchall()
        if not user_rows:
            return None
        if 'is_active' in user_cols:
            active_idx = user_cols.index('is_active')
            if not any(bool(row[active_idx]) for row in user_rows):
                return None
        return {
            'roles': {'cols': role_cols, 'rows': role_rows},
            'users': {'cols': user_cols, 'rows': user_rows},
        }
    finally:
        conn.close()


def _restore_local_accounts_and_heal_fks(db_path, snapshot):
    """在单事务内成对回写目标机 roles + users，并清理可空的悬空账号外键。"""
    if not snapshot:
        return False
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        tables = {
            str(row[0]).lower()
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND lower(name) IN ('roles', 'users')"
            ).fetchall()
        }
        if 'roles' not in tables or 'users' not in tables:
            return False

        dst_role_cols = [
            row[1] for row in conn.execute('PRAGMA table_info("roles")').fetchall()
        ]
        dst_user_cols = [
            row[1] for row in conn.execute('PRAGMA table_info("users")').fetchall()
        ]
        role_common = [c for c in snapshot['roles']['cols'] if c in dst_role_cols]
        user_common = [c for c in snapshot['users']['cols'] if c in dst_user_cols]
        if not {'id', 'username', 'password_hash'}.issubset(set(user_common)):
            return False
        if snapshot['roles']['rows'] and 'id' not in role_common:
            return False
        if ('role_id' in snapshot['users']['cols']
                and 'role_id' not in user_common):
            return False

        role_idx = [snapshot['roles']['cols'].index(c) for c in role_common]
        user_idx = [snapshot['users']['cols'].index(c) for c in user_common]

        all_tables = [
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        account_fk_refs = []
        for tbl in all_tables:
            if str(tbl).lower() in ('users', 'roles'):
                continue
            fk_rows = conn.execute(
                f'PRAGMA foreign_key_list({_quote_ident(tbl)})'
            ).fetchall()
            if not fk_rows:
                continue
            col_notnull = {
                row[1]: bool(row[3])
                for row in conn.execute(
                    f'PRAGMA table_info({_quote_ident(tbl)})'
                ).fetchall()
            }
            for fk in fk_rows:
                parent = str(fk[2] or '').strip('"').lower()
                target_col = str(fk[4] or 'id').strip('"').lower()
                if parent in ('users', 'roles') and target_col == 'id':
                    from_col = fk[3]
                    account_fk_refs.append(
                        (tbl, from_col, col_notnull.get(from_col, False), parent)
                    )

        conn.execute('PRAGMA foreign_keys=OFF')
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.execute('DELETE FROM "users"')
            conn.execute('DELETE FROM "roles"')

            if role_common and snapshot['roles']['rows']:
                cols_sql = ', '.join(_quote_ident(c) for c in role_common)
                ph_sql = ', '.join('?' for _ in role_common)
                conn.executemany(
                    f'INSERT INTO "roles" ({cols_sql}) VALUES ({ph_sql})',
                    [
                        tuple(row[i] for i in role_idx)
                        for row in snapshot['roles']['rows']
                    ],
                )

            cols_sql = ', '.join(_quote_ident(c) for c in user_common)
            ph_sql = ', '.join('?' for _ in user_common)
            conn.executemany(
                f'INSERT INTO "users" ({cols_sql}) VALUES ({ph_sql})',
                [
                    tuple(row[i] for i in user_idx)
                    for row in snapshot['users']['rows']
                ],
            )

            has_seq = conn.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='sqlite_sequence'"
            ).fetchone()
            if has_seq:
                for tbl, has_id in (
                    ('roles', 'id' in role_common),
                    ('users', 'id' in user_common),
                ):
                    if not has_id:
                        continue
                    max_id = conn.execute(
                        f'SELECT COALESCE(MAX(id), 0) FROM {_quote_ident(tbl)}'
                    ).fetchone()[0]
                    updated = conn.execute(
                        'UPDATE sqlite_sequence SET seq = ? WHERE name = ?',
                        (max_id, tbl),
                    ).rowcount
                    if not updated and max_id > 0:
                        conn.execute(
                            'INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)',
                            (tbl, max_id),
                        )

            for tbl, from_col, is_notnull, parent in account_fk_refs:
                if is_notnull:
                    continue
                conn.execute(
                    f'UPDATE {_quote_ident(tbl)} SET {_quote_ident(from_col)} = NULL '
                    f'WHERE {_quote_ident(from_col)} IS NOT NULL '
                    f'AND {_quote_ident(from_col)} NOT IN '
                    f'(SELECT id FROM {_quote_ident(parent)})'
                )

            account_violations = [
                row for row in conn.execute('PRAGMA foreign_key_check').fetchall()
                if str(row[0]).lower() in ('users', 'roles')
                or str(row[2]).lower() in ('users', 'roles')
            ]
            if account_violations:
                raise WbakRestoreError(
                    '保留本机账号角色后外键校验失败：'
                    f'{account_violations[0][0]} -> {account_violations[0][2]}',
                    code='ACCOUNT_PRESERVE_FAILED',
                )

            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            try:
                conn.execute('PRAGMA foreign_keys=ON')
            except Exception:
                pass
    finally:
        conn.close()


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


def _read_optional_bytes(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, 'rb') as f:
        return f.read()


def _restore_optional_file(path, original_bytes):
    if not path:
        return
    if original_bytes is None:
        if os.path.exists(path):
            os.remove(path)
        return
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = f'{path}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.restore.tmp'
    try:
        with open(tmp, 'wb') as f:
            f.write(original_bytes)
            f.flush()
            os.fsync(f.fileno())
        _replace_file_with_retry(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _install_uploads_stage(uploads_dir, stage_dir, ts):
    uploads_dir = os.path.abspath(uploads_dir)
    parent = os.path.dirname(uploads_dir)
    os.makedirs(parent, exist_ok=True)
    old_dir = f'{uploads_dir}.pre_restore_{ts}'
    if os.path.exists(old_dir):
        suffix = 1
        base_old = f'{old_dir}_{os.getpid()}'
        old_dir = base_old
        while os.path.exists(old_dir):
            old_dir = f'{base_old}_{suffix}'
            suffix += 1

    if not os.path.isdir(uploads_dir):
        if os.path.exists(uploads_dir):
            raise ValueError(f'附件目录路径异常（不是目录）：{uploads_dir}')
        os.replace(stage_dir, uploads_dir)
        return {'mode': 'created', 'old_dir': None}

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
        return {'mode': 'fallback', 'old_dir': old_dir}

    try:
        os.replace(stage_dir, uploads_dir)
    except Exception:
        try:
            os.replace(old_dir, uploads_dir)
        except OSError:
            try:
                shutil.move(old_dir, uploads_dir)
            except Exception:
                try:
                    shutil.copytree(old_dir, uploads_dir)
                except Exception:
                    pass
        raise
    return {'mode': 'renamed', 'old_dir': old_dir}


def _rollback_uploads_install(uploads_dir, state):
    """尽力撤销附件目录接管；失败时保留 pre_restore 目录供人工恢复。"""
    if not isinstance(state, dict):
        return
    uploads_dir = os.path.abspath(uploads_dir)
    mode = state.get('mode')
    old_dir = state.get('old_dir')

    if mode == 'created':
        if os.path.isdir(uploads_dir):
            shutil.rmtree(uploads_dir)
        elif os.path.exists(uploads_dir):
            os.remove(uploads_dir)
        return

    if mode == 'renamed':
        if os.path.isdir(uploads_dir):
            shutil.rmtree(uploads_dir)
        elif os.path.exists(uploads_dir):
            os.remove(uploads_dir)
        if old_dir and os.path.exists(old_dir):
            os.replace(old_dir, uploads_dir)
        return

    if mode == 'fallback':
        if old_dir and os.path.isdir(old_dir):
            os.makedirs(uploads_dir, exist_ok=True)
            _sync_uploads_from_stage(old_dir, uploads_dir)
            shutil.rmtree(old_dir, ignore_errors=True)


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
