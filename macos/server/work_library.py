# -*- coding: utf-8 -*-
"""作品库扫描与封面解析（纯逻辑，无框架依赖）。

约定：
  * 用户在「导入」时指定一个文件夹作为**母文件夹**（root）；
  * 母文件夹下的**每一个一级子文件夹 = 一部作品**；
  * 作品内容递归扫描（含 本編 / 特典 之类嵌套目录）；
  * 作品封面取该子文件夹内的**任意一张图片**，默认自动挑选，用户可随时改。
"""
import os
import re

try:
    import text_fix as _tf
except Exception:
    _tf = None

AUDIO_EXT = {'.mp3', '.wav', '.m4a', '.flac', '.ogg', '.opus', '.aac', '.wma', '.ape'}
IMAGE_EXT = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.tif', '.tiff', '.avif'}
SUBTITLE_EXT = {'.srt', '.vtt', '.lrc', '.ass', '.ssa'}
# 可以和音频「配对」当字幕用的文件：除正式字幕外还包括 .txt
# （很多作品自带一行一句的原生 txt 字幕）。
# 注意 .txt 不列进 `subtitles`，否则说明文档之类的纯文本会混进「字幕文件」列表。
PAIR_SUB_EXT = SUBTITLE_EXT | {'.txt'}
VIDEO_EXT = {'.mp4', '.mkv', '.webm', '.mov', '.avi'}
TEXT_EXT = {'.txt', '.md', '.json', '.nfo'}

# 全部「可能是文件扩展名」的后缀，**按长度倒序**。
# 用于 `strip_known_ext()`：只剥自己认识的后缀，绝不像 os.path.splitext 那样乱猜
# （`1.道案内` 会被 splitext 切成 ('1', '.道案内')，把序号后面的内容全当扩展名丢掉）。
_ALL_EXT_SORTED = tuple(sorted(
    AUDIO_EXT | IMAGE_EXT | SUBTITLE_EXT | VIDEO_EXT | TEXT_EXT
    | {'.m4v', '.ogv', '.ts', '.m2ts', '.flv', '.wmv', '.mpg', '.mpeg', '.3gp'},
    key=len, reverse=True,
))

# 同一音频配到多个字幕时的取舍优先级（数字小的优先）。
# ⚠️ `.srt` 必须第一（2026-09-16）：SeriesA 库里同一音频常同时存在 `.srt` 与
# `.vtt`，但 `.srt` 是人工校对的**中日双语**，`.vtt` 多为机器生成的**纯中文**。
# 曾经 `.vtt` 优先，导致 89/344 个音频绑到纯中文的次等字幕。
# **这是全项目唯一的字幕优先级定义** —— `find_sidecar_subtitles` 与
# `build_tracks` 都必须用它，两处各写一份的话迟早会不一致
# （实际踩过：`build_tracks` 里没排序，取到了 os.walk 先遇到的 `.vtt`）。
SUB_EXT_PRIORITY = {'.srt': 0, '.ass': 1, '.ssa': 2, '.vtt': 3, '.lrc': 4, '.txt': 5}


def sub_ext_rank(name):
    """字幕候选的扩展名优先级（越小越优先，未知扩展名排最后）。"""
    return SUB_EXT_PRIORITY.get(os.path.splitext(name)[1].lower(), 9)

# 文件名里出现这些词，优先当作封面（同尺寸量级时的加分项）
COVER_HINTS = (
    'cover', 'jacket', 'package', 'front', 'main', 'folder', 'title',
    '封面', '表紙', 'パッケージ', 'ジャケット', 'サムネ', 'ロゴ',
)
# 明显不像封面的图（图标/横幅/截图水印）
COVER_EXCLUDE = ('icon', 'logo', 'banner', 'sprite', 'button', 'arrow', 'icon_')

# 小于这个像素面积（约 300x300）视为缩略图/图标，有更大图时不予考虑
MIN_COVER_AREA = 300 * 300

# 认为「清晰到能当封面」的面积阈值（约 400x400）
GOOD_COVER_AREA = 400 * 400

_NUM_RE = re.compile(r'(\d+)')


def natural_key(s):
    """自然排序键：让 2 < 10，且中文/日文按原序稳定排列。"""
    return [int(t) if t.isdigit() else t.lower() for t in _NUM_RE.split(str(s))]


def _norm(p):
    if not p:
        return ''
    if _tf is not None:
        return _tf.resolve_disk_path(p)
    return os.path.abspath(os.path.expanduser(p))


_WORK_PART_DIR_RE = re.compile(
    r'^(?:(?:\d+[._\-\s]*)?(?:mp3|wav|flac|m4a|aac|ogg|mp4|mkv|audio|video|voice|tracks?|'
    r'bonus|extra|extras|omake|se|bgm|cover|covers|img|images?|image|art|artwork|cg|script|scripts|'
    r'本編|本编|特典|附赠|附贈|おまけ|音声|音频|音頻|视频|視頻|字幕|台本|画像|图片|圖片|封面|無損|无损|有损|有損)'
    r'(?:[\s_\-]*[\(（\[【][^\)）\]】]*[\)）\]】])?)$',
    re.IGNORECASE,
)


