# -*- coding: utf-8 -*-
"""
日语字幕工具 · 桌面版（Material 3 界面）

把网页版的 Material 3 Expressive 界面**原样搬进桌面窗口**：
  * 后端 = 同一套 Flask 服务（subtitle_web.py），所以桌面版与手机网页版
    共用同一份界面代码、同一份共享数据库（~/.subtitle_tool/subtitle.db）；
  * 窗口 = pywebview + Windows WebView2（本机已内置 Edge WebView2 运行时）；
  * 桌面专属能力通过 JS 桥接暴露给前端：原生文件夹选择、在资源管理器打开、
    用默认程序打开文件。

运行：
    python subtitle_desktop.py
（也可用 start_subtitle_desktop.bat）

历史说明：早期还有一个独立的 Tkinter 单体界面（japanese_subtitle_tool_v2.py），
自带播放器与悬浮字幕。它的全部能力（播放、字幕、悬浮窗）在 2026-10 已经
并入本界面（悬浮字幕由 subtitle_overlay.py 提供**原生置顶窗**，比旧版那层
Tk 窗口更强），因此旧版源码与其启动脚本 start_subtitle_desktop_classic.bat
已删除，避免两套界面各自维护、行为不一致。
"""
import os
import sys
import json
import socket
import threading
import time
import subprocess
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

APP_TITLE = "日语字幕工具"
DEFAULT_PORT = int(os.environ.get("PORT", "8756"))
WINDOW_SIZE = (1320, 880)
MIN_SIZE = (880, 600)

# 原生窗口引用：模块级保存，**不要**挂到 DesktopApi 上（原因见 DesktopApi 文档字符串）
_WINDOW = None

# 原生悬浮字幕窗（惰性创建）。同样**不要**挂到 DesktopApi 上：
# pywebview 会把 js_api 对象的公开属性一路暴露给页面，一个活对象挂上去，
# 前端任何一次 JSON.stringify(api) 都会去遍历它的属性链。
_OVERLAY = None
_OVERLAY_ERR = ""
# 建窗互斥锁：pywebview 的桥接调用是并发的，没锁会建出两个窗（见 _overlay 注释）
_OVERLAY_LOCK = threading.Lock()


def _probe_overlay():
    """探测原生悬浮窗能不能用（Windows + tkinter）。

    单独抽出来在**模块加载期**跑一次：前端要在启动时就决定「悬浮字幕」
    该走原生窗口还是退回网页内 div，不能等到用户点了按钮才发现不可用。
    """
    if sys.platform != "win32":
        return False, "非 Windows 平台"
    try:
        import tkinter  # noqa: F401
    except Exception as e:
        return False, "缺少 tkinter：%s" % e
    try:
        import subtitle_overlay  # noqa: F401
    except Exception as e:
        return False, "无法导入 subtitle_overlay：%s" % e
    return True, ""


_OVERLAY_AVAILABLE, _OVERLAY_ERR = _probe_overlay()

# 悬浮窗手放位置存在这里（跨次启动保留）
OVERLAY_POS_FILE = os.path.join(os.path.expanduser("~"), ".subtitle_tool",
                                "overlay_pos.json")


def _save_overlay_pos(pos):
    try:
        d = os.path.dirname(OVERLAY_POS_FILE)
        if d and not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
        with open(OVERLAY_POS_FILE, "w", encoding="utf-8") as f:
            json.dump({"x": int(pos[0]), "y": int(pos[1])}, f)
    except Exception:
        pass


