# -*- coding: utf-8 -*-
"""Patch 193B：桌面端共享 UI 模块（路线 A WebView2 现代前端启动页 + 精修版 Tkinter 自动兜底）。

本模块严格仅依赖 Python 标准库（运行 WebView2 时按需导入 pywebview），
同时被局域网客户端 (shucun_client.py) 与服务端桌面壳 (launcher.py) 复用，
所有 HTML/CSS/JS 均 100% 内联离线运行，无任何外部 CDN 依赖。
"""
import inspect
import os
import subprocess
import sys
import threading
import time

from utils.version import VERSION

tk = None


def _ensure_tk():
    """Patch 220：仅在进入 Tk 兜底界面时加载 tkinter，WebView2 主路径不触碰 Tcl/Tk。"""
    global tk
    if tk is None:
        try:
            import tkinter as _tk
        except ImportError:
            return None
        tk = _tk
    return tk


def enable_windows_dpi_awareness():
    """开启 Windows 高分屏 DPI 感知，消除 Tkinter / WebView2 在 125%/150% 缩放下的字体发虚。"""
    if os.name != "nt":
        return False
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            return True
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
            return True
    except Exception:
        return False


def find_icon_path(app_dir=None, icon_name="favicon.ico"):
    """查找应用图标（.ico）。

    依次在 app_dir / sys._MEIPASS / sys.executable 所在目录（frozen）/ __file__ 所在目录下
    查找 static/<icon_name> 与 PyInstaller 6 --onedir 的 _internal/static/<icon_name>；
    全部找不到时回落 favicon.ico 与 static/img/app_icon.ico。
    """
    roots = []
    if app_dir:
        roots.append(app_dir)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(meipass)
    if getattr(sys, "frozen", False):
        roots.append(os.path.dirname(os.path.abspath(sys.executable)))
    roots.append(os.path.dirname(os.path.abspath(__file__)))

    candidates = []
    for root in roots:
        if not root:
            continue
        candidates.append(os.path.join(root, "static", icon_name))
        candidates.append(os.path.join(root, "_internal", "static", icon_name))
    for root in roots:
        if not root:
            continue
        candidates.append(os.path.join(root, "favicon.ico"))
        candidates.append(os.path.join(root, "static", "img", "app_icon.ico"))

    for path in candidates:
        if os.path.exists(path):
            return path
    return ""


def set_windows_app_id(app_id):
    """设置 Windows 显式 AppUserModelID，避免任务栏把窗口归组到 python.exe 默认图标。"""
    if os.name != "nt" or not app_id:
        return False
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
        return True
    except Exception:
        return False


def apply_window_icon(root, app_dir=None, icon_name="favicon.ico"):
    """给 Tkinter 窗口应用自定义 .ico 图标，安全忽略异常。"""
    if root is None or os.name != "nt":
        return False
    icon_path = find_icon_path(app_dir, icon_name)
    if not icon_path:
        return False
    try:
        root.iconbitmap(icon_path)
        return True
    except Exception:
        return False


def _wait_webview_hwnd(window=None, title=None, timeout=1.5):
    """轮询获取 WebView2 顶层窗口句柄，最多等待 timeout 秒。"""
    import time
    deadline = time.time() + timeout
    while True:
        hwnd = 0
        if window is not None:
            native = getattr(window, "native", None)
            handle = getattr(native, "Handle", None) if native is not None else None
            if handle is not None:
                try:
                    hwnd = int(handle.ToInt64()) if hasattr(handle, "ToInt64") else int(handle)
                except Exception:
                    hwnd = 0
        if not hwnd and title:
            try:
                import ctypes
                hwnd = int(ctypes.windll.user32.FindWindowW(None, title) or 0)
            except Exception:
                hwnd = 0
        if hwnd:
            return hwnd
        if time.time() >= deadline:
            return 0
        time.sleep(0.05)


def apply_webview_window_icon(window=None, app_dir=None, title=None, icon_name="favicon.ico"):
    """给 WebView2 窗口设置标题栏/任务栏/Alt-Tab 图标（WinForms 优先，Win32 兜底）。

    仅 Windows 生效；任何一步失败都静默返回 False，不影响主流程。
    """
    if os.name != "nt":
        return False
    icon_path = find_icon_path(app_dir, icon_name)
    if not icon_path:
        return False

    if window is None:
        try:
            import webview  # type: ignore
            windows = list(getattr(webview, "windows", []) or [])
            if title:
                for candidate in windows:
                    if getattr(candidate, "title", None) == title:
                        window = candidate
                        break
            if window is None and windows:
                window = windows[-1]
        except Exception:
            window = None

    applied = False
    native = getattr(window, "native", None) if window is not None else None
    if native is not None:
        try:
            import clr  # noqa: F401
            clr.AddReference("System.Drawing")
            from System.Drawing import Icon as WinFormsIcon
            native.Icon = WinFormsIcon(icon_path)
            applied = True
        except Exception:
            pass

    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = _wait_webview_hwnd(window, title, timeout=1.5)
        if hwnd:
            user32.LoadImageW.restype = ctypes.c_void_p
            user32.LoadImageW.argtypes = [
                ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ]
            user32.SendMessageW.restype = ctypes.c_void_p
            user32.SendMessageW.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
            ]
            for size, which in ((16, 0), (32, 1)):
                hicon = user32.LoadImageW(None, icon_path, 1, size, size, 0x10)
                if hicon:
                    user32.SendMessageW(hwnd, 0x0080, ctypes.c_void_p(which), ctypes.c_void_p(hicon))
                    applied = True
    except Exception:
        pass
    return applied