def _dir_has_media_direct(folder):
    try:
        with os.scandir(folder) as it:
            for e in it:
                if e.is_file():
                    ext = os.path.splitext(e.name)[1].lower()
                    if ext in AUDIO_EXT or ext in VIDEO_EXT:
                        return True
    except OSError:
        pass
    return False


def _dir_has_media_recursive(folder, max_depth=3):
    folder = _norm(folder)
    if not folder or not os.path.isdir(folder):
        return False
    base_depth = folder.rstrip(os.sep).count(os.sep)
    try:
        for r, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__MACOSX']
            for f in files:
                ext = os.path.splitext(f)[1].lower()
                if ext in AUDIO_EXT or ext in VIDEO_EXT:
                    return True
            if r.rstrip(os.sep).count(os.sep) - base_depth >= max_depth:
                dirs[:] = []
    except OSError:
        pass
    return False


def list_subdirs(root):
    """母文件夹下的一级子文件夹（作品目录），自然排序。"""
    root = _norm(root)
    if not root or not os.path.isdir(root):
        return []
    out = []
    try:
        with os.scandir(root) as it:
            for e in it:
                try:
                    if e.is_dir() and not e.name.startswith('.') and e.name != '__MACOSX':
                        out.append(e.path)
                except OSError:
                    continue
    except OSError:
        return []
    out.sort(key=lambda p: natural_key(os.path.basename(p)))
    return out


def discover_works(root):
    """智能识别母文件夹下的作品目录。

    兼容两种用户习惯：
      1. 常规母文件夹：每个一级子文件夹是一部作品；
      2. 单部作品目录：目录里直接放音频/视频（无子文件夹），或子文件夹全部是
         `mp3 / wav / bonus / 01_本編(WAV) / 特典` 等分轨子目录 → 将 `root` 本身识别为 1 部作品。
    """
    root = _norm(root)
    if not root or not os.path.isdir(root):
        return []
    subs = list_subdirs(root)
    if not subs:
        return [root] if _dir_has_media_direct(root) else []

    def _looks_like_part_dir(p):
        bn = os.path.basename(p)
        fixed = _tf.fix_display_text(bn) if _tf else bn
        return bool(_WORK_PART_DIR_RE.match(fixed.strip()))

    if all(_looks_like_part_dir(s) for s in subs) and _dir_has_media_recursive(root, max_depth=2):
        return [root]
    return subs


def _image_size(path):
    """尽量拿到图片像素尺寸；失败返回 (0, 0)。

    只用 PIL（项目已依赖），避免自己解析各种容器格式。
    """
    try:
        from PIL import Image
        with Image.open(path) as im:
            return int(im.width), int(im.height)
    except Exception:
        return 0, 0


