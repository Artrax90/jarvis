import time
import asyncio
from datetime import datetime
import hashlib
import io
import json
import logging
import os
import re
import sys
import threading
import wave
from pathlib import Path
import numpy as np
import scipy.signal
from scipy.signal import butter, sosfilt

from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.client import AsyncClient
from wyoming.event import Event
from wyoming.info import Attribution, Describe, Info, TtsProgram, TtsVoice
from wyoming.server import AsyncServer, AsyncEventHandler
from wyoming.tts import (
    Synthesize,
    SynthesizeVoice,
    SynthesizeStopped,
    SynthesizeStart,
    SynthesizeChunk,
    SynthesizeStop,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("jarvis_voice_gateway")

CACHE_DIR = Path(os.environ.get("CACHE_DIR", "/app/cache"))
VOICEPACK_DIR = Path(os.environ.get("VOICEPACK_DIR", "/app/voicepack"))
PIPER_HOST = os.environ.get("PIPER_HOST", "127.0.0.1")
PIPER_PORT = int(os.environ.get("PIPER_PORT", "10201"))
SERVER_PORT = int(os.environ.get("SERVER_PORT", "10200"))
API_PORT = int(os.environ.get("API_PORT", "10202"))
CUSTOM_PRON_PATH = CACHE_DIR / "custom_pronunciations.json"

# Piper's Russian phonemizer (espeak-ng) handles standard Russian morphology accurately
# on its own, whereas static full-word stress dictionaries corrupt homographs
# (e.g. слабо́ vs сла́бо, вы́ходить vs выходи́ть). We only:
# 1) Restore unambiguous missing "ё" characters (espeak-ng reduces "е" instead of "ё").
# 2) Fix the specific words/phrases where espeak-ng itself places stress wrongly.
_YO_RESTORE_MAP = {
    "еще": "ещё",
    "включен": "включён",
    "причем": "причём",
    "засек": "засёк",
    "идет": "идёт",
    "идешь": "идёшь",
    "идем": "идём",
    "идете": "идёте",
    "пойдет": "пойдёт",
    "придет": "придёт",
    "уйдет": "уйдёт",
    "найдет": "найдёт",
    "пройдет": "пройдёт",
    "зайдет": "зайдёт",
    "подойдет": "подойдёт",
    "обойдет": "обойдёт",
    "придется": "придётся",
    "найдется": "найдётся",
    "остается": "остаётся",
    "удается": "удаётся",
    "обойдемся": "обойдёмся",
    "обойдется": "обойдётся",
    "пойдем": "пойдём",
    "дойдем": "дойдём",
    "придем": "придём",
    "найдем": "найдём",
    "пройдем": "пройдём",
    "уйдем": "уйдём",
    "зайдем": "зайдём",
    "бережем": "бережём",
    "побережем": "побережём",
    "живем": "живём",
    "ждем": "ждём",
    "возьмем": "возьмём",
    "начнем": "начнём",
    "поймем": "поймём",
    "твердый": "твёрдый",
    "твердая": "твёрдая",
    "твердое": "твёрдое",
    "твердые": "твёрдые",
    "твердой": "твёрдой",
    "твердого": "твёрдого",
    "твердую": "твёрдую",
    "твердым": "твёрдым",
    "счет": "счёт",
    "счетом": "счётом",
    "гололед": "гололёд",
    "гололеда": "гололёда",
    "гололеде": "гололёде",
    "теплый": "тёплый",
    "теплая": "тёплая",
    "теплое": "тёплое",
    "теплые": "тёплые",
    "теплом": "тёплом",
    "теплую": "тёплую",
    "теплым": "тёплым",
    "теплых": "тёплых",
    "теплого": "тёплого",
    "теплому": "тёплому",
    "четвертый": "четвёртый",
    "четвертая": "четвёртая",
    "четвертое": "четвёртое",
    "четвертые": "четвёртые",
    "четвертого": "четвёртого",
    "четвертом": "четвёртом",
    "зеленый": "зелёный",
    "зеленая": "зелёная",
    "зеленое": "зелёное",
    "зеленые": "зелёные",
    "зеленом": "зелёном",
    "зеленым": "зелёным",
    "черный": "чёрный",
    "черная": "чёрная",
    "черное": "чёрное",
    "черные": "чёрные",
    "черном": "чёрном",
    "черным": "чёрным",
    "желтый": "жёлтый",
    "желтая": "жёлтая",
    "желтое": "жёлтое",
    "желтые": "жёлтые",
    "желтом": "жёлтом",
    "желтым": "жёлтым",
    "темный": "тёмный",
    "темная": "тёмная",
    "темное": "тёмное",
    "темные": "тёмные",
    "темном": "тёмном",
    "темным": "тёмным",
    "легкий": "лёгкий",
    "легкая": "лёгкая",
    "легкое": "лёгкое",
    "легкие": "лёгкие",
    "легком": "лёгком",
    "легким": "лёгким",
    "тяжелый": "тяжёлый",
    "тяжелая": "тяжёлая",
    "тяжелое": "тяжёлое",
    "тяжелые": "тяжёлые",
    "тяжелом": "тяжёлом",
    "тяжелым": "тяжёлым",
    "надежный": "надёжный",
    "надежная": "надёжная",
    "надежное": "надёжное",
    "надежные": "надёжные",
    "надежно": "надёжно",
    "серьезный": "серьёзный",
    "серьезная": "серьёзная",
    "серьезное": "серьёзное",
    "серьезные": "серьёзные",
    "серьезно": "серьёзно",
}

_SAFE_STRESS_OVERRIDES = {
    "темно": "темно+",
    "заморозки": "за+морозки",
    "заморозков": "за+морозков",
    "заморозкам": "за+морозкам",
    "колонок": "коло+нок",
    "триллионер": "триллионе+р",
    "триллионера": "триллионе+ра",
    "триллионеры": "триллионе+ры",
    "триллионеров": "триллионе+ров",
}


def _match_case(orig: str, template: str) -> str:
    """Apply capitalization of orig onto template, handling '+' -> U+0301 markers."""
    out_chars: list[str] = []
    src_idx = 0
    for ch in template:
        if ch == "+":
            out_chars.append("\u0301")
        else:
            orig_ch = orig[src_idx] if src_idx < len(orig) else ch
            if orig_ch.isupper():
                out_chars.append(ch.upper())
            else:
                out_chars.append(ch.lower())
            src_idx += 1
    return "".join(out_chars)


def _load_custom_pronunciations() -> dict[str, str]:
    if not CUSTOM_PRON_PATH.exists():
        return {}
    try:
        data = json.loads(CUSTOM_PRON_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k).strip().lower(): str(v).strip() for k, v in data.items() if str(k).strip() and str(v).strip()}
    except Exception as e:
        logger.warning(f"Failed loading custom pronunciations: {e}")
    return {}