def _load_overlay_pos():
    try:
        with open(OVERLAY_POS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return (int(d["x"]), int(d["y"]))
    except Exception:
        return None

# 启动日志：用 pythonw 启动时没有控制台，日志文件是唯一的排错线索
LOG_FILE = os.path.join(_HERE, "desktop_launch.log")


def _has_console():
    """当前进程是否真的有一个能写字的控制台。

    pythonw 由「bat 里的 start」拉起时，既没有控制台窗口，也没有可用的
    stdout 句柄 —— 此时 print 会卡住（不是抛异常，是阻塞），
    而日志写文件排在 print 后面，于是整个启动卡在第一条日志上。
    """
    try:
        import ctypes
        if ctypes.windll.kernel32.GetConsoleWindow():
            return True
    except Exception:
        pass
    try:
        return bool(sys.stdout) and sys.stdout.isatty()
    except Exception:
        return False


_HAS_CONSOLE = _has_console()


def log(msg):
    """先落盘，再视情况打印。

    顺序很关键：控制台不可用时 print 可能阻塞，日志文件必须先生效，
    否则「双击了但什么都没有、日志也停在半路」这种最难查。
    """
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write("%s  %s\n" % (time.strftime("%H:%M:%S"), msg))
    except Exception:
        pass
    if not _HAS_CONSOLE:
        return
    try:
        print(msg, flush=True)
    except Exception:
        pass


def reset_log():
    """每次启动重写日志，避免无限增长。"""
    try:
        with open(LOG_FILE, "w", encoding="utf-8") as f:
            f.write("日语字幕工具 · 桌面版启动日志\n")
    except Exception:
        pass


def list_window_handles(title_part, exact=False):
    """标题匹配的可见顶层窗口句柄集合（Windows 专用）。

    exact=True 时要求标题完全相等 —— 必须这么做的原因：
    目录名就叫「日语字幕工具」，打开该目录的资源管理器窗口标题是
    「日语字幕工具 - 文件资源管理器」，用包含匹配会把它误认成桌面窗口。
    """
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
    except Exception:
        return set()
    out = set()

    def cb(hwnd, _):
        try:
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    t = buf.value.strip()
                    if (t == title_part) if exact else (title_part in t):
                        out.add(hwnd)
        except Exception:
            pass
        return True

    try:
        CB = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        user32.EnumWindows(CB(cb), 0)
    except Exception:
        pass
    return out


def focus_existing_window():
    """已有桌面窗口就直接把它切到前台，不再开第二个实例。

    否则用户以为「没启动」反复双击，会攒出好几个各占几百 MB 的进程
    （而且每个还会各自占一个端口）。
    """
    handles = list_window_handles(APP_TITLE, exact=True)
    if not handles:
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = next(iter(handles))
        user32.ShowWindow(hwnd, 9)          # SW_RESTORE：最小化过也能还原
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return True


def watch_window(before, url, timeout=40.0):
    """盯着窗口是否真的出现；超时就回退到系统浏览器。

    这是「双击了但什么都没发生」的根治手段：pywebview 在某些环境下
    （WebView2 运行时异常、远程桌面会话、显卡驱动）会静默地起不来 ——
    既不抛异常、也没有窗口，用 pythonw 启动时连一行提示都看不到。
    有了这个看门狗，用户至少能拿到浏览器里的同一套界面。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        if list_window_handles(APP_TITLE, exact=True) - before:
            # [WINDOW_READY] 是给启动脚本用的纯 ASCII 标记：
            # bat 里 findstr 搜中文会受代码页影响，搜英文标记才可靠。
            log("  [OK] 桌面窗口已就绪  [WINDOW_READY]")
            return True
        time.sleep(0.7)
    log("  [提示] 等了 %d 秒，桌面窗口仍未出现" % int(timeout))
    log("     常见原因：WebView2 运行时异常 / 远程桌面会话 / 显卡驱动。")
    log("     已改用系统浏览器打开同一套界面（功能完全一样）。")
    if fallback_browser(url):
        log("     下次可试：在终端运行 python subtitle_desktop.py 看详细报错")
    else:
        log("     也没能打开浏览器，请手动访问：%s" % url)
    return False


def port_in_use(port, host="127.0.0.1"):
    """端口是否已被监听。

    必须用 connect 探测，不能只看 bind：Windows 的 SO_REUSEADDR 语义与 Unix
    不同，**允许** bind 到一个已被监听的端口。用 bind 来探测会把“已被占用”
    误判成“空闲”，于是两个实例会绑到同一个端口，HTTP 响应被随机分发到
    两者之一 → 界面资源半途加载失败、页面卡在启动阶段。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.35)
        return s.connect_ex((host, port)) == 0


def free_port(preferred, tries=20):
    """桌面版用独立端口；已被占用时往后找一个真正空闲的端口。"""
    for i in range(tries):
        p = preferred + i
        if port_in_use(p):
            log("  端口 %d 已被占用，改试 %d" % (p, p + 1))
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError("找不到可用端口")


