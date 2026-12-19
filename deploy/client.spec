# -*- mode: python ; coding: utf-8 -*-
"""Resudent 局域网客户端 --onefile 极简打包脚本（Patch 193A · 零业务代码）。

客户端窗口由 shucun_client.py 自己用 tkinter 绘制，_tcl_data/_tk_data 是必需数据
（hook-_tkinter.py 注入，excludes 拦不住）；Patch 193C 起保留完整原生 Tcl/Tk 数据，不再裁剪。

在 Windows 打包机根目录执行：
  pyinstaller --clean deploy/client.spec
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from utils.version_info import build_version_info

ICON_PATH = os.path.join(ROOT, "static", "client_icon.ico")
ICON_ARG = ICON_PATH if os.path.exists(ICON_PATH) else None

# 只列 Windows 后端；collect_submodules("webview") 会拉 android/gtk/qt 等非 Windows
# 后端，刷出大量 "Hidden import ... not found" 噪音（webview 自带 hook 负责实际收集）。
hidden_client = [
    "utils",
    "utils.version",
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.platforms.mshtml",
]

a = Analysis(
    [os.path.join(ROOT, "shucun_client.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[(ICON_PATH, "static")] if ICON_ARG else [],
    hiddenimports=hidden_client,
    hookspath=[],
    runtime_hooks=[],
    excludes=["sqlalchemy", "openpyxl", "docx", "waitress", "cryptography", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ShuCunClient",
    debug=False,
    strip=False,
    upx=True,
    console=False,
    icon=ICON_ARG,
    version=build_version_info(
        description="村务综合管理系统局域网客户端",
        internal_name="ShuCunClient",
        original_filename="ShuCunClient.exe",
    ),
)
