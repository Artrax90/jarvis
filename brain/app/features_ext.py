"""Music DJ, Intercom Broadcast, Acoustic Guard, and Voice Routines helpers for jarvis-brain."""

import asyncio
from collections import OrderedDict
import json
import logging
import os
import re
import time
import uuid

import aiohttp

from .db import JarvisDB
from .memory_ai import llm_generate_text
from .ru_nlp import extract_hhmm
from .scheduler import DEFAULT_MEDIA_PLAYER, DEFAULT_SATELLITE, HA_TOKEN, HA_URL, JarvisScheduler
from .web_api import GEMINI_PROXY, get_effective_secret
from .yt_music import yt_music

_LOGGER = logging.getLogger("jarvis_brain.features_ext")
JARVIS_PUBLIC_URL = os.environ.get("JARVIS_PUBLIC_URL", "http://192.168.1.141:8787").rstrip("/")

_INTERCOM_CLIPS: OrderedDict[str, bytes] = OrderedDict()
_VOL_OVERRIDE: tuple[int, float] | None = None


def get_intercom_clip(clip_id: str) -> bytes | None:
    return _INTERCOM_CLIPS.get(clip_id)


async def convert_and_broadcast_audio(
    raw_audio: bytes,
    scheduler: JarvisScheduler,
    mp_entity: str | None = None,
) -> dict:
    """Transcode uploaded audio (OGG/WebM/WAV) to WAV and play on the home speaker."""
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-i", "pipe:0", "-ar", "22050", "-ac", "1", "-f", "wav", "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    wav_bytes, _ = await asyncio.wait_for(proc.communicate(raw_audio), timeout=15.0)
    if not wav_bytes or len(wav_bytes) < 100:
        return {"ok": False, "error": "Не удалось декодировать аудио"}

    clip_id = uuid.uuid4().hex[:12]
    _INTERCOM_CLIPS[clip_id] = wav_bytes
    while len(_INTERCOM_CLIPS) > 12:
        _INTERCOM_CLIPS.popitem(last=False)

    url = f"{JARVIS_PUBLIC_URL}/api/intercom/clip/{clip_id}.wav"
    target_mp = mp_entity or DEFAULT_MEDIA_PLAYER
    await scheduler._ha_post(
        "/api/services/media_player/play_media",
        {"entity_id": target_mp, "media_content_id": url, "media_content_type": "music", "announce": True},
    )
    return {"ok": True, "clip_id": clip_id, "bytes": len(wav_bytes)}


async def broadcast_tts_text(text: str, scheduler: JarvisScheduler) -> dict:
    """Announce a spoken intercom message on the home speaker."""
    clean = (text or "").strip()
    if not clean:
        return {"ok": False, "error": "Пустое сообщение"}
    await scheduler._announce_with_optional_volume(DEFAULT_SATELLITE, DEFAULT_MEDIA_PLAYER, message=clean)
    return {"ok": True, "text": clean}


