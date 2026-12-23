# -*- coding: utf-8 -*-
"""utils/system_updater.py — Patch 196 系统更新核心（Gitee 单向拉取 + 三道安全闸门 + 离线包兜底）。

设计原则：
1. 默认零后台外网请求：仅在管理员主动点击「检查更新」时向 Gitee 发起单向 HTTPS GET。
2. 三道硬闸门：MZ 可执行文件头校验（防 Gitee 跳登录页 HTML）→ SHA256 强校验 → SQLite 在线热备。
3. 零外部依赖：仅使用 Python 标准库（urllib / hashlib / sqlite3 / subprocess / configparser）。
"""
import configparser
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime

from utils.version import APP_VERSION
PROCESS_BOOT_ID = uuid.uuid4().hex
DEFAULT_UPDATE_REPO = 'twz4532/server-setup'
DEFAULT_UPDATE_CHANNEL = 'stable'
_USER_AGENT = 'Resudent-Updater/1.0 (+https://gitee.com/twz4532/server-setup)'
_SHA256_RE = re.compile(r'\b([0-9a-fA-F]{64})\b')
_SHA256_FULL_RE = re.compile(r'^[0-9a-fA-F]{64}$')
_MAX_INSTALLER_BYTES = 180 * 1024 * 1024  # 180MB 上限
_MAX_MANIFEST_BYTES = 2 * 1024 * 1024


def _windows_background_creation_flags():
    """返回可被 Win32 CreateProcessW 接受的无窗口后台进程标志。

    DETACHED_PROCESS 与 CREATE_NO_WINDOW 同属控制台创建方式，不能组合使用；
    升级跳板和进度窗只需要独立进程组以及隐藏控制台窗口。
    """
    return (
        getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x00000200)
        | getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
    )


def _is_https_url(url):
    try:
        parsed = urllib.parse.urlparse((url or '').strip())
        return parsed.scheme.lower() == 'https' and bool(parsed.hostname)
    except ValueError:
        return False


def _is_gitee_url(url):
    if not _is_https_url(url):
        return False
    try:
        host = (urllib.parse.urlparse(url).hostname or '').lower()
    except ValueError:
        return False
    return host == 'gitee.com' or host.endswith('.gitee.com')


def _validate_gitee_redirect(base_url, location):
    candidate = urllib.parse.urljoin(base_url, (location or '').strip())
    if not _is_gitee_url(candidate):
        raise ValueError('Gitee 更新请求禁止重定向到非 Gitee HTTPS 地址')
    return candidate


class _GiteeOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe_url = _validate_gitee_redirect(req.full_url, newurl)
        return super().redirect_request(req, fp, code, msg, headers, safe_url)


def _open_gitee_request(req, timeout):
    opener = urllib.request.build_opener(_GiteeOnlyRedirectHandler())
    return opener.open(req, timeout=timeout)


def _is_sha256(value):
    return bool(_SHA256_FULL_RE.fullmatch((value or '').strip()))


def _append_token(url, token):
    token = (token or '').strip()
    if not token or not _is_gitee_url(url):
        return url
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    if any(key == 'access_token' for key, _ in query):
        return url
    query.append(('access_token', token))
    return urllib.parse.urlunsplit((
        parts.scheme,
        parts.netloc,
        parts.path,
        urllib.parse.urlencode(query),
        parts.fragment,
    ))


def _asset_download_url(asset):
    if not isinstance(asset, dict):
        return ''
    return (
        asset.get('browser_download_url')
        or asset.get('download_url')
        or ''
    ).strip()


def _as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_channel(value):
    normalized = (value or '').strip().lower()
    return normalized if normalized in ('stable', 'beta') else ''


def _normalize_repo(raw):
    val = (raw or '').strip()
    if not val:
        return DEFAULT_UPDATE_REPO
    val = re.sub(r'^https?://gitee\.com/', '', val, flags=re.I)
    val = re.sub(r'\.git$', '', val, flags=re.I).strip('/')
    if '/' not in val:
        return DEFAULT_UPDATE_REPO
    parts = [p.strip() for p in val.split('/') if p.strip()]
    if len(parts) < 2:
        return DEFAULT_UPDATE_REPO
    return f'{parts[0]}/{parts[1]}'


def parse_version_tuple(ver):
    cleaned = re.sub(r'^[vV]+', '', str(ver or '').strip())
    nums = [int(x) for x in re.findall(r'\d+', cleaned)]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:4])


def compare_versions(v1, v2):
    """比较语义化版本号：v1 > v2 返回 1，相等返回 0，v1 < v2 返回 -1。"""
    t1 = parse_version_tuple(v1)
    t2 = parse_version_tuple(v2)
    return (t1 > t2) - (t1 < t2)