class DesktopApi:
    """暴露给前端 JS 的桌面能力（window.pywebview.api.xxx）。

    注意：这里**绝对不能**把 webview 的 Window 对象挂成 self 的属性。
    pywebview 会把 js_api 对象的公开属性一并暴露到 window.pywebview.api 上，
    并且它解析 "a.b.c" 形式的调用时是沿着属性链一层层取值的。一旦 window
    对象暴露出去，任何对 api 的深层属性遍历（开发者工具、辅助功能枚举、
    JSON.stringify(api) 之类）都会走到 native.AccessibilityObject.Bounds，
    而 Rectangle.Empty.Empty 永远等于 Rectangle.Empty —— 属性解析器陷入
    无限递归，进程 CPU/内存被打满、窗口卡成“未响应”。
    因此窗口引用放在模块级的 _WINDOW 里，只给本模块内部用。
    """

    # ---------- 原生文件夹选择 ----------
    def pick_folder(self, start=""):
        """弹出系统文件夹选择框，返回绝对路径；取消返回空串。"""
        try:
            import webview
            win = _WINDOW
            if win is None:
                return ""
            directory = start if (start and os.path.isdir(start)) else ""
            kind = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
            if kind is None:
                kind = webview.FOLDER_DIALOG
            res = win.create_file_dialog(kind, directory=directory)
            if not res:
                return ""
            if isinstance(res, (list, tuple)):
                return os.path.abspath(res[0]) if res else ""
            return os.path.abspath(str(res))
        except Exception as e:
            log("[桌面桥接] pick_folder 失败: %s" % e)
            return ""

    # ---------- 在资源管理器里定位 ----------
    def open_in_explorer(self, path=""):
        """在资源管理器中打开（文件则选中它，目录则直接打开）。"""
        try:
            path = (path or "").strip()
            if not path or not os.path.exists(path):
                return False
            if os.path.isdir(path):
                os.startfile(path)                     # noqa: S606
            else:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            return True
        except Exception as e:
            log("[桌面桥接] open_in_explorer 失败: %s" % e)
            return False

    # ---------- 用默认程序打开 ----------
    def open_path(self, path=""):
        try:
            path = (path or "").strip()
            if not path or not os.path.exists(path):
                return False
            os.startfile(path)                          # noqa: S606
            return True
        except Exception as e:
            log("[桌面桥接] open_path 失败: %s" % e)
            return False

    # ---------- 供前端判断运行环境 ----------
    def app_info(self):
        return {
            "desktop": True,
            "title": APP_TITLE,
            "platform": sys.platform,
            "python": sys.version.split()[0],
            # 前端据此决定「悬浮字幕」走原生窗口还是网页内 div
            "native_overlay": _OVERLAY_AVAILABLE,
        }

    # ---------- 原生悬浮字幕窗 ----------
    # 这组方法把网页里那层「悬浮字幕」搬到**真正独立的置顶窗口**里。
    # 网页里的 #floatSub 被限制在应用窗口内部：主窗口被挡、被最小化，
    # 字幕就跟着没了；对于「一边听音频一边做别的事」这个真实用法等于没用。
    #
    # 所有方法都返回 {ok: bool, ...}，并且**永不抛异常** —— pywebview 的
    # 桥接调用里抛异常只会变成一个不透明的 rejected promise，
    # 前端看不出哪里坏了，所以错误信息必须放在返回值里带回去。

    def _overlay(self):
        """懒创建悬浮窗。失败时返回 (None, 错误串)。

        ⚠️ 必须加锁（PITFALLS #184）：pywebview 的桥接调用是**并发**进来的。
        探测（overlay_available）与刷新（overlay_set_style/overlay_push）
        几乎同时到达时，两个线程都会在对方赋值 `_OVERLAY` 之前通过
        `if _OVERLAY is not None` 检查 → **建出两个原生窗**。
        实测日志里就是连着两行「原生悬浮窗已创建 hwnd=...」，两个窗互相抢置顶、
        还各自跑一个 Tk 主循环。加锁后第一个进 CriticalSection 的建窗，其余等它。
        """
        global _OVERLAY, _OVERLAY_ERR
        if _OVERLAY is not None:
            return _OVERLAY, ""
        if not _OVERLAY_AVAILABLE:
            return None, _OVERLAY_ERR or "原生悬浮窗不可用"
        with _OVERLAY_LOCK:
            # 双重检查：等锁期间可能已经被别的线程建好了
            if _OVERLAY is not None:
                return _OVERLAY, ""
            try:
                import subtitle_overlay
                ov = subtitle_overlay.NativeSubtitleOverlay(
                    on_move=self._on_overlay_move)
                ov.start()
                # 把上次手放的位置恢复回来
                p = _load_overlay_pos()
                if p:
                    ov.place(x=p[0], y=p[1])
                _OVERLAY = ov
                log("  [悬浮窗] 原生悬浮窗已创建 hwnd=%s" % ov.state.get("hwnd"))
                return ov, ""
            except Exception as e:
                _OVERLAY_ERR = "%s" % e
                _OVERLAY = None
                log("  [悬浮窗] 创建失败：%s" % e)
                import traceback
                log(traceback.format_exc())
                return None, _OVERLAY_ERR

    def _on_overlay_move(self, pos):
        """用户把悬浮窗拖到别处 —— 记下来，下次照旧。"""
        try:
            _save_overlay_pos(pos)
        except Exception:
            pass

    def overlay_available(self, *_a):
        """前端探测：这个外壳有没有原生悬浮窗能力。"""
        return {"ok": True, "available": _OVERLAY_AVAILABLE,
                "reason": _OVERLAY_ERR}

    def overlay_show(self, *_a):
        """显示悬浮窗（并确保它已创建）。"""
        ov, err = self._overlay()
        if ov is None:
            return {"ok": False, "error": err}
        try:
            ov.show()
            return {"ok": True, "hwnd": ov.state.get("hwnd")}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_hide(self, *_a):
        """隐藏悬浮窗。窗口对象保留，下次 show 很快。"""
        if _OVERLAY is None:
            return {"ok": True, "noop": True}
        try:
            _OVERLAY.hide()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_push(self, payload=None, *_a):
        """推送一帧字幕内容。

        payload: {"jp":..,"zh":..,"rom":..} 或 None（清空）
        内容没变时底层会自动跳过重绘，所以前端可以放心按帧调用。
        """
        ov, err = self._overlay()
        if ov is None:
            return {"ok": False, "error": err}
        try:
            ov.push(payload if isinstance(payload, dict) else None)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_set_style(self, style=None, *_a):
        """同步字号 / 语言模式 / 底色等样式。"""
        ov, err = self._overlay()
        if ov is None:
            return {"ok": False, "error": err}
        try:
            ov.set_style(style if isinstance(style, dict) else {})
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_place(self, pos=None, x=None, y=None, *_a):
        """摆位置：pos='top'/'bottom' 按预设，x/y 按手放坐标。"""
        ov, err = self._overlay()
        if ov is None:
            return {"ok": False, "error": err}
        try:
            ov.place(pos=pos, x=x, y=y)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_info(self, *_a):
        """诊断：把窗口的**实际**状态（回读到的真值）带回去。"""
        if _OVERLAY is None:
            return {"ok": True, "created": False, "available": _OVERLAY_AVAILABLE}
        try:
            d = _OVERLAY.info()
            d["ok"] = True
            d["created"] = True
            return d
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_close(self, *_a):
        """彻底关闭悬浮窗（释放线程与句柄）。"""
        global _OVERLAY
        if _OVERLAY is None:
            return {"ok": True, "noop": True}
        try:
            _OVERLAY.close()
        except Exception as e:
            log("  [悬浮窗] 关闭时出错：%s" % e)
        _OVERLAY = None
        return {"ok": True}


