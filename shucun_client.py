#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ShuCun Management System V2.45.1 LAN client.

V2.45.2（049）：加设备准入握手。
    连接 = 探测端口 → 握手（机器码 + 凭证）→ 按状态分支：
      disabled  单机版，无需准入 → 直接打开（旧行为）
      pending   首次登记，已保存凭证 → 提示等待管理员审批
      approved  拿到会话 token → 打开 /auth/login?device_token=…（服务端种 cookie）
      revoked   已被撤销 → 提示联系管理员
"""
import configparser
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
import desktop_ui
tk = None
messagebox = None


def _ensure_tk():
    """Patch 220：惰性加载 tkinter，WebView2 主路径启动时不再预加载 Tcl/Tk。"""
    global tk, messagebox
    if tk is None:
        try:
            import tkinter as _tk
            from tkinter import messagebox as _messagebox
            tk = _tk
            messagebox = _messagebox
        except ImportError:
            tk = None
            messagebox = None
    return tk, messagebox

from utils.version import VERSION
APP_NAME = "社区综合管理系统"
CLIENT_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "ShucunManagementClient")
CONFIG_FILE = os.path.join(CLIENT_DIR, "client_config.ini")
CREDENTIAL_FILE = os.path.join(CLIENT_DIR, "device_credential.json")
WINDOW_WIDTH = 430
WINDOW_HEIGHT = 620
HANDSHAKE_TIMEOUT = 6


def _client_startup_log_path():
    override = (os.environ.get("SHUCUN_CLIENT_LOG_PATH") or "").strip()
    if override:
        return override
    return os.path.join(CLIENT_DIR, "logs", "client_startup.log")


def _log_client_startup(stage, detail="", elapsed=None):
    """Patch 239：客户端启动分阶段日志（best-effort，不阻断启动）。"""
    try:
        path = _client_startup_log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        line = "%s [client] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), stage)
        if elapsed is not None:
            line += " elapsed=%.2fs" % float(elapsed)
        if detail:
            line += " " + str(detail)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def cleanup_pyinstaller_temp():
    try:
        temp_root = tempfile.gettempdir()
        current = getattr(sys, "_MEIPASS", "")
        for name in os.listdir(temp_root):
            if not name.startswith("_MEI"):
                continue
            path = os.path.join(temp_root, name)
            if current and os.path.abspath(path) == os.path.abspath(current):
                continue
            try:
                shutil.rmtree(path, ignore_errors=True)
            except Exception:
                pass
    except Exception:
        # Patch 220：首屏启动优先，遗留临时目录清理失败不得影响客户端打开。
        return


def cleanup_pyinstaller_temp_async():
    """Patch 220：后台守护线程异步清理旧版 --onefile 遗留的 _MEI* 目录。"""
    def _run():
        try:
            cleanup_pyinstaller_temp()
        except Exception:
            pass

    try:
        t = threading.Thread(target=_run, name="cleanup-mei-temp", daemon=True)
        t.start()
        return t
    except Exception:
        return None


def prepare_tk_runtime():
    """将旧版 onefile 包内的 Tcl/Tk 数据稳定落到用户目录，再交给 tkinter 使用。

    部分 Windows 终端策略会让 Tcl 无法识别 ``%TEMP%\\_MEI*`` 解包目录，
    即使 init.tcl 与源文件完全一致。使用 LOCALAPPDATA 的固定目录可绕开该
    环境差异，同时复用缓存，避免每次启动重复解包 Tcl/Tk 脚本。

    Patch 220 起客户端改为 PyInstaller --onedir，Tcl/Tk 数据直接位于安装目录
    ``_internal`` 下，不再每次兜底启动都复制整套运行库。本函数只处理旧版
    onefile 的 ``_MEI*`` 临时目录。
    """
    if not getattr(sys, "frozen", False):
        return False
    meipass = getattr(sys, "_MEIPASS", "")
    if not meipass:
        return False
    if not os.path.basename(os.path.normpath(meipass)).startswith("_MEI"):
        return False

    root = os.path.join(
        os.path.dirname(os.path.abspath(sys.executable)),
        "runtime",
        "tk",
    )
    mapping = {
        os.path.join(meipass, "_tcl_data"): os.path.join(root, "_tcl_data"),
        os.path.join(meipass, "_tk_data"): os.path.join(root, "_tk_data"),
        os.path.join(meipass, "tcl8"): os.path.join(root, "tcl8"),
    }
    if not os.path.isfile(os.path.join(meipass, "_tcl_data", "init.tcl")):
        return False
    if not os.path.isdir(os.path.join(meipass, "_tk_data")):
        return False

    os.makedirs(root, exist_ok=True)
    mapping = {
        src: os.path.join(root, os.path.basename(src))
        for src in mapping
    }

    for src, dst in mapping.items():
        if not os.path.isdir(src):
            continue
        if os.path.isdir(dst):
            shutil.rmtree(dst, ignore_errors=True)
        try:
            shutil.copytree(src, dst)
        except OSError:
            return False

    tcl_dir = mapping[os.path.join(meipass, "_tcl_data")]
    tk_dir = mapping[os.path.join(meipass, "_tk_data")]
    if not os.path.isfile(os.path.join(tcl_dir, "init.tcl")):
        return False
    os.environ["TCL_LIBRARY"] = tcl_dir
    os.environ["TK_LIBRARY"] = tk_dir
    return True


def load_config():
    os.makedirs(CLIENT_DIR, exist_ok=True)
    config = configparser.ConfigParser()
    config.optionxform = str
    if not config.has_section("client"):
        config.add_section("client")
    if os.path.exists(CONFIG_FILE):
        try:
            config.read(CONFIG_FILE, encoding="utf-8-sig")
        except Exception:
            pass
    return config


def save_config(host, port, backup_host=""):
    config = load_config()
    config.set("client", "host", host)
    config.set("client", "backup_host", backup_host)
    config.set("client", "port", str(port))
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        config.write(f)


def resolve_active_host(primary_host, backup_host, port):
    """主/备双 IP 自动探测：先探主服务器（2秒超时），不通则自动切换备用服务器。返回 (host, used_backup)。"""
    if primary_host and check_server(primary_host, port):
        return primary_host, False
    if backup_host and backup_host != primary_host and check_server(backup_host, port):
        return backup_host, True
    return None, False


def open_client_url(url, title=APP_NAME):
    """优先使用 WebView2 桌面窗；缺失时回退系统默认浏览器，并保持进程存活直到浏览器关闭。"""
    try:
        import webview  # type: ignore
        cx, cy = desktop_ui.get_centered_window_pos(1360, 860)
        win_kwargs = {"width": 1360, "height": 860, "min_size": (1024, 680), "background_color": "#f1f5f9"}
        if cx is not None and cy is not None:
            win_kwargs["x"] = cx
            win_kwargs["y"] = cy
        win = webview.create_window(title, url, **win_kwargs)
        desktop_ui.start_webview_with_icon(
            webview,
            window=win,
            app_dir=os.path.dirname(os.path.abspath(__file__)),
            app_id="ShucunManagement.Client",
            title=title,
            icon_name="client_icon.ico",
        )
        return "webview"
    except Exception:
        if sys.platform == "win32":
            try:
                import subprocess
                proc = subprocess.Popen(["cmd", "/c", "start", "", url])
                proc.wait()
            except Exception:
                webbrowser.open(url)
        else:
            webbrowser.open(url)
        return "browser"


def check_server(host, port, timeout=0.8):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- 设备准入

def _stable_machine_id():
    """稳定机器标识（必须与服务端设备准入机器码同源同算法）。

    客户端只计算机器码，不依赖服务端 cryptography 运行时。
    """
    import sys as _sys
    try:
        if _sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SOFTWARE\Microsoft\Cryptography") as key:
                value, _ = winreg.QueryValueEx(key, "MachineGuid")
                return str(value or "")
        else:
            for path in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
                if os.path.exists(path):
                    with open(path, encoding="utf-8") as f:
                        value = f.read().strip()
                    if value:
                        return value
    except Exception:
        pass
    return ""


def get_machine_code():
    """机器码：MAC + 稳定机器标识 → SHA256 前 16 位大写（与 utils/license.get_machine_code 等价）。"""
    import hashlib
    import uuid
    raw = f"{hex(uuid.getnode()).upper()}|{_stable_machine_id()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16].upper()


def load_credential():
    if not os.path.exists(CREDENTIAL_FILE):
        return None
    try:
        with open(CREDENTIAL_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and data.get("sign") else None
    except Exception:
        return None


def save_credential(credential):
    if not isinstance(credential, dict):
        return
    os.makedirs(CLIENT_DIR, exist_ok=True)
    with open(CREDENTIAL_FILE, "w", encoding="utf-8") as f:
        json.dump(credential, f, ensure_ascii=False, indent=2)


def post_json(url, payload):
    """POST JSON（Content-Type: application/json —— 服务端 CSRF 对 JSON 豁免）。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=HANDSHAKE_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def handshake(host, port, machine_code, credential, label=""):
    """返回 (status, data, error)。status ∈ disabled/pending/approved/revoked/invalid。"""
    base = f"http://{host}:{int(port)}"
    try:
        payload = {"machine_code": machine_code, "label": label}
        if credential:
            payload["credential"] = credential
        body = post_json(f"{base}/device/handshake", payload)
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            return "error", {}, f"服务端返回 HTTP {exc.code}"
    except Exception as exc:
        return "error", {}, f"握手失败：{type(exc).__name__}"

    data = body.get("data") or {}
    if not body.get("success"):
        return data.get("status") or "error", data, body.get("msg") or "握手被拒绝"
    return data.get("status") or "error", data, ""


