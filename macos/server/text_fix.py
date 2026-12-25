# -*- coding: utf-8 -*-
"""日语文件名/字幕乱码还原 + macOS Unicode NFC/NFD 路径兼容工具。

1. 显示层乱码还原（不修改磁盘真实文件名）：
   NAS / Windows 解压历史作品时，常见「原始 Shift-JIS (CP932) 字节被误按 GBK 解码
   后再存成 UTF-8」导致乱码（如 `05_僣僉偲儕僣偺椉帹摨帪偆偨偨偹抾帹偐偒_日中双语.mp4`
   或 `01_杮曇(WAV)`）。本模块按非 ASCII 连续段逐段尝试 `GB18030 → CP932` 还原，
   仅在假名占比显著提高或命中典型日语作品目录词时采用，同时执行 Unicode NFC 合成，
   彻底修复 macOS NFD 分解浊音（如 `サンプルが` → `サンプルが`）。

2. 字幕文件多编码自动识别读取：
   支持 UTF-8-SIG / UTF-8 / UTF-16 / CP932 (Shift-JIS) / EUC-JP / GB18030，
   解决非 UTF-8 日语 `.srt` / `.vtt` / `.lrc` / `.txt` 显示乱码的问题。

3. macOS NFD/NFC 路径双向解析：
   解决数据库存 NFC、磁盘（APFS/SMB）是 NFD（或反之）导致 `os.path.exists` 误判
   「目录不存在 / 作品无法识别」的问题。
"""
import os
import unicodedata

# 常见纯汉字日语作品目录/文件名关键词（还原后即便没有假名也能准确识别）
_COMMON_JP_KANJI_WORDS = (
    "本編", "特典", "耳かき", "音声", "収録", "台本", "画像", "表紙",
    "体験版", "番外編", "全年齢", "両耳", "左耳", "右耳", "添い寝",
    "囁き", "膝枕", "吐息", "安眠", "睡眠", "導入", "朗読",
)


def _kana_ratio(s):
    chars = [c for c in s if ord(c) >= 128]
    if not chars:
        return 0.0
    kana = sum(1 for c in chars if 0x3040 <= ord(c) <= 0x30FF)
    return kana / len(chars)


def _recover_segment(seg):
    """尝试把单段非 ASCII 文本按 GB18030 -> CP932 还原。"""
    if not seg:
        return seg
    try:
        raw = seg.encode("gb18030")
        rec = raw.decode("cp932")
    except Exception:
        return seg
    if not rec:
        return seg
    if _kana_ratio(rec) > _kana_ratio(seg) + 0.15:
        return rec
    if any(w in rec for w in _COMMON_JP_KANJI_WORDS) and not any(w in seg for w in _COMMON_JP_KANJI_WORDS):
        return rec
    return seg


def fix_display_text(text):
    """修复展示用文本（仅用于界面显示，不要用来替代磁盘真实 path）。"""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return ""
    # 若本身已是纯 ASCII，直接返回
    if s.isascii():
        return s
    # 先归一化为 NFC，避免 NFD 影响 gb18030 编码探测
    s_nfc = unicodedata.normalize("NFC", s)
    out = []
    run = []

    def _flush():
        if run:
            out.append(_recover_segment("".join(run)))
            run.clear()

    for ch in s_nfc:
        if ord(ch) < 128:
            _flush()
            out.append(ch)
        else:
            run.append(ch)
    _flush()
    return unicodedata.normalize("NFC", "".join(out))


def norm_path_key(path):
    """跨平台/跨 NFD-NFC 规范路径比较键。"""
    if not path:
        return ""
    try:
        p = os.path.expanduser(str(path).strip())
        p = os.path.normcase(os.path.normpath(os.path.abspath(p)))
        return unicodedata.normalize("NFC", p)
    except Exception:
        return unicodedata.normalize("NFC", str(path))


def resolve_disk_path(path):
    """解析磁盘路径：自动展开 `~` 并依次尝试原路径 / NFC / NFD。

    返回磁盘上实际存在的路径；若都不存在，返回展开绝对路径后的字符串。
    """
    if not path:
        return ""
    raw = str(path).strip().strip('"').strip("'")
    if not raw:
        return ""
    expanded = os.path.expanduser(raw)
    if os.path.exists(expanded):
        return os.path.abspath(expanded)
    nfc = unicodedata.normalize("NFC", expanded)
    if nfc != expanded and os.path.exists(nfc):
        return os.path.abspath(nfc)
    nfd = unicodedata.normalize("NFD", expanded)
    if nfd != expanded and os.path.exists(nfd):
        return os.path.abspath(nfd)
    return os.path.abspath(expanded)


def _score_decoded(text):
    """对候选解码结果打分：假名 + 常见中日标点加分，替换符/控制字符扣分。"""
    if not text:
        return -1e9
    n = len(text)
    bad = text.count("\ufffd")
    ctrl = sum(1 for c in text if ord(c) < 32 and c not in "\r\n\t")
    kana = sum(1 for c in text if 0x3040 <= ord(c) <= 0x30FF)
    cjk = sum(1 for c in text if 0x4E00 <= ord(c) <= 0x9FFF)
    punct = sum(1 for c in text if c in "。、！？「」『』（）・〜…")
    return (kana * 4 + cjk * 1.5 + punct * 3 - bad * 30 - ctrl * 15) / max(1, n)


def read_text_smart(path, max_bytes=None):
    """智能编码读取文本/字幕文件，彻底避免 Shift-JIS / UTF-16 / GBK 字幕乱码。"""
    real = resolve_disk_path(path)
    with open(real, "rb") as f:
        data = f.read(max_bytes) if max_bytes else f.read()
    if not data:
        return ""
    # BOM 快速通道
    if data.startswith(b"\xef\xbb\xbf"):
        return unicodedata.normalize("NFC", data.decode("utf-8-sig", errors="replace"))
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return unicodedata.normalize("NFC", data.decode("utf-16", errors="replace"))
    # 严格 UTF-8 优先（绝大多数现代 SRT/VTT/LRC 都是 UTF-8）
    try:
        txt = data.decode("utf-8")
        return unicodedata.normalize("NFC", txt)
    except UnicodeDecodeError:
        pass
    # 非 UTF-8：在 CP932 (Shift-JIS) / GB18030 / EUC-JP 中按语言自然度选最优
    best_txt = None
    best_score = -1e9
    for enc in ("cp932", "gb18030", "euc_jp", "utf-16"):
        try:
            cand = data.decode(enc)
        except Exception:
            continue
        sc = _score_decoded(cand)
        if sc > best_score:
            best_score = sc
            best_txt = cand
    if best_txt is not None:
        return unicodedata.normalize("NFC", best_txt)
    return unicodedata.normalize("NFC", data.decode("utf-8", errors="replace"))