def scan_folder(folder, with_sizes=False, max_files=20000):
    """递归扫描一个作品目录，按类型分组。

    返回 dict：
      audios     [ {path, rel, sub, name, size, mtime} ]   自然排序（相对目录 → 文件名）
      images     [ {path, rel, sub, name, size, mtime, w, h, area, level, hint} ]
      subtitles  [ {path, rel, sub, name, size} ]
      videos     [ ... ]
      others     [ ... ]（txt/说明文档等）
      total_files / total_size / audio_size

    ⚠️ with_sizes 默认 **False**（2026-09-15 改）：
    这是为了让扫描在 NAS 上可用。实测一个作品中位 900 张图，
    逐张 PIL 解码要 21.9s，不解码只要 0.34s —— 解码占了 98% 的耗时。
    整个作品库 59 部因此从 362s 掉到十几秒。
    传 True 仍会逐张解码（少数需要精确像素面积的场景可以用），
    但**日常列表/详情不要传 True**。

    图片尺寸的正确做法见 `pick_cover()`：它只用文件体积粗筛出
    十几个候选再解码，既快又能保证封面判断准。扫描结果里没解码的图
    按 `size * 40` 估一个面积用于粗排，`pick_cover` 会用真实尺寸覆盖。
    """
    folder = _norm(folder)
    res = {"folder": folder, "exists": os.path.isdir(folder), "audios": [], "images": [],
           "subtitles": [], "texts": [], "videos": [], "others": [],
           "total_files": 0, "total_size": 0, "audio_size": 0}
    if not res["exists"]:
        return res

    # ------------------------------------------------------------------
    # 用 os.scandir 而不是 os.walk + os.stat
    # ------------------------------------------------------------------
    # 实测（2026-09-15，ASMR 库放在群晖 NAS 上走 SMB）：
    #   os.walk 只列目录          → 2.3s / 8243 文件
    #   os.walk + 每文件 os.stat  → 54.0s（慢 23 倍）
    #   os.scandir                → 1.8s（快 30 倍）
    # 原因是 SMB 上每次 os.stat 都是一次网络往返，一两千个文件就累积成
    # 几十秒；而 scandir 返回的 DirEntry 在**列举目录时就把元数据一起带回**，
    # entry.stat() 直接命中本地缓存、不再往返。
    # 整个作品库 59 部作品因此从 402s 降到十几秒 —— 这是首页能不能用的关键。
    #
    # 注意：DirEntry.stat() 在 Windows/SMB 上仍可能抛 OSError（文件被占用、
    # 名字含特殊字符等），必须逐条兜住，否则一个坏文件会让整部作品扫不出来。
    count = 0
    stack = [folder]
    while stack and count <= max_files:
        cur = stack.pop()
        try:
            it = os.scandir(cur)
        except OSError:
            continue
        with it:
            for e in it:
                if e.name.startswith('.'):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        continue
                except OSError:
                    continue
                # 目录项自带元数据；拿不到就退化成 0，不阻断扫描
                try:
                    st = e.stat(follow_symlinks=False)
                    size, mtime = st.st_size, st.st_mtime
                except OSError:
                    size, mtime = 0, 0

                count += 1
                if count > max_files:
                    break
                f = e.name
                full = e.path
                ext = os.path.splitext(f)[1].lower()
                rel = os.path.relpath(full, folder)
                sub = os.path.dirname(rel)
                res["total_files"] += 1
                res["total_size"] += size
                item = {"path": full, "rel": rel.replace('\\', '/'),
                        "sub": '' if sub == '.' else sub.replace('\\', '/'),
                        "name": f, "size": size, "mtime": mtime}
                if ext in AUDIO_EXT:
                    res["audios"].append(item)
                    res["audio_size"] += size
                elif ext in IMAGE_EXT:
                    it2 = dict(item)
                    it2["level"] = 0 if not it2["sub"] else 1
                    it2["hint"] = bool(_is_cover_hint(f)) and not any(
                        x in f.lower() for x in COVER_EXCLUDE)
                    if with_sizes:
                        w, h = _image_size(full)
                    else:
                        w = h = 0
                    it2["w"], it2["h"] = w, h
                    it2["area"] = w * h if (w and h) else max(0, min(size, 0))
                    if not it2["area"]:
                        # 拿不到尺寸时用文件体积粗略代替（同类图片体积与清晰度正相关）
                        it2["area"] = size * 40
                    res["images"].append(it2)
                elif ext in SUBTITLE_EXT:
                    res["subtitles"].append(item)
                elif ext in VIDEO_EXT:
                    res["videos"].append(item)
                else:
                    res["others"].append(item)

    # 音频：先按相对目录、再按文件名自然排序（01→02→…→10 不会乱）
    res["audios"].sort(key=lambda x: (natural_key(x["sub"]), natural_key(x["name"])))
    res["subtitles"].sort(key=lambda x: (natural_key(x["sub"]), natural_key(x["name"])))
    res["texts"].sort(key=lambda x: (natural_key(x["sub"]), natural_key(x["name"])))
    res["videos"].sort(key=lambda x: (natural_key(x["sub"]), natural_key(x["name"])))
    res["others"].sort(key=lambda x: (natural_key(x["sub"]), natural_key(x["name"])))
    res["images"].sort(key=lambda x: (natural_key(x["sub"]), natural_key(x["name"])))
    return res


def _is_cover_hint(name):
    low = name.lower()
    return any(h in low for h in COVER_HINTS)


def pick_cover(images, probe_limit=12):
    """从扫描到的图片里自动挑一张当封面，返回 path（没有合适的返回 ''）。

    为避免大作品里逐张解码图片太慢，先用文件体积粗筛出少量候选，
    只对候选读取真实像素尺寸；候选结果会写回 dict（扫描结果有缓存），
    因此「列表卡片」与「作品详情」得到的一定是同一张封面。

    优先级：
      1) 作品根目录（不在一级子目录里）的图片 —— 封面通常就放在作品根目录；
      2) 尺寸足够大（≥400×400）—— 排除缩略图/图标；
      3) 文件名含 cover/jacket/封面/表紙 等关键词；
      4) 像素面积最大者，其次文件名自然序在前者。
    """
    if not images:
        return ''
    top = [i for i in images if i.get("level") == 0]
    pool = top or images

    # 粗筛：体积最大的若干张 + 所有「名字像封面」的
    cand = sorted(pool, key=lambda i: (-i.get("size", 0), natural_key(i["name"])))[:probe_limit]
    for i in pool:
        if i.get("hint") and i not in cand:
            cand.append(i)
    if not cand:
        return ''
    # 只对候选解码真实尺寸（候选数量有限，开销可控；probed 标记避免重复解码）
    # 注意：必须对所有候选都取真实尺寸，否则「体积×40」的粗略估值会与真实像素面积
    # 混在一起比较，导致压缩率高的缩略图反而胜出。
    for i in cand:
        if not i.get("probed"):
            i["probed"] = True
            w, h = _image_size(i["path"])
            if w and h:
                i["w"], i["h"], i["area"] = w, h, w * h

    big = [i for i in cand if i.get("area", 0) >= GOOD_COVER_AREA] or \
          [i for i in cand if i.get("area", 0) >= MIN_COVER_AREA] or cand
    hint = [i for i in big if i.get("hint")]
    final = sorted(hint or big, key=lambda i: (-i.get("area", 0), natural_key(i["name"])))
    return final[0]["path"] if final else ''