def get_centered_window_pos(width, height):
    """计算窗口在主显示器工作区（扣除任务栏）内的居中坐标 (x, y)。非 Windows 或获取失败返回 (None, None)。"""
    try:
        w = int(width)
        h = int(height)
    except Exception:
        return None, None
    if os.name != "nt":
        return None, None
    try:
        import ctypes
        from ctypes import wintypes
        rect = wintypes.RECT()
        # SPI_GETWORKAREA = 0x0030，获取扣除任务栏后的主屏工作区
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            work_w = rect.right - rect.left
            work_h = rect.bottom - rect.top
            x = rect.left + max(0, (work_w - w) // 2)
            y = rect.top + max(0, (work_h - h) // 2)
            return int(x), int(y)
        user32 = ctypes.windll.user32
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        if sw > 0 and sh > 0:
            return max(0, (sw - w) // 2), max(0, (sh - h) // 2)
    except Exception:
        pass
    return None, None


def center_webview_window(window, width=None, height=None):
    """将 pywebview 窗口调整为目标尺寸并居中到主屏工作区（容错，不抛异常）。"""
    if window is None:
        return False
    target_w = width if width is not None else getattr(window, "width", None)
    target_h = height if height is not None else getattr(window, "height", None)
    if width is not None and height is not None:
        try:
            window.resize(int(width), int(height))
        except Exception:
            pass
    if target_w and target_h:
        cx, cy = get_centered_window_pos(target_w, target_h)
        if cx is not None and cy is not None:
            try:
                window.move(cx, cy)
                return True
            except Exception:
                pass
    return False


def prepare_webview_navigation(window):
    """进入系统页前锁定启动卡片宽度并显示轻量过渡，避免宽窗口下横向拉伸变形。"""
    if window is None:
        return False
    script = r"""
    (() => {
      if (document.getElementById('scWebviewNavTransition')) return true;
      const style = document.createElement('style');
      style.id = 'scWebviewNavTransition';
      style.textContent = [
        '.wrap{max-width:420px!important;margin:0 auto!important;',
        'transition:opacity .16s ease,transform .16s ease!important}',
        '.card{max-width:420px!important;margin-left:auto!important;',
        'margin-right:auto!important}',
        'body::after{content:"正在进入系统…";position:fixed;inset:0;',
        'display:flex;align-items:center;justify-content:center;',
        'background:rgba(248,250,252,.92);color:#334155;',
        'font:600 14px/1.5 "Microsoft YaHei UI",sans-serif;z-index:99999;',
        'animation:scNavFade .16s ease both}',
        '@keyframes scNavFade{from{opacity:0}to{opacity:1}}'
      ].join('');
      document.head.appendChild(style);
      return true;
    })();
    """
    try:
        window.evaluate_js(script)
        return True
    except Exception:
        return False


def navigate_webview_after_ready(window, url, width=1360, height=860,
                                 ready_timeout=8.0, settle_delay=0.12):
    """先加载目标页，等 loaded 事件后再放大并居中；超时也完成导航，避免窗口卡死。"""
    if window is None:
        return False

    prepare_webview_navigation(window)
    loaded_event = None
    try:
        loaded_event = getattr(getattr(window, "events", None), "loaded", None)
    except Exception:
        loaded_event = None
    if loaded_event is not None:
        try:
            loaded_event.clear()
        except Exception:
            pass

    try:
        window.load_url(url)
    except Exception:
        return False

    def _resize_after_ready():
        if loaded_event is not None:
            try:
                loaded_event.wait(ready_timeout)
            except Exception:
                pass
        if settle_delay and settle_delay > 0:
            time.sleep(settle_delay)
        center_webview_window(window, width, height)

    threading.Thread(
        target=_resize_after_ready,
        daemon=True,
        name="webview-nav-resize",
    ).start()
    return True


def prepare_webview_transition(window, timeout=0.25):
    """把当前口令页切成纯色过渡并等待首帧绘制，再允许调用方放大窗口。

    口令提交接口运行在 pywebview 工作线程，允许短暂等待 rAF 回调；超时后继续
    导航，确保旧版 WebView2 或回调异常不会卡死窗口。
    """
    if window is None:
        return False
    event = threading.Event()
    script = r"""
    (() => new Promise((resolve) => {
      document.documentElement.style.background = '#f1f5f9';
      if (document.body) {
        document.body.style.background = '#f1f5f9';
        document.body.style.margin = '0';
        document.body.innerHTML =
          '<div style="display:flex;align-items:center;justify-content:center;' +
          'height:100vh;color:#475569;font-size:15px;' +
          'font-family:Microsoft YaHei UI,sans-serif;">正在进入系统...</div>';
      }
      requestAnimationFrame(() => requestAnimationFrame(resolve));
    }))();
    """
    try:
        window.evaluate_js(script, lambda *_args: event.set())
    except TypeError:
        try:
            window.evaluate_js(script)
        except Exception:
            return False
        time.sleep(0.05)
        return True
    except Exception:
        return False
    try:
        event.wait(max(0.05, min(float(timeout), 0.30)))
    except Exception:
        pass
    return True


def resolve_webview_storage_path(app_id=None):
    """返回持久化 WebView2 用户数据目录（位于 LocalAppData 下，严格隔离在 data_dir 与双机同步之外）。"""
    env_override = os.environ.get("SHUCUN_WEBVIEW_STORAGE_DIR", "").strip()
    if env_override:
        path = os.path.abspath(env_override)
    else:
        slug = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in str(app_id or "default")).strip("_") or "default"
        if os.name == "nt":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            path = os.path.join(base, "ShuCunManagement", "WebViewProfile", slug)
        else:
            base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
            path = os.path.join(base, "ShuCunManagement", "webview_profile", slug)
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        return None
    return path


def start_webview_with_icon(webview_module, window=None, app_dir=None, app_id=None,
                            title=None, icon_name="favicon.ico", storage_path=None,
                            private_mode=False):
    """统一启动 WebView2：设 AppUserModelID、启用持久化存储（保留 Cookie/localStorage/磁盘缓存），并按 pywebview 版本兼容传参。"""
    set_windows_app_id(app_id)
    icon_path = find_icon_path(app_dir, icon_name)
    resolved_storage = storage_path if storage_path is not None else resolve_webview_storage_path(app_id=app_id)
    try:
        params = inspect.signature(webview_module.start).parameters
    except Exception:
        params = {}
    has_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())

    def _accept(name):
        return has_kwargs or name in params

    kwargs = {}
    if _accept("gui"):
        kwargs["gui"] = "edgechromium" if sys.platform == "win32" else None
    if icon_path and _accept("icon"):
        kwargs["icon"] = icon_path
    # Patch 215：关闭默认无痕模式并指定独立持久化目录，确保 30 天记住登录、指引已读状态与静态磁盘缓存跨重启生效
    if _accept("private_mode"):
        kwargs["private_mode"] = bool(private_mode)
    if resolved_storage and not private_mode and _accept("storage_path"):
        kwargs["storage_path"] = resolved_storage
    if os.name == "nt" and _accept("func"):
        def _apply_icon_after_start(*_args):
            try:
                apply_webview_window_icon(
                    window=window, app_dir=app_dir, title=title, icon_name=icon_name
                )
            except Exception:
                pass
        kwargs["func"] = _apply_icon_after_start
    return webview_module.start(**kwargs)


def _windows_webview2_runtime_present():
    """仅查注册表判断 Edge WebView2 Runtime 是否安装（不导入 webview/pythonnet）。"""
    try:
        import winreg
        guid = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        keys = [
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"),
            (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}"),
        ]
        for hive, subkey in keys:
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
                    if pv and str(pv) != "0.0.0.0":
                        return True
            except OSError:
                continue
        return False
    except Exception:
        return False


def has_webview2_runtime():
    """检测当前环境是否可用 pywebview + Edge WebView2 Runtime。

    Patch 239：Windows 先查注册表再导入 webview（原实现先 import webview 会拉起
    pythonnet/CLR/WinForms；无 Runtime 时白付启动成本）。非 Windows 保持原逻辑。
    """
    # 仅用于验证 Tkinter 兜底路径：设置 SHUCUN_FORCE_TK=1 即跳过 WebView2，走真实回落分支。
    if os.environ.get("SHUCUN_FORCE_TK") == "1":
        return False
    if os.name == "nt" and not _windows_webview2_runtime_present():
        return False
    try:
        import webview  # noqa: F401
    except Exception:
        return False
    return True


def copy_text_to_clipboard(text):
    """跨平台剪贴板写入，供 WebView2 JS 桥接调用。"""
    if not text:
        return False
    if os.name == "nt":
        try:
            subprocess.run(
                ["clip"],
                input=str(text).encode("utf-16le"),
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return True
        except Exception:
            pass
    tk_mod = _ensure_tk()
    if tk_mod is not None:
        try:
            r = tk_mod.Tk()
            r.withdraw()
            r.clipboard_clear()
            r.clipboard_append(str(text))
            r.update()
            r.destroy()
            return True
        except Exception:
            pass
    return False


# ---------------------------------------------------------------- 精修版 Tkinter 兜底组件

def create_styled_entry(parent, textvariable=None, show="", font_size=11):
    """封装现代浅灰细边框 + 聚焦蓝框 + 内边距输入框，告别原生纯黑硬框。"""
    tk_mod = _ensure_tk()
    if tk_mod is None:
        raise RuntimeError("Tkinter 运行时不可用")
    outer = tk_mod.Frame(parent, bg="#cbd5e1", padx=1, pady=1)
    inner = tk_mod.Frame(outer, bg="#ffffff", padx=10, pady=6)
    inner.pack(fill=tk_mod.BOTH, expand=True)
    entry = tk_mod.Entry(
        inner,
        textvariable=textvariable,
        show=show,
        font=("Microsoft YaHei UI", font_size),
        bg="#ffffff",
        fg="#0f172a",
        insertbackground="#2563eb",
        relief=tk_mod.FLAT,
        bd=0,
        highlightthickness=0,
    )
    entry.pack(fill=tk_mod.X)

    def _on_focus_in(_e):
        outer.configure(bg="#2563eb")

    def _on_focus_out(_e):
        outer.configure(bg="#cbd5e1")

    entry.bind("<FocusIn>", _on_focus_in)
    entry.bind("<FocusOut>", _on_focus_out)
    return outer, entry


def create_styled_text(parent, height=2, font_size=9):
    """封装浅灰细边框 + 聚焦蓝框 + 内边距的多行文本框，消除原生黑框。"""
    tk_mod = _ensure_tk()
    if tk_mod is None:
        raise RuntimeError("Tkinter 运行时不可用")
    outer = tk_mod.Frame(parent, bg="#cbd5e1", padx=1, pady=1)
    inner = tk_mod.Frame(outer, bg="#ffffff", padx=8, pady=5)
    inner.pack(fill=tk_mod.BOTH, expand=True)
    txt = tk_mod.Text(
        inner,
        height=height,
        font=("Consolas", font_size),
        bg="#ffffff",
        fg="#0f172a",
        insertbackground="#2563eb",
        relief=tk_mod.FLAT,
        bd=0,
        highlightthickness=0,
    )
    txt.pack(fill=tk_mod.BOTH, expand=True)

    def _on_focus_in(_e):
        outer.configure(bg="#2563eb")

    def _on_focus_out(_e):
        outer.configure(bg="#cbd5e1")

    txt.bind("<FocusIn>", _on_focus_in)
    txt.bind("<FocusOut>", _on_focus_out)
    return outer, txt


def create_primary_button(parent, text, command, bg="#2563eb", hover_bg="#1d4ed8", fg="#ffffff", font_size=11):
    """封装带悬停变色效果的扁平现代主按钮。"""
    tk_mod = _ensure_tk()
    if tk_mod is None:
        raise RuntimeError("Tkinter 运行时不可用")
    btn = tk_mod.Button(
        parent,
        text=text,
        command=command,
        font=("Microsoft YaHei UI", font_size, "bold"),
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=fg,
        relief=tk_mod.FLAT,
        bd=0,
        cursor="hand2",
        pady=9,
    )

    def _enter(_e):
        if str(btn["state"]) != "disabled":
            btn.configure(bg=hover_bg)

    def _leave(_e):
        if str(btn["state"]) != "disabled":
            btn.configure(bg=bg)

    btn.bind("<Enter>", _enter)
    btn.bind("<Leave>", _leave)
    return btn


def draw_rounded_rect(canvas, x1, y1, x2, y2, radius=10, **kwargs):
    """在 Tkinter Canvas 上绘制平滑圆角矩形。"""
    r = max(2, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)


def create_hero_header(parent, title, subtitle, version_text="", height=86):
    """用 Canvas 绘制现代政务蓝顶部品牌头（与路线 A WebView2 视觉一致）。"""
    tk_mod = _ensure_tk()
    if tk_mod is None:
        raise RuntimeError("Tkinter 运行时不可用")
    c = tk_mod.Canvas(parent, height=height, bg="#f1f5f9", highlightthickness=0, bd=0)

    def _redraw(_e=None):
        c.delete("all")
        w = max(c.winfo_width(), 380)
        h = height
        # 圆角深蓝卡片底
        draw_rounded_rect(c, 0, 0, w, h, radius=14, fill="#1d4ed8", outline="")
        # 右侧装饰浅蓝光圈
        c.create_oval(w - 78, -28, w + 18, 68, fill="#2563eb", outline="")
        c.create_oval(w - 36, 36, w + 32, 104, fill="#0284c7", outline="")
        # 左侧圆角徽章「社」
        draw_rounded_rect(c, 16, 20, 62, 66, radius=12, fill="#3b82f6", outline="#60a5fa", width=1)
        c.create_text(39, 43, text="社", fill="#ffffff", font=("Microsoft YaHei UI", 17, "bold"))
        # 标题与副标题
        c.create_text(76, 33, text=title, anchor="w", fill="#ffffff", font=("Microsoft YaHei UI", 14, "bold"))
        sub_full = f"{subtitle}  {version_text}".strip()
        c.create_text(76, 57, text=sub_full, anchor="w", fill="#dbeafe", font=("Microsoft YaHei UI", 9))

    c.bind("<Configure>", _redraw)
    _redraw()
    return c


def create_card(parent, padx=16, pady=14):
    """带柔和底阴影线的现代白底卡片容器。"""
    tk_mod = _ensure_tk()
    if tk_mod is None:
        raise RuntimeError("Tkinter 运行时不可用")
    shadow = tk_mod.Frame(parent, bg="#cbd5e1")
    border = tk_mod.Frame(shadow, bg="#e2e8f0", padx=1, pady=1)
    border.pack(fill=tk_mod.BOTH, expand=True, pady=(0, 1))
    body = tk_mod.Frame(border, bg="#ffffff", padx=padx, pady=pady)
    body.pack(fill=tk_mod.BOTH, expand=True)
    return shadow, body


class _RoundedButtonMixin:
    """真正圆角 + 悬停变色 + 禁用态的 Canvas 现代按钮，彻底告别直角老土按钮。"""

    def __init__(
        self,
        parent,
        text,
        command,
        bg="#2563eb",
        hover_bg="#1d4ed8",
        disabled_bg="#93c5fd",
        fg="#ffffff",
        height=42,
        radius=10,
        font_size=11,
        parent_bg="#f1f5f9",
    ):
        super().__init__(parent, height=height, bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2")
        self._text = text
        self._command = command
        self._bg = bg
        self._hover_bg = hover_bg
        self._disabled_bg = disabled_bg
        self._fg = fg
        self._height = height
        self._radius = radius
        self._font = ("Microsoft YaHei UI", font_size, "bold")
        self._disabled = False
        self._hovered = False

        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)
        self._draw()

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), 120)
        h = self._height
        fill = self._disabled_bg if self._disabled else (self._hover_bg if self._hovered else self._bg)
        draw_rounded_rect(self, 0, 1, w, h - 1, radius=self._radius, fill=fill, outline="")
        self.create_text(w / 2, h / 2, text=self._text, fill=self._fg, font=self._font)

    def _on_enter(self, _e):
        if not self._disabled:
            self._hovered = True
            self._draw()

    def _on_leave(self, _e):
        self._hovered = False
        self._draw()

    def _on_click(self, _e):
        if not self._disabled and callable(self._command):
            self._command()

    def set_text(self, text):
        self._text = text
        self._draw()

    def set_disabled(self, disabled):
        self._disabled = bool(disabled)
        self.configure(cursor="arrow" if self._disabled else "hand2")
        self._draw()

    def config(self, **kwargs):
        if "text" in kwargs:
            self._text = kwargs.pop("text")
        if "state" in kwargs:
            st = kwargs.pop("state")
            self._disabled = (str(st).lower() == "disabled")
            self.configure(cursor="arrow" if self._disabled else "hand2")
        if kwargs:
            super().config(**kwargs)
        self._draw()

    configure = config


