# -*- coding: utf-8 -*-
"""iOS 客户端附加路由（只读、幂等、失败不影响主服务）。

背景：iPad 端要的是「**观看历史 + 进度**」，而现有的 `/api/history` 是**加工历史**
（识别/翻译/烧字幕的产出记录），语义不同。这里按 `交接报告 §12.3.1` 允许的方式
补一个只读聚合接口，把 `playback_progress` 与 `works` 关联起来。

移植方法（Windows）：把本文件放到 `server/` 下，在 `subtitle_web.py` 的
`_start_asr_caps_warmup()` 之后、`if __name__ == '__main__':` 之前加三行：

    try:
        import ios_extra_routes as _ios_routes
        _ios_routes.install(app)
    except Exception:
        pass

不改动任何既有路由；没有本模块时 iOS 端会自动退回到 `/api/history`。
"""
import os

try:
    import text_fix as _tf
except Exception:
    _tf = None


def _disp(s):
    return _tf.fix_display_text(s) if _tf else (s or "")


def _nkey(p):
    return _tf.norm_path_key(p) if _tf else os.path.abspath(p or "")


def _real(p):
    return _tf.resolve_disk_path(p) if _tf else (p or "")

# 作品目录 -> (目录 mtime 签名, 可播放条目数)，避免每次 /api/recent 都重扫
_TRACK_TOTAL_CACHE = {}


def install(app):
    from flask import jsonify, request
    import subtitle_db as db

    api_library_fast_route(app, jsonify, db)
    _install_frame_cover(app, jsonify)
    _install_autoscan(app, jsonify)

    @app.route('/api/recent', methods=['GET'])
    def api_recent():
        """最近观看：按 updated 倒序，附带作品目录，便于 iPad 直接跳转。"""
        try:
            limit = int(request.args.get('limit') or 100)
        except Exception:
            limit = 100
        limit = max(1, min(limit, 300))

        try:
            prog = db.load_playback_progress(None) or {}
        except Exception as e:
            return jsonify({"ok": False, "error": "读取进度失败：%s" % e}), 500

        try:
            works = db.load_works() or []
        except Exception:
            works = []

        # 长路径优先匹配，避免父目录抢先（使用 NFC 规范键避免 macOS NFD/NFC 不匹配）
        wmap = sorted(
            [(_nkey(w.get("folder") or ""), w.get("folder") or "", w.get("name") or "") for w in works],
            key=lambda x: -len(x[0]))

        # —— 每个作品「已播放几条 / 共几条」——
        def _folder_of(a):
            aa = _nkey(a)
            for fk, raw_f, nm in wmap:
                if fk and (aa == fk or aa.startswith(fk + os.sep)):
                    return raw_f, _disp(nm or os.path.basename(raw_f))
            return "", ""

        def _total_of(folder):
            """作品里可播放的条目数（音轨 + 视频），带缓存。"""
            if not folder:
                return 0
            try:
                st = os.stat(folder)
                sig = "%d" % st.st_mtime_ns
            except OSError:
                return 0
            hit = _TRACK_TOTAL_CACHE.get(folder)
            if hit and hit[0] == sig:
                return hit[1]
            try:
                import subtitle_web as sw
                sc = sw._scan_work(folder)
                n = len(sc.get("audios") or []) + len(sc.get("videos") or [])
            except Exception:
                n = 0
            _TRACK_TOTAL_CACHE[folder] = (sig, n)
            return n

        by_folder = {}   # folder -> [rec...]
        for audio, rec in prog.items():
            if not audio:
                continue
            f, _nm = _folder_of(audio)
            by_folder.setdefault(f, []).append(rec)

        def _stats(folder):
            recs = by_folder.get(folder) or []
            total = _total_of(folder)
            played = 0
            all_done = bool(recs) and total > 0
            for r in recs:
                p = float(r.get("position") or 0)
                d = float(r.get("duration") or 0)
                if p > 0:
                    played += 1
                if not (d > 0 and p >= d * 0.95):
                    all_done = False
            if total and played > total:
                played = total
            # 只有「每条进度都算完成」且数量对得上，才算整部看完
            finished = bool(all_done and played >= total)
            return played, total, finished

        items = []
        for audio, rec in prog.items():
            if not audio:
                continue
            pos = float(rec.get("position") or 0)
            dur = float(rec.get("duration") or 0)
            if pos <= 0:
                continue
            folder, work_name = _folder_of(audio)
            played, total, finished = _stats(folder)
            items.append({
                "audio": audio,
                "title": _disp(os.path.basename(audio)),
                "position": pos,
                "duration": dur,
                "updated": rec.get("updated") or "",
                "folder": folder,
                "work": _disp(work_name),
                "exists": os.path.isfile(_real(audio)),
                "played": played,
                "total": total,
                "finished": finished,
            })

        items.sort(key=lambda x: x.get("updated") or "", reverse=True)
        return jsonify({"ok": True, "items": items[:limit], "total": len(items)})