def find_sidecar_subtitles(audios, subtitles):
    """按同名规则给音频配字幕，返回 {音频path: 字幕path}。

    audios / subtitles 是 `_scan_work` 那种条目（含 path / name / sub）。
    **这是全项目唯一的字幕配对规则**，`/api/scan`（翻译页）与
    `/api/work/detect_subs`（右键「检测字幕」）都走它，改规则只改这里。

    优先级：
      · 同目录同名 > 任意目录同名（音频常在 `mp3/` 下，字幕可能放在别的子目录）；
      · 同名有多个字幕时按 `SUB_EXT_PRIORITY` 定序（`.srt > .ass > .ssa > .vtt > .lrc > .txt`）；
        不定序的话结果会随 os.walk 顺序变化。

    ⚠️ `.srt` 排第一的原因见 `SUB_EXT_PRIORITY` 的注释（SeriesA 库里 `.srt` 是
    人工校对的中日双语，`.vtt`/`.lrc` 多为机器生成的纯中文）。

    `.txt` 也算字幕候选（`_sub_key` 会把 `.srt/.vtt/.lrc/.txt` 和音频扩展名都剥掉）。
    """
    srt_sorted = sorted(subtitles, key=lambda s: (sub_ext_rank(s["name"]), s["name"]))
    exact, loose = {}, {}
    for s in srt_sorted:
        key = _sub_key(s["name"]).strip().lower()
        if not key:
            continue
        exact.setdefault((s.get("sub") or '', key), s["path"])
        loose.setdefault(key, s["path"])
    out = {}
    for a in audios:
        key = strip_known_ext(a["name"]).strip().lower()
        p = exact.get((a.get("sub") or '', key)) or loose.get(key)
        if p:
            out[a["path"]] = p
    return out


def _sub_key(filename):
    """统一字幕键：去掉字幕扩展名，再去掉前置的音频扩展名。

    例：'01 おやすみなさい.mp3.srt' → '01 おやすみなさい'
        '01 おやすみなさい.lrc'     → '01 おやすみなさい'
        '01 おやすみなさい.txt'     → '01 おやすみなさい'（.txt 也算字幕候选）

    注意用 PAIR_SUB_EXT（含 .txt）而不是 SUBTITLE_EXT —— 否则 `.txt` 剥不掉，
    txt 字幕就永远配不上音频。
    """
    n = filename
    for _ in range(2):
        stem, ext = os.path.splitext(n)
        if ext.lower() in PAIR_SUB_EXT or ext.lower() in AUDIO_EXT:
            n = stem
        else:
            break
    return n.strip()


def embedded_cover_bytes(audio_path):
    """读取音频内嵌封面（APIC / FLAC picture）字节，没有则返回 b''。"""
    try:
        from mutagen import File as MutaFile
    except Exception:
        return b''
    try:
        f = MutaFile(audio_path)
    except Exception:
        return b''
    if f is None:
        return b''
    try:
        # MP3 / FLAC / M4A 通用：tags 里的 APIC / covr
        tags = getattr(f, 'tags', None)
        if tags:
            for k in tags.keys():
                if str(k).startswith('APIC'):
                    return bytes(tags[k].data)
                if str(k) in ('covr', 'metadata_block_picture'):
                    v = tags[k]
                    if isinstance(v, list) and v:
                        return bytes(v[0])
                    if isinstance(v, (bytes, bytearray)):
                        return bytes(v)
        pics = getattr(f, 'pictures', None)  # FLAC
        if pics:
            return bytes(pics[0].data)
    except Exception:
        pass
    return b''


def image_mime(data_or_path):
    """依据魔数判断图片 MIME，避免依赖扩展名。"""
    head = b''
    if isinstance(data_or_path, (bytes, bytearray)):
        head = bytes(data_or_path[:16])
    else:
        try:
            with open(data_or_path, 'rb') as fp:
                head = fp.read(16)
        except OSError:
            return 'application/octet-stream'
    if head.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if head.startswith(b'GIF8'):
        return 'image/gif'
    if head.startswith(b'BM'):
        return 'image/bmp'
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'image/webp'
    if head[:4] in (b'II*\x00', b'MM\x00*'):
        return 'image/tiff'
    return 'image/jpeg'


def human_size(n):
    n = float(n or 0)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return ('%d %s' % (n, unit)) if unit == 'B' else ('%.1f %s' % (n, unit))
        n /= 1024
    return '0 B'


# ======================================================================
#  音轨归并：同一首曲子的 mp3 / wav 版本要合并成一条，避免重复显示
# ======================================================================
# 在线播放格式偏好（数值越小越优先）：mp3 体积小、浏览器/手机流式播放最稳
AUDIO_EXT_PRIORITY = {
    '.mp3': 0, '.m4a': 1, '.aac': 2, '.ogg': 3, '.opus': 3,
    '.wma': 4, '.wav': 5, '.flac': 6, '.ape': 7,
}

