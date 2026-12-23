#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ShuCunDesktop.exe 极简桌面壳（Patch 193A：不打包业务代码）。

核心能力：
1. 主机1/主机2免装客户端：
   - 主机2（standby）平时双击图标，自动探测主机1在线并直接连主机1办公，绝不乱起本地 5000 服务；
   - 主机1 离线时，主机2弹窗确认后自动标记应急态并拉起本机服务，使用主机2独立口令解锁。
2. 主机1恢复防双写 + 大字弹窗一键回迁：
   - 若主机2 5000 仍在运行 → 大字拦截提示先关闭主机2；
   - 若主机2已关闭且存在应急数据 → 弹出大字按钮【一键从服务大厅同步回最新数据并启动】。
3. 顶部同步红绿灯 + 已解锁免重复输口令 + WebView2 优先（缺 Runtime 自动回退系统浏览器）。
"""
import configparser
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:
    tk = None
    messagebox = None

import desktop_ui
import sync_agent

from utils.version import VERSION
APP_NAME = "社区综合管理系统"
BOOTSTRAP_PATH = "/auth/bootstrap-key"
# Patch 236：解锁请求超时由 5s 放宽到 120s（首次解锁触发后台索引重建时不再假失败）
BOOTSTRAP_KEY_TIMEOUT_SECONDS = 120


def _startup_log_path():
    override = (os.environ.get("SHUCUN_LAUNCH_LOG_PATH") or "").strip()
    if override:
        return override
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "ShucunManagement", "logs", "launcher_startup.log")


def _log_startup(stage, detail="", elapsed=None):
    """启动/解锁分阶段日志（best-effort，不阻断启动）。"""
    try:
        path = _startup_log_path()
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        line = "%s [launcher] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), stage)
        if elapsed is not None:
            line += " elapsed=%.2fs" % float(elapsed)
        if detail:
            line += " " + str(detail)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def get_app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.abspath(os.path.dirname(__file__))


def load_server_config():
    app_dir = get_app_dir()
    config_path = os.path.join(app_dir, "config.ini")
    config = configparser.ConfigParser()
    config.optionxform = str
    if os.path.exists(config_path):
        config.read(config_path, encoding="utf-8-sig")
    section = "server" if config.has_section("server") else "Server"
    host = config.get(section, "host", fallback="0.0.0.0") if config.has_section(section) else "0.0.0.0"
    port = config.get(section, "port", fallback="5000") if config.has_section(section) else "5000"
    return host, int(port)


def is_port_open(port, host="127.0.0.1", timeout=0.8):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def try_start_windows_service(service_name="ShuCunManagementService"):
    if sys.platform != "win32":
        return False
    try:
        r = subprocess.run(
            ["sc", "start", service_name],
            capture_output=True,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return r.returncode == 0
    except Exception:
        return False


def query_service_state(service_name="ShuCunManagementService"):
    """返回 (存在, 状态码)：状态码 1=停止 2=启动中 3=运行中 4=停止中。"""
    if sys.platform != "win32":
        return False, 0
    try:
        r = subprocess.run(
            ["sc", "query", service_name],
            capture_output=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode != 0:
            return False, 0
        text = r.stdout.decode("gbk", "ignore")
        for code in ("4", "3", "2", "1"):
            if f"STATE              : {code}" in text or f"STATE              :  {code}" in text:
                return True, int(code)
        return True, 0
    except Exception:
        return False, 0


def wait_service_state(service_name, wanted, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        exists, state = query_service_state(service_name)
        if exists and state == wanted:
            return True
        time.sleep(0.5)
    return False


def start_server_hidden(app_dir):
    svc_exists, svc_state = query_service_state("ShuCunManagementService")
    if svc_exists and svc_state in (1, 2, 3):
        # 服务已注册：主机1（auto）直接启动；主机2（manual）应急时临时拉起，回迁/重启后恢复 manual
        try_start_windows_service("ShuCunManagementService")
        wait_service_state("ShuCunManagementService", 3, timeout=20)
        return
    server_candidates = [
        os.path.join(app_dir, "ShuCunManagementService.exe"),
        os.path.join(app_dir, "村务综合管理系统后台服务.exe"),
        os.path.join(app_dir, "ShuCunServer.exe"),
        os.path.join(app_dir, "run_server.py"),
    ]
    server_exe = next((path for path in server_candidates if os.path.exists(path)), "")
    if not server_exe:
        raise FileNotFoundError("未找到后台服务程序")

    kwargs = {
        "cwd": app_dir,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if sys.platform == "win32":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0
        kwargs["startupinfo"] = startupinfo
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        kwargs["close_fds"] = False

    if server_exe.lower().endswith(".py"):
        cmd = [sys.executable, server_exe]
    elif os.path.basename(server_exe) == "ShuCunManagementService.exe":
        cmd = [server_exe, "--console"]
    else:
        cmd = [server_exe]
    subprocess.Popen(cmd, **kwargs)


def request_key_status(port):
    url = f"http://127.0.0.1:{port}/auth/key-status"
    try:
        with urllib.request.urlopen(url, timeout=1.5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def request_bootstrap_key(port, token, password, timeout=BOOTSTRAP_KEY_TIMEOUT_SECONDS):
    url = f"http://127.0.0.1:{port}{BOOTSTRAP_PATH}"
    query = urllib.parse.urlencode({"token": token, "password": password})
    req = urllib.request.Request(f"{url}?{query}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return bool(data.get("success")), data.get("msg", "")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
            return False, body.get("msg", f"HTTP {e.code}")
        except Exception:
            return False, f"HTTP {e.code}"
    except Exception as exc:
        return False, str(exc)


def request_bootstrap_token(port):
    url = f"http://127.0.0.1:{port}/auth/bootstrap-token"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("token") if data.get("success") else None
    except Exception:
        return None


def open_app_window(url, title=APP_NAME):
    """优先使用 WebView2 独立桌面窗；若缺少 pywebview 或 WebView2 Runtime 自动回退系统默认浏览器。"""
    try:
        import webview  # type: ignore
        cx, cy = desktop_ui.get_centered_window_pos(1360, 860)
        win_kwargs = {
            "width": 1360,
            "height": 860,
            "min_size": (1024, 680),
            "background_color": "#f1f5f9",
        }
        if cx is not None and cy is not None:
            win_kwargs["x"] = cx
            win_kwargs["y"] = cy
        win = webview.create_window(title, url, **win_kwargs)
        desktop_ui.start_webview_with_icon(
            webview,
            window=win,
            app_dir=get_app_dir(),
            app_id="ShucunManagement.Server",
            title=title,
            icon_name="favicon.ico",
        )
        return "webview"
    except Exception:
        if sys.platform == "win32":
            try:
                # 桌面壳进程是浏览器父进程：用 cmd start 后等待浏览器关闭，避免壳退出时连带结束浏览器
                proc = subprocess.Popen(["cmd", "/c", "start", "", url])
                proc.wait()
            except Exception:
                webbrowser.open(url)
        else:
            webbrowser.open(url)
        return "browser"


def format_sync_banner(cfg):
    """生成顶部通俗同步状态条文案与颜色。"""
    role = cfg.get("role", "standalone")
    if role == "standalone" or not cfg.get("peer_ip"):
        return "单机运行模式（未配置双机热备）", "#e2e8f0", "#475569"
    st = sync_agent.load_state(cfg["data_dir"])
    role_zh = "办公楼主用机" if role == "primary" else "服务大厅备用机"
    if st.get("emergency_active"):
        return f"⚠ {role_zh}：当前处于应急办公状态", "#fef3c7", "#b45309"
    last_at = int(st.get("last_sync_at") or 0)
    if st.get("last_sync_ok") is True and last_at > 0:
        mins = max(0, int((time.time() - last_at) // 60))
        return f"● {role_zh} · 热备正常（{mins} 分钟前已同步）", "#dcfce7", "#166534"
    err = st.get("last_error") or "等待首次同步或备用机未开机"
    return f"● {role_zh} · 同步提醒：{err[:36]}", "#fee2e2", "#991b1b"


def query_peer_status(cfg):
    if not cfg.get("peer_ip"):
        return None
    try:
        raw = sync_agent.peer_request(
            cfg["peer_ip"], cfg["sync_port"], cfg["sync_token"], "/sync/status", timeout=1.5
        )
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return None


def request_peer_stop(cfg):
    """请备用机关闭本机业务服务，为回迁腾出数据库（备用机 5001 仅接受带密钥的本机请求）。"""
    if not cfg.get("peer_ip"):
        return False, "未配置对端 IP"
    try:
        raw = sync_agent.peer_request(
            cfg["peer_ip"], cfg["sync_port"], cfg["sync_token"],
            "/sync/stop-biz", method="POST", body_bytes=b"{}", timeout=15,
        )
        return True, raw.decode("utf-8", "ignore")
    except Exception as exc:
        return False, str(exc)


def request_local_pullback(cfg):
    """交给本机同步服务（LocalSystem）停机→回迁→重启，桌面壳不需要管理员权限。"""
    try:
        raw = sync_agent.peer_request(
            "127.0.0.1", cfg["sync_port"], cfg["sync_token"],
            "/sync/pullback", method="POST", body_bytes=b"{}", timeout=180,
        )
        data = json.loads(raw.decode("utf-8") or "{}")
        return bool(data.get("ok")), data.get("msg", "")
    except urllib.error.HTTPError as exc:
        try:
            data = json.loads(exc.read().decode("utf-8") or "{}")
            return bool(data.get("ok")), data.get("msg") or f"HTTP {exc.code}"
        except Exception:
            return False, f"HTTP {exc.code}"
    except Exception as exc:
        return False, str(exc)


def can_reach_local_sync(cfg):
    try:
        sync_agent.peer_request("127.0.0.1", cfg["sync_port"], cfg["sync_token"],
                                "/sync/status", timeout=4)
        return True
    except Exception:
        return False


def peer_biz_running(cfg):
    st = query_peer_status(cfg)
    return bool(st and st.get("biz_running"))


def build_peer_entry_url(sync_cfg, port, timeout=2.5):
    """主机 2（standby）直连主机 1 前，凭 sync_token 换取 device_token，避免撞 403 设备准入拦截。"""
    peer_ip = (sync_cfg.get("peer_ip") or "").strip()
    if not peer_ip:
        return ""
    try:
        # 与同步链路保持同一安全边界：仅允许明确的局域网/私有互联地址，
        # 且不读取系统代理，避免同步密钥被代理转发。
        addr = sync_agent.validate_lan_peer_ip(peer_ip)
    except ValueError:
        return ""
    host = f"[{addr}]" if addr.version == 6 else str(addr)
    base_url = f"http://{host}:{port}"
    sync_token = (sync_cfg.get("sync_token") or "").strip()
    if not sync_token:
        return base_url
    try:
        req = urllib.request.Request(
            f"{base_url}/device/peer-handshake",
            data=json.dumps({"sync_token": sync_token}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with sync_agent._open_direct_request(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8") or "{}")
        token = ((body.get("data") or {}).get("token") or "").strip()
        if body.get("success") and token:
            q = urllib.parse.urlencode({"device_token": token})
            return f"{base_url}/auth/login?{q}"
    except Exception:
        pass
    return base_url


def _is_standby_role(role):
    """兼容 standby（安装向导写入）与 secondary（旧命名）。"""
    return str(role or "").strip().lower() in ("standby", "secondary")


def _build_upgrade_relaunch_ps(exe_path, probe_url, result_path, attempt_id):
    """生成 Session 1 守望脚本；只有匹配本次 attempt_id 的安装结果落盘后才重开桌面。"""
    def q(value):
        return str(value or "").replace("'", "''")

    return "\r\n".join([
        "$ErrorActionPreference = 'SilentlyContinue'",
        f"$exe = '{q(exe_path)}'",
        f"$probe = '{q(probe_url)}'",
        f"$resultPath = '{q(result_path)}'",
        f"$attemptId = '{q(attempt_id)}'",
        "$deadline = (Get-Date).AddMinutes(7)",
        "$matched = $false",
        "while ((Get-Date) -lt $deadline) {",
        "  if (Test-Path -LiteralPath $resultPath) {",
        "    try {",
        "      $raw = Get-Content -LiteralPath $resultPath -Raw -Encoding UTF8",
        "      $obj = $raw | ConvertFrom-Json",
        "      if ([string]$obj.attempt_id -eq $attemptId) { $matched = $true; break }",
        "    } catch {}",
        "  }",
        "  Start-Sleep -Seconds 2",
        "}",
        "if (-not $matched) { exit 0 }",
        "Start-Sleep -Seconds 2",
        "for ($i = 0; $i -lt 75; $i++) {",
        "  try {",
        "    $req = [System.Net.HttpWebRequest]::Create($probe)",
        "    $req.Proxy = $null",
        "    $req.Timeout = 2000",
        "    $resp = $req.GetResponse()",
        "    $code = [int]$resp.StatusCode",
        "    $resp.Close()",
        "    if ($code -eq 200) {",
        "      Start-Sleep -Seconds 1",
        "      Start-Process -FilePath $exe",
        "      break",
        "    }",
        "  } catch {}",
        "  Start-Sleep -Seconds 2",
        "}",
        "exit 0",
    ]) + "\r\n"


def quick_probe_unlocked_url(port, sync_cfg, timeout=0.25):
    """核心单机启动前做 250ms 回环探活，已解锁时直接打开 1360x860 系统大窗。

    配置了双机的主机必须保留启动壳中的四态回迁/防双写判断，因此禁止直开。
    """
    role = (sync_cfg or {}).get("role", "standalone")
    role = str(role or "standalone").strip().lower()
    peer_ip = str((sync_cfg or {}).get("peer_ip") or "").strip()
    if _is_standby_role(role) or (role == "primary" and peer_ip):
        return ""
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/auth/key-status",
            headers={"Accept": "application/json"},
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=min(0.25, float(timeout))) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
            if data.get("unlocked"):
                return f"http://127.0.0.1:{port}"
    except Exception:
        return ""
    return ""


_UPGRADE_ATTEMPT_ID_RE = re.compile(r"[A-Za-z0-9_-]{8,80}")
_ACTIVE_UPGRADE_STAGES = frozenset(("stopping", "installing", "restarting"))


def _normalize_upgrade_target(value):
    normalized = str(value or "").strip().lower()
    if normalized in ("", "offline"):
        return normalized
    return normalized.lstrip("v")


def _resolve_legacy_upgrade_attempt_id(progress_path, target_version, max_age_seconds=10.0):
    """旧桥接调用未传 attempt_id 时，仅从 10 秒内有效进度文件一次性绑定标识。

    进度窗轮询本身始终做严格 attempt_id 相等比较，不按文件时间猜测是否属于本次升级。
    """
    try:
        stat = os.stat(progress_path)
        age = time.time() - stat.st_mtime
    except OSError:
        return ""
    if age < -2.0 or age > max(0.0, float(max_age_seconds)):
        return ""
    try:
        with open(progress_path, "r", encoding="utf-8-sig", errors="replace") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    stage = str(data.get("stage") or "").strip().lower()
    if stage not in _ACTIVE_UPGRADE_STAGES:
        return ""
    requested_target = _normalize_upgrade_target(target_version)
    actual_target = _normalize_upgrade_target(data.get("target_version"))
    if not requested_target or requested_target != actual_target:
        return ""
    candidate = str(data.get("attempt_id") or "").strip()
    return candidate if _UPGRADE_ATTEMPT_ID_RE.fullmatch(candidate) else ""


def build_upgrade_progress_ps1(
    exe_path,
    port,
    progress_path,
    result_path,
    log_path,
    target_version="",
    current_version="",
    deploy_role="standalone",
    icon_path="",
    attempt_id="",
    launch_log_path="",
):
    """Patch 217：生成运行在 Session 1 的零依赖 PowerShell WinForms 升级进度窗。

    脚本存放于 %TEMP%，图标通过内存流读取，确保安装覆盖期间对 {app} 目录零句柄占用。
    进度与结果文件均必须匹配本次 attempt_id，避免旧升级结果误触发完成/失败状态。
    """
    def _ps(val):
        return str(val or "").replace("'", "''")

    tver_clean = str(target_version or "").strip()
    is_offline = (not tver_clean) or (tver_clean.lower() == "offline")
    display_target = (
        "新版本"
        if is_offline
        else (f"v{tver_clean}" if not tver_clean.lower().startswith("v") else tver_clean)
    )
    ver_badge = f"{current_version} -> {display_target}" if current_version else display_target
    role_clean = str(deploy_role or "").strip().lower()
    is_primary = role_clean == "primary"
    is_standby = role_clean in ("standby", "secondary")

    lines = [
        "Add-Type -AssemblyName System.Windows.Forms",
        "Add-Type -AssemblyName System.Drawing",
        "[System.Windows.Forms.Application]::EnableVisualStyles()",
        f"$exePath = '{_ps(exe_path)}'",
        f"$probeUrl = 'http://127.0.0.1:{int(port)}/auth/key-status'",
        f"$progressPath = '{_ps(progress_path)}'",
        f"$resultPath = '{_ps(result_path)}'",
        f"$logPath = '{_ps(log_path)}'",
        f"$launchLogPath = '{_ps(launch_log_path)}'",
        f"$iconPath = '{_ps(icon_path)}'",
        f"$attemptId = '{_ps(attempt_id)}'",
        "if (-not $attemptId) { exit 2 }",
        f"$displayTarget = '{_ps(display_target)}'",
        f"$verBadge = '{_ps(ver_badge)}'",
        f"$isPrimary = ${'true' if is_primary else 'false'}",
        f"$isStandby = ${'true' if is_standby else 'false'}",
        "$startTime = Get-Date",
        "$state = 'stopping'",
        "$pct = 20",
        "$ticks = 0",
        "$maxTicks = 240",
        "$form = New-Object System.Windows.Forms.Form",
        "$form.Text = '社区综合管理系统 — 系统更新'",
        "$form.Size = New-Object System.Drawing.Size(476, 295)",
        "$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::FixedSingle",
        "$form.MaximizeBox = $false",
        "$form.MinimizeBox = $true",
        "$form.ControlBox = $false",
        "$form.StartPosition = [System.Windows.Forms.FormStartPosition]::CenterScreen",
        "$form.TopMost = $true",
        "$form.BackColor = [System.Drawing.Color]::FromArgb(248, 250, 252)",
        "$form.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)",
        "if ($iconPath -and (Test-Path -LiteralPath $iconPath)) {",
        "  try {",
        "    $bytes = [System.IO.File]::ReadAllBytes($iconPath)",
        "    $ms = New-Object System.IO.MemoryStream(,$bytes)",
        "    $form.Icon = New-Object System.Drawing.Icon($ms)",
        "  } catch {}",
        "}",
        "$headlineLbl = New-Object System.Windows.Forms.Label",
        "$headlineLbl.Location = New-Object System.Drawing.Point(24, 22)",
        "$headlineLbl.Size = New-Object System.Drawing.Size(360, 26)",
        "$headlineLbl.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 11, [System.Drawing.FontStyle]::Bold)",
        "$headlineLbl.ForeColor = [System.Drawing.Color]::FromArgb(15, 23, 42)",
        "$headlineLbl.Text = '正在关闭旧版程序与后台服务…'",
        "$form.Controls.Add($headlineLbl)",
        "$percentLbl = New-Object System.Windows.Forms.Label",
        "$percentLbl.Location = New-Object System.Drawing.Point(390, 24)",
        "$percentLbl.Size = New-Object System.Drawing.Size(56, 22)",
        "$percentLbl.TextAlign = [System.Drawing.ContentAlignment]::TopRight",
        "$percentLbl.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9.5, [System.Drawing.FontStyle]::Bold)",
        "$percentLbl.ForeColor = [System.Drawing.Color]::FromArgb(37, 99, 235)",
        "$percentLbl.Text = '20%'",
        "$form.Controls.Add($percentLbl)",
        "$subLbl = New-Object System.Windows.Forms.Label",
        "$subLbl.Location = New-Object System.Drawing.Point(24, 52)",
        "$subLbl.Size = New-Object System.Drawing.Size(420, 38)",
        "$subLbl.ForeColor = [System.Drawing.Color]::FromArgb(71, 85, 105)",
        "$subLbl.Text = '已完成安装包校验与数据库热备，正在释放程序文件占用，准备覆盖安装。'",
        "$form.Controls.Add($subLbl)",
        "$bar = New-Object System.Windows.Forms.ProgressBar",
        "$bar.Location = New-Object System.Drawing.Point(24, 100)",
        "$bar.Size = New-Object System.Drawing.Size(420, 14)",
        "$bar.Style = [System.Windows.Forms.ProgressBarStyle]::Continuous",
        "$bar.Minimum = 0",
        "$bar.Maximum = 100",
        "$bar.Value = 20",
        "$form.Controls.Add($bar)",
        "$stepLbl = New-Object System.Windows.Forms.Label",
        "$stepLbl.Location = New-Object System.Drawing.Point(24, 120)",
        "$stepLbl.Size = New-Object System.Drawing.Size(270, 20)",
        "$stepLbl.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8.5)",
        "$stepLbl.ForeColor = [System.Drawing.Color]::FromArgb(100, 116, 139)",
        "$stepLbl.Text = '步骤 1 / 3 · 关闭旧版服务与桌面进程'",
        "$form.Controls.Add($stepLbl)",
        "$verLbl = New-Object System.Windows.Forms.Label",
        "$verLbl.Location = New-Object System.Drawing.Point(300, 120)",
        "$verLbl.Size = New-Object System.Drawing.Size(144, 20)",
        "$verLbl.TextAlign = [System.Drawing.ContentAlignment]::TopRight",
        "$verLbl.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8.5)",
        "$verLbl.ForeColor = [System.Drawing.Color]::FromArgb(148, 163, 184)",
        "$verLbl.Text = $verBadge",
        "$form.Controls.Add($verLbl)",
        "$bannerLbl = New-Object System.Windows.Forms.Label",
        "$bannerLbl.Location = New-Object System.Drawing.Point(24, 146)",
        "$bannerLbl.Size = New-Object System.Drawing.Size(420, 38)",
        "$bannerLbl.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8.5)",
        "$bannerLbl.Visible = $false",
        "$bannerLbl.Padding = New-Object System.Windows.Forms.Padding(8, 5, 8, 5)",
        "$form.Controls.Add($bannerLbl)",
        "$hintLbl = New-Object System.Windows.Forms.Label",
        "$hintLbl.Location = New-Object System.Drawing.Point(24, 208)",
        "$hintLbl.Size = New-Object System.Drawing.Size(420, 22)",
        "$hintLbl.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 8.5)",
        "$hintLbl.ForeColor = [System.Drawing.Color]::FromArgb(148, 163, 184)",
        "$hintLbl.Text = '升级约需 15–30 秒，完成后将在此询问是否打开系统…'",
        "$form.Controls.Add($hintLbl)",
        "$openBtn = New-Object System.Windows.Forms.Button",
        "$openBtn.Location = New-Object System.Drawing.Point(324, 202)",
        "$openBtn.Size = New-Object System.Drawing.Size(120, 32)",
        "$openBtn.Text = '立即打开系统'",
        "$openBtn.BackColor = [System.Drawing.Color]::FromArgb(17, 24, 39)",
        "$openBtn.ForeColor = [System.Drawing.Color]::White",
        "$openBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat",
        "$openBtn.FlatAppearance.BorderSize = 0",
        "$openBtn.Visible = $false",
        "$openBtn.Add_Click({",
        "  try { if (Test-Path -LiteralPath $exePath) { Start-Process -FilePath $exePath } } catch {}",
        "  $form.Close()",
        "})",
        "$form.Controls.Add($openBtn)",
        "$laterBtn = New-Object System.Windows.Forms.Button",
        "$laterBtn.Location = New-Object System.Drawing.Point(222, 202)",
        "$laterBtn.Size = New-Object System.Drawing.Size(92, 32)",
        "$laterBtn.Text = '稍后再说'",
        "$laterBtn.BackColor = [System.Drawing.Color]::White",
        "$laterBtn.ForeColor = [System.Drawing.Color]::FromArgb(51, 65, 85)",
        "$laterBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat",
        "$laterBtn.Visible = $false",
        "$laterBtn.Add_Click({ $form.Close() })",
        "$form.Controls.Add($laterBtn)",
        "$logBtn = New-Object System.Windows.Forms.Button",
        "$logBtn.Location = New-Object System.Drawing.Point(24, 202)",
        "$logBtn.Size = New-Object System.Drawing.Size(108, 32)",
        "$logBtn.Text = '查看安装日志'",
        "$logBtn.BackColor = [System.Drawing.Color]::White",
        "$logBtn.ForeColor = [System.Drawing.Color]::FromArgb(51, 65, 85)",
        "$logBtn.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat",
        "$logBtn.Visible = $false",
        "$logBtn.Add_Click({",
        "  try {",
        "    $target = Get-FailureLogPath",
        "    if ($target -and (Test-Path -LiteralPath $target)) {",
        "      if ((Get-Item -LiteralPath $target).PSIsContainer) {",
        "        Start-Process explorer.exe -ArgumentList ('\"' + $target + '\"')",
        "      } else {",
        "        Start-Process notepad.exe -ArgumentList ('\"' + $target + '\"')",
        "      }",
        "    }",
        "  } catch {}",
        "})",
        "$form.Controls.Add($logBtn)",
        "function Get-FailureLogPath {",
        "  if ($logPath -and (Test-Path -LiteralPath $logPath)) { return $logPath }",
        "  if ($launchLogPath -and (Test-Path -LiteralPath $launchLogPath)) { return $launchLogPath }",
        "  if ($logPath) { return (Split-Path -Parent $logPath) }",
        "  return ''",
        "}",
        "function Set-DoneState {",
        "  $script:state = 'done'",
        "  $timer.Stop()",
        "  $form.ControlBox = $true",
        "  $headlineLbl.Text = if ($displayTarget -eq '新版本') { '系统更新已完成' } else { '系统已更新至 ' + $displayTarget }",
        "  if ($isStandby) {",
        "    $subLbl.Text = '安装已完成，本机继续按备用机角色运行，原有数据与节点配置未受影响。是否立即打开系统？'",
        "    $stepLbl.Text = '升级完成 · 备用机节点配置已保留'",
        "  } else {",
        "    $subLbl.Text = '后台服务已恢复运行，数据已自动保留。是否立即打开系统？'",
        "    $stepLbl.Text = '升级完成 · 新版服务运行正常'",
        "  }",
        "  $percentLbl.Text = '100%'",
        "  $percentLbl.ForeColor = [System.Drawing.Color]::FromArgb(22, 163, 74)",
        "  $bar.Value = 100",
        "  if ($isPrimary) {",
        "    $bannerLbl.BackColor = [System.Drawing.Color]::FromArgb(255, 251, 235)",
        "    $bannerLbl.ForeColor = [System.Drawing.Color]::FromArgb(146, 64, 14)",
        "    $bannerLbl.Text = '双机提示：本机为主用机，请稍后到备用机同样执行一次系统更新，保持双机版本一致。'",
        "    $bannerLbl.Visible = $true",
        "  }",
        "  $hintLbl.Visible = $false",
        "  $openBtn.Text = '立即打开系统'",
        "  $laterBtn.Text = '稍后再说'",
        "  $openBtn.Visible = $true",
        "  $laterBtn.Visible = $true",
        "  $form.AcceptButton = $openBtn",
        "  $openBtn.Focus()",
        "}",
        "function Set-FailState([string]$titleText, [string]$detailText) {",
        "  $script:state = 'failed'",
        "  $timer.Stop()",
        "  $form.ControlBox = $true",
        "  $headlineLbl.Text = $titleText",
        "  $subLbl.Text = '本次更新未完成，已按升级前状态处理后台服务；原有数据未受影响。您可查看日志排查或先打开原版系统。'",
        "  $percentLbl.ForeColor = [System.Drawing.Color]::FromArgb(220, 38, 38)",
        "  $stepLbl.Text = '安装中断 · 更新未完成'",
        "  $bannerLbl.BackColor = [System.Drawing.Color]::FromArgb(254, 242, 242)",
        "  $bannerLbl.ForeColor = [System.Drawing.Color]::FromArgb(185, 28, 28)",
        "  $failureLog = Get-FailureLogPath",
        "  $bannerLbl.Text = if ($failureLog) { $detailText + ' · 日志：' + $failureLog } else { $detailText }",
        "  $bannerLbl.Visible = $true",
        "  $hintLbl.Visible = $false",
        "  $openBtn.Text = '打开原版系统'",
        "  $laterBtn.Text = '关闭'",
        "  $logBtn.Visible = [bool]$failureLog",
        "  $logBtn.Text = if ($logPath -and (Test-Path -LiteralPath $logPath)) { '查看安装日志' } elseif ($launchLogPath -and (Test-Path -LiteralPath $launchLogPath)) { '查看启动日志' } else { '打开日志目录' }",
        "  $openBtn.Visible = $true",
        "  $laterBtn.Visible = $true",
        "  $form.AcceptButton = $openBtn",
        "}",
        "$timer = New-Object System.Windows.Forms.Timer",
        "$timer.Interval = 500",
        "$timer.Add_Tick({",
        "  $script:ticks += 1",
        "  if ($script:ticks -eq 3) { $form.TopMost = $false }",
        "  if ($script:state -eq 'done' -or $script:state -eq 'failed') { return }",
        "  $resObj = $null",
        "  if ($resultPath -and (Test-Path -LiteralPath $resultPath)) {",
        "    try {",
        "      $candidate = Get-Content -LiteralPath $resultPath -Raw -Encoding UTF8 | ConvertFrom-Json",
        "      if ([string]$candidate.attempt_id -eq $attemptId) { $resObj = $candidate }",
        "    } catch {}",
        "  }",
        "  $resultSucceeded = ($null -ne $resObj -and [int]$resObj.exit_code -eq 0)",
        "  if ($null -ne $resObj -and [int]$resObj.exit_code -ne 0) {",
        "    Set-FailState ('系统更新未完成（退出码：' + $resObj.exit_code + '）') '请检查安装日志排查失败原因。'",
        "    return",
        "  }",
        "  if ($progressPath -and (Test-Path -LiteralPath $progressPath)) {",
        "    try {",
        "      $candidateProgress = Get-Content -LiteralPath $progressPath -Raw -Encoding UTF8 | ConvertFrom-Json",
        "      if ([string]$candidateProgress.attempt_id -eq $attemptId) {",
        "        $pObj = $candidateProgress",
        "        if ($pObj.stage -eq 'stopping' -and $script:state -eq 'stopping') {",
        "          $headlineLbl.Text = '正在关闭旧版程序与后台服务…'",
        "          $stepLbl.Text = '步骤 1 / 3 · 关闭旧版服务与桌面进程'",
        "        } elseif ($pObj.stage -eq 'installing') {",
        "          $script:state = 'installing'",
        "          $headlineLbl.Text = '正在安装 ' + $displayTarget + '，请勿关闭电脑…'",
        "          $subLbl.Text = '正在静默覆盖程序文件并更新系统组件，原有业务数据与配置将完整保留。'",
        "          $stepLbl.Text = '步骤 2 / 3 · 覆盖安装新版本文件'",
        "          if ($script:pct -lt 45) { $script:pct = 45 }",
        "        } elseif ($pObj.stage -eq 'restarting') {",
        "          $script:state = 'restarting'",
        "          $headlineLbl.Text = '安装完成，正在启动新版后台服务…'",
        "          $subLbl.Text = '正在等待本地服务端口就绪并确认新版组件启动状态。'",
        "          $stepLbl.Text = '步骤 3 / 3 · 启动并验证新版后台服务'",
        "          if ($script:pct -lt 90) { $script:pct = 90 }",
        "        } elseif ($pObj.stage -eq 'failed') {",
        "          $ec = if ($null -ne $pObj.exit_code) { $pObj.exit_code } else { '未知' }",
        "          Set-FailState ('系统更新未完成（退出码：' + $ec + '）') '请检查安装日志排查失败原因。'",
        "          return",
        "        }",
        "      }",
        "    } catch {}",
        "  }",
        "  if ($isStandby -and $resultSucceeded) { Set-DoneState; return }",
        "  if ($script:state -eq 'installing' -and $script:pct -lt 80 -and ($script:ticks % 2 -eq 0)) {",
        "    $script:pct += 1",
        "  }",
        "  $bar.Value = [Math]::Min(99, [Math]::Max(0, $script:pct))",
        "  $percentLbl.Text = ([string]$bar.Value) + '%'",
        "  $canProbe = ($script:state -eq 'restarting') -or $resultSucceeded",
        "  if ($canProbe -and ($script:ticks % 3 -eq 0)) {",
        "    $resp = $null",
        "    try {",
        "      $req = [System.Net.HttpWebRequest]::Create($probeUrl)",
        "      $req.Proxy = $null",
        "      $req.Timeout = 2000",
        "      $req.ReadWriteTimeout = 2000",
        "      $resp = $req.GetResponse()",
        "      $code = [int]$resp.StatusCode",
        "      $resp.Close()",
        "      $resp = $null",
        "      if ($code -eq 200) { Set-DoneState; return }",
        "    } catch {",
        "      if ($null -ne $resp) { try { $resp.Close() } catch {} }",
        "    }",
        "  }",
        "  if ($script:ticks -ge $maxTicks) {",
        "    Set-FailState '等待新版服务上线超时' '请检查后台服务状态后重试。'",
        "  }",
        "})",
        "$timer.Start()",
        "[void]$form.ShowDialog()",
    ]
    return "\r\n".join(lines) + "\r\n"


class LauncherWebBridge:
    """Patch 193C/216：服务端桌面壳 WebView2 JS 桥接层（已解锁直开大窗 + 零变形过渡 + 升级自动拉回）。"""

    def __init__(self):
        self.app_dir = get_app_dir()
        self.host, self.port = load_server_config()
        self.sync_cfg = sync_agent.load_sync_config()
        self._window = None

    def _navigate_in_window(self, url):
        if self._window is not None:
            # Patch 216：等待纯色过渡完成首帧绘制，再放大/居中并加载目标 URL。
            try:
                desktop_ui.prepare_webview_transition(self._window, timeout=0.25)
            except Exception:
                pass
            try:
                desktop_ui.center_webview_window(self._window, 1360, 860)
            except Exception:
                pass
            try:
                self._window.load_url(url)
                return True
            except Exception:
                pass
        webbrowser.open(url)
        return False

    def arm_upgrade_relaunch(self, target_version="", attempt_id="", progress_path="",
                             result_path="", log_path=""):
        """Patch 217/218：在当前交互会话拉起原生升级进度窗。

        进度/结果始终严格匹配本次 attempt_id；旧调用未传标识时仅从新鲜活动进度
        文件一次性绑定。脚本与图标均不占用安装目录文件句柄。
        """
        if sys.platform != "win32":
            return {"ok": False, "armed": False, "reason": "non-windows"}
        requested_attempt_id = str(attempt_id or "").strip()
        if requested_attempt_id and not _UPGRADE_ATTEMPT_ID_RE.fullmatch(requested_attempt_id):
            return {"ok": False, "armed": False, "reason": "invalid-attempt-id"}
        exe_path = sys.executable if getattr(sys, "frozen", False) else os.path.join(self.app_dir, "ShuCunDesktop.exe")
        if not exe_path or not os.path.isfile(exe_path):
            return {"ok": False, "armed": False, "reason": "exe-not-found"}

        try:
            from utils.system_updater import _update_log_paths, update_progress_path
            def_log, def_res = _update_log_paths(create=False)
            def_prog = update_progress_path()
        except Exception:
            base_logs = os.path.join(self.app_dir, "logs")
            def_log = os.path.join(base_logs, "update_install.log")
            def_res = os.path.join(base_logs, "update_last_result.json")
            def_prog = os.path.join(base_logs, "update_progress.json")

        eff_prog = (progress_path or "").strip() or def_prog
        eff_res = (result_path or "").strip() or def_res
        eff_log = (log_path or "").strip() or def_log
        resolved_attempt_id = requested_attempt_id
        if not resolved_attempt_id:
            resolved_attempt_id = _resolve_legacy_upgrade_attempt_id(
                eff_prog, target_version, max_age_seconds=10.0
            )
            if not resolved_attempt_id:
                return {"ok": False, "armed": False, "reason": "attempt-id-required"}

        icon_path = os.path.join(self.app_dir, "favicon.ico")
        role = (self.sync_cfg or {}).get("role", "standalone")
        ps1_path = ""
        err_log_path = ""
        try:
            import tempfile
            safe_attempt = re.sub(r"[^A-Za-z0-9_-]", "_", resolved_attempt_id)
            temp_dir = tempfile.gettempdir()
            ps1_path = os.path.join(
                temp_dir, f"shucun_upgrade_ui_{safe_attempt}.ps1"
            )
            err_log_path = os.path.join(temp_dir, f"shucun_upgrade_ui_{safe_attempt}.err.log")
            ps1_content = build_upgrade_progress_ps1(
                exe_path=exe_path,
                port=self.port,
                progress_path=eff_prog,
                result_path=eff_res,
                log_path=eff_log,
                target_version=str(target_version or ""),
                current_version=str(VERSION or ""),
                deploy_role=role,
                icon_path=icon_path,
                attempt_id=resolved_attempt_id,
                launch_log_path=err_log_path,
            )
            # UTF-8 with BOM + 已含 CRLF 的脚本，newline="" 避免 Windows 再次翻译为 \r\r\n。
            with open(ps1_path, "w", encoding="utf-8-sig", newline="") as sf:
                sf.write(ps1_content)
            from utils.system_updater import _windows_background_creation_flags
            flags = _windows_background_creation_flags()
            err_fh = None
            try:
                err_fh = open(err_log_path, "wb")
                subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-STA",
                        "-WindowStyle",
                        "Hidden",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        ps1_path,
                    ],
                    creationflags=flags,
                    close_fds=True,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=err_fh,
                )
            finally:
                if err_fh is not None:
                    try:
                        err_fh.close()
                    except OSError:
                        pass
            return {
                "ok": True,
                "armed": True,
                "target_version": str(target_version or ""),
                "attempt_id": resolved_attempt_id,
                "progress_path": eff_prog,
                "result_path": eff_res,
                "log_path": eff_log,
                "ui_script": ps1_path,
                "err_log": err_log_path,
            }
        except Exception as exc:
            if err_log_path:
                try:
                    with open(err_log_path, "a", encoding="utf-8", newline="") as ef:
                        ef.write(
                            f"upgrade UI launch failed: {type(exc).__name__}: {exc}\r\n"
                        )
                except OSError:
                    pass
            result = {"ok": False, "armed": False, "reason": str(exc)}
            if resolved_attempt_id:
                result["attempt_id"] = resolved_attempt_id
            if err_log_path:
                result["err_log"] = err_log_path
            return result

    def get_init_state(self):
        """零阻塞秒返横幅与角色信息，确保窗口 50ms 内弹出不假死。"""
        banner_txt, banner_bg, _ = format_sync_banner(self.sync_cfg)
        banner_level = "ok"
        if banner_bg.lower() in ("#fef2f2", "#dc2626"):
            banner_level = "warn"
        elif banner_bg.lower() in ("#eff6ff", "#0284c7"):
            banner_level = "info"

        role = self.sync_cfg.get("role", "standalone")
        role_label = "主用机" if role == "primary" else ("备用机" if _is_standby_role(role) else "单机版")
        peer_ip = (self.sync_cfg.get("peer_ip") or "").strip()

        return {
            "role": role,
            "role_label": role_label,
            "banner_text": banner_txt,
            "banner_level": banner_level,
            "auto_action": "",
            "need_pullback": False,
            "need_stop_peer": False,
            "pullback_hint": "",
            "peer_ip": peer_ip,
            "port": self.port,
        }

    def probe_startup_state(self):
        """首帧渲染后由前端异步调用，执行快速内网探测（超时 0.8s-1.5s）。"""
        role = self.sync_cfg.get("role", "standalone")
        peer_ip = (self.sync_cfg.get("peer_ip") or "").strip()
        res = {
            "auto_action": "",
            "need_pullback": False,
            "need_stop_peer": False,
            "pullback_action": "",
            "pullback_title": "",
            "pullback_btn_text": "",
            "pullback_hint": "",
            "sub_title": "",
            "status_hint": "就绪：请输入本机启动口令",
        }

        # 场景 A：主机 2（standby）且本机 5000 未跑 + 主机 1 在线 -> 自动直连主机 1（防双写）
        if _is_standby_role(role) and peer_ip:
            if is_port_open(self.port, timeout=0.6):
                host1_up = is_port_open(self.port, host=peer_ip, timeout=0.6)
                ks = request_key_status(self.port)
                if ks and (ks.get("unlocked") or ks.get("initialized")):
                    res["auto_action"] = "already_unlocked"
                    if host1_up:
                        res["status_hint"] = (
                            f"警告：本机 5000 正在运行且主机 1（{peer_ip}）在线，主备同步已暂停；"
                            f"如非应急办公，请停止本机后台服务以恢复直连主用机"
                        )
                    return res
                if host1_up:
                    res["sub_title"] = f"办公楼主机 1（{peer_ip}）当前在线，但本机 5000 服务正在运行"
                    res["status_hint"] = (
                        f"警告：本机 5000 正在运行且主机 1（{peer_ip}）在线，主备同步已暂停；"
                        f"建议先停止本机「社区综合管理系统后台服务」"
                    )
                else:
                    res["sub_title"] = "主机 1 当前离线，输入本机独立口令可进入临时应急模式"
                    res["status_hint"] = "本机应急服务正在运行，请输入本机启动口令解锁"
                return res
            if is_port_open(self.port, host=peer_ip, timeout=0.8):
                res["auto_action"] = "direct_host1"
                return res
            res["sub_title"] = "主机 1 当前离线，输入本机独立口令可进入临时应急模式"
            res["status_hint"] = "办公楼主用机未开机，输入本机口令可开启服务大厅应急模式"
            return res

        # 场景 B：主机 1（primary）按四态硬门禁检测主机 2 状态（Patch 214）
        if role == "primary" and peer_ip:
            peer_st = query_peer_status(self.sync_cfg)
            if peer_st:
                local_summary = sync_agent.collect_db_summary(self.sync_cfg["data_dir"])
                decision = sync_agent.evaluate_pullback_decision(local_summary, peer_st)
                st_code = decision["state"]
                if st_code == "A_stop_only":
                    res["need_stop_peer"] = True
                    res["need_pullback"] = False
                    res["pullback_action"] = "stop_only"
                    res["pullback_title"] = "检测到备用机业务服务被误启动（非应急态）"
                    res["pullback_btn_text"] = "仅远程关闭备用机 5000 并恢复同步（不覆盖主库）"
                    res["pullback_hint"] = decision["reason"]
                    res["status_hint"] = "请先关闭误启动的备机 5000（不会覆盖主库）"
                    return res
                if st_code == "C_stop_clear":
                    res["need_stop_peer"] = True
                    res["need_pullback"] = False
                    res["pullback_action"] = "stop_only"
                    res["pullback_title"] = "备用机应急期间无新增业务数据"
                    res["pullback_btn_text"] = "远程关闭备用机并清除应急标记（保留主库）"
                    res["pullback_hint"] = decision["reason"]
                    res["status_hint"] = "备机无新增数据，关闭备机即可恢复主备同步"
                    return res
                if st_code == "B_pullback":
                    res["need_stop_peer"] = bool(peer_st.get("biz_running"))
                    res["need_pullback"] = True
                    res["pullback_action"] = "pullback"
                    res["pullback_title"] = "检测到备用机有更新的应急数据"
                    res["pullback_btn_text"] = (
                        "先关闭服务大厅备机并一键拉回最新数据"
                        if peer_st.get("biz_running")
                        else "一键拉回服务大厅应急数据（推荐）"
                    )
                    res["pullback_hint"] = decision["reason"]
                    res["status_hint"] = "请先回迁服务大厅应急数据再启动主用机"
                    return res
                if st_code == "D_conflict_block":
                    res["need_stop_peer"] = False
                    res["need_pullback"] = False
                    res["pullback_action"] = "conflict_block"
                    res["pullback_title"] = "防覆盖熔断：检测到双机数据异常分叉或备机数据缩水"
                    res["pullback_btn_text"] = "已禁止自动覆盖，请先人工核对两台主机数据"
                    res["pullback_hint"] = decision["reason"]
                    res["status_hint"] = "已触发防覆盖熔断，请先人工核对数据后再操作"
                    return res

        # 场景 C：本机后台服务已运行且已完成口令解锁 -> 免输口令秒进
        if is_port_open(self.port, timeout=0.6):
            ks = request_key_status(self.port)
            if ks and (ks.get("unlocked") or ks.get("initialized")):
                res["auto_action"] = "already_unlocked"
                return res
            res["status_hint"] = "后台服务已开机自启，请输入本机启动口令解锁"
            return res

        return res

    def open_host1_direct(self):
        url = build_peer_entry_url(self.sync_cfg, self.port)
        if not url:
            return {"ok": False, "message": "未配置备机对端固定 IP，请重新运行服务端安装包。"}
        self._navigate_in_window(url)
        return {"ok": True, "url": url}

    def open_local_direct(self):
        url = f"http://127.0.0.1:{self.port}"
        self._navigate_in_window(url)
        return {"ok": True, "url": url}

    def stop_peer_only(self):
        """Patch 214：仅远程关闭误启动/只读应急的备机 5000 并清除应急标记，严禁拉库覆盖主库。"""
        peer_st = query_peer_status(self.sync_cfg)
        if peer_st and peer_st.get("biz_running"):
            stopped, stop_msg = request_peer_stop(self.sync_cfg)
            if not stopped:
                return {"ok": False, "message": f"无法远程关闭备用机：{stop_msg}，请到服务大厅手动关闭后再试。"}
            time.sleep(0.8)
        if peer_st and peer_st.get("emergency_active"):
            try:
                sync_agent.peer_request(
                    self.sync_cfg["peer_ip"],
                    self.sync_cfg["sync_port"],
                    self.sync_cfg["sync_token"],
                    "/sync/clear-emergency",
                    method="POST",
                    body_bytes=b"{}",
                    timeout=8,
                )
            except Exception as exc:
                return {"ok": False, "message": f"备机已停服，但清除应急标记失败：{exc}"}
        return {"ok": True, "message": "已远程关闭备用机 5000 服务并保留主库数据，请输入本机口令解锁进入系统。"}

    def do_pullback(self):
        """若备用机处于正规应急状态且通过硬门禁校验，先远程停机再执行安全回迁。"""
        peer_st = query_peer_status(self.sync_cfg)
        if not peer_st:
            return {"ok": False, "message": "无法连接备用机 5001 同步服务，请检查网络后再试。"}
        decision = sync_agent.evaluate_pullback_decision(
            sync_agent.collect_db_summary(self.sync_cfg["data_dir"]), peer_st
        )
        if decision["state"] in ("A_stop_only", "C_stop_clear"):
            return self.stop_peer_only()
        if decision["state"] == "D_conflict_block":
            return {"ok": False, "message": decision["reason"]}
        if not decision["allow_pullback"]:
            return {"ok": False, "message": decision["reason"]}
        if peer_st.get("biz_running"):
            stopped, stop_msg = request_peer_stop(self.sync_cfg)
            if not stopped:
                return {"ok": False, "message": f"无法远程关闭备用机：{stop_msg}，请到服务大厅手动关闭后再试。"}
            time.sleep(1.0)
        ok, msg = request_local_pullback(self.sync_cfg)
        if not ok and ("WinError" in msg or "Connection refused" in msg or "urlopen" in msg or "URLError" in msg):
            ok, msg = sync_agent.pull_from_peer(self.sync_cfg)
        return {"ok": bool(ok), "message": msg}

    def unlock_and_start(self, password):
        pwd = (password or "").strip()
        if len(pwd) < 8:
            return {"ok": False, "message": "启动口令至少 8 位，请重新输入。"}

        t0 = time.perf_counter()
        role = self.sync_cfg.get("role", "standalone")
        peer_ip = (self.sync_cfg.get("peer_ip") or "").strip()
        _log_startup("unlock_begin", "role=%s port=%s" % (role, self.port))
        if _is_standby_role(role) and peer_ip and not is_port_open(self.port, timeout=0.6):
            if is_port_open(self.port, host=peer_ip, timeout=0.8):
                url = build_peer_entry_url(self.sync_cfg, self.port)
                self._navigate_in_window(url)
                _log_startup("standby_direct_peer", "url=%s" % url, elapsed=time.perf_counter() - t0)
                return {"ok": True, "url": url, "message": f"主机 1（{peer_ip}）已恢复在线，已自动直连主用机。"}
            # Patch 214：WebView2 备机确认主用机离线进入应急时，必须写入 emergency_active=True
            marked, mark_msg = sync_agent.set_emergency_local(self.sync_cfg, True)
            if not marked:
                _log_startup("standby_mark_emergency_failed", mark_msg, elapsed=time.perf_counter() - t0)
                return {"ok": False, "message": f"无法写入本机应急状态标记，已阻止启动：{mark_msg}"}

        if not is_port_open(self.port, timeout=0.6):
            _log_startup("service_start_request", "service=ShuCunManagementService")
            if not try_start_windows_service("ShuCunManagementService"):
                try:
                    start_server_hidden(self.app_dir)
                except Exception as exc:
                    _log_startup("service_start_failed", str(exc), elapsed=time.perf_counter() - t0)
                    return {"ok": False, "message": f"拉起后台服务失败：{exc}"}

            deadline = time.time() + 25.0
            while time.time() < deadline:
                if is_port_open(self.port, timeout=0.6):
                    break
                time.sleep(0.4)
            if not is_port_open(self.port, timeout=0.6):
                _log_startup("service_port_timeout", "port=%s" % self.port, elapsed=time.perf_counter() - t0)
                return {"ok": False, "message": "后台服务启动超时，请检查 5000 端口是否被占用。"}
            _log_startup("service_port_ready", "port=%s" % self.port, elapsed=time.perf_counter() - t0)
        else:
            _log_startup("service_port_already_open", "port=%s" % self.port, elapsed=time.perf_counter() - t0)

        ks = request_key_status(self.port)
        _log_startup(
            "key_status",
            "unlocked=%s initialized=%s" % (
                bool(ks and ks.get("unlocked")), bool(ks and ks.get("initialized"))),
            elapsed=time.perf_counter() - t0,
        )
        if ks and (ks.get("unlocked") or ks.get("initialized")):
            url = f"http://127.0.0.1:{self.port}"
            self._navigate_in_window(url)
            _log_startup("navigate_already_unlocked", "url=%s" % url, elapsed=time.perf_counter() - t0)
            return {"ok": True, "url": url, "message": "后台服务已解锁，正在进入系统..."}

        token = request_bootstrap_token(self.port)
        if not token:
            _log_startup("bootstrap_token_failed", elapsed=time.perf_counter() - t0)
            return {"ok": False, "message": "无法获取启动令牌，请稍后重试。"}
        _log_startup("bootstrap_token_ok", elapsed=time.perf_counter() - t0)

        t_key = time.perf_counter()
        ok, msg = request_bootstrap_key(self.port, token, pwd)
        _log_startup(
            "bootstrap_key_result",
            "ok=%s msg=%s timeout=%ss" % (ok, msg, BOOTSTRAP_KEY_TIMEOUT_SECONDS),
            elapsed=time.perf_counter() - t_key,
        )
        if not ok:
            return {"ok": False, "message": msg or "口令验证失败，请确认后重试。"}

        url = f"http://127.0.0.1:{self.port}"
        self._navigate_in_window(url)
        _log_startup("navigate_after_unlock", "url=%s" % url, elapsed=time.perf_counter() - t0)
        return {"ok": True, "url": url, "message": "解锁成功，正在进入系统..."}


def run_webview_launcher():
    """路线 A：使用 WebView2 渲染服务端桌面壳，已解锁时直接居中打开 1360x860 大窗，零白屏零跳变。"""
    import webview  # type: ignore
    bridge = LauncherWebBridge()
    direct_url = quick_probe_unlocked_url(bridge.port, bridge.sync_cfg)
    if direct_url:
        cx, cy = desktop_ui.get_centered_window_pos(1360, 860)
        win_kwargs = {
            "url": direct_url,
            "js_api": bridge,
            "width": 1360,
            "height": 860,
            "min_size": (1024, 680),
            "background_color": "#f1f5f9",
        }
    else:
        cx, cy = desktop_ui.get_centered_window_pos(470, 510)
        win_kwargs = {
            "html": desktop_ui.LAUNCHER_HTML,
            "js_api": bridge,
            "width": 470,
            "height": 510,
            "min_size": (430, 440),
            "background_color": "#f1f5f9",
        }
    if cx is not None and cy is not None:
        win_kwargs["x"] = cx
        win_kwargs["y"] = cy
    win = webview.create_window(f"{APP_NAME} {VERSION}", **win_kwargs)
    bridge._window = win
    desktop_ui.start_webview_with_icon(
        webview,
        window=win,
        app_dir=get_app_dir(),
        app_id="ShucunManagement.Server",
        title=f"{APP_NAME} {VERSION}",
        icon_name="favicon.ico",
    )
    return True


class Launcher:
    def __init__(self):
        self.app_dir = get_app_dir()
        self.host, self.port = load_server_config()
        self.sync_cfg = sync_agent.load_sync_config()
        self.pending_url = None
        self.start_time = 0.0

        desktop_ui.set_windows_app_id("ShucunManagement.Server")
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} {VERSION}")
        self.root.geometry("452x445")
        self.root.resizable(False, False)
        self.root.configure(bg="#f1f5f9")
        desktop_ui.apply_window_icon(self.root, self.app_dir)
        self.root.protocol("WM_DELETE_WINDOW", self.close_launcher_only)
        self.center_window()
        self.build_ui()
        self.root.after(80, self.start_flow)

    def center_window(self):
        self.root.update_idletasks()
        w, h = 452, 445
        x = (self.root.winfo_screenwidth() - w) // 2
        y = (self.root.winfo_screenheight() - h) // 2
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def build_ui(self):
        banner_txt, banner_bg, banner_fg = format_sync_banner(self.sync_cfg)
        self.banner_var = tk.StringVar(value=banner_txt)
        self.banner_label = tk.Label(
            self.root,
            textvariable=self.banner_var,
            font=("Microsoft YaHei UI", 9, "bold"),
            bg=banner_bg,
            fg=banner_fg,
            pady=7,
            padx=14,
            anchor="w",
        )
        self.banner_label.pack(fill=tk.X)

        wrap = tk.Frame(self.root, bg="#f1f5f9", padx=20, pady=14)
        wrap.pack(fill=tk.BOTH, expand=True)

        role = self.sync_cfg.get("role", "standalone")
        role_sub = (
            "办公楼主用机 · 后台服务常驻"
            if role == "primary"
            else ("服务大厅备用机 · 优先直连主机1" if _is_standby_role(role) else "单机部署 · 本地数据服务")
        )
        hero = desktop_ui.create_hero_header(wrap, APP_NAME, role_sub, VERSION, height=82)
        hero.pack(fill=tk.X, pady=(0, 12))

        card_shadow, card = desktop_ui.create_card(wrap, padx=16, pady=14)
        card_shadow.pack(fill=tk.X)

        tk.Label(
            card,
            text="本机独立启动口令（解锁后下次双击免输秒进）",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg="#ffffff",
            fg="#334155",
        ).pack(anchor="w", pady=(0, 6))
        self.pwd_var = tk.StringVar()
        pwd_wrap, self.pwd_entry = desktop_ui.create_styled_entry(card, textvariable=self.pwd_var, show="●", font_size=11)
        pwd_wrap.pack(fill=tk.X, pady=(0, 12))
        self.pwd_entry.bind("<Return>", lambda _e: self.on_submit_password())

        self.submit_btn = desktop_ui.create_rounded_button(
            card,
            "解锁并进入系统 →",
            self.on_submit_password,
            bg="#2563eb",
            hover_bg="#1d4ed8",
            height=42,
            font_size=11,
            parent_bg="#ffffff",
        )
        self.submit_btn.pack(fill=tk.X)

        self.status_var = tk.StringVar(value="正在后台快速检测服务与双机同步状态...")
        tk.Label(
            wrap,
            textvariable=self.status_var,
            font=("Microsoft YaHei UI", 9),
            bg="#e2e8f0",
            fg="#334155",
            wraplength=390,
            justify="left",
            padx=12,
            pady=7,
        ).pack(fill=tk.X, pady=(12, 8))

        self.progress = tk.Canvas(wrap, width=412, height=6, bg="#dbe3ef", highlightthickness=0)
        self.progress.pack(fill=tk.X)
        self.bar = self.progress.create_rectangle(0, 0, 0, 6, fill="#2563eb", outline="")

    def set_progress(self, percent, text):
        w = max(self.progress.winfo_width(), 412)
        self.progress.coords(self.bar, 0, 0, int(w * percent / 100), 6)
        self.status_var.set(text)
        try:
            self.root.update_idletasks()
        except Exception:
            pass

    def start_flow(self):
        """后台异步启动自检（绝不阻塞 Tkinter 主线程，彻底杜绝 Windows 未响应假死）。"""
        role = self.sync_cfg.get("role", "standalone")
        peer_ip = (self.sync_cfg.get("peer_ip") or "").strip()

        def _probe_worker():
            local_open = is_port_open(self.port, timeout=0.6)
            peer_open = False
            peer_st = None
            local_ks = None

            if _is_standby_role(role) and peer_ip and not local_open:
                peer_open = is_port_open(self.port, host=peer_ip, timeout=0.8)
            elif role == "primary" and peer_ip:
                peer_st = query_peer_status(self.sync_cfg)
            if local_open:
                local_ks = request_key_status(self.port)

            def _apply():
                self._apply_probe_result(role, peer_ip, local_open, peer_open, peer_st, local_ks)

            try:
                self.root.after(0, _apply)
            except Exception:
                pass

        threading.Thread(target=_probe_worker, daemon=True).start()

    def _apply_probe_result(self, role, peer_ip, local_open, peer_open, peer_st, local_ks):
        # 场景 A：主机 2（standby）且本机 5000 未跑 + 主机 1 在线 -> 自动直连主机 1
        if _is_standby_role(role) and peer_ip and not local_open:
            if peer_open:
                self.set_progress(100, "办公楼主用机在线，正在直接打开业务系统...")
                self.pending_url = build_peer_entry_url(self.sync_cfg, self.port)
                self.root.after(200, self.root.destroy)
                return
            self.set_progress(0, "办公楼主用机未开机，输入本机口令可开启服务大厅应急模式")
            return
        if _is_standby_role(role) and peer_ip and local_open:
            if local_ks and (local_ks.get("unlocked") or local_ks.get("initialized")):
                self.set_progress(100, "本机应急服务已解锁，正在打开系统...")
                self.pending_url = f"http://127.0.0.1:{self.port}"
                self.root.after(200, self.root.destroy)
                return
            self.set_progress(40, "本机应急服务正在运行，请输入本机启动口令解锁")
            return

        # 场景 B：主机 1（primary）按四态硬门禁检查主机 2 状态（Patch 214）
        if role == "primary" and peer_ip and peer_st:
            local_summary = sync_agent.collect_db_summary(self.sync_cfg["data_dir"])
            decision = sync_agent.evaluate_pullback_decision(local_summary, peer_st)
            st_code = decision["state"]
            if st_code == "D_conflict_block":
                messagebox.showerror("防覆盖熔断", decision["reason"])
                self.set_progress(0, "已熔断：请人工核对两台主机数据")
                return
            if st_code in ("A_stop_only", "C_stop_clear"):
                if messagebox.askyesno("关闭备用机后台服务（不覆盖主库）", f"{decision['reason']}\n\n是否立即远程关闭备用机 5000 服务并恢复主备同步？"):
                    stopped, stop_msg = request_peer_stop(self.sync_cfg)
                    if not stopped:
                        messagebox.showerror("无法关闭备用机", f"远程关闭失败：{stop_msg}")
                        self.set_progress(0, "已拦截：备用机未能关闭")
                        return
                    if peer_st.get("emergency_active"):
                        try:
                            sync_agent.peer_request(
                                self.sync_cfg["peer_ip"], self.sync_cfg["sync_port"],
                                self.sync_cfg["sync_token"], "/sync/clear-emergency",
                                method="POST", body_bytes=b"{}", timeout=8,
                            )
                        except Exception:
                            pass
                    messagebox.showinfo("已恢复同步", "已远程关闭备用机 5000 服务并保留主库数据。")
                else:
                    self.set_progress(0, "已暂停：请先关闭备用机 5000 服务")
                    return
            elif st_code == "B_pullback":
                if peer_st.get("biz_running"):
                    if not messagebox.askyesno("先关闭服务大厅备用机", f"{decision['reason']}\n\n是否先远程关闭备用机再拉回最新数据？"):
                        self.set_progress(0, "已暂停：请先关闭服务大厅备用机")
                        return
                    self.set_progress(20, "正在关闭服务大厅备用机后台服务...")
                    stopped, stop_msg = request_peer_stop(self.sync_cfg)
                    if not stopped:
                        messagebox.showerror("无法关闭服务大厅备用机", f"远程关闭失败：{stop_msg}")
                        self.set_progress(0, "已拦截：服务大厅备用机未能关闭")
                        return
                    time.sleep(1.0)
                if self.show_pullback_dialog():
                    self.set_progress(35, "正在一键从服务大厅同步回最新数据...")
                    ok, msg = request_local_pullback(self.sync_cfg)
                    if not ok:
                        messagebox.showerror("一键回迁失败", msg)
                        self.set_progress(0, "回迁失败，请检查网络或重试")
                        return
                    messagebox.showinfo("回迁完成", f"{msg}\n\n现在可以正常启动主用机。")
                else:
                    self.set_progress(0, "已取消回迁，请回迁后再启动主用机")
                    return

        # 场景 C：本机后台服务已在运行且已解锁 -> 懒人免输口令秒进
        if local_open:
            if local_ks and (local_ks.get("unlocked") or local_ks.get("initialized")):
                self.set_progress(100, "后台服务已就绪，正在打开系统窗口...")
                self.pending_url = f"http://127.0.0.1:{self.port}"
                self.root.after(200, self.root.destroy)
                return
            self.set_progress(40, "后台服务已开机自启，请输入口令解锁")
        else:
            self.set_progress(10, "就绪：请输入启动口令，确认后自动拉起后台服务")

    def show_pullback_dialog(self):
        """大字向导弹窗：一键从服务大厅同步回应急数据（Canvas 圆角精修版）。"""
        result = {"go": False}
        dlg = tk.Toplevel(self.root)
        dlg.title("检测到服务大厅有新数据")
        dlg.resizable(False, False)
        dlg.configure(bg="#fffbeb")
        desktop_ui.apply_window_icon(dlg, self.app_dir)
        dlg.transient(self.root)
        dlg.grab_set()

        wrap = tk.Frame(dlg, bg="#fffbeb", padx=22, pady=18)
        wrap.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            wrap,
            text="检测到服务大厅备用机有较新的应急数据",
            font=("Microsoft YaHei UI", 13, "bold"),
            bg="#fffbeb",
            fg="#b45309",
        ).pack(pady=(2, 8))

        card = tk.Frame(wrap, bg="#ffffff", highlightbackground="#fcd34d", highlightthickness=1, padx=16, pady=12)
        card.pack(fill=tk.X, pady=(0, 14))
        tk.Label(
            card,
            text="为防止旧数据覆盖新数据，请点击下方大按钮：\n• 自动备份本机旧库到 pre_pullback 目录\n• 同步服务大厅最新数据库与附件回本机",
            font=("Microsoft YaHei UI", 9),
            bg="#ffffff",
            fg="#334155",
            justify=tk.LEFT,
        ).pack(anchor="w")

        def _confirm():
            result["go"] = True
            dlg.destroy()

        desktop_ui.create_rounded_button(
            wrap,
            "一键从服务大厅同步回最新数据并启动",
            _confirm,
            bg="#d97706",
            hover_bg="#b45309",
            height=42,
            font_size=11,
            parent_bg="#fffbeb",
        ).pack(fill=tk.X, pady=(0, 8))
        tk.Button(
            wrap,
            text="暂不启动（取消）",
            command=dlg.destroy,
            bg="#f1f5f9",
            fg="#475569",
            activebackground="#e2e8f0",
            relief=tk.FLAT,
            bd=0,
            pady=6,
            font=("Microsoft YaHei UI", 9),
            cursor="hand2",
        ).pack(fill=tk.X)

        dlg.update_idletasks()
        dw, dh = 472, 300
        x = (dlg.winfo_screenwidth() - dw) // 2
        y = (dlg.winfo_screenheight() - dh) // 2
        dlg.geometry(f"{dw}x{dh}+{x}+{y}")
        self.root.wait_window(dlg)
        return result["go"]

    def on_submit_password(self):
        pwd = self.pwd_var.get()
        if not pwd:
            messagebox.showwarning("提示", "请输入启动口令")
            return

        role = self.sync_cfg.get("role", "standalone")
        peer_ip = self.sync_cfg.get("peer_ip", "")

        # 主机2 应急启动前防双写检查 + 标记应急态
        if _is_standby_role(role) and peer_ip and not is_port_open(self.port):
            if is_port_open(self.port, host=peer_ip, timeout=1.5):
                messagebox.showinfo("主用机已恢复", "检测到办公楼主用机已开机，将直接为您连入办公楼主用机。")
                self.pending_url = build_peer_entry_url(self.sync_cfg, self.port)
                self.root.destroy()
                return
            if not messagebox.askyesno(
                "开启服务大厅应急模式",
                "办公楼主用机当前离线，是否立即开启本机（服务大厅备用机）应急办公？\n\n"
                "提示：办公楼主用机恢复后，请先关闭本机服务再一键回迁。",
            ):
                return
            marked, mark_msg = sync_agent.set_emergency_local(self.sync_cfg, True)
            if not marked:
                messagebox.showerror("无法标记应急状态", mark_msg)
                return

        self.set_progress(15, "正在拉起后台服务...")
        if not is_port_open(self.port):
            try:
                start_server_hidden(self.app_dir)
            except Exception as exc:
                messagebox.showerror("启动失败", f"服务端启动失败：{exc}")
                return
        self.start_time = time.time()
        self.wait_and_submit(pwd)

    def wait_and_submit(self, password):
        if not is_port_open(self.port):
            if int(time.time() - self.start_time) >= 30:
                messagebox.showwarning("启动超时", "服务启动超时，请检查端口占用或防火墙。")
                return
            self.set_progress(min(30 + int(time.time() - self.start_time) * 2, 60), "等待后台服务就绪...")
            self.root.after(500, lambda: self.wait_and_submit(password))
            return

        ks = request_key_status(self.port)
        if ks and (ks.get("unlocked") or ks.get("initialized")):
            self.set_progress(100, "密钥已解锁，正在打开系统...")
            self.pending_url = f"http://127.0.0.1:{self.port}"
            self.root.after(200, self.root.destroy)
            return

        self.set_progress(65, "正在获取启动令牌...")
        token = request_bootstrap_token(self.port)
        if not token:
            self.set_progress(0, "获取启动令牌失败")
            messagebox.showerror("解锁失败", "无法获取启动令牌，请稍后重试。")
            return
        self.set_progress(75, "正在验证本机启动口令...")
        ok, msg = request_bootstrap_key(self.port, token, password)
        if ok:
            self.set_progress(100, "密钥已解锁，正在打开桌面窗口...")
            self.pending_url = f"http://127.0.0.1:{self.port}"
            self.root.after(250, self.root.destroy)
        else:
            self.set_progress(0, msg or "口令提交失败")
            messagebox.showerror("解锁失败", f"{msg}\n请确认口令后重试（不锁定）。")

    def close_launcher_only(self):
        self.pending_url = None
        self.root.destroy()

    def run(self):
        self.root.mainloop()
        if self.pending_url:
            open_app_window(self.pending_url, title=f"{APP_NAME} {VERSION}")


def main():
    desktop_ui.enable_windows_dpi_awareness()
    if desktop_ui.has_webview2_runtime():
        try:
            run_webview_launcher()
            return
        except Exception:
            pass
    Launcher().run()


if __name__ == "__main__":
    main()
