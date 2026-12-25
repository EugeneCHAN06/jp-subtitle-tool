# -*- coding: utf-8 -*-
"""
本地大模型翻译客户端（Ollama 后端，默认 Qwen2.5 7B）。

桌面版与网页版共用。若 Ollama 服务未启动会尝试自动拉起 `ollama serve`。
对外暴露与 DeepSeek 客户端一致的批量/单句翻译接口，便于引擎切换。
"""
import os
import re
import json
import time
import shutil
import subprocess
import threading
from urllib.parse import urlparse

import requests

OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
# 默认模型：7B 指令版，默认取本机已拉取的最高质量量化档
DEFAULT_MODEL = os.environ.get("LOCAL_LLM_MODEL", "qwen2.5:7b")

# ======================================================================
#  后端切换：Ollama（本机）/ DeepSeek（云端）  —— 2026-09-18 新增
# ======================================================================
# 为什么放在**这一层**（`chat()`）而不是重写一套翻译流程：
# 本文件的批量阶梯（带行号整段 → 带行号分块 60 → 普通批量 → 逐句兜底）
# 与全部护栏（`_line_echo` / `has_kana` / `_one_line` / `repair_leaky_line`）
# 是在无数次踩坑里换来的。换一个翻译模型供应商**不应该**把这些重写一遍 ——
# 只要底层那一次 HTTP 调用可替换，整条阶梯就原样复用。
#
# ⚠️ 模型名必须做**跨供应商隔离**：调用方（subtitle_web）会把设置页里的
#    `qwen2.5:7b-instruct-q8_0` 一路透传进来。后端切到 DeepSeek 后，
#    这个名字发给 DeepSeek 会得 400，而 400 在旧代码里会被兜底成「返回原文」
#    —— 又是一次静默失败。所以 `_ds_model()` 只认 `deepseek*` 开头的名字。
BACKEND = "ollama"                       # "ollama" | "deepseek"
DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"
_DS = {"key": "", "model": DEEPSEEK_MODEL, "url": DEEPSEEK_API_URL}
_backend_lock = threading.Lock()


def set_backend(name, key=None, model=None, url=None):
    """切换底层调用后端。返回切换后的后端名。

    key/model/url 只在显式给了非 None 值时才覆盖 —— 便于批量任务里
    反复调用而不用每次重传密钥。
    """
    global BACKEND
    with _backend_lock:
        if key is not None:
            _DS["key"] = (key or "").strip()
        if model:
            _DS["model"] = str(model).strip()
        if url:
            _DS["url"] = str(url).strip()
        BACKEND = (name or "ollama").strip().lower() or "ollama"
    return BACKEND


def get_backend():
    return BACKEND


def backend_ready():
    """当前后端是否可用。DeepSeek 要求有 Key；Ollama 交给 `ensure_server` 判。"""
    if BACKEND == "deepseek":
        return bool(_DS["key"])
    return True


def backend_label():
    return ("DeepSeek %s" % _DS["model"]) if BACKEND == "deepseek" else ("Ollama %s" % DEFAULT_MODEL)


def _ds_model(model):
    """只把 `deepseek*` 的名字当真，其余（Ollama 的名字）一律用后端默认模型。"""
    m = (model or "").strip()
    return m if m.lower().startswith("deepseek") else _DS["model"]


