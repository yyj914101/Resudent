#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Resudent 零硬件主备增量同步守护进程（Patch 193A · 5001 端口，纯标准库零依赖）。

核心安全红线：
1. 数据库走 sqlite3.Connection.backup() 在线快照 + gzip 传输，覆盖前备份 .pre_sync_bak 并清理 -wal/-shm 残留。
2. uploads/ 采用增量清单（路径 + 大小 + mtime）逐文件同步，杜绝全量 Zip 爆内存或超时。
3. 同步 secret.key 与 key_meta.json（支持多口令信封），硬编码禁止同步 license.key（按主机硬件独立授权）。
4. 绝不静默吞错：每次同步结果与报错实时落盘 sync_state.json，供桌面壳顶部红绿状态灯展示。
"""
import configparser
import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_FOLDER = "ShucunManagement"
DEFAULT_SYNC_PORT = 5001
DEFAULT_BIZ_PORT = 5000
DEFAULT_INTERVAL_SEC = 900  # 15 分钟
MIN_SYNC_TOKEN_LEN = 8
FORBIDDEN_SYNC_FILES = frozenset({"license.key"})
ALLOWED_META_FILES = ("secret.key", "key_meta.json")
_PULLBACK_LOCK = threading.RLock()
_LAN_PEER_NETWORKS = tuple(ipaddress.ip_network(cidr) for cidr in (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "100.64.0.0/10",
    "fc00::/7",
    "fe80::/10",
    "::1/128",
))


def get_data_dir():
    import data_dir_resolver

    return data_dir_resolver.resolve_server_data_dir()


def get_sync_config_path(data_dir=None):
    return os.path.join(data_dir or get_data_dir(), "sync_config.ini")


def get_state_path(data_dir=None):
    return os.path.join(data_dir or get_data_dir(), "sync_state.json")


def log_line(data_dir, message):
    """同步日志落盘（logs/sync_agent.log），失败时退回 stderr，绝不静默。"""
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n"
    try:
        log_dir = os.path.join(data_dir, "logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "sync_agent.log"), "a", encoding="utf-8") as f:
            f.write(line)
    except OSError:
        pass
    try:
        sys.stderr.write(line)
    except Exception:
        pass


def load_sync_config(data_dir=None):
    """读取 sync_config.ini（独立于 config.ini，不会被 run_server.py 覆写）。"""
    ddir = data_dir or get_data_dir()
    cfg_path = get_sync_config_path(ddir)
    cp = configparser.ConfigParser()
    cp.optionxform = str
    if os.path.exists(cfg_path):
        try:
            cp.read(cfg_path, encoding="utf-8-sig")
        except Exception:
            pass
    sec = "sync"
    return {
        "data_dir": ddir,
        "role": cp.get(sec, "role", fallback="standalone").strip().lower() if cp.has_section(sec) else "standalone",
        "peer_ip": cp.get(sec, "peer_ip", fallback="").strip() if cp.has_section(sec) else "",
        "sync_port": int(cp.get(sec, "sync_port", fallback=str(DEFAULT_SYNC_PORT))) if cp.has_section(sec) else DEFAULT_SYNC_PORT,
        "biz_port": int(cp.get(sec, "biz_port", fallback=str(DEFAULT_BIZ_PORT))) if cp.has_section(sec) else DEFAULT_BIZ_PORT,
        "sync_token": cp.get(sec, "sync_token", fallback="").strip() if cp.has_section(sec) else "",
        "interval_sec": int(cp.get(sec, "interval_sec", fallback=str(DEFAULT_INTERVAL_SEC))) if cp.has_section(sec) else DEFAULT_INTERVAL_SEC,
    }


def save_sync_config(cfg, data_dir=None):
    ddir = data_dir or cfg.get("data_dir") or get_data_dir()
    os.makedirs(ddir, exist_ok=True)
    cp = configparser.ConfigParser()
    cp.optionxform = str
    cp.add_section("sync")
    cp.set("sync", "role", str(cfg.get("role", "standalone")))
    cp.set("sync", "peer_ip", str(cfg.get("peer_ip", "")))
    cp.set("sync", "sync_port", str(cfg.get("sync_port", DEFAULT_SYNC_PORT)))
    cp.set("sync", "biz_port", str(cfg.get("biz_port", DEFAULT_BIZ_PORT)))
    cp.set("sync", "sync_token", str(cfg.get("sync_token", "")))
    cp.set("sync", "interval_sec", str(cfg.get("interval_sec", DEFAULT_INTERVAL_SEC)))
    with open(get_sync_config_path(ddir), "w", encoding="utf-8") as f:
        cp.write(f)


def load_state(data_dir=None):
    path = get_state_path(data_dir)
    default = {
        "epoch": 0,
        "emergency_active": False,
        "last_sync_at": 0,
        "last_sync_ok": None,
        "last_error": "",
        "peer_online": False,
    }
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                default.update(loaded)
        except Exception:
            pass
    return default


def save_state(state, data_dir=None):
    ddir = data_dir or get_data_dir()
    os.makedirs(ddir, exist_ok=True)
    path = get_state_path(ddir)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def is_port_open(host, port, timeout=1.5):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _safe_rel_path(rel_path):
    raw = str(rel_path or "").replace("\\", "/").strip()
    # Windows 盘符（C:foo）会被 os.path.join 当成新根，必须显式拒绝
    if not raw or raw.startswith("/") or ":" in raw or raw.startswith("~"):
        raise ValueError(f"非法相对路径：{rel_path}")
    norm = os.path.normpath(raw).replace("\\", "/")
    if norm in (".", "..") or norm.startswith("/") or norm.startswith("../") or "/../" in norm:
        raise ValueError(f"非法相对路径：{rel_path}")
    return norm


def _uploads_file_path(data_dir, rel_path):
    """把清单相对路径解析到 uploads/ 内，realpath 校验防穿越/盘符逃逸。"""
    rel = _safe_rel_path(rel_path)
    base = os.path.realpath(os.path.join(data_dir, "uploads"))
    target = os.path.realpath(os.path.join(base, *rel.split("/")))
    try:
        if os.path.commonpath([base, target]) != base:
            raise ValueError(f"附件路径越界：{rel_path}")
    except ValueError as exc:
        raise ValueError(f"附件路径越界：{rel_path}") from exc
    return target


def build_uploads_manifest(data_dir):
    uploads_dir = os.path.join(data_dir, "uploads")
    manifest = {}
    if not os.path.isdir(uploads_dir):
        return manifest
    for root, _, files in os.walk(uploads_dir):
        for fname in files:
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, uploads_dir).replace("\\", "/")
            try:
                st = os.stat(full)
                manifest[rel] = {"size": st.st_size, "mtime": int(st.st_mtime)}
            except OSError:
                continue
    return manifest



def get_db_path(data_dir):
    """返回真实业务数据库路径（<data_dir>/data/shucun.db）。"""
    return os.path.join(data_dir, "data", "shucun.db")


def inspect_db_file(db_path):
    """只读提取 SQLite 核心业务摘要与抗 last_login 噪声的业务指纹（Patch 214）。"""
    summary = {
        "exists": False,
        "db_mtime": 0.0,
        "db_size": 0,
        "counts": {"users": 0, "roles": 0, "residents": 0, "operation_logs": 0},
        "max_op_log_id": 0,
        "biz_fingerprint": "",
    }
    if not db_path or not os.path.exists(db_path):
        return summary
    try:
        st = os.stat(db_path)
        summary["exists"] = True
        summary["db_mtime"] = float(st.st_mtime)
        summary["db_size"] = int(st.st_size)
    except OSError:
        return summary

    conn = None
    try:
        conn = sqlite3.connect(db_path, timeout=5)
        cur = conn.cursor()
        tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        counts = summary["counts"]
        for tbl in ("users", "roles", "residents", "operation_logs"):
            if tbl in tables:
                try:
                    counts[tbl] = int(cur.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0] or 0)
                except Exception:
                    counts[tbl] = 0
        if "operation_logs" in tables:
            try:
                summary["max_op_log_id"] = int(
                    cur.execute("SELECT COALESCE(MAX(id), 0) FROM operation_logs").fetchone()[0] or 0
                )
            except Exception:
                summary["max_op_log_id"] = 0

        # 业务指纹：包含 roles 全字段、users 非登录态字段、核心表计数与最大日志 ID（排除 last_login/last_active 噪声）
        roles_rows = []
        if "roles" in tables:
            try:
                roles_rows = cur.execute(
                    "SELECT id, name, COALESCE(description, ''), COALESCE(permissions, ''), COALESCE(is_system, 0) "
                    "FROM roles ORDER BY id"
                ).fetchall()
            except Exception:
                roles_rows = []
        users_rows = []
        if "users" in tables:
            try:
                users_rows = cur.execute(
                    "SELECT id, username, COALESCE(real_name, ''), COALESCE(role_id, 0), COALESCE(is_active, 1) "
                    "FROM users ORDER BY id"
                ).fetchall()
            except Exception:
                users_rows = []

        all_table_stats = {}
        for tbl in sorted(tables):
            if tbl.startswith("sqlite_"):
                continue
            qt = '"' + tbl.replace('"', '""') + '"'
            try:
                cnt = int(cur.execute(f"SELECT COUNT(*) FROM {qt}").fetchone()[0] or 0)
            except Exception:
                cnt = 0
            try:
                max_rid = int(cur.execute(f"SELECT COALESCE(MAX(rowid), 0) FROM {qt}").fetchone()[0] or 0)
            except Exception:
                max_rid = 0
            all_table_stats[tbl] = [cnt, max_rid]

        fp_payload = json.dumps(
            {
                "counts": counts,
                "max_op_log_id": summary["max_op_log_id"],
                "all_table_stats": all_table_stats,
                "roles": roles_rows,
                "users": users_rows,
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        summary["biz_fingerprint"] = hashlib.sha256(fp_payload).hexdigest()
    except Exception:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return summary


def collect_db_summary(data_dir):
    return inspect_db_file(get_db_path(data_dir))


def _is_snapshot_shrunk(local_summary, peer_summary, peer_epoch=1):
    """防空库/防缩水硬门禁：判断备机库是否相对主库为空或异常缩水。"""
    loc_exists = bool((local_summary or {}).get("exists"))
    if not loc_exists:
        return False, ""
    peer_exists = bool((peer_summary or {}).get("exists"))
    if not peer_exists:
        return True, "备机不存在业务数据库文件，已禁止覆盖主库"

    loc_c = (local_summary or {}).get("counts") or {}
    peer_c = (peer_summary or {}).get("counts") or {}
    loc_res = int(loc_c.get("residents", 0) or 0)
    peer_res = int(peer_c.get("residents", 0) or 0)
    loc_users = int(loc_c.get("users", 0) or 0)
    peer_users = int(peer_c.get("users", 0) or 0)
    loc_roles = int(loc_c.get("roles", 0) or 0)
    peer_roles = int(peer_c.get("roles", 0) or 0)
    loc_log = int((local_summary or {}).get("max_op_log_id", 0) or 0)
    peer_log = int((peer_summary or {}).get("max_op_log_id", 0) or 0)

    if loc_res > 0 and peer_res == 0:
        return True, f"备机居民台账为空（主库 {loc_res} 人 / 备机 0 人），已拒绝用空库覆盖主库"
    if loc_res >= 5 and peer_res < int(loc_res * 0.5):
        return True, f"备机居民数显著少于主库（主库 {loc_res} 人 / 备机 {peer_res} 人），已触发防缩水熔断"
    if int(peer_epoch or 0) == 0 and (loc_users > 1 or loc_roles > 2 or loc_res > 0):
        if peer_users <= 1 and peer_roles <= 2 and peer_res == 0:
            return True, "备机从未完成首次同步（epoch=0）且为空初始库，严禁覆盖主库"
    if loc_users > 1 and peer_users <= 1 and peer_log < loc_log:
        return True, f"备机账号数少于主库且审计日志落后（主库 {loc_users} 账号 / 备机 {peer_users} 账号），已拒绝覆盖"
    return False, ""


def evaluate_pullback_decision(local_summary, peer_status):
    """Patch 214 四态主备回迁硬门禁决策器。

    返回 dict:
      state: 'ok' | 'A_stop_only' | 'B_pullback' | 'C_stop_clear' | 'D_conflict_block'
      allow_pullback: bool
      allow_stop_only: bool
      reason: str
      comparison: str
    """
    peer_st = peer_status or {}
    peer_biz = bool(peer_st.get("biz_running"))
    peer_emg = bool(peer_st.get("emergency_active"))
    peer_epoch = int(peer_st.get("epoch", 0) or 0)
    peer_sum = peer_st.get("db_summary") or {}
    if not peer_sum and peer_st.get("db_mtime"):
        peer_sum = {"exists": True, "db_mtime": float(peer_st.get("db_mtime") or 0.0), "counts": {}}

    loc_c = (local_summary or {}).get("counts") or {}
    peer_c = peer_sum.get("counts") or {}
    comparison = (
        f"主库：居民 {loc_c.get('residents', 0)} / 账号 {loc_c.get('users', 0)} / 角色 {loc_c.get('roles', 0)}；"
        f"备机：居民 {peer_c.get('residents', 0)} / 账号 {peer_c.get('users', 0)} / 角色 {peer_c.get('roles', 0)}"
    )

    if not peer_biz and not peer_emg:
        return {
            "state": "ok",
            "allow_pullback": False,
            "allow_stop_only": False,
            "reason": "备机处于正常待命状态",
            "comparison": comparison,
        }

    baseline_fp = str(peer_st.get("last_synced_fingerprint") or "").strip()
    peer_fp = str(peer_sum.get("biz_fingerprint") or "").strip()
    local_fp = str((local_summary or {}).get("biz_fingerprint") or "").strip()

    if baseline_fp and peer_fp:
        has_real_writes = (peer_fp != baseline_fp)
    elif peer_fp and local_fp:
        has_real_writes = (peer_fp != local_fp) and (peer_epoch > 0)
    else:
        # 兼容老版本对端未返回业务指纹时的保守兜底：仅在显式应急态允许回迁
        has_real_writes = bool(peer_emg and peer_epoch > 0)

    shrunk, shrink_reason = _is_snapshot_shrunk(local_summary, peer_sum, peer_epoch=peer_epoch)

    if peer_emg:
        if shrunk:
            return {
                "state": "D_conflict_block",
                "allow_pullback": False,
                "allow_stop_only": False,
                "reason": f"{shrink_reason}（{comparison}）",
                "comparison": comparison,
            }
        if has_real_writes:
            return {
                "state": "B_pullback",
                "allow_pullback": True,
                "allow_stop_only": False,
                "reason": f"检测到备机在应急办公期间产生了新增业务数据，建议先远程关闭备机并一键回迁（{comparison}）",
                "comparison": comparison,
            }
        return {
            "state": "C_stop_clear",
            "allow_pullback": False,
            "allow_stop_only": True,
            "reason": f"备机应急期间无新增业务写入，只需远程关闭备机 5000 并清除应急标记，无需覆盖主库（{comparison}）",
            "comparison": comparison,
        }

    # peer_biz == True 且 peer_emg == False（未走正规应急流程）
    if has_real_writes and not shrunk:
        return {
            "state": "D_conflict_block",
            "allow_pullback": False,
            "allow_stop_only": False,
            "reason": f"检测到备机未进入应急模式却存在独立写入，已熔断禁止自动覆盖，请人工核对（{comparison}）",
            "comparison": comparison,
        }
    return {
        "state": "A_stop_only",
        "allow_pullback": False,
        "allow_stop_only": True,
        "reason": f"检测到备机 5000 业务服务被误启动（非应急态且无有效新增数据），请仅远程关闭备机 5000 恢复主备同步，严禁反向覆盖主库（{comparison}）",
        "comparison": comparison,
    }


def create_db_snapshot_gz(data_dir):
    """使用 SQLite 在线备份 API 导出一致的 shucun.db 快照并 gzip 压缩。"""
    db_path = get_db_path(data_dir)
    if not os.path.exists(db_path):
        return b""
    fd, tmp_db = tempfile.mkstemp(prefix="shucun_snap_", suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(db_path, timeout=30)
        dst = sqlite3.connect(tmp_db)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        with open(tmp_db, "rb") as f:
            return gzip.compress(f.read(), compresslevel=6)
    finally:
        if os.path.exists(tmp_db):
            os.remove(tmp_db)


def apply_db_snapshot_gz(data_dir, gz_bytes, biz_port=DEFAULT_BIZ_PORT, check_biz=True, guard_against_shrink=False):
    """安全写入快照到目标 shucun.db：先检查 5000 端口、留存 .pre_sync_bak、强制清理 -wal/-shm。"""
    if check_biz and is_port_open("127.0.0.1", biz_port, timeout=1.0):
        raise RuntimeError("本地业务服务正在运行，禁止覆盖数据库")
    if not gz_bytes:
        raise RuntimeError("收到的数据库快照为空")
    try:
        raw_db = gzip.decompress(gz_bytes)
    except (OSError, EOFError) as exc:
        raise RuntimeError(f"数据库快照解压失败：{exc}") from exc
    db_dir = os.path.join(data_dir, "data")
    os.makedirs(db_dir, exist_ok=True)
    db_path = os.path.join(db_dir, "shucun.db")
    tmp_db = db_path + ".incoming"
    try:
        with open(tmp_db, "wb") as f:
            f.write(raw_db)
        # 完整性校验：确保收到的 SQLite 文件未截断
        conn = sqlite3.connect(tmp_db)
        try:
            chk = conn.execute("PRAGMA quick_check").fetchone()
            if not chk or str(chk[0]).lower() != "ok":
                raise RuntimeError(f"收到的数据库快照校验失败：{chk}")
        finally:
            conn.close()
        if guard_against_shrink and os.path.exists(db_path):
            cur_sum = inspect_db_file(db_path)
            inc_sum = inspect_db_file(tmp_db)
            shrunk, reason = _is_snapshot_shrunk(cur_sum, inc_sum, peer_epoch=1)
            if shrunk:
                raise RuntimeError(f"防覆盖熔断：{reason}")
        if os.path.exists(db_path):
            shutil.copy2(db_path, db_path + ".pre_sync_bak")
        # 清理旧 WAL/SHM 残留，防止旧日志覆盖新主库
        for suffix in ("-wal", "-shm"):
            sidecar = db_path + suffix
            if os.path.exists(sidecar):
                try:
                    os.remove(sidecar)
                except OSError:
                    pass
        os.replace(tmp_db, db_path)
    finally:
        if os.path.exists(tmp_db):
            try:
                os.remove(tmp_db)
            except OSError:
                pass


def apply_uploads_file(data_dir, rel_path, payload, mtime=0):
    """写入单个附件（先 .part 再原子替换），路径严格限制在 uploads/ 内。"""
    dest = _uploads_file_path(data_dir, rel_path)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(payload)
    os.replace(tmp, dest)
    if mtime > 0:
        try:
            os.utime(dest, (mtime, mtime))
        except OSError:
            pass
    return dest


def stop_local_biz_service(biz_port=DEFAULT_BIZ_PORT, wait_seconds=20):
    """关闭本机业务服务（供对端一键回迁前腾出数据库），只操作固定服务名，不杀任意进程。"""
    if not is_port_open("127.0.0.1", biz_port, timeout=1.0):
        return True, "本机业务服务未运行"
    if sys.platform != "win32":
        return False, "当前系统不支持远程关闭业务服务，请手动关闭"
    try:
        subprocess.run(
            ["sc", "stop", "ShuCunManagementService"],
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        return False, f"调用 sc stop 失败：{exc}"
    deadline = time.time() + max(5, int(wait_seconds))
    while time.time() < deadline:
        if not is_port_open("127.0.0.1", biz_port, timeout=0.8):
            return True, "业务服务已关闭"
        time.sleep(1)
    return False, "业务服务关闭超时，请到本机手动关闭"


def restart_local_biz_service():
    """回迁完成后把业务服务重新拉起（仅 Windows，失败只记日志）。"""
    if sys.platform != "win32":
        return False
    try:
        subprocess.run(
            ["sc", "start", "ShuCunManagementService"],
            capture_output=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except Exception:
        return False


def perform_pullback(cfg, stop_local=True):
    """一键回迁完整动作：必要时先停本机业务服务 → 拉取备用机数据 → 再拉起业务服务。

    由同步服务（LocalSystem）执行，避免桌面壳非管理员权限无法停服务/写 ProgramData。
    """
    with _PULLBACK_LOCK:
        stopped = False
        try:
            if stop_local and is_port_open("127.0.0.1", cfg["biz_port"], timeout=1.0):
                ok, msg = stop_local_biz_service(cfg["biz_port"])
                if not ok:
                    return False, msg
                stopped = True
            return pull_from_peer(cfg)
        finally:
            if stopped:
                restart_local_biz_service()


def set_emergency_local(cfg, active=True):
    """写入应急标记：优先交给本机同步服务（有 ProgramData 写权限），失败再尝试直写。"""
    path = "/sync/mark-emergency" if active else "/sync/clear-emergency"
    try:
        peer_request("127.0.0.1", cfg["sync_port"], cfg["sync_token"], path,
                     method="POST", body_bytes=b"{}", timeout=8)
        return True, "已通过本机同步服务写入应急标记"
    except Exception as exc:
        st = load_state(cfg["data_dir"])
        st["emergency_active"] = bool(active)
        try:
            save_state(st, cfg["data_dir"])
            return True, f"已直接写入应急标记（{exc}）"
        except Exception as exc2:
            return False, f"无法写入应急标记：{exc} / {exc2}"


def collect_allowed_meta_files(data_dir):
    """收集允许同步的密钥与元数据文件（严格排除 license.key）。"""
    out = {}
    for name in ALLOWED_META_FILES:
        if name in FORBIDDEN_SYNC_FILES:
            continue
        fp = os.path.join(data_dir, name)
        if os.path.exists(fp):
            with open(fp, "rb") as f:
                out[name] = f.read().hex()
    return out


def apply_allowed_meta_files(data_dir, meta_hex_map):
    os.makedirs(data_dir, exist_ok=True)
    for name, hex_data in (meta_hex_map or {}).items():
        if name in FORBIDDEN_SYNC_FILES or name not in ALLOWED_META_FILES:
            continue
        fp = os.path.join(data_dir, name)
        tmp = fp + ".tmp"
        with open(tmp, "wb") as f:
            f.write(bytes.fromhex(hex_data))
        os.replace(tmp, fp)


def validate_lan_peer_ip(peer_ip):
    raw = str(peer_ip or "").strip()
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError as exc:
        raise ValueError("备用机地址必须为明确的局域网 IP，禁止域名或公网地址") from exc
    if not any(addr.version == net.version and addr in net for net in _LAN_PEER_NETWORKS):
        raise ValueError("备用机地址必须位于局域网或私有互联地址段，已拒绝向公网地址同步居民数据")
    return addr


def _open_direct_request(req, timeout=30):
    """始终绕过系统代理直连内网对端，避免居民数据被环境代理转发。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def peer_request(peer_ip, sync_port, token, path, method="GET", body_bytes=None, timeout=30):
    addr = validate_lan_peer_ip(peer_ip)
    host = f"[{addr}]" if addr.version == 6 else str(addr)
    url = f"http://{host}:{int(sync_port)}{path}"
    req = urllib.request.Request(url, data=body_bytes, method=method)
    req.add_header("X-Sync-Token", token or "")
    with _open_direct_request(req, timeout=timeout) as resp:
        return resp.read()


