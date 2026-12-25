#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""macOS 后端入口：用 Waitress 启动 subtitle_web.app，响应 SIGTERM 优雅退出。"""
import os
import signal
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _ensure_nas_mounted():
    """可选：若设置了 NAS_SMB_URL / NAS_MOUNT_PATH，启动时通过 macOS 钥匙串自动挂载共享目录。"""
    smb_url = (os.environ.get("NAS_SMB_URL") or "").strip()
    target = (os.environ.get("NAS_MOUNT_PATH") or "").strip()
    if smb_url and target and not os.path.isdir(target):
        try:
            subprocess.run(
                ["osascript", "-e", f'mount volume "{smb_url}"'],
                timeout=20,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if os.path.isdir(target):
                print(f"[mac-server] 已自动挂载共享目录: {target}", flush=True)
        except Exception as e:
            print(f"[mac-server] 自动挂载跳过: {e}", flush=True)

    # 若启用了启动自动扫描（AUTO_SCAN_ON_BOOT=1），在后端就绪后触发一次增量扫描
    if os.environ.get("AUTO_SCAN_ON_BOOT", "1") == "1":
        try:
            import time
            import urllib.request
            time.sleep(2.5)
            req = urllib.request.Request(
                f"http://127.0.0.1:{int(os.environ.get('PORT', '8000'))}/api/library/scan",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=60).close()
        except Exception:
            pass


def main():
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "0.0.0.0")

    threading.Thread(target=_ensure_nas_mounted, daemon=True).start()

    import subtitle_web as sw

    def _cleanup(*_args):
        try:
            if sw.overlay_host is not None:
                sw.overlay_host.close()
        except Exception:
            pass
        try:
            if sw.power_keepawake is not None:
                sw.power_keepawake.INSTANCE.disable()
        except Exception:
            pass
        try:
            if sw.shared_db is not None:
                sw.shared_db.close_conn()
        except Exception:
            pass
        os._exit(0)

    signal.signal(signal.SIGTERM, _cleanup)
    signal.signal(signal.SIGINT, _cleanup)

    print(f"[mac-server] 后端启动于 http://{host}:{port}", flush=True)
    try:
        from waitress import serve
        serve(sw.app, host=host, port=port, threads=16, channel_timeout=300)
    except ImportError:
        sw.app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
