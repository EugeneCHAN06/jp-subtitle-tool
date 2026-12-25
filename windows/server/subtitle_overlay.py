# -*- coding: utf-8 -*-
"""
原生悬浮字幕窗（Windows 专用）

为什么需要它
------------
新版界面（subtitle_desktop.py + subtitle_web.py 的 Material 3 前端）里，悬浮字幕
原本只是一个网页内的 `<div>`（`static/app.js` 的 `#floatSub`）。它被**限制在应用
窗口内部**：窗口被挡、被最小化，字幕就跟着看不见了 —— 对于「一边听音频一边做
别的事」这个真实用法，等于没用。

本模块提供**真正独立的 Windows 分层窗口**：
  * `WS_EX_TOPMOST`  → 浮在所有普通窗口之上
  * `WS_EX_LAYERED` + `SetLayeredWindowAttributes(colorkey)`
                     → 颜色键透明：底色像素被整片抠掉，真的能看见后面的画面
  * `WS_EX_TOOLWINDOW` → 不出现在 Alt+Tab 列表里
  * `WS_EX_NOACTIVATE` → 点它、抢置顶都不会夺走键盘焦点
  * `WS_EX_TRANSPARENT`（可选）→ 鼠标穿透，点了等于点到下面的窗口

字体与渲染
----------
用 Tkinter 画字（`Canvas.create_text`）而不是 GDI：中日文混排、字重、描边
都好处理，且本机 Python 自带 Tk 无额外依赖。窗口本身没有标题栏
（`overrideredirect(True)`），完全由本模块控制位置/尺寸。

⚠️ 关键约束（都踩过，见 PITFALLS #179/#180/#181）
------------------------------------------------
1. **`HWND_TOPMOST` 抢不回置顶**。Windows 的置顶是一个「组」，组内有独立的
   z 序；别的程序插到我们前面后，我们的 `WS_EX_TOPMOST` 位**仍然是 True**。
   重申必须用 `HWND_TOP`（= 当前层的顶部 = 置顶组队首）+ `SWP_NOACTIVATE`。
2. **判「上面有没有窗口」必须过滤系统辅助窗**。`ThumbnailDeviceHelperWnd`
   是 1×1 px 但 `IsWindowVisible()` 返回 True，不筛掉就会每轮误判「被盖住」
   → 无谓重申 → 持续重绘 → 肉眼可见的闪烁。
3. **改 exstyle 必须用 `|=` 不能 `=`**，否则会把 Tk 自己的 `WS_EX_LAYERED`
   抹掉，透明当场消失。
4. **`winfo_id()` 不是顶层 HWND**，`overrideredirect` 窗尤其如此，
   要 `GetParent()` 一层。
"""
import sys
import threading

_IS_WIN = sys.platform == "win32"

# ---------------------------------------------------------------- 排版模型
# 主窗口（app.js）通过 push() 送过来的就是一个 dict，字段与 JS 侧 fsPaint 对齐。
DEFAULT_STYLE = {
    "size": 24,        # 主行字号 px（日文行）
    "mode": "both",    # both / jp / zh
    "bg": "none",      # dark / light / none  —— none = 真透明
    "align": "center",
    "max_width": 0,    # 0 = 用屏幕宽度 × MAX_W_RATIO
}

MAX_W_RATIO = 0.92     # 窗口最大宽度占屏幕工作区的比例
PAD_X = 18             # 左右内边距
PAD_Y = 10             # 上下内边距
LINE_GAP = 3

# 颜色键：这个颜色的像素会被整片抠成透明。
# 不能用纯黑/纯白 —— 字幕描边就是黑/白，会被一起抠掉（PITFALLS 里「紫边」同源问题）。
COLORKEY = "#010203"
COLORKEY_RGB = (0x01, 0x02, 0x03)

# 三种底色模式的实际配色：(背景, 日文, 中文, 罗马音, 描边)
BG_SCHEMES = {
    "none":  ("transparent", "#FFFFFF", "#F0F0F0", "#D8D8D8", "#000000"),
    "dark":  ("#1A181E",     "#FFFFFF", "#EDEDED", "#C8C8C8", "#000000"),
    "light": ("#FFFCF",      "#1D1B20", "#33313A", "#5A5860", "#FFFFFF"),
}
BG_SCHEMES["light"] = ("#FFFCFC", "#1D1B20", "#33313A", "#5A5860", "#FFFFFF")


