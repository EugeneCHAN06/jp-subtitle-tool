# -*- coding: utf-8 -*-
"""日语字幕工具 · 桌面窗口壳（window client）

职责边界
========
* 本进程**只负责窗口**：pywebview + WebView2 里的网页界面。
* 后台服务（Flask，127.0.0.1:8000）由托盘版 ``subtitle_tray.py`` 常驻提供；
  本进程**绝不 import subtitle_web**（那会拖 10 秒以上），所以窗口 1~2 秒内出现。
* 关闭窗口 = 隐藏（播放 / 后台服务继续）；再次双击 exe 通过控制端口 /show
  立即唤回；/quit 才真正退出。
* 控制端口 127.0.0.1:8765（仅本机）：GET|POST ``/show``、POST ``/quit``、
  GET ``/ping``。C# 启动器（launcher.cs）和托盘菜单都靠它做单实例。

启动链
======
``dist\\日语字幕工具.exe``（C# WinExe，无控制台）
  → 控制端口已有壳：POST /show 后退出
  → 没有：隐藏启动 ``pythonw.exe desktop_app.py``
      → 先开窗口显示内置「加载中」页
      → 后台线程探测 8000；未起则隐藏拉起 tray，最长等 60s
      → 就绪后 window.load_url('http://127.0.0.1:8000/')
      → 心跳线程每 10s 探测；连续 3 次失败且端口无监听 → 重启 tray

DesktopApi（JS 桥接 ``window.pywebview.api.*``）从旧 ``subtitle_desktop.py``
原样迁移，契约不变：pick_folder / open_in_explorer / open_path / app_info /
overlay_available / overlay_show / overlay_hide / overlay_push /
overlay_set_style / overlay_place / overlay_info / overlay_close。
"""
import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_T0 = time.time()

APP_TITLE = "日语字幕工具"
ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

HOME = os.path.expanduser("~")
DATA_DIR = os.path.join(HOME, ".subtitle_tool")
LOG_FILE = os.path.join(DATA_DIR, "desktop_app.log")
OVERLAY_POS_FILE = os.path.join(DATA_DIR, "overlay_pos.json")

SERVICE_PORT = int(os.environ.get("SUBTITLE_SERVICE_PORT") or "8000")
CONTROL_PORT = int(os.environ.get("SUBTITLE_CONTROL_PORT") or "8765")
SERVICE_URL = "http://127.0.0.1:%d/" % SERVICE_PORT

WINDOW_SIZE = (1320, 880)
MIN_SIZE = (880, 600)

# 固定解释器路径（构建/安装环境约定）；找不到时按 sys.executable 旁边兜底
PYTHONW = r"pythonw.exe"

CREATE_NO_WINDOW = 0x08000000

# ---------- 模块级状态 ----------
_WINDOW = None
_LOG_LOCK = threading.Lock()
_QUITTING = False
_SERVICE_READY = False
_UI_LOADED = False
_RETRY_EVENT = threading.Event()

# 原生悬浮字幕窗（惰性创建）。**不要**挂到 DesktopApi 上：pywebview 会把
# js_api 对象的公开属性一路暴露给页面，活对象挂上去后前端任何一次
# JSON.stringify(api) 都会沿属性链遍历到 WinForms 内部对象（旧代码踩过坑）。
_OVERLAY = None
_OVERLAY_ERR = ""
_OVERLAY_LOCK = threading.Lock()

# 本机请求一律绕过系统代理：环境里有 HTTP_PROXY 时 127.0.0.1 的探针会被
# 丢进代理而全部失败（表现为「明明服务已起却永远等超时」）。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_TRAY_LOCK = threading.Lock()
_LAST_TRAY_SPAWN = 0.0


# ======================================================================
#  日志（pythonw 没有控制台，日志文件是唯一排错线索）
# ======================================================================
def _rotate_log():
    try:
        if os.path.isfile(LOG_FILE) and os.path.getsize(LOG_FILE) > 2 * 1024 * 1024:
            try:
                os.replace(LOG_FILE, LOG_FILE + ".1")
            except Exception:
                pass
    except Exception:
        pass


def log(msg):
    line = "%s.%03d  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                              int((time.time() % 1) * 1000), msg)
    with _LOG_LOCK:
        try:
            d = os.path.dirname(LOG_FILE)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass
    # pythonw 下 print 可能阻塞（stdout 为 None 时抛异常），只在真控制台里打
    try:
        if sys.stdout is not None and sys.stdout.isatty():
            print(msg, flush=True)
    except Exception:
        pass