def _chat_deepseek(messages, model=None, temperature=0.1, timeout=300, log=None):
    """调 DeepSeek /chat/completions（非流式）。失败**抛异常**，不返回原文。

    ⚠️ 绝不在这里把失败吞成「返回原文」：那会让整批字幕静默变成日语原文，
    而任务还记为「已完成」（本文件上方 ECHO_GUARD 那段记的就是这个教训）。
    """
    key = _DS["key"]
    if not key:
        raise RuntimeError("DeepSeek Key 未设置 —— 请先 set_backend('deepseek', key=…)")
    url = _DS["url"]
    payload = {
        "model": _ds_model(model),
        "messages": messages,
        "temperature": float(temperature if temperature is not None else 0.1),
        "stream": False,
    }
    t0 = time.time()
    r = session_for(url).post(
        url, json=payload, timeout=timeout,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    if r.status_code != 200:
        raise RuntimeError("DeepSeek HTTP %s: %s" % (r.status_code, r.text[:300]))
    data = r.json()
    txt = (((data.get("choices") or [{}])[0].get("message") or {})
           .get("content") or "").strip()
    if log:
        u = data.get("usage") or {}
        log("   ⏱️ DeepSeek %s 用时 %.1fs（in %s / out %s tokens）"
            % (payload["model"], time.time() - t0,
               u.get("prompt_tokens", "?"), u.get("completion_tokens", "?")))
    return txt

# ======================================================================
#  ⚠️ 本机代理会劫持 localhost（2026-09-17 定位）
# ======================================================================
# 环境里一旦有 `HTTP_PROXY`（Clash / V2Ray / 公司代理 / WinHTTP 系统代理都会设），
# `requests` 默认 `trust_env=True` 会把发往 `127.0.0.1:11434` 的请求也塞进代理，
# 直接 `WinError 10053 你的主机中的软件中止了一个已建立的连接`。
# 表现极具误导性：**Ollama 明明在跑、模型也在，程序却报「Ollama 服务启动超时 /
# 本地模型服务不可用」**，于是标题全保留原文、批量翻译一整天什么都不产出。
#
# 绕过的两种办法实测（`HTTP_PROXY=http://127.0.0.1:54021`）：
#   NO_PROXY=127.0.0.1 / no_proxy=localhost,127.0.0.1   → OK
#   NO_PROXY=<local>                                    → **仍然失败**
#     （`<local>` 只匹不带点的主机名，`127.0.0.1` 带点，不在保护范围）
#   Session(trust_env=False)                            → OK（与系统代理设置无关）
# 因此这里用 trust_env=False —— 它不依赖 no_proxy 的写法，也不受
# Windows 注册表代理（`proxy_bypass_registry` 根本不读 `no_proxy`）影响。
# 注意只对**回环地址**关掉：`OLLAMA_HOST` 指向远端时仍要走环境代理。
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
_session_lock = threading.Lock()
_sessions = {}


def _no_proxy_loopback():
    """补上回环地址的 `NO_PROXY`（没有配置过才补，用户的值不动）。

    这一层是给 `urllib` 与其它库兜底的；`requests` 侧靠下面的
    `trust_env=False`，两者都不依赖对方。`<local>` 那种写法**不管用**，
    因为 `127.0.0.1` 带点、不在 `<local>` 的匹配范围内。
    不写 `0.0.0.0`：各实现对它的解释不一致，万一被当成「所有主机」
    就等于把用户的外网代理整条关掉（那会让 DeepSeek 也连不上）。
    """
    want = ["127.0.0.1", "localhost", "::1"]
    for name in ("NO_PROXY", "no_proxy"):
        parts = [x.strip() for x in (os.environ.get(name) or "").split(",") if x.strip()]
        low = {p.lower() for p in parts}
        add = [w for w in want if w.lower() not in low]
        if add:
            os.environ[name] = ",".join(parts + add)


_no_proxy_loopback()


def _is_loopback(url):
    try:
        h = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    return h in _LOOPBACK_HOSTS


def session_for(url):
    """按目标地址挑 requests 会话：本机直连，远端沿用环境代理。"""
    direct = _is_loopback(url)
    key = "direct" if direct else "env"
    with _session_lock:
        s = _sessions.get(key)
        if s is None:
            s = requests.Session()
            if direct:
                s.trust_env = False      # 无视 HTTP_PROXY / 注册表代理
            _sessions[key] = s
        return s

# 质量优先级（数字越小越优先），用于在同名不同量化档中挑最好的
_QUANT_RANK = [
    ("q8_0", 0), ("q6_k", 1), ("q5_k_m", 2), ("q5_0", 3),
    ("q4_k_m", 4), ("q4_0", 5), ("q3_k_m", 6), ("q2_k", 7),
]

_server_lock = threading.Lock()
_spawned_proc = None


def _exe_candidates():
    cands = []
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            cands.append(os.path.join(local, "Programs", "Ollama", "ollama.exe"))
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        cands.append(os.path.join(pf, "Ollama", "ollama.exe"))
    else:
        home = os.path.expanduser("~")
        cands.extend([
            os.path.join(home, ".local", "ollama", "ollama"),
            os.path.join(home, ".local", "bin", "ollama"),
            "/Applications/Ollama.app/Contents/Resources/ollama",
            "/opt/homebrew/bin/ollama",
            "/usr/local/bin/ollama",
        ])
    which = shutil.which("ollama")
    if which:
        cands.append(which)
    return cands


def find_exe():
    for c in _exe_candidates():
        if c and os.path.isfile(c):
            return c
    return None


def is_installed():
    return find_exe() is not None


def is_running(timeout=2):
    try:
        r = session_for(OLLAMA_HOST).get(f"{OLLAMA_HOST}/api/tags", timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


def _port_open(host=None, port=None):
    """Ollama 端口是否有人在监听（不看 HTTP 是否通）。

    用来区分「服务没起」和「服务起了但 HTTP 不通」：前者该去拉 `ollama serve`，
    后者再拉一个只会白等（实测就是端口在听、HTTP 被代理掐断）。
    """
    import socket
    try:
        u = urlparse(OLLAMA_HOST if host is None else host)
        h = u.hostname or "127.0.0.1"
        p = u.port or (443 if u.scheme == "https" else 11434)
    except Exception:
        h, p = "127.0.0.1", 11434
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        return s.connect_ex((h, p)) == 0
    except Exception:
        return False
    finally:
        s.close()


# 「判定为不可用」的冷却：一次失败后短时间内不再重试（见 ensure_server）
_UNAVAIL_UNTIL = [0.0]
_UNAVAIL_TTL = 300.0


def ensure_server(wait=45, log=None):
    """确保 Ollama 服务在跑；未跑则尝试拉起。返回是否可用。

    ⚠️ 失败要有**冷却**：一键翻译会对成百上千个文件名逐个调 `translate_title`，
    每次失败都白等一整个 `wait`（45 秒）—— 24 个文件名就是 18 分钟的假死，
    进度条一动不动，用户看到的就是「批量翻译卡住/没反应」。
    首次判定不可用后，冷却期内直接返回 False，日志只提示一次。
    """
    global _spawned_proc
    if BACKEND == "deepseek":
        # 云端后端不需要本机服务。这里必须**先返回**，否则会去拉一个
        # 根本用不上的 `ollama serve`，失败后把 `_UNAVAIL_UNTIL` 打进冷却，
        # 后续调用全部拿到 False —— 表现就是「换成本地模型不可用」而整批不翻译。
        if log and not _DS["key"]:
            log("   ⚠️ 后端为 DeepSeek 但没有 Key")
        return bool(_DS["key"])
    if is_running():
        _UNAVAIL_UNTIL[0] = 0.0
        return True
    if time.time() < _UNAVAIL_UNTIL[0]:
        return False                       # 冷却中：别再等一次 45 秒
    exe = find_exe()
    if not exe:
        if log:
            hint = "可执行 `winget install Ollama.Ollama` 安装" if os.name == "nt" else "请从 https://ollama.com 安装或放到 ~/.local/ollama/ollama"
            log(f"   ⚠️ 未找到 Ollama，{hint}")
        _UNAVAIL_UNTIL[0] = time.time() + _UNAVAIL_TTL
        return False
    # 端口已经在听却 HTTP 不通 → 不是「没起」，是请求被代理/防火墙掐了。
    # 这种情况再拉一个 serve 毫无用处，只会把 45 秒白等掉。
    if _port_open():
        if log:
            log("   ⚠️ Ollama 端口在监听但 HTTP 请求不通 —— 通常是本机代理劫持了 "
                "127.0.0.1 请求（检查 HTTP_PROXY / 系统代理），不是服务没起")
        _UNAVAIL_UNTIL[0] = time.time() + _UNAVAIL_TTL
        return False
    with _server_lock:
        if is_running():
            return True
        try:
            if log:
                log(f"   🔧 启动 Ollama 服务: {exe}")
            popen_kw = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if os.name == "nt":
                popen_kw["creationflags"] = 0x00000008 | 0x08000000  # DETACHED_PROCESS | CREATE_NO_WINDOW
            else:
                popen_kw["start_new_session"] = True
            _spawned_proc = subprocess.Popen([exe, "serve"], **popen_kw)
        except Exception as e:
            if log:
                log(f"   ⚠️ 启动 Ollama 失败: {e}")
            _UNAVAIL_UNTIL[0] = time.time() + _UNAVAIL_TTL
            return False
    deadline = time.time() + wait
    while time.time() < deadline:
        if is_running():
            if log:
                log("   ✅ Ollama 服务已就绪")
            _UNAVAIL_UNTIL[0] = 0.0
            return True
        time.sleep(1)
    if log:
        log("   ⚠️ Ollama 服务启动超时")
    _UNAVAIL_UNTIL[0] = time.time() + _UNAVAIL_TTL
    return False


def list_models():
    try:
        r = session_for(OLLAMA_HOST).get(f"{OLLAMA_HOST}/api/tags", timeout=5)
        if r.status_code != 200:
            return []
        return [m.get("name", "") for m in r.json().get("models", [])]
    except Exception:
        return []


def unload_all(log=None):
    """把 Ollama 已加载的模型从显存里卸掉（keep_alive=0），返回卸载数量。

    为什么要这个：GPU 显存是**识别与翻译共享**的。2026-09-17 实测同一台机器上
    large-v3(cuda) 与 qwen2.5:7b 同时驻留时，识别 RTF 从 0.090 掉到 0.278
    —— 慢 3 倍（4.2 小时音频：23 分钟 → 70 分钟）。加载识别模型前把翻译模型
    请出去、翻译时让它自己加载回来（7B 重载约 6 秒），净赚很多。
    """
    n = 0
    try:
        s = session_for(OLLAMA_HOST)
        r = s.get(f"{OLLAMA_HOST}/api/ps", timeout=10)
        for m in (r.json().get("models") or []):
            name = (m.get("name") or m.get("model") or "").strip()
            if not name:
                continue
            s.post(f"{OLLAMA_HOST}/api/generate",
                   json={"model": name, "keep_alive": 0}, timeout=30)
            n += 1
            if log:
                log(f"   🧹 已把翻译模型 {name} 从显存卸下（让识别独占 GPU）")
    except Exception as e:
        if log:
            log(f"   （卸载翻译模型失败，忽略：{type(e).__name__}: {str(e)[:80]}）")
    return n


def pick_best_model(prefer_family="qwen2.5:7b"):
    """在本机已装模型中挑选质量最高的指定模型档位（兼容 qwen4 / qwen3 / qwen2.5）。"""
    models = list_models()
    if not models:
        return None
    fam = prefer_family.split(":")[0]
    fam_order = [fam, "qwen4", "qwen3", "qwen2.5", "qwen2"]

    def rank(name):
        base, _, tag = name.partition(":")
        fam_idx = fam_order.index(base) if base in fam_order else 99
        t = (tag or "latest").lower()
        for needle, r in _QUANT_RANK:
            if needle in t:
                return (fam_idx, r)
        if t in ("latest", ""):
            return (fam_idx, 8)          # latest 通常是 Q4_K_M
        return (fam_idx, 9)

    cands = sorted(models, key=rank)
    return cands[0] if cands else None


_THINK_TAG_RE = re.compile(r"<think>.*?</think>\s*", re.S)


def _strip_think(txt):
    """剥掉推理模型（Qwen3/Qwen4/R1 等）可能输出的 <think>...</think> 思考段。"""
    if not txt:
        return ""
    if "<think>" in txt:
        txt = _THINK_TAG_RE.sub("", txt)
        # 若思考未闭合被截断，也尽量清掉前缀
        if "</think>" in txt:
            txt = txt.split("</think>", 1)[-1]
    return txt.strip()


def chat(messages, model=None, temperature=0.1, timeout=300, num_ctx=16384, log=None):
    """底层单次调用。按 `BACKEND` 分派到 Ollama 或 DeepSeek。

    ⚠️ **这是唯一的分叉点**：本文件上方的批量阶梯 / 护栏全部走这个函数，
    所以换后端不需要改它们一个字（见文件上方「后端切换」段落的说明）。
    """
    if BACKEND == "deepseek":
        return _chat_deepseek(messages, model=model, temperature=temperature,
                              timeout=timeout, log=log)
    model = model or pick_best_model() or DEFAULT_MODEL
    low = (model or "").lower()
    use_no_think = any(k in low for k in ("qwen3", "qwen4", "deepseek-r1"))
    # Qwen3/Qwen4 大上下文模型允许整轨一次翻译（避免上下文割裂）
    eff_ctx = max(int(num_ctx or 16384), 32768) if use_no_think else int(num_ctx or 8192)
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature, "num_ctx": eff_ctx},
    }
    if use_no_think:
        payload["think"] = False
    t0 = time.time()
    r = session_for(OLLAMA_HOST).post(f"{OLLAMA_HOST}/api/chat", json=payload,
                                      timeout=timeout)
    if r.status_code == 400 and use_no_think:
        # 兼容旧版 Ollama 不认顶层 think 字段
        payload.pop("think", None)
        r = session_for(OLLAMA_HOST).post(f"{OLLAMA_HOST}/api/chat", json=payload,
                                          timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"Ollama HTTP {r.status_code}: {r.text[:200]}")
    data = r.json()
    txt = _strip_think((data.get("message") or {}).get("content", "").strip())
    if log:
        dur = time.time() - t0
        n = data.get("eval_count") or 0
        tps = (n / (data.get("eval_duration", 1) / 1e9)) if data.get("eval_duration") else 0
        log(f"   ⏱️ 本地模型 {model} 用时 {dur:.1f}s，生成 {n} tokens"
            + (f"（{tps:.1f} tok/s）" if tps else ""))
    return txt