# 本工具生成产物在文件名里的标记（用来区分「原始素材」与「已处理的输出」）
OUTPUT_MARKERS = (
    '_日中双语', '_中日双语', '_日中', '_中日', '_中文', '_日文', '_双语',
    '(日中双语)', '(中日双语)', '(中文)', '日中双语', '中日双语',
)


def strip_known_ext(name):
    """去掉**已知的媒体扩展名**，而不是让 splitext 去猜。

    ⚠️ 不能用 `os.path.splitext`：ASMR 素材普遍叫 `1.道案内.mp3`、`2.ご挨拶.mp3`
    （序号 + 点号 + 标题）。当传进来的已经是去扩展名的 stem（如 `1.道案内_日中双语`）时，
    splitext 会把开头的 `1` 当主名、`.道案内_日中双语` 当扩展名整段丢掉
    → stem 变成 `1`，任何标记都匹配不上（2026-09-15 定位的 bug）。
    所以这里只剥离**白名单里的扩展名**，没有匹配就原样返回。
    """
    low = name.lower()
    for e in _ALL_EXT_SORTED:            # 长的优先，避免 .aac/.ac 之类互相吞
        if low.endswith(e):
            return name[:-len(e)]
    return name


def is_output_name(name):
    """文件名/词干是否带有本工具的输出标记（如 xxx_日中双语.mp3）。

    兼容两种传参：完整文件名（`1.道案内_日中双语.mp4`）或已去扩展名的词干
    （`1.道案内_日中双语`）。两种都必须返回 True —— 早期版本用 splitext 去扩展名，
    遇到 `1.道案内` 这类带序号的日文名会误判成「非产物」，导致旧产物清不掉、
    每次重做都多留一份（2026-09-15 修）。
    """
    stem = strip_known_ext(name)
    return any(m in stem for m in OUTPUT_MARKERS)


def strip_output_marker(stem):
    """去掉输出标记与尾随分隔符，便于把输出与原始素材归到同一音轨。"""
    out = stem
    changed = True
    while changed:
        changed = False
        for m in OUTPUT_MARKERS:
            if out.endswith(m):
                out = out[:-len(m)]
                changed = True
        out2 = out.rstrip(' -_・、,，')
        if out2 != out:
            out = out2
            changed = True
    return out


def track_key(name):
    """音轨归并键：去扩展名 + 去输出标记，大小写无关。

    用 `strip_known_ext` 而不是 splitext —— 后者会把 `1.道案内.mp3` 之外
    误伤（见 `strip_known_ext` 的说明）。
    """
    return strip_output_marker(strip_known_ext(name)).strip().lower()


# ---- 扁平归档命名（用户 2026-09-17 指定）--------------------------------
# 作品 A 下有 part1/part2/part3，每个 part 里若干音频 →
# 产物**直接放在作品 A 目录下**，命名 `p1，1 该音频翻译.mp4`。
#
# ⚠️ 编号规则**只能有一份实现**：迁移脚本（给已有产物改名）与生成器（下次重跑）
#    都调这里的函数。两边算出的序号一旦不一致，重跑就会产出 `p3，2 xxx.mp4`
#    这种与已存在的 `p3，1 xxx.mp4` 不重合的新文件 —— 凭空多一份，而且很难发现。

# 译文开头自带的序号，例如 `01.到店`、`01-5. 来店`、`07点5分，晚安`。
# ⚠️ 末尾那个 `分?` 不能省：LLM 会把 `07.5` 翻成「07点5分」，
#    少了它只吃到 `07点5`，剩下的「分，晚安」就成了文件名（2026-09-17 踩）。
_LEAD_NUM_RE = re.compile(r'^\s*\d+(?:\s*[.\-:：点]\s*\d+)*\s*分?\s*[.\-、，,：:]?\s*')


def strip_lead_num(s):
    """去掉译文开头自带的序号。

    `p1，1` 这个前缀已经承载了序号，译文里再来一个 `01.` 就是重复的。
    """
    t = _LEAD_NUM_RE.sub('', str(s or '')).strip()
    return t or str(s or '').strip()


# 音轨文件名开头的「序号 [+ 系列标记] + 分隔符」，例如 `1-ご挨拶`、`4ｓ-囲炉裏ぽすぽす`、
# `01.です`、`2 - 入室`。系列标记 `s` 指 SP / 追加曲目（`囲炉裏SP/1s-ご挨拶`）。
#
# ⚠️ **这一段绝不能丢给翻译模型**（2026-09-17 定性）：
#    本地 Qwen 7B 拿到 `2ｓ-入室` 会把 `ｓ` 当成「秒」→ 产物名成了 `秒-入室`；
#    `3s-手もみ按摩` → `钟-手揉み按摩`；`4ｓ-囲炉裏ぽすぽす` → `S-火炉_xhtml`
#    （连模板残留都吐出来了）。正式库里 4 个成品名就是这么坏的。
#    正确做法：**前缀原样自己接管**，只把日文正文交给模型，再拼回去。
_PART_PREFIX_RE = re.compile(
    r'^\s*\d+\s*(?P<series>[sSｓＳ])?\s*[-–—－_．.、，,：:]\s*')


