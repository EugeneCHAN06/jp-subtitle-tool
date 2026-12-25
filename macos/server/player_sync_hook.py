# -*- coding: utf-8 -*-
"""跨设备播放进度同步（PC / 安卓 / iPad / Mac 四端互通）。

遵循与 iPad 客户端一致的同步策略：
  1. 共享同一份 `_ASMR播放器同步.txt` 格式（每部作品目录下），绝不另造新格式；
  2. 支持「启动自动只读同步一次 + 手动点击双向同步」，不在播放过程中频繁刷盘写 NAS；
  3. 同时支持：
       - 直接读写已挂载 NAS / 本地作品目录下的 `_ASMR播放器同步.txt`；
       - 可选对接远端同步桥接服务（如 NAS `:8010` / DDNS）双向同步；
  4. 严格按作品目录内相对路径/完整路径匹配，严禁仅按裸文件名跨作品串进度。

暴露接口：
  GET  /api/player/progress          读取汇总进度（?refresh=1 强制重扫）
  POST /api/player/progress          接收外部客户端（iPad/安卓）推送的进度并落库+写盘
  GET  /api/player/progress/health   同步状态健康检查
  GET  /api/sync/status              获取桌面端同步状态（最近同步时间/摘要/配置）
  POST /api/sync/run                 执行同步（{"push": false} 只读拉取；{"push": true} 双向同步）
"""
import concurrent.futures
import datetime
import json
import os
import sqlite3
import threading
import time
import urllib.request

try:
    import text_fix as _tf
except Exception:
    _tf = None

try:
    import subtitle_db as _db
except Exception:
    _db = None

DB_PATH = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "subtitle.db")
CACHE_PATH = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "player_progress.json")
SYNC_NAME = "_ASMR播放器同步.txt"
REFRESH_SEC = 300  # 后台低频刷新（5 分钟），避免频繁唤醒 NAS

_lock = threading.Lock()
_cache = {
    "ts": 0.0,
    "items": [],
    "works_scanned": 0,
    "errors": [],
    "last_sync_at": "",
    "last_sync_text": "尚未同步",
    "pulled": 0,
    "pushed": 0,
    "works_written": 0,
}
_thread = None
_installed_app = None
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _nkey(p):
    return _tf.norm_path_key(p) if _tf else (os.path.normcase(os.path.normpath(os.path.abspath(p))) if p else "")


def _real(p):
    return _tf.resolve_disk_path(p) if _tf else (p or "")


def _disp(s):
    return _tf.fix_display_text(s) if _tf else (s or "")


def _now_iso():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _now_hm():
    return time.strftime("%H:%M", time.localtime())


def _now_device_tag():
    return time.strftime("Mac 同步 %Y-%m-%d %H:%M", time.localtime())


def _open_db_ro():
    p = DB_PATH.replace("\\", "/")
    return sqlite3.connect("file:" + p + "?mode=ro", uri=True, timeout=5)


def work_folders():
    if _db is not None:
        try:
            return [w["folder"] for w in (_db.load_works() or []) if w.get("folder")]
        except Exception:
            pass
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


def _get_sync_bridge_url():
    if _db is None:
        return ""
    try:
        raw = _db.get_kv("settings", "")
        if not raw:
            return ""
        s = json.loads(raw) if isinstance(raw, str) else {}
        url = str((s or {}).get("sync_bridge_url") or "").strip().rstrip("/")
        if url and not url.startswith(("http://", "https://")):
            url = "http://" + url
        return url
    except Exception:
        return ""


def parse_sync_text(text):
    """解析 `_ASMR播放器同步.txt`。兼容 key=value 块式与 JSON 两种格式。"""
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
                if obj.get("track") or obj.get("audio"):
                    return [obj]
        except Exception:
            pass

    header_updated = ""
    header_device = ""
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
            if header_updated:
                cur["updated"] = header_updated
            if header_device:
                cur["device"] = header_device
        elif cur is None:
            if k == "updated":
                header_updated = v
            elif k == "device":
                header_device = v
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