def load_update_config():
    """从 config.ini [update] 与 sync_config.ini [sync] 读取更新配置与本机部署角色。"""
    from config import BASE_DIR, DATA_DIR

    cfg = {
        'repo': DEFAULT_UPDATE_REPO,
        'channel': DEFAULT_UPDATE_CHANNEL,
        'token': '',
        'manifest_url': '',
        'deploy_role': 'standalone',
    }
    for ini_path in (os.path.join(BASE_DIR, 'config.ini'), os.path.join(DATA_DIR, 'config.ini')):
        if not os.path.isfile(ini_path):
            continue
        cp = configparser.ConfigParser(interpolation=None)
        try:
            cp.read(ini_path, encoding='utf-8-sig')
            if cp.has_section('update'):
                if cp.get('update', 'repo', fallback='').strip():
                    cfg['repo'] = _normalize_repo(cp.get('update', 'repo'))
                if cp.get('update', 'channel', fallback='').strip():
                    cfg['channel'] = cp.get('update', 'channel').strip().lower()
                if cp.get('update', 'token', fallback='').strip():
                    cfg['token'] = cp.get('update', 'token').strip()
                if cp.get('update', 'manifest_url', fallback='').strip():
                    cfg['manifest_url'] = cp.get('update', 'manifest_url').strip()
        except Exception:
            pass

    # 检测主备角色（Patch 204：优先当前生效的 DATA_DIR，再兼容旧版 ProgramData）
    sync_candidates = [os.path.join(DATA_DIR, 'sync_config.ini')]
    prog_data = os.environ.get('PROGRAMDATA', '').strip()
    if prog_data:
        legacy_sync = os.path.join(prog_data, 'ShucunManagement', 'sync_config.ini')
        if os.path.normcase(os.path.abspath(legacy_sync)) != os.path.normcase(os.path.abspath(sync_candidates[0])):
            sync_candidates.append(legacy_sync)
    for spath in sync_candidates:
        if not os.path.isfile(spath):
            continue
        cp = configparser.ConfigParser(interpolation=None)
        try:
            cp.read(spath, encoding='utf-8-sig')
            role = cp.get('sync', 'role', fallback='').strip().lower()
            if role == 'secondary':
                role = 'standby'
            if role in ('primary', 'standby', 'standalone'):
                cfg['deploy_role'] = role
                break
        except Exception:
            pass

    return cfg


def _http_get_json(url, timeout=15, token=''):
    if not _is_gitee_url(url):
        raise ValueError('更新清单地址必须为 Gitee HTTPS 地址')
    request_url = _append_token(url, token)
    req = urllib.request.Request(request_url, headers={
        'User-Agent': _USER_AGENT,
        'Accept': 'application/json',
    })
    with _open_gitee_request(req, timeout=timeout) as resp:
        raw_bytes = resp.read(_MAX_MANIFEST_BYTES + 1)
    if len(raw_bytes) > _MAX_MANIFEST_BYTES:
        raise ValueError('更新清单体积超过 2MB 安全上限')
    raw = raw_bytes.decode('utf-8', errors='replace')
    return json.loads(raw)


def _extract_sha256_from_text(text):
    if not text:
        return ''
    m = _SHA256_RE.search(text)
    return m.group(1).lower() if m else ''