def split_part_prefix(name):
    """把音轨名拆成 `(归一出前缀, 待翻译正文)`。

    前缀归一到 `"s-"`（有系列标记）或 `""`（没有）—— 序号本身不必带，
    产物名里的 `p{part}，{音轨}` 已经承载了它。
    `散髪　Full` 这类没有序号前缀的名字原样返回。
    """
    s = str(name or "")
    m = _PART_PREFIX_RE.match(s)
    if not m:
        return "", s
    body = s[m.end():].strip()
    if not body:                      # 整个名字就是个前缀（理论上不该出现）→ 别吞掉
        return "", s
    return ("s-" if m.group("series") else ""), body


def archive_part_index(work_dir, audio_paths):
    """给一部作品的音轨编 part / 音轨序号 → {normcase(abspath): (part_no, track_no)}。

    part   = 音频所在目录**相对作品根目录**的路径（音频直接放作品根目录时为 ""）
    排序   = part 目录相对路径自然排序；同一 part 内按音频文件名自然排序

    两种路径面目（NAS UNC / 映射盘 `A:`）都可用：先归一化再取相对路径。
    """
    root = os.path.normcase(os.path.abspath(work_dir))
    parts = {}
    for p in (audio_paths or []):
        if not p:
            continue
        try:
            ap = os.path.abspath(p)
            an = os.path.normcase(ap)
        except Exception:
            continue
        prel = ""
        if an.startswith(root + os.sep):
            prel = os.path.dirname(an[len(root) + 1:])
        parts.setdefault(prel, []).append((an, ap))
    out = {}
    for i, prel in enumerate(sorted(parts.keys(), key=natural_key), 1):
        items = sorted(parts[prel], key=lambda x: natural_key(os.path.basename(x[1])))
        for j, (an, _ap) in enumerate(items, 1):
            out[an] = (i, j)
    return out


def archive_flat_stem(part_no, track_no, zh):
    """`p1，1 到店～寄存外套`（不含扩展名）。

    清洗口径与 `Core.sanitize_filename` 保持一致（非法字符 → `_`、截断 60 字符），
    这样迁移脚本与生成器算出的名字逐字节相同。
    """
    stem = "p%d，%d %s" % (int(part_no), int(track_no), strip_lead_num(zh))
    stem = re.sub(r'[<>:"/\\|?*]', '_', stem)
    return stem[:60].strip().rstrip('.')


def archive_flat_name(work_dir, audio_path, zh):
    """单条音轨的扁平归档产物名（含 .mp4）。找不到编号时返回 ""。

    给「只想算一条」的调用方用（生成器逐文件取名走这条，
    与 `_oneshot_scan` 预先算好的整册索引结果一致）。
    """
    idx = archive_part_index(work_dir, [audio_path])
    pair = idx.get(os.path.normcase(os.path.abspath(audio_path)))
    if not pair:
        return ""
    return archive_flat_stem(pair[0], pair[1], zh) + ".mp4"


