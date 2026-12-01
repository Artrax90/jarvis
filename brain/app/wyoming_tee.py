"""Transparent Wyoming TCP proxy that sniffs STT audio RMS loudness in dBFS."""

import asyncio
import json
import logging
import math
import struct
import time

_LOGGER = logging.getLogger("jarvis_brain.wyoming_tee")


class AudioStatsTracker:
    def __init__(self) -> None:
        self.last_rms_dbfs: float = -25.0
        self.last_peak_dbfs: float = -20.0
        self.last_active_chunks: int = 0
        self.last_updated: float = 0.0

    def update(self, rms_dbfs: float, peak_dbfs: float, active_chunks: int) -> None:
        self.last_rms_dbfs = rms_dbfs
        self.last_peak_dbfs = peak_dbfs
        self.last_active_chunks = active_chunks
        self.last_updated = time.time()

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
    peak_db_max = -90.0
    width = 2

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
                peak_db_max = -90.0
                if data_bytes:
                    try:
                        meta = json.loads(data_bytes.decode("utf-8"))
                        width = int(meta.get("width", 2))
                    except Exception:
                        width = 2
            elif ev_type == "audio-chunk" and payload_bytes:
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
                    tracker.update(active_rms, peak_db_max, len(chunk_rms_list))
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
