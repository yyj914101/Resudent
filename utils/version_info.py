# -*- coding: utf-8 -*-
"""Windows 可执行文件版本资源生成器。

PyInstaller 的 ``version`` 参数需要 ``VSVersionInfo`` 对象或文本文件。
本模块把 ``utils/version.py`` 的唯一版本真源转换为该对象，避免 exe 属性
长期显示 ``0.0.0.0``。仅构建阶段使用，不进入运行期业务导入链。
"""
import re

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

from utils.version import APP_VERSION


PRODUCT_NAME = "社区综合管理系统"
COMPANY_NAME = "Workbuddy"


def version_tuple(version=APP_VERSION):
    """把 ``2.45.5`` 转为 Windows 固定版本四元组 ``(2, 45, 5, 0)``。"""
    raw = str(version or "").strip().lstrip("vV")
    if not re.fullmatch(r"\d+(?:\.\d+){0,3}", raw):
        raise ValueError(f"Windows 文件版本必须为 1-4 段数字: {version!r}")
    parts = [int(item) for item in raw.split(".")]
    if any(item < 0 or item > 65535 for item in parts):
        raise ValueError(f"Windows 文件版本段必须位于 0-65535: {version!r}")
    return tuple((parts + [0, 0, 0, 0])[:4])


def build_version_info(*, description, internal_name, original_filename,
                       product_name=PRODUCT_NAME, company_name=COMPANY_NAME):
    """构造单个 exe 的完整 Windows 版本资源。"""
    numbers = version_tuple()
    return VSVersionInfo(
        ffi=FixedFileInfo(
            filevers=numbers,
            prodvers=numbers,
            mask=0x3F,
            flags=0x0,
            OS=0x40004,
            fileType=0x1,
            subtype=0x0,
            date=(0, 0),
        ),
        kids=[
            StringFileInfo([
                StringTable(
                    "080404B0",
                    [
                        StringStruct("CompanyName", company_name),
                        StringStruct("FileDescription", description),
                        StringStruct("FileVersion", APP_VERSION),
                        StringStruct("InternalName", internal_name),
                        StringStruct("OriginalFilename", original_filename),
                        StringStruct("ProductName", product_name),
                        StringStruct("ProductVersion", APP_VERSION),
                    ],
                ),
            ]),
            VarFileInfo([VarStruct("Translation", [0x0804, 1200])]),
        ],
    )
