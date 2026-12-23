#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ShuCun Management System server entry."""
import os
import shutil
import sqlite3
import sys
import time
from configparser import ConfigParser
from datetime import datetime
from io import StringIO

from utils.version import VERSION
APP_FOLDER = "ShucunManagement"
LEGACY_RUNTIME_DIRS = (
    "data",
    "uploads",
    "backups",
    "logs",
    "temp",
    "albums",
    "word_forms",
    "softtable_layouts",
)
LEGACY_ROOT_FILES = (
    "secret.key",
    "key_meta.json",
    "license.key",
    "license_state.json",
    "device_key.pem.enc",
    "sync_config.ini",
    "sync_state.json",
    "emergency_mode.flag",
    "config.ini",
)


def get_app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.abspath(os.path.dirname(__file__))


APP_DIR = get_app_dir()
CONFIG_FILE = os.path.join(APP_DIR, "config.ini")


def _server_log_path():
    override = (os.environ.get("SHUCUN_SERVER_START_LOG") or "").strip()
    if override:
        return override
    try:
        base = get_user_data_dir()
    except Exception:
        base = get_legacy_data_dir()
    return os.path.join(base, "logs", "server_startup.log")


def _log_startup(stage, detail="", elapsed=None):
    """Patch 239：服务端启动分阶段日志（best-effort，不阻断启动）。"""
    try:
        path = _server_log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = "%s [server] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), stage)
        if elapsed is not None:
            line += " elapsed=%.2fs" % float(elapsed)
        if detail:
            line += " " + str(detail)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def get_user_data_dir():
    """统一数据目录：环境变量 > config.ini > 非 C 盘固定分区 > ProgramData。"""
    import data_dir_resolver

    return data_dir_resolver.resolve_server_data_dir(app_dir=APP_DIR)


def get_legacy_data_dir():
    """193A 之前的数据目录（%LOCALAPPDATA%\\ShucunManagement），保留兼容接口。"""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_FOLDER)


def get_legacy_data_dirs():
    """按新旧优先级返回历史数据目录。"""
    import data_dir_resolver

    return data_dir_resolver.get_legacy_data_dirs()


def _ignore_legacy_database(_dir, names):
    return {
        name for name in names
        if name in ("shucun.db", "shucun.db-wal", "shucun.db-shm")
    }


def _snapshot_legacy_database(src_db, target_db):
    """用 SQLite 在线备份生成一致快照，最后原子替换到目标库。"""
    temp_db = target_db + ".legacy-migrating"
    try:
        if os.path.exists(temp_db):
            os.remove(temp_db)
        src_conn = sqlite3.connect(src_db, timeout=30)
        dst_conn = sqlite3.connect(temp_db, timeout=30)
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
            check = dst_conn.execute("PRAGMA quick_check").fetchone()
            if not check or str(check[0]).lower() != "ok":
                raise RuntimeError(f"迁移库完整性检查失败：{check}")
        finally:
            dst_conn.close()
            src_conn.close()
        os.replace(temp_db, target_db)
    except Exception:
        try:
            if os.path.exists(temp_db):
                os.remove(temp_db)
        except OSError:
            pass
        raise


def migrate_legacy_data_dir(paths):
    """升级接续：目标无库时把旧 C 盘运行数据完整复制到新目录。

    旧目录只复制、不删除。数据库放在最后一步快照落盘，确保前序附件/配置复制
    失败时不会留下目标库并误以为迁移已完成。
    """
    target_db = os.path.join(paths["db_dir"], "shucun.db")
    if os.path.exists(target_db):
        return False
    target = os.path.abspath(paths["data_dir"])
    target_norm = os.path.normcase(target)

    legacy = ""
    legacy_db = ""
    for candidate in get_legacy_data_dirs():
        candidate = os.path.abspath(candidate)
        if os.path.normcase(candidate) == target_norm:
            continue
        candidate_db = os.path.join(candidate, "data", "shucun.db")
        if os.path.isfile(candidate_db):
            legacy = candidate
            legacy_db = candidate_db
            break
    if not legacy:
        return False

    try:
        os.makedirs(target, exist_ok=True)
        t_mig = time.perf_counter()
        _log_startup("legacy_migrate_begin", "from=%s to=%s" % (legacy, target))
        for sub in LEGACY_RUNTIME_DIRS:
            src = os.path.join(legacy, sub)
            dst = os.path.join(target, sub)
            if not os.path.isdir(src):
                continue
            ignore = _ignore_legacy_database if sub == "data" else None
            t_sub = time.perf_counter()
            shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore)
            _log_startup("legacy_migrate_dir", "dir=%s" % sub, elapsed=time.perf_counter() - t_sub)

        for name in LEGACY_ROOT_FILES:
            src = os.path.join(legacy, name)
            dst = os.path.join(target, name)
            if os.path.isfile(src) and not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(src, dst)

        # 数据库最后落盘：前序任一步失败时目标无库，下次启动仍会重试完整迁移。
        os.makedirs(paths["db_dir"], exist_ok=True)
        t_db = time.perf_counter()
        _snapshot_legacy_database(legacy_db, target_db)
        _log_startup("legacy_migrate_db", "db=%s" % target_db, elapsed=time.perf_counter() - t_db)
        _log_startup("legacy_migrate_done", elapsed=time.perf_counter() - t_mig)
    except Exception as exc:
        print(f"[迁移] 旧数据目录接续失败：{exc}", file=sys.stderr)
        raise RuntimeError(
            f"旧数据迁移失败，已阻止使用空库启动。旧目录保留：{legacy}；原因：{exc}"
        ) from exc

    print(f"[迁移] 已将旧数据目录 {legacy} 接续复制到 {target}（旧目录保留未删）")
    return True


