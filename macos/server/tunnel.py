# -*- coding: utf-8 -*-
"""内网穿透：把本机的网页端通过 Cloudflare 快速隧道暴露到公网。

为什么选 Cloudflare 快速隧道（quick tunnel）：
  - 不需要注册账号、不需要买域名、不需要动路由器（不用公网 IP、不用端口映射）
  - 自带 HTTPS 证书，手机浏览器直接打开，不用装任何 App
  - 国内实测走香港节点（hkg10），延迟约 1 秒，可用

代价与对策：
  - 域名是随机的，每次重启隧道都会变 → 托盘信息窗口和设置页显示当前网址，可一键复制
  - **网址一暴露，任何人都能访问** → 鉴权由 subtitle_web.py 的访问密码负责，
    本模块只负责「把通道打通」。两者必须一起用。

本模块只依赖标准库，可被托盘宿主和网页后端共同引用。
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time

DATA_DIR = os.path.join(os.path.expanduser("~"), ".subtitle_tool")
STATE_FILE = os.path.join(DATA_DIR, "tunnel.json")

# 快速隧道分配的域名形如 https://xxx-yyy-zzz.trycloudflare.com
URL_RE = re.compile(r"https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com")

# 同一个进程里只管一个隧道
_LOCK = threading.RLock()
_PROC = None          # subprocess.Popen
_URL = ""
_STARTED = 0.0
_READER = None
_ERROR = ""
_STARTING = False     # 正在建立隧道（异步启动中，还没拿到域名）


def _log(msg):
    try:
        print("[tunnel] %s" % msg, flush=True)
    except Exception:
        pass


def _ensure_dir():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except Exception:
        pass


def find_cloudflared(base_dir=None):
    """按「项目 bin/ → 系统 PATH → 常见安装位置」的顺序找 cloudflared。"""
    cands = []
    if base_dir:
        cands.append(os.path.join(base_dir, "bin", "cloudflared.exe"))
        cands.append(os.path.join(base_dir, "bin", "cloudflared"))
    here = os.path.dirname(os.path.abspath(__file__))
    parent_dir = os.path.dirname(here)
    cands.append(os.path.join(parent_dir, "bin", "cloudflared"))
    cands.append(os.path.join(here, "bin", "cloudflared.exe"))
    cands.append(os.path.join(here, "bin", "cloudflared"))
    p = shutil.which("cloudflared")
    if p:
        cands.append(p)
    if os.name == "nt":
        cands.append(r"C:\Program Files (x86)\cloudflared\cloudflared.exe")
        cands.append(r"C:\Program Files\cloudflared\cloudflared.exe")
    else:
        cands.append("/opt/homebrew/bin/cloudflared")
        cands.append("/usr/local/bin/cloudflared")
        cands.append(os.path.expanduser("~/.local/bin/cloudflared"))
    for c in cands:
        try:
            if c and os.path.isfile(c):
                return c
        except Exception:
            continue
    return None


def available(base_dir=None):
    return find_cloudflared(base_dir) is not None


def _save_state():
    _ensure_dir()
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"url": _URL, "pid": _PROC.pid if _PROC else None,
                       "started": _STARTED, "error": _ERROR},
                      f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _read_output(proc):
    """cloudflared 把提示信息打在 stderr 上，逐行扫出隧道域名。"""
    global _URL, _ERROR
    try:
        for raw in iter(proc.stderr.readline, b""):
            try:
                line = raw.decode("utf-8", errors="replace").rstrip()
            except Exception:
                continue
            if not line:
                continue
            m = URL_RE.search(line)
            if m and not _URL:
                with _LOCK:
                    _URL = m.group(0)
                    _save_state()
                _log("隧道已建立: %s" % _URL)
            elif '"level":"error"' in line or " ERR " in line:
                txt = line.strip()
                # 只留最后一条错误，供状态查询显示；正常的重连日志不算错误
                if "Failed to initialize DNS local resolver" not in txt:
                    _ERROR = txt[-300:]
    except Exception:
        pass


def start(port=8000, base_dir=None, wait=90):
    """启动隧道并等到拿到公网域名。

    wait 默认 90 秒：cloudflared 上次被强杀后，这次启动会先跑一遍网络自检
    （precheck，实测 20~40 秒），之后才建隧道。等太短会误判成「被墙」。

    ⚠️ 等待循环**必须在锁外**：读日志的线程要拿同一把锁才能把域名写进 _URL，
    要是主线程持锁干等，两边就互相卡死，永远等不到域名（踩过）。
    """
    global _PROC, _URL, _STARTED, _READER, _ERROR
    with _LOCK:
        if _PROC is not None and _PROC.poll() is None and _URL:
            return {"ok": True, "url": _URL, "error": ""}
        exe = find_cloudflared(base_dir)
        if not exe:
            return {"ok": False, "url": "", "error": "找不到 cloudflared，请先下载到 bin/ 目录"}

        _URL = ""
        _ERROR = ""
        _STARTED = time.time()
        # --no-autoupdate：避免它自己换版本后重启失败
        # --url 指向 127.0.0.1，隧道只暴露网页端本身，不会把整个机器开出去
        cmd = [exe, "tunnel", "--url", "http://127.0.0.1:%d" % int(port),
               "--no-autoupdate"]
        try:
            popen_kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE}
            if os.name == "nt":
                # 不弹黑窗口
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            _PROC = subprocess.Popen(cmd, **popen_kw)
        except Exception as e:
            _PROC = None
            return {"ok": False, "url": "", "error": "启动失败: %s" % e}

        _READER = threading.Thread(target=_read_output, args=(_PROC,), daemon=True)
        _READER.start()
        _save_state()

    # ---- 以下全程不持锁，只短促地看一眼共享状态 ----
    deadline = time.time() + max(5, wait)
    while time.time() < deadline:
        with _LOCK:
            if _URL:
                return {"ok": True, "url": _URL, "error": ""}
            proc = _PROC
            err = _ERROR
        if proc is None or proc.poll() is not None:
            return {"ok": False, "url": "",
                    "error": err or "进程已退出（退出码 %s）" % (proc.returncode if proc else "?")}
        time.sleep(0.3)
    with _LOCK:
        err = _ERROR
    return {"ok": False, "url": "", "error": err or "等待域名超时（网络被墙或不通）"}


def start_async(port=8000, base_dir=None, wait=90):
    """异步开隧道：立刻返回，调用方轮询 status() 等域名。

    为什么要异步：建隧道可能要几十秒，同步等会把 HTTP 请求挂住
    （前端超时、托盘界面假死）。改成「点了就返回，然后轮询」体感好得多。
    """
    global _STARTING
    with _LOCK:
        if _PROC is not None and _PROC.poll() is None:
            return {"ok": True, "starting": True, "url": _URL}
        if _STARTING:
            return {"ok": True, "starting": True}
        _STARTING = True

    def run():
        global _STARTING
        try:
            start(port=port, base_dir=base_dir, wait=wait)
        except Exception as e:
            _log("启动线程异常: %s" % e)
        finally:
            with _LOCK:
                _STARTING = False

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "starting": True}


def stop():
    global _PROC, _URL, _ERROR
    with _LOCK:
        p = _PROC
        _PROC = None
        _URL = ""
        _ERROR = ""
        _save_state()
    if p is None:
        return {"ok": True}
    try:
        if p.poll() is None:
            p.terminate()
            for _ in range(20):
                if p.poll() is not None:
                    break
                time.sleep(0.15)
            if p.poll() is None:
                p.kill()
    except Exception:
        pass
    return {"ok": True}


def status():
    """当前隧道状态。放在同一个进程里调用才有意义（可看到 pid/url）。"""
    with _LOCK:
        alive = _PROC is not None and _PROC.poll() is None
        running = bool(alive and _URL)
        return {
            "available": available(),
            "running": running,
            "starting": bool((alive or _STARTING) and not _URL),
            "url": _URL if alive else "",
            "pid": _PROC.pid if alive else None,
            "uptime": (time.time() - _STARTED) if (alive and _STARTED) else 0,
            "error": _ERROR,
        }


def external_status():
    """跨进程读状态：只认「落盘的文件 + pid 是否还活着」。

    托盘宿主和网页后端可能是同一个进程，也可能各自独立，
    所以不能只看内存变量 —— 和托盘锁一个思路（PITFALLS 59）。
    """
    st = status()
    if st["running"] or st["starting"]:
        return st
    try:
        if not os.path.exists(STATE_FILE):
            return st
        d = json.load(open(STATE_FILE, encoding="utf-8")) or {}
        pid = d.get("pid")
        url = d.get("url") or ""
        alive = _pid_alive(pid) if pid else False
        if alive and url:
            st.update({"running": True, "url": url, "pid": pid,
                       "uptime": max(0.0, time.time() - float(d.get("started") or 0))})
        elif not alive:
            st["error"] = d.get("error") or st.get("error") or ""
        return st
    except Exception:
        return st


def _pid_alive(pid):
    """和 subtitle_tray.pid_alive 同逻辑：OpenProcess 只看句柄是否还在。"""
    if not pid:
        return False
    try:
        pid = int(pid)
    except Exception:
        return False
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            try:
                code = wintypes.DWORD()
                if k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return code.value == 259   # STILL_ACTIVE
                return True
            finally:
                k32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def kill_stale(base_dir=None):
    """清掉上次没退干净的 cloudflared（否则会残留多条隧道）。

    **只在确实有残留进程时才动手**：taskkill 属于强杀，
    会让 cloudflared 在下次启动时先跑一遍 20~40 秒的网络自检（precheck），
    白白变慢。正常 stop() 走的是 terminate，不会留这个尾巴。
    """
    if os.name != "nt":
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq cloudflared.exe", "/NH"],
                           capture_output=True, timeout=10, creationflags=flags)
        out = (r.stdout or b"").decode("gbk", errors="replace").lower()
        if "cloudflared" not in out:
            return                    # 没有残留，什么都不做
    except Exception:
        pass
    try:
        subprocess.run(["taskkill", "/IM", "cloudflared.exe", "/F"],
                       capture_output=True, timeout=10, creationflags=flags)
        time.sleep(0.5)
    except Exception:
        pass


if __name__ == "__main__":
    import sys
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    port = int(os.environ.get("PORT", "8000"))
    if cmd == "find":
        print(find_cloudflared(os.path.dirname(os.path.abspath(__file__))) or "未找到")
    elif cmd == "start":
        print(json.dumps(start(port), ensure_ascii=False))
    elif cmd == "stop":
        print(json.dumps(stop(), ensure_ascii=False))
    else:
        print(json.dumps(external_status(), ensure_ascii=False, indent=2))