def _save_custom_pronunciations(data: dict[str, str]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    CUSTOM_PRON_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


_CUSTOM_PRON: dict[str, str] = _load_custom_pronunciations()


def _format_pronunciation_value(raw: str) -> str:
    """Convert '+' stress hints into U+0301 while keeping custom phonetic spelling."""
    return re.sub(r"([а-яА-ЯёЁaeiouyAEIOUY])\+", lambda m: m.group(1) + "\u0301", raw.strip())


_RUACCENT_MODEL = None
_RUACCENT_LOCK = threading.Lock()
_RUACCENT_FAILED = False


def _get_ruaccent():
    global _RUACCENT_MODEL, _RUACCENT_FAILED
    if _RUACCENT_MODEL is not None or _RUACCENT_FAILED:
        return _RUACCENT_MODEL
    with _RUACCENT_LOCK:
        if _RUACCENT_MODEL is not None or _RUACCENT_FAILED:
            return _RUACCENT_MODEL
        try:
            from ruaccent import RUAccent
            acc = RUAccent()
            acc.load(omograph_model_size="turbo3.1", use_dictionary=True, tiny_mode=False)
            _RUACCENT_MODEL = acc
            logger.info("RUAccent (turbo3.1) loaded for contextual Russian stress & ё placement")
        except Exception as e:
            _RUACCENT_FAILED = True
            logger.warning(f"RUAccent unavailable, using rule fallback: {e}")
    return _RUACCENT_MODEL


_STRESS_CACHE: dict[str, str] = {}


def put_acute_stress(text: str) -> str:
    """Apply RUAccent neural stress + ё restoration with in-memory LRU cache."""
    if text in _STRESS_CACHE:
        return _STRESS_CACHE[text]
    _orig_in = text
    acc = _get_ruaccent()
    if acc is not None and re.search(r"[а-яА-ЯёЁ]", text):
        try:
            accented = acc.process_all(text)
            accented = re.sub(r"\+([аеиоуыэюяАЕИОУЫЭЮЯёЁ])", lambda m: m.group(1) + "\u0301", accented)
            text = re.sub(r"([ёЁ])\u0301", r"\1", accented)
        except Exception as e:
            logger.warning(f"RUAccent process_all failed: {e}")

    text = re.sub(r"(?i)(дабл[\s\-]*ю[\s\-]*)л[её]\u0301?д", r"\1лэ́д", text)
    text = re.sub(r"(?i)\bл[её]\u0301?д(?=\s*-?\s*подсвет)", "лэ́д", text)
    if _CUSTOM_PRON:
        def _custom_repl(match: re.Match) -> str:
            tok = match.group(0)
            rep = _CUSTOM_PRON.get(tok.replace("\u0301", "").lower())
            return _format_pronunciation_value(rep) if rep else tok

        text = re.sub(r"[а-яА-ЯёЁa-zA-Z0-9\u0301-]+", _custom_repl, text)

    text = re.sub(
        r"\b(со)\s+(стороны\u0301?)\b",
        lambda m: f"{m.group(1)} стороны\u0301",
        text,
        flags=re.IGNORECASE,
    )

    def _repl(match: re.Match) -> str:
        w = match.group(0)
        w_base = w.replace("\u0301", "")
        w_low = w_base.lower()
        stressed = _SAFE_STRESS_OVERRIDES.get(w_low)
        if stressed:
            return _match_case(w_base, stressed)
        if "\u0301" in w:
            return w
        yo_word = _YO_RESTORE_MAP.get(w_low)
        if yo_word:
            return _match_case(w_base, yo_word)
        return w

    _res = re.sub(r"[а-яА-ЯёЁ\u0301]+", _repl, text)
    if len(_orig_in) <= 320:
        if len(_STRESS_CACHE) >= 1024:
            for _dk in list(_STRESS_CACHE.keys())[:256]:
                _STRESS_CACHE.pop(_dk, None)
        _STRESS_CACHE[_orig_in] = _res
    return _res

def normalize_text(text: str) -> str:
    t = text.lower().strip()
    t = t.replace("ё", "е")
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t

def make_silence(duration_sec: float, rate: int, channels: int, width: int) -> bytes:
    """Generate ultra-subtle warm room tone (~ -66 dBFS) instead of dead digital zero."""
    num_frames = int(rate * duration_sec)
    if num_frames <= 0:
        return b""
    if width != 2 or channels != 1:
        return b"\x00" * (num_frames * channels * width)
    rng = np.random.default_rng(num_frames + rate)
    white = rng.standard_normal(num_frames).astype(np.float32)
    # One-pole low-pass for warm room ambience (no hiss)
    room = np.empty_like(white)
    prev = 0.0
    for idx in range(num_frames):
        prev = prev * 0.86 + float(white[idx]) * 0.14
        room[idx] = prev
    rms = float(np.sqrt(np.mean(room ** 2) + 1e-12))
    room = room * (0.00045 / rms)
    fade = min(int(rate * 0.006), num_frames // 3)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        room[:fade] *= ramp
        room[-fade:] *= ramp[::-1]
    return np.clip(room * 32767.0, -32767, 32767).astype(np.int16).tobytes()


_TTS_MOOD: dict[str, bool] = {"night_mode": False, "cinema_mode": False}
_PROSODY_TAG_RE = re.compile(r"^\s*\[(warm|dry|soft|urgent|curious|cheerful)\]\s*", re.IGNORECASE)
_ANY_PROSODY_TAG_RE = re.compile(r"\[(?:warm|dry|soft|urgent|curious|cheerful)\]\s*", re.IGNORECASE)


def _select_prosody_profile(raw_text: str) -> tuple[str, dict]:
    """Strip mood tags and derive per-utterance Piper & intonation contour parameters."""
    text = (raw_text or "").strip()
    tag = ""
    m = _PROSODY_TAG_RE.match(text)
    if m:
        tag = m.group(1).lower()
        text = text[m.end():].strip()
    text = _ANY_PROSODY_TAG_RE.sub("", text).strip()

    hr = datetime.now().hour
    is_night = bool(_TTS_MOOD.get("night_mode") or hr >= 23 or hr < 6)
    is_q = text.endswith("?")
    is_ex = text.endswith("!")
    has_dash_pause = ("..." in text or "…" in text or " — " in text or " – " in text)
    low = text.lower()

    # Baseline Baranov expressive tuning
    prof = {
        "tag": tag or "neutral",
        "len": 0.97,
        "ns": 0.52,
        "nw": 0.41,
        "tail_st": -0.25,
        "target_sil_ms": 230,
        "gain_mult": 1.0,
        "warm_lpf": False,
    }

    if tag == "soft" or (not tag and is_night):
        prof.update({
            "tag": "soft",
            "len": 1.06 if not is_q else 1.01,
            "ns": 0.39 if not is_q else 0.46,
            "nw": 0.33,
            "tail_st": 0.55 if is_q else -0.30,
            "target_sil_ms": 280,
            "gain_mult": 0.80,
            "warm_lpf": True,
        })
    elif tag == "urgent" or (not tag and re.search(r"\b(тревог\w*|внимание|незнаком\w*|посторонн\w*|опасн\w*|пожар|протечк\w*)\b", low)):
        prof.update({"tag": "urgent", "len": 0.89, "ns": 0.56, "nw": 0.42, "tail_st": 0.05, "target_sil_ms": 165, "gain_mult": 1.08})
    elif tag == "dry":
        prof.update({"len": 1.01, "ns": 0.55, "nw": 0.43, "tail_st": -0.35, "target_sil_ms": 285})
    elif tag == "curious":
        prof.update({"len": 0.92, "ns": 0.62, "nw": 0.46, "tail_st": 0.80 if is_q else 0.30, "target_sil_ms": 195})
    elif tag == "cheerful":
        prof.update({"len": 0.95, "ns": 0.62, "nw": 0.46, "tail_st": 0.70 if is_q else 0.32, "target_sil_ms": 195})
    elif tag == "warm" or re.search(r"\b(доброе\s+утро|приятного|спокойной\s+ночи|отличного\s+дня|рад\s+помочь)\b", low):
        prof.update({"tag": "warm", "len": 0.97, "ns": 0.52, "nw": 0.40, "tail_st": 0.60 if is_q else 0.12, "target_sil_ms": 245, "warm_lpf": True})
    elif is_q:
        prof.update({"tag": "question", "len": 0.93, "ns": 0.56, "nw": 0.42, "tail_st": 0.72, "target_sil_ms": 210})
    elif is_ex:
        prof.update({"tag": "exclaim", "len": 0.92, "ns": 0.58, "nw": 0.44, "tail_st": 0.20, "target_sil_ms": 200})
    elif has_dash_pause:
        prof.update({"tag": "reflective", "len": 1.00, "ns": 0.50, "nw": 0.40, "tail_st": -0.20, "target_sil_ms": 275})

    if _TTS_MOOD.get("cinema_mode") and prof["tag"] != "urgent":
        prof["gain_mult"] = min(prof["gain_mult"], 0.85)
        prof["warm_lpf"] = True

    prof["speaker"] = f"prosody:len={prof['len']:.2f},ns={prof['ns']:.2f},nw={prof['nw']:.2f}"
    return text, prof


def _prepare_piper_text(text: str) -> str:
    """Turn dashes/ellipses into explicit prosodic pauses so espeak-ng phrases naturally."""
    t = re.sub(r"\s+[—–-]\s+", "; ", text)
    t = t.replace("…", "...")
    return t.strip()


def _apply_intonation_contour(samples: np.ndarray, sr: int, tail_semitones: float) -> np.ndarray:
    """Smoothly shift pitch at the end of active speech (up on '?', gently down on '.') via COLA OLA."""
    if abs(tail_semitones) < 0.08 or len(samples) < int(sr * 0.42):
        return samples
    x = samples.astype(np.float32) / 32768.0
    active = np.where(np.abs(x) > 0.015)[0]
    if len(active) < int(sr * 0.35):
        return samples
    end_idx = min(len(x), int(active[-1]) + int(sr * 0.03))
    tail_len = min(int(sr * 0.26), int(end_idx * 0.42))
    start_idx = max(0, end_idx - tail_len)
    seg = x[start_idx:end_idx]
    if len(seg) < int(sr * 0.14):
        return samples

    win_n = max(256, int(sr * 0.036))
    if win_n % 2 == 1:
        win_n += 1
    hop = max(64, win_n // 4)
    if len(seg) <= win_n + hop:
        return samples

    hann = np.hanning(win_n).astype(np.float32)
    out_seg = np.zeros(len(seg), dtype=np.float32)
    w_sum = np.zeros(len(seg), dtype=np.float32)

    for pos in range(0, len(seg) - win_n + 1, hop):
        prog = pos / max(1, (len(seg) - win_n))
        ramp = 0.5 * (1.0 - np.cos(np.pi * prog))
        st = tail_semitones * ramp
        ratio = float(2.0 ** (st / 12.0))
        grain = seg[pos : pos + win_n]
        # Resample grain around center without changing frame window length
        center = (win_n - 1) * 0.5
        idx_grid = center + (np.arange(win_n, dtype=np.float32) - center) * ratio
        idx_grid = np.clip(idx_grid, 0.0, float(win_n - 1))
        shifted = np.interp(idx_grid, np.arange(win_n, dtype=np.float32), grain).astype(np.float32)
        out_seg[pos : pos + win_n] += shifted * (hann * hann)
        w_sum[pos : pos + win_n] += (hann * hann)

    valid = w_sum > 1e-4
    blended = seg.copy()
    blended[valid] = out_seg[valid] / w_sum[valid]
    # Smooth 20ms crossfade at tail entry so boundary is completely seamless
    cf = min(int(sr * 0.022), len(seg) // 3)
    if cf > 0:
        alpha = np.linspace(0.0, 1.0, cf, dtype=np.float32)
        blended[:cf] = seg[:cf] * (1.0 - alpha) + blended[:cf] * alpha

    out = x.copy()
    out[start_idx:end_idx] = blended
    return np.clip(out * 32767.0, -32767, 32767).astype(np.int16)


def _peaking_biquad_sos(freq_hz: float, gain_db: float, q: float, sr: int) -> np.ndarray:
    """Compute RBJ peaking EQ biquad coefficients as 1x6 SOS row."""
    if freq_hz >= sr * 0.45:
        return np.array([[1.0, 0.0, 0.0, 1.0, 0.0, 0.0]], dtype=np.float64)
    a_lin = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * np.pi * freq_hz / sr
    alpha = np.sin(w0) / (2.0 * q)
    cos_w0 = np.cos(w0)
    b0 = 1.0 + alpha * a_lin
    b1 = -2.0 * cos_w0
    b2 = 1.0 - alpha * a_lin
    a0 = 1.0 + alpha / a_lin
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha / a_lin
    return np.array([[b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0]], dtype=np.float64)


_SOS_CACHE: dict[int, np.ndarray] = {}


def compress_pauses(
    samples: np.ndarray,
    sr: int,
    thresh: float = 0.004,
    max_sil_ms: int = 340,
    target_sil_ms: int = 230,
) -> np.ndarray:
    """Preserve crisp comma/period phrasing (~230ms); trim abnormal dead-air gaps >340ms."""
    win = max(1, int(sr * 0.01))  # 10ms frames
    if len(samples) < win * 4:
        return samples
    x = samples.astype(np.float32) / 32768.0
    n_frames = len(x) // win
    trimmed = x[: n_frames * win].reshape(n_frames, win)
    frame_rms = np.sqrt(np.mean(trimmed ** 2, axis=1))
    is_sil = frame_rms < thresh

    max_frames = max(1, max_sil_ms // 10)
    keep_frames = max(1, target_sil_ms // 10)
    out_chunks: list[np.ndarray] = []

    i = 0
    while i < n_frames:
        if not is_sil[i]:
            j = i
            while j < n_frames and not is_sil[j]:
                j += 1
            out_chunks.append(samples[i * win : j * win])
            i = j
        else:
            j = i
            while j < n_frames and is_sil[j]:
                j += 1
            run_len = j - i
            if i > 0 and j < n_frames:
                use_frames = keep_frames if run_len > max_frames else run_len
                mid = (i + j) // 2
                half = use_frames // 2
                s_idx = max(i, mid - half) * win
                e_idx = min(j, mid - half + use_frames) * win
                out_chunks.append(samples[s_idx:e_idx])
            i = j

    rem = len(samples) - n_frames * win
    if rem > 0 and not is_sil[-1]:
        out_chunks.append(samples[n_frames * win :])
    return np.concatenate(out_chunks) if out_chunks else samples


def _wpe_dereverb_1ch(x: np.ndarray, sr: int, taps: int = 7, delay: int = 2, iterations: int = 2) -> np.ndarray:
    """Fast pure-NumPy/SciPy single-channel WPE dereverberation (zero gating/waves)."""
    if len(x) < 1024:
        return x
    n_fft, hop = 512, 128
    win = np.hanning(n_fft)
    _, _, Zxx = scipy.signal.stft(
        x, fs=sr, window=win, nperseg=n_fft, noverlap=n_fft - hop, boundary="zeros", padded=True
    )
    T_frames = Zxx.shape[1]
    if T_frames <= taps + delay + 2:
        return x
    Y_pad = np.pad(Zxx, ((0, 0), (taps + delay - 1, 0)))
    Y_tilde = np.stack(
        [Y_pad[:, taps + delay - 1 - delay - k : taps + delay - 1 - delay - k + T_frames] for k in range(taps)],
        axis=1,
    )
    Y = Zxx[:, None, :]
    X = Y.copy()
    eye = np.eye(taps, dtype=np.complex128)[None, :, :] * 1e-6
    for _ in range(iterations):
        pwr = (X.real * X.real + X.imag * X.imag)[:, 0, :]
        floor = np.maximum(np.max(pwr, axis=1, keepdims=True) * 1e-4, 1e-10)
        inv_pwr = 1.0 / np.maximum(pwr, floor)
        Y_tw = Y_tilde * inv_pwr[:, None, :]
        R = np.matmul(Y_tw, Y_tilde.conj().transpose(0, 2, 1)) + eye
        P = np.matmul(Y_tw, Y.conj().transpose(0, 2, 1))
        G = np.linalg.solve(R, P)
        X = Y - np.matmul(G.conj().transpose(0, 2, 1), Y_tilde)
    _, x_out = scipy.signal.istft(
        X[:, 0, :], fs=sr, window=win, nperseg=n_fft, noverlap=n_fft - hop, boundary=True
    )
    return x_out[: len(x)].astype(np.float64)


_DEESSER_SOS_CACHE: dict[int, np.ndarray] = {}
_ER_SOS_CACHE: dict[int, np.ndarray] = {}



def _box_mean_np(values: np.ndarray, width: int) -> np.ndarray:
    if width <= 1 or len(values) == 0:
        return values.astype(np.float64, copy=True)
    left = width // 2
    right = width - 1 - left
    padded = np.pad(values.astype(np.float64, copy=False), (left, right), mode="edge")
    cs = np.concatenate(([0.0], np.cumsum(padded)))
    return (cs[width:] - cs[:-width]) / float(width)


def _level_speech_np(
    y: np.ndarray,
    sr: int,
    window_ms: float = 400.0,
    amount: float = 0.65,
    max_gain_db: float = 6.0,
    smooth_ms: float = 200.0,
) -> np.ndarray:
    """Slow gated RMS speech leveler (pure numpy, ported from VoiceStudio audio_dsp.py).
    Evens out phrase-to-phrase loudness across long replies without pumping pauses/tails.
    """
    n = len(y)
    if n < max(64, int(sr * 0.5)):
        return y
    hop = max(1, int(sr * 0.01))
    frames = (n + hop - 1) // hop
    padded = np.zeros(frames * hop, dtype=np.float64)
    padded[:n] = y
    frame_power = (padded.reshape(frames, hop) ** 2).mean(axis=1)

    short_power = _box_mean_np(frame_power, 5)
    short_db = 10.0 * np.log10(short_power + 1e-20)
    if not (short_db.max() > -50.0):
        return y
    floor_db = max(-70.0, float(short_db.max()) - 40.0)
    speech_mask_base = short_db > floor_db
    if not np.any(speech_mask_base):
        return y
    avg_db = 10.0 * np.log10(float(short_power[speech_mask_base].mean()) + 1e-20)
    speech = short_db > max(floor_db, avg_db - 25.0)
    if not np.any(speech):
        return y
    speech_db = 10.0 * np.log10(float(frame_power[speech].mean()) + 1e-20)

    win = max(1, round(window_ms / 10.0))
    speech_power = _box_mean_np(np.where(speech, frame_power, 0.0), win)
    speech_share = _box_mean_np(speech.astype(np.float64), win)
    level_db = 10.0 * np.log10(speech_power / np.maximum(speech_share, 1e-12) + 1e-20)

    gain_db = np.clip(amount * (speech_db - level_db), -max_gain_db, max_gain_db)
    idx = np.where(speech, np.arange(frames), -1)
    idx = np.maximum.accumulate(idx)
    idx[idx < 0] = int(np.argmax(speech))
    gain_db = gain_db[idx]

    alpha = float(np.exp(-1.0 / max(1.0, smooth_ms / 10.0)))
    for order in (slice(None), slice(None, None, -1)):
        g = gain_db[order].copy()
        for i in range(1, frames):
            g[i] = alpha * g[i - 1] + (1.0 - alpha) * g[i]
        gain_db[order] = g

    centers = np.arange(frames, dtype=np.float64) * hop + hop * 0.5
    gain = 10.0 ** (np.interp(np.arange(n, dtype=np.float64), centers, gain_db) / 20.0)
    return y * gain

def apply_studio_jarvis_dsp(
    samples: np.ndarray,
    sr: int,
    is_piper: bool = True,
    gain_mult: float = 1.0,
    warm_lpf: bool = False,
) -> np.ndarray:
    """Apply LTAS-matched studio Baranov EQ, de-esser, micro-ambience, and steady global loudness."""
    if len(samples) < 64:
        return samples
    x = samples.astype(np.float64) / 32768.0
    cache_key = (sr, is_piper, bool(warm_lpf))
    if cache_key not in _SOS_CACHE:
        if is_piper:
            hp = butter(2, 95.0, btype="highpass", fs=sr, output="sos")
            trim_mud = _peaking_biquad_sos(190.0, -1.9 if not warm_lpf else -1.0, 0.9, sr)
            debox = _peaking_biquad_sos(360.0, -0.6, 1.1, sr)
            denasal = _peaking_biquad_sos(1650.0, -2.8, 0.85, sr)
            deharsh = _peaking_biquad_sos(2850.0, -1.5 if not warm_lpf else -2.6, 1.1, sr)
            silk = _peaking_biquad_sos(4800.0, 0.3 if not warm_lpf else -1.8, 0.9, sr)
            air = _peaking_biquad_sos(6800.0, 1.4 if not warm_lpf else -3.2, 0.85, sr)
            _SOS_CACHE[cache_key] = np.vstack([hp, trim_mud, debox, denasal, deharsh, silk, air])
        else:
            hp = butter(2, 75.0, btype="highpass", fs=sr, output="sos")
            low_warm = _peaking_biquad_sos(155.0, 1.2, 1.0, sr)
            debox = _peaking_biquad_sos(360.0, -1.5, 1.1, sr)
            dehollow = _peaking_biquad_sos(820.0, -0.6, 1.3, sr)
            presence = _peaking_biquad_sos(2850.0, 1.0 if not warm_lpf else -1.2, 1.1, sr)
            air = _peaking_biquad_sos(7200.0, 0.8 if not warm_lpf else -2.5, 0.9, sr)
            _SOS_CACHE[cache_key] = np.vstack([hp, low_warm, debox, dehollow, presence, air])

    y = sosfilt(_SOS_CACHE[cache_key], x)

    if is_piper and sr >= 12000:
        if sr not in _DEESSER_SOS_CACHE:
            _DEESSER_SOS_CACHE[sr] = butter(
                2, [5200.0, min(9500.0, sr * 0.44)], btype="bandpass", fs=sr, output="sos"
            )
        sib = sosfilt(_DEESSER_SOS_CACHE[sr], y)
        win = max(1, int(sr * 0.008))
        env = np.sqrt(np.convolve(sib ** 2, np.ones(win) / win, mode="same") + 1e-12)
        thr = 0.055
        gain_red = np.where(env > thr, (thr + (env - thr) * 0.40) / env, 1.0)
        y = y - sib * (1.0 - gain_red)

        win_g = max(1, int(sr * 0.025))
        env_g = np.sqrt(np.convolve(y ** 2, np.ones(win_g) / win_g, mode="same") + 1e-12)
        gate = np.clip((env_g - 0.0020) / 0.0050, 0.55, 1.0)
        y = y * gate

        d1, d2 = int(sr * 0.011), int(sr * 0.019)
        if len(y) > d2:
            if sr not in _ER_SOS_CACHE:
                _ER_SOS_CACHE[sr] = butter(
                    1, [280.0, min(5500.0, sr * 0.42)], btype="bandpass", fs=sr, output="sos"
                )
            er = np.zeros_like(y)
            er[d1:] += y[:-d1] * 0.045
            er[d2:] += y[:-d2] * 0.025
            y = y + sosfilt(_ER_SOS_CACHE[sr], er)

    # Slow gated RMS speech leveler (evens out phrase-to-phrase loudness without pumping pauses)
    y = _level_speech_np(y, sr, window_ms=400.0, amount=0.65, max_gain_db=6.0, smooth_ms=200.0)

    # Static global RMS normalization over active speech frames (keeps natural prosody steady)
    active = np.abs(y) > 0.015
    rms = float(np.sqrt(np.mean(y[active] ** 2))) if np.any(active) else float(np.sqrt(np.mean(y ** 2) + 1e-12))
    target_rms = 0.142 if is_piper else 0.145
    if rms > 0.005:
        gain = min(2.2, max(0.5, target_rms / rms)) * max(0.4, min(1.25, float(gain_mult)))
        y = y * gain

    # Gentle soft-knee limiter only (prevents clipping without pumping quiet syllables)
    peak = float(np.max(np.abs(y)))
    lim = 0.85 if is_piper else 0.86
    if peak > lim:
        y = np.tanh(y * (0.94 / peak)) * lim

    if is_piper:
        fade = min(int(sr * 0.012), len(y) // 8)
        if fade > 0:
            ramp = 0.5 * (1.0 - np.cos(np.linspace(0, np.pi, fade)))
            y[:fade] *= ramp
            y[-fade:] *= ramp[::-1]

    return np.clip(y * 32767.0, -32767, 32767).astype(np.int16)


def save_pcm_to_wav(path: Path, pcm_bytes: bytes, sr: int, channels: int, width: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(channels)
            wf.setsampwidth(width)
            wf.setframerate(sr)
            wf.writeframes(pcm_bytes)
    except Exception as e:
        logger.warning(f"Cache save failed for {path}: {e}")

class VoiceRegistry:
    def __init__(self):
        self.audio_db = {}
        self.load_all()

    def load_wav(self, path: Path, keys: list[str]):
        try:
            with wave.open(str(path), "rb") as wf:
                sr = wf.getframerate()
                channels = wf.getnchannels()
                width = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())
            
            s = np.frombuffer(frames, dtype=np.int16).copy()
            active = np.where(np.abs(s) > 30)[0]
            if len(active) > 0:
                first_act = max(0, active[0] - int(sr * 0.05))
                last_act = min(len(s), active[-1] + int(sr * 0.10))
                core = s[first_act:last_act].copy()
            else:
                core = s.copy()

            fade_len = min(int(0.025 * sr), len(core) // 4)
            if fade_len > 0:
                fade_in = (0.5 * (1.0 - np.cos(np.linspace(0, np.pi, fade_len)))).astype(np.float32)
                fade_out = (0.5 * (1.0 + np.cos(np.linspace(0, np.pi, fade_len)))).astype(np.float32)
                core[:fade_len] = (core[:fade_len].astype(np.float32) * fade_in).astype(np.int16)
                core[-fade_len:] = (core[-fade_len:].astype(np.float32) * fade_out).astype(np.int16)

            pk = np.max(np.abs(core))
            if pk > 0:
                scale = min(1.0, 24000.0 / pk)
                core = (core.astype(np.float32) * scale).astype(np.int16)

            core = apply_studio_jarvis_dsp(core, sr, is_piper=False)
            lead_b = make_silence(0.18, sr, channels, width)
            trail_b = make_silence(0.06, sr, channels, width)
            padded_frames = lead_b + core.tobytes() + trail_b

            for k in keys:
                self.audio_db[k] = (padded_frames, sr, channels, width)
        except Exception as e:
            logger.warning(f"Error loading {path}: {e}")

    def load_all(self):
        voicepack_map = {
            "01_Слушаюсь_Сэр..wav": [
                "слушаюсь сэр", "слушаюсь", "слушаю сэр", "слушаю", "да сэр", "так точно сэр"
            ],
            "02_Будет_исполнено_Сэр.wav": [
                "будет исполнено сэр", "будет исполнено", "выполняю сэр", "выполняю"
            ],
            "03_Все_системы_функцион.wav": [
                "все системы функционируют в штатном режиме сэр", "все системы функционируют нормально сэр",
                "все системы функционируют в штатном режиме", "все системы функционируют", "состояние систем"
            ],
            "04_Доброе_утро_Сэр..wav": [
                "доброе утро сэр", "доброе утро"
            ],
            "05_Добрый_день_Сэр..wav": [
                "добрый день сэр", "добрый день", "здравствуйте сэр", "здравствуйте", "привет сэр", "привет"
            ],
            "06_Добрый_вечер_Сэр..wav": [
                "добрый вечер сэр", "добрый вечер"
            ],
            "07_Всегда_к_вашим_услуг.wav": [
                "всегда к вашим услугам сэр", "всегда к вашим услугам", "к вашим услугам сэр"
            ],
            "08_Готово_Сэр..wav": [
                "готово сэр", "готово", "сделано сэр", "сделано"
            ],
            "09_Принято_Сэр..wav": [
                "принято сэр", "принято", "понял сэр", "понял"
            ],
            "10_Включено_Сэр..wav": [
                "включено сэр", "включено", "включен сэр", "включен", "включена сэр", "включена", "включены сэр", "включены"
            ],
            "11_Выключено_Сэр..wav": [
                "выключено сэр", "выключено", "выключен сэр", "выключен", "выключена сэр", "выключена", "выключены сэр", "выключены", "отключено сэр", "отключено"
            ],
            "12_Свет_включен_Сэр..wav": [
                "свет включен сэр", "свет включен", "свет включено сэр", "свет включено"
            ],
            "13_Свет_выключен_Сэр..wav": [
                "свет выключен сэр", "свет выключен", "свет выключено сэр", "свет выключено"
            ],
            "14_Свет_в_зале_включен.wav": [
                "свет в зале включен сэр", "свет в зале включен", "в зале включен сэр", "в зале включен",
                "в зале включено", "зал включен", "зал включено", "включен свет в зале", "включен в зале"
            ],
            "15_Свет_в_зале_выключен.wav": [
                "свет в зале выключен сэр", "свет в зале выключен", "в зале выключен сэр", "в зале выключен",
                "в зале выключено", "зал выключен", "зал выключено", "выключен свет в зале", "выключен в зале"
            ],
            "16_Свет_в_туалете_включ.wav": [
                "свет в туалете включен сэр", "свет в туалете включен", "в туалете включен сэр", "в туалете включен",
                "в туалете включено", "туалет включен", "туалет включено", "включен свет в туалете", "включен в туалете"
            ],
            "17_Свет_в_туалете_выклю.wav": [
                "свет в туалете выключен сэр", "свет в туалете выключен", "в туалете выключен сэр", "в туалете выключен",
                "в туалете выключено", "туалет выключен", "туалет выключено", "выключен свет в туалете", "выключен в туалете"
            ],
            "18_Свет_на_кухне_включе.wav": [
                "свет на кухне включен сэр", "свет на кухне включен", "на кухне включен сэр", "на кухне включен",
                "на кухне включено", "кухне включено", "кухня включена", "включен свет на кухне", "включен на кухне",
                "включено на кухне", "реле на кухне включено", "реле на кухне включено сэр", "реле кухня включено"
            ],
            "19_Свет_на_кухне_выключ.wav": [
                "свет на кухне выключен сэр", "свет на кухне выключен", "на кухне выключен сэр", "на кухне выключен",
                "на кухне выключено", "кухне выключено", "кухня выключена", "выключен свет на кухне", "выключен на кухне",
                "выключено на кухне", "реле на кухне выключено", "реле на кухне выключено сэр", "реле кухня выключено"
            ],
            "20_Минуту_Сэр_уточняю_информацию.wav": [
                "минуту сэр уточняю информацию", "минуту сэр", "минутку сэр", "уточняю информацию сэр", "уточняю информацию", "минуту сэр уточняю информацию сэр"
            ],
            "21_Свет_во_всех_комнатах_включен.wav": [
                "свет во всех комнатах включен сэр", "свет во всех комнатах включен",
                "свет везде включен сэр", "свет везде включен",
                "весь свет включен сэр", "весь свет включен",
                "все включено сэр", "все включено",
                "свет во всех комнатах включено", "свет везде включено",
                "включен свет во всех комнатах", "включен весь свет", "включен свет везде"
            ],
            "22_Свет_во_всех_комнатах_выключен.wav": [
                "свет во всех комнатах выключен сэр", "свет во всех комнатах выключен",
                "свет везде выключен сэр", "свет везде выключен",
                "весь свет выключен сэр", "весь свет выключен",
                "все выключено сэр", "все выключено",
                "свет во всех комнатах выключено", "свет везде выключено",
                "выключен свет во всех комнатах", "выключен весь свет", "выключен свет везде"
            ],
            "23_Свет_в_гостиной_включен.wav": [
                "свет в гостиной включен сэр", "свет в гостиной включен", "в гостиной включен сэр", "в гостиной включен",
                "в гостиной включено", "гостиная включена", "гостиная включено",
                "реле в гостиной включено", "реле гостиная включено", "реле гостиной включено",
                "включен свет в гостиной", "включен в гостиной", "включено в гостиной"
            ],
            "24_Свет_в_гостиной_выключен.wav": [
                "свет в гостиной выключен сэр", "свет в гостиной выключен", "в гостиной выключен сэр", "в гостиной выключен",
                "в гостиной выключено", "гостиная выключена", "гостиная выключено",
                "реле в гостиной выключено", "реле гостиная выключено", "реле гостиной выключено",
                "выключен свет в гостиной", "выключен в гостиной", "выключено в гостиной"
            ],
            "25_vyklyuchil.wav": ["выключил", "хорошо выключил"],
            "26_ostanovil_muzyku.wav": ["остановил музыку", "хорошо тишина"],
            "27_vklyuchayu_dozhd.wav": ["включаю шум дождя", "хорошо ставлю дождь"],
            "29_postavil_na_pauzu.wav": ["поставил на паузу", "пауза"],
            "30_prodolzhaem.wav": ["продолжаем", "включил обратно"],
            "31_pereklyuchil_dalshe.wav": ["переключил дальше"],
            "32_zasek_1_min.wav": ["засёк одну минуту", "поставил на одну минуту"],
            "33_postavil_5_min.wav": ["поставил на пять минут", "засёк пять минут"],
            "34_postavil_10_min.wav": ["поставил на десять минут", "засёк десять минут"],
            "36_uvlazhnitel_on.wav": ["увлажнитель включён", "увлажнитель включен"],
            "37_uvlazhnitel_off.wav": ["увлажнитель выключен"],
            "38_televizor_on.wav": ["телевизор включён", "телевизор включен"],
            "39_televizor_off.wav": ["телевизор выключен"],
            "40_spokoynoy_nochi.wav": ["спокойной ночи дома всё выключено и закрыто", "спокойной ночи"],
            "41_seychas_shum_dozhdya.wav": ["сейчас играет шум дождя"],
            "43_nochnoy_off.wav": ["ночной режим выключил вернул обычный звук"],
            "44_kino_on.wav": ["включаю режим кино приглушаю свет и не буду отвлекать уведомлениями"],
            "45_kino_off.wav": ["режим кино отключил если что я на связи"],
            "46_sekundu.wav": ["секунду", "одну секунду", "секундочку"],
            "47_tak_seychas_posmotrim.wav": ["так сейчас посмотрим", "сейчас посмотрим", "так сейчас гляну", "сейчас гляну"],
            "48_hm_lyubopytno.wav": ["хм любопытно", "любопытно"],
            "49_dayte_ka_proverit.wav": ["дайте ка проверить", "сейчас проверю", "проверяю"],
            "50_ponyal_vas.wav": ["понял вас сэр", "понял вас"],
            "51_interesny_vopros.wav": ["интересный вопрос"],
            "52_khorosho_ser.wav": ["хорошо сэр", "хорошо"],
            "53_aga_seychas.wav": ["ага сейчас гляну", "ага сейчас"],
            "54_vot_chto_nashlos.wav": ["вот что нашлось", "вот что удалось найти"],
            "55_minutu_proveryayu.wav": ["минуту проверяю", "минутку проверяю"],
            "56_da_slushayu.wav": ["да слушаю"],
            "57_slushayu_vas.wav": ["слушаю вас"],
            "58_seychas_razberemsya.wav": ["сейчас разберемся", "сейчас разберусь"],
            "59_chto_zh_davayte.wav": ["что ж давайте посмотрим", "давайте посмотрим"],
            "60_hmm_khoroshiy_vopros.wav": ["хм хороший вопрос", "хороший вопрос"],
            "61_v_obshchem_tak.wav": ["в общем дело такое", "дело такое"],
            "62_kstaty_lyubopytno.wav": ["кстати любопытная штука", "любопытная штука"],
            "63_chestno_govorya.wav": ["честно говоря"],
            "64_nu_smotrite.wav": ["ну смотрите"],
            "65_tak_ya_uzhe_smotryu.wav": ["так я уже смотрю", "я уже смотрю"],
            "66_odnu_minutku.wav": ["одну минутку", "минутку"],
            "67_ne_budu_tyanut.wav": ["не буду тянуть"],
            "68_na_samom_dele.wav": ["на самом деле все просто"],
            "69_esli_korotko.wav": ["если коротко"],
            "70_otlichnyy_vopros.wav": ["отличный вопрос"],
            "71_proveril_vot_chto.wav": ["проверил вот что есть"],
        }

        if VOICEPACK_DIR.exists():
            for filename, phrases in voicepack_map.items():
                p = VOICEPACK_DIR / filename
                if p.exists():
                    all_keys = []
                    for phrase in phrases:
                        norm = normalize_text(phrase)
                        all_keys.append(norm)
                        all_keys.append(hashlib.md5(norm.encode()).hexdigest())
                        all_keys.append(hashlib.md5(f"{norm}_v6".encode()).hexdigest())
                        all_keys.append(hashlib.md5(f"{norm}, сэр.".encode()).hexdigest())
                    self.load_wav(p, all_keys)
                    logger.info(f"Loaded {filename} for {len(all_keys)} keys")

        logger.info(f"Loaded {len(self.audio_db)} audio keys into VoiceRegistry")

    def get_audio(self, text: str):
        norm = normalize_text(text)
        if norm in self.audio_db:
            return self.audio_db[norm]
        h_v6 = hashlib.md5(f"{norm}_v6".encode()).hexdigest()
        if h_v6 in self.audio_db:
            return self.audio_db[h_v6]
        h = hashlib.md5(norm.encode()).hexdigest()
        if h in self.audio_db:
            return self.audio_db[h]

        # Check variant with / without trailing 'сэр'
        if norm.endswith(" сэр"):
            no_sir = norm[:-4].strip()
            if no_sir in self.audio_db:
                return self.audio_db[no_sir]
        else:
            with_sir = f"{norm} сэр"
            if with_sir in self.audio_db:
                return self.audio_db[with_sir]

        # Check studio-processed cache on disk
        cache_file = CACHE_DIR / f"{h_v6}.wav"
        if cache_file.exists():
            self.load_wav(cache_file, [norm, h_v6])
            if norm in self.audio_db:
                return self.audio_db[norm]

        return None

registry = VoiceRegistry()

_OPENING_FILLER_PHRASES = sorted(
    [
        "минуту сэр уточняю информацию",
        "минуту проверяю",
        "минутку проверяю",
        "так сейчас посмотрим",
        "сейчас посмотрим",
        "так сейчас гляну",
        "ага сейчас гляну",
        "дайте ка проверить",
        "сейчас проверю",
        "хм любопытно",
        "хм интересно",
        "интересный вопрос",
        "понял вас сэр",
        "понял вас",
        "если коротко",
        "признаться",
        "скажу так",
        "знаете",
        "угу понял",
        "угу слушаю",
        "угу на связи",
        "да слушаю",
        "я здесь говорите",
        "слушаю вас",
        "одну секунду",
        "секундочку",
        "секунду",
        "хорошо сэр",
        "вот что нашлось",
        "вот что удалось найти",
        "доброе утро сэр",
        "доброе утро",
        "добрый день сэр",
        "добрый вечер сэр",
        "на самом деле все просто",
        "что ж давайте посмотрим",
        "кстати любопытная штука",
        "проверил вот что есть",
        "в общем дело такое",
        "сейчас разберемся",
        "сейчас разберусь",
        "давайте посмотрим",
        "хм хороший вопрос",
        "так я уже смотрю",
        "любопытная штука",
        "отличный вопрос",
        "хороший вопрос",
        "честно говоря",
        "не буду тянуть",
        "я уже смотрю",
        "одну минутку",
        "дело такое",
        "ну смотрите",
        "минутку",
    ],
    key=len,
    reverse=True,
)


def _match_opening_filler(raw_text: str):
    """If raw_text starts with a pre-rendered Baranov opening filler, return (audio_entry, remainder)."""
    clean_raw, _ = _select_prosody_profile(raw_text)
    if not clean_raw:
        return None
    # Allow matching the first short clause (up to first strong break) or known phrase prefix
    norm_full = normalize_text(clean_raw)
    for key in _OPENING_FILLER_PHRASES:
        if norm_full == key:
            entry = registry.get_audio(key)
            if entry is not None:
                return entry, ""
        elif norm_full.startswith(key + " "):
            entry = registry.get_audio(key)
            if entry is None:
                continue
            words_n = len(key.split())
            # Strip the matching N leading words + trailing punctuation from clean_raw
            word_pat = r"^\s*" + r"\W+".join([r"[\wёЁ-]+"] * words_n) + r"[\s.,!?\u2026—–:-]*"
            rem = re.sub(word_pat, "", clean_raw, count=1).strip()
            if rem:
                return entry, rem
    return None


async def _wyoming_tts_raw(
    host: str,
    port: int,
    text: str,
    voice_name: str,
    speaker: str | None = None,
) -> tuple[bytearray, int, int, int]:
    client = AsyncClient.from_uri(f"tcp://{host}:{port}")
    await client.connect()
    await client.write_event(Synthesize(text=text, voice=SynthesizeVoice(name=voice_name, speaker=speaker)).event())
    sr, width, channels = 22050, 2, 1
    all_pcm = bytearray()
    while True:
        resp_event = await asyncio.wait_for(client.read_event(), timeout=20.0)
        if resp_event is None:
            break
        if AudioStart.is_type(resp_event.type):
            st = AudioStart.from_event(resp_event)
            sr, width, channels = st.rate, st.width, st.channels
            continue
        if AudioChunk.is_type(resp_event.type):
            all_pcm.extend(AudioChunk.from_event(resp_event).audio)
            continue
        if AudioStop.is_type(resp_event.type) or resp_event.type == "synthesize-stopped":
            break
    await client.disconnect()
    return all_pcm, sr, channels, width


async def synthesize_piper(text: str, prosody_speaker: str | None = None) -> tuple[bytes, int, int, int]:
    """Synthesize Russian/mixed text cleanly via Baranov Piper with per-utterance prosody."""
    try:
        prepared = _prepare_piper_text(text)
        stressed_text = put_acute_stress(prepared)
        return await _wyoming_tts_raw(
            PIPER_HOST,
            PIPER_PORT,
            stressed_text,
            "ru_RU-baranov-medium",
            speaker=prosody_speaker,
        )
    except Exception as e:
        logger.error(f"Piper error: {e}")
        return bytearray(), 22050, 1, 2


def _shape_piper_pcm(raw_pcm: bytes, sr: int, prof: dict) -> np.ndarray:
    arr = np.frombuffer(raw_pcm, dtype=np.int16).copy()
    arr = compress_pauses(arr, sr, target_sil_ms=int(prof.get("target_sil_ms", 230)))
    arr = apply_studio_jarvis_dsp(
        arr,
        sr,
        is_piper=True,
        gain_mult=float(prof.get("gain_mult", 1.0)),
        warm_lpf=bool(prof.get("warm_lpf", False)),
    )
    arr = _apply_intonation_contour(arr, sr, float(prof.get("tail_st", 0.0)))
    return arr

class JarvisGatewayHandler(AsyncEventHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.is_streaming = False
        self.stream_start_sent = False
        self.stream_sr = 24000
        self.stream_channels = 1
        self.stream_width = 2
        self.text_buffer = ""
        self.filler_streamed = False
        self.current_mood_tag = ""
        self.stream_queue: asyncio.Queue[str | None] | None = None
        self.stream_worker: asyncio.Task | None = None
        self.stream_write_lock = asyncio.Lock()

    async def _emit_piper_segment(self, text_piece: str, add_lead_pause: bool = False) -> None:
        m_tag = _PROSODY_TAG_RE.match(text_piece or "")
        if m_tag:
            self.current_mood_tag = m_tag.group(1).lower()
        elif self.current_mood_tag and text_piece.strip():
            text_piece = f"[{self.current_mood_tag}] {text_piece}"
        clean_piece, prof = _select_prosody_profile(text_piece)
        if not clean_piece:
            return
        rem_pcm, rem_sr, _, _ = await synthesize_piper(clean_piece, prosody_speaker=prof["speaker"])
        if len(rem_pcm) == 0:
            return
        arr_rem = _shape_piper_pcm(rem_pcm, rem_sr, prof)
        if rem_sr != self.stream_sr:
            g = int(np.gcd(rem_sr, self.stream_sr))
            arr_rem = np.clip(
                scipy.signal.resample_poly(arr_rem.astype(np.float32), self.stream_sr // g, rem_sr // g),
                -32767,
                32767,
            ).astype(np.int16)

        audio_bytes = arr_rem.tobytes()
        if add_lead_pause:
            audio_bytes = make_silence(0.090, self.stream_sr, self.stream_channels, self.stream_width) + audio_bytes

        async with self.stream_write_lock:
            if not self.stream_start_sent:
                audio_bytes = make_silence(0.18, self.stream_sr, self.stream_channels, self.stream_width) + audio_bytes
                await self.write_event(
                    AudioStart(rate=self.stream_sr, width=self.stream_width, channels=self.stream_channels, timestamp=None).event()
                )
                self.stream_start_sent = True
            for offset in range(0, len(audio_bytes), 4096):
                await self.write_event(
                    AudioChunk(
                        rate=self.stream_sr,
                        width=self.stream_width,
                        channels=self.stream_channels,
                        audio=audio_bytes[offset : offset + 4096],
                        timestamp=None,
                    ).event()
                )

    async def _run_stream_worker(self) -> None:
        assert self.stream_queue is not None
        first_seg = True
        while True:
            item = await self.stream_queue.get()
            if item is None:
                break
            try:
                await self._emit_piper_segment(item, add_lead_pause=first_seg and self.filler_streamed)
                first_seg = False
            except Exception as e:
                logger.warning(f"Stream segment synth error: {e}")

    def _pop_ready_sentences(self) -> list[str]:
        """Extract completed sentences from text_buffer for immediate low-latency synthesis."""
        ready: list[str] = []
        while True:
            m = re.match(r"^\s*(.+?[.!?]+(?:\s+|$))(.*)$", self.text_buffer, flags=re.S)
            if not m:
                break
            if "[" in m.group(1) and "]" not in m.group(1):
                break
            cand = m.group(1).strip()
            rest = m.group(2)
            # Do not split tiny abbreviations like "т.е." or numbered list prefix "1." alone
            if len(cand) < 16 or re.search(r"(?:т\.д|т\.п|т\.е|и\.т\.д|\b[А-ЯЁA-Z0-9]{1,2})\.$", cand):
                if not rest.strip():
                    break
                m2 = re.match(r"^\s*(.+?[.!?]+(?:\s+|$))(.*)$", rest, flags=re.S)
                if not m2:
                    break
                cand = f"{cand} {m2.group(1).strip()}".strip()
                rest = m2.group(2)
            ready.append(cand)
            self.text_buffer = rest
        return ready

    async def stream_audio_bytes(self, pcm_bytes: bytes, sr: int, channels: int, width: int):
        await self.write_event(
            AudioStart(rate=sr, width=width, channels=channels, timestamp=None).event()
        )
        chunk_size = 4096
        for offset in range(0, len(pcm_bytes), chunk_size):
            chunk = pcm_bytes[offset : offset + chunk_size]
            await self.write_event(
                AudioChunk(rate=sr, width=width, channels=channels, audio=chunk, timestamp=None).event()
            )
        await self.write_event(AudioStop(timestamp=None).event())
        await self.write_event(SynthesizeStopped().event())

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            wyoming_info = Info(
                tts=[
                    TtsProgram(
                        name="f5-tts-jarvis",
                        description="Джарвис (Вячеслав Баранов) + Piper Gateway",
                        attribution=Attribution(name="Вячеслав Баранов / Home Assistant", url=""),
                        installed=True,
                        version="2.2.0",
                        voices=[
                            TtsVoice(
                                name="jarvis",
                                attribution=Attribution(name="Вячеслав Баранов", url=""),
                                installed=True,
                                description="Джарвис (Вячеслав Баранов - Iron Man)",
                                version="1.0.0",
                                languages=["ru", "ru_RU"],
                            ),
                            TtsVoice(
                                name="ru_RU-dmitri-medium",
                                attribution=Attribution(name="Piper", url=""),
                                installed=True,
                                description="Dmitri (Piper)",
                                version="1.0.0",
                                languages=["ru", "ru_RU"],
                            ),
                        ],
                        supports_synthesize_streaming=True,
                    )
                ]
            )
            await self.write_event(wyoming_info.event())
            logger.info("Responded to Describe event (supports_synthesize_streaming=True)")
            return True

        if SynthesizeStart.is_type(event.type):
            stream_start = SynthesizeStart.from_event(event)
            self.is_streaming = True
            self.stream_start_sent = False
            self.stream_sr = 24000
            self.stream_channels = 1
            self.stream_width = 2
            self.text_buffer = ""
            self.filler_streamed = False
            self.current_mood_tag = ""
            self.stream_queue = asyncio.Queue()
            self.stream_worker = asyncio.create_task(self._run_stream_worker())
            logger.info(f"SynthesizeStart: voice={stream_start.voice}")
            return True

        if SynthesizeChunk.is_type(event.type):
            stream_chunk = SynthesizeChunk.from_event(event)
            chunk_text = stream_chunk.text
            norm_chunk = normalize_text(chunk_text)
            logger.info(f"SynthesizeChunk: '{chunk_text}' (norm: '{norm_chunk}')")

            # Strip/save leading mood tag before filler match so "[dry] Хм, любопытно…" hits F5 filler
            combined_head = chunk_text
            m_lead_tag = _PROSODY_TAG_RE.match(combined_head)
            if m_lead_tag:
                self.current_mood_tag = m_lead_tag.group(1).lower()
                combined_head = combined_head[m_lead_tag.end():]
            # Check if opening chunk matches a pre-rendered Baranov filler phrase
            if not self.filler_streamed:
                filler_hit = _match_opening_filler(combined_head)
                if filler_hit is not None:
                    chunk_text = combined_head
                if filler_hit is not None:
                    (filler_pcm, sr, channels, width), rem_in_chunk = filler_hit
                    self.stream_sr = sr
                    self.stream_channels = channels
                    self.stream_width = width

                    async with self.stream_write_lock:
                        if not self.stream_start_sent:
                            await self.write_event(AudioStart(rate=sr, width=width, channels=channels, timestamp=None).event())
                            self.stream_start_sent = True

                        chunk_size = 4096
                        for offset in range(0, len(filler_pcm), chunk_size):
                            chunk = filler_pcm[offset : offset + chunk_size]
                            await self.write_event(AudioChunk(rate=sr, width=width, channels=channels, audio=chunk, timestamp=None).event())

                    self.filler_streamed = True
                    logger.info(f"[STREAM FILLER HIT] Streamed Baranov filler in 0ms ({len(filler_pcm)} bytes)")
                    if not rem_in_chunk:
                        return True
                    chunk_text = rem_in_chunk

            # Accumulate tokens and queue completed sentences immediately
            self.text_buffer += chunk_text
            if self.stream_queue is not None:
                for sent in self._pop_ready_sentences():
                    cleaned_sent = re.sub(r'^(минуту|минутку)[,\s]+(сэр)[,\s]+(уточняю информацию)[.!\s,]*', '', sent, flags=re.IGNORECASE).strip()
                    if cleaned_sent.lower().startswith("минуту"):
                        cleaned_sent = re.sub(r'^минуту.*?информацию[.!\s,]*', '', cleaned_sent, flags=re.IGNORECASE).strip()
                    if cleaned_sent:
                        logger.info(f"[STREAM SENTENCE QUEUED] '{cleaned_sent}'")
                        self.stream_queue.put_nowait(cleaned_sent)
            return True

        if SynthesizeStop.is_type(event.type):
            logger.info(f"SynthesizeStop received. Tail buffer: '{self.text_buffer}'")
            raw_remainder = self.text_buffer.strip()
            self.text_buffer = ""
            remainder = re.sub(r'^(минуту|минутку)[,\s]+(сэр)[,\s]+(уточняю информацию)[.!\s,]*', '', raw_remainder, flags=re.IGNORECASE).strip()
            if remainder.lower().startswith("минуту"):
                remainder = re.sub(r'^минуту.*?информацию[.!\s,]*', '', remainder, flags=re.IGNORECASE).strip()

            if self.stream_queue is not None:
                if remainder:
                    self.stream_queue.put_nowait(remainder)
                self.stream_queue.put_nowait(None)
                if self.stream_worker is not None:
                    await self.stream_worker
            elif remainder:
                await self._emit_piper_segment(remainder, add_lead_pause=self.filler_streamed)

            if self.stream_start_sent:
                await self.write_event(AudioStop(timestamp=None).event())
            await self.write_event(SynthesizeStopped().event())
            logger.info("Stream session closed successfully")
            self.is_streaming = False
            self.stream_queue = None
            self.stream_worker = None
            return True

        if Synthesize.is_type(event.type):
            if self.is_streaming:
                logger.debug("Ignoring backward-compatibility Synthesize event during active stream")
                return True

            synthesize = Synthesize.from_event(event)
            text = synthesize.text.strip()
            logger.info(f"Synthesize non-stream request: '{text}'")

            # 1. Exact match in VoiceRegistry (smart home commands + F5-TTS prerendered phrases)
            clean_text, prof = _select_prosody_profile(text)
            audio_entry = registry.get_audio(clean_text or text)
            if audio_entry is not None:
                pcm_bytes, sr, channels, width = audio_entry
                logger.info(f"[JARVIS HIT] Streaming Baranov voice for '{clean_text}' ({len(pcm_bytes)} bytes)")
                await self.stream_audio_bytes(pcm_bytes, sr, channels, width)
                return True

            # 2. Compound match: any pre-rendered Baranov opening filler + prosody Piper details
            norm_text = normalize_text(clean_text or text)
            filler_hit = _match_opening_filler(text)
            if filler_hit is not None:
                (filler_pcm, filler_sr, filler_ch, filler_w), remainder = filler_hit
                logger.info(f"[COMPOUND HIT] Baranov filler + remainder ({prof['tag']}): '{remainder}'")

                if remainder:
                    rem_clean, rem_prof = _select_prosody_profile(remainder)
                    rem_pcm, rem_sr, _, _ = await synthesize_piper(rem_clean, prosody_speaker=rem_prof["speaker"])
                    if len(rem_pcm) > 0:
                        arr_rem = _shape_piper_pcm(rem_pcm, rem_sr, rem_prof)
                        if rem_sr != filler_sr:
                            g = int(np.gcd(rem_sr, filler_sr))
                            arr_rem = np.clip(
                                scipy.signal.resample_poly(arr_rem.astype(np.float32), filler_sr // g, rem_sr // g),
                                -32767,
                                32767,
                            ).astype(np.int16)

                        pause = make_silence(0.090, filler_sr, filler_ch, filler_w)
                        full_audio = filler_pcm + pause + arr_rem.tobytes()
                    else:
                        full_audio = filler_pcm
                else:
                    full_audio = filler_pcm

                await self.stream_audio_bytes(full_audio, filler_sr, filler_ch, filler_w)
                logger.info(f"[COMPOUND DONE] Streamed {len(full_audio)} bytes")
                return True

            # 2b. Multi-mood non-stream split when reply shifts tags mid-answer ("[dry] ... [curious] ...")
            if len(_ANY_PROSODY_TAG_RE.findall(text)) >= 2 and not filler_hit:
                parts_tag = re.split(r"(?=\[(?:warm|dry|soft|urgent|curious|cheerful)\])", text, flags=re.IGNORECASE)
                parts_tag = [x.strip() for x in parts_tag if x.strip()]
                if len(parts_tag) >= 2:
                    logger.info(f"[MULTI-MOOD] Splitting {len(parts_tag)} segments")
                    segs = []
                    out_sr = 22050
                    for seg_txt in parts_tag:
                        sc, sp = _select_prosody_profile(seg_txt)
                        if not sc:
                            continue
                        spcm, ssr, _, _ = await synthesize_piper(sc, prosody_speaker=sp["speaker"])
                        if len(spcm) > 0:
                            out_sr = ssr
                            segs.append(_shape_piper_pcm(spcm, ssr, sp).tobytes())
                    if segs:
                        gap = make_silence(0.095, out_sr, 1, 2)
                        joined = make_silence(0.20, out_sr, 1, 2) + gap.join(segs) + make_silence(0.14, out_sr, 1, 2)
                        await self.stream_audio_bytes(joined, out_sr, 1, 2)
                        return True

            # 3. Tuned Baranov Piper with immediate sentence-by-sentence streaming emit (cuts TTFB 2-3x!)
            logger.info(f"[PIPER PROSODY:{prof['tag']}] '{clean_text}' synthesizing...")
            _t_tts0 = time.monotonic()
            _raw_sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", clean_text) if s.strip()]
            _sents: list[str] = []
            for _rs in (_raw_sents or [clean_text]):
                if len(_rs) > 85:
                    _clauses = [c.strip() for c in re.split(r"(?:;\s+|\s+[—–]\s+)", _rs) if c.strip()]
                    if len(_clauses) > 1:
                        _buf = ""
                        for _cl in _clauses:
                            if not _buf:
                                _buf = _cl
                            elif len(_buf) < 24 or len(_cl) < 20:
                                _buf = f"{_buf}, {_cl}"
                            else:
                                _sents.append(_buf)
                                _buf = _cl
                        if _buf:
                            _sents.append(_buf)
                        continue
                if len(_rs) > 95 and ", " in _rs:
                    _cp = [c.strip() for c in _rs.split(", ") if c.strip()]
                    _cb = ""
                    for _ci in _cp:
                        if not _cb:
                            _cb = _ci
                        elif len(_cb) < 32:
                            _cb = f"{_cb}, {_ci}"
                        else:
                            _sents.append(_cb + ",")
                            _cb = _ci
                    if _cb:
                        _sents.append(_cb)
                    continue
                _sents.append(_rs)
            # Second pass: split any still-long clause (>95 chars) on commas so TTFB stays ~350-550ms
            _final_sents: list[str] = []
            for _fs in _sents:
                if len(_fs) > 95 and ", " in _fs:
                    _cp = [c.strip() for c in _fs.split(", ") if c.strip()]
                    _cb = ""
                    for _ci in _cp:
                        if not _cb:
                            _cb = _ci
                        elif len(_cb) < 34:
                            _cb = f"{_cb}, {_ci}"
                        else:
                            _final_sents.append(_cb + ",")
                            _cb = _ci
                    if _cb:
                        _final_sents.append(_cb)
                else:
                    _final_sents.append(_fs)
            _sents = _final_sents
            if not _sents or len(clean_text) < 75:
                _sents = [clean_text]

            _started = False
            _first_ms = -1
            _total_bytes = 0
            _body_parts: list[bytes] = []
            piper_sr, piper_channels, piper_width = 22050, 1, 2
            for _si, _sent in enumerate(_sents):
                _spcm, _ssr, _sch, _sw = await synthesize_piper(_sent, prosody_speaker=prof["speaker"])
                if len(_spcm) == 0:
                    continue
                piper_sr, piper_channels, piper_width = _ssr, _sch, _sw
                _sarr = _shape_piper_pcm(_spcm, _ssr, prof)
                _sb = _sarr.tobytes()
                _body_parts.append(_sb)
                _out_chunk = _sb
                if not _started:
                    await self.write_event(AudioStart(rate=_ssr, width=_sw, channels=_sch, timestamp=None).event())
                    _out_chunk = make_silence(0.16, _ssr, _sch, _sw) + _out_chunk
                    _started = True
                    _first_ms = int((time.monotonic() - _t_tts0) * 1000)
                if _si < len(_sents) - 1:
                    _gap_s = 0.42 if _sent.endswith(("…", "...")) else (0.36 if _sent.endswith(("?", "!")) else (0.30 if _sent.endswith(".") else 0.21))
                    _gb = make_silence(_gap_s, _ssr, _sch, _sw)
                    _body_parts.append(_gb)
                    _out_chunk = _out_chunk + _gb
                else:
                    _out_chunk = _out_chunk + make_silence(0.14, _ssr, _sch, _sw)
                for _off in range(0, len(_out_chunk), 4096):
                    await self.write_event(
                        AudioChunk(rate=_ssr, width=_sw, channels=_sch, audio=_out_chunk[_off : _off + 4096], timestamp=None).event()
                    )
                _total_bytes += len(_out_chunk)

            if _started:
                await self.write_event(AudioStop(timestamp=None).event())
                _joined = b"".join(_body_parts)
                if len(norm_text) <= 220 and prof["tag"] not in ("soft",) and not prof.get("warm_lpf"):
                    h_v6 = hashlib.md5(f"{norm_text}_v6".encode()).hexdigest()
                    save_pcm_to_wav(CACHE_DIR / f"{h_v6}.wav", _joined, piper_sr, piper_channels, piper_width)
                    _full_c = make_silence(0.16, piper_sr, piper_channels, piper_width) + _joined + make_silence(0.14, piper_sr, piper_channels, piper_width)
                    registry.audio_db[norm_text] = (_full_c, piper_sr, piper_channels, piper_width)
                    if not hasattr(registry, "runtime_keys"):
                        registry.runtime_keys = set()
                    registry.runtime_keys.add(norm_text)
                logger.info(
                    f"[PIPER PROSODY DONE:{prof['tag']}] TTFB={_first_ms}ms total={int((time.monotonic()-_t_tts0)*1000)}ms "
                    f"sents={len(_sents)} bytes={_total_bytes} for '{clean_text}'"
                )
            return True

        return True


def _purge_runtime_cache() -> None:
    """Invalidate cached Piper TTS outputs when custom pronunciation dictionary changes."""
    for k in getattr(registry, "runtime_keys", set()):
        registry.audio_db.pop(k, None)
    _STRESS_CACHE.clear()
    if hasattr(registry, "runtime_keys"):
        registry.runtime_keys.clear()
    for wav_p in CACHE_DIR.glob("*.wav"):
        try:
            wav_p.unlink()
        except Exception:
            pass


_PRERENDER_QUEUE: asyncio.Queue[dict] | None = None
_PRERENDER_WORKER_PATH = Path("/app/f5_prerender_worker.py")


async def _prerender_loop() -> None:
    """Run local F5-TTS Baranov pre-render jobs in an isolated worker that exits when idle."""
    global _PRERENDER_QUEUE
    assert _PRERENDER_QUEUE is not None
    proc: asyncio.subprocess.Process | None = None

    async def _close_proc() -> None:
        nonlocal proc
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.is_closing():
                proc.stdin.write(b"__EXIT__\n")
                await proc.stdin.drain()
                proc.stdin.close()
            await asyncio.wait_for(proc.wait(), timeout=6.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        proc = None
        logger.info("F5-TTS background prerender worker exited (RAM freed)")

    while True:
        try:
            timeout = 25.0 if proc is not None else None
            job = await asyncio.wait_for(_PRERENDER_QUEUE.get(), timeout=timeout)
        except asyncio.TimeoutError:
            await _close_proc()
            continue

        text = str(job.get("text") or "").strip()
        if not text:
            continue
        clean_t, _ = _select_prosody_profile(text)
        norm = normalize_text(clean_t)
        if not norm or registry.get_audio(clean_t) is not None:
            continue
        if not _PRERENDER_WORKER_PATH.exists():
            logger.warning("f5_prerender_worker.py missing; skipping F5 prerender")
            continue

        try:
            if proc is None or proc.returncode is not None:
                logger.info("Starting on-demand F5-TTS background worker...")
                proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    str(_PRERENDER_WORKER_PATH),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                ready_ok = False
                for _ in range(25):
                    ready_line = await asyncio.wait_for(proc.stdout.readline(), timeout=60.0)
                    if not ready_line:
                        break
                    if b'"ready": true' in ready_line or b'"ready":true' in ready_line:
                        ready_ok = True
                        break
                if not ready_ok:
                    logger.warning("F5 worker failed startup: %s", ready_line)
                    await _close_proc()
                    continue

            h_v6 = hashlib.md5(f"{norm}_v6".encode()).hexdigest()
            raw_wav = CACHE_DIR / f"_f5raw_{h_v6}.wav"
            req_line = json.dumps({"text": clean_t, "out_wav": str(raw_wav)}, ensure_ascii=False) + "\n"
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(req_line.encode("utf-8"))
            await proc.stdin.drain()
            resp_line = await asyncio.wait_for(proc.stdout.readline(), timeout=75.0)
            res = json.loads(resp_line.decode("utf-8", errors="ignore") or "{}")
            if res.get("ok") and raw_wav.exists():
                registry.load_wav(raw_wav, [norm, h_v6])
                entry = registry.audio_db.get(norm)
                if entry is not None:
                    save_pcm_to_wav(CACHE_DIR / f"{h_v6}.wav", entry[0], entry[1], entry[2], entry[3])
                try:
                    raw_wav.unlink()
                except Exception:
                    pass
                logger.info(f"[F5 PRERENDER DONE] '{clean_t[:50]}' in {res.get('sec')}s")
            else:
                logger.warning("F5 prerender job failed: %s", res)
        except Exception as e:
            logger.warning(f"F5 prerender worker error: {e}")
            await _close_proc()


async def _handle_http_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        head_text = raw_head.decode("utf-8", errors="ignore")
        lines = head_text.split("\r\n")
        req_line = lines[0].split(" ")
        method = req_line[0].upper() if len(req_line) >= 1 else "GET"
        path = req_line[1] if len(req_line) >= 2 else "/"
        headers = {}
        for ln in lines[1:]:
            if ":" in ln:
                hk, hv = ln.split(":", 1)
                headers[hk.strip().lower()] = hv.strip()
        content_len = int(headers.get("content-length", "0") or "0")
        body = b""
        if content_len > 0:
            body = await asyncio.wait_for(reader.readexactly(min(content_len, 65536)), timeout=5.0)

        status = "200 OK"
        resp_obj: dict = {"ok": True}
        if method == "GET" and path.startswith("/pronunciations"):
            resp_obj = {"items": _CUSTOM_PRON}
        elif method == "POST" and path == "/pronunciations":
            payload = json.loads(body.decode("utf-8") or "{}")
            w = str(payload.get("word", "")).strip().lower()
            p = str(payload.get("pronunciation", "")).strip()
            if not w or not p:
                status = "400 Bad Request"
                resp_obj = {"ok": False, "error": "word_and_pronunciation_required"}
            else:
                _CUSTOM_PRON[w] = p
                _save_custom_pronunciations(_CUSTOM_PRON)
                _purge_runtime_cache()
                resp_obj = {"ok": True, "word": w, "pronunciation": p, "count": len(_CUSTOM_PRON)}
        elif method == "POST" and path == "/pronunciations/delete":
            payload = json.loads(body.decode("utf-8") or "{}")
            w = str(payload.get("word", "")).strip().lower()
            if w and w in _CUSTOM_PRON:
                del _CUSTOM_PRON[w]
                _save_custom_pronunciations(_CUSTOM_PRON)
                _purge_runtime_cache()
                resp_obj = {"ok": True, "deleted": w}
            else:
                resp_obj = {"ok": False, "deleted": None}
        elif method == "GET" and path == "/mood":
            resp_obj = {"ok": True, **_TTS_MOOD}
        elif method == "POST" and path == "/mood":
            payload = json.loads(body.decode("utf-8") or "{}")
            if "night_mode" in payload:
                _TTS_MOOD["night_mode"] = bool(payload["night_mode"])
            if "cinema_mode" in payload:
                _TTS_MOOD["cinema_mode"] = bool(payload["cinema_mode"])
            resp_obj = {"ok": True, **_TTS_MOOD}
        elif method == "POST" and path == "/prerender":
            payload = json.loads(body.decode("utf-8") or "{}")
            txt = str(payload.get("text") or "").strip()
            clean_t, _ = _select_prosody_profile(txt)
            if not clean_t or len(clean_t) > 500:
                status = "400 Bad Request"
                resp_obj = {"ok": False, "error": "invalid_text_length"}
            elif registry.get_audio(clean_t) is not None:
                resp_obj = {"ok": True, "cached": True, "text": clean_t}
            elif _PRERENDER_QUEUE is not None:
                try:
                    _PRERENDER_QUEUE.put_nowait({"text": clean_t})
                    resp_obj = {"ok": True, "queued": True, "qsize": _PRERENDER_QUEUE.qsize()}
                except asyncio.QueueFull:
                    resp_obj = {"ok": False, "error": "queue_full"}
            else:
                resp_obj = {"ok": False, "error": "worker_not_initialized"}
        else:
            status = "404 Not Found"
            resp_obj = {"ok": False, "error": "not_found"}

        out_bytes = json.dumps(resp_obj, ensure_ascii=False).encode("utf-8")
        hdr = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(out_bytes)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("utf-8")
        writer.write(hdr + out_bytes)
        await writer.drain()
    except Exception as e:
        logger.debug(f"HTTP API client error: {e}")
    finally:
        writer.close()


async def main():
    global _PRERENDER_QUEUE
    await asyncio.to_thread(_get_ruaccent)
    _PRERENDER_QUEUE = asyncio.Queue(maxsize=16)
    if os.environ.get('ENABLE_F5_PRERENDER', '0') == '1':
        asyncio.create_task(_prerender_loop())
    else:
        logger.info('F5 background prerender worker disabled (pure Piper Baranov mode)')
    http_srv = await asyncio.start_server(_handle_http_client, "0.0.0.0", API_PORT)
    server = AsyncServer.from_uri(f"tcp://0.0.0.0:{SERVER_PORT}")
    logger.info(
        f"Jarvis Voice Gateway listening on 0.0.0.0:{SERVER_PORT} "
        f"(Piper fallback on {PIPER_HOST}:{PIPER_PORT}, Pronunciation API on :{API_PORT})"
    )
    async with http_srv:
        await server.run(lambda *args, **kwargs: JarvisGatewayHandler(*args, **kwargs))

if __name__ == "__main__":
    asyncio.run(main())
