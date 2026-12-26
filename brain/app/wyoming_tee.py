"""Transparent Wyoming TCP proxy that sniffs STT audio RMS loudness in dBFS."""

import asyncio
import json
import logging
import math
import struct
import time

_LOGGER = logging.getLogger("jarvis_brain.wyoming_tee")


class AudioStatsTracker:
    def __init__(self, db=None, speaker_id=None, smart_turn=None) -> None:
        self.db = db
        self.speaker_id = speaker_id
        self.smart_turn = smart_turn
        self.last_rms_dbfs: float = -25.0
        self.last_peak_dbfs: float = -20.0
        self.last_active_chunks: int = 0
        self.last_updated: float = 0.0
        self.last_duration_sec: float = 0.0
        self.last_embedding: list[float] | None = None
        self.last_speaker_name: str = ""
        self.last_speaker_role: str = "unknown"
        self.last_speaker_score: float | None = None
        self.last_turn_complete: bool | None = None
        self.last_turn_prob: float | None = None
        self._speaker_task: asyncio.Task | None = None
        self._turn_task: asyncio.Task | None = None

    def update(
        self,
        rms_dbfs: float,
        peak_dbfs: float,
        active_chunks: int,
        pcm: bytes = b"",
        rate: int = 16000,
        raw_pcm: bytes = b"",
        defer_event: asyncio.Event | None = None,
    ) -> None:
        self.last_rms_dbfs = rms_dbfs
        self.last_peak_dbfs = peak_dbfs
        self.last_active_chunks = active_chunks
        self.last_updated = time.time()
        self.last_duration_sec = round(len(pcm) / max(1, rate * 2), 2) if pcm else 0.0
        if self.speaker_id is not None and len(pcm) >= int(rate * 2 * 0.45):
            if self._speaker_task and not self._speaker_task.done():
                self._speaker_task.cancel()
            self._speaker_task = asyncio.create_task(self._identify_pcm(pcm, rate, defer_event))
        else:
            self.last_embedding = None
            self.last_speaker_name = ""
            self.last_speaker_role = "unknown"
            self.last_speaker_score = None

        turn_audio = raw_pcm or pcm
        if self.smart_turn is not None and len(turn_audio) >= int(rate * 2 * 0.45):
            if self._turn_task and not self._turn_task.done():
                self._turn_task.cancel()
            self._turn_task = asyncio.create_task(self._predict_turn(turn_audio, rate, defer_event))
        else:
            self.last_turn_complete = None
            self.last_turn_prob = None

    async def _predict_turn(
        self,
        pcm: bytes,
        rate: int,
        defer_event: asyncio.Event | None = None,
    ) -> None:
        try:
            if defer_event is not None and not defer_event.is_set():
                try:
                    await asyncio.wait_for(defer_event.wait(), timeout=0.6)
                except asyncio.TimeoutError:
                    pass
            res = await asyncio.to_thread(self.smart_turn.predict, pcm, rate)
            if res is not None:
                is_comp, prob, ms = res
                self.last_turn_complete = is_comp
                self.last_turn_prob = round(prob, 3)
                _LOGGER.info("[SMART TURN] complete=%s prob=%.3f (%dms)", is_comp, prob, ms)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            _LOGGER.debug("Smart Turn async error: %s", e)

    async def get_recent_turn_status(self, max_age_sec: float = 15.0) -> tuple[bool | None, float | None]:
        if self._turn_task and not self._turn_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._turn_task), timeout=0.35)
            except Exception:
                pass
        if self.last_updated and (time.time() - self.last_updated) <= max_age_sec:
            return self.last_turn_complete, self.last_turn_prob
        return None, None

    async def _identify_pcm(
        self,
        pcm: bytes,
        rate: int,
        defer_event: asyncio.Event | None = None,
    ) -> None:
        try:
            if defer_event is not None and not defer_event.is_set():
                try:
                    await asyncio.wait_for(defer_event.wait(), timeout=0.6)
                except asyncio.TimeoutError:
                    pass
            emb = await asyncio.to_thread(self.speaker_id.extract_embedding, pcm, rate)
            self.last_embedding = emb
            if emb and self.db is not None:
                profs = self.db.list_voice_profiles(include_embedding=True)
                try:
                    thr = float(self.db.get_setting("speaker_match_threshold", "0.46") or 0.46)
                except ValueError:
                    thr = 0.46
                # Short phrases (< 1.9s, e.g. "что с сервером") have higher CAM++ cosine variance
                eff_thr = max(0.36, thr - 0.06) if self.last_duration_sec < 1.9 else thr
                name, role, score = self.speaker_id.match_profile(emb, profs, threshold=eff_thr)
                self.last_speaker_name = name
                self.last_speaker_role = role
                self.last_speaker_score = score
                if name:
                    _LOGGER.info("[SPEAKER ID] %s (%s, score=%.3f)", name, role, score or 0.0)
            else:
                self.last_speaker_name = ""
                self.last_speaker_role = "unknown"
                self.last_speaker_score = None
        except asyncio.CancelledError:
            pass
        except Exception as e:
            _LOGGER.warning("Speaker ID async error: %s", e)

    async def get_recent_speaker(self, max_age_sec: float = 15.0) -> tuple[str, str, float | None]:
        if self._speaker_task and not self._speaker_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._speaker_task), timeout=0.45)
            except Exception:
                pass
        if self.last_updated and (time.time() - self.last_updated) <= max_age_sec:
            return self.last_speaker_name, self.last_speaker_role, self.last_speaker_score
        return "", "unknown", None

    def recent_rms(self, max_age_sec: float = 15.0) -> float | None:
        if self.last_updated and (time.time() - self.last_updated) <= max_age_sec and self.last_active_chunks > 0:
            return self.last_rms_dbfs
        return None


