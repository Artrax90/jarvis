"""Transparent Wyoming TCP proxy that sniffs STT audio RMS loudness in dBFS."""

import asyncio
import json
import logging
import math
import struct
import time

_LOGGER = logging.getLogger("jarvis_brain.wyoming_tee")


class AudioStatsTracker:
    def __init__(self, db=None, speaker_id=None) -> None:
        self.db = db
        self.speaker_id = speaker_id
        self.last_rms_dbfs: float = -25.0
        self.last_peak_dbfs: float = -20.0
        self.last_active_chunks: int = 0
        self.last_updated: float = 0.0
        self.last_duration_sec: float = 0.0
        self.last_embedding: list[float] | None = None
        self.last_speaker_name: str = ""
        self.last_speaker_role: str = "unknown"
        self.last_speaker_score: float | None = None
        self._speaker_task: asyncio.Task | None = None

    def update(self, rms_dbfs: float, peak_dbfs: float, active_chunks: int, pcm: bytes = b"", rate: int = 16000) -> None:
        self.last_rms_dbfs = rms_dbfs
        self.last_peak_dbfs = peak_dbfs
        self.last_active_chunks = active_chunks
        self.last_updated = time.time()
        self.last_duration_sec = round(len(pcm) / max(1, rate * 2), 2) if pcm else 0.0
        if self.speaker_id is not None and len(pcm) >= int(rate * 2 * 0.45):
            if self._speaker_task and not self._speaker_task.done():
                self._speaker_task.cancel()
            self._speaker_task = asyncio.create_task(self._identify_pcm(pcm, rate))
        else:
            self.last_embedding = None
            self.last_speaker_name = ""
            self.last_speaker_role = "unknown"
            self.last_speaker_score = None

    async def _identify_pcm(self, pcm: bytes, rate: int) -> None:
        try:
            emb = await asyncio.to_thread(self.speaker_id.extract_embedding, pcm, rate)
            self.last_embedding = emb
            if emb and self.db is not None:
                profs = self.db.list_voice_profiles(include_embedding=True)
                try:
                    thr = float(self.db.get_setting("speaker_match_threshold", "0.56") or 0.56)
                except ValueError:
                    thr = 0.56
                name, role, score = self.speaker_id.match_profile(emb, profs, threshold=thr)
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
) -> None:
    chunk_rms_list: list[float] = []
    pcm_buf = bytearray()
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
                # Ignore dead digital silence; keep speech chunks
                if rms_db > -62.0:
                    chunk_rms_list.append(rms_db)
            elif ev_type == "audio-stop":
                if chunk_rms_list:
                    chunk_rms_list.sort()
                    idx = max(0, int(len(chunk_rms_list) * 0.75) - 1)
                    active_rms = chunk_rms_list[idx]
                    tracker.update(active_rms, peak_db_max, len(chunk_rms_list), bytes(pcm_buf), sample_rate)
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


async def _pipe_raw(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            chunk = await reader.read(8192)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except (ConnectionResetError, BrokenPipeError):
        pass
    finally:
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

        await asyncio.gather(
            _sniff_and_forward_client(c_reader, u_writer, tracker),
            _pipe_raw(u_reader, c_writer),
            return_exceptions=True,
        )

    server = await asyncio.start_server(handle_client, "0.0.0.0", listen_port)
    _LOGGER.info("Wyoming STT tee listening on 0.0.0.0:%d -> %s:%d", listen_port, upstream_host, upstream_port)
    return server