# ---------------- 翻译接口（与 DeepSeek 客户端对齐） ----------------
# ⚠️ 2026-09-17 实测（`_diag_protocol.py` / `_diag_echo_rate.py`）：
# **只要不写这句硬约束，qwen2.5:7b 会把日语原文原样抄回来，而且句数越长越必然**
# （7 句照抄、30 句照抄、60 句 59/60 照抄、123 句 122/123 照抄、205 句 202/205 照抄）。
# 行数一行不差 → 任何"只看行数对不对"的校验都会判成功，用户拿到全日语字幕，
# 界面还显示"已完成"。**这一行不能删。**
#
# 但**光有这句话还不够**：它放在什么位置决定了照抄率。同一批 7 句输入重复 8 次：
#   · 接在提示词**末尾**       → 照抄 4/8（50%）
#   · 前置 + 声明"这是待翻译的输入，不是要续写的列表" → 照抄 0/8
# 所以两个批量函数都必须：**先声明输入身份，再给这句硬约束**。
ECHO_GUARD = ("⚠️ 必须真正翻译成中文：**绝不允许把日语原文原样复制输出**"
              "（这是硬性要求，复制原文视为任务失败）。")

# 「先声明这是输入」的框架。**不能删、不能挪到后面**（见上面实测：照抄 0/8 vs 4/8）。
INPUT_FRAME = ("你是日语→中文翻译。下面的日语是**待翻译的输入**，"
               "不是要你续写的列表，也不是你自己的输出。")