async def get_now_playing(scheduler: JarvisScheduler) -> dict:
    """Inspect HA media players and active YouTube Music session, returning track metadata."""
    yt_st = yt_music.status()
    states = await scheduler._ha_get("/api/states")

    def _eff_vol(raw_vol: float | None) -> int:
        if _VOL_OVERRIDE and (time.time() - _VOL_OVERRIDE[1]) < 5.0:
            return _VOL_OVERRIDE[0]
        return round(float(raw_vol) * 100) if raw_vol is not None else 70

    if not isinstance(states, list):
        tr = yt_st.get("track") or {}
        return {
            "entity_id": yt_st.get("entity_id") or DEFAULT_MEDIA_PLAYER,
            "state": "paused" if yt_st.get("paused") else ("playing" if yt_st.get("active") else "unknown"),
            "title": tr.get("title", "") if yt_st.get("active") else "",
            "artist": tr.get("artist", "") if yt_st.get("active") else "",
            "album": "YouTube Music" if yt_st.get("active") else "",
            "thumb": tr.get("thumb", "") if yt_st.get("active") else "",
            "source": "youtube_music" if yt_st.get("active") else "",
            "up_next": yt_st.get("up_next") if yt_st.get("active") else None,
            "volume_pct": _eff_vol(None),
        }

    mass_eid = await scheduler._find_mass_player_entity(DEFAULT_MEDIA_PLAYER)
    cands: list[str] = []
    if yt_st.get("active") and yt_st.get("entity_id"):
        cands.append(str(yt_st["entity_id"]))
    if DEFAULT_MEDIA_PLAYER not in cands:
        cands.append(DEFAULT_MEDIA_PLAYER)
    if mass_eid and mass_eid not in cands:
        cands.append(mass_eid)

    chosen = None
    for eid in cands:
        st = next((s for s in states if s.get("entity_id") == eid), None)
        if st and st.get("state") in ("playing", "paused", "buffering"):
            if st.get("state") == "playing" and not scheduler._is_music_playback(st):
                continue
            chosen = st
            break
    if chosen is None:
        chosen = next((s for s in states if s.get("entity_id") == cands[0]), None)

    speaker_st = next((s for s in states if s.get("entity_id") == DEFAULT_MEDIA_PLAYER), None)
    speaker_vol = ((speaker_st or {}).get("attributes") or {}).get("volume_level")

    if not chosen:
        return {"entity_id": DEFAULT_MEDIA_PLAYER, "state": "idle", "title": "", "artist": "", "volume_pct": _eff_vol(speaker_vol)}

    attrs = chosen.get("attributes") or {}
    eff_state = str(chosen.get("state") or "idle")
    if eff_state == "playing" and not scheduler._is_music_playback(chosen):
        eff_state = "idle"
    vol = speaker_vol if speaker_vol is not None else attrs.get("volume_level")
    title = str(attrs.get("media_title") or "") if eff_state != "idle" else ""
    artist = str(attrs.get("media_artist") or "") if eff_state != "idle" else ""
    album = str(attrs.get("media_album_name") or "") if eff_state != "idle" else ""
    thumb = ""
    source = ""
    up_next = None

    # Keep YouTube Music metadata steady across buffering, TTS overlays, and track switches.
    if yt_st.get("active") and yt_st.get("track"):
        tr = yt_st["track"]
        eff_state = "paused" if yt_st.get("paused") else "playing"
        if not title or title.startswith("http") or "/media/yt/" in title:
            title = tr.get("title", "")
        if not artist:
            artist = tr.get("artist", "")
        if not album:
            album = "YouTube Music"
        thumb = tr.get("thumb", "")
        source = "youtube_music"
        up_next = yt_st.get("up_next")

    return {
        "entity_id": yt_st.get("entity_id") if yt_st.get("active") else chosen.get("entity_id"),
        "state": eff_state,
        "title": title,
        "artist": artist,
        "album": album,
        "thumb": thumb,
        "source": source,
        "up_next": up_next,
        "volume_pct": _eff_vol(vol),
    }