# ---------------------------------------------------------------- win32 助手
if _IS_WIN:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    _HWND_TOP = 0
    _HWND_TOPMOST = -1
    _HWND_NOTOPMOST = -2
    _SWP_NOSIZE = 0x0001
    _SWP_NOMOVE = 0x0002
    _SWP_NOACTIVATE = 0x0010
    _SWP_SHOWWINDOW = 0x0040

    _GWL_EXSTYLE = -20
    _WS_EX_TOPMOST = 0x00000008
    _WS_EX_TRANSPARENT = 0x00000020
    _WS_EX_TOOLWINDOW = 0x00000080
    _WS_EX_LAYERED = 0x00080000
    _WS_EX_NOACTIVATE = 0x08000000

    _LWA_COLORKEY = 0x00000001
    _LWA_ALPHA = 0x00000002

    _GW_HWNDPREV = 3

    _user32.GetParent.restype = wintypes.HWND
    _user32.GetParent.argtypes = [wintypes.HWND]
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetWindowLongW.restype = ctypes.c_long
    _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetWindowLongW.restype = ctypes.c_long
    _user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.SetLayeredWindowAttributes.argtypes = [
        wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
    _user32.GetLayeredWindowAttributes.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.COLORREF),
        ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wintypes.DWORD)]

    def _rgb_to_colorref(rgb):
        """#RRGGBB → Windows COLORREF（0x00BBGGRR，注意是 BGR 不是 RGB）。"""
        r = int(rgb[1:3], 16)
        g = int(rgb[3:5], 16)
        b = int(rgb[5:7], 16)
        return (b << 16) | (g << 8) | r

    def _hwnd_of_top(tk_widget):
        """Tk 控件的**顶层** HWND。

        `winfo_id()` 给的是 Tk 自建的内层窗口，对 `overrideredirect` 窗尤其
        明显 —— 拿它去 SetWindowPos 会打在一个不可见的子窗上，
        毫无效果**而且不报错**（PITFALLS #181）。
        """
        try:
            wid = int(tk_widget.winfo_id())
            parent = _user32.GetParent(wintypes.HWND(wid))
            return int(parent) if parent else wid
        except Exception:
            return None

    def _wnd_class(hwnd):
        try:
            buf = ctypes.create_unicode_buffer(256)
            _user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
            return buf.value
        except Exception:
            return ""

    def _wnd_title(hwnd):
        try:
            n = _user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
            if not n:
                return ""
            buf = ctypes.create_unicode_buffer(n + 1)
            _user32.GetWindowTextW(wintypes.HWND(hwnd), buf, n + 1)
            return buf.value
        except Exception:
            return ""

    def _wnd_size(hwnd):
        try:
            r = wintypes.RECT()
            if not _user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r)):
                return (0, 0)
            return (r.right - r.left, r.bottom - r.top)
        except Exception:
            return (0, 0)

    def _is_real_covering_window(hwnd):
        """这个窗口是否算「真的盖在我上面」。

        必须同时按**可见性 + 尺寸 + 类名**三重过滤：
        系统里有一堆 1×1 px 的辅助窗（`ThumbnailDeviceHelperWnd` 等）
        `IsWindowVisible()` 返回 True，只按可见性判断 → 每轮都误判「被盖住」
        → 无谓重申 → 持续重绘 → 闪烁（PITFALLS #180）。
        """
        try:
            if not _user32.IsWindowVisible(wintypes.HWND(hwnd)):
                return False
            h, w = _wnd_size(hwnd)
            if w <= 4 or h <= 4:
                return False
            cls = _wnd_class(hwnd).lower()
            for bad in ("thumbnaildevicehelper", "foregroundstaging", "msctfime",
                        "default ime", "ime", "tooltips_class32", "sysshadow",
                        "progman", "workerw", "shell_traywnd",
                        "windows.ui.core.corewindow"):
                if bad in cls:
                    return False
            return True
        except Exception:
            return False

    def _first_window_above(hwnd, hops=96):
        """在 z 序里往上找一个「真的的盖住我」的窗口；没有则 None。"""
        try:
            cur = wintypes.HWND(hwnd)
            for _ in range(hops):
                cur = _user32.GetWindow(cur, _GW_HWNDPREV)
                if not cur:
                    return None
                c = int(cur)
                if c == int(hwnd):
                    continue
                # 跳过自己的子孙窗
                try:
                    p = _user32.GetParent(wintypes.HWND(c))
                    if p and int(p) == int(hwnd):
                        continue
                except Exception:
                    pass
                if _is_real_covering_window(c):
                    return c
            return None
        except Exception:
            return None

    def _raise_to_top_of_layer(hwnd):
        """把窗口提到**当前层**的顶部。

        这里**不能**用 HWND_TOPMOST —— 我们已经属于置顶组了，
        再用一次等于原地不动，抢不回被别人插队的位置（PITFALLS #179）。
        HWND_TOP 的语义是「当前层的顶部」= 置顶组队首，正好是我们想要的。
        SWP_NOACTIVATE 必须带，否则每次自愈都会夺走键盘焦点。
        """
        try:
            ok = _user32.SetWindowPos(
                wintypes.HWND(hwnd), wintypes.HWND(_HWND_TOP),
                0, 0, 0, 0,
                _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE)
            return bool(ok)
        except Exception:
            return False

    def _set_exstyle_or(hwnd, bits):
        """**或上**新的扩展样式位。

        必须用 `|=` 绝不能 `=`：Tk 的 `-transparentcolor` 已经设了
        WS_EX_LAYERED，用 `=` 覆盖掉的话透明会当场消失（PITFALLS #181）。
        """
        try:
            cur = _user32.GetWindowLongW(wintypes.HWND(hwnd), _GWL_EXSTYLE)
            new = cur | bits
            if new != cur:
                _user32.SetWindowLongW(wintypes.HWND(hwnd), _GWL_EXSTYLE, new)
            return int(_user32.GetWindowLongW(wintypes.HWND(hwnd), _GWL_EXSTYLE))
        except Exception:
            return 0

    def _apply_colorkey(hwnd, rgb):
        """设颜色键透明。返回 (是否成功, 回读到的 colorkey)。"""
        try:
            cref = _rgb_to_colorref(rgb)
            ok = _user32.SetLayeredWindowAttributes(
                wintypes.HWND(hwnd), wintypes.COLORREF(cref), 0, _LWA_COLORKEY)
            if not ok:
                return (False, None)
            got = wintypes.COLORREF(0)
            alpha = ctypes.c_ubyte(0)
            flags = wintypes.DWORD(0)
            _user32.GetLayeredWindowAttributes(
                wintypes.HWND(hwnd), ctypes.byref(got), ctypes.byref(alpha),
                ctypes.byref(flags))
            return (True, int(got.value))
        except Exception:
            return (False, None)