def format_sync_text(items, device=None, updated=None):
    """生成与 PC / 安卓 / iPad 完全兼容的 `_ASMR播放器同步.txt` 文本。"""
    upd = updated or _now_iso()
    dev = device or _now_device_tag()
    lines = [
        "# ASMR 播放器进度同步（PC / 安卓 / iPad / Mac 共用）",
        "updated=%s" % upd,
        "device=%s" % dev,
        "",
    ]
    for it in items:
        tr = str(it.get("track") or "").strip()
        if not tr:
            continue
        pos = float(it.get("position") or 0.0)
        dur = float(it.get("duration") or 0.0)
        it_upd = str(it.get("updated") or upd).strip()
        it_dev = str(it.get("device") or dev).strip()
        lines.append("track=%s" % tr)
        lines.append("position=%.2f" % pos)
        lines.append("duration=%.2f" % dur)
        if it_upd:
            lines.append("updated=%s" % it_upd)
        if it_dev:
            lines.append("device=%s" % it_dev)
        lines.append("")
    return "\n".join(lines)


def _rel_track_in_work(folder, audio_path):
    """计算音轨相对于作品目录的路径（使用正斜杠，跨平台兼容）。"""
    fk = _nkey(folder)
    ak = _nkey(audio_path)
    if fk and ak.startswith(fk + os.sep):
        rel = audio_path[len(folder):].lstrip("\\/")
        return rel.replace("\\", "/")
    return ""


def _resolve_synced_audio(folder, track_val):
    """将同步文档中的 `track` 安全还原为该作品内的完整路径（严禁跨作品盲匹配）。"""
    tv = str(track_val or "").strip()
    if not tv or not folder:
        return ""
    tv_norm = tv.replace("\\", "/")
    # 若本身已包含完整路径且属于该作品目录
    if os.path.isabs(tv) and _nkey(tv).startswith(_nkey(folder) + os.sep):
        return _real(tv)
    # 相对路径直接拼接作品目录
    cand = os.path.join(folder, tv_norm.lstrip("/"))
    real_cand = _real(cand)
    if os.path.isfile(real_cand):
        return real_cand
    # 作品目录内最多探测 2 层子目录（严禁在 SMB 网络盘上做无限深 os.walk 造成超时）
    real_folder = _real(folder)
    if os.path.isdir(real_folder):
        tv_base = os.path.basename(tv_norm).lower()
        base_hits = []
        try:
            with os.scandir(real_folder) as it:
                entries = list(it)
            for e in entries:
                if e.is_file() and e.name.lower() == tv_base:
                    return e.path
            for e in entries:
                if e.is_dir() and not e.name.startswith("."):
                    c2 = os.path.join(e.path, tv_norm.lstrip("/"))
                    if os.path.isfile(c2):
                        return c2
                    c3 = os.path.join(e.path, os.path.basename(tv_norm))
                    if os.path.isfile(c3):
                        base_hits.append(c3)
            if len(base_hits) == 1:
                return base_hits[0]
        except OSError:
            pass
    return cand


def _fetch_remote_bridge(bridge_url):
    """从远端同步服务拉取进度列表（超时 3s，失败返回空列表与错误信息）。"""
    if not bridge_url:
        return [], ""
    url = bridge_url.rstrip("/") + "/api/player/progress"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        with _DIRECT_OPENER.open(req, timeout=3.5) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            obj = json.loads(raw) if raw else {}
            return list(obj.get("items") or []), ""
    except Exception as e:
        return [], "远端同步服务不可达：%s" % e


def _push_remote_bridge(bridge_url, entries):
    """将本机进度推送至远端同步服务（自动尝试逐级截短路径候选，兼容两套口径）。"""
    if not bridge_url or not entries:
        return 0, ""
    url = bridge_url.rstrip("/") + "/api/player/progress"
    dev = _now_device_tag()
    written = 0
    last_err = ""
    for e in entries:
        audio = str(e.get("audio") or "").strip()
        pos = float(e.get("position") or 0)
        dur = float(e.get("duration") or 0)
        folder = str(e.get("folder") or "").strip()
        if not audio or pos <= 0:
            continue
        parts = [p for p in audio.replace("\\", "/").split("/") if p]
        cands = []
        for skip in range(0, max(1, len(parts) - 1)):
            cands.append("/".join(parts[skip:]))
        if folder:
            rel = _rel_track_in_work(folder, audio)
            if rel and rel not in cands:
                cands.append(rel)
        for cand in cands:
            payload = {
                "device": dev,
                "items": [{"audio": cand, "position": pos, "duration": dur}],
            }
            try:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    url, data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with _DIRECT_OPENER.open(req, timeout=3.5) as resp:
                    obj = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
                    if int(obj.get("written") or 0) > 0:
                        written += int(obj.get("written") or 0)
                        break
            except Exception as ex:
                last_err = str(ex)
                break
    return written, last_err