def _token_missing(cfg):
    return len(str(cfg.get("sync_token") or "").strip()) < MIN_SYNC_TOKEN_LEN


def sync_once_to_peer(cfg):
    """主机1单向增量推送至主机2（在线 DB 快照 + 增量 uploads + secret.key/key_meta.json）。"""
    ddir = cfg["data_dir"]
    peer_ip = cfg["peer_ip"]
    sync_port = cfg["sync_port"]
    token = cfg["sync_token"]
    state = load_state(ddir)

    if _token_missing(cfg):
        msg = f"同步密钥未配置或少于 {MIN_SYNC_TOKEN_LEN} 位，已拒绝同步"
        state.update({"last_sync_ok": False, "last_error": msg, "peer_online": False})
        save_state(state, ddir)
        log_line(ddir, msg)
        return False, msg
    if not peer_ip:
        state.update({"last_sync_ok": False, "last_error": "未配置备用机 IP", "peer_online": False})
        save_state(state, ddir)
        return False, "未配置备用机 IP"

    try:
        peer_status = json.loads(peer_request(peer_ip, sync_port, token, "/sync/status", timeout=8).decode("utf-8"))
        state["peer_online"] = True
        if peer_status.get("emergency_active"):
            msg = "备用机存在未回迁的应急数据，已自动暂停推送（防止覆盖新数据）"
            state.update({"last_sync_ok": False, "last_error": msg})
            save_state(state, ddir)
            return False, msg
        if peer_status.get("biz_running"):
            msg = "备用机业务服务正在运行，暂停推送"
            state.update({"last_sync_ok": False, "last_error": msg})
            save_state(state, ddir)
            return False, msg

        # 1. 推送数据库快照
        db_gz = create_db_snapshot_gz(ddir)
        if db_gz:
            peer_request(peer_ip, sync_port, token, "/sync/push-db", method="POST", body_bytes=db_gz, timeout=60)

        # 2. 推送允许的密钥/元数据（绝不含 license.key）
        meta_payload = json.dumps(collect_allowed_meta_files(ddir)).encode("utf-8")
        peer_request(peer_ip, sync_port, token, "/sync/push-meta", method="POST", body_bytes=meta_payload, timeout=15)

        # 3. 增量同步 uploads/（仅传输新增或大小/时间变化的文件）
        remote_manifest = json.loads(
            peer_request(peer_ip, sync_port, token, "/sync/uploads-manifest", timeout=15).decode("utf-8")
        )
        local_manifest = build_uploads_manifest(ddir)
        uploads_dir = os.path.join(ddir, "uploads")
        transferred = 0
        for rel, info in local_manifest.items():
            rem = remote_manifest.get(rel)
            if rem and rem.get("size") == info["size"] and rem.get("mtime") >= info["mtime"]:
                continue
            full = _uploads_file_path(ddir, rel)
            with open(full, "rb") as f:
                file_bytes = f.read()
            q = urllib.parse.urlencode({"rel": rel, "mtime": info["mtime"]})
            peer_request(peer_ip, sync_port, token, f"/sync/push-file?{q}", method="POST", body_bytes=file_bytes, timeout=60)
            transferred += 1

        loc_sum = collect_db_summary(ddir)
        state["epoch"] = int(state.get("epoch", 0)) + 1
        state["last_sync_at"] = int(time.time())
        state["last_sync_ok"] = True
        state["last_error"] = ""
        if loc_sum.get("biz_fingerprint"):
            state["last_synced_fingerprint"] = loc_sum["biz_fingerprint"]
        save_state(state, ddir)
        msg = f"同步成功（增量附件 {transferred} 个）"
        log_line(ddir, msg)
        return True, msg
    except Exception as exc:
        state["peer_online"] = False
        state["last_sync_ok"] = False
        state["last_error"] = str(exc)
        save_state(state, ddir)
        log_line(ddir, f"同步失败：{exc}")
        return False, str(exc)


