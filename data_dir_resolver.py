#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""服务端统一数据根目录解析工具（Patch 204，纯标准库零依赖）。

解析优先级：
1. 环境变量 SHUCUN_DATA_DIR（显式覆盖，优先级最高）
2. 安装目录 config.ini 中的 [server] data_dir（安装向导写入或运维手工指定）
3. Windows 自动探测首个可用非 C 盘固定本地分区（如 D:\\ShucunManagementData）
4. 单分区电脑或非 Windows 环境回退到 %PROGRAMDATA%\\ShucunManagement
"""
from configparser import ConfigParser
import ctypes
import os
import shutil
import sys

APP_FOLDER = "ShucunManagement"
NON_C_DATA_FOLDER = "ShucunManagementData"
DRIVE_FIXED = 3
MIN_FREE_BYTES = 200 * 1024 * 1024  # 跳过小于 200MB 的系统恢复/EFI 分区


def get_app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.abspath(os.path.dirname(__file__))


def _normalize_data_dir(value, app_dir=None):
    value = os.path.expandvars(os.path.expanduser(str(value or "").strip()))
    if not value:
        return ""
    if not os.path.isabs(value):
        value = os.path.join(app_dir or get_app_dir(), value)
    return os.path.normpath(value)


def _read_config_data_dir(app_dir=None):
    base_dir = os.path.abspath(app_dir or get_app_dir())
    cfg_path = os.path.join(base_dir, "config.ini")
    if not os.path.isfile(cfg_path):
        return ""
    cp = ConfigParser(interpolation=None)
    cp.optionxform = str
    try:
        cp.read(cfg_path, encoding="utf-8-sig")
    except Exception:
        return ""
    for sec in ("server", "Server"):
        if not cp.has_section(sec):
            continue
        for key in ("data_dir", "DataDir"):
            val = cp.get(sec, key, fallback="").strip()
            if val:
                return _normalize_data_dir(val, base_dir)
    return ""


def _get_windows_drive_type(root_path):
    """返回 Win32 GetDriveTypeW 结果；非 Windows 环境返回 0。"""
    if sys.platform != "win32":
        return 0
    try:
        return int(ctypes.windll.kernel32.GetDriveTypeW(root_path))
    except Exception:
        return 0


def _is_writable_fixed_drive(root_path, min_free_bytes=MIN_FREE_BYTES):
    """检查固定盘可访问且空间充足；实际目录由安装器以管理员权限创建。"""
    if not os.path.isdir(root_path):
        return False
    try:
        usage = shutil.disk_usage(root_path)
        if usage.free < min_free_bytes:
            return False
    except OSError:
        return False

    return True


def detect_non_c_fixed_data_dir(
    drive_type_fn=None,
    writable_fn=None,
    folder_name=NON_C_DATA_FOLDER,
):
    """按 D..Z 顺序探测首个可用非 C 盘固定分区，找不到则返回空字符串。"""
    dtype_fn = drive_type_fn or _get_windows_drive_type
    check_fn = writable_fn or _is_writable_fixed_drive
    for code in range(ord("D"), ord("Z") + 1):
        letter = chr(code)
        root = f"{letter}:\\"
        if dtype_fn(root) != DRIVE_FIXED:
            continue
        if not check_fn(root):
            continue
        return os.path.join(root, folder_name)
    return ""


def get_fallback_programdata_dir():
    """单分区电脑或非 Windows 环境的默认回退目录。"""
    base = (
        os.environ.get("PROGRAMDATA")
        or os.environ.get("ALLUSERSPROFILE")
        or os.environ.get("LOCALAPPDATA")
        or os.path.expanduser("~")
    )
    return os.path.join(base, APP_FOLDER)


def get_legacy_data_dirs():
    """返回历史上可能存有业务数据的旧目录列表（按新旧优先级排列，去重）。"""
    candidates = []
    prog = (os.environ.get("PROGRAMDATA") or os.environ.get("ALLUSERSPROFILE") or "").strip()
    if prog:
        candidates.append(os.path.join(prog, APP_FOLDER))
    local = (os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")).strip()
    if local:
        candidates.append(os.path.join(local, APP_FOLDER))

    unique = []
    seen = set()
    for path in candidates:
        norm = os.path.normcase(os.path.abspath(path))
        if norm not in seen:
            seen.add(norm)
            unique.append(os.path.abspath(path))
    return unique


def resolve_server_data_dir(
    app_dir=None,
    platform_name=None,
    drive_type_fn=None,
    writable_fn=None,
):
    """解析服务端唯一数据根目录。"""
    app_base = os.path.abspath(app_dir or get_app_dir())
    override = os.environ.get("SHUCUN_DATA_DIR", "").strip()
    if override:
        return _normalize_data_dir(override, app_base)

    configured = _read_config_data_dir(app_dir=app_base)
    if configured:
        return configured

    plat = platform_name if platform_name is not None else sys.platform
    if plat == "win32":
        non_c = detect_non_c_fixed_data_dir(
            drive_type_fn=drive_type_fn,
            writable_fn=writable_fn,
        )
        if non_c:
            return os.path.normpath(non_c)

    return get_fallback_programdata_dir()
