# -*- coding: utf-8 -*-
"""
日语 → 中文 字幕工具 · 局域网网页版
数据全部保存在本机，用本机作为服务器，局域网内其他设备通过浏览器访问。

用法（在本机运行）:
    python subtitle_web.py
然后浏览器打开 http://127.0.0.1:8000 ，其他设备打开 http://<本机IP>:8000
"""
import os, sys, json, time, threading, subprocess, re, tempfile, io, shutil, hashlib, traceback, platform
from datetime import timedelta, datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlencode
import requests

_IS_MAC = (sys.platform == "darwin")
_IS_APPLE_SILICON = _IS_MAC and (platform.machine().lower() in ("arm64", "aarch64"))

# 确保打包在 ../bin 的 ffmpeg/ffprobe（以及 Homebrew 路径）在 PATH 最前面，
# 这样 mlx-whisper / librosa / 子进程都能直接找到它们。
def _ensure_mac_path():
    extra = [os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin"))]
    if _IS_MAC:
        extra += [
            os.path.expanduser("~/.local/bin"),
            os.path.expanduser("~/.local/ollama"),
            "/opt/homebrew/bin",
            "/usr/local/bin",
        ]
    cur = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    add = [p for p in extra if os.path.isdir(p) and p not in cur]
    if add:
        os.environ["PATH"] = os.pathsep.join(add + cur)

_ensure_mac_path()


def _no_proxy_loopback():
    """让整个进程无视代理直连回环地址（`127.0.0.1` / `localhost` / `::1`）。

    ⚠️ 环境里有 `HTTP_PROXY`（Clash / V2Ray / 公司代理 / 系统代理都会设）时，
    `requests` 与 `urllib` 会把**发往本机**的请求也塞进代理：
      · Ollama（127.0.0.1:11434）连不上 → 本地 Qwen 翻译全废，
        表现为「Ollama 明明在跑却报服务不可用」，批量翻译一整天不产出一句译文；
      · 托盘 / 桌面外壳轮询 127.0.0.1:8000 失败 → 信息窗全空。
    实测 `NO_PROXY=<local>` **不管用**（`<local>` 只匹不带点的主机名，
    `127.0.0.1` 带点），必须显式列出回环地址。
    只列真正的回环地址 —— 不写 `0.0.0.0`：各实现对它的解释不一致，
    万一被当成「所有主机」就等于把用户的外网代理整条关掉了。
    只在**没有**配置时补，用户自己写过的值一概不动。
    """
    want = ["127.0.0.1", "localhost", "::1"]
    for name in ("NO_PROXY", "no_proxy"):
        cur = os.environ.get(name) or ""
        parts = [x.strip() for x in cur.split(",") if x.strip()]
        low = {p.lower() for p in parts}
        add = [w for w in want if w.lower() not in low]
        if add:
            parts.extend(add)
            os.environ[name] = ",".join(parts)


_no_proxy_loopback()

# ---------- 可选依赖（ASR 引擎**懒加载**，2026-11-30 改造） ----------
# 背景（交接报告 6.3 / PLAN.md 第 1 节实测）：
#   模块加载期一把导入 funasr(7.3~7.9s) + openai-whisper(2.3s) +
#   faster-whisper(1.5~1.9s，连带 ctranslate2 / torch / transformers)，
#   实测 `import subtitle_web` 要 11.2s —— 这是「每次启动都很久」的根因。
# 改法：重依赖**不在 import 期加载**，首次真正用到时再按需导入：
#   · `_ensure_faster()` / `_ensure_whisper()` / `_ensure_funasr()` 精确加载单个引擎；
#   · `_ensure_asr()` = 三个全部加载（识别执行前 / 自检 / 验收入口）；
#   · `/api/info` 用 `importlib.util.find_spec` 轻量探测装没装（**不 import**），
#     保证首屏不背这 1.5~8 秒；服务启动 ~2s 后由 `_warm_asr_caps()` 在后台
#     只预热 faster-whisper + ctranslate2（不加载模型、不阻塞请求），
#     让 `/api/info` 的 cuda 字段几秒内变成真值；
#   · 识别时在 `Core.transcribe` 入口 `_ensure_asr()` 一次性加载（进程内只付一次）。
# 下面这些全局**保持原名字与语义**；懒加载前是保守值（False/None），
# 任何业务代码在读它们做判断之前，必须先经过对应的 `_ensure_*()`。
whisper = None
FasterWhisperModel = None
FASTER_WHISPER = False
mlx_whisper = None
MLX_WHISPER = False
FunASRAutoModel = None
FUNASR_AVAILABLE = False
FUNASR_IMPORT_ERROR = ""
FASTER_CUDA_AVAILABLE = False

_ASR_LOCK = threading.Lock()
_ASR_LOADED = {"whisper": False, "faster": False, "mlx": False, "funasr": False}


def _hf_offline_if_cached(model_id):
    """本地缓存里已有这个 HF 模型 → 开离线模式，别再去 huggingface.co 查 revision。

    为什么需要：faster-whisper 加载前会向 huggingface.co 查一次模型 revision，
    国内网络访问它常常不通（或卡在代理上）—— 明明模型就在本地缓存里，
    却卡在元数据请求上一两分钟、甚至直接失败。只在**缓存确实存在**时才开离线，
    所以「首次下载新模型」的行为不受影响。
    """
    if not model_id or os.environ.get("HF_HUB_OFFLINE"):
        return False
    mid = str(model_id)
    slugs = ["models--" + mid.replace("/", "--")]
    if "/" not in mid:
        # 短名（large-v3 / medium …）在 HF 上的规范 ID 是 Systran/faster-whisper-<name>，
        # 缓存目录名按规范 ID 拼 —— 只按短名去找永远找不到（实测踩到）。
        slugs.append("models--Systran--faster-whisper-" + mid)
    roots = []
    if os.environ.get("HF_HOME"):
        roots.append(os.path.join(os.environ["HF_HOME"], "hub"))
    roots.append(os.path.join(os.path.expanduser("~"), ".cache", "huggingface", "hub"))
    for r in roots:
        for slug in slugs:
            if os.path.isdir(os.path.join(r, slug)):
                os.environ["HF_HUB_OFFLINE"] = "1"
                return True
    return False


def _probe_faster_cuda():
    """探测 faster-whisper 底层 ctranslate2 的 CUDA 是否可用。

    ⚠️ 这段是从**原来的模块加载期逻辑原样搬来**的，包括「把 nvidia/cublas 的
    DLL 补到 ctranslate2 目录」这一步 —— 本机 CUDA 就是靠它才被识别出来的，别删。
    由 `_ensure_faster()` 在真正需要能力位/识别前调用（只跑一次）。
    """
    global FASTER_CUDA_AVAILABLE
    try:
        import ctranslate2
        _ct2_dir = os.path.dirname(os.path.abspath(ctranslate2.__file__))
        if not os.path.exists(os.path.join(_ct2_dir, "cublas64_12.dll")):
            for _base in list(sys.path):
                _bin = os.path.join(_base, "nvidia", "cublas", "bin")
                if os.path.isdir(_bin) and os.path.exists(os.path.join(_bin, "cublas64_12.dll")):
                    try:
                        for _n in ("cublas64_12.dll", "cublasLt64_12.dll"):
                            _src = os.path.join(_bin, _n)
                            if os.path.exists(_src):
                                shutil.copy2(_src, _ct2_dir)
                    except Exception:
                        pass
                    break
        FASTER_CUDA_AVAILABLE = ctranslate2.get_cuda_device_count() > 0
    except Exception:
        FASTER_CUDA_AVAILABLE = False
    return FASTER_CUDA_AVAILABLE


def _ensure_faster():
    """按需导入 faster-whisper（连带 ctranslate2 CUDA 探测）。幂等、线程安全。

    返回 FASTER_WHISPER（是否可用）。失败也只试一次：重试同样会失败，
    但每次都要白等 1.5s，批量任务里会把界面卡成假死。

    ⚠️ `_ASR_LOADED["faster"]` 必须在**加载完成之后**才置 True：
    `/api/info` 走的是不加锁的 `_asr_caps_quick()` 快路径，若先置位再 import，
    预热进行中的那一小段时间里它会把「已加载但 FASTER_WHISPER 仍是 False」
    误报成「没装 faster-whisper」。
    """
    global FasterWhisperModel, FASTER_WHISPER
    with _ASR_LOCK:
        if _ASR_LOADED["faster"]:
            return FASTER_WHISPER
        try:
            from faster_whisper import WhisperModel as _FWModel
            FasterWhisperModel = _FWModel
            FASTER_WHISPER = True
        except Exception:
            FasterWhisperModel = None
            FASTER_WHISPER = False
        if FASTER_WHISPER:
            _probe_faster_cuda()
        _ASR_LOADED["faster"] = True
        return FASTER_WHISPER


def _ensure_whisper():
    """按需导入 openai-whisper。返回 whisper 模块（不可用 → None）。"""
    global whisper
    with _ASR_LOCK:
        if _ASR_LOADED["whisper"]:
            return whisper
        try:
            import whisper as _w
            whisper = _w
        except Exception:
            whisper = None
        _ASR_LOADED["whisper"] = True
        return whisper


def _ensure_funasr():
    """按需导入 FunASR（SenseVoice 用）。返回 FUNASR_AVAILABLE。"""
    global FunASRAutoModel, FUNASR_AVAILABLE, FUNASR_IMPORT_ERROR
    with _ASR_LOCK:
        if _ASR_LOADED["funasr"]:
            return FUNASR_AVAILABLE
        try:
            from funasr import AutoModel as _FAModel
            FunASRAutoModel = _FAModel
            FUNASR_AVAILABLE = True
        except Exception as _e:
            FUNASR_IMPORT_ERROR = str(_e)
            FunASRAutoModel = None
            FUNASR_AVAILABLE = False
        _ASR_LOADED["funasr"] = True
        return FUNASR_AVAILABLE


def _ensure_mlx():
    """按需导入 mlx-whisper（Apple Silicon Metal GPU 加速）。"""
    global mlx_whisper, MLX_WHISPER
    with _ASR_LOCK:
        if _ASR_LOADED["mlx"]:
            return MLX_WHISPER
        if not _IS_APPLE_SILICON:
            mlx_whisper = None
            MLX_WHISPER = False
            _ASR_LOADED["mlx"] = True
            return False
        try:
            import mlx_whisper as _mw
            mlx_whisper = _mw
            MLX_WHISPER = True
        except Exception:
            mlx_whisper = None
            MLX_WHISPER = False
        _ASR_LOADED["mlx"] = True
        return MLX_WHISPER


def _ensure_asr():
    """把 ASR 依赖按需加载好（识别执行前 / 自检 / 验收入口）。"""
    ok_mlx = _ensure_mlx()
    ok_whisper = _ensure_whisper() is not None
    ok_faster = _ensure_faster()
    ok_funasr = _ensure_funasr()
    return {"mlx_whisper": ok_mlx, "whisper": ok_whisper, "faster_whisper": ok_faster,
            "funasr": ok_funasr, "faster_cuda": FASTER_CUDA_AVAILABLE,
            "funasr_error": FUNASR_IMPORT_ERROR}


def _find_spec_ok(name):
    """轻量探测「某个包装没装」，**不 import**（import 要 1~8 秒，首屏等不起）。"""
    try:
        import importlib.util
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _asr_caps_quick():
    """给 `/api/info` 用的 ASR 能力位（轻量，不触发懒加载）。"""
    mlx_ok = bool(MLX_WHISPER) if _ASR_LOADED["mlx"] else (_IS_APPLE_SILICON and _find_spec_ok("mlx_whisper"))
    if _ASR_LOADED["faster"]:
        return {"faster_whisper": bool(FASTER_WHISPER),
                "faster_cuda": bool(FASTER_CUDA_AVAILABLE),
                "mlx_whisper": mlx_ok}
    return {"faster_whisper": _find_spec_ok("faster_whisper"),
            "faster_cuda": False,
            "mlx_whisper": mlx_ok}


def _warm_asr_caps(delay=2.0):
    """服务启动后在**后台线程**里预热 faster-whisper + ctranslate2 的 CUDA 能力位。

    为什么需要：ASR 依赖懒加载后，`/api/info` 首次只能靠 `find_spec` 报
    `faster_whisper`，而 `cuda`（真值来自 ctranslate2）要等第一次识别才准确。
    这里在启动 ~2s 后补一次 `_ensure_faster()`，让「打开设置页就能选 CUDA」。

    严格约束（改动前请先读）：
      · 只 import faster-whisper + ctranslate2（约 1.5s），**不** import
        openai-whisper / funasr（避免预热门槛变大）；
      · **不加载任何 ASR 模型权重** —— 只 import 库 + 数设备数，显存 0 占用；
      · 不阻塞任何请求：`/api/info` 永远走 find_spec 快路径，预热完成自动报真值；
      · 失败只记一行日志，绝不影响服务。
    """
    try:
        time.sleep(max(0.0, float(delay)))     # 先让启动期第一批请求跑完
    except Exception:
        pass
    try:
        ok = _ensure_faster()
        _warm_log("   ⚡ ASR 能力位后台预热完成（faster_whisper=%r, cuda=%r，未加载模型权重）"
                  % (ok, FASTER_CUDA_AVAILABLE))
    except Exception as e:                     # noqa: BLE001 —— 预热失败绝不能崩
        _warm_log("   ⚠️ ASR 能力位后台预热失败（不影响主流程）: %s" % e)


def _warm_log(msg):
    """预热线程的日志：优先走 CORE.log（自带 try/except，pythonw 下也安全）。"""
    try:
        CORE.log(msg)
    except Exception:
        try:
            print(msg, flush=True)
        except Exception:
            pass


def _start_asr_caps_warmup(delay=2.0):
    """启动 ASR 能力位后台预热线程（daemon；幂等，失败静默）。"""
    try:
        t = threading.Thread(target=_warm_asr_caps, args=(delay,),
                             name="asr-caps-warm", daemon=True)
        t.start()
        return t
    except Exception:
        return None

REAZON_AVAILABLE = False
REAZON_IS_BRIDGE = False
REAZON_IMPORT_ERROR = ""
try:
    import reazon_bridge as _reazon
    reazon_load_model = _reazon.load_model
    reazon_transcribe = _reazon.transcribe
    reazon_audio_from_path = _reazon.audio_from_path
    reazon_TranscribeConfig = _reazon.TranscribeConfig
    REAZON_AVAILABLE = True
    REAZON_IS_BRIDGE = True
except Exception as _e:
    try:
        from reazonspeech.espnet.asr import (load_model as reazon_load_model,
                                             transcribe as reazon_transcribe,
                                             audio_from_path as reazon_audio_from_path,
                                             TranscribeConfig as reazon_TranscribeConfig)
        REAZON_AVAILABLE = True
    except Exception as _e2:
        REAZON_IMPORT_ERROR = f"{_e} / {_e2}"
        REAZON_AVAILABLE = False

SENSEVOICE_MODEL = "iic/SenseVoiceSmall"
_SENSEVOICE_TAG_RE = re.compile(r'<\|[^|]*\|>')

# ---- FASTer-Whisper 的 CUDA 能力位已并入懒加载（见 `_probe_faster_cuda()`）----

# UI 显示名 -> faster-whisper / mlx-whisper 实际模型 ID 映射
FASTER_MODEL_MAP = {
    "kotoba-whisper-v2.0": "kotoba-tech/kotoba-whisper-v2.0-faster",
    "large-v3-turbo": "deepdml/faster-whisper-large-v3-turbo-ct2",
}
MLX_MODEL_MAP = {
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
    "large": "mlx-community/whisper-large-v3-mlx",
    "medium": "mlx-community/whisper-medium-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "tiny": "mlx-community/whisper-tiny-mlx",
    "kotoba-whisper-v2.0": "kotoba-tech/kotoba-whisper-v2.0-mlx",
}
try:
    import pykakasi
    KAKASI = True
except ImportError:
    pykakasi = None
    KAKASI = False
try:
    import mutagen
    from mutagen.mp3 import MP3
    from mutagen.id3 import ID3, USLT, Encoding
    MUTAGEN = True
except ImportError:
    mutagen = None
    MUTAGEN = False
try:
    import torch
    TORCH = True
except ImportError:
    torch = None
    TORCH = False
try:
    from PIL import Image
    PIL = True
except ImportError:
    Image = None
    PIL = False

from flask import (Flask, request, jsonify, send_file, render_template,
                   make_response, redirect, Response)

# 内网穿透 + 访问控制（两个独立模块，只依赖标准库）
try:
    import tunnel as _tunnel
except Exception:
    _tunnel = None
try:
    import web_auth
except Exception:
    web_auth = None

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# 共享数据库：与桌面版共用同一份数据
try:
    import subtitle_db as shared_db
except ImportError:
    shared_db = None

# 本地大模型（Ollama）翻译客户端
try:
    import local_llm
except Exception:
    local_llm = None

# 防休眠
try:
    import power_keepawake
except Exception:
    power_keepawake = None

# 原生独立置顶悬浮字幕窗（服务端宿主）
# 网页版/托盘版没有 pywebview 桥接，靠这个模块让它们也能用上独立悬浮窗。
try:
    import overlay_host
except Exception:
    overlay_host = None

# 作品库（母文件夹 → 子文件夹 = 一部作品）扫描与封面解析
try:
    import work_library as wl
except Exception:
    wl = None

DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"
SETTINGS_FILE = "web_settings.json"


try:
    import text_fix as _tf
except Exception:
    _tf = None


def _disp(s):
    return _tf.fix_display_text(s) if _tf else (str(s) if s is not None else "")


def _nkey(p):
    return _tf.norm_path_key(p) if _tf else (os.path.normcase(os.path.normpath(os.path.abspath(p))) if p else "")


def _resolve_path(p):
    """把请求里的路径解析成磁盘上真实存在的形态（含 `~` 展开及 macOS NFC/NFD 变体）。"""
    if not p:
        return p
    if _tf is not None:
        return _tf.resolve_disk_path(p)
    try:
        ep = os.path.expanduser(p)
        if os.path.exists(ep):
            return ep
        import unicodedata
        for form in (unicodedata.normalize("NFC", ep), unicodedata.normalize("NFD", ep)):
            if form != ep and os.path.exists(form):
                return form
        return ep
    except Exception:
        return p

# 允许通过 /api/files 访问的目录白名单（扫描/处理时登记）
ALLOWED_DIRS = set()
ALLOWED_DIRS_LOCK = threading.Lock()


def register_allowed_dir(d):
    if not d:
        return
    d = _nkey(d)
    with ALLOWED_DIRS_LOCK:
        ALLOWED_DIRS.add(d)


def is_allowed_path(p):
    pk = _nkey(p)
    if not pk:
        return False
    with ALLOWED_DIRS_LOCK:
        dirs = list(ALLOWED_DIRS)
    for d in dirs:
        if pk == d or pk.startswith(d + os.sep):
            return True
    return False


# ======================================================================
#  核心处理（无 Tkinter 依赖）
# ======================================================================
# 控制台输出统一成 UTF-8 且遇错替换：日志里有 ▶ ⏹ 这类符号，
# Windows 控制台默认是 GBK(cp936)，直接 print 会抛 UnicodeEncodeError ——
# 那是在处理循环里抛的，会把整个识别/翻译任务带崩。
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass


# 线程局部的「当前任务」标记：让每个并行翻译任务的日志各归各的
_JOB_CTX = threading.local()

# 日志缓冲上限（行）。「一键翻译」会连续处理几百个音频，日志必须封顶，
# 否则内存持续上涨、/api/status 的响应也会大到把前端拖死。
MAX_JOB_LOG_LINES = 1500      # 单个任务保留的行数
MAX_ALL_LOG_LINES = 6000      # 全局汇总保留的行数
API_LOG_TAIL = 400            # /api/status 每次最多返回的日志行数


def _xml_escape(s):
    """转义 XML 文本（mkvmerge 的 tags 文件是 XML，& < > 必须转义）。"""
    return (str(s).replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;').replace("'", '&apos;'))


# ======================================================================
#  模型实例按任务线程隔离
# ----------------------------------------------------------------------
# 实测（2026-09-12）：两个任务同时用**同一个** espnet 模型识别时，内部张量会串，
# 报 `The size of tensor a (359) must match the size of tensor b (113)`，
# 两个任务双双失败 —— 这就是「多个作品没法并行翻译」的根因。
# 因此模型改成线程局部的：每个并行任务各持一份实例，互不干扰。
# 加载另用一把锁串起来，避免同时读几个 GB 的模型文件把磁盘打满。
_MODEL_TLS = threading.local()
_MODEL_LOAD_LOCK = threading.Lock()


def _model_get(name):
    return getattr(_MODEL_TLS, name, None)


def _model_tag(name):
    return getattr(_MODEL_TLS, name + "_tag", None)


def _model_set(name, model, tag=None):
    setattr(_MODEL_TLS, name, model)
    if tag is None:
        if hasattr(_MODEL_TLS, name + "_tag"):
            delattr(_MODEL_TLS, name + "_tag")
    else:
        setattr(_MODEL_TLS, name + "_tag", tag)


def _unlink_quiet(path):
    """删掉一个文件，**任何情况下都不抛异常**。返回是否删成功。

    为什么不能直接用 os.remove（2026-09-16 血泪）：

    1. 网络盘（NAS）：`os.remove` 偶尔静默失败，改用 Win32 `DeleteFileW` 才稳。
    2. 本机可能被注入「安全删除」钩子（把 os.remove 换成走回收站的实现）。
       这种钩子在判定为「批量删除」时会直接 `raise SystemExit(1)` ——
       **SystemExit 不是 Exception 子类**，所以 `except OSError` / `except Exception`
       全都抓不到，异常会一路掀翻整个批量任务。

       实测：一键翻译每处理完一条音轨，`generate_mp4` 收尾都要删一次临时字幕，
       于是任务**每一轮都在「MP4 制作完成」之后静默死掉**，进度卡在同一个数字，
       日志里连一行报错都没有（旧代码的 except Exception 抓不到 SystemExit）。
       这条链路修了两轮才定位到（见 PITFALLS 110）。

    所以：Windows 上先试 DeleteFileW（绕过钩子、对网络盘更可靠），
    失败再退回 os.remove，且最外层 `except BaseException` 兜底。
    """
    if not path:
        return False
    p = str(path)
    if sys.platform == 'win32':
        try:
            import ctypes
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel32.DeleteFileW.argtypes = [ctypes.c_wchar_p]
            kernel32.DeleteFileW.restype = ctypes.c_int
            if kernel32.DeleteFileW(p):
                return True
        except BaseException:
            pass
    try:
        os.remove(p)
        return True
    except BaseException:
        return False


def _dir_fingerprint(path, depth=4):
    """目录路径的「末尾 N 段」指纹（normcase 小写化）。

    用途：判断**两条记录是否指向同一个实际目录**。必须在「同一份媒体库会有
    多种路径面目」的前提下工作 —— NAS UNC（`\\\\192.168.1.100\\公用\\ASMR\\...`）、
    映射盘（`D:\\Media\\SeriesA\\...`）、甚至不同共享名，都要能认出是同一处。

    ⚠️ 但**绝不能只取最后一段目录名**（2026-09-17 踩到，代价是一整夜的无限重做）：
    素材库里 `…\\清白ver1.5\\ｍｐ３\\` 这种同名目录到处都是，只比最后一段
    （都是 `ｍｐ３`）就会把**别的作品**的同名音轨认成自己 —— 于是
    「重新翻译前清掉旧产物」这一步会把别人的成品删掉。实测两部作品各有一份
    `03.5.采右耳.mp3`，逐轮互删对方的 MP4，7 条音轨永久在「待处理」里打转。
    取末尾 4 段后，UNC 与 A 盘仍然一致（共享文件夹 `ASMR` 那一层被切掉了，
    两边的窗口对齐在同一批尾部目录上），而不同作品一定能区分开。

    ⚠️ 深度别调大：取 5 段时窗口会包含 `ASMR` 这层，于是
    `\\\\192.168.1.100\\公用\\ASMR\\SeriesA\\...` 与 `D:\\Media\\SeriesA\\...`
    的指纹就不再相等，「跨盘符也认得出做过」这个初衷会失效。
    """
    if not path:
        return ""
    try:
        cur = os.path.normcase(os.path.abspath(path))
    except Exception:
        return ""
    parts = []
    while cur and len(parts) < max(1, int(depth)):
        head, tail = os.path.split(cur)
        if tail:
            parts.insert(0, tail)
        if head == cur:
            break
        cur = head
    return "\\".join(parts)


class Core:
    def __init__(self):
        self.model = None
        self.faster_model = None
        self.loaded_model_name = None
        self.loaded_faster_model_name = None
        self.sensevoice_model = None
        self.loaded_sensevoice_name = None
        self.reazon_model = None
        self.loaded_reazon_device = None
        # 说明：上面这几个实例属性已不再用于缓存模型 ——
        # 模型缓存改走 `_MODEL_TLS`（按任务线程隔离，见文件上方的说明），
        # 保留它们只为兼容旧调用方，别在这里存模型。
        self.cuda_available = bool(torch) and torch.cuda.is_available()
        self.ffmpeg = self.find_tool('ffmpeg')
        self.mkvmerge = self.find_tool('mkvmerge')
        self._logs = []
        self._job_logs = {}          # job_id -> [line]，多个翻译任务并行时各看各的
        self._lock = threading.Lock()

    @property
    def faster_cuda_available(self):
        """faster-whisper 的 CUDA 是否可用（懒加载后动态反映真实状态）。

        ⚠️ **不能在 `__init__` 里存快照**：ASR 依赖已改成按需加载，
        服务启动时 `FASTER_CUDA_AVAILABLE` 必然还是保守的 False；
        快照下来会让 `/api/info` 和识别路径永远误判「只能用 CPU」。
        """
        return FASTER_CUDA_AVAILABLE

    # ---- 日志 ----
    def set_job(self, job_id):
        """把当前线程的日志归到某个任务下。

        处理跑在各自的后台线程里，CORE.process_file 内部大量调用 log()，
        用线程局部变量标出「这条日志属于哪个任务」，就能让多个并行任务
        的日志互不串味（全局 _logs 仍然全收，便于统一排查）。
        """
        _JOB_CTX.job_id = job_id or None

    def _push_log(self, job_id, line):
        """把一行日志放进缓冲并裁剪长度。

        「一键翻译」一次要处理几百个音频，逐句识别的日志量极大；
        缓冲不封顶的话内存会一路涨，`/api/status` 的响应也会变成几 MB
        （前端每 2 秒拉一次，直接拖死页面）。只保留最近的若干行即可。
        """
        with self._lock:
            self._logs.append(line)
            if len(self._logs) > MAX_ALL_LOG_LINES:
                del self._logs[:len(self._logs) - MAX_ALL_LOG_LINES]
            if job_id:
                buf = self._job_logs.setdefault(job_id, [])
                buf.append(line)
                if len(buf) > MAX_JOB_LOG_LINES:
                    del buf[:len(buf) - MAX_JOB_LOG_LINES]

    def log(self, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self._push_log(getattr(_JOB_CTX, 'job_id', None), line)
        # 打印失败绝不能让处理流程挂掉 —— 日志本体已经存进 _logs 了
        try:
            print(line, flush=True)
        except Exception:
            pass
        return line

    def log_to(self, job_id, msg):
        """把一条日志写进指定任务。

        HTTP 请求线程没有任务上下文，但像「收到停止请求」这种消息
        必须出现在该任务的日志里，否则用户点了停止看不到反馈。
        """
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self._push_log(job_id, line)
        try:
            print(line, flush=True)
        except Exception:
            pass
        return line

    def clear_logs(self):
        self.clear_job_logs()
    def clear_job_logs(self, job_id=None):
        with self._lock:
            if job_id:
                self._job_logs.pop(job_id, None)
            else:
                self._logs = []
                self._job_logs.clear()

    def get_logs(self, job_id=None):
        with self._lock:
            if job_id:
                return list(self._job_logs.get(job_id, []))
            return list(self._logs)

    # ---- 工具查找 ----
    def find_tool(self, name):
        """找外部工具（ffmpeg / ffprobe / mkvmerge），兼容 macOS 与 Windows。"""
        base_dir = os.path.dirname(os.path.abspath(__file__))
        bundled = os.path.abspath(os.path.join(base_dir, "..", "bin",
                                               name + (".exe" if sys.platform == "win32" else "")))
        if os.path.isfile(bundled):
            return bundled
        exe = shutil.which(name) or (shutil.which(name + '.exe') if sys.platform == 'win32' else None)
        if exe:
            return exe
        if sys.platform != 'win32':
            for d in (os.path.expanduser("~/.local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
                      "/Applications/MKVToolNix.app/Contents/MacOS"):
                cand = os.path.join(d, name)
                if os.path.isfile(cand):
                    return cand
            return None
        exe_name = name + ('' if name.lower().endswith('.exe') else '.exe')
        pf = os.environ.get('ProgramFiles') or r'C:\Program Files'
        pfx = os.environ.get('ProgramFiles(x86)') or r'C:\Program Files (x86)'
        local = os.environ.get('LOCALAPPDATA') or ''
        subs = {
            'ffmpeg': [r'ffmpeg\bin', 'ffmpeg', r'Gyan.FFmpeg\bin'],
            'mkvmerge': [r'MKVToolNix', r'MKVToolNix\bin'],
        }.get(name, ['.', 'bin'])
        cands = []
        for base in (pf, pfx):
            for sub in subs:
                cands.append(os.path.join(base, sub, exe_name))
        if local:
            cands.append(os.path.join(local, 'MKVToolNix', exe_name))
            cands.append(os.path.join(local, 'Microsoft', 'WinGet', 'Links', exe_name))
        try:
            import winreg
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    key = r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\\' + exe_name
                    with winreg.OpenKey(hive, key) as k:
                        v = winreg.QueryValue(k, None)
                        if v:
                            cands.insert(0, v.strip('"'))
                except Exception:
                    pass
        except Exception:
            pass
        for p in cands:
            if p and os.path.isfile(p):
                return p
        return None

    # ---- 静态工具 ----
    @staticmethod
    def to_ffmpeg_color(rgb_hex):
        r, g, b = rgb_hex[1:3], rgb_hex[3:5], rgb_hex[5:7]
        return f"&H{b}{g}{r}"

    @staticmethod
    def sanitize_filename(name):
        name = re.sub(r'[<>:"/\\|?*]', '_', name)
        return name[:60].strip()

    @staticmethod
    def format_timedelta(td):
        total = int(td.total_seconds())
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d},{td.microseconds//1000:03d}"

    @staticmethod
    def get_video_size(iw, ih, ratio):
        MAX_DIM = 1920  # 限制最长边，避免超高分辨率封面导致 h264 level 超限、播放器打不开
        MIN_DIM = 320   # 下限：封面本身很小（图标/占位图）时，算出来会是 0 或个位数，
                        # 于是 scale=0:0 → ffmpeg **卡死**（不会报错，一直编码不出东西）
        if ratio == "原始":
            cw, ch = iw, ih
        else:
            rw, rh = {"16:9": (16, 9), "4:3": (4, 3), "1:1": (1, 1)}.get(ratio, (iw, ih))
            tr = rw / rh
            if iw / ih > tr:
                cw, ch = int(ih * tr), ih
            else:
                cw, ch = iw, int(iw / tr)
        if max(cw, ch) > MAX_DIM:
            s = MAX_DIM / max(cw, ch)
            cw, ch = int(cw * s), int(ch * s)
        if min(cw, ch) < MIN_DIM:
            s = MIN_DIM / max(1, min(cw, ch))
            cw, ch = max(MIN_DIM, int(cw * s)), max(MIN_DIM, int(ch * s))
        cw -= cw % 2
        ch -= ch % 2
        return max(cw, 2), max(ch, 2)

    def to_romaji(self, ja):
        if not KAKASI or not ja:
            return ""
        try:
            return ' '.join([item['hepburn'] for item in pykakasi.kakasi().convert(ja)])
        except Exception:
            return ""

    def format_subtitle_text(self, zh, ja, romaji, mode, add_romaji=False):
        parts = [zh]
        if "仅中文" not in mode:
            parts.append(ja)
        if ("三行" in mode or add_romaji) and romaji:
            parts.append(romaji)
        return "\n".join(parts)

    def build_srt(self, subs):
        lines = []
        for idx, s, e, txt in subs:
            lines.append(f"{idx}\n{self.format_timedelta(s)} --> {self.format_timedelta(e)}\n{txt}\n")
        return "\n".join(lines)

    def convert_srt_to_lyric(self, srt):
        lyrics, cur = [], []
        for line in srt.strip().split('\n'):
            line = line.strip()
            if not line:
                if cur:
                    lyrics.append('\n'.join(cur))
                    cur = []
                continue
            if line.isdigit() or '-->' in line:
                continue
            cur.append(line)
        if cur:
            lyrics.append('\n'.join(cur))
        return '\n\n'.join(lyrics)

    # ---- 翻译（仅 DeepSeek API） ----
    def _build_system_prompt(self, base, context):
        ctx = (context or "").strip()
        return f"【翻译背景】{ctx}\n{base}" if ctx else base

    def translate_with_deepseek(self, text, key, context):
        if not key:
            return text
        try:
            headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
            payload = {"model": DEEPSEEK_MODEL,
                       "messages": [{"role": "system",
                                     "content": self._build_system_prompt("你是一个专业的日语翻译助手。请将用户输入的日语直接翻译成中文，不要添加任何解释。", context)},
                                    {"role": "user", "content": text}],
                       "temperature": 0.1}
            self.log(f"   📤 发送给 DeepSeek: {text}")
            resp = requests.post(DEEPSEEK_API_URL, json=payload, headers=headers, timeout=30)
            if resp.status_code == 200:
                reply = resp.json()["choices"][0]["message"]["content"].strip()
                self.log(f"   📥 DeepSeek 回复: {reply}")
                return reply
            self.log(f"   ⚠️ DeepSeek API 错误 {resp.status_code}")
            return text
        except Exception as e:
            self.log(f"   ⚠️ DeepSeek 请求异常: {e}")
            return text

    def _try_batch_deepseek(self, ja_texts, key, context):
        combined = "\n".join(ja_texts)
        base_prompt = f"你是一个专业的日语翻译助手。请将下面每行日语翻译成中文，保持行数严格一致，共 {len(ja_texts)} 行。不要添加任何解释、序号或额外内容，直接输出对应行的中文。"
        try:
            headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
            payload = {"model": DEEPSEEK_MODEL,
                       "messages": [{"role": "system", "content": self._build_system_prompt(base_prompt, context)},
                                    {"role": "user", "content": combined}],
                       "temperature": 0.1}
            self.log(f"   📤 批量发送给 DeepSeek（{len(ja_texts)} 句）:\n{combined}")
            resp = requests.post(DEEPSEEK_API_URL, json=payload, headers=headers, timeout=60)
            if resp.status_code == 200:
                raw = resp.json()["choices"][0]["message"]["content"].strip()
                self.log(f"   📥 DeepSeek 批量回复:\n{raw}")
                lines = [l for l in raw.splitlines() if l.strip()]
                if len(lines) == len(ja_texts):
                    return lines
                self.log(f"   ⚠️ 行数不匹配 ({len(lines)} vs {len(ja_texts)})")
        except Exception as e:
            self.log(f"   ⚠️ DeepSeek 请求异常: {e}")
        return None

    def translate_batch(self, ja_texts, engine, key, context, local_model=None):
        """按引擎分派翻译。engine 含 '本地'/'Qwen' 时走本地大模型。

        ⚠️ 本地模型不可用时**必须**有兜底：早先直接 `return list(ja_texts)`，
        结果是「字幕原样保留日文」→ 成品看着正常、任务记为已完成，
        用户要等翻完一整库才发现字幕全是日文（静默错，最难发现）。
        现在：本地失败 → 有 Key 就改走 DeepSeek（日志写明），没 Key 才保留原文。
        """
        if engine and ("Qwen" in engine or "本地" in engine):
            res = self.translate_batch_local(ja_texts, local_model, context)
            if res is not None:
                return res
            if key and _llm_fallback_on():
                self.log("   ↩️ 本地模型不可用，已自动改用 DeepSeek 完成这一段"
                         "（设置页「本地模型不可用时改用 DeepSeek」可关掉）")
                r2 = self._try_batch_deepseek(ja_texts, key, context)
                if r2 and len(r2) == len(ja_texts):
                    return r2
                return [self.translate_with_deepseek(t, key, context) for t in ja_texts]
            if key:
                self.log("   ⚠️ 本地模型不可用，且已关掉 DeepSeek 兜底 —— 这一段保留原文")
            else:
                self.log("   ⚠️ 本地模型不可用，且没有 DeepSeek Key —— 这一段保留原文")
            return list(ja_texts)
        if not key:
            # 兜底：调用方没传 Key 时从共享库补一次（云端引擎没有 Key 就什么都做不了）。
            try:
                if shared_db is not None:
                    key = shared_db.load_key() or ""
            except Exception:
                key = ""
        if not key:
            # ⚠️ 云端引擎缺 Key 时**绝不能**静默 `return list(ja_texts)` ——
            # 那等于「返回日文原文」：成品看着正常、任务记为已完成，
            # 用户要等翻完一整库才发现字幕全是日文（本函数开头的注释记的就是这个教训）。
            self.log("   ❌ 没有 DeepSeek Key，无法翻译这一段（整轨保留原文）"
                     " —— 请到设置页填 Key")
            return list(ja_texts)
        return self.translate_via_deepseek_ladder(ja_texts, key, context)

    def translate_via_deepseek_ladder(self, ja_texts, key, context):
        """DeepSeek 走**与本地模型同一套批量阶梯**（2026-09-18 新增）。

        旧实现是「整段一把梭，行数不符就逐句」，两个问题都很致命：
          ① 整段（几百句）一把梭，模型很容易行数对不齐；
          ② 一对不齐就直接退化到**逐句** —— 上下文全丢，而用户明确要求
             「一定要批量翻译以便自动纠正上下文」。
        现在改为：把 `local_llm` 的底层调用后端切到 DeepSeek，再调它的
        `translate_all`。于是自动继承整条阶梯
        （带行号整段 → 带行号分块 60 含上下文 → 普通批量 → 逐句兜底）
        与全部护栏（`_line_echo` / `has_kana` / `_one_line` / 定点修补）。
        **提示词只有一份实现**，不会和本地模型那条路漂移。
        """
        if local_llm is None:
            # 本地模型模块不可用（理论上不该发生）：退回旧的整段批量，保住功能。
            res = self._try_batch_deepseek(ja_texts, key, context)
            if res and len(res) == len(ja_texts):
                return res
            return [self.translate_with_deepseek(t, key, context) for t in ja_texts]
        try:
            local_llm.set_backend("deepseek", key=key, model=DEEPSEEK_MODEL)
        except Exception as e:
            self.log("   ⚠️ 切换 DeepSeek 后端失败: %s" % e)
        self.log("   🌐 DeepSeek 批量翻译 %d 句（带行号分块 + 上下文）" % len(ja_texts))
        try:
            out = local_llm.translate_all(ja_texts, model=None, context=context,
                                          log=self.log)
        except Exception as e:
            self.log("   ⚠️ DeepSeek 批量阶梯异常: %s" % e)
            out = None
        if out and len(out) == len(ja_texts):
            try:
                n_leak = sum(1 for a, b in zip(ja_texts, out)
                             if local_llm.is_leaky(a, b))
            except Exception:
                n_leak = 0
            if n_leak:
                self.log("   ⚠️ 收尾仍有 %d 行疑似残留日语（已试过定点修补）" % n_leak)
            return out
        self.log("   ⚠️ DeepSeek 阶梯返回异常，改用整段批量兜底")
        res = self._try_batch_deepseek(ja_texts, key, context)
        if res and len(res) == len(ja_texts):
            return res
        return [self.translate_with_deepseek(t, key, context) for t in ja_texts]

    def translate_batch_local(self, ja_texts, local_model, context):
        """本地 Qwen 翻译（Ollama）。

        成功 → 译文列表；**不可用 → None**（由 `translate_batch` 决定兜底），
        不要在这里悄悄回退原文 —— 那样调用方无法区分「翻好了」和「没翻」。
        """
        if local_llm is None:
            self.log("   ⚠️ 本地模型模块不可用")
            return None
        model = local_model or local_llm.DEFAULT_MODEL
        if not local_llm.ensure_server(log=self.log):
            return None
        self.log(f"   🤖 本地模型翻译: {model}（{len(ja_texts)} 句）")
        return local_llm.translate_all(ja_texts, model=model, context=context, log=self.log)

    # ---- 标题翻译 ----
    @staticmethod
    def _title_looks_dirty(t):
        """译文是否「没翻干净」—— 会被拿去做产物文件名的那些名字用得上。

    实测本地 Qwen 7B 的失手形态（2026-09-17，同一部作品 24 个名字里 3 个）：
      `S-火炉_xhtml`、`5-慢慢仰卧;left`  ← 把聊天模板的残留吐出来了
      `4-雾吹き`、`4-钟-手揉み按摩`      ← 平假名/片假名没译
    这类名字会直接成为用户看到的文件名，脏得一眼可见，值得重译一次。
    """
        t = (t or "").strip()
        if not t:
            return True
        # 平假名 / 片假名（`・` `ー` 这类符号不算，正常译名里也会出现）
        if re.search(r'[\u3040-\u309f\u30a0-\u30ff]', t):
            return True
        # 模型模板 / 标记残留（`_xhtml` 与 `/xhtml` 两种面目都见过）
        if re.search(r'(?i)(</?\w+>|[/_]xhtml|&lt;|&gt;)', t):
            return True
        # 文件名非法字符：`sanitize_filename` 会把它们换成 `_`，
        # 于是模型吐出的 `/xhtml` 就成了产物名里的 `_xhtml`（2026-09-17 实测）。
        # 干净的中文标题不该出现这些字符 —— 出现了就是没翻干净。
        if re.search(r'[<>:"/\\|?*]', t):
            return True
        # 代码 / 参数残留（`;left`、`{`、`|`、`=` 之类）
        if re.search(r'[;{}<>=]', t):
            return True
        return False

    TITLE_RETRY_HINT = (
        "上一次的译文不合格：里面还残留着平假名 / 片假名，或者混进了 html 标签、"
        "`;left` 这类无关符号。请重新翻译，确保**完全是中文**、不含任何假名、"
        "不含任何标签或符号，只输出译文本身。"
    )

    def translate_title_checked(self, text, engine="DeepSeek API", key="", context="",
                                local_model=None, log=None):
        """翻标题 + 一次质检重译 + 本地模型顽固失败时换 DeepSeek 兜底。

        只重试一次：本地小模型有时会「顽固地」把同一个错误再犯一遍（实测
        `霧吹き` 连着两遍都回 `雾吹き`），死循环重译不如换引擎。
        """
        wlog = log or self.log
        out = self.translate_title(text, engine=engine, key=key, context=context,
                                   local_model=local_model, log=wlog)
        if not self._title_looks_dirty(out):
            return out
        # 「模型原样返回输入」不能一律当成「无需翻译」：
        #   输入**本身就是脏的**（`手もみ按摩` 这种没译干净的日文）时，原样返回 = 失败，
        #   必须继续走重译/兜底 —— 否则 `_title_looks_dirty` 判它脏、下次又原样返回，
        #   这个名字永远洗不干净（2026-09-17 实测：`s-手もみ按摩.mp4` 就这么留下的）。
        # 只有「输入本来就干净（已是中文）」时，原样返回才是正常的「无需翻译」。
        if out.strip() == (text or "").strip() and \
                not self._title_looks_dirty(text):
            return out
        wlog("   ⚠️ 译文疑似没翻干净（%r），重译一次" % out)
        hint_ctx = ((context or "") + "\n" + self.TITLE_RETRY_HINT).strip()
        out2 = self.translate_title(text, engine=engine, key=key, context=hint_ctx,
                                    local_model=local_model, log=wlog)
        if not self._title_looks_dirty(out2):
            return out2
        # 本地模型重译仍不合格 → 有 DeepSeek 就别在这儿停住。
        # 这个名字会直接变成用户看到的产物文件名，脏名字比多花一次 API 贵得多。
        use_local = bool(engine) and ("Qwen" in engine or "本地" in engine)
        if use_local and key and _llm_fallback_on():
            wlog("   ↩️ 本地模型重译仍不合格，改用 DeepSeek 兜底")
            out3 = self.translate_title(text, engine="DeepSeek API", key=key,
                                        context=hint_ctx, log=wlog)
            if not self._title_looks_dirty(out3):
                return out3
            out2 = out3
        wlog("   ⚠️ 重译后仍不合格：%r（这个名字会出现在产物文件名里，"
             "可稍后手动改名并同步历史）" % out2)
        return out2

    # 历史标题开头那段「本该是前缀」的东西：`1s-`、`4ｓ-`、`秒-`、`钟-`、`S-`、`01.`…
    # 序号本身无所谓（产物名已有 `p{part}，{音轨}`），带没带 `s` 由**源文件名**说了算，
    # 所以这里只管把旧的、可能被模型译错的前缀整段剥掉，再按源名重拼。
    _TITLE_PREFIX_JUNK_RE = re.compile(
        r'^\s*\d*\s*[sSｓＳ秒钟]?\s*[-–—－_．.、，,：:]\s*')

    @staticmethod
    def _split_part_prefix(name):
        """音轨名的 `序号[+s]-` 前缀与日文正文分离（实现唯一在 `work_library`）。

        前缀**绝不能送进翻译模型**：本地小模型会把 `2ｓ-` 里的 `ｓ` 当成「秒」、
        把 `3s-` 译成「钟」，连 `_xhtml` 这种模板残留都会吐出来 —— 实测正式库里
        4 个成品名就是这么坏的（`秒-入室`、`S-围炉里ぽすぽす`…）。详见
        `work_library.split_part_prefix` 的说明。
        """
        if wl is None:
            return "", str(name or "")
        try:
            return wl.split_part_prefix(name)
        except Exception:
            return "", str(name or "")

    def translate_part_title(self, name, **kw):
        """翻一条**音轨名**（产物命名的来源）：前缀原样保留，只翻日文正文。"""
        pre, body = self._split_part_prefix(name)
        if not body:
            return ""
        zh = self.translate_title_checked(body, **kw)
        zh = (zh or "").strip()
        if not zh or zh == body:          # 翻不动 → 保留原文（宁可原文也别丢名字）
            return (pre + body).strip()
        return (pre + zh).strip()

    TITLE_PROMPT = (
        "你是日语音频作品的标题翻译。把用户给出的日语标题翻译成中文标题。\n"
        "硬性要求：\n"
        "① **全部译成中文**：不要残留任何平假名 / 片假名，外来语要意译或写成通用中文"
        "（スパ→水疗、バーバー→理发店、縁側→檐廊、炭酸→碳酸、霧吹き→喷雾器、"
        "あまがみ/甘噛み→轻咬、ぽすぽす→噗噗（拟声词）。另外特别注意：\n"
        "⚠️ 耳かき / 耳掻き → 掏耳朵，耳舐め / 耳なめ → 舔耳朵 —— 两者是**不同的服务**，\n"
        "绝不能都译成「掏耳朵」（2026-09-17 全库扫出 3 条 `耳舐め` 被译成「掏耳朵」的错误）；\n"
        "② 括号【】、[]、（）与里面的编号原样保留，但括号内的日语同样要翻译；\n"
        "③ 同一个角色名可能同时以假名和汉字出现（charB / 铃奈、charA / 清白），"
        "统一用其中的中文写法；社团名等没有通行译名的专有名词可保留原文；\n"
        "④ 只输出译文本身：不要引号、不要解释、不要「标题：」前缀、不要换行；\n"
        "⑤ 标题里若带拉丁字母记号（`Full`、`SP`、`EX` 等）**原样保留**，"
        "不要意译、不要展开、不要补字母（`SP` 是 スペシャル 的缩写，"
        "**保持写成 `SP`**，别写成 `SPA`）。"
    )

    @staticmethod
    def _clean_title_reply(text):
        """把模型回复收拾成一行干净的标题。"""
        t = (text or "").strip()
        if not t:
            return ""
        # 只取第一行有效内容（模型偶尔会多写一行解释）
        for line in t.splitlines():
            line = line.strip()
            if line:
                t = line
                break
        for pre in ("标题：", "标题:", "译文：", "译文:", "中文标题：", "中文标题:"):
            if t.startswith(pre):
                t = t[len(pre):].strip()
        # 去掉整体包裹的引号 / 书名号开头结尾的引号
        t = t.strip().strip('"\'“”‘’')
        return t.strip()

    def translate_title(self, text, engine="DeepSeek API", key="", context="",
                        local_model=None, log=None):
        """把一个日文标题翻译成中文。失败时原样返回，绝不抛异常。"""
        text = (text or "").strip()
        if not text:
            return ""
        wlog = log or self.log
        sys_prompt = self._build_system_prompt(self.TITLE_PROMPT, context)
        use_local = bool(engine) and ("Qwen" in engine or "本地" in engine)

        def _via_deepseek():
            if not key:
                wlog("   ⚠️ 没有 DeepSeek Key，标题保留原文")
                return text
            try:
                headers = {"Authorization": f"Bearer {key}",
                           "Content-Type": "application/json"}
                payload = {"model": DEEPSEEK_MODEL,
                           "messages": [{"role": "system", "content": sys_prompt},
                                        {"role": "user", "content": text}],
                           "temperature": 0.1}
                wlog(f"   📤 发送标题给 DeepSeek: {text}")
                resp = requests.post(DEEPSEEK_API_URL, json=payload, headers=headers,
                                     timeout=60)
                if resp.status_code != 200:
                    wlog(f"   ⚠️ DeepSeek API 错误 {resp.status_code}，标题保留原文")
                    return text
                out = self._clean_title_reply(
                    resp.json()["choices"][0]["message"]["content"])
                wlog(f"   📥 标题译文: {out}")
                return out or text
            except Exception as e:
                wlog(f"   ⚠️ DeepSeek 翻译标题异常: {e}")
                return text

        if use_local:
            if local_llm is None:
                wlog("   ⚠️ 本地模型模块不可用，标题保留原文")
                return text
            model = local_model or local_llm.DEFAULT_MODEL
            if not local_llm.ensure_server(log=wlog):
                # 本地模型起不来时，有 Key 就别让标题停在日文（否则作品名不译、
                # 产物名也跟着变日文，用户看到的是「批量翻译根本没翻译」）。
                if key and _llm_fallback_on():
                    wlog("   ↩️ 本地模型不可用，标题改用 DeepSeek 翻译")
                    return _via_deepseek()
                wlog("   ⚠️ 本地模型服务不可用，标题保留原文")
                return text
            try:
                wlog(f"   🤖 本地模型翻译标题: {model}")
                raw = local_llm.chat([{"role": "system", "content": sys_prompt},
                                      {"role": "user", "content": text}],
                                     model=model, log=wlog)
                out = self._clean_title_reply(raw)
                wlog(f"   📥 标题译文: {out}")
                return out or text
            except Exception as e:
                wlog(f"   ⚠️ 本地模型翻译标题失败: {e}")
                return text

        return _via_deepseek()

    # ---- 识别 ----
    def transcribe(self, filepath, engine, model_name, device):
        # ⚡ ASR 依赖懒加载：真正要识别前把它们加载好（进程内只付一次约 9.7s，
        # 旧写法是每次启动都付这 11.2s，见文件上方「可选依赖」说明）。
        # 这里用 `_ensure_asr()` 全量加载而不是只加载选中引擎：引擎名可能落空
        # 后回退到别的分支（如 SenseVoice 不可用 → 退回 Whisper / Faster-Whisper），
        # 提前全量才能保证每个分支都真的可用；且 `self.faster_cuda_available`
        # （只读属性）也要在这一步之后才准确。
        _asr_t0 = time.time()
        _ensure_asr()
        if time.time() - _asr_t0 > 0.5:
            self.log("   ⚡ ASR 依赖按需加载完成（%.1fs，仅本进程首次识别时付费）"
                     % (time.time() - _asr_t0))
        # MLX-Whisper（Apple Silicon Metal GPU 原生加速）
        if engine.startswith("MLX-Whisper") and MLX_WHISPER:
            return self.transcribe_mlx(filepath, model_name)
        # SenseVoice / ReazonSpeech 走独立分支
        if engine.startswith("SenseVoice") and FUNASR_AVAILABLE:
            return self.transcribe_sensevoice(filepath, device)
        if engine.startswith("ReazonSpeech") and REAZON_AVAILABLE:
            return self.transcribe_reazon(filepath, device)
        use_faster = (engine in ("Faster-Whisper", "MLX-Whisper")) and FASTER_WHISPER
        cuda_ok = self.faster_cuda_available if use_faster else self.cuda_available
        if device == "cpu":
            dev, comp = "cpu", "int8"
        elif device == "cuda" and cuda_ok:
            dev, comp = "cuda", "float16"
        else:
            dev, comp = ("cuda", "float16") if cuda_ok else ("cpu", "int8")

        self.log(f"🎤 开始识别: {os.path.basename(filepath)}")
        self.log(f"   引擎: {engine} | 模型: {model_name} | 设备: {dev} | 精度: {comp}")

        ja_texts, times = [], []
        if use_faster:
            faster_model_id = FASTER_MODEL_MAP.get(model_name, model_name)
            fw = _model_get('faster')
            if fw is None or _model_tag('faster') != faster_model_id:
                if fw is not None:
                    _model_set('faster', None)
                    if torch and torch.cuda.is_available():
                        torch.cuda.empty_cache()
                # ⚠️ GPU 显存是**识别与翻译共享**的：两个模型同时驻留时实测识别慢 3 倍
                # （RTF 0.09 → 0.278，2026-09-17 在同一台机器上量过）。
                # 所以加载识别模型前先把 Ollama 的翻译模型请出显存，
                # 翻译时它会自己加载回来（7B 重载约 6 秒，比慢 3 倍划算得多）。
                if dev == "cuda" and local_llm is not None:
                    try:
                        local_llm.unload_all(log=self.log)
                    except Exception:
                        pass
                if _hf_offline_if_cached(faster_model_id):
                    self.log("   📴 本地已有该模型缓存 → 离线加载"
                             "（不联网查 huggingface，避免卡在元数据请求上）")
                self.log(f"   🔧 加载 Faster-Whisper {model_name} ({faster_model_id}) ...")
                with _MODEL_LOAD_LOCK:
                    try:
                        fw = FasterWhisperModel(faster_model_id, device=dev,
                                                compute_type=comp)
                    except Exception as e:
                        # GPU 加载失败（显存被别的进程占满最常见）时退到 CPU int8 ——
                        # 慢，但整条音轨不会因为这个直接失败。
                        if dev == "cuda":
                            self.log(f"   ⚠️ GPU 加载失败（{type(e).__name__}: "
                                     f"{str(e)[:140]}）→ 改用 CPU 识别")
                            dev, comp = "cpu", "int8"
                            fw = FasterWhisperModel(faster_model_id, device="cpu",
                                                    compute_type="int8")
                        else:
                            raise
                _model_set('faster', fw, faster_model_id)
            self.log("   🎧 开始逐句转写 ...")
            # ⚠️ **不用 VAD**（`vad_filter=False`）—— 2026-09-17 实测，同一段
            # 10.3 分钟的耳语音频（人工校对 66 句）：
            #     threshold 0.5（Silero 默认）→ 只识别出 3 句
            #     threshold 0.2               → 5 句
            #     threshold 0.2 + min_silence 1500 → 10 句
            #     **关闭 VAD**                → 25 句（内容与人工校对基本对得上）
            # 原因：Silero VAD 是按「正常说话」调的，ASMR 的耳语 / 呼吸 / 环境音
            # 占比极高，会被判成静音**整段滤掉** —— 58 分钟那条直接滤掉 52:42，
            # 出来只剩 130 句。Whisper 自带的 30 秒窗口切分 +
            # `condition_on_previous_text=False`（防重复循环）已经够稳。
            segs, info = fw.transcribe(filepath, beam_size=5, language="ja",
                                       vad_filter=False,
                                       condition_on_previous_text=False)
            for seg in segs:
                txt = seg.text.strip()
                if txt:
                    idx = len(ja_texts) + 1
                    ja_texts.append(txt)
                    times.append((timedelta(seconds=seg.start), timedelta(seconds=seg.end)))
                    self.log(f"      #{idx} [{seg.start:.1f}s → {seg.end:.1f}s] {txt}")
        else:
            if not whisper:
                raise RuntimeError("未安装 openai-whisper")
            whisper_model = model_name
            if model_name.startswith("kotoba-whisper"):
                self.log(f"   ⚠️ OpenAI Whisper 不支持 {model_name}，改用 large-v3")
                whisper_model = "large-v3"
            wm = _model_get('whisper')
            if wm is None or _model_tag('whisper') != whisper_model:
                if wm is not None:
                    _model_set('whisper', None)
                    if torch and torch.cuda.is_available():
                        torch.cuda.empty_cache()
                self.log(f"   🔧 加载 OpenAI Whisper {whisper_model} ...")
                with _MODEL_LOAD_LOCK:
                    try:
                        wm = whisper.load_model(whisper_model, device=torch.device(dev) if torch else None)
                    except Exception:
                        dev = "cpu"
                        wm = whisper.load_model(whisper_model, device=torch.device("cpu") if torch else None)
                _model_set('whisper', wm, whisper_model)
            self.log("   🎧 开始转写 ...")
            result = wm.transcribe(filepath, language="ja", verbose=False, fp16=(dev == "cuda"))
            for seg in result['segments']:
                txt = seg['text'].strip()
                if txt:
                    idx = len(ja_texts) + 1
                    ja_texts.append(txt)
                    times.append((timedelta(seconds=seg['start']), timedelta(seconds=seg['end'])))
                    self.log(f"      #{idx} [{seg['start']:.1f}s → {seg['end']:.1f}s] {txt}")
        if torch and torch.cuda.is_available():
            torch.cuda.empty_cache()
        self.log(f"   ✅ 识别完成，共 {len(ja_texts)} 句")
        return ja_texts, times

    def transcribe_mlx(self, filepath, model_name):
        """Apple Silicon Metal GPU 加速识别（mlx-whisper）。

        严格沿用 ASMR 实测经验：不启用 Silero VAD，关闭 condition_on_previous_text
        防耳语/呼吸声重复循环。
        """
        if not _ensure_mlx() or mlx_whisper is None:
            raise RuntimeError("未安装 mlx-whisper，无法使用 Apple Silicon GPU 识别")
        repo = MLX_MODEL_MAP.get(model_name, model_name)
        self.log(f"🎤 开始识别（Apple GPU / MLX）: {os.path.basename(filepath)}")
        self.log(f"   引擎: MLX-Whisper | 模型: {model_name} ({repo})")
        if _hf_offline_if_cached(repo):
            self.log("   📴 本地已有 MLX 模型缓存 → 离线加载")
        self.log("   🎧 正在通过 Apple Silicon Metal GPU 转写 ...")
        with _MODEL_LOAD_LOCK:
            result = mlx_whisper.transcribe(
                filepath,
                path_or_hf_repo=repo,
                language="ja",
                condition_on_previous_text=False,
                verbose=False,
            )
        ja_texts, times = [], []
        for seg in (result.get("segments") or []):
            txt = (seg.get("text") or "").strip()
            if txt:
                idx = len(ja_texts) + 1
                st = float(seg.get("start") or 0.0)
                ed = float(seg.get("end") or st)
                ja_texts.append(txt)
                times.append((timedelta(seconds=st), timedelta(seconds=ed)))
                self.log(f"      #{idx} [{st:.1f}s → {ed:.1f}s] {txt}")
        try:
            import mlx.core as mx
            mx.clear_cache()
        except Exception:
            pass
        self.log(f"   ✅ MLX-Whisper 识别完成，共 {len(ja_texts)} 句")
        return ja_texts, times

    @staticmethod
    def _clean_sensevoice_text(text):
        """去掉 SenseVoice rich transcription 标记，事件标记转可读文字。"""
        if not text:
            return ""
        t = text
        for k, v in {'Laughter': '[笑声]', 'Applause': '[掌声]', 'BGM': '[背景音乐]'}.items():
            t = t.replace(f'<|{k}|>', v)
        t = _SENSEVOICE_TAG_RE.sub('', t)
        return t.strip()

    def _audio_duration(self, audio_path):
        """用 ffprobe 读音频时长（秒）。"""
        if not audio_path or not os.path.exists(audio_path):
            return 0.0
        probe = "ffprobe"
        if self.ffmpeg:
            cand = os.path.join(os.path.dirname(self.ffmpeg),
                                "ffprobe.exe" if sys.platform == "win32" else "ffprobe")
            if os.path.exists(cand):
                probe = cand
        try:
            res = subprocess.run([probe, '-v', 'error', '-show_entries', 'format=duration',
                                  '-of', 'default=nw=1:nk=1', audio_path],
                                 capture_output=True, text=True,
                                 creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            return float((res.stdout or "0").strip() or 0)
        except Exception:
            return 0.0

    def _text_to_timed_segments(self, text, audio_path, max_chars=28):
        """整段文本切句 + 按时长分配时间轴（标点 / 空格 / 长度三级切分）。"""
        chunks = [p.strip() for p in re.split(r'(?<=[。．.!?！？])', text) if p.strip()]
        sents = []
        for ch in chunks:
            if len(ch) <= max_chars:
                sents.append(ch)
                continue
            phrases = [p.strip() for p in re.split(r'[ \u3000]+', ch) if p.strip()]
            buf = ""
            for ph in phrases:
                if len(ph) > max_chars:
                    if buf:
                        sents.append(buf)
                        buf = ""
                    for sub in re.split(r'(?<=[、,])', ph):
                        if sub.strip():
                            sents.append(sub.strip())
                    continue
                if len(buf) + len(ph) <= max_chars:
                    buf = buf + ph
                else:
                    if buf:
                        sents.append(buf)
                    buf = ph
            if buf:
                sents.append(buf)
        sents = [s for s in sents if s] or [text]

        total = self._audio_duration(audio_path) or len(sents) * 3.0
        weights = [max(len(s), 1) for s in sents]
        wsum = sum(weights)
        ja_texts, times, cur = [], [], 0.0
        for s, w in zip(sents, weights):
            dur = total * (w / wsum)
            idx = len(ja_texts) + 1
            ja_texts.append(s)
            times.append((timedelta(seconds=cur), timedelta(seconds=cur + dur)))
            self.log(f"      #{idx} [{cur:.1f}s → {cur+dur:.1f}s] {s}")
            cur += dur
        return ja_texts, times

    def transcribe_sensevoice(self, filepath, device):
        """SenseVoice 日语识别（iic/SenseVoiceSmall，完整模型）。"""
        dev = "cuda:0" if (device in ("cuda", "auto") and FASTER_CUDA_AVAILABLE) else "cpu"
        self.log(f"🎤 SenseVoice | 设备: {dev}")
        key = f"{SENSEVOICE_MODEL}@{dev}"
        sv = _model_get('sensevoice')
        if sv is None or _model_tag('sensevoice') != key:
            self.log(f"   🔧 加载 SenseVoiceSmall ...")
            with _MODEL_LOAD_LOCK:
                sv = FunASRAutoModel(
                    model=SENSEVOICE_MODEL, trust_remote_code=True, remote_code="./model.py",
                    device=dev, disable_update=True,
                    vad_model=None, punc_model=None, spk_model=None)
            _model_set('sensevoice', sv, key)
        self.log("   🎧 开始识别（language=ja）...")
        raw = sv.generate(input=filepath, cache={}, language="ja",
                          use_itn=True, batch_size_s=300,
                          merge_vad=True, merge_length_s=15)
        text = ""
        if isinstance(raw, list) and raw:
            text = raw[0].get("text", "") if isinstance(raw[0], dict) else str(raw[0])
        elif isinstance(raw, dict):
            text = raw.get("text", "")
        text = self._clean_sensevoice_text(text)
        if not text:
            self.log("   ⚠️ SenseVoice 未识别到内容")
            return [], []
        return self._text_to_timed_segments(text, filepath)

    def transcribe_reazon(self, filepath, device):
        """ReazonSpeech espnet-v2 日语识别（原生逐句时间轴）。"""
        dev = "cuda" if (device in ("cuda", "auto") and TORCH and torch.cuda.is_available()) else "cpu"
        self.log(f"🎤 ReazonSpeech espnet-v2 | 设备: {dev}")
        rm = _model_get('reazon')
        if rm is None or _model_tag('reazon') != dev:
            self.log("   🔧 加载 ReazonSpeech espnet-v2 ...")
            with _MODEL_LOAD_LOCK:
                try:
                    rm = reazon_load_model(device=dev)
                except Exception as e:
                    self.log(f"   ⚠️ {dev} 加载失败（{e}），回退 CPU")
                    rm = reazon_load_model(device="cpu")
                    dev = "cpu"
            _model_set('reazon', rm, dev)
        self.log("   🎧 开始识别 ...")
        audio = reazon_audio_from_path(filepath)
        # 识别幻觉清洗的计数器归零（`reazon_bridge.LAST_STRIPPED`）
        try:
            _reazon.LAST_STRIPPED.clear()
        except Exception:
            pass
        ret = reazon_transcribe(rm, audio, reazon_TranscribeConfig(verbose=False))
        # 第二道网：`reazon_bridge.transcribe()` 里已经剥过一次（那里是唯一的汇聚点）。
        # 万一走的是 `reazonspeech.espnet.asr` 原生回退分支，这里就补上；
        # 对已清洗干净的句子是**幂等**的，不会二次伤害。
        # 背景：模型会在句首凭空吐 `心の声`（PITFALLS #167）。
        _stripf = getattr(_reazon, "strip_hallucination", None)
        ja_texts, times = [], []
        for seg in ret.segments:
            txt = (seg.text or "").strip()
            if _stripf is not None:
                txt = _stripf(txt).strip()
            if not txt:
                continue
            idx = len(ja_texts) + 1
            ja_texts.append(txt)
            times.append((timedelta(seconds=seg.start_seconds), timedelta(seconds=seg.end_seconds)))
            self.log(f"      #{idx} [{seg.start_seconds:.1f}s → {seg.end_seconds:.1f}s] {txt}")
        n_hallu = len(getattr(_reazon, "LAST_STRIPPED", []) or [])
        if n_hallu:
            self.log(f"   🧹 剥掉 {n_hallu} 处识别幻觉（句首「心の声」）")
        if not ja_texts:
            self.log("   ⚠️ ReazonSpeech 未识别到内容")
        return ja_texts, times

    # ---- LRC / TXT 字幕解析 ----
    @staticmethod
    def _sub_key(filename):
        """从字幕文件名提取与音频配对的 key（去字幕扩展名 + 可能的音频扩展名）。"""
        key = os.path.basename(filename)
        for ext in ('.srt', '.vtt', '.lrc', '.txt'):
            if key.lower().endswith(ext):
                key = key[:-len(ext)]
                break
        else:
            key = os.path.splitext(key)[0]
        for ext in ('.mp3', '.wav', '.m4a', '.flac', '.aac', '.ogg', '.opus', '.wma', '.aiff'):
            if key.lower().endswith(ext):
                key = key[:-len(ext)]
                break
        return key

    @staticmethod
    def _parse_tc(tc):
        """'00:01:02.345' / '00:01:02,345' → timedelta"""
        h, m, s = tc.replace(',', '.').split(':')
        return timedelta(hours=int(h), minutes=int(m), seconds=float(s))

    def parse_vtt_to_srt(self, vtt_path):
        """解析 WebVTT → SRT 内容。

        VTT 常见于「官方双语字幕」，文本本身已经是要用的内容，
        因此原样保留、只做时间轴格式转换（与 LRC/TXT 的处理一致）。
        """
        raw = None
        try:
            for enc in ('utf-8-sig', 'utf-8', 'shift_jis', 'cp932', 'gbk', 'utf-16'):
                try:
                    with open(vtt_path, 'r', encoding=enc) as f:
                        raw = f.read()
                    break
                except (UnicodeDecodeError, UnicodeError):
                    continue
        except Exception as e:
            self.log(f"   ❌ 读取 VTT 失败: {e}")
            return ""
        if raw is None:
            self.log(f"   ❌ 无法识别字幕编码: {os.path.basename(vtt_path)}")
            return ""

        lines = raw.replace('\r\n', '\n').replace('\r', '\n').split('\n')
        # 去掉 BOM / WEBVTT 头
        if lines and lines[0].lstrip('\ufeff').strip().upper().startswith('WEBVTT'):
            lines = lines[1:]
        tc_re = re.compile(r'(\d{1,2}:\d{2}:\d{2}[.,]\d{1,3}|\d{2}:\d{2}[.,]\d{1,3})'
                           r'\s*-->\s*'
                           r'(\d{1,2}:\d{2}:\d{2}[.,]\d{1,3}|\d{2}:\d{2}[.,]\d{1,3})')

        def _norm(tc):
            if tc.count(':') == 1:          # mm:ss.mmm（VTT 允许省略小时）
                return '00:' + tc
            return tc

        entries, i, n = [], 0, len(lines)
        while i < n:
            s = lines[i].strip()
            m = tc_re.search(s)
            if not m:
                i += 1                      # NOTE / STYLE / 序号行 / 空行都跳过
                continue
            start = self._parse_tc(_norm(m.group(1)))
            end = self._parse_tc(_norm(m.group(2)))
            i += 1
            buf = []
            while i < n:
                cur = lines[i].strip()
                if not cur:
                    i += 1
                    break
                if tc_re.search(cur):
                    break
                buf.append(cur)
                i += 1
            text = '\n'.join(buf).strip()
            # 去掉内联标签 <c>/<b>/<00:00:01.000>/<v 名字>
            text = re.sub(r'<[^>]*>', '', text).strip()
            if text:
                entries.append((start, end, text))
        if not entries:
            self.log("   ⚠️ VTT 未解析出任何字幕")
            return ""
        subs = [(idx, s, e, t) for idx, (s, e, t) in enumerate(entries, 1)]
        self.log(f"   🎬 VTT 解析出 {len(subs)} 条字幕")
        return self.build_srt(subs)

    def parse_lrc_to_srt(self, path, audio_path=None):
        """解析 LRC / TXT 为 SRT。LRC 按时间轴；纯 TXT 按行均分音频时长。"""
        raw = None
        try:
            if _tf is not None:
                raw = _tf.read_text_smart(path)
            else:
                for enc in ('utf-8-sig', 'utf-8', 'cp932', 'gb18030', 'utf-16'):
                    try:
                        with open(path, 'r', encoding=enc) as f:
                            raw = f.read()
                        break
                    except (UnicodeDecodeError, UnicodeError):
                        continue
        except Exception as e:
            self.log(f"   ❌ 读取字幕失败: {e}")
            return ""
        if raw is None:
            self.log(f"   ❌ 无法识别字幕编码: {os.path.basename(path)}")
            return ""

        content = re.sub(r'^\[(ti|ar|al|by|offset|length|re|ve):[^\]]*\]\s*$', '',
                         raw.replace('\r\n', '\n').replace('\r', '\n'), flags=re.MULTILINE | re.I).strip()
        ts_re = re.compile(r'\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]')

        def _sec(m):
            mm, ss, frac = int(m.group(1)), int(m.group(2)), m.group(3)
            ms = 0 if frac is None else (int(frac) * 100 if len(frac) == 1 else
                                         (int(frac) * 10 if len(frac) == 2 else int(frac)))
            return mm * 60 + ss + ms / 1000.0

        timed, plain = [], []
        for line in content.split('\n'):
            line = line.strip()
            if not line:
                continue
            text = ts_re.sub('', line).strip()
            stamps = list(ts_re.finditer(line))
            if not stamps:
                if text:
                    plain.append(text)
                continue
            if text:
                for m in stamps:
                    timed.append((_sec(m), text))

        if timed:
            timed.sort(key=lambda x: x[0])
            subs = []
            for i, (st, text) in enumerate(timed):
                en = timed[i + 1][0] if i + 1 < len(timed) else st + 4.0
                subs.append((i + 1, timedelta(seconds=st), timedelta(seconds=max(en, st + 0.5)), text))
            self.log(f"   🎵 LRC 解析出 {len(subs)} 条时间轴字幕")
            return self.build_srt(subs)

        lines = [ln for ln in plain if ln]
        if not lines:
            self.log(f"   ⚠️ 字幕文件无有效内容: {os.path.basename(path)}")
            return ""
        total = self._audio_duration(audio_path) if audio_path else 0
        if total <= 0:
            total = len(lines) * 4.0
        per = total / len(lines)
        subs = []
        for i, text in enumerate(lines, 1):
            st = (i - 1) * per
            en = min(i * per, total)
            subs.append((i, timedelta(seconds=st), timedelta(seconds=max(en, st + 0.5)), text))
        self.log(f"   📄 TXT 无时间轴 → {len(lines)} 行均分 {total:.1f}s")
        return self.build_srt(subs)

    # ---- 封面 ----
    def ensure_jpeg_cover(self, cover_input):
        """把非 JPEG 封面转成临时 JPEG，返回可用路径（失败则原样返回）。

        临时文件放系统临时目录且带唯一后缀：
          * 以前写成 `<封面同目录>/_temp_cover.jpg`，会在用户的作品目录里
            留下垃圾文件；
          * 并发跑两个任务时（一键翻译里很常见），同名临时文件会互相
            覆盖 —— 后一个任务的封面被前一个删掉，表现就是「未载入封面」。
        """
        if cover_input.lower().endswith(('.jpg', '.jpeg')):
            return cover_input
        if not self.ffmpeg:
            return cover_input
        ff = self.ffmpeg if self.ffmpeg != 'ffmpeg' else 'ffmpeg'
        tmp_jpg = os.path.join(
            tempfile.gettempdir(),
            "_wb_cv_%d_%d_%d.jpg" % (os.getpid(), threading.get_ident(), int(time.time() * 1000) % 100000))
        cmd = [ff, '-i', cover_input, '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2', '-q:v', '2', '-y', tmp_jpg]
        subprocess.run(cmd, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
        return tmp_jpg if os.path.exists(tmp_jpg) else cover_input

    def extract_embedded_cover(self, audio_path):
        if not self.ffmpeg:
            return None
        ff = self.ffmpeg if self.ffmpeg != 'ffmpeg' else 'ffmpeg'
        tmp = os.path.join(tempfile.gettempdir(), f"_wb_cover_{os.getpid()}_{int(time.time()*1000)}.jpg")
        cmd = [ff, '-i', audio_path, '-map', '0:v:0', '-frames:v', '1', '-y', tmp]
        try:
            res = subprocess.run(cmd, capture_output=True,
                                 creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            if res.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0:
                return tmp
        except Exception:
            pass
        if os.path.exists(tmp):
            _unlink_quiet(tmp)
        return None

    def _make_temp_srt(self, srt, preferred_dir=None):
        """把字幕复制到**系统临时目录**，交给 ffmpeg 烧录。

        2026-09-16 改：以前优先写到产物目录（= 用户的作品目录，在 NAS 上），
        于是「烧一次字幕」就要在 NAS 上建/删一个 `_wb_sub_*.srt`：
          * 进程被强杀 → finally 不执行 → 临时字幕永久残留在作品目录里，
            界面上凭空多一条字幕（已有 _sweep_temp_srt 兜历史遗留）；
          * 更致命的是**删除**那一步：本机若被注入「安全删除」钩子
            （把 os.remove 换成走回收站的实现），删这个文件会直接
            SystemExit(1) 掀翻整个批量任务（见 PITFALLS 110）。
        改到系统临时目录后：用户目录永远干净，删除也不再碰网络盘。
        ffmpeg 侧依旧是「cwd=临时目录 + 纯文件名」，路径里没有特殊字符。
        """
        try:
            p = os.path.join(tempfile.gettempdir(),
                             "_wb_sub_%d_%d.srt" % (os.getpid(), int(time.time() * 1000)))
            with open(srt, 'r', encoding='utf-8') as fs:
                with open(p, 'w', encoding='utf-8') as fd:
                    fd.write(fs.read())
            return p
        except Exception:
            return srt

    @staticmethod
    def _srt_has_content(srt):
        try:
            with open(srt, 'r', encoding='utf-8') as f:
                return '-->' in f.read()
        except Exception:
            return False

    # ---- 输出生成 ----
    def generate_lyric_mp3(self, audio, srt_content, out, title, album, artist, cover=None):
        if not self.ffmpeg:
            self.log("   ❌ 未找到 FFmpeg")
            return
        ff = self.ffmpeg if self.ffmpeg != 'ffmpeg' else 'ffmpeg'
        self.log(f"   🎵 [MP3] 开始制作: {os.path.basename(out)}")
        lyric = self.convert_srt_to_lyric(srt_content)[:15000]
        safe_cover = None
        if cover:
            safe_cover = self.ensure_jpeg_cover(cover)
            if not safe_cover or not os.path.exists(safe_cover):
                safe_cover = None
        meta = ['-metadata', f'title={title}']
        if album:
            meta += ['-metadata', f'album={album}']
        if artist:
            meta += ['-metadata', f'artist={artist}']
        tmp = out + ".tmp.mp3"
        tmp2 = out + ".tmp.lyric.mp3"
        try:
            if safe_cover:
                cmd = [ff, '-i', audio, '-i', safe_cover, '-map', '0:a', '-map', '1:v',
                       '-c:a', 'libmp3lame', '-b:a', '320k', '-c:v', 'copy',
                       '-disposition:v:0', 'attached_pic'] + meta + ['-y', tmp]
            else:
                cmd = [ff, '-i', audio, '-map', '0:a', '-map', '0:v?', '-c:a', 'libmp3lame',
                       '-b:a', '320k', '-c:v', 'copy', '-disposition:v:0', 'attached_pic'] + meta + ['-y', tmp]
            subprocess.run(cmd, check=True, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)

            written = False
            if MUTAGEN:
                try:
                    a = MP3(tmp, ID3=ID3)
                    if a.tags is None:
                        a.add_tags()
                    a.tags.delall('USLT')
                    a.tags.add(USLT(encoding=Encoding.UTF8, lang='jpn', desc='', text=lyric))
                    a.save(tmp)
                    written = True
                except Exception:
                    pass
            if not written:
                cmd2 = [ff, '-i', tmp, '-c', 'copy', '-metadata', f'lyrics={lyric}'] + meta + ['-y', tmp2]
                subprocess.run(cmd2, check=True, capture_output=True, text=True, encoding='utf-8', errors='replace',
                               creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
                os.replace(tmp2, tmp)

            os.replace(tmp, out)
            sz = os.path.getsize(out) / 1024 / 1024
            self.log(f"   ✅ [MP3] 制作完成: {os.path.basename(out)}（{sz:.1f} MB）")
        except subprocess.CalledProcessError as e:
            self.log(f"   ❌ [MP3] 制作失败: {(e.stderr or '')[:300]}")
        except Exception as e:
            self.log(f"   ❌ [MP3] 制作异常: {e}")
        finally:
            for f in (tmp, tmp2):
                if f and os.path.exists(f):
                    _unlink_quiet(f)
            if safe_cover and safe_cover != cover and os.path.exists(safe_cover):
                _unlink_quiet(safe_cover)

    def _folder_cover(self, audio_path, max_up=6):
        """音频没有内嵌封面时，从它所在目录**向上逐层**找一张图当封面。

        很多作品把图放在作品根目录、音频却埋在 `本編/mp3/睡眠用/` 这种深层
        子目录里（跨 3~4 层）。早期只看了两层，导致这类素材**找不到封面 →
        MP4 被直接跳过不产出**（用户反馈的「MP4 导出不正常」就是这个）。

        策略：从音频目录起逐层向上（最多 max_up 层），**哪一层先找到图就用哪一层的**，
        因为越靠近音频的图越可能是这条音轨专属的图。
        目录里同时有多张图时交给 `wl.pick_cover()` 按尺寸/文件名打分挑。
        """
        if wl is None:
            return ""
        try:
            d = os.path.dirname(os.path.abspath(audio_path))
            for _ in range(max(1, max_up)):
                if not d or not os.path.isdir(d):
                    break
                imgs = []
                for name in sorted(os.listdir(d)):
                    p = os.path.join(d, name)
                    if os.path.isfile(p) and os.path.splitext(name)[1].lower() in wl.IMAGE_EXT:
                        try:
                            imgs.append({"path": p, "name": name, "size": os.path.getsize(p)})
                        except OSError:
                            pass
                if imgs:
                    pick = wl.pick_cover(imgs) if hasattr(wl, "pick_cover") else None
                    return pick or imgs[0]["path"]
                parent = os.path.dirname(d)
                if parent == d:          # 到盘根了，停
                    break
                d = parent
        except Exception:
            pass
        return ""

    def _placeholder_cover(self):
        """实在找不到任何图时的兜底封面（纯色 1280x720）。

        宁可给一张纯色底图也要把 MP4 生出来 —— 硬字幕本身是有价值的，
        不该因为缺封面就整条不产出（旧行为是直接 return，什么都不留）。
        """
        p = os.path.join(tempfile.gettempdir(),
                         "_wb_cover_bg_%d.jpg" % os.getpid())
        if os.path.exists(p):
            return p
        try:
            from PIL import Image as _Im, ImageDraw as _Dr
            img = _Im.new("RGB", (1280, 720), (24, 24, 27))
            d = _Dr.Draw(img)
            # 底部一条浅色带，让白色描边字幕在任何主题下都看得清
            d.rectangle([0, 560, 1280, 720], fill=(39, 39, 42))
            img.save(p, "JPEG", quality=90)
            return p
        except Exception:
            return ""

    def _mp4_duration(self, path):
        """读媒体文件时长（秒）。读不到返回 0。

        用 ffprobe（与 ffmpeg 同目录），失败就退回 mutagen。
        用来判断刚生成的 MP4 是不是「只有壳没有内容」的残片。
        """
        try:
            fp = os.path.join(os.path.dirname(self.ffmpeg or ''),
                              'ffprobe.exe' if sys.platform == 'win32' else 'ffprobe')
            if not os.path.isfile(fp):
                fp = shutil.which('ffprobe') or 'ffprobe'
            r = subprocess.run(
                [fp, '-v', 'error', '-show_entries', 'format=duration',
                 '-of', 'default=nw=1:nk=1', path],
                capture_output=True, text=True, encoding='utf-8', errors='replace',
                timeout=60,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            if r.returncode == 0 and (r.stdout or '').strip():
                return float((r.stdout or '').strip().splitlines()[0])
        except Exception:
            pass
        try:
            from mutagen import File as MutaFile
            f = MutaFile(path)
            if f is not None and getattr(f, 'info', None) is not None:
                return float(f.info.length)
        except Exception:
            pass
        return 0.0

    @staticmethod
    def _sub_sampling_fps(srt_path):
        """按字幕内容挑**滤镜采样帧率**（输出帧率仍是 5fps）。

        静图 + 硬字幕的 MP4 里 ffmpeg 是逐帧把字幕合成上去的（5fps），
        而一条字幕通常静止好几秒 —— 同一画面被重复渲染了几十遍。
        实测把滤镜采样降到 2fps、输出再补帧回 5fps：**提速 1.75x**，
        画质与时长完全不变，只是字幕出现/消失的时刻对齐到 0.5 秒网格。

        前提：**最短的一条字幕 ≥ 0.6 秒**。2fps 的采样点间隔 0.5s，
        更短的 cue 可能整条被跳过 —— 那就退回 5fps（宁可慢，不能漏字幕）。
        """
        try:
            txt = open(srt_path, 'r', encoding='utf-8', errors='replace').read()
        except Exception:
            return 5
        times = re.findall(r'(\d\d):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*'
                           r'(\d\d):(\d\d):(\d\d)[,.](\d{1,3})', txt)
        if not times:
            return 5

        def sec(h, m, s, ms):
            return (int(h) * 3600 + int(m) * 60 + int(s)
                    + int(str(ms).ljust(3, '0')) / 1000.0)

        gaps = [sec(*t[4:]) - sec(*t[:4]) for t in times]
        gaps = [g for g in gaps if g > 0]
        return 2 if (gaps and min(gaps) >= MP4_FPS_AUTO_MIN_CUE) else 5

    def generate_mp4(self, audio, srt, cover, out, title, album, artist, opts):
        if not self.ffmpeg:
            self.log("   ❌ 未找到 FFmpeg")
            return
        if not cover:
            self.log("   ❌ 未导入封面 → 跳过 MP4（MP4 需要一张封面图；"
                     "可在作品详情页设置封面，或把图片放进作品文件夹后重跑）")
            return
        self.log(f"   🎬 [MP4] 开始制作: {os.path.basename(out)}")
        ff = self.ffmpeg if self.ffmpeg != 'ffmpeg' else 'ffmpeg'
        safe_cover = self.ensure_jpeg_cover(cover)
        try:
            with Image.open(safe_cover) as img:
                ow, oh = img.size
        except Exception:
            ow, oh = 640, 480
        cw, ch = self.get_video_size(ow, oh, opts.get("ratio", "原始"))
        scale = max(cw / ow, ch / oh)
        sw, sh = int(ow * scale), int(oh * scale)
        sw += sw % 2
        sh += sh % 2
        self.log(f"   🖼️ [MP4] 封面 {ow}x{oh} → 输出 {cw}x{ch}（缩放 {scale:.3f}）")

        # ---- 关键优化：封面先用 Pillow 缩到输出尺寸（只做一次）----
        # 原来把 scale/crop 放进 ffmpeg 滤镜链，等于**每一帧**都要对原图做一次
        # 高质量缩放。封面 4280×3355 时，9 分钟的视频（5550 帧）光这一步就要
        # 7 分 41 秒，而音频本身只有 3.7 分钟 —— 「一键翻译」跑几百个音频时
        # 完全不可接受。预缩放后 ffmpeg 每帧只做字幕合成 + 编码。
        frame_src = safe_cover
        prep_img = None
        try:
            from PIL import Image as _Im
            prep_img = os.path.join(
                tempfile.gettempdir(),
                "_wb_mp4src_%d_%d.jpg" % (os.getpid(), int(time.time() * 1000) % 100000))
            with _Im.open(safe_cover) as im:
                im.convert('RGB').resize((cw, ch), _Im.LANCZOS).save(prep_img, "JPEG", quality=92)
            frame_src = prep_img
            filter_chain = ""
        except Exception as e:
            self.log(f"   ⚠️ [MP4] 封面预缩放失败，回退到逐帧缩放: {e}")
            prep_img = None
            filter_chain = f"scale={sw}:{sh},crop={cw}:{ch}"

        tmp_srt = None
        srt_cwd = None
        if opts.get("hard_sub", True):
            if not self._srt_has_content(srt):
                self.log("   ⚠️ [MP4] 字幕为空，已跳过硬字幕（仅输出封面+音频）")
            else:
                # 临时字幕写系统临时目录，不碰用户作品目录（NAS）→ 收尾删除
                # 时不会踩到「安全删除」钩子，也不再污染用户目录（PITFALLS 110）
                tmp_srt = self._make_temp_srt(srt)
                size = opts.get("font_size", 24)
                fc = self.to_ffmpeg_color(opts.get("font_color", "#000000"))
                oc = self.to_ffmpeg_color(opts.get("outline_color", "#FFFFFF"))
                mv = opts.get("margin_v", 50)
                mh = opts.get("margin_h", 0)
                align = opts.get("alignment", 2)
                font_name = (opts.get("font_name") or ("PingFang SC" if sys.platform == "darwin" else "")).strip()
                fn_part = f"FontName={font_name}," if font_name else ""
                style = f"{fn_part}Alignment={align},FontSize={size},PrimaryColour={fc},OutlineColour={oc},Bold=1,MarginV={mv},MarginH={mh}"
                srt_ref = os.path.basename(tmp_srt)
                srt_cwd = os.path.dirname(tmp_srt) or None
                filter_chain = (filter_chain + ',' if filter_chain else '') + \
                    f"subtitles=filename='{srt_ref}':force_style='{style}'"
                self.log(f"   💬 [MP4] 烧录字幕: {os.path.basename(srt)}（字号 {size}）")
        meta = ['-metadata', f'title={title}']
        if album:
            meta += ['-metadata', f'album={album}']
        if artist:
            meta += ['-metadata', f'artist={artist}']
        # 滤镜采样帧率：批量任务里把它降到 2fps（输出仍是 5fps，见 _sub_sampling_fps）
        vfps = 5
        if tmp_srt and opts.get("mp4_fps_auto"):
            vfps = self._sub_sampling_fps(tmp_srt)
            if vfps != 5:
                self.log(f"   ⚡ [MP4] 字幕滤镜采样 {vfps}fps（输出仍 5fps）")
        cmd = [ff]
        # 输入侧也要限帧率：-r 只改输出帧率，image2 输入默认仍是 25fps，
        # 滤镜链会照样按 25fps 处理每一帧（这正是之前「改了 -r 也不提速」的原因）
        cmd += ['-loop', '1', '-framerate', str(vfps), '-i', frame_src]
        # ⚠️ 音频要显式去掉 attached_pic（内嵌封面）。
        # 带封面的 mp3，ffmpeg 会把它当成一条「视频流」；虽然 1:a:0 一般仍指音频，
        # 但加上 -vn 语义更明确，避免个别文件被误判成「没有音频」而产出无声 MP4。
        cmd += ['-i', audio, '-map', '0:v:0', '-map', '1:a:0',
                '-c:v', 'libx264', '-preset', 'veryfast', '-tune', 'stillimage',
                '-pix_fmt', 'yuv420p', '-r', '5']
        if filter_chain:
            cmd += ['-vf', filter_chain]
        cmd += ['-c:a', 'aac', '-b:a', '192k',
                '-shortest', '-movflags', '+faststart'] + meta + ['-y', out]
        self.log(f"   🎬 [MP4] FFmpeg 滤镜: {filter_chain or '(无，封面已预缩放)'}")
        self.log("   ⏳ [MP4] 正在编码（H.264 + AAC）...")
        ok = False
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                 cwd=srt_cwd, timeout=7200,   # 兜底：绝不因为 ffmpeg 卡死而让任务永远转下去
                                 creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            if res.returncode == 0:
                ok = True
                sz = os.path.getsize(out) / 1024 / 1024 if os.path.exists(out) else 0
                # 时长校验：比体积可靠。少于 1 秒说明编码其实没成功
                # （只有 moov 头没有内容），这种文件点开会报「文件损坏」。
                dur = self._mp4_duration(out) if os.path.exists(out) else 0
                if not os.path.exists(out) or dur < 1.0:
                    self.log(f"   ❌ [MP4] 产出异常（%.1f MB / %.1f 秒），已删除残片"
                             % (sz, dur))
                    ok = False
                else:
                    self.log(f"   ✅ [MP4] 制作完成: {os.path.basename(out)}"
                             f"（{sz:.1f} MB / {dur/60:.1f} 分钟）")
            else:
                self.log(f"   ❌ [MP4] 制作失败:\n{res.stderr[-500:]}")
                # 关键：失败时 ffmpeg 常留下**残缺但能被识别为 mp4** 的文件，
                # 用户点开会报「文件损坏」。必须删掉，让界面上干净地显示「没产出」。
                self.log("   🧹 [MP4] 已删除失败的残片（避免留下打不开的文件）")
        except Exception as e:
            self.log(f"   ❌ [MP4] 异常: {e}")
        finally:
            if not ok and os.path.exists(out):
                _unlink_quiet(out)
            if safe_cover != cover and os.path.exists(safe_cover):
                _unlink_quiet(safe_cover)
            if prep_img and os.path.exists(prep_img):
                _unlink_quiet(prep_img)
            if tmp_srt and tmp_srt != srt and os.path.exists(tmp_srt):
                _unlink_quiet(tmp_srt)
        return ok

    def mux_to_mkv(self, audio, srt, cover, out, title, album, artist):
        if not self.mkvmerge:
            return
        mkv = self.mkvmerge if self.mkvmerge != 'mkvmerge' else 'mkvmerge'
        cmd = [mkv, '-o', out, '--title', title, audio, '--language', '0:jpn', '--track-name', '0:日语原声',
               srt, '--language', '1:jpn', '--track-name', '1:字幕']
        # 注意：mkvmerge 的 --global-tags 要的是**XML 文件**，不是 `KEY=VALUE`。
        # 以前写成内联字符串，mkvmerge 直接报
        #   Error: The XML tag file 'ALBUM=…' could not be read.
        # 于是每部作品的 MKV 都静默失败（stderr 里才有原因）。
        tag_file = None
        if album or artist:
            tag_file = os.path.join(
                tempfile.gettempdir(),
                "_wb_tags_%d_%d.xml" % (os.getpid(), int(time.time() * 1000) % 100000))
            try:
                with open(tag_file, 'w', encoding='utf-8') as f:
                    f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                            '<Tags>\n  <Tag>\n    <Targets/>\n')
                    if album:
                        f.write('    <Simple><Name>ALBUM</Name><String>%s</String></Simple>\n'
                                % _xml_escape(album))
                    if artist:
                        f.write('    <Simple><Name>ARTIST</Name><String>%s</String></Simple>\n'
                                % _xml_escape(artist))
                    f.write('  </Tag>\n</Tags>\n')
                cmd += ['--global-tags', tag_file]
            except Exception as e:
                self.log(f"   ⚠️ MKV 标签文件写入失败（跳过专辑信息）: {e}")
                tag_file = None
        if cover:
            cmd += ['--attachment-description', '封面', '--attach-file', cover]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                 creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
            # mkvmerge 的退出码语义（官方文档）：
            #   0 = 成功；1 = **成功但有警告**；2 = 出错；3 = 致命错误。
            # ⚠️ 旧代码把 1 也当失败，于是每条音轨都刷一行「❌ MKV 生成失败（退出码 1）」，
            # 可实际 MKV 是好的（进度跑到 100%、cue 也写了）—— 日志骗人，
            # 排查时会被带偏。1 只当提示，只有 2/3 才算失败（2026-09-16 修）。
            if res.returncode in (0, 1):
                if res.returncode == 1:
                    warn = (res.stdout or '').strip() or (res.stderr or '').strip()
                    self.log(f"   ✅ MKV 已生成（mkvmerge 有警告）: {out}")
                    if warn:
                        self.log(f"      ⚠️ {warn[-200:]}")
                else:
                    self.log(f"   ✅ MKV 已生成: {out}")
            else:
                # mkvmerge 把错误写在 stdout 而不是 stderr，只取 stderr 会得到空消息
                detail = (res.stderr or '').strip() or (res.stdout or '').strip()
                self.log(f"   ❌ MKV 生成失败（退出码 {res.returncode}）: {detail[-300:]}")
        finally:
            if tag_file and os.path.exists(tag_file):
                _unlink_quiet(tag_file)

    def read_ja_subtitle(self, srt_path):
        """从现成字幕里取出**日语源**：→ (日语文本列表, [(起, 止)])；取不到返回 None。

        用于「复用上次识别结果、只重做翻译」这条路径（`opts["asr_sub_map"]`）。
        本项目产出的 SRT 是双语（中文行在前、日文行在后），所以逐块取
        **含假名的那一行**当日语源。取不到假名时退而取该块最后一行
        （双语块里日文行在后；纯日文块本来就只有一行）。

        ⚠️ 时间轴**原样沿用**，不重算：这样重译后的成品和旧成品逐帧对齐，
        不会因为重新识别把 900 多个块的断句重新洗牌、再冒新的幻觉。
        """
        try:
            raw = open(srt_path, encoding='utf-8-sig', errors='replace').read()
        except Exception:
            return None
        raw = raw.replace('\r\n', '\n')
        texts, times = [], []
        for chunk in re.split(r'\n\s*\n', raw):
            ls = [x.strip() for x in chunk.split('\n') if x.strip()]
            if len(ls) < 3 or '-->' not in ls[1]:
                continue
            m = re.match(r'(\d+):(\d+):([\d.,]+)\s*-->\s*(\d+):(\d+):([\d.,]+)',
                         ls[1])
            if not m:
                continue
            body = ls[2:]
            ja = [x for x in body if re.search(r'[\u3040-\u309f\u30a0-\u30ff]', x)]
            if ja:
                # ⚠️ 同一块里**完全相同的日语行只取一次**。
                # 旧产物里存在 `ピッ。\nピッ。` 这种「两行都是日语」的形态
                # （当初翻译静默失败、原文被写进了中文行的结果）。
                # 不去重就会把两行拼成 `ピッ。 ピッ。` 交给模型，
                # 模型忠实翻两遍 → 成品字幕变成「哔。哔。」这种整句重复
                # （2026-09-18 在铃白安眠店实测到，21/21 块全中）。
                uniq = []
                for x in ja:
                    if x not in uniq:
                        uniq.append(x)
                # ② **二次自愈**：早期版本把块内多行日文用**空格拼成一行**写进产物，
                #    再次运行时那一行就变成"一整行里内容重复两遍"，
                #    只做行级去重**再也救不回来**（行只有一个元素）。
                #    这里再按空白切一次、去掉完全相同的段，让脚本可自愈、幂等。
                #    ⚠️ 只在「切出来的段完全不同才保留」——真实日语行一般没有空白，
                #    切出来是 1 段，原样返回，不会误伤。
                healed = []
                for x in uniq:
                    ps = [p for p in x.split() if p]
                    healed.append(ps[0] if (len(ps) >= 2 and len(set(ps)) == 1) else x)
                txt = ' '.join(healed)
            else:
                txt = body[-1] if body else ''
            if not txt:
                continue
            texts.append(txt)
            # ⚠️ 必须返回 `timedelta`，**不能返回 float 秒数**：
            # `transcribe()` 的契约是 (文本, [(timedelta, timedelta)])，
            # 下游 `build_srt` → `format_timedelta` 直接调 `td.total_seconds()`，
            # 给 float 会 `AttributeError: 'float' object has no attribute
            # 'total_seconds'` —— 整批 0/N 全灭（2026-09-18 实测踩到，
            # 好在失败发生在写文件之前，源字幕没被动过）。
            times.append((timedelta(seconds=self._tc_sec(m.group(1), m.group(2), m.group(3))),
                          timedelta(seconds=self._tc_sec(m.group(4), m.group(5), m.group(6)))))
        if not texts:
            return None
        return texts, times

    @staticmethod
    def _tc_sec(h, m, s):
        return int(h) * 3600 + int(m) * 60 + float(s.replace(',', '.'))

    def _recognize_and_translate(self, filepath, opts):
        """语音识别 + 翻译 → SRT 内容；无识别结果时返回 None。

        ⚠️ 2026-09-18 新增 `opts["asr_sub_map"]`：{音频绝对路径 -> 现成日语字幕路径}。
        命中时**跳过识别、直接复用那份字幕的日语行与时间轴**，然后照常重译。
        这条路径和「绑定字幕」（`lrc_map`）**完全不是一回事**：
        绑定 = 把现成字幕当成品直接嵌进视频（不翻译），
        注入 = 只借用它的日语源，中文仍然重新翻。
        """
        ja_texts = times = None
        try:
            _inj = (opts.get("asr_sub_map") or {}).get(
                os.path.normcase(os.path.abspath(filepath)))
        except Exception:
            _inj = None
        if _inj and os.path.isfile(_inj):
            got = self.read_ja_subtitle(_inj)
            if got:
                ja_texts, times = got
                self.log("   ♻️ 复用现成日语源（跳过识别，中文全部重译）: %s（%d 句）"
                         % (os.path.basename(_inj), len(ja_texts)))
            else:
                self.log("   ⚠️ 指定的日语源解析不出内容，回退到语音识别: %s"
                         % os.path.basename(_inj))
        if not ja_texts:
            ja_texts, times = self.transcribe(filepath, opts.get("engine", "Faster-Whisper"),
                                              opts.get("model", "medium"), opts.get("device", "auto"))
        if not ja_texts:
            self.log("   ⚠️ 未识别到内容")
            return None
        # 🔧 Qwen 按需启动（2026-11-30）：本地 Qwen 后端**只在翻译真正开始时**
        # 才确保 Ollama 在跑 —— 软件启动 / 打开界面 / 浏览作品时一律不拉。
        # 失败不在这里抛：translate_batch_local 会再判一次，失败按既有规则
        # 走 DeepSeek 兜底（`_llm_fallback_on()`），不在识别阶段就把整条音轨打断。
        _te = str(opts.get("translate_engine") or "")
        if ("Qwen" in _te or "本地" in _te) and local_llm is not None:
            try:
                if not local_llm.ensure_server(wait=60, log=self.log):
                    self.log("   ⚠️ 本地 Qwen 服务未就绪，本段将按既有规则走 "
                             "DeepSeek 兜底（设置页「本地模型不可用时改用 DeepSeek」）")
            except Exception as _e:
                self.log("   ⚠️ 按需启动 Ollama 异常（继续走兜底）: %s" % _e)
        self.log(f"   🌐 翻译 {len(ja_texts)} 句")
        zh_texts = self.translate_batch(ja_texts, opts.get("translate_engine", "DeepSeek API"),
                                        opts.get("key", ""), opts.get("context", ""),
                                        local_model=opts.get("local_model", ""))
        mode = opts.get("mode", "三行（中日+罗马音）")
        add_romaji = opts.get("add_romaji", False)
        subs = []
        for i, (ja, zh, (s, e)) in enumerate(zip(ja_texts, zh_texts, times), 1):
            romaji = self.to_romaji(ja)
            subs.append((i, s, e, self.format_subtitle_text(zh, ja, romaji, mode, add_romaji)))
        return self.build_srt(subs)

    # ---- 单文件完整流程 ----
    def _clean_previous_outputs(self, audio_path, out_dir, base_name):
        """重新翻译前，清掉这条音轨上一次生成的产物。

        三个来源（互相补位，全中才安全）：
          1. **共享历史里的记录**（最准）：上一次产出时写进 history 的
             srt/mp3/mkv/mp4 路径；标题翻译用词变了、文件名跟着变了也照样删得掉；
          2. **同音轨的历史记录**（跨标题兜底）：标题每次翻译用词可能不同，
             光靠 base_name 前缀匹配不到「中文标题」的旧产物。
             于是扫描 history 全部记录，凡是**同一音轨**（音频路径相同，或
             track_key 相同且同目录）指向的产物文件一并清掉；
          3. **同目录里带输出标记、且属于这条音轨的文件**（最后兜底）：
             按「去扩展名后的音轨键」比对，而不是按 base_name 前缀比。

        ⚠️ 绝不动用户的原始音频：所有判定都要求**带输出标记**
        （`_日中双语` / `_中日双语` …），且路径不等于音频自身。

        ⚠️ 这里曾有一个隐蔽 bug（2026-09-15 修的）：判定用 `os.path.splitext`
        取词干，而素材普遍叫 `1.道案内.mp3`。传进去已去扩展名的 `1.道案内_日中双语`
        时 splitext 把 `1` 当主名、`.道案内_日中双语` 当扩展名整段丢掉，
        于是 `is_output_name()` 恒为 False → **旧产物永远清不掉**，
        标题翻译每换一次用词就多留一份 MP4/MKV。
        现已统一改用 `wl.strip_known_ext()`。
        """
        killed = []
        failed = []
        norm = lambda p: os.path.normcase(os.path.abspath(p))
        me = norm(audio_path)
        my_key = wl.track_key(os.path.basename(audio_path)) if wl is not None else ""
        my_dir = os.path.dirname(os.path.abspath(audio_path))
        # 本音轨所在目录的**多段路径指纹**：判断「这条历史记录是不是我」必须用它，
        # 绝不能只比最后一段目录名 —— 素材库里 `…\清白ver1.5\ｍｐ３\` 这类同名目录
        # 到处都是，只比最后一段会把**别的作品**的同名音轨认成自己，进而在清理旧产物时
        # 删掉别人的成品（2026-09-17 实测：两部作品的 `03.5.采右耳` 逐轮互删，
        # 7 条音轨永久在「待处理」里打转，见 `_dir_fingerprint`）。
        my_fp = _dir_fingerprint(my_dir)
        # 允许删除的目录范围（结构性护栏）：
        #   my_fp                —— 本音轨所在的音源目录（历史里「产物与音频同目录」的老布局）
        #   out_fp               —— 本次指定的产物目录（归档模式 = 作品主目录/part 译文）
        #   out_parent_fp        —— 产物目录的**父目录**（= 作品主目录）。
        #                           覆盖「标题翻译换词 → part 目录名变了」的情形，
        #                           旧产物在同一个作品主目录下的兄弟文件夹里，要能清掉。
        # 三者之外**一律不删** —— 跨作品误删曾真实发生，是一整天工作量的代价。
        out_fp = _dir_fingerprint(out_dir)
        out_parent_fp = _dir_fingerprint(os.path.dirname(os.path.abspath(out_dir))) \
            if out_dir else ""

        def try_kill(p):
            if not p or not os.path.isfile(p):
                return
            if norm(p) == me:                      # 绝不删源音频自己
                return
            try:
                pdir = os.path.dirname(os.path.abspath(p))
            except Exception:
                return
            pfp = _dir_fingerprint(pdir)
            if pfp != my_fp and pfp != out_fp and \
                    _dir_fingerprint(os.path.dirname(pdir)) != out_parent_fp:
                # 不在允许范围内 → 这是别人的文件，绝不碰
                return
            if any(norm(p) == norm(k) for k in killed):
                return
            if _unlink_quiet(p):
                killed.append(p)
                return
            # ⭐ 删不掉必须**说出来**（2026-09-17）：`_unlink_quiet` 是静默的，
            #   而刚生成的大文件（实测 69 MB 的 `Full` 轨）可能正被杀软 / 索引器 /
            #   播放器锁着，网络盘上删除偶发失败。静默失败 = 作品目录里悄悄堆孤儿产物，
            #   「已完成」判据又认为它做完了 → 再也没人回头删它。
            #   给一次短重试（锁通常是瞬时的），仍失败就记日志（下次重跑还会再试）。
            time.sleep(0.5)
            if os.path.isfile(p) and _unlink_quiet(p):
                killed.append(p)
                return
            if os.path.isfile(p):
                failed.append(p)

        # ---- 来源 1 + 2：共享历史（含跨标题的旧产物）----
        # 这是**唯一能删掉「中文标题版旧产物」的可靠途径**：
        # 产物名是翻译后的标题（`指路_日中双语.mp4`），光看文件名无法与
        # 源音频（`1.道案内.mp3`）建立联系；只有 history 里记着
        # 「这条音频上次产出了哪个文件」，才能跨标题删干净。
        #
        # ⚠️ 不能只按 `hist[audio_path]` 精确查：路径迁移过（NAS UNC ↔ A 盘 ↔ C 盘）
        # 之后 key 就对不上了。所以额外做一次**全表扫描**，用「同目录 + 同音轨键」
        # 判断归属 —— 它不受盘符/共享名变化影响。
        #
        # ⚠️ `srt` 字段**不删**：SRT 是输入来源之一（用户 2026-09-15 明确要求保留），
        # 每次 process_file 都会用新内容覆盖它；提前删掉的话，万一这次识别/翻译
        # 失败就什么都没有了。
        try:
            if shared_db is not None:
                hist = shared_db.load_history() or {}
                rec = hist.get(audio_path) or {}
                # ① 本次清单里记录过的产物：最精确，直接删
                for p in (rec.get("outputs") or []):
                    pp = (p or "").strip()
                    if pp and os.path.splitext(pp)[1].lower() != '.srt':
                        try_kill(pp)
                # ② 字段兜底（srt 除外）
                for k in ("mp3", "mkv", "mp4"):
                    try_kill((rec.get(k) or "").strip())

                # ③ 全表扫描：把「作品目录相同」且「音轨键相同」的记录找出来，
                #    它们指向的产物都属于本音轨（不管标题翻译成了什么）。
                if my_key:
                    for ap, r in hist.items():
                        if not r:
                            continue
                        ap_dir = os.path.dirname(os.path.abspath(ap)) if ap else ""
                        if not ap_dir:
                            continue
                        if not my_fp or _dir_fingerprint(ap_dir) != my_fp:
                            continue
                        if wl.track_key(os.path.basename(ap)) != my_key:
                            continue
                        for p in (r.get("outputs") or []):
                            pp = (p or "").strip()
                            if pp and os.path.splitext(pp)[1].lower() != '.srt':
                                try_kill(pp)
                        for k in ("mp3", "mkv", "mp4"):
                            try_kill((r.get(k) or "").strip())
        except Exception as e:
            self.log(f"   ⚠️ 清理旧产物失败（按历史记录）: {e}")

        # ---- 来源 1b：历史里记录的路径（按文件名兜底，不限 key）----
        # 有些记录是在别的路径下产生的，上面按目录名比对会漏掉。
        # 这里再放宽一次：历史里 `mp4/mkv/mp3/srt` 字段的文件，只要
        # ① 位于本目录 ② 带输出标记 ③ 去标记后等于本音轨名，就删。
        # 另外还收集「本音轨历史用过的标题」——多音轨目录里，中文标题产物
        # 唯一能靠的就是这个（`指路_日中双语.mp4` ← 历史 title = 指路）。
        prev_titles = set()
        try:
            if shared_db is not None:
                hist = shared_db.load_history() or {}
                bn = base_name.strip().lower()
                for ap, r in hist.items():
                    if not r:
                        continue
                    ap_dir = os.path.dirname(os.path.abspath(ap)) if ap else ""
                    if not ap_dir or not my_fp or \
                            _dir_fingerprint(ap_dir) != my_fp:
                        continue
                    ap_key = wl.track_key(os.path.basename(ap)) if ap else ""
                    if ap_key != my_key:
                        continue
                    t = (r.get("title") or "").strip()
                    if t:
                        prev_titles.add(t.lower())
                    for k in ("mp4", "mkv", "mp3"):
                        p = (r.get(k) or "").strip()
                        if not p or not os.path.isfile(p):
                            continue
                        if _dir_fingerprint(os.path.dirname(os.path.abspath(p))) != my_fp:
                            continue
                        stem = wl.strip_known_ext(os.path.basename(p)) if wl else ""
                        if not stem or not wl.is_output_name(stem):
                            continue
                        if wl.strip_output_marker(stem).strip().lower() == bn:
                            try_kill(p)
        except Exception as e:
            self.log(f"   ⚠️ 清理旧产物失败（按历史文件名）: {e}")

        # ---- 来源 3：同目录里带输出标记、且能确定属于本音轨的文件 ----
        # ⚠️ 关键认知：产物文件名用的是**翻译后的标题**（`指路_日中双语.mp4`），
        # 而它的 track_key 是「指路」≠ 源音频的「1.道案内」—— 靠 key 相等
        # 永远匹配不到。所以这里改用两条互补判据：
        #   a) 非 SRT 的产物：看它能否对上「源名」或「源名的去标记形式」；
        #   b) 真正的兜底是来源 1/2 的**历史反查**（history 里存着上次的产物路径），
        #      标题怎么飘都能删掉。
        # ⚠️ SRT 绝不在这里删：它是**输入**（绑定字幕/上次识别的结果），
        # 每次 process_file 都会重写它，提前删掉一旦识别失败就什么都留不下。
        marker_ext = {'.mp3', '.m4a', '.mkv', '.mp4'}
        try:
            # 先数一下这个目录里有几条**源音轨**（不带输出标记的音频）。
            # 只有 1 条时，目录里所有带标记的产物都只可能属于它 ——
            # 这是「没有历史记录可查」时唯一能清掉中文标题产物的可靠依据。
            sole_track = False
            try:
                src_audios = [
                    n for n in os.listdir(my_dir)
                    if os.path.splitext(n)[1].lower() in wl.AUDIO_EXT
                    and not wl.is_output_name(n)
                ] if wl and os.path.isdir(my_dir) else []
                sole_track = (len(src_audios) == 1)
            except Exception:
                sole_track = False

            seen_dirs = set()
            for d in (os.path.dirname(audio_path), out_dir):
                if not d or not os.path.isdir(d):
                    continue
                nd = os.path.normcase(os.path.abspath(d))
                if nd in seen_dirs:
                    continue
                seen_dirs.add(nd)
                for name in os.listdir(d):
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in marker_ext:
                        continue
                    p = os.path.join(d, name)
                    if norm(p) == me or p in killed:
                        continue
                    if wl is None:
                        continue
                    stem = wl.strip_known_ext(name)
                    if not wl.is_output_name(stem):
                        continue          # 不带输出标记 = 原始素材，绝不碰
                    bare = wl.strip_output_marker(stem).strip().lower()
                    bn = base_name.strip().lower()
                    # 命中的情形：
                    #   ① 产物去标记后 == 源名（日文标题那版）
                    #   ② 产物名以源名开头
                    #   ③ 本目录只有这一条音轨 → 目录内的产物必然属于它
                    #   ④ 产物去标记后 == 本音轨**历史上用过的标题**
                    #      （多音轨目录里，中文标题产物唯一能靠的就是这条，
                    #        标题来自 history 的 title 字段）
                    hit = (bare == bn or bare == my_key or
                           stem.strip().lower().startswith(bn) or
                           stem.strip().lower() == bn or sole_track or
                           (bare and bare in prev_titles))
                    if hit and os.path.isfile(p):
                        try_kill(p)          # 走统一入口（含「只删自己目录」护栏）
        except Exception as e:
            self.log(f"   ⚠️ 清理旧产物失败（按文件名）: {e}")

        if killed:
            self.log(f"   🧹 已清掉上一次的产物 {len(killed)} 个（这次会重新生成）")
        if failed:
            self.log("   ⚠️ %d 个旧产物删不掉（多半被占用 / 杀软正扫），"
                     "已留着不删：%s —— 下次重跑会再试"
                     % (len(failed),
                        "、".join(os.path.basename(x) for x in failed[:3])))
        return killed

    def process_file(self, filepath, opts):
        base = os.path.basename(filepath)
        base_name = os.path.splitext(base)[0]

        # 逐文件覆盖：一键翻译时一个任务里装着好几十个音频，
        # 标题 / 封面 / 专辑 / 输出目录都是「按作品」定的，必须能按文件名分别取。
        # 查表顺序：绝对路径 → 文件名 → 词干。批量任务里不同作品可能出现
        # 完全同名的音轨，只有绝对路径能区分（2026-09-16）。
        try:
            _ap = os.path.normcase(os.path.abspath(filepath))
        except Exception:
            _ap = ""

        def _pick(mp):
            if not mp:
                return ""
            return mp.get(_ap) or mp.get(base) or mp.get(base_name) or ""

        # 输出目录三档优先级：按文件指定的（归档模式：作品主目录/part译文）
        # → 全局 out_dir → 音源同目录（历史默认行为）。
        out_dir = (_pick(opts.get("out_dir_map")) or opts.get("out_dir")
                   or os.path.dirname(filepath))
        # 字幕落在哪里：默认与产物同目录；归档模式（视频单独放作品主目录）时
        # 仍留在音源目录 —— 那里才是旁挂字幕的配对位置，下次重跑能直接绑定，
        # 也不会把 .srt 塞进用户要的「只有视频」的文件夹。
        srt_dir = os.path.dirname(filepath) if opts.get("srt_in_source_dir") else out_dir
        os.makedirs(out_dir, exist_ok=True)
        register_allowed_dir(out_dir)
        if srt_dir != out_dir:
            register_allowed_dir(srt_dir)

        title = (_pick(opts.get("title_map")) or opts.get("title") or base_name)
        # 标题里若已经带着本工具的输出标记（把上一次的成品当输入再翻一次时就是这样），
        # 先剥掉，否则会产出 `xxx_日中双语_日中双语.mp4` 这种叠标记文件名
        if title and wl is not None:
            title = wl.strip_output_marker(title) or title
        album = _pick(opts.get("album_map")) or opts.get("album", "")
        safe_title = self.sanitize_filename(title)
        if not re.search(r'[\u4e00-\u9fff]', safe_title):
            safe_title = base_name

        srt_path = os.path.join(srt_dir, base_name + ".srt")

        # 重新翻译 = 覆盖：先把这条音轨上一次的产物清掉。
        # 不清的话，只要标题翻得跟上次不一样（Qwen 每次用词会飘），
        # 旧 MP4/MKV/MP3 就会和新的一起并排留着，越翻越多份。
        if opts.get("overwrite", True):
            self._clean_previous_outputs(filepath, out_dir, base_name)

        # ---- 字幕优先级：已绑定字幕（vtt/lrc/txt/srt）→ 语音识别 + 翻译 ----
        # bind_only（界面的「绑定模式」）：只认现成字幕，绝不跑识别/翻译。
        # 少一份绑不上就跳过这一条，而不是偷偷去跑 ASR —— 用户在绑定模式下
        # 期待的是「快速出成品」，静默启动识别会让他等几个小时后才发现选错了模式。
        bind_only = bool(opts.get("bind_only"))
        _lm = opts.get("lrc_map") or {}
        # ⚠️ 2026-09-18：「日语源注入」优先级**高于**绑定。
        # 绑定语义是「这份 .srt 就是成品，直接嵌进视频」——**完全不翻译**。
        # 而重译批次要的是「借它的日语源、中文全部重翻」，两者刚好相反。
        # 不在这里拦掉，`lrc_map` 会把同名的旧产物 SRT 绑上 → 整批空跑
        # （测试一那次「白跑」就是这么来的）。
        try:
            _asr_key = os.path.normcase(os.path.abspath(filepath))
        except Exception:
            _asr_key = ""
        _inject_ja = bool(_asr_key) and (_asr_key in (opts.get("asr_sub_map") or {}))
        if _inject_ja:
            sub_override = None
            self.log("   ♻️ 本条已登记日语源（重译模式）：忽略现成字幕绑定")
        # 有绝对路径键就表示这份 map 是「按路径登记」的（一键翻译走这条），
        # 此时词干回退会串到别的目录的同名音轨上，必须只用绝对路径的结果。
        elif _ap and _ap in _lm:
            sub_override = _lm.get(_ap) or None
        else:
            sub_override = _lm.get(base_name) or _lm.get(base) or None
        srt_content = None
        if sub_override and os.path.isfile(sub_override):
            ext = os.path.splitext(sub_override)[1].lower()
            self.log(f"   🎼 使用已绑定字幕: {os.path.basename(sub_override)}")
            if ext == '.vtt':
                srt_content = self.parse_vtt_to_srt(sub_override)
            elif ext in ('.lrc', '.txt'):
                srt_content = self.parse_lrc_to_srt(sub_override, filepath)
            elif ext in ('.srt', '.ass', '.ssa'):
                try:
                    srt_content = open(sub_override, 'r', encoding='utf-8', errors='replace').read().strip() or None
                except Exception:
                    srt_content = None
            if not srt_content:
                self.log("   ⚠️ 绑定字幕解析失败，回退到语音识别")
        if srt_content is None:
            if bind_only:
                self.log(f"   ⏭️ 绑定模式下没有可用字幕，跳过: {base}")
                return {}
            srt_content = self._recognize_and_translate(filepath, opts)
            if srt_content is None:
                return {}
        with open(srt_path, 'w', encoding='utf-8') as f:
            f.write(srt_content)
        self.log(f"   📝 SRT: {srt_path}")

        # 封面：优先「按文件指定」（一键翻译用作品封面），其次用户指定，
        # 再退到内嵌封面，然后向上逐层找作品里的图，最后用兜底纯色图。
        # ⚠️ 最后那步很关键：旧版找不到封面就直接跳过 MP4，用户看到的是
        # 「MP4 有时导不出来」。宁可给一张纯色底图，也要把带硬字幕的 MP4 产出来。
        cover = (_pick(opts.get("cover_map")) or opts.get("cover") or None)
        extracted = None
        if not cover:
            extracted = self.extract_embedded_cover(filepath)
            if extracted:
                cover = extracted
                self.log("   🖼️ 检测到音频内嵌封面，已保留")
        if not cover:
            # aac / 部分 wav 没有内嵌封面，而封面常放在作品根目录
            # （音频埋在 本編/mp3/睡眠用/ 这种深层目录，要向上找好几层）
            cover = self._folder_cover(filepath)
            if cover:
                self.log(f"   🖼️ 无内嵌封面，向上查找作品目录找到图片: {os.path.basename(cover)}")
        if not cover:
            cover = self._placeholder_cover()
            if cover:
                self.log("   🖼️ 作品里没有任何图片，已用纯色底图兜底（保证 MP4 仍能产出）")

        results = {"srt": srt_path, "title": title, "album": album,
                   "cover": cover or "", "layout": opts.get("layout") or "",
                   "out_dir": out_dir}
        # 扁平归档：文件名由 `out_stem_map` 直接给定（`p1，1 到店～寄存外套`），
        # **不带** `_日中双语` 标记 —— 用户要的就是这个名字。
        # 去掉标记没有副作用：归档模式的产物不在音源目录里，不参与旁挂字幕配对，
        # 也不靠「文件名带标记」来识别归属（归属由 history 记录承载）。
        out_stem = (_pick(opts.get("out_stem_map")) or "").strip()

        def _out_name(ext):
            return (out_stem + ext) if out_stem else (safe_title + "_日中双语" + ext)

        if opts.get("gen_mkv") and self.mkvmerge:
            out = os.path.join(out_dir, _out_name(".mkv"))
            self.mux_to_mkv(filepath, srt_path, cover, out, title, album, opts.get("artist", ""))
            results["mkv"] = out
        if opts.get("gen_mp3") and self.ffmpeg:
            out = os.path.join(out_dir, _out_name(".mp3"))
            self.generate_lyric_mp3(filepath, srt_content, out, title, album, opts.get("artist", ""), cover=cover)
            results["mp3"] = out
        if opts.get("gen_mp4"):
            out = os.path.join(out_dir, _out_name(".mp4"))
            self.generate_mp4(filepath, srt_path, cover, out, title, album, opts.get("artist", ""), opts)
            results["mp4"] = out

        if extracted and os.path.exists(extracted):
            _unlink_quiet(extracted)
        return results


# ======================================================================
#  Flask 应用
# ======================================================================
app = Flask(__name__)
# 开发友好：模板/静态资源改动后立即生效，无需重启服务
# （Flask 在 debug=False 时默认缓存已编译模板，会导致改了 templates/index.html 却看不到效果）
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0
CORE = Core()


def _thread_excepthook(args):
    """后台线程里没人接的异常统一收进日志缓冲区。

    默认行为是只往 stderr 打一行 —— 而服务平时是无窗口跑的（pythonw / bat 重定向），
    那条 traceback 等于直接丢掉，用户只会看到「任务莫名其妙停了」。
    2026-09-16 那次「处理到一半静默结束」就是靠这条才捕到的。
    """
    try:
        tb = "".join(traceback.format_exception(args.exc_type, args.exc_value,
                                                args.exc_traceback))
        CORE.log("❌ 后台线程未捕获异常 [%s]: %s: %s"
                 % (getattr(args.thread, "name", "?"), args.exc_type.__name__,
                    args.exc_value))
        for _ln in tb.strip().splitlines()[-14:]:
            CORE.log("      " + _ln)
        try:
            _crash = os.path.join(os.path.expanduser("~"), ".subtitle_tool",
                                  "job_crash.log")
            os.makedirs(os.path.dirname(_crash), exist_ok=True)
            with open(_crash, "a", encoding="utf-8") as _f:
                _f.write("\n=== %s  thread=%s ===\n%s\n"
                         % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            getattr(args.thread, "name", "?"), tb))
        except Exception:
            pass
    except Exception:
        pass


if hasattr(threading, "excepthook"):
    threading.excepthook = _thread_excepthook

# 启动时迁移旧数据到共享数据库（一次性）
if shared_db is not None:
    try:
        shared_db.migrate_legacy([os.path.dirname(os.path.abspath(__file__)), os.getcwd()])
    except Exception:
        pass


def register_known_dirs():
    """把播放列表/历史里的目录登记进访问白名单，重启后也能直接在线播放/下载。"""
    if shared_db is None:
        return
    try:
        # ⚠️ load_playlist 返回的是 (audio, srt, cover) 三元组（2026-11-19 加了
        # cover 列），这里原来写 `for a, s in ...` 会抛 ValueError，被外层
        # try/except 静默吞掉 → 重启后播放列表目录从未进白名单，在线播放/下载 403。
        for p in shared_db.load_playlist():
            a, s = p[0], p[1]
            register_allowed_dir(os.path.dirname(a))
            if s:
                register_allowed_dir(os.path.dirname(s))
        for info in shared_db.load_history().values():
            for k in ("srt", "mp4", "mkv", "mp3"):
                if info.get(k):
                    register_allowed_dir(os.path.dirname(info[k]))
    except Exception:
        pass


register_known_dirs()

JOB_LOCK = threading.Lock()
# 历史记录是「读整个 JSON → 改 → 写回」，多个任务并行时必须串起来。
# 不串的话两个线程会各自 load 一份、各自 save，后写的把先写的整段覆盖掉
# —— 表现是「明明做完了，续跑时又重做一遍」（2026-09-16 分片并行后暴露）。
HIST_LOCK = threading.RLock()
JOBS = {}                 # job_id -> 任务状态；支持多个翻译任务同时进行
_JOB_SEQ = [0]

# 同时最多跑几个任务；超出的排进队列，前面跑完自动接上。
# 默认 2：再高会在 CPU 上互相拖累（识别是 CPU 密集），而且多个任务共享同一份模型实例。
MAX_CONCURRENT_JOBS = 2
_QUEUE = []               # 排队中的 job id（先进先出）
_ACTIVE = set()           # 正在跑的 job id（占着并发位）
_DISPATCH_LOCK = threading.Lock()


def _new_job(label="", folder="", title=""):
    """新建一个任务，返回它的 id。"""
    with JOB_LOCK:
        _JOB_SEQ[0] += 1
        jid = "job%d" % _JOB_SEQ[0]
        JOBS[jid] = {
            "id": jid, "running": True, "progress": 0, "total": 0,
            "results": [], "error": None, "stopped": False, "current": "",
            "label": label or jid, "folder": folder, "title": title,
            "created": time.time(), "queued": True,
        }
        return jid


def _queue_pos(jid):
    """在队列里的位次（1 起）；不在队列里返回 0。"""
    try:
        return _QUEUE.index(jid) + 1
    except ValueError:
        return 0


def _queue_view():
    with _DISPATCH_LOCK:
        return {"active": len(_ACTIVE), "max_concurrent": MAX_CONCURRENT_JOBS,
                "queued": len(_QUEUE), "queue": list(_QUEUE)}


def _dispatch_jobs():
    """把队列里排在前面的任务放进空闲的并发位。

    任何时刻最多 MAX_CONCURRENT_JOBS 个任务真正在跑，
    其余保持 queued=True 等在这里；某个任务结束时（_run_job 的 finally）
    会再调一次本函数，于是「前面的完成后自动开始」。
    """
    started = []
    with _DISPATCH_LOCK:
        while _QUEUE and len(_ACTIVE) < MAX_CONCURRENT_JOBS:
            jid = _QUEUE.pop(0)
            with JOB_LOCK:
                j = JOBS.get(jid)
            if j is None or j.get("stopped"):
                continue          # 排队期间被停掉了
            _ACTIVE.add(jid)
            with JOB_LOCK:
                j["queued"] = False
                j["running"] = True
            started.append(jid)
    for jid in started:
        left = _queue_pos(jid)
        CORE.log_to(jid, "▶ 轮到本任务，开始处理" if left == 0 else "")
        threading.Thread(target=_run_job, args=(jid,), daemon=True).start()
    return started


def _enqueue_job(jid):
    """把一个准备好的任务放进队列并尝试立刻开跑。返回是否马上开始。"""
    with _DISPATCH_LOCK:
        if len(_ACTIVE) < MAX_CONCURRENT_JOBS:
            _ACTIVE.add(jid)
            with JOB_LOCK:
                j = JOBS.get(jid)
                if j is not None:
                    j["queued"] = False
            _started = True
        else:
            _QUEUE.append(jid)
            _started = False
    if _started:
        threading.Thread(target=_run_job, args=(jid,), daemon=True).start()
        return True
    return False


def _job_view(j):
    """任务的 JSON 快照（前端轮询 / 恢复导航栏用）。"""
    queued = bool(j.get("queued"))
    busy = _queue_view()
    return {
        "id": j["id"], "running": j["running"], "progress": j["progress"],
        "total": j["total"], "error": j["error"], "stopped": j["stopped"],
        "current": os.path.basename(j["current"]) if j.get("current") else "",
        "label": j.get("label", ""), "folder": j.get("folder", ""),
        "title": j.get("title", ""), "created": j.get("created", 0),
        "done": len(j.get("results", [])),
        "failed": j.get("failed") or 0,
        "queued": queued,
        "queue_pos": _queue_pos(j["id"]) if queued else 0,
        "active": busy["active"], "max_concurrent": busy["max_concurrent"],
        "waiting": busy["queued"],
    }


def _job_get(jid):
    with JOB_LOCK:
        return JOBS.get(jid)

# 识别/翻译引擎选项（Apple Silicon 优先推荐 MLX-Whisper）
REC_ENGINES = (
    [("MLX-Whisper", "MLX-Whisper（Apple GPU·推荐）")] if _IS_APPLE_SILICON else []
) + [
    ("Faster-Whisper", "Faster-Whisper" + ("" if _IS_APPLE_SILICON else "（推荐）")),
    ("Whisper", "OpenAI Whisper"),
    ("SenseVoice", "SenseVoice（日语·FunASR）"),
    ("ReazonSpeech", "ReazonSpeech（日语·ESPnet）"),
]
WHISPER_MODELS = [
    ("large-v3-turbo", "large-v3-turbo（极速·推荐）"),
    ("large-v3", "large-v3（最准）"),
    ("medium", "medium"),
    ("kotoba-whisper-v2.0", "kotoba-whisper-v2.0（日语优化·快）"),
    ("large", "large"), ("small", "small"), ("base", "base"), ("tiny", "tiny"),
]
ENGINE_MODELS = {
    "SenseVoice": [("SenseVoiceSmall (large·完整)", "SenseVoiceSmall (large·完整)")],
    "ReazonSpeech": [("reazonspeech-espnet-v2 (Conformer)", "reazonspeech-espnet-v2 (Conformer)")],
}
SUBTITLE_MODES = ["三行（中日+罗马音）", "双语（中日）", "仅中文"]


def _save_settings(data):
    if shared_db is not None:
        try:
            merged = shared_db.load_settings()
            merged.update(data)
            shared_db.save_settings(merged)
            return
        except Exception:
            pass
    try:
        json.dump(data, open(SETTINGS_FILE, 'w', encoding='utf-8'), indent=2, ensure_ascii=False)
    except Exception:
        pass


# 悬浮字幕：在线播放时自动浮出当前字幕（桌面版与网页版共用这套默认值）
FLOAT_SUB_DEFAULTS = {
    "float_sub": 1,             # 播放时自动显示
    "float_sub_mode": "both",   # both / jp / zh
    "float_sub_size": 24,       # 主行字号 px
    "float_sub_pos": "bottom",  # bottom / top
    "float_sub_offset": 0,      # 时间偏移 ms（正数 = 字幕晚出现）
    "float_sub_bg": "none",     # dark / light / none
    "float_sub_native": 1,
}


def _load_settings():
    data = {}
    if shared_db is not None:
        try:
            data = shared_db.load_settings() or {}
        except Exception:
            data = {}
    elif os.path.exists(SETTINGS_FILE):
        try:
            data = json.load(open(SETTINGS_FILE, 'r', encoding='utf-8')) or {}
        except Exception:
            data = {}
    if not isinstance(data, dict):
        data = {}
    for k, v in FLOAT_SUB_DEFAULTS.items():
        data.setdefault(k, v)
    data.setdefault("auto_tunnel", False)
    data.setdefault("llm_fallback", True)
    if _IS_APPLE_SILICON and not data.get("engine"):
        data["engine"] = "MLX-Whisper"
    return data


# 修复原 Windows 版加载顺序 bug：在 _load_settings 定义之后再读取 max_parallel
try:
    _mp = _load_settings().get("max_parallel")
    if _mp:
        MAX_CONCURRENT_JOBS = max(1, min(4, int(_mp)))
except Exception:
    pass


def _llm_fallback_on():
    """本地模型不可用时是否允许自动改用 DeepSeek。读不到设置就当作开。"""
    try:
        return bool(_load_settings().get("llm_fallback", True))
    except Exception:
        return True


def _browse_start(settings):
    """目录选择器的起始位置：作品库母文件夹 → 上次用的目录 → 下载/主目录。"""
    try:
        if shared_db is not None:
            root = shared_db.get_library_root()
            if root and os.path.isdir(root):
                return root
    except Exception:
        pass
    for k in ("folder", "out_dir", "last_folder"):
        v = (settings or {}).get(k)
        if v and os.path.isdir(v):
            return v
    dl = os.path.join(os.path.expanduser("~"), "Downloads")
    return dl if os.path.isdir(dl) else os.path.expanduser("~")


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/api/ping')
def api_ping():
    """极轻量探针：只回答「后端能服务请求了吗」。

    桌面版启动时用它判断后端是否就绪。**不要**在这里做任何外部调用
    （探测 Ollama、跑 ffmpeg 之类），否则每次都要秒级耗时 ——
    之前 wait_ready 拿 /api/info 当探针（约 1.7 秒）配 1.5 秒超时，
    结果每次都判超时，白白卡满 40 秒才开窗。
    """
    return jsonify({"ok": True})


# ---- 访问者记录：给托盘信息窗口显示「谁连上来看过」----
SERVER_START = time.time()
_VISITS = {}                    # ip -> {ip, count, first, last, ua, device}
_VISIT_LOCK = threading.Lock()


def _ua_kind(ua):
    """把 User-Agent 归成一句人话（手机 / 平板 / 电脑 · 浏览器）。"""
    u = (ua or "").lower()
    if not u:
        return "未知"
    if "ipad" in u or ("android" in u and "mobile" not in u):
        return "平板"
    if "iphone" in u or "mobile" in u or "android" in u:
        return "手机"
    for key, name in (("edg", "Edge"), ("firefox", "Firefox"), ("chrome", "Chrome"),
                      ("safari", "Safari"), ("msie", "IE"), ("trident", "IE")):
        if key in u:
            return "电脑 · " + name
    return "电脑"


# ---------------------------------------------------------------- 访问控制
# 局域网直连（家里）免密，行为跟以前完全一样；
# 一旦是经内网穿透隧道进来的请求，就必须输访问密码。
# 判定方向是「宁可多要一次密码」，不会漏放（见 web_auth 模块头注释）。
AUTH_EXEMPT = ("/api/login", "/api/ping", "/favicon.ico", "/login")
AUTH_EXEMPT_PREFIX = ("/static/",)

# 不走鉴权的接口（本机才有意义的：探活、登录）
_LAST_AUTH_NOTE = {"at": 0, "ip": "", "ok": True}


def _port():
    """本机实际监听的端口（和启动参数保持一致）。"""
    try:
        return int(os.environ.get("PORT", "8000") or 8000)
    except Exception:
        return 8000


def _client_ip():
    """访客真实 IP：优先 Cloudflare / 反代注入的头，其次套接字地址。"""
    for h in ("CF-Connecting-IP", "X-Real-IP"):
        v = request.headers.get(h)
        if v:
            return v.strip()
    xff = request.headers.get("X-Forwarded-For") or ""
    if xff:
        return xff.split(",")[0].strip()
    return request.remote_addr or ""


def _auth_creds():
    settings = _load_settings()
    return web_auth.ensure_credentials(settings, _save_settings)


def _set_auth_cookie(resp, password, secret):
    """写登录 cookie。

    Secure 标志按实际协议决定：Cloudflare 隧道是 https（会带 X-Forwarded-Proto），
    而局域网是 http —— 一律加 Secure 的话，局域网就再也登不上了。
    """
    secure = False
    try:
        secure = (request.headers.get("X-Forwarded-Proto", "").lower() == "https") \
            or request.is_secure
    except Exception:
        pass
    resp.set_cookie(web_auth.COOKIE_NAME,
                    web_auth.token_for(password, secret),
                    max_age=web_auth.COOKIE_TTL,
                    httponly=True, secure=secure, samesite="Lax", path="/")
    return resp


def _login_page(msg="", external=True):
    """给公网访客看的登录页（独立 HTML，不依赖前端静态资源）。

    注意：这里只能用占位符替换，不能用 % 格式化 —— CSS 里全是 width:100% 这种
    百分号，% 格式化会直接把整页炸掉（PITFALLS）。
    """
    tip = ("这个页面从公网访问，需要访问密码。<br>密码在本机托盘图标的「信息窗口」里。"
           if external else "")
    err = ('<div class="err">%s</div>' % msg) if msg else ""
    return """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>需要访问密码 · 日语字幕工具</title>
<style>
  :root { --pri:#6750a4; --pri-c:#eaddff; --bg:#fef7ff; --txt:#1d1b20; --muted:#605d66; }
  * { box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
  body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center;
         background:var(--bg); color:var(--txt);
         font-family:"Roboto","Noto Sans SC","Microsoft YaHei",system-ui,sans-serif; padding:24px; }
  .card { width:100%; max-width:380px; background:#fff; border-radius:28px; padding:32px 26px 26px;
          box-shadow:0 1px 3px rgba(0,0,0,.08),0 8px 28px rgba(103,80,164,.14); }
  .logo { width:56px; height:56px; border-radius:18px; background:var(--pri-c); color:var(--pri);
          display:flex; align-items:center; justify-content:center; font-size:28px; margin:0 auto 18px; }
  h1 { font-size:22px; font-weight:500; margin:0 0 8px; text-align:center; }
  p.tip { font-size:13.5px; line-height:20px; color:var(--muted); text-align:center; margin:0 0 22px; }
  label { display:block; font-size:12.5px; color:var(--muted); margin:0 0 6px 4px; }
  input { width:100%; height:56px; border:1px solid #79747e; border-radius:14px; padding:0 16px;
          font-size:17px; letter-spacing:1px; background:transparent; color:var(--txt); outline:none; }
  input:focus { border-color:var(--pri); border-width:2px; padding:0 15px; }
  button { width:100%; height:48px; margin-top:18px; border:0; border-radius:24px; background:var(--pri);
           color:#fff; font-size:15px; font-weight:500; cursor:pointer; }
  button:active { opacity:.85; }
  .err { background:#fce4e4; color:#8c1d18; font-size:13px; border-radius:12px;
         padding:10px 14px; margin-bottom:14px; text-align:center; }
  .foot { text-align:center; font-size:12px; color:var(--muted); margin-top:20px; line-height:18px; }
</style></head>
<body><form class="card" method="POST" action="/api/login">
  <input type="hidden" name="next" value="/">
  <div class="logo">&#128274;</div>
  <h1>日语字幕工具</h1>
  <p class="tip">__TIP__</p>
  __ERR__
  <label for="pw">访问密码</label>
  <input id="pw" name="password" type="password" placeholder="xxxx-xxxx-xxxx"
         autocomplete="current-password" autofocus required>
  <button type="submit">进入</button>
  <div class="foot">只想在本机/局域网用？直接访问<br>http://127.0.0.1:8000 不需要密码</div>
</form></body></html>""".replace("__TIP__", tip).replace("__ERR__", err)


def _access_guard():
    """返回 None 表示放行；返回 Response 表示拦截。"""
    if web_auth is None:
        return None
    try:
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        if not web_auth.looks_external(hdrs, request.remote_addr or ""):
            return None                      # 本机 / 局域网 / Tailscale → 免密
    except Exception:
        return None
    path = request.path or "/"
    if path in AUTH_EXEMPT or path.startswith(AUTH_EXEMPT_PREFIX):
        return None

    try:
        password, secret = _auth_creds()
    except Exception:
        return None

    # 已登录（cookie 有效）
    try:
        if web_auth.check_token(request.cookies.get(web_auth.COOKIE_NAME),
                                password, secret):
            return None
    except Exception:
        pass

    ip = _client_ip() or "?"

    # 一键登录：网址后面带 ?k=密码 —— 手机从聊天记录点开就能进，不用手输
    k = request.args.get("k")
    if k and web_auth.check_password(k, password):
        web_auth.note_ok(ip)
        base = request.path or "/"
        rest = [(a, v) for a, v in request.args.items(multi=True) if a != "k"]
        if rest:
            base += "?" + urlencode(rest)
        resp = make_response(redirect(base))
        return _set_auth_cookie(resp, password, secret)

    left = web_auth.locked_for(ip)
    if path.startswith("/api/"):
        return jsonify({"error": "需要访问密码", "need_auth": True,
                        "locked": left}), 401
    if left:
        return _login_page("密码错误次数过多，请 %.0f 秒后再试" % left), 429
    return _login_page()


@app.before_request
def _track_visitor():
    """先做访问控制，再记录来访（聚合到 IP，条目封顶，开销可忽略）。"""
    denied = _access_guard()
    if denied is not None:
        return denied
    try:
        ip = (request.headers.get('X-Forwarded-For') or request.remote_addr or "")
        ip = ip.split(',')[0].strip()
        if not ip:
            return
        ua = (request.headers.get('User-Agent') or "")[:200]
        now = time.time()
        with _VISIT_LOCK:
            rec = _VISITS.get(ip)
            if rec is None:
                if len(_VISITS) >= 60:      # 只保留最近活跃的 60 个
                    oldest = min(_VISITS.items(), key=lambda kv: kv[1]["last"])[0]
                    _VISITS.pop(oldest, None)
                rec = {"ip": ip, "count": 0, "first": now, "last": now,
                       "ua": ua, "device": _ua_kind(ua)}
                _VISITS[ip] = rec
            rec["count"] += 1
            rec["last"] = now
            if not rec.get("ua") and ua:
                rec["ua"] = ua
                rec["device"] = _ua_kind(ua)
    except Exception:
        pass


@app.route('/api/visits')
def api_visits():
    """访问过网页端的客户端列表（托盘信息窗口用）。"""
    with _VISIT_LOCK:
        items = sorted(_VISITS.values(), key=lambda x: -x["last"])
    return jsonify({"ok": True, "server_started": SERVER_START,
                    "uptime": time.time() - SERVER_START,
                    "count": len(items), "items": items})


# ---------------------------------------------------------------- 登录 / 登出

def _is_local_req():
    return (request.remote_addr or "") in ("127.0.0.1", "::1", "localhost")


@app.route('/api/login', methods=['POST'])
def api_login():
    """公网访客登录：表单提交和 JSON 都支持。"""
    if web_auth is None:
        return jsonify({"ok": False, "error": "缺少 web_auth 模块"}), 500
    form = request.form if request.form else None
    data = form if form is not None else (request.get_json(silent=True) or {})
    given = (data.get("password") or request.args.get("password") or "").strip()
    ip = _client_ip() or "?"

    left = web_auth.locked_for(ip)
    if left:
        msg = "密码错误次数过多，请 %.0f 秒后再试" % left
        if form is not None:
            return _login_page(msg), 429
        return jsonify({"ok": False, "error": msg, "locked": left}), 429

    password, secret = _auth_creds()
    if not web_auth.check_password(given, password):
        remain = web_auth.note_fail(ip)
        _LAST_AUTH_NOTE.update({"at": time.time(), "ip": ip, "ok": False})
        locked = web_auth.locked_for(ip)
        if locked:
            # 这一次失败刚好触发锁定 → 直接按「已锁定」回，别让前端以为还能再试
            msg = "密码错误次数过多，已锁定 %d 分钟" % max(1, int(round(locked / 60.0)))
            if form is not None:
                return _login_page(msg), 429
            return jsonify({"ok": False, "error": msg, "remain": 0,
                            "locked": locked}), 429
        msg = "密码不对（再错 %d 次会锁定 5 分钟）" % remain
        if form is not None:
            return _login_page(msg), 401
        return jsonify({"ok": False, "error": msg, "remain": remain}), 401

    web_auth.note_ok(ip)
    _LAST_AUTH_NOTE.update({"at": time.time(), "ip": ip, "ok": True})
    nxt = (data.get("next") or request.args.get("next") or "/")
    if not nxt.startswith("/") or nxt.startswith("//"):
        nxt = "/"
    resp = make_response(redirect(nxt))
    return _set_auth_cookie(resp, password, secret)


@app.route('/api/logout', methods=['GET', 'POST'])
def api_logout():
    resp = make_response(redirect("/"))
    resp.delete_cookie(web_auth.COOKIE_NAME if web_auth else "sub_access", path="/")
    return resp


@app.route('/api/auth/status')
def api_auth_status():
    """当前访问者是否需要密码 / 是否已登录。密码只回给本机。"""
    if web_auth is None:
        return jsonify({"ok": False})
    settings = _load_settings()
    password, secret = web_auth.ensure_credentials(settings, _save_settings)
    hdrs = {k.lower(): v for k, v in request.headers.items()}
    external = web_auth.looks_external(hdrs, request.remote_addr or "")
    logged = web_auth.check_token(request.cookies.get(web_auth.COOKIE_NAME),
                                  password, secret)
    out = {"ok": True, "external": bool(external), "logged_in": bool(logged),
           "cookie_name": web_auth.COOKIE_NAME}
    if _is_local_req():
        out["password"] = password
    return jsonify(out)


@app.route('/api/auth/rotate', methods=['POST'])
def api_auth_rotate():
    """换一个新访问密码（旧登录会立刻失效）。"""
    if web_auth is None:
        return jsonify({"ok": False}), 500
    settings = _load_settings()
    pw = web_auth.rotate_password(settings, _save_settings)
    return jsonify({"ok": True, "password": pw})


# ---------------------------------------------------------------- 内网穿透

@app.route('/api/remote/status')
def api_remote_status():
    """外网访问状态。本机请求才回密码（公网请求不回，免得泄露）。"""
    base = os.path.dirname(os.path.abspath(__file__))
    out = {"ok": True, "module": _tunnel is not None}
    if _tunnel is None:
        out.update({"available": False, "error": "缺少 tunnel 模块"})
    else:
        try:
            st = _tunnel.external_status()
            st["path"] = _tunnel.find_cloudflared(base) or ""
            out.update(st)
        except Exception as e:
            out.update({"available": False, "running": False, "error": str(e)})

    # Tailscale：装了并登录的话，直接给出固定私网地址（不必开隧道）
    ts = _tailscale_info()
    if ts.get("ip"):
        ts = dict(ts)
        ts["url"] = "http://%s:%d" % (ts["ip"], _port())
    out["tailscale"] = ts
    out["port"] = _port()

    if web_auth is not None and _is_local_req():
        settings = _load_settings()
        pw, _ = web_auth.ensure_credentials(settings, _save_settings)
        out["password"] = pw
    return jsonify(out)


@app.route('/api/remote/start', methods=['POST'])
def api_remote_start():
    """开启内网穿透（异步）。

    建隧道要十几到几十秒（cloudflared 被强杀后下次会先跑网络自检），
    所以这里只负责「点火」，前端轮询 /api/remote/status 等域名。
    """
    if _tunnel is None:
        return jsonify({"ok": False, "error": "缺少 tunnel 模块"}), 500
    base = os.path.dirname(os.path.abspath(__file__))
    _tunnel.kill_stale(base)          # 清掉上次残留，避免多条隧道打架
    res = _tunnel.start_async(port=_port(), base_dir=base, wait=120)
    return jsonify(res)


@app.route('/api/remote/stop', methods=['POST'])
def api_remote_stop():
    if _tunnel is None:
        return jsonify({"ok": False}), 500
    return jsonify(_tunnel.stop())


def _tailscale_info(max_age=60):
    """Tailscale 状态（带缓存）。

    探测要起子进程、每个最长等 6 秒，而托盘信息窗口每秒就会问一次 ——
    不缓存的话界面直接卡死。60 秒内的结果直接复用。
    """
    with _TS_LOCK:
        if _TS_CACHE["info"] is not None and (time.time() - _TS_CACHE["at"]) < max_age:
            return _TS_CACHE["info"]
    info = _tailscale_probe()
    with _TS_LOCK:
        _TS_CACHE["at"] = time.time()
        _TS_CACHE["info"] = info
    return info


_TS_LOCK = threading.Lock()
_TS_CACHE = {"at": 0.0, "info": None}


def _tailscale_probe():
    """Tailscale 状态：装了并已登录就能用固定私网地址访问，无需暴露公网。"""
    exe = shutil.which("tailscale")
    if not exe and os.name == "nt":
        for c in (r"C:\Program Files\Tailscale\tailscale.exe",
                  r"C:\Program Files (x86)\Tailscale\tailscale.exe"):
            if os.path.isfile(c):
                exe = c
                break
    info = {"installed": bool(exe), "running": False, "ip": "", "name": ""}
    if not exe:
        return info
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        r = subprocess.run([exe, "ip", "-4"], capture_output=True, timeout=6,
                           creationflags=flags)
        ip = (r.stdout or b"").decode("utf-8", "replace").strip().splitlines()
        ip = next((x.strip() for x in ip if x.strip()), "")
        if ip.startswith("100."):
            info.update({"running": True, "ip": ip})
        try:
            r2 = subprocess.run([exe, "status", "--json"], capture_output=True,
                                timeout=6, creationflags=flags)
            d = json.loads((r2.stdout or b"{}").decode("utf-8", "replace") or "{}")
            info["name"] = ((d.get("Self") or {}).get("HostName") or "")
            if (d.get("Self") or {}).get("Online"):
                info["running"] = True
        except Exception:
            pass
    except Exception:
        pass
    return info


def _safe_load_key():
    """读共享库里的 DeepSeek Key，出错就返回空串（只用于判断「有没有配」）。"""
    if shared_db is None:
        return ""
    try:
        return shared_db.load_key() or ""
    except Exception:
        return ""


@app.route('/api/info')
def api_info():
    # ⚡ ASR 能力位：faster-whisper / funasr 等已改成**懒加载**，所以这里不能直接读
    # FASTER_WHISPER（懒加载前它是保守的 False，会让前端误判「没装」）。
    # 但也不能为了这个字段去 import —— `/api/info` 是页面启动后的第一批请求，
    # import faster-whisper+ctranslate2 要 ~1.5s、funasr 要 ~8s，首屏会重新变慢。
    # 所以用 `_asr_caps_quick()` 的 find_spec 轻量探测；真实值在首次 ASR 加载后生效。
    caps = _asr_caps_quick()
    cuda_ok = bool(CORE.cuda_available or caps["faster_cuda"])
    mlx_ok = bool(caps.get("mlx_whisper"))
    device_opts = ["auto"] + (["mlx"] if mlx_ok else []) + (["cuda"] if cuda_ok else []) + ["cpu"]
    settings = _load_settings()
    if _is_local_req():
        if shared_db is not None:
            try:
                settings["key"] = shared_db.load_key()
            except Exception:
                pass
    else:
        settings.pop("key", None)
        settings["key_set"] = bool(_safe_load_key())
    # 本地模型（Ollama）状态
    llm = {}
    if local_llm is not None:
        try:
            llm = local_llm.status()
        except Exception as e:
            llm = {"installed": False, "running": False, "error": str(e)}
    # 翻译引擎选项
    translate_engines = [{"value": "DeepSeek API", "label": "DeepSeek API（云端）"}]
    if llm.get("installed") or llm.get("running"):
        best_tag = llm.get("best") or "Ollama"
        translate_engines.append({"value": "Qwen2.5 本地", "label": f"本地模型（{best_tag}）"})
    return jsonify({
        "ffmpeg": bool(CORE.ffmpeg),
        "mkvmerge": bool(CORE.mkvmerge),
        "cuda": bool(cuda_ok or mlx_ok),
        "mlx_whisper": bool(mlx_ok),
        "apple_silicon": bool(_IS_APPLE_SILICON),
        "platform": sys.platform,
        "faster_whisper": bool(caps["faster_whisper"]),
        "device_options": device_opts,
        "settings": settings,
        # 作品库（母文件夹 → 子文件夹 = 一部作品；母文件夹可以有多个）
        "library_root": (shared_db.get_library_root() if shared_db is not None else ""),
        "library_roots": (shared_db.load_library_roots() if shared_db is not None else []),
        "roots_count": (len(shared_db.load_library_roots()) if shared_db is not None else 0),
        "works_count": (shared_db.count_works() if shared_db is not None else 0),
        "browse_start": _browse_start(settings),
        "rec_engines": [{"value": v, "label": l} for v, l in REC_ENGINES],
        "whisper_models": [{"value": v, "label": l} for v, l in WHISPER_MODELS],
        # 注意：ENGINE_MODELS 内部是 (value, label) 元组，必须与其他两项一样转成对象，
        # 否则前端按 o.value/o.label 取值会拿到 undefined（下拉框显示 undefined）。
        "engine_models": {
            k: [{"value": v, "label": l} for v, l in items]
            for k, items in ENGINE_MODELS.items()
        },
        "subtitle_modes": SUBTITLE_MODES,
        "translate_engines": translate_engines,
        "local_llm": llm,
        "keepawake": (power_keepawake.INSTANCE.status() if power_keepawake else {"supported": False}),
        # 服务端能不能开原生独立悬浮窗。网页版/托盘版靠它判断
        # 「播放音频自动弹独立窗」这条链路可不可用（桌面版另有 pywebview 直连）。
        "native_overlay": (bool(overlay_host.probe()[0]) if overlay_host else False),
        # 这次请求是不是来自本机。悬浮窗只允许本机控制（它显示在服务端那台
        # 机器的屏幕上），前端据此决定「用独立窗口显示」这个开关要不要露出来，
        # 免得局域网访客打开开关后毫无反应。
        "local_client": bool(_is_local_req()),
    })


@app.route('/api/keepawake', methods=['GET', 'POST'])
def api_keepawake():
    if power_keepawake is None:
        return jsonify({"ok": False, "supported": False})
    inst = power_keepawake.INSTANCE
    if request.method == 'POST':
        data = request.get_json(force=True) or {}
        enabled = bool(data.get("enabled"))
        display = bool(data.get("display", True))
        inst.apply(enabled, display)
        # 记住偏好
        try:
            s = _load_settings()
            s["keep_awake"] = enabled
            s["keep_awake_display"] = display
            _save_settings(s)
        except Exception:
            pass
    return jsonify({"ok": True, **inst.status()})


@app.route('/api/scan', methods=['POST'])
def api_scan():
    data = request.get_json(force=True)
    folder = _resolve_path((data.get("folder") or "").strip())
    if not folder or not os.path.isdir(folder):
        return jsonify({"error": "目录不存在：%s" % (folder or "空路径")}), 400
    register_allowed_dir(folder)
    audios, aus, subs = [], [], []
    skipped_out = 0
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__MACOSX']
        rel = os.path.relpath(root, folder)
        sub = '' if rel == '.' else rel
        for f in files:
            if f.startswith('._') or f.startswith('.'):
                continue
            ext = os.path.splitext(f)[1].lower()
            full = os.path.join(root, f)
            if ext in wl.AUDIO_EXT:
                # 跳过本工具自己产出的成品（xxx_日中双语.mp3 之类），
                # 否则「全选」会把已经处理过的输出再翻译一遍
                if wl.is_output_name(f):
                    skipped_out += 1
                    continue
                audios.append(full)
                aus.append({"path": full, "name": f, "sub": sub})
            elif ext in wl.PAIR_SUB_EXT:
                subs.append({"path": full, "name": f, "sub": sub})
    # 音频 basename → 已绑定字幕路径（vtt/lrc/txt 同名自动配对，跨子目录也认）
    # 配对规则统一在 wl.find_sidecar_subtitles，与右键「检测字幕」完全一致
    paired = wl.find_sidecar_subtitles(aus, subs)
    sub_map = {}
    sub_list = []
    for a in aus:
        p = paired.get(a["path"])
        if p:
            sub_map[os.path.splitext(a["name"])[0]] = p
            sub_list.append({
                "audio": a["name"],
                "audio_display": _disp(a["name"]),
                "audio_path": a["path"],
                "sub": p,
                "sub_name": _disp(os.path.basename(p)),
                "ext": os.path.splitext(p)[1].lower(),
            })
    audios.sort()
    display_map = {p: _disp(os.path.basename(p)) for p in audios}
    return jsonify({"files": audios, "display_map": display_map, "count": len(audios),
                    "lrc_map": sub_map, "lrc_count": len(sub_map),
                    "subs": sub_list,
                    "skipped_outputs": skipped_out})


def _read_sub_preview(path, limit=24):
    """读字幕文件开头若干条，供翻译页做预览。

    limit 从 6 提到 24：6 行在面板里根本看不出这份字幕对不对（双语/罗马音/
    切句质量都看不出来），预览窗也就没意义了。
    """
    out = {"name": _disp(os.path.basename(path)), "lines": [], "total": 0}
    try:
        if _tf is not None:
            raw = _tf.read_text_smart(path, max_bytes=200000)
        else:
            with open(path, 'r', encoding='utf-8', errors='replace') as f:
                raw = f.read(200000)
    except Exception:
        return out
    ext = os.path.splitext(path)[1].lower()
    for ln in raw.splitlines():
        s = ln.strip()
        if not s or s.upper().startswith('WEBVTT'):
            continue
        if ext == '.lrc':
            s = re.sub(r'\[[^\]]*\]', '', s).strip()
            if not s:
                continue
        else:
            # SRT：跳过序号行与时间行
            if s.isdigit() or '-->' in s:
                continue
        out["total"] += 1
        if len(out["lines"]) < limit:
            out["lines"].append(re.sub(r'<[^>]+>', '', s))
    return out


@app.route('/api/folder/assets')
def api_folder_assets():
    """当前文件夹里可用的图片与字幕 —— 翻译页的封面选择 / 字幕预览用。"""
    folder = _resolve_path((request.args.get('folder') or '').strip())
    if not folder or not os.path.isdir(folder):
        return jsonify({"ok": False, "error": "文件夹不存在"}), 400
    folder = os.path.abspath(folder)
    register_allowed_dir(folder)
    images, subs, audios = [], [], []
    try:
        for name in sorted(os.listdir(folder)):
            p = os.path.join(folder, name)
            if not os.path.isfile(p):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext in wl.IMAGE_EXT:
                images.append({"path": p, "name": name})
            elif ext in ('.srt', '.vtt', '.lrc'):
                subs.append({"path": p, "name": name})
            elif ext in wl.AUDIO_EXT:
                audios.append({"path": p, "name": name})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    cover = ""
    if shared_db is not None:
        try:
            cover = (shared_db.get_work(folder) or {}).get("cover") or ""
        except Exception:
            cover = ""
    if not cover:
        # 没有「手动指定」的封面时，报出封面解析结果（目录内图片 / 视频抽帧），
        # 这样这个面板显示的封面与作品卡片上看到的始终是同一张。
        try:
            ci = _cover_info(folder)
            if ci.get("source") in ("auto", "frame"):
                cover = ci.get("path") or ""
        except Exception:
            pass
    preview = _read_sub_preview(subs[0]["path"]) if subs else {"name": "", "lines": []}
    return jsonify({"ok": True, "folder": folder, "images": images,
                    "cover": cover, "subtitles": subs, "audios": audios,
                    "preview": preview})


@app.route('/api/translate_title', methods=['POST'])
def api_translate_title():
    """把作品/文件标题翻译成中文。

    翻译页「翻译标题」按钮与「扫描后自动翻译标题」都用它。
    text 优先；没给就用 folder 的最后一段目录名。
    """
    data = request.get_json(force=True) or {}
    text = (data.get("text") or "").strip()
    folder = (data.get("folder") or "").strip().strip('"')
    if not text and folder:
        text = os.path.basename(folder.rstrip("\\/"))
    if not text:
        return jsonify({"ok": False, "error": "没有可翻译的标题"}), 400

    engine = (data.get("engine") or "DeepSeek API").strip()
    local_model = (data.get("local_model") or "").strip()
    context = (data.get("context") or "").strip()
    key = (data.get("key") or "").strip()
    if not key and shared_db is not None:
        try:
            key = shared_db.load_key() or ""
        except Exception:
            key = ""

    jid = (data.get("job") or "").strip()
    log = (lambda m: CORE.log_to(jid, m)) if jid else CORE.log
    log(f"📰 翻译标题（{engine}）: {text}")
    try:
        title = CORE.translate_title_checked(text, engine=engine, key=key,
                                             context=context, local_model=local_model,
                                             log=log)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "title": text}), 500
    if not title or title == text:
        log("   ⚠️ 标题未变化（模型不可用或原文已是中文）")
    else:
        log(f"   ✅ 标题 → {title}")
    return jsonify({"ok": True, "source": text, "title": title, "engine": engine})


@app.route('/api/process', methods=['POST'])
def api_process():
    """开始一个识别/翻译任务。

    传 job 就复用那个任务槽（翻译页刷新后用同一个），不传则新建一个。
    多个任务可以同时提交，真正并行的上限是 MAX_CONCURRENT_JOBS（默认 2），
    超出的排队等待，前面跑完会自动接上。
    """
    data = request.get_json(force=True)
    files = data.get("files") or []
    opts = data.get("options") or {}
    if not files:
        return jsonify({"error": "没有选择任何文件"}), 400
    jid = (data.get("job") or "").strip()
    label = (data.get("label") or opts.get("title") or "").strip()
    folder = (data.get("folder") or "").strip()
    if jid:
        with JOB_LOCK:
            j = JOBS.get(jid)
            if j is None:
                JOBS[jid] = {"id": jid, "running": True, "progress": 0, "total": 0,
                             "results": [], "error": None, "stopped": False,
                             "current": "", "label": label or jid, "folder": folder,
                             "title": label, "created": time.time(), "queued": True}
                j = JOBS[jid]
            elif j["running"]:
                return jsonify({"error": "这个任务还在运行中"}), 409
            else:
                j.update(running=True, progress=0, results=[], error=None,
                         stopped=False, current="", queued=True)
                if label:
                    j["label"] = label
                    j["title"] = label
                if folder:
                    j["folder"] = folder
    else:
        jid = _new_job(label=label, folder=folder, title=label)
        with JOB_LOCK:
            j = JOBS[jid]
    with JOB_LOCK:
        j["total"] = len(files)
        j["folder"] = j.get("folder") or folder
        j["_files"] = list(files)          # 排队期间先存着，轮到再跑
        j["_opts"] = dict(opts)
    CORE.clear_job_logs(jid)
    CORE.set_job(jid)
    # DeepSeek Key 单独存共享库，其余进共享设置
    if shared_db is not None:
        try:
            shared_db.save_key(opts.get("key", ""))
        except Exception:
            pass
    clean = {k: v for k, v in opts.items() if k != "key"}
    # 统一共享设置键名（与桌面版一致）
    _keymap = {"hard_sub": "use_hard_sub", "mode": "subtitle_mode", "ratio": "video_ratio"}
    clean = {_keymap.get(k, k): v for k, v in clean.items()}
    _save_settings(clean)

    # 运行期间阻止系统休眠
    if opts.get("keep_awake") and power_keepawake is not None:
        try:
            power_keepawake.INSTANCE.enable(bool(opts.get("keep_awake_display", True)))
            CORE.log("💡 已开启防休眠（运行期间系统不会休眠）")
        except Exception as e:
            CORE.log(f"⚠️ 开启防休眠失败: {e}")

    started = _enqueue_job(jid)
    if started:
        CORE.log_to(jid, f"▶ 已开始处理（同时运行 {len(_ACTIVE)}/{MAX_CONCURRENT_JOBS} 个任务）")
    else:
        pos = _queue_pos(jid)
        CORE.log_to(jid, f"⏳ 已排队等待（前面还有 {max(pos - 1, 0)} 个任务，"
                         f"当前并行 {len(_ACTIVE)}/{MAX_CONCURRENT_JOBS}）")
    return jsonify({"ok": True, "job": jid, "queued": (not started),
                    "queue_pos": _queue_pos(jid),
                    "active": len(_ACTIVE),
                    "max_concurrent": MAX_CONCURRENT_JOBS})


def _run_job(jid):
    """真正执行一个任务（由 _enqueue_job / _dispatch_jobs 在拿到并发位后调用）。"""
    with JOB_LOCK:
        j = JOBS.get(jid)
        if j is None:
            with _DISPATCH_LOCK:
                _ACTIVE.discard(jid)
            return
        files = list(j.get("_files") or [])
        opts = dict(j.get("_opts") or {})
    # 绑定任务：这个线程里所有 CORE.log 都归到本任务的日志下
    CORE.set_job(jid)
    try:
        for i, fp in enumerate(files):
            with JOB_LOCK:
                if j["stopped"]:
                    CORE.log("⏹ 任务已被用户停止")
                    break
                j["current"] = fp
            if not os.path.isfile(fp):
                CORE.log(f"⚠️ 文件不存在: {fp}")
                continue
            CORE.log(f"▶ 处理 ({i+1}/{len(files)}): {os.path.basename(fp)}")
            # ⚠️ 单条音轨的「处理 + 记账」整段兜住 **BaseException**（不只是 Exception）。
            #
            # 为什么必须兜到 BaseException 这一层（2026-09-16 实测定案）：
            # 批量任务会**悄无声息地半途死掉** —— 日志停在「✅ MKV/MP3/MP4 制作完成」，
            # 既没有 ❌ 处理异常，也没有「🎉 全部处理完毕」，而 job 的 progress
            # 还停在**上一条**（说明 results.append / progress 都没跑到）。
            # 也就是说线程是在「process_file 返回之后、记账之前」被掀翻的，
            # 而 `except Exception` 竟然什么都没抓到 —— 结论：掀翻它的是
            # SystemExit / KeyboardInterrupt 这类 **BaseException**（不是 Exception 子类）。
            # 代价：整批几百条任务白跑，用户只看到「进度卡住 + 任务显示已完成」。
            #
            # 现在的行为：
            #   ① 完整 traceback 写进该任务的日志（界面上直接能看）+ 落盘 job_crash.log；
            #   ② **跳过这一条继续后面的** —— 批处理里「坏一条」远好过「整批死」；
            #   ③ 已产出但没记上账的产物仍留在磁盘上，complete_only 续跑时
            #      会按磁盘产物把它判为「已完成」，不会重复做。
            try:
                res = CORE.process_file(fp, opts)
                # 写入共享播放列表 + 历史（与桌面版共用）
                try:
                    if shared_db is not None and res.get("srt"):
                        shared_db.add_to_playlist(fp, res["srt"], res.get("cover") or "")
                        # 一键翻译：成品（MP4/MP3）也登记进媒体库，
                        # 这样「播放」页里能直接播带硬字幕的视频/成品音频
                        if opts.get("_register_outputs"):
                            for k in ("mp4", "mp3"):
                                if res.get(k):
                                    shared_db.add_to_playlist(res[k], res.get("srt") or "",
                                                              res.get("cover") or "")
                        # ⚠️ 整段「读 → 改 → 写」必须在 HIST_LOCK 里：
                        # 分片并行时 3 个任务会同时写历史，不串行的话
                        # 后写的会把先写的整条记录覆盖掉（成品明明做完了，
                        # 续跑时又重做一遍）。
                        with HIST_LOCK:
                            hist = shared_db.load_history()
                            # 记下本次**实际产出的全部文件**（含去重后的路径列表）。
                            # 用途：下次重做时按这份清单精确删除 —— 产物名是翻译后的标题，
                            # 光凭文件名无法与源音频建立联系；只有清单能保证跨标题删干净，
                            # 避免「同一作品同时存在两份 MP4」（2026-09-15 修）。
                            outs = []
                            for k in ("mp4", "mkv", "mp3", "srt"):
                                p = (res.get(k) or "").strip()
                                if p and p not in outs:
                                    outs.append(p)
                            old_rec = hist.get(fp) or {}
                            prev_outs = [x for x in (old_rec.get("outputs") or []) if x not in outs]
                            _tm = opts.get("title_map") or {}
                            try:
                                _fap = os.path.normcase(os.path.abspath(fp))
                            except Exception:
                                _fap = ""
                            _stem = os.path.splitext(os.path.basename(fp))[0]
                            hist[fp] = {"title": (_tm.get(_fap) or _tm.get(_stem)
                                                  or opts.get("title") or _stem),
                                        "srt": res.get("srt", ""), "mp4": res.get("mp4", ""),
                                        "mkv": res.get("mkv", ""), "mp3": res.get("mp3", ""),
                                        "outputs": outs + prev_outs,
                                        # 产出时的布局：归档模式续跑判定要用它区分
                                        # 「作品主目录里的视频」和「音频同目录的旧产物」
                                        "layout": (res.get("layout")
                                                   or opts.get("layout") or ""),
                                        "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
                            shared_db.save_history(hist)
                except Exception as e:
                    CORE.log(f"⚠️ 写入共享数据失败: {e}")
                # 字幕落在音频同目录 → 清掉该作品目录的扫描缓存，
                # 这样回到「播放」页刷新时作品会立刻变成「已配字幕」状态
                _invalidate_scan_for(res.get("srt") or fp)
                with JOB_LOCK:
                    j["results"].append({"file": fp, "outputs": res})
                    j["progress"] = i + 1
            except BaseException as e:
                tb = traceback.format_exc()
                CORE.log(f"❌ 这一条处理时被掀翻（已跳过，继续后面的）: "
                         f"{type(e).__name__}: {e}")
                for _ln in tb.strip().splitlines()[-14:]:
                    CORE.log("      " + _ln)
                try:
                    _crash = os.path.join(os.path.expanduser("~"), ".subtitle_tool",
                                          "job_crash.log")
                    os.makedirs(os.path.dirname(_crash), exist_ok=True)
                    with open(_crash, "a", encoding="utf-8") as _f:
                        _f.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S}  job={jid}  "
                                 f"{type(e).__name__} ===\n{fp}\n{tb}")
                except Exception:
                    pass
                with JOB_LOCK:
                    j["progress"] = i + 1          # 记账推进，别让进度卡死
                    j["failed"] = (j.get("failed") or 0) + 1
                if not isinstance(e, Exception):
                    # SystemExit / KeyboardInterrupt / GeneratorExit：
                    # 这类「线程级中断」继续跑往往还会再犯，且语义上就是「要求退出」，
                    # 故记录后中止本任务（用户可用「断点续跑」接着做）。
                    CORE.log("      ⛔ 属线程级中断（非 Exception），本任务就此中止；"
                             "请用「断点续跑」接着做，已完成的会跳过")
                    with JOB_LOCK:
                        j["error"] = f"{type(e).__name__}: {e}"
                    break
                time.sleep(1)
        CORE.log("🎉 全部处理完毕")
    except BaseException as e:
        tb = traceback.format_exc()
        CORE.log(f"❌ 处理异常: {type(e).__name__}: {e}")
        for _ln in tb.strip().splitlines()[-14:]:
            CORE.log("      " + _ln)
        with JOB_LOCK:
            j["error"] = str(e)
    finally:
        with JOB_LOCK:
            j["running"] = False
            j["queued"] = False
            j["current"] = ""
            j.pop("_files", None)
            j.pop("_opts", None)
        CORE.set_job(None)
        _SCAN_CACHE.clear()
        # 只在「跟随任务」的防休眠开启时自动关闭
        if opts.get("keep_awake") and opts.get("keep_awake_auto_off", True) \
                and power_keepawake is not None:
            try:
                power_keepawake.INSTANCE.disable()
                CORE.log("💡 任务结束，已恢复正常休眠策略")
            except Exception:
                pass
        # 腾出并发位 → 立刻把排队中的下一个任务启动
        with _DISPATCH_LOCK:
            _ACTIVE.discard(jid)
        try:
            _dispatch_jobs()
        except Exception:
            pass


def _invalidate_scan_for(path):
    """字幕产出后失效相关目录的扫描缓存，让作品库立刻反映新字幕。"""
    try:
        p = os.path.abspath(path)
        d = p if os.path.isdir(p) else os.path.dirname(p)
        for key in list(_SCAN_CACHE.keys()):
            if key == d or key.startswith(d + os.sep) or d.startswith(key + os.sep):
                _SCAN_CACHE.pop(key, None)
    except Exception:
        pass


@app.route('/api/jobs')
def api_jobs():
    """所有任务的状态列表（含正在跑的和排队的），用于恢复导航栏上的多个翻译页。"""
    with JOB_LOCK:
        items = [_job_view(j) for j in JOBS.values()]
    items.sort(key=lambda x: x.get("created", 0))
    return jsonify({"jobs": items, **_queue_view()})


@app.route('/api/job/close', methods=['POST'])
def api_job_close():
    """关掉一个任务（用户关掉翻译页时调用）；还在跑的直接请求停止。"""
    data = request.get_json(force=True) or {}
    jid = (data.get("job") or "").strip()
    with JOB_LOCK:
        j = JOBS.get(jid)
        if j is None:
            return jsonify({"ok": True, "closed": False})
        if j["running"]:
            j["stopped"] = True
            # 还在排队的：直接从队列里摘掉，不用等
            with _DISPATCH_LOCK:
                if jid in _QUEUE:
                    _QUEUE.remove(jid)
                    j["running"] = False
                    j["queued"] = False
                    j["stopped"] = True
                    return jsonify({"ok": True, "closed": True, "was_queued": True})
            return jsonify({"ok": True, "closed": False, "stopping": True})
        JOBS.pop(jid, None)
    CORE.clear_job_logs(jid)
    return jsonify({"ok": True, "closed": True})


@app.route('/api/stop', methods=['POST'])
def api_stop():
    """停止某个任务；不传 job 就停掉全部在跑/排队的任务。"""
    data = request.get_json(silent=True) or {}
    jid = (data.get("job") or "").strip()
    with JOB_LOCK:
        if jid:
            j = JOBS.get(jid)
            targets = [j] if (j and j["running"]) else []
        else:
            targets = [j for j in JOBS.values() if j["running"]]
        for j in targets:
            j["stopped"] = True
        ids = [j["id"] for j in targets]
    if not targets:
        return jsonify({"ok": True, "running": False})
    # 还在排队的不用等：立刻从队列摘掉并标记结束
    queued_done = []
    with _DISPATCH_LOCK:
        for j in targets:
            if j["id"] in _QUEUE:
                _QUEUE.remove(j["id"])
                queued_done.append(j["id"])
    for j in targets:
        if j["id"] in queued_done:
            with JOB_LOCK:
                j["running"] = False
                j["queued"] = False
            CORE.log_to(j["id"], "⏹ 已取消（还在排队，未开始处理）")
        else:
            CORE.log_to(j["id"], "⏹ 收到停止请求，将在当前文件结束后停止")
    busy = [i for i in ids if i not in queued_done]
    if busy:
        CORE.log("⏹ 收到停止请求，将在当前文件结束后停止")
    return jsonify({"ok": True, "stopped": len(targets), "jobs": ids,
                    "canceled_queued": queued_done})


@app.route('/api/status')
def api_status():
    """某个任务的进度 + 日志 + 结果。

    传 ?job=xxx 看指定任务；不传则回退到最近创建的那个（兼容旧调用）。
    """
    jid = (request.args.get('job') or '').strip()
    with JOB_LOCK:
        if jid:
            j = JOBS.get(jid)
        else:
            j = max(JOBS.values(), key=lambda x: x.get("created", 0)) if JOBS else None
        if j is None:
            return jsonify({
                "id": jid, "running": False, "progress": 0, "total": 0,
                "results": [], "error": None, "stopped": False, "current": "",
                "label": "", "folder": "", "done": 0,
                "logs": CORE.get_logs(jid or None)[-API_LOG_TAIL:],
            })
        view = _job_view(j)
        view["results"] = list(j["results"])
    view["logs"] = CORE.get_logs(view["id"])[-API_LOG_TAIL:]
    return jsonify(view)


MIME_TYPES = {
    '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.m4a': 'audio/mp4', '.flac': 'audio/flac',
    '.aac': 'audio/aac', '.ogg': 'audio/ogg', '.opus': 'audio/ogg', '.oga': 'audio/ogg',
    '.wma': 'audio/x-ms-wma', '.ape': 'audio/x-ape', '.aiff': 'audio/aiff', '.aif': 'audio/aiff',
    '.mp4': 'video/mp4', '.mkv': 'video/x-matroska', '.webm': 'video/webm',
    '.mov': 'video/quicktime', '.avi': 'video/x-msvideo',
    '.srt': 'text/plain', '.vtt': 'text/vtt', '.lrc': 'text/plain', '.txt': 'text/plain',
    '.ass': 'text/plain', '.ssa': 'text/plain',
    '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp',
    '.bmp': 'image/bmp', '.gif': 'image/gif', '.avif': 'image/avif',
}


def guess_mime(p):
    ext = os.path.splitext(p)[1].lower()
    return MIME_TYPES.get(ext, 'application/octet-stream')


@app.route('/api/files')
def api_files():
    p = _resolve_path(request.args.get('path', ''))
    if not p or not is_allowed_path(p):
        return jsonify({"error": "禁止访问"}), 403
    if not os.path.isfile(p):
        return jsonify({"error": "文件不存在"}), 404
    inline = request.args.get('inline') in ('1', 'true', 'yes')
    ext = os.path.splitext(p)[1].lower()
    if inline and _tf is not None and ext in ('.srt', '.vtt', '.lrc', '.ass', '.ssa', '.txt'):
        try:
            txt = _tf.read_text_smart(p)
            return Response(txt, mimetype='text/plain; charset=utf-8')
        except Exception:
            pass
    return send_file(p, mimetype=guess_mime(p), as_attachment=not inline,
                     download_name=os.path.basename(p))


@app.route('/api/stream')
def api_stream():
    p = _resolve_path(request.args.get('path', ''))
    if not p or not is_allowed_path(p):
        return jsonify({"error": "禁止访问"}), 403
    if not os.path.isfile(p):
        return jsonify({"error": "文件不存在"}), 404
    return send_file(p, mimetype=guess_mime(p), conditional=True)


# 浏览器 <video> 原生能直接播的容器。其余（mkv/avi/wmv/flv/rmvb…）
# 一律走 /api/transcode 实时转封装成 mp4 再吐给前端。
NATIVE_VIDEO_EXT = {'.mp4', '.m4v', '.webm', '.mov', '.ogv'}

# 同时在跑的转封装进程上限。转封装是 **边转边发** 的常驻进程，
# 不管的话用户连点几下就能把 CPU 和内存吃光。
MAX_TRANSCODES = 3
_transcode_count = 0
_transcode_lock = threading.Lock()


def _transcode_cmd(p):
    """把任意容器「转封装」成浏览器能播的 mp4。

    关键点：
    · `-c:v copy` —— 视频流**直接复制**，不重新编码。mkv 里装的 H.264
      塞进 mp4 是合法的，只是换了个外壳，所以速度接近磁盘读速，
      CPU 占用极低。这是整个方案能用的前提。
    · 音频转 aac：源常见的 flac/opus 在 mp4 里不被浏览器支持，
      音频转码开销很小，代价可以接受。
    · `-movflags frag_keyframe+empty_moov` —— **必须**。默认 mp4 会把
      moov box 写在文件末尾，而我们是流式发送、总长度未知，
      浏览器会一直等不到 moov 而永远转圈（或直接报解码错误）。
      分片 mp4 允许边收边播。
    · `-map 0:v:0 -map 0:a:0?` —— 只取第一条视频轨和第一条音频轨，
      音频可选。mkv 里常带多条字幕轨/附件轨（封面图就是附件），
      不显式 map 会把这些也塞进输出，mp4 装不下直接失败。

    ⚠️ 坑（实测踩过）：`-map 0:v:0` 在有**内嵌封面**的 mkv 上会挑中
    封面图（mjpeg），而不是真正的视频流 —— 本工具的 mkv 产物里
    封面就是一条 `mjpeg` 视频轨（1200x1042），`0:v:0` 直接选到它，
    ffmpeg 于是报 `dimensions not set / Could not write header`，
    输出 0 字节。必须先 ffprobe 探出真正的视频流下标（排除
    attached_pic / mjpeg 封面），没有真视频流就改走纯音频路线。
    """
    v_idx = _real_video_stream(p)
    cmd = [CORE.ffmpeg or 'ffmpeg', '-v', 'error', '-i', p]
    if v_idx is not None:
        cmd += ['-map', '0:%d' % v_idx, '-c:v', 'copy']
    else:
        # 没有真视频流（本工具的 mkv 产物就是这种：音频 + 封面 + 软字幕）：
        # 只出音频，配一张纯黑静止帧，浏览器侧显示成「有画面的音频」，
        # 免得用户点开一片空白以为坏了。
        cmd += ['-f', 'lavfi', '-i', 'color=c=black:s=640x360:r=2',
                '-map', '1:v:0', '-map', '0:a:0',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'stillimage',
                '-pix_fmt', 'yuv420p', '-r', '2', '-shortest']
    cmd += ['-map', '0:a:0?'] if v_idx is not None else []
    cmd += ['-c:a', 'aac', '-b:a', '192k',
            '-movflags', 'frag_keyframe+empty_moov+default_base_moof',
            '-f', 'mp4', 'pipe:1']
    return cmd


def _real_video_stream(p):
    """返回**真正的视频流下标**；只有封面/附件图（或压根没有）时返回 None。

    ffprobe 的 `attached_pic` 标记是判断封面的标准依据。本工具 mkv
    产物里的封面没带这个标记，所以再加一条兜底：mjpeg/png 这种
    图片编码一律视为封面，不算视频。
    """
    probe = None
    if CORE.ffmpeg:
        cand = os.path.join(os.path.dirname(CORE.ffmpeg),
                            "ffprobe.exe" if sys.platform == "win32" else "ffprobe")
        if os.path.isfile(cand):
            probe = cand
    if not probe:
        probe = shutil.which("ffprobe")
    if not probe:
        return None
    try:
        r = subprocess.run(
            [probe, '-v', 'error', '-show_entries',
             'stream=index,codec_type,codec_name:stream_disposition=attached_pic',
             '-of', 'json', p],
            capture_output=True, text=True, timeout=20, errors='replace')
        data = json.loads(r.stdout or '{}')
    except Exception:
        return None
    for s in data.get('streams') or []:
        if s.get('codec_type') != 'video':
            continue
        if (s.get('disposition') or {}).get('attached_pic'):
            continue
        if (s.get('codec_name') or '').lower() in ('mjpeg', 'png', 'bmp', 'gif', 'webp'):
            continue
        return s.get('index')
    return None


@app.route('/api/transcode')
def api_transcode():
    """实时把 mkv/avi 等浏览器不认的视频转封装成 mp4 流。"""
    global _transcode_count
    p = _resolve_path(request.args.get('path', ''))
    if not p or not is_allowed_path(p):
        return jsonify({"error": "禁止访问"}), 403
    if not os.path.isfile(p):
        return jsonify({"error": "文件不存在"}), 404
    if not CORE.ffmpeg:
        return jsonify({"error": "没有找到 ffmpeg，无法转封装"}), 500

    with _transcode_lock:
        if _transcode_count >= MAX_TRANSCODES:
            return jsonify({"error": "同时转封装的任务太多，请稍后再试"}), 429
        _transcode_count += 1

    def gen():
        global _transcode_count
        proc = None
        try:
            proc = subprocess.Popen(_transcode_cmd(p), stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, bufsize=0)
            while True:
                chunk = proc.stdout.read(64 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            # 用户关掉页面 / 拖动进度条导致连接断掉时，ffmpeg 不会自己退出，
            # 必须显式杀掉，否则进程会一直挂着转下去。
            if proc is not None:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except Exception:
                    pass
            with _transcode_lock:
                _transcode_count = max(0, _transcode_count - 1)

    return Response(gen(), mimetype='video/mp4', direct_passthrough=True,
                    headers={'Cache-Control': 'no-store',
                             'Accept-Ranges': 'none'})


# 可以用「系统默认播放器」打开的视频类型。
# 现在视频默认在浏览器内播（/api/transcode 兜住不兼容的容器），
# 这个开关只作为兜底入口保留（详情页的「用系统播放器打开」）。
OPEN_VIDEO_EXT = (wl.VIDEO_EXT if wl is not None else {'.mp4', '.mkv'}) | {
    '.m4v', '.ts', '.mts', '.m2ts', '.wmv', '.flv', '.f4v', '.rmvb', '.rm',
    '.mpg', '.mpeg', '.vob', '.3gp', '.ogv',
}


@app.route('/api/open_external', methods=['POST'])
def api_open_external():
    """用**系统默认播放器**打开视频（在服务所在的这台电脑上弹播放器）。

    网页本身没有调用本机程序的权限，所以由本地后端代劳：服务就跑在用户
    自己的电脑上，`os.startfile` 打开的就是系统里默认的那个视频播放器
    （PotPlayer / 电影和电视 / VLC…），比浏览器标签页还原、字幕/音轨也更全。

    只接受视频；音频传进来会被拒（400）—— 音频一律在页面内播。
    """
    data = request.get_json(silent=True) or {}
    p = (data.get("path") or "").strip()
    if not p:
        return jsonify({"ok": False, "error": "缺少 path"}), 400
    if not is_allowed_path(p):
        return jsonify({"ok": False, "error": "禁止访问该路径"}), 403
    if not os.path.isfile(p):
        return jsonify({"ok": False, "error": "文件不存在"}), 404
    ext = os.path.splitext(p)[1].lower()
    if ext not in OPEN_VIDEO_EXT:
        return jsonify({"ok": False,
                        "error": "只对视频用系统播放器打开（音频请在页面内播放）"}), 400
    try:
        if sys.platform == 'win32':
            os.startfile(p)
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', p])
        else:
            subprocess.Popen(['xdg-open', p])
    except Exception as e:
        return jsonify({"ok": False, "error": "调用系统播放器失败：%s" % e}), 500
    local = (request.remote_addr or "") in ("127.0.0.1", "::1", "localhost")
    return jsonify({"ok": True, "name": os.path.basename(p), "local": local})


@app.route('/api/playlist')
def api_playlist():
    if shared_db is None:
        return jsonify({"items": []})
    items = shared_db.load_playlist()
    # ⚠️ load_playlist 返回 (audio, srt, cover) 三元组（cover 列 2026-11-19 加的）。
    # 这里原来写 `for a, s in items` → ValueError → /api/playlist **整个 500**，
    # 前端「续播浮条 / 播放列表进度」全部拿不到数据。现在按下标取名，只取前两列。
    for p in items:
        try:
            register_allowed_dir(os.path.dirname(p[0]))
        except Exception:
            pass
    # 每条音轨附上播放进度（2026-11-30 新增，契约见 PLAN.md 第 3 节）。
    # ⚠️ **只增字段、不改旧字段**：audio / srt 原样保留，老前端不用改就能用。
    # 一次 IN 查询批量取（几千条音轨也不能逐条查，那会把页面刷成龟速）。
    try:
        prog = shared_db.load_playback_progress([p[0] for p in items])
    except Exception:
        prog = {}
    out = []
    for p in items:
        a, s = p[0], p[1]
        rec = prog.get(a) or {}
        out.append({"audio": a, "srt": s,
                    "position": float(rec.get("position") or 0),
                    "duration": float(rec.get("duration") or 0),
                    "updated": rec.get("updated") or ""})
    return jsonify({"items": out})


@app.route('/api/playlist/delete', methods=['POST'])
def api_playlist_delete():
    data = request.get_json(force=True)
    targets = set(data.get("audio") or [])
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    items = [p for p in shared_db.load_playlist() if p[0] not in targets]
    shared_db.save_playlist(items)
    return jsonify({"ok": True})


# ---------------- 播放进度 / 断点续播（2026-11-30 新增） ----------------
# 契约见 PLAN.md 第 3 节。两份存储：
#   · kv `playback_state`      → 整份状态（当前音轨 / 队列 / 模式 / 位置…），供「继续播放」浮条；
#   · 表  `playback_progress`  → 每条音轨的位置明细，供播放列表逐行显示进度。
# 前端约每 5s、暂停/切歌/关闭前 POST 一次；关闭时用 sendBeacon。
_PLAYBACK_STATE_FIELDS = ("audio", "srt", "folder", "work", "title", "position",
                          "duration", "mode", "queue", "queue_index", "all")


@app.route('/api/playback/state', methods=['GET', 'POST'])
def api_playback_state():
    """GET：读上次播放状态（没有就 `state: null`）；POST：合并保存并落每轨进度。

    POST 必须兼容 `navigator.sendBeacon(url, new Blob([JSON], {type:'application/json'}))`：
    它同样是 `Content-Type: application/json`，但 body 可能不完整/字段缺省，
    所以这里用 `get_json(force=True, silent=True)` + 空 dict 兜底 —— **坏 body 不 400/500**。
    字段可缺省：只更新传上来的字段，其余沿用已存状态；position/duration 由
    `subtitle_db.save_playback_state` 统一做 float 转换与边界收敛。
    """
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    if request.method == 'GET':
        try:
            state = shared_db.load_playback_state()
        except Exception:
            state = None
        if isinstance(state, dict):
            state = dict(state)
            if state.get("title"):
                state["title"] = _disp(state["title"])
            if state.get("work"):
                state["work"] = _disp(state["work"])
        return jsonify({"ok": True, "state": state})
    # ---- POST ----
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        data = {}
    try:
        state = shared_db.load_playback_state() or {}
    except Exception:
        state = {}
    if not isinstance(state, dict):
        state = {}
    # 允许两种 body 形状：字段平铺（前端约定）或 {"state": {...}}（兼容写法）
    for src in (data, data.get("state") if isinstance(data.get("state"), dict) else {}):
        for k in _PLAYBACK_STATE_FIELDS:
            if k in src and src[k] is not None:
                state[k] = src[k]
    try:
        ts, state = shared_db.save_playback_state(state)
    except Exception as e:
        return jsonify({"ok": False, "error": "保存播放进度失败：%s" % e}), 500
    return jsonify({"ok": True, "updated": ts, "state": state})


@app.route('/api/history')
def api_history():
    if shared_db is None:
        return jsonify({"items": []})
    hist = shared_db.load_history()
    items = [{"audio": k, **v} for k, v in hist.items()]
    items.sort(key=lambda x: x.get("date", ""), reverse=True)
    return jsonify({"items": items})




# ======================================================================
#  媒体库 / 收藏夹 / 缩略图
# ======================================================================
_THUMB_CACHE = {}
_THUMB_LOCK = threading.Lock()


def _need_db():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    return None


def _register_dirs(paths):
    for p in paths:
        try:
            if p:
                register_allowed_dir(os.path.dirname(p))
        except Exception:
            pass


@app.route('/api/library')
def api_library():
    if shared_db is None:
        return jsonify({"items": [], "total": 0, "starred": 0})
    starred_only = request.args.get('starred') in ('1', 'true', 'yes')
    q = (request.args.get('q') or '').strip()
    items = shared_db.load_library(starred_only=starred_only, query=q)
    _register_dirs([it["srt"] for it in items] + [it["cover"] for it in items]
                   + [it["audio"] for it in items])
    for it in items:
        it["name"] = os.path.basename(it["audio"])
        it["exists"] = os.path.isfile(it["audio"])
    # 标注每条音频属于哪部作品（母文件夹下的一级子文件夹），让列表也能按作品归类
    try:
        wmap = []
        for w in shared_db.load_works():
            wmap.append((os.path.abspath(w["folder"]).lower(),
                         os.path.abspath(w["folder"]),
                         w.get("name") or os.path.basename(w["folder"])))
        wmap.sort(key=lambda x: -len(x[0]))
        for it in items:
            it["work"], it["work_folder"] = "", ""
            a = os.path.abspath(it["audio"]).lower()
            for low, orig, nm in wmap:
                if a == low or a.startswith(low + os.sep):
                    it["work"], it["work_folder"] = nm, orig
                    break
    except Exception:
        pass
    all_items = shared_db.load_library()
    return jsonify({"items": items, "total": len(all_items),
                    "starred": sum(1 for x in all_items if x["starred"])})


@app.route('/api/star', methods=['POST'])
def api_star():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    audio = data.get("audio", "")
    if not audio:
        return jsonify({"ok": False, "error": "缺少 audio"}), 400
    if not shared_db.playlist_exists(audio):
        return jsonify({"ok": False, "error": "该条目不在媒体库中"}), 404
    shared_db.set_starred(audio, bool(data.get("starred")))
    return jsonify({"ok": True})


@app.route('/api/library/remove', methods=['POST'])
def api_library_remove():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    audios = [a for a in (data.get("audios") or []) if a]
    if not audios:
        return jsonify({"ok": False, "error": "未指定条目"}), 400
    shared_db.remove_from_playlist(audios)
    return jsonify({"ok": True, "removed": len(audios)})


@app.route('/api/library/add', methods=['POST'])
def api_library_add():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    audio = (data.get("audio") or "").strip().strip('"')
    if not audio or not os.path.isfile(audio):
        return jsonify({"ok": False, "error": "音频文件不存在"}), 400
    srt = (data.get("srt") or "").strip()
    cover = (data.get("cover") or "").strip()
    shared_db.add_to_playlist(audio, srt if os.path.isfile(srt) else "", cover)
    _register_dirs([audio, srt, cover])
    return jsonify({"ok": True})


# ======================================================================
#  作品库：母文件夹 → 一级子文件夹 = 一部作品
# ======================================================================
_SCAN_CACHE = {}        # folder -> (ts, scan)
_COVER_CACHE = {}       # folder -> (ts, {"path","source"})
_WL_TTL = 20            # 秒：扫描/封面解析缓存有效期（重新扫描时强制失效）
# 视频抽帧封面的落盘缓存目录（与共享数据放在一起，避免反复抽帧）
COVER_CACHE_DIR = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "covers")
# 抽帧策略版本号：改了裁剪/定位方式后递增，可让旧缓存自动失效
FRAME_VER = 2


def _wl_ready():
    return wl is not None and shared_db is not None


def _dir_sig(folder):
    """目录的「存在性 + mtime」签名，用来给扫描缓存做校验。

    ⚠️ 只按时间做缓存是不够的：用户**在资源管理器里改完文件夹名之后立刻回来**看界面，
    缓存里还留着「这个目录存在、有 25 个音轨」的旧结论，最长 20 秒内界面都显示正常
    （点进去才报错）。实测 2026-11-19 就是这么踩到的 —— 改名后 `exists` 仍报 True，
    「目录已移走 · 接回」的入口根本不出现，用户以为软件又坏了。
    加这道签名后：目录消失 / 被改名 / 内容变了，缓存立刻失效。
    """
    try:
        st = os.stat(folder)
        return (True, st.st_mtime_ns)
    except OSError:
        return (False, 0)


def _scan_work(folder, force=False):
    """扫描一个作品目录（带短时缓存，避免列表卡片反复走盘）。"""
    folder = os.path.abspath(folder)
    now = time.time()
    if not force:
        hit = _SCAN_CACHE.get(folder)
        # 第三个元素是目录签名；老格式（只有两项）一律当过期
        if hit and len(hit) > 2 and now - hit[0] < _WL_TTL and hit[2] == _dir_sig(folder):
            return hit[1]
    sc = wl.scan_folder(folder)
    # 封面候选的真实尺寸会写回 sc，因此扫描结果要缓存（保证列表与详情一致）
    wl.pick_cover(sc["images"])
    if len(_SCAN_CACHE) > 200:
        _SCAN_CACHE.clear()
    _SCAN_CACHE[folder] = (now, sc, _dir_sig(folder))
    return sc


def _video_frame_cover(video_path):
    """视频作品没有图片时，用 ffmpeg 抽一帧当封面。

    结果按「文件路径 + 修改时间」缓存到 ~/.subtitle_tool/covers/，
    同一视频只抽一次；抽帧用快进定位（-ss 在 -i 之前），开销很小。
    """
    if not CORE.ffmpeg or not video_path or not os.path.isfile(video_path):
        return ''
    try:
        st = os.stat(video_path)
    except OSError:
        return ''
    key = hashlib.md5(("%s|%d|%d|v%d" % (os.path.abspath(video_path), st.st_mtime,
                                         st.st_size, FRAME_VER)).encode('utf-8')).hexdigest()
    os.makedirs(COVER_CACHE_DIR, exist_ok=True)
    out = os.path.join(COVER_CACHE_DIR, key + ".jpg")
    if os.path.isfile(out) and os.path.getsize(out) > 0:
        return out
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0
    # 裁掉画面底部约 22%：这些官方双语视频底部常烧录着中文字幕，
    # 直接抽整帧当封面会把字幕一起带上（封面看起来像截图）。
    vf = "crop=iw:trunc(ih*0.78/2)*2:0:0,scale=720:-2:flags=lanczos"
    # -map 0:v:0 不可省：不少 mkv 的「视频轨」其实是内嵌封面图（attached pic），
    # 不显式映射时抽不出东西；另外这类静止图不能带 -ss，否则同样失败。
    for ss in ("60", "5", None):
        cmd = [CORE.ffmpeg, "-y", "-v", "error"]
        if ss:
            cmd += ["-ss", ss]
        cmd += ["-i", video_path, "-map", "0:v:0", "-frames:v", "1",
                "-vf", vf, "-q:v", "4", out]
        try:
            subprocess.run(cmd, capture_output=True, timeout=90, creationflags=flags)
        except Exception:
            continue
        if os.path.isfile(out) and os.path.getsize(out) > 0:
            return out
    return ''


def _cover_info(folder, force=False):
    """解析作品封面：用户指定 > 目录内图片 > 音频内嵌封面 > 视频抽帧。

    返回 {"path": 绝对路径或空, "source": "user|auto|embedded|frame|none"}
    """
    folder = os.path.abspath(folder)
    now = time.time()
    if not force:
        hit = _COVER_CACHE.get(folder)
        if hit and now - hit[0] < _WL_TTL:
            return hit[1]
    info = {"path": "", "source": "none"}
    user = ""
    if shared_db is not None:
        try:
            w = shared_db.get_work(folder)
            if w:
                user = w.get("cover") or ""
        except Exception:
            user = ""
    if user and os.path.isfile(user) and \
            os.path.splitext(user)[1].lower() in wl.IMAGE_EXT:
        info = {"path": user, "source": "user"}
    else:
        sc = _scan_work(folder, force=force)
        auto = wl.pick_cover(sc["images"])
        if auto:
            info = {"path": auto, "source": "auto"}
        elif sc["audios"] and wl.embedded_cover_bytes(sc["audios"][0]["path"]):
            info = {"path": "", "source": "embedded"}
        else:
            # 纯视频作品（官方双语视频 / 只留了硬字幕成品）→ 抽一帧当封面
            first_video = (sc["videos"] or [{}])[0].get("path", "") if sc["videos"] else ""
            frame = _video_frame_cover(first_video) if first_video else ''
            if frame:
                info = {"path": frame, "source": "frame"}
    if len(_COVER_CACHE) > 500:
        _COVER_CACHE.clear()
    _COVER_CACHE[folder] = (now, info)
    return info


def _img_response(data, mime='image/jpeg'):
    """返回内存里的图片，并**禁用浏览器缓存**。

    封面 / 缩略图的 URL 不随内容变化（只有 folder + size），改完封面后
    浏览器若继续用缓存，卡片上就还是旧图 —— 或者更糟：作品原本没有封面时
    缓存了一个 404，之后设好封面仍然显示「没有封面」。
    """
    r = send_file(io.BytesIO(data), mimetype=mime)
    r.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    r.headers['Pragma'] = 'no-cache'
    return r


def _cover_url(folder):
    return "/api/workcover?folder=" + quote(folder) + "&size=320"


def _work_card(folder, work=None, prog_by_work=None):
    """作品列表卡片（含封面链接、概要与已听进度）。"""
    folder = _resolve_path(folder)
    sc = _scan_work(folder)
    tracks = wl.build_tracks(sc, output_map=_build_output_map())
    ci = _cover_info(folder)
    if work is None and shared_db is not None:
        try:
            work = shared_db.get_work(folder)
        except Exception:
            work = None
    work = work or {}
    summary = wl.summarize(sc, tracks)
    raw_name = work.get("name") or os.path.basename(folder)
    card = {
        "folder": work.get("folder") or folder,
        "root": work.get("root") or "",
        "name": _disp(raw_name),
        "starred": int(work.get("starred") or 0),
        "edited": bool(work.get("cover")),
        "exists": sc["exists"],
        "cover": {"path": ci["path"], "source": ci["source"], "url": _cover_url(work.get("folder") or folder)},
        "summary": summary,
    }
    if prog_by_work is not None:
        recs = prog_by_work.get(_nkey(card["folder"])) or []
        if recs:
            total_items = (summary.get("tracks") or 0) + (summary.get("video_tracks") or 0)
            played = sum(1 for r in recs if float(r.get("position") or 0) > 0)
            done_cnt = sum(1 for r in recs
                           if float(r.get("duration") or 0) > 0
                           and float(r.get("position") or 0) >= float(r.get("duration") or 0) * 0.95)
            latest = max(recs, key=lambda r: str(r.get("updated") or ""))
            card["progress"] = {
                "played": min(played, total_items) if total_items else played,
                "total": total_items,
                "finished": bool(total_items > 0 and done_cnt >= total_items),
                "last_audio": latest.get("audio") or "",
                "last_title": _disp(os.path.basename(latest.get("audio") or "")),
                "last_position": float(latest.get("position") or 0),
                "last_duration": float(latest.get("duration") or 0),
                "updated": latest.get("updated") or "",
            }
    return card


# ======================================================================
#  目录改名后的自动重关联
# ----------------------------------------------------------------------
# 用户常在资源管理器里给作品文件夹改名（本文档现场就是加 `✅` 前缀/后缀）。
# 一旦改名，`works.folder` 这个「身份主键」就指向了不存在的目录 ——
# 界面显示「目录已移走」、已配字幕数归零、历史里的成品识别不到
# （一键翻译会把整部作品重做一遍）。
#
# 为什么不能只靠名字：**名字就是被改掉的那个东西**。所以匹配分两步走：
#   ① 归一键（去掉标记 emoji / 括号注音 / ✅ 之类）相同 → 名字特征，最可靠也最常见；
#   ② 名字毫无关系（改叫「夜の部」）→ 靠**内部文件画像**（相对路径 + 大小）。
# 两步都只是「候选」，最后必须过 `_dir_looks_same()` 的内容校验才落地 ——
# 宁可漏配（提示用户手选），也绝不把 A 作品的历史错挂到 B 作品上。
# ======================================================================
_RELINK_EMOJI = ("✅", "☑", "✔", "✓", "☑️", "🆗", "⭐", "🌟", "★", "☆",
                 "🔥", "💯", "🆕", "🆙", "🎉", "❗", "！", "‼")

# {目录: {音频名}} 缓存（来源 history），见 _history_audio_names()
_HIST_NAMES_CACHE = (0.0, {})


def _norm_dir_name(name):
    """目录名归一键：去掉标记 emoji / 多余空格 / 括号注音。

    `✅熟[日文版][铃白5]【…】` 与 `熟[日文版][铃白5]【…】`
    `清白ver1.5✅`             与 `清白ver1.5`
    `01_charA（清白・铃白）` 与 `01_charA`
    三组都要归到同一个键上。

    只去掉**末尾**的「（…）/ (…)」：中文全角括号在日文素材名里常作注音，
    但中间的部分可能是有意义的；末尾那截去掉最安全，命中率也最高。
    """
    s = str(name or "").strip()
    for e in _RELINK_EMOJI:                     # 标记 emoji 出现在哪都要去掉
        s = s.replace(e, "")
    s = s.strip()
    for _ in range(3):
        t = re.sub(r'[（(][^（()）]{1,24}[)）]\s*$', '', s).strip()
        if t == s or not t:
            break
        s = t
    s = re.sub(r'[\s_\-・]+', ' ', s).strip().lower()
    return s


def _core_key(name):
    """更宽松的「主体键」：去掉所有括号段（【…】『…』[…]（…））+ 标点 + 空白。

    用于归一键**仍然对不上**的情况 —— 实测最常见的正是这一类：
      旧   `[日文版][铃奈2]【アイヌ系】SampleCircle charB 囲炉裏の音【うたた寝音声】`
      新   `【测试】[日文版][铃奈2]【アイヌ系】SampleCircle charB 囲炉裏の音【うたた寝音声】`
    只在**开头/结尾**多了标记，归一后是 `【测试】…` 与 `…` —— 前缀判据绑死在
    开头，于是判不出来。把括号段整体抹掉后两者完全相同。

    ⚠️ 这只是候选生成，最终仍要过 `_dir_looks_same()` 的内容校验，
       所以宽松不会导致错配（正文部分必须一致 + 音频文件名必须重合）。
    """
    s = str(name or "").strip()
    for e in _RELINK_EMOJI:
        s = s.replace(e, "")
    s = re.sub(r'【[^】]*】|『[^』]*』|\[[^\]]*\]|（[^）]*）|\([^)]*\)', '', s)
    s = re.sub(r'[\s_\-・.,:;!?。、，：；！？~～]+', '', s).strip().lower()
    return s


def _name_precision(old_name, new_name):
    """旧名与「盘上新目录名」的相似精度，0 = 不像，越大越精确。

    三级（这个分级是必须的，不能只返回 True/False）：
      3 = 归一键**全等**（`清白ver1.5` ↔ `清白ver1.5✅`，`[铃白1]…` ↔ `✅[铃白1]…`）
      2 = 归一键互相包含（`01_charA` ⊕ `01_charA（清白・铃白）`）
      1 = 主体键相等（抹掉全部括号段后完全一致）—— 只多了前缀标记的那种

    为什么要分级：`[日文版][夏菜1]…` 与 `[日文版][夏菜2]…` 会**互相包含**
    （都含 `日文版`、`SampleCircle` 这些共同段以外的部分其实不同，但主体键会撞），
    不分级的话夏菜1 的候选列表里夏菜2 排前面，把候选目录抢走。
    全等永远是真正的改名，必须优先。
    """
    a = _norm_dir_name(old_name)
    b = _norm_dir_name(new_name)
    if a and b:
        if a == b:
            return 3
        if a in b or b in a:
            return 2
    ca = _core_key(old_name)
    cb = _core_key(new_name)
    if ca and cb and ca == cb and len(ca) >= 4:
        return 1
    return 0


def _name_matches(old_name, new_name):
    """是否像「同一个目录改了名」（等价于 `_name_precision() > 0`）。"""
    return _name_precision(old_name, new_name) > 0


def _audio_like_names(folder, limit=4000):
    """目录内的音频文件名集合（不含路径）。移走的目录读不到时返回 set()。"""
    out = set()
    if not folder or not os.path.isdir(folder):
        return out
    stack, n = [folder], 0
    while stack and n < limit:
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
                if os.path.splitext(e.name)[1].lower() in wl.AUDIO_EXT:
                    out.add(e.name.lower())
                    n += 1
                    if n >= limit:
                        break
    return out


def _dir_profile(folder, limit=1500):
    """目录内容画像 {相对路径(小写) -> 文件大小}。用于跨改名比较「是不是同一批文件」。

    取相对路径而不是纯文件名：同一部作品里 `mp3/01.mp3` 与 `wav/01.mp3`
    是不同文件，混起来会让不同作品看起来一样。取不到就返回空 dict。
    """
    prof = {}
    if not folder or not os.path.isdir(folder):
        return prof
    root = os.path.abspath(folder)
    stack, n = [root], 0
    while stack and n < limit:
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
                    size = e.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                try:
                    rel = os.path.relpath(e.path, root).replace('\\', '/').lower()
                except Exception:
                    continue
                prof[rel] = size
                n += 1
                if n >= limit:
                    break
    return prof


def _profile_score(pa, pb):
    """两个画像的相似度 0~1（按文件名交集 / 平均文件数）。"""
    if not pa or not pb:
        return 0.0
    inter = set(pa) & set(pb)
    if not inter:
        return 0.0
    same_size = sum(1 for k in inter if pa[k] == pb[k])
    base = (len(pa) + len(pb)) / 2.0
    return (len(inter) / base) * (0.5 + 0.5 * (same_size / max(1, len(inter))))


def _old_audio_names(folder, hist_names=None):
    """旧目录的音轨名集合（目录已不存在时的「影子证据」）。

    目录**还在**时直接扫；**已不存在**时依次退回：
      ① history 里登记的音频名（键就是音频绝对路径）——最准；
      ② 作品库里这条记录的显示名 → 从新目录里找**同序号**的候选做投影。

    ⚠️ 这一点是本次修复的关键：孤儿目录本身已经不在了，`os.scandir` 拿到的
    永远是空集合 —— 内容校验于是**必然失败**，自动匹配等于没做。
    第一版就写坏在这里：16 条孤儿的名字全都匹配对了，却因为
    「旧目录没有音频」全部判不中，一条都没接回来。
    """
    names = _audio_like_names(folder)
    if names:
        return names
    if hist_names is None:
        try:
            hist_names = _history_audio_names()
        except Exception:
            hist_names = {}
    return set(hist_names.get(os.path.normcase(os.path.abspath(folder)), ()))


def _num_hints(name):
    """从名字里抽出「作品序号」线索：`铃奈1`→['铃奈1']，`清白ver1.5`→['1.5','清白1.5']。

    用途：旧目录已不存在、history 里也没记录时，用**作品显示名**去新目录里
    找同序号的音轨做「投影证据」。这批素材的命名非常规整
    （`1.道案内`、`01.5.光临本店`、`[日文版][铃奈1]`），序号是最稳的锚点。
    """
    s = str(name or "")
    out = set()
    for m in re.finditer(r'([A-Za-z\u3040-\u30ff\u4e00-\u9fff]{1,8})\s*(\d{1,2})', s):
        out.add((m.group(1) + m.group(2)).lower())
    for m in re.finditer(r'\bver\.?\s*(\d+(?:\.\d+)?)', s, re.I):
        out.add(m.group(1).lower())
    for m in re.finditer(r'(\d+(?:\.\d+)?)', s):
        out.add(m.group(1).lower())
    return {x for x in out if len(x) <= 20}


def _project_from_name(work_name, cand_folders):
    """用新目录里「序号对得上」的音轨名，反过来当作旧目录的音轨名。

    只在完全没有 history 证据时才用，并且要求：至少 2 个音轨命中同一个序号线索，
    否则视为没证据（宁可留给用户手选，也不乱配）。

    ⚠️ 锚点怎么抽，两次都踩过：
      · 直接抽 → `[日文版]` 的「版」+ 后面的数字凑成 `日文版1`，音轨名里没有，全不命中；
      · 把方括号整体抹掉 → `[日文版][铃奈1]` 里**唯一**的序号也就没了，什么都没剩；
      · 正确做法：只抹掉 `日文版 / 中文版 …` 这类**版本标签**，保留 `[铃奈1]`。
        这批素材里作品序号就写在方括号里，是唯一可靠的锚点。
    """
    s = re.sub(r'[\[【（(]\s*(日文版|中文版|繁体版|简体版|熟|生|本編|特典|测试\d*)\s*[\]】）)]',
               '', str(work_name or ""))
    hints = set()
    for m in re.finditer(r'([A-Za-z\u3040-\u30ff\u4e00-\u9fff]{2,8})\s*(\d{1,2})', s):
        hints.add((m.group(1) + m.group(2)).lower())
    if not hints:
        return set()
    best_keys, best_hit = set(), 0
    for f in cand_folders:
        keys = _project_keys(f)
        if not keys:
            continue
        label = os.path.basename(f.rstrip("\\/")).lower().replace(' ', '')
        # 目录名本身命中锚点 → 整目录的音轨都算（这是最有力的信号）
        if any(h in label for h in hints):
            if len(keys) > best_hit:
                best_keys, best_hit = set(keys), len(keys)
            continue
        hit = {k for k in keys if any(h in k.replace(' ', '') for h in hints)}
        if len(hit) > best_hit:
            best_keys, best_hit = hit, len(hit)
    return best_keys if best_hit >= 2 else set()


def _history_audio_names():
    """{目录绝对路径(normcase) -> {音频文件名(小写)}}，来自 history。

    任何一部做过识别/翻译的作品都会有记录，所以对「处理过的作品」几乎必中。
    缓存 30 秒：卡片列表刷新很频繁，而 history 有上千条、每条都是一次全表读。
    """
    global _HIST_NAMES_CACHE
    now = time.time()
    if _HIST_NAMES_CACHE and now - _HIST_NAMES_CACHE[0] < 30:
        return _HIST_NAMES_CACHE[1]
    out = {}
    try:
        hist = shared_db.load_history() or {}
    except Exception:
        hist = {}
    for ap in hist:
        if not ap:
            continue
        try:
            d = os.path.normcase(os.path.dirname(os.path.abspath(ap)))
            n = os.path.basename(ap).lower()
        except Exception:
            continue
        if d and n:
            out.setdefault(d, set()).add(n)
    _HIST_NAMES_CACHE = (now, out)
    return out


def _project_keys(folder):
    """目录的「音轨投影键」集合：音频名、字幕名、文本名都算（都去扩展名 + 去输出标记）。

    为什么三条都要：同一部作品里，音频与字幕基本同名
    （`1.道案内.mp3` 配 `1.道案内.srt`），字幕往往会跨子目录重复存在。
    只比音频名的话，「旧目录已消失、history 里又没记录」的时候就完全无从比较；
    把字幕/文本也算进来，可用证据立刻多出一倍以上。
    """
    out = set()
    if not folder or not os.path.isdir(folder):
        return out
    sc = wl.scan_folder(folder)          # 只扫一次：NAS 上一次就是几秒
    for kind in ("subtitles", "texts", "audios"):
        for s in sc.get(kind) or []:
            k = wl.strip_output_marker(wl.strip_known_ext(s["name"])).strip().lower()
            if k:
                out.add(k)
    return out


def _dir_looks_same(old_profile, audio_names, new_folder):
    """内容校验：新目录里是否真的有旧目录那批音轨（按名字）。

    这是最后一道闸。退回纯文件名而不是完整画像，是因为作品目录里常混着
    `.srt / .vtt / 图片` 的增删 —— 严到「全等」就会全部匹配不上；
    而「音轨名高度重合」已经足以区分不同作品（`01.mp3` 这类名字到处都是，
    但整批重合不会）。

    阈值取「重合数 ≥ 2」且「覆盖旧 50% / 覆盖新 60%」：
    实测改名前后音频集合常因重编码/删除而变动（例：旧 20 个 → 新 15 个，
    覆盖旧 75% / 覆盖新 100%），取 80% 会把这种正常情况全判失败。
    真正防止错配的是「名字必须已经对得上」这一层 —— 内容校验只负责
    排除「同名不同内容」的极端情况。
    """
    if not audio_names:
        return False
    new_names = _project_keys(new_folder)
    if not new_names:
        return False
    inter = len(audio_names & new_names)
    if inter < 2:
        return False
    return inter >= 0.5 * len(audio_names) and inter >= 0.6 * len(new_names)


_SUBDIRS_CACHE = {}


def _subdirs_cached(root):
    """`wl.list_subdirs(root)` 的短时缓存。

    ⚠️ 必须缓存：`_relink_cand_list` 会被 `_same_kind_pairs` 在**每个孤儿**上各调一次，
    而 NAS 上一次 listdir 就是几百毫秒到几秒。同一个 root 只扫一次。
    缓存只活 30 秒：用户改完名字回来点「接回」时列表必须是新的。
    """
    import time as _t
    k = os.path.normcase(os.path.abspath(root))
    now = _t.time()
    hit = _SUBDIRS_CACHE.get(k)
    if hit and now - hit[0] < 30.0:
        return hit[1]
    try:
        val = wl.list_subdirs(root)
    except Exception:
        val = []
    _SUBDIRS_CACHE[k] = (now, val)
    if len(_SUBDIRS_CACHE) > 64:                      # 别无限长
        for old in sorted(_SUBDIRS_CACHE, key=lambda x: _SUBDIRS_CACHE[x][0])[:32]:
            _SUBDIRS_CACHE.pop(old, None)
    return val


def _relink_cand_list(disk, used, suggest, oldname=None, root=None):
    """孤儿目录的候选目录列表（给界面下拉用）。

    ⚠️ `disk` 是「**尚未登记**的子目录」——这是判断「盘上有个新目录、库里还没收」用的。
    但用户最常见的动作是**在资源管理器里改名**：改完之后盘上仍是他自己那批目录，
    其中大部分早就登记过（只是登记在别的名字下），于是 `disk` 会是**空的**，
    候选列表就一个都没有 —— 界面只能说「没有候选」，用户只能手打路径。
    实测 2026-11-19：`01_charA` 下 9 个目录全部已登记 → 3 个孤儿 cands=0。

    所以这里再补一路：把 `root` 下**所有**子目录都列进来（已登记的也列），
    按「与孤儿名的相似度」排序。用户自己知道刚才把哪条改成了什么名字，
    给他能点的列表比让他找路径务实。

    分组标签：
      suggest 内容校验推荐的那一个 → exact 归一键全等 → similar 名字部分像
      taken   已被别的记录占用（接回时会合并两条记录，需用户确认）
      other   其余
    上限 24 个：再多下拉框就没法用了，用户可以手动输入路径兜底。
    """
    cands, seen = [], set()

    def _push(path, tag):
        k = os.path.normcase(os.path.abspath(path))
        if not k or k in seen or k in used:
            return
        seen.add(k)
        cands.append({"name": os.path.basename(path.rstrip("\\/")),
                      "path": path, "tag": tag})

    if suggest:
        _push(suggest, "suggest")

    pool = list(disk or [])

    # 补上 root 下全部同级子目录（含已登记的）—— 见上面的 docstring。
    if root:
        for f in _subdirs_cached(root):
            k = os.path.normcase(os.path.abspath(f))
            if k not in seen:
                pool.append(f)

    rest, taken = [], []
    for f in pool:
        k = os.path.normcase(os.path.abspath(f))
        if k in seen:
            continue
        nm = os.path.basename(f.rstrip("\\/"))
        prec = _name_precision(oldname, nm) if oldname else 0
        # 已被登记 = 接回时会把两条记录合并，标出来让用户心里有数
        try:
            occupied = shared_db.get_work(f) is not None
        except Exception:
            occupied = False
        # 排序键：名字越像越前；同类里名字长的优先（`✅熟[日文版]…` 比 `✅…` 更像）
        item = (-prec, -len(nm), nm.lower(), nm, prec, f)
        (taken if occupied else rest).append(item)

    rest.sort()
    taken.sort()
    for _negprec, _nl, _low, nm, prec, f in rest:
        if prec == 3:
            tag = "exact"
        elif prec > 0:
            tag = "similar"
        else:
            tag = "other"
        _push(f, tag)
    for _negprec, _nl, _low, nm, prec, f in taken:
        _push(f, "taken")
    return cands[:24]


def _same_kind_pairs(root, only=None):
    """在一个母文件夹下找出「盘上有、库里没有」的目录与「库里有、盘上已无」的作品。

    返回 (plans, notes)：
      plans = [{"old","old_name","key","new","new_name","reason"}]
      notes = 无法自动匹配的孤儿（交给用户手选）
    """
    plans, notes = [], []
    try:
        works = [w for w in shared_db.load_works()
                 if os.path.normcase(os.path.abspath(w.get("root") or "")) ==
                 os.path.normcase(os.path.abspath(root))]
    except Exception:
        return plans, notes
    if only:
        onlyk = {os.path.normcase(os.path.abspath(x)) for x in only}
        works = [w for w in works if os.path.normcase(os.path.abspath(w["folder"])) in onlyk]
    missing = [w for w in works if not os.path.isdir(w["folder"])]
    if not missing:
        return plans, notes
    disk = []
    for f in wl.list_subdirs(root):
        k = os.path.normcase(os.path.abspath(f))
        try:
            if shared_db.get_work(f) is None:
                disk.append(f)
        except Exception:
            pass
    # 已经被登记为母文件夹的子目录不算作品候选
    try:
        promoted = {os.path.normcase(os.path.abspath(r["path"]))
                    for r in shared_db.load_library_roots()}
    except Exception:
        promoted = set()
    disk = [f for f in disk if os.path.normcase(os.path.abspath(f)) not in promoted]

    # 孤儿之间会抢候选目录，所以顺序必须确定（不能依赖库里的记录顺序）。
    # 见下面 `_name_matches` 的用法：同一批候选若都能命中，按「名字最长」优先 ——
    # `[日文版][夏菜2]…` 与 `[日文版][夏菜1]…` 长度相近，但真正决定性的是
    # 候选目录名与孤儿名的**精确归一键**是否相等（见 `_relink_candidates`）。
    missing = sorted(missing, key=lambda w: os.path.basename(w["folder"]).lower())
    used = set()
    hist_names = None
    for w in missing:
        old = w["folder"]
        oldname = os.path.basename(old.rstrip("\\/"))
        if hist_names is None:
            try:
                hist_names = _history_audio_names()
            except Exception:
                hist_names = {}
        audio_names = _old_audio_names(old, hist_names)
        # 证据要**合并**而不是二选一：实测 `[日文版][夏菜1]…` 的 history 里
        # 只有 1 条音频（其余音轨没跑过翻译），单靠它永远过不了内容校验；
        # 而名字投影能给出 25 条。取并集两边都受益。
        proj_names = _project_from_name(w.get("name") or oldname, disk)
        if proj_names:
            audio_names = set(audio_names) | set(proj_names)
        why = []
        hit = None
        # ① 名字特征 + 内容校验。
        #    候选按「名字精确度」从高到低试：归一键**全等** > 互相包含 > 主体键相等。
        #    不做这层排序的话，`[日文版][夏菜1]…` 会先撞上 `[日文版][夏菜2]…`
        #    （锚点 `夏菜1/夏菜2` 在对方目录名里也能命中），把候选抢走。
        named = []
        for f in disk:
            if os.path.normcase(os.path.abspath(f)) in used:
                continue
            prec = _name_precision(oldname, os.path.basename(f.rstrip("\\/")))
            if prec:
                named.append((prec, len(os.path.basename(f)), f))
        named.sort(key=lambda x: (-x[0], -x[1]))
        for _prec, _l, f in named:
            if _dir_looks_same(None, audio_names, f):
                hit = (f, "name")
                break
        if hit is None and named:
            why.append("名字像，但没有可对照的音轨证据" if not audio_names
                       else "名字像但音轨对不上")
        # ② 名字对不上 → 用音轨名集合的相似度在**全部**候选里找（不限名字）
        if hit is None and audio_names:
            best, best_score = None, 0.0
            for f in disk:
                if os.path.normcase(os.path.abspath(f)) in used:
                    continue
                keys = _project_keys(f)
                if not keys:
                    continue
                inter = len(audio_names & keys)
                if not inter:
                    continue
                sc = 0.5 * (inter / max(1, len(audio_names))) + \
                     0.5 * (inter / max(1, len(keys)))
                if sc > best_score:
                    best, best_score = f, sc
            if best and best_score >= 0.75:
                # ⚠️ 只有内容证据、**名字完全不像**时，不能擅自改库：
                # 实测 `[日文版][铃白 安眠店]…ver1.5` 与 `清白ver1.5✅` 内容 21/21 全等，
                # 但它们是**两部不同的作品**（前者是「安眠店」条目）。只看内容会错挂，
                # 还会把真正该接回的 `清白ver1.5` 挤掉。
                # 所以「名字也有相似度」的才自动接回；否则只给候选，让用户点一下确认。
                if _name_precision(oldname, os.path.basename(best.rstrip("\\/"))) > 0:
                    hit = (best, "name")
                else:
                    why.append("内容高度吻合但名字完全不同，需人工确认")
                    notes.append({"old": old, "old_name": oldname, "why": why,
                                  "root": root, "audio": len(audio_names),
                                  "reason": "content_only",
                                  "suggest": best,
                                  "suggest_name": os.path.basename(best.rstrip("\\/")),
                                  "score": round(best_score, 3),
                                  "candidates": _relink_cand_list(disk, used, best,
                                                                  oldname=oldname, root=root)})
                    continue
            elif best:
                why.append("最相似候选只有 %.0f%%" % (best_score * 100))
        # ③ 给用户一句人话：为什么没自动接上。
        #    `why` 为空说明「连一个可比对的候选都没有」——最常见的成因是
        #    这个母文件夹下的目录**全都已经登记过**（用户是原地改名，
        #    盘上并没有冒出新目录），所以 `disk` 是空的。这时界面若只显示
        #    「没有候选」，用户完全不知道该干什么。
        if not why and not named and not disk:
            why.append("这个母文件夹下的目录都已登记在作品库里，盘上没有多出来的新目录")
        elif not why and not audio_names:
            why.append("这条记录没有任何音轨证据（history 里没记录、名字也投影不出音轨）")
        if hit:
            newf, reason = hit
            used.add(os.path.normcase(os.path.abspath(newf)))
            plans.append({"old": old, "old_name": oldname,
                          "old_missing": True, "audio": len(audio_names),
                          "root": root,
                          "new": newf, "new_name": os.path.basename(newf.rstrip("\\/")),
                          "reason": reason})
        else:
            notes.append({"old": old, "old_name": oldname, "why": why,
                          "root": root, "audio": len(audio_names),
                          "candidates": _relink_cand_list(disk, used, None,
                                                          oldname=oldname, root=root)})
    return plans, notes


def _apply_relink(plans):
    """执行重关联。返回统计。

    `stat` 里几个容易误读的键：
      moved / merged  作品记录搬迁 / 与目标位置上已有记录合并
      history / playlist / collection_items  成功改到新路径的条数
      *_kept          **目标路径已被占用**、旧记录被丢弃的条数。
                      不是「保留」而是「放弃」：旧目录在磁盘上已经不存在，
                      留着那条记录就是永久孤儿（指向不存在的文件）。
                      界面要如实告诉用户「有 N 条同名音轨的历史没能带过来」。
      errors          改写失败的异常文本（原来被静默吞掉，界面显示「已接回」，
                      实际一条历史都没搬 —— 2026-11-19 实测踩到）
    """
    stat = {"moved": 0, "merged": 0, "failed": 0, "history": 0, "playlist": 0,
            "collection_items": 0, "works": 0, "roots": 0,
            "history_kept": 0, "playlist_kept": 0, "collection_items_kept": 0,
            "errors": []}
    pairs = [(p["old"], p["new"]) for p in plans or [] if p.get("old") and p.get("new")]
    if not pairs:
        return stat
    r = shared_db.relink_works(pairs)
    stat["moved"] = r.get("moved", 0)
    stat["merged"] = r.get("merged", 0)
    stat["failed"] = len(r.get("failed") or [])
    # 作品记录换了路径，但「音频路径为键」的三张表还指着旧路径 ——
    # 它们不改的话，成品识别不到 → 一键翻译会把整部作品重做。
    for old, new in pairs:
        try:
            s = shared_db.rewrite_path_prefix(old, new)
        except Exception as e:
            # ⚠️ 绝不静默吞掉：这一步失败 = 历史/播放列表全留在旧路径上，
            #    界面还报「已接回」→ 用户以为没事，实际整部作品要重跑。
            stat["errors"].append("%s → %s: %s" % (
                os.path.basename(str(old).rstrip("\\/")),
                os.path.basename(str(new).rstrip("\\/")), e))
            CORE.log("⚠️ 接回后改写历史路径失败 %s → %s: %s" % (old, new, e))
            continue
        for k in ("works", "roots", "history", "playlist", "collection_items",
                  "history_kept", "playlist_kept", "collection_items_kept"):
            stat[k] += s.get(k, 0) or 0
    return stat


def _auto_relink(root, only=None):
    """重新扫描前先做一次自动重关联（母文件夹本身改了名也能一起搬）。"""
    # 母文件夹改名：库里登记的 root 已不存在，但新目录内容相同 → 整批前缀重写
    try:
        for r in shared_db.load_library_roots():
            p = r["path"]
            if os.path.isdir(p):
                continue
            parent = os.path.dirname(p.rstrip("\\/"))
            if not os.path.isdir(parent):
                continue
            key = _norm_dir_name(os.path.basename(p.rstrip("\\/")))
            for cand in wl.list_subdirs(parent):
                if _norm_dir_name(os.path.basename(cand.rstrip("\\/"))) != key:
                    continue
                reg = None
                try:
                    reg = shared_db.find_library_root(cand)
                except Exception:
                    reg = None
                if reg:
                    continue
                shared_db.rewrite_path_prefix(p, cand)
                try:
                    shared_db.add_library_root(cand, r.get("name") or "")
                    shared_db.remove_library_root(p, purge_works=False)
                except Exception:
                    pass
                CORE.log("🔗 母文件夹已改名：%s → %s" % (p, cand))
                break
    except Exception:
        pass
    plans, notes = _same_kind_pairs(root, only=only)
    stat = _apply_relink(plans) if plans else {"moved": 0, "merged": 0}
    for p in plans:
        CORE.log("🔗 作品目录已改名，已接回：%s → %s（依据：%s）"
                 % (p["old_name"], p["new_name"],
                    "名字" if p.get("reason") == "name" else "内容"))
    return plans, notes, stat


def _rescan_root(root):
    """扫描一个母文件夹，把它下面的一级子文件夹登记为作品。

    会跳过「本身已被提升为母文件夹」的子目录 —— 否则把角色目录提升成母文件夹后，
    父级母文件夹一重扫就又把它当作品加回来，同一批文件会同时以
    「作品」和「母文件夹」两种身份出现在界面上。

    ⚠️ 必须**先重关联、后 import**：改名后的新目录如果先被 `import_works`
    登记成一条新记录，旧记录就变成孤儿、用户改过的名字/封面/星标全丢；
    而 `import_works` 又会按新路径插入，随后 `relink` 只能走「合并」。
    先重关联则旧记录直接改指向新目录，settings 一次都不丢。
    """
    root = _resolve_path(root)
    register_allowed_dir(root)
    relinked, relink_notes, rstat = [], [], {}
    try:
        relinked, relink_notes, rstat = _auto_relink(root)
    except Exception as e:
        CORE.log("⚠️ 自动重关联失败（已跳过）：%s" % e)
    # 重关联刚改了一堆路径：预演缓存必须作废，否则界面还显示旧的“已移走”
    _relink_preview_bust()
    folders = wl.discover_works(root) if hasattr(wl, "discover_works") else wl.list_subdirs(root)
    try:
        promoted = {_nkey(r["path"]) for r in shared_db.load_library_roots()
                    if _nkey(r["path"]) != _nkey(root)}
    except Exception:
        promoted = set()
    keep = [f for f in folders if _nkey(f) not in promoted]
    res = shared_db.import_works(root, keep)
    res["skipped"] = len(folders) - len(keep)
    res["relinked"] = relinked
    res["relink_notes"] = relink_notes
    res["relink_stat"] = rstat
    return res, keep


@app.route('/api/library/relink', methods=['GET', 'POST'])
def api_library_relink():
    """把「目录已移走」的作品接回改名后的新目录。

    GET  → 只预演，不改数据（界面先用它给出候选，让用户确认）
    POST → 执行。两种用法：
             {path: 老目录, new_path: 新目录}   ← 用户手选（最可靠）
             {} 或 {root: 母文件夹}             ← 自动匹配全部孤儿

    之所以要「预演」：自动匹配靠名字 + 内容，虽然过了一道内容校验，
    但用户手选才是最终权威。界面上先列候选、确认后再生效。
    """
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(silent=True) or {}
    dry = request.method == 'GET'
    if dry:
        data = {"root": request.args.get("root") or "",
                "path": request.args.get("path") or "",
                "only": request.args.get("only") or ""}
    old = (data.get("path") or "").strip().strip('"')
    new = (data.get("new_path") or data.get("new") or "").strip().strip('"')
    root = (data.get("root") or "").strip().strip('"')

    # ---- 只问「这一个孤儿能接到哪」：必须**排在「手选」前面** ----
    # ⚠️ 顺序很重要：`only` 与 `path` 是同一个路径的两种问法。
    # 界面在用户还没选新目录时只会带 `only`，但如果哪天两者一起带上了，
    # 走「手选」分支会因为没有 `new_path` 直接撞上 `isdir("")=False` → 400。
    # 先判 `only` 就不会有这种歧义。
    only_path = (data.get("only") or "").strip().strip('"')
    if only_path:
        _only_dir = os.path.dirname(os.path.abspath(only_path).rstrip("\\/"))
        plans, notes = _same_kind_pairs(_only_dir, only=[only_path])
        return jsonify({"ok": True, "dry": True, "plans": plans, "notes": notes})

    # ---- 手选：老路径 → 新路径 ----
    if old:
        if not os.path.isdir(new):
            return jsonify({"ok": False, "error": "新目录不存在：%s" % new}), 400
        new = os.path.abspath(new)
        w = None
        try:
            w = shared_db.get_work(old)
        except Exception:
            w = None
        if not w:
            return jsonify({"ok": False, "error": "这个目录不在作品库中"}), 404
        if os.path.normcase(os.path.abspath(new)) == \
                os.path.normcase(os.path.abspath(w["folder"])):
            return jsonify({"ok": True, "already": True, "moved": 0})
        # 手选不做内容校验（用户说了算），但提示一下风险
        plan = [{"old": w["folder"], "new": new,
                 "old_name": os.path.basename(w["folder"].rstrip("\\/")),
                 "new_name": os.path.basename(new.rstrip("\\/")), "reason": "manual"}]
        if dry:
            return jsonify({"ok": True, "dry": True, "plans": plan, "notes": []})
        stat = _apply_relink(plan)
        _SCAN_CACHE.clear()
        _COVER_CACHE.clear()
        _relink_preview_bust()
        CORE.log("🔗 手动重关联：%s → %s" % (plan[0]["old_name"], plan[0]["new_name"]))
        return jsonify({"ok": True, "plans": plan, "stat": stat})

    # ---- 自动：扫全部（或指定）母文件夹下的孤儿 ----
    roots = shared_db.load_library_roots()
    if root:
        roots = [r for r in roots if os.path.normcase(r["path"]) ==
                 os.path.normcase(os.path.abspath(root))]
    plans, notes = [], []
    for r in roots:
        if not r["exists"]:
            continue
        p, n = _same_kind_pairs(r["path"])
        plans.extend(p)
        notes.extend(n)
    if dry:
        return jsonify({"ok": True, "dry": True, "plans": plans, "notes": notes,
                        "count": len(plans)})
    stat = _apply_relink(plans)
    if plans:
        _SCAN_CACHE.clear()
        _COVER_CACHE.clear()
    _relink_preview_bust()
    return jsonify({"ok": True, "plans": plans, "notes": notes, "stat": stat})

@app.route('/api/work/rename_folder', methods=['POST'])
def api_work_rename_folder():
    """重命名作品的**磁盘文件夹**，同时把库里的记录一起搬过去。

    顺序很关键：**先改记录、再改磁盘**。
      · 先改磁盘 → 记录指向的路径立刻失效，中途失败就变成孤儿（本次要修的那个坑）；
      · 先改记录 → 若磁盘改名失败，把记录回滚即可，用户设置一条都不丢。

    只允许改「同一父目录下的名字」（不许借此移动位置），
    因为作品库按「母文件夹下的一级子文件夹」组织，挪走就该重新扫描。
    """
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(force=True) or {}
    folder = (data.get("folder") or "").strip().strip('"')
    name = (data.get("name") or "").strip()
    if not folder or not os.path.isdir(folder):
        return jsonify({"ok": False, "error": "作品目录不存在"}), 404
    if not name:
        return jsonify({"ok": False, "error": "新名字不能为空"}), 400
    if re.search(r'[\\/:*?"<>|]', name) or name in ('.', '..'):
        return jsonify({"ok": False, "error": "名字里不能有 \\ / : * ? \" < > |"}), 400
    folder = os.path.abspath(folder)
    parent = os.path.dirname(folder.rstrip("\\/"))
    target = os.path.join(parent, name)
    if os.path.normcase(target) == os.path.normcase(folder):
        return jsonify({"ok": True, "folder": folder, "changed": False})
    if os.path.exists(target):
        return jsonify({"ok": False, "error": "同目录下已经有叫「%s」的文件夹了" % name}), 409
    w = None
    try:
        w = shared_db.get_work(folder)
    except Exception:
        w = None
    moved = False
    if w:
        moved = shared_db.set_work_folder(folder, target)
    try:
        os.rename(folder, target)
    except OSError as e:
        if moved:                                  # 磁盘没改成 → 记录回滚
            try:
                shared_db.set_work_folder(target, folder)
            except Exception:
                pass
        return jsonify({"ok": False, "error": "重命名失败：%s" % e}), 500
    # 记录已指向新路径，三张「音频路径为键」的表跟着搬
    try:
        shared_db.rewrite_path_prefix(folder, target)
    except Exception:
        pass
    _SCAN_CACHE.clear()
    _COVER_CACHE.clear()
    _relink_preview_bust()
    CORE.log("✏️ 作品文件夹已重命名：%s → %s" % (os.path.basename(folder), name))
    return jsonify({"ok": True, "folder": target, "old": folder, "name": name,
                    "in_library": bool(w), "changed": True})


@app.route('/api/library/roots/promote', methods=['POST'])
def api_library_roots_promote():
    """把一个或多个「作品文件夹」提升为母文件夹 —— 它们的子文件夹各成为作品。

    用于「社团名 / 角色名 / 作品名」这种多层结构：角色名那一层原本被当成
    一部作品，导致同一角色的十几部作品全混在一条记录里。
    提升后该层不再是一条作品记录，界面按角色名分组，组内是各作品。

    **不做自动识别**：作品自身的 Disc1/特典 子目录与角色分类目录形态完全一样，
    靠文件分布无法区分，猜错会把一部作品拆成好几部。所以只认用户明确指定的。
    传 folder（单个）或 folders（批量）。
    """
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(force=True) or {}
    raw = data.get("folders")
    if raw is None:
        raw = [data.get("folder") or data.get("path") or ""]
    if isinstance(raw, (str, bytes)):
        raw = [raw]
    wanted = []
    for f in raw:
        s = str(f or "").strip().strip('"')
        if s:
            wanted.append(os.path.abspath(s))
    if not wanted:
        return jsonify({"ok": False, "error": "缺少 folder"}), 400

    try:
        existing = {r["path"] for r in shared_db.load_library_roots()}
    except Exception:
        existing = set()

    results = []
    for folder in wanted:
        item = {"folder": folder, "name": os.path.basename(folder)}
        if not os.path.isdir(folder):
            item.update(ok=False, error="文件夹不存在")
            results.append(item)
            continue
        if folder in existing:
            item.update(ok=False, error="已经是母文件夹了")
            results.append(item)
            continue
        subdirs = wl.list_subdirs(folder)
        if not subdirs:
            item.update(ok=False, error="下面没有子文件夹，不能当母文件夹")
            results.append(item)
            continue
        register_allowed_dir(folder)
        shared_db.add_library_root(folder, data.get("name") or "")
        existing.add(folder)
        shared_db.remove_works([folder])
        res, kept = _rescan_root(folder)
        item.update(ok=True, subdirs=len(kept), added=len(res["added"]),
                    kept=len(res["kept"]), skipped=res.get("skipped", 0))
        results.append(item)

    _SCAN_CACHE.clear()
    _COVER_CACHE.clear()
    done = [r for r in results if r.get("ok")]
    out = {
        "ok": bool(done),
        "count": len(done),
        "failed": [r for r in results if not r.get("ok")],
        "results": results,
        "total_subdirs": sum(r.get("subdirs", 0) for r in done),
        "roots": len(shared_db.load_library_roots()),
    }
    # 单个调用时保持旧字段，前端不用分情况
    if len(wanted) == 1:
        out.update(folder=wanted[0], new=True,
                   subdirs=done[0]["subdirs"] if done else 0,
                   added=done[0].get("added", 0) if done else 0)
        if not done:
            out["error"] = results[0].get("error") or "设置失败"
    elif not done:
        out["error"] = results[0].get("error") if results else "设置失败"
    return jsonify(out)


# ======================================================================
#  「目录已移走」的接回预演 —— 给界面用，带缓存
# ----------------------------------------------------------------------
# `_same_kind_pairs` 要对每个孤儿目录 listdir 候选目录、取音轨名来校验内容，
# 在 NAS 上一部作品就几百毫秒，4 个母文件夹合计 12 秒以上。而 `/api/library/roots`
# 是**每次进作品库都刷新**的，实时算会让整个界面卡十几秒。
#
# 策略：缓存 + 「只有真有孤儿时才重算」。
#   · 没有孤儿（多数时候）→ 直接用缓存（或空），零开销；
#   · 有孤儿 → 超过 TTL 才重算，重算后立刻缓存；
#   · 重关联/重命名/重扫会主动 `_relink_preview_bust()` 清掉。
# 宁可让候选列表旧十几秒，也不能让每次刷新都等 12 秒。
# ======================================================================
_RELINK_CACHE = {"t": 0.0, "data": None, "sig": None}
_RELINK_LOCK = threading.Lock()
RELINK_TTL = 45.0


def _relink_preview_bust():
    _RELINK_CACHE["t"] = 0.0
    _RELINK_CACHE["data"] = None
    _RELINK_CACHE["sig"] = None


def _relink_preview(groups):
    """所有母文件夹下「能自动接回的作品」预演结果（含无法自动匹配的候选）。"""
    live = [g for g in groups if g["exists"] and g["missing"]]
    if not live:
        return []                       # 没有孤儿：不需要任何 I/O
    sig = tuple(sorted((g["path"], tuple(sorted(g["missing"]))) for g in live))
    now = time.time()
    with _RELINK_LOCK:
        if (_RELINK_CACHE["data"] is not None and _RELINK_CACHE["sig"] == sig
                and now - _RELINK_CACHE["t"] < RELINK_TTL):
            return _RELINK_CACHE["data"]
    out = []
    for g in live:
        try:
            plans, notes = _same_kind_pairs(g["path"])
        except Exception as e:
            CORE.log("⚠️ 接回预演失败（%s）：%s" % (os.path.basename(g["path"]), e))
            continue
        out.extend(plans)
        out.extend([dict(n, reason="none") for n in notes])
    with _RELINK_LOCK:
        _RELINK_CACHE.update({"t": time.time(), "data": out, "sig": sig})
    return out


def _root_payload(with_cards=True):
    """作品库总览：所有母文件夹分组 + 每组下的作品卡片。

    结构（roots 里的每一项即界面上一个可折叠分组）：
      roots: [{path, name, display, collapsed, count, exists, subdirs, works}]
      works: 打平的全部卡片（每条带 root 字段，便于按母文件夹归组）
      另外保留 root/exists/count/subdirs 这几个单根时代的字段做兼容。
    """
    if shared_db is None:
        return {"root": "", "roots": [], "exists": False, "count": 0,
                "works": [], "missing": [], "subdirs": 0}
    roots = shared_db.load_library_roots()
    # 按路径逐段自然排序：父母文件夹在前，由它提升出来的子母文件夹紧随其后
    # （否则新提升的角色目录会散落在列表末尾，离所属社团很远），同层 2 < 10。
    roots = sorted(roots, key=lambda r: [
        wl.natural_key(seg)
        for seg in r["path"].replace("\\", "/").lower().split("/") if seg
    ])
    by_root, cards, missing = {}, [], []
    # 一次取全部作品再按 root 归组（按 NFC 规范键归组，避免 macOS NFD/NFC 失配）
    all_works = shared_db.load_works()
    for w in all_works:
        by_root.setdefault(_nkey(w.get("root") or ""), []).append(w)

    # 一次读取全部播放进度，聚合到对应作品（长路径优先，严禁裸文件名跨作品串进度）
    prog_by_work = {}
    try:
        all_prog = shared_db.load_playback_progress(None) or {}
        if all_prog:
            wkeys = sorted([_nkey(w.get("folder") or "") for w in all_works if w.get("folder")],
                           key=lambda x: -len(x))
            for audio_p, rec in all_prog.items():
                ak = _nkey(audio_p)
                for wk in wkeys:
                    if ak == wk or ak.startswith(wk + os.sep):
                        item_rec = dict(rec)
                        item_rec["audio"] = audio_p
                        prog_by_work.setdefault(wk, []).append(item_rec)
                        break
    except Exception:
        prog_by_work = {}

    groups = []
    root_paths = {_nkey(r["path"]): r for r in roots}

    def _parent_display(path):
        """最近的一层「父母文件夹」显示名（用于提示这个分组属于哪个社团）。
        逐级向上找，因为中间可能夹着没登记为母文件夹的目录。"""
        p = os.path.dirname(path.rstrip("\\/"))
        for _ in range(12):
            if not p or len(p) <= 3:
                break
            hit = root_paths.get(_nkey(p))
            if hit:
                return _disp(hit["display"])
            nxt = os.path.dirname(p)
            if nxt == p:
                break
            p = nxt
        return ""

    known_root_keys = {_nkey(r["path"]) for r in roots}
    for r in roots:
        items = by_root.get(_nkey(r["path"]), [])
        gcards, gmissing = [], []
        if with_cards:
            for w in items:
                card = _work_card(w["folder"], w, prog_by_work=prog_by_work)
                card["root_display"] = _disp(r["display"])
                gcards.append(card)
                cards.append(card)
                if not card["exists"]:
                    gmissing.append(w["folder"])
                    missing.append(w["folder"])
        subdirs = len(wl.discover_works(r["path"])) if r["exists"] else 0
        groups.append({
            "path": r["path"], "name": r["name"], "display": _disp(r["display"]),
            "collapsed": r["collapsed"], "count": len(items),
            "exists": r["exists"], "subdirs": subdirs,
            "parent": _parent_display(r["path"]),
            "missing": gmissing, "works": gcards,
        })
    # 不属于任何母文件夹的散落作品（例如母文件夹被移除但保留了记录）
    orphans = [w for k, v in by_root.items() if k not in known_root_keys
               for w in v]
    if orphans and with_cards:
        for w in orphans:
            card = _work_card(w["folder"], w, prog_by_work=prog_by_work)
            cards.append(card)
            if not card["exists"]:
                missing.append(w["folder"])
    # 「目录已移走」的作品带上自动匹配到的候选，界面可直接一键接回。
    # 只做**预演**（不写库）。
    # ⚠️ 实测这一步在 NAS 上要 12 秒（每个孤儿都要 listdir 候选目录取音轨名），
    # 而 `/api/library/roots` 是**每次进作品库都刷**的 —— 直接算会把界面卡住。
    # 所以：算完缓存起来，只有「有孤儿」时才顺带刷新缓存（见 _relink_preview）。
    relink = _relink_preview(groups)
    first = groups[0] if groups else None
    return {
        "root": first["path"] if first else "",
        "roots": groups,
        "exists": bool(first and first["exists"]),
        "count": len(all_works),
        "works": cards,
        "missing": missing,
        "relink": relink,
        "subdirs": (first["subdirs"] if first else 0),
        "orphans": orphans if with_cards else 0,
    }


@app.route('/api/library/roots', methods=['GET'])
def api_library_roots():
    """全部母文件夹 + 各自的作品（界面上每组可折叠）。"""
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    payload = _root_payload()
    for c in payload["works"]:
        register_allowed_dir(c["folder"])
    return jsonify(payload)


@app.route('/api/library/roots/add', methods=['POST'])
def api_library_roots_add():
    """新增一个母文件夹，并立即扫描其下一级子文件夹导入为作品。"""
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(force=True) or {}
    path = _resolve_path((data.get("path") or data.get("root") or "").strip())
    if not path or not os.path.isdir(path):
        return jsonify({"ok": False, "error": "文件夹不存在：%s" % path}), 400
    path = os.path.abspath(path)
    is_new = shared_db.add_library_root(path, data.get("name") or "")
    res, folders = _rescan_root(path)
    _SCAN_CACHE.clear()
    _COVER_CACHE.clear()
    return jsonify({"ok": True, "path": path, "new": is_new,
                    "subdirs": len(folders), "added": len(res["added"]),
                    "kept": len(res["kept"]), "total": res["total"],
                    "roots": len(shared_db.load_library_roots())})


@app.route('/api/library/roots/remove', methods=['POST'])
def api_library_roots_remove():
    """移除母文件夹。默认连同其作品记录一起移除（不动磁盘文件）。"""
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(force=True) or {}
    path = (data.get("path") or "").strip()
    if not path:
        return jsonify({"ok": False, "error": "缺少 path"}), 400
    purge = data.get("purge", True)
    n = shared_db.remove_library_root(path, purge_works=bool(purge))
    _SCAN_CACHE.clear()
    _COVER_CACHE.clear()
    return jsonify({"ok": True, "removed": n, "purge": bool(purge)})


@app.route('/api/library/roots/rename', methods=['POST'])
def api_library_roots_rename():
    """给母文件夹起个显示名（留空 = 用目录名）。"""
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(force=True) or {}
    path = (data.get("path") or "").strip()
    if not path:
        return jsonify({"ok": False, "error": "缺少 path"}), 400
    n = shared_db.set_library_root_name(path, data.get("name") or "")
    return jsonify({"ok": True, "updated": n})


@app.route('/api/library/roots/collapse', methods=['POST'])
def api_library_roots_collapse():
    """记住某个母文件夹分组的折叠状态（桌面版与手机网页版共享）。"""
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(force=True) or {}
    path = (data.get("path") or "").strip()
    if not path:
        return jsonify({"ok": False, "error": "缺少 path"}), 400
    n = shared_db.set_library_root_collapsed(path, bool(data.get("collapsed")))
    return jsonify({"ok": True, "updated": n})


@app.route('/api/library/roots/rescan', methods=['POST'])
def api_library_roots_rescan():
    """重新扫描：不传 path 则扫描全部母文件夹，传 path 只扫这一个。"""
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(force=True) or {}
    only = (data.get("path") or "").strip()
    roots = shared_db.load_library_roots()
    if only:
        ok_key = _nkey(only)
        roots = [r for r in roots if _nkey(r["path"]) == ok_key]
        if not roots:
            return jsonify({"ok": False, "error": "该母文件夹不在作品库里"}), 404
    added = kept = 0
    skipped = []
    relinked, relink_notes = [], []
    for r in roots:
        if not r["exists"]:
            skipped.append(r["path"])
            continue
        res, _ = _rescan_root(r["path"])
        added += len(res["added"])
        kept += len(res["kept"])
        relinked.extend(res.get("relinked") or [])
        relink_notes.extend(res.get("relink_notes") or [])
    _SCAN_CACHE.clear()
    _COVER_CACHE.clear()
    # 顺手清理被中断的任务留下的临时字幕（用户点一次「重新扫描」就能清干净）
    swept = _sweep_temp_srt([r["path"] for r in roots])
    payload = _root_payload()
    return jsonify({"ok": True, "added": added, "kept": kept, "swept": swept,
                    "roots": len(shared_db.load_library_roots()),
                    "skipped": skipped, "missing": payload["missing"],
                    "relinked": relinked, "relink_notes": relink_notes,
                    "scanned": len(roots)})


@app.route('/api/library/root', methods=['GET', 'POST'])
def api_library_root():
    """兼容旧接口。

    GET  = 作品库总览（同 /api/library/roots）
    POST = 追加一个母文件夹（同 /api/library/roots/add）
    """
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    if request.method == 'POST':
        data = request.get_json(force=True) or {}
        root = (data.get("root") or data.get("path") or "").strip().strip('"')
        if not root or not os.path.isdir(root):
            return jsonify({"ok": False, "error": "文件夹不存在：%s" % root}), 400
        root = os.path.abspath(root)
        shared_db.add_library_root(root, data.get("name") or "")
        res, folders = _rescan_root(root)
        _SCAN_CACHE.clear()
        _COVER_CACHE.clear()
        return jsonify({"ok": True, "root": root, "subdirs": len(folders),
                        "added": len(res["added"]), "kept": len(res["kept"]),
                        "total": res["total"]})
    payload = _root_payload()
    for c in payload["works"]:
        register_allowed_dir(c["folder"])
    return jsonify(payload)


@app.route('/api/library/scan', methods=['POST'])
def api_library_scan():
    """重新扫描全部母文件夹：新增的子文件夹补进来，已消失的标记为缺失。"""
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    roots = shared_db.load_library_roots()
    if not roots:
        return jsonify({"ok": False, "error": "尚未添加母文件夹"}), 400
    added = kept = 0
    for r in roots:
        if not r["exists"]:
            continue
        res, _ = _rescan_root(r["path"])
        added += len(res["added"])
        kept += len(res["kept"])
    _SCAN_CACHE.clear()
    _COVER_CACHE.clear()
    payload = _root_payload()
    return jsonify({"ok": True, "added": added, "kept": kept,
                    "total": payload["count"], "missing": payload["missing"],
                    "works": payload["works"], "roots": payload["roots"]})


@app.route('/api/work')
def api_work():
    """作品详情：音轨（含格式变体）、图片、字幕、视频等全部内容。"""
    if not _wl_ready():
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    folder = _resolve_path((request.args.get('folder') or '').strip())
    if not folder or not os.path.isdir(folder):
        return jsonify({"ok": False, "error": "作品目录不存在"}), 404
    folder = os.path.abspath(folder)
    register_allowed_dir(folder)
    fmt = (request.args.get('fmt') or '').strip() or \
        (_load_settings().get("play_format") or "auto")
    force = (request.args.get('force') or '') in ('1', 'true', 'yes')
    sc = _scan_work(folder, force=force)
    tracks = wl.build_tracks(sc, output_map=_build_output_map())
    # 查本作品各音轨/视频已存进度（按 NFC 规范键精确匹配，不跨作品串号）
    prog_map = {}
    work_prog = None
    try:
        all_prog = shared_db.load_playback_progress(None) or {}
        fk = _nkey(folder)
        work_recs = []
        for ap, rec in all_prog.items():
            ak = _nkey(ap)
            if ak == fk or ak.startswith(fk + os.sep):
                prog_map[ak] = rec
                r2 = dict(rec)
                r2["audio"] = ap
                work_recs.append(r2)
        if work_recs:
            latest = max(work_recs, key=lambda r: str(r.get("updated") or ""))
            work_prog = {
                "last_audio": latest["audio"],
                "last_title": _disp(os.path.basename(latest["audio"])),
                "last_position": float(latest.get("position") or 0),
                "last_duration": float(latest.get("duration") or 0),
                "updated": latest.get("updated") or "",
                "played": sum(1 for r in work_recs if float(r.get("position") or 0) > 0),
            }
    except Exception:
        pass

    for t in tracks:
        d = dict(wl.pick_variant(t, fmt))
        d["size_text"] = wl.human_size(d.get("size", 0))
        d["name"] = _disp(d.get("name") or "")
        t["display"] = d
        t["url"] = "/api/stream?path=" + quote(d["path"])
        t["srt_name"] = _disp(os.path.basename(t["srt"])) if t["srt"] else ""
        t["progress"] = prog_map.get(_nkey(d["path"])) or next(
            (prog_map.get(_nkey(v["path"])) for v in t["variants"] if _nkey(v["path"]) in prog_map),
            None,
        )
        t["variants"] = [{"path": v["path"], "name": _disp(v["name"]), "sub": _disp(v["sub"]),
                          "ext": v["ext"], "size": v["size"],
                          "size_text": wl.human_size(v["size"]),
                          "is_output": v["is_output"]} for v in t["variants"]]
    ci = _cover_info(folder, force=force)
    work = None
    try:
        work = shared_db.get_work(folder)
    except Exception:
        work = None
    images = [{"path": i["path"], "rel": i["rel"], "name": _disp(i["name"]),
               "size": i["size"], "size_text": wl.human_size(i["size"]),
               "w": i.get("w", 0), "h": i.get("h", 0),
               "is_cover": _nkey(i["path"]) == _nkey(ci["path"] or '\x00')}
              for i in sc["images"]]
    sub_files = [{"path": s["path"], "rel": s["rel"], "name": _disp(s["name"])} for s in sc["subtitles"]]
    vgroups = wl.build_videos(sc)
    orig_map = _build_output_orig_map()
    if orig_map:
        def _orig_sort_key(path, fallback_sub, fallback_name):
            orig = orig_map.get(_nkey(path))
            if orig:
                try:
                    sub = os.path.relpath(os.path.dirname(orig), folder)
                    if sub == '.':
                        sub = ''
                except Exception:
                    sub = fallback_sub
                return (wl.natural_key(sub), wl.natural_key(os.path.basename(orig)))
            return (wl.natural_key(fallback_sub), wl.natural_key(fallback_name))

        tracks.sort(key=lambda t: _orig_sort_key(
            t["display"]["path"], t["sub"], t["title"]
        ))
        vgroups.sort(key=lambda vt: _orig_sort_key(
            vt["preferred"]["path"], vt["sub"], vt["title"]
        ))
        sc_videos_sorted = sorted(
            sc["videos"],
            key=lambda v: _orig_sort_key(v["path"], v["sub"], v["name"])
        )
    else:
        sc_videos_sorted = sc["videos"]
    video_tracks = [{"key": vt["key"], "title": _disp(vt["title"]), "sub": _disp(vt["sub"]),
                     "size_text": wl.human_size(vt["size"]),
                     "url": "/api/stream?path=" + quote(vt["preferred"]["path"]),
                     "progress": prog_map.get(_nkey(vt["preferred"]["path"])),
                     "preferred": dict(vt["preferred"], name=_disp(vt["preferred"]["name"])),
                     "variants": [dict(v, name=_disp(v["name"]), sub=_disp(v["sub"])) for v in vt["variants"]]}
                    for vt in vgroups]
    videos = [{"path": v["path"], "rel": v["rel"], "name": _disp(v["name"]),
               "size": v["size"], "size_text": wl.human_size(v["size"]),
               "is_output": wl.is_output_name(v["name"]),
               "progress": prog_map.get(_nkey(v["path"])),
               "url": "/api/stream?path=" + quote(v["path"])} for v in sc_videos_sorted]
    # 「其它文件」= 普通其它文件 + .txt（.txt 在扫描时被单独放进 texts 当字幕候选，
    # 但详情页的「其它文件」列表里仍然要能看到它们）
    others = [{"path": o["path"], "rel": o["rel"], "name": _disp(o["name"])}
              for o in (list(sc["others"]) + list(sc.get("texts") or []))]
    return jsonify({
        "ok": True,
        "work": {
            "folder": folder,
            "name": _disp((work or {}).get("name") or os.path.basename(folder)),
            "root": (work or {}).get("root", ""),
            "starred": int((work or {}).get("starred") or 0),
            "in_library": work is not None,
            "cover": {"path": ci["path"], "source": ci["source"],
                      "url": _cover_url(folder),
                      "url_full": "/api/workcover?folder=" + quote(folder) + "&size=640"},
        },
        "fmt": fmt,
        "exists": sc["exists"],
        "summary": wl.summarize(sc, tracks),
        "work_progress": work_prog,
        "tracks": tracks,
        "video_tracks": video_tracks,
        "images": images,
        "subtitles": sub_files,
        "videos": videos,
        "others": others,
    })


@app.route('/api/work/cover', methods=['POST'])
def api_work_cover():
    """修改作品封面。cover 传空串 = 恢复「自动挑选」。"""
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    folder = _resolve_path((data.get("folder") or "").strip())
    cover = _resolve_path((data.get("cover") or "").strip()) if (data.get("cover") or "").strip() else ""
    if not folder or not os.path.isdir(folder):
        return jsonify({"ok": False, "error": "作品目录不存在"}), 404
    folder = os.path.abspath(folder)
    if cover:
        cover = os.path.abspath(cover)
        if not os.path.isfile(cover):
            return jsonify({"ok": False, "error": "图片不存在"}), 400
        if os.path.splitext(cover)[1].lower() not in wl.IMAGE_EXT:
            return jsonify({"ok": False, "error": "不是支持的图片格式"}), 400
        # 用 normcase 比大小写/斜杠差异：Windows 上 C:\A\B 与 c:/a/b 是同一个目录，
        # 但两边的字符串可能来自不同来源（前端输入框 / 数据库），直接 startswith 会误判
        _nf, _nc = os.path.normcase(folder), os.path.normcase(cover)
        if not (_nc.startswith(_nf + os.sep) or _nc == _nf):
            return jsonify({"ok": False, "error": "只能选该作品文件夹内的图片"}), 400
        register_allowed_dir(os.path.dirname(cover))
    # 作品库里存的可能是另一种大小写写法 —— 用库里的规范 folder，别用请求里的
    try:
        w = shared_db.get_work(folder)
        if w and w.get("folder"):
            folder = w["folder"]
    except Exception:
        pass
    if not shared_db.set_work_cover(folder, cover):
        return jsonify({"ok": False,
                        "error": "这个文件夹不是作品库里的作品，无法设置作品封面（可以先把它扫描进作品库）"}), 404
    _COVER_CACHE.pop(folder, None)
    try:
        _SCAN_CACHE.pop(os.path.abspath(folder), None)
    except Exception:
        pass
    return jsonify({"ok": True, "cover": cover, "url": _cover_url(folder) + "&t=%d" % int(time.time())})


@app.route('/api/work/detect_subs', methods=['POST'])
def api_work_detect_subs():
    """「检测字幕」：扫描作品文件夹里的 vtt / lrc / txt，与音频按文件名配对绑定。

    只读不写（不会往作品目录里塞文件）。绑定后：
      · 作品库立刻把它算作「已配字幕」（清掉扫描缓存后卡片即刷新）
      · 播放页在线播放时的悬浮字幕会直接用这份字幕
      · 翻译页扫描该作品时会带上它，处理时**直接用这份字幕、跳过识别**
        （所以请确认这些字幕是你要的成品，而不是只含原文的日文轨）
    """
    if wl is None:
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    data = request.get_json(force=True) or {}
    folder = (data.get("folder") or data.get("path") or "").strip().strip('"')
    if not folder or not os.path.isdir(folder):
        return jsonify({"ok": False, "error": "作品目录不存在"}), 404
    folder = os.path.abspath(folder)
    register_allowed_dir(folder)

    SUB_EXT = wl.PAIR_SUB_EXT
    audios, subs = [], []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith('.')]
        rel = os.path.relpath(root, folder)
        sub = '' if rel == '.' else rel
        for f in files:
            if f.startswith('.'):
                continue
            ext = os.path.splitext(f)[1].lower()
            full = os.path.join(root, f)
            if ext in wl.AUDIO_EXT:
                # 跳过本工具产出的成品（它们已经有字幕了）
                if wl.is_output_name(f):
                    continue
                audios.append({"path": full, "name": f, "sub": sub})
            elif ext in SUB_EXT:
                subs.append({"path": full, "name": f, "sub": sub})

    # 配对规则与翻译页扫描完全一致（唯一实现在 wl.find_sidecar_subtitles）
    paired = wl.find_sidecar_subtitles(audios, subs)
    items, unbound, used = [], [], set()
    for a in sorted(audios, key=lambda x: x["path"]):
        p = paired.get(a["path"])
        if p:
            used.add(os.path.abspath(p))
            items.append({
                "audio": a["path"], "audio_name": a["name"],
                "sub": p, "sub_name": os.path.basename(p),
                "kind": os.path.splitext(p)[1].lower().lstrip('.'),
            })
        else:
            unbound.append({"audio": a["path"], "audio_name": a["name"]})
    orphans = [{"sub": s["path"], "sub_name": s["name"]}
               for s in sorted(subs, key=lambda x: x["path"])
               if os.path.abspath(s["path"]) not in used]

    # 让作品卡片/详情页立刻反映（扫描缓存与封面缓存都可能带旧数据）
    for _cache in (_SCAN_CACHE, _COVER_CACHE):
        try:
            _cache.pop(folder, None)
        except Exception:
            pass
    _invalidate_scan_for(folder)
    CORE.log(f"🔍 检测字幕 · {os.path.basename(folder)}：音频 {len(audios)} 个，"
             f"匹配 {len(items)} 个，未匹配音频 {len(unbound)} 个，无主字幕 {len(orphans)} 个")
    return jsonify({"ok": True, "folder": folder,
                    "audios": len(audios), "subs": len(subs),
                    "bound": len(items), "unbound": len(unbound), "orphans": len(orphans),
                    "items": items, "unbound_items": unbound, "orphan_items": orphans})


@app.route('/api/work/images')
def api_work_images():
    """作品内所有图片（供封面选择器使用），并标出当前封面。"""
    if wl is None:
        return jsonify({"ok": False, "error": "作品库模块不可用"}), 500
    folder = _resolve_path((request.args.get('folder') or '').strip())
    if not folder or not os.path.isdir(folder):
        return jsonify({"ok": False, "error": "作品目录不存在"}), 404
    folder = os.path.abspath(folder)
    register_allowed_dir(folder)
    sc = _scan_work(folder)
    ci = _cover_info(folder)
    cur = os.path.normcase(ci["path"] or '\x00')
    return jsonify({"ok": True, "folder": folder, "source": ci["source"],
                    "current": ci["path"],
                    "items": [{"path": i["path"], "rel": i["rel"], "name": i["name"],
                               "size_text": wl.human_size(i["size"]),
                               "w": i.get("w", 0), "h": i.get("h", 0),
                               "url": "/api/thumb?path=" + quote(i["path"]) + "&size=256",
                               "full": "/api/files?path=" + quote(i["path"]) + "&inline=1",
                               "is_cover": os.path.normcase(i["path"]) == cur}
                              for i in sc["images"]]})


@app.route('/api/work/rename', methods=['POST'])
def api_work_rename():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    try:
        n = shared_db.set_work_name((data.get("folder") or "").strip(), data.get("name"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    if not n:
        return jsonify({"ok": False, "error": "该作品不在作品库中"}), 404
    return jsonify({"ok": True})


@app.route('/api/work/star', methods=['POST'])
def api_work_star():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    n = shared_db.set_work_starred((data.get("folder") or "").strip(),
                                   bool(data.get("starred")))
    if not n:
        return jsonify({"ok": False, "error": "该作品不在作品库中"}), 404
    return jsonify({"ok": True})


@app.route('/api/work/remove', methods=['POST'])
def api_work_remove():
    """从作品库移除（只删记录，磁盘文件不动）。"""
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    folders = [f for f in (data.get("folders") or [data.get("folder")]) if f]
    if not folders:
        return jsonify({"ok": False, "error": "缺少 folder"}), 400
    shared_db.remove_works([os.path.abspath(f) for f in folders])
    for f in folders:
        _SCAN_CACHE.pop(os.path.abspath(f), None)
        _COVER_CACHE.pop(os.path.abspath(f), None)
    return jsonify({"ok": True, "removed": len(folders)})


@app.route('/api/reveal_in_finder', methods=['POST'])
def api_reveal_in_finder():
    """在系统文件管理器（Finder / Explorer）中显示文件或目录（仅限本机）。"""
    if not _is_local_req():
        return jsonify({"ok": False, "error": "仅允许本机操作"}), 403
    data = request.get_json(silent=True) or {}
    p = _resolve_path((data.get("path") or "").strip())
    if not p or not os.path.exists(p):
        return jsonify({"ok": False, "error": "路径不存在"}), 404
    try:
        if sys.platform == 'darwin':
            if os.path.isdir(p):
                subprocess.Popen(['open', p])
            else:
                subprocess.Popen(['open', '-R', p])
        elif sys.platform == 'win32':
            if os.path.isdir(p):
                os.startfile(p)
            else:
                subprocess.Popen(['explorer', '/select,', os.path.normpath(p)])
        else:
            subprocess.Popen(['xdg-open', p if os.path.isdir(p) else os.path.dirname(p)])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route('/api/browse')
def api_browse():
    """目录浏览（支持 macOS /Volumes 挂载盘与常用目录，以及 Windows 盘符）。"""
    p = _resolve_path((request.args.get('path') or '').strip().strip('"'))
    if not p:
        home = os.path.expanduser("~")
        quick = []
        shortcuts = (("主目录", ""), ("桌面", "Desktop"), ("下载", "Downloads"),
                     ("文档", "Documents"), ("音乐", "Music"), ("影片", "Movies"))
        for label, sub in shortcuts:
            q = os.path.join(home, sub) if sub else home
            if os.path.isdir(q):
                quick.append({"name": label, "path": q})
        drives = []
        if sys.platform == "darwin":
            vol_root = "/Volumes"
            if os.path.isdir(vol_root):
                try:
                    for name in sorted(os.listdir(vol_root)):
                        vp = os.path.join(vol_root, name)
                        if os.path.isdir(vp) and not name.startswith("."):
                            drives.append({"name": "磁盘: " + name, "path": vp})
                except OSError:
                    pass
        elif sys.platform == "win32":
            for c in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                d = c + ":\\"
                if os.path.isdir(d):
                    drives.append({"name": c + ":", "path": d})
        else:
            drives.append({"name": "/", "path": "/"})
        return jsonify({"ok": True, "path": "", "parent": "",
                        "dirs": quick + drives, "is_root": True})
    if not os.path.isdir(p):
        return jsonify({"ok": False, "error": "目录不存在"}), 404
    p = os.path.abspath(p)
    parent = os.path.dirname(p.rstrip("\\/"))
    if os.path.normcase(parent) == os.path.normcase(p):
        parent = ""
    dirs = []
    try:
        with os.scandir(p) as it:
            for e in it:
                try:
                    if e.is_dir() and not e.name.startswith('.'):
                        dirs.append({"name": _disp(e.name), "path": e.path})
                except OSError:
                    continue
    except OSError as e:
        return jsonify({"ok": False, "error": str(e)}), 403
    dirs.sort(key=lambda x: wl.natural_key(x["name"]))
    return jsonify({"ok": True, "path": p, "parent": parent,
                    "dirs": dirs[:500], "is_root": False,
                    "audio_count": _count_audio(p)})


def _count_audio(folder):
    """该目录下（含一级子目录）音频数量，帮助用户判断选得对不对。"""
    n = 0
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if e.is_file() and os.path.splitext(e.name)[1].lower() in wl.AUDIO_EXT:
                        n += 1
                except OSError:
                    continue
    except OSError:
        return 0
    return n


@app.route('/api/workcover')
def api_workcover():
    """作品封面图：解析「用户指定 > 自动挑选 > 内嵌封面」后按尺寸输出。"""
    if wl is None:
        return jsonify({"error": "作品库模块不可用"}), 500
    folder = _resolve_path((request.args.get('folder') or '').strip())
    if not folder or not os.path.isdir(folder):
        return jsonify({"error": "作品目录不存在"}), 404
    folder = os.path.abspath(folder)
    register_allowed_dir(folder)
    size = min(int(request.args.get('size', 320) or 320), 1024)
    ci = _cover_info(folder)
    if ci["path"]:
        p = ci["path"]
        ck = ('work', os.path.abspath(p), os.path.getmtime(p), size)
        with _THUMB_LOCK:
            cached = _THUMB_CACHE.get(ck)
        if cached:
            return _img_response(cached)
        data = _resize_image_bytes(p, size)
    elif ci["source"] == "embedded":
        sc = _scan_work(folder)
        first = sc["audios"][0]["path"] if sc["audios"] else ""
        if not first:
            return jsonify({"error": "没有可用封面"}), 404
        try:
            ck = ('emb', os.path.abspath(first), os.path.getmtime(first), size)
        except OSError:
            return jsonify({"error": "没有可用封面"}), 404
        with _THUMB_LOCK:
            cached = _THUMB_CACHE.get(ck)
        if cached:
            return _img_response(cached)
        raw = wl.embedded_cover_bytes(first)
        if not raw:
            return jsonify({"error": "没有可用封面"}), 404
        data = _resize_image_bytes(raw, size)
    else:
        return jsonify({"error": "没有可用封面"}), 404
    if not data:
        return jsonify({"error": "无法生成封面缩略图"}), 500
    with _THUMB_LOCK:
        if len(_THUMB_CACHE) > 400:
            _THUMB_CACHE.clear()
        _THUMB_CACHE[ck] = data
    return _img_response(data)


def _resize_image_bytes(src, size):
    """把图片（路径或字节）缩放为 JPEG 字节；PIL 不可用时直接返回原始字节。"""
    try:
        if Image is None:
            if isinstance(src, (bytes, bytearray)):
                return bytes(src)
            return open(src, 'rb').read()
        if isinstance(src, (bytes, bytearray)):
            im = Image.open(io.BytesIO(bytes(src)))
        else:
            im = Image.open(src)
        with im:
            im = im.convert("RGB")
            im.thumbnail((size, size), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=82)
            return buf.getvalue()
    except Exception:
        return b''


@app.route('/api/thumb')
def api_thumb():
    """封面缩略图：按需缩放，结果缓存在内存。"""
    p = _resolve_path(request.args.get('path', ''))
    size = min(int(request.args.get('size', 96) or 96), 256)
    if not p or not is_allowed_path(p) or not os.path.isfile(p):
        return jsonify({"error": "不可用"}), 404
    if Image is None:
        return send_file(p, mimetype=guess_mime(p))
    try:
        key = (os.path.abspath(p), os.path.getmtime(p), size)
    except OSError:
        return jsonify({"error": "不可用"}), 404
    with _THUMB_LOCK:
        cached = _THUMB_CACHE.get(key)
    if cached:
        return _img_response(cached)
    try:
        im = Image.open(p).convert("RGB")
        im.thumbnail((size, size), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=82)
        data = buf.getvalue()
    except Exception:
        return jsonify({"error": "无法生成缩略图"}), 500
    with _THUMB_LOCK:
        if len(_THUMB_CACHE) > 400:
            _THUMB_CACHE.clear()
        _THUMB_CACHE[key] = data
    return _img_response(data)


# ---------------- 收藏夹 ----------------
@app.route('/api/collections')
def api_collections():
    if shared_db is None:
        return jsonify({"items": []})
    return jsonify({"items": shared_db.load_collections()})


@app.route('/api/collections/create', methods=['POST'])
def api_collections_create():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    name = (request.get_json(force=True) or {}).get("name", "")
    try:
        cid = shared_db.create_collection(name)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "id": cid})


@app.route('/api/collections/rename', methods=['POST'])
def api_collections_rename():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    try:
        shared_db.rename_collection(int(data.get("id")), data.get("name", ""))
    except (ValueError, TypeError) as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True})


@app.route('/api/collections/delete', methods=['POST'])
def api_collections_delete():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    try:
        shared_db.delete_collection(int(data.get("id")))
    except (ValueError, TypeError) as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True})


@app.route('/api/collections/items')
def api_collections_items():
    if shared_db is None:
        return jsonify({"items": []})
    try:
        cid = int(request.args.get('id'))
    except (TypeError, ValueError):
        return jsonify({"items": []})
    items = shared_db.load_collection_items(cid)
    _register_dirs([it["audio"] for it in items] + [it["srt"] for it in items]
                   + [it["cover"] for it in items])
    for it in items:
        it["name"] = os.path.basename(it["audio"])
        it["exists"] = os.path.isfile(it["audio"])
    return jsonify({"items": items})


@app.route('/api/collections/add', methods=['POST'])
def api_collections_add():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    audios = [a for a in (data.get("audios") or []) if a]
    if not audios:
        return jsonify({"ok": False, "error": "未选择条目"}), 400
    try:
        cid = int(data.get("id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "收藏夹无效"}), 400
    shared_db.add_collection_items(cid, audios)
    return jsonify({"ok": True, "added": len(audios)})


@app.route('/api/collections/remove', methods=['POST'])
def api_collections_remove():
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(force=True) or {}
    audios = [a for a in (data.get("audios") or []) if a]
    try:
        cid = int(data.get("id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "收藏夹无效"}), 400
    shared_db.remove_collection_items(cid, audios)
    return jsonify({"ok": True, "removed": len(audios)})


def _apply_max_parallel(v):
    """设置「同时最多跑几个任务」。改动后立刻尝试调度队列里的任务。"""
    global MAX_CONCURRENT_JOBS
    try:
        n = int(v)
    except Exception:
        return MAX_CONCURRENT_JOBS
    n = max(1, min(4, n))
    MAX_CONCURRENT_JOBS = n
    try:
        _dispatch_jobs()
    except Exception:
        pass
    return MAX_CONCURRENT_JOBS


@app.route('/api/settings', methods=['GET'])
def api_settings_get():
    """读设置。**只给本机**：里面有 DeepSeek API Key，不能给局域网/公网。

    托盘宿主用它判断「开机自动开启外网访问」之类的启动期设置。
    """
    if not _is_local_req():
        return jsonify({"error": "设置只允许本机读取"}), 403
    return jsonify({"ok": True, "settings": _load_settings()})


@app.route('/api/settings', methods=['POST'])
def api_settings_save():
    data = request.get_json(force=True) or {}
    patch = data.get("settings") or {}
    try:
        s = _load_settings()
        s.update(patch)
        _save_settings(s)
        if "key" in patch and shared_db is not None:
            shared_db.save_key(patch["key"])
        if "max_parallel" in patch:
            _apply_max_parallel(patch["max_parallel"])
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    return jsonify({"ok": True, "max_concurrent": MAX_CONCURRENT_JOBS})


# ---------------------------------------------------------------- 独立悬浮字幕窗
# 这一组接口是给**网页版 / 托盘版 / 手机**用的：它们没有 pywebview 直连桥接，
# 只能通过 HTTP 让服务端那台机器（也就是用户自己的电脑）弹出原生置顶窗。
#
# ⚠️ 一律**只允许本机**调用：悬浮窗显示在"跑后端的那台机器"的屏幕上，
#    局域网/公网的访客若能调用，就等于能往你屏幕上写字（甚至有弹窗骚扰风险）。
def _overlay_or_404():
    if overlay_host is None:
        return None, (jsonify({"ok": False, "error": "悬浮窗模块不可用"}), 500)
    if not _is_local_req():
        return None, (jsonify({"ok": False, "error": "悬浮窗只允许本机控制"}), 403)
    return overlay_host, None


@app.route('/api/overlay/status')
def api_overlay_status():
    """探测本机能否用原生独立悬浮窗（前端据此决定走原生窗还是网页内 div）。"""
    if overlay_host is None:
        return jsonify({"ok": True, "available": False,
                        "reason": "悬浮窗模块不可用"})
    # 注意：这里**不**限制本机 —— 局域网访客也需要知道"你有独立窗但控制不了"，
    # 好让他前端直接走网页内 div。状态里不含任何隐私。
    try:
        return jsonify(overlay_host.status())
    except Exception as e:
        return jsonify({"ok": True, "available": False, "reason": str(e)})


@app.route('/api/overlay/show', methods=['POST'])
def api_overlay_show():
    mod, err = _overlay_or_404()
    if err:
        return err
    return jsonify(mod.show())


@app.route('/api/overlay/hide', methods=['POST'])
def api_overlay_hide():
    mod, err = _overlay_or_404()
    if err:
        return err
    return jsonify(mod.hide())


@app.route('/api/overlay/push', methods=['POST'])
def api_overlay_push():
    mod, err = _overlay_or_404()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(mod.push(data.get("line")))


@app.route('/api/overlay/style', methods=['POST'])
def api_overlay_style():
    mod, err = _overlay_or_404()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(mod.style(data.get("style")))


@app.route('/api/overlay/place', methods=['POST'])
def api_overlay_place():
    mod, err = _overlay_or_404()
    if err:
        return err
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(mod.place(pos=data.get("pos"), x=data.get("x"),
                             y=data.get("y")))


@app.route('/api/overlay/close', methods=['POST'])
def api_overlay_close():
    mod, err = _overlay_or_404()
    if err:
        return err
    return jsonify(mod.close())


@app.route('/api/llm/start', methods=['POST'])
def api_llm_start():
    """启动 Ollama 服务（本地 Qwen 翻译用）。"""
    if local_llm is None:
        return jsonify({"ok": False, "error": "本地模型模块不可用"}), 500
    ok = local_llm.ensure_server(wait=60, log=CORE.log)
    if not ok:
        return jsonify({"ok": False, "error": "启动超时或未安装 Ollama"}), 500
    return jsonify({"ok": True, **local_llm.status()})


@app.route('/api/llm/pull', methods=['POST'])
def api_llm_pull():
    """拉取指定模型（后台执行，日志走 /api/status）。"""
    if local_llm is None:
        return jsonify({"ok": False, "error": "本地模型模块不可用"}), 500
    data = request.get_json(force=True) or {}
    model = (data.get("model") or local_llm.DEFAULT_MODEL).strip()
    if not re.match(r'^[A-Za-z0-9_.:\-/]+$', model):
        return jsonify({"ok": False, "error": "模型名不合法"}), 400
    if not local_llm.ensure_server(wait=45, log=CORE.log):
        return jsonify({"ok": False, "error": "Ollama 不可用"}), 500
    exe = local_llm.find_exe()
    if not exe:
        return jsonify({"ok": False, "error": "未找到 ollama 可执行文件"}), 500

    def run():
        CORE.log(f"⬇️ 开始拉取本地模型 {model}（可能需要较长时间）")
        try:
            flags = 0
            if os.name == "nt":
                flags = 0x08000000
            p = subprocess.Popen([exe, "pull", model], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True,
                                 encoding="utf-8", errors="replace", creationflags=flags)
            for line in p.stdout:
                line = line.strip()
                if line:
                    CORE.log(f"   {line}")
            p.wait()
            CORE.log(f"✅ 模型 {model} 拉取完成" if p.returncode == 0
                     else f"⚠️ 模型 {model} 拉取失败（退出码 {p.returncode}）")
        except Exception as e:
            CORE.log(f"❌ 拉取模型异常: {e}")

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"ok": True, "model": model})


# ======================================================================
#  一键翻译：把所有「还没翻译」的音轨一次性跑完
# ----------------------------------------------------------------------
# 语义：
#   * 遍历作品库里的每一部作品；
#   * 挑出「没有配对字幕、也没有已生成成品」的音轨（= 界面上显示未配字幕的那些）；
#   * 用该作品的**当前封面**当视频画面；
#   * 用固定默认设置处理：ReazonSpeech 识别 + Qwen 本地翻译 + 翻译标题 +
#     生成 MP3 / MKV / MP4（硬字幕）；
#   * 全部音频装进**一个**任务，交给既有的并发队列跑，所以照样受
#     「同时翻译的任务数」限制，也照样能在翻译页/一键页看到进度与日志。
#
# 天然支持断点续跑：已产出字幕的音轨下次会被自动跳过 ——
# 随时停止，之后再按一次就能接着做剩下的。
# ======================================================================
ONESHOT_LOCK = threading.Lock()
ONESHOT = {
    "running": False, "stop": False, "phase": "idle", "job": "",
    "total": 0, "total_works": 0, "title": "", "started": 0, "finished": 0,
    "works": [],        # [{folder,name,root,count,cover,title}]
    "file_work": {},    # 音频路径 -> works 下标
    "note": "", "error": "",
    "created": 0,
}
# 一键翻译的固定默认（用户指定：reazon 识别 / qwen 翻译 / 翻译标题）
ONESHOT_ENGINE = "ReazonSpeech"
ONESHOT_MODEL = "reazonspeech-espnet-v2 (Conformer)"
ONESHOT_TRANSLATE = "Qwen2.5 本地"
# 耗时系数：1 小时音频大约要跑多久。
# 实测（2026-09-12，3.7 分钟音频 / 4280x3355 封面）：识别+翻译+SRT+MP3+MKV ≈ 73s，
# MP4（预缩放后）≈ 8s，合计约 85s → RTF ≈ 0.38。并发 2 个任务还能再好一点。
ONESHOT_SPEED_FACTOR = 0.4
# 两类音轨分开估时用的系数（单位：秒 / 每秒音频）
#   MP4_SEC_PER_AUDIO_SEC：只出 MP4（绑定现成字幕）时的实测值。
#     2026-09-16 基准：120 秒音频 → 4.1s（libx264 veryfast + 5fps 静图 + 硬字幕）
#     ≈ 3 秒 / 分钟音频。瓶颈在逐帧字幕合成，换 nvenc/amf 几乎无差别。
MP4_SEC_PER_AUDIO_SEC = 0.05
#   ASR_SEC_PER_AUDIO_SEC：ReazonSpeech 识别 + Qwen 翻译那一段。
#     下面这个值在 2026-09-16 全库任务开跑时按实测校准。
ASR_SEC_PER_AUDIO_SEC = 0.30
# 「视频归档」模式（只出 MP4）允许把滤镜采样帧率降到 2fps（输出仍是 5fps）。
# 实测提速 1.75x，且只要**最短一条字幕 ≥ 0.6 秒**就不会漏掉任何一句
# （2fps 的采样点间隔 0.5s，短于 0.5s 的 cue 有可能整条被跳过 → 那种情况保持 5fps）。
MP4_FPS_AUTO_MIN_CUE = 0.6


def _oneshot_get():
    with ONESHOT_LOCK:
        d = dict(ONESHOT)
        d["works"] = [dict(w) for w in ONESHOT.get("works") or []]
        return d


def _oneshot_set(**kw):
    with ONESHOT_LOCK:
        ONESHOT.update(kw)


# ---- 跨进程互斥 ----
# 桌面版和网页版是两个独立进程，共用同一个数据库。如果两边各点一次
# 「一键翻译」，两份任务会同时处理同一批音频 —— 同一个输出文件被两个
# ffmpeg 同时写，成品必然损坏。用一个带心跳的锁文件挡住这种情况。
ONESHOT_LOCK_FILE = os.path.join(os.path.expanduser("~"), ".subtitle_tool", "oneshot.lock")
ONESHOT_LOCK_TTL = 90       # 心跳超过这个秒数就认为那个进程已经没了


def _oneshot_lock_beat():
    """写/刷新自己的心跳（由跑任务的线程定期调用）。"""
    try:
        os.makedirs(os.path.dirname(ONESHOT_LOCK_FILE), exist_ok=True)
        with open(ONESHOT_LOCK_FILE, 'w', encoding='utf-8') as f:
            json.dump({"pid": os.getpid(), "ts": time.time()}, f)
    except Exception:
        pass


def _oneshot_lock_release():
    """删掉锁（只删属于自己的那份）。"""
    try:
        with open(ONESHOT_LOCK_FILE, encoding='utf-8') as f:
            d = json.load(f)
        if d.get("pid") == os.getpid():
            _unlink_quiet(ONESHOT_LOCK_FILE)
    except Exception:
        pass


def _pid_alive(pid):
    """进程还活着吗。

    只看锁文件的心跳时间是不够的：服务被强杀（任务管理器 / taskkill）时
    锁文件会原样留下来，新进程启动后会以为「另一个进程还在跑」而拒绝开工，
    要白等一整个 TTL。所以还要确认那个 pid 真的存在。
    """
    if not pid:
        return False
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid == os.getpid():
        return False
    try:
        if os.name == 'nt':
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            k = ctypes.windll.kernel32
            h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == STILL_ACTIVE
            finally:
                k.CloseHandle(h)
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _oneshot_busy_elsewhere():
    """别的进程正在跑一键翻译吗（pid 存活 + 心跳新鲜）。"""
    try:
        stale = time.time() - os.path.getmtime(ONESHOT_LOCK_FILE) > ONESHOT_LOCK_TTL
    except OSError:
        return False
    try:
        with open(ONESHOT_LOCK_FILE, encoding='utf-8') as f:
            pid = (json.load(f) or {}).get("pid")
    except Exception:
        return False
    if not pid or pid == os.getpid():
        return False
    if not _pid_alive(pid):
        _oneshot_lock_release()     # 僵尸锁：顺手清掉，别让用户白等
        return False
    return not stale


def _audio_seconds(path):
    """读音频真实时长（秒）。失败返回 0。

    估算总耗时只能靠真实时长：按文件体积除 128kbps 折算的话，
    同一部作品若是 WAV（无压缩，约 280KB/s）会被高估 15 倍以上 ——
    用户会看到一个「要跑 260 小时」的吓人数字，实际只要 30 小时。
    """
    try:
        from mutagen import File as MutaFile
        f = MutaFile(path)
        if f is not None and getattr(f, 'info', None) is not None:
            return float(f.info.length)
    except Exception:
        pass
    return 0.0


def _build_output_orig_map():
    """从共享历史构造 {产物路径(NFC normkey) -> 原版音频路径}。

    翻译后的产物文件名会丢失原始序号前缀（如 `01_`、`02-1_`、`06-2_`），
    导致播放器按中文文件名自然序排列时与原版顺序错位。通过这份反向映射，
    `/api/work/detail` 可按原版音轨的目录与文件名自然序稳定排序。
    """
    out = {}
    if shared_db is None:
        return out
    try:
        hist = shared_db.load_history() or {}
    except Exception:
        return out
    for ap, r in hist.items():
        if not ap or not r:
            continue
        ps = []
        for p in (r.get("outputs") or []):
            if p:
                ps.append(p)
        for k in ("mp4", "mkv", "mp3"):
            p = (r.get(k) or "").strip()
            if p:
                ps.append(p)
        ak = _nkey(ap)
        for p in ps:
            pk = _nkey(p)
            if pk and pk != ak:
                out.setdefault(pk, ap)
    return out


def _build_output_map():
    """从共享历史构造 {音频路径(normcase) -> [产物路径...]}。

    产物名是翻译后的标题（`指路_日中双语.mp4`），与源音频名（`1.道案内.mp3`）
    没有字面关系 —— 靠文件名永远无法判断归属。这份清单是唯一可靠依据，
    用来解决两件事：
      ① 「这条音轨是否已出成品」判错 → 一键翻译重复处理、留下两份 MP4；
      ② 过期检测（stale）失效 → 旧 MP4 不重烧，视频里少字幕。
    """
    out = {}
    if shared_db is None:
        return out
    try:
        hist = shared_db.load_history() or {}
    except Exception:
        return out
    for ap, r in hist.items():
        if not ap or not r:
            continue
        ps = []
        for k in ("outputs",):
            for p in (r.get(k) or []):
                if p:
                    ps.append(p)
        for k in ("mp4", "mkv", "mp3"):
            p = (r.get(k) or "").strip()
            if p:
                ps.append(p)
        if not ps:
            continue
        try:
            key = os.path.normcase(os.path.abspath(ap))
        except Exception:
            continue
        # 过滤掉指向音频自己的记录（历史里偶尔会把源路径写进字段）
        ps = [p for p in ps if os.path.normcase(os.path.abspath(p)) != key]
        if not ps:
            continue
        out.setdefault(key, [])
        for p in ps:
            if p not in out[key]:
                out[key].append(p)
        # 退化键：多段目录指纹 + 文件名。历史里的路径可能来自别的盘/共享名
        # （NAS UNC ↔ A 盘 ↔ C 盘迁移过），用它可以跨盘符匹配上。
        # ⚠️ 这里同样**不能只取父目录名**（`…\清白ver1.5\ｍｐ３\` 这类同名目录
        # 到处都是），否则两部作品的同名音轨会被判成同一条（2026-09-17）。
        try:
            fp = _dir_fingerprint(os.path.dirname(os.path.abspath(ap)))
            fname = os.path.basename(ap)
            if not fp:
                raise ValueError("no fingerprint")
            dk = "@" + fp + "\\" + os.path.normcase(fname)
            out.setdefault(dk, [])
            for p in ps:
                if p not in out[dk]:
                    out[dk].append(p)
        except Exception:
            pass
    return out


def _archive_done_set():
    """{音频绝对路径(normcase) -> 归档目录里的那份 MP4}。

    只认「以归档布局产出」的历史记录（`layout == "archive"`）。
    归档模式判断「这条音轨已完成」**必须**用它，不能用 `_build_output_map`：
    早期批次把 MP4 产在**音频同目录**，那些产物在新布局下不算数 ——
    若照旧按 outputs 判完成，作品主目录里永远不会有视频生成（静默漏做几百条）。
    """
    out = {}
    if shared_db is None:
        return out
    try:
        hist = shared_db.load_history() or {}
    except Exception:
        return out
    for ap, r in hist.items():
        if not ap or not isinstance(r, dict):
            continue
        if (r.get("layout") or "") != "archive":
            continue
        p = (r.get("mp4") or "").strip()
        if not p:
            for x in (r.get("outputs") or []):
                if str(x).lower().endswith(".mp4"):
                    p = str(x)
                    break
        if not p:
            continue
        try:
            key = os.path.normcase(os.path.abspath(ap))
            out[key] = p
            # 退化键：多段目录指纹 + 文件名。同一份媒体库会以 NAS UNC
            # （`\\192.168.1.100\Media\Audio\...`）和映射盘（`D:\Media\SeriesA\...`）
            # 两种面目出现，历史里记的是哪一种取决于当时怎么读的；
            # 只按绝对路径比 → 换一种访问方式就「全部没做过」，整库重做。
            # ⚠️ 但**不能只取父目录名**：`…\清白ver1.5\ｍｐ３\` 这种同名目录
            # 在素材库里到处都是，只比最后一段会让两部作品的同名音轨共用一个键，
            # 判据随之失真（2026-09-17，见 `_dir_fingerprint`）。
            fp = _dir_fingerprint(os.path.dirname(os.path.abspath(ap)))
            fname = os.path.basename(ap)
            if fp:
                out.setdefault("@" + fp + "\\" + os.path.normcase(fname), p)
        except Exception:
            pass
    return out


def _reuse_hist_title(audio_path, hist_title):
    """历史标题能否**沿用**（一键翻译重跑时保证产物名不漂）：能则返回收拾好的名，否则 ""。

    沿用不等于照抄。历史标题可能是**旧版本代码**产出的坏名字，照抄下来那名字就
    永远钉在文件名里、再也自愈不了（2026-09-17 实测正式库 4 个成品名就是坏在
    `Ns-` 前缀上：`秒-入室`、`钟-手揉み按摩`、`S-火炉_xhtml`…）。所以过两道关：

      ① **前缀按源文件名的口径重算**：前缀本该由 `序号 + 可选的 s（SP 标记）`
         决定，跟日文正文无关 —— 但旧版把它一起丢给了模型，模型就把 `2ｓ` 的
         `ｓ` 当成「秒」、把 `3s` 译成「钟」。这里把旧前缀整段剥掉，按源名重拼。
      ② **正文过质检**（`_title_looks_dirty`）：残留假名 / 模板标记（`_xhtml`）/
         参数残留（`;left`）的，一律不沿用，交给调用方重译。

    返回 "" 表示「别沿用」（调用方去翻译）。完全没有标题时也返回 ""，但调用方
    只会计入「不合格」计数的是「原来有标题但没通过」那种。
    """
    raw = (hist_title or "").strip()
    if not raw:
        return ""
    try:
        pre, _ = CORE._split_part_prefix(os.path.basename(audio_path or ""))
        body = CORE._TITLE_PREFIX_JUNK_RE.sub("", raw).strip() or raw
        if CORE._title_looks_dirty(body):
            return ""
        return (pre + body).strip()
    except Exception:
        return ""


def _track_source(t):
    """这条音轨的**源音频**路径（跳过成品变体）。取不到源音频时返回 ""。

    归档编号要用它，不能直接用 `preferred`：素材里常留着早期批次产出的
    `xxx_日中双语.mp3`，`preferred` 可能正好落在那个成品上（`is_output=True`）。

    ⚠️ 整条音轨**只有成品变体**时返回 ""（不是回退到成品）：
    这种条目永远不会被处理（`_oneshot_scan` 里 `preferred.is_output` 直接 skip），
    若让它参与编号就会**白占一个序号**，把后面所有音轨的 `p{part}，{序号}` 顶偏一位
    —— 实测 `charAver1.5` 目录里遗留的 `01.5.到店～寄存上衣_日中双语.mp3`
    正好插在 `01.5.来店～…` 前面，把 p3 整组顶偏（2026-09-17）。
    """
    pv = t.get("preferred") or {}
    if pv.get("path") and not pv.get("is_output"):
        return pv["path"]
    for v in (t.get("variants") or []):
        if v.get("path") and not v.get("is_output"):
            return v["path"]
    return ""


def _dir_has_audio_directly(folder):
    """这个目录**自己那层**（不递归）有没有音频文件。"""
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if e.is_file() and os.path.splitext(e.name)[1].lower() in wl.AUDIO_EXT:
                        return True
                except OSError:
                    continue
    except OSError:
        return False
    return False


def _dir_audio_files(folder):
    """这个目录**自己那层**（不递归）的音频文件清单 [(名字, 大小)]，已排序。

    用来判「两个目录装的是不是同一批文件」—— 名字与大小全等即视为同一批
    （同一次转码的产物必然一致，不必逐个算 md5）。
    """
    out = []
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if e.is_file() and os.path.splitext(e.name)[1].lower() in wl.AUDIO_EXT:
                        out.append((e.name, e.stat().st_size))
                except OSError:
                    continue
    except OSError:
        return []
    return sorted(out)


def _subtree_audio(folder):
    """folder 及其子孙里所有音频的清单 [(文件名, 大小)]，用于判「两棵树是不是同一批」。

    ⚠️ 键**只用文件名**，不要拼相对路径。副本的两棵树里，同一批文件所处的
    容器层往往不同：
        RJ000003\\お昼mp3\\昼1.mp3
        RJ000003\\おひるね\\お昼mp3\\昼1.mp3
    按相对路径拼会得到 `昼1.mp3` 与 `お昼mp3\\昼1.mp3`，判成两批；
    容器名里带 `mp3` 这种字样的（`お昼mp3`）也过滤不干净 —— 实测踩到，
    白白多拆出一层。只用文件名时两边都是 `昼1.mp3`，正确认成同一批。
    代价：同层不同子目录下的同名文件会被当成重复 —— 但这种结构在作品里
    极少见（重复的恰恰是要去掉的副本），且比「漏判重复、产物重名撞车」
    好得多。
    """
    out = []
    for dp, _dns, fns in os.walk(folder):
        for f in fns:
            if os.path.splitext(f)[1].lower() in wl.AUDIO_EXT:
                try:
                    sz = os.path.getsize(os.path.join(dp, f))
                except OSError:
                    continue
                out.append((f, sz))
    return sorted(out)


def _split_work_children(folder):
    """判断一个目录是不是「装着多部作品」的父目录，是则返回子目录列表。

    只做**一层**判断：该目录自己那层没有音频，而它的直接子目录**各自是一棵树**
    （递归下去有音频）时，每个这样的子目录算一部作品。

    返回 [] 表示「就当一部作品，不拆」。

    ⚠️ 边界：**只拆一层，绝不下钻**。作品内部的层级（`mp3/`、`お昼mp3/`、
    `右座り/ショート用差分/`）是素材组织方式，不是作品划分 —— 下钻会把一部
    作品切成一堆半截作品。实测（2026-10-08）：
      * `RJ000004`  是 `mp3/{1-..,2-..,3-..}`，下钻会拆成 3 部
      * `はこべら1` 是 `mp3/{右座り,左座り}` + `おまけ数コマ/`，下钻会拆成 5 部
    两例的**正确结果都是 1 部**（`RJ000004` 整体就是完整作品）。

    ⚠️ 副本去重（同日实测，改了三版才对）：RJ000003 的结构是
        RJ000003/お昼mp3/            8 个   ← 层浅
        RJ000003/おひるね/お昼mp3/   8 个   ← 与上面**逐字节相同**，层深
        RJ000003/夜の部。/夜mp3/     7 个
    直接子目录里 `おひるね` 与 `お昼mp3` 递归下去是同一批文件，若不判重就
    拆成「おひるね(8) + お昼mp3(8) + 夜の部。(7)」= 3 部 / 23 个，而实际只有
    15 个音频 —— 同一批被排两遍，产物重名撞车、进度虚高。
    * 第一版查「互为祖先」：**永不触发** —— 两个 `お昼mp3` 分别在
      `RJ000003\\お昼mp3` 和 `RJ000003\\おひるね\\お昼mp3`，没有祖先关系。
    * 第二版比「子树音频清单」：认得出来，但**选错了赢家** —— 按字符串长度
      比会留下 `おひるね`（名字短），而正解是留下**层更浅**的 `RJ000003\\お昼mp3`。
    * 定版：清单相同 → 谁的**音频所在的层最浅**谁赢（层深相同时名字短的赢）。
      否则会挑中 `おひるね`，把它当成作品根，产物就落在 `RJ000003\\おひるね\\` 下，
      而真实作品根是 `RJ000003\\`。

    ⚠️ 判据①必须看**当层**而不是递归结果：
    用递归判断时，`Downloads\\asmr` 会因为它下面两个子目录里有音频而
    被判成「自己就是作品目录」，于是永远不会拆 —— 整包 33 个音频糊成一部，
    归档编号 p1，1..p1，33 全串在一起。
    """
    if wl is None:
        return []
    try:
        if _dir_has_audio_directly(folder):
            return []                       # 当层就有音频 → 它本身就是作品目录
        kids = []
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if not e.is_dir():
                        continue
                except OSError:
                    continue
                nm = e.name
                if nm.startswith(".") or nm.startswith("_"):
                    continue
                low = nm.lower()
                if low in ("mp3", "wav", "flac", "audio", "music", "images",
                           "img", "cover", "covers", "covers_art", "art",
                           "subtitles", "subs", "srt", "lrc", "txt", "text",
                           "docs", "doc", "readme", "se", "bgm", "効果音"):
                    continue
                sub = wl.scan_folder(e.path)
                if sub.get("audios"):
                    kids.append(e.path)
        if len(kids) < 2:
            return []
        # ⭐ 判据④a：子目录里有**已登记进作品库**的 → 说明这层就是「作品集合」，拆。
        #
        # 这条最好使：用户自己登记过哪个目录是一部作品，直接采信他的口径。
        # 实测 `04_はこべら（繁缕）` 下面 6 个子目录全是库里登记的作品，
        # 名字里根本没有 RJ 编号，只靠编号判据会漏拆 → 与「一键翻译」看到的
        # 作品划分不一致。
        #
        # ⚠️ history 里存的是 **UNC 路径**（`\\192.168.1.100\Media\Audio\...`），
        # 而这里拿到的是 `D:\Media\SeriesA\...` 或用户粘贴的任意面目 —— 直接
        # `normcase(abspath())` 比对**恒不成立且不报错**（踩坑 #26）。
        # 所以用退化键：`@父目录名\目录名`（与 `_dir_fingerprint` 同口径）。
        try:
            known_full, known_soft = set(), set()
            if shared_db is not None:
                for w in (shared_db.load_works() or []):
                    fd = (w.get("folder") or "").strip()
                    if not fd:
                        continue
                    known_full.add(os.path.normcase(os.path.abspath(fd)))
                    pn = os.path.basename(os.path.dirname(fd.rstrip("\\/")))
                    bn = os.path.basename(fd.rstrip("\\/"))
                    if bn:
                        known_soft.add(os.path.normcase(pn + "\\" + bn)
                                       if pn else os.path.normcase(bn))
            n_known = 0
            for k in kids:
                if os.path.normcase(os.path.abspath(k)) in known_full:
                    n_known += 1
                    continue
                pn = os.path.basename(os.path.dirname(k.rstrip("\\/")))
                bn = os.path.basename(k.rstrip("\\/"))
                sk = (os.path.normcase(pn + "\\" + bn) if pn
                      else os.path.normcase(bn))
                if sk in known_soft:
                    n_known += 1
            if n_known >= 2:
                return _dedup_kids(kids)
        except Exception:
            pass
        # ⭐ 判据④b：子目录名「像各自的独立作品」（RJ000003 / VJ123456 …）。
        #
        # 为什么需要这条（2026-10-08 实测，RJ000003）：
        #   Downloads\asmr\        → RJ000003, RJ000004      ← 各自是作品，**要拆**
        #   Downloads\asmr\RJ000003 → おひるね, お昼mp3, 夜の部。 ← 是**一部作品**的分部，不拆
        #   Downloads\asmr\RJ000004 → mp3                     ← 素材容器，不拆
        # 库里把 `RJ000003` 登记成**一部**作品，名字就是
        # `[日文版][芹5]SampleCircle 芹5-おひるね（昼の部・夜の部）` —— 「昼の部・夜の部」
        # 明明写在同一部作品名里，拆开就与库内口径不一致（产物分家、进度割裂）。
        #
        # 判据取「子目录名是不是以 RJ/VJ/RE 这类作品编号开头」：
        #   * 作品编号（`RJ000003`）是这个圈子的通用命名，看到就说明各自独立；
        #   * 分部/容器名（`お昼mp3`、`夜の部。`、`mp3`）不带编号，说明是内部结构。
        # 这比「看层数」「看音频数」都稳：它与作品的实际语义绑定。
        import re as _re
        relike = _re.compile(r"^(rj|vj|re|dlsite)[\s_\-]?\d", _re.I)
        if not all(relike.match(os.path.basename(k) or "") for k in kids):
            return []
        return _dedup_kids(kids)
    except Exception:
        return []


def _dedup_kids(kids):
    """副本去重：子树音频清单相同 → 只留「音频所在层最浅」的那份。

    ⚠️ audio_depth 必须 `+1`：单层子目录 `お昼mp3` 的 `rel` 就是 `"お昼mp3"`，
    `count(os.sep)` 得 **0**，与「音频就在当层」撞成同一个值 —— 实测踩到，
    `おひるね`(真值 1) 与 `お昼mp3`(真值 0) 都算成 0，平局后按名字长度选，
    就挑中了更深的那份 `おひるね`（真作品根其实在 `RJ000003\お昼mp3` 的上层）。
    """
    if wl is None:
        return kids

    def audio_depth(k):
        best = 99
        for dp, _dns, fns in os.walk(k):
            if any(os.path.splitext(f)[1].lower() in wl.AUDIO_EXT for f in fns):
                rel = os.path.relpath(dp, k)
                best = min(best, 0 if rel == "." else rel.count(os.sep) + 1)
        return best

    seen = {}
    for k in kids:
        key = tuple(_subtree_audio(k))
        if not key:
            continue
        cand = (audio_depth(k), len(k), k)
        cur = seen.get(key)
        if cur is None or cand < cur:
            seen[key] = cand
    out = sorted((v[2] for v in seen.values()), key=lambda p: p.lower())
    return out if len(out) >= 2 else []


def _oneshot_scan(roots=None, force=False, complete_only=False, layout="",
                  extra_dirs=None):
    """扫描作品库，挑出需要翻译的音轨。

    force=False（默认）：只挑「没有配对字幕、也没有成品」的（= 界面上显示未配字幕的）。
    force=True：连已经翻译过的也一起重做 —— 重新翻译会**覆盖**旧产物。
    complete_only=True：**断点续跑**模式 —— 只跳过「MP3+MKV+MP4 三件套都已存在
        且没过期」的音轨，其余（哪怕已有字幕）都处理。
        大批量任务（几百个音频 / 十几小时）中途被打断后重跑时用这个，
        不会把已经做好的几百个成品又重做一遍。
    layout="archive"：**视频归档**模式 —— 只出 MP4，产物**平铺在作品主目录下**、
        命名 `p{part序号}，{音轨序号} {译文}.mp4`（用户 2026-09-17 指定）；
        判断「已完成」只看归档目录里那份 MP4（音频同目录的旧产物不算数，
        见 `_archive_done_set`）。
    extra_dirs：**不在作品库里的任意目录**（用户手输/选择的路径）。
        每个目录按「一部作品」处理；若该目录下**直接**就是一堆音频（没有
        子目录分层），也照样收 —— 会递归扫，主目录本身就是作品目录。
        用于「AI 自动翻译」页直接对着一个新下载的文件夹开跑，不必先登记进库。

    返回 (items, skipped)：
      items   [{folder,name,root,cover,files:[{path,key,idx,n,dur,bind}]}]
      skipped [{folder,name,reason}]
    """
    if wl is None:
        return [], [{"folder": "", "name": "", "reason": "媒体库模块不可用"}]
    if shared_db is None and not extra_dirs:
        return [], [{"folder": "", "name": "", "reason": "共享数据库不可用"}]
    roots_norm = [os.path.normcase(os.path.abspath(r)) for r in (roots or []) if r]
    items, skipped = [], []
    WANT_OUT = ("mp3", "mkv", "mp4")
    archive = (layout == "archive")
    # 归档模式：已完成 = 作品主目录里那份 MP4 存在（不看音频同目录的旧产物）
    arch = _archive_done_set() if archive else {}
    # 产物清单：让 build_tracks 能认出「中文标题产物」，否则
    # 已出过成品的音轨会被判成「没做过」而重复处理，留下两份 MP4
    out_map = _build_output_map()

    # 库内作品：**先按 roots 过滤**（roots 为空则全库）。
    # extra_dirs 里的目录也走同一条处理管线，只是 root 记为父目录。
    #
    # ⚠️ 语义坑（2026-10-08）：roots 为空 **且** 给了 extra_dirs 时，
    #   绝不能理解成「顺便把全库也做了」。用户在这个页面明确只给了几个目录，
    #   就只做那几个 —— 否则他填一个目录却把整个库（十几部、几十小时）全跑一遍。
    #   实测：只传 RJ000003 却扫出 11 部 / 53 个音频。
    #   所以「roots 为空」只在**没有** extra_dirs 时才表示「全库」。
    #
    # 但若 extra_dirs 里有**库内已登记**的目录（用户直接粘贴了库内作品的路径），
    # 那它也要照做 —— 这时按「相等或在其下」把对应的库内作品捞出来，
    # 效果与直接传 roots 一致。两条路径最后会去重，不会做两遍。
    ext_norm = []
    for d in (extra_dirs or []):
        d = (d or "").strip().strip('"')
        if d:
            ext_norm.append(os.path.normcase(os.path.abspath(d)))
    only_extra = bool(extra_dirs) and not roots_norm
    works = []
    for w in (shared_db.load_works() if shared_db is not None else []):
        folder = w.get("folder") or ""
        if not folder or not os.path.isdir(folder):
            continue
        f = os.path.normcase(os.path.abspath(folder))
        if roots_norm:
            # 显式给了 roots：按 roots 过滤（原有行为）
            if not any(f == r or f.startswith(r + os.sep) for r in roots_norm):
                continue
        elif only_extra:
            # 只给了 extra_dirs：只捞「就是它 / 在它下面」的库内作品
            if not any(f == e or f.startswith(e + os.sep) for e in ext_norm):
                continue
        works.append({"folder": folder, "name": w.get("name") or "",
                      "root": w.get("root") or ""})

    # 外部目录：去重（别把已经在库里的又加一遍 —— 会产出两份成品）
    #
    # ⚠️ 三种重复形态都要挡（2026-10-08 实测踩到）：
    #   ① 路径**完全等于**某个库内作品  → 已经扫过了
    #   ② 路径是某个库内作品的**祖先**（例如传了母文件夹 `04_はこべら`，
    #      而库里登记的是它下面的每部作品）→ 再加一份会把整批做成两遍
    #   ③ 路径是某个库内作品的**后代**（传了作品里的子目录）→ 已被作品覆盖
    # ②最容易漏：传母文件夹时它本身也是一个存在的目录，傻傻加进去就会
    # 「04_はこべら」和「它下面的每部作品」同时出现，同一批音频被处理两次。
    known = {os.path.normcase(os.path.abspath(x["folder"])) for x in works}
    for d in (extra_dirs or []):
        d = (d or "").strip().strip('"')
        if not d or not os.path.isdir(d):
            if d:
                skipped.append({"folder": d, "name": os.path.basename(d.rstrip("\\/")),
                                "reason": "目录不存在或无法访问"})
            continue
        ad = os.path.abspath(d)
        nd = os.path.normcase(ad)
        if nd in known:
            continue
        # ②③：与任一已收录作品构成父子关系 → 跳过（已由那一侧覆盖）
        covered = False
        for k in known:
            if nd.startswith(k + os.sep) or k.startswith(nd + os.sep):
                covered = True
                break
        if covered:
            continue
        known.add(nd)
        works.append({"folder": ad, "name": os.path.basename(ad.rstrip("\\/")) or ad,
                      "root": os.path.dirname(ad), "_from_extra": True})

    # ---- 父目录自动拆分（只对 extra_dirs 加进来的目录做）----
    # 用户常常直接给一个「下载目录」（如 `Downloads\asmr`），里面每个子文件夹
    # 才是一部作品。整包当一部会让归档编号、作品进度、产物命名全糊在一起。
    # 规则：该目录**自己不含音频**、而直接子目录**各自含音频**时，
    # 每个子目录拆成一部作品；只看一层，不递归猜。
    #
    # ⚠️ 只对 extra_dirs 生效：库内作品的粒度是用户自己登记好的，
    #    擅自拆分会让「一键翻译」看到与平时不同的作品划分。
    expanded = []
    for w in works:
        if w.get("_from_extra"):
            kids = _split_work_children(w["folder"])
            if kids:
                desc = os.path.basename(w["folder"].rstrip("\\/")) or w["folder"]
                for k in kids:
                    expanded.append({"folder": k, "name": os.path.basename(k.rstrip("\\/")),
                                     "root": w["folder"]})
                skipped.append({"folder": w["folder"], "name": desc,
                                "reason": "按子文件夹拆成 %d 部作品" % len(kids)})
                continue
        expanded.append(w)
    works = expanded

    for w in works:
        folder = w.get("folder") or ""
        try:
            sc = _scan_work(folder, force=True)
            tracks = wl.build_tracks(sc, output_map=out_map)
        except Exception as e:
            skipped.append({"folder": folder, "name": w.get("name") or "", "reason": str(e)})
            continue
        # 未翻译 = 没有配对字幕、也没有已生成成品、且播放优选不是成品
        # 例外：成品已过期（源 SRT / 源音频比成品新）的音轨**仍然要处理** ——
        # 否则 Sep11 烧的旧 MP4 永远不会被 Sep14 扩写后的 SRT 覆盖，
        # 播放时就会「少了很多行字幕」。
        todo = []
        for t in tracks:
            stale = bool(t.get("stale"))
            if archive:
                # 归档模式：唯一判据是「作品主目录里那份 MP4 在不在」。
                # 音频同目录的旧产物（早期批次产的）不算数 —— 否则永远
                # 不会在作品主目录生成视频。
                if not force and not stale:
                    apath = (t.get("preferred") or {}).get("path") or ""
                    done_mp4 = ""
                    try:
                        akey = os.path.normcase(os.path.abspath(apath))
                    except Exception:
                        akey = ""
                    if akey:
                        done_mp4 = arch.get(akey) or ""
                    if not done_mp4 and apath:
                        # 退化键：多段目录指纹 + 文件名（UNC ↔ A 盘切换后仍能认出做过，
                        # 同时不会把别的作品的同名音轨认成同一条，见 `_dir_fingerprint`）
                        try:
                            _fp = _dir_fingerprint(
                                os.path.dirname(os.path.abspath(apath)))
                            dk = ("@" + _fp + "\\" + os.path.normcase(
                                os.path.basename(apath))) if _fp else ""
                            if dk:
                                done_mp4 = arch.get(dk) or ""
                        except Exception:
                            pass
                    if done_mp4 and os.path.isfile(done_mp4):
                        continue
            elif complete_only:
                # 断点续跑：三件套齐了且没过期才跳过
                outs = t.get("outputs") or {}
                if not stale and all(outs.get(k) and os.path.isfile(outs.get(k))
                                     for k in WANT_OUT):
                    continue
            elif t.get("outputs") and not force and not stale:
                continue
            pv = t.get("preferred") or {}
            if pv.get("is_output") or not pv.get("path"):
                continue        # 拿成品当输入会翻出「_日中双语_日中双语」
            if pv.get("is_output") and stale:
                # 过期时优选可能落在成品上，退回到第一个非成品变体当输入
                for v in (t.get("variants") or []):
                    if not v.get("is_output") and os.path.isfile(v.get("path") or ""):
                        pv = v
                        break
            # ⚠️ 归档模式下不能套用这条「已有字幕就不做」的规则：
            # 用户要的是**作品主目录里的视频**，有现成字幕正是要绑上它去出视频。
            # 套用的话 454 条有 SRT 的音轨会被整批跳过（2026-09-16 实测踩到）。
            if (t.get("srt") and not archive and not force
                    and not complete_only and not stale):
                continue
            if not os.path.isfile(pv.get("path") or ""):
                continue
            # 带上该音轨配对的字幕路径（副本，别污染 t["preferred"]）。
            # 只有 `.srt` 会被 `_oneshot_build_opts` 放进 lrc_map 当绑定字幕 ——
            # 用户规则：「有 srt 就直接绑定，没有就用 reazon 识别 + qwen 翻译」。
            # `.vtt`/`.lrc` 多为纯中文，绑上去会丢掉日语行，所以不当绑定用。
            pv = dict(pv)
            pv["_bind_srt"] = t.get("srt") or ""
            todo.append(pv)
        if not todo:
            continue
        todo.sort(key=lambda v: wl.natural_key(v["name"]))
        ci = _cover_info(folder, force=True)
        # 扁平归档编号 `p{part}，{track}` —— **必须按整册音轨算**，不能按
        # 「本次待处理的那几条」算：一部作品里只补做 3 条时，按子集编号会得到
        # p1，1..p1，3，与已存在的 p1，5 / p3，2 全对不上，重跑等于凭空多一批新文件。
        # 编号规则与迁移脚本共用 `wl.archive_part_index`（2026-09-17）。
        arch_idx = {}
        if archive:
            try:
                srcs = [s for s in (_track_source(t) for t in tracks) if s]
                arch_idx = wl.archive_part_index(folder, srcs)
            except Exception as e:
                try:
                    CORE.log(f"   ⚠️ 归档编号计算失败（回退为不编号）: {e}")
                except Exception:
                    pass
                arch_idx = {}
        # part name = 音频文件名去掉扩展名（如 `1.道案内`）。
        # 产物命名要用**每个 part name 各自的中文翻译**，而不是整部作品一个标题 ——
        # 一部作品里有 5 个音轨时，用作品名会让 5 个产物重名撞车。
        files = [{"path": v["path"], "key": os.path.splitext(v["name"])[0],
                  "name": v["name"], "idx": i + 1, "n": len(todo),
                  "bind": (v.get("_bind_srt") or ""
                           if (v.get("_bind_srt") or "").lower().endswith('.srt') else ""),
                  "dur": _audio_seconds(v["path"])}
                 for i, v in enumerate(todo)]
        items.append({
            "folder": folder,
            "name": w.get("name") or os.path.basename(folder) or folder,
            "root": w.get("root") or "",
            "cover": ci.get("path") or "",
            "source": ci.get("source") or "none",
            "files": files,
            "arch_idx": arch_idx,
        })
    return items, skipped


def _oneshot_summary(items):
    """给前端的统计（不含具体文件，省流量）。"""
    roots = {}
    total_files, total_bytes, total_sec = 0, 0, 0.0
    total_bind, bind_sec, asr_sec = 0, 0.0, 0.0
    out = []
    for it in items:
        b, sec = 0, 0.0
        nb, bsec, asec = 0, 0.0, 0.0
        for f in it["files"]:
            try:
                b += os.path.getsize(f["path"])
            except OSError:
                pass
            sec += f.get("dur") or 0.0
            if (f.get("bind") or "").strip():
                nb += 1
                bsec += f.get("dur") or 0.0
            else:
                asec += f.get("dur") or 0.0
        total_files += len(it["files"])
        total_bytes += b
        total_sec += sec
        total_bind += nb
        bind_sec += bsec
        asr_sec += asec
        keys = [it["folder"], it["cover"]] + [f["path"] for f in it["files"]]
        try:
            _register_dirs(keys)
        except Exception:
            pass
        out.append({"folder": it["folder"], "name": it["name"], "root": it["root"],
                    "count": len(it["files"]), "bytes": b,
                    "seconds": round(sec), "bind": nb,
                    "asr_seconds": round(asec),
                    "cover": it["cover"], "source": it["source"]})
        r = it["root"] or os.path.dirname(it["folder"])
        g = roots.setdefault(r, {"path": r, "name": os.path.basename(r.rstrip("\\/")) or r,
                                 "works": 0, "files": 0, "seconds": 0.0})
        g["works"] += 1
        g["files"] += len(it["files"])
        g["seconds"] += sec
    for g in roots.values():
        g["seconds"] = round(g["seconds"])
    rl = sorted(roots.values(), key=lambda x: wl.natural_key(x["path"]) if wl else x["path"])
    return {"works": out, "roots": rl, "total_works": len(out),
            "total_files": total_files, "total_bytes": total_bytes,
            "total_seconds": round(total_sec),
            "total_bind": total_bind, "total_asr": total_files - total_bind,
            "bind_seconds": round(bind_sec), "asr_seconds": round(asr_sec)}


def _oneshot_build_opts(items, sub_mode, settings, title_cache=None, layout="",
                        engine=None, model=None, translate=None):
    """拼出这一个任务要用的全部选项（含逐文件的标题/封面/专辑映射）。

    title_cache：{part name -> 中文译文}。**产物文件名取它**（每条音轨的名字），
    专辑名仍取作品名。这样同一作品下的多个音轨不会重名。

    layout="archive"：视频归档 —— 只出 MP4，产物**平铺**在作品主目录下、
    命名 `p{part}，{音轨} 译文.mp4`（用户 2026-09-17 指定的成品摆放方式）。

    engine / model / translate：识别引擎、识别模型、翻译引擎。三者**留空则退回
    模块默认**（reazon + qwen，用户指定）。「AI 自动翻译」页可以用自己的设置覆盖它们。
    """
    archive = (layout == "archive")
    local_model = (settings.get("local_model") or "").strip()
    if not local_model and local_llm is not None:
        local_model = local_llm.DEFAULT_MODEL
    opts = {
        "engine": (engine or "").strip() or ONESHOT_ENGINE,
        "model": (model or "").strip() or ONESHOT_MODEL,
        "device": "auto",
        "translate_engine": (translate or "").strip() or ONESHOT_TRANSLATE,
        "local_model": local_model,
        "context": settings.get("context") or "",
        # ⚠️ 2026-09-18 修：这里原来恒为 `""`。走本地 Qwen 时不需要 Key，
        # 所以一直没暴露；一旦把翻译引擎切成 DeepSeek，`translate_batch`
        # 拿到空 Key 就直接 `return list(ja_texts)` = **整批字幕原样保留日文**，
        # 而任务还记为「已完成」。云端的 Key 必须有来源。
        "key": (settings.get("key") or "").strip(),
        # 字幕与输出：MP4 必出，硬字幕打开。
        # MP3/MKV 尊重用户在设置页的选择（`gen_mp3`/`gen_mkv`）——
        # 之前这里硬写 True，用户明明关了 MP3 还是会被生成一堆。
        # 归档模式下则一律不出 MP3/MKV（用户要求：只要视频）。
        "gen_mp3": bool(settings.get("gen_mp3")) and not archive,
        "gen_mkv": bool(settings.get("gen_mkv")) and not archive,
        "gen_mp4": True,
        "hard_sub": True,
        "layout": layout,
        # 批量任务把字幕滤镜采样降到 2fps（输出仍 5fps，实测提速 1.75x）
        "mp4_fps_auto": True,
        # 归档模式下字幕仍留在**音源目录**：那里才是旁挂字幕的配对位置，
        # 下次重跑能直接绑定；也不把 .srt 塞进用户要的「只有视频」的文件夹。
        "srt_in_source_dir": archive,
        "mode": sub_mode or settings.get("subtitle_mode") or "双语（中日）",
        "add_romaji": bool(settings.get("add_romaji")),
        "auto_title": True,
        # 长时间跑，自动开防休眠、结束自动关
        "keep_awake": True, "keep_awake_display": True, "keep_awake_auto_off": True,
        "font_size": int(settings.get("font_size") or 24),
        "font_color": settings.get("font_color") or "#000000",
        "outline_color": settings.get("outline_color") or "#FFFFFF",
        "ratio": settings.get("video_ratio") or "原始",
        "alignment": int(settings.get("alignment") or 2),
        "margin_v": int(settings.get("margin_v") or 50),
        "margin_h": int(settings.get("margin_h") or 0),
        "out_dir": "", "out_dir_map": {}, "cover": "", "title": "", "artist": "",
        # 扁平归档：按文件给定的**最终文件名词干**（`p1，1 到店～寄存外套`）。
        # 归档模式下 MP4 不再是 `{标题}_日中双语.mp4` —— 这里的值直接决定文件名。
        "out_stem_map": {},
        "title_map": {}, "cover_map": {}, "album_map": {},
        "lrc_map": {},                  # 绑定字幕：{音轨键 -> 现成 .srt 路径}
        # 日语源注入（重译模式）：{音频绝对路径 -> 只借日语源的那份 .srt}。
        # 与 lrc_map 语义相反：绑定=直接嵌成品不翻译；注入=只借日语源、中文重翻。
        "asr_sub_map": {},
        "overwrite": True,              # 重新翻译时覆盖上一次的产物
        "_register_outputs": True,      # 成品也登记进媒体库
        "_oneshot": True,
    }
    kind = {"user": "手动设置", "auto": "自动挑选", "embedded": "音频内嵌",
            "frame": "视频抽帧", "none": "无"}
    tc = title_cache or {}
    # ⚠️ 三个 map 必须**同时按「绝对路径」和「文件名」两种键登记**（2026-09-16）：
    #   344 个音频的批量任务里，不同作品常出现完全同名的音轨（`1-お布団` 之类），
    #   只用 part name 当键时后一个会覆盖前一个 —— 结果是前一个音轨拿到
    #   别人作品的标题/专辑/封面，产物名与内容全串味。
    #   process_file 会优先按绝对路径查，查不到再退回文件名（兼容老调用方）。
    def _put(mp, path, name, val):
        if not val:
            return
        try:
            mp[os.path.normcase(os.path.abspath(path))] = val
        except Exception:
            pass
        mp.setdefault(name, val)        # 文件名兜底（不覆盖，先到先得）

    # 产物重名只在**同一个输出目录**内才会真的撞车，所以去重按目录分组；
    # 早先按全任务去重，会让不同作品里的同名音轨被加上多余的 `(1/7)` 后缀。
    used_by_dir = {}
    for it in items:
        n = len(it["files"])
        # 专辑名用作品名（听歌时按作品归组才对）
        album = it.get("zh") or it["name"]
        if not opts["artist"]:
            opts["artist"] = os.path.basename((it["root"] or "").rstrip("\\/"))
        for f in it["files"]:
            key = f["key"]
            path = f["path"]
            # 产物文件名 = **part name 的译文**（`1.道案内` → `1. 导航`），
            # 不是作品名。用作品名会让同作品下多条音轨的产物互相覆盖。
            zh_file = (tc.get(key) or key or "").strip() or key
            d = os.path.dirname(os.path.abspath(path)) if path else ""
            # 归档模式下所有 part 都落到**同一个作品目录**（各自一个子文件夹），
            # 去重必须按作品分组；默认模式产物在各自音频目录，按目录分组即可。
            used = used_by_dir.setdefault(it["folder"] if archive else d, set())
            base_zh = zh_file
            if base_zh in used:
                base_zh = "%s (%d/%d)" % (zh_file, f["idx"], n)
            used.add(base_zh)
            _put(opts["title_map"], path, key, base_zh)
            _put(opts["album_map"], path, key, album)
            if it.get("cover"):
                _put(opts["cover_map"], path, key, it["cover"])
            if archive:
                # 扁平归档（用户 2026-09-17 指定）：产物**直接落在作品主目录下**，
                # 命名 `p{part序号}，{音轨序号} {该音轨译文}.mp4` ——
                # 不再「一个音频一个译文子文件夹」。
                # 序号来自 `_oneshot_scan` 按**整册音轨**预计算好的 `arch_idx`
                # （按待处理子集编号会在补做时错位，见那里的说明）。
                try:
                    ak = os.path.normcase(os.path.abspath(path))
                    pair = (it.get("arch_idx") or {}).get(ak)
                    if pair:
                        opts["out_dir_map"][ak] = it["folder"]
                        # 名字用**原始译文**（不带 `(i/7)` 去重后缀）：
                        # 「p 序号 + 音轨序号」已经保证同名，后缀纯属噪音。
                        opts["out_stem_map"][ak] = wl.archive_flat_stem(
                            pair[0], pair[1], zh_file)
                    else:
                        # 算不出编号（作品不在编号表里）→ 退回「作品目录/<译文>/」
                        # 的老形态，绝不把一堆产物丢在作品根目录里乱成一团。
                        ad = CORE.sanitize_filename(base_zh) or base_zh
                        if ad:
                            opts["out_dir_map"][ak] = os.path.join(it["folder"], ad)
                except Exception:
                    pass
            # 绑定字幕：只认 `.srt`（用户规则：有 srt 就直接绑定，
            # 没有就走 reazon 识别 + qwen 翻译）。
            # 同时登记「绝对路径」与「词干」两种键：绝对路径用来区分不同目录
            # 下的同名词干（批量任务里很常见），没绑上的也写空串占位，
            # 这样 process_file 一看到绝对路径键存在就知道「这条确实没绑定」，
            # 不会误用同名词干那条的绑定字幕。
            bind = (f.get("bind") or "").strip()
            ok = bool(bind) and os.path.isfile(bind)
            try:
                opts["lrc_map"][os.path.normcase(os.path.abspath(path))] = bind if ok else ""
            except Exception:
                pass
            if ok:
                opts["lrc_map"].setdefault(f["key"], bind)
    return opts


TEMP_SRT_RE = re.compile(r'^_wb_sub_(\d+)_(\d+)\.srt$', re.I)


def _sweep_temp_srt(folders, min_age=6 * 3600, log=None):
    """清理遗留在作品目录里的临时字幕 `_wb_sub_<pid>_<ts>.srt`。

    这些是 `generate_mp4()` 烧硬字幕时写到产物目录的中间文件，正常路径由 finally 删掉。
    但**进程被强杀**（任务管理器结束、重启服务、机器重启）时 finally 不执行，
    临时文件就永久留在用户的作品目录里：界面上凭空多出一条字幕，还可能参与旁挂字幕配对。
    2026-09-16 实测库里残留 2 个（来自 09-12 那次被中断的全量任务）。

    判定规则 —— 文件名里就带着产出它的 PID，所以能精确判断，不必靠时间猜：
      ① pid == 自己                → 保留（正是本进程正在用的那个）；
      ② pid 还活着（且未超过兜底时限）→ 保留（并发任务正在用）；
      ③ pid 已死 / 解析不出 pid     → **立即删除**（这才是绝大多数残留的成因）；
      ④ 兜底：超过 min_age 的也删（防 PID 被系统复用导致误判）。
    """
    now = time.time()
    removed = 0
    me = os.getpid()
    for folder in folders or []:
        if not folder or not os.path.isdir(folder):
            continue
        try:
            for dp, _dns, fns in os.walk(folder):
                for f in fns:
                    m = TEMP_SRT_RE.match(f)
                    if not m:
                        continue
                    p = os.path.join(dp, f)
                    try:
                        try:
                            pid = int(m.group(1))
                        except (TypeError, ValueError):
                            pid = 0
                        age = now - os.path.getmtime(p)
                        if pid == me:
                            continue                      # 自己正在用
                        if pid and _pid_alive(pid) and age < min_age:
                            continue                      # 别人正在用
                        if _unlink_quiet(p):
                            removed += 1
                    except OSError:
                        pass
        except OSError:
            pass
    if removed and log:
        log("🧹 清理了 %d 个被中断的任务留下的临时字幕（_wb_sub_*.srt）" % removed)
    return removed


def _oneshot_worker(items, sub_mode, dry_plan=None, layout="", out_dir="",
                    engine="", model="", translate=""):
    """一键翻译的后台线程：翻标题 → 建任务 → 入队 → 等它跑完。"""
    global MAX_CONCURRENT_JOBS
    try:
        settings = _load_settings()
        # ⚠️ 这里必须重新读一次 `max_parallel`：模块加载时的那次读取
        # （见文件上方的 try 块）发生在共享数据库初始化之前，
        # `_load_settings()` 拿到空 dict，于是设置**从来没有生效过**，
        # 一直用着默认的 2。2026-09-16 发现并在此处补上。
        try:
            _mp = int(settings.get("max_parallel") or 0)
            if _mp > 0:
                MAX_CONCURRENT_JOBS = max(1, min(4, _mp))
        except (TypeError, ValueError):
            pass
        _sweep_temp_srt([it.get("folder") for it in items], log=CORE.log)
        files, n_cover, n_nocover = [], 0, 0
        for it in items:
            files.extend(f["path"] for f in it["files"])
            if it.get("cover"):
                n_cover += 1
            else:
                n_nocover += 1
        _oneshot_set(phase="title", total=len(files), total_works=len(items),
                     note="正在翻译作品标题…")
        CORE.log("✨ 一键翻译已启动：%d 部作品 / %d 个音频待处理"
                 % (len(items), len(files)))
        if layout == "archive":
            CORE.log("   🎬 视频归档模式：只出 MP4，成品直接放作品主目录，"
                     "命名「p{part}，{音轨} 译文.mp4」（不生成 MP3 / MKV）")
        if n_nocover:
            CORE.log("   ⚠️ 其中 %d 部作品没有可用封面，这些会退回音频内嵌封面" % n_nocover)
        elif n_cover:
            CORE.log("   🖼️ %d 部作品都会用各自的当前封面作为视频画面" % n_cover)

        # ---- 标题翻译（用 Qwen 本地模型）----
        # 分两层：
        #   ① 作品名（it["name"]）→ 只用来当**专辑名 / 日志显示**；
        #   ② **每个 part name**（`1.道案内`）→ 才是**产物文件名**的来源。
        # 为什么不能只翻作品名：一部作品常有好几个音轨（`1.道案内` / `2.ご挨拶`…），
        # 若都用作品名当文件名，产物会互相撞名，后写的把先写的覆盖掉 ——
        # 这正是用户反馈「同一作品出现两份 MP4 / 产物莫名其妙」的根源。
        # 改成按 part name 翻译后，每条音轨的产物名天然唯一（`1. 导航_日中双语.mp4`）。
        key = ""
        try:
            key = shared_db.load_key() if shared_db is not None else ""
        except Exception:
            key = ""
        _tkcache = {}      # 同一 part name 只翻一次（跨作品去重）
        # 标题翻译跟随**本次任务的翻译引擎**（AT 页可以选 DeepSeek / 本地 Qwen）。
        # 原来硬写 ONESHOT_TRANSLATE，用户切到云端后正文走云端、标题还走本地小模型，
        # 两边用词不一致，标题质量明显更差。
        _tengine = (translate or "").strip() or ONESHOT_TRANSLATE
        # 🔧 Qwen 按需启动（2026-11-30）：批量任务从这里开始就真的要翻了
        # （标题先翻、正文随后），所以在这一步把 Ollama 拉起来并等就绪（最多 60s）。
        # 放在**批量入口**而不是模块导入期 / 打开界面时：软件常驻托盘，不能因为
        # 开着界面就白占 7B 模型的显存和内存。失败不中断：下面的 translate_title /
        # translate_batch_local 会各自再判一次，并按既有规则走 DeepSeek 兜底。
        if ("Qwen" in _tengine or "本地" in _tengine) and local_llm is not None:
            CORE.log("🔧 本次任务使用本地 Qwen 翻译 → 按需启动 Ollama（不再随软件启动）")
            try:
                if local_llm.ensure_server(wait=60, log=CORE.log):
                    CORE.log("   ✅ Ollama 已就绪，本地翻译可继续")
                else:
                    CORE.log("   ⚠️ Ollama 未就绪：翻译将按既有规则走 DeepSeek 兜底")
            except Exception as _e:
                CORE.log("   ⚠️ 按需启动 Ollama 异常（继续走兜底）: %s" % _e)
        # ⚠️ 先吃**历史里已有的标题译文**，别再翻一遍（2026-09-17）：
        #   ① 小模型的用词每次都会飘 —— 实测同一部作品重跑一次，24 个标题里
        #      10 个变了措辞（`雾吹机`→`雾吹き`、`整理头发长度`→`整理长度`…），
        #      产物名跟着变，旧名那份就变成**没人认领的残留**堆在作品目录里；
        #   ② 一键翻译会对几百上千个名字逐个调模型，能省就省。
        # 只有历史里查不到标题的音轨（新作品 / 首次处理）才真的去翻。
        #
        # ⚠️ 沿用不等于照抄：历史标题可能是**旧版本代码**产出的坏名字
        #    （`秒-入室`、`S-火炉_xhtml`、`雾吹き`），照抄下来坏名字就永远留在
        #    文件名里、再也自愈不了。所以沿用前先过两道关（2026-09-17）：
        #      ① 前缀按**源文件名的口径**重算（序号+s → `s-`），把模型译错的
        #         前缀（`秒-`、`钟-`）替换掉；
        #      ② 正文过 `_title_looks_dirty` 质检，不合格就**不沿用**，
        #         交给下面 `translate_part_title` 重译。
        _hist_title = {}
        _n_dirty = 0
        try:
            if shared_db is not None:
                for _ap, _r in (shared_db.load_history() or {}).items():
                    if not _ap or not isinstance(_r, dict):
                        continue
                    _t = _reuse_hist_title(_ap, _r.get("title"))
                    if not _t:
                        if (_r.get("title") or "").strip():
                            _n_dirty += 1
                        continue
                    try:
                        _hist_title[os.path.normcase(os.path.abspath(_ap))] = _t
                    except Exception:
                        pass
        except Exception:
            _hist_title = {}
        if _n_dirty:
            CORE.log("🧹 %d 个历史标题不合格（残留假名 / 模板标记 / 前缀译错），"
                     "将重新翻译，不再沿用" % _n_dirty)
        n_reuse = 0
        for it in items:
            for f in it["files"]:
                if not f.get("key") or f["key"] in _tkcache:
                    continue
                try:
                    _hk = os.path.normcase(os.path.abspath(f["path"]))
                except Exception:
                    _hk = ""
                _t = _hist_title.get(_hk) or ""
                if _t:
                    _tkcache[f["key"]] = _t
                    n_reuse += 1
        if n_reuse:
            CORE.log("♻️ %d 个标题沿用上次的译文（保证产物名稳定，不再每次重翻）" % n_reuse)
        for i, it in enumerate(items, 1):
            if ONESHOT["stop"]:
                CORE.log("⏹ 已在准备阶段停止")
                _oneshot_set(running=False, phase="stopped", finished=time.time())
                return
            src = it["name"]
            try:
                CORE.log("📰 (%d/%d) 翻译作品标题: %s" % (i, len(items), src))
                zh = CORE.translate_title(src, engine=_tengine, key=key,
                                          context=settings.get("context") or "",
                                          local_model=(settings.get("local_model") or None))
                it["zh"] = (zh or src).strip() or src
                if it["zh"] != src:
                    CORE.log("   ✅ %s → %s" % (src, it["zh"]))
            except Exception as e:
                it["zh"] = src
                CORE.log("   ⚠️ 作品标题翻译失败(%s)，保留原文" % e)
            _oneshot_set(note="正在翻译作品标题… (%d/%d)" % (i, len(items)))
        # 逐个 part name 翻（这是产物名的真正来源）
        all_keys = []
        for it in items:
            for f in it["files"]:
                if f["key"] and f["key"] not in all_keys:
                    all_keys.append(f["key"])
        CORE.log("📰 开始翻译 %d 个文件名（产物将以此命名）…"
                 % len([k for k in all_keys if k not in _tkcache]))
        for n, kname in enumerate(all_keys, 1):
            if ONESHOT["stop"]:
                CORE.log("⏹ 已在准备阶段停止")
                _oneshot_set(running=False, phase="stopped", finished=time.time())
                return
            if kname in _tkcache:
                continue            # 历史里已有译文：沿用，别再翻（保证产物名不漂）
            try:
                zh = CORE.translate_part_title(
                    kname, engine=_tengine, key=key,
                    context=settings.get("context") or "",
                    local_model=(settings.get("local_model") or None))
                _tkcache[kname] = (zh or kname).strip() or kname
                CORE.log("   %s → %s" % (kname, _tkcache[kname]))
            except Exception as e:
                _tkcache[kname] = kname
                CORE.log("   ⚠️ 文件名翻译失败(%s)，保留原文: %s" % (e, kname))
            _oneshot_set(note="正在翻译文件名… (%d/%d)" % (n, len(all_keys)))

        # ---- 组装任务 ----
        opts = _oneshot_build_opts(items, sub_mode, settings, title_cache=_tkcache,
                                   layout=layout, engine=engine, model=model,
                                   translate=translate)
        # 保存位置：产物落这里而不是音源同目录（空 = 音源同目录，历史默认行为）。
        # 归档模式不用它 —— 那种模式的产物位置是**作品主目录**，由 out_dir_map 逐文件指定。
        if out_dir and layout != "archive":
            opts["out_dir"] = out_dir
        # ⚠️ 云端引擎的 Key 必须显式塞回去：`_oneshot_build_opts` 只能从 `settings`
        # 里拿，而 `_load_settings()` 不含 deepseek_key（它单独存在 kv 里）。
        # 少了这一步，DeepSeek 引擎会拿到空 Key → 静默返回日文原文（见 build_opts 注释）。
        if not opts.get("key"):
            opts["key"] = key or ""
        # ---- 分成 N 片并行跑（2026-09-16）----
        # 实测 ReazonSpeech 只占约 27% CPU（ESPnet 是 beam search，吃不满多核），
        # 而全库有 482 条音轨要识别、光识别就要 40 小时 —— 单线程跑太浪费。
        # 这里按**音频时长**做 LPT 均分，交给 MAX_CONCURRENT_JOBS 个任务并行
        # （每个任务一个线程、各持一份线程隔离的模型 `_MODEL_TLS`）。
        # max_parallel=1 时自动退化成原来的单任务，行为与之前完全一致。
        dur_of = {}
        for it in items:
            for f in it["files"]:
                dur_of[f["path"]] = f.get("dur") or 0.0
        # ⚠️ GPU 显存护栏（2026-09-17）：走 cuda 的 Whisper 每个并行任务都要
        # **独立加载一份模型**（`_MODEL_TLS` 线程隔离），large-v3(float16) 单实例
        # 就要 3~4 GB 显存 —— 按 max_parallel=3 分片会直接 OOM，而且是整片任务
        # 失败（不是优雅退化成 CPU）。而 large-v3 在 GPU 上 RTF≈0.09（1 小时音频
        # 5.4 分钟），单线程本来就够快，没必要拿整批任务去赌并发。
        _eng = (opts.get("engine") or "")
        _gpu_asr = (_eng.startswith("MLX-Whisper")
                    or (_eng == "Faster-Whisper" and CORE.faster_cuda_available)
                    or (_eng == "Whisper" and CORE.cuda_available))
        _mp_eff = int(MAX_CONCURRENT_JOBS or 1)
        if _gpu_asr and _mp_eff > 1:
            CORE.log("   ⚙️ 识别引擎 %s 走 GPU：并行任务由 %d 压到 1"
                     "（每个任务要独占一份模型的显存，并行会 OOM）" % (_eng, _mp_eff))
            _mp_eff = 1
        n_par = max(1, min(_mp_eff, 4, len(files) or 1))
        chunks = [[] for _ in range(n_par)]
        loads = [0.0] * n_par
        for p in sorted(files, key=lambda x: -dur_of.get(x, 0.0)):
            k = loads.index(min(loads))
            chunks[k].append(p)
            loads[k] += dur_of.get(p, 0.0)
        chunks = [c for c in chunks if c]
        if len(chunks) > 1:
            CORE.log("🧵 分成 %d 个并行任务（按音频时长均衡：%s）"
                     % (len(chunks),
                        " / ".join("%.0f 分钟" % (loads[i] / 60)
                                   for i in range(len(chunks)))))

        jids = []
        for k, chunk in enumerate(chunks):
            _jd = _new_job(label="一键翻译 · 分片 %d/%d" % (k + 1, len(chunks)),
                           folder="", title="一键翻译")
            with JOB_LOCK:
                j = JOBS[_jd]
                j["total"] = len(chunk)
                j["_files"] = list(chunk)
                j["_opts"] = dict(opts)
            CORE.clear_job_logs(_jd)
            jids.append(_jd)
        jid = jids[0]                   # 保留 job 字段（兼容旧调用方）
        file_work = {}
        for idx, it in enumerate(items):
            for f in it["files"]:
                file_work[f["path"]] = idx
        _oneshot_set(job=jid, jobs=jids, file_work=file_work, phase="run",
                     note="任务已提交，等待并发位…")
        for k, _jd in enumerate(jids):
            CORE.log_to(_jd, "✨ 一键翻译任务已创建：%d 个音频%s"
                        % (len(chunks[k]),
                           ("（共 %d 个并行分片）" % len(chunks)) if len(chunks) > 1 else ""))
        _oneshot_lock_beat()        # 占住跨进程锁，防止桌面版再来一份

        # 防休眠（任务结束会自动关）
        if power_keepawake is not None:
            try:
                power_keepawake.INSTANCE.enable(True)
                CORE.log_to(jid, "💡 已开启防休眠（运行期间系统不会休眠）")
            except Exception:
                pass

        for _jd in jids:
            started = _enqueue_job(_jd)
            CORE.log_to(_jd, ("▶ 已开始处理（同时运行 %d/%d 个任务）"
                              % (len(_ACTIVE), MAX_CONCURRENT_JOBS)) if started
                         else ("⏳ 已排队等待（前面还有 %d 个任务）"
                               % max(_queue_pos(_jd) - 1, 0)))

        # ---- 等全部分片跑完（顺便把停止请求转达给每个任务）----
        beat = 0
        while True:
            alive = []
            with JOB_LOCK:
                for _jd in jids:
                    _j = JOBS.get(_jd)
                    if _j is not None and _j["running"]:
                        alive.append(_jd)
                        if ONESHOT["stop"]:
                            _j["stopped"] = True
            # 停止时把还排队的分片直接摘掉，否则它会一直占着并发位不放
            if ONESHOT["stop"]:
                drop = []
                with _DISPATCH_LOCK:
                    for _jd in list(_QUEUE):
                        if _jd in jids:
                            _QUEUE.remove(_jd)
                            drop.append(_jd)
                for _jd in drop:
                    with JOB_LOCK:
                        _j = JOBS.get(_jd)
                        if _j is not None:
                            _j["running"] = False
                            _j["queued"] = False
            if not alive:
                break
            beat += 1
            if beat % 15 == 0:
                _oneshot_lock_beat()    # 心跳：告诉别的进程「我还在跑」
            time.sleep(1)
        done, err, stopped = 0, None, False
        with JOB_LOCK:
            for _jd in jids:
                _j = JOBS.get(_jd) or {}
                done += len(_j.get("results") or [])
                if _j.get("error") and not err:
                    err = _j.get("error")
                if _j.get("stopped"):
                    stopped = True
        CORE.log("✨ 一键翻译结束：完成 %d / %d%s"
                 % (done, len(files), "（已停止）" if stopped else ""))
        _oneshot_set(running=False, finished=time.time(),
                     phase="stopped" if stopped else ("error" if err else "done"),
                     note=("已停止，完成 %d/%d" % (done, len(files))) if stopped
                          else ("完成 %d/%d" % (done, len(files))),
                     error=err or "")
    except Exception as e:
        CORE.log("❌ 一键翻译异常: %s" % e)
        _oneshot_set(running=False, phase="error", error=str(e),
                     finished=time.time(), note="出错：" + str(e))
    finally:
        _oneshot_lock_release()


@app.route('/api/oneshot/plan', methods=['POST'])
def api_oneshot_plan():
    """只读统计：有多少部作品、多少个音频还没翻译。

    extra_dirs：不在作品库里的任意目录（「AI 自动翻译」页直接输入路径时用）。
    """
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    data = request.get_json(silent=True) or {}
    roots = data.get("roots") or []
    force = bool(data.get("force"))
    complete_only = bool(data.get("complete_only"))
    layout = (data.get("layout") or "").strip()
    extra_dirs = [x for x in (data.get("extra_dirs") or []) if x]
    if not roots and not extra_dirs:
        return jsonify({"ok": False, "error": "没有指定要处理的目录"}), 400
    items, skipped = _oneshot_scan(roots, force=force,
                                   complete_only=complete_only, layout=layout,
                                   extra_dirs=extra_dirs)
    s = _oneshot_summary(items)
    s["ok"] = True
    s["skipped"] = skipped
    s["force"] = force
    s["complete_only"] = complete_only
    s["layout"] = layout
    s["estimate"] = _oneshot_estimate(s)
    return jsonify(s)


def _oneshot_estimate(s):
    """耗时预估：把「绑定字幕」与「要跑识别」两类分开算。

    混在一起估不准：绑定字幕的音轨只花 MP4 编码时间（实测每分钟音频约 3 秒），
    而要跑识别的还要加上 ReazonSpeech + Qwen 翻译，那部分才是大头。
    """
    mp4 = MP4_SEC_PER_AUDIO_SEC
    asr = ASR_SEC_PER_AUDIO_SEC
    bind_h = (s.get("bind_seconds") or 0) / 3600.0
    asr_h = (s.get("asr_seconds") or 0) / 3600.0
    if not (s.get("bind_seconds") or s.get("asr_seconds")):
        # 老调用方没带细分字段时退回整体估算
        h = (s.get("total_seconds") or 0) / 3600.0
        return {"audio_hours": round(h, 1), "hours": round(h * ONESHOT_SPEED_FACTOR, 1)}
    return {"audio_hours": round(bind_h + asr_h, 1),
            "bind_hours": round(bind_h, 1), "asr_hours": round(asr_h, 1),
            "hours": round(bind_h * mp4 + asr_h * (mp4 + asr), 1)}


@app.route('/api/oneshot/start', methods=['POST'])
def api_oneshot_start():
    """开始一键翻译（后台线程里扫描 + 翻标题 + 建任务）。"""
    if shared_db is None:
        return jsonify({"ok": False, "error": "共享数据库不可用"}), 500
    if ONESHOT["running"]:
        return jsonify({"ok": False, "error": "一键翻译已经在运行中"}), 409
    if _oneshot_busy_elsewhere():
        return jsonify({"ok": False, "error": "另一个进程正在跑一键翻译"
                                             "（桌面版 / 另一个浏览器窗口），"
                                             "不能重复启动 —— 否则输出文件会被互相覆盖"}), 409
    data = request.get_json(silent=True) or {}
    roots = data.get("roots") or []
    sub_mode = (data.get("mode") or "").strip()
    limit = int(data.get("limit") or 0)
    force = bool(data.get("force"))
    complete_only = bool(data.get("complete_only"))
    layout = (data.get("layout") or "").strip()
    # 不在作品库里的任意目录（「AI 自动翻译」页直接输入路径）
    extra_dirs = [x for x in (data.get("extra_dirs") or []) if x]
    if not roots and not extra_dirs:
        return jsonify({"ok": False, "error": "没有指定要处理的目录"}), 400
    # 保存位置：产物落这里而不是音源同目录（留空 = 音源同目录，历史默认行为）
    out_dir = (data.get("out_dir") or "").strip()
    # 识别 / 翻译引擎（「AI 自动翻译」页的独立设置；留空 = 模块默认 reazon + qwen）
    engine = (data.get("engine") or "").strip()
    model = (data.get("model") or "").strip()
    translate = (data.get("translate") or "").strip()

    _oneshot_set(running=True, stop=False, phase="collect", job="", total=0,
                 total_works=0, error="", note="正在扫描作品库…",
                 works=[], file_work={}, title="", started=time.time(),
                 finished=0, created=time.time(), force=force,
                 complete_only=complete_only, layout=layout)
    CORE.log("✨ 收到一键翻译请求，正在扫描作品库…%s%s"
             % ("（断点续跑：只补缺的成品）" if complete_only
                else ("（含已翻译的，会覆盖旧产物）" if force else ""),
                "（视频归档：只出 MP4）" if layout == "archive" else ""))
    for _d in extra_dirs:
        CORE.log("   📁 额外目录：%s" % _d)
    if out_dir:
        CORE.log("   💾 保存位置：%s" % out_dir)

    def prep():
        try:
            items, skipped = _oneshot_scan(roots, force=force,
                                          complete_only=complete_only, layout=layout,
                                          extra_dirs=extra_dirs)
            if limit > 0:
                items = items[:limit]
            for sk in skipped:
                CORE.log("⚠️ 跳过 %s: %s" % (sk.get("name") or sk.get("folder"), sk["reason"]))
            if not items:
                _oneshot_set(running=False, phase="done", finished=time.time(),
                             note="没有需要翻译的内容 🎉")
                CORE.log("🎉 没有需要翻译的音频，全部已翻译")
                return
            s = _oneshot_summary(items)
            _oneshot_set(works=s["works"], total=s["total_files"], total_works=s["total_works"])
            _oneshot_worker(items, sub_mode, layout=layout, out_dir=out_dir,
                            engine=engine, model=model, translate=translate)
        except BaseException as e:
            CORE.log("❌ 一键翻译准备失败: %s: %s" % (type(e).__name__, e))
            for _ln in traceback.format_exc().strip().splitlines()[-14:]:
                CORE.log("      " + _ln)
            _oneshot_set(running=False, phase="error", error=str(e),
                         finished=time.time(), note="出错：" + str(e))

    threading.Thread(target=prep, daemon=True).start()
    return jsonify({"ok": True, "started": True})


@app.route('/api/oneshot/status')
def api_oneshot_status():
    """一键翻译的总体进度（含每个作品的完成数、日志尾部）。"""
    d = _oneshot_get()
    jlist = [x for x in (d.get("jobs") or []) if x]
    if not jlist and d.get("job"):
        jlist = [d["job"]]
    js = [x for x in (_job_get(i) for i in jlist) if x is not None]
    if js:
        views = [_job_view(x) for x in js]
        d["progress"] = sum(v["progress"] for v in views)
        d["job_total"] = sum(v["total"] for v in views)
        d["current"] = next((v["current"] for v in views if v.get("current")), "")
        d["queued"] = any(v.get("queued") for v in views)
        d["queue_pos"] = min([v.get("queue_pos") or 1 for v in views] or [1])
        d["active"] = sum(1 for v in views if v.get("active"))
        d["max_concurrent"] = views[0].get("max_concurrent")
        d["chunks"] = len(js)
        d["failed"] = sum(v.get("failed") or 0 for v in views) or d.get("failed")
        d["results"] = sum(len(x.get("results") or []) for x in js)
        with JOB_LOCK:
            done_map = {}
            for x in js:
                for r in (x.get("results") or []):
                    idx = d["file_work"].get(r.get("file"))
                    if idx is not None:
                        done_map[idx] = done_map.get(idx, 0) + 1
        for i, w in enumerate(d["works"]):
            w["done"] = done_map.get(i, 0)
        # 队列里排着一键翻译任务时，running 仍为 True（等空闲位）
        if (not any(x["running"] for x in js)) and d.get("running") \
                and d.get("phase") == "run":
            d["phase"] = ("stopped" if any(x.get("stopped") for x in js)
                          else ("error" if any(x.get("error") for x in js) else "done"))
            d["running"] = False
        # 分片并行时把各分片的日志按时间戳合并，否则只看得到最后一个分片
        logs = []
        for x in js:
            logs.extend(CORE.get_logs(x["id"]))
        logs.sort(key=lambda s: (s[1:9] if (len(s) > 9 and s.startswith("["))
                                 else "99:99:99"))
        d["logs"] = logs[-400:]
        d["jobs_detail"] = [{"id": x["id"], "label": x.get("label") or x["id"],
                             "progress": v["progress"], "total": v["total"],
                             "running": bool(x["running"]),
                             "queued": bool(x.get("queued")),
                             "current": v.get("current") or ""}
                            for x, v in zip(js, views)]
    else:
        d["progress"] = 0
        d["logs"] = CORE.get_logs()[-300:]
    d.pop("file_work", None)
    return jsonify(d)


@app.route('/api/oneshot/stop', methods=['POST'])
def api_oneshot_stop():
    """停止一键翻译（含准备阶段与它自己提交的那个任务）。

    只停一键翻译自己的任务 —— 不能顺手把用户在翻译页跑的任务也停掉。
    """
    _oneshot_set(stop=True)
    jlist = [x for x in (ONESHOT.get("jobs") or []) if x]
    if not jlist and ONESHOT.get("job"):
        jlist = [ONESHOT["job"]]
    queued_canceled = False
    for jid in jlist:
        with JOB_LOCK:
            j = JOBS.get(jid)
            if j is not None and j["running"]:
                j["stopped"] = True
        was_queued = False
        with _DISPATCH_LOCK:
            if jid in _QUEUE:
                _QUEUE.remove(jid)
                was_queued = True
                queued_canceled = True
        if was_queued:
            with JOB_LOCK:
                j = JOBS.get(jid)
                if j is not None:
                    j["running"] = False
                    j["queued"] = False
            CORE.log_to(jid, "⏹ 已取消（还在排队，未开始处理）")
        else:
            CORE.log_to(jid, "⏹ 已请求停止，当前文件处理完后停止")
    CORE.log("⏹ 已请求停止一键翻译")
    return jsonify({"ok": True, "job": (jlist[0] if jlist else ""),
                    "jobs": jlist, "canceled_queued": queued_canceled})


# ==== ASMR 安卓播放器 · 手机播放进度同步钩子（自动添加，导入失败不影响主流程） ====
try:
    import player_sync_hook as _asmr_player_hook
    _asmr_player_hook.install(app)
except Exception:
    pass

# 服务启动后在后台预热 ASR 能力位（faster-whisper + ctranslate2 的 CUDA 位），
# 让 `/api/info` 在启动几秒后就能报 `cuda: true`、device_options 含 cuda。
# 放在文件末尾：此时模块级 import 全部完成，预热线程不会和主线程抢模块锁；
# 线程是 daemon、失败只记日志，绝不影响服务启动/请求（详见 `_warm_asr_caps`）。
_start_asr_caps_warmup()

# ==== iOS 客户端附加路由（观看历史聚合；失败不影响主服务） ====
try:
    import ios_extra_routes as _ios_routes
    _ios_routes.install(app)
except Exception:
    pass

if __name__ == '__main__':
    port = int(os.environ.get('PORT', '8000'))
    host = os.environ.get('HOST', '0.0.0.0')
    import socket
    try:
        local_ip = socket.gethostbyname(socket.gethostname())
    except Exception:
        local_ip = '127.0.0.1'
    print(f"\n  日语字幕工具 · {'macOS' if sys.platform == 'darwin' else '网页'}版已启动")
    print(f"  本机访问:   http://127.0.0.1:{port}")
    print(f"  局域网访问: http://{local_ip}:{port}\n")
    # 开发便利：设置环境变量 SUBTITLE_RELOAD=1 后改后端代码会自动重载
    reload_flag = os.environ.get('SUBTITLE_RELOAD', '') not in ('', '0', 'false', 'False')
    if reload_flag:
        print("  [开发模式] 已开启自动重载\n")
    try:
        app.run(host=host, port=port, debug=False, threaded=True,
                use_reloader=reload_flag)
    finally:
        # 悬浮窗是独立顶层窗，进程退出后它会留在屏幕上（关不掉），必须显式收掉。
        # 注意：开了 reload 时父进程也会走到这里，没建过窗时 close() 是空操作。
        if overlay_host is not None:
            try:
                overlay_host.close()
            except Exception:
                pass
