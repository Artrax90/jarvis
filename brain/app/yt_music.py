"""Free YouTube Music / YouTube search, MP3 proxy cache, radio queue, and auto-advance."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import random
import re
import time
from typing import Any

from .db import JarvisDB

_LOGGER = logging.getLogger("jarvis_brain.yt_music")

YT_CACHE_DIR = Path(os.environ.get("YT_CACHE_DIR", "/data/yt_cache"))
YT_PROXY = os.environ.get("YT_PROXY") or os.environ.get("GEMINI_PROXY") or "http://127.0.0.1:10809"
JARVIS_PUBLIC_URL = os.environ.get("JARVIS_PUBLIC_URL", "http://192.168.1.141:8787").rstrip("/")
DEFAULT_MEDIA_PLAYER = os.environ.get("DEFAULT_MEDIA_PLAYER", "media_player.dzharvis_kolonka_test_kolonka")

CACHE_MAX_FILES = 60
CACHE_MAX_BYTES = 400 * 1024 * 1024
VALID_VID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")

_GENERIC_MUSIC_QUERIES = {
    "музыка",
    "музыку",
    "песни",
    "песню",
    "трек",
    "треки",
    "что-нибудь",
    "что нибудь",
    "чтонибудь",
    "хорошая музыка",
    "хорошую музыку",
    "что нибудь послушать",
    "что-нибудь послушать",
    "фоновая музыка",
    "фоновую музыку",
    "дискотека",
    "плейлист",
    "music",
}

_DEFAULT_DISCOVERY_QUERIES = [
    "melodic techno electronic mix",
    "synthwave chillwave instrumental",
    "lofi beats to relax",
    "trance classics instrumental",
    "deep house chill mix",
    "ambient space music",
]


def _parse_duration_sec(val: Any) -> int:
    if isinstance(val, (int, float)):
        return max(0, int(val))
    s = str(val or "").strip()
    if not s:
        return 0
    parts = [p for p in s.split(":") if p.isdigit()]
    if not parts:
        return 0
    sec = 0
    for p in parts:
        sec = sec * 60 + int(p)
    return sec


def _norm_key(title: str, artist: str) -> tuple[str, str]:
    return (re.sub(r"\s+", " ", (title or "").strip().lower()), re.sub(r"\s+", " ", (artist or "").strip().lower()))


def _get_disliked_sets(db: JarvisDB | None) -> tuple[set[str], set[tuple[str, str]]]:
    titles: set[str] = set()
    pairs: set[tuple[str, str]] = set()
    if not db:
        return titles, pairs
    try:
        for row in db.list_track_feedback():
            if row.get("rating") == "dislike":
                t, a = _norm_key(row.get("title", ""), row.get("artist", ""))
                if t:
                    titles.add(t)
                if t or a:
                    pairs.add((t, a))
    except Exception:
        pass
    return titles, pairs


def _is_disliked(track: dict, disliked_titles: set[str], disliked_pairs: set[tuple[str, str]]) -> bool:
    t, a = _norm_key(track.get("title", ""), track.get("artist", ""))
    if (t, a) in disliked_pairs:
        return True
    if t and t in disliked_titles:
        return True
    return False


def _make_ytmusic():
    from ytmusicapi import YTMusic
    import requests

    ytm = YTMusic()
    if YT_PROXY:
        # Try direct first; session helper below handles proxy fallback cleanly.
        return ytm
    return ytm


def _make_ytmusic_proxied():
    from ytmusicapi import YTMusic
    import requests

    sess = requests.Session()
    if YT_PROXY:
        sess.proxies = {"http": YT_PROXY, "https": YT_PROXY}
    return YTMusic(requests_session=sess)


def _extract_ytm_items(raw_items: list[dict] | None) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw_items or []:
        if not isinstance(item, dict):
            continue
        vid = str(item.get("videoId") or "").strip()
        if not vid or not VALID_VID_RE.match(vid) or vid in seen:
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        artists_raw = item.get("artists") or []
        artist_names = [
            str(a.get("name") or "").strip()
            for a in artists_raw
            if isinstance(a, dict) and a.get("name")
        ]
        artist = ", ".join(artist_names)
        thumbs = item.get("thumbnails") or item.get("thumbnail") or []
        thumb = ""
        if isinstance(thumbs, list) and thumbs:
            last_t = thumbs[-1]
            if isinstance(last_t, dict):
                thumb = str(last_t.get("url") or "")
        dur_str = str(item.get("duration") or item.get("length") or "")
        dur_sec = _parse_duration_sec(item.get("duration_seconds") or dur_str)
        seen.add(vid)
        out.append({
            "video_id": vid,
            "title": title,
            "artist": artist,
            "duration": dur_str,
            "duration_sec": dur_sec,
            "thumb": thumb,
        })
    return out


def _sync_ytm_search(query: str, limit: int = 8) -> list[dict]:
    """Search YouTube Music songs, then videos/all; fallback to proxied YTMusic."""
    for factory in (_make_ytmusic, _make_ytmusic_proxied):
        try:
            ytm = factory()
            for flt in ("songs", "videos", None):
                kwargs: dict[str, Any] = {"limit": limit}
                if flt is not None:
                    kwargs["filter"] = flt
                items = _extract_ytm_items(ytm.search(query, **kwargs))
                if items:
                    return items
            return []
        except Exception as e:
            _LOGGER.warning("ytmusicapi search attempt failed (%s): %s", factory.__name__, e)
    return []


def _sync_ytm_watch(video_id: str, limit: int = 15) -> list[dict]:
    for factory in (_make_ytmusic, _make_ytmusic_proxied):
        try:
            ytm = factory()
            pl = ytm.get_watch_playlist(videoId=video_id, limit=limit)
            tracks = (pl or {}).get("tracks") if isinstance(pl, dict) else []
            items = _extract_ytm_items(tracks)
            if items:
                return items
        except Exception as e:
            _LOGGER.warning("ytmusicapi watch_playlist attempt failed (%s): %s", factory.__name__, e)
    return []


class YTMusicEngine:
    """Manages free YouTube Music search, local MP3 caching, radio queue, and HA auto-advance."""

    def __init__(self) -> None:
        self.active: bool = False
        self.paused: bool = False
        self.entity_id: str = DEFAULT_MEDIA_PLAYER
        self.queue: list[dict] = []
        self.index: int = -1
        self.started_at: float = 0.0
        self.idle_since: float = 0.0
        self.last_query: str = ""
        self._locks: dict[str, asyncio.Lock] = {}
        self._play_lock = asyncio.Lock()
        self._prefetch_task: asyncio.Task | None = None
        self._advance_inflight: bool = False
        self._last_scheduler: Any = None
        YT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        for stale in YT_CACHE_DIR.glob("*.tmp.mp3"):
            try:
                stale.unlink()
            except Exception:
                pass

    def _lock_for(self, video_id: str) -> asyncio.Lock:
        lk = self._locks.get(video_id)
        if lk is None:
            lk = asyncio.Lock()
            self._locks[video_id] = lk
        return lk

    def current_track(self) -> dict | None:
        if 0 <= self.index < len(self.queue):
            return self.queue[self.index]
        return None

    def get_cache_file(self, video_id: str) -> Path | None:
        if not VALID_VID_RE.match(video_id or ""):
            return None
        p = YT_CACHE_DIR / f"{video_id}.mp3"
        if p.is_file() and p.stat().st_size > 2048:
            return p
        return None

    def _trim_cache(self, keep_vid: str = "") -> None:
        try:
            files = [p for p in YT_CACHE_DIR.glob("*.mp3") if not p.name.endswith(".tmp.mp3")]
            if not files:
                return
            files.sort(key=lambda p: p.stat().st_mtime)
            total = sum(p.stat().st_size for p in files)
            while len(files) > CACHE_MAX_FILES or total > CACHE_MAX_BYTES:
                if len(files) <= 1:
                    break
                victim = files.pop(0)
                if keep_vid and victim.stem == keep_vid:
                    continue
                sz = victim.stat().st_size
                try:
                    victim.unlink()
                    total -= sz
                except Exception:
                    pass
        except Exception as e:
            _LOGGER.warning("yt cache trim failed: %s", e)

    async def _ytdlp_search_fallback(self, query: str, limit: int = 5) -> list[dict]:
        cmd = ["yt-dlp", "--no-warnings", "--dump-single-json", "--flat-playlist"]
        if YT_PROXY:
            cmd.extend(["--proxy", YT_PROXY])
        cmd.append(f"ytsearch{limit}:{query}")
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
            if proc.returncode != 0 or not stdout:
                return []
            data = json.loads(stdout.decode("utf-8", errors="ignore"))
            out: list[dict] = []
            for ent in data.get("entries") or []:
                vid = str(ent.get("id") or "").strip()
                if not vid or not VALID_VID_RE.match(vid):
                    continue
                dur = int(ent.get("duration") or 0)
                out.append({
                    "video_id": vid,
                    "title": str(ent.get("title") or "").strip(),
                    "artist": str(ent.get("uploader") or ent.get("channel") or "").strip(),
                    "duration": f"{dur // 60}:{dur % 60:02d}" if dur else "",
                    "duration_sec": dur,
                    "thumb": str(ent.get("thumbnail") or ""),
                })
            return out
        except Exception as e:
            _LOGGER.warning("yt-dlp search fallback error: %s", e)
            return []

    async def search_tracks(self, query: str, db: JarvisDB | None = None, limit: int = 8) -> list[dict]:
        q = (query or "").strip()
        if not q or q.lower() in _GENERIC_MUSIC_QUERIES:
            if db:
                liked = db.list_liked_tracks(limit=15)
                if liked:
                    pick = random.choice(liked)
                    q = f"{pick.get('artist', '')} {pick.get('title', '')}".strip()
            if not q or q.lower() in _GENERIC_MUSIC_QUERIES:
                q = random.choice(_DEFAULT_DISCOVERY_QUERIES)

        tracks = await asyncio.to_thread(_sync_ytm_search, q, limit)
        if not tracks:
            tracks = await self._ytdlp_search_fallback(q, limit=min(5, limit))

        disliked_titles, disliked_pairs = _get_disliked_sets(db)
        filtered = [t for t in tracks if not _is_disliked(t, disliked_titles, disliked_pairs)]
        return filtered or tracks

    async def ensure_track_mp3(self, video_id: str) -> Path:
        if not VALID_VID_RE.match(video_id or ""):
            raise ValueError(f"Invalid video_id: {video_id}")
        existing = self.get_cache_file(video_id)
        if existing is not None:
            try:
                os.utime(existing, None)
            except Exception:
                pass
            return existing

        lock = self._lock_for(video_id)
        async with lock:
            existing = self.get_cache_file(video_id)
            if existing is not None:
                return existing

            YT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            url_cmd = [
                "yt-dlp",
                "--no-playlist",
                "--no-warnings",
                "-f",
                "bestaudio/best",
                "-g",
                f"https://music.youtube.com/watch?v={video_id}",
            ]
            if YT_PROXY:
                url_cmd[1:1] = ["--proxy", YT_PROXY]

            t0 = time.monotonic()
            proc = await asyncio.create_subprocess_exec(
                *url_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=25.0)
            if proc.returncode != 0:
                err_txt = stderr.decode("utf-8", errors="ignore")[:300]
                raise RuntimeError(f"yt-dlp url resolve failed ({proc.returncode}): {err_txt}")

            lines = [ln.strip() for ln in stdout.decode("utf-8", errors="ignore").splitlines() if ln.strip()]
            if not lines:
                raise RuntimeError("yt-dlp returned empty stream URL")
            stream_url = lines[0]

            tmp_mp3 = YT_CACHE_DIR / f"{video_id}.tmp.mp3"
            final_mp3 = YT_CACHE_DIR / f"{video_id}.mp3"
            ff_cmd = ["ffmpeg", "-y", "-loglevel", "error"]
            if YT_PROXY and stream_url.startswith("http"):
                ff_cmd.extend(["-http_proxy", YT_PROXY])
            ff_cmd.extend([
                "-i",
                stream_url,
                "-vn",
                "-acodec",
                "libmp3lame",
                "-ar",
                "48000",
                "-ac",
                "1",
                "-ab",
                "160k",
                str(tmp_mp3),
            ])
            ff_proc = await asyncio.create_subprocess_exec(
                *ff_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, ff_err = await asyncio.wait_for(ff_proc.communicate(), timeout=90.0)
            if ff_proc.returncode != 0 or not tmp_mp3.is_file() or tmp_mp3.stat().st_size < 2048:
                try:
                    tmp_mp3.unlink(missing_ok=True)
                except Exception:
                    pass
                err_txt = ff_err.decode("utf-8", errors="ignore")[:300]
                raise RuntimeError(f"ffmpeg encode failed ({ff_proc.returncode}): {err_txt}")

            os.replace(tmp_mp3, final_mp3)
            self._trim_cache(keep_vid=video_id)
            _LOGGER.info(
                "Cached YT MP3 %s (%.1f KB) in %.2fs",
                video_id,
                final_mp3.stat().st_size / 1024.0,
                time.monotonic() - t0,
            )
            return final_mp3

    def _schedule_prefetch(self, next_idx: int) -> None:
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        if 0 <= next_idx < len(self.queue):
            vid = self.queue[next_idx]["video_id"]
            if self.get_cache_file(vid) is None:
                async def _job() -> None:
                    try:
                        await asyncio.sleep(1.5)
                        await self.ensure_track_mp3(vid)
                    except asyncio.CancelledError:
                        return
                    except Exception as e:
                        _LOGGER.debug("YT prefetch skipped for %s: %s", vid, e)

                self._prefetch_task = asyncio.create_task(_job())

    async def _send_to_ha(self, track: dict, scheduler: Any, entity_id: str) -> None:
        vid = track["video_id"]
        stream_url = f"{JARVIS_PUBLIC_URL}/media/yt/file/{vid}.mp3"
        title = track.get("title") or "YouTube Music"
        artist = track.get("artist") or "YouTube Music"
        payload = {
            "entity_id": entity_id,
            "media_content_id": stream_url,
            "media_content_type": "music",
            "extra": {
                "title": title,
                "thumb": track.get("thumb") or "",
                "metadata": {
                    "title": title,
                    "artist": artist,
                    "metadataType": 3,
                },
            },
        }
        res = await scheduler._ha_post("/api/services/media_player/play_media", payload)
        if res is None:
            # Fallback without extra dict in case an entity schema rejects extra fields.
            await scheduler._ha_post(
                "/api/services/media_player/play_media",
                {
                    "entity_id": entity_id,
                    "media_content_id": stream_url,
                    "media_content_type": "music",
                },
            )

    async def _extend_queue_if_needed(self, db: JarvisDB | None) -> None:
        if self.index + 2 < len(self.queue) or not self.queue:
            return
        last_vid = self.queue[-1]["video_id"]
        more = await asyncio.to_thread(_sync_ytm_watch, last_vid, 12)
        if not more:
            return
        disliked_titles, disliked_pairs = _get_disliked_sets(db)
        existing_vids = {t["video_id"] for t in self.queue}
        for t in more:
            if t["video_id"] not in existing_vids and not _is_disliked(t, disliked_titles, disliked_pairs):
                self.queue.append(t)
                existing_vids.add(t["video_id"])

    async def sync_oled(self, scheduler: Any = None) -> None:
        sched = scheduler or self._last_scheduler
        if not sched:
            return
        tr = self.current_track() if self.active else None
        payload = {
            "active": bool(self.active and tr),
            "artist": str((tr or {}).get("artist") or "")[:64],
            "title": str((tr or {}).get("title") or "")[:96],
        }
        try:
            await sched._ha_post("/api/services/esphome/esp32_s3_jarvis_test_set_oled_track", payload)
        except Exception:
            pass

    async def _play_index(self, idx: int, scheduler: Any, db: JarvisDB | None) -> dict:
        if not (0 <= idx < len(self.queue)):
            return {"ok": False, "error": "Очередь YouTube Music пуста"}
        self._last_scheduler = scheduler
        track = self.queue[idx]
        await self.ensure_track_mp3(track["video_id"])
        self.index = idx
        self.active = True
        self.paused = False
        self.started_at = time.time()
        self.idle_since = 0.0
        await self._send_to_ha(track, scheduler, self.entity_id)
        asyncio.create_task(self.sync_oled(scheduler))
        await self._extend_queue_if_needed(db)
        self._schedule_prefetch(self.index + 1)
        return {
            "ok": True,
            "track": track,
            "entity_id": self.entity_id,
            "queue_len": len(self.queue),
            "index": self.index,
        }

    async def play_query(
        self,
        query: str,
        scheduler: Any,
        db: JarvisDB | None = None,
        entity_id: str | None = None,
    ) -> dict:
        async with self._play_lock:
            target_eid = (entity_id or "").strip() or DEFAULT_MEDIA_PLAYER
            self.entity_id = target_eid
            self.last_query = (query or "").strip()

            results = await self.search_tracks(self.last_query, db=db, limit=8)
            if not results:
                return {"ok": False, "speech": "Не нашёл подходящих треков на YouTube Music."}

            disliked_titles, disliked_pairs = _get_disliked_sets(db)
            seed = results[0]
            watch = await asyncio.to_thread(_sync_ytm_watch, seed["video_id"], 15)

            queue: list[dict] = [seed]
            seen_vids = {seed["video_id"]}
            for item in watch + results[1:]:
                vid = item["video_id"]
                if vid in seen_vids:
                    continue
                if _is_disliked(item, disliked_titles, disliked_pairs):
                    continue
                seen_vids.add(vid)
                queue.append(item)

            self.queue = queue
            last_err = ""
            # Try seed first, fallback to next results if first video fails extraction (e.g. age/geo restricted).
            for attempt_idx in range(min(3, len(self.queue))):
                try:
                    res = await self._play_index(attempt_idx, scheduler, db)
                    if res.get("ok"):
                        tr = res["track"]
                        disp = f"{tr['artist']} — {tr['title']}" if tr.get("artist") else tr["title"]
                        res["speech"] = f"Включаю на YouTube Music: {disp}."
                        return res
                except Exception as e:
                    last_err = str(e)
                    _LOGGER.warning("YT play attempt %d failed (%s): %s", attempt_idx, self.queue[attempt_idx].get("video_id"), e)

            self.active = False
            return {"ok": False, "speech": f"Не удалось загрузить аудио с YouTube Music: {last_err[:120]}"}

    async def play_next(self, scheduler: Any, db: JarvisDB | None = None) -> dict:
        async with self._play_lock:
            if not self.queue:
                return {"ok": False, "speech": "Очередь YouTube Music пуста."}
            await self._extend_queue_if_needed(db)
            next_idx = self.index + 1
            if next_idx >= len(self.queue):
                next_idx = 0
            for offset in range(min(3, len(self.queue) - next_idx)):
                try:
                    res = await self._play_index(next_idx + offset, scheduler, db)
                    if res.get("ok"):
                        tr = res["track"]
                        disp = f"{tr['artist']} — {tr['title']}" if tr.get("artist") else tr["title"]
                        res["speech"] = f"Следующий трек: {disp}."
                        return res
                except Exception as e:
                    _LOGGER.warning("YT next track failed: %s", e)
            self.active = False
            return {"ok": False, "speech": "Не удалось переключить на следующий трек."}

    async def play_prev(self, scheduler: Any, db: JarvisDB | None = None) -> dict:
        async with self._play_lock:
            if not self.queue:
                return {"ok": False, "speech": "Очередь YouTube Music пуста."}
            prev_idx = max(0, self.index - 1)
            res = await self._play_index(prev_idx, scheduler, db)
            if res.get("ok"):
                tr = res["track"]
                disp = f"{tr['artist']} — {tr['title']}" if tr.get("artist") else tr["title"]
                res["speech"] = f"Возвращаю: {disp}."
            return res

    def stop(self) -> None:
        self.active = False
        self.paused = False
        self.idle_since = 0.0
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        if self._last_scheduler is not None:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(self.sync_oled(self._last_scheduler))
            except RuntimeError:
                pass

    def set_paused(self, paused: bool) -> None:
        if self.active:
            self.paused = bool(paused)
            if paused:
                self.idle_since = 0.0

    def status(self) -> dict:
        tr = self.current_track()
        return {
            "active": self.active,
            "paused": self.paused,
            "entity_id": self.entity_id,
            "index": self.index,
            "queue_len": len(self.queue),
            "track": tr,
            "up_next": self.queue[self.index + 1] if 0 <= self.index + 1 < len(self.queue) else None,
            "last_query": self.last_query,
        }

    async def tick_auto_advance(self, scheduler: Any, db: JarvisDB | None = None) -> None:
        if not self.active or self.paused or self._advance_inflight or not self.queue:
            return
        now = time.time()
        if now - self.started_at < 8.0:
            return

        st = await scheduler._ha_get(f"/api/states/{self.entity_id}")
        if not isinstance(st, dict):
            return
        state = str(st.get("state") or "")
        attrs = st.get("attributes") or {}
        mcid = str(attrs.get("media_content_id") or "").lower()

        if state == "playing":
            if "/media/yt/" in mcid:
                self.idle_since = 0.0
            elif any(tok in mcid for tok in ("tts_proxy", "/api/tts", "announce")):
                # Brief TTS overlay; do not treat as finished track.
                self.idle_since = 0.0
            elif scheduler._is_music_playback(st):
                # User started external radio/ambient stream on the same speaker.
                _LOGGER.info("External non-YT playback detected on %s; yielding YT queue.", self.entity_id)
                self.stop()
            else:
                self.idle_since = 0.0
            return

        if state == "paused":
            self.idle_since = 0.0
            return

        if state in ("idle", "off", "standby"):
            if self.idle_since <= 0.0:
                self.idle_since = now
                return
            if now - self.idle_since >= 4.0:
                self._advance_inflight = True
                self.idle_since = 0.0

                async def _advance() -> None:
                    try:
                        await self.play_next(scheduler, db)
                    except Exception as e:
                        _LOGGER.warning("YT auto-advance error: %s", e)
                    finally:
                        self._advance_inflight = False

                asyncio.create_task(_advance())


yt_music = YTMusicEngine()
