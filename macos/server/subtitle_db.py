# -*- coding: utf-8 -*-
"""
共享数据库：桌面版(subtitle_desktop.py) 与 网页版(subtitle_web.py) 共用同一份数据。
两者其实是同一个 Flask 后端，所以这里只是把「一份数据给多个入口用」这件事集中起来。
数据保存在本机 SQLite：~/.subtitle_tool/subtitle.db
首次使用会自动把旧版 JSON 文件迁移进来（原文件保留不删）。
"""
import os
import json
import sqlite3
import threading
import time
import unicodedata

try:
    import text_fix as _tf
except Exception:
    _tf = None

DATA_DIR = os.path.join(os.path.expanduser("~"), ".subtitle_tool")
DB_PATH = os.path.join(DATA_DIR, "subtitle.db")
OVERLAY_FILE = os.path.join(DATA_DIR, "overlay_settings.json")
FONTS_DIR = os.path.join(DATA_DIR, "fonts")

_lock = threading.Lock()

# ----------------------------------------------------------------------
# 连接复用（每个线程一条）
# ----------------------------------------------------------------------
# ⭐ 实测（2026-10-10，本机 Windows）：`sqlite3.connect()` + PRAGMA + close
# 一次要 **96 ms**（跟 synchronous=FULL/NORMAL/OFF 无关 —— 就是建连接的代价），
# 而复用同一条连接跑 20 次查询是 **0.0 ms**。
# 一次作品库刷新会调几百次数据访问 → 原样是 60 秒，复用后是亚秒级。
#
# 为什么按线程存：本项目的 sqlite 连接全部在 `_lock` 保护下用，
# 但 Flask 是多线程的，一条连接给多个线程共用仍要跨线程串行化；
# 每线程一条最省事，也避免 `check_same_thread` 的坑。
# 写操作仍在 `_lock` 内完成，WAL 模式下多连接并发读没有冲突。
_tls = threading.local()


def _connect():
    conn = getattr(_tls, "conn", None)
    if conn is not None:
        return conn
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    _tls.conn = conn
    return conn


def _release(conn):
    """归还连接（**不真关**）。

    原来的每个 `finally: conn.close()` 都改成调用它 —— 关掉就等于丢掉缓存，
    下一次又付 96 ms 建连。连接的生命周期交给进程/线程，需要强制落地时用
    `close_conn()`。
    """
    if conn is None:
        return
    try:
        if conn.in_transaction:
            conn.commit()
    except Exception:
        pass


def close_conn():
    """关掉当前线程的连接（进程退出、或需要让 WAL 落盘时用）。"""
    conn = getattr(_tls, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        _tls.conn = None


_init_done = False          # 进程内已建表（见 init_db 的注释）
# 2026-11-30：v2 = 新增 `playback_progress`（播放进度 / 断点续播）表。
# ⚠️ 加表/加列时必须**同时**把版本号 +1：`init_db` 只在版本号不同时才跑
# `_migrate`（老库的 kv.schema_version 还是 1 的话，新表不会被建出来，
# 之后每次写进度都会报「no such table」）。_migrate 里的 DDL 全是幂等写法，
# 重跑一次无副作用。
SCHEMA_VERSION = 2


def init_db():
    """建表 / 补列 / 迁移。

    ⚠️ 这个函数被**每一次**数据访问在最前面调（`get_work` / `load_works` / …），
    本身要跑十几条 DDL + ALTER。实测一次约 90~220 ms，而一次作品库刷新会调几百次
    → 界面刷新能慢到 60 秒（2026-10-10 实测：64 部作品 × get_work 各 203 ms）。

    所以：进程内只做一次。之后靠 `SCHEMA_VERSION` 记在 kv 里 ——
    版本号一致就整段跳过，只有换了新版程序（版本号不同）才会重跑一遍迁移。
    """
    global _init_done
    if _init_done:
        return
    with _lock:
        if _init_done:
            return
        conn = _connect()
        try:
            row = None
            try:
                row = conn.execute("SELECT value FROM kv WHERE key='schema_version'").fetchone()
            except Exception:
                row = None                   # kv 表还不存在 = 全新库，必须建
            if row and str(row[0]) == str(SCHEMA_VERSION):
                _init_done = True
                return
            _migrate(conn)
            try:
                conn.execute("INSERT OR REPLACE INTO kv (key, value) VALUES ('schema_version', ?)",
                             (str(SCHEMA_VERSION),))
                conn.commit()
            except Exception:
                pass
            _init_done = True
        finally:
            _release(conn)


def _migrate(conn):
    """真正的建表/补列。只在 init_db 判定需要时跑。"""
    conn.execute("CREATE TABLE IF NOT EXISTS playlist (audio TEXT PRIMARY KEY, srt TEXT, cover TEXT)")
    # 旧表迁移：补充 cover 列（无 cover 列的旧库）
    try:
        conn.execute("ALTER TABLE playlist ADD COLUMN cover TEXT DEFAULT ''")
    except Exception:
        pass
    # 星标（收藏）
    try:
        conn.execute("ALTER TABLE playlist ADD COLUMN starred INTEGER DEFAULT 0")
    except Exception:
        pass
    conn.execute("CREATE TABLE IF NOT EXISTS history ("
                 "audio TEXT PRIMARY KEY, title TEXT, srt TEXT, mp4 TEXT, mkv TEXT, mp3 TEXT, date TEXT)")
    # 旧表迁移：产物布局（'' 常规 / 'archive' 视频归档）。
    # ⚠️ 这两列是「视频归档」模式判断「这条音轨做完没」的**唯一依据**
    # （`subtitle_web._archive_done_set()` 只认 layout=='archive' 的记录）。
    # 少了它们 → 归档任务会把全库无限重做（2026-09-16 踩到）。
    try:
        conn.execute("ALTER TABLE history ADD COLUMN layout TEXT DEFAULT ''")
    except Exception:
        pass
    # 本轮产物清单（JSON 数组字符串）—— MP3/MKV/MP4 之外的其它落点
    try:
        conn.execute("ALTER TABLE history ADD COLUMN outputs TEXT DEFAULT ''")
    except Exception:
        pass
    conn.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT)")
    # 用户自建收藏夹（播放列表）
    conn.execute("CREATE TABLE IF NOT EXISTS collections ("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, "
                 "created TEXT, sort INTEGER DEFAULT 0)")
    conn.execute("CREATE TABLE IF NOT EXISTS collection_items ("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, collection_id INTEGER NOT NULL, "
                 "audio TEXT NOT NULL, sort INTEGER DEFAULT 0)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ci_coll ON collection_items(collection_id)")
    # 作品库：母文件夹下的每一个一级子文件夹 = 一部作品
    #   folder 作品目录绝对路径 / root 所属母文件夹 / name 显示名
    #   cover 用户指定封面（空 = 自动挑选子文件夹内图片）/ sort 排序
    conn.execute("CREATE TABLE IF NOT EXISTS works ("
                 "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                 "folder TEXT NOT NULL UNIQUE, "
                 "root TEXT DEFAULT '', "
                 "name TEXT DEFAULT '', "
                 "cover TEXT DEFAULT '', "
                 "starred INTEGER DEFAULT 0, "
                 "sort INTEGER DEFAULT 0, "
                 "created TEXT, "
                 "updated TEXT)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_works_root ON works(root)")
    # 母文件夹（可以有多个，界面上每个是一组、可折叠）
    #   path 母文件夹绝对路径 / name 显示名（空则取目录名）
    #   collapsed 折叠状态（服务端也存一份，手机/桌面共享）
    conn.execute("CREATE TABLE IF NOT EXISTS library_roots ("
                 "path TEXT PRIMARY KEY, "
                 "name TEXT DEFAULT '', "
                 "collapsed INTEGER DEFAULT 0, "
                 "sort INTEGER DEFAULT 0, "
                 "created TEXT)")
    # 播放进度（2026-11-30 新增，需求「播放记录要记到秒、能续播」）
    #   audio    音轨绝对路径（与 playlist.audio 同口径）
    #   position 上次听到第几秒（REAL —— 需求明确要求精确到秒，不能用整数字段）
    #   duration 音轨总时长（秒；0 = 未知）
    #   updated  写入时间（ISO 文本，人读 + 前端展示排序）
    # 只增表不改旧表：playlist 的既有列一律不动。
    conn.execute("CREATE TABLE IF NOT EXISTS playback_progress ("
                 "audio TEXT PRIMARY KEY, "
                 "position REAL DEFAULT 0, "
                 "duration REAL DEFAULT 0, "
                 "updated TEXT DEFAULT '')")
    # 旧版只支持一个母文件夹（存在 kv 里）→ 迁移成多根表里的一条
    try:
        n = conn.execute("SELECT COUNT(*) FROM library_roots").fetchone()[0]
        if not n:
            row = conn.execute(
                "SELECT value FROM kv WHERE key=?", (LIBRARY_ROOT_KEY,)).fetchone()
            legacy = (row[0] if row else "") or ""
            if legacy.strip():
                conn.execute(
                    "INSERT OR IGNORE INTO library_roots (path, name, collapsed, sort, created) "
                    "VALUES (?, '', 0, 1, " + "(datetime('now','localtime')))",
                    (os.path.abspath(legacy.strip()),))
    except Exception:
        pass
    conn.commit()