_ROUNDED_BUTTON_BASE = None


def _get_rounded_button_base():
    global _ROUNDED_BUTTON_BASE
    if _ROUNDED_BUTTON_BASE is None:
        tk_mod = _ensure_tk()
        if tk_mod is None:
            raise RuntimeError("Tkinter 运行时不可用")

        class _CanvasButton(_RoundedButtonMixin, tk_mod.Canvas):
            pass

        _CanvasButton.__name__ = "RoundedButton"
        _ROUNDED_BUTTON_BASE = _CanvasButton
    return _ROUNDED_BUTTON_BASE


class RoundedButton:
    """保持原构造入口不变，首次实例化时才加载 Tkinter Canvas 基类。"""

    def __new__(cls, *args, **kwargs):
        return _get_rounded_button_base()(*args, **kwargs)


def create_rounded_button(parent, text, command, **kwargs):
    """便捷工厂：创建现代圆角 Canvas 按钮。"""
    return RoundedButton(parent, text=text, command=command, **kwargs)


# ---------------------------------------------------------------- 路线 A：WebView2 离线前端模板

CLIENT_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>社区综合管理系统</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    height: 100%;
    overflow: hidden;
    font-family: "Microsoft YaHei UI", "PingFang SC", system-ui, -apple-system, sans-serif;
    background: linear-gradient(180deg, #eff6ff 0%, #f8fafc 45%, #f8fafc 100%);
    color: #0f172a;
    user-select: none;
  }
  .view {
    height: 100%;
    max-width: 460px;
    margin: 0 auto;
    padding: 18px;
    display: flex;
    flex-direction: column;
  }
  .view.hidden { display: none; }
  .hero {
    background: linear-gradient(135deg, #1d4ed8 0%, #2563eb 62%, #0284c7 100%);
    border-radius: 16px;
    padding: 18px 20px;
    color: #fff;
    box-shadow: 0 10px 24px -8px rgba(29, 78, 216, 0.45);
    display: flex;
    align-items: center;
    gap: 14px;
    margin-bottom: 14px;
    position: relative;
    overflow: hidden;
    flex-shrink: 0;
  }
  .hero::after {
    content: "";
    position: absolute;
    right: -24px;
    top: -24px;
    width: 96px;
    height: 96px;
    border-radius: 50%;
    background: rgba(255, 255, 255, 0.12);
  }
  .hero-icon {
    width: 44px;
    height: 44px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.2);
    border: 1px solid rgba(255, 255, 255, 0.32);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 20px;
    font-weight: 700;
    flex-shrink: 0;
  }
  .hero-title { font-size: 18px; font-weight: 700; letter-spacing: 0.3px; }
  .hero-sub { font-size: 12px; color: #dbeafe; margin-top: 3px; }
  .ver-tag {
    display: inline-block;
    background: rgba(255, 255, 255, 0.2);
    padding: 1px 7px;
    border-radius: 6px;
    font-size: 11px;
    margin-left: 4px;
  }
  .card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 14px;
    padding: 14px 16px;
    margin-bottom: 12px;
    box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  }
  .mc-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }
  .label-sm { font-size: 11.5px; color: #64748b; margin-bottom: 5px; }
  .mc-code {
    font-family: Consolas, "Courier New", monospace;
    font-size: 14px;
    font-weight: 700;
    color: #1e293b;
    letter-spacing: 0.8px;
    user-select: text;
  }
  .btn-soft {
    padding: 7px 14px;
    border-radius: 9px;
    border: 1px solid #bfdbfe;
    background: #eff6ff;
    color: #1d4ed8;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    flex-shrink: 0;
  }
  .btn-soft:hover { background: #dbeafe; }
  .field-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 6px;
  }
  .field-label { font-size: 12.5px; font-weight: 600; color: #334155; }
  .pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    background: #ecfdf5;
    color: #047857;
  }
  .pill.warn { background: #fffbeb; color: #b45309; }
  .dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
  input[type="text"], textarea {
    width: 100%;
    padding: 10px 12px;
    border-radius: 10px;
    border: 1.5px solid #cbd5e1;
    font-size: 13.5px;
    color: #0f172a;
    font-family: inherit;
    outline: none;
    transition: border-color 0.15s, box-shadow 0.15s;
    user-select: text;
    resize: none;
  }
  input[type="text"]:focus, textarea:focus {
    border-color: #2563eb;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.15);
  }
  .adv-entry {
    margin-top: 11px;
    padding-top: 10px;
    border-top: 1px solid #f1f5f9;
    display: flex;
    align-items: center;
    justify-content: space-between;
    cursor: pointer;
    color: #475569;
    font-size: 12px;
    font-weight: 500;
  }
  .adv-entry:hover { color: #1d4ed8; }
  .adv-entry .go-tag {
    font-size: 11.5px;
    color: #2563eb;
    font-weight: 600;
  }
  .status-bar {
    padding: 10px 13px;
    border-radius: 11px;
    background: #f1f5f9;
    color: #475569;
    font-size: 12px;
    line-height: 1.45;
    margin-bottom: 12px;
  }
  .status-bar.ok { background: #ecfdf5; color: #047857; }
  .status-bar.warn { background: #fffbeb; color: #b45309; }
  .status-bar.err { background: #fef2f2; color: #b91c1c; }
  .btn-primary {
    width: 100%;
    padding: 13px 16px;
    border: none;
    border-radius: 12px;
    background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%);
    color: #ffffff;
    font-size: 14.5px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 8px 18px -6px rgba(37, 99, 235, 0.55);
    transition: filter 0.15s, transform 0.1s;
    margin-top: auto;
  }
  .btn-primary:hover { filter: brightness(1.06); }
  .btn-primary:active { transform: translateY(1px); }
  .btn-primary:disabled { opacity: 0.65; cursor: wait; }

  /* 高级设置独立子页顶部导航 */
  .sub-nav {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 14px;
    flex-shrink: 0;
  }
  .btn-back {
    padding: 7px 12px;
    border-radius: 9px;
    border: 1px solid #cbd5e1;
    background: #ffffff;
    color: #334155;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .btn-back:hover { background: #f1f5f9; color: #0f172a; }
  .sub-title { font-size: 15px; font-weight: 700; color: #0f172a; }
  .btn-link {
    background: none;
    border: none;
    color: #2563eb;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    padding: 4px 6px;
  }
  .btn-link:hover { text-decoration: underline; }
  .adv-field { margin-bottom: 12px; }
  .adv-field:last-child { margin-bottom: 0; }
  .hint-note {
    font-size: 11.5px;
    color: #64748b;
    line-height: 1.5;
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 10px;
    padding: 9px 12px;
    margin-bottom: 12px;
  }
</style>
</head>
<body>
  <!-- 视图 1：主连接页 -->
  <section class="view" id="viewMain">
    <div class="hero">
      <div class="hero-icon">社</div>
      <div>
        <div class="hero-title">社区综合管理系统</div>
        <div class="hero-sub">局域网客户端 <span class="ver-tag" id="verTag">""" + VERSION + r"""</span></div>
      </div>
    </div>

    <div class="card">
      <div class="mc-row">
        <div>
          <div class="label-sm">本机机器码（首次使用发给管理员批准）</div>
          <div class="mc-code" id="machineCode">加载中...</div>
        </div>
        <button type="button" class="btn-soft" id="btnCopy">复制</button>
      </div>
    </div>

    <div class="card">
      <div class="field-head">
        <span class="field-label">主服务器地址（办公楼主机 1）</span>
        <span class="pill" id="hostPill"><span class="dot"></span> 正在探测主机...</span>
      </div>
      <input type="text" id="hostInput" value="192.168.1.100" placeholder="例如 192.168.1.100" />

      <div class="adv-entry" id="btnOpenAdv" role="button" tabindex="0">
        <span>高级设置（备用服务器 / 端口 / 设备凭证）</span>
        <span class="go-tag">设置 →</span>
      </div>
    </div>

    <div class="status-bar" id="statusBar">
      已就绪，点击下方按钮自动探测并进入系统
    </div>

    <button type="button" class="btn-primary" id="btnConnect">连接并打开系统 →</button>
  </section>

  <!-- 视图 2：独立高级设置子页（窗口尺寸恒定，零滚动条） -->
  <section class="view hidden" id="viewAdv">
    <div class="sub-nav">
      <button type="button" class="btn-back" id="btnBackMain">← 返回连接</button>
      <span class="sub-title">高级设置</span>
      <button type="button" class="btn-link" id="btnResetDefault">恢复默认</button>
    </div>

    <div class="card">
      <div class="adv-field">
        <div class="label-sm">备用服务器地址（服务大厅主机 2，主用离线自动切换）</div>
        <input type="text" id="backupInput" value="192.168.1.101" placeholder="例如 192.168.1.101" />
      </div>
      <div class="adv-field">
        <div class="label-sm">业务服务端口（默认 5000）</div>
        <input type="text" id="portInput" value="5000" placeholder="5000" />
      </div>
      <div class="adv-field">
        <div class="label-sm">设备凭证（仅管理员在「设备管理」重新签发时粘贴）</div>
        <textarea id="credInput" rows="4" placeholder="平时留空即可，系统会自动读取本机已保存的设备凭证"></textarea>
      </div>
    </div>

    <div class="hint-note" id="advStatus">
      说明：修改后点击下方「保存并返回」，系统将立即保存备用服务器、端口与凭证配置并返回主连接页。
    </div>

    <button type="button" class="btn-primary" id="btnSaveAdv">保存并返回</button>
  </section>

<script>
  function setStatus(text, cls) {
    var el = document.getElementById('statusBar');
    el.className = 'status-bar' + (cls ? ' ' + cls : '');
    el.textContent = text;
  }

  function showView(name) {
    var isAdv = (name === 'adv');
    document.getElementById('viewMain').classList.toggle('hidden', isAdv);
    document.getElementById('viewAdv').classList.toggle('hidden', !isAdv);
  }

  function runProbe() {
    var pill = document.getElementById('hostPill');
    var host = document.getElementById('hostInput').value.trim() || '192.168.1.100';
    var backup = document.getElementById('backupInput').value.trim() || '192.168.1.101';
    var port = document.getElementById('portInput').value.trim() || '5000';
    pill.className = 'pill';
    pill.innerHTML = '<span class="dot"></span> 正在探测主机...';
    if (window.pywebview && window.pywebview.api && window.pywebview.api.probe_servers) {
      window.pywebview.api.probe_servers(host, backup, port).then(function (pr) {
        if (pr && pr.primary_online) {
          pill.className = 'pill';
          pill.innerHTML = '<span class="dot"></span> 主机1在线';
        } else if (pr && pr.backup_online) {
          pill.className = 'pill warn';
          pill.innerHTML = '<span class="dot"></span> 主机1离线 · 将切备机';
        } else {
          pill.className = 'pill warn';
          pill.innerHTML = '<span class="dot"></span> 主/备未探测到';
        }
      }).catch(function () {});
    }
  }

  document.getElementById('btnOpenAdv').addEventListener('click', function () {
    showView('adv');
  });
  document.getElementById('btnBackMain').addEventListener('click', function () {
    showView('main');
  });
  document.getElementById('btnResetDefault').addEventListener('click', function () {
    document.getElementById('backupInput').value = '192.168.1.101';
    document.getElementById('portInput').value = '5000';
    document.getElementById('advStatus').textContent = '已恢复默认备用机（192.168.1.101）与端口（5000），请点「保存并返回」生效。';
  });

  document.getElementById('btnSaveAdv').addEventListener('click', async function () {
    var host = document.getElementById('hostInput').value.trim() || '192.168.1.100';
    var backup = document.getElementById('backupInput').value.trim();
    var port = document.getElementById('portInput').value.trim() || '5000';
    var cred = document.getElementById('credInput').value.trim();
    try {
      if (window.pywebview && window.pywebview.api && window.pywebview.api.save_advanced_settings) {
        var res = await window.pywebview.api.save_advanced_settings(host, backup, port, cred);
        if (!res.ok) {
          document.getElementById('advStatus').textContent = res.message || '配置格式有误，请检查端口或凭证。';
          return;
        }
      }
      showView('main');
      setStatus('已保存高级设置（备用机：' + (backup || '未填') + '，端口：' + port + '）。', 'ok');
      runProbe();
    } catch (e) {
      document.getElementById('advStatus').textContent = '保存失败：' + e;
    }
  });

  document.getElementById('btnCopy').addEventListener('click', async function () {
    var btn = this;
    try {
      if (window.pywebview && window.pywebview.api) {
        await window.pywebview.api.copy_machine_code();
      }
      btn.textContent = '已复制 ✓';
      setStatus('已复制本机机器码，可发给管理员在「系统管理 → 设备管理」中批准。', 'ok');
      setTimeout(function () { btn.textContent = '复制'; }, 1500);
    } catch (e) {}
  });

  async function doConnect() {
    var btn = document.getElementById('btnConnect');
    var host = document.getElementById('hostInput').value.trim();
    var backup = document.getElementById('backupInput').value.trim();
    var port = document.getElementById('portInput').value.trim() || '5000';
    var cred = document.getElementById('credInput').value.trim();
    btn.disabled = true;
    btn.textContent = '正在探测服务器并握手...';
    setStatus('正在连接主服务器 ' + host + ':' + port + '（如离线将自动切换备用机）...', '');
    try {
      var res = await window.pywebview.api.connect(host, backup, port, cred);
      if (res.ok) {
        setStatus(res.message || '连接成功，正在进入系统...', 'ok');
        btn.textContent = '正在打开系统...';
      } else if (res.status === 'pending') {
        if (res.credential_json) {
          document.getElementById('credInput').value = res.credential_json;
        }
        setStatus(res.message || '设备已登记，请等待管理员批准后再点击连接。', 'warn');
        btn.disabled = false;
        btn.textContent = '连接并打开系统 →';
      } else {
        setStatus(res.message || '连接失败，请检查服务器是否开机。', 'err');
        btn.disabled = false;
        btn.textContent = '连接并打开系统 →';
      }
    } catch (e) {
      setStatus('连接过程异常：' + e, 'err');
      btn.disabled = false;
      btn.textContent = '连接并打开系统 →';
    }
  }

  document.getElementById('btnConnect').addEventListener('click', doConnect);
  document.getElementById('hostInput').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') doConnect();
  });

  window.addEventListener('pywebviewready', async function () {
    try {
      var st = await window.pywebview.api.get_init_state();
      if (st.version) document.getElementById('verTag').textContent = st.version;
      if (st.machine_code) document.getElementById('machineCode').textContent = st.machine_code;
      if (st.host) document.getElementById('hostInput').value = st.host;
      if (st.backup_host) document.getElementById('backupInput').value = st.backup_host;
      if (st.port) document.getElementById('portInput').value = String(st.port);
      if (st.credential_json) document.getElementById('credInput').value = st.credential_json;
      runProbe();
    } catch (e) {}
  });
</script>
</body>
</html>
"""

LAUNCHER_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>社区综合管理系统</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: "Microsoft YaHei UI", "PingFang SC", system-ui, -apple-system, sans-serif;
    background: linear-gradient(180deg, #eff6ff 0%, #f8fafc 45%, #f8fafc 100%);
    color: #0f172a;
    min-height: 100vh;
    user-select: none;
  }
  .sync-banner {
    padding: 9px 16px;
    font-size: 12px;
    font-weight: 600;
    color: #ffffff;
    background: #059669;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .sync-banner.warn { background: #dc2626; }
  .sync-banner.info { background: #0284c7; }
  .role-badge {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 6px;
    background: rgba(255, 255, 255, 0.22);
  }
  .wrap { padding: 20px; max-width: 470px; margin: 0 auto; }
  .header { text-align: center; margin-bottom: 16px; }
  .logo-box {
    width: 48px;
    height: 48px;
    border-radius: 14px;
    background: linear-gradient(135deg, #1d4ed8 0%, #2563eb 65%, #0284c7 100%);
    color: #ffffff;
    font-size: 22px;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    margin: 0 auto 10px;
    box-shadow: 0 8px 18px -6px rgba(29, 78, 216, 0.48);
  }
  .title { font-size: 18px; font-weight: 700; color: #0f172a; }
  .sub { font-size: 12px; color: #64748b; margin-top: 4px; }
  .card {
    background: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 14px;
    padding: 16px;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
    margin-bottom: 12px;
  }
  .label { font-size: 12.5px; font-weight: 600; color: #334155; margin-bottom: 6px; display: block; }
  input[type="password"] {
    width: 100%;
    padding: 11px 12px;
    border-radius: 10px;
    border: 1.5px solid #cbd5e1;
    font-size: 14px;
    outline: none;
    user-select: text;
    margin-bottom: 12px;
  }
  input[type="password"]:focus {
    border-color: #2563eb;
    box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.16);
  }
  .btn-primary {
    width: 100%;
    padding: 12px 16px;
    border: none;
    border-radius: 11px;
    background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%);
    color: #ffffff;
    font-size: 14px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 8px 16px -6px rgba(37, 99, 235, 0.5);
  }
  .btn-primary:hover { filter: brightness(1.06); }
  .btn-primary:disabled { opacity: 0.65; cursor: wait; }
  .msg-box {
    margin-top: 10px;
    padding: 9px 12px;
    border-radius: 9px;
    font-size: 12px;
    line-height: 1.5;
    background: #f1f5f9;
    color: #475569;
  }
  .msg-box.ok { background: #ecfdf5; color: #047857; }
  .msg-box.err { background: #fef2f2; color: #b91c1c; }
  .pullback-card {
    display: none;
    background: #fffbeb;
    border: 1.5px solid #f59e0b;
    border-radius: 14px;
    padding: 15px;
    margin-bottom: 12px;
  }
  .pullback-card.show { display: block; }
  .pb-title { font-size: 15px; font-weight: 700; color: #92400e; margin-bottom: 5px; }
  .pb-desc { font-size: 12px; color: #78350f; line-height: 1.5; margin-bottom: 11px; }
  .btn-amber {
    width: 100%;
    padding: 11px 14px;
    border: none;
    border-radius: 10px;
    background: #d97706;
    color: #ffffff;
    font-size: 14px;
    font-weight: 700;
    cursor: pointer;
  }
  .btn-amber:hover { background: #b45309; }
</style>
</head>
<body>
  <div class="sync-banner" id="syncBanner">
    <span id="syncText">正在检测双机热备状态...</span>
    <span class="role-badge" id="roleBadge">主用机</span>
  </div>

  <div class="wrap">
    <div class="header">
      <div class="logo-box">社</div>
      <div class="title">社区综合管理系统</div>
      <div class="sub" id="subTitle">解锁后后台服务常驻，下次双击免输口令秒进</div>
    </div>

    <!-- 应急回迁大字提醒卡 -->
    <div class="pullback-card" id="pullbackCard">
      <div class="pb-title">检测到备用机有更新的应急数据</div>
      <div class="pb-desc" id="pullbackDesc">主机 2 在故障期间录入了新数据。请先一键拉回最新数据再启动本机，拉回前会自动备份本机旧库且保留本机授权。</div>
      <button type="button" class="btn-amber" id="btnPullback">一键拉回最新数据（推荐）</button>
    </div>

    <!-- 口令解锁主卡片 -->
    <div class="card" id="unlockCard">
      <label class="label" for="pwdInput">本机独立启动口令</label>
      <input type="password" id="pwdInput" placeholder="请输入 8 位以上字母+数字启动口令" />
      <button type="button" class="btn-primary" id="btnUnlock">解锁并进入系统</button>
      <div class="msg-box" id="statusMsg">就绪：请输入本机启动口令</div>
    </div>
  </div>

<script>
  function setMsg(text, cls) {
    var el = document.getElementById('statusMsg');
    el.className = 'msg-box' + (cls ? ' ' + cls : '');
    el.textContent = text;
  }

  async function doUnlock() {
    var pwd = document.getElementById('pwdInput').value.trim();
    var btn = document.getElementById('btnUnlock');
    if (pwd.length < 8) {
      setMsg('启动口令至少 8 位，请重新输入。', 'err');
      return;
    }
    btn.disabled = true;
    btn.textContent = '正在启动后台服务并解锁...';
    setMsg('正在验证本机启动口令并加载数据服务...', '');
    try {
      var res = await window.pywebview.api.unlock_and_start(pwd);
      if (res.ok) {
        setMsg(res.message || '解锁成功，正在进入系统...', 'ok');
        btn.textContent = '正在打开系统...';
      } else {
        setMsg(res.message || '口令验证失败，请重试。', 'err');
        btn.disabled = false;
        btn.textContent = '解锁并进入系统';
      }
    } catch (e) {
      setMsg('启动异常：' + e, 'err');
      btn.disabled = false;
      btn.textContent = '解锁并进入系统';
    }
  }

  document.getElementById('btnUnlock').addEventListener('click', doUnlock);
  document.getElementById('pwdInput').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') doUnlock();
  });

  var currentPullbackAction = 'pullback';
  document.getElementById('btnPullback').addEventListener('click', async function () {
    var btn = this;
    if (currentPullbackAction === 'conflict_block') return;
    btn.disabled = true;
    var isStopOnly = (currentPullbackAction === 'stop_only');
    btn.textContent = isStopOnly ? '正在远程关闭备用机 5000 服务...' : '正在从备用机拉回最新数据...';
    setMsg(isStopOnly ? '正在远程关闭备用机 5000 服务（不会覆盖主库）...' : '正在安全备份本机旧库并拉回主机 2 最新数据...', '');
    try {
      var res = isStopOnly
        ? await window.pywebview.api.stop_peer_only()
        : await window.pywebview.api.do_pullback();
      if (res.ok) {
        document.getElementById('pullbackCard').classList.remove('show');
        setMsg(res.message || (isStopOnly ? '已关闭备用机服务，请输入本机口令启动系统。' : '数据回迁成功！请输入本机口令启动系统。'), 'ok');
      } else {
        setMsg(res.message || '操作失败，请检查备用机网络。', 'err');
        btn.disabled = false;
        btn.textContent = isStopOnly ? '重试远程关闭备用机 5000' : '重试一键拉回最新数据';
      }
    } catch (e) {
      setMsg('操作异常：' + e, 'err');
      btn.disabled = false;
      btn.textContent = isStopOnly ? '重试远程关闭备用机 5000' : '重试一键拉回最新数据';
    }
  });

  window.addEventListener('pywebviewready', async function () {
    try {
      var st = await window.pywebview.api.get_init_state();
      var banner = document.getElementById('syncBanner');
      banner.className = 'sync-banner' + (st.banner_level === 'warn' ? ' warn' : (st.banner_level === 'info' ? ' info' : ''));
      document.getElementById('syncText').textContent = st.banner_text || '双机热备状态正常';
      document.getElementById('roleBadge').textContent = st.role_label || '主用机';
      if (st.role === 'standby' || st.role === 'secondary') {
        document.getElementById('subTitle').textContent = '正在检测办公楼主机 1 状态，如在线将自动直连...';
      }
      setMsg('正在快速检测后台服务与双机同步状态...', '');

      var probe = window.pywebview.api.probe_startup_state
        ? await window.pywebview.api.probe_startup_state()
        : st;

      if (probe.auto_action === 'direct_host1') {
        setMsg('检测到办公楼主机 1 在线，正在自动直连主用机...', 'ok');
        document.getElementById('btnUnlock').disabled = true;
        await window.pywebview.api.open_host1_direct();
        return;
      }
      if (probe.auto_action === 'already_unlocked') {
        setMsg('后台服务已解锁，正在秒进系统...', 'ok');
        document.getElementById('btnUnlock').disabled = true;
        await window.pywebview.api.open_local_direct();
        return;
      }
      if (probe.need_pullback || probe.need_stop_peer || probe.pullback_action === 'conflict_block') {
        currentPullbackAction = probe.pullback_action || 'pullback';
        document.getElementById('pullbackCard').classList.add('show');
        if (probe.pullback_title) {
          document.querySelector('#pullbackCard .pb-title').textContent = probe.pullback_title;
        }
        if (probe.pullback_hint) {
          document.getElementById('pullbackDesc').textContent = probe.pullback_hint;
        }
        var pbBtn = document.getElementById('btnPullback');
        if (probe.pullback_btn_text) {
          pbBtn.textContent = probe.pullback_btn_text;
        } else if (probe.need_stop_peer) {
          pbBtn.textContent = '先关闭服务大厅备机并一键拉回最新数据';
        }
        pbBtn.disabled = (currentPullbackAction === 'conflict_block');
      }
      if (probe.sub_title) {
        document.getElementById('subTitle').textContent = probe.sub_title;
      } else if (st.role === 'standby' || st.role === 'secondary') {
        document.getElementById('subTitle').textContent = '主机 1 当前离线，输入本机独立口令可进入临时应急模式';
      }
      setMsg(probe.status_hint || '就绪：请输入本机启动口令', '');
    } catch (e) {}
  });
</script>
</body>
</html>
"""
