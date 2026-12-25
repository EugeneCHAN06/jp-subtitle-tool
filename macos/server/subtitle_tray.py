# -*- coding: utf-8 -*-
"""日语字幕工具 · 局域网网页端（托盘宿主 + 开机自启）

把「网页版」做成一个常驻在任务栏通知区的小程序：

  * **开机自启**：写 HKCU\\...\\Run 注册表项，登录后自动跑起来（不需要管理员）
  * **托盘图标**：任务栏「显示隐藏的图标」里能找到它；双击 = 打开信息窗口
  * **信息窗口**：登录用户 / 系统中已运行多久 / 服务运行时长 / 访问网址
    / 连上来的设备（IP、设备类型、请求数、最近活动）/ 一键翻译进度
  * **服务同进程**：用 werkzeug make_server 在本进程里跑（host=0.0.0.0，局域网可访问），
    退出托盘 = 停止服务。端口已被别的进程占着时，自动退化为「只监控不启服务」。
  * 托盘菜单：打开桌面窗口 / 打开信息窗口 / 浏览器打开 / 复制网址 / 开机自启开关 / 退出
   （「打开桌面窗口」= 项目 dist\日语字幕工具.exe 那个 pywebview 窗口壳；
    窗口壳是**独立进程**，通过本机控制端口 8765 的 /show、/quit 与本程序协作）

用法（推荐用 pythonw，避免多一个控制台窗口）：
  pythonw subtitle_tray.py                常驻运行
  python  subtitle_tray.py --install      注册开机自启并立即启动
  python  subtitle_tray.py --uninstall    取消开机自启
  python  subtitle_tray.py --status       查看自启/端口/服务状态后退出
  python  subtitle_tray.py --port 8080    指定端口（默认 8000）
"""
import argparse
import io
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request


def _setup_stdout():
    """输出被管道/重定向捕获时改用 UTF-8，避免 --status 等中文输出乱码。

    pythonw 下 sys.stdout 是 None（启动时已换成日志文件/内存流），这里先跳过，
    不会被影响。
    """
    try:
        if sys.stdout is not None and not sys.stdout.isatty():
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if sys.stderr is not None and not sys.stderr.isatty():
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


_setup_stdout()

# ---- 本机请求一律绕过代理（见 http_json 的说明）----
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _no_proxy_loopback():
    """补上回环地址的 NO_PROXY（没配置过才补），给其它库 / 子进程兜底。"""
    want = ["127.0.0.1", "localhost", "::1"]
    for name in ("NO_PROXY", "no_proxy"):
        parts = [x.strip() for x in (os.environ.get(name) or "").split(",") if x.strip()]
        low = {p.lower() for p in parts}
        add = [w for w in want if w.lower() not in low]
        if add:
            os.environ[name] = ",".join(parts + add)


_no_proxy_loopback()

# ---- 必须最先处理：pythonw 下 sys.stdout/stderr 是 None，任何 print 都会炸 ----
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.path.expanduser("~"), ".subtitle_tool")
os.makedirs(DATA_DIR, exist_ok=True)

_LOG_FILE = None
if sys.stdout is None or sys.stderr is None:
    try:
        _LOG_FILE = open(os.path.join(DATA_DIR, "tray.log"), "a", encoding="utf-8", errors="replace")
    except Exception:
        _LOG_FILE = io.StringIO()
    if sys.stdout is None:
        sys.stdout = _LOG_FILE
    if sys.stderr is None:
        sys.stderr = _LOG_FILE

sys.path.insert(0, BASE_DIR)

APP_NAME = "日语字幕工具 · 局域网网页端"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "JapaneseSubtitleWebTray"
LOCK_FILE = os.path.join(DATA_DIR, "tray.lock")
DEFAULT_PORT = 8000

try:
    import tkinter as tk
    from tkinter import font as tkfont
except Exception:
    tk = None


