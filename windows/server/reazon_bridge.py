# -*- coding: utf-8 -*-
"""
ReazonSpeech 直连桥接层（Windows 免编译版）

为什么需要这个文件：
  ReazonSpeech 官方包 `reazonspeech.espnet.asr` 依赖
  `ctc-segmentation`（含 C 扩展，Windows 上需要 MSVC 编译）与
  `espnet_model_zoo`。为了不改动用户环境、不装 C++ 编译器，
  这里自实现等价逻辑：

  1. 从 HuggingFace 直接下载 `reazon-research/reazonspeech-espnet-v2`
     （Conformer-Transducer，120M 参数，最高质量日语模型）；
  2. 修正 ESPnet 的 YAML 配置路径（等价于 espnet_model_zoo 的
     `_unpack_cache_dir_for_huggingface`）；
  3. 用纯 Python 实现 CTC 强制对齐的 `prepare_text` / `ctc_segmentation`
     （与 ctc_segmentation 库数学等价，用于产出逐句时间轴）；
  4. 对外暴露与官方包一致的 `load_model / transcribe / audio_from_path`。

依赖：torch / librosa / soundfile / numpy / espnet / huggingface_hub
"""
import os
import re
import numpy as np

SAMPLERATE = 16000
WINDOW_SECONDS = 20
PADDING = (16000, 8000)   # 前后补零（采样点）

# ReazonSpeech 官方分段超参（见 ReazonSpeech/pkg/espnet-asr/src/ctc.py）
TOKEN_EOS = {'。', '?', '!'}
TOKEN_COMMA = {'、', ','}
TOKEN_PUNC = TOKEN_EOS | TOKEN_COMMA
PHONEMIC_BREAK = 8000
CHARS_PER_SEGMENT = 15

HF_MODEL_ID = "reazon-research/reazonspeech-espnet-v2"


# ======================================================================
#  1. 音频容器
# ======================================================================
class AudioData:
    """音频波形容器（与官方 interface.AudioData 一致）"""

    def __init__(self, waveform, samplerate):
        self.waveform = waveform
        self.samplerate = samplerate


class Segment:
    """带时间戳的转写片段（与官方 interface.Segment 一致）"""

    def __init__(self, start_seconds, end_seconds, text):
        self.start_seconds = start_seconds
        self.end_seconds = end_seconds
        self.text = text


class TranscribeResult:
    def __init__(self, text, segments):
        self.text = text
        self.segments = segments


class TranscribeConfig:
    def __init__(self, verbose=True):
        self.verbose = verbose


def audio_from_path(path):
    """读取本地音频为 16kHz 单声道波形。"""
    # 优先用 soundfile（快），失败则回退 librosa（能处理 mp3 等格式）
    try:
        import soundfile as sf
        data, sr = sf.read(path, always_2d=False)
        if data.ndim > 1:
            data = data.mean(axis=1)
        return _norm(AudioData(data.astype(np.float32), sr))
    except Exception:
        import librosa
        data, sr = librosa.load(path, sr=SAMPLERATE)
        return AudioData(data.astype(np.float32), SAMPLERATE)


def audio_from_numpy(array, samplerate):
    return AudioData(np.asarray(array, dtype=np.float32), samplerate)


def _norm(audio):
    """统一为 16kHz 单声道。"""
    wav = np.asarray(audio.waveform, dtype=np.float32)
    if wav.ndim > 1:
        wav = wav.mean(axis=1)
    if audio.samplerate != SAMPLERATE:
        import librosa
        wav = librosa.resample(wav, orig_sr=audio.samplerate, target_sr=SAMPLERATE)
    return AudioData(wav.astype(np.float32), SAMPLERATE)


# ======================================================================
#  2. 模型下载 + YAML 路径修正（等价 espnet_model_zoo）
# ======================================================================
def _prepare_model_dir(model_id=HF_MODEL_ID):
    """下载模型并修正配置里的相对路径，返回可用作 from_pretrained 的本地目录。"""
    import yaml
    from pathlib import Path
    from huggingface_hub import snapshot_download

    cache_dir = snapshot_download(model_id, library_name="espnet")
    cache_dir = Path(cache_dir)
    meta_yaml = cache_dir / "meta.yaml"
    flag = cache_dir / ".paths_fixed"

    if not flag.exists():
        with open(meta_yaml, "r", encoding="utf-8") as f:
            meta = yaml.safe_load(f)
        # 把所有 YAML 配置里的相对路径替换成绝对路径
        for _, rel in meta.get("yaml_files", {}).items():
            yp = cache_dir / rel
            with open(yp, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f)
            cfg = _abs_paths(cfg, cache_dir)
            with open(yp, "w", encoding="utf-8") as f:
                yaml.safe_dump(cfg, f, allow_unicode=True)
        try:
            flag.write_text("ok", encoding="utf-8")
        except OSError:
            pass
    return cache_dir