def pull_from_peer(cfg, force=False):
    """主机1恢复时一键从主机2拉回应急期间的数据库、增量附件与密钥元数据，并清除主机2应急标记。"""
    with _PULLBACK_LOCK:
        return _pull_from_peer_locked(cfg, force=force)


def _pull_from_peer_locked(cfg, force=False):
    ddir = cfg["data_dir"]
    peer_ip = cfg["peer_ip"]
    sync_port = cfg["sync_port"]
    biz_port = cfg["biz_port"]
    token = cfg["sync_token"]

    if _token_missing(cfg):
        return False, f"同步密钥未配置或少于 {MIN_SYNC_TOKEN_LEN} 位，已拒绝回迁"
    peer_status = json.loads(peer_request(peer_ip, sync_port, token, "/sync/status", timeout=8).decode("utf-8"))
    if peer_status.get("biz_running"):
        return False, "服务大厅备用机业务服务仍在运行，请先关闭备用机服务端后再点一键回迁"
    if not force:
        if not peer_status.get("emergency_active"):
            return False, "备机未处于应急模式（emergency_active=false），禁止反向拉库覆盖主库；如备机误启动，请仅关闭备机 5000 服务"
        decision = evaluate_pullback_decision(collect_db_summary(ddir), peer_status)
        if decision["state"] == "D_conflict_block":
            return False, decision["reason"]
        if decision["state"] == "C_stop_clear":
            peer_request(peer_ip, sync_port, token, "/sync/clear-emergency", method="POST", body_bytes=b"{}", timeout=10)
            return True, "备机应急期间无新增业务写入，已清除应急标记并保留主库数据"

    db_gz = peer_request(peer_ip, sync_port, token, "/sync/pull-db", timeout=60)
    if db_gz:
        apply_db_snapshot_gz(ddir, db_gz, biz_port=biz_port, check_biz=True, guard_against_shrink=(not force))

    meta_bytes = peer_request(peer_ip, sync_port, token, "/sync/pull-meta", timeout=15)
    apply_allowed_meta_files(ddir, json.loads(meta_bytes.decode("utf-8")))

    remote_manifest = json.loads(
        peer_request(peer_ip, sync_port, token, "/sync/uploads-manifest", timeout=15).decode("utf-8")
    )
    local_manifest = build_uploads_manifest(ddir)
    uploads_dir = os.path.join(ddir, "uploads")
    pulled = 0
    for rel, info in remote_manifest.items():
        loc = local_manifest.get(rel)
        if loc and loc.get("size") == info["size"] and loc.get("mtime") >= info["mtime"]:
            continue
        _uploads_file_path(ddir, rel)
        q = urllib.parse.urlencode({"rel": rel})
        data = peer_request(peer_ip, sync_port, token, f"/sync/pull-file?{q}", timeout=60)
        apply_uploads_file(ddir, rel, data, mtime=int(info.get("mtime") or 0))
        pulled += 1

    peer_request(peer_ip, sync_port, token, "/sync/clear-emergency", method="POST", body_bytes=b"{}", timeout=10)
    state = load_state(ddir)
    state["last_sync_at"] = int(time.time())
    state["last_sync_ok"] = True
    state["last_error"] = ""
    save_state(state, ddir)
    msg = f"已成功从备用机拉回最新数据（含 {pulled} 个新增附件）"
    log_line(ddir, msg)
    return True, msg