def load_config():
    config = ConfigParser(interpolation=None)
    config.optionxform = str
    if not config.has_section("server"):
        config.add_section("server")
    config.set("server", "host", "0.0.0.0")
    config.set("server", "port", "5000")
    config.set("server", "debug", "false")

    if os.path.exists(CONFIG_FILE):
        config.read(CONFIG_FILE, encoding="utf-8-sig")

    # Keep config.ini intentionally small.
    compact = ConfigParser(interpolation=None)
    compact.optionxform = str
    compact.add_section("server")
    compact.set("server", "host", config.get("server", "host", fallback=config.get("Server", "host", fallback="0.0.0.0")))
    compact.set("server", "port", config.get("server", "port", fallback=config.get("Server", "port", fallback="5000")))
    compact.set("server", "debug", config.get("server", "debug", fallback=config.get("Server", "debug", fallback="false")))
    data_dir_cfg = config.get(
        "server", "data_dir",
        fallback=config.get("Server", "data_dir", fallback=""),
    ).strip()
    if data_dir_cfg:
        compact.set("server", "data_dir", data_dir_cfg)
    if config.has_section("update"):
        compact.add_section("update")
        for key, value in config.items("update"):
            compact.set("update", key, value)
    # 安装目录默认在 Program Files（非管理员不可写），回写失败不能阻断服务启动。
    # Patch 239：仅在紧凑内容确有变化时回写，避免每次启动重写 config.ini 触发杀软扫描。
    buf = StringIO()
    compact.write(buf)
    new_text = buf.getvalue()
    old_text = None
    try:
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r", encoding="utf-8-sig") as rf:
                old_text = rf.read()
    except OSError:
        old_text = None
    if old_text == new_text:
        return compact
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            f.write(new_text)
    except OSError as exc:
        print(f"[配置] config.ini 不可写，按内置默认值启动（{exc}）", file=sys.stderr)
    return compact


def ensure_user_dirs():
    data_dir = get_user_data_dir()
    paths = {
        "data_dir": data_dir,
        "db_dir": os.path.join(data_dir, "data"),
        "uploads": os.path.join(data_dir, "uploads"),
        "backups": os.path.join(data_dir, "backups"),
        "logs": os.path.join(data_dir, "logs"),
        "temp": os.path.join(data_dir, "temp"),
        "temp_exports": os.path.join(data_dir, "temp", "exports"),
        "temp_imports": os.path.join(data_dir, "temp", "imports"),
        "albums": os.path.join(data_dir, "albums"),
        "word_forms": os.path.join(data_dir, "word_forms"),
        "softtable_layouts": os.path.join(data_dir, "softtable_layouts"),
    }
    for path in paths.values():
        os.makedirs(path, exist_ok=True)
    return paths


def init_database(paths):
    db_path = os.path.join(paths["db_dir"], "shucun.db")
    if os.path.exists(db_path):
        return db_path

    seed_candidates = [
        os.path.join(APP_DIR, "seed", "shucun_seed.db"),
        os.path.join(APP_DIR, "shucun_seed.db"),
        os.path.join(APP_DIR, "shucun.db"),
    ]
    for src in seed_candidates:
        if os.path.exists(src):
            shutil.copy2(src, db_path)
            return db_path
    return db_path