def _normalize_pcm_rms(pcm: bytes, target_rms: float = 0.10, max_gain: float = 16.0) -> bytes:
    """Normalize quiet room-distance PCM so Speaker ID receives consistent signal amplitude."""
    if len(pcm) < 4:
        return pcm
    n = len(pcm) // 2
    samples = struct.unpack_from(f"<{n}h", pcm)
    sum_sq = sum(s * s for s in samples)
    rms = math.sqrt(sum_sq / max(1, n)) / 32768.0
    if rms < 1e-4 or rms >= target_rms:
        return pcm
    peak = max((abs(s) for s in samples), default=1) / 32768.0
    gain = min(max_gain, target_rms / rms, 0.85 / max(peak, 1e-4))
    if gain <= 1.05:
        return pcm
    scaled = [max(-32767, min(32767, int(s * gain))) for s in samples]
    return struct.pack(f"<{n}h", *scaled)


def _chunk_rms_and_peak(pcm: bytes, width: int = 2) -> tuple[float, float]:
    if width != 2 or len(pcm) < 2:
        return -90.0, -90.0
    n = len(pcm) // 2
    samples = struct.unpack_from(f"<{n}h", pcm)
    sum_sq = 0.0
    peak = 1
    for s in samples:
        a = abs(s)
        if a > peak:
            peak = a
        sum_sq += s * s
    rms = math.sqrt(sum_sq / n)
    rms_db = 20.0 * math.log10(max(rms, 1.0) / 32768.0)
    peak_db = 20.0 * math.log10(max(peak, 1) / 32768.0)
    return rms_db, peak_db


