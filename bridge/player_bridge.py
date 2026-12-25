#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ASMR 播放器桥接服务 (player_bridge)
====================================
为安卓播放器 (HiBy R6PRO 等) 提供电脑端 NAS 媒体库的 HTTP 桥接：
  * 媒体库扫描（只读 DB + NAS 目录，进程内缓存）
  * 音频流（HTTP Range / 拖动）
  * SRT 字幕原文
  * 文件下载
  * 播放进度同步文档（_ASMR播放器同步.txt，按作品目录写入）
  * 局域网访问信息 + 电脑端中文管理页

设计约束（务必保持）：
  * 数据库只读打开，绝不写库；
  * 除各作品目录里的 _ASMR播放器同步.txt 外，不写/删 NAS 上任何文件；
  * 所有相对路径解析后必须仍在 NAS 根目录之下（禁止 .. 穿越）；
  * JSON 以 UTF-8 输出，中文不转义（ensure_ascii=False）。

启动：  python player_bridge.py --port 8010
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime

from flask import Flask, Response, jsonify, request, send_file

# ---------------------------------------------------------------- 常量配置
VERSION = "1.0"
DEFAULT_PORT = 8010
DB_PATH = os.environ.get("SUBTITLE_DB_PATH", os.path.join(os.path.expanduser("~"), ".subtitle_tool", "subtitle.db"))
NAS_ROOT = os.environ.get("SUBTITLE_NAS_ROOT", "")
SYNC_DOC_NAME = "_ASMR播放器同步.txt"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
TOOL_DIR = os.path.dirname(APP_DIR)

# ---- 播放器屏幕截图（配合现有 scrcpy 操作，只读取屏幕，不控制设备）----
ADB_PATH = os.environ.get("ADB_PATH", "adb")
ADB_SERIAL = os.environ.get("ADB_SERIAL", "")   # 留空时自动探测唯一已连接设备
SCREEN_CACHE_SEC = 0.5            # 截图缓存：500ms 内不重复调用 adb
SCREEN_TIMEOUT_SEC = 3            # adb screencap 超时
SCREEN_JPEG_QUALITY = 82
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

AUDIO_EXTS = {".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac"}
SUB_EXTS = {".srt", ".ass", ".vtt"}
SUB_PRIORITY = {".srt": 0, ".ass": 1, ".vtt": 2}
MAX_DEPTH = 4                 # 作品目录下递归扫描深度上限（音频/字幕）
BILING_SUFFIX = "_日中双语"   # 双语成品后缀：同名变体去重时优先

# ---- 封面相关（新规则：取作品主文件夹里按自然序的第一张图片，与桌面版自动翻译自动封面一致）----
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".avif"}
COVER_EXTS = IMAGE_EXTS
COVER_MAX_DEPTH = 2           # 封面选图只在作品目录递归 ≤2 层内找，不算隐藏目录
COVER_PARENT_LEVELS = 2       # 作品目录内没图时，最多向上找几层父目录
COVER_PROBE_LIMIT = 12        # 按文件体积粗筛候选后，读取像素尺寸的候选数
COVER_MIN_SIDE = 200          # 小于 200×200 的图不当封面
# 明显是截图/缩略图/抽帧/临时文件的：硬排除（文件名或相对路径含这些词）
COVER_HARD_EXCLUDE = (
    "screenshot", "_shot", "_test", "缩略图", "成品缩略图", "预览",
    "preview", "frame_", "抽帧", "_temp", "_tmp",
)

MIME_BY_EXT = {
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".aac": "audio/aac",
    ".srt": "text/plain",
    ".ass": "text/plain",
    ".vtt": "text/vtt",
    ".txt": "text/plain",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".avif": "image/avif",
    ".mp4": "video/mp4",
}

STARTED = datetime.now().astimezone().replace(microsecond=0).isoformat()


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


# ---------------------------------------------------------------- 日志
LOG_LOCK = threading.Lock()
logger = logging.getLogger("player_bridge")
logger.setLevel(logging.INFO)


def setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(threadName)s %(message)s")
    from logging.handlers import RotatingFileHandler

    fh = RotatingFileHandler(
        os.path.join(APP_DIR, "player_bridge.log"),
        maxBytes=2 * 1024 * 1024,
        backupCount=2,
        encoding="utf-8",
    )
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    if sys.stdout is not None:
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        logger.addHandler(sh)


# ---------------------------------------------------------------- 错误类型
class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


# ---------------------------------------------------------------- 路径工具
def to_rel(path: str) -> str:
    """绝对路径 -> 相对 NAS 根的正斜杠相对路径。"""
    rel = os.path.relpath(path, NAS_ROOT)
    return rel.replace("\\", "/")


def normkey(path: str) -> str:
    """路径归一化 key（Windows 大小写不敏感）。"""
    return os.path.normcase(os.path.normpath(path))


def nas_root_norm() -> str:
    return normkey(NAS_ROOT)


def is_under_root(abs_path: str) -> bool:
    root = nas_root_norm()
    p = normkey(abs_path)
    return p == root or p.startswith(root + os.sep)


def resolve_rel(rel: str, *, must_be_file: bool = True, allowed_exts=None) -> str:
    """
    把客户端传来的相对路径安全地解析成 NAS 上的绝对路径。
    - 拒绝绝对路径 / UNC / 盘符 / .. 穿越 / 空路径；
    - 解析结果必须仍位于 NAS_ROOT 之下。
    """
    if not isinstance(rel, str) or not rel.strip():
        raise ApiError("缺少 path 参数", 400)
    raw = rel.strip().replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw) or raw.startswith("//"):
        raise ApiError("只接受相对 NAS 根的相对路径", 400)
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts:
        raise ApiError("路径为空", 400)
    if any(p == ".." for p in parts):
        raise ApiError("路径禁止包含 ..", 403)
    abs_path = os.path.normpath(os.path.join(NAS_ROOT, *parts))
    if not is_under_root(abs_path):
        raise ApiError("路径越界，拒绝访问", 403)
    if must_be_file:
        if not os.path.exists(abs_path) or os.path.isdir(abs_path):
            raise ApiError("文件不存在: %s" % rel, 404)
        if allowed_exts is not None:
            ext = os.path.splitext(abs_path)[1].lower()
            if ext not in allowed_exts:
                raise ApiError("不允许的文件类型: %s" % ext, 403)
    return abs_path


# ---------------------------------------------------------------- 数据库（只读）
def load_works_from_db() -> list:
    """只读打开数据库读取 works 表；失败时返回空列表并记录错误。

    cover 列（作品指定封面）也会一并读取，作为封面选择的第一优先级；
    老库没有该列时自动降级为无指定封面。
    """
    works = []
    uri = "file:%s?mode=ro" % DB_PATH.replace("\\", "/")
    has_cover = False
    try:
        con = sqlite3.connect(uri, uri=True, timeout=10)
        try:
            con.row_factory = sqlite3.Row
            try:
                rows = con.execute(
                    "SELECT id, folder, name, root, cover FROM works ORDER BY id"
                ).fetchall()
                has_cover = True
            except sqlite3.OperationalError:
                rows = con.execute(
                    "SELECT id, folder, name, root FROM works ORDER BY id"
                ).fetchall()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - 数据库不可用时降级
        logger.error("读取数据库 works 表失败: %s", exc)
        return []
    root_norm = nas_root_norm()
    for row in rows:
        folder = (row["folder"] or "").strip()
        if not folder:
            continue
        abs_folder = os.path.normpath(folder)
        if not is_under_root(abs_folder):
            logger.warning("跳过不在 NAS 根下的作品目录: %s", folder)
            continue
        rel = to_rel(abs_folder)
        name = (row["name"] or "").strip() or os.path.basename(abs_folder.rstrip("\\/"))
        works.append(
            {
                "id": row["id"],
                "name": name,
                "folder": rel,
                "abs": abs_folder,
                "missing": not os.path.isdir(abs_folder),
                "db_cover": (row["cover"] or "").strip() if has_cover else "",
            }
        )
    logger.info("从数据库读取作品 %d 部", len(works))
    return works