# ---------------------------------------------------------------- UI
# ---------------------------------------------------------------- UI (Patch 193B: Route A WebView2 + Polished Tkinter Fallback)


def _normalize_host_port(raw_host, raw_port):
    host = (raw_host or "").strip().replace("http://", "").replace("https://", "").strip("/")
    port_text = (str(raw_port) if raw_port is not None else "").strip() or "5000"
    if ":" in host and host.count(":") == 1:
        host, port_text = host.rsplit(":", 1)
    try:
        port = int(port_text)
    except ValueError:
        return None, None
    if not host or port < 1 or port > 65535:
        return None, None
    return host, port


def _parse_credential_str(raw_text):
    text = (raw_text or "").strip()
    if not text:
        return load_credential()
    try:
        data = json.loads(text)
        if isinstance(data, dict) and (data.get("sign") or (data.get("payload") and data.get("signature"))):
            return data
    except Exception:
        pass
    return load_credential()


class ClientWebBridge:
    """WebView2 JS 桥接层：负责机器码复制、主备自动探测、设备准入握手与同窗跳转。"""

    def __init__(self):
        self.machine_code = get_machine_code()
        # 必须是私有属性：pywebview 的 util.get_functions() 会递归遍历 js_api 上所有
        # 非下划线、非 callable 的属性来枚举可调用方法；Window 对象会把整棵 WinForms
        # 控件树拖进去，递归到 AccessibilityObject 直接 RecursionError，结果是
        # window.pywebview.api 一个方法都没有（页面停在「加载中...」）。
        self._window = None

    def get_init_state(self):
        """零阻塞秒返已保存配置与机器码，网络探测由前端首帧渲染后异步调用 probe_servers。"""
        cfg = load_config()
        host = cfg.get("client", "host", fallback="192.168.1.100").strip() or "192.168.1.100"
        backup_host = cfg.get("client", "backup_host", fallback="192.168.1.101").strip()
        port = cfg.get("client", "port", fallback="5000").strip() or "5000"
        cred = load_credential()
        return {
            "version": VERSION,
            "machine_code": self.machine_code,
            "host": host,
            "backup_host": backup_host,
            "port": port,
            "credential_json": json.dumps(cred, ensure_ascii=False) if cred else "",
            "primary_online": None,
            "backup_online": None,
            "checking": True,
        }

    def probe_servers(self, host, backup_host, port):
        """后台快速探测主/备服务器在线状态（单次超时 0.8s，不阻塞首屏渲染）。"""
        p_int = int(port) if str(port).isdigit() else 5000
        primary_online = check_server(host, p_int) if host else False
        backup_online = False
        if not primary_online and backup_host and backup_host != host:
            backup_online = check_server(backup_host, p_int)
        return {"primary_online": primary_online, "backup_online": backup_online}

    def save_advanced_settings(self, raw_host, raw_backup_host, raw_port, raw_cred=""):
        """高级设置子页保存：校验端口与凭证并立即持久化，返回主连接页即可生效。"""
        host, port = _normalize_host_port(raw_host or "192.168.1.100", raw_port)
        if not host:
            return {"ok": False, "message": "端口格式有误（需为 1–65535 的数字），请重新输入。"}
        backup_host = (raw_backup_host or "").strip().replace("http://", "").replace("https://", "").strip("/")
        cred_text = (raw_cred or "").strip()
        if cred_text:
            try:
                parsed = json.loads(cred_text)
                if not (isinstance(parsed, dict) and (parsed.get("sign") or (parsed.get("payload") and parsed.get("signature")))):
                    return {"ok": False, "message": "设备凭证 JSON 缺少签名字段（sign），请核对后重试。"}
                save_credential(parsed)
            except Exception:
                return {"ok": False, "message": "设备凭证不是有效的 JSON 文本，请完整粘贴管理员签发的凭证。"}
        save_config(host, port, backup_host)
        return {"ok": True, "message": "已保存高级设置。"}

    def copy_machine_code(self):
        return desktop_ui.copy_text_to_clipboard(self.machine_code)

    def _navigate_in_window(self, url):
        if self._window is not None:
            # Patch 220：优先纯色过渡 -> 放大居中 -> 加载目标页；旧 WebView2 不支持
            # 过渡脚本时回退 Patch 215 的“先加载、loaded 后放大”路径。
            transition_ready = False
            try:
                transition_ready = bool(
                    desktop_ui.prepare_webview_transition(self._window, timeout=0.25)
                )
            except Exception:
                transition_ready = False
            if transition_ready:
                try:
                    desktop_ui.center_webview_window(self._window, 1360, 860)
                except Exception:
                    pass
                try:
                    self._window.load_url(url)
                    return True
                except Exception:
                    pass
            else:
                try:
                    if desktop_ui.navigate_webview_after_ready(self._window, url, 1360, 860):
                        return True
                except Exception:
                    pass
        webbrowser.open(url)
        return False

    def connect(self, raw_host, raw_backup_host, raw_port, raw_cred=""):
        host, port = _normalize_host_port(raw_host, raw_port)
        backup_host = (raw_backup_host or "").strip().replace("http://", "").replace("https://", "").strip("/")
        if not host:
            return {"ok": False, "status": "invalid", "message": "请输入正确的主服务器地址和端口。"}

        active_host, used_backup = resolve_active_host(host, backup_host, port)
        if not active_host:
            return {
                "ok": False,
                "status": "offline",
                "message": f"主/备服务器均无法连接（{host} / {backup_host or '未填'}），请检查服务端是否开机。",
            }

        prefix = f"已自动切换至备用服务器（{active_host}）· " if used_backup else ""
        cred = _parse_credential_str(raw_cred)
        status, data, err = handshake(
            active_host, port, self.machine_code, cred, label=socket.gethostname()[:100]
        )

        if status == "disabled":
            save_config(host, port, backup_host)
            url = f"http://{active_host}:{port}"
            self._navigate_in_window(url)
            return {"ok": True, "status": "disabled", "url": url, "message": prefix + "连接成功，正在进入系统..."}

        if status == "pending":
            save_credential(data.get("credential"))
            save_config(host, port, backup_host)
            cred_json = json.dumps(data["credential"], ensure_ascii=False) if data.get("credential") else ""
            return {
                "ok": False,
                "status": "pending",
                "credential_json": cred_json,
                "message": f"{prefix}本设备已登记（机器码：{self.machine_code}），请管理员在「系统管理 → 设备管理」批准后再点连接。",
            }

        if status == "approved" and data.get("token"):
            save_config(host, port, backup_host)
            url = f"http://{active_host}:{port}/auth/login?device_token={data['token']}"
            self._navigate_in_window(url)
            return {"ok": True, "status": "approved", "url": url, "message": prefix + "准入通过，正在进入系统..."}

        if status == "revoked":
            return {"ok": False, "status": "revoked", "message": "本设备已被管理员撤销准入，请联系管理员重新签发凭证。"}

        return {"ok": False, "status": status or "error", "message": f"{prefix}连接被拒绝：{err or '设备未通过准入'}"}