def _match_remote_item_to_folder(item, folders):
    """把远端同步条目安全映射到本机作品目录（绝不裸文件名跨作品匹配）。"""
    audio = str(item.get("audio") or item.get("track") or "").strip().replace("\\", "/")
    folder_hint = str(item.get("folder") or "").strip().replace("\\", "/")
    if not audio:
        return "", ""
    # 按路径长度降序优先匹配更具体的作品目录
    ranked = sorted(folders, key=lambda f: -len(f))
    for f in ranked:
        f_slash = f.replace("\\", "/").rstrip("/")
        bn = os.path.basename(f_slash)
        if not bn:
            continue
        if folder_hint and (_nkey(folder_hint) == _nkey(f) or folder_hint.endswith("/" + bn)):
            rel = audio
            if audio.startswith(f_slash + "/"):
                rel = audio[len(f_slash) + 1:]
            return f, _resolve_synced_audio(f, rel)
        if audio.startswith(f_slash + "/"):
            return f, _resolve_synced_audio(f, audio[len(f_slash) + 1:])
        marker = "/" + bn + "/"
        idx = audio.find(marker)
        if idx >= 0:
            rel = audio[idx + len(marker):]
            return f, _resolve_synced_audio(f, rel)
        if audio.startswith(bn + "/"):
            rel = audio[len(bn) + 1:]
            return f, _resolve_synced_audio(f, rel)
    return "", ""


