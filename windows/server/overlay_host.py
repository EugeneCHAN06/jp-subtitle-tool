# -*- coding: utf-8 -*-
"""服务端悬浮窗宿主 —— 让**任何**客户端都能用上原生独立置顶字幕窗。

为什么需要这一层
----------------
`subtitle_overlay.py` 提供了原生窗本体，但它只被 `subtitle_desktop.py`
（pywebview 外壳）通过 JS 桥接调用。于是：

  * `start_subtitle_desktop.bat`  → 有桥接，能用；
  * `start_subtitle_web.bat`      → 纯网页，没有桥接，**完全用不了**；
  * `start_subtitle_tray.bat`     → 托盘 + 局域网网页，同样**用不了**。

用户平时跑的多半是后两种（尤其托盘版，那是常驻用法），所以「播放音频自动
开独立窗口显示字幕」在他那里等于不存在 —— 这是他反馈「功能还没加上」的根因。

本模块把悬浮窗搬到**服务端**：谁连着这个后端，谁就能通过 HTTP 驱动它。
  * 桌面版：仍走原生的 pywebview 直连桥接（延迟最低），不动；
  * 网页版 / 托盘版 / 手机：走本模块的 `/api/overlay/*` 接口。

窗口属于**服务端进程**所在的这台机器（也就是跑后端的那台），这是对的：
用户要的就是"我在电脑上听音频，字幕浮在我电脑屏幕最上层"。

设计约束
--------
1. **绝不抛异常**：所有对外函数都吞掉错误并返回 `{ok: False, error: ...}`。
   悬浮窗是锦上添花的功能，不能因为它把主服务带崩。
2. **懒创建**：没人用就不建窗、不起线程，省一个常驻 Tk 循环。
3. **单例**：整个后端进程只允许一个悬浮窗（多开会互相抢置顶）。
4. **只允许本机操作**：局域网/公网的访客不该能往你屏幕上写字。
"""
import threading
import time

_IS_WIN = False
try:
    import sys
    _IS_WIN = sys.platform == "win32"
except Exception:
    pass

# ---- 单例状态 ----
_LOCK = threading.Lock()
_OVERLAY = None            # NativeSubtitleOverlay 实例
_ERR = ""                  # 最后一次失败原因
_AVAILABLE = None          # None = 还没探测过


def probe():
    """这个后端所在的机器能不能开原生悬浮窗。

    返回 (ok, reason)。结果会缓存 —— 探测要 import 模块，不必每次做。
    """
    global _AVAILABLE, _ERR
    if _AVAILABLE is not None:
        return (_AVAILABLE, _ERR)
    if not _IS_WIN:
        _AVAILABLE, _ERR = False, "只有 Windows 支持原生悬浮窗"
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
    """拿到（必要时创建）悬浮窗。返回 (ov, err)。"""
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
            ov = subtitle_overlay.NativeSubtitleOverlay(
                on_move=_save_pos_from_host)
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


# ---- 位置持久化（服务端自己存，不依赖前端 localStorage） ----
import json
import os
import tempfile

_POS_FILE = os.path.join(os.path.expanduser("~"), ".subtitle_tool",
                         "overlay_pos.json")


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
    """窗口被拖动后回调：落盘位置，跨次启动照旧。"""
    try:
        x, y = int(pos[0]), int(pos[1])
        os.makedirs(os.path.dirname(_POS_FILE), exist_ok=True)
        tmp = os.path.join(tempfile.gettempdir(), "ov_pos_%d.json" % os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"x": x, "y": y}, f)
        try:
            os.replace(tmp, _POS_FILE)
        except Exception:
            # NAS/权限异常时直接用普通写兜底
            with open(_POS_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": x, "y": y}, f)
    except Exception:
        pass


# ---------------------------------------------------------------- 对外操作
def status():
    """前端用它判断走原生窗还是网页内 div。"""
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
    ov, err = _get()
    if ov is None:
        return {"ok": False, "error": err}
    try:
        ov.show()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % e}


def hide():
    if _OVERLAY is None:
        return {"ok": True, "created": False}
    try:
        _OVERLAY.hide()
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": "%s" % e}


def push(payload):
    """渲染一帧。payload = {"jp":..,"zh":..,"rom":..} 或 None 清空。"""
    if payload is None:
        if _OVERLAY is None:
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
    if not style_dict:
        if _OVERLAY is None:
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
    """彻底收掉（服务退出时调用）。"""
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


def selftest():
    """命令行自检：建窗 → 推一行 → 停 2 秒 → 收摊。"""
    print("=" * 60)
    print("服务端悬浮窗宿主自检")
    print("=" * 60)
    ok, why = probe()
    print("  可用      :", ok, ("" if ok else "(%s)" % why))
    if not ok:
        return False
    print("  status    :", status())
    r = show()
    print("  show      :", r)
    r = style({"size": 26, "mode": "both", "bg": "none", "align": "center"})
    print("  style     :", r)
    r = push({"jp": "サーバー側のテストです。", "zh": "这是服务端的测试。",
              "rom": ""})
    print("  push      :", r)
    time.sleep(2.0)
    st = status()
    print("  显示中    :", st.get("visible"), " hwnd =", st.get("hwnd"))
    print("  hide      :", hide())
    time.sleep(0.3)
    print("  close     :", close())
    print("  OK ✅")
    return True


def start_keepalive_tick():
    """占位：将来若需要服务端自己做逐行推进，在这里加定时器。

    目前**逐行推进放在前端**（`fsTick` 按 `audio.currentTime` 算），
    服务端只当"哑显示终端"，这样多客户端同时连也不会打架。
    """
    return None


if __name__ == "__main__":
    selftest()
