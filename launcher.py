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
APP_NAME = "村务综合管理系统"
BOOTSTRAP_PATH = "/auth/bootstrap-key"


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


def request_bootstrap_key(port, token, password):
    url = f"http://127.0.0.1:{port}{BOOTSTRAP_PATH}"
    query = urllib.parse.urlencode({"token": token, "password": password})
    req = urllib.request.Request(f"{url}?{query}", method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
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
        win = webview.create_window(title, url, width=1360, height=860, min_size=(1024, 680))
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


class LauncherWebBridge:
    """Patch 193C：服务端桌面壳 WebView2 JS 桥接层（0ms 秒开 + 异步快探测 + standby 防双写 + 远程停备机回迁）。"""

    def __init__(self):
        self.app_dir = get_app_dir()
        self.host, self.port = load_server_config()
        self.sync_cfg = sync_agent.load_sync_config()
        self._window = None

    def _navigate_in_window(self, url):
        if self._window is not None:
            try:
                self._window.resize(1360, 860)
            except Exception:
                pass
            try:
                self._window.load_url(url)
                return True
            except Exception:
                pass
        webbrowser.open(url)
        return False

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
                        f"建议先停止本机「村务综合管理系统后台服务」"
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

        role = self.sync_cfg.get("role", "standalone")
        peer_ip = (self.sync_cfg.get("peer_ip") or "").strip()
        if _is_standby_role(role) and peer_ip and not is_port_open(self.port, timeout=0.6):
            if is_port_open(self.port, host=peer_ip, timeout=0.8):
                url = build_peer_entry_url(self.sync_cfg, self.port)
                self._navigate_in_window(url)
                return {"ok": True, "url": url, "message": f"主机 1（{peer_ip}）已恢复在线，已自动直连主用机。"}
            # Patch 214：WebView2 备机确认主用机离线进入应急时，必须写入 emergency_active=True
            marked, mark_msg = sync_agent.set_emergency_local(self.sync_cfg, True)
            if not marked:
                return {"ok": False, "message": f"无法写入本机应急状态标记，已阻止启动：{mark_msg}"}

        if not is_port_open(self.port, timeout=0.6):
            if not try_start_windows_service("ShuCunManagementService"):
                try:
                    start_server_hidden(self.app_dir)
                except Exception as exc:
                    return {"ok": False, "message": f"拉起后台服务失败：{exc}"}

            deadline = time.time() + 25.0
            while time.time() < deadline:
                if is_port_open(self.port, timeout=0.6):
                    break
                time.sleep(0.4)
            if not is_port_open(self.port, timeout=0.6):
                return {"ok": False, "message": "后台服务启动超时，请检查 5000 端口是否被占用。"}

        ks = request_key_status(self.port)
        if ks and (ks.get("unlocked") or ks.get("initialized")):
            url = f"http://127.0.0.1:{self.port}"
            self._navigate_in_window(url)
            return {"ok": True, "url": url, "message": "后台服务已解锁，正在进入系统..."}

        token = request_bootstrap_token(self.port)
        if not token:
            return {"ok": False, "message": "无法获取启动令牌，请稍后重试。"}

        ok, msg = request_bootstrap_key(self.port, token, pwd)
        if not ok:
            return {"ok": False, "message": msg or "口令验证失败，请确认后重试。"}

        url = f"http://127.0.0.1:{self.port}"
        self._navigate_in_window(url)
        return {"ok": True, "url": url, "message": "解锁成功，正在进入系统..."}


def run_webview_launcher():
    """路线 A：使用 WebView2 渲染服务端桌面壳，解锁/直连后同窗加载系统页面。"""
    import webview  # type: ignore
    bridge = LauncherWebBridge()
    win = webview.create_window(
        f"{APP_NAME} {VERSION}",
        html=desktop_ui.LAUNCHER_HTML,
        js_api=bridge,
        width=470,
        height=510,
        min_size=(430, 440),
    )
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