def run_webview_client():
    """路线 A：使用 WebView2 渲染现代前端启动页，连接成功后同窗加载系统登录页。"""
    import webview  # type: ignore
    cleanup_pyinstaller_temp_async()
    bridge = ClientWebBridge()
    cx, cy = desktop_ui.get_centered_window_pos(460, 590)
    win_kwargs = {
        "html": desktop_ui.CLIENT_HTML,
        "js_api": bridge,
        "width": 460,
        "height": 590,
        "min_size": (430, 520),
        "background_color": "#f1f5f9",
    }
    if cx is not None and cy is not None:
        win_kwargs["x"] = cx
        win_kwargs["y"] = cy
    win = webview.create_window(f"{APP_NAME} 局域网客户端 {VERSION}", **win_kwargs)
    bridge._window = win
    desktop_ui.start_webview_with_icon(
        webview,
        window=win,
        app_dir=os.path.dirname(os.path.abspath(__file__)),
        app_id="ShucunManagement.Client",
        title=f"{APP_NAME} 局域网客户端 {VERSION}",
        icon_name="client_icon.ico",
    )
    return True


class ClientApp:
    """Canvas 重绘版 Tkinter 现代兜底界面（方案 B：固定窗口高度，主连接页与高级设置子页同窗切换，零滚动条）。"""

    def __init__(self):
        tk_mod, _ = _ensure_tk()
        if tk_mod is None:
            raise RuntimeError("Tkinter 运行时不可用，无法打开客户端兜底界面。")
        cleanup_pyinstaller_temp_async()
        self.machine_code = get_machine_code()
        desktop_ui.set_windows_app_id("ShucunManagement.Client")
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} 局域网客户端 {VERSION}")
        self.root.configure(bg="#f1f5f9")
        self.root.resizable(False, False)
        desktop_ui.apply_window_icon(self.root, icon_name="client_icon.ico")
        self.build_ui()
        self.load_saved()
        self._fit_and_center(452, 520)
        self.host_entry.focus_set()
        self.root.after(60, self._start_async_probe)
        self.root.mainloop()

    def _fit_and_center(self, width, height):
        self.root.update_idletasks()
        x = (self.root.winfo_screenwidth() - width) // 2
        y = (self.root.winfo_screenheight() - height) // 2
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def build_ui(self):
        # 视图 1：主连接页
        self.main_view = tk.Frame(self.root, bg="#f1f5f9", padx=20, pady=16)
        self.main_view.pack(fill=tk.BOTH, expand=True)

        hero = desktop_ui.create_hero_header(self.main_view, APP_NAME, "局域网客户端 · 主备自动切换", VERSION, height=84)
        hero.pack(fill=tk.X, pady=(0, 12))

        mc_shadow, mc_card = desktop_ui.create_card(self.main_view, padx=14, pady=10)
        mc_shadow.pack(fill=tk.X, pady=(0, 10))
        tk.Label(
            mc_card,
            text="本机机器码（首次使用发给管理员批准）",
            font=("Microsoft YaHei UI", 8),
            bg="#ffffff",
            fg="#64748b",
        ).pack(anchor="w")
        mc_row = tk.Frame(mc_card, bg="#ffffff")
        mc_row.pack(fill=tk.X, pady=(4, 0))
        tk.Label(
            mc_row,
            text=self.machine_code,
            font=("Consolas", 11, "bold"),
            bg="#ffffff",
            fg="#0f172a",
        ).pack(side=tk.LEFT)
        self.copy_btn = tk.Button(
            mc_row,
            text="复制",
            command=self.copy_machine_code,
            font=("Microsoft YaHei UI", 9, "bold"),
            bg="#eff6ff",
            fg="#1d4ed8",
            activebackground="#dbeafe",
            relief=tk.FLAT,
            bd=0,
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.copy_btn.pack(side=tk.RIGHT)

        card_shadow, card = desktop_ui.create_card(self.main_view, padx=14, pady=12)
        card_shadow.pack(fill=tk.X)

        head_row = tk.Frame(card, bg="#ffffff")
        head_row.pack(fill=tk.X)
        tk.Label(
            head_row,
            text="主服务器地址（办公楼主机 1）",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg="#ffffff",
            fg="#334155",
        ).pack(side=tk.LEFT)
        self.probe_badge = tk.Label(
            head_row,
            text="● 探测中...",
            font=("Microsoft YaHei UI", 8, "bold"),
            bg="#eff6ff",
            fg="#1d4ed8",
            padx=7,
            pady=1,
        )
        self.probe_badge.pack(side=tk.RIGHT)

        self.host_var = tk.StringVar()
        host_wrap, self.host_entry = desktop_ui.create_styled_entry(card, textvariable=self.host_var, font_size=11)
        host_wrap.pack(fill=tk.X, pady=(6, 10))

        tk.Frame(card, bg="#f1f5f9", height=1).pack(fill=tk.X, pady=(0, 8))
        adv_row = tk.Frame(card, bg="#ffffff", cursor="hand2")
        adv_row.pack(fill=tk.X)
        lbl_adv_left = tk.Label(
            adv_row,
            text="高级设置（备用服务器 / 端口 / 设备凭证）",
            font=("Microsoft YaHei UI", 9),
            bg="#ffffff",
            fg="#475569",
            cursor="hand2",
        )
        lbl_adv_left.pack(side=tk.LEFT)
        lbl_adv_right = tk.Label(
            adv_row,
            text="设置 →",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg="#ffffff",
            fg="#2563eb",
            cursor="hand2",
        )
        lbl_adv_right.pack(side=tk.RIGHT)
        for w in (adv_row, lbl_adv_left, lbl_adv_right):
            w.bind("<Button-1>", lambda _e: self.show_view("adv"))

        self.status_var = tk.StringVar(value="已就绪，点击下方按钮自动探测并进入系统")
        self.status_label = tk.Label(
            self.main_view,
            textvariable=self.status_var,
            font=("Microsoft YaHei UI", 9),
            bg="#e2e8f0",
            fg="#334155",
            wraplength=390,
            justify="left",
            padx=12,
            pady=8,
        )
        self.status_label.pack(fill=tk.X, pady=(12, 12))

        self.connect_btn = desktop_ui.create_rounded_button(
            self.main_view,
            "连接并打开系统 →",
            self.connect,
            bg="#2563eb",
            hover_bg="#1d4ed8",
            height=44,
            font_size=11,
            parent_bg="#f1f5f9",
        )
        self.connect_btn.pack(fill=tk.X, side=tk.BOTTOM)

        # 视图 2：独立高级设置子页（尺寸恒定，零滚动条）
        self.adv_view = tk.Frame(self.root, bg="#f1f5f9", padx=20, pady=16)

        nav = tk.Frame(self.adv_view, bg="#f1f5f9")
        nav.pack(fill=tk.X, pady=(0, 12))
        tk.Button(
            nav,
            text="← 返回连接",
            command=lambda: self.show_view("main"),
            font=("Microsoft YaHei UI", 9, "bold"),
            bg="#ffffff",
            fg="#334155",
            activebackground="#e2e8f0",
            relief=tk.FLAT,
            bd=0,
            padx=10,
            pady=5,
            cursor="hand2",
        ).pack(side=tk.LEFT)
        tk.Label(nav, text="高级设置", font=("Microsoft YaHei UI", 12, "bold"), bg="#f1f5f9", fg="#0f172a").pack(side=tk.LEFT, padx=(74, 0))
        tk.Button(
            nav,
            text="恢复默认",
            command=self.reset_advanced_defaults,
            font=("Microsoft YaHei UI", 9, "bold"),
            bg="#f1f5f9",
            fg="#2563eb",
            activebackground="#f1f5f9",
            relief=tk.FLAT,
            bd=0,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        adv_shadow, adv_card = desktop_ui.create_card(self.adv_view, padx=16, pady=14)
        adv_shadow.pack(fill=tk.X)

        tk.Label(adv_card, text="备用服务器地址（服务大厅主机 2，离线自动切换）", font=("Microsoft YaHei UI", 9), bg="#ffffff", fg="#475569").pack(anchor="w")
        self.backup_host_var = tk.StringVar()
        b_wrap, _ = desktop_ui.create_styled_entry(adv_card, textvariable=self.backup_host_var, font_size=10)
        b_wrap.pack(fill=tk.X, pady=(4, 12))

        tk.Label(adv_card, text="业务服务端口（默认 5000）", font=("Microsoft YaHei UI", 9), bg="#ffffff", fg="#475569").pack(anchor="w")
        self.port_var = tk.StringVar()
        p_wrap, self.port_entry = desktop_ui.create_styled_entry(adv_card, textvariable=self.port_var, font_size=10)
        p_wrap.pack(fill=tk.X, pady=(4, 12))

        tk.Label(adv_card, text="设备凭证（仅管理员在「设备管理」重签时粘贴）", font=("Microsoft YaHei UI", 9), bg="#ffffff", fg="#475569").pack(anchor="w")
        cred_wrap, self.cred_text = desktop_ui.create_styled_text(adv_card, height=4, font_size=9)
        cred_wrap.pack(fill=tk.X, pady=(4, 2))

        self.adv_hint_var = tk.StringVar(value="说明：修改后点击下方「保存并返回」立即生效。")
        tk.Label(
            self.adv_view,
            textvariable=self.adv_hint_var,
            font=("Microsoft YaHei UI", 8),
            bg="#f8fafc",
            fg="#64748b",
            wraplength=390,
            justify="left",
            padx=10,
            pady=8,
        ).pack(fill=tk.X, pady=(12, 12))

        self.save_adv_btn = desktop_ui.create_rounded_button(
            self.adv_view,
            "保存并返回",
            self.save_and_return,
            bg="#2563eb",
            hover_bg="#1d4ed8",
            height=44,
            font_size=11,
            parent_bg="#f1f5f9",
        )
        self.save_adv_btn.pack(fill=tk.X, side=tk.BOTTOM)

        self.root.bind("<Return>", lambda _e: self.connect() if self.main_view.winfo_ismapped() else self.save_and_return())

    def show_view(self, view_name):
        if view_name == "adv":
            self.main_view.pack_forget()
            self.adv_view.pack(fill=tk.BOTH, expand=True)
        else:
            self.adv_view.pack_forget()
            self.main_view.pack(fill=tk.BOTH, expand=True)

    def reset_advanced_defaults(self):
        self.backup_host_var.set("192.168.1.101")
        self.port_var.set("5000")
        self.adv_hint_var.set("已恢复默认备用机（192.168.1.101）与端口（5000），请点击「保存并返回」。")

    def save_and_return(self):
        host, port = self.get_input()
        if not host:
            self.adv_hint_var.set("端口格式有误（需为 1–65535 的数字），请重新输入。")
            return
        backup_host = self.get_backup_host()
        raw_cred = self.cred_text.get("1.0", tk.END).strip()
        if raw_cred:
            try:
                parsed = json.loads(raw_cred)
                if not (isinstance(parsed, dict) and (parsed.get("sign") or (parsed.get("payload") and parsed.get("signature")))):
                    self.adv_hint_var.set("设备凭证 JSON 缺少签名字段（sign），请核对。")
                    return
                save_credential(parsed)
            except Exception:
                self.adv_hint_var.set("设备凭证不是有效的 JSON 文本，请完整粘贴。")
                return
        save_config(host, port, backup_host)
        self.show_view("main")
        self.status_var.set(f"已保存高级设置（备用机：{backup_host or '未填'}，端口：{port}）。")
        self._start_async_probe()

    def _start_async_probe(self):
        host, port = self.get_input()
        backup_host = self.get_backup_host()
        if not host:
            return

        def _worker():
            p_ok = check_server(host, port)
            b_ok = False if p_ok else (bool(backup_host) and check_server(backup_host, port))

            def _apply():
                if p_ok:
                    self.probe_badge.config(text="● 主机1在线", bg="#ecfdf5", fg="#047857")
                elif b_ok:
                    self.probe_badge.config(text="● 主机1离线 · 将切备机", bg="#fffbeb", fg="#b45309")
                else:
                    self.probe_badge.config(text="● 主/备未探测到", bg="#fef2f2", fg="#b91c1c")

            try:
                self.root.after(0, _apply)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def copy_machine_code(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.machine_code)
        self.copy_btn.config(text="已复制 ✓")
        self.status_var.set("已复制本机机器码，请发给管理员在「系统管理 → 设备管理」中批准。")
        self.root.after(1500, lambda: self.copy_btn.config(text="复制"))

    def load_saved(self):
        config = load_config()
        self.host_var.set(config.get("client", "host", fallback="192.168.1.100"))
        self.backup_host_var.set(config.get("client", "backup_host", fallback="192.168.1.101"))
        self.port_var.set(config.get("client", "port", fallback="5000"))
        cred = load_credential()
        if cred:
            self.cred_text.delete("1.0", tk.END)
            self.cred_text.insert("1.0", json.dumps(cred, ensure_ascii=False))

    def read_credential(self):
        return _parse_credential_str(self.cred_text.get("1.0", tk.END))

    def get_input(self):
        return _normalize_host_port(self.host_var.get(), self.port_var.get())

    def get_backup_host(self):
        return self.backup_host_var.get().strip().replace("http://", "").replace("https://", "").strip("/")

    def connect(self):
        host, port = self.get_input()
        backup_host = self.get_backup_host()
        if not host:
            messagebox.showwarning("地址错误", "请输入正确的主服务器地址和端口。")
            return
        self.status_var.set(f"正在检测主服务器 {host}:{port} ...")
        self.connect_btn.config(state=tk.DISABLED, text="正在连接...")

        def worker():
            active_host, used_backup = resolve_active_host(host, backup_host, port)
            if not active_host:
                self.root.after(0, lambda: self.after_check(False, host, backup_host, port, False, None))
                return
            status, data, err = handshake(
                active_host, port, self.machine_code, self.read_credential(), label=socket.gethostname()[:100]
            )
            self.root.after(0, lambda: self.after_check(True, active_host, backup_host, port, used_backup, (status, data, err)))

        threading.Thread(target=worker, daemon=True).start()

    def after_check(self, ok, active_host, backup_host, port, used_backup, result):
        self.connect_btn.config(state=tk.NORMAL, text="连接并打开系统 →")
        primary_host, _ = self.get_input()
        if not ok:
            self.status_var.set(f"主/备服务器均无法连接（{primary_host} / {backup_host or '未填'}），请检查服务端是否开机。")
            return

        prefix = f"已自动切换至备用服务器（{active_host}）· " if used_backup else ""
        status, data, err = result
        if status == "disabled":
            save_config(primary_host or active_host, port, backup_host)
            self.open_browser(f"http://{active_host}:{port}", prefix + "已打开系统页面")
            return

        if status == "pending":
            save_credential(data.get("credential"))
            if data.get("credential"):
                self.cred_text.delete("1.0", tk.END)
                self.cred_text.insert("1.0", json.dumps(data["credential"], ensure_ascii=False))
            save_config(primary_host or active_host, port, backup_host)
            self.status_var.set(f"{prefix}已登记，等待管理员审批。机器码：{self.machine_code}")
            messagebox.showinfo(
                "等待审批",
                f"本设备已提交登记。\n\n机器码：{self.machine_code}\n\n"
                f"请管理员在「系统管理 → 设备管理」中批准后，再点一次「连接」。",
            )
            return

        if status == "approved" and data.get("token"):
            save_config(primary_host or active_host, port, backup_host)
            url = f"http://{active_host}:{port}/auth/login?device_token={data['token']}"
            self.open_browser(url, prefix + "准入通过，已打开系统页面")
            return

        if status == "revoked":
            self.status_var.set("本设备已被管理员撤销准入，请联系管理员。")
            messagebox.showwarning("设备已撤销", "本设备已被管理员撤销准入，请联系管理员重新签发凭证。")
            return

        self.status_var.set(f"{prefix}连接被拒绝：{err}")
        messagebox.showwarning("无法连接", err or "设备未能通过准入，请联系管理员。")

    def open_browser(self, url, message):
        self.status_var.set(message)
        self.root.iconify()
        threading.Thread(target=open_client_url, args=(url, f"{APP_NAME} {VERSION}"), daemon=True).start()


def main():
    t0 = time.perf_counter()
    _log_client_startup("client_begin", "version=%s frozen=%s" % (VERSION, bool(getattr(sys, "frozen", False))))
    desktop_ui.enable_windows_dpi_awareness()
    has_webview2 = desktop_ui.has_webview2_runtime()
    _log_client_startup(
        "webview2_check",
        "available=%s force_tk=%s" % (has_webview2, os.environ.get("SHUCUN_FORCE_TK") == "1"),
        elapsed=time.perf_counter() - t0,
    )
    if has_webview2:
        try:
            _log_client_startup("webview_start", elapsed=time.perf_counter() - t0)
            run_webview_client()
            _log_client_startup("webview_closed", elapsed=time.perf_counter() - t0)
            return
        except Exception as exc:
            _log_client_startup(
                "webview_start_failed", "%s: %s" % (type(exc).__name__, exc),
                elapsed=time.perf_counter() - t0,
            )
    try:
        _log_client_startup("tk_fallback", elapsed=time.perf_counter() - t0)
        prepare_tk_runtime()
        ClientApp()
    except Exception as exc:
        _log_client_startup(
            "tk_fallback_failed", "%s: %s" % (type(exc).__name__, exc),
            elapsed=time.perf_counter() - t0,
        )
        _, mb = _ensure_tk()
        if mb is not None:
            mb.showerror("启动失败", str(exc))
        else:
            raise


if __name__ == "__main__":
    main()
