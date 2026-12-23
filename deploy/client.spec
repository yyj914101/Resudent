# -*- mode: python ; coding: utf-8 -*-
"""Resudent 局域网客户端 --onedir 秒开打包脚本（Patch 220 · 零业务代码）。

从 Patch 220 起由 --onefile + UPX 切换为 --onedir（无 UPX），与服务端 server.spec 保持一致：
  - 避免每次启动向 %TEMP%\_MEI* 解压数百个 DLL/pyd 并触发杀毒逐一扫描
  - 客户端兜底窗口由 tkinter 绘制，保留完整原生 Tcl/Tk 数据，WebView2 主路径运行期惰性加载

在 Windows 打包机根目录执行：
  pyinstaller --clean --noconfirm deploy/client.spec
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
    "tkinter",
    "tkinter.messagebox",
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
    [],
    exclude_binaries=True,
    name="ShuCunClient",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=ICON_ARG,
    version=build_version_info(
        description="社区综合管理系统局域网客户端",
        internal_name="ShuCunClient",
        original_filename="ShuCunClient.exe",
    ),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ShucunClient",
)