# ---------------------------------------------------------------- 封面选图（task-4 新规则）
# 用户新需求：作品目录内的图片，默认取像素面积最大的一张（尺寸读不出时退回文件字节数）。
# 不再做关键词优先/根目录优先。仍然硬排除截图、缩略图、预览、抽帧、临时文件与过小图片。


def _image_size(path):
    """读图片像素尺寸（只读文件头，不解码整张图）；失败返回 (0,0)。"""
    try:
        from PIL import Image

        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception:  # noqa: BLE001
        return 0, 0


# 图片尺寸缓存 + 并行探测：选封面要为每部作品读最多 12 张图的文件头，
# NAS 上每张都是一次网络读取（约 20~30ms）。用 8 线程并行 + 按（路径,大小）缓存，
# 让首次扫描不至于太慢、refresh=1 重扫几乎不再产生读取。
DIMS_LOCK = threading.Lock()
IMAGE_DIMS_CACHE = {}
PROBE_POOL = None
PROBE_POOL_LOCK = threading.Lock()


def _get_probe_pool():
    global PROBE_POOL
    with PROBE_POOL_LOCK:
        if PROBE_POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            PROBE_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="img-probe")
        return PROBE_POOL


def _probe_image_size(path: str, size: int):
    key = (normkey(path), size)
    with DIMS_LOCK:
        hit = IMAGE_DIMS_CACHE.get(key)
    if hit is not None:
        return hit
    wh = _image_size(path)
    with DIMS_LOCK:
        if len(IMAGE_DIMS_CACHE) > 30000:
            IMAGE_DIMS_CACHE.clear()
        IMAGE_DIMS_CACHE[key] = wh
    return wh


def _hidden_path(rel_path: str) -> bool:
    """相对路径中是否有隐藏目录/文件（以 . 开头的段）。"""
    return any(part.startswith(".") for part in rel_path.split("/") if part)


def _cover_candidates(images):
    """筛选可作为封面的图片：深度 ≤2、非隐藏目录、非截图/缩略图/临时文件。"""
    out = []
    for path, name, size, level in images:
        if level > COVER_MAX_DEPTH:
            continue
        ext = os.path.splitext(name)[1].lower()
        if ext not in IMAGE_EXTS:
            continue
        rel = to_rel(path)
        if _hidden_path(rel):
            continue
        low_rel = rel.lower()
        if any(tag in low_rel for tag in COVER_HARD_EXCLUDE):
            continue
        out.append({"path": path, "name": name, "size": size, "level": level, "rel": rel})
    return out


def pick_first_image(images):
    """取作品主文件夹（level 0，不递归子目录）里按文件名自然序的第一张图片。

    与桌面版「自动翻译」的自动封面逻辑一致：不按像素面积挑最大的，
    只取作品主目录内排序后的第一张；隐藏目录、截图/缩略图/临时文件仍硬排除。
    主文件夹没有任何图时（如 RJ000001 这种「母作品/子目录」结构），
    退化为按（层级, 文件名自然序）排序后的第一张 —— 即 01 子目录里的第一张图，
    与桌面版扫描结果顺序一致；完全没有图时返回 ""（由 select_cover 走数据库/父目录回退）。
    """
    cands = _cover_candidates(images)
    if not cands:
        return ""
    top = [i for i in cands if i["level"] == 0]
    if top:
        top.sort(key=lambda i: natkey(i["name"]))
        return top[0]["path"]
    cands.sort(key=lambda i: (i["level"], natkey(i["name"])))
    return cands[0]["path"]


def pick_largest_image(images):
    """作品目录内取像素面积最大的图片；读不出尺寸的按文件字节数参与比较。

    为了在 NAS 上快速返回，先按文件体积粗筛出 COVER_PROBE_LIMIT 张候选
    （封面这类大图的文件体积通常也最大），再读取这些候选的真实像素尺寸，
    取面积最大者；全部读不出尺寸时退化为「文件字节数最大」。
    """
    cands = _cover_candidates(images)
    if not cands:
        return ""
    cands.sort(key=lambda i: (-i["size"], natkey(i["name"])))
    probed = []
    to_probe = cands[:COVER_PROBE_LIMIT]
    if to_probe:
        pool = _get_probe_pool()
        futures = [
            (item, pool.submit(_probe_image_size, item["path"], item["size"]))
            for item in to_probe
        ]
        for item, future in futures:
            try:
                w, h = future.result(timeout=10)
            except Exception:  # noqa: BLE001 - 单张图读失败按尺寸未知处理
                w, h = 0, 0
            if w and h and (w < COVER_MIN_SIDE or h < COVER_MIN_SIDE):
                continue  # 尺寸过小（缩略图/图标）不作为封面
            area = (w * h) if (w and h) else 0
            probed.append((area, item["size"], item))
    if not probed:
        return ""
    # 像素面积最大优先；面积相同/读不出时按文件字节数；再按文件名自然序稳定排序
    probed.sort(key=lambda t: (-t[0], -t[1], natkey(t[2]["name"])))
    return probed[0][2]["path"]


def _direct_images(directory):
    """只取某层目录直接存放的图片（不递归），用于向上找系列目录封面。"""
    images = []
    try:
        with os.scandir(directory) as it:
            entries = list(it)
    except OSError:
        return images
    for ent in entries:
        try:
            if not ent.is_file(follow_symlinks=False):
                continue
            if os.path.splitext(ent.name)[1].lower() not in IMAGE_EXTS:
                continue
            st = ent.stat()
            images.append((ent.path, ent.name, st.st_size, 0))
        except OSError:
            continue
    return images


def select_cover(work: dict, images: list) -> str:
    """选作品封面，返回相对 NAS 根的路径（找不到返回 ""）。

    优先级（新规则，与桌面版自动翻译的自动封面一致）：
      1) 作品主文件夹（level 0，不递归子目录、非隐藏、排除截图/缩略图/临时文件）内按文件名自然序的第一张图片；
         主文件夹没有图时退化为按（层级, 文件名自然序）的第一张（如 01 子目录的首图）；
      2) 作品内完全没有图时，回退数据库 works.cover（需是 NAS 根下真实存在的图片）；
      3) 再回退向上 1~2 层父目录，同样取父目录主文件夹里自然序的第一张图片。
    """
    picked = pick_first_image(images)
    if picked:
        return to_rel(picked)
    db_cover = (work.get("db_cover") or "").strip()
    if db_cover:
        try:
            abs_db = os.path.normpath(db_cover)
            if (
                is_under_root(abs_db)
                and os.path.isfile(abs_db)
                and os.path.splitext(abs_db)[1].lower() in IMAGE_EXTS
            ):
                return to_rel(abs_db)
        except OSError:
            pass
    cur = work["abs"]
    for _ in range(COVER_PARENT_LEVELS):
        parent = os.path.dirname(cur)
        if not parent or parent == cur or not is_under_root(parent):
            break
        picked = pick_first_image(_direct_images(parent))
        if picked:
            return to_rel(picked)
        cur = parent
    return ""


# ---------------------------------------------------------------- 媒体库扫描
AUDIO_EXTS = AUDIO_EXTS  # 保持可读性


def _scan_dir(abs_folder: str):
    """递归扫描一个作品目录。

    返回 (audios[(abs,size)], subs[abs], images[(abs,name,size,level)],
          missing, docs[abs])；level 为图片所在目录相对作品根的层数（作品根目录=0）。
    """
    audios, subs, docs, images = [], [], [], []
    missing = not os.path.isdir(abs_folder)
    if missing:
        return audios, subs, images, missing, docs
    base_depth = os.path.normpath(abs_folder).count(os.sep)
    stack = [abs_folder]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError as exc:
            logger.warning("扫描目录失败 %s: %s", to_rel(cur), exc)
            continue
        level = cur.count(os.sep) - base_depth
        for ent in entries:
            try:
                if ent.is_dir(follow_symlinks=False):
                    if cur.count(os.sep) - base_depth < MAX_DEPTH:
                        stack.append(ent.path)
                elif ent.is_file(follow_symlinks=False):
                    if ent.name == SYNC_DOC_NAME:
                        docs.append(ent.path)
                        continue
                    ext = os.path.splitext(ent.name)[1].lower()
                    if ext in AUDIO_EXTS:
                        st = ent.stat()
                        audios.append((ent.path, st.st_size))
                    elif ext in SUB_EXTS:
                        subs.append(ent.path)
                    elif ext in IMAGE_EXTS:
                        st = ent.stat()
                        images.append((ent.path, ent.name, st.st_size, level))
            except OSError:
                continue
    return audios, subs, images, missing, docs


