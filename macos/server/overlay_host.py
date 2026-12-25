# -*- coding: utf-8 -*-
"""服务端悬浮窗宿主（Windows / macOS 原生独立置顶字幕窗桥接）。

- macOS：由原生 Swift/AppKit 桌面壳（`日语字幕工具.app`）启动本地悬浮窗服务，
  通过环境变量 `SUBTITLE_MAC_OVERLAY_URL`（如 `http://127.0.0.1:18756`）通信。
  网页版 / Safari / Chrome 只要访问本机后端，也能通过 `/api/overlay/*` 驱动同一个原生 NSPanel 置顶窗。
- Windows：保留原有 `subtitle_overlay.NativeSubtitleOverlay` 逻辑。
"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.request

_IS_WIN = sys.platform == "win32"
_IS_MAC = sys.platform == "darwin"

_LOCK = threading.Lock()
_OVERLAY = None
_ERR = ""
_AVAILABLE = None

_POS_FILE = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "overlay_pos.json")
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _mac_url():
    return (os.environ.get("SUBTITLE_MAC_OVERLAY_URL") or "").strip().rstrip("/")


def _mac_call(path, payload=None, timeout=1.5):
    base = _mac_url()
    if not base:
        return {"ok": False, "error": "macOS 原生悬浮窗服务未启动"}
    url = base + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=("POST" if payload is not None else "GET"))
    try:
        with _DIRECT_OPENER.open(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def probe():
    """探测本机能不能开原生悬浮窗，返回 (ok, reason)。"""
    global _AVAILABLE, _ERR
    if _IS_MAC:
        base = _mac_url()
        if not base:
            return (False, "请通过 macOS 桌面端「日语字幕工具.app」启动以启用系统级悬浮字幕")
        r = _mac_call("/status", timeout=1.0)
        if r.get("ok"):
            return (True, "")
        return (False, r.get("error") or "无法连接 macOS 悬浮窗服务")
    if _AVAILABLE is not None:
        return (_AVAILABLE, _ERR)
    if not _IS_WIN:
        _AVAILABLE, _ERR = False, "当前平台不支持原生悬浮窗"
        return (_AVAILABLE, _ERR)
    try:
        import tkinter  # noqa: F401
    except Exception as e:
        _AVAILABLE, _ERR = False, "缺少 tkinter：%s" % e
        return (_AVAILABLE, _ERR)
    try:
        import subtitle_overlay  # noqa: F401
    except Exception as e:
        _AVAILABLE, _ERR = False, "导入 subtitle_overlay 失败：%s" % e
        return (_AVAILABLE, _ERR)
    _AVAILABLE, _ERR = True, ""
    return (_AVAILABLE, _ERR)


def _get():
    global _OVERLAY, _ERR
    ok, why = probe()
    if not ok:
        return (None, why)
    if _OVERLAY is not None:
        return (_OVERLAY, "")
    with _LOCK:
        if _OVERLAY is not None:
            return (_OVERLAY, "")
        try:
            import subtitle_overlay
            ov = subtitle_overlay.NativeSubtitleOverlay(on_move=_save_pos_from_host)
            ov.start()
            try:
                _restore_pos(ov)
            except Exception:
                pass
            _OVERLAY = ov
            return (_OVERLAY, "")
        except Exception as e:
            _ERR = "%s" % e
            _OVERLAY = None
            return (None, _ERR)


def _restore_pos(ov):
    try:
        if os.path.isfile(_POS_FILE):
            with open(_POS_FILE, "r", encoding="utf-8") as f:
                d = json.load(f)
            x, y = int(d.get("x")), int(d.get("y"))
            ov.place(x=x, y=y)
            return (x, y)
    except Exception:
        pass
    return None


def _save_pos_from_host(pos):
    try:
        x, y = int(pos[0]), int(pos[1])
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        tmp = os.path.join(tempfile.gettempdir(), "ov_pos_%d.json" % os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"x": x, "y": y}, f)
        try:
            os.replace(tmp, _POS_FILE)
        except Exception:
            with open(_POS_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": x, "y": y}, f)
    except Exception:
        pass


def status():
    if _IS_MAC:
        ok, why = probe()
        if not ok:
            return {"ok": True, "available": False, "reason": why, "created": False, "visible": False}
        st = _mac_call("/status", timeout=1.0)
        return {
            "ok": True,
            "available": True,
            "reason": "",
            "created": True,
            "visible": bool(st.get("visible")),
            "width": st.get("width"),
            "height": st.get("height"),
            "x": st.get("x"),
            "y": st.get("y"),
            "platform": "darwin",
        }
    ok, why = probe()
    created = _OVERLAY is not None
    info = {}
    if created:
        try:
            info = dict(_OVERLAY.info() or {})
        except Exception:
            info = {}
    return {
        "ok": True,
        "available": bool(ok),
        "reason": "" if ok else why,
        "created": created,
        "visible": bool(info.get("visible")),
        "hwnd": info.get("hwnd"),
    }


def show():
    if _IS_MAC:
        return _mac_call("/show", {})
    ov, err = _get()
    if ov is None:
        return {"ok": False, "error": err}
    try:
        ov.show()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % e}


def hide():
    if _IS_MAC:
        return _mac_call("/hide", {})
    if _OVERLAY is None:
        return {"ok": True, "created": False}
    try:
        _OVERLAY.hide()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % e}


def push(payload):
    if _IS_MAC:
        return _mac_call("/push", {"line": payload or {}})
    if payload is None and _OVERLAY is None:
        return {"ok": True, "created": False}
    ov, err = _get()
    if ov is None:
        return {"ok": False, "error": err}
    try:
        ov.push(payload or {})
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % e}


def style(style_dict):
    if _IS_MAC:
        return _mac_call("/style", {"style": style_dict or {}})
    if not style_dict and _OVERLAY is None:
        return {"ok": True}
    ov, err = _get()
    if ov is None:
        return {"ok": False, "error": err}
    try:
        ov.set_style(style_dict or {})
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % e}


def place(pos=None, x=None, y=None):
    if _IS_MAC:
        body = {}
        if x is not None and y is not None:
            body["x"] = int(x)
            body["y"] = int(y)
        if pos:
            body["pos"] = pos
        return _mac_call("/place", body)
    ov, err = _get()
    if ov is None:
        return {"ok": False, "error": err}
    try:
        if x is not None and y is not None:
            ov.place(x=int(x), y=int(y))
        else:
            ov.place(pos=pos)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % e}


def close():
    if _IS_MAC:
        return _mac_call("/hide", {})
    global _OVERLAY
    ov = _OVERLAY
    _OVERLAY = None
    if ov is None:
        return {"ok": True}
    try:
        ov.close()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % e}


def start_keepalive_tick():
    return None