# ---------------- 播放列表 ----------------
def load_playlist():
    init_db()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute("SELECT audio, srt, cover FROM playlist ORDER BY rowid").fetchall()
            return [(r[0], r[1], r[2] if r[2] else "") for r in rows]
        finally:
            _release(conn)


def save_playlist(pairs):
    init_db()
    with _lock:
        conn = _connect()
        try:
            # 保留已有的星标：整表重写前先记住
            old_star = {r[0]: r[1] for r in
                        conn.execute("SELECT audio, COALESCE(starred,0) FROM playlist").fetchall()}
            conn.execute("DELETE FROM playlist")
            rows = [(p[0], p[1], p[2] if len(p) > 2 else "",
                     int(p[3]) if len(p) > 3 else old_star.get(p[0], 0)) for p in pairs]
            conn.executemany(
                "INSERT INTO playlist (audio, srt, cover, starred) VALUES (?, ?, ?, ?)", rows)
            conn.commit()
        finally:
            _release(conn)


# ---------------- 播放进度 / 断点续播（2026-11-30 新增） ----------------
# 契约见 PLAN.md 第 3 节：
#   · kv `playback_state` 存「整份播放状态」（当前音轨 / 队列 / 模式 / 位置…）；
#   · 新表 `playback_progress` 存每条音轨的播放位置（秒级），供播放列表逐行显示进度、
#     也方便以后做「只看听过的」之类查询。
# ⚠️ 两张都只增不改：playlist 表既有列一个都不动。
PLAYBACK_STATE_KEY = "playback_state"