def _logical_stem(filename: str) -> str:
    stem = os.path.splitext(filename)[0]
    if stem.lower().endswith(BILING_SUFFIX):
        stem = stem[: -len(BILING_SUFFIX)]
    return stem


def _srt_rank(path: str) -> int:
    return SUB_PRIORITY.get(os.path.splitext(path)[1].lower(), 9)


def _dedupe_better(a: dict, b: dict) -> dict:
    """a/b 为同名同大小跨目录重复：返回更值得保留的一条。"""
    def rank(e):
        return (
            0 if e["srt"] else 1,
            0 if BILING_SUFFIX in e["name"] else 1,
            len(e["audio"]),
        )
    return a if rank(a) <= rank(b) else b


def scan_work_tracks(work: dict) -> tuple:
    """扫描单个作品，返回 (tracks, missing, sync_docs_abs, cover_rel)。"""
    abs_folder = work["abs"]
    audios, subs, images, missing, docs = _scan_dir(abs_folder)
    # 字幕索引：同目录同名优先，其次全作品同名兜底（作品内唯一时）
    sub_by_dir_stem = {}
    sub_by_stem = {}
    for s in subs:
        d = os.path.dirname(s)
        stem = os.path.splitext(os.path.basename(s))[0].lower()
        sub_by_dir_stem.setdefault((d, stem), []).append(s)
        sub_by_stem.setdefault(stem, []).append(s)

    entries = []
    for path, size in audios:
        d = os.path.dirname(path)
        fname = os.path.basename(path)
        stem = os.path.splitext(fname)[0]
        sub = None
        cand = sub_by_dir_stem.get((d, stem.lower()))
        if cand:
            sub = sorted(cand, key=_srt_rank)[0]
        if sub is None:
            cand = sub_by_stem.get(stem.lower())
            if cand:
                sub = sorted(
                    cand, key=lambda x: (os.path.dirname(x) != d, _srt_rank(x))
                )[0]
        entries.append(
            {
                "key": hashlib.sha1(to_rel(path).encode("utf-8")).hexdigest(),
                "name": fname,
                "audio": to_rel(path),
                "srt": to_rel(sub) if sub else "",
                "size": size,
                "dir": d,
            }
        )

    # 同目录同逻辑名变体去重（例：xxx.wav / xxx_日中双语.mp3 只留双语带字幕版）
    groups = {}
    for e in entries:
        groups.setdefault((e["dir"], _logical_stem(e["name"]).lower()), []).append(e)
    kept = []
    for _k, group in groups.items():
        if len(group) == 1:
            kept.append(group[0])
            continue
        group.sort(
            key=lambda e: (
                0 if e["srt"] else 1,
                0 if BILING_SUFFIX in e["name"] else 1,
                -e["size"],
                len(e["name"]),
            )
        )
        kept.append(group[0])

    # 跨目录重复同名同大小文件去重（有些作品里整个音轨目录被复制了两份）
    seen = {}
    final = []
    for e in kept:
        sig = (e["name"].lower(), e["size"])
        prev = seen.get(sig)
        if prev is None:
            seen[sig] = e
            final.append(e)
        else:
            better = _dedupe_better(prev, e)
            if better is not prev:
                final[final.index(prev)] = better
                seen[sig] = better

    for e in final:
        e.pop("dir", None)
    tracks = final
    tracks.sort(key=lambda e: (natkey(e["name"]), e["audio"]))
    try:
        cover = "" if missing else select_cover(work, images)
    except Exception:  # noqa: BLE001 - 选封面失败不影响音轨/字幕
        logger.exception("选择封面失败: %s", abs_folder)
        cover = ""
    return tracks, missing, docs, cover


def natkey(text: str):
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", text)]


# ---------------------------------------------------------------- 全局状态 + 缓存
STATE_LOCK = threading.RLock()
LIB_LOCK = threading.Lock()          # 单飞扫描锁
WORKS = []                           # 数据库作品清单（启动时加载，快）
LIB = {
    "ready": False,
    "scanning": False,
    "tracks": 0,
    "tracks_by_folder": {},          # normkey(rel folder) -> tracks
    "covers": {},                    # normkey(rel folder) -> cover 相对路径（无封面为 ""）
    "missing": {},                   # normkey(rel folder) -> bool
    "docs": {},                      # normkey(rel folder) -> [abs sync docs]
    "scanned_at": None,
    "elapsed": 0.0,
    "errors": [],
    "version": 0,
}
PORT = DEFAULT_PORT
BIND_HOST = "0.0.0.0"


def _do_scan() -> None:
    t0 = time.time()
    errors = []
    tracks_by_folder = {}
    covers_map = {}
    missing_map = {}
    docs_map = {}
    total = 0
    covered = 0
    for work in WORKS:
        try:
            tracks, missing, docs, cover = scan_work_tracks(work)
        except Exception as exc:  # noqa: BLE001 - 单部作品失败不影响整体
            logger.exception("扫描作品失败: %s", work["folder"])
            errors.append({"folder": work["folder"], "error": str(exc)})
            tracks, missing, docs, cover = [], not os.path.isdir(work["abs"]), [], ""
        key = normkey(work["folder"])
        tracks_by_folder[key] = tracks
        covers_map[key] = cover
        missing_map[key] = missing
        docs_map[key] = docs
        total += len(tracks)
        if cover:
            covered += 1
        logger.info(
            "扫描完成 [%s] 音轨 %d，封面 %s",
            work["folder"],
            len(tracks),
            ("有" if cover else "无"),
        )
    elapsed = round(time.time() - t0, 2)
    with STATE_LOCK:
        LIB.update(
            {
                "ready": True,
                "tracks": total,
                "tracks_by_folder": tracks_by_folder,
                "covers": covers_map,
                "missing": missing_map,
                "docs": docs_map,
                "scanned_at": now_iso(),
                "elapsed": elapsed,
                "errors": errors,
                "version": LIB["version"] + 1,
            }
        )
    logger.info(
        "媒体库扫描完成：作品 %d 部，音轨 %d 条，有封面 %d 部，耗时 %.2fs",
        len(WORKS),
        total,
        covered,
        elapsed,
    )


def ensure_library(force: bool = False) -> None:
    """确保媒体库已扫描；首次调用会阻塞等待扫描完成（单飞）。"""
    if not force:
        with STATE_LOCK:
            if LIB["ready"]:
                return
    with LIB_LOCK:
        if not force:
            with STATE_LOCK:
                if LIB["ready"]:
                    return
        with STATE_LOCK:
            LIB["scanning"] = True
        try:
            _do_scan()
        finally:
            with STATE_LOCK:
                LIB["scanning"] = False


def prewarm_async() -> None:
    def _run():
        try:
            ensure_library()
        except Exception:  # noqa: BLE001
            logger.exception("后台预热扫描失败")

    t = threading.Thread(target=_run, name="prewarm-scan", daemon=True)
    t.start()


# ---------------------------------------------------------------- 同步文档读写
SYNC_WRITE_LOCK = threading.Lock()
SYNC_HEADER_KEYS = {"updated", "device", "work", "tracks", "version"}