def parse_gitee_release_payload(release_json, repo=DEFAULT_UPDATE_REPO, channel=DEFAULT_UPDATE_CHANNEL,
                                manifest_override=None):
    """将 Gitee Release JSON（及可选 latest.json 附件）归一化为统一更新清单。"""
    tag = (release_json.get('tag_name') or '').strip()
    version = re.sub(r'^[vV]+', '', tag) or ''
    body = (release_json.get('body') or '').strip()
    name = (release_json.get('name') or tag or '新版本').strip()
    published_at = (release_json.get('created_at') or '').strip()[:19].replace('T', ' ')
    assets = release_json.get('assets') or []

    exe_asset = None
    manifest_asset = None
    for a in assets:
        aname = (a.get('name') or '').strip()
        low = aname.lower()
        if low == 'latest.json':
            manifest_asset = a
        elif low.endswith('.exe') and ('server' in low or '服务端' in aname or exe_asset is None):
            exe_asset = a

    download_url = _asset_download_url(exe_asset)
    filename = (exe_asset.get('name') or '社区综合管理系统服务端_Setup.exe').strip() if exe_asset else ''
    size_bytes = _as_int(exe_asset.get('size') or 0) if exe_asset else 0
    sha256 = _extract_sha256_from_text(body)
    changelog_lines = [ln.strip() for ln in body.splitlines() if ln.strip() and not _SHA256_RE.search(ln)]
    manifest_channel = ''
    requested_channel = _normalize_channel(channel) or DEFAULT_UPDATE_CHANNEL

    if isinstance(manifest_override, dict):
        version = re.sub(r'^[vV]+', '', str(manifest_override.get('version') or '').strip())
        download_url = str(manifest_override.get('download_url') or '').strip()
        filename = str(manifest_override.get('filename') or '').strip()
        sha256 = str(manifest_override.get('sha256') or '').strip().lower()
        size_bytes = _as_int(manifest_override.get('size_bytes'), 0)
        changelog_value = manifest_override.get('changelog')
        if isinstance(changelog_value, list):
            changelog_lines = [str(x).strip() for x in changelog_value if str(x).strip()]
        elif isinstance(changelog_value, str):
            changelog_lines = [ln.strip() for ln in changelog_value.splitlines() if ln.strip()]
        else:
            changelog_lines = []
        manifest_channel = _normalize_channel(manifest_override.get('channel'))
        if manifest_override.get('released_at') or manifest_override.get('published_at'):
            published_at = str(
                manifest_override.get('released_at') or manifest_override.get('published_at')
            ).strip()[:19].replace('T', ' ')

    size_bytes = max(0, size_bytes)
    sha256 = (sha256 or '').strip().lower()
    if not filename and download_url:
        filename = os.path.basename(
            urllib.parse.unquote(urllib.parse.urlparse(download_url).path)
        ).strip()
    if not filename:
        filename = '社区综合管理系统服务端_Setup.exe'
    channel_match = (not manifest_channel) or manifest_channel == requested_channel
    security_errors = []
    if not _is_sha256(sha256):
        security_errors.append('更新清单缺少有效的 SHA256 校验值')
    if not _is_gitee_url(download_url):
        security_errors.append('安装包下载地址必须为 Gitee HTTPS 地址')
    if size_bytes <= 0:
        security_errors.append('更新清单缺少有效的安装包体积 size_bytes')
    if isinstance(manifest_override, dict) and not manifest_channel:
        security_errors.append('更新清单缺少有效的 channel 发布通道')
    if isinstance(manifest_override, dict) and not version:
        security_errors.append('更新清单缺少有效的 version 版本号')
    has_update = bool(version) and compare_versions(version, APP_VERSION) > 0 and channel_match
    return {
        'current_version': APP_VERSION,
        'latest_version': version or APP_VERSION,
        'has_update': has_update,
        'release_name': name,
        'published_at': published_at,
        'changelog': changelog_lines,
        'download_url': download_url,
        'filename': filename,
        'size_bytes': size_bytes,
        'sha256': sha256,
        'repo': repo,
        'channel': manifest_channel or requested_channel,
        'requested_channel': requested_channel,
        'channel_match': channel_match,
        'security_ready': not security_errors,
        'security_error': '；'.join(security_errors),
        'html_url': f'https://gitee.com/{repo}/releases',
        'has_manifest_asset': bool(manifest_asset),
    }


