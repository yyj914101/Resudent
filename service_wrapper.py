#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows 服务封装入口（Patch 193A：支持 ShuCunManagementService 与 ShuCunSyncAgent）。

用法（Windows 打包后）：
  ShuCunManagementService.exe --startup auto install
  ShuCunManagementService.exe --startup manual install   # 主机2（备用机）防双写
  ShuCunManagementService.exe --startup auto update
  ShuCunManagementService.exe remove

  ShuCunSyncAgent.exe --startup auto install
"""
import os
import sys
import threading


def _detect_mode():
    """打包后 sys.argv[0] 会变成 *.exe，按可执行文件名兜底识别同步服务。"""
    mode = os.environ.get("SHUCUN_SERVICE_MODE", "").strip().lower()
    if mode in ("biz", "sync"):
        return mode
    if "syncagent" in os.path.basename(sys.argv[0] or "").lower():
        return "sync"
    return "biz"


SERVICE_MODE = _detect_mode()


def _run_target():
    if SERVICE_MODE == "sync":
        import sync_agent
        sync_agent.main()
    else:
        import run_server
        run_server.main()


def main():
    # 若带 --console 参数或非 Windows 环境，直接前台运行
    if "--console" in sys.argv or sys.platform != "win32":
        _run_target()
        return

    # PyInstaller 冻结后模块名为 frozen，须显式声明服务名；否则 ServiceFramework 初始化即失败
    global SERVICE_MODE
    if SERVICE_MODE == "sync":
        svc_name, svc_display = "ShuCunSyncAgent", "社区综合管理系统主备同步服务"
    else:
        svc_name, svc_display = "ShuCunManagementService", "社区综合管理系统后台服务"

    try:
        import servicemanager
        import win32event
        import win32service
        import win32serviceutil
    except ImportError:
        _run_target()
        return

    class ShuCunWinService(win32serviceutil.ServiceFramework):
        _svc_name_ = svc_name
        _svc_display_name_ = svc_display
        _svc_name_exe_ = svc_name + ".exe"
        _svc_description_ = f"{svc_display}（Resudent 本地 B/S 混合桌面服务）"

        def __init__(self, args):
            win32serviceutil.ServiceFramework.__init__(self, args)
            self.hWaitStop = win32event.CreateEvent(None, 0, 0, None)

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            win32event.SetEvent(self.hWaitStop)
            os._exit(0)

        def SvcDoRun(self):
            servicemanager.LogMsg(
                servicemanager.EVENTLOG_INFORMATION_TYPE,
                servicemanager.PYS_SERVICE_STARTED,
                (self._svc_name_, ""),
            )
            t = threading.Thread(target=_run_target, daemon=True)
            t.start()
            win32event.WaitForSingleObject(self.hWaitStop, win32event.INFINITE)

    if len(sys.argv) == 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(ShuCunWinService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(ShuCunWinService)


if __name__ == "__main__":
    main()