def parse_sync_doc(abs_path: str) -> list:
    """解析同步文档，返回 [{track, audio, position, duration, updated, device, doc_updated}]。"""
    try:
        with open(abs_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
            text = f.read()
    except OSError as exc:
        logger.warning("读取同步文档失败 %s: %s", abs_path, exc)
        return []
    blocks = []
    header = {}
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        low = line.lower()
        if low == "[track]" or low == "[tracks]":
            cur = {}
            blocks.append(cur)
            continue
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip().lower()
        v = v.strip()
        if k == "track":
            if cur is None or "track" in cur:
                cur = {}
                blocks.append(cur)
            cur["track"] = v
            continue
        if cur is None:
            if k in SYNC_HEADER_KEYS:
                header[k] = v
            continue
        if k in ("audio", "position", "duration", "updated", "device"):
            cur[k] = v
    doc_updated = header.get("updated", "")
    device = header.get("device", "")
    items = []
    for b in blocks:
        track = (b.get("track") or "").strip()
        if not track:
            continue
        try:
            position = float(b.get("position", "0") or 0)
        except ValueError:
            position = 0.0
        try:
            duration = float(b.get("duration", "0") or 0)
        except ValueError:
            duration = 0.0
        items.append(
            {
                "track": track,
                "audio": (b.get("audio") or "").strip(),
                "position": round(position, 2),
                "duration": round(duration, 2),
                "updated": (b.get("updated") or doc_updated or "").strip(),
                "device": (b.get("device") or device or "").strip(),
            }
        )
    return items


def build_sync_doc(work_name: str, entries: list, device: str) -> str:
    """生成同步文档文本（人读友好 + 机器可解析）。entries 已按 track 去重。"""
    lines = [
        "# ASMR-PLAYER-SYNC v1",
        "updated=%s" % now_iso(),
        "device=%s" % (device or "HiBy R6PRO"),
        "work=%s" % (work_name or ""),
        "tracks=%d" % len(entries),
        "",
    ]
    for e in entries:
        lines.append("[track]")
        lines.append("track=%s" % e["track"])
        if e.get("audio_rel"):
            lines.append("audio=%s" % e["audio_rel"])
        lines.append("position=%.2f" % max(0.0, float(e.get("position") or 0)))
        lines.append("duration=%.2f" % max(0.0, float(e.get("duration") or 0)))
        lines.append("updated=%s" % (e.get("updated") or now_iso()))
        lines.append("")
    return "\n".join(lines)


def write_sync_doc_atomic(abs_doc: str, text: str) -> None:
    """原子写入：先写同目录 .tmp，再 os.replace 覆盖，避免断电/并发读到半截文件。"""
    directory = os.path.dirname(abs_doc)
    tmp = os.path.join(
        directory, ".%s.tmp.%d.%d" % (SYNC_DOC_NAME, os.getpid(), threading.get_ident())
    )
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, abs_doc)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise


def work_for_audio(audio_rel: str):
    """根据音频相对路径找到所属作品（最长前缀匹配）。"""
    target = normkey(audio_rel.replace("\\", "/"))
    best = None
    best_len = -1
    for work in WORKS:
        prefix = normkey(work["folder"] + "/")
        if target.startswith(prefix) or target == normkey(work["folder"]):
            if len(prefix) > best_len:
                best = work
                best_len = len(prefix)
    return best


# ---------------------------------------------------------------- 播放器屏幕截图
# 用途：电脑端网页实时看到 HiBy R6PRO 的屏幕（只读截图）。操作屏幕仍用现有 scrcpy 窗口。
# 实现：adb exec-out screencap -p 取 PNG → Pillow 转 JPEG → 500ms 缓存 + 线程锁防堆叠。
SCREEN_LOCK = threading.Lock()
SCREEN_STATE = {
    "jpeg": b"",
    "mime": "image/jpeg",
    "width": 0,
    "height": 0,
    "captured_at": 0.0,
    "latency_ms": 0,
    "error": "",
    "error_at": 0.0,
}


def _adb_devices():
    """返回当前在线的 adb 设备序列号列表。"""
    try:
        proc = subprocess.run(
            [ADB_PATH, "devices"],
            capture_output=True,
            timeout=SCREEN_TIMEOUT_SEC,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("无法执行 adb（%s）：%s" % (ADB_PATH, exc))
    out = (proc.stdout or b"").decode("utf-8", errors="replace")
    serials = []
    for line in out.splitlines()[1:]:
        parts = line.split("\t")
        if len(parts) >= 2 and parts[1].strip() == "device":
            serials.append(parts[0].strip())
    return serials


def _screencap_png():
    """执行 adb screencap -p 返回 PNG 字节；配置序列号不在线时自动改用唯一在线设备重试一次。"""
    if not os.path.isfile(ADB_PATH):
        raise RuntimeError("未找到 adb：%s" % ADB_PATH)
    serial = ADB_SERIAL
    last_err = ""
    for attempt in (0, 1):
        cmd = [ADB_PATH] + (["-s", serial] if serial else []) + ["exec-out", "screencap", "-p"]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=SCREEN_TIMEOUT_SEC,
                creationflags=_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            last_err = "执行 adb 失败：%s" % exc
            break
        data = proc.stdout or b""
        if proc.returncode == 0 and data.startswith(b"\x89PNG"):
            return data
        last_err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()[:300]
        if not last_err:
            last_err = "adb 返回码 %d" % proc.returncode
        if attempt == 0:
            try:
                serials = _adb_devices()
            except RuntimeError:
                serials = []
            if serials and serial not in serials:
                serial = serials[0]
                continue
            break
    raise RuntimeError("截图失败：%s" % last_err)


def _png_to_jpeg(png: bytes):
    """PNG → JPEG（Pillow 不可用时返回 PNG 原字节 + image/png）。"""
    try:
        from PIL import Image
    except ImportError:
        return png, "image/png", 0, 0
    try:
        with Image.open(io.BytesIO(png)) as im:
            rgb = im.convert("RGB")
            width, height = rgb.width, rgb.height
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=SCREEN_JPEG_QUALITY, optimize=True)
            return buf.getvalue(), "image/jpeg", width, height
    except Exception:  # noqa: BLE001 - 转换失败就直接把 PNG 给前端
        logger.warning("PNG→JPEG 转换失败，直接返回 PNG", exc_info=True)
        return png, "image/png", 0, 0


def grab_screen(force: bool = False) -> dict:
    """取一帧屏幕截图（dict 副本）。500ms 内重复请求直接吃缓存，避免 adb 调用堆叠。"""
    now = time.time()
    with SCREEN_LOCK:
        # 失败后的短冷却，避免每 1.2 秒都去 hammer adb
        if (
            not force
            and SCREEN_STATE["error"]
            and (now - SCREEN_STATE["error_at"]) < 1.0
        ):
            raise RuntimeError(SCREEN_STATE["error"])
        if (
            not force
            and SCREEN_STATE["jpeg"]
            and (now - SCREEN_STATE["captured_at"]) < SCREEN_CACHE_SEC
        ):
            return dict(SCREEN_STATE)
        t0 = time.time()
        try:
            png = _screencap_png()
            data, mime, width, height = _png_to_jpeg(png)
        except Exception as exc:  # noqa: BLE001
            SCREEN_STATE.update(
                {
                    "jpeg": b"",
                    "captured_at": 0.0,
                    "error": str(exc),
                    "error_at": time.time(),
                    "latency_ms": int((time.time() - t0) * 1000),
                }
            )
            logger.warning("屏幕截图失败: %s", exc)
            raise
        SCREEN_STATE.update(
            {
                "jpeg": data,
                "mime": mime,
                "width": width,
                "height": height,
                "captured_at": time.time(),
                "latency_ms": int((time.time() - t0) * 1000),
                "error": "",
                "error_at": 0.0,
            }
        )
        return dict(SCREEN_STATE)