def _abs_paths(obj, base):
    """递归把看起来像相对模型路径的字符串替换成 base 下的绝对路径。"""
    from pathlib import Path
    if isinstance(obj, dict):
        return {k: _abs_paths(v, base) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_abs_paths(v, base) for v in obj]
    if isinstance(obj, str):
        # 只处理形如 xxx.pth / xxx.yaml / xxx.npz 的相对路径
        if re.search(r'\.(pth|yaml|yml|npz|json|txt|model)$', obj) and not os.path.isabs(obj) \
                and not obj.startswith(('http://', 'https://')):
            cand = Path(base) / obj
            if cand.exists():
                return str(cand)
        return obj
    return obj


def load_model(device=None, model_id=HF_MODEL_ID):
    """加载 ReazonSpeech espnet-v2 模型。

    直接调用 ESPnet 的 Speech2Text 构造，绕开 espnet_model_zoo 的
    `from_pretrained`（它会做动态链接/打包处理，在 Windows 上易失败）。

    Args:
        device: "cuda" / "cpu" / None（自动）
        model_id: HuggingFace 仓库 ID
    Returns:
        espnet2.bin.asr_inference.Speech2Text
    """
    import torch
    import yaml
    from espnet2.bin.asr_inference import Speech2Text

    if device is None:
        device = "cuda" if torch.cuda.is_available() else "cpu"

    cache_dir = _prepare_model_dir(model_id)
    with open(cache_dir / "meta.yaml", "r", encoding="utf-8") as f:
        meta = yaml.safe_load(f)

    asr_cfg = str(cache_dir / meta["yaml_files"]["asr_train_config"])
    asr_ckpt = str(cache_dir / meta["files"]["asr_model_file"])

    # 语言模型可选（官方 lm_weight=0，即不参与解码）
    lm_cfg = lm_ckpt = None
    for k_cfg, k_ckpt in (("lm_train_config", "lm_file"),):
        if k_cfg in meta.get("yaml_files", {}) and k_ckpt in meta.get("files", {}):
            p_cfg = cache_dir / meta["yaml_files"][k_cfg]
            p_ckpt = cache_dir / meta["files"][k_ckpt]
            if p_cfg.exists() and p_ckpt.exists():
                lm_cfg, lm_ckpt = str(p_cfg), str(p_ckpt)

    kwargs = {}
    if lm_cfg:
        kwargs["lm_train_config"] = lm_cfg
        kwargs["lm_file"] = lm_ckpt
        kwargs["lm_weight"] = 0.0

    return Speech2Text(
        asr_train_config=asr_cfg,
        asr_model_file=asr_ckpt,
        device=device,
        **kwargs,
    )


# ======================================================================
#  3. 纯 Python CTC 工具（替代 ctc-segmentation C 扩展）
# ======================================================================
def ctc_decode(model, samples):
    """取每帧字符概率矩阵（T, V）。"""
    import torch
    speech = torch.tensor(np.asarray(samples, dtype=np.float32)).unsqueeze(0)
    length = speech.new_full([1], dtype=torch.long, fill_value=speech.size(1))
    dtype = getattr(torch, model.dtype)
    speech = speech.to(device=model.device, dtype=dtype)
    length = length.to(device=model.device)
    enc = model.asr_model.encode(speech, length)[0]
    lpz = model.asr_model.ctc.softmax(enc)
    return lpz.detach().squeeze(0).cpu().numpy()


def find_blank(model, samples, threshold=0.98):
    """在音频前段寻找最长静音段，用于确定安全解码边界（arXiv:2002.00551）。"""
    blank_id = model.asr_model.blank_id
    nsamples = len(samples)
    lpz = ctc_decode(model, samples)

    blanks = [(nsamples, nsamples)]
    start = None
    for idx, prob in enumerate(lpz.T[blank_id]):
        if prob > threshold:
            if start is None:
                start = int(idx / (lpz.shape[0] + 1) * nsamples)
        else:
            if start and start > 0:
                end = int(idx / (lpz.shape[0] + 1) * nsamples)
                blanks.append((start, end))
            start = None
    return max(blanks, key=lambda b: b[1] - b[0])


