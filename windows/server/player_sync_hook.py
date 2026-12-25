# -*- coding: utf-8 -*-
"""ASMR 安卓播放器 · 进度同步钩子（新增文件，失败不影响原程序）

作用：
  1. 启动时读取 NAS 每个作品目录下的 `_ASMR播放器同步.txt`（安卓播放器「一键同步」写入的
     人读友好纯文本），汇总成播放进度；
  2. 缓存到 %USERPROFILE%\\.subtitle_tool\\player_progress.json；
  3. 若被 subtitle_web.py 导入，则在原服务（8000）上额外暴露：
        GET /api/player/progress            读取缓存的播放进度
        GET /api/player/progress?refresh=1  立即重扫 NAS 后再返回

由 subtitle_web.py 文件末尾以下代码自动挂载（try/except 包裹，出错静默）：
    try:
        import player_sync_hook as _ash
        _ash.install(app)
    except Exception:
        pass
"""
import os
import json
import time
import threading
import sqlite3

DB_PATH = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "subtitle.db")
CACHE_PATH = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "player_progress.json")
NAS_ROOT = os.environ.get("SUBTITLE_NAS_ROOT", "")
SYNC_NAME = "_ASMR播放器同步.txt"
REFRESH_SEC = 60

_lock = threading.Lock()
_cache = {"ts": 0.0, "items": [], "works_scanned": 0, "errors": []}
_thread = None
_installed_app = None


def _open_db_ro():
    p = DB_PATH.replace("\\", "/")
    return sqlite3.connect("file:" + p + "?mode=ro", uri=True, timeout=5)


def work_folders():
    try:
        con = _open_db_ro()
        try:
            return [r[0] for r in con.execute("select folder from works order by id")]
        finally:
            con.close()
    except Exception as e:
        with _lock:
            _cache["errors"] = ["db: %s" % e]
        return []


def parse_sync_text(text):
    """解析同步文档。兼容 key=value 块式（每 track 一组）与 JSON 两种格式。"""
    items = []
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    stripped = text.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            obj = json.loads(stripped)
            if isinstance(obj, list):
                return obj
            if isinstance(obj, dict):
                for key in ("items", "tracks", "progress"):
                    arr = obj.get(key)
                    if isinstance(arr, list):
                        return arr
                # 单条
                if obj.get("track") or obj.get("audio"):
                    return [obj]
        except Exception:
            pass

    cur = None
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().lower()
        v = v.strip()
        if k in ("track", "audio", "file", "filename"):
            if cur and cur.get("track"):
                items.append(cur)
            cur = {"track": v}
        elif cur is None:
            continue
        elif k in ("position", "pos", "seconds"):
            try:
                cur["position"] = float(v)
            except Exception:
                pass
        elif k in ("duration", "dur", "total"):
            try:
                cur["duration"] = float(v)
            except Exception:
                pass
        elif k == "updated":
            cur["updated"] = v
        elif k == "device":
            cur["device"] = v
        elif k in ("folder", "work"):
            cur[k] = v
    if cur and cur.get("track"):
        items.append(cur)
    return items


def refresh():
    """扫描所有作品目录内的同步文档，更新内存缓存与磁盘缓存。"""
    items = []
    errors = []
    folders = work_folders()
    scanned = 0
    for folder in folders:
        if not folder:
            continue
        scanned += 1
        path = os.path.join(folder, SYNC_NAME)
        try:
            if os.path.isfile(path):
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read()
                for it in parse_sync_text(text):
                    if not isinstance(it, dict):
                        continue
                    entry = dict(it)
                    entry["folder"] = folder
                    entry["work"] = os.path.basename(folder.rstrip("\\/"))
                    items.append(entry)
        except Exception as e:
            errors.append("%s: %s" % (folder, e))
    # 去重：同一作品同一 track 只保留 updated 最新的一条
    dedup = {}
    order = []
    for it in items:
        key = (str(it.get("folder", "")), str(it.get("track", "")))
        prev = dedup.get(key)
        if prev is None:
            dedup[key] = it
            order.append(key)
        else:
            pu = str(prev.get("updated", ""))
            cu = str(it.get("updated", ""))
            if cu >= pu:
                dedup[key] = it
    items = [dedup[k] for k in order]

    with _lock:
        _cache["ts"] = time.time()
        _cache["items"] = items
        _cache["works_scanned"] = scanned
        _cache["errors"] = errors
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump({"ts": _cache["ts"], "items": items, "errors": errors}, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    return items


def snapshot():
    with _lock:
        return dict(ts=_cache["ts"], items=list(_cache["items"]),
                    works_scanned=_cache["works_scanned"], errors=list(_cache["errors"]))


def _background_loop():
    while True:
        try:
            refresh()
        except Exception:
            pass
        time.sleep(REFRESH_SEC)


def _start_background():
    global _thread
    if _thread is not None and _thread.is_alive():
        return
    _thread = threading.Thread(target=_background_loop, name="asmr-player-sync", daemon=True)
    _thread.start()


def install(app=None):
    """在原有 Flask app 上挂载读取接口，并启动后台刷新线程。"""
    global _installed_app
    _start_background()
    if app is None:
        return _cache
    if _installed_app is app:
        return _cache
    try:
        from flask import request, jsonify

        def _progress_route():
            try:
                if request.args.get("refresh"):
                    refresh()
                snap = snapshot()
                return jsonify({
                    "ok": True,
                    "source": "player_sync_hook",
                    "updated": snap["ts"],
                    "works_scanned": snap["works_scanned"],
                    "items": snap["items"],
                    "errors": snap["errors"][:5],
                })
            except Exception as e:
                return jsonify({"ok": False, "error": str(e), "items": []}), 500

        _progress_route.__name__ = "asmr_player_progress"
        app.route("/api/player/progress", methods=["GET"])(_progress_route)

        def _health_route():
            snap = snapshot()
            return jsonify({"ok": True, "hook": "player_sync_hook", "updated": snap["ts"],
                            "items": len(snap["items"]), "works_scanned": snap["works_scanned"]})

        _health_route.__name__ = "asmr_player_progress_health"
        app.route("/api/player/progress/health", methods=["GET"])(_health_route)
        _installed_app = app
    except Exception:
        pass
    return _cache


if __name__ == "__main__":
    refresh()
    print(json.dumps(snapshot(), ensure_ascii=False, indent=2)[:4000])