# ---------------------------------------------------------------- Flask 应用
def create_app() -> Flask:
    app = Flask(__name__)
    app.json.ensure_ascii = False
    app.json.sort_keys = False
    app.config["JSON_AS_ASCII"] = False

    @app.after_request
    def _after(resp: Response) -> Response:
        if request.path.startswith("/api/"):
            resp.headers.setdefault("Access-Control-Allow-Origin", "*")
            resp.headers.setdefault("Access-Control-Allow-Headers", "Content-Type")
            resp.headers.setdefault("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            if "json" in (resp.mimetype or ""):
                resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(ApiError)
    def _api_error(exc: ApiError):
        return jsonify({"ok": False, "error": exc.message}), exc.status

    @app.errorhandler(404)
    def _not_found(exc):
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "接口或路径不存在"}), 404
        return Response("404 Not Found", status=404, content_type="text/plain; charset=utf-8")

    @app.errorhandler(500)
    def _server_error(exc):
        logger.exception("服务器内部错误")
        if request.path.startswith("/api/"):
            return jsonify({"ok": False, "error": "服务器内部错误"}), 500
        return Response("500 服务器内部错误", status=500, content_type="text/plain; charset=utf-8")

    # ---------- 1. 健康检查 ----------
    @app.get("/api/player/health")
    def api_health():
        with STATE_LOCK:
            tracks = LIB["tracks"]
            ready = LIB["ready"]
            scanning = LIB["scanning"]
            scanned_at = LIB["scanned_at"]
            elapsed = LIB["elapsed"]
        with_srt = 0
        with_cover = 0
        if ready:
            with STATE_LOCK:
                for ts in LIB["tracks_by_folder"].values():
                    with_srt += sum(1 for t in ts if t["srt"])
                with_cover = sum(1 for c in LIB["covers"].values() if c)
        return jsonify(
            {
                "ok": True,
                "version": VERSION,
                "works": len(WORKS),
                "works_with_cover": with_cover,
                "tracks": tracks,
                "tracks_with_srt": with_srt,
                "started": STARTED,
                "ready": ready,
                "scanning": scanning,
                "scanned_at": scanned_at,
                "scan_elapsed_sec": elapsed,
                "root": NAS_ROOT,
                "port": PORT,
            }
        )

    # ---------- 2. 媒体库 ----------
    @app.get("/api/player/library")
    def api_library():
        global WORKS
        refresh = str(request.args.get("refresh", "")).lower() in ("1", "true", "yes", "on")
        if refresh:
            # 强制重扫时同时重新读取数据库 works 表，这样在字幕工具里新增的作品无需重启服务即可出现
            WORKS = load_works_from_db()
        ensure_library(force=refresh)
        with STATE_LOCK:
            works = []
            covered = 0
            for work in WORKS:
                key = normkey(work["folder"])
                tracks = LIB["tracks_by_folder"].get(key, [])
                cover = LIB["covers"].get(key, "")
                if cover:
                    covered += 1
                works.append(
                    {
                        "id": work["id"],
                        "name": work["name"],
                        "folder": work["folder"],
                        "cover": cover,
                        "missing": bool(LIB["missing"].get(key, work["missing"])),
                        "tracks": [
                            {
                                "key": t["key"],
                                "name": t["name"],
                                "audio": t["audio"],
                                "srt": t["srt"],
                                "size": t["size"],
                            }
                            for t in tracks
                        ],
                    }
                )
            payload = {
                "ok": True,
                "root": NAS_ROOT,
                "works_count": len(works),
                "works_with_cover": covered,
                "tracks_count": LIB["tracks"],
                "scanned_at": LIB["scanned_at"],
                "from_cache": not refresh,
                "works": works,
            }
            errors = list(LIB["errors"])
        if errors:
            payload["errors"] = errors
        return jsonify(payload)

    # ---------- 3. 字幕原文 ----------
    @app.get("/api/player/srt")
    def api_srt():
        rel = request.args.get("path", "")
        abs_path = resolve_rel(rel, allowed_exts=SUB_EXTS)
        try:
            with open(abs_path, "rb") as f:
                raw = f.read()
        except OSError as exc:
            raise ApiError("读取字幕失败: %s" % exc, 500)
        text = decode_text(raw)
        resp = Response(text, content_type="text/plain; charset=utf-8")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    # ---------- 4. 音频流（Range） ----------
    @app.get("/api/player/audio")
    def api_audio():
        rel = request.args.get("path", "")
        abs_path = resolve_rel(rel, allowed_exts=AUDIO_EXTS)
        ext = os.path.splitext(abs_path)[1].lower()
        return send_file(
            abs_path,
            mimetype=MIME_BY_EXT.get(ext, "application/octet-stream"),
            conditional=True,
            etag=True,
            last_modified=os.path.getmtime(abs_path),
        )

    # ---------- 5. 通用下载 ----------
    @app.get("/api/player/download")
    def api_download():
        rel = request.args.get("path", "")
        abs_path = resolve_rel(rel, must_be_file=True)
        ext = os.path.splitext(abs_path)[1].lower()
        return send_file(
            abs_path,
            mimetype=MIME_BY_EXT.get(ext, "application/octet-stream"),
            as_attachment=request.args.get("inline") != "1",
            download_name=os.path.basename(abs_path),
            conditional=True,
            etag=True,
            last_modified=os.path.getmtime(abs_path),
        )

    # ---------- 5.1 作品封面图片 ----------
    @app.get("/api/player/cover")
    def api_cover():
        """返回作品封面图片（jpg/png/webp/bmp/gif/tiff/avif）。

        path 为相对 NAS 根的路径（与 library 里 work.cover 同口径），
        支持 HEAD；封面基本不变，允许客户端缓存一天。
        """
        rel = request.args.get("path", "")
        abs_path = resolve_rel(rel, allowed_exts=COVER_EXTS)
        ext = os.path.splitext(abs_path)[1].lower()
        resp = send_file(
            abs_path,
            mimetype=MIME_BY_EXT.get(ext, "image/jpeg"),
            conditional=True,
            etag=True,
            last_modified=os.path.getmtime(abs_path),
        )
        resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp

    # ---------- 5.2 播放器屏幕截图（实时看屏，供电脑端网页使用） ----------
    def _screen_response():
        try:
            shot = grab_screen()
        except Exception as exc:  # noqa: BLE001
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "屏幕截图暂不可用：%s" % exc,
                        "adb": ADB_PATH,
                        "serial": ADB_SERIAL,
                        "hint": "请确认手机已用 USB 连接并已授权 adb（scrcpy 能显示画面即表示连接正常）",
                    }
                ),
                503,
            )
        resp = Response(shot["jpeg"], content_type=shot["mime"])
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        if shot["captured_at"]:
            resp.headers["X-Screen-Captured"] = (
                datetime.fromtimestamp(shot["captured_at"])
                .astimezone()
                .replace(microsecond=0)
                .isoformat()
            )
        resp.headers["X-Screen-Latency-Ms"] = str(shot["latency_ms"])
        if shot["width"] and shot["height"]:
            resp.headers["X-Screen-Size"] = "%dx%d" % (shot["width"], shot["height"])
        return resp

    @app.get("/api/player/screen.jpg")
    def api_screen_jpg():
        return _screen_response()

    @app.get("/api/player/screen")
    def api_screen():
        return _screen_response()

    # ---------- 6. 读取进度 ----------
    @app.get("/api/player/progress")
    def api_progress_get():
        items = []
        errors = []
        seen = set()
        for work in WORKS:
            key = normkey(work["folder"])
            if not os.path.isdir(work["abs"]):
                continue
            candidates = [os.path.join(work["abs"], SYNC_DOC_NAME)]
            with STATE_LOCK:
                candidates.extend(LIB["docs"].get(key, []))
            for doc in candidates:
                if doc in seen or not os.path.isfile(doc):
                    continue
                seen.add(doc)
                for it in parse_sync_doc(doc):
                    audio_rel = it.get("audio") or ""
                    if audio_rel:
                        audio_global = work["folder"] + "/" + audio_rel.lstrip("/")
                    else:
                        audio_global = ""
                    items.append(
                        {
                            "folder": work["folder"],
                            "work": work["name"],
                            "track": it["track"],
                            "audio": audio_global,
                            "position": it["position"],
                            "duration": it["duration"],
                            "updated": it["updated"],
                            "device": it.get("device", ""),
                        }
                    )
        items.sort(key=lambda x: (x["updated"] or ""), reverse=True)
        payload = {"ok": True, "count": len(items), "items": items}
        if errors:
            payload["errors"] = errors
        return jsonify(payload)

    # ---------- 7. 写入进度 ----------
    @app.post("/api/player/progress")
    def api_progress_post():
        data = request.get_json(force=True, silent=True)
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise ApiError("请求体必须是 {\"items\": [...]}", 400)
        dry_run = str(request.args.get("dry_run", "")).lower() in ("1", "true", "yes", "on")
        device = str(data.get("device") or "HiBy R6PRO").strip() or "HiBy R6PRO"
        raw_items = data["items"]
        if not raw_items:
            return jsonify({"ok": True, "written": 0, "errors": [], "dry_run": dry_run})
        errors = []
        per_work = {}   # normkey(folder) -> {'work':..., 'entries': {track: entry}}
        written = 0
        for idx, item in enumerate(raw_items):
            if not isinstance(item, dict):
                errors.append({"index": idx, "error": "item 不是对象"})
                continue
            audio_rel = str(item.get("audio") or "").strip()
            track = str(item.get("track") or "").strip() or os.path.basename(audio_rel)
            if not audio_rel:
                errors.append({"index": idx, "track": track, "error": "缺少 audio 字段"})
                continue
            if any(part == ".." for part in audio_rel.replace("\\", "/").split("/")):
                errors.append({"index": idx, "track": track, "error": "路径非法"})
                continue
            work = work_for_audio(audio_rel)
            if work is None:
                errors.append(
                    {"index": idx, "track": track, "error": "audio 不在任何作品目录中: %s" % audio_rel}
                )
                continue
            try:
                position = float(item.get("position", 0) or 0)
            except (TypeError, ValueError):
                position = 0.0
            try:
                duration = float(item.get("duration", 0) or 0)
            except (TypeError, ValueError):
                duration = 0.0
            prefix = normkey(work["folder"] + "/")
            norm_audio = normkey(audio_rel)
            if norm_audio.startswith(prefix):
                audio_within = audio_rel.replace("\\", "/")[len(work["folder"]) + 1 :]
            else:
                audio_within = os.path.basename(audio_rel)
            entry = {
                "track": track,
                "audio": audio_rel,
                "audio_rel": audio_within.lstrip("/"),
                "position": position,
                "duration": duration,
                "updated": str(item.get("updated") or now_iso()),
            }
            slot = per_work.setdefault(
                normkey(work["folder"]), {"work": work, "entries": {}}
            )
            # 同一作品同一 track 取最后一次上报
            slot["entries"][track] = entry

        previews = []
        for slot in per_work.values():
            work = slot["work"]
            abs_folder = work["abs"]
            abs_doc = os.path.join(abs_folder, SYNC_DOC_NAME)
            if not os.path.isdir(abs_folder):
                for track in slot["entries"]:
                    errors.append(
                        {"folder": work["folder"], "track": track, "error": "作品目录不存在，无法写入"}
                    )
                continue
            try:
                # 读旧文档 → 合并 → 原子写入 全部放在同一把锁内，避免多客户端并发写丢条目
                with SYNC_WRITE_LOCK:
                    existing = []
                    if os.path.isfile(abs_doc):
                        existing = parse_sync_doc(abs_doc)
                    merged = {}
                    for old in existing:
                        merged[old["track"]] = {
                            "track": old["track"],
                            "audio_rel": old.get("audio") or "",
                            "position": old.get("position") or 0,
                            "duration": old.get("duration") or 0,
                            "updated": old.get("updated") or now_iso(),
                        }
                    merged.update(slot["entries"])
                    entries = sorted(merged.values(), key=lambda e: natkey(e["track"]))
                    text = build_sync_doc(work["name"], entries, device)
                    if not dry_run:
                        write_sync_doc_atomic(abs_doc, text)
                previews.append({"folder": work["folder"], "path": abs_doc, "text": text})
                written += len(slot["entries"])
                if not dry_run:
                    logger.info("写入同步文档 %s (%d 条)", to_rel(abs_doc), len(slot["entries"]))
            except Exception as exc:  # noqa: BLE001
                logger.exception("写入同步文档失败 %s", abs_doc)
                for track in slot["entries"]:
                    errors.append(
                        {"folder": work["folder"], "track": track, "error": "写入失败: %s" % exc}
                    )
        payload = {
            "ok": True,
            "written": written,
            "errors": errors,
            "dry_run": dry_run,
            "works_written": len(per_work),
        }
        if dry_run:
            payload["preview"] = [
                {"folder": p["folder"], "path": to_rel(p["path"]), "text": p["text"]}
                for p in previews
            ]
        return jsonify(payload)

    # ---------- 8. 局域网信息 ----------
    @app.get("/api/player/network")
    def api_network():
        ips = local_ipv4_addresses()
        primary = ips[0] if ips else "127.0.0.1"
        return jsonify(
            {
                "ok": True,
                "hostname": socket.gethostname(),
                "bind_host": BIND_HOST,
                "port": PORT,
                "ip": primary,
                "ips": ips,
                "urls": ["http://%s:%d" % (ip, PORT) for ip in ips],
                "nas_host": nas_host_hint(),
                "root": NAS_ROOT,
                "version": VERSION,
            }
        )

    # ---------- 9. 电脑端管理页 ----------
    @app.get("/")
    def index():
        return Response(INDEX_HTML, content_type="text/html; charset=utf-8")

    @app.get("/m")
    def mobile_player():
        """手机端（iPhone Safari / 安卓浏览器）移动播放页：作品库/封面/分P/字幕/进度同步。"""
        path = os.path.join(APP_DIR, "mobile_player.html")
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return Response(fh.read(), content_type="text/html; charset=utf-8")
        except OSError as exc:
            return Response("移动播放页缺失: %s" % exc, status=500,
                            content_type="text/plain; charset=utf-8")

    @app.get("/favicon.ico")
    def favicon():
        return Response(status=204)

    return app