def prepare_text(char_list, text):
    """把文本编码成 CTC token 序列（等价 ctc_segmentation.prepare_text）。

    Returns:
        (tokens, blank_id)  tokens: List[int]，首尾各有一个 blank
    """
    # ESPnet 的 token_list 末位通常是 <blank>
    blank_id = len(char_list) - 1
    token2id = {tok: i for i, tok in enumerate(char_list)}
    ids = [blank_id]
    for ch in text:
        ids.append(token2id.get(ch, blank_id))
    ids.append(blank_id)
    return ids, blank_id


def ctc_segmentation(lpz, tokens, blank_id):
    """纯 Python 维特比强制对齐。

    Args:
        lpz: (T, V) 每帧对数/线性概率（取 log 后使用）
        tokens: token id 序列（含首尾 blank）
        blank_id: blank token 的 id
    Returns:
        List[int] 长度与 tokens 相同，表示每个 token 对齐到的帧号
    """
    T, V = lpz.shape
    N = len(tokens)
    NEG = -1e30

    # 用 log 概率做加法（数值稳定）
    logp = np.log(np.clip(lpz, 1e-12, None))

    # 状态：位置 n 处于 tokens[n]（n=0 是起点 blank）
    # dp[n] = 从起点走到「已对齐 tokens[0..n]」的最大对数概率
    dp = np.full(N, NEG, dtype=np.float64)
    back = np.zeros((T, N), dtype=np.int32)
    dp[0] = 0.0  # 起点

    for t in range(T):
        new_dp = np.full(N, NEG, dtype=np.float64)
        for n in range(N):
            tok = tokens[n]
            emit = logp[t, tok]
            # 前驱：停留原地 / 从 n-1 前进
            best = dp[n]                     # 停留
            bestp = n
            if n > 0 and dp[n - 1] > best:
                best = dp[n - 1]         # 前进
                bestp = n - 1
            if best <= NEG / 2:
                continue
            new_dp[n] = best + emit
            back[t, n] = bestp
        dp = new_dp

    # 回溯
    # 终点必须是最后一个 blank
    path = np.zeros(T, dtype=np.int32)
    n = N - 1
    if dp[n] <= NEG / 2:
        # 对齐失败兜底
        for t in range(T):
            path[t] = min(int(t * (N - 1) / max(T - 1, 1)), N - 1)
    else:
        for t in range(T - 1, -1, -1):
            path[t] = n
            n = back[t, n]

    # 每个 token 首次出现的帧号
    timings = [0] * N
    seen = set()
    for t in range(T):
        s = int(path[t])
        if s not in seen:
            timings[s] = t
            seen.add(s)
    # 未出现的 token 顺延前一个
    last = 0
    for i in range(N):
        if i not in seen:
            timings[i] = last
        else:
            last = timings[i]
    return timings


def get_timings(model, samples, text):
    """计算每个字符的采样点级时间轴（等价官方 get_timings）。"""
    lpz = ctc_decode(model, samples)
    char_list = model.asr_model.token_list
    tokens, blank_id = prepare_text(char_list, text)
    index_duration = len(samples) / (lpz.shape[0] + 1)
    frame_timings = ctc_segmentation(lpz, tokens, blank_id)
    # 帧 → 采样点；跳过首尾 blank
    timings = [int(f * index_duration) for f in frame_timings]
    return timings[1:-1]   # 去掉首尾 blank 对应的时间点


def find_end_of_segment(text, timings, start):
    """确定从 start 开始的这一句到哪里结束。"""
    nchar = len(text)
    idx = start
    for idx in range(start, nchar):
        if idx < nchar - 1:
            cur = text[idx]
            nex = text[idx + 1]
            if nex not in TOKEN_PUNC:
                if cur in TOKEN_EOS:
                    break
                elif idx - start >= CHARS_PER_SEGMENT:
                    if cur in TOKEN_COMMA or timings[idx + 1] - timings[idx] > PHONEMIC_BREAK:
                        break
    return idx


def split_text(model, samples, text):
    """把整段文本切成带时间戳的句子（等价官方 split_text）。"""
    try:
        timings = get_timings(model, samples, text)
    except Exception:
        return [(0, len(samples), text)]

    ret = []
    start = 0
    n = len(text)
    while start < n:
        end = find_end_of_segment(text, timings, start)
        if end >= len(timings):
            end = len(timings) - 1
        ret.append((timings[start], timings[end], text[start:end + 1]))
        start = end + 1
    return ret


