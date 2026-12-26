"""Free YouTube Music / YouTube search, MP3 proxy cache, radio queue, and auto-advance."""

from __future__ import annotations

import asyncio
from difflib import SequenceMatcher
import hashlib
import json
import logging
import os
from pathlib import Path
import random
import re
import time
from typing import Any
from urllib.parse import quote
import urllib.request

from .db import JarvisDB

_LOGGER = logging.getLogger("jarvis_brain.yt_music")

YT_CACHE_DIR = Path(os.environ.get("YT_CACHE_DIR", "/data/yt_cache"))
YT_PROXY = os.environ.get("YT_PROXY") or os.environ.get("GEMINI_PROXY") or "http://127.0.0.1:10809"
JARVIS_PUBLIC_URL = os.environ.get("JARVIS_PUBLIC_URL", "http://192.168.1.141:8787").rstrip("/")
DEFAULT_MEDIA_PLAYER = os.environ.get("DEFAULT_MEDIA_PLAYER", "media_player.dzharvis_kolonka_test_kolonka")
DEFAULT_SATELLITE = os.environ.get("DEFAULT_SATELLITE", "assist_satellite.dzharvis_kolonka_test_assist_satellite")

CACHE_MAX_FILES = 60
CACHE_MAX_BYTES = 400 * 1024 * 1024
VALID_VID_RE = re.compile(r"^[A-Za-z0-9_-]{6,24}$")

RADIO_PRESETS: list[tuple[str, tuple[str, ...], str]] = [
    ("Радио Рекорд", ("рекорд", "record", "radio record", "радио рекорд"), "https://radiorecord.hostingradio.ru/rr_main96.aacp"),
    ("Европа Плюс", ("европа плюс", "европ", "europa plus", "europa"), "https://ep128.hostingradio.ru:8030/ep128"),
    ("Наше Радио", ("наше радио", "наше"), "https://nashe1.hostingradio.ru/nashe-128.mp3"),
    ("DFM", ("дфм", "dfm", "ди фм"), "https://dfm.hostingradio.ru/dfm96.aacp"),
    ("Monte Carlo", ("монте карло", "монте-карло", "monte carlo"), "https://montecarlo.hostingradio.ru/montecarlo96.aacp"),
    ("Maximum", ("максимум", "maximum"), "https://maximum.hostingradio.ru/maximum96.aacp"),
    ("Русское Радио", ("русское радио", "русское"), "https://rusradio.hostingradio.ru/rusradio96.aacp"),
    ("Хит FM", ("хит фм", "хит fm", "hit fm"), "https://hitfm.hostingradio.ru/hitfm96.aacp"),
    ("Дорожное Радио", ("дорожное", "dorozhnoe"), "https://dorognoe.hostingradio.ru/radio"),
    ("Радио 7", ("радио 7", "радио семь", "radio 7"), "https://radio7.hostingradio.ru:8040/radio7128.mp3"),
    ("Ретро FM", ("ретро", "retro fm", "retro"), "https://retro.hostingradio.ru:8043/retro128"),
    ("Радио Шансон", ("шансон", "chanson"), "https://chanson.hostingradio.ru:8041/chanson128.mp3"),
]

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


_RU_TO_LAT_TABLE = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "з": "z", "и": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n",
    "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
    "х": "h", "ы": "i", "э": "e", "ь": "", "ъ": "",
})

_KNOWN_ARTIST_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r'(?:^|\b)(?:'
            r'[ae]l+[ieya]{1,3}n?\s*(?:&|and|n|in)?\s*f[iey]{1,2}l+[aeyo]?'
            r'|[аэ]л+[иеэяй]{1,3}[йин]{0,2}\s*(?:(?:[эеи]н[дт]?|[иа]нд)\s*)?ф[иеё]?л+[аяыио]?'
            r')(?:\b|$)',
            re.IGNORECASE,
        ),
        "Aly & Fila",
    ),
    (re.compile(r'\b(?:дапа\s*дип|dapa\s*deep)\b', re.IGNORECASE), "Dapa Deep"),
    (re.compile(r'\b(?:арм[ие]н\s+ван\s+бюр+ен|armin\s+van\s+bu+ren)\b', re.IGNORECASE), "Armin van Buuren"),
    (re.compile(r'\b(?:ш[аэ]рон\s+д[еэ][лн]\s*[ао]дел\w*|sharon\s+den\s+adel)\b', re.IGNORECASE), "Sharon den Adel"),
    (re.compile(r'\b(?:(?:эб[оа]в|аб[оа]в)\s+[эе]нд\s+би[йо]нд|above\s*(?:&|and)\s*beyond)\b', re.IGNORECASE), "Above & Beyond"),
    (re.compile(r'\b(?:пол\s+ван\s+дайк|paul\s+van\s+dyk)\b', re.IGNORECASE), "Paul van Dyk"),
    (re.compile(r'\b(?:фер+и\s+корст[еэ]н|ferry\s+corsten)\b', re.IGNORECASE), "Ferry Corsten"),
    (re.compile(r'\b(?:ть?[ие][эе]ст[оа]|ti[eë]sto)\b', re.IGNORECASE), "Tiesto"),
    (re.compile(r'\b(?:джузеп+е\s+от+авиан+и|giuseppe\s+ottaviani)\b', re.IGNORECASE), "Giuseppe Ottaviani"),
]