def start_server(port):
    """在后台线程里跑 Flask，返回 (server, thread)。"""
    import subtitle_web
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", port, subtitle_web.app, threaded=True)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, t


def wait_ready(port, timeout=25.0):
    """等后端真正能响应 HTTP 请求。

    只看 TCP 连接是不够的：端口在监听不等于 Flask 已经能服务请求
    （正在 import、正在建表时就是“能连上但不应答”）。

    探针必须用最轻的 /api/ping：/api/info 要跑外部命令、约 1.7 秒，
    拿它当探针会每次都判超时（那边单次超时才 1.5 秒），
    于是白等满整个 timeout 才开窗。
    """
    import urllib.request
    url = "http://127.0.0.1:%d/api/ping" % port
    # 绕过代理：环境里有 HTTP_PROXY 时，发往 127.0.0.1 的探针会被丢进代理而全部失败，
    # 于是明明后端已就绪还白等满整个 timeout 才开窗（2026-09-17）。
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with opener.open(url, timeout=2.5) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


def find_browser():
    """找一个可用的 Chromium 系浏览器（优先 Edge，其次 Chrome），找不到返回空串。

    **不要**用 os.path.expandvars 拼路径：它处理不了带括号的
    %ProgramFiles(x86)% —— 展开失败会把变量原样留下，于是明明装了 Edge
    也被判成「没装」，兜底就静默失效了。查注册表 App Paths 最稳。
    """
    import shutil
    cands = []
    for name in ("msedge", "msedge.exe", "chrome", "chrome.exe"):
        p = shutil.which(name)
        if p:
            cands.append(p)
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in (
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe",
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe",
            ):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        v = winreg.QueryValue(k, None)
                        if v:
                            cands.append(os.path.expandvars(v))
                except Exception:
                    pass
    except Exception:
        pass
    la = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    for p in (
        os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(la, "Microsoft", "Edge", "Application", "msedge.exe") if la else "",
        os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(la, "Google", "Chrome", "Application", "chrome.exe") if la else "",
    ):
        if p:
            cands.append(p)
    for p in cands:
        try:
            if p and os.path.isfile(p):
                return p
        except Exception:
            pass
    return ""