def make_handler(cfg):
    ddir = cfg["data_dir"]
    token = cfg["sync_token"]
    biz_port = cfg["biz_port"]

    class SyncHandler(BaseHTTPRequestHandler):
        def _auth_ok(self):
            if not token:
                # 空密钥即“无鉴权”，任何内网机器都能推库；宁可拒服务也不放行
                return False
            hdr = self.headers.get("X-Sync-Token", "")
            return hmac.compare_digest(hdr, token)

        def _send_json(self, obj, code=200):
            payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if not self._auth_ok():
                self.send_error(403, "Invalid sync token")
                return
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/sync/status":
                st = load_state(ddir)
                st["role"] = cfg["role"]
                st["biz_running"] = is_port_open("127.0.0.1", biz_port, timeout=1.0)
                db_sum = collect_db_summary(ddir)
                st["db_mtime"] = db_sum.get("db_mtime", 0.0)
                st["db_summary"] = db_sum
                self._send_json(st)
            elif parsed.path == "/sync/pull-db":
                data = create_db_snapshot_gz(ddir)
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif parsed.path == "/sync/pull-meta":
                self._send_json(collect_allowed_meta_files(ddir))
            elif parsed.path == "/sync/uploads-manifest":
                self._send_json(build_uploads_manifest(ddir))
            elif parsed.path == "/sync/pull-file":
                qs = urllib.parse.parse_qs(parsed.query)
                try:
                    full = _uploads_file_path(ddir, (qs.get("rel") or [""])[0])
                    with open(full, "rb") as f:
                        data = f.read()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except Exception as exc:
                    self.send_error(404, str(exc))
            else:
                self.send_error(404)

        def do_POST(self):
            if not self._auth_ok():
                self.send_error(403, "Invalid sync token")
                return
            parsed = urllib.parse.urlparse(self.path)
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b""
            if parsed.path == "/sync/push-db":
                try:
                    apply_db_snapshot_gz(ddir, body, biz_port=biz_port, check_biz=True)
                    st = load_state(ddir)
                    db_sum = collect_db_summary(ddir)
                    st["epoch"] = int(st.get("epoch", 0)) + 1
                    st["last_sync_at"] = int(time.time())
                    st["last_sync_ok"] = True
                    st["last_error"] = ""
                    if db_sum.get("biz_fingerprint"):
                        st["last_synced_fingerprint"] = db_sum["biz_fingerprint"]
                    save_state(st, ddir)
                    self._send_json({"ok": True})
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, code=409)
            elif parsed.path == "/sync/push-meta":
                apply_allowed_meta_files(ddir, json.loads(body.decode("utf-8") or "{}"))
                self._send_json({"ok": True})
            elif parsed.path == "/sync/push-file":
                qs = urllib.parse.parse_qs(parsed.query)
                try:
                    rel = (qs.get("rel") or [""])[0]
                    mtime = int((qs.get("mtime") or ["0"])[0])
                    apply_uploads_file(ddir, rel, body, mtime=mtime)
                    self._send_json({"ok": True})
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, code=400)
            elif parsed.path == "/sync/mark-emergency":
                st = load_state(ddir)
                st["emergency_active"] = True
                save_state(st, ddir)
                self._send_json({"ok": True})
            elif parsed.path == "/sync/clear-emergency":
                st = load_state(ddir)
                st["emergency_active"] = False
                save_state(st, ddir)
                self._send_json({"ok": True})
            elif parsed.path == "/sync/pullback":
                ok, msg = perform_pullback(cfg, stop_local=True)
                log_line(ddir, f"一键回迁{'成功' if ok else '失败'}：{msg}")
                self._send_json({"ok": ok, "msg": msg}, code=200 if ok else 409)
            elif parsed.path == "/sync/stop-biz":
                ok, msg = stop_local_biz_service(biz_port)
                self._send_json({"ok": ok, "msg": msg}, code=200 if ok else 409)
            else:
                self.send_error(404)

        def log_message(self, fmt, *args):
            pass

    return SyncHandler


