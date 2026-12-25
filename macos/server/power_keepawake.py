# -*- coding: utf-8 -*-
"""
阻止系统休眠 / 息屏（桌面版与网页版共用）。

Windows 使用 SetThreadExecutionState（需在同一线程内设置与清除，
因此独占一个常驻守护线程）。
macOS 用 caffeinate，Linux 用 systemd-inhibit 作为兜底。
"""
import sys
import ctypes
import threading

# Windows 执行状态标志
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
ES_AWAYMODE_REQUIRED = 0x00000040


class KeepAwake:
    """可反复 enable/disable 的防休眠开关（线程安全）。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._stop = threading.Event()
        self._enabled = False
        self._display = True

    # ---------- 状态 ----------
    @property
    def supported(self):
        return sys.platform in ("win32", "darwin") or sys.platform.startswith("linux")

    @property
    def enabled(self):
        with self._lock:
            return self._enabled

    @property
    def display_on(self):
        with self._lock:
            return self._display

    def status(self):
        with self._lock:
            return {"supported": self.supported, "enabled": self._enabled,
                    "display": self._display, "platform": sys.platform}

    # ---------- 开关 ----------
    def enable(self, keep_display=True):
        """开启防休眠。keep_display=True 时同时保持屏幕常亮。"""
        if not self.supported:
            return False
        with self._lock:
            if self._enabled and self._display == bool(keep_display):
                return True
            # 参数变了 → 先停掉旧线程
            if self._enabled:
                self._stop.set()
                t = self._thread
                if t is not None:
                    t.join(timeout=3)
            self._stop = threading.Event()
            self._enabled = True
            self._display = bool(keep_display)
            self._thread = threading.Thread(
                target=self._run, args=(bool(keep_display), self._stop),
                name="KeepAwake", daemon=True)
            self._thread.start()
            return True

    def disable(self):
        """关闭防休眠，恢复系统默认电源策略。"""
        with self._lock:
            if not self._enabled:
                return True
            self._stop.set()
            t = self._thread
            self._enabled = False
            self._thread = None
        if t is not None:
            t.join(timeout=3)
        return True

    def apply(self, enabled, keep_display=True):
        return self.enable(keep_display) if enabled else self.disable()

    # ---------- 实现 ----------
    def _run(self, keep_display, stop_event):
        if sys.platform == "win32":
            self._run_windows(keep_display, stop_event)
        elif sys.platform == "darwin":
            cmd = ["caffeinate", "-i", "-d"] if keep_display else ["caffeinate", "-i"]
            self._run_posix(cmd, stop_event)
        else:
            self._run_posix(["systemd-inhibit", "--what=idle:sleep",
                             "--why=日语字幕工具运行中", "sleep", "infinity"], stop_event)

    @staticmethod
    def _run_windows(keep_display, stop_event):
        kernel32 = ctypes.windll.kernel32
        flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
        if keep_display:
            flags |= ES_DISPLAY_REQUIRED
        try:
            kernel32.SetThreadExecutionState(flags)
            # 周期重申，防止被其他程序（如电源计划切换）覆盖
            while not stop_event.wait(20):
                kernel32.SetThreadExecutionState(flags)
        except Exception:
            pass
        finally:
            try:
                kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            except Exception:
                pass

    @staticmethod
    def _run_posix(cmd, stop_event):
        import subprocess
        proc = None
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            while not stop_event.wait(1):
                if proc.poll() is not None:
                    break
        except Exception:
            proc = None
        finally:
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass


# 全局单例：桌面版与网页版各自进程使用同一实例
INSTANCE = KeepAwake()