def api_library_fast_route(app, jsonify, db):
    """`GET /api/library/fast` —— 不扫描目录的作品列表。

    为什么需要它：`/api/library/roots` 会逐部作品 os.walk + 解码图片选封面，
    在 NAS（网络盘）上 90 部作品要 140 秒，手机端必然超时。
    这里只读 works / library_roots 两张表，封面统一交给 `/api/workcover`
    （服务端有内存缓存），列表页毫秒级返回。
    """
    import os
    import urllib.parse
    from flask import request

    @app.route('/api/library/fast', methods=['GET'])
    def api_library_fast():
        try:
            works = db.load_works() or []
        except Exception as e:
            return jsonify({"ok": False, "error": "读取作品失败：%s" % e}), 500
        try:
            roots = db.load_library_roots() or []
        except Exception:
            roots = []

        def cover_url(folder):
            q = urllib.parse.quote(folder, safe='')
            return "/api/workcover?folder=%s&size=320" % q

        buckets = {}
        missing = []
        for w in works:
            folder = w.get("folder") or ""
            try:
                exists = os.path.isdir(_real(folder))
            except Exception:
                exists = False
            item = {
                "folder": folder,
                "name": _disp(w.get("name") or os.path.basename(folder)),
                "root": w.get("root") or "",
                "starred": w.get("starred") or 0,
                "exists": exists,
                "edited": bool(w.get("cover")),
                # 封面懒加载：真正挑哪张由 /api/workcover 决定，这里只给 URL
                "cover": {"path": w.get("cover") or "",
                          "source": "user" if w.get("cover") else "auto",
                          "url": cover_url(folder),
                          "url_full": cover_url(folder).replace("size=320", "size=1024")},
            }
            # 磁盘上已经没有的目录（被删/被改名）不要再出现在客户端，
            # 否则点进去必然 404；数据库记录保留，改名后重扫会自动重新关联。
            if not exists:
                missing.append(folder)
                continue
            buckets.setdefault(_nkey(item["root"]), []).append(item)

        out_roots = []
        for r in roots:
            path = r.get("path") or ""
            kids = buckets.pop(_nkey(path), [])
            out_roots.append({
                "path": path,
                "name": r.get("name") or "",
                "display": _disp(r.get("name") or os.path.basename(path)),
                "parent": "",
                "exists": os.path.isdir(_real(path)),
                "count": len(kids),
                "subdirs": len(kids),
                "works": kids,
            })
        # 没有登记库根的孤儿作品，兜底塞进一个虚拟根
        leftovers = [w for v in buckets.values() for w in v]
        if leftovers:
            out_roots.append({
                "path": "", "name": "其他", "display": "其他", "parent": "",
                "exists": True, "count": len(leftovers), "subdirs": len(leftovers),
                "works": leftovers,
            })

        # 注意：不要把数据库原始 works 行也返回——它的 cover 是字符串，
        # 客户端按 Work 解码会 typeMismatch。
        return jsonify({"ok": True, "fast": True,
                        "count": len(works) - len(missing),
                        "missing_count": len(missing),
                        "roots": out_roots})