def numbered_prompt(n):
    """带行号批量的系统提示词。测试与诊断脚本都从这里取，避免两处各写一份后漂移。"""
    return (INPUT_FRAME + "\n"
            f"共 {n} 行，每行形如 `序号. 日文`。请结合整段前后文语境自动纠正语音识别可能产生的同音字、漏字或误识，"
            "再翻译成自然流畅、贴合人设语气的简体中文，输出 `序号. 中文`（序号严格照抄输入）。"
            + ECHO_GUARD + "一行对一行：不要合并、不要遗漏、不要加解释。")


def plain_prompt(n):
    """无行号批量（回退用）的系统提示词。"""
    return (INPUT_FRAME + ECHO_GUARD +
            f"请将下面每行日语翻译成中文，保持行数严格一致，共 {n} 行。"
            f"不要添加任何解释、序号或额外内容，直接输出对应行的中文。")


def _build_prompt(base, context):
    ctx = (context or "").strip()
    return f"【翻译背景】{ctx}\n{base}" if ctx else base


def translate_batch(ja_texts, model=None, context="", log=None, quiet=False):
    """批量翻译；失败返回 None。

    quiet=True 时不把译文原文写进日志 —— 分块重试会产生很多块，
    每块都把整段译文回显一遍会让日志彻底淹掉（用户还要靠它看进度）。
    """
    if not ja_texts:
        return []
    combined = "\n".join(ja_texts)
    base = plain_prompt(len(ja_texts))
    messages = [{"role": "system", "content": _build_prompt(base, context)},
                {"role": "user", "content": combined}]
    if log and not quiet:
        log(f"   📤 批量发送给本地模型（{len(ja_texts)} 句）")
    try:
        raw = chat(messages, model=model, log=log)
    except Exception as e:
        if log:
            log(f"   ⚠️ 本地模型请求异常: {e}")
        return None
    if log and not quiet:
        log(f"   📥 本地模型批量回复:\n{raw}")
    lines = [l.strip() for l in raw.splitlines() if l.strip()]
    if len(lines) == len(ja_texts):
        return lines
    if log:
        log(f"   ⚠️ 行数不匹配 ({len(lines)} vs {len(ja_texts)})")
    return None


def translate_one(text, model=None, context="", log=None):
    # 逐句也要带「输入身份 + 硬约束」：定点补译的正是"上一轮被照抄"的那几句，
    # 提示词弱一点它就把原文再抄一遍，等于白跑（且会让收尾环节判为"没修好"）。
    base = (INPUT_FRAME + "请把用户输入的这一句日语翻译成中文，"
            + ECHO_GUARD + "不要添加任何解释。")
    messages = [{"role": "system", "content": _build_prompt(base, context)},
                {"role": "user", "content": text}]
    try:
        return chat(messages, model=model, timeout=180, log=log)
    except Exception as e:
        if log:
            log(f"   ⚠️ 本地模型请求异常: {e}")
        return text


# 「译文里一个假名都不许有」这条硬约束，专治**半抄半译**：
# 模型会给 `旦那様は今年一年いかがでしたか?` 回 `丈夫様，今年一年いかがでしたか？`
# —— 前半句翻了、后半句留着日语。只说"别照抄原文"它不认（它觉得自己没全抄），
# 必须直接约束**输出字符集**才管得住（2026-09-17 实测）。
CLEAN_RULE = ("**译文里不允许出现任何日文假名**（平假名 ぁ-ん、片假名 ァ-ン），"
              "也不允许出现任何拉丁字母或罗马音；不要输出原文、不要加括号注释、"
              "不要解释。人名地名一律用中文或约定俗成的汉字写法。")

def _one_line(s):
    """字幕的一行必须**真的只有一行**。

    ⚠️ 这条不是洁癖：实测批量回的第 1 项会是 `'自信が… \\n\\n自信不足……'`
    —— 把两项粘在一起、还夹着空行。它既不是原文、假名占比也不到一半，
    所有"像不像原文"的判据都放它过去，于是**多行文本被写进字幕行**，
    播放器里直接显示成乱糟糟的两段。所以候选值一律先过这一关。
    """
    return bool(s) and '\n' not in s and '\r' not in s


# 「局部修饰」：**半抄半译**的行，大部分内容其实已经翻好了，只有一小截留着日语。
# 整句重译等于把已经确认不错的部分也丢掉（实测会把 `我是すず。` 那种整句
# 重新译成语义都不对的 `Suzuna 说。`）。所以对这类优先只改泄漏片段。
# ⚠️ 必须连**日式汉字词/敬称**（`様` `さん` 这类）一起点出来：它们不是假名，
#    `has_kana` 抓不到，但同样是日语残留（`丈夫様，今年一年…`）。
POLISH_RULE = (
    "下面给你一句日语原文，以及它**已经翻好、但掺了日文**的中文译文。"
    "请只把译文里的日文部分改成中文 —— 包括假名、日式汉字词与敬称"
    "（如 `様` → `先生`/`老爷`、`さん` → `先生`）；"
    "**其余部分一字不改地保留**（词序、标点、语气词都照旧）。"
    "只输出改好的那一句中文，不要原文、不要解释。")


def polish_prompt(context=""):
    """「只修泄漏片段、其余照旧」的提示词。"""
    return _build_prompt(INPUT_FRAME + POLISH_RULE + CLEAN_RULE, context)