async def control_media_player(
    action: str,
    scheduler: JarvisScheduler,
    db: JarvisDB,
    volume_pct: int | None = None,
) -> dict:
    """Control playback (YouTube Music or HA/MA) and persist track likes/dislikes."""
    global _VOL_OVERRIDE
    np = await get_now_playing(scheduler)
    eid = np["entity_id"] or DEFAULT_MEDIA_PLAYER

    if action in ("toggle_play", "play_pause", "pause", "resume"):
        is_paused = yt_music.paused if yt_music.active else (np["state"] == "paused")
        want_pause = True if action == "pause" else (False if action == "resume" else (not is_paused))
        if yt_music.active:
            yt_music.set_paused(want_pause)
        svc = "media_pause" if want_pause else "media_play"
        await scheduler._ha_post(f"/api/services/media_player/{svc}", {"entity_id": eid})
        return {"ok": True, "speech": "Поставил на паузу." if want_pause else "Продолжаю воспроизведение."}

    if action == "stop":
        yt_music.stop()
        await yt_music.sync_oled(scheduler)
        await scheduler._ha_post("/api/services/media_player/media_stop", {"entity_id": DEFAULT_MEDIA_PLAYER})
        if eid != DEFAULT_MEDIA_PLAYER:
            await scheduler._ha_post("/api/services/media_player/media_stop", {"entity_id": eid})
        return {"ok": True, "speech": "Остановил музыку."}

    if action == "next":
        if yt_music.active:
            return await yt_music.play_next(scheduler, db)
        await scheduler._ha_post("/api/services/media_player/media_next_track", {"entity_id": eid})
        return {"ok": True, "speech": "Переключил на следующий трек."}

    if action == "prev":
        if yt_music.active:
            return await yt_music.play_prev(scheduler, db)
        await scheduler._ha_post("/api/services/media_player/media_previous_track", {"entity_id": eid})
        return {"ok": True, "speech": "Вернул предыдущий трек."}

    if action == "volume" and volume_pct is not None:
        pct_i = max(0, min(100, round(float(volume_pct))))
        _VOL_OVERRIDE = (pct_i, time.time())
        v = round(pct_i / 100.0, 2)
        await scheduler._ha_post("/api/services/media_player/volume_set", {"entity_id": DEFAULT_MEDIA_PLAYER, "volume_level": v})
        if eid != DEFAULT_MEDIA_PLAYER:
            await scheduler._ha_post("/api/services/media_player/volume_set", {"entity_id": eid, "volume_level": v})
        return {"ok": True, "speech": f"Громкость {pct_i} процентов."}

    if action == "like":
        if not np["title"]:
            return {"ok": False, "speech": "Сейчас ничего не играет, чтобы поставить лайк."}
        saved = db.rate_track(np["title"], np["artist"], "like")
        desc = f"{np['artist']} — {np['title']}" if np["artist"] else np["title"]
        return {"ok": True, "track": saved, "speech": f"Запомнил в любимые: {desc}."}

    if action == "dislike":
        if np["title"]:
            db.rate_track(np["title"], np["artist"], "dislike")
        if yt_music.active:
            await yt_music.play_next(scheduler, db)
        else:
            await scheduler._ha_post("/api/services/media_player/media_next_track", {"entity_id": eid})
        return {"ok": True, "speech": "Пропускаю и больше не буду предлагать этот трек."}

    if action in ("play_liked", "play_favorites"):
        liked = db.list_liked_tracks(limit=15)
        if not liked:
            return {"ok": False, "speech": "Список любимых треков пока пуст. Скажите «лайкни этот трек» во время музыки."}
        import random

        pick = random.choice(liked)
        query = f"{pick['artist']} {pick['title']}".strip() if pick["artist"] else pick["title"]
        res = await yt_music.play_query(query, scheduler, db, entity_id=DEFAULT_MEDIA_PLAYER)
        if res.get("ok"):
            res["speech"] = f"Включаю из любимого: {query}."
            return res
        return {"ok": False, "speech": res.get("speech") or f"Не удалось включить {query}."}

    return {"ok": False, "speech": "Неизвестная команда плеера."}