def decode_text(raw: bytes) -> str:
    """字幕文件解码：UTF-8(含 BOM) 优先，其次 UTF-16，最后 GB18030 兜底。"""
    if not raw:
        return ""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def nas_host_hint() -> str:
    """从 NAS 根 UNC 路径里提取 NAS 主机 IP，用于优先选出同网段的局域网地址。"""
    m = re.match(r"^\\\\([0-9]{1,3}(?:\.[0-9]{1,3}){3})\\", NAS_ROOT)
    return m.group(1) if m else ""


def local_ipv4_addresses() -> list:
    """
    枚举本机 IPv4 地址，并把与 NAS 同网段的地址排在最前
    （本机除了局域网 192.168.x.x 还可能有 VirtualBox 等虚拟网卡，不能取第一个）。
    """
    ips = []

    def add(ip: str) -> None:
        if ip and not ip.startswith("127.") and ip not in ips:
            ips.append(ip)

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("192.168.1.1", 80))
            add(sock.getsockname()[0])
        finally:
            sock.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except OSError:
        pass
    hint = nas_host_hint()
    subnet_prefix = hint.rsplit(".", 1)[0] + "." if hint else ""

    def score(ip: str) -> int:
        if subnet_prefix and ip.startswith(subnet_prefix):
            return 0          # 与 NAS 同网段，手机端可直接访问
        if ip.startswith(("192.168.", "10.")):
            return 1          # 常见家用局域网
        if ip.startswith("172."):
            return 2
        if ip.startswith("169.254."):
            return 4          # 自动专用地址，通常不可用
        return 3

    ips.sort(key=lambda ip: (score(ip), ip))
    if not ips:
        ips.append("127.0.0.1")
    return ips