def polish_leaky(src, cur, model=None, context="", log=None):
    """把一行「半抄半译」里的日文片段改成中文，其余尽量不动。

    返回改好的整句；请求异常返回 None（调用方回退到整句重译）。
    """
    user = "【日语原文】%s\n【待修译文】%s" % (src, cur)
    messages = [{"role": "system", "content": polish_prompt(context)},
                {"role": "user", "content": user}]
    try:
        # 修补路径一律 temperature=0：同一行重跑要给出同一个结果，
        # 否则"改好没改好"全看运气（实测同一行两次跑能给出一个对一个错）。
        r = chat(messages, model=model, temperature=0.0, timeout=180, log=log)
    except Exception as e:
        if log:
            log(f"   ⚠️ 本地模型请求异常: {e}")
        return None
    r = (r or "").strip()
    if not _one_line(r):
        # 回了多行 → 大概率在解释，不是一句译文；交给调用方回退
        r = r.splitlines()[0].strip() if r else ""
    # 长度护栏：局部修饰**不该**把句子砍掉一半或膨胀一倍，
    # 那说明它不是"改片段"而是在重写（实测 `我是すず。` 那句被改成 `Suzuna 说。`，
    # 长度只剩 1/4、语义也不对）—— 这种一律判不合格。
    if cur and not (0.45 <= len(r) / max(1, len(cur)) <= 1.8):
        return None
    return r


def clean_prompt(context=""):
    """「禁止出现假名」单句提示词。与 `numbered_prompt` 一样，只在这里定义一份。"""
    base = (INPUT_FRAME + "请把用户输入的这一句日语翻译成**纯中文**。"
            + ECHO_GUARD + CLEAN_RULE + "只输出这一行的中文译文。")
    return _build_prompt(base, context)


def translate_clean(text, model=None, context="", log=None):
    """带「禁止出现假名」硬约束的单句翻译；异常返回原文（由调用方判掉）。"""
    messages = [{"role": "system", "content": clean_prompt(context)},
                {"role": "user", "content": text}]
    try:
        return chat(messages, model=model, temperature=0.0, timeout=180, log=log)
    except Exception as e:
        if log:
            log(f"   ⚠️ 本地模型请求异常: {e}")
        return text


# 分块批量翻译的粒度（句）与最小可切粒度。
# 整段一次发是首选（上下文最完整）；对不齐时按 CHUNK_SIZE 重试，
# 既保住块内上下文，又把每块的输入+输出压进 `chat()` 的 num_ctx=8192。
# 块太大（几百句）时模型很容易多写/漏写一行 —— 整段一失败就直接退回逐句，
# 上下文就白丢了，这正是用户说「一定要批量翻译」要避免的事。
CHUNK_SIZE = 100
MIN_CHUNK = 6


