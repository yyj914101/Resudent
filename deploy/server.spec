# -*- mode: python ; coding: utf-8 -*-
"""Resudent 服务端 --onedir 共享运行库打包脚本（Patch 193A）。

将以下 3 个入口收进同一个 COLLECT 目录，共享同一份 _internal 运行时：
1. ShuCunManagementService.exe  — Windows 后台服务（Flask + Waitress + 全量业务与模板）
2. ShuCunSyncAgent.exe          — Windows 主备同步服务（5001 端口，纯标准库）
3. ShuCunDesktop.exe            — 极简桌面壳（WebView2 优先 + 浏览器兜底 + 红绿状态灯 + 一键回迁）

共享运行时由下方 COLLECT 合并三份 binaries/datas 完成（python310.dll 只保留 1 份）。
不要使用 MERGE()：它要求 (analysis, identifier, path_to_exe) 三元组，且会把依赖收进
第一个 exe、其余 exe 退化为 onefile 语义（每次启动解压到临时目录），对常驻服务是负优化。

关于 tkinter：ShuCunDesktop 的启动壳与弹窗由 launcher.py 自己用 tkinter 绘制，
它是必需依赖而非噪音。Analysis 的 excludes 拦不住 _tcl_data/_tk_data（那是
hook-_tkinter.py 用 add_datas() 注入的），Patch 193C 起保留完整原生 Tcl/Tk 数据，不再裁剪（仅多约 0.5-1MB 压缩体积，零缺文件风险）。

在 Windows 打包机根目录执行：
  pyinstaller --clean deploy/server.spec
"""
import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from utils.version_info import build_version_info

ICON_PATH = os.path.join(ROOT, "static", "favicon.ico")
ICON_ARG = ICON_PATH if os.path.exists(ICON_PATH) else None

datas_service = [
    (os.path.join(ROOT, "templates"), "templates"),
    (os.path.join(ROOT, "static"), "static"),
    # 运行期会按需读取迁移脚本（m011_ddl_audit / m012_safety_nodes /
    # m014_import_profiles / m028_emergency_safety_check 等），只打单个文件必然漏。
    (os.path.join(ROOT, "scripts", "migrations"), os.path.join("scripts", "migrations")),
]
seed_dir = os.path.join(ROOT, "seed")
if os.path.isdir(seed_dir):
    datas_service.append((seed_dir, "seed"))

hidden_service = [
    "data_dir_resolver",
    "waitress",
    "win32timezone",
    "servicemanager",
    "win32service",
    "win32serviceutil",
    "win32event",
    "sqlalchemy.dialects.sqlite",
    "cryptography",
    "openpyxl",
    "docx",
]
# 只列 Windows 后端；collect_submodules("webview") 会拉 android/gtk/qt 等非 Windows 后端，
# 刷出大量 "Hidden import ... not found" 噪音（webview 自带 hook 已负责实际收集）。
hidden_desktop = [
    "data_dir_resolver",
    "utils",
    "utils.version",
    "webview",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
    "webview.platforms.mshtml",
]

a_service = Analysis(
    [os.path.join(ROOT, "service_wrapper.py")],
    pathex=[ROOT],
    binaries=[],
    datas=datas_service,
    hiddenimports=hidden_service,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "webview", "matplotlib.tests", "pytest"],
    noarchive=False,
)

a_sync = Analysis(
    [os.path.join(ROOT, "sync_service_entry.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=["data_dir_resolver", "win32timezone", "servicemanager", "win32service", "win32serviceutil", "win32event"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["flask", "sqlalchemy", "openpyxl", "docx", "tkinter", "webview", "pytest"],
    noarchive=False,
)

a_desktop = Analysis(
    [os.path.join(ROOT, "launcher.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=hidden_desktop,
    hookspath=[],
    runtime_hooks=[],
    excludes=["sqlalchemy", "openpyxl", "docx", "waitress", "pytest"],
    noarchive=False,
)


pyz_service = PYZ(a_service.pure)
exe_service = EXE(
    pyz_service,
    a_service.scripts,
    [],
    exclude_binaries=True,
    name="ShuCunManagementService",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=ICON_ARG,
    version=build_version_info(
        description="社区综合管理系统后台服务",
        internal_name="ShuCunManagementService",
        original_filename="ShuCunManagementService.exe",
    ),
)

pyz_sync = PYZ(a_sync.pure)
exe_sync = EXE(
    pyz_sync,
    a_sync.scripts,
    [],
    exclude_binaries=True,
    name="ShuCunSyncAgent",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=ICON_ARG,
    version=build_version_info(
        description="社区综合管理系统主备同步服务",
        internal_name="ShuCunSyncAgent",
        original_filename="ShuCunSyncAgent.exe",
    ),
)

pyz_desktop = PYZ(a_desktop.pure)
exe_desktop = EXE(
    pyz_desktop,
    a_desktop.scripts,
    [],
    exclude_binaries=True,
    name="ShuCunDesktop",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon=ICON_ARG,
    version=build_version_info(
        description="社区综合管理系统服务端桌面端",
        internal_name="ShuCunDesktop",
        original_filename="ShuCunDesktop.exe",
    ),
)

coll = COLLECT(
    exe_service,
    a_service.binaries + a_sync.binaries + a_desktop.binaries,
    a_service.datas + a_sync.datas + a_desktop.datas,
    exe_sync,
    exe_desktop,
    strip=False,
    upx=False,
    name="ShucunServer",
)