else:  # 非 Windows：全部退化为空操作，调用方不用到处判平台
    def _hwnd_of_top(_w): return None
    def _raise_to_top_of_layer(_h): return False
    def _set_exstyle_or(_h, _b): return 0
    def _apply_colorkey(_h, _rgb): return (False, None)
    def _first_window_above(_h, hops=96): return None


# ---------------------------------------------------------------- 主类
class NativeSubtitleOverlay:
    """原生置顶悬浮字幕窗。

    线程模型：Tk 只能在**创建它的那个线程**里操作。本类自己起一个 worker
    线程跑 Tk 主循环，所有对外方法（push/hide/…）都是线程安全的 ——
    它们只往队列里放数据，由 worker 线程消费。
    """

    CHECK_MS = 400          # 多久检查一次「有没有被别人盖住」

    def __init__(self, on_close=None, on_move=None):
        self._lock = threading.Lock()
        self._pending = None        # 待渲染的字幕内容（None = 无变化）
        self._cmd = None            # 待执行的控制指令
        self._style = dict(DEFAULT_STYLE)
        self._visible = False
        self._started = False
        self._hwnd = None
        self._thread = None
        self._on_close = on_close
        self._on_move = on_move
        self._alive = True
        self._err = None
        self._metrics = {"raise_count": 0, "last_raise": 0.0, "checks": 0}
        # 供外部查询的最近一次状态
        self.state = {"visible": False, "hwnd": None, "exstyle": 0,
                      "colorkey": None, "rect": (0, 0, 0, 0)}

    # ---------------- 对外 API（线程安全） ----------------
    def start(self):
        """起 worker 线程并建窗。幂等。

        返回值语义（调用方别只看真假）：
          True  = HWND 已拿到，Win32 样式装好了，功能完整；
          False = Tk 窗建起来了但**还没拿到 HWND**（`_setup_win32` 仍在退避重试）。
                  此时窗口能显示，只是置顶/透明确认会晚一点 —— 这是**可接受**的
                  降级，不该当成"不可用"去回退网页内 div（那样反而更差）。
        `self._err` 只在硬失败（Tk 起不来 / 40 次重试都没 HWND）时才有值。
        """
        if self._started:
            return True
        self._started = True
        self._thread = threading.Thread(target=self._run, name="overlay-tk",
                                        daemon=True)
        self._thread.start()
        # 等窗口真的建出来，最多 5 秒；失败就把错误抛回去
        for _ in range(100):
            if self._hwnd or self._err:
                break
            threading.Event().wait(0.05)
        if self._err:
            raise RuntimeError(self._err)
        return bool(self._hwnd)

    def push(self, payload):
        """渲染一帧字幕。

        payload: ``{"jp": str, "zh": str, "rom": str}`` 或 ``None``（清空）。
        相同内容会被 worker 侧去重 —— 调用方可以放心按帧调用。
        """
        with self._lock:
            self._pending = dict(payload) if payload else None
        return True

    def show(self):
        with self._lock:
            self._cmd = "show"
        return True

    def hide(self):
        with self._lock:
            self._cmd = "hide"
        return True

    def set_style(self, style):
        """更新字号 / 语言模式 / 底色 / 位置等。"""
        with self._lock:
            self._style.update({k: v for k, v in (style or {}).items()
                                if k in DEFAULT_STYLE})
        return True

    def place(self, pos=None, x=None, y=None):
        """摆位置。pos='bottom'/'top' 走预设；x/y 走手放坐标。"""
        with self._lock:
            self._cmd = ("place", pos, x, y)
        return True

    def close(self):
        """关窗并结束 worker 线程。

        ⚠️ 顺序很讲究：`self._root` 里躺着 Tk 对象，而 Tk 对象**只能在创建它的
        线程里析构**（Tcl 的 async handler 是线程绑定的）。所以必须先让 worker
        线程把窗口销毁、主循环退出、Tk 对象解引用，**再**把引用置 None —— 否则
        引用会在主线程里被 GC 掉，Tcl 直接 abort：`Tcl_AsyncDelete: async handler
        deleted by the wrong thread`（整个进程当场死，不是抛异常）。
        """
        self._alive = False
        with self._lock:
            self._cmd = "quit"
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=5.0)
        # ⚠️ 这里**不能**在主线程里把 _root/_canvas 置 None（哪怕 worker 已经 join）。
        #    Tk 对象只能在创建它的线程里析构 —— 主线程 GC 掉最后一个引用时，
        #    Tcl 会直接 abort 整个进程：`Tcl_AsyncDelete: async handler deleted
        #    by the wrong thread`（退出码 3，不是抛异常，catch 不到）。
        #    _run() 的 finally 已经在 worker 线程里完成了销毁与引用释放，
        #    这里只收拾我们自己的簿记字段。
        if t and t.is_alive():
            # worker 没能按时退出：把引用留在原地别动，宁可漏一个窗也不炸进程
            self._err = (self._err or "") + " [close 超时：worker 未退出，已放弃回收]"
            return True
        self._thread = None
        self._started = False
        return True

    def info(self):
        """当前实际状态（诊断用，全部是回读到的真值而不是我们以为的值）。"""
        return dict(self.state)

    # ---------------- worker 线程 ----------------
    def _run(self):
        try:
            import tkinter as tk
        except Exception as e:
            self._err = "无法导入 tkinter：%s" % e
            return
        try:
            root = tk.Tk()
        except Exception as e:
            self._err = "创建 Tk 窗口失败：%s" % e
            return

        self._tk = tk
        self._root = root
        try:
            self._build(root)
        except Exception as e:
            self._err = "初始化悬浮窗失败：%s" % e
            try:
                root.destroy()
            except Exception:
                pass
            return

        # 建窗后立刻拿 HWND 并设样式；Tk 的 -transparentcolor 可能还没生效，
        # 所以再补一次 set_style。
        root.after(50, self._setup_win32)
        root.after(60, self._apply_style)
        root.after(self.CHECK_MS, self._keep_on_top)
        root.after(60, self._pump)

        try:
            root.mainloop()
        except Exception:
            pass
        finally:
            self.state["visible"] = False
            # 关键：**在 worker 线程里**销毁 Tk 对象并断开引用。
            # 留给主线程的 GC 去收，会触发 Tcl_AsyncDelete 直接 abort 进程
            # （`async handler deleted by the wrong thread`，退出码 3）。
            try:
                root.destroy()
            except Exception:
                pass
            try:
                if getattr(self, "_canvas", None) is not None:
                    self._canvas.delete("all")
            except Exception:
                pass
            # 顺序：先把 Tk 子树丢干净，再断自身引用；全程留在本线程
            self._canvas = None
            self._items = []
            self._tk = None
            self._root = None
            self._hwnd = None
            self.state.update({"hwnd": None, "visible": False})

    def _build(self, root):
        root.overrideredirect(True)                    # 无边框、不进任务栏
        root.attributes("-topmost", True)              # 先声明自己属于置顶组
        root.attributes("-transparentcolor", COLORKEY)  # 颜色键透明
        root.configure(bg=COLORKEY)
        try:
            root.attributes("-alpha", 1.0)
        except Exception:
            pass

        canvas = self._tk.Canvas(root, bg=COLORKEY, highlightthickness=0,
                                 bd=0, takefocus=0)
        canvas.pack(fill="both", expand=True)
        self._canvas = canvas
        self._items = []
        self._last_paint = None
        self._dragging = False
        self._drag_off = (0, 0)

        # 拖动：按下记偏移，移动时 SetWindowPos 挪窗口
        canvas.bind("<Button-1>", self._on_press)
        canvas.bind("<B1-Motion>", self._on_drag)
        canvas.bind("<ButtonRelease-1>", self._on_release)

        w, h = 640, 90
        self._set_geometry(self._default_x(w), self._default_y(h), w, h)
        root.withdraw()                                # 初始隐藏，等 show

    # ---- 几何 ----
    def _work_area(self):
        try:
            import ctypes
            from ctypes import wintypes
            r = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0,
                                                       ctypes.byref(r), 0)
            if r.right > r.left and r.bottom > r.top:
                return (r.left, r.top, r.right - r.left, r.bottom - r.top)
        except Exception:
            pass
        try:
            return (0, 0, self._root.winfo_screenwidth(),
                    self._root.winfo_screenheight())
        except Exception:
            return (0, 0, 1920, 1080)

    def _default_x(self, w):
        _l, _t, sw, _sh = self._work_area()
        return max(0, (sw - w) // 2)

    def _default_y(self, h):
        l, t, sw, sh = self._work_area()
        if self._style.get("pos") == "top":
            return t + 48
        return t + sh - h - 96

    def _set_geometry(self, x, y, w, h):
        try:
            self._root.geometry("%dx%d+%d+%d" % (w, h, int(x), int(y)))
        except Exception:
            pass

    # ---- 渲染 ----
    def _font(self):
        """挑一个中日文都能正常显示的字体。

        优先 Microsoft YaHei UI（日文假名、汉字、中文全覆盖，本机必有）；
        退到 Meiryo UI / Yu Gothic UI（日文优先）；再退 Tk 默认。
        """
        import tkinter.font as tkfont
        try:
            families = set(tkfont.families(self._root))
        except Exception:
            families = set()
        for name in ("Microsoft YaHei UI", "微软雅黑", "Meiryo UI",
                     "Yu Gothic UI", "MS Gothic", "Yu Gothic"):
            if name in families:
                return name
        return "TkDefaultFont"

    def _apply_style(self):
        """按当前 style 重画（字号/底色/语言模式都变了要重排）。"""
        self._style["_font"] = self._font()
        last = self._last_paint
        if last is not None:
            self._draw(last)

    def _measure_lines(self, payload, cw):
        """算出每行的 (文本, 字号, 颜色)。返回 list。"""
        st = self._style
        size = int(st.get("size") or 24)
        mode = st.get("mode") or "both"
        scheme = BG_SCHEMES.get(st.get("bg") or "none", BG_SCHEMES["none"])
        _bg, c_jp, c_zh, c_rom, _stroke = scheme

        out = []
        jp = (payload or {}).get("jp") or ""
        zh = (payload or {}).get("zh") or ""
        rom = (payload or {}).get("rom") or ""
        if mode in ("both", "jp") and jp:
            out.append((jp, size, c_jp, "bold"))
        if mode in ("both", "zh") and zh:
            out.append((zh, max(11, int(size * 0.84)), c_zh, "normal"))
        if mode == "both" and rom and (jp or zh):
            out.append((rom, max(9, int(size * 0.56)), c_rom, "italic"))
        if not out and rom:
            out.append((rom, max(9, int(size * 0.7)), c_rom, "normal"))
        return out

    def _draw(self, payload):
        """把 payload 画到 canvas 上，并按内容把窗口缩到刚好包住文字。"""
        tk = self._tk
        cv = self._canvas
        st = self._style
        cv.delete("all")
        self._last_paint = dict(payload) if payload else None

        if not payload:
            self._items = []
            if self._visible:
                self._do_hide()
            return

        font_family = st.get("_font") or self._font()
        _l, _t, sw, _sh = self._work_area()
        max_w = int(st.get("max_width") or 0) or int(sw * MAX_W_RATIO)

        lines = self._measure_lines(payload, max_w)
        if not lines:
            self._items = []
            if self._visible:
                self._do_hide()
            return

        # 先量宽度：按最大可用宽度折行
        import tkinter.font as tkfont
        wrapped = []          # [(text, size, color, weight, font)]
        for text, size, color, weight in lines:
            f = tkfont.Font(family=font_family, size=-abs(size), weight=weight)
            avail = max(60, max_w - PAD_X * 2)
            for seg in self._wrap(text, f, avail):
                wrapped.append((seg, size, color, weight, f))

        # 算窗口尺寸（每行高度取该行字体行高）
        line_h = []
        max_line_w = 0
        for text, _size, _color, _weight, f in wrapped:
            line_h.append(f.metrics("linespace"))
            max_line_w = max(max_line_w, f.measure(text))
        win_w = int(max_line_w + PAD_X * 2)
        win_h = int(sum(line_h) + LINE_GAP * max(0, len(wrapped) - 1) + PAD_Y * 2)

        # 背景：none 模式不画矩形（整片透明），其余画圆角矩形
        bg = BG_SCHEMES.get(st.get("bg") or "none", BG_SCHEMES["none"])[0]
        if bg != "transparent":
            self._round_rect(cv, 1, 1, win_w - 1, win_h - 1, 16,
                             fill=bg, outline=bg)

        align = st.get("align") or "center"
        y = PAD_Y
        self._items = []
        for i, (text, size, color, weight, f) in enumerate(wrapped):
            if align == "left":
                x, anchor = PAD_X, "nw"
            else:
                x, anchor = win_w // 2, "n"
            # 描边：先在四周画深色文字（none 模式用纯黑，肉眼可读）
            stroke = BG_SCHEMES.get(st.get("bg") or "none",
                                    BG_SCHEMES["none"])[4]
            tid = None
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1),
                           (-1, 1), (1, -1)):
                cv.create_text(x + dx, y + dy, text=text, anchor=anchor,
                               fill=stroke, font=(font_family, -abs(size),
                                                 weight),
                               justify="center")
            tid = cv.create_text(x, y, text=text, anchor=anchor, fill=color,
                                 font=(font_family, -abs(size), weight),
                                 justify="center")
            self._items.append(tid)
            y += line_h[i] + LINE_GAP

        # 位置：手放坐标优先，其次按 pos 预设保持水平居中
        cur_w = self._root.winfo_width()
        cur_h = self._root.winfo_height()
        _l2, _t2, _sw2, sh2 = self._work_area()
        if getattr(self, "_manual_pos", None):
            x0, y0 = self._manual_pos
            x0 = max(0, min(_sw2 - win_w, x0))
            y0 = max(0, min(_t2 + sh2 - win_h, y0))
        else:
            x0 = self._default_x(win_w)
            y0 = self._default_y(win_h)
        if (cur_w, cur_h) != (win_w, win_h) or \
           (self._root.winfo_x(), self._root.winfo_y()) != (int(x0), int(y0)):
            self._set_geometry(x0, y0, win_w, win_h)
            # 改了几何后要重新确认置顶（SetWindowPos 会动 z 序）
            if self._hwnd:
                _raise_to_top_of_layer(self._hwnd)

        if not self._visible:
            self._do_show()

    def _wrap(self, text, font, avail):
        """按像素宽度折行。中日文没有空格，必须逐字累加量宽。"""
        if not text:
            return []
        if font.measure(text) <= avail:
            return [text]
        out, cur = [], ""
        for ch in text:
            if font.measure(cur + ch) <= avail:
                cur += ch
            else:
                if cur:
                    out.append(cur)
                cur = ch
        if cur:
            out.append(cur)
        return out

    def _round_rect(self, cv, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
               x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return cv.create_polygon(pts, smooth=True, **kw)

    # ---- 显隐 ----
    def _do_show(self):
        try:
            self._root.deiconify()
            self._root.attributes("-topmost", True)
            self._visible = True
            self.state["visible"] = True
            if self._hwnd:
                _raise_to_top_of_layer(self._hwnd)
        except Exception:
            pass

    def _do_hide(self):
        try:
            self._root.withdraw()
        except Exception:
            pass
        self._visible = False
        self.state["visible"] = False

    # ---- win32 初始化与自愈 ----
    def _setup_win32(self, tries=1):
        """取得顶层 HWND 并加装 Win32 样式。

        ⚠️ 必须能重试（PITFALLS #183）：新建的 `overrideredirect` 窗刚建出来时
        `GetParent()` 可能还没返回可用的顶层 HWND，`_hwnd_of_top()` 会返回 None。
        原实现遇到 None 就 `return` —— **不报错、不重试、也不再调用**，
        结果 `self._hwnd` 永远是 None：`SetWindowPos`/`SetLayeredWindowAttributes`
        全部落空（置顶会被别的窗口盖住、颜色键透明不生效），
        而 `start()` 却在空转 5 秒。窗口看起来"能显示"，于是没人怀疑。
        所以这里改成有限次退避重试，并把失败记进 `_err` 让人看得见。
        """
        if not _IS_WIN:
            return
        h = _hwnd_of_top(self._root)
        if not h:
            if tries < 40:
                try:
                    self._root.after(25, lambda: self._setup_win32(tries + 1))
                except Exception:
                    pass
            else:
                self._err = "拿不到顶层 HWND（GetParent 一直失败）"
            return
        self._hwnd = h
        # 不抢焦点 + 不进 Alt+Tab。用 |= 保住 Tk 已设的 WS_EX_LAYERED。
        ex = _set_exstyle_or(h, _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE)
        ok, key = _apply_colorkey(h, COLORKEY)
        _raise_to_top_of_layer(h)
        self.state.update({"hwnd": h, "exstyle": ex,
                           "colorkey": key if ok else None})
        try:
            r = self._root.winfo_rootx(), self._root.winfo_rooty(),
            self.state["rect"] = (r[0], r[1],
                                 self._root.winfo_width(),
                                 self._root.winfo_height())
        except Exception:
            pass

    def _keep_on_top(self):
        """按需抢回置顶。

        只在**真的**被别的窗口盖住时才动手 —— 无脑每周期调用 SetWindowPos
        会持续触发重绘，肉眼看到闪烁（PITFALLS #180）。
        """
        try:
            if self._alive and self._hwnd:
                self._metrics["checks"] += 1
                above = _first_window_above(self._hwnd)
                if above:
                    if _raise_to_top_of_layer(self._hwnd):
                        self._metrics["raise_count"] += 1
                        import time as _t
                        self._metrics["last_raise"] = _t.time()
        except Exception:
            pass
        finally:
            # 一定要重排自己：异常不能把这个自愈循环打死
            if self._alive:
                try:
                    self._root.after(self.CHECK_MS, self._keep_on_top)
                except Exception:
                    pass

    # ---- 拖动 ----
    def _on_press(self, e):
        self._dragging = True
        self._drag_off = (e.x_root - self._root.winfo_x(),
                          e.y_root - self._root.winfo_y())

    def _on_drag(self, e):
        if not self._dragging:
            return
        x = e.x_root - self._drag_off[0]
        y = e.y_root - self._drag_off[1]
        try:
            self._root.geometry("+%d+%d" % (int(x), int(y)))
        except Exception:
            pass

    def _on_release(self, _e):
        if not self._dragging:
            return
        self._dragging = False
        try:
            self._manual_pos = (self._root.winfo_x(), self._root.winfo_y())
        except Exception:
            pass
        if self._hwnd:
            _raise_to_top_of_layer(self._hwnd)
        if self._on_move:
            try:
                self._on_move(self._manual_pos)
            except Exception:
                pass

    # ---- 队列消费 ----
    def _pump(self):
        """把外部线程放进来的指令/内容在 Tk 线程里消费掉。"""
        try:
            cmd = None
            payload = None
            with self._lock:
                if self._cmd is not None:
                    cmd = self._cmd
                    self._cmd = None
                if self._pending is not None:
                    payload = self._pending
                    self._pending = None

            if cmd == "quit":
                self._alive = False
                try:
                    self._do_hide()
                except Exception:
                    pass
                try:
                    self._root.quit()      # 退出 mainloop，清理交给 _run 的 finally
                except Exception:
                    pass
                return
            if isinstance(cmd, tuple) and cmd and cmd[0] == "place":
                _c, pos, x, y = (list(cmd) + [None, None, None])[:4]
                if pos in ("top", "bottom"):
                    self._style["pos"] = pos
                    self._manual_pos = None
                    if self._last_paint:
                        self._draw(self._last_paint)
                if x is not None and y is not None:
                    self._manual_pos = (int(x), int(y))
                    try:
                        self._root.geometry("+%d+%d" % (int(x), int(y)))
                        if self._hwnd:
                            _raise_to_top_of_layer(self._hwnd)
                    except Exception:
                        pass
                    # 程序化摆位也要落盘，否则重开一次位置就丢了
                    # （拖动走 _on_release，这两条路必须都汇报）
                    if self._on_move:
                        try:
                            self._on_move(self._manual_pos)
                        except Exception:
                            pass
            elif cmd == "show":
                if self._last_paint:
                    self._do_show()
            elif cmd == "hide":
                self._do_hide()

            if payload is not None:
                # 内容没变就不重画（避免每帧 IPC 导致的闪烁与 CPU 浪费）
                if payload != (self._last_paint or {}):
                    self._draw(payload)
        except Exception:
            pass
        finally:
            if self._alive:
                try:
                    self._root.after(33, self._pump)   # ~30fps
                except Exception:
                    pass


# ---------------------------------------------------------------- 自检
def _selftest():
    """真实建窗、验证透明与置顶、然后收摊。

    ⚠️ 采样时机很讲究（PITFALLS #182）：
      * `push()` 只把内容放进队列，真正渲染要等 worker 的 `_pump`（~33ms 一轮）；
      * `show()` 在 `_last_paint` 还空的时候是**空操作**（没有内容就没有尺寸可显示），
        靠 `_draw()` 末尾的 `if not self._visible: self._do_show()` 兜底。
      所以 push 与 show 要**分开发**并留足等待时间，否则会在渲染落盘前采样，
      读到 `visible=False` —— 看着像「功能坏了」，其实只是问得太早。
    """
    print("=" * 70)
    print("原生悬浮字幕窗自检")
    print("=" * 70)
    ov = NativeSubtitleOverlay()
    ov.start()
    import time
    # HWND 是 _setup_win32 里异步拿的，可能还在退避重试 —— 等它落地再报告样式位，
    # 否则会打印一整片 ❌ 让人以为功能坏了（其实只是问得太早）。
    for _ in range(60):
        if ov.state.get("hwnd"):
            break
        time.sleep(0.05)
    print("  HWND        :", ov.state.get("hwnd"))
    print("  exstyle     : 0x%08X" % (ov.state.get("exstyle") or 0))
    ex = ov.state.get("exstyle") or 0
    for name, bit in (("LAYERED", _WS_EX_LAYERED), ("TOPMOST", _WS_EX_TOPMOST),
                      ("TOOLWINDOW", _WS_EX_TOOLWINDOW),
                      ("NOACTIVATE", _WS_EX_NOACTIVATE)):
        print("    %-11s %s" % (name, "✅" if ex & bit else "❌"))
    print("  colorkey    :", ov.state.get("colorkey"),
          "(期望 %d)" % _rgb_to_colorref(COLORKEY))

    # 先 push（触发渲染 → _draw 末尾自动 _do_show），再补一次 show 兜底
    ov.push({"jp": "おやすみなさい、いい夢を。", "zh": "晚安，做个好梦。",
             "rom": "oyasuminasai, ii yume wo."})
    time.sleep(1.5)
    ov.show()          # 此时 _last_paint 已有值，show 是真生效的
    time.sleep(1.0)

    st = ov.info()
    print("  可见(自报)  :", st.get("visible"))
    # 自报值可能因为 Tk 与本模块簿记不同步而偏差，这里再问一次 Windows 的真值
    if _IS_WIN and st.get("hwnd"):
        try:
            u = ctypes.windll.user32
            h = wintypes.HWND(st["hwnd"])
            vis = bool(u.IsWindowVisible(h))
            r = wintypes.RECT()
            u.GetWindowRect(h, ctypes.byref(r))
            print("  可见(win32) :", vis, "  ← 权威值")
            print("  屏幕矩形    :", (r.left, r.top, r.right, r.bottom))
        except Exception as e:
            print("  可见(win32) : 查询失败", e)
    print("  已画文本数  :", len(ov._items or []),
          "（画布图元 %d）" % (len(ov._canvas.find_all()) if ov._canvas else 0))
    print("  抢回置顶次数:", ov._metrics["raise_count"],
          "/ 检查 %d 次" % ov._metrics["checks"])
    ov.hide()
    time.sleep(0.4)
    print("  隐藏后可见  :", ov.info().get("visible"))
    ov.close()
    print("  已关闭 ✅")
    return True


if __name__ == "__main__":
    _selftest()