async def _sniff_and_forward_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    tracker: AudioStatsTracker,
    transcript_done: asyncio.Event | None = None,
) -> None:
    chunk_rms_list: list[float] = []
    pcm_buf = bytearray()
    speech_chunks: list[tuple[float, bytes]] = []
    peak_db_max = -90.0
    width = 2
    sample_rate = 16000
    max_pcm_bytes = 16000 * 2 * 14

    try:
        while True:
            header_line = await reader.readline()
            if not header_line:
                break
            writer.write(header_line)

            try:
                header = json.loads(header_line.decode("utf-8"))
            except Exception:
                # Non-JSON line fallback: forward directly
                await writer.drain()
                continue

            data_len = int(header.get("data_length") or 0)
            payload_len = int(header.get("payload_length") or 0)

            data_bytes = await reader.readexactly(data_len) if data_len > 0 else b""
            if data_bytes:
                writer.write(data_bytes)

            payload_bytes = await reader.readexactly(payload_len) if payload_len > 0 else b""
            if payload_bytes:
                writer.write(payload_bytes)

            await writer.drain()

            ev_type = header.get("type")
            if ev_type == "audio-start":
                chunk_rms_list.clear()
                pcm_buf.clear()
                speech_chunks.clear()
                peak_db_max = -90.0
                if data_bytes:
                    try:
                        meta = json.loads(data_bytes.decode("utf-8"))
                        width = int(meta.get("width", 2))
                        sample_rate = int(meta.get("rate", 16000))
                    except Exception:
                        width = 2
                        sample_rate = 16000
            elif ev_type == "audio-chunk" and payload_bytes:
                if len(pcm_buf) < max_pcm_bytes:
                    pcm_buf.extend(payload_bytes[: max_pcm_bytes - len(pcm_buf)])
                rms_db, peak_db = _chunk_rms_and_peak(payload_bytes, width=width)
                if peak_db > peak_db_max:
                    peak_db_max = peak_db
                # Ignore dead digital silence; keep speech chunks with their RMS for relative post-filtering
                if rms_db > -62.0:
                    chunk_rms_list.append(rms_db)
                    if len(speech_chunks) < 700:
                        speech_chunks.append((rms_db, payload_bytes))
            elif ev_type == "audio-stop":
                if chunk_rms_list:
                    sorted_rms = sorted(chunk_rms_list)
                    noise_floor = sorted_rms[max(0, int(len(sorted_rms) * 0.20))]
                    idx = max(0, int(len(sorted_rms) * 0.78) - 1)
                    active_rms = sorted_rms[idx]
                    min_speech_db = max(noise_floor + 4.0, active_rms - 12.0)
                    speech_pcm_buf = bytearray()
                    for c_rms, c_bytes in speech_chunks:
                        if c_rms >= min_speech_db and len(speech_pcm_buf) < max_pcm_bytes:
                            speech_pcm_buf.extend(c_bytes[: max_pcm_bytes - len(speech_pcm_buf)])
                    raw_spk = bytes(speech_pcm_buf) if len(speech_pcm_buf) >= int(sample_rate * 2 * 0.45) else bytes(pcm_buf)
                    spk_pcm = _normalize_pcm_rms(raw_spk)
                    tracker.update(
                        active_rms,
                        peak_db_max,
                        len(chunk_rms_list),
                        spk_pcm,
                        sample_rate,
                        raw_pcm=bytes(pcm_buf),
                        defer_event=transcript_done,
                    )
                    _LOGGER.info(
                        "[AUDIO RMS] active=%.1f dBFS, peak=%.1f dBFS, chunks=%d",
                        active_rms,
                        peak_db_max,
                        len(chunk_rms_list),
                    )
    except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def _pipe_raw(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    transcript_done: asyncio.Event | None = None,
) -> None:
    try:
        while True:
            chunk = await reader.read(8192)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
            if transcript_done is not None and not transcript_done.is_set():
                if b'"transcript"' in chunk or b'"error"' in chunk:
                    transcript_done.set()
    except (ConnectionResetError, BrokenPipeError):
        pass
    finally:
        if transcript_done is not None:
            transcript_done.set()
        try:
            writer.close()
        except Exception:
            pass


async def start_wyoming_tee(
    listen_port: int,
    upstream_host: str,
    upstream_port: int,
    tracker: AudioStatsTracker,
) -> asyncio.AbstractServer:
    async def handle_client(c_reader: asyncio.StreamReader, c_writer: asyncio.StreamWriter) -> None:
        try:
            u_reader, u_writer = await asyncio.open_connection(upstream_host, upstream_port)
        except Exception as e:
            _LOGGER.error("Cannot connect to upstream Wyoming %s:%s: %s", upstream_host, upstream_port, e)
            c_writer.close()
            return

        transcript_done = asyncio.Event()
        await asyncio.gather(
            _sniff_and_forward_client(c_reader, u_writer, tracker, transcript_done),
            _pipe_raw(u_reader, c_writer, transcript_done),
            return_exceptions=True,
        )

    server = await asyncio.start_server(handle_client, "0.0.0.0", listen_port)
    _LOGGER.info("Wyoming STT tee listening on 0.0.0.0:%d -> %s:%d", listen_port, upstream_host, upstream_port)
    return server