# ======================================================================
#  3.5 ★ 识别幻觉后置清洗（唯一汇聚点）
# ======================================================================
# reazonspeech-espnet-v2 会在**句首凭空吐出** `心の声`，后面那截日文其实是对的。
# 翻译模型忠实照译 → 字幕里出现「心的声音您喜欢这顿饭吗？」。
# 2026-09-28 在SeriesA 全库查出 2625 处（2579 处在行首）；CircleB / CircleC
# 同病；とみみ庵 / 癒しの森の家 干净。当时是事后修补 + 整库重嵌收拾的，花了一整天。
# 所以在**唯一汇聚点**加这道闸，免得下次整库重做再把它混进 SRT / MP4。
#
# 实测：剥掉句首的 `心の声` 之后剩下的都是**完整通顺**的句子，包括
# `心の声はい。`→`はい。`（真值是「はい」，不是「心の声は…」）。
# 所以**不看后面跟什么助词**，只要在句首就剥。
HALLUC_LEAD = ("心の声",)

# 本进程内被剥掉的内容，供调用方做日志/提示（`(原句, 清洗后)`）。
LAST_STRIPPED = []


def strip_hallucination(text):
    """剥掉句首的识别幻觉标签。对已干净的句子是**幂等**的（原样返回）。

    只在句首剥：行中的 `心の声` 是后续「多行拼成一行」污染的产物（PITFALLS #32），
    那是另一个问题，在这里剥会伤到真内容。
    整句就只有 `心の声` 时**不动** —— 宁可让它带着被翻译（人能看见），
    也不要静默把一句清成空（空句会被上游 `continue` 丢掉，等于凭空删一行字幕）。
    """
    t = text or ""
    while True:
        hit = next((h for h in HALLUC_LEAD if t.startswith(h)), "")
        if not hit or len(t) <= len(hit):
            break
        new = t[len(hit):]
        if not new.strip():
            break
        LAST_STRIPPED.append((t, new))
        t = new
    return t


# ======================================================================
#  4. 主转写入口（等价官方 transcribe）
# ======================================================================
def transcribe(model, audio, config=None):
    """ReazonSpeech 日语转写。

    Args:
        model: load_model() 返回的 Speech2Text
        audio: AudioData
        config: TranscribeConfig
    Returns:
        TranscribeResult(text, segments)
    """
    if config is None:
        config = TranscribeConfig()

    audio = _norm(audio)
    pos = 0
    fulltext = ""
    segments = []

    window = int(WINDOW_SECONDS * audio.samplerate)
    waveform = audio.waveform
    total = len(waveform)

    while pos < total:
        samples = waveform[pos:]

        # 长音频：找到最长静音处，解码到那里为止
        if len(samples) > window:
            b_start, b_end = find_blank(model, samples[:window])
            mid = int((b_start + b_end) / 2)
            if mid <= 0:
                mid = window
            samples = samples[:mid]

        padded = np.pad(samples, PADDING, mode="constant")
        asr = model(padded)[0][0]
        fulltext += asr

        for start, end, text in split_text(model, samples, asr):
            clean = strip_hallucination(text)
            if not clean.strip():
                continue
            segments.append(Segment(
                start_seconds=(pos + start) / audio.samplerate,
                end_seconds=(pos + end) / audio.samplerate,
                text=clean,
            ))
        pos += len(samples)

    return TranscribeResult(fulltext, segments)


# ======================================================================
#  5. 自检（不加载模型）：python reazon_bridge.py --selftest
# ======================================================================
def _selftest():
    cases = [
        ("心の声お食事お口に合いましたか?", "お食事お口に合いましたか?"),
        ("心の声はい。", "はい。"),
        ("心の声はこべらです。", "はこべらです。"),
        ("心の声心の声これでおしまいではないですよ。", "これでおしまいではないですよ。"),
        ("お食事お口に合いましたか?", "お食事お口に合いましたか?"),   # 干净句原样
        ("心の声", "心の声"),          # 整句只有标签 → 不动
        ("", ""),
        ("心の声が聞こえる。", "が聞こえる。"),   # 已知代价：真句也是句首 → 会误伤
    ]
    bad = 0
    for src, want in cases:
        got = strip_hallucination(src)
        ok = got == want
        if not ok:
            bad += 1
        print("  %s  %r -> %r%s" % ("✅" if ok else "❌", src, got,
                                    "" if ok else "   期望 %r" % want))
    # 幂等性
    for src, _ in cases:
        once = strip_hallucination(src)
        if strip_hallucination(once) != once:
            print("  ❌ 不幂等：%r" % src)
            bad += 1
    print("自检：%s（%d 项失败）" % ("通过" if not bad else "失败", bad))
    return 0 if not bad else 1


if __name__ == "__main__":
    import sys as _sys
    if "--selftest" in _sys.argv:
        raise SystemExit(_selftest())
    print("这个模块是库，直接运行只会做自检：python reazon_bridge.py --selftest")