def _install_frame_cover(app, jsonify):
    """`POST /api/work/framecover` —— 从作品里的某个视频抽一帧当封面。

    为什么需要：作品目录里没有图片时，「自动挑选」只能靠服务端抽帧；
    但有些作品的自动抽帧失败（老 ffmpeg / 冷门编码），用户就没有任何办法换封面。
    这里允许客户端**显式指定**视频与时间点再抽一次。

    body: {"folder": 作品目录, "video": 视频路径, "at": 秒（可选，默认 30）}
    """
    import os
    import subprocess
    import time
    import urllib.parse

    from flask import request

    def _extract(ff, video, at, out):
        # -map 0:v:0 很关键：mkv 里的封面是「attached pic」视频轨，
        # 不显式映射时 -frames:v 1 可能抽不出任何东西。
        # at 为 None 时不带 -ss：伪装成视频的内嵌封面图 seek 会失败。
        cmd = [ff, "-y", "-v", "error"]
        if at is not None and at > 0:
            cmd += ["-ss", str(at)]
        cmd += ["-i", video, "-map", "0:v:0", "-frames:v", "1", "-q:v", "3", out]
        try:
            subprocess.run(cmd, capture_output=True, timeout=120)
        except Exception:
            return False
        return os.path.isfile(out) and os.path.getsize(out) > 0

    @app.route('/api/work/framecover', methods=['POST'])
    def api_work_framecover():
        import subtitle_web as sw

        data = request.get_json(force=True, silent=True) or {}
        folder = os.path.abspath((data.get("folder") or "").strip())
        video = os.path.abspath((data.get("video") or "").strip())
        try:
            at = float(data.get("at") or 30)
        except Exception:
            at = 30.0

        if not folder or not os.path.isdir(folder):
            return jsonify({"ok": False, "error": "作品目录不存在"}), 404
        if not video or not os.path.isfile(video):
            return jsonify({"ok": False, "error": "视频不存在"}), 404
        # 只能在作品目录内
        if not (os.path.normcase(video).startswith(os.path.normcase(folder) + os.sep)
                or os.path.normcase(video) == os.path.normcase(folder)):
            return jsonify({"ok": False, "error": "视频不在该作品目录内"}), 400

        ff = getattr(sw, "CORE", None) and sw.CORE.ffmpeg
        if not ff:
            return jsonify({"ok": False, "error": "服务端没有 ffmpeg，无法抽帧"}), 500

        cache_dir = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "covers")
        os.makedirs(cache_dir, exist_ok=True)
        stem = "%s_%d" % (abs(hash((video, at))) % (10 ** 10), int(time.time()))
        out = os.path.join(cache_dir, "pick_%s.jpg" % stem)

        # 指定时间点可能落在片头/片尾之外，多试几个位置
        for t in (at, max(1, at / 2), 5, 60, 120, None):
            if _extract(ff, video, t, out):
                break
        else:
            return jsonify({"ok": False, "error": "抽帧失败（这个视频可能无法解码）"}), 500

        try:
            sw.shared_db.set_work_cover(folder, out)
        except Exception as e:
            return jsonify({"ok": False, "error": "写入封面失败：%s" % e}), 500
        try:
            sw._COVER_CACHE.pop(folder, None)
        except Exception:
            pass

        q = urllib.parse.quote(folder, safe='')
        return jsonify({"ok": True, "path": out, "source": "frame",
                        "url": "/api/workcover?folder=%s&size=320&t=%d" % (q, int(time.time()))})


def _install_autoscan(app, jsonify):
    """`POST /api/library/autoscan` —— 作品库自动增量更新。

    与桌面端「打开作品库就刷新」等价，但**只重扫有变化的母文件夹**：
    对每个母文件夹取 `mtime` 指纹存到本地状态文件，指纹没变就跳过，
    所以没有新增作品时这个接口几乎零开销（每个根一次 stat）。
    """
    import json
    import os
    import threading
    from flask import request

    STATE = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "root_scan_state.json")
    LOCK = threading.Lock()

    def _load_state():
        try:
            with open(STATE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_state(st):
        try:
            os.makedirs(os.path.dirname(STATE), exist_ok=True)
            with open(STATE, "w", encoding="utf-8") as f:
                json.dump(st, f)
        except Exception:
            pass

    def _sig(path):
        try:
            st = os.stat(path)
            return "%d:%d" % (st.st_mtime_ns, st.st_size)
        except OSError:
            return ""

    @app.route('/api/library/autoscan', methods=['POST'])
    def api_library_autoscan():
        import subtitle_web as sw

        if sw.shared_db is None:
            return jsonify({"ok": False, "error": "作品库模块不可用"}), 500

        data = request.get_json(force=True, silent=True) or {}
        force = bool(data.get("force"))

        with LOCK:
            roots = sw.shared_db.load_library_roots()
            if not roots:
                return jsonify({"ok": True, "scanned": 0, "added": 0, "roots": 0})

            state = _load_state()
            changed = []
            for r in roots:
                p = r.get("path") or ""
                if not os.path.isdir(p):
                    continue
                sig = _sig(p)
                if force or state.get(p) != sig:
                    changed.append(p)

            added = kept = 0
            for p in changed:
                try:
                    res, _dirs = sw._rescan_root(p)
                    added += len(res.get("added") or [])
                    kept += len(res.get("kept") or [])
                    state[p] = _sig(p)
                except Exception as e:
                    sw.CORE.log("自动重扫失败 %s: %s" % (p, e))

            if changed:
                _save_state(state)
                sw._SCAN_CACHE.clear()
                sw._COVER_CACHE.clear()

        return jsonify({"ok": True,
                        "roots": len(roots),
                        "scanned": len(changed),
                        "added": added,
                        "kept": kept,
                        "changed": changed})
