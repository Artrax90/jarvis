"""Local semantic end-of-turn detector via pipecat-ai/smart-turn-v3 (INT8 ONNX on CPU)."""

import logging
import os
import threading
import time
from pathlib import Path

import numpy as np

_LOGGER = logging.getLogger("jarvis_brain.smart_turn")

DEFAULT_MODEL_PATH = os.environ.get(
    "SMART_TURN_MODEL_PATH",
    "/data/models/smart-turn-v3.2-cpu.onnx",
)


def _hz_to_mel_slaney(freq: float) -> float:
    min_log_hz = 1000.0
    min_log_mel = 15.0
    logstep = np.log(6.4) / 27.0
    if freq >= min_log_hz:
        return min_log_mel + np.log(freq / min_log_hz) / logstep
    return 3.0 * freq / 200.0


def _mel_to_hz_slaney(mel: np.ndarray) -> np.ndarray:
    min_log_hz = 1000.0
    min_log_mel = 15.0
    logstep = np.log(6.4) / 27.0
    return np.where(
        mel >= min_log_mel,
        min_log_hz * np.exp(logstep * (mel - min_log_mel)),
        200.0 * mel / 3.0,
    )


def _build_whisper_mel_filters(
    n_fft: int = 400,
    n_mels: int = 80,
    sample_rate: int = 16000,
    f_min: float = 0.0,
    f_max: float = 8000.0,
) -> np.ndarray:
    """Slaney-normalized mel filterbank matching WhisperFeatureExtractor (shape: 201 x 80)."""
    n_freqs = n_fft // 2 + 1
    fft_freqs = np.linspace(0.0, sample_rate / 2.0, n_freqs)
    mel_min = _hz_to_mel_slaney(f_min)
    mel_max = _hz_to_mel_slaney(f_max)
    mels = np.linspace(mel_min, mel_max, n_mels + 2)
    hz = _mel_to_hz_slaney(mels)

    f_diff = np.diff(hz)
    ramps = hz[:, None] - fft_freqs[None, :]
    filters = np.zeros((n_freqs, n_mels), dtype=np.float32)
    for i in range(n_mels):
        lower = -ramps[i] / max(f_diff[i], 1e-12)
        upper = ramps[i + 2] / max(f_diff[i + 1], 1e-12)
        enorm = 2.0 / max(hz[i + 2] - hz[i], 1e-12)
        filters[:, i] = (np.maximum(0.0, np.minimum(lower, upper)) * enorm).astype(np.float32)
    return filters


def _extract_whisper_log_mel(pcm: bytes, sample_rate: int = 16000, mel_filters: np.ndarray | None = None) -> np.ndarray:
    """Convert 16-bit mono PCM bytes to trailing-8s Whisper log-mel tensor (1, 80, 800)."""
    if len(pcm) & 1:
        pcm = pcm[:-1]
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    if sample_rate != 16000 and len(samples) > 0:
        x_old = np.linspace(0.0, 1.0, len(samples), endpoint=False)
        n_new = max(1, int(round(len(samples) * 16000 / sample_rate)))
        x_new = np.linspace(0.0, 1.0, n_new, endpoint=False)
        samples = np.interp(x_new, x_old, samples).astype(np.float32)

    max_samples = 8 * 16000
    if len(samples) > max_samples:
        samples = samples[-max_samples:]
    elif len(samples) < max_samples:
        samples = np.pad(samples, (max_samples - len(samples), 0), mode="constant")

    # Zero-mean unit-variance normalization matching WhisperFeatureExtractor(do_normalize=True)
    var = float(np.var(samples))
    if var > 1e-10:
        samples = ((samples - float(np.mean(samples))) / np.sqrt(var + 1e-7)).astype(np.float32)

    n_fft = 400
    hop = 160
    padded = np.pad(samples, (n_fft // 2, n_fft // 2), mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(padded, n_fft)[::hop][:800]
    window = np.hanning(n_fft + 1)[:-1].astype(np.float32)
    stft = np.fft.rfft(frames * window[None, :], axis=1)
    power = (stft.real ** 2 + stft.imag ** 2).astype(np.float32)

    if mel_filters is None:
        mel_filters = _build_whisper_mel_filters()
    mel_spec = power @ mel_filters
    log_spec = np.log10(np.maximum(mel_spec, 1e-10))
    max_val = float(log_spec.max())
    log_spec = np.maximum(log_spec, max_val - 8.0)
    log_spec = (log_spec + 4.0) / 4.0
    return log_spec.T[None, :, :].astype(np.float32)


class SmartTurnDetector:
    """CPU-friendly semantic end-of-turn classifier backed by Smart Turn v3.2 INT8 ONNX."""

    def __init__(self, model_path: str = DEFAULT_MODEL_PATH) -> None:
        self.model_path = Path(model_path)
        self._lock = threading.Lock()
        self._session = None
        self._input_name = "input_features"
        self._mel_filters = _build_whisper_mel_filters()
        self._init_attempted = False

    def _ensure_loaded(self) -> bool:
        if self._session is not None:
            return True
        if self._init_attempted:
            return False
        with self._lock:
            if self._session is not None:
                return True
            if self._init_attempted:
                return False
            self._init_attempted = True
            if not self.model_path.exists():
                _LOGGER.info("Smart Turn model not present at %s (disabled)", self.model_path)
                return False
            try:
                import onnxruntime as ort

                so = ort.SessionOptions()
                so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                so.intra_op_num_threads = 1
                so.inter_op_num_threads = 1
                so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                sess = ort.InferenceSession(str(self.model_path), sess_options=so, providers=["CPUExecutionProvider"])
                self._input_name = sess.get_inputs()[0].name
                self._session = sess
                _LOGGER.info("Smart Turn v3.2 INT8 loaded from %s (input=%s)", self.model_path, self._input_name)
                return True
            except Exception as e:
                _LOGGER.warning("Smart Turn initialization failed: %s", e)
                return False

    def start_background_warmup(self) -> None:
        threading.Thread(target=self._ensure_loaded, name="smart-turn-warmup", daemon=True).start()

    def predict(self, pcm: bytes, sample_rate: int = 16000) -> tuple[bool, float, int] | None:
        """Return (is_complete, probability, elapsed_ms) or None if unavailable."""
        if len(pcm) < int(sample_rate * 2 * 0.35):
            return None
        if not self._ensure_loaded() or self._session is None:
            return None
        t0 = time.monotonic()
        feat = _extract_whisper_log_mel(pcm, sample_rate=sample_rate, mel_filters=self._mel_filters)
        out = self._session.run(None, {self._input_name: feat})
        prob = float(np.asarray(out[0]).reshape(-1)[0])
        ms = int((time.monotonic() - t0) * 1000)
        return (prob >= 0.5), prob, ms
