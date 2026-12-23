# -*- coding: utf-8 -*-
"""构建后校验 Windows 文件版本，防止安装包或内部 exe 回退到 0.0.0.0。"""
import argparse
import ctypes
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.version import APP_VERSION


def read_file_version(path):
    """读取 Windows 版本资源的 FileVersion；无资源时返回空字符串。"""
    path = Path(path).resolve()
    if not path.is_file():
        raise FileNotFoundError(path)

    version_dll = ctypes.WinDLL("version")
    version_dll.GetFileVersionInfoSizeW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    version_dll.GetFileVersionInfoSizeW.restype = ctypes.c_ulong
    version_dll.GetFileVersionInfoW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    version_dll.GetFileVersionInfoW.restype = ctypes.c_bool
    version_dll.VerQueryValueW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint),
    ]
    version_dll.VerQueryValueW.restype = ctypes.c_bool

    ignored = ctypes.c_ulong()
    size = version_dll.GetFileVersionInfoSizeW(str(path), ctypes.byref(ignored))
    if not size:
        return ""
    buffer = ctypes.create_string_buffer(size)
    if not version_dll.GetFileVersionInfoW(str(path), 0, size, buffer):
        raise OSError(f"无法读取版本资源: {path}")

    # PyInstaller 写入中文语言代码页 080404B0，Inno Setup 写入语言中性
    # 代码页 000004B0。不能只查固定子块，否则安装包会被误判为无版本。
    translation = ctypes.c_void_p()
    translation_len = ctypes.c_uint()
    if version_dll.VerQueryValueW(
        buffer, r"\VarFileInfo\Translation",
        ctypes.byref(translation), ctypes.byref(translation_len),
    ):
        for offset in range(0, translation_len.value, 4):
            language, code_page = ctypes.cast(
                ctypes.c_void_p(translation.value + offset),
                ctypes.POINTER(ctypes.c_ushort * 2),
            ).contents
            pointer = ctypes.c_void_p()
            length = ctypes.c_uint()
            query = f"\\StringFileInfo\\{language:04x}{code_page:04x}\\FileVersion"
            if version_dll.VerQueryValueW(
                buffer, query, ctypes.byref(pointer), ctypes.byref(length),
            ):
                value = ctypes.wstring_at(pointer, length.value).rstrip("\x00").strip()
                if value:
                    return value
    return ""


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args(argv)

    failures = []
    for path in args.paths:
        actual = read_file_version(path)
        print(f"{path}: {actual or '<missing>'}")
        if actual != APP_VERSION:
            failures.append(f"{path}: expected {APP_VERSION}, got {actual or '<missing>'}")
    if failures:
        raise SystemExit("\n".join(["版本校验失败："] + failures))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