def _primary_loop(cfg, stop_event):
    interval = max(60, int(cfg.get("interval_sec", DEFAULT_INTERVAL_SEC)))
    # 启动后等待 15 秒再首轮同步，避开刚开机服务拉起窗口
    if stop_event.wait(15):
        return
    while not stop_event.is_set():
        if cfg.get("role") == "primary" and is_port_open("127.0.0.1", cfg["biz_port"], timeout=1.0):
            sync_once_to_peer(cfg)
        stop_event.wait(interval)


def _pullback_watch_loop(cfg, stop_event):
    """主机1服务自启时，若备用机存在未回迁应急数据则自动拉回，避免自启与回迁互锁。"""
    if _token_missing(cfg):
        return
    interval = max(30, min(int(cfg.get("interval_sec", DEFAULT_INTERVAL_SEC)), 300))
    if stop_event.wait(10):
        return
    while not stop_event.is_set():
        try:
            if cfg.get("role") == "primary" and cfg.get("peer_ip"):
                peer_st = json.loads(
                    peer_request(cfg["peer_ip"], cfg["sync_port"], cfg["sync_token"],
                                 "/sync/status", timeout=6).decode("utf-8")
                )
                if peer_st.get("biz_running"):
                    # 备用机仍在本机办公，绝不动它的库；等它停机后再回迁
                    pass
                elif peer_st.get("emergency_active"):
                    decision = evaluate_pullback_decision(collect_db_summary(cfg["data_dir"]), peer_st)
                    if decision["state"] == "B_pullback":
                        ok, msg = perform_pullback(cfg, stop_local=True)
                        log_line(cfg["data_dir"], f"自动回迁{'成功' if ok else '失败'}：{msg}")
                        if ok:
                            restart_local_biz_service()
                    elif decision["state"] == "C_stop_clear":
                        peer_request(cfg["peer_ip"], cfg["sync_port"], cfg["sync_token"],
                                     "/sync/clear-emergency", method="POST", body_bytes=b"{}", timeout=8)
                        log_line(cfg["data_dir"], "备机应急期间无新增业务写入，已自动清除应急标记并保留主库")
                    elif decision["state"] == "D_conflict_block":
                        log_line(cfg["data_dir"], f"自动回迁已熔断：{decision['reason']}")
        except Exception as exc:
            log_line(cfg["data_dir"], f"自动回迁检查异常：{exc}")
        stop_event.wait(interval)


def main():
    cfg = load_sync_config()
    os.makedirs(cfg["data_dir"], exist_ok=True)
    stop_event = threading.Event()
    if _token_missing(cfg):
        log_line(cfg["data_dir"], f"同步密钥未配置或少于 {MIN_SYNC_TOKEN_LEN} 位，5001 同步服务将拒绝所有请求")
    if cfg.get("role") == "primary" and cfg.get("peer_ip"):
        threading.Thread(target=_primary_loop, args=(cfg, stop_event), daemon=True).start()
        threading.Thread(target=_pullback_watch_loop, args=(cfg, stop_event), daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", cfg["sync_port"]), make_handler(cfg))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