def _t():
    """距进程启动的秒数（日志里用，排时序很方便）。"""
    return time.time() - _T0


# ======================================================================
#  通用小工具
# ======================================================================
def _pythonw():
    for p in (PYTHONW,
              os.path.join(os.path.dirname(sys.executable), "pythonw.exe"),
              os.path.join(os.path.dirname(sys.executable), "python.exe")):
        try:
            if p and os.path.isfile(p):
                return p
        except Exception:
            pass
    return ""


def _port_listening(port=None, timeout=0.35):
    """端口是否已被监听（用 connect 探测；Windows 上 bind 探测不可靠）。

    ⚠️ 本机对**未监听**端口的 connect 不返回 RST，而是静默挂到 timeout，
    所以启动关键路径上必须用短超时（0.2s）：监听中的 loopback 端口 1ms 内就通。
    """
    port = SERVICE_PORT if port is None else port
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            return s.connect_ex(("127.0.0.1", port)) == 0
    except Exception:
        return False


def _ping_service(timeout=2.0):
    try:
        with _OPENER.open("http://127.0.0.1:%d/api/ping" % SERVICE_PORT,
                          timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _http_json(url, method="GET", timeout=1.5):
    """轻量 JSON 请求；失败一律返回 None（绝不抛）。"""
    try:
        data = b"" if method == "POST" else None
        req = urllib.request.Request(url, data=data, method=method)
        with _OPENER.open(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw.decode("utf-8", "replace") or "{}")
    except Exception:
        return None


def _spawn_tray(reason=""):
    """隐藏拉起托盘版后台服务（pythonw，无控制台）。"""
    global _LAST_TRAY_SPAWN
    with _TRAY_LOCK:
        now = time.time()
        if now - _LAST_TRAY_SPAWN < 20:
            log("[服务] 距上次拉起不足 20s，跳过（%s）" % reason)
            return False
        _LAST_TRAY_SPAWN = now
    pyw = _pythonw()
    script = os.path.join(ROOT, "subtitle_tray.py")
    if not pyw or not os.path.isfile(script):
        log("[服务] 无法拉起托盘服务：pythonw=%r script存在=%s"
            % (pyw, os.path.isfile(script)))
        return False
    try:
        p = subprocess.Popen(
            [pyw, script, "--port", str(SERVICE_PORT)],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=CREATE_NO_WINDOW,
        )
        log("[服务] 已隐藏拉起托盘服务 pid=%d（%s）" % (p.pid, reason))
        return True
    except Exception:
        log("[服务] 拉起托盘服务失败：\n" + traceback.format_exc())
        return False


# ======================================================================
#  Windows 窗口枚举（单实例检测 / 置前）
# ======================================================================
def list_window_handles(title_part, exact=False):
    """标题匹配的可见顶层窗口句柄集合。

    exact=True 时必须完全相等：目录名就叫「日语字幕工具」，资源管理器窗口
    标题是「日语字幕工具 - 文件资源管理器」，包含匹配会误判。
    """
    try:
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


def _force_foreground(hwnd):
    """把窗口置前（SetForegroundWindow 受前台锁限制时用 AttachThreadInput 兜底）。"""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
    except Exception:
        return
    SW_SHOW = 5
    SW_RESTORE = 9
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_SHOWWINDOW = 0x0040
    try:
        # 只在最小化时才 SW_RESTORE；否则会把用户最大化的窗口缩回普通大小
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOW)
    except Exception:
        pass
    try:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE)
    except Exception:
        pass
    try:
        fg = user32.GetForegroundWindow()
        tid_fg = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        tid_cur = kernel32.GetCurrentThreadId()
        if tid_fg and tid_fg != tid_cur:
            user32.AttachThreadInput(tid_cur, tid_fg, True)
            try:
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(tid_cur, tid_fg, False)
        else:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
    try:
        user32.BringWindowToTop(hwnd)
    except Exception:
        pass


def _force_foreground_title():
    handles = list_window_handles(APP_TITLE, exact=True)
    for h in handles:
        _force_foreground(h)
    return bool(handles)