def build_tracks(scan, output_map=None):
    """把扫描到的音频归并成音轨列表。

    每条音轨：
      key / title      归并键与展示标题（取最长的原始名，去掉输出标记）
      variants         [{path,name,rel,sub,ext,size,is_output,priority}]
      preferred       变体里选出的在线播放版本
      srt             该音轨对应的字幕（按「轨名」匹配，跨 mp3/wav 目录也认）
      outputs         已生成的成品 {mp3,mkv,mp4}
      stale           过期（= 有成品但成品比源新）的成品类型列表
      duration_hint   预留字段

    output_map（可选）：{音频绝对路径(normcase) -> [产物绝对路径, ...]}
      来自共享历史的「本次产物清单」。产物名是**翻译后的标题**，
      与源音频名毫无字面关系，光靠 key 匹配永远认不出来；
      只有这份清单能精确判断「这条音轨已经出过哪些成品」。
    """
    audios = scan.get("audios") or []
    # 字幕候选 = 正式字幕 + .txt（后者只在能配上音频时才算字幕）
    subs = list(scan.get("subtitles") or []) + list(scan.get("texts") or [])
    audios_by_key = {}
    for a in audios:
        audios_by_key.setdefault(track_key(a["name"]), []).append(a)

    # 视频产物（_日中双语.mp4 / .mkv）：它们被 scan_folder 归到 videos，
    # 但本质上是音轨的成品，必须并进对应音轨的 outputs，
    # 否则「这条音轨有没有做过」永远判错（2026-09-15 修）。
    vid_by_key = {}
    for v in (scan.get("videos") or []):
        if not is_output_name(v["name"]):
            continue
        k = strip_output_marker(strip_known_ext(v["name"])).strip().lower()
        vid_by_key.setdefault(k, []).append(v)

    # 字幕按「去扩展名后的键」建索引，并额外登记去掉输出标记后的键。
    # 用 _sub_key：`01.mp3.vtt` / `01.lrc` / `01.txt` 都要能落到 `01`
    #
    # ⚠️ 必须先按 SUB_EXT_PRIORITY 排序再 setdefault（2026-09-16 修）：
    # 同一个键可能同时有 `.srt` 与 `.vtt`（SeriesA 库里很常见），
    # 不排序时 `setdefault` 谁先被 os.walk 走到就用谁 —— 实测取到的是 `.vtt`
    # （纯中文），于是 `t["srt"]` 指向 .vtt，一键翻译的「绑定 .srt」判断全部落空，
    # 299 个本来有字幕的音频会全部去跑 ReazonSpeech 识别（几小时起步）。
    sub_index = {}
    for s in sorted(subs, key=lambda x: (sub_ext_rank(x["name"]), x["name"])):
        stem = strip_known_ext(s["name"])
        for k in (stem.strip().lower(), strip_output_marker(stem).strip().lower(),
                  _sub_key(s["name"]).strip().lower(),
                  strip_output_marker(_sub_key(s["name"])).strip().lower()):
            sub_index.setdefault((s["sub"], k), s["path"])
            sub_index.setdefault(('*', k), s["path"])

    tracks = []
    for key, variants in audios_by_key.items():
        vlist = []
        for a in variants:
            ext = os.path.splitext(a["name"])[1].lower()
            vlist.append({
                "path": a["path"], "name": a["name"], "rel": a["rel"], "sub": a["sub"],
                "ext": ext, "size": a["size"],
                "is_output": is_output_name(a["name"]),
                "priority": AUDIO_EXT_PRIORITY.get(ext, 9),
            })
        # 优选顺序：格式（mp3 优先）→ 非产物优先 → 体积小者优先 → 名称自然序
        vlist.sort(key=lambda v: (v["priority"], 1 if v["is_output"] else 0,
                                  v["size"], natural_key(v["name"])))
        preferred = vlist[0]

        # 标题：优先取「非产物」变体名去掉输出标记；都无则用最长名
        base_names = [strip_output_marker(strip_known_ext(v["name"]))
                      for v in vlist if not v["is_output"]] or \
                     [strip_output_marker(strip_known_ext(v["name"])) for v in vlist]
        base_names = [n for n in base_names if n] or [key]
        title = sorted(base_names, key=lambda n: (-len(n), natural_key(n)))[0]

        # 字幕：先按同目录同键找，再全局按键找
        srt = ''
        for v in vlist:
            stem = strip_known_ext(v["name"]).strip().lower()
            for k in (stem, strip_output_marker(stem).strip().lower()):
                srt = sub_index.get((v["sub"], k)) or srt
            if srt:
                break
        if not srt:
            srt = sub_index.get(('*', key), '')

        # 成品：不只收 mp3，mp4/mkv 也要收 —— 否则「这个音轨是否已出成品」
        # 会被判错，一键翻译会重复处理。同名不同扩展名各自登记。
        outputs = {}
        for v in vlist:
            if not v["is_output"]:
                continue
            if v["ext"] in ('.mp3', '.m4a'):
                outputs.setdefault('mp3', v["path"])
            elif v["ext"] in ('.mp4', '.mkv'):
                outputs.setdefault(v["ext"].lstrip('.'), v["path"])
        # 视频成品（归在 videos 里）：按「去输出标记后的键」挂回来
        vkeys = {key}
        vkeys.update(strip_output_marker(strip_known_ext(v["name"])).strip().lower()
                     for v in vlist)
        for vk in filter(None, vkeys):
            for vv in vid_by_key.get(vk, []):
                ext = os.path.splitext(vv["name"])[1].lower()
                if ext in ('.mp4', '.mkv'):
                    outputs.setdefault(ext.lstrip('.'), vv["path"])

        # 历史产物清单：唯一能识别「中文标题产物」的途径。
        # output_map 按音频路径给；但历史里的路径可能来自别的盘/共享名
        # （NAS UNC ↔ A 盘 ↔ C 盘迁移过），所以除了精确路径匹配，
        # 再退一步用「目录名 + 文件名」匹配，绕开盘符差异。
        if output_map:
            for v in vlist:
                cand = []
                try:
                    cand.append(os.path.normcase(os.path.abspath(v["path"])))
                except Exception:
                    pass
                # 退化键：父目录名 + 文件名（不含盘符/共享名）
                try:
                    dname = os.path.basename(os.path.dirname(os.path.abspath(v["path"])))
                    cand.append("@" + os.path.normcase(dname + "\\" + v["name"]))
                except Exception:
                    pass
                ps = []
                for c in cand:
                    ps.extend(output_map.get(c) or [])
                for p in ps:
                    if not p or not os.path.isfile(p):
                        continue
                    ext = os.path.splitext(p)[1].lower()
                    if ext in ('.mp3', '.m4a'):
                        outputs.setdefault('mp3', p)
                    elif ext in ('.mp4', '.mkv'):
                        outputs.setdefault(ext.lstrip('.'), p)

        # ---- 成品是否过期 ----
        # 场景（2026-09-15 发现）：Sep 11 烧好 MP4 后，Sep 14 又重跑识别/翻译
        # 把 SRT 扩写成更多条，但 MP4 没重烧 —— 于是视频里少了后面几十条字幕。
        # 判断依据：任何成品的 mtime 早于「源音频」或「配对 SRT」的 mtime，
        # 就认为该成品过期，需要重做。
        stale = []
        try:
            src_times = []
            if srt and os.path.isfile(srt):
                src_times.append(os.path.getmtime(srt))
            for v in vlist:
                if not v["is_output"] and os.path.isfile(v["path"]):
                    src_times.append(os.path.getmtime(v["path"]))
            if src_times:
                newest_src = max(src_times)
                for fkey, fpath in outputs.items():
                    try:
                        if os.path.getmtime(fpath) < newest_src - 1:
                            stale.append(fkey)
                    except OSError:
                        pass
        except Exception:
            pass

        disp_title = _tf.fix_display_text(title) if _tf else title
        disp_sub = _tf.fix_display_text(preferred["sub"]) if _tf else preferred["sub"]
        tracks.append({
            "key": key, "title": disp_title, "sub": disp_sub,
            "variants": vlist, "preferred": preferred, "srt": srt,
            "outputs": outputs,
            "stale": stale,
            "size": preferred["size"],
        })

    # 排序：先按所在目录，再按标题自然序（01→02→…→10 不会乱）
    tracks.sort(key=lambda t: (natural_key(t["sub"]), natural_key(t["title"])))
    return tracks