def fallback_browser(url):
    """pywebview 不可用时的兜底：用浏览器的应用模式打开。

    --app= 没有地址栏、没有标签页，观感接近原生窗口。
    """
    exe = find_browser()
    if exe:
        try:
            subprocess.Popen([exe, "--app=" + url, "--window-size=1320,880"])
            log("  已用 %s 的应用模式打开界面" % os.path.basename(exe))
            return True
        except Exception as e:
            log("  应用模式启动失败：%s" % e)
    try:
        import webbrowser
        if webbrowser.open(url):
            log("  已用默认浏览器打开界面")
            return True
    except Exception as e:
        log("  默认浏览器也打不开：%s" % e)
    return False


def main():
    reset_log()
    log("")
    log("  %s · 桌面版（Material 3 界面）" % APP_TITLE)
    log("  " + "-" * 46)

    # 已经有窗口在跑 → 切到前台就够了，别开出第二个进程
    if focus_existing_window():
        log("  已经有一个桌面窗口在运行，已把它切到前台。")
        log("  （想开新窗口请先关掉现有的）")
        return 0

    port = free_port(DEFAULT_PORT)
    try:
        server, _ = start_server(port)
    except Exception as e:
        log("  [错误] 后端启动失败：%s" % e)
        traceback.print_exc()
        input("  按回车退出…")
        return 1
    log("  后端已启动：http://127.0.0.1:%d" % port)

    if not wait_ready(port):
        log("  [提示] 后端就绪检测超时，仍尝试打开窗口")

    url = "http://127.0.0.1:%d/" % port
    try:
        import webview
    except Exception as e:
        log("  [提示] pywebview 不可用（%s），改用系统浏览器" % e)
        log("     如需原生窗口：python -m pip install pywebview")
        fallback_browser(url)
        log("  服务仍在运行，关闭本窗口即结束。")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        return 0

    api = DesktopApi()
    # 先记下启动前已有的同名窗口，之后凭「出现新句柄」判断窗口是否真的开了
    before = list_window_handles(APP_TITLE)
    try:
        window = webview.create_window(
            APP_TITLE, url,
            js_api=api,
            width=WINDOW_SIZE[0], height=WINDOW_SIZE[1],
            min_size=MIN_SIZE,
            resizable=True,
            text_select=True,
            background_color="#FEF7FF",      # 与 M3 surface 一致，避免开窗闪白/闪黑
        )
        global _WINDOW
        _WINDOW = window
        log("  正在打开窗口…（首次启动需要几秒加载界面资源）")
        # 看门狗：40 秒内窗口没真的出现，就用系统浏览器兜底。
        # （WebView2 起不来时 pywebview 既不报错也不开窗，静默失败最难查。）
        threading.Thread(target=watch_window, args=(before, url), daemon=True).start()
        # private_mode=False + storage_path：保留界面偏好（如导航栏展开状态）
        webview.start(private_mode=False,
                      storage_path=os.path.join(os.path.expanduser("~"),
                                                ".subtitle_tool", "webview"))
    except Exception as e:
        log("  [错误] 窗口启动失败：%s" % e)
        traceback.print_exc()
        log("  改用系统浏览器打开…")
        fallback_browser(url)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    finally:
        # 悬浮窗是独立窗口，主窗口关掉后它会留在屏幕上 —— 必须显式收掉
        try:
            if _OVERLAY is not None:
                _OVERLAY.close()
        except Exception:
            pass
        try:
            server.shutdown()
        except Exception:
            pass

    log("  已退出。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        # 用 pythonw 启动时没有控制台，崩溃信息只能靠日志文件留下来
        log("  [错误] 未捕获异常，程序即将退出：")
        log(traceback.format_exc())
        raise
    finally:
        # 最后一道保险：无论怎么退出，都不把悬浮窗留在屏幕上。
        # 它是个独立的置顶窗口，没有父窗口带着一起死 —— 漏掉就会一直悬在那，
        # 而且用户没有任何办法关掉它（代码里已经没有句柄了）。
        try:
            if _OVERLAY is not None:
                _OVERLAY.close()
        except Exception:
            pass