def _translate_chunked(texts, model, context, log, size, depth=0):
    """逐块批量翻译；某块对不齐就把该块**对半再切**（最多 3 层）。

    全部块都对齐 → 译文列表；有一块彻底救不回来 → None（上层决定要不要逐句）。
    """
    if size < MIN_CHUNK or depth > 3:
        return None
    out = []
    for i in range(0, len(texts), size):
        part = texts[i:i + size]
        r = translate_batch(part, model=model, context=context, log=log, quiet=True)
        if r is not None and len(r) == len(part):
            out.extend(r)
            continue
        if log:
            log("   ⚠️ 第 %d 块（%d 句）对不齐，对半再切" % (i // size + 1, len(part)))
        if len(part) > MIN_CHUNK:
            r2 = _translate_chunked(part, model, context, log,
                                    max(len(part) // 2, MIN_CHUNK), depth + 1)
            if r2 is not None:
                out.extend(r2)
                continue
        return None
    return out if len(out) == len(texts) else None


# 行号前缀：`1. ` / `2、` / `3）` / `4:` 都认
_NUM_RE = re.compile(r'^\s*(\d{1,4})\s*[.、)．）:：]\s*(.*)$')


def _parse_numbered(raw, n):
    """解析「行号. 译文」回复 → {行号: 译文}。

    没有行号的续行**拼回上一行**（长句被模型折行是常事，丢掉就等于漏译）。
    """
    out, cur = {}, None
    for line in (raw or "").splitlines():
        s = line.strip()
        if not s:
            continue
        m = _NUM_RE.match(s)
        if m:
            i = int(m.group(1))
            if 1 <= i <= n:
                cur = i
                out[i] = m.group(2).strip()
            else:
                cur = None
        elif cur is not None:
            out[cur] = (out.get(cur, "") + s).strip()
    return out


def translate_batch_numbered(ja_texts, model=None, context="", log=None, quiet=False):
    """带行号的批量翻译。返回 `(译文列表, 模型回了几行)`；请求失败返回 `(None, 0)`。

    为什么加行号（2026-09-17 实测）：同一段 43 句，**不带行号**模型只回 38 行
    → 行数不等 → 整段判失败 → 退回逐句 → 上下文全丢；**带行号**则一行不差。
    原因很直白：没有行号锚点时，模型合并/漏了哪几行无从察觉，它自己也不去对齐。
    有了行号，漏掉的行还能被**精确定位、单独补翻**，其余句子照样享受批量上下文。
    """
    if not ja_texts:
        return [], 0
    # ⚠️ 提示词**一个字都别在这里改**：位置和那句"不是要你续写的列表"都验证过
    # （`_diag_echo_rate.py`：护栏接末尾 → 照抄 4/8；前置 + 声明输入身份 → 照抄 0/8）。
    # 要调就改 `numbered_prompt()`，测试 `_test_chunk_translate.py` 会一起守住。
    base = numbered_prompt(len(ja_texts))
    combined = "\n".join("%d. %s" % (i + 1, t) for i, t in enumerate(ja_texts))
    messages = [{"role": "system", "content": _build_prompt(base, context)},
                {"role": "user", "content": combined}]
    if log and not quiet:
        log(f"   📤 批量发送给本地模型（{len(ja_texts)} 句，带行号）")
    try:
        raw = chat(messages, model=model, log=log)
    except Exception as e:
        if log:
            log(f"   ⚠️ 本地模型请求异常: {e}")
        return None, 0
    if log and not quiet:
        log(f"   📥 本地模型批量回复:\n{raw}")
    got = _parse_numbered(raw, len(ja_texts))
    if not got:
        # 一行行号都没解析出来 → 模型根本没按协议回（不是"漏了几行"）。
        # 必须与"漏行"区分开：漏行该去补，协议失效该**整条回退**到普通批量，
        # 否则会把整段当成"200 句全缺"去逐句补，恰恰丢掉了上下文。
        if log:
            log("   ⚠️ 回复里没有任何行号（模型没按协议回）")
        return None, 0
    miss = [i for i in range(1, len(ja_texts) + 1) if i not in got]
    if log and miss:
        log("   ⚠️ 行号对不齐：回了 %d / %d 行（缺 %s%s）"
            % (len(got), len(ja_texts), miss[:8], "…" if len(miss) > 8 else ""))
    return [got.get(i + 1) for i in range(len(ja_texts))], len(got)


def _fill_missing(ja_texts, got, miss, model, context, log):
    """只把「模型没回的那几句」分块重发（仍带行号），按**原下标**回填。

    比「整块对半切」更省：缺 8 行就只重发那 8 行，其余 122 行不动。
    """
    for k in range(0, len(miss), CHUNK_SIZE):
        idx = miss[k:k + CHUNK_SIZE]
        part = [ja_texts[i] for i in idx]
        g2, _n = translate_batch_numbered(part, model=model, context=context,
                                          log=log, quiet=True)
        if not g2:
            continue
        for off, v in enumerate(g2):
            if v is not None and got[idx[off]] is None:
                got[idx[off]] = v
    return got


_JP_RE = re.compile(r'[\u3040-\u309f\u30a0-\u30ff]')
# 汉字（含扩展 A）：用来区分「有实义的日语」与「ASR 幻觉出的假音节」。
# 实测本批 21 条"像原文"的行里，含汉字的 6 条全是被照抄的真句，
# 纯假名的 15 条全是 Whisper 在耳语/呼吸上的幻觉音节（本就没有可翻的内容）。
_KANJI_RE = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff]')
# 「整段带行号」的句数上限。定 200 的依据是 **num_ctx = 8192 的 token 预算**：
# 实测 205 句的请求，模型只回了 201 行、输出合计才 1252 tokens，
# 输入（200 短句 ≈ 2000 tokens）+ 输出（≈2000）离 8192 还有一大截余量；
# 再往上加，模型漏行率明显上升，而每漏一行就要多跑一轮补翻，反而不划算。
# 超过它就改用 CHUNK_SIZE=60 的分块 —— **上下文仍在块内保住**，不是退化到逐句。
NUMBERED_DIRECT_MAX = 320


def _line_echo(src, out):
    """单独一行看：模型是不是把这一行的日语原样抄回来了。

    两种判定都要有：
      ① **内容等价**：`お寒いですのでご挨拶は後ほど` → `お寒いので、ご挨拶は後ほど`
         （模型抄的时候会顺手改标点/缩词，纯字符串比较抓不到，所以要归一化后比）；
      ② **假名占比过半**：中文译文里出现大片假名只可能是照抄。
         这一条同时兜住 ① 抓不到的"部分改写式照抄"。
    """
    o = (out or "").strip()
    if not o:
        return False
    if src:
        a = re.sub(r'[\s、。，．！？!?…ー〜~\-「」『』（）()]', '', src).strip()
        b = re.sub(r'[\s、。，．！？!?…ー〜~\-「」『』（）()]', '', o).strip()
        if a and a == b:
            return True
    kana = len(_JP_RE.findall(o))
    return kana / max(1, len(o)) > 0.5


# 「中文行里混进日语」的判据 —— 比 `_line_echo` 更严，补上它抓不到的一类。
#
# 实测本批 903 条正常译文（已排除照抄行）的假名个数分布：
#     假名 0 个 → 899 条（99.56%） ｜ 假名 1 个 → 0 条 ｜ 假名 >=2 → 4 条
# 而那 4 条**全部**是真泄漏（`蛇の鳴き声` / `丈夫さん` / `我是すず。` /
# `丈夫様，今年一年いかがでしたか？`）。所以「出现任何假名」就是干净的判据。
#
# ⚠️ 为什么 `_line_echo` 不够：`丈夫様，今年一年いかがでしたか？` 这种**半抄半译**，
#    假名占比不到一半、字符串也不等于原文 —— 两条判据**全漏**，
#    但用户看到的仍然是一半日语。这类只有"有没有假名"能稳定抓到（2026-09-17 实测）。
_KANA_ANY = re.compile(r'[\u3040-\u309f\u30a0-\u30ff]')


def has_kana(s):
    """字符串里有没有日文假名（平/片假名）。"""
    return bool(_KANA_ANY.search(s or ""))


def _kana_count(s):
    """假名个数。软兜底验收要比较"有没有变干净"，比的是这个数。"""
    return len(_KANA_ANY.findall(s or ""))


def is_leaky(src, out):
    """中文行是否还掺着日语：整行照抄 / 半抄半译 / 假名注释。

    注意判定的是**输出行**：只要输出里出现假名就算泄漏，
    不论它像不像原文（`_line_echo` 只管"像不像"，管不到"掺了一点"）。
    """
    if not out or not out.strip():
        return False
    return _line_echo(src, out) or has_kana(out)


def _mostly_untranslated(srcs, outs):
    """逐行判断后统计：过半的行在**照抄原文**（不是翻译）→ 判定这批译文不可用。

    ⚠️ 这是 2026-09-17 实测踩到的坑：带行号的整段请求，模型把用户发过去的日语
    原样回了一遍，**行数一行不差**。任何只看"行数对不对"的校验都会判它成功 ——
    用户拿到的就是一份全日语字幕，而且任务显示"已完成"。
    """
    pairs = [(s, o) for s, o in zip(srcs or [], outs or []) if o]
    if not pairs:
        return False
    bad = sum(1 for s, o in pairs if _line_echo(s, o))
    return (bad / len(pairs)) > 0.5


def _chunk_ok(outs, srcs):
    """一块译文能不能用：不能有缺行，也不能是照抄。"""
    return (outs is not None and len(outs) == len(srcs)
            and all(o is not None for o in outs)
            and not _mostly_untranslated(srcs, outs))


def _numbered_chunked(texts, model, context, log, size, depth=0):
    """带行号的分块翻译；某块不行就先只补缺行，补不上再对半切（最多 3 层）。

    「先补缺行」这一步是 2026-09-17 加的：实测 205 句那种大段只会漏 4 行左右，
    原来一律"对半再切"，等于为了 4 行把整块（60 句）的上下文全重来一遍；
    现在只把那 4 行挑出来重发，块内其余句子的上下文**原样保住**。
    """
    if size < MIN_CHUNK or depth > 3:
        return None
    out = []
    for i in range(0, len(texts), size):
        part = texts[i:i + size]
        g, _n = translate_batch_numbered(part, model=model, context=context,
                                         log=log, quiet=True)
        if g is not None and not _mostly_untranslated(part, g):
            miss = [j for j, v in enumerate(g) if v is None]
            if miss:
                if log:
                    log("   ↩️ 第 %d 块（%d 句）漏了 %d 行 → 只补这几行"
                        % (i // size + 1, len(part), len(miss)))
                g = _fill_missing(part, g, miss, model, context, log)
            if _chunk_ok(g, part):
                out.extend(g)
                continue
        if log:
            log("   ⚠️ 第 %d 块（%d 句）不行（缺行或没翻译），对半再切"
                % (i // size + 1, len(part)))
        if len(part) > MIN_CHUNK:
            g2 = _numbered_chunked(part, model, context, log,
                                   max(len(part) // 2, MIN_CHUNK), depth + 1)
            if g2 is not None:
                out.extend(g2)
                continue
        return None
    return out if len(out) == len(texts) else None


def translated_context(ja_texts, got, skip, span=2, maxn=8):
    """给定点重译用的上下文：坏行前后各 `span` 句的「原文 → 已确认译文」。

    只用**已经确认没问题的**邻居 —— 拿一条同样掺着日语的译文当"参考"，
    等于把错误当范例教给模型。`skip` 是要修的那些下标。
    """
    skip = set(skip)
    lines, seen = [], set()
    for i in list(skip):
        for j in range(max(0, i - span), min(len(ja_texts), i + span + 1)):
            if j in skip:
                continue
            o = (got[j] or "").strip()
            if not o or is_leaky(ja_texts[j], o):
                continue
            ln = "%s → %s" % (ja_texts[j], o)
            if ln not in seen:
                seen.add(ln)
                lines.append(ln)
    if not lines:
        return ""
    return ("已译好的前后句，**仅供理解语气与指代，不要翻译它们**：\n"
            + "\n".join(lines[:maxn]))


def repair_leaky_line(src, cur="", context="", model=None, log=None,
                      prefer_polish=False, first=None):
    """定点重译**一行**掺了日语的译文；修不好返回 None。

    按「保守 → 激进」的顺序**收集候选**，再验收：
      ① `polish_leaky`：只改泄漏片段、其余一字不改。仅当 `prefer_polish=True`
         （= 半抄半译，`cur` 大部分已经是中文）才用 —— 对整行照抄的行没意义，
         那时 `cur` 本身就是日语，没有"其余部分"可保。
      ② `first`：调用方已经算好的候选（批量上下文重译的结果）。
      ③ `translate_clean`：整句重译，带"禁止假名/拉丁字母"硬约束。
      ④ `translate_one`：普通整句重译（最弱，兜底）。

    验收分两档：
      · **完全干净**（不含任何假名）—— 首选，取阶梯里第一个合格的。
      · 拿不到就**软兜底**：只接受**假名严格更少**的候选。
        ⚠️ 这里**不能**放宽成"只要不像原文就行"：实测 `自信が…` 那一句，
           批量给的 `自信が…意味着…` 既不像原文（假名占比才 9%）、又不是原文，
           于是被当成合格收了 —— 用户看到的仍是掺着日语的乱句，
           比原来那句纯日语更难读。所以必须要求"确实变干净了一点"。
    全都不合格就返回 None，调用方保留原样，**不无限重试**。

    ⚠️ **不要**再加"让模型在几个干净候选里当裁判挑一个"这一步（2026-09-17 试过又撤掉）：
       `良いことがあったら、人のせい、悪いことがあったら、自分のせい、` 这一行，
       候选里明明有译对的 `如果有好事，归功于别人；如果有坏事，归咎于自己，`，
       裁判却挑了 `好事归己，坏事归人。`（**前后半句整个说反**）；`悪いことがあったら、
       自分のせい。` 也被改成啰嗦的 `发生了坏事，就认为是自己的责任。`。
       7B 模型当裁判会被"看起来通顺"的错误候选带偏 —— 比按顺序取第一个更差。
       短句要多方权衡时，宁可人工定稿（见 `_fix_echo_repair.py --choices`）。
    """
    cands = []
    if prefer_polish and cur:
        c = polish_leaky(src, cur, model=model, context=context, log=None)
        if c:
            cands.append(("局部修饰", c))
    if first and first.strip():
        cands.append(("批量上下文重译", first.strip()))
    c = translate_clean(src, context=context, model=model, log=None)
    if c and c.strip():
        cands.append(("整句重译(禁假名)", c.strip()))
    c = translate_one(src, context=context, model=model, log=None)
    if c and c.strip():
        cands.append(("普通重译", c.strip()))
    # 单行护栏放在**验收之前**：多行/空值一律出局（见 `_one_line` 的说明）。
    cands = [(t, c) for t, c in cands if _one_line(c.strip())]

    clean = [(t, c) for t, c in cands if not is_leaky(src, c)]
    if clean:
        if log:
            log("   ✔️ %s 合格: %r" % (clean[0][0], clean[0][1]))
        return clean[0][1]

    for tag, c in cands:
        # 软兜底：必须比 cur **更干净**（假名严格更少）。
        # cur 给不出假名数（调用方没传）时，只认第 1 档。
        if _kana_count(c) < _kana_count(cur):
            if log:
                log("   ↩️ 只拿到「假名更少但仍有残留」的译文（%s），先采用: %r"
                    % (tag, c))
            return c
    return None


def translate_all(ja_texts, model=None, context="", log=None):
    """对外入口：批量翻译 + **收尾定点修正**（见 `_fix_echo_lines`）。

    ⚠️ 用户 2026-09-17 明确要求「一定要批量翻译，以便自动纠正上下文」。
    所以主体走 `_translate_all_core` 的批量链路，逐句只用于"模型死活不给"的个别句子。
    """
    if not ja_texts:
        return []
    out = _translate_all_core(ja_texts, model=model, context=context, log=log)
    if out:
        out, _nfix = _fix_echo_lines(ja_texts, out, model=model,
                                     context=context, log=log)
    return out


def _fix_echo_lines(ja_texts, got, model=None, context="", log=None):
    """收尾：把中文行里**仍掺着日语**的行定点重译。判据见 `is_leaky`。

    两类：
      a. **整行照抄 + 原文含汉字**（`元気に過ごせましたか?`）—— 真句被抄回来了。
      b. **半抄半译**（`丈夫様，今年一年いかがでしたか？` / `今年も赐给我们了呢`）
         —— 中文里夹着假名。⚠️ `_line_echo` 对这类**完全失效**（假名占比不到一半、
         字符串也不等于原文，两条判据全漏），所以必须另判 `has_kana`。
         实测本批 903 条正常译文里 899 条（99.56%）**零假名**、"恰 1 个假名" 0 条，
         所以这个判据几乎不会误伤。

    **不动**：原文是纯假名音节的（`おちそちしかね`）—— Whisper 在 ASMR 的耳语、
    呼吸、舌音上幻觉出的假音节，**没有可译内容**，重译是白跑（每条音轨要白跑
    十几二十次请求），还可能逼模型编出不存在的意思 —— 比"如实显示原文"更糟。
    """
    a = [i for i, (s, o) in enumerate(zip(ja_texts, got))
         if o and _KANJI_RE.search(s) and _line_echo(s, o)]
    b = [i for i, (s, o) in enumerate(zip(ja_texts, got))
         if o and not _line_echo(s, o) and has_kana(o)]
    idx = sorted(set(a) | set(b))
    if not idx:
        return got, 0
    if log:
        log("   🔧 收尾：%d 句中仍掺着日语（整行照抄 %d ｜ 半抄半译 %d）→ 定点重译"
            % (len(idx), len(a), len(b)))
    ctx = translated_context(ja_texts, got, idx)
    if context:
        ctx = (context + "\n" + ctx) if ctx else context
    bset = set(b)
    fixed = 0
    for i in idx:
        # b 类（半抄半译）优先「局部修饰」：cur 大部分已经是中文，整句重译会把
        # 已经对的部分也丢掉。a 类（整行照抄）反之 —— cur 就是日语，没什么可保。
        cand = repair_leaky_line(ja_texts[i], cur=got[i], context=ctx,
                                 model=model, log=log,
                                 prefer_polish=(i in bset))
        if cand:
            got[i] = cand
            fixed += 1
    if log:
        log("   %s 定点重译：修好 %d / %d 句（其余模型就是不给，保留原文）"
            % ("✅" if fixed == len(idx) else "↩️", fixed, len(idx)))
    return got, fixed


def _translate_all_core(ja_texts, model=None, context="", log=None):
    """批量优先（**带行号**）→ 带行号分块 → 旧口径 → 最后才逐句。

    ⚠️ 用户 2026-09-17 明确要求「一定要批量翻译，以便自动纠正上下文」。
    逐句时模型只看得到那一句，称呼、语气、代词指代全丢 ——
    同一句 `それ、取って` 在「掏耳朵」和「理发」里译法不同。
    所以这里的顺序是：能批量就批量，只有**模型死活不给的那几句**才逐句。
    """
    if not ja_texts:
        return []
    n = len(ja_texts)

    # ① 带行号的整段 —— 上下文最完整（太长就直接跳过，模型会照抄）
    if n <= NUMBERED_DIRECT_MAX:
        got, _x = translate_batch_numbered(ja_texts, model=model,
                                           context=context, log=log)
        if got is not None and not _mostly_untranslated(ja_texts, got):
            miss = [i for i, v in enumerate(got) if v is None]
            if not miss:
                return got
            if log:
                log("   ↩️ 整段 %d 句里有 %d 行没回 → 只补这几行（其余不动）"
                    % (n, len(miss)))
            got = _fill_missing(ja_texts, got, miss, model, context, log)
            still = [i for i, v in enumerate(got) if v is None]
            if not still:
                if log:
                    log("   ✅ 补翻完成，%d 句全部对上（全程批量，上下文未丢）" % n)
                return got
            if log:
                log("   ↩️ 仍有 %d 句补不上 → 只对这些句子逐句翻译"
                    "（其余 %d 句都保住了上下文）" % (len(still), n - len(still)))
            for i in still:
                got[i] = translate_one(ja_texts[i], model=model,
                                       context=context, log=None)
            return got
        elif got is not None and log:
            log("   ⚠️ 整段 %d 句的回复是日语原文（模型没翻）→ 降级到分块" % n)

    # ② 带行号的分块（每块 60 句，块内上下文仍在）
    if n > MIN_CHUNK:
        if log:
            log("   ↩️ 改用**带行号的分块**（每块 %d 句）" % CHUNK_SIZE)
        got = _numbered_chunked(ja_texts, model, context, log, CHUNK_SIZE)
        if got is not None:
            if log:
                log("   ✅ 分块翻译完成，%d 句全部对上"
                    % n)
            return got

    # ③ 旧口径（无行号：整段靠行数一致 → 对半切 → 逐句）
    if log:
        log("   ↩️ 带行号的路子都不行 → 回退普通整段批量")
    return _translate_all_plain(ja_texts, model=model, context=context, log=log)


def _translate_all_plain(ja_texts, model=None, context="", log=None):
    """旧口径（回退用）：整段靠行数一致 → 分块对半切 → 逐句。"""
    res = translate_batch(ja_texts, model=model, context=context, log=log)
    if res and len(res) == len(ja_texts):
        if _mostly_untranslated(ja_texts, res):
            if log:
                log("   ⚠️ 普通批量的回复也是日语原文（模型没翻）→ 继续降级")
        else:
            return res
    if len(ja_texts) > CHUNK_SIZE:
        if log:
            log("   ↩️ 整段 %d 句对不齐 → 改为分块翻译（每块 %d 句，保留块内上下文）"
                % (len(ja_texts), CHUNK_SIZE))
        out = _translate_chunked(ja_texts, model, context, log, CHUNK_SIZE)
        if out is not None:
            if log:
                log("   ✅ 分块翻译完成，%d 块全部对齐"
                    % ((len(ja_texts) + CHUNK_SIZE - 1) // CHUNK_SIZE))
            return out
    if log:
        log("   ↩️ 分块也对不齐 → 只能逐句翻译（这一段会丢上下文）")
    return [translate_one(t, model=model, context=context, log=log) for t in ja_texts]


def status():
    """供 UI 展示：安装/运行/模型 状态。"""
    installed = is_installed()
    running = is_running()
    models = list_models() if running else []
    best = pick_best_model() if running else None
    return {"installed": installed, "running": running, "exe": find_exe(),
            "models": models, "best": best, "default": DEFAULT_MODEL}
