import asyncio
import hashlib
import io
import json
import logging
import os
import re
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
KOKORO_HOST = os.environ.get("KOKORO_HOST", "127.0.0.1")
KOKORO_PORT = int(os.environ.get("KOKORO_PORT", "10205"))
KOKORO_VOICE = os.environ.get("KOKORO_VOICE", "bm_george")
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


def put_acute_stress(text: str) -> str:
    """Apply RUAccent neural stress + ё restoration, then enforce explicit custom/safe overrides."""
    acc = _get_ruaccent()
    if acc is not None and re.search(r"[а-яА-ЯёЁ]", text):
        try:
            accented = acc.process_all(text)
            accented = re.sub(r"\+([аеиоуыэюяАЕИОУЫЭЮЯёЁ])", r"\1\u0301", accented)
            text = re.sub(r"([ёЁ])\u0301", r"\1", accented)
        except Exception as e:
            logger.warning(f"RUAccent process_all failed: {e}")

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

    return re.sub(r"[а-яА-ЯёЁ\u0301]+", _repl, text)

def normalize_text(text: str) -> str:
    t = text.lower().strip()
    t = t.replace("ё", "е")
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t

def make_silence(duration_sec: float, rate: int, channels: int, width: int) -> bytes:
    num_frames = int(rate * duration_sec)
    return b"\x00" * (num_frames * channels * width)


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


def apply_studio_jarvis_dsp(samples: np.ndarray, sr: int, is_piper: bool = True) -> np.ndarray:
    """Apply LTAS-matched studio Baranov EQ, de-esser, micro-ambience, and steady global loudness."""
    if len(samples) < 64:
        return samples
    x = samples.astype(np.float64) / 32768.0
    cache_key = (sr, is_piper)
    if cache_key not in _SOS_CACHE:
        if is_piper:
            hp = butter(2, 95.0, btype="highpass", fs=sr, output="sos")
            trim_mud = _peaking_biquad_sos(190.0, -1.9, 0.9, sr)
            debox = _peaking_biquad_sos(360.0, -0.6, 1.1, sr)
            denasal = _peaking_biquad_sos(1650.0, -2.8, 0.85, sr)
            deharsh = _peaking_biquad_sos(2850.0, -1.5, 1.1, sr)
            silk = _peaking_biquad_sos(4800.0, 0.3, 0.9, sr)
            air = _peaking_biquad_sos(6800.0, 1.4, 0.85, sr)
            _SOS_CACHE[cache_key] = np.vstack([hp, trim_mud, debox, denasal, deharsh, silk, air])
        else:
            hp = butter(2, 75.0, btype="highpass", fs=sr, output="sos")
            low_warm = _peaking_biquad_sos(155.0, 1.2, 1.0, sr)
            debox = _peaking_biquad_sos(360.0, -1.5, 1.1, sr)
            dehollow = _peaking_biquad_sos(820.0, -0.6, 1.3, sr)
            presence = _peaking_biquad_sos(2850.0, 1.0, 1.1, sr)
            air = _peaking_biquad_sos(7200.0, 0.8, 0.9, sr)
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
        gate = np.clip((env_g - 0.0025) / 0.0055, 0.18, 1.0)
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

    # Static global RMS normalization over active speech frames (keeps natural prosody steady)
    active = np.abs(y) > 0.015
    rms = float(np.sqrt(np.mean(y[active] ** 2))) if np.any(active) else float(np.sqrt(np.mean(y ** 2) + 1e-12))
    target_rms = 0.142 if is_piper else 0.145
    if rms > 0.005:
        gain = min(2.2, max(0.5, target_rms / rms))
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
            lead_b = make_silence(0.05, sr, channels, width)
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

async def _wyoming_tts_raw(host: str, port: int, text: str, voice_name: str) -> tuple[bytearray, int, int, int]:
    client = AsyncClient.from_uri(f"tcp://{host}:{port}")
    await client.connect()
    await client.write_event(Synthesize(text=text, voice=SynthesizeVoice(name=voice_name)).event())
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


_EN_SEGMENT_RE = re.compile(
    r'(?:[«"]([A-Za-z][A-Za-z0-9\s,\'’!?.-]{1,120})[»"]|\b([A-Za-z][A-Za-z0-9\'-]*(?:\s+[A-Za-z][A-Za-z0-9\'-]*)+)\b)'
)