def build_videos(scan):
    """把扫描到的视频按同样的规则归并（同一部片子的 日本語 / 简体 等版本算一条）。

    返回 [{key, title, sub, variants:[{path,name,sub,size,is_output}], preferred}]
    """
    vids = scan.get("videos") or []
    groups = {}
    for v in vids:
        groups.setdefault(track_key(v["name"]), []).append(v)
    out = []
    for key, variants in groups.items():
        vlist = []
        for v in variants:
            vlist.append({"path": v["path"], "name": v["name"], "rel": v["rel"],
                          "sub": v["sub"], "size": v["size"],
                          "is_output": is_output_name(v["name"])})
        vlist.sort(key=lambda x: (1 if x["is_output"] else 0, natural_key(x["sub"]),
                                  natural_key(x["name"])))
        names = [strip_output_marker(strip_known_ext(x["name"])) for x in vlist]
        names = [n for n in names if n] or [key]
        raw_vt = sorted(names, key=lambda n: (-len(n), natural_key(n)))[0]
        disp_vt = _tf.fix_display_text(raw_vt) if _tf else raw_vt
        disp_vsub = _tf.fix_display_text(vlist[0]["sub"]) if _tf else vlist[0]["sub"]
        out.append({"key": key,
                    "title": disp_vt,
                    "sub": disp_vsub,
                    "variants": vlist, "preferred": vlist[0],
                    "size": vlist[0]["size"]})
    out.sort(key=lambda t: (natural_key(t["sub"]), natural_key(t["title"])))
    return out


def pick_variant(track, fmt="auto"):
    """按用户偏好（在线播放格式）挑选该音轨要播放的版本。

    fmt: auto / mp3 / wav / lossless
      * auto     → 用默认优选（mp3 优先，体积小、流式播放稳）
      * mp3      → 优先 mp3 家族（mp3/m4a/aac/ogg/opus）
      * wav      → 优先 wav
      * lossless → 优先无损（flac/ape/wav）
    目标格式不存在时回退到默认优选，保证任何情况下都有可播的版本。
    """
    vs = track.get("variants") or []
    if not vs:
        return track.get("preferred") or {}
    fam = {
        "mp3": ('.mp3', '.m4a', '.aac', '.ogg', '.opus'),
        "wav": ('.wav',),
        "lossless": ('.flac', '.ape', '.wav'),
    }.get(fmt or "auto")
    if not fam:
        return track["preferred"]
    hit = [v for v in vs if v["ext"] in fam]
    if not hit:
        return track["preferred"]
    hit.sort(key=lambda v: (fam.index(v["ext"]), 1 if v["is_output"] else 0,
                            v["size"], natural_key(v["name"])))
    return hit[0]


def summarize(scan, tracks):
    """作品概要，用于列表卡片。

    kind 说明（决定界面上怎么展示）：
      audio → 有音轨（常规音声作品）
      video → 没有独立音频，只有视频（官方双语视频 / 只保留了硬字幕成品）
      empty → 什么都没有（目录被清空或还没放内容）
    """
    vids = scan.get("videos") or []
    vgroups = len(build_videos(scan)) if vids else 0
    ready = sum(1 for t in tracks if t.get("srt"))
    subs = len(scan.get("subtitles") or [])
    if tracks:
        kind = "audio"
    elif vids and subs:
        kind = "video"
    else:
        kind = "video" if vids else "empty"
    return {
        "tracks": len(tracks),
        "audios": len(scan.get("audios") or []),
        "images": len(scan.get("images") or []),
        "subtitles": subs,
        "videos": len(vids),
        "video_tracks": vgroups,
        "files": scan.get("total_files", 0),
        "size": scan.get("total_size", 0),
        "size_text": human_size(scan.get("total_size", 0)),
        "ready": ready,
        "kind": kind,
    }