# ======================================================================
#  小工具
# ======================================================================
def tray_log(msg):
    try:
        print("[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)
    except Exception:
        pass


def fmt_dur(sec):
    sec = max(0, int(sec))
    d, sec = divmod(sec, 86400)
    h, sec = divmod(sec, 3600)
    m, s = divmod(sec, 60)
    if d:
        return "%d 天 %d 小时 %d 分" % (d, h, m)
    if h:
        return "%d 小时 %d 分" % (h, m)
    if m:
        return "%d 分 %d 秒" % (m, s)
    return "%d 秒" % s


def fmt_clock(ts):
    try:
        return time.strftime("%m-%d %H:%M:%S", time.localtime(ts))
    except Exception:
        return "-"


def fmt_eta(sec):
    """剩余时间：比 fmt_dur 简短，只保留最大的两个单位（「1 小时 12 分」）。"""
    sec = max(0, int(sec))
    d, sec = divmod(sec, 86400)
    h, sec = divmod(sec, 3600)
    m, s = divmod(sec, 60)
    if d:
        return "%d 天 %d 小时" % (d, h)
    if h:
        return "%d 小时 %d 分" % (h, m)
    if m:
        return "%d 分" % m
    return "%d 秒" % s


def fmt_bytes(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%.0f %s" % (n, unit)) if unit in ("B", "KB") else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "-"


# 日志行里夹杂的路径很长，窗口宽度有限：掐头留尾，文件名才看得见
def short_path(text, keep=64):
    text = (text or "").strip()
    if len(text) <= keep:
        return text
    return "…" + text[-(keep - 1):]


_LAN_CACHE = {"ip": "", "ts": 0.0}


def lan_ip():
    """局域网 IP：连一下外网地址拿本机出口 IP（UDP connect 不会真发数据）。

    结果缓存 10 秒 —— 窗口每秒刷一次，没必要每次都开 socket。
    """
    now = time.time()
    if _LAN_CACHE["ip"] and now - _LAN_CACHE["ts"] < 10:
        return _LAN_CACHE["ip"]
    ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            ip = "127.0.0.1"
    _LAN_CACHE.update(ip=ip, ts=now)
    return ip


def login_user():
    """当前 Windows 登录用户 + 计算机名。"""
    user = os.environ.get("USERNAME") or ""
    if not user:
        try:
            import getpass
            user = getpass.getuser()
        except Exception:
            user = "未知"
    domain = os.environ.get("USERDOMAIN") or ""
    return (("%s\\%s" % (domain, user)) if domain else user), (socket.gethostname() or "未知")


def system_uptime():
    """系统开机至今（秒）。任务管理器里的「正常运行时间」同一个数。"""
    try:
        import ctypes
        return ctypes.windll.kernel32.GetTickCount64() / 1000.0
    except Exception:
        return 0.0


def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid == os.getpid():
        return True
    try:
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        k = ctypes.windll.kernel32
        h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259      # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    except Exception:
        return False


def port_free(port, host="0.0.0.0"):
    """端口是否空闲。

    注意**不要**用 SO_REUSEADDR 探测：Windows 上它允许重复绑定，
    两个进程会同时"成功"绑同一个端口，请求被随机分发（见 PITFALLS 33）。
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def http_json(path, timeout=3, method="GET", payload=None):
    """调本机后端接口。payload 给 dict 时按 JSON 发。

    ⚠️ 必须用**绕过代理**的 opener：环境里有 `HTTP_PROXY` 时（Clash / V2Ray /
    系统代理都会设），`urllib.request.urlopen` 会把发往 `127.0.0.1` 的请求
    也丢进代理，全部失败 —— 托盘信息窗会显示「服务未响应」、进度全空，
    而后端其实跑得好好的（2026-09-17 定位）。
    `ProxyHandler({})` 是显式直连，不受 env / 注册表代理影响。
    """
    try:
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            "http://127.0.0.1:%d%s" % (STATE["port"], path),
            data=data, headers=headers, method=method)
        with _LOCAL_OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


# ======================================================================
#  桌面窗口壳（dist\日语字幕工具.exe / desktop_app.py，控制端口 8765）
# ======================================================================
# 架构：本托盘程序继续做**后台常驻服务**（8000 + 开机自启，不要动）；
# 桌面 exe 只是「窗口客户端」，由窗口壳 desktop_app.py 用 pywebview 显示
# 同一个网页界面。窗口壳与托盘是两个进程，靠本机控制端口 8765 协作：
#   POST /show → 显示并置前已有窗口（没有窗口时窗口壳自己会拉起）
#   POST /quit → 让窗口壳退出（「完全退出」时先收掉它，避免留下空窗口）
# 这些函数**永不抛异常**，失败只写日志 —— 托盘菜单不能因为桌面窗口坏了就失灵。
DESKTOP_CONTROL_PORT = 8765
DESKTOP_EXE_NAME = "日语字幕工具.exe"
DESKTOP_APP_SCRIPT = os.path.join(BASE_DIR, "desktop_app.py")
# 探测 8765 一律用短超时：本机对「127.0.0.1 上没在监听的端口」的连接是被
# 静默丢弃的（不立刻回 RST），超时给大了会让托盘菜单白白卡 1~2 秒。
DESKTOP_PROBE_TIMEOUT = 0.5


def desktop_ctl(path, timeout=2.0, method="GET", payload=None):
    """调桌面窗口壳的控制端口（8765）。失败返回 None（不抛异常）。

    与 http_json 一样必须用绕过代理的 opener：环境里的 HTTP_PROXY 会把发往
    127.0.0.1 的请求也丢进代理，导致明明窗口开着也显示「没响应」。
    """
    try:
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            "http://127.0.0.1:%d%s" % (DESKTOP_CONTROL_PORT, path),
            data=data, headers=headers, method=method)
        with _LOCAL_OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def desktop_app_running():
    """桌面窗口壳是否在运行（8765 能响应）。"""
    d = desktop_ctl("/ping", timeout=DESKTOP_PROBE_TIMEOUT)
    return bool(d and d.get("ok"))


def _desktop_exe_candidates():
    """桌面 exe 可能的位置：先项目 dist（构建产物），再桌面（安装后）。"""
    out = [os.path.join(BASE_DIR, "dist", DESKTOP_EXE_NAME)]
    try:
        home = os.path.expanduser("~")
    except Exception:
        home = ""
    if home:
        out.append(os.path.join(home, "Desktop", DESKTOP_EXE_NAME))
        out.append(os.path.join(home, "桌面", DESKTOP_EXE_NAME))
    return out


def _find_pythonw():
    """优先 pythonw（无控制台窗口）；找不到就用当前解释器。"""
    exe = sys.executable or ""
    try:
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(pyw):
            return pyw
    except Exception:
        pass
    return exe


def open_desktop_window():
    """托盘菜单「打开桌面窗口」：已开窗口 → /show；没开 → 启动 exe（或 pythonw 跑壳）。

    先用短超时探一下 8765：窗口壳在跑就 POST /show（毫秒级返回）；不在跑就
    立刻启动 exe，不干等超时（本机对已关闭端口的连接是静默丢弃的，见
    DESKTOP_PROBE_TIMEOUT 的说明）。
    单实例由窗口壳自己保证（已有实例时它会发 /show 后立即退出），所以这里
    不必精确判断「窗口开没开」：先探测，探不到就直接启动。
    """
    if desktop_ctl("/ping", timeout=DESKTOP_PROBE_TIMEOUT) is not None:
        d = desktop_ctl("/show", timeout=1.5, method="POST", payload={})
        if d and d.get("ok"):
            tray_log("桌面窗口已在运行，已请求显示并置前")
            return True

    for exe in _desktop_exe_candidates():
        if not os.path.isfile(exe):
            continue
        try:
            subprocess.Popen([exe], cwd=BASE_DIR, close_fds=True)
            tray_log("已启动桌面窗口：%s" % exe)
            return True
        except Exception as e:
            tray_log("启动桌面窗口失败（%s）：%s；改用 pythonw 后备" % (exe, e))

    if not os.path.isfile(DESKTOP_APP_SCRIPT):
        tray_log("打不开桌面窗口：找不到 %s，也没找到 %s"
                 % (DESKTOP_EXE_NAME, DESKTOP_APP_SCRIPT))
        return False
    pyw = _find_pythonw()
    try:
        subprocess.Popen([pyw, DESKTOP_APP_SCRIPT], cwd=BASE_DIR, close_fds=True)
        tray_log("已用 pythonw 启动桌面窗口壳：%s" % pyw)
        return True
    except Exception as e:
        tray_log("启动桌面窗口壳失败：%s" % e)
        return False


def close_desktop_window(timeout=5.0):
    """让桌面窗口壳退出：先 POST /quit（2 s 超时），再用 psutil 兜底杀进程。

    只在托盘「完全退出」时调用。顺序很重要：先通知，再等它自己体面退出；
    等不到才强杀命令行含 desktop_app.py 的 pythonw —— 只针对窗口壳，
    不会误伤后台服务（subtitle_tray.py）进程。
    返回 True 表示确认窗口壳已不在运行。
    """
    if desktop_ctl("/ping", timeout=DESKTOP_PROBE_TIMEOUT) is not None:
        d = desktop_ctl("/quit", timeout=2.0, method="POST", payload={})
        if d and d.get("ok"):
            tray_log("已通知桌面窗口壳退出")
        deadline = time.time() + max(0.5, timeout)
        while time.time() < deadline:
            if desktop_ctl("/ping", timeout=0.4) is None:
                return True
            time.sleep(0.2)

    # /quit 发不出去、或发了没反应 → 强杀兜底（只杀窗口壳，不碰服务进程）
    killed = 0
    try:
        import psutil
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                info = proc.info or {}
                name = (info.get("name") or "").lower()
                cmd = " ".join(info.get("cmdline") or [])
                if name == "pythonw.exe" and "desktop_app.py" in cmd:
                    proc.kill()
                    killed += 1
                    tray_log("已强制结束桌面窗口壳 pid=%s" % info.get("pid"))
            except Exception:
                continue
    except Exception as e:
        tray_log("psutil 兜底结束窗口壳失败（忽略）：%s" % e)
    if killed:
        time.sleep(0.4)
    gone = desktop_ctl("/ping", timeout=0.4) is None
    if not gone:
        tray_log("警告：桌面窗口壳似乎仍在运行（8765 仍有响应）")
    return gone


# ======================================================================
#  开机自启（注册表 HKCU\...\Run）
# ======================================================================
def autostart_command():
    """自启要执行的命令行：优先 pythonw（无控制台窗口）。"""
    exe = sys.executable
    try:
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(pyw):
            exe = pyw
    except Exception:
        pass
    return '"%s" "%s" --port %d' % (exe, os.path.abspath(__file__), STATE["port"])


def is_autostart():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            val, _ = winreg.QueryValueEx(k, RUN_VALUE)
            return bool(val)
    except Exception:
        return False


def set_autostart(on):
    """开/关开机自启。返回 (是否成功, 说明)。"""
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if on:
                cmd = autostart_command()
                winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, cmd)
                return True, cmd
            try:
                winreg.DeleteValue(k, RUN_VALUE)
            except FileNotFoundError:
                pass
            return True, ""
    except Exception as e:
        return False, str(e)


# ======================================================================
#  单实例锁
# ======================================================================
def read_lock():
    try:
        with open(LOCK_FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def take_lock():
    """已有存活的托盘实例就返回 False。"""
    d = read_lock()
    pid = d.get("pid")
    if pid and pid_alive(pid):
        return False
    try:
        with open(LOCK_FILE, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "started": time.time()}, f)
    except Exception:
        pass
    return True


def drop_lock():
    try:
        d = read_lock()
        if d.get("pid") == os.getpid():
            os.remove(LOCK_FILE)
    except Exception:
        pass


# ======================================================================
#  服务
# ======================================================================
STATE = {
    "port": DEFAULT_PORT,
    "server": None,
    "own_server": False,      # 服务是否由本进程提供
    "started": time.time(),   # 本进程（= 服务）启动时间
    "error": "",
}


def start_server(port):
    """在本进程里起网页版服务（host 0.0.0.0 → 局域网可访问）。"""
    try:
        from werkzeug.serving import make_server
        import subtitle_web
    except Exception as e:
        STATE["error"] = "导入后端失败：%s" % e
        tray_log("导入后端失败: %s\n%s" % (e, traceback.format_exc()))
        return False
    try:
        server = make_server("0.0.0.0", port, subtitle_web.app, threaded=True)
    except Exception as e:
        STATE["error"] = "启动服务失败：%s" % e
        tray_log(STATE["error"])
        return False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    STATE["server"] = server
    STATE["own_server"] = True
    STATE["started"] = time.time()
    tray_log("服务已启动: http://0.0.0.0:%d" % port)
    return True


def stop_server():
    srv = STATE.get("server")
    if srv is not None:
        try:
            srv.shutdown()
        except Exception:
            pass
    STATE["server"] = None


# ======================================================================
#  托盘图标
# ======================================================================
def tray_image(size=64):
    """画一个「紫色圆角方块 + 两条字幕条」的图标（不依赖外部图片文件）。"""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([1, 1, size - 2, size - 2], radius=int(size * 0.24),
                        fill=(103, 80, 164, 255))
    d.rounded_rectangle([int(size * .18), int(size * .32), int(size * .82), int(size * .45)],
                        radius=int(size * .06), fill=(255, 255, 255, 255))
    d.rounded_rectangle([int(size * .18), int(size * .55), int(size * .64), int(size * .68)],
                        radius=int(size * .06), fill=(255, 255, 255, 215))
    return img


# ======================================================================
#  信息窗口（Tkinter）
# ======================================================================
BG = "#FEF7FF"
CARD = "#FFFFFF"
FG = "#1D1B20"
SUB = "#49454F"
ACCENT = "#6750A4"
OKC = "#1B6B3A"
WARNC = "#B3261E"

_ui_queue = queue.Queue()


def ui_call(fn):
    """从托盘线程把操作丢回 Tk 主线程（Tkinter 非线程安全）。"""
    _ui_queue.put(fn)


class InfoWindow:
    def __init__(self, root, icon):
        self.root = root
        self.icon = icon
        self.row_widgets = {}
        self.btn_remote = None          # _refresh_remote 会用到，必须先占位
        root.title(APP_NAME)
        root.geometry("620x740")
        root.minsize(580, 660)
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.hide)

        self.f_title = tkfont.Font(family="Microsoft YaHei UI", size=15, weight="bold")
        self.f_head = tkfont.Font(family="Microsoft YaHei UI", size=10, weight="bold")
        self.f_body = tkfont.Font(family="Microsoft YaHei UI", size=10)
        self.f_mono = tkfont.Font(family="Consolas", size=10)
        self.f_small = tkfont.Font(family="Microsoft YaHei UI", size=9)

        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=18, pady=(16, 4))
        tk.Label(head, text="日语字幕工具 · 局域网网页端", bg=BG, fg=FG,
                 font=self.f_title).pack(anchor="w")
        self.lb_status = tk.Label(head, text="", bg=BG, fg=OKC, font=self.f_body)
        self.lb_status.pack(anchor="w", pady=(2, 0))

        self.body = tk.Frame(root, bg=BG)
        self.body.pack(fill="both", expand=True, padx=14, pady=(6, 4))

        self._card("这台电脑", [
            ("登录用户", "user"), ("计算机名", "host"),
            ("系统已运行", "uptime"), ("系统时间", "clock"),
        ])
        self._card("服务", [
            ("运行状态", "svc"), ("服务已运行", "svc_up"),
            ("监听端口", "port"), ("开机自启", "auto"),
        ])
        addr = self._card("访问网址（局域网内其它设备也能用这个地址）", [
            ("本机", "url_local"), ("局域网", "url_lan"), ("公网", "url_wan"),
        ])
        tk.Label(addr, text="双击下面的地址可以直接在浏览器打开；公网地址需要访问密码",
                 bg=CARD, fg=SUB, font=self.f_small, anchor="w").pack(fill="x", pady=(6, 0))

        rem = self._card("外网访问（出门在外用手机连回家）", [
            ("状态", "rem_state"), ("访问密码", "rem_pw"), ("Tailscale", "rem_ts"),
        ])
        tk.Label(rem, text="双击密码可复制；公网地址每次重启隧道都会变，出门前看一眼",
                 bg=CARD, fg=SUB, font=self.f_small, anchor="w").pack(fill="x", pady=(6, 0))

        self._build_progress()

        self._visit_head = tk.Label(self.body, text="连上来的设备", bg=BG, fg=ACCENT,
                                    font=self.f_head, anchor="w")
        self._visit_head.pack(fill="x", padx=4, pady=(10, 2))
        self.visit_box = tk.Text(self.body, height=6, bg=CARD, fg=FG, relief="flat",
                                 font=self.f_mono, padx=10, pady=8, wrap="none",
                                 highlightthickness=1, highlightbackground="#E7E0EC")
        self.visit_box.pack(fill="both", expand=True, padx=4)
        self.visit_box.configure(state="disabled")

        btns = tk.Frame(root, bg=BG)
        btns.pack(fill="x", padx=16, pady=(6, 2))
        self._button(btns, "在浏览器打开", self.open_browser, primary=True)
        self._button(btns, "复制局域网网址", self.copy_url)
        self._button(btns, "刷新", self.refresh_now)
        self._button(btns, "隐藏窗口", self.hide)

        btns2 = tk.Frame(root, bg=BG)
        btns2.pack(fill="x", padx=16, pady=(0, 14))
        self.btn_remote = self._button(btns2, "开启外网访问", self.toggle_remote)
        self._button(btns2, "复制公网网址", self.copy_wan)
        self._button(btns2, "复制访问密码", self.copy_pw)
        self._button(btns2, "重设密码", self.rotate_pw)

        self._tick()

    # ---- 布局小工具 ----
    def _card(self, title, rows):
        tk.Label(self.body, text=title, bg=BG, fg=ACCENT, font=self.f_head,
                 anchor="w").pack(fill="x", padx=4, pady=(10, 2))
        card = tk.Frame(self.body, bg=CARD, highlightthickness=1, highlightbackground="#E7E0EC")
        card.pack(fill="x", padx=4)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=12, pady=8)
        for label, key in rows:
            r = tk.Frame(inner, bg=CARD)
            r.pack(fill="x", pady=2)
            tk.Label(r, text=label, bg=CARD, fg=SUB, font=self.f_body, width=10,
                     anchor="w").pack(side="left")
            lb = tk.Label(r, text="-", bg=CARD, fg=FG,
                          font=self.f_mono if (key.startswith("url") or key.endswith("_pw")) else self.f_body,
                          anchor="w")
            lb.pack(side="left", fill="x", expand=True)
            if key.startswith("url"):
                lb.bind("<Double-Button-1>", lambda e, u=lb: self.open_url(u.cget("text")))
            elif key.endswith("_pw"):
                lb.bind("<Double-Button-1>", lambda e, u=lb: self._copy(u.cget("text"), "访问密码"))
            self.row_widgets[key] = lb
        return inner

    def _button(self, parent, text, cmd, primary=False):
        b = tk.Button(parent, text=text, command=cmd,
                      bg=ACCENT if primary else "#EADDFF",
                      fg="#FFFFFF" if primary else "#21005D",
                      activebackground="#7F67BE" if primary else "#D0BCFF",
                      relief="flat", font=self.f_body, padx=12, pady=5, cursor="hand2",
                      borderwidth=0)
        b.pack(side="left", padx=3)
        return b

    def _set(self, key, text, color=None):
        w = self.row_widgets.get(key)
        if w is not None:
            w.configure(text=text)
            if color:
                w.configure(fg=color)

    # ---- 刷新 ----
    def refresh_now(self):
        self._refresh(force=True)

    def _tick(self):
        try:
            self._refresh()
        except Exception:
            tray_log("刷新信息窗口出错: %s" % traceback.format_exc())
        self.root.after(1000, self._tick)

    def _refresh(self, force=False):
        now = time.time()
        user, host = login_user()
        self._set("user", user)
        self._set("host", host)
        self._set("uptime", fmt_dur(system_uptime()) + "（开机至今）")
        self._set("clock", time.strftime("%Y-%m-%d %H:%M:%S"))

        if STATE["own_server"]:
            self._set("svc", "运行中（本窗口提供）", OKC)
        elif STATE["error"]:
            self._set("svc", "未启动：" + STATE["error"], WARNC)
        else:
            self._set("svc", "由其它进程提供（本窗口只做监控）", OKC)
        self._set("svc_up", fmt_dur(now - STATE["started"]))
        self._set("port", "%d（0.0.0.0，局域网可访问）" % STATE["port"])
        auto = is_autostart()
        self._set("auto", "已开启（登录后自动运行）" if auto else "未开启", OKC if auto else SUB)

        self._set("url_local", "http://127.0.0.1:%d" % STATE["port"])
        self._set("url_lan", "http://%s:%d" % (lan_ip(), STATE["port"]))
        self._refresh_remote(force)

        self.lb_status.configure(
            text=("服务运行中 · 局域网内可用  http://%s:%d" % (lan_ip(), STATE["port"]))
            if not STATE["error"] else ("服务未启动 · %s" % STATE["error"]),
            fg=OKC if not STATE["error"] else WARNC)

        if not force and now - self._last_visits < 5:
            return
        self._last_visits = now
        self._refresh_visits()
        self._refresh_oneshot()

    _last_visits = 0.0

    def _refresh_visits(self):
        d = http_json("/api/visits")
        lines = []
        if d and d.get("items"):
            for it in d["items"][:12]:
                lines.append("%-16s %-12s 请求 %-5d 最近 %s" % (
                    it.get("ip", "?"), it.get("device", "未知"), it.get("count", 0),
                    fmt_clock(it.get("last", 0))))
        else:
            lines.append("（暂无记录 —— 还没人打开过网页）")
        self.visit_box.configure(state="normal")
        self.visit_box.delete("1.0", "end")
        self.visit_box.insert("1.0", "\n".join(lines))
        self.visit_box.configure(state="disabled")

    def _refresh_oneshot(self):
        """刷新翻译进度卡片。

        接口每 5 秒问一次（窗口 tick 是 1 秒，但翻译进度变化没那么快），
        「已运行多久」那部分用本地时钟每秒重算，不用等接口回来。

        注意：拉取失败必须把缓存**置空**再返回错误，不能沿用上一次的数据 ——
        服务崩了之后如果一直显示旧的「进行中」，用户会以为还在跑（这是个真坑）。
        """
        now = time.time()
        if self._os_cache is None or now - self._last_oneshot >= 5:
            fresh = http_json("/api/oneshot/status", timeout=8)
            self._last_oneshot = now
            if fresh is None:
                self._os_cache = None
                self._set_progress_idle("状态未知（服务未响应）", WARNC)
                return
            self._os_cache = fresh
        d = self._os_cache
        if not d:
            self._set_progress_idle("状态未知（服务未响应）", WARNC)
            return

        phase = d.get("phase") or "idle"
        running = bool(d.get("running"))
        total = int(d.get("job_total") or d.get("total") or 0)
        done = int(d.get("progress") or 0)

        if running and phase == "title":
            tot = int(d.get("total_works") or 0)
            self.bar_label.configure(text="正在翻译作品标题…")
            self._set_pct(0.0, "")
            self.lb_prog_cur.configure(text=short_path(d.get("note") or ""), fg=ACCENT)
            self._prog_meta("总有 %d 部作品，标题翻完才开始正式处理音频" % tot)
            self._set_state("进行中", OKC)
            self._render_logs(d)
            return

        if running and phase in ("collect", "run"):
            pct = (done / float(total)) if total else 0.0
            self.bar_label.configure(text="已完成 %d / %d 个音频" % (done, total))
            self._set_pct(pct, "%.1f%%" % (pct * 100))
            cur = (d.get("current") or "").strip()
            self.lb_prog_cur.configure(
                text=("正在处理：" + short_path(cur, 56)) if cur else "正在准备…",
                fg=FG)
            self._prog_meta(self._run_meta(d, done, total))
            self._set_state("进行中", OKC)
            self._render_logs(d)
            return

        # 非运行状态：把最后一次的结果如实显示出来，别退回一片空白
        ph = {"done": "已完成", "stopped": "已停止", "error": "出错", "idle": "未开始"}
        label = ph.get(phase, phase or "未开始")
        color = OKC if phase == "done" else (WARNC if phase == "error" else SUB)
        if phase == "done" and total:
            self.bar_label.configure(text="已完成 %d / %d 个音频" % (done, total))
            self._set_pct(1.0 if done >= total else (done / float(total)), "100%")
        else:
            self.bar_label.configure(text="翻译任务：" + label)
            self._set_pct(0.0, "")
        note = (d.get("note") or d.get("error") or "").strip()
        self.lb_prog_cur.configure(text=short_path(note), fg=color if phase == "error" else SUB)
        fin = d.get("finished") or 0
        self._prog_meta(("结束于 %s" % fmt_clock(fin)) if fin else "点网页版「翻译」页的一键翻译开始")
        self._set_state(label, color)
        # 任务结束后日志留着（用户可能想回看最后做了什么），只有从没跑过才收起
        self._render_logs(d, show=bool(total or d.get("started")))

    # 缓存：接口 5 秒一问，状态行与日志共用
    _last_oneshot = 0.0
    _os_cache = None

    def _run_meta(self, d, done, total):
        """运行中：并发位 / 队列 / 速度 / 剩余时间 / 起止时刻。"""
        parts = []
        job_started = d.get("created") or d.get("started") or 0
        if job_started and done:
            el = max(1.0, time.time() - job_started)
            speed = done / (el / 3600.0)          # 个/小时
            parts.append("约 %.1f 个/小时" % speed)
            left = total - done
            if left > 0 and speed > 0:
                parts.append("预计还需 %s" % fmt_eta(left / speed * 3600.0))
        if not d.get("queued"):
            parts.append("同时运行 %d/%d 个任务" % (int(d.get("active") or 0),
                                                int(d.get("max_concurrent") or 0)))
        if d.get("total_works"):
            todo = sum(1 for w in (d.get("works") or [])
                       if (w.get("done") or 0) < (w.get("count") or 0))
            parts.append("剩 %d 部作品没跑完" % todo)
        if job_started:
            parts.append("已运行 %s" % fmt_eta(time.time() - job_started))
        return " · ".join(parts)

    def _set_state(self, text, color):
        self.lb_prog_state.configure(text=text, fg=color)

    def _set_pct(self, pct, label):
        pct = max(0.0, min(1.0, float(pct or 0.0)))
        self.bar_pct.configure(text=label or "")
        self._draw_bar(pct)

    def _prog_meta(self, text):
        self.lb_prog_meta.configure(text=text or "")

    def _set_progress_idle(self, text, color):
        self.bar_label.configure(text="翻译进度：—")
        self._set_pct(0.0, "")
        self.lb_prog_cur.configure(text=text, fg=color)
        self._prog_meta("")
        self._set_state("—", color)
        self._show_logs(False)

    def _render_logs(self, d, show=True):
        """日志尾：只显示最近 8 行，内容没变就不动控件（减少闪烁）。"""
        self._show_logs(show)
        if not show:
            return
        raw = d.get("logs") or []
        lines = [short_path(l, 92) for l in raw[-8:]]
        if lines == self._log_lines:
            return
        self._log_lines = lines
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.insert("1.0", "\n".join(lines) if lines else "（暂无日志）")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # ---- 翻译进度 ----
    def _build_progress(self):
        """一键翻译的进度卡片：进度条 + 计数 + 当前文件 + 阶段 + 剩余时间 + 日志尾。

        刷新频率 1 秒（窗口每秒 tick 一次），后端接口是纯内存读，够轻。
        """
        head = tk.Frame(self.body, bg=BG)
        head.pack(fill="x", padx=4, pady=(12, 2))
        tk.Label(head, text="翻译进度", bg=BG, fg=ACCENT,
                 font=self.f_head, anchor="w").pack(side="left")
        self.lb_prog_state = tk.Label(head, text="", bg=BG, fg=SUB,
                                     font=self.f_small, anchor="e")
        self.lb_prog_state.pack(side="right")

        card = tk.Frame(self.body, bg=CARD, highlightthickness=1, highlightbackground="#E7E0EC")
        card.pack(fill="x", padx=4)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=12, pady=8)

        # 进度条：外层当轨道，内层是已完成部分，靠 place 控制宽度比例
        row_bar = tk.Frame(inner, bg=CARD)
        row_bar.pack(fill="x")
        self.bar_label = tk.Label(row_bar, text="—", bg=CARD, fg=FG,
                                  font=self.f_body, anchor="w")
        self.bar_label.pack(side="left")
        self.bar_pct = tk.Label(row_bar, text="", bg=CARD, fg=ACCENT,
                                font=self.f_mono, anchor="e")
        self.bar_pct.pack(side="right")

        self.track = tk.Frame(inner, bg="#E7E0EC", height=10)
        self.track.pack(fill="x", pady=(5, 0))
        self.track.pack_propagate(False)
        self.fillbar = tk.Frame(self.track, bg=ACCENT)
        self.fillbar.place(x=0, y=0, relwidth=0.0, relheight=1.0)
        self.track.bind("<Configure>", lambda e: self._draw_bar(self._last_pct))

        self.lb_prog_cur = tk.Label(inner, text="", bg=CARD, fg=FG, font=self.f_body,
                                    anchor="w", justify="left", wraplength=520)
        self.lb_prog_cur.pack(fill="x", pady=(7, 0))
        self.lb_prog_meta = tk.Label(inner, text="", bg=CARD, fg=SUB, font=self.f_small,
                                     anchor="w", justify="left", wraplength=520)
        self.lb_prog_meta.pack(fill="x", pady=(2, 0))

        # 日志尾：只在有任务时 pack 出来，避免窗口平时被日志占满
        self.log_head = tk.Label(self.body, text="最近日志（实时）", bg=BG, fg=ACCENT,
                                 font=self.f_head, anchor="w")
        self.log_box = tk.Text(self.body, height=8, bg="#F7F2FA", fg=SUB, relief="flat",
                               font=self.f_small, padx=10, pady=8, wrap="none",
                               highlightthickness=1, highlightbackground="#E7E0EC")
        self.log_box.configure(state="disabled")
        self._log_packed = False
        self._log_lines = []

    def _show_logs(self, on):
        """按需显示/隐藏日志框（没有任务时不占地方）。"""
        if on == self._log_packed:
            return
        self._log_packed = on
        if on:
            self.log_head.pack(fill="x", padx=4, pady=(12, 2), before=self._visit_head)
            self.log_box.pack(fill="both", expand=True, padx=4, before=self._visit_head)
        else:
            self.log_head.pack_forget()
            self.log_box.pack_forget()
        try:
            self.root.geometry("")     # 让窗口按内容重新算高度
        except Exception:
            pass

    _last_pct = 0.0

    def _draw_bar(self, pct):
        """按百分比摆放内层色条。

        窗口还没真正显示时 winfo_width() 返回 1，这时退回 relwidth（纯比例），
        等 <Configure> 触发时会再调一次，届时才换成精确像素宽度。
        """
        pct = max(0.0, min(1.0, float(pct or 0.0)))
        self._last_pct = pct
        try:
            w = self.track.winfo_width()
            if w <= 1:
                self.fillbar.place_configure(x=0, y=0, width="", relwidth=pct, relheight=1.0)
                return
            self.fillbar.place_configure(x=0, y=0, width=int(w * pct), relwidth="", relheight=1.0)
        except Exception:
            pass

    def bar_pixels(self):
        """当前色条实际宽度（像素）。测试用；窗口未映射时返回 relwidth 折算值。"""
        try:
            info = self.fillbar.place_info()
            if info.get("width"):
                return int(info["width"])
            w = self.track.winfo_width()
            if w > 1:
                return int(w * float(info.get("relwidth") or 0))
        except Exception:
            pass
        return 0

    # ---- 外网访问 ----
    _last_remote = 0.0
    _remote = None

    def _refresh_remote(self, force=False):
        """刷新外网访问那几张卡片。

        节流 3 秒：后端查 Tailscale 状态要起子进程，每秒问一次会拖慢界面。
        """
        now = time.time()
        if force or self._remote is None or now - self._last_remote >= 3:
            self._remote = http_json("/api/remote/status") or {}
            self._last_remote = now
        d = self._remote or {}
        if not d:
            self._set("url_wan", "状态未知", SUB)
            self._set("rem_state", "状态未知（服务未响应）", SUB)
            return
        if d.get("running"):
            self._set("url_wan", d.get("url") or "", OKC)
            self._set("rem_state", "已开启 · 已运行 %s" % fmt_dur(d.get("uptime") or 0), OKC)
            if self.btn_remote is not None:
                self.btn_remote.configure(text="关闭外网访问")
        elif d.get("starting"):
            self._set("url_wan", "正在建立隧道…", SUB)
            self._set("rem_state", "正在启动…", SUB)
            if self.btn_remote is not None:
                self.btn_remote.configure(text="正在启动…")
        else:
            err = (d.get("error") or "").strip()
            self._set("url_wan", "未开启", SUB)
            self._set("rem_state", ("已关闭 · " + err[-36:]) if err else "已关闭", SUB)
            if self.btn_remote is not None:
                self.btn_remote.configure(text="开启外网访问")
        self._set("rem_pw", d.get("password") or "（仅本机显示）")
        ts = d.get("tailscale") or {}
        if ts.get("ip"):
            self._set("rem_ts", "%s（%s）" % (ts["ip"], ts.get("name") or "已登录"), OKC)
        elif ts.get("installed"):
            self._set("rem_ts", "已安装，未登录", SUB)
        else:
            self._set("rem_ts", "未安装（可选，装了可免密码）", SUB)

    def _copy(self, text, what="内容"):
        text = (text or "").strip()
        if not text or text.startswith("（"):
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.lb_status.configure(text="已复制%s：%s" % (what, text), fg=ACCENT)
        except Exception:
            pass

    def copy_wan(self):
        self._copy((self._remote or {}).get("url"), "公网网址")

    def copy_pw(self):
        self._copy((self._remote or {}).get("password"), "访问密码")

    def toggle_remote(self):
        """开/关内网穿透。建隧道要好几秒，必须丢到后台线程，否则界面假死。"""
        if (self._remote or {}).get("running"):
            self.lb_status.configure(text="正在关闭外网访问…", fg=ACCENT)
            if self.btn_remote is not None:
                self.btn_remote.configure(text="正在关闭…")
            threading.Thread(target=self._remote_call,
                             args=("/api/remote/stop", "外网访问已关闭", 20),
                             daemon=True).start()
        else:
            self.lb_status.configure(text="正在建立隧道，请稍候…", fg=ACCENT)
            if self.btn_remote is not None:
                self.btn_remote.configure(text="正在启动…")
            threading.Thread(target=self._remote_start_watch, daemon=True).start()

    def _remote_start_watch(self):
        """异步建隧道 + 轮询等域名。

        后端是异步点火（建隧道可能要几十秒，首次 cloudflared 还要先做网络自检），
        所以这里必须自己轮询，不能请求完就宣布成功。
        """
        r = http_json("/api/remote/start", timeout=40, method="POST", payload={})
        if not (r and r.get("ok")):
            msg = "开启失败：%s" % ((r or {}).get("error") or "服务无响应")
            ui_call(lambda m=msg: (self.lb_status.configure(text=m, fg=WARNC),
                                   self._refresh(force=True)))
            return
        ui_call(lambda: self.lb_status.configure(text="正在建立隧道…", fg=ACCENT))
        for _ in range(70):                     # 最多等 140 秒
            time.sleep(2)
            st = http_json("/api/remote/status", timeout=6) or {}
            if st.get("running"):
                url = st.get("url") or ""
                ui_call(lambda u=url: (self.lb_status.configure(
                    text="外网访问已开启：" + u, fg=OKC), self._refresh(force=True)))
                return
            if not st.get("starting"):
                msg = "建隧道失败：%s" % (st.get("error") or "未知原因")
                ui_call(lambda m=msg: (self.lb_status.configure(text=m, fg=WARNC),
                                       self._refresh(force=True)))
                return
        ui_call(lambda: (self.lb_status.configure(text="隧道仍未就绪，稍后再看", fg=WARNC),
                         self._refresh(force=True)))

    def _remote_call(self, path, okmsg, timeout):
        r = http_json(path, timeout=timeout, method="POST", payload={})
        def done():
            if r and r.get("ok"):
                txt = okmsg
                if r.get("url"):
                    txt += "：" + r["url"]
                self.lb_status.configure(text=txt, fg=OKC)
            else:
                self.lb_status.configure(
                    text="操作失败：%s" % ((r or {}).get("error") or "服务无响应"), fg=WARNC)
            self._last_remote = 0.0          # 强制下次刷新拿最新状态
            self._refresh(force=True)
        ui_call(done)

    def rotate_pw(self):
        r = http_json("/api/auth/rotate", timeout=10, method="POST", payload={})
        if r and r.get("ok"):
            self._last_remote = 0.0
            self._copy(r.get("password"), "新密码")
            self.lb_status.configure(
                text="已换新密码：%s（旧的登录已失效）" % r.get("password"), fg=OKC)
        else:
            self.lb_status.configure(text="换密码失败", fg=WARNC)

    # ---- 动作 ----
    def open_url(self, url):
        if url and url.startswith("http"):
            import webbrowser
            webbrowser.open(url)

    def open_browser(self):
        self.open_url("http://127.0.0.1:%d/" % STATE["port"])

    def copy_url(self):
        url = "http://%s:%d" % (lan_ip(), STATE["port"])
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.lb_status.configure(text="已复制：%s" % url, fg=ACCENT)
        except Exception:
            pass

    def show(self):
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
            self.root.after(400, lambda: self.root.attributes("-topmost", False))
        except Exception:
            pass
        self._refresh(force=True)

    def hide(self):
        self.root.withdraw()


# ======================================================================
#  主流程
# ======================================================================
def build_menu(icon, win):
    def item(text, action, **kw):
        return __import__("pystray").MenuItem(text, action, **kw)

    def on_desktop(ic, it):
        # 启动/显示桌面窗口可能耗几百毫秒（要起 exe），不能卡住托盘菜单线程
        threading.Thread(target=open_desktop_window, daemon=True,
                         name="open-desktop").start()

    def on_open(ic, it):
        ui_call(win.show)

    def on_browser(ic, it):
        win.open_browser()

    def on_copy(ic, it):
        ui_call(win.copy_url)

    def on_copy_wan(ic, it):
        ui_call(win.copy_wan)

    def on_toggle_remote(ic, it):
        ui_call(win.toggle_remote)

    def on_toggle_auto(ic, it):
        ok, info = set_autostart(not is_autostart())
        ui_call(lambda: win.lb_status.configure(
            text=("已开启开机自启" if is_autostart() else "已关闭开机自启") if ok
                 else ("设置失败：" + info),
            fg=ACCENT if ok else WARNC))
        ui_call(lambda: win._refresh(force=True))

    def on_quit(ic, it):
        tray_log("用户从托盘退出")
        # 桌面窗口壳是独立进程：退出托盘（= 停止 8000 服务）之前先把它收掉，
        # 否则会留下一个连不上后台的窗口。先 POST /quit，再用 psutil 兜底强杀。
        try:
            close_desktop_window()
        except Exception as e:
            tray_log("关闭桌面窗口壳出错（忽略）：%s" % e)
        try:
            # 悬浮窗是独立顶层窗，主程序退出后它会留在屏幕上 —— 必须显式收掉。
            # 不关的话用户会看到一个关不掉的字幕条（只能靠杀掉 pythonw 进程）。
            try:
                import subtitle_web
                if getattr(subtitle_web, "overlay_host", None):
                    subtitle_web.overlay_host.close()
            except Exception as e:
                tray_log("收悬浮窗出错（忽略）：%s" % e)
            stop_server()
        finally:
            drop_lock()
            ic.stop()
            ui_call(win.root.destroy)

    pystray = __import__("pystray")
    return pystray.Menu(
        item("打开桌面窗口", on_desktop),
        item("打开信息窗口", on_open, default=True),
        item("在浏览器打开", on_browser),
        item("复制局域网网址", on_copy),
        item("复制公网网址", on_copy_wan,
             enabled=lambda it: bool((win._remote or {}).get("url"))),
        pystray.Menu.SEPARATOR,
        item("外网访问（出门在外也能连）", on_toggle_remote,
             checked=lambda it: bool((win._remote or {}).get("running"))),
        item("开机自启（登录后自动运行）", on_toggle_auto,
             checked=lambda it: is_autostart()),
        pystray.Menu.SEPARATOR,
        item("退出（同时停止服务）", on_quit),
    )


def main():
    ap = argparse.ArgumentParser(description="日语字幕工具 · 局域网网页端托盘宿主")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--install", action="store_true", help="注册开机自启")
    ap.add_argument("--uninstall", action="store_true", help="取消开机自启")
    ap.add_argument("--status", action="store_true", help="只看状态，不启动")
    ap.add_argument("--no-serve", action="store_true", help="只监控，不自己起服务")
    args = ap.parse_args()

    STATE["port"] = args.port
    lan_ip()          # 预热缓存，窗口第一次刷新就有值

    if args.install:
        ok, info = set_autostart(True)
        print("开机自启：%s" % ("已开启" if ok else "失败 - " + info))
        if ok:
            print("  自启命令: %s" % info)
        return 0 if ok else 1

    if args.uninstall:
        ok, info = set_autostart(False)
        print("开机自启：%s" % ("已关闭" if ok else "失败 - " + info))
        return 0 if ok else 1

    if args.status:
        print("端口 %d: %s" % (args.port, "空闲" if port_free(args.port) else "已被占用"))
        print("开机自启: %s" % ("已开启" if is_autostart() else "未开启"))
        d = read_lock()
        print("托盘实例: %s" % ("运行中 (pid %s)" % d.get("pid") if (d.get("pid") and pid_alive(d.get("pid")))
                              else "未运行"))
        print("桌面窗口: %s" % ("运行中（控制端口 %d 有响应）" % DESKTOP_CONTROL_PORT
                              if desktop_app_running() else "未运行"))
        return 0

    # ---- 单实例 ----
    if not take_lock():
        tray_log("已有托盘实例在运行，本次退出")
        if tk is not None and not sys.stdout.isatty():
            try:
                r = tk.Tk(); r.withdraw()
                from tkinter import messagebox
                messagebox.showinfo(APP_NAME, "网页端已经在运行了。\n请在任务栏右下角「显示隐藏的图标」里找到它。")
                r.destroy()
            except Exception:
                pass
        return 0

    # ---- 服务 ----
    if args.no_serve:
        tray_log("按参数要求：只监控，不启动服务")
    elif port_free(args.port):
        start_server(args.port)
    else:
        # 端口被占：可能用户双击了 start_subtitle_web.bat，也可能桌面版在跑。
        # 这时不再抢端口，退化成纯监控面板。
        d = http_json("/api/ping")
        if d and d.get("ok"):
            STATE["own_server"] = False
            STATE["started"] = time.time()
            tray_log("端口 %d 已有本工具的服务在跑，本程序只做监控" % args.port)
        else:
            STATE["error"] = "端口 %d 被别的程序占用" % args.port
            tray_log(STATE["error"])

    # ---- 托盘 + 窗口 ----
    if tk is None:
        tray_log("没有 tkinter，无法显示信息窗口；服务将保持运行（Ctrl+C 退出）")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            stop_server(); drop_lock()
        return 0

    try:
        import pystray
    except Exception as e:
        tray_log("pystray 不可用（%s）；服务保持运行，关掉本进程即停止" % e)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            stop_server(); drop_lock()
        return 0

    root = tk.Tk()
    win = InfoWindow(root, None)
    root.withdraw()          # 默认只留托盘图标，点开才显示窗口

    def auto_tunnel():
        """设置里开了「开机自动开启」→ 服务就绪后自动把隧道开起来。

        异步跑：建隧道要几十秒，不能挡住托盘和窗口的启动。
        """
        time.sleep(4)
        d = http_json("/api/settings", timeout=10) or {}
        if not (d.get("settings") or {}).get("auto_tunnel"):
            return
        cur = http_json("/api/remote/status", timeout=10) or {}
        if cur.get("running") or cur.get("starting"):
            return
        tray_log("设置里开了「开机自动开启外网访问」，正在建立隧道…")
        win._remote_start_watch()

    threading.Thread(target=auto_tunnel, daemon=True).start()

    icon = pystray.Icon("subtitle_web", tray_image(), APP_NAME, menu=build_menu(None, win))
    win.icon = icon
    icon.run_detached()      # 托盘在后台线程跑

    def pump():
        """把托盘线程的操作排到 Tk 主线程执行。"""
        while True:
            try:
                fn = _ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                tray_log("UI 回调出错: %s" % traceback.format_exc())
        root.after(120, pump)

    def on_close():
        stop_server()
        drop_lock()
        try:
            icon.stop()
        except Exception:
            pass
        root.destroy()

    root.after(120, pump)
    tray_log("托盘已就绪（pid %d，端口 %d）" % (os.getpid(), args.port))
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        on_close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        tray_log("致命错误: %s" % traceback.format_exc())
        sys.exit(1)