# ---------------------------------------------------------------- 电脑端管理页 HTML
INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ASMR 播放器桥接 · 电脑端</title>
<style>
  :root { color-scheme: light dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: "Microsoft YaHei", "PingFang SC", system-ui, sans-serif;
         background: #f5f6f8; color: #222; }
  header { background: #2f6fed; color: #fff; padding: 14px 20px; }
  header h1 { margin: 0; font-size: 20px; font-weight: 600; }
  header .sub { margin-top: 4px; font-size: 13px; opacity: .9; }
  main { padding: 16px 20px 40px; max-width: 1200px; margin: 0 auto; }
  .cards { display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }
  .card { background: #fff; border-radius: 10px; padding: 12px 16px; min-width: 150px;
          box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  .card .k { font-size: 12px; color: #666; }
  .card .v { font-size: 22px; font-weight: 600; margin-top: 4px; word-break: break-all; }
  .card .v.small { font-size: 14px; font-weight: 500; }
  .sec { margin: 18px 0 10px; font-size: 15px; color: #333; font-weight: 600; }
  .screenpanel { display: flex; gap: 16px; flex-wrap: wrap; background: #fff; border-radius: 10px;
                 padding: 14px 16px; box-shadow: 0 1px 3px rgba(0,0,0,.08); margin-bottom: 16px; }
  .screenbox { position: relative; width: 240px; min-height: 400px; background: #111;
               border-radius: 8px; overflow: hidden; flex: 0 0 auto;
               display: flex; align-items: center; justify-content: center; }
  #screenImg { width: 100%; height: auto; display: block; }
  .screenph { position: absolute; color: #aaa; font-size: 12px; text-align: center; padding: 0 10px; }
  .screenmeta { flex: 1 1 260px; font-size: 13px; color: #555; line-height: 1.8; }
  .screenmeta .kv { color: #888; }
  .toolbar { display: flex; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; align-items: center; }
  button { font: inherit; padding: 8px 16px; border-radius: 8px; border: 1px solid #2f6fed;
           background: #2f6fed; color: #fff; cursor: pointer; }
  button.secondary { background: #fff; color: #2f6fed; }
  button:disabled { opacity: .5; cursor: wait; }
  .hint { font-size: 13px; color: #666; }
  .tablewrap { background: #fff; border-radius: 10px; overflow: hidden;
               box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  table { width: 100%; border-collapse: collapse; font-size: 14px; }
  th, td { padding: 9px 12px; text-align: left; border-bottom: 1px solid #eceef1; vertical-align: top; }
  th { background: #fafbfc; font-weight: 600; color: #444; position: sticky; top: 0; }
  tr.work { cursor: pointer; }
  tr.work:hover { background: #f3f7ff; }
  tr.detail td { background: #fafbfc; padding: 0 12px 12px 32px; }
  .trackline { display: flex; gap: 10px; padding: 4px 0; font-size: 13px; border-bottom: 1px dashed #eee; }
  .trackline:last-child { border-bottom: none; }
  .tag { display: inline-block; padding: 0 6px; border-radius: 4px; font-size: 11px; line-height: 18px; }
  .tag.ok { background: #e6f4ea; color: #1e7e34; }
  .tag.no { background: #fdecea; color: #b3261e; }
  .tag.warn { background: #fff4e5; color: #a15c00; }
  .muted { color: #888; }
  .progressbar { height: 6px; background: #e8eaed; border-radius: 3px; margin-top: 4px; width: 160px; max-width: 100%; }
  .progressbar > i { display: block; height: 100%; background: #2f6fed; border-radius: 3px; }
  .err { color: #b3261e; font-size: 13px; margin: 8px 0; }
  footer { margin-top: 20px; font-size: 12px; color: #777; line-height: 1.7; }
  code { background: #eef1f5; padding: 1px 5px; border-radius: 4px; }
</style>
</head>
<body>
<header>
  <h1>ASMR 播放器桥接 · 电脑端</h1>
  <div class="sub">NAS 媒体库 / 音频流 / 字幕 / 播放进度同步 &nbsp;|&nbsp; 手机端访问：<span id="phoneurl">加载中…</span></div>
</header>
<main>
  <div class="cards">
    <div class="card"><div class="k">桥接状态</div><div class="v small" id="statStatus">加载中…</div></div>
    <div class="card"><div class="k">作品数</div><div class="v" id="statWorks">-</div></div>
    <div class="card"><div class="k">音轨数</div><div class="v" id="statTracks">-</div></div>
    <div class="card"><div class="k">有字幕 / 缺字幕</div><div class="v small" id="statSrt">-</div></div>
    <div class="card"><div class="k">同步文档条数</div><div class="v" id="statProgress">-</div></div>
    <div class="card"><div class="k">最近扫描</div><div class="v small" id="statScan">-</div></div>
  </div>

  <div class="sec">播放器屏幕（实时）</div>
  <div class="screenpanel">
    <div class="screenbox">
      <img id="screenImg" alt="播放器屏幕（实时）" style="display:none">
      <div class="screenph" id="screenPh">正在连接播放器屏幕…</div>
    </div>
    <div class="screenmeta">
      <div id="screenInfo"><span class="kv">状态：</span>等待第一帧…</div>
      <div class="muted" style="margin-top:8px">
        画面每 1.2 秒自动刷新（只读截图，不操作设备）。<br>
        操作屏幕请用电脑端 scrcpy：<code>android-tools\scrcpy-win64-v5.0.1\scrcpy.exe</code><br>
        或双击桌面「播放器投屏-电脑操控.cmd」；本页只负责显示画面。
      </div>
    </div>
  </div>

  <div class="toolbar">
    <button id="btnRefresh">刷新进度</button>
    <button id="btnRescan" class="secondary">重新扫描媒体库</button>
    <span class="hint" id="hint">首次扫描 NAS 约需数秒，请稍候。</span>
  </div>
  <div class="err" id="errBox" style="display:none"></div>

  <div class="tablewrap">
    <table>
      <thead>
        <tr><th style="width:42%">作品</th><th style="width:10%">音轨</th><th style="width:26%">最近同步音轨 / 进度</th><th style="width:22%">更新时间</th></tr>
      </thead>
      <tbody id="tbody">
        <tr><td colspan="4" class="muted">加载中…</td></tr>
      </tbody>
    </table>
  </div>

  <footer>
    接口示例：<code>GET /api/player/health</code> · <code>GET /api/player/library</code> ·
    <code>GET /api/player/srt?path=…</code> · <code>GET /api/player/audio?path=…</code> ·
    <code>GET /api/player/download?path=…</code> · <code>GET /api/player/cover?path=…</code> ·
    <code>GET /api/player/screen.jpg</code> · <code>GET/POST /api/player/progress</code> ·
    <code>GET /api/player/network</code><br>
    同步文档写入各作品目录下的 <code>_ASMR播放器同步.txt</code>（UTF-8，原子写入，其余文件只读）。
  </footer>
</main>
<script>
(function () {
  "use strict";
  var libraryData = null;   // { works: [...] }
  var progressByFolder = {}; // folder -> { recent: item, tracks: {track: item} }
  var expanded = {};
  var loadSeq = 0;

  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmtTime(iso) {
    if (!iso) return "—";
    var t = new Date(iso);
    if (isNaN(t.getTime())) return iso;
    function p(n) { return n < 10 ? "0" + n : "" + n; }
    return t.getFullYear() + "-" + p(t.getMonth() + 1) + "-" + p(t.getDate()) + " " +
           p(t.getHours()) + ":" + p(t.getMinutes()) + ":" + p(t.getSeconds());
  }
  function fmtDur(sec) {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    var h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
    function p(n) { return n < 10 ? "0" + n : "" + n; }
    return (h > 0 ? h + ":" + p(m) : m) + ":" + p(s);
  }
  function setErr(msg) {
    var box = $("errBox");
    if (!msg) { box.style.display = "none"; box.textContent = ""; return; }
    box.style.display = "block";
    box.textContent = msg;
  }
  function setHint(msg) { $("hint").textContent = msg || ""; }

  function fetchJSON(url, opts) {
    return fetch(url, opts).then(function (r) {
      return r.json().then(function (j) {
        if (!r.ok) throw new Error((j && j.error) || ("HTTP " + r.status));
        return j;
      });
    });
  }

  function renderStats() {
    var lib = libraryData;
    var tracks = lib.tracks_count || 0;
    var works = lib.works_count || 0;
    $("statWorks").textContent = works;
    $("statTracks").textContent = tracks;
    var withSrt = 0, noSrt = 0, missingWorks = 0;
    lib.works.forEach(function (w) {
      if (w.missing) missingWorks++;
      (w.tracks || []).forEach(function (t) {
        if (t.srt) withSrt++; else noSrt++;
      });
    });
    $("statSrt").textContent = withSrt + " / " + noSrt + (missingWorks ? "（" + missingWorks + " 部目录缺失）" : "");
    $("statScan").textContent = lib.scanned_at ? fmtTime(lib.scanned_at) : "—";
  }

  function renderStatus(net) {
    if (net) {
      $("phoneurl").textContent = "http://" + net.ip + ":" + net.port;
    }
  }

  function renderTable() {
    var tbody = $("tbody");
    if (!libraryData || !libraryData.works.length) {
      tbody.innerHTML = '<tr><td colspan="4" class="muted">暂无作品数据</td></tr>';
      return;
    }
    var html = "";
    libraryData.works.forEach(function (w) {
      var ts = w.tracks || [];
      var prog = progressByFolder[w.folder] || {};
      var recent = prog.recent || null;
      var withSrt = 0;
      ts.forEach(function (t) { if (t.srt) withSrt++; });
      var progressCell;
      if (recent) {
        var pct = recent.duration > 0 ? Math.min(100, Math.round(recent.position / recent.duration * 100)) : 0;
        progressCell = '<div>' + esc(recent.track) + '</div>' +
          '<div class="muted">' + fmtDur(recent.position) + ' / ' + fmtDur(recent.duration) +
          '（' + pct + '%）</div>' +
          '<div class="progressbar"><i style="width:' + pct + '%"></i></div>';
      } else {
        progressCell = '<span class="muted">尚无同步进度</span>';
      }
      var badge = w.missing ? '<span class="tag warn">目录缺失</span>' :
                  (ts.length ? '<span class="tag ok">可播放</span>' : '<span class="tag warn">无音轨</span>');
      html += '<tr class="work" data-folder="' + esc(w.folder) + '">' +
        '<td><div>' + esc(w.name) + '</div><div class="muted" style="font-size:12px">' +
          esc(w.folder) + ' ' + badge + '</div></td>' +
        '<td>' + ts.length + (ts.length ? '（字幕 ' + withSrt + '）' : '') + '</td>' +
        '<td>' + progressCell + '</td>' +
        '<td>' + (recent ? fmtTime(recent.updated) : '—') + '</td>' +
        '</tr>';
      var open = expanded[w.folder];
      html += '<tr class="detail" style="display:' + (open ? "table-row" : "none") + '"><td colspan="4">';
      if (!ts.length) {
        html += '<span class="muted">' + (w.missing ? "作品目录不存在（NAS 上未找到）" : "该作品目录没有可播放音频") + '</span>';
      } else {
        ts.forEach(function (t) {
          var tp = (prog.tracks && prog.tracks[t.name]) || null;
          html += '<div class="trackline"><span style="flex:1">' + esc(t.name) + '</span>' +
            '<span>' + (t.srt ? '<span class="tag ok">字幕</span>' : '<span class="tag no">无字幕</span>') + '</span>' +
            '<span class="muted" style="min-width:150px;text-align:right">' +
              (tp ? fmtDur(tp.position) + " / " + fmtDur(tp.duration) + " · " + fmtTime(tp.updated) : "—") +
            '</span></div>';
        });
      }
      html += '</td></tr>';
    });
    tbody.innerHTML = html;
    Array.prototype.forEach.call(tbody.querySelectorAll("tr.work"), function (tr) {
      tr.addEventListener("click", function () {
        var folder = tr.getAttribute("data-folder");
        expanded[folder] = !expanded[folder];
        renderTable();
      });
    });
  }

  function loadLibrary(force) {
    var seq = ++loadSeq;
    setErr("");
    setHint(force ? "正在重新扫描 NAS 媒体库（可能需要数秒到数十秒）…" : "正在加载媒体库（首次扫描 NAS 可能需要数秒）…");
    var url = "/api/player/library" + (force ? "?refresh=1" : "");
    return fetchJSON(url).then(function (lib) {
      if (seq !== loadSeq) return;
      libraryData = lib;
      renderStats();
      setHint(force ? "媒体库已重新扫描完成。" : "媒体库已加载。");
      return loadProgress();
    }).catch(function (e) {
      if (seq === loadSeq) { setErr("加载媒体库失败：" + e.message); setHint(""); }
    });
  }

  function loadProgress() {
    return fetchJSON("/api/player/progress").then(function (p) {
      progressByFolder = {};
      (p.items || []).forEach(function (it) {
        var slot = progressByFolder[it.folder] || (progressByFolder[it.folder] = { tracks: {} });
        slot.tracks[it.track] = it;
        if (!slot.recent || String(it.updated) > String(slot.recent.updated)) slot.recent = it;
      });
      $("statProgress").textContent = (p.items || []).length;
      renderTable();
    }).catch(function (e) { setErr("读取同步进度失败：" + e.message); });
  }

  function loadHealthAndNetwork() {
    Promise.all([
      fetchJSON("/api/player/health").catch(function () { return null; }),
      fetchJSON("/api/player/network").catch(function () { return null; })
    ]).then(function (arr) {
      var h = arr[0], n = arr[1];
      if (n) renderStatus(n);
      if (h) {
        var txt = h.ok ? (h.ready ? "运行正常" : (h.scanning ? "运行中（媒体库扫描中）" : "运行中（媒体库未扫描）")) : "异常";
        txt += " · v" + h.version + " · 端口 " + h.port;
        $("statStatus").textContent = txt;
      }
    });
  }

  function refreshAll() {
    var b = $("btnRefresh"), b2 = $("btnRescan");
    b.disabled = true; b2.disabled = true;
    loadHealthAndNetwork();
    loadProgress().then(function () { b.disabled = false; b2.disabled = false; });
  }

  $("btnRefresh").addEventListener("click", refreshAll);
  $("btnRescan").addEventListener("click", function () {
    this.disabled = true;
    var self = this;
    loadLibrary(true).then(function () { self.disabled = false; });
  });

  // ---------------- 播放器屏幕（实时） ----------------
  var screenImg = $("screenImg");
  var screenPh = $("screenPh");
  var screenInfo = $("screenInfo");
  var screenBusy = false;
  var screenOk = false;
  function refreshScreen() {
    if (document.hidden || screenBusy) return;
    screenBusy = true;
    var t0 = (window.performance && performance.now) ? performance.now() : Date.now();
    var probe = new Image();
    probe.onload = function () {
      screenImg.src = probe.src;
      screenImg.style.display = "block";
      screenPh.style.display = "none";
      screenOk = true;
      var ms = ((window.performance && performance.now) ? performance.now() : Date.now()) - t0;
      var dim = probe.naturalWidth ? (probe.naturalWidth + "×" + probe.naturalHeight) : "";
      screenInfo.innerHTML = '<span class="kv">状态：</span>实时更新中 · 最近刷新 ' +
        fmtTime(new Date().toISOString()) + ' · ' + Math.round(ms) + 'ms' + (dim ? ' · ' + dim : '');
      screenBusy = false;
    };
    probe.onerror = function () {
      screenBusy = false;
      if (!screenOk) {
        screenPh.textContent = "截图暂不可用（adb/设备未连接），稍后自动重试";
        screenPh.style.display = "block";
        screenInfo.innerHTML = '<span class="kv">状态：</span>暂不可用（adb 或设备连接异常）';
      }
    };
    probe.src = "/api/player/screen.jpg?t=" + Date.now();
  }
  document.addEventListener("visibilitychange", function () { if (!document.hidden) refreshScreen(); });
  refreshScreen();
  setInterval(refreshScreen, 1200);

  loadHealthAndNetwork();
  loadLibrary(false);
  setInterval(function () { loadHealthAndNetwork(); loadProgress(); }, 30000);
})();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- 入口
def main() -> int:
    global PORT, BIND_HOST, WORKS
    parser = argparse.ArgumentParser(description="ASMR 播放器桥接服务")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="监听端口，默认 8010")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    parser.add_argument("--no-prewarm", action="store_true", help="启动时不后台预热扫描媒体库")
    args = parser.parse_args()

    setup_logging()
    PORT = args.port
    BIND_HOST = args.host
    logger.info("===== ASMR 播放器桥接服务 v%s 启动 =====", VERSION)
    logger.info("NAS 根: %s", NAS_ROOT)
    logger.info("数据库(只读): %s", DB_PATH)
    logger.info("屏幕截图 adb: %s（设备 %s）", ADB_PATH, ADB_SERIAL)
    WORKS = load_works_from_db()
    logger.info("作品 %d 部，监听 %s:%d", len(WORKS), BIND_HOST, PORT)

    app = create_app()
    if not args.no_prewarm:
        prewarm_async()

    try:
        from waitress import serve  # type: ignore

        logger.info("使用 waitress 生产级 WSGI 服务器")
        serve(app, host=BIND_HOST, port=PORT, threads=8, channel_timeout=300)
        return 0
    except ImportError:
        pass

    logger.info("使用 Flask 内置服务器（开发级；局域网单客户端足够）")
    app.run(host=BIND_HOST, port=PORT, threaded=True, debug=False, use_reloader=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
