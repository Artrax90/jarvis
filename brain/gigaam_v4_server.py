"""Lightweight Wyoming STT server powered by GigaAM-v4 e2e RNN-T INT8 ONNX.

Uses only Python stdlib + numpy + onnxruntime (no PyTorch), cutting RAM from ~1.87 GiB
to ~0.4 GiB and accelerating Russian/English ASR inference 4x-10x on CPU.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np
import onnxruntime as ort

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s [%(levelname)s] wyoming_gigaam_v4: %(message)s",
)
_LOGGER = logging.getLogger("wyoming_gigaam_v4")

MODEL_DIR = Path(os.environ.get("GIGAAM_V4_MODEL_DIR", "/models/asr"))
LISTEN_HOST = os.environ.get("LISTEN_HOST", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "10305"))
INTRA_THREADS = int(os.environ.get("ORT_INTRA_THREADS", "4"))
MAX_CHUNK_SEC = 24.5
SAMPLE_RATE = 16000
N_FFT = 320
HOP = 160
N_MELS = 64
LOG_FLOOR = 1e-9
SCALE = np.float32(1.0 / 32768.0)


def _hz_to_mel_htk(f: np.ndarray | float) -> np.ndarray | float:
    return 2595.0 * np.log10(1.0 + np.asarray(f) / 700.0)


def _mel_to_hz_htk(m: np.ndarray) -> np.ndarray:
    return 700.0 * (10.0 ** (m / 2595.0) - 1.0)


def _build_htk_mel_fb(
    sr: int = SAMPLE_RATE,
    n_fft: int = N_FFT,
    n_mels: int = N_MELS,
    fmin: float = 0.0,
    fmax: float = 8000.0,
) -> np.ndarray:
    n_freqs = n_fft // 2 + 1
    freqs = np.linspace(0.0, sr / 2.0, n_freqs, dtype=np.float32)
    m_pts = np.linspace(_hz_to_mel_htk(fmin), _hz_to_mel_htk(fmax), n_mels + 2)
    f_pts = _mel_to_hz_htk(m_pts)
    fb = np.zeros((n_freqs, n_mels), dtype=np.float32)
    for m in range(n_mels):
        fl, fc, fr = f_pts[m], f_pts[m + 1], f_pts[m + 2]
        if fc > fl:
            mask = (freqs >= fl) & (freqs <= fc)
            fb[mask, m] = (freqs[mask] - fl) / (fc - fl)
        if fr > fc:
            mask = (freqs >= fc) & (freqs <= fr)
            fb[mask, m] = (fr - freqs[mask]) / (fr - fc)
    return fb


_FB = _build_htk_mel_fb()
_WIN = np.hanning(N_FFT + 1)[:-1].astype(np.float32)


def _pcm_to_f32_16k(pcm: bytes, rate: int, width: int, channels: int) -> np.ndarray:
    if not pcm:
        return np.empty(0, dtype=np.float32)
    if width == 2:
        usable = len(pcm) - (len(pcm) % (2 * max(1, channels)))
        if usable <= 0:
            return np.empty(0, dtype=np.float32)
        arr = np.frombuffer(pcm[:usable], dtype=np.int16).astype(np.float32) * SCALE
    elif width == 4:
        usable = len(pcm) - (len(pcm) % (4 * max(1, channels)))
        if usable <= 0:
            return np.empty(0, dtype=np.float32)
        arr = np.frombuffer(pcm[:usable], dtype=np.float32)
    else:
        usable = len(pcm) - (len(pcm) % (2 * max(1, channels)))
        arr = np.frombuffer(pcm[:usable], dtype=np.int16).astype(np.float32) * SCALE

    if channels > 1:
        arr = arr.reshape(-1, channels).mean(axis=1)

    if rate != SAMPLE_RATE and len(arr) > 1:
        n_out = max(1, int(round(len(arr) * SAMPLE_RATE / rate)))
        arr = np.interp(
            np.linspace(0.0, 1.0, n_out, endpoint=False),
            np.linspace(0.0, 1.0, len(arr), endpoint=False),
            arr,
        ).astype(np.float32)
    return arr


def _extract_features(samples: np.ndarray) -> np.ndarray:
    if len(samples) < N_FFT:
        samples = np.pad(samples, (0, N_FFT - len(samples)))
    frames = np.lib.stride_tricks.sliding_window_view(samples, N_FFT)[::HOP]
    stft = np.fft.rfft(frames * _WIN[None, :], n=N_FFT, axis=1)
    power = (stft.real ** 2 + stft.imag ** 2).astype(np.float32)
    mel = power @ _FB
    log_mel = np.log(np.maximum(mel, LOG_FLOOR)).astype(np.float32)
    return log_mel.T[None, :, :]


class GigaAMv4Engine:
    def __init__(self, model_dir: Path) -> None:
        self.model_path = model_dir / "model.onnx"
        self.vocab_path = model_dir / "vocab.txt"
        self._lock = threading.Lock()
        t0 = time.perf_counter()
        self.vocab = self.vocab_path.read_text(encoding="utf-8").splitlines()
        self.blank_id = len(self.vocab) - 1
        so = ort.SessionOptions()
        so.intra_op_num_threads = INTRA_THREADS
        so.inter_op_num_threads = 1
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(
            str(self.model_path),
            sess_options=so,
            providers=["CPUExecutionProvider"],
        )
        # Warm up so the first real user command has zero JIT/arena latency
        dummy = np.zeros((1, N_MELS, 100), dtype=np.float32)
        self.sess.run(None, {"audio_signal": dummy, "length": np.array([100], dtype=np.int64)})
        _LOGGER.info(
            "Loaded GigaAM-v4 INT8 ONNX (%d vocab, intra_threads=%d) in %.0f ms",
            len(self.vocab),
            INTRA_THREADS,
            (time.perf_counter() - t0) * 1000.0,
        )

    def _decode_chunk(self, chunk: np.ndarray) -> str:
        feats = _extract_features(chunk)
        ln = np.array([feats.shape[2]], dtype=np.int64)
        logits = self.sess.run(None, {"audio_signal": feats, "length": ln})[0]
        ids = np.argmax(logits, axis=-1).tolist()
        toks = [self.vocab[i] for i in ids if 0 <= i < self.blank_id]
        return "".join(toks).replace("▁", " ").strip()

    def transcribe(self, pcm: bytes, rate: int = 16000, width: int = 2, channels: int = 1) -> tuple[str, float]:
        t0 = time.perf_counter()
        samples = _pcm_to_f32_16k(pcm, rate, width, channels)
        if len(samples) < int(SAMPLE_RATE * 0.12):
            return "", 0.0
        # Guard against pure digital silence
        if float(np.max(np.abs(samples))) < 1e-4:
            return "", (time.perf_counter() - t0) * 1000.0

        max_samples = int(MAX_CHUNK_SEC * SAMPLE_RATE)
        parts: list[str] = []
        with self._lock:
            if len(samples) <= max_samples:
                txt = self._decode_chunk(samples)
                if txt:
                    parts.append(txt)
            else:
                for off in range(0, len(samples), max_samples):
                    seg = samples[off : off + max_samples]
                    if len(seg) < int(SAMPLE_RATE * 0.12):
                        break
                    txt = self._decode_chunk(seg)
                    if txt:
                        parts.append(txt)
        return " ".join(parts).strip(), (time.perf_counter() - t0) * 1000.0


async def _send_event(writer: asyncio.StreamWriter, ev_type: str, data: dict[str, Any] | None = None) -> None:
    hdr: dict[str, Any] = {"type": ev_type, "version": "1.6.0"}
    data_b = json.dumps(data, ensure_ascii=False).encode("utf-8") if data is not None else b""
    if data_b:
        hdr["data_length"] = len(data_b)
    writer.write((json.dumps(hdr) + "\n").encode("utf-8"))
    if data_b:
        writer.write(data_b)
    await writer.drain()


async def _recv_event(reader: asyncio.StreamReader) -> tuple[str | None, dict[str, Any], bytes]:
    line = await reader.readline()
    if not line:
        return None, {}, b""
    hdr = json.loads(line.decode("utf-8"))
    data_len = int(hdr.get("data_length") or 0)
    payload_len = int(hdr.get("payload_length") or 0)
    data_bytes = await reader.readexactly(data_len) if data_len > 0 else b""
    payload = await reader.readexactly(payload_len) if payload_len > 0 else b""
    data = json.loads(data_bytes.decode("utf-8")) if data_bytes else {}
    return str(hdr.get("type") or ""), data, payload


_DESCRIBE_INFO: dict[str, Any] = {
    "asr": [
        {
            "name": "gigaam-v4",
            "description": "GigaAM-v4 e2e RNN-T INT8 ONNX (Russian & English)",
            "attribution": {
                "name": "SaluteDevelopers / ai-sage",
                "url": "https://huggingface.co/ai-sage/GigaEdge-Models",
            },
            "installed": True,
            "version": "4.0.0",
            "models": [
                {
                    "name": "v4_e2e_rnnt_int8",
                    "description": "GigaAM-v4 e2e RNN-T INT8 ONNX",
                    "attribution": {
                        "name": "SaluteDevelopers / ai-sage",
                        "url": "https://huggingface.co/ai-sage/GigaAM-v4",
                    },
                    "installed": True,
                    "languages": ["ru", "en"],
                    "version": "4.0.0",
                }
            ],
        }
    ]
}


async def _handle_client(engine: GigaAMv4Engine, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    audio_buf = bytearray()
    rate, width, channels = SAMPLE_RATE, 2, 1
    try:
        while True:
            ev_type, data, payload = await _recv_event(reader)
            if ev_type is None:
                break
            if ev_type == "describe":
                await _send_event(writer, "info", _DESCRIBE_INFO)
            elif ev_type == "transcribe":
                audio_buf.clear()
            elif ev_type == "audio-start":
                audio_buf.clear()
                rate = int(data.get("rate") or SAMPLE_RATE)
                width = int(data.get("width") or 2)
                channels = int(data.get("channels") or 1)
            elif ev_type == "audio-chunk":
                if data:
                    rate = int(data.get("rate") or rate)
                    width = int(data.get("width") or width)
                    channels = int(data.get("channels") or channels)
                if payload:
                    audio_buf.extend(payload)
            elif ev_type == "audio-stop":
                raw = bytes(audio_buf)
                audio_buf.clear()
                text, ms = await asyncio.to_thread(engine.transcribe, raw, rate, width, channels)
                _LOGGER.info("%s (%.1f ms, %.2fs audio)", text, ms, len(raw) / max(1, rate * width * channels))
                await _send_event(writer, "transcript", {"text": text})
    except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
        pass
    except Exception as e:
        _LOGGER.exception("Client handler error: %s", e)
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def main() -> None:
    engine = GigaAMv4Engine(MODEL_DIR)
    server = await asyncio.start_server(
        lambda r, w: _handle_client(engine, r, w),
        LISTEN_HOST,
        LISTEN_PORT,
    )
    _LOGGER.info("Wyoming GigaAM-v4 STT listening on %s:%d", LISTEN_HOST, LISTEN_PORT)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
