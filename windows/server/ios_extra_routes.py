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


def install(app):
    from flask import jsonify, request
    import subtitle_db as db

    @api_library_fast_route(app, jsonify, db)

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

        # 长路径优先匹配，避免父目录抢先
        wmap = sorted(
            [(os.path.abspath(w.get("folder") or ""), w.get("name") or "") for w in works],
            key=lambda x: -len(x[0]))

        items = []
        for audio, rec in prog.items():
            if not audio:
                continue
            pos = float(rec.get("position") or 0)
            dur = float(rec.get("duration") or 0)
            if pos <= 0:
                continue
            folder, work_name = "", ""
            a = os.path.abspath(audio)
            for f, nm in wmap:
                if f and (a == f or a.startswith(f + os.sep)):
                    folder, work_name = f, nm or os.path.basename(f)
                    break
            items.append({
                "audio": audio,
                "title": os.path.basename(audio),
                "position": pos,
                "duration": dur,
                "updated": rec.get("updated") or "",
                "folder": folder,
                "work": work_name,
                "exists": os.path.isfile(audio),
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
        for w in works:
            folder = w.get("folder") or ""
            try:
                exists = os.path.isdir(folder)
            except Exception:
                exists = False
            item = {
                "folder": folder,
                "name": w.get("name") or os.path.basename(folder),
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
            buckets.setdefault(item["root"], []).append(item)

        out_roots = []
        for r in roots:
            path = r.get("path") or ""
            kids = buckets.pop(path, [])
            out_roots.append({
                "path": path,
                "name": r.get("name") or "",
                "display": r.get("name") or os.path.basename(path),
                "parent": "",
                "exists": True,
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
        return jsonify({"ok": True, "fast": True, "count": len(works),
                        "roots": out_roots})
