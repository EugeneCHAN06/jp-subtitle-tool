# -*- coding: utf-8 -*-
"""「心の声」修复相关判据的**唯一来源**。

为什么单独一个模块：这次踩到的坑正是**"修"与"查"用了两套判据**。
`_fix_kokoro.py` 的 guard 只查「有没有假名」，`_kk_qc.py` 的检查还查「整句重复」，
于是 3 条"整句写两遍"的译文被 guard 放行、又被质检抓出来 ——
两边各写一份实现，迟早对不上。所以：

    判据只有这一份 → `_fix_kokoro.py`（修）和 `_kk_qc.py`（查）都 import 它。

只放**纯函数**，不 import 任何项目内模块（避免把 Flask / torch 拖进来）。
"""
import re

KANA_RE = re.compile(r"[\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fd-\u30fe]")
KANJI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
NONWORD_RE = re.compile(r"[\s\W_]+", re.UNICODE)
# 中文句末/句中标点（用来判断"是不是把一句话写了两遍"）
CJK_PUNCT = "。！？…，、；："
LEAD_PUNCT = "。！？…，、；：）,."


def norm(s):
    """去掉空白与标点，只留实义字符。"""
    return NONWORD_RE.sub("", s or "")


def has_kana(s):
    return bool(KANA_RE.search(s or ""))


def has_kanji(s):
    return bool(KANJI_RE.search(s or ""))


def is_unit_repeat(s):
    """整串是不是某个**短单元**（1~4 字）的重复？

    这是"拟声词闸门"：`咚咚咚咚。`（单元「咚」×4）、`嗯哼嗯哼嗯哼嗯哼`（单元「嗯哼」×4）
    是**一次发声里的音节重复**，不是"同一句写了两遍"，砍一半等于丢内容（PITFALLS #33）。
    """
    n = len(s)
    if n < 2:
        return True
    for u in range(1, min(4, n) + 1):
        if n % u == 0 and s == s[:u] * (n // u):
            return True
    return False


def dup_half(t):
    """`X X`（标点归一化后两半完全相同）→ 返回前半；否则 None。

    例：`你去了哪里哪里最好哪里呀 你去了哪里哪里最好哪里呀` → `你去了哪里哪里最好哪里呀`
        `今晚的《提议者》…。 今晚的提议者…。`              → `今晚的《提议者》…。`

    两道闸缺一不可：
      ① 归一化后总长 ≥ 8（短句重复多为正常语气，如 `好。好。`）
      ② 不是短单元重复（拟声词，见 `is_unit_repeat`）
    """
    raw = (t or "").strip()
    n = norm(raw)
    if len(n) < 8 or len(n) % 2 or is_unit_repeat(n):
        return None
    half = len(n) // 2
    if n[:half] != n[half:]:
        return None
    # 按**实义字符个数**把原文切成两半，尽量不切在标点中间
    cnt = 0
    for i, ch in enumerate(raw):
        if norm(ch):
            cnt += 1
        if cnt == half:
            cut = i + 1
            break
    else:
        return None
    first = raw[:cut].strip().lstrip(LEAD_PUNCT).strip()
    if not first:
        return None
    # 补回被切掉的句末标点：切点按"实义字符个数"落在标点之后，
    # 于是 `…即将开始。 X` 会收成 `…即将开始` —— 句号不该丢。
    if first[-1] not in "。！？…":
        tail = raw[cut:].lstrip()
        if tail[:1] in "。！？…":
            first += tail[0]
    return first


def dup_joined(t):
    """`X X`（按空白切开的段**字面完全相同**）→ 返回一段；否则 None。

    和 `_ds_fix_dup.collapse_ja` 同一条规则（同一个现象：同样的内容被空格拼了两遍），
    长度下限 3：`ね ね` 这种单音节重复是正常语气词，收了会丢内容。
    """
    raw = (t or "").strip()
    parts = [p for p in raw.split() if p]
    if len(parts) >= 2 and len(set(parts)) == 1 and len(parts[0]) >= 3:
        return parts[0]
    return None


def collapse_dup(t):
    """整句重复 → 收成一句；否则 None。`_fix_kokoro`（修）与 `_kk_qc`（查）共用。"""
    return dup_half(t) or dup_joined(t)


# ── 「日文行里混进了中文译文」（PITFALLS #32 那一类）─────────────────
# 成因：早期版本把「块内多行」用空格拼成一行写进产物，于是日文行变成
#       `<中文译文> <日文原文>`；中文列再翻译这一整行，翻出来的是混进去的那半截。
# 判据只能放**日本汉字里没有的**简体字：`那` 看着像中文，其实是日文常用字
# （`旦那様`）—— 放进字符表会把几百条正常的 `旦那様` 报成异常。
ZH_ONLY_RE = re.compile(r"[们这这么吗吧呀呢您啥咋啦呗嘛]")


def has_glued_zh(t):
    """日文行像不像是 `<中文> <日文>` 拼起来的？"""
    raw = (t or "").strip()
    if " " not in raw:
        return False
    parts = raw.split()
    if len(parts) < 2:
        return False
    if not ZH_ONLY_RE.search(parts[0]):
        return False
    return any(KANA_RE.search(p) for p in parts[1:])


def strip_glued_zh(t):
    """把混在句首的中文译文段丢掉，留下真日文；不像重叠就返回 ""。"""
    if not has_glued_zh(t):
        return ""
    parts = t.strip().split()
    out = " ".join(parts[1:]).strip()
    if not out or not KANA_RE.search(out):
        return ""
    return out