# ======================================================================
#  控制端口 127.0.0.1:8765（单实例 / 唤回窗口 / 退出）
# ======================================================================
def _show_window(reason=""):
    w = _WINDOW
    if w is None:
        log("[壳] /show 到达，但窗口尚未创建（启动中，稍后自动显示）")
        return False
    try:
        w.show()
    except Exception:
        log("[壳] window.show() 失败：\n" + traceback.format_exc())
    _force_foreground_title()
    log("[壳] 已显示窗口%s（t=%.2fs）"
        % (("，原因：" + reason) if reason else "", _t()))
    return True


def _quit_now(reason=""):
    global _QUITTING
    if _QUITTING:
        return
    _QUITTING = True
    log("[壳] 收到退出请求（%s），销毁窗口并退出进程" % reason)

    def _worker():
        time.sleep(0.15)
        w = _WINDOW
        if w is not None:
            try:
                w.destroy()
            except Exception:
                log("[壳] window.destroy() 失败：\n" + traceback.format_exc())
        # 兜底：正常路径下 webview.start() 会返回、进程自然结束；
        # 若窗口销毁卡住，4 秒后强制退出（隐藏状态下也必须能退）。
        time.sleep(4.0)
        log("[壳] 退出超时，强制结束进程")
        os._exit(0)

    threading.Thread(target=_worker, daemon=True).start()


class _ControlHandler(BaseHTTPRequestHandler):
    server_version = "SubtitleDeskShell/1.0"

    def log_message(self, fmt, *args):  # 覆盖掉默认 stderr 日志
        pass

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception:
            pass

    def _path(self):
        p = (self.path or "/").split("?")[0].rstrip("/").lower()
        return p or "/"

    def _handle(self, method):
        p = self._path()
        # 先回包再干活：调用方（exe 启动器 / 托盘菜单）不该等窗口操作
        if p == "/show":
            self._send(200, {"ok": True, "pid": os.getpid(), "pong": "show"})
            threading.Thread(target=_show_window,
                             args=("/control-%s" % method,), daemon=True).start()
        elif p == "/ping":
            self._send(200, {"ok": True, "app": "desktop_app", "pid": os.getpid(),
                             "service_ready": _SERVICE_READY,
                             "t": round(_t(), 3)})
        elif p == "/quit":
            self._send(200, {"ok": True, "pid": os.getpid(), "pong": "quit"})
            threading.Thread(target=_quit_now, args=("/control",), daemon=True).start()
        else:
            self._send(404, {"ok": False, "error": "not found: " + p})

    def _drain_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 0:
                self.rfile.read(min(n, 65536))
        except Exception:
            pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._drain_body()
        self._handle("POST")


def _start_control_server():
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", CONTROL_PORT), _ControlHandler)
    except OSError as e:
        log("[壳] 控制端口 %d 不可用：%s" % (CONTROL_PORT, e))
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _post_show(timeout=1.5):
    """请求已有窗口壳显示窗口；成功返回 True。"""
    r = _http_json("http://127.0.0.1:%d/show" % CONTROL_PORT,
                   method="POST", timeout=timeout)
    return bool(r and r.get("ok"))