def ensure_import_profiles_seeded(db_path):
    """Patch 193A：全新安装首次建库时若 import_profiles 为空，自动执行 m014_import_profiles.sql。"""
    if not db_path or not os.path.exists(db_path):
        return False
    import sqlite3
    # onedir 打包时 datas 落在 exe 同级的 _internal 下（sys._MEIPASS 指向它）；
    # onefile 解压后 _MEIPASS 是临时目录；源码态则在 APP_DIR。三条都要覆盖。
    resource_root = getattr(sys, "_MEIPASS", APP_DIR)
    sql_candidates = [
        os.path.join(APP_DIR, "scripts", "migrations", "m014_import_profiles.sql"),
        os.path.join(resource_root, "scripts", "migrations", "m014_import_profiles.sql"),
        os.path.join(APP_DIR, "_internal", "scripts", "migrations", "m014_import_profiles.sql"),
    ]
    sql_path = next((c for c in sql_candidates if os.path.exists(c)), "")
    if not sql_path:
        return False
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        cur = conn.cursor()
        exists = cur.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='import_profiles'"
        ).fetchone()
        if not exists:
            return False
        cnt = cur.execute("SELECT COUNT(*) FROM import_profiles").fetchone()[0]
        if cnt > 0:
            return False
        with open(sql_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        conn.commit()
        return True
    except Exception as exc:
        print(f"[初始化] 自动写入 import_profiles 失败（已忽略）：{exc}", file=sys.stderr)
        return False
    finally:
        conn.close()


def setup_environment(config):
    paths = ensure_user_dirs()
    migrate_legacy_data_dir(paths)
    db_path = init_database(paths)
    os.environ["SHUCUN_DATA_DIR"] = paths["data_dir"]
    os.environ["SHUCUN_DB_PATH"] = db_path
    os.environ["SHUCUN_UPLOAD_DIR"] = paths["uploads"]
    os.environ["SHUCUN_BACKUP_DIR"] = paths["backups"]
    os.environ["SHUCUN_TEMP_DIR"] = paths["temp"]
    os.environ["SHUCUN_LICENSE_FILE"] = os.path.join(paths["data_dir"], "license.key")
    os.environ["SHUCUN_PORT"] = config.get("server", "port", fallback="5000")
    return paths, db_path


def parse_bool(value):
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def print_startup_info(host, port, paths, db_path):
    print("=" * 58)
    print(f"  ShuCun Management System {VERSION}")
    print(f"  Start time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"  Config: {CONFIG_FILE}")
    print(f"  Data dir: {paths['data_dir']}")
    print(f"  Database: {db_path}")
    print(f"  Local URL: http://127.0.0.1:{port}")
    print(f"  LAN host: {host}:{port}")
    print("=" * 58)


def main():
    t0 = time.perf_counter()
    _log_startup("server_begin", "frozen=%s" % bool(getattr(sys, 'frozen', False)))
    config = load_config()
    _log_startup("config_loaded", elapsed=time.perf_counter() - t0)
    paths, db_path = setup_environment(config)
    _log_startup("env_ready", "port=%s" % config.get("server", "port", fallback="5000"),
                 elapsed=time.perf_counter() - t0)
    host = config.get("server", "host", fallback="0.0.0.0")
    port = int(config.get("server", "port", fallback="5000"))
    debug = parse_bool(config.get("server", "debug", fallback="false"))

    sys.path.insert(0, APP_DIR)
    from app import create_app

    app = create_app()
    _log_startup("app_created", elapsed=time.perf_counter() - t0)
    ensure_import_profiles_seeded(db_path)
    print_startup_info(host, port, paths, db_path)

    if getattr(sys, 'frozen', False):
        for _env_key in ('SHUCUN_DISABLE_CSRF', 'SHUCUN_DISABLE_PASSWORD_CHANGE'):
            if os.environ.get(_env_key) == '1':
                print(f'[安全] 打包生产环境已忽略危险开关 {_env_key}=1', file=sys.stderr)
                os.environ.pop(_env_key, None)

    if debug and not getattr(sys, 'frozen', False):
        # 仅非打包开发态且限定回环地址允许开启 Werkzeug Debugger
        app.run(host='127.0.0.1', port=port, debug=True)
    else:
        if debug:
            print('[安全] 打包运行环境已强制禁用 debug 模式，改用 waitress 启动', file=sys.stderr)
        from waitress import serve
        # Patch 215：提升 Waitress 并发线程数（默认仅 4），避免 SPA 切页与心跳/轮询排队阻塞
        _log_startup("waitress_listen", "host=%s port=%s threads=16" % (host, port),
                     elapsed=time.perf_counter() - t0)
        serve(app, host=host, port=port, threads=16, _quiet=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        log_targets = [
            os.path.join(APP_DIR, "server_startup_error.log"),
            os.path.join(get_user_data_dir(), "logs", "server_startup_error.log"),
        ]
        for log_path in log_targets:
            try:
                os.makedirs(os.path.dirname(log_path), exist_ok=True)
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write("\n" + "=" * 80 + "\n")
                    f.write(datetime.now().strftime("%Y-%m-%d %H:%M:%S") + "\n")
                    traceback.print_exc(file=f)
            except Exception:
                pass
        raise
