"""Offline neural Speaker Verification (3D-Speaker CAM++ via sherpa-onnx)."""

import logging
import os
from pathlib import Path
import threading
import urllib.request

_LOGGER = logging.getLogger("jarvis_brain.speaker_id")

MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
)
MODEL_PATH = Path(os.environ.get("SPEAKER_MODEL_PATH", "/data/models/campplus_16k.onnx"))


class SpeakerIdentifier:
    """Lazy-loading ONNX speaker embedding extractor with cosine voice matching."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._extractor = None
        self._failed = False
        self._downloading = False

    def start_background_warmup(self) -> None:
        threading.Thread(target=self._ensure_loaded, daemon=True).start()

    def _ensure_loaded(self):
        if self._extractor is not None:
            return self._extractor
        if self._failed:
            return None
        with self._lock:
            if self._extractor is not None:
                return self._extractor
            try:
                import numpy as np  # noqa: F401
                import sherpa_onnx
            except ImportError as e:
                _LOGGER.info("Speaker ID disabled (missing dependency: %s)", e)
                self._failed = True
                return None

            if not MODEL_PATH.is_file():
                if self._downloading:
                    return None
                self._downloading = True
                try:
                    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
                    tmp = MODEL_PATH.with_suffix(".tmp")
                    _LOGGER.info("Downloading Speaker ID ONNX model to %s ...", MODEL_PATH)
                    urllib.request.urlretrieve(MODEL_URL, str(tmp))
                    tmp.replace(MODEL_PATH)
                    _LOGGER.info("Speaker ID ONNX model ready (%d bytes)", MODEL_PATH.stat().st_size)
                except Exception as e:
                    _LOGGER.warning("Could not download Speaker ID model: %s", e)
                    self._failed = True
                    return None
                finally:
                    self._downloading = False

            try:
                cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=str(MODEL_PATH),
                    num_threads=1,
                    debug=False,
                    provider="cpu",
                )
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
                _LOGGER.info("Speaker ID extractor initialized (dim=%d)", self._extractor.dim)
                return self._extractor
            except Exception as e:
                _LOGGER.warning("Speaker ID init failed: %s", e)
                self._failed = True
                return None

    def extract_embedding(self, pcm16: bytes, sample_rate: int = 16000) -> list[float] | None:
        """Compute L2-normalized speaker embedding from 16kHz s16le mono PCM (>= 0.45s)."""
        if not pcm16 or len(pcm16) < int(sample_rate * 2 * 0.45):
            return None
        ext = self._ensure_loaded()
        if ext is None:
            return None
        try:
            import numpy as np

            samples = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
            stream = ext.create_stream()
            stream.accept_waveform(sample_rate=sample_rate, waveform=samples)
            stream.input_finished()
            if not ext.is_ready(stream):
                return None
            vec = ext.compute(stream)
            arr = np.asarray(vec, dtype=np.float32)
            norm = float(np.linalg.norm(arr)) or 1.0
            return [round(float(x / norm), 6) for x in arr.tolist()]
        except Exception as e:
            _LOGGER.warning("Speaker embedding compute error: %s", e)
            return None

    @staticmethod
    def match_profile(
        embedding: list[float] | None,
        profiles: list[dict],
        threshold: float = 0.46,
    ) -> tuple[str, str, float | None]:
        """Return (speaker_name, speaker_role, best_score) using centroid + multi-sample comparison."""
        if not profiles:
            return "", "unknown", None
        if not embedding:
            return "", "unknown", None
        best_name = ""
        best_role = "guest"
        best_score = -1.0
        for prof in profiles:
            candidates: list[tuple[list[float], float]] = []
            pe = prof.get("embedding") or []
            if len(pe) == len(embedding):
                candidates.append((pe, 1.0))
            for samp in (prof.get("samples") or []):
                if isinstance(samp, list) and len(samp) == len(embedding):
                    candidates.append((samp, 0.98))
            if not candidates:
                continue
            prof_best = -1.0
            for vec, weight in candidates:
                sc = sum(a * b for a, b in zip(embedding, vec)) * weight
                if sc > prof_best:
                    prof_best = sc
            if prof_best > best_score:
                best_score = prof_best
                best_name = str(prof.get("name") or "")
                best_role = str(prof.get("role") or "family")
        if best_score >= threshold and best_name:
            return best_name, best_role, round(best_score, 3)
        return "Гость", "guest", round(max(0.0, best_score), 3)