# ======================================================================
#  加载页（窗口先显示它，秒开；服务就绪后换成真正的网页界面）
# ======================================================================
LOADING_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>日语字幕工具</title>
<style>
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body {
    display: flex; align-items: center; justify-content: center;
    background: #FEF7FF; color: #1D1B20;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    user-select: none; overflow: hidden;
  }
  .card {
    width: 420px; max-width: 84vw; padding: 36px 32px 30px;
    background: #FFFFFF; border-radius: 28px;
    box-shadow: 0 2px 6px rgba(0,0,0,.06), 0 12px 32px rgba(0,0,0,.10);
    display: flex; flex-direction: column; align-items: center; gap: 14px;
  }
  .logo {
    width: 64px; height: 64px; border-radius: 18px; background: #6750A4;
    display: flex; align-items: center; justify-content: center;
    color: #fff; font-size: 30px; font-weight: 600; letter-spacing: 1px;
    box-shadow: 0 4px 12px rgba(103,80,164,.35);
  }
  h1 { margin: 2px 0 0; font-size: 20px; font-weight: 600; letter-spacing: .5px; }
  #status { margin: 0; font-size: 14px; color: #49454F; min-height: 20px; text-align: center; }
  #spin {
    width: 34px; height: 34px; border-radius: 50%;
    border: 4px solid #E8DEF8; border-top-color: #6750A4;
    animation: spin .9s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  #detail {
    display: none; width: 100%; max-height: 120px; overflow: auto;
    padding: 10px 12px; border-radius: 12px; background: #F5EEFA;
    color: #6B5778; font: 12px/1.55 Consolas, "Microsoft YaHei UI", monospace;
    word-break: break-all; white-space: pre-wrap;
  }
  #retry {
    display: none; margin-top: 2px; padding: 10px 26px; border: 0;
    border-radius: 20px; background: #6750A4; color: #fff;
    font-size: 14px; font-weight: 500; cursor: pointer;
    box-shadow: 0 2px 8px rgba(103,80,164,.35);
  }
  #retry:hover { background: #7B65B8; }
  #retry:active { transform: scale(.97); }
  body.error #spin { display: none; }
  body.error #retry { display: inline-block; }
  body.error #detail { display: block; }
  .hint { color: #79747E; font-size: 12px; margin: 0; }
</style>
</head>
<body>
  <div class="card">
    <div class="logo">字</div>
    <h1>日语字幕工具</h1>
    <p id="status">正在启动窗口…</p>
    <div id="spin"></div>
    <div id="detail"></div>
    <button id="retry" onclick="window.__shellRetry && window.__shellRetry()">重试</button>
    <p class="hint" id="hint">后台服务就绪后会自动进入界面</p>
  </div>
  <script>
  window.__shellStatus = function (text, isError, detail) {
    try {
      var s = document.getElementById('status');
      if (s) s.textContent = text || '';
      document.body.classList.toggle('error', !!isError);
      var d = document.getElementById('detail');
      if (d) d.textContent = detail || '';
      var h = document.getElementById('hint');
      if (h) h.textContent = isError
        ? '后台服务（托盘版）没起来；点「重试」立即重试，也会每 3 秒自动重试'
        : '后台服务就绪后会自动进入界面';
    } catch (e) {}
  };
  window.__shellRetry = function () {
    try { window.pywebview.api.retry_now(); } catch (e) {}
  };
  </script>
</body>
</html>
"""


def _set_loading(text, error=False, detail=""):
    """更新加载页文案（页面就绪前调用会被跳过，避免白等）。"""
    global _UI_LOADED
    if _UI_LOADED:
        return False
    w = _WINDOW
    if w is None:
        return False
    try:
        ready = w.events._pywebviewready
        if not ready.is_set() and not ready.wait(3):
            return False
        script = "window.__shellStatus && window.__shellStatus(%s, %s, %s);" % (
            json.dumps(text), "true" if error else "false", json.dumps(detail))
        w.evaluate_js(script)
        return True
    except Exception as e:
        log("[壳] 更新加载页文案失败：%s" % e)
        return False


# ======================================================================
#  后台服务就绪 / 启动
# ======================================================================
def _ensure_service(max_wait=60.0, progress=False):
    """确保 8000 上的后台服务可用：没起就隐藏拉起托盘版，然后轮询。"""
    if _ping_service(2.0):
        return True, ""
    if not _port_listening():
        log("[服务] 8000 端口无监听 → 隐藏拉起托盘版 subtitle_tray.py")
        _spawn_tray("startup")
    deadline = time.time() + max_wait
    next_ui = time.time()
    while time.time() < deadline:
        if _QUITTING:
            return False, "窗口壳正在退出"
        if _ping_service(1.5):
            return True, ""
        if progress and time.time() >= next_ui:
            waited = int(max_wait - max(0.0, deadline - time.time()))
            _set_loading("正在启动后台服务…（已等待 %d 秒）" % waited)
            next_ui = time.time() + 2.0
        time.sleep(0.4)
    if _port_listening():
        return False, "8000 端口已在监听，但服务尚未响应（可能仍在加载）"
    return False, "无法启动后台服务：8000 端口没有监听"


def _load_service_ui():
    global _UI_LOADED, _SERVICE_READY
    w = _WINDOW
    if w is None:
        return False
    try:
        w.load_url(SERVICE_URL)
        _UI_LOADED = True
        _SERVICE_READY = True
        log("[壳] 已切换到后台界面 %s（t=%.2fs）" % (SERVICE_URL, _t()))
        return True
    except Exception:
        log("[壳] 加载后台界面失败：\n" + traceback.format_exc())
        return False


def _startup_worker():
    """窗口显示后的工作线程：确保服务 → 加载网页界面；失败则加载页重试。"""
    w = _WINDOW
    if w is None:
        return
    try:
        if w.events.shown.wait(15):
            log("[壳] 窗口已显示（进程启动 %.2fs）" % _t())
        else:
            log("[壳] 警告：窗口 15s 内未显示")
    except Exception:
        pass
    # 窗口出现后再预热悬浮窗能力探测（会 import tkinter/subtitle_overlay，
    # 放在窗口出现之后，不拖慢「双击 → 窗口可见」）
    threading.Thread(target=_overlay_probe_cached, daemon=True).start()
    attempt = 0
    while not _QUITTING:
        attempt += 1
        if attempt == 1:
            _set_loading("正在连接后台服务…")
            ok, why = _ensure_service(60.0, progress=True)
        else:
            ok, why = _ensure_service(20.0)
        if _QUITTING:
            return
        if ok:
            _set_loading("后台服务已就绪，正在打开界面…")
            if _load_service_ui():
                return
            why = "后台界面加载失败"
        _set_loading("后台服务未就绪，稍后自动重试", error=True, detail=why)
        log("[壳] 第 %d 次等待后台服务未成功：%s" % (attempt, why))
        _RETRY_EVENT.wait(3.0)
        _RETRY_EVENT.clear()


def _heartbeat_loop():
    """每 10s 探测 8000；连续 3 次失败且确认端口无监听 → 隐藏重启托盘服务。"""
    global _SERVICE_READY
    fails = 0
    while not _QUITTING:
        for _ in range(10):
            if _QUITTING:
                return
            time.sleep(1.0)
        if _ping_service(2.0):
            if not _SERVICE_READY:
                _SERVICE_READY = True
                log("[心跳] 后台服务已就绪")
            if fails:
                log("[心跳] 后台服务已恢复")
            fails = 0
            continue
        fails += 1
        log("[心跳] 后台服务无响应（连续 %d/3 次）" % fails)
        if fails >= 3:
            fails = 0
            if not _port_listening():
                log("[心跳] 确认 8000 端口无监听 → 隐藏重启托盘服务")
                _spawn_tray("heartbeat")
            else:
                log("[心跳] 8000 端口仍被监听，等待其自行恢复")


# ======================================================================
#  关闭窗口 = 隐藏（不退出；/quit 才真正退出）
# ======================================================================
def _on_closing(window):
    if _QUITTING:
        log("[壳] 关闭事件：退出流程中，允许关闭")
        return True
    log("[壳] 关闭事件：拦截并隐藏窗口（播放/后台服务继续）")
    try:
        # 窗口还没显示完就被关（极少见）时 hide() 会等 shown 事件最多 20s，
        # 那会卡住 UI 线程 —— 这种情况直接拒绝关闭即可，稍后窗口自己会显示。
        if window.events.shown.is_set():
            window.hide()
        else:
            log("[壳] 窗口尚未显示完成，忽略本次关闭请求")
    except Exception:
        log("[壳] 隐藏窗口失败：\n" + traceback.format_exc())
    return False


# ======================================================================
#  原生悬浮字幕窗（从 subtitle_desktop.py 迁移）
# ======================================================================
def _probe_overlay():
    """探测原生悬浮窗能不能用（Windows + tkinter + subtitle_overlay）。"""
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


_OVERLAY_AVAILABLE = None      # None = 尚未探测（惰性探测，见下）
_OVERLAY_PROBE_LOCK = threading.Lock()


def _overlay_probe_cached():
    """惰性探测原生悬浮窗能力。

    不在模块加载/启动关键路径上做：import tkinter + subtitle_overlay 会拖慢
    窗口出现。窗口显示后由 _startup_worker 起后台线程预热，前端调用时再补。
    """
    global _OVERLAY_AVAILABLE, _OVERLAY_ERR
    if _OVERLAY_AVAILABLE is not None:
        return _OVERLAY_AVAILABLE, _OVERLAY_ERR
    with _OVERLAY_PROBE_LOCK:
        if _OVERLAY_AVAILABLE is not None:
            return _OVERLAY_AVAILABLE, _OVERLAY_ERR
        ok, why = _probe_overlay()
        _OVERLAY_AVAILABLE, _OVERLAY_ERR = ok, why
        log("[悬浮窗] 原生悬浮窗能力探测：available=%s%s"
            % (ok, ("（" + why + "）") if why else ""))
        return _OVERLAY_AVAILABLE, _OVERLAY_ERR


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


def _close_overlay():
    global _OVERLAY
    ov = _OVERLAY
    _OVERLAY = None
    if ov is None:
        return
    try:
        ov.close()
    except Exception:
        pass


class DesktopApi:
    """暴露给前端 JS 的桌面能力（window.pywebview.api.xxx）。

    注意：这里**绝对不能**把 webview 的 Window 对象挂成 self 的属性 ——
    pywebview 会把 js_api 对象的公开属性一并暴露到页面，属性链递归会让进程
    卡死（旧 subtitle_desktop.py 的 PITFALLS 记录）。窗口引用放模块级 _WINDOW。
    """

    # ---------- 原生文件夹选择 ----------
    def pick_folder(self, start=""):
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
        try:
            path = (path or "").strip()
            if not path or not os.path.exists(path):
                return False
            if os.path.isdir(path):
                os.startfile(path)  # noqa: S606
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
            os.startfile(path)  # noqa: S606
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
            "native_overlay": _overlay_probe_cached()[0],
            "service_port": SERVICE_PORT,
            "control_port": CONTROL_PORT,
            "service_ready": _SERVICE_READY,
            "shell": "desktop_app",
        }

    # ---------- 加载页「重试」按钮 ----------
    def retry_now(self, *_a):
        _RETRY_EVENT.set()
        return {"ok": True}

    # ---------- 原生悬浮字幕窗 ----------
    def _overlay(self):
        """懒创建悬浮窗；失败返回 (None, 错误串)。

        必须加锁：pywebview 的桥接调用是并发的，未加锁会建出两个原生窗。
        """
        global _OVERLAY, _OVERLAY_ERR
        if _OVERLAY is not None:
            return _OVERLAY, ""
        avail, avail_err = _overlay_probe_cached()
        if not avail:
            return None, avail_err or "原生悬浮窗不可用"
        with _OVERLAY_LOCK:
            if _OVERLAY is not None:
                return _OVERLAY, ""
            try:
                import subtitle_overlay
                ov = subtitle_overlay.NativeSubtitleOverlay(
                    on_move=self._on_overlay_move)
                ov.start()
                p = _load_overlay_pos()
                if p:
                    ov.place(x=p[0], y=p[1])
                _OVERLAY = ov
                log("[悬浮窗] 原生悬浮窗已创建 hwnd=%s"
                    % ov.state.get("hwnd"))
                return ov, ""
            except Exception as e:
                _OVERLAY_ERR = "%s" % e
                _OVERLAY = None
                log("[悬浮窗] 创建失败：%s" % e)
                log(traceback.format_exc())
                return None, _OVERLAY_ERR

    def _on_overlay_move(self, pos):
        try:
            _save_overlay_pos(pos)
        except Exception:
            pass

    def overlay_available(self, *_a):
        avail, why = _overlay_probe_cached()
        return {"ok": True, "available": avail, "reason": why}

    def overlay_show(self, *_a):
        ov, err = self._overlay()
        if ov is None:
            return {"ok": False, "error": err}
        try:
            ov.show()
            return {"ok": True, "hwnd": ov.state.get("hwnd")}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_hide(self, *_a):
        if _OVERLAY is None:
            return {"ok": True, "noop": True}
        try:
            _OVERLAY.hide()
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_push(self, payload=None, *_a):
        ov, err = self._overlay()
        if ov is None:
            return {"ok": False, "error": err}
        try:
            ov.push(payload if isinstance(payload, dict) else None)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_set_style(self, style=None, *_a):
        ov, err = self._overlay()
        if ov is None:
            return {"ok": False, "error": err}
        try:
            ov.set_style(style if isinstance(style, dict) else {})
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_place(self, pos=None, x=None, y=None, *_a):
        ov, err = self._overlay()
        if ov is None:
            return {"ok": False, "error": err}
        try:
            ov.place(pos=pos, x=x, y=y)
            return {"ok": True}
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_info(self, *_a):
        if _OVERLAY is None:
            return {"ok": True, "created": False,
                    "available": _overlay_probe_cached()[0]}
        try:
            d = _OVERLAY.info()
            d["ok"] = True
            d["created"] = True
            return d
        except Exception as e:
            return {"ok": False, "error": "%s" % e}

    def overlay_close(self, *_a):
        global _OVERLAY
        if _OVERLAY is None:
            return {"ok": True, "noop": True}
        try:
            _OVERLAY.close()
        except Exception as e:
            log("[悬浮窗] 关闭时出错：%s" % e)
        _OVERLAY = None
        return {"ok": True}


# ======================================================================
#  主流程
# ======================================================================
def main():
    _rotate_log()
    log("=" * 60)
    log("[壳] 进程启动 pid=%d t=%.3fs python=%s"
        % (os.getpid(), _t(), sys.executable))

    # ① 已有窗口壳（控制端口）→ 发 /show 后退出。
    # 先用短超时 TCP 探测：本机对未监听端口的 connect 不返回 RST 而是静默
    # 挂到超时，直接 POST /show 会白等满 timeout，拖慢第一次双击的出窗时间。
    if _port_listening(CONTROL_PORT, 0.2):
        if _post_show(1.5):
            log("[壳] 已有窗口壳在运行，已发送 /show，本进程直接退出")
            return 0
        # 端口有人监听但 /show 不应答：可能是卡死的旧壳。先试着让它退，
        # 退不掉就按「已有实例」处理，绝不和它抢端口（Windows 的
        # SO_REUSEADDR 允许两个监听者同时 bind 同一端口，会随机分发请求）。
        log("[壳] 控制端口 %d 被占用但 /show 无响应，尝试 /quit" % CONTROL_PORT)
        _http_json("http://127.0.0.1:%d/quit" % CONTROL_PORT,
                   method="POST", timeout=1.5)
        for _ in range(10):
            if not _port_listening(CONTROL_PORT, 0.2):
                break
            time.sleep(0.25)
        if _port_listening(CONTROL_PORT, 0.2):
            log("[壳] 控制端口仍被占用，视为已有窗口壳，本进程退出")
            return 0
        log("[壳] 旧壳已退出，继续启动")

    # ② 同标题可见窗口（没有控制端口的旧壳 / 异常残留）→ 尽力唤出后退出
    if list_window_handles(APP_TITLE, exact=True):
        log("[壳] 发现同标题可见窗口，尝试唤出")
        _force_foreground_title()
        log("[壳] 已尝试置前已有窗口，本进程退出")
        return 0

    # ③ 控制端口
    srv = _start_control_server()
    if srv is None:
        _post_show(2.0)
        log("[壳] 控制端口被占用，视为已有窗口壳，本进程退出")
        return 0
    log("[壳] 控制端口已监听 127.0.0.1:%d（t=%.2fs）" % (CONTROL_PORT, _t()))

    threading.Thread(target=_heartbeat_loop, daemon=True).start()

    # ④ pywebview 窗口
    try:
        import webview
    except Exception:
        log("[错误] 无法导入 pywebview：\n" + traceback.format_exc())
        return 1

    api = DesktopApi()
    try:
        window = webview.create_window(
            APP_TITLE,
            html=LOADING_HTML,
            js_api=api,
            width=WINDOW_SIZE[0], height=WINDOW_SIZE[1],
            min_size=MIN_SIZE,
            resizable=True,
            text_select=True,
            background_color="#FEF7FF",
        )
    except Exception:
        log("[错误] 创建窗口失败：\n" + traceback.format_exc())
        return 1
    if window is None:
        log("[错误] create_window 返回 None（窗口初始化被取消）")
        return 1

    global _WINDOW
    _WINDOW = window
    window.events.closing += _on_closing
    log("[壳] 窗口对象已创建（title=%s，t=%.2fs）" % (APP_TITLE, _t()))
    threading.Thread(target=_startup_worker, daemon=True).start()

    try:
        # private_mode=False + storage_path：保留界面偏好与登录态
        webview.start(private_mode=False,
                      storage_path=os.path.join(DATA_DIR, "webview"))
    except Exception:
        log("[错误] webview.start 异常退出：\n" + traceback.format_exc())
    finally:
        _QUITTING = True
        _close_overlay()
        try:
            srv.shutdown()
        except Exception:
            pass
        log("[壳] 主循环结束，进程退出（存活 %.2fs）" % _t())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        log("[错误] 未捕获异常，程序即将退出：\n" + traceback.format_exc())
        raise
    finally:
        _close_overlay()