def check_gitee_latest(cfg=None, timeout=15):
    """按需向 Gitee 仓库发起单向 HTTPS GET 检查最新版本。"""
    cfg = cfg or load_update_config()
    repo = _normalize_repo(cfg.get('repo'))
    token = (cfg.get('token') or '').strip()
    channel = _normalize_channel(cfg.get('channel')) or DEFAULT_UPDATE_CHANNEL

    # 若显式配置了独立 manifest_url，优先直读清单 JSON
    if cfg.get('manifest_url'):
        try:
            mdata = _http_get_json(cfg['manifest_url'], timeout=timeout, token=token)
        except Exception as exc:
            raise ValueError(f'无法读取更新清单：{exc}') from exc
        if not isinstance(mdata, dict):
            raise ValueError('更新清单格式错误：顶层必须为 JSON 对象')
        info = parse_gitee_release_payload({}, repo=repo, channel=channel, manifest_override=mdata)
        info['deploy_role'] = cfg.get('deploy_role', 'standalone')
        info['manifest_error'] = ''
        return info

    api_url = f'https://gitee.com/api/v5/repos/{repo}/releases/latest'
    api_url = _append_token(api_url, token)

    try:
        release_json = _http_get_json(api_url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ValueError(f'Gitee 仓库 {repo} 尚未发布任何 Release（或私有仓库未配置只读令牌）') from exc
        if exc.code in (401, 403):
            raise ValueError(f'Gitee 访问被拒绝（HTTP {exc.code}），请检查仓库公开状态或只读令牌') from exc
        raise ValueError(f'连接 Gitee 检查更新失败（HTTP {exc.code}）') from exc
    except Exception as exc:
        raise ValueError(f'无法连接 Gitee 检查更新：{exc}') from exc

    if not isinstance(release_json, dict):
        raise ValueError('Gitee Release 响应格式错误：顶层必须为 JSON 对象')

    # 若 Release 附带 latest.json，必须成功读取后才允许执行在线升级
    manifest_override = None
    manifest_error = ''
    manifest_asset_found = False
    for a in (release_json.get('assets') or []):
        if (a.get('name') or '').strip().lower() == 'latest.json':
            manifest_asset_found = True
            murl = _asset_download_url(a)
            if murl:
                try:
                    manifest_override = _http_get_json(murl, timeout=timeout, token=token)
                    if not isinstance(manifest_override, dict):
                        manifest_error = 'latest.json 顶层必须为 JSON 对象'
                        manifest_override = None
                except Exception as exc:
                    manifest_error = f'latest.json 读取失败：{exc}'
            break
    if not manifest_asset_found and not manifest_error:
        manifest_error = 'Gitee Release 未附带 latest.json 更新清单'

    info = parse_gitee_release_payload(
        release_json, repo=repo, channel=channel, manifest_override=manifest_override
    )
    if manifest_error:
        info['security_ready'] = False
        info['security_error'] = '；'.join(
            x for x in (info.get('security_error'), manifest_error) if x
        )
    info['manifest_error'] = manifest_error
    info['deploy_role'] = cfg.get('deploy_role', 'standalone')
    return info


def verify_windows_installer(file_path, expected_sha256='', expected_size_bytes=None):
    """闸门 1 & 2：校验 Windows PE 文件头（MZ 魔数，防 Gitee 跳登录页 HTML）与 SHA256。"""
    if not file_path or not os.path.isfile(file_path):
        raise ValueError('安装包文件不存在')
    size = os.path.getsize(file_path)
    if size < 64:
        raise ValueError('安装包体积异常过小，可能下载不完整')
    if size > _MAX_INSTALLER_BYTES:
        raise ValueError('安装包体积超过安全上限（180MB）')

    h = hashlib.sha256()
    with open(file_path, 'rb') as f:
        header = f.read(64)
        if not header.startswith(b'MZ'):
            raise ValueError('安装包文件头校验失败（非 Windows 可执行程序，可能被目标站点拦截跳转至登录页，请改用离线升级包）')
        exp = (expected_sha256 or '').strip().lower()
        if not _is_sha256(exp):
            raise ValueError('缺少有效的 SHA256 校验值（必须为 64 位十六进制），已中止升级')
        if expected_size_bytes is not None and _as_int(expected_size_bytes, -1) > 0:
            if size != _as_int(expected_size_bytes):
                raise ValueError(
                    f'安装包大小校验不匹配（期望 {expected_size_bytes} 字节，实际 {size} 字节），已中止升级'
                )
        h.update(header)
        while True:
            chunk = f.read(256 * 1024)
            if not chunk:
                break
            h.update(chunk)

    actual_sha = h.hexdigest().lower()
    if actual_sha != exp:
        raise ValueError(f'安装包 SHA256 校验不匹配（期望 {exp[:12]}…，实际 {actual_sha[:12]}…），已中止升级')
    return {'sha256': actual_sha, 'size_bytes': size}


def download_installer(url, dest_dir, filename, expected_sha256='', token='', timeout=180,
                       expected_size_bytes=None):
    """流式下载安装包并强制执行 MZ 头与 SHA256 校验（失败自动清理坏文件）。"""
    if not _is_gitee_url(url):
        raise ValueError('安装包下载地址必须为 Gitee HTTPS 地址')
    if not _is_sha256(expected_sha256):
        raise ValueError('缺少有效的 SHA256 校验值，已拒绝下载安装包')
    os.makedirs(dest_dir, exist_ok=True)
    safe_name = re.sub(r'[\\/:*?"<>|]+', '_', (filename or 'ServerSetup.exe').strip())
    safe_name = safe_name.strip(' .')
    if not safe_name:
        safe_name = 'ServerSetup.exe'
    if not safe_name.lower().endswith('.exe'):
        safe_name += '.exe'
    part_path = os.path.join(dest_dir, safe_name + '.part')
    final_path = os.path.join(dest_dir, safe_name)

    dl_url = _append_token(url, token)

    req = urllib.request.Request(dl_url, headers={'User-Agent': _USER_AGENT})
    try:
        total = 0
        with _open_gitee_request(req, timeout=timeout) as resp:
            ctype = (resp.headers.get('Content-Type') or '').lower()
            if 'text/html' in ctype:
                raise ValueError('下载链接返回了网页（可能触发 Gitee 登录拦截），请浏览器手动下载后使用下方「离线升级包」上传')
            content_length = resp.headers.get('Content-Length')
            if content_length and expected_size_bytes is not None:
                if _as_int(content_length, -1) != _as_int(expected_size_bytes, -2):
                    raise ValueError('下载响应 Content-Length 与更新清单 size_bytes 不一致，已中止升级')
            with open(part_path, 'wb') as out:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > _MAX_INSTALLER_BYTES:
                        raise ValueError('下载文件超过 180MB 安全上限')
                    out.write(chunk)
        os.replace(part_path, final_path)
        meta = verify_windows_installer(
            final_path,
            expected_sha256=expected_sha256,
            expected_size_bytes=expected_size_bytes,
        )
        meta['path'] = final_path
        meta['filename'] = safe_name
        return meta
    except Exception:
        for p in (part_path, final_path):
            try:
                if os.path.isfile(p):
                    os.remove(p)
            except OSError:
                pass
        raise


def hot_backup_sqlite(db_path, backup_dir, old_ver=APP_VERSION, new_ver='new'):
    """闸门 3：使用 SQLite 在线备份 API（WAL 安全）在升级前强制热备数据库。"""
    if not db_path or not os.path.isfile(db_path):
        raise ValueError('未找到主数据库文件，无法执行升级前热备')
    os.makedirs(backup_dir, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    safe_old = re.sub(r'[^0-9A-Za-z._-]+', '', str(old_ver or APP_VERSION))
    safe_new = re.sub(r'[^0-9A-Za-z._-]+', '', str(new_ver or 'next'))
    fname = f'pre_upgrade_v{safe_old}_to_v{safe_new}_{ts}.db'
    dest = os.path.join(backup_dir, fname)

    try:
        src_conn = sqlite3.connect(db_path, timeout=30)
        dst_conn = sqlite3.connect(dest)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
    except Exception:
        try:
            if os.path.isfile(dest):
                os.remove(dest)
        except OSError:
            pass
        raise

    if not os.path.isfile(dest) or os.path.getsize(dest) == 0:
        raise ValueError('升级前数据库热备校验失败，已中止升级')
    return {
        'filename': fname,
        'path': dest,
        'size_bytes': os.path.getsize(dest),
    }


def list_pre_upgrade_backups(backup_dir, limit=10):
    if not backup_dir or not os.path.isdir(backup_dir):
        return []
    out = []
    for fname in os.listdir(backup_dir):
        if not (fname.startswith('pre_upgrade_') and fname.endswith('.db')):
            continue
        full = os.path.join(backup_dir, fname)
        if not os.path.isfile(full):
            continue
        st = os.stat(full)
        out.append({
            'filename': fname,
            'size_bytes': st.st_size,
            'created_at': datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
        })
    out.sort(key=lambda x: x['created_at'], reverse=True)
    return out[:limit]


def is_windows_admin():
    """检测当前进程是否具备 Windows 管理员/LocalSystem 权限。"""
    if os.name != 'nt':
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def resolve_install_dir():
    """推导当前服务端程序安装目录（冻结态取 exe 所在目录，源码态取仓库根目录）。"""
    import sys as _sys
    if getattr(_sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(_sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def make_attempt_id():
    return f"u-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:12]}"


def normalize_attempt_id(value):
    attempt_id = str(value or '').strip()
    if not attempt_id:
        return make_attempt_id()
    if not re.fullmatch(r'[A-Za-z0-9_-]{8,80}', attempt_id):
        raise ValueError('升级尝试标识格式错误')
    return attempt_id


def _update_log_paths(log_dir=None, create=True):
    if not log_dir:
        try:
            from config import DATA_DIR
            log_dir = os.path.join(DATA_DIR, 'logs')
        except Exception:
            log_dir = os.path.join(resolve_install_dir(), 'logs')
    if create:
        os.makedirs(log_dir, exist_ok=True)
    return (
        os.path.join(log_dir, 'update_install.log'),
        os.path.join(log_dir, 'update_last_result.json'),
    )


def update_progress_path(log_dir=None):
    """Patch 217：返回升级阶段进度状态文件路径（供 Session 1 进度窗轮询）。"""
    log_path, _ = _update_log_paths(log_dir=log_dir, create=False)
    return os.path.join(os.path.dirname(log_path), 'update_progress.json')


def _write_json_atomic(path, payload):
    """原子写入 UTF-8 JSON，避免进度窗读取到半截文件。"""
    temp_path = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(temp_path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(temp_path, path)
    except OSError:
        try:
            if os.path.isfile(temp_path):
                os.remove(temp_path)
        except OSError:
            pass
        raise


def _load_json_result(result_path):
    for encoding in ('utf-8-sig', 'utf-16', 'mbcs'):
        try:
            with open(result_path, 'r', encoding=encoding, errors='replace') as f:
                return json.load(f)
        except (UnicodeError, LookupError):
            continue
        except Exception:
            return None
    return None


def read_update_progress(log_dir=None, attempt_id=None):
    """读取与指定 attempt_id 匹配的升级阶段进度；旧进度或损坏文件返回 None。"""
    progress_path = update_progress_path(log_dir=log_dir)
    data = _load_json_result(progress_path)
    if not isinstance(data, dict):
        return None
    if attempt_id and str(data.get('attempt_id') or '') != str(attempt_id):
        return None
    data.setdefault('schema_version', 2)
    data.setdefault('attempt_id', '')
    data.setdefault('stage', '')
    data.setdefault('percent', 0)
    data.setdefault('target_version', '')
    data.setdefault('log_path', '')
    data.setdefault('message', '')
    return data


def read_last_install_result(log_dir=None, attempt_id=None):
    """读取最近一次静默覆盖安装的结果摘要（退出码、日志路径、尾部报错行）。"""
    log_path, result_path = _update_log_paths(log_dir=log_dir, create=False)
    if not os.path.isfile(result_path):
        return None
    data = _load_json_result(result_path)
    if not isinstance(data, dict):
        return None
    if attempt_id and str(data.get('attempt_id') or '') != str(attempt_id):
        return None
    data.setdefault('schema_version', 1)
    data.setdefault('attempt_id', '')
    data.setdefault('target_version', '')
    data.setdefault('succeeded', data.get('exit_code') == 0)
    data.setdefault('status', 'succeeded' if data.get('succeeded') else 'failed')
    tail = []
    actual_log = data.get('log_path') or log_path
    if actual_log and os.path.isfile(actual_log):
        try:
            with open(actual_log, 'r', encoding='utf-8', errors='replace') as lf:
                lines = [ln.strip() for ln in lf.readlines() if ln.strip()]
                tail = lines[-12:]
        except OSError:
            tail = []
    data['log_tail'] = tail
    return data


def _ps_quote(value):
    """转义 PowerShell 单引号字符串，不执行任何变量或子表达式。"""
    return str(value or '').replace("'", "''")


def _quote_windows_arg(value):
    text = str(value or '')
    if not text or not re.search(r'[\s"]', text):
        return text
    if '"' in text or '\r' in text or '\n' in text:
        raise ValueError('安装参数包含非法字符')
    return f'"{text}"'


def build_upgrade_runner_script():
    """生成 ASCII 批处理入口，仅负责转入同目录 PowerShell 跳板。"""
    lines = [
        '@echo off',
        'setlocal EnableExtensions',
        'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0upgrade_runner.ps1"',
        'exit /b %ERRORLEVEL%',
    ]
    return "\r\n".join(lines) + "\r\n"


def build_upgrade_runner_ps1(installer_path, install_dir, log_path, result_path,
                             target_version='', attempt_id='', progress_path=None):
    """生成升级跳板的 PowerShell 主体。

    只终止安装目录内的残留进程；仅恢复升级前本来就处于运行状态的服务。
    这样备用机在失败兜底时不会被误启动 5000 业务服务。
    Patch 217：同时按本次 attempt_id 写入 stopping / installing / restarting / failed 进度。
    """
    def q(value):
        return _ps_quote(value)

    resolved_progress = progress_path or os.path.join(
        os.path.dirname(result_path), 'update_progress.json'
    )
    lines = [
        "$ErrorActionPreference = 'SilentlyContinue'",
        f"$installer = '{q(installer_path)}'",
        f"$installDir = '{q(install_dir)}'",
        f"$logPath = '{q(log_path)}'",
        f"$resultPath = '{q(result_path)}'",
        f"$progressPath = '{q(resolved_progress)}'",
        f"$targetVersion = '{q(target_version)}'",
        f"$attemptId = '{q(attempt_id)}'",
        '',
        'function Write-ProgressState {',
        '  param([string]$Stage, [int]$Percent, [string]$Message, [object]$ExitCode = $null)',
        '  try {',
        '    $state = [ordered]@{',
        '      schema_version = 2',
        '      attempt_id = $attemptId',
        '      stage = $Stage',
        '      percent = $Percent',
        '      target_version = $targetVersion',
        '      log_path = $logPath',
        '      message = $Message',
        "      updated_at = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
        '    }',
        "    if ($null -ne $ExitCode) { $state['exit_code'] = [int]$ExitCode }",
        '    $state | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $progressPath -Encoding UTF8',
        '  } catch {}',
        '}',
        '',
        "Write-ProgressState -Stage 'stopping' -Percent 20 -Message '正在关闭旧版程序与后台服务…'",
        'Start-Sleep -Milliseconds 1800',
        '',
        'function Test-ServiceRunning([string]$name) {',
        '  try {',
        '    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue',
        "    return [bool]($svc -and $svc.Status -eq 'Running')",
        '  } catch { return $false }',
        '}',
        '',
        'function Stop-ServiceSafe([string]$name) {',
        '  try {',
        '    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue',
        "    if ($svc -and $svc.Status -ne 'Stopped') {",
        '      Stop-Service -Name $name -Force -ErrorAction SilentlyContinue',
        "      $svc.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(12))",
        '    }',
        '  } catch {}',
        '}',
        '',
        "$bizWasRunning = Test-ServiceRunning 'ShuCunManagementService'",
        "$syncWasRunning = Test-ServiceRunning 'ShuCunSyncAgent'",
        "Stop-ServiceSafe 'ShuCunSyncAgent'",
        "Stop-ServiceSafe 'ShuCunManagementService'",
        'Start-Sleep -Milliseconds 800',
        '',
        '$dirPrefix = $installDir.TrimEnd(\'\\\') + \'\\\'',
        'try {',
        '  Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |',
        '    Where-Object {',
        '      $_.ExecutablePath -and',
        '      $_.ExecutablePath.StartsWith($dirPrefix, [StringComparison]::OrdinalIgnoreCase)',
        '    } |',
        '    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }',
        '} catch {}',
        'Start-Sleep -Milliseconds 1200',
        "Write-ProgressState -Stage 'installing' -Percent 45 -Message '正在安装新版本，请勿关闭电脑…'",
        '',
        '$exitCode = 1',
        '$installerStarted = $false',
        'try {',
        "  $argList = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART',",
        "    '/CLOSEAPPLICATIONS', '/FORCECLOSEAPPLICATIONS', '/MERGETASKS=!firewall',",
        "    ('/DIR=' + $installDir), ('/LOG=' + $logPath))",
        '  $quoted = foreach ($arg in $argList) {',
        "    if ($arg -match '[\\s\"]') { '\"' + ($arg.Replace('\"', '\\\"')) + '\"' } else { $arg }",
        '  }',
        '  $psi = New-Object System.Diagnostics.ProcessStartInfo',
        '  $psi.FileName = $installer',
        '  $psi.Arguments = ($quoted -join \' \')',
        '  $psi.UseShellExecute = $false',
        '  $psi.CreateNoWindow = $true',
        '  $proc = [System.Diagnostics.Process]::Start($psi)',
        '  $installerStarted = [bool]$proc',
        '  if ($proc) {',
        '    $proc.WaitForExit()',
        '    $exitCode = [int]$proc.ExitCode',
        '  }',
        '} catch {',
        '  $exitCode = 1',
        '}',
        '',
        '$recovered = @()',
        'if ($exitCode -ne 0) {',
        "  if ($bizWasRunning) {",
        "    try { Start-Service -Name 'ShuCunManagementService' -ErrorAction Stop; $recovered += 'ShuCunManagementService' } catch {}",
        '  }',
        "  if ($syncWasRunning) {",
        "    try { Start-Service -Name 'ShuCunSyncAgent' -ErrorAction Stop; $recovered += 'ShuCunSyncAgent' } catch {}",
        '  }',
        '}',
        'if ($exitCode -eq 0) {',
        "  Write-ProgressState -Stage 'restarting' -Percent 90 -Message '安装完成，正在启动新版后台服务…'",
        '} else {',
        "  Write-ProgressState -Stage 'failed' -Percent 62 -Message '系统更新未完成' -ExitCode $exitCode",
        '}',
        '',
        '$result = [ordered]@{',
        '  schema_version = 2',
        '  attempt_id = $attemptId',
        '  target_version = $targetVersion',
        "  source = 'upgrade_runner'",
        '  install_dir = $installDir',
        '  log_path = $logPath',
        '  exit_code = $exitCode',
        '  succeeded = ($exitCode -eq 0)',
        "  status = $(if ($exitCode -eq 0) { 'succeeded' } else { 'failed' })",
        '  installer_started = $installerStarted',
        '  biz_was_running = $bizWasRunning',
        '  sync_was_running = $syncWasRunning',
        '  recovery_attempted = ($recovered.Count -gt 0)',
        '  recovered_services = @($recovered)',
        "  finished_at = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
        '}',
        'try {',
        '  $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $resultPath -Encoding UTF8',
        '} catch {}',
        'exit $exitCode',
    ]
    return "\r\n".join(lines) + "\r\n"


def _installer_base_args(installer_path, resolved_dir, log_path):
    return [
        installer_path,
        '/VERYSILENT',
        '/SUPPRESSMSGBOXES',
        '/NORESTART',
        '/CLOSEAPPLICATIONS',
        '/FORCECLOSEAPPLICATIONS',
        '/MERGETASKS=!firewall',
        f'/DIR={resolved_dir}',
        f'/LOG={log_path}',
    ]


def launch_silent_installer(installer_path, dry_run=False, install_dir=None, log_dir=None,
                            target_version='', attempt_id=''):
    """通过受限升级跳板或直接 UAC 提权已校验安装包执行静默覆盖升级。"""
    if not installer_path or not os.path.isfile(installer_path):
        raise ValueError('待执行的安装包不存在')
    resolved_dir = os.path.normpath(install_dir or resolve_install_dir())
    if len(resolved_dir) > 3:
        resolved_dir = resolved_dir.rstrip('\\/')
    attempt_id = normalize_attempt_id(attempt_id)
    log_path, result_path = _update_log_paths(log_dir=log_dir)
    progress_path = update_progress_path(log_dir=log_dir)
    cmd = _installer_base_args(installer_path, resolved_dir, log_path)
    if dry_run:
        return {
            'launched': False,
            'dry_run': True,
            'cmd': cmd,
            'attempt_id': attempt_id,
            'install_dir': resolved_dir,
            'log_path': log_path,
            'result_path': result_path,
            'progress_path': progress_path,
            'transport': 'dry-run',
        }
    if os.name != 'nt':
        raise ValueError('当前运行环境非 Windows 服务端，已完成校验与数据库热备，请在 Windows 生产主机执行自动覆盖安装')

    # Patch 217：真实执行前清除旧结果并写入本次 attempt_id 的初始进度；dry-run 不触碰文件。
    for old_path in (result_path, progress_path):
        try:
            if os.path.isfile(old_path):
                os.remove(old_path)
        except OSError:
            pass
    try:
        _write_json_atomic(progress_path, {
            'schema_version': 2,
            'attempt_id': attempt_id,
            'stage': 'stopping',
            'percent': 20,
            'target_version': str(target_version or ''),
            'log_path': log_path,
            'message': '已完成校验与数据库热备，正在准备关闭旧版程序与后台服务…',
            'updated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        })
    except OSError:
        pass

    if is_windows_admin():
        runner_dir = os.path.dirname(os.path.abspath(installer_path))
        runner_path = os.path.join(runner_dir, 'upgrade_runner.cmd')
        runner_ps1 = os.path.join(runner_dir, 'upgrade_runner.ps1')
        with open(runner_path, 'w', encoding='ascii', newline='') as rf:
            rf.write(build_upgrade_runner_script())
        with open(runner_ps1, 'w', encoding='utf-8-sig', newline='') as pf:
            pf.write(build_upgrade_runner_ps1(
                installer_path=installer_path,
                install_dir=resolved_dir,
                log_path=log_path,
                result_path=result_path,
                target_version=target_version,
                attempt_id=attempt_id,
                progress_path=progress_path,
            ))
        flags = _windows_background_creation_flags()
        subprocess.Popen(
            ['cmd.exe', '/c', runner_path],
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {
            'launched': True,
            'dry_run': False,
            'cmd': cmd,
            'runner_path': runner_path,
            'runner_ps1': runner_ps1,
            'attempt_id': attempt_id,
            'install_dir': resolved_dir,
            'log_path': log_path,
            'result_path': result_path,
            'progress_path': progress_path,
            'elevated': True,
            'transport': 'upgrade_runner',
        }

    # 非管理员（如 --console 启动）：仅提权已经校验的安装包，不提权用户可改写的批处理。
    uac_args = cmd[1:] + [
        f'/ATTEMPTID={attempt_id}',
        f'/TARGETVER={target_version or ""}',
    ]
    arg_line = ' '.join(_quote_windows_arg(arg) for arg in uac_args)
    try:
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, 'runas', installer_path, arg_line, None, 0
        )
    except Exception:
        rc = 0
    if rc <= 32:
        try:
            if os.path.isfile(progress_path):
                os.remove(progress_path)
        except OSError:
            pass
        raise ValueError(
            f'当前服务端未以管理员权限运行且 UAC 提权未通过，请右键“以管理员身份运行”已校验的安装包：{installer_path}'
        )
    return {
        'launched': True,
        'dry_run': False,
        'cmd': cmd,
        'attempt_id': attempt_id,
        'install_dir': resolved_dir,
        'log_path': log_path,
        'result_path': result_path,
        'progress_path': progress_path,
        'elevated': True,
        'transport': 'uac-installer',
    }