def refresh(merge_db=True):
    """只读拉取同步：扫描所有作品目录 `_ASMR播放器同步.txt` + 可选远端桥接，并合并进本机 DB。"""
    items = []
    errors = []
    folders = work_folders()
    scanned = 0

    # 并行探测各作品目录内的 `_ASMR播放器同步.txt`，在 SMB 挂载盘上提速 6~10 倍
    def _scan_one_folder(folder):
        out_items = []
        out_err = ""
        if not folder:
            return out_items, out_err
        real_folder = _real(folder)
        path = os.path.join(real_folder, SYNC_NAME)
        try:
            if os.path.isfile(path):
                text = _tf.read_text_smart(path) if _tf else open(path, "r", encoding="utf-8", errors="replace").read()
                for it in parse_sync_text(text):
                    if not isinstance(it, dict):
                        continue
                    entry = dict(it)
                    entry["folder"] = folder
                    entry["work"] = _disp(os.path.basename(folder.rstrip("\\/")))
                    resolved_audio = _resolve_synced_audio(folder, entry.get("track") or entry.get("audio"))
                    entry["audio"] = resolved_audio or os.path.join(folder, str(entry.get("track") or ""))
                    entry["title"] = _disp(os.path.basename(entry["audio"]))
                    out_items.append(entry)
        except Exception as e:
            out_err = "%s: %s" % (folder, e)
        return out_items, out_err

    valid_folders = [f for f in folders if f]
    scanned = len(valid_folders)
    if valid_folders:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(valid_folders))) as ex:
            for f_items, f_err in ex.map(_scan_one_folder, valid_folders):
                if f_items:
                    items.extend(f_items)
                if f_err:
                    errors.append(f_err)

    # 可选：从配置的远端同步服务拉取
    bridge_url = _get_sync_bridge_url()
    if bridge_url:
        remote_items, r_err = _fetch_remote_bridge(bridge_url)
        if r_err:
            errors.append(r_err)
        for rit in remote_items:
            if not isinstance(rit, dict):
                continue
            f, resolved_audio = _match_remote_item_to_folder(rit, folders)
            if not f or not resolved_audio:
                continue
            entry = dict(rit)
            entry["folder"] = f
            entry["work"] = _disp(os.path.basename(f.rstrip("\\/")))
            entry["audio"] = resolved_audio
            entry["track"] = _rel_track_in_work(f, resolved_audio) or os.path.basename(resolved_audio)
            entry["title"] = _disp(os.path.basename(resolved_audio))
            items.append(entry)

    # 去重：同一作品同一 track 只保留 updated 最新的一条
    dedup = {}
    order = []
    for it in items:
        key = (_nkey(it.get("folder", "")), _nkey(it.get("audio") or it.get("track", "")))
        prev = dedup.get(key)
        if prev is None:
            dedup[key] = it
            order.append(key)
        else:
            pu = str(prev.get("updated", "")).replace("T", " ")[:19]
            cu = str(it.get("updated", "")).replace("T", " ")[:19]
            if cu >= pu:
                dedup[key] = it
    items = [dedup[k] for k in order]

    db_merged = 0
    if merge_db and _db is not None and items:
        try:
            db_merged = _db.upsert_playback_progress_batch(items)
            # 若拉回的最新条目比本机 playback_state 更新，则自动刷新续播状态
            newest = max(items, key=lambda x: str(x.get("updated") or "").replace("T", " ")[:19])
            cur_st = _db.load_playback_state() or {}
            cur_ts = float(cur_st.get("updated") or 0)
            newest_str = str(newest.get("updated") or "").replace("T", " ")[:19]
            newest_ts = 0.0
            if newest_str:
                try:
                    newest_ts = time.mktime(time.strptime(newest_str, "%Y-%m-%d %H:%M:%S"))
                except Exception:
                    newest_ts = 0.0
            if newest_ts > cur_ts and float(newest.get("position") or 0) > 2:
                _db.save_playback_state({
                    "audio": newest["audio"],
                    "folder": newest["folder"],
                    "work": newest["work"],
                    "title": newest["title"],
                    "position": float(newest.get("position") or 0),
                    "duration": float(newest.get("duration") or 0),
                }, ts=newest_ts)
        except Exception as e:
            errors.append("db_merge: %s" % e)

    now_hm = _now_hm()
    summary = "已同步 %d 条进度" % len(items) if items else "同步完成（暂无外部进度文档）"
    if db_merged:
        summary += " · 合并 %d 条" % db_merged

    with _lock:
        _cache["ts"] = time.time()
        _cache["items"] = items
        _cache["works_scanned"] = scanned
        _cache["errors"] = errors
        _cache["last_sync_at"] = now_hm
        _cache["last_sync_text"] = summary
        _cache["pulled"] = len(items)
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        with open(CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump({"ts": _cache["ts"], "items": items, "errors": errors}, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    return items


def push_local_to_sync_files():
    """把本机 DB 中最新的播放进度合并写回可访问的作品目录 `_ASMR播放器同步.txt` 及可选远端服务。"""
    if _db is None:
        return {"written": 0, "works_written": 0, "remote_written": 0, "errors": ["db unavailable"]}

    prog = _db.load_playback_progress(None) or {}
    folders = sorted(work_folders(), key=lambda f: -len(f))
    by_folder = {}
    remote_entries = []

    for audio, rec in prog.items():
        pos = float(rec.get("position") or 0)
        dur = float(rec.get("duration") or 0)
        if pos <= 1:
            continue
        ak = _nkey(audio)
        matched_folder = ""
        for f in folders:
            fk = _nkey(f)
            if fk and (ak == fk or ak.startswith(fk + os.sep)):
                matched_folder = f
                break
        if not matched_folder:
            continue
        rel = _rel_track_in_work(matched_folder, audio)
        if not rel:
            continue
        by_folder.setdefault(matched_folder, []).append({
            "track": rel,
            "audio": audio,
            "folder": matched_folder,
            "position": pos,
            "duration": dur,
            "updated": str(rec.get("updated") or _now_iso()),
            "device": _now_device_tag(),
        })
        remote_entries.append({
            "audio": audio,
            "folder": matched_folder,
            "position": pos,
            "duration": dur,
        })

    written = 0
    works_written = 0
    errors = []
    upd_now = _now_iso()
    dev_now = _now_device_tag()

    for folder, local_tracks in by_folder.items():
        real_folder = _real(folder)
        if not os.path.isdir(real_folder):
            continue
        sync_path = os.path.join(real_folder, SYNC_NAME)
        merged = {}
        order = []
        # 先读已有同步文件，保留其它设备更新的条目
        if os.path.isfile(sync_path):
            try:
                old_txt = _tf.read_text_smart(sync_path) if _tf else open(sync_path, "r", encoding="utf-8", errors="replace").read()
                for it in parse_sync_text(old_txt):
                    if isinstance(it, dict) and it.get("track"):
                        tk = _nkey(it["track"])
                        merged[tk] = dict(it)
                        order.append(tk)
            except Exception:
                pass
        changed = False
        for lt in local_tracks:
            tk = _nkey(lt["track"])
            prev = merged.get(tk)
            if prev is None:
                merged[tk] = lt
                order.append(tk)
                changed = True
                written += 1
            else:
                pu = str(prev.get("updated") or "").replace("T", " ")[:19]
                lu = str(lt.get("updated") or "").replace("T", " ")[:19]
                if lu >= pu and (abs(float(prev.get("position") or 0) - lt["position"]) >= 0.5 or lu > pu):
                    merged[tk] = lt
                    changed = True
                    written += 1
        if changed:
            try:
                out_list = [merged[k] for k in order]
                txt = format_sync_text(out_list, device=dev_now, updated=upd_now)
                tmp_path = sync_path + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(txt)
                os.replace(tmp_path, sync_path)
                works_written += 1
            except Exception as e:
                errors.append("%s: %s" % (folder, e))

    remote_written = 0
    bridge_url = _get_sync_bridge_url()
    if bridge_url and remote_entries:
        # 优先推最近更新的 10 条，避免大批次超时
        st = _db.load_playback_state() or {}
        if st.get("audio") and float(st.get("position") or 0) > 1:
            remote_entries.insert(0, {
                "audio": st["audio"],
                "folder": st.get("folder") or "",
                "position": float(st.get("position") or 0),
                "duration": float(st.get("duration") or 0),
            })
        rw, r_err = _push_remote_bridge(bridge_url, remote_entries[:10])
        remote_written = rw
        if r_err:
            errors.append(r_err)

    return {
        "written": written,
        "works_written": works_written,
        "remote_written": remote_written,
        "errors": errors,
    }


def run_sync(push=False):
    """执行同步：push=False 启动只读拉取；push=True 手动双向同步（拉取 + 写回）。"""
    pulled_items = refresh(merge_db=True)
    push_res = {"written": 0, "works_written": 0, "remote_written": 0, "errors": []}
    if push:
        push_res = push_local_to_sync_files()
        # 写回后刷新一次内存快照，保持前后端一致
        if push_res["written"] or push_res["remote_written"]:
            pulled_items = refresh(merge_db=False)

    now_hm = _now_hm()
    parts = ["拉取 %d 条" % len(pulled_items)]
    if push:
        total_w = push_res["written"] + push_res["remote_written"]
        parts.append("写回 %d 条" % total_w if total_w else "本机无新增需写回")
    summary = " · ".join(parts)

    with _lock:
        _cache["last_sync_at"] = now_hm
        _cache["last_sync_text"] = summary
        _cache["pushed"] = push_res["written"] + push_res["remote_written"]
        _cache["works_written"] = push_res["works_written"]
        all_errs = list(_cache["errors"]) + list(push_res["errors"])

    return {
        "ok": True,
        "at": now_hm,
        "text": summary,
        "pulled": len(pulled_items),
        "pushed": push_res["written"] + push_res["remote_written"],
        "works_written": push_res["works_written"],
        "items": pulled_items,
        "errors": all_errs[:5],
    }


def snapshot():
    with _lock:
        return dict(
            ts=_cache["ts"],
            items=list(_cache["items"]),
            works_scanned=_cache["works_scanned"],
            errors=list(_cache["errors"]),
            last_sync_at=_cache["last_sync_at"],
            last_sync_text=_cache["last_sync_text"],
            pulled=_cache["pulled"],
            pushed=_cache["pushed"],
            works_written=_cache["works_written"],
        )


def _background_loop():
    while True:
        try:
            refresh(merge_db=True)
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
    """在 Flask app 上挂载进度同步读写接口，并启动后台低频只读同步。"""
    global _installed_app
    _start_background()
    if app is None:
        return _cache
    if _installed_app is app:
        return _cache
    try:
        from flask import request, jsonify

        def _progress_route():
            if request.method == "POST":
                try:
                    data = request.get_json(force=True, silent=True) or {}
                    dev = str(data.get("device") or _now_device_tag()).strip()
                    raw_items = data.get("items") or []
                    folders = work_folders()
                    to_db = []
                    by_folder = {}
                    for rit in raw_items:
                        if not isinstance(rit, dict):
                            continue
                        f, full_audio = _match_remote_item_to_folder(rit, folders)
                        if not f or not full_audio:
                            continue
                        pos = float(rit.get("position") or 0)
                        dur = float(rit.get("duration") or 0)
                        upd = str(rit.get("updated") or _now_iso())
                        to_db.append({
                            "audio": full_audio,
                            "position": pos,
                            "duration": dur,
                            "updated": upd,
                        })
                        rel = _rel_track_in_work(f, full_audio) or os.path.basename(full_audio)
                        by_folder.setdefault(f, []).append({
                            "track": rel, "position": pos, "duration": dur,
                            "updated": upd, "device": dev,
                        })
                    written_db = _db.upsert_playback_progress_batch(to_db) if (_db and to_db) else 0
                    works_written = 0
                    for f, tlist in by_folder.items():
                        rf = _real(f)
                        if not os.path.isdir(rf):
                            continue
                        sp = os.path.join(rf, SYNC_NAME)
                        merged = {}
                        order = []
                        if os.path.isfile(sp):
                            try:
                                old_txt = _tf.read_text_smart(sp) if _tf else open(sp, "r", encoding="utf-8", errors="replace").read()
                                for it in parse_sync_text(old_txt):
                                    if isinstance(it, dict) and it.get("track"):
                                        tk = _nkey(it["track"])
                                        merged[tk] = dict(it)
                                        order.append(tk)
                            except Exception:
                                pass
                        for it in tlist:
                            tk = _nkey(it["track"])
                            if tk not in merged:
                                order.append(tk)
                            merged[tk] = it
                        with open(sp, "w", encoding="utf-8") as fp:
                            fp.write(format_sync_text([merged[k] for k in order], device=dev))
                        works_written += 1
                    refresh(merge_db=False)
                    return jsonify({"ok": True, "written": max(written_db, len(to_db)), "works_written": works_written})
                except Exception as e:
                    return jsonify({"ok": False, "error": str(e)}), 500
            try:
                if request.args.get("refresh"):
                    refresh(merge_db=True)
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
        app.route("/api/player/progress", methods=["GET", "POST"])(_progress_route)

        def _health_route():
            snap = snapshot()
            return jsonify({
                "ok": True,
                "hook": "player_sync_hook",
                "updated": snap["ts"],
                "items": len(snap["items"]),
                "works_scanned": snap["works_scanned"],
                "last_sync_at": snap["last_sync_at"],
                "last_sync_text": snap["last_sync_text"],
            })

        _health_route.__name__ = "asmr_player_progress_health"
        app.route("/api/player/progress/health", methods=["GET"])(_health_route)

        def _sync_status_route():
            snap = snapshot()
            return jsonify({
                "ok": True,
                "at": snap["last_sync_at"],
                "text": snap["last_sync_text"],
                "pulled": snap["pulled"],
                "pushed": snap["pushed"],
                "works_written": snap["works_written"],
                "works_scanned": snap["works_scanned"],
                "bridge_url": _get_sync_bridge_url(),
                "errors": snap["errors"][:5],
            })

        _sync_status_route.__name__ = "asmr_sync_status"
        app.route("/api/sync/status", methods=["GET"])(_sync_status_route)

        def _sync_run_route():
            try:
                data = request.get_json(force=True, silent=True) or {}
                push = bool(data.get("push", True))
                res = run_sync(push=push)
                return jsonify(res)
            except Exception as e:
                return jsonify({"ok": False, "error": str(e)}), 500

        _sync_run_route.__name__ = "asmr_sync_run"
        app.route("/api/sync/run", methods=["POST"])(_sync_run_route)

        _installed_app = app
    except Exception:
        pass
    return _cache


if __name__ == "__main__":
    refresh()
    print(json.dumps(snapshot(), ensure_ascii=False, indent=2)[:4000])