def _phonetic_key(text: str) -> tuple[str, str]:
    s = (text or "").lower().strip()
    for src, dst in (("ж", "zh"), ("ц", "ts"), ("ч", "ch"), ("ш", "sh"), ("щ", "shch"), ("ю", "yu"), ("я", "ya")):
        s = s.replace(src, dst)
    s = s.translate(_RU_TO_LAT_TABLE)
    s = re.sub(r'\b(?:and|&|the|feat|ft|n)\b', ' ', s)
    s = s.replace("ph", "f").replace("ee", "i").replace("ie", "i").replace("ea", "i").replace("y", "i")
    s = re.sub(r'[^a-z0-9]+', '', s)
    s = re.sub(r'([a-z0-9])\1+', r'\1', s)
    cons = re.sub(r'[aeiou]', '', s)
    return s, cons


def resolve_artist_query(query: str, db: JarvisDB | None = None) -> str:
    """Fix common STT phonetic distortions for music artists (DB aliases + rules + user memories/likes)."""
    q = re.sub(r'\s+', ' ', (query or "").strip())
    if not q:
        return q
    q_low = q.lower()

    # 1. User-managed / learned DB artist_aliases (highest priority)
    if db is not None:
        try:
            for al in db.list_artist_aliases():
                a_txt = str(al.get("alias_text") or "").strip().lower()
                canon = str(al.get("canonical_artist") or "").strip()
                if not a_txt or not canon:
                    continue
                if re.search(rf'(?:^|\b){re.escape(a_txt)}(?:\b|$)', q_low):
                    rest = re.sub(rf'(?:^|\b){re.escape(a_txt)}(?:\b|$)', ' ', q, flags=re.IGNORECASE)
                    rest_clean = re.sub(
                        r'\b(вс[её]|хорошо|ладно|давай|ок|окей|пожалуйста|джарвис|ага|угу|супер|отлично|тогда|сейчас|ещ[её])\b',
                        ' ',
                        rest,
                        flags=re.IGNORECASE,
                    )
                    rest_clean = re.sub(r'[\s,.:;!?]+', ' ', rest_clean).strip()
                    q_fixed = canon if not rest_clean else re.sub(r'\s+', ' ', re.sub(rf'(?:^|\b){re.escape(a_txt)}(?:\b|$)', canon, q, flags=re.IGNORECASE)).strip()
                    if q_fixed != q:
                        _LOGGER.info("Resolved DB artist alias %r -> %r", q, q_fixed)
                    return q_fixed
        except Exception:
            pass

    # 2. Built-in phonetic regex patterns
    for pat, canonical in _KNOWN_ARTIST_PATTERNS:
        if pat.search(q):
            # If the rest of the phrase is conversational filler, use the clean canonical artist name
            rest = pat.sub(" ", q)
            rest_clean = re.sub(
                r'\b(вс[её]|хорошо|ладно|давай|ок|окей|пожалуйста|джарвис|ага|угу|супер|отлично|тогда|сейчас|ещ[её])\b',
                ' ',
                rest,
                flags=re.IGNORECASE,
            )
            rest_clean = re.sub(r'[\s,.:;!?]+', ' ', rest_clean).strip()
            q_fixed = canonical if not rest_clean else re.sub(r'\s+', ' ', pat.sub(canonical, q)).strip()
            if q_fixed != q:
                _LOGGER.info("Resolved STT artist alias %r -> %r", q, q_fixed)
            return q_fixed

    # Fuzzy match short artist queries against user's remembered/liked artists
    if db is not None and len(q.split()) <= 3:
        pk_q, cons_q = _phonetic_key(q)
        if len(pk_q) >= 4:
            known_artists: list[str] = []
            try:
                for m in db.list_memories(limit=60):
                    fact = str(m.get("fact") or "")
                    mm = re.search(r'(?:слушает|любит|предпочитает|исполнител[яь]?)\s+([A-Za-z0-9&.\-\' ]{3,45})', fact, re.IGNORECASE)
                    if mm:
                        known_artists.append(mm.group(1).strip(" .,:;"))
                for tr in db.list_liked_tracks(limit=30):
                    art = str(tr.get("artist") or "").strip()
                    if 3 <= len(art) <= 45:
                        known_artists.append(art)
            except Exception:
                pass
            best_artist = ""
            best_score = 0.0
            for cand in dict.fromkeys(known_artists):
                pk_c, cons_c = _phonetic_key(cand)
                if len(pk_c) < 4:
                    continue
                score = 0.55 * SequenceMatcher(None, pk_q, pk_c).ratio() + 0.45 * SequenceMatcher(None, cons_q, cons_c).ratio()
                if score > best_score:
                    best_score = score
                    best_artist = cand
            if best_artist and best_score >= 0.78 and best_artist.lower() != q.lower():
                _LOGGER.info("Fuzzy-matched STT music query %r -> %r (score=%.2f)", q, best_artist, best_score)
                return best_artist
    return q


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
        self.is_radio: bool = False
        self.entity_id: str = DEFAULT_MEDIA_PLAYER
        self.queue: list[dict] = []
        self.index: int = -1
        self.started_at: float = 0.0
        self.stopped_at: float = 0.0
        self.stopped_position_sec: float = 0.0
        self.idle_since: float = 0.0
        self.last_query: str = ""
        self.radio_streams: dict[str, dict] = {}
        self._resolved_radio_cache: dict[str, tuple[float, dict]] = {}
        self._search_cache: dict[str, tuple[float, list[dict]]] = {}
        self._watch_cache: dict[str, tuple[float, list[dict]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._play_lock = asyncio.Lock()
        self._prefetch_task: asyncio.Task | None = None
        self._deferred_task: asyncio.Task | None = None
        self._playback_gen: int = 0
        self._advance_inflight: bool = False
        self._last_scheduler: Any = None
        YT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        for stale in list(YT_CACHE_DIR.glob("*.tmp.mp3")) + list(YT_CACHE_DIR.glob("*.src*")):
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

    async def _ytdlp_search_fallback(self, query: str, limit: int = 5, prefix: str = "ytsearch") -> list[dict]:
        """Run yt-dlp playlist search (direct first, proxy fallback if needed)."""
        attempts = [False, True] if YT_PROXY else [False]
        for use_proxy in attempts:
            cmd = ["yt-dlp", "--no-warnings", "--dump-single-json", "--flat-playlist"]
            if use_proxy and YT_PROXY:
                cmd.extend(["--proxy", YT_PROXY])
            cmd.append(f"{prefix}{limit}:{query}")
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
                if proc.returncode != 0 or not stdout:
                    continue
                data = json.loads(stdout.decode("utf-8", errors="ignore"))
                out: list[dict] = []
                for ent in data.get("entries") or []:
                    raw_id = str(ent.get("id") or "").strip()
                    src_url = str(ent.get("webpage_url") or ent.get("url") or "").strip()
                    if prefix == "scsearch":
                        if not src_url.startswith("http"):
                            continue
                        vid = "sc_" + hashlib.sha1(src_url.encode("utf-8")).hexdigest()[:12]
                    else:
                        vid = raw_id
                    if not vid or not VALID_VID_RE.match(vid):
                        continue
                    dur = int(ent.get("duration") or 0)
                    out.append({
                        "video_id": vid,
                        "source_url": src_url if prefix == "scsearch" else "",
                        "title": str(ent.get("title") or "").strip(),
                        "artist": str(ent.get("uploader") or ent.get("channel") or "").strip(),
                        "duration": f"{dur // 60}:{dur % 60:02d}" if dur else "",
                        "duration_sec": dur,
                        "thumb": str(ent.get("thumbnail") or ""),
                    })
                if out:
                    return out
            except Exception as e:
                _LOGGER.warning("yt-dlp %s fallback error (proxy=%s): %s", prefix, use_proxy, e)
        return []

    async def search_tracks(self, query: str, db: JarvisDB | None = None, limit: int = 8) -> list[dict]:
        q = resolve_artist_query((query or "").strip(), db=db)
        if not q or q.lower() in _GENERIC_MUSIC_QUERIES:
            if db:
                liked = db.list_liked_tracks(limit=15)
                if liked:
                    pick = random.choice(liked)
                    q = f"{pick.get('artist', '')} {pick.get('title', '')}".strip()
            if not q or q.lower() in _GENERIC_MUSIC_QUERIES:
                q = random.choice(_DEFAULT_DISCOVERY_QUERIES)

        cache_key = f"{q.lower()}|{int(limit)}"
        cached = self._search_cache.get(cache_key)
        if cached and (time.time() - cached[0]) < 43200.0 and cached[1]:
            tracks = list(cached[1])
        else:
            tracks = await asyncio.to_thread(_sync_ytm_search, q, limit)
            if not tracks:
                tracks = await self._ytdlp_search_fallback(q, limit=min(5, limit), prefix="ytsearch")
            if not tracks:
                tracks = await self._ytdlp_search_fallback(q, limit=min(5, limit), prefix="scsearch")
            if tracks:
                if len(self._search_cache) >= 100:
                    oldest_k = min(self._search_cache, key=lambda k: self._search_cache[k][0])
                    self._search_cache.pop(oldest_k, None)
                self._search_cache[cache_key] = (time.time(), list(tracks))

        disliked_titles, disliked_pairs = _get_disliked_sets(db)
        filtered = [t for t in tracks if not _is_disliked(t, disliked_titles, disliked_pairs)]
        return filtered or tracks

    async def ensure_track_mp3(self, video_id: str, source_url: str = "") -> Path:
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
            target_url = source_url if source_url.startswith("http") else f"https://music.youtube.com/watch?v={video_id}"
            src_tmpl = str(YT_CACHE_DIR / f"{video_id}.src.%(ext)s")
            t0 = time.monotonic()

            downloaded: Path | None = None
            last_err = ""
            # Direct download via yt-dlp FIRST (tight timeout so stalled direct connections fall back fast to proxy)
            used_proxy = False
            proxy_order = [False, True] if YT_PROXY else [False]
            for use_proxy in proxy_order:
                for stale in YT_CACHE_DIR.glob(f"{video_id}.src*"):
                    stale.unlink(missing_ok=True)
                dl_cmd = [
                    "yt-dlp",
                    "--no-playlist",
                    "--no-warnings",
                    "--socket-timeout", "8",
                    "--retries", "1",
                    "-f",
                    "bestaudio[abr<=128]/bestaudio/best",
                    "-o",
                    src_tmpl,
                    target_url,
                ]
                if use_proxy and YT_PROXY:
                    dl_cmd[1:1] = ["--proxy", YT_PROXY]
                proc = await asyncio.create_subprocess_exec(
                    *dl_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                try:
                    _, stderr = await asyncio.wait_for(proc.communicate(), timeout=12.0 if not use_proxy else 25.0)
                except asyncio.TimeoutError:
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
                    last_err = f"yt-dlp timeout (proxy={use_proxy})"
                    _LOGGER.warning("%s for %s", last_err, video_id)
                    continue
                cands = [p for p in YT_CACHE_DIR.glob(f"{video_id}.src*") if p.is_file() and not p.name.endswith(".part") and p.stat().st_size > 2048]
                if proc.returncode == 0 and cands:
                    downloaded = cands[0]
                    used_proxy = use_proxy
                    break
                last_err = stderr.decode("utf-8", errors="ignore")[:300]

            if downloaded is None:
                raise RuntimeError(f"yt-dlp download failed: {last_err}")

            tmp_mp3 = YT_CACHE_DIR / f"{video_id}.tmp.mp3"
            final_mp3 = YT_CACHE_DIR / f"{video_id}.mp3"
            try:
                ff_cmd = [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-i", str(downloaded),
                    "-vn", "-acodec", "libmp3lame", "-ar", "48000", "-ac", "1", "-ab", "128k",
                    str(tmp_mp3),
                ]
                ff_proc = await asyncio.create_subprocess_exec(
                    *ff_cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, ff_err = await asyncio.wait_for(ff_proc.communicate(), timeout=60.0)
                if ff_proc.returncode != 0 or not tmp_mp3.is_file() or tmp_mp3.stat().st_size < 2048:
                    tmp_mp3.unlink(missing_ok=True)
                    err_txt = ff_err.decode("utf-8", errors="ignore")[:300]
                    raise RuntimeError(f"ffmpeg encode failed ({ff_proc.returncode}): {err_txt}")
                os.replace(tmp_mp3, final_mp3)
            finally:
                downloaded.unlink(missing_ok=True)

            self._trim_cache(keep_vid=video_id)
            _LOGGER.info(
                "Cached audio MP3 %s (%.1f KB, proxy=%s) in %.2fs",
                video_id,
                final_mp3.stat().st_size / 1024.0,
                used_proxy,
                time.monotonic() - t0,
            )
            return final_mp3

    def _schedule_prefetch(self, next_idx: int) -> None:
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        if 0 <= next_idx < len(self.queue):
            tr = self.queue[next_idx]
            vid = tr["video_id"]
            if self.get_cache_file(vid) is None and not str(vid).startswith("rad_"):
                async def _job() -> None:
                    try:
                        await asyncio.sleep(1.5)
                        await self.ensure_track_mp3(vid, source_url=str(tr.get("source_url") or ""))
                    except asyncio.CancelledError:
                        return
                    except Exception as e:
                        _LOGGER.debug("YT prefetch skipped for %s: %s", vid, e)

                self._prefetch_task = asyncio.create_task(_job())

    async def _send_to_ha(self, track: dict, scheduler: Any, entity_id: str, start_sec: float = 0.0) -> None:
        vid = track["video_id"]
        if self.is_radio or str(vid).startswith("rad_"):
            stream_url = f"{JARVIS_PUBLIC_URL}/media/radio/stream/{vid}.mp3"
        else:
            q_start = f"?start={int(start_sec)}" if start_sec >= 5.0 else ""
            stream_url = f"{JARVIS_PUBLIC_URL}/media/yt/file/{vid}.mp3{q_start}"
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

    def _cancel_deferred(self) -> int:
        self._playback_gen += 1
        if self._deferred_task and not self._deferred_task.done():
            self._deferred_task.cancel()
        return self._playback_gen

    def _schedule_deferred_send(
        self,
        track: dict,
        scheduler: Any,
        entity_id: str,
        satellite_entity_id: str | None,
        gen: int,
        start_sec: float = 0.0,
    ) -> None:
        sat_eid = (satellite_entity_id or "").strip() or DEFAULT_SATELLITE

        async def _runner() -> None:
            try:
                t0 = time.monotonic()
                await asyncio.sleep(0.55)
                saw_tts = False
                while time.monotonic() - t0 < 7.5:
                    if not self.active or self.paused or self._playback_gen != gen:
                        return
                    sat_st, mp_st = await asyncio.gather(
                        scheduler._ha_get(f"/api/states/{sat_eid}"),
                        scheduler._ha_get(f"/api/states/{entity_id}"),
                        return_exceptions=True,
                    )
                    s_state = str(sat_st.get("state") or "") if isinstance(sat_st, dict) else ""
                    m_state = str(mp_st.get("state") or "") if isinstance(mp_st, dict) else ""
                    speaking_now = (s_state in ("responding", "listening")) or (m_state == "announcing")
                    if speaking_now:
                        saw_tts = True
                    elif saw_tts:
                        await asyncio.sleep(0.08)
                        break
                    elif time.monotonic() - t0 >= 2.8:
                        break
                    await asyncio.sleep(0.15)

                if not self.active or self.paused or self._playback_gen != gen:
                    return
                await self._send_to_ha(track, scheduler, entity_id, start_sec=start_sec)
                self.started_at = time.time() - max(0.0, start_sec)
            except asyncio.CancelledError:
                return
            except Exception as e:
                _LOGGER.warning("Deferred media start error: %s", e)

        self._deferred_task = asyncio.create_task(_runner())

    async def _play_index(
        self,
        idx: int,
        scheduler: Any,
        db: JarvisDB | None,
        defer_after_tts: bool = False,
        satellite_entity_id: str | None = None,
        start_sec: float = 0.0,
    ) -> dict:
        if not (0 <= idx < len(self.queue)):
            return {"ok": False, "error": "Очередь YouTube Music пуста"}
        self._last_scheduler = scheduler
        track = self.queue[idx]
        gen = self._cancel_deferred()
        await self.ensure_track_mp3(track["video_id"], source_url=str(track.get("source_url") or ""))
        if self._playback_gen != gen:
            return {"ok": False, "error": "Воспроизведение отменено"}
        self.index = idx
        self.active = True
        self.is_radio = False
        self.paused = False
        self.stopped_position_sec = 0.0
        self.started_at = time.time() + (10.0 if defer_after_tts else -max(0.0, start_sec))
        self.idle_since = 0.0
        if defer_after_tts:
            self._schedule_deferred_send(track, scheduler, self.entity_id, satellite_entity_id, gen, start_sec=start_sec)
        else:
            await self._send_to_ha(track, scheduler, self.entity_id, start_sec=start_sec)
        asyncio.create_task(self.sync_oled(scheduler))
        if not track.get("source_url"):
            await self._extend_queue_if_needed(db)
        self._schedule_prefetch(self.index + 1)
        return {
            "ok": True,
            "track": track,
            "entity_id": self.entity_id,
            "queue_len": len(self.queue),
            "index": self.index,
        }

    @staticmethod
    def _probe_stream_url(url: str, timeout: float = 3.0) -> bool:
        if not url or not url.startswith("http"):
            return False
        try:
            pr = urllib.request.Request(url, headers={"User-Agent": "VLC/3.0"})
            with urllib.request.urlopen(pr, timeout=timeout) as resp:
                return resp.status < 400 and len(resp.read(256)) > 0
        except Exception:
            return False

    def _search_radiobrowser_sync(self, search_terms: list[str]) -> dict | None:
        mirrors = (
            "https://de1.api.radio-browser.info",
            "https://fr1.api.radio-browser.info",
            "https://nl1.api.radio-browser.info",
        )
        for term in search_terms:
            t = term.strip()
            if not t:
                continue
            for base in mirrors:
                try:
                    api = f"{base}/json/stations/search?name={quote(t)}&limit=8&order=votes&reverse=true&hidebroken=true"
                    req = urllib.request.Request(api, headers={"User-Agent": "Jarvis/1.0"})
                    data = json.loads(urllib.request.urlopen(req, timeout=4.5).read().decode("utf-8", "ignore"))
                    if not isinstance(data, list) or not data:
                        continue
                    for st in data:
                        u = str(st.get("url_resolved") or st.get("url") or "").strip()
                        if self._probe_stream_url(u, timeout=3.0):
                            nm = str(st.get("name") or t).strip()[:60]
                            rid = "rad_" + hashlib.sha1(u.encode("utf-8")).hexdigest()[:10]
                            return {"id": rid, "name": nm, "url": u}
                except Exception as e:
                    _LOGGER.debug("RadioBrowser mirror %s err (%s): %s", base, t, e)
                    continue
        return None

    def _resolve_radio_sync(self, query: str) -> dict | None:
        q = re.sub(r"\s+", " ", (query or "").lower().replace("ё", "е")).strip()
        if not q:
            q = "радио рекорд"

        # 1. Check live cache (6h TTL, re-probed before use)
        cached = self._resolved_radio_cache.get(q)
        if cached and (time.time() - cached[0]) < 21600:
            if self._probe_stream_url(cached[1]["url"], timeout=2.5):
                return cached[1]
            self._resolved_radio_cache.pop(q, None)

        # 2. Match known presets and verify liveness; if dead/changed, auto-fallback to RadioBrowser
        search_terms: list[str] = [q]
        for name, kws, url in RADIO_PRESETS:
            if any(kw in q for kw in kws):
                if self._probe_stream_url(url, timeout=2.8):
                    rid = "rad_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
                    station = {"id": rid, "name": name, "url": url}
                    self._resolved_radio_cache[q] = (time.time(), station)
                    return station
                _LOGGER.warning("Radio preset URL unreachable (%s: %s), auto-resolving via RadioBrowser", name, url)
                for kw in kws:
                    if kw not in search_terms:
                        search_terms.append(kw)
                if name.lower() not in search_terms:
                    search_terms.insert(0, name)
                break

        # 3. Dynamic multi-mirror RadioBrowser lookup + live stream probe
        found = self._search_radiobrowser_sync(search_terms)
        if found:
            self._resolved_radio_cache[q] = (time.time(), found)
            return found
        return None

    async def play_radio(
        self,
        query: str,
        scheduler: Any,
        entity_id: str | None = None,
        defer_after_tts: bool = False,
        satellite_entity_id: str | None = None,
    ) -> dict:
        async with self._play_lock:
            station = await asyncio.to_thread(self._resolve_radio_sync, query)
            if not station:
                return {"ok": False, "speech": f"Не удалось найти живой поток радио «{query}»."}
            gen = self._cancel_deferred()
            target_eid = (entity_id or "").strip() or DEFAULT_MEDIA_PLAYER
            self._last_scheduler = scheduler
            self.entity_id = target_eid
            self.last_query = query
            self.radio_streams[station["id"]] = station
            track = {
                "video_id": station["id"],
                "title": station["name"],
                "artist": "Радио",
                "thumb": "",
                "radio_url": station["url"],
            }
            self.queue = [track]
            self.index = 0
            self.active = True
            self.is_radio = True
            self.paused = False
            self.started_at = time.time() + (10.0 if defer_after_tts else 0.0)
            self.idle_since = 0.0

            stream_url = f"{JARVIS_PUBLIC_URL}/media/radio/stream/{station['id']}.mp3"
            payload = {
                "entity_id": target_eid,
                "media_content_id": stream_url,
                "media_content_type": "music",
                "extra": {
                    "title": station["name"],
                    "metadata": {"title": station["name"], "artist": "Радио", "metadataType": 3},
                },
            }
            if defer_after_tts:
                sat_eid = (satellite_entity_id or "").strip() or DEFAULT_SATELLITE

                async def _send_radio_deferred() -> None:
                    try:
                        t0 = time.monotonic()
                        await asyncio.sleep(0.55)
                        saw_tts = False
                        while time.monotonic() - t0 < 7.5:
                            if not self.active or self.paused or self._playback_gen != gen:
                                return
                            sat_st, mp_st = await asyncio.gather(
                                scheduler._ha_get(f"/api/states/{sat_eid}"),
                                scheduler._ha_get(f"/api/states/{target_eid}"),
                                return_exceptions=True,
                            )
                            s_state = str(sat_st.get("state") or "") if isinstance(sat_st, dict) else ""
                            m_state = str(mp_st.get("state") or "") if isinstance(mp_st, dict) else ""
                            if s_state in ("responding", "listening") or m_state == "announcing":
                                saw_tts = True
                            elif saw_tts:
                                await asyncio.sleep(0.08)
                                break
                            elif time.monotonic() - t0 >= 2.8:
                                break
                            await asyncio.sleep(0.15)
                        if not self.active or self.paused or self._playback_gen != gen:
                            return
                        res = await scheduler._ha_post("/api/services/media_player/play_media", payload)
                        if res is None:
                            await scheduler._ha_post(
                                "/api/services/media_player/play_media",
                                {"entity_id": target_eid, "media_content_id": stream_url, "media_content_type": "music"},
                            )
                        self.started_at = time.time()
                    except asyncio.CancelledError:
                        return

                self._deferred_task = asyncio.create_task(_send_radio_deferred())
            else:
                res = await scheduler._ha_post("/api/services/media_player/play_media", payload)
                if res is None:
                    await scheduler._ha_post(
                        "/api/services/media_player/play_media",
                        {"entity_id": target_eid, "media_content_id": stream_url, "media_content_type": "music"},
                    )
            asyncio.create_task(self.sync_oled(scheduler))
            return {"ok": True, "station": station, "speech": f"Включаю радио «{station['name']}»."}

    def get_radio_stream(self, radio_id: str) -> dict | None:
        return self.radio_streams.get(radio_id)

    async def play_query(
        self,
        query: str,
        scheduler: Any,
        db: JarvisDB | None = None,
        entity_id: str | None = None,
        defer_after_tts: bool = False,
        satellite_entity_id: str | None = None,
    ) -> dict:
        async with self._play_lock:
            target_eid = (entity_id or "").strip() or DEFAULT_MEDIA_PLAYER
            self.entity_id = target_eid
            self.last_query = resolve_artist_query((query or "").strip(), db=db)

            results = await self.search_tracks(self.last_query, db=db, limit=8)
            if not results:
                return {"ok": False, "speech": "Не нашёл подходящих треков на YouTube Music."}

            disliked_titles, disliked_pairs = _get_disliked_sets(db)
            seed = results[0]
            svid = seed["video_id"]
            wc = self._watch_cache.get(svid)
            if wc and (time.time() - wc[0]) < 43200.0 and wc[1]:
                watch = list(wc[1])
            else:
                watch = await asyncio.to_thread(_sync_ytm_watch, svid, 15)
                if watch:
                    if len(self._watch_cache) >= 60:
                        oldest_w = min(self._watch_cache, key=lambda k: self._watch_cache[k][0])
                        self._watch_cache.pop(oldest_w, None)
                    self._watch_cache[svid] = (time.time(), list(watch))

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
                    res = await self._play_index(
                        attempt_idx,
                        scheduler,
                        db,
                        defer_after_tts=defer_after_tts,
                        satellite_entity_id=satellite_entity_id,
                    )
                    if res.get("ok"):
                        tr = res["track"]
                        disp = f"{tr['artist']} — {tr['title']}" if tr.get("artist") else tr["title"]
                        res["speech"] = f"Включаю на YouTube Music: {disp}."
                        return res
                except Exception as e:
                    last_err = str(e)
                    _LOGGER.warning("YT play attempt %d failed (%s): %s", attempt_idx, self.queue[attempt_idx].get("video_id"), e)

            # Fallback to SoundCloud via yt-dlp when YouTube blocks all candidates
            sc_tracks = await self._ytdlp_search_fallback(self.last_query or "electronic mix", limit=3, prefix="scsearch")
            if sc_tracks:
                self.queue = sc_tracks
                for attempt_idx in range(len(self.queue)):
                    try:
                        res = await self._play_index(
                            attempt_idx,
                            scheduler,
                            db,
                            defer_after_tts=defer_after_tts,
                            satellite_entity_id=satellite_entity_id,
                        )
                        if res.get("ok"):
                            tr = res["track"]
                            disp = f"{tr['artist']} — {tr['title']}" if tr.get("artist") else tr["title"]
                            res["speech"] = f"Включаю: {disp}."
                            return res
                    except Exception as e:
                        last_err = str(e)

            self.active = False
            return {"ok": False, "speech": f"Не удалось загрузить аудио: {last_err[:120]}"}

    async def queue_query(
        self,
        query: str,
        scheduler: Any,
        db: JarvisDB | None = None,
        entity_id: str | None = None,
    ) -> dict:
        """Insert a requested track right after the current playing track (or start playing if idle)."""
        if not self.active or not self.queue:
            return await self.play_query(query, scheduler, db, entity_id=entity_id)

        results = await self.search_tracks((query or "").strip(), db=db, limit=4)
        if not results:
            return {"ok": False, "speech": "Не нашёл подходящего трека для очереди."}
        nxt = results[0]
        async with self._play_lock:
            insert_at = min(len(self.queue), max(0, self.index + 1))
            self.queue = [t for t in self.queue if t.get("video_id") != nxt.get("video_id")]
            insert_at = min(len(self.queue), max(0, self.index + 1))
            self.queue.insert(insert_at, nxt)
            self._schedule_prefetch(insert_at)
        disp = f"{nxt['artist']} — {nxt['title']}" if nxt.get("artist") else nxt["title"]
        return {"ok": True, "track": nxt, "speech": f"Добавил следующим в очередь: {disp}."}

    async def play_similar(
        self,
        scheduler: Any,
        db: JarvisDB | None = None,
        seed_query: str = "",
        entity_id: str | None = None,
    ) -> dict:
        """Start a radio mix of tracks similar to the currently playing track (or seed query)."""
        seed_track = (
            self.queue[self.index]
            if self.queue and 0 <= self.index < len(self.queue)
            else None
        )
        if not seed_track or not seed_track.get("video_id"):
            fallback_q = (seed_query or self.last_query or "").strip()
            if fallback_q:
                return await self.play_query(f"{fallback_q} mix", scheduler, db, entity_id=entity_id)
            return {"ok": False, "speech": "Сейчас ничего не играет, чтобы подобрать похожее."}

        async with self._play_lock:
            target_eid = (entity_id or "").strip() or self.entity_id or DEFAULT_MEDIA_PLAYER
            self.entity_id = target_eid
            watch = await asyncio.to_thread(_sync_ytm_watch, seed_track["video_id"], 18)
            disliked_titles, disliked_pairs = _get_disliked_sets(db)
            candidates: list[dict] = []
            seen_vids = {seed_track["video_id"]}
            for item in watch:
                vid = item.get("video_id")
                if not vid or vid in seen_vids or _is_disliked(item, disliked_titles, disliked_pairs):
                    continue
                seen_vids.add(vid)
                candidates.append(item)

            if not candidates:
                artist = (seed_track.get("artist") or seed_track.get("title") or "").strip()
                if artist:
                    results = await self.search_tracks(f"{artist} similar mix", db=db, limit=8)
                    candidates = [
                        r for r in results
                        if r.get("video_id") not in seen_vids and not _is_disliked(r, disliked_titles, disliked_pairs)
                    ]

            if not candidates:
                return {"ok": False, "speech": "Не удалось подобрать похожие треки."}

            self.queue = candidates
            last_err = ""
            for attempt_idx in range(min(3, len(self.queue))):
                try:
                    res = await self._play_index(attempt_idx, scheduler, db)
                    if res.get("ok"):
                        tr = res["track"]
                        disp = f"{tr['artist']} — {tr['title']}" if tr.get("artist") else tr["title"]
                        seed_name = seed_track.get("title") or "текущий трек"
                        res["speech"] = f"Подобрал похожее на «{seed_name}»: {disp}."
                        return res
                except Exception as e:
                    last_err = str(e)
                    _LOGGER.warning("YT similar play attempt %d failed: %s", attempt_idx, e)

            self.active = False
            return {"ok": False, "speech": f"Не удалось запустить похожую музыку: {last_err[:120]}"}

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
                        # Switch silently — the round GC9A01 display shows the new track immediately.
                        res["speech"] = ""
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
                # Switch silently — the round GC9A01 display shows the track immediately.
                res["speech"] = ""
            return res

    async def play_restart(self, scheduler: Any, db: JarvisDB | None = None) -> dict:
        async with self._play_lock:
            if not self.queue or not (0 <= self.index < len(self.queue)):
                return {"ok": False, "speech": "Сейчас ничего не играет."}
            res = await self._play_index(self.index, scheduler, db)
            if res.get("ok"):
                res["speech"] = ""
            return res

    def can_resume(self, max_age_sec: float = 1800.0) -> bool:
        if not (self.queue and 0 <= self.index < len(self.queue)):
            return False
        if self.active and self.paused:
            return True
        if not self.active and self.stopped_at > 0 and (time.time() - self.stopped_at) <= max_age_sec:
            return True
        return False

    async def resume(
        self,
        scheduler: Any,
        db: JarvisDB | None = None,
        entity_id: str | None = None,
        defer_after_tts: bool = False,
        satellite_entity_id: str | None = None,
        max_age_sec: float = 1800.0,
    ) -> dict:
        async with self._play_lock:
            target_eid = (entity_id or "").strip() or self.entity_id or DEFAULT_MEDIA_PLAYER
            if not (self.queue and 0 <= self.index < len(self.queue)):
                return {"ok": False, "resumed": False, "speech": "Сейчас нечего продолжать — включите трек или радио."}

            tr = self.queue[self.index]
            disp = f"{tr['artist']} — {tr['title']}" if tr.get("artist") else str(tr.get("title") or "музыку")

            # Case 1: Active paused track -> unpause cleanly
            if self.active and self.paused:
                self.paused = False
                self.stopped_at = 0.0
                self.idle_since = 0.0
                st = await scheduler._ha_get(f"/api/states/{target_eid}")
                if isinstance(st, dict) and st.get("state") == "paused":
                    await scheduler._ha_post("/api/services/media_player/media_play", {"entity_id": target_eid})
                    return {"ok": True, "resumed": True, "track": tr, "speech": f"Продолжаю: {disp}."}
                # Speaker dropped to idle while paused -> re-send cached track or radio stream
                if self.is_radio:
                    return await self._resume_radio_unlocked(tr, scheduler, target_eid, defer_after_tts, satellite_entity_id)
                res = await self._play_index(self.index, scheduler, db, defer_after_tts=defer_after_tts, satellite_entity_id=satellite_entity_id)
                if res.get("ok"):
                    res["resumed"] = True
                    res["speech"] = f"Продолжаю: {disp}."
                return res

            # Case 2: Stopped recently (within 30 min window) -> restore exact track/radio & queue from saved second
            if not self.active and self.stopped_at > 0 and (time.time() - self.stopped_at) <= max_age_sec:
                self.entity_id = target_eid
                self.stopped_at = 0.0
                resume_sec = float(self.stopped_position_sec or 0.0)
                if self.is_radio:
                    return await self._resume_radio_unlocked(tr, scheduler, target_eid, defer_after_tts, satellite_entity_id)
                res = await self._play_index(
                    self.index,
                    scheduler,
                    db,
                    defer_after_tts=defer_after_tts,
                    satellite_entity_id=satellite_entity_id,
                    start_sec=resume_sec,
                )
                if res.get("ok"):
                    res["resumed"] = True
                    res["resume_sec"] = int(resume_sec)
                    if resume_sec >= 5.0:
                        mm, ss = divmod(int(resume_sec), 60)
                        res["speech"] = f"Продолжаю с {mm}:{ss:02d}: {disp}."
                    else:
                        res["speech"] = f"Продолжаю: {disp}."
                return res

            # Case 3: Already playing
            if self.active and not self.paused:
                return {"ok": True, "resumed": False, "track": tr, "speech": f"Уже играет: {disp}."}

            return {"ok": False, "resumed": False, "speech": "Нечего продолжать — пауза была слишком давно."}

    async def _resume_radio_unlocked(
        self,
        tr: dict,
        scheduler: Any,
        target_eid: str,
        defer_after_tts: bool,
        satellite_entity_id: str | None,
    ) -> dict:
        rid = str(tr.get("video_id") or "")
        if rid and tr.get("radio_url"):
            self.radio_streams[rid] = {"id": rid, "name": tr.get("title") or "Радио", "url": tr["radio_url"]}
        gen = self._cancel_deferred()
        self.active = True
        self.is_radio = True
        self.paused = False
        self.started_at = time.time() + (10.0 if defer_after_tts else 0.0)
        self.idle_since = 0.0
        stream_url = f"{JARVIS_PUBLIC_URL}/media/radio/stream/{rid}.mp3"
        payload = {
            "entity_id": target_eid,
            "media_content_id": stream_url,
            "media_content_type": "music",
            "extra": {
                "title": tr.get("title") or "Радио",
                "metadata": {"title": tr.get("title") or "Радио", "artist": "Радио", "metadataType": 3},
            },
        }
        if defer_after_tts:
            self._schedule_deferred_send(tr, scheduler, target_eid, satellite_entity_id, gen)
        else:
            await scheduler._ha_post("/api/services/media_player/play_media", payload)
        asyncio.create_task(self.sync_oled(scheduler))
        return {"ok": True, "resumed": True, "track": tr, "speech": f"Продолжаю радио «{tr.get('title') or 'Радио'}»."}

    def stop(self) -> None:
        self._cancel_deferred()
        if self.active and self.queue and 0 <= self.index < len(self.queue):
            tr = self.queue[self.index]
            now_ts = time.time()
            self.stopped_at = now_ts
            if not self.is_radio and self.started_at > 0 and self.started_at <= now_ts:
                elapsed = max(0.0, now_ts - self.started_at)
                dur = float(tr.get("duration_sec") or 0.0)
                if dur > 10.0:
                    elapsed = min(elapsed, dur - 5.0)
                self.stopped_position_sec = elapsed
            elif self.is_radio:
                self.stopped_position_sec = 0.0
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
            if paused:
                self._cancel_deferred()
            self.paused = bool(paused)
            if paused:
                self.idle_since = 0.0

    def status(self) -> dict:
        tr = self.current_track()
        return {
            "active": self.active,
            "paused": self.paused,
            "can_resume": self.can_resume(),
            "stopped_position_sec": int(self.stopped_position_sec) if self.stopped_position_sec >= 5.0 else 0,
            "is_radio": self.is_radio,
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

        if self.is_radio:
            if state in ("idle", "off", "standby"):
                if self.idle_since <= 0.0:
                    self.idle_since = now
                elif now - self.idle_since >= 10.0:
                    self.stop()
            else:
                self.idle_since = 0.0
            return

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