async def create_voice_routine(text: str, db: JarvisDB, scheduler: JarvisScheduler) -> dict | None:
    """Parse recurring schedule or conditional 'If -> Then' rule and persist into voice_routines."""
    raw = (text or "").strip()
    low = raw.lower()

    # 1. Fast regex for recurring cron schedules: "каждый день / по будням / по выходным в ЧЧ:ММ <действие>"
    if re.search(r"\b(кажд\w*\s+(?:день|утро|вечер|будн\w*|выходн\w*|понедельник\w*|вторник\w*|сред\w*|четверг\w*|пятниц\w*|суббот\w*|воскресен\w*)|по\s+(?:будням|выходным))\b", low):
        hhmm_res = extract_hhmm(low)
        if hhmm_res:
            hhmm = f"{hhmm_res[0]:02d}:{hhmm_res[1]:02d}"
            weekdays = ""
            if "будн" in low:
                weekdays = "0,1,2,3,4"
            elif "выходн" in low:
                weekdays = "5,6"
            else:
                wd_map = {"понедельник": "0", "вторник": "1", "сред": "2", "четверг": "3", "пятниц": "4", "суббот": "5", "воскресен": "6"}
                found = [code for kw, code in wd_map.items() if kw in low]
                if found:
                    weekdays = ",".join(found)
            act = re.sub(
                r"^.*?\bв\s+\d{1,2}(?:[:.\s]\d{2}|(?:\s+час\w*)?(?:\s+\d{1,2}\s+минут\w*)?)\s*(?:—|-|,)?\s*",
                "",
                raw,
                flags=re.IGNORECASE,
            ).strip()
            act = re.sub(r"^(?:то\s+|мне\s+|пожалуйста\s+)+", "", act, flags=re.IGNORECASE).strip()
            if len(act) >= 3:
                spec = json.dumps({"hhmm": hhmm, "weekdays": weekdays}, ensure_ascii=False)
                rt = db.add_routine(raw[:90], "cron", spec, act)
                wd_txt = "по будням" if weekdays == "0,1,2,3,4" else ("по выходным" if weekdays == "5,6" else "каждый день")
                return {
                    "ok": True,
                    "routine": rt,
                    "speech": f"Создал постоянное правило: {wd_txt} в {hhmm} буду выполнять «{act}».",
                }

    # 2. Conditional "Когда <событие> ... то <действие>" -> extract HA entity trigger via Gemini
    if re.match(r"^(?:пожалуйста\s+|джарвис\s+)?(?:когда|если)\b", low) and re.search(
        r"\b(выключ\w*|включ\w*|откро\w*|закро\w*|приду|уйду|перестан\w*|станет)\b", low
    ):
        api_key = get_effective_secret(db, "llm_api_key")
        states = await scheduler._ha_get("/api/states") or []
        ent_summary = "\n".join(
            f"{s['entity_id']} ({(s.get('attributes') or {}).get('friendly_name', '')}) = {s.get('state')}"
            for s in states
            if isinstance(s, dict) and str(s.get("entity_id", "")).startswith(("switch.", "light.", "media_player.", "person.", "binary_sensor.", "climate."))
        )[:3500]
        prompt = (
            "Преобразуй пользовательское правило умного дома в строгий JSON без markdown:\n"
            f"Фраза: {raw}\n"
            f"Доступные сущности Home Assistant:\n{ent_summary}\n\n"
            "Формат JSON:\n"
            '{"title":"короткое название","entity_id":"switch.xxx","to_state":"off","after_hour":null,"before_hour":null,"action_text":"команда Джарвису на русском"}\n'
            "Ответь только JSON."
        )
        proxy_url = (db.get_setting("proxy_url") or GEMINI_PROXY or "").strip()
        try:
            txt = await llm_generate_text(
                prompt,
                json_mode=True,
                max_tokens=220,
                temperature=0.1,
                timeout_sec=10.0,
                gemini_key_override=api_key or None,
                proxy_override=proxy_url,
            )
            if txt:
                txt = re.sub(r"^```json\s*|\s*```$", "", txt, flags=re.S).strip()
                parsed = json.loads(txt)
                if parsed.get("entity_id") and parsed.get("to_state") and parsed.get("action_text"):
                    spec = json.dumps(
                        {
                            "entity_id": parsed["entity_id"],
                            "to_state": parsed["to_state"],
                            "after_hour": parsed.get("after_hour"),
                            "before_hour": parsed.get("before_hour"),
                        },
                        ensure_ascii=False,
                    )
                    rt = db.add_routine(parsed.get("title") or raw[:80], "state", spec, parsed["action_text"])
                    return {
                        "ok": True,
                        "routine": rt,
                        "speech": f"Правило сохранено: «{rt['title']}».",
                    }
        except Exception as e:
            _LOGGER.warning("Routine LLM parse err: %s", e)

    return None