async def synthesize_piper(text: str) -> tuple[bytes, int, int, int]:
    try:
        matches = list(_EN_SEGMENT_RE.finditer(text))
        if not matches:
            stressed_text = put_acute_stress(text)
            return await _wyoming_tts_raw(PIPER_HOST, PIPER_PORT, stressed_text, "ru_RU-baranov-medium")

        # Bilingual pipeline: Russian parts via Baranov Piper + English phrases via British Kokoro
        parts: list[tuple[str, str]] = []
        pos = 0
        for m in matches:
            if m.start() > pos:
                ru_piece = text[pos : m.start()].strip()
                if ru_piece:
                    parts.append(("ru", ru_piece))
            en_piece = (m.group(1) or m.group(2) or "").strip()
            if en_piece:
                parts.append(("en", en_piece))
            pos = m.end()
        if pos < len(text):
            tail = text[pos:].strip()
            if tail:
                parts.append(("ru", tail))

        target_sr = 22050
        stitched: list[np.ndarray] = []
        for idx, (lang_tag, piece) in enumerate(parts):
            if lang_tag == "ru":
                pcm, sr, _, _ = await _wyoming_tts_raw(PIPER_HOST, PIPER_PORT, put_acute_stress(piece), "ru_RU-baranov-medium")
            else:
                try:
                    pcm, sr, _, _ = await _wyoming_tts_raw(KOKORO_HOST, KOKORO_PORT, piece, KOKORO_VOICE)
                except Exception as ke:
                    logger.warning(f"Kokoro fallback to Piper for '{piece}': {ke}")
                    pcm, sr, _, _ = await _wyoming_tts_raw(PIPER_HOST, PIPER_PORT, piece, "ru_RU-baranov-medium")
            if not pcm:
                continue
            arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
            if sr != target_sr and len(arr) > 0:
                g = int(np.gcd(sr, target_sr))
                arr = scipy.signal.resample_poly(arr, target_sr // g, sr // g)
            if lang_tag == "en" and len(arr) > 0:
                # Match Kokoro RMS cleanly to Piper level
                pk = float(np.max(np.abs(arr))) or 1.0
                arr = arr * min(1.3, 14000.0 / pk)
            if idx > 0 and stitched:
                stitched.append(np.zeros(int(0.08 * target_sr), dtype=np.float32))
            stitched.append(arr)

        if not stitched:
            return bytearray(), target_sr, 1, 2
        merged = np.clip(np.concatenate(stitched), -32767, 32767).astype(np.int16)
        return bytearray(merged.tobytes()), target_sr, 1, 2
    except Exception as e:
        logger.error(f"Piper/Kokoro error: {e}")
        return bytearray(), 22050, 1, 2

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
        self.stream_queue: asyncio.Queue[str | None] | None = None
        self.stream_worker: asyncio.Task | None = None
        self.stream_write_lock = asyncio.Lock()

    async def _emit_piper_segment(self, text_piece: str, add_lead_pause: bool = False) -> None:
        rem_pcm, rem_sr, _, _ = await synthesize_piper(text_piece)
        if len(rem_pcm) == 0:
            return
        arr_rem = np.frombuffer(rem_pcm, dtype=np.int16).copy()
        arr_rem = compress_pauses(arr_rem, rem_sr)
        arr_rem = apply_studio_jarvis_dsp(arr_rem, rem_sr, is_piper=True)
        if rem_sr != self.stream_sr:
            g = int(np.gcd(rem_sr, self.stream_sr))
            arr_rem = np.clip(
                scipy.signal.resample_poly(arr_rem.astype(np.float32), self.stream_sr // g, rem_sr // g),
                -32767,
                32767,
            ).astype(np.int16)

        audio_bytes = arr_rem.tobytes()
        if add_lead_pause:
            audio_bytes = make_silence(0.06, self.stream_sr, self.stream_channels, self.stream_width) + audio_bytes

        async with self.stream_write_lock:
            if not self.stream_start_sent:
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
            self.stream_queue = asyncio.Queue()
            self.stream_worker = asyncio.create_task(self._run_stream_worker())
            logger.info(f"SynthesizeStart: voice={stream_start.voice}")
            return True

        if SynthesizeChunk.is_type(event.type):
            stream_chunk = SynthesizeChunk.from_event(event)
            chunk_text = stream_chunk.text
            norm_chunk = normalize_text(chunk_text)
            logger.info(f"SynthesizeChunk: '{chunk_text}' (norm: '{norm_chunk}')")

            # Check if this chunk is the Baranov filler phrase
            filler_key = "минуту сэр уточняю информацию"
            if not self.filler_streamed and (norm_chunk.startswith(filler_key) or ("минуту" in norm_chunk and "информац" in norm_chunk)):
                filler_entry = registry.get_audio(filler_key)
                if filler_entry is not None:
                    filler_pcm, sr, channels, width = filler_entry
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
                    return True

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

            # 1. Exact match in VoiceRegistry (e.g. smart home commands)
            audio_entry = registry.get_audio(text)
            if audio_entry is not None:
                pcm_bytes, sr, channels, width = audio_entry
                logger.info(f"[JARVIS HIT] Streaming Baranov voice for '{text}' ({len(pcm_bytes)} bytes)")
                await self.stream_audio_bytes(pcm_bytes, sr, channels, width)
                return True

            # 2. Compound match: Baranov filler + Piper details
            norm_text = normalize_text(text)
            filler_key = "минуту сэр уточняю информацию"
            if norm_text.startswith(filler_key):
                filler_entry = registry.get_audio(filler_key)
                if filler_entry is not None:
                    filler_pcm, filler_sr, filler_ch, filler_w = filler_entry
                    remainder = re.sub(r'^(минуту|минутку)[,\s]+(сэр)[,\s]+(уточняю информацию)[.!\s,]*', '', text, flags=re.IGNORECASE).strip()
                    logger.info(f"[COMPOUND HIT] Baranov filler + remainder: '{remainder}'")
                    
                    if remainder:
                        rem_pcm, rem_sr, rem_ch, rem_w = await synthesize_piper(remainder)
                        if len(rem_pcm) > 0:
                            arr_rem = np.frombuffer(rem_pcm, dtype=np.int16).copy()
                            arr_rem = compress_pauses(arr_rem, rem_sr)
                            arr_rem = apply_studio_jarvis_dsp(arr_rem, rem_sr, is_piper=True)
                            if rem_sr != filler_sr:
                                g = int(np.gcd(rem_sr, filler_sr))
                                arr_rem = np.clip(
                                    scipy.signal.resample_poly(arr_rem.astype(np.float32), filler_sr // g, rem_sr // g),
                                    -32767,
                                    32767,
                                ).astype(np.int16)

                            pause = make_silence(0.06, filler_sr, filler_ch, filler_w)
                            full_audio = filler_pcm + pause + arr_rem.tobytes()
                        else:
                            full_audio = filler_pcm
                    else:
                        full_audio = filler_pcm
                    
                    await self.stream_audio_bytes(full_audio, filler_sr, filler_ch, filler_w)
                    logger.info(f"[COMPOUND DONE] Streamed {len(full_audio)} bytes")
                    return True

            # 3. Tuned Baranov Piper + Studio DSP + disk cache fallback
            logger.info(f"[PIPER PROXY] '{text}' synthesizing via Piper (Baranov + Studio DSP)...")
            all_pcm, piper_sr, piper_channels, piper_width = await synthesize_piper(text)

            if len(all_pcm) > 0:
                arr = np.frombuffer(all_pcm, dtype=np.int16).copy()
                arr = compress_pauses(arr, piper_sr)
                arr = apply_studio_jarvis_dsp(arr, piper_sr, is_piper=True)
                fade_len = min(int(0.012 * piper_sr), len(arr) // 4)
                if fade_len > 0:
                    fade_in = (0.5 * (1.0 - np.cos(np.linspace(0, np.pi, fade_len)))).astype(np.float32)
                    fade_out = (0.5 * (1.0 + np.cos(np.linspace(0, np.pi, fade_len)))).astype(np.float32)
                    arr[:fade_len] = (arr[:fade_len].astype(np.float32) * fade_in).astype(np.int16)
                    arr[-fade_len:] = (arr[-fade_len:].astype(np.float32) * fade_out).astype(np.int16)

                lead_b = make_silence(0.08, piper_sr, piper_channels, piper_width)
                trail_b = make_silence(0.14, piper_sr, piper_channels, piper_width)
                full_audio = lead_b + arr.tobytes() + trail_b

                if len(norm_text) <= 220:
                    h_v6 = hashlib.md5(f"{norm_text}_v6".encode()).hexdigest()
                    save_pcm_to_wav(CACHE_DIR / f"{h_v6}.wav", arr.tobytes(), piper_sr, piper_channels, piper_width)
                    registry.audio_db[norm_text] = (full_audio, piper_sr, piper_channels, piper_width)
                    if not hasattr(registry, "runtime_keys"):
                        registry.runtime_keys = set()
                    registry.runtime_keys.add(norm_text)

                await self.stream_audio_bytes(full_audio, piper_sr, piper_channels, piper_width)
                logger.info(f"[PIPER PROXY DONE] Streamed {len(full_audio)} bytes for '{text}'")
            return True

        return True


def _purge_runtime_cache() -> None:
    """Invalidate cached Piper TTS outputs when custom pronunciation dictionary changes."""
    for k in getattr(registry, "runtime_keys", set()):
        registry.audio_db.pop(k, None)
    if hasattr(registry, "runtime_keys"):
        registry.runtime_keys.clear()
    for wav_p in CACHE_DIR.glob("*.wav"):
        try:
            wav_p.unlink()
        except Exception:
            pass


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
    await asyncio.to_thread(_get_ruaccent)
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