def _as_float(v, default=0.0):
    """宽容转 float：前端可能传 null / "" / 字符串，别让坏值把状态整条写坏。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    if f != f or f in (float("inf"), float("-inf")):   # NaN / inf
        return default
    return f


def load_playback_state():
    """整份播放状态（kv `playback_state`）。无记录 / 坏 JSON → None。"""
    raw = get_kv(PLAYBACK_STATE_KEY, None)
    if not raw:
        return None
    try:
        obj = json.loads(raw)
    except Exception:
        return None
    return obj if isinstance(obj, dict) else None


def save_playback_state(state, ts=None):
    """保存整份播放状态，并把当前音轨进度 upsert 进 `playback_progress`。

    返回 (epoch_ts, 落库后的 state)。kv 与明细表**一次写完**：
    前端只 POST 一次，`/api/playback/state` 和 `/api/playlist` 的口径就不会打架。
    位置做边界收敛（<0 → 0；超过 duration → duration），避免脏值让「继续播放」跳飞。
    """
    init_db()
    if not isinstance(state, dict):
        state = {}
    ts = _as_float(ts, 0.0) or time.time()
    state = dict(state)
    state["updated"] = ts
    audio = str(state.get("audio") or "").strip()
    pos = _as_float(state.get("position"), 0.0)
    dur = _as_float(state.get("duration"), 0.0)
    if pos < 0:
        pos = 0.0
    if dur < 0:
        dur = 0.0
    if dur and pos > dur:
        pos = dur
    state["position"] = pos
    state["duration"] = dur
    updated_iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
    with _lock:
        conn = _connect()
        try:
            conn.execute("INSERT INTO kv (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (PLAYBACK_STATE_KEY, json.dumps(state, ensure_ascii=False)))
            if audio:
                conn.execute(
                    "INSERT INTO playback_progress (audio, position, duration, updated) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(audio) DO UPDATE SET "
                    "position=excluded.position, duration=excluded.duration, "
                    "updated=excluded.updated",
                    (audio, pos, dur, updated_iso))
            conn.commit()
        finally:
            _release(conn)
    return ts, state


def load_playback_progress(audios=None):
    """批量读每音轨进度：{audio: {"position": 秒, "duration": 秒, "updated": "YYYY-MM-DD HH:MM:SS"}}。

    audios=None 读全表（几千行量级，一次读回没问题）；给了列表就只查这些
    （分批发 IN，避开 SQLite 999 个变量的上限）。
    """
    init_db()
    with _lock:
        conn = _connect()
        try:
            out = {}

            def _take(rows):
                for a, pos, dur, upd in rows:
                    out[a] = {"position": float(pos or 0),
                              "duration": float(dur or 0),
                              "updated": upd or ""}

            if audios is None:
                _take(conn.execute("SELECT audio, position, duration, updated "
                                   "FROM playback_progress").fetchall())
                return out
            wanted = [str(a) for a in audios if a]
            for i in range(0, len(wanted), 800):
                chunk = wanted[i:i + 800]
                ph = ",".join("?" * len(chunk))
                _take(conn.execute("SELECT audio, position, duration, updated "
                                   "FROM playback_progress WHERE audio IN (" + ph + ")",
                                   chunk).fetchall())
            return out
        finally:
            _release(conn)


def upsert_playback_progress_batch(entries):
    """批量合并播放进度（用于与 NAS / iPad 同步，仅当新记录时间戳较新或位置更新时写入）。

    entries: [{"audio": str, "position": float, "duration": float, "updated": str}]
    返回实际更新/写入的条数。
    """
    init_db()
    if not entries:
        return 0
    written = 0
    with _lock:
        conn = _connect()
        try:
            existing = {}
            for a, pos, dur, upd in conn.execute(
                "SELECT audio, position, duration, updated FROM playback_progress"
            ).fetchall():
                existing[_norm_key(a)] = (a, float(pos or 0), float(dur or 0), str(upd or ""))

            for it in entries:
                if not isinstance(it, dict):
                    continue
                audio = str(it.get("audio") or "").strip()
                if not audio:
                    continue
                pos = max(0.0, _as_float(it.get("position"), 0.0))
                dur = max(0.0, _as_float(it.get("duration"), 0.0))
                if dur and pos > dur:
                    pos = dur
                upd = str(it.get("updated") or "").strip()
                if not upd:
                    upd = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
                upd_norm = upd.replace("T", " ")[:19]
                k = _norm_key(audio)
                prev = existing.get(k)
                if prev is not None:
                    prev_audio, prev_pos, prev_dur, prev_upd = prev
                    prev_norm = prev_upd.replace("T", " ")[:19]
                    if prev_norm and upd_norm and prev_norm > upd_norm and prev_pos > 0:
                        continue
                    if prev_norm == upd_norm and abs(prev_pos - pos) < 0.5:
                        continue
                    target_audio = prev_audio
                else:
                    target_audio = audio
                conn.execute(
                    "INSERT INTO playback_progress (audio, position, duration, updated) "
                    "VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(audio) DO UPDATE SET "
                    "position=excluded.position, duration=excluded.duration, "
                    "updated=excluded.updated",
                    (target_audio, pos, dur, upd_norm),
                )
                existing[k] = (target_audio, pos, dur, upd_norm)
                written += 1
            if written:
                conn.commit()
        finally:
            _release(conn)
    return written


# ---------------- 媒体库（含星标 / 搜索） ----------------
def load_library(starred_only=False, query=""):
    """返回媒体库条目：{audio, srt, cover, starred}"""
    init_db()
    with _lock:
        conn = _connect()
        try:
            sql = ("SELECT audio, COALESCE(srt,''), COALESCE(cover,''), COALESCE(starred,0) "
                   "FROM playlist")
            where, args = [], []
            if starred_only:
                where.append("COALESCE(starred,0)=1")
            if query:
                where.append("audio LIKE ?")
                args.append("%" + query + "%")
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY rowid"
            rows = conn.execute(sql, args).fetchall()
            return [{"audio": r[0], "srt": r[1], "cover": r[2], "starred": int(r[3] or 0)}
                    for r in rows]
        finally:
            _release(conn)


def set_starred(audio, starred):
    init_db()
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute("UPDATE playlist SET starred=? WHERE audio=?",
                               (1 if starred else 0, audio))
            changed = cur.rowcount
            conn.commit()
            return changed
        finally:
            _release(conn)


def add_to_playlist(audio, srt="", cover=""):
    """加入媒体库（已存在则只补空字段）。"""
    init_db()
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT srt, cover FROM playlist WHERE audio=?", (audio,)).fetchone()
            if row:
                conn.execute("UPDATE playlist SET srt=COALESCE(NULLIF(srt,''),?), "
                             "cover=COALESCE(NULLIF(cover,''),?) WHERE audio=?",
                             (srt or "", cover or "", audio))
            else:
                conn.execute("INSERT INTO playlist (audio, srt, cover, starred) VALUES (?,?,?,0)",
                             (audio, srt or "", cover or ""))
            conn.commit()
        finally:
            _release(conn)


def remove_from_playlist(audios):
    init_db()
    with _lock:
        conn = _connect()
        try:
            for a in audios:
                conn.execute("DELETE FROM playlist WHERE audio=?", (a,))
                conn.execute("DELETE FROM collection_items WHERE audio=?", (a,))
            conn.commit()
        finally:
            _release(conn)


def playlist_exists(audio):
    init_db()
    with _lock:
        conn = _connect()
        try:
            return conn.execute("SELECT 1 FROM playlist WHERE audio=?", (audio,)).fetchone() is not None
        finally:
            _release(conn)


# ---------------- 收藏夹（用户自建播放列表） ----------------
def load_collections():
    init_db()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT c.id, c.name, COALESCE(c.created,''), "
                "(SELECT COUNT(*) FROM collection_items i WHERE i.collection_id=c.id) "
                "FROM collections c ORDER BY c.sort, c.id").fetchall()
            return [{"id": r[0], "name": r[1], "created": r[2], "count": r[3]} for r in rows]
        finally:
            _release(conn)


def create_collection(name):
    init_db()
    name = (name or "").strip()
    if not name:
        raise ValueError("收藏夹名称不能为空")
    with _lock:
        conn = _connect()
        try:
            dup = conn.execute("SELECT id FROM collections WHERE name=?", (name,)).fetchone()
            if dup:
                raise ValueError("已存在同名收藏夹")
            cur = conn.execute(
                "INSERT INTO collections (name, created, sort) VALUES (?, datetime('now','localtime'), "
                "(SELECT COALESCE(MAX(sort),0)+1 FROM collections))", (name,))
            conn.commit()
            return cur.lastrowid
        finally:
            _release(conn)


def rename_collection(cid, name):
    init_db()
    name = (name or "").strip()
    if not name:
        raise ValueError("收藏夹名称不能为空")
    with _lock:
        conn = _connect()
        try:
            dup = conn.execute("SELECT id FROM collections WHERE name=? AND id<>?", (name, cid)).fetchone()
            if dup:
                raise ValueError("已存在同名收藏夹")
            conn.execute("UPDATE collections SET name=? WHERE id=?", (name, cid))
            conn.commit()
        finally:
            _release(conn)


def delete_collection(cid):
    init_db()
    with _lock:
        conn = _connect()
        try:
            conn.execute("DELETE FROM collection_items WHERE collection_id=?", (cid,))
            conn.execute("DELETE FROM collections WHERE id=?", (cid,))
            conn.commit()
        finally:
            _release(conn)


def load_collection_items(cid):
    init_db()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT i.audio, COALESCE(p.srt,''), COALESCE(p.cover,''), COALESCE(p.starred,0) "
                "FROM collection_items i LEFT JOIN playlist p ON p.audio=i.audio "
                "WHERE i.collection_id=? ORDER BY i.sort, i.id", (cid,)).fetchall()
            return [{"audio": r[0], "srt": r[1], "cover": r[2], "starred": int(r[3] or 0)}
                    for r in rows]
        finally:
            _release(conn)


def add_collection_items(cid, audios):
    init_db()
    with _lock:
        conn = _connect()
        try:
            for a in audios:
                exists = conn.execute(
                    "SELECT 1 FROM collection_items WHERE collection_id=? AND audio=?",
                    (cid, a)).fetchone()
                if exists:
                    continue
                conn.execute(
                    "INSERT INTO collection_items (collection_id, audio, sort) VALUES (?,?,"
                    "(SELECT COALESCE(MAX(sort),0)+1 FROM collection_items WHERE collection_id=?))",
                    (cid, a, cid))
            conn.commit()
        finally:
            _release(conn)


def remove_collection_items(cid, audios):
    init_db()
    with _lock:
        conn = _connect()
        try:
            for a in audios:
                conn.execute("DELETE FROM collection_items WHERE collection_id=? AND audio=?",
                             (cid, a))
            conn.commit()
        finally:
            _release(conn)


# ======================================================================
#  作品库（母文件夹 → 一级子文件夹 = 一部作品）
# ======================================================================
LIBRARY_ROOT_KEY = "library_root"


def get_library_root():
    """**兼容旧接口**：第一个母文件夹路径（未设置返回空串）。

    新版支持多个母文件夹，请优先用 load_library_roots()。"""
    roots = load_library_roots()
    return roots[0]["path"] if roots else ""


def set_library_root(path):
    """**兼容旧接口**：把母文件夹列表整个替换成这一个（传空 = 清空）。"""
    path = (path or "").strip()
    with _lock:
        conn = _connect()
        try:
            conn.execute("DELETE FROM library_roots")
            if path:
                conn.execute(
                    "INSERT OR IGNORE INTO library_roots (path, name, collapsed, sort, created) "
                    "VALUES (?, '', 0, 1, (datetime('now','localtime')))",
                    (os.path.abspath(path),))
            conn.commit()
        finally:
            _release(conn)
    set_kv(LIBRARY_ROOT_KEY, path)


def load_library_roots():
    """全部母文件夹（按 sort 排序），含各自的现存作品数。

    返回 [{"path", "name", "display", "collapsed", "sort", "count", "exists"}]
    """
    init_db()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT path, COALESCE(name,''), COALESCE(collapsed,0), COALESCE(sort,0) "
                "FROM library_roots ORDER BY sort, path").fetchall()
            raw_cnt = conn.execute(
                "SELECT COALESCE(root,''), COUNT(*) FROM works GROUP BY root").fetchall()
        finally:
            _release(conn)
    cnt_by_norm = {}
    for rp, c in raw_cnt:
        nk = _norm_key(rp)
        cnt_by_norm[nk] = cnt_by_norm.get(nk, 0) + int(c or 0)
    out = []
    for path, name, collapsed, sort in rows:
        raw_disp = name or os.path.basename(path.rstrip("\\/")) or path
        disp = _tf.fix_display_text(raw_disp) if _tf else raw_disp
        real = _tf.resolve_disk_path(path) if _tf else path
        out.append({
            "path": path,
            "name": name,
            "display": disp,
            "collapsed": int(collapsed or 0),
            "sort": sort,
            "count": int(cnt_by_norm.get(_norm_key(path), 0)),
            "exists": os.path.isdir(real),
        })
    return out


def find_library_root(path):
    """按路径查一个母文件夹（不存在返回 None）。"""
    target = _norm_key(path) if path else ""
    for r in load_library_roots():
        if _norm_key(r["path"]) == target:
            return r
    return None


def add_library_root(path, name=""):
    """登记一个母文件夹。返回 True=新增，False=本来就存在（只更新显示名）。"""
    init_db()
    path = _tf.resolve_disk_path(path) if (_tf and path) else (os.path.abspath(path) if path else "")
    if not path:
        raise ValueError("母文件夹路径不能为空")
    key = _norm_key(path)
    with _lock:
        conn = _connect()
        try:
            existing_path = None
            for (rp,) in conn.execute("SELECT path FROM library_roots").fetchall():
                if _norm_key(rp) == key:
                    existing_path = rp
                    break
            if existing_path is not None:
                if name:
                    conn.execute("UPDATE library_roots SET name=? WHERE path=?",
                                 (name.strip(), existing_path))
                conn.commit()
                return False
            conn.execute(
                "INSERT INTO library_roots (path, name, collapsed, sort, created) "
                "VALUES (?,?,0,(SELECT COALESCE(MAX(sort),0)+1 FROM library_roots),"
                "(datetime('now','localtime')))",
                (path, (name or "").strip()))
            conn.commit()
            return True
        finally:
            _release(conn)


def remove_library_root(path, purge_works=True):
    """移除母文件夹。purge_works=True 时同时移除归属于它的作品记录（不动磁盘文件）。"""
    init_db()
    key = _norm_key(path) if path else ""
    with _lock:
        conn = _connect()
        try:
            targets = [rp for (rp,) in conn.execute("SELECT path FROM library_roots").fetchall()
                       if _norm_key(rp) == key]
            removed = 0
            for tp in (targets or [os.path.abspath(path)]):
                cur = conn.execute("DELETE FROM library_roots WHERE path=?", (tp,))
                removed += cur.rowcount or 0
                if purge_works:
                    conn.execute("DELETE FROM works WHERE root=?", (tp,))
            conn.commit()
            return removed
        finally:
            _release(conn)


def _root_field(path, column, value):
    init_db()
    path = os.path.abspath(path) if path else ""
    with _lock:
        conn = _connect()
        try:
            cur = conn.execute(
                "UPDATE library_roots SET " + column + "=? WHERE path=?", (value, path))
            conn.commit()
            return cur.rowcount
        finally:
            _release(conn)


def set_library_root_name(path, name):
    return _root_field(path, "name", (name or "").strip())


def set_library_root_collapsed(path, collapsed):
    return _root_field(path, "collapsed", 1 if collapsed else 0)


# ======================================================================
#  目录改名（在资源管理器里重命名文件/文件夹）后的路径重写
# ----------------------------------------------------------------------
# 本项目的「身份」几乎全是**绝对路径字符串**：
#   works.folder / works.root / library_roots.path / playlist.audio /
#   history.audio / collection_items.audio
# 用户一改文件夹名，主键就整体失效 —— 表现是作品卡片「目录已移走」、
# 已配字幕数归零、历史里的成品识别不到（一键翻译会整批重做）。
#
# 单条记录无法自救：名字就是被改掉的那个东西，只能靠**内容**认。
# 但对**整条路径前缀**的变化，可以精确重写（父目录改名 / 盘符或共享名变化）——
# 这部分不需要猜，命中即等价。
# ======================================================================

def _split_prefix(p):
    """返回 (规范化绝对路径, 绝对路径原文)。失败返回 (None, None)。"""
    if not p:
        return None, None
    try:
        ap = os.path.abspath(p)
    except Exception:
        return None, None
    key = _norm_key(ap)
    if not key:
        return None, None
    return key, ap


def _under(p, prefix):
    """p 在 prefix 之下时返回相对部分（原始大小写，已去前导分隔符），否则 None。

    ⚠️ 不能用 `ap[len(head):]` 去切原串：hist/库里的路径常是混合分隔符
    （`\\\\NAS\\公用/ASMR\\…`），规范化后长度会变，按长度切会切错位置。
    所以前半段用规范串判「在不在下面」，后半段从**原始串末尾**倒着取同样段数。
    """
    if not p or not prefix:
        return None
    key, ap = _split_prefix(p)
    pkey = _norm_key(prefix)
    if not key or not pkey:
        return None
    if key == pkey:
        return ""
    head = pkey.rstrip('\\/') + '\\'
    if not key.startswith(head):
        return None
    n = key[len(head):].count('\\') + 1          # 相对部分一共有几段
    parts = [x for x in ap.replace('/', '\\').split('\\') if x]
    return '\\'.join(parts[-n:]) if n > 0 else ""


def rewrite_path_prefix(old, new):
    """把**所有以 old 为前缀的路径**改写成以 new 开头。返回 {表: 改动条数}。

    覆盖：works.folder / works.root / library_roots.path / playlist.audio /
    history.audio / collection_items.audio。

    用途有两个：
      * 目录在同一层级被改名（`清白ver1.5` → `清白ver1.5✅`，见 `relink_works`）；
      * 整条路径换了面目（`D:\\Media\\SeriesA\\…` ↔ `\\\\NAS\\公用\\ASMR\\SeriesA\\…`）。

    ⚠️ 只改前缀，**不动**记录里的其它字段；name/cover 保持原值。
    ⚠️ works.folder 有 UNIQUE 约束：若新路径上已经存在记录（说明新目录已被
       扫描登记过），先把**重复的新记录**删掉再改旧记录 —— 否则 UPDATE 会因
       唯一冲突整体失败。旧记录带着用户改过的 name/cover/starred，必须让它活下来。
    """
    old = (old or "").strip()
    new = (new or "").strip()
    if not old or not new or _norm_key(old) == _norm_key(new):
        return {}
    old = os.path.abspath(old)
    new = os.path.abspath(new)

    def _rep(target):
        rest = _under(target, old)
        if rest is None:
            return None
        return os.path.join(new, rest) if rest else new

    stat = {"works": 0, "roots": 0, "playlist": 0, "history": 0, "collection_items": 0}
    init_db()
    with _lock:
        conn = _connect()
        try:
            # ---- works.folder（UNIQUE，先清掉撞在目标路径上的新记录）----
            wrows = conn.execute("SELECT id, folder, COALESCE(root,'') FROM works").fetchall()
            plans = []
            for wid, folder, root in wrows:
                tgt = _rep(folder)
                if tgt is not None:
                    plans.append((wid, tgt, _rep(root) if root else None))
            if plans:
                mine = {wid for wid, _t, _r in plans}
                targets = {_norm_key(t): wid for wid, t, _r in plans}
                for wid, folder, _root in wrows:
                    if wid in mine:
                        continue
                    if _norm_key(folder) in targets:
                        conn.execute("DELETE FROM works WHERE id=?", (wid,))
                for wid, tgt, newroot in plans:
                    if newroot is None:
                        conn.execute(
                            "UPDATE works SET folder=?, "
                            "updated=(datetime('now','localtime')) WHERE id=?", (tgt, wid))
                    else:
                        conn.execute(
                            "UPDATE works SET folder=?, root=?, "
                            "updated=(datetime('now','localtime')) WHERE id=?", (tgt, newroot, wid))
                    stat["works"] += 1
            # ---- library_roots.path（主键）----
            for path, in conn.execute("SELECT path FROM library_roots").fetchall():
                tgt = _rep(path)
                if tgt is None:
                    continue
                conn.execute("DELETE FROM library_roots WHERE path=?", (tgt,))
                conn.execute("UPDATE library_roots SET path=? WHERE path=?", (tgt, path))
                stat["roots"] += 1
            # ---- 三个「以音频路径为键」的表 ----
            # ⚠️⚠️ 三张表的 audio 都是 UNIQUE/主键。当**目标路径上已经有一条记录**时
            #    （= 用户把目录改回一个「库里还留着旧记录」的名字，或者接回到某个
            #    已被另一条作品占用的目录），`UPDATE ... SET audio=新` 会直接抛
            #    `sqlite3.IntegrityError: UNIQUE constraint failed`。
            # 原实现只给 playlist 做了这层清理，history / collection_items 漏了 ——
            # 实测 2026-11-19：接回到已占用目录时整条 UPDATE 抛异常，而调用方
            # `_apply_relink()` 把异常 `except Exception: continue` 吞掉，
            # 于是界面显示「已接回」，**这部作品的翻译历史却一条都没搬过来**。
            #
            # ⚠️ 冲突时谁胜出：**目标位置上已有的那条**。
            #    因为目标路径是磁盘上真实存在、且已经登记为另一部作品的地方，
            #    它那条 history 对应的是实打实跑过的成品；把旧孤儿路径的残留记录
            #    盖上去，等于用「已经不存在的东西」冲掉「正在用的东西」。
            #    所以这里**不是**先删目标，而是先跳过（旧记录原地留下，等上层
            #    `DELETE FROM history` 之类的外科清理或人工处理）。
            for table in ("playlist", "history", "collection_items"):
                rows = [r[0] for r in
                        conn.execute("SELECT audio FROM %s" % table).fetchall()]
                takenk = {_norm_key(x) for x in rows}
                for val in rows:
                    tgt = _rep(val)
                    if tgt is None:
                        continue
                    if _norm_key(tgt) == _norm_key(val):
                        continue
                    if _norm_key(tgt) in takenk:
                        # 目标键已被占：保留目标那条。
                        # ⚠️ 旧记录**必须删掉**，不能原地留着 —— `old` 这个目录
                        #    在磁盘上已经不存在了（用户就是这么触发接回的），
                        #    留下来的记录永远指向一个不存在的文件，成为永久孤儿：
                        #    作品库统计多一条、批量任务反复重试、用户也删不掉。
                        conn.execute("DELETE FROM %s WHERE audio=?" % table, (val,))
                        key = "%s_kept" % table
                        stat[key] = stat.get(key, 0) + 1
                        continue
                    conn.execute("UPDATE %s SET audio=? WHERE audio=?" % table, (tgt, val))
                    takenk.discard(_norm_key(val))
                    takenk.add(_norm_key(tgt))
                    stat[table] += 1
            conn.commit()
        finally:
            _release(conn)
    return stat


def relink_works(pairs):
    """把作品记录从「旧目录」迁到「新目录」，**保留 id**（= 保留 starred/name/cover/sort）。

    pairs: [(old_folder, new_folder), ...]
    返回 {"moved": n, "merged": n, "failed": [old_folder]}

    `merged` 表示：新目录上已经有一条别的记录（扫描先登记了），
    旧记录把用户设置「带过去」后这条重复记录被删掉。
    """
    out = {"moved": 0, "merged": 0, "failed": []}
    init_db()
    with _lock:
        conn = _connect()
        try:
            for old_folder, new_folder in (pairs or []):
                old_folder = (old_folder or "").strip()
                new_folder = (new_folder or "").strip()
                if not old_folder or not new_folder:
                    out["failed"].append(old_folder)
                    continue
                old_folder = os.path.abspath(old_folder)
                new_folder = os.path.abspath(new_folder)
                if _norm_key(old_folder) == _norm_key(new_folder):
                    continue
                src = conn.execute("SELECT id, root, name, cover, starred, sort, created, folder "
                                   "FROM works WHERE folder=?", (old_folder,)).fetchone()
                if not src:
                    out["failed"].append(old_folder)
                    continue
                # 作品目录自身的 root 是「上一层母文件夹」，正常不会落在它下面；
                # 但若记录里的 root 是作品目录自己（历史遗留），按前缀一起搬。
                root = src[1] or ""
                rest = _under(root, old_folder) if root else None
                if rest is not None:
                    root = os.path.join(new_folder, rest) if rest else new_folder
                dst_rows = []
                key = _norm_key(new_folder)
                for rid, rf in conn.execute("SELECT id, folder FROM works").fetchall():
                    if _norm_key(rf) == key:
                        dst_rows.append(rid)
                if dst_rows:
                    # 新路径上已有一条别的记录（通常是重新扫描时先自动登记的）。
                    # 合并方向：**用户数据从旧记录带过去**，因为新记录是扫描自动建的
                    # （名字=目录名、星标/封面为空、sort 是最后追加的）。
                    #
                    # ⚠️⚠️ 名字不能无条件用旧记录的！2026-11-19 实测踩到：
                    #   把「✅夏菜1…」改回「夏菜1…」时目标路径恰好被另一条记录占着，
                    #   `src[2] or cur[0]` 把 **夏菜1 的名字写进了夏菜2 的记录**，
                    #   然后删掉旧记录 → 夏菜1 整条消失、夏菜2 名字变成夏菜1。
                    # 只有当**两条记录指向同一个目录**（名字本就该一样）时，
                    # 才允许用旧名字覆盖；否则新记录保留自己的名字（取自它指向的目录）。
                    same_dir = _norm_key(src[7]) == _norm_key(new_folder) if len(src) > 7 else False
                    for rid in dst_rows:
                        cur = conn.execute("SELECT COALESCE(name,''), COALESCE(cover,''), "
                                           "COALESCE(starred,0), COALESCE(sort,0) "
                                           "FROM works WHERE id=?", (rid,)).fetchone()
                        new_name = (src[2] or cur[0]) if same_dir else (cur[0] or src[2])
                        conn.execute(
                            "UPDATE works SET name=?, cover=?, starred=?, sort=?, root=?, "
                            "created=COALESCE(NULLIF(created,''), ?), "
                            "updated=(datetime('now','localtime')) WHERE id=?",
                            (new_name, (src[3] or cur[1]),
                             1 if (src[4] or cur[2]) else 0, src[5] or cur[3],
                             root, src[6] or "", rid))
                    conn.execute("DELETE FROM works WHERE id=?", (src[0],))
                    out["merged"] += 1
                else:
                    conn.execute(
                        "UPDATE works SET folder=?, root=?, "
                        "updated=(datetime('now','localtime')) WHERE id=?",
                        (new_folder, root, src[0]))
                    out["moved"] += 1
            conn.commit()
        finally:
            _release(conn)
    return out


def set_work_folder(old_folder, new_folder):
    """把一部作品记录改指向新目录（单条，保留 id）。返回 True/False。"""
    r = relink_works([(old_folder, new_folder)])
    return bool(r["moved"] or r["merged"])


def import_works(root, folders):
    """把 root 下的一级子文件夹登记为作品。

    - 新目录 → 插入（name 取目录名）
    - 已存在 → 只更新 root，保留用户改过的 name / cover / starred
    - 库中该 root 下、但本次扫描不存在的目录 → 保留（标记 missing 由上层判断）
    返回 {"added": [...], "kept": [...], "total": n}
    """
    init_db()
    root = os.path.abspath(root) if root else ""
    added, kept = [], []
    with _lock:
        conn = _connect()
        try:
            now = "(datetime('now','localtime'))"
            for f in folders:
                folder = os.path.abspath(f)
                row = conn.execute("SELECT id FROM works WHERE folder=?", (folder,)).fetchone()
                if row:
                    conn.execute("UPDATE works SET root=?, updated=" + now + " WHERE id=?",
                                 (root, row[0]))
                    kept.append(folder)
                else:
                    conn.execute(
                        "INSERT INTO works (folder, root, name, cover, starred, sort, created, updated) "
                        "VALUES (?,?,?,'',0,(SELECT COALESCE(MAX(sort),0)+1 FROM works)," + now + "," + now + ")",
                        (folder, root, os.path.basename(folder)))
                    added.append(folder)
            conn.commit()
            total = conn.execute("SELECT COUNT(*) FROM works").fetchone()[0]
        finally:
            _release(conn)
    return {"added": added, "kept": kept, "total": total}


def load_works(starred_only=False, query="", root=None):
    """作品列表（含 srt 无关的元数据，内容由调用方按需扫描）。"""
    init_db()
    with _lock:
        conn = _connect()
        try:
            sql = ("SELECT id, folder, COALESCE(root,''), COALESCE(name,''), COALESCE(cover,''), "
                   "COALESCE(starred,0), COALESCE(sort,0), COALESCE(created,'') FROM works")
            where, args = [], []
            if starred_only:
                where.append("COALESCE(starred,0)=1")
            if root:
                where.append("root=?")
                args.append(os.path.abspath(root))
            if query:
                where.append("(name LIKE ? OR folder LIKE ?)")
                args.extend(["%" + query + "%", "%" + query + "%"])
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY sort, id"
            rows = conn.execute(sql, args).fetchall()
            return [{"id": r[0], "folder": r[1], "root": r[2],
                     "name": r[3] or os.path.basename(r[1]), "cover": r[4],
                     "starred": int(r[5] or 0), "sort": r[6], "created": r[7]}
                    for r in rows]
        finally:
            _release(conn)


def _norm_key(p):
    """路径比较用的规范键：统一大小写、斜杠以及 macOS NFD/NFC 差异。"""
    if _tf is not None:
        return _tf.norm_path_key(p)
    try:
        return unicodedata.normalize(
            "NFC", os.path.normcase(os.path.normpath(os.path.abspath(os.path.expanduser(p))))
        ) if p else ""
    except Exception:
        return unicodedata.normalize("NFC", p) if p else ""


def _work_row(conn, folder):
    """按 folder 找作品行；先精确匹配，再按规范化路径匹配（大小写/斜杠差异）。

    返回 (id, 库里存的那个 folder 字符串) 或 (None, 传入的绝对路径)。
    """
    folder = os.path.abspath(folder) if folder else ""
    r = conn.execute("SELECT id, folder FROM works WHERE folder=?", (folder,)).fetchone()
    if r:
        return r[0], r[1]
    key = _norm_key(folder)
    if key:
        for rid, rf in conn.execute("SELECT id, folder FROM works"):
            if _norm_key(rf) == key:
                return rid, rf
    return None, folder


def get_work(folder):
    init_db()
    folder = os.path.abspath(folder) if folder else ""
    with _lock:
        conn = _connect()
        try:
            wid, real = _work_row(conn, folder)
            if wid is None:
                return None
            r = conn.execute(
                "SELECT id, folder, COALESCE(root,''), COALESCE(name,''), COALESCE(cover,''), "
                "COALESCE(starred,0), COALESCE(sort,0) FROM works WHERE id=?",
                (wid,)).fetchone()
            if not r:
                return None
            return {"id": r[0], "folder": r[1], "root": r[2],
                    "name": r[3] or os.path.basename(r[1]), "cover": r[4],
                    "starred": int(r[5] or 0), "sort": r[6]}
        finally:
            _release(conn)


def _work_field(folder, column, value):
    init_db()
    folder = os.path.abspath(folder) if folder else ""
    with _lock:
        conn = _connect()
        try:
            wid, _real = _work_row(conn, folder)
            if wid is None:
                return 0
            cur = conn.execute(
                "UPDATE works SET " + column + "=?, updated=datetime('now','localtime') "
                "WHERE id=?", (value, wid))
            conn.commit()
            return cur.rowcount
        finally:
            _release(conn)


def set_work_cover(folder, cover):
    """设置作品封面（传空串 = 恢复自动挑选）。"""
    return _work_field(folder, "cover", (cover or "").strip())


def set_work_name(folder, name):
    name = (name or "").strip()
    if not name:
        raise ValueError("作品名不能为空")
    return _work_field(folder, "name", name)


def set_work_starred(folder, starred):
    return _work_field(folder, "starred", 1 if starred else 0)


def remove_works(folders):
    """从作品库移除（只删记录，不动磁盘文件）。返回删除的记录条数。"""
    init_db()
    n = 0
    with _lock:
        conn = _connect()
        try:
            for f in folders:
                cur = conn.execute("DELETE FROM works WHERE folder=?",
                                   (os.path.abspath(f),))
                n += cur.rowcount or 0
            conn.commit()
        finally:
            _release(conn)
    return n


def count_works():
    init_db()
    with _lock:
        conn = _connect()
        try:
            return conn.execute("SELECT COUNT(*) FROM works").fetchone()[0]
        finally:
            _release(conn)


# ---------------- 历史记录 ----------------
def _json_list(s):
    """outputs 列（JSON 数组字符串）→ list。坏数据一律当空表，绝不抛。"""
    if not s:
        return []
    try:
        v = json.loads(s)
    except Exception:
        return []
    return v if isinstance(v, list) else []


def load_history():
    init_db()
    with _lock:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT audio, title, srt, mp4, mkv, mp3, date, layout, outputs "
                "FROM history").fetchall()
            out = {}
            for r in rows:
                out[r[0]] = {"title": r[1], "srt": r[2], "mp4": r[3], "mkv": r[4],
                             "mp3": r[5], "date": r[6], "layout": r[7] or "",
                             "outputs": _json_list(r[8])}
            return out
        finally:
            _release(conn)


def save_history(data):
    init_db()
    with _lock:
        conn = _connect()
        try:
            conn.execute("DELETE FROM history")
            for audio, info in data.items():
                try:
                    outs = json.dumps(info.get("outputs") or [], ensure_ascii=False)
                except Exception:
                    outs = ""
                conn.execute(
                    "INSERT INTO history (audio,title,srt,mp4,mkv,mp3,date,layout,outputs) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (audio, info.get("title", ""), info.get("srt", ""), info.get("mp4", ""),
                     info.get("mkv", ""), info.get("mp3", ""), info.get("date", ""),
                     info.get("layout", "") or "", outs))
            conn.commit()
        finally:
            _release(conn)


# ---------------- 键值 / 设置 / Key ----------------
def get_kv(key, default=None):
    init_db()
    with _lock:
        conn = _connect()
        try:
            row = conn.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
            return row[0] if row else default
        finally:
            _release(conn)


def set_kv(key, value):
    init_db()
    with _lock:
        conn = _connect()
        try:
            conn.execute("INSERT INTO kv (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            conn.commit()
        finally:
            _release(conn)


def load_settings():
    raw = get_kv("settings", "{}")
    try:
        return json.loads(raw)
    except Exception:
        return {}


def save_settings(data):
    set_kv("settings", json.dumps(data, ensure_ascii=False))


def load_key():
    return get_kv("deepseek_key", "") or ""


def save_key(key):
    set_kv("deepseek_key", key)


# ---------------- 旧数据迁移（一次性） ----------------
def _has_playlist():
    init_db()
    with _lock:
        conn = _connect()
        try:
            return conn.execute("SELECT COUNT(*) FROM playlist").fetchone()[0] > 0
        finally:
            _release(conn)


def _has_history():
    init_db()
    with _lock:
        conn = _connect()
        try:
            return conn.execute("SELECT COUNT(*) FROM history").fetchone()[0] > 0
        finally:
            _release(conn)


def migrate_legacy(search_dirs):
    """从旧版 JSON 文件迁移到数据库（仅当数据库为空时，原文件保留）。"""
    init_db()
    # 播放列表
    if not _has_playlist():
        for d in search_dirs:
            p = os.path.join(d, "playlist.json")
            if os.path.exists(p):
                try:
                    data = json.load(open(p, 'r', encoding='utf-8'))
                    pairs = [tuple(x) for x in data if isinstance(x, (list, tuple)) and len(x) >= 2]
                    if pairs:
                        save_playlist(pairs)
                    break
                except Exception:
                    pass
    # 历史记录
    if not _has_history():
        for d in search_dirs:
            p = os.path.join(d, "history.json")
            if os.path.exists(p):
                try:
                    data = json.load(open(p, 'r', encoding='utf-8'))
                    if isinstance(data, dict) and data:
                        save_history(data)
                    break
                except Exception:
                    pass
    # 设置（桌面 settings.json 打底，网页 web_settings.json 覆盖）
    if not load_settings():
        merged = {}
        for fname in ("settings.json", "web_settings.json"):
            for d in search_dirs:
                p = os.path.join(d, fname)
                if os.path.exists(p):
                    try:
                        merged.update(json.load(open(p, 'r', encoding='utf-8')))
                    except Exception:
                        pass
        if merged:
            save_settings(merged)
    # DeepSeek Key
    if not load_key():
        for d in search_dirs:
            p = os.path.join(d, "deepseek_key.txt")
            if os.path.exists(p):
                try:
                    k = open(p, 'r', encoding='utf-8').read().strip()
                    if k:
                        save_key(k)
                    break
                except Exception:
                    pass
