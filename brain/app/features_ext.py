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
from .ru_nlp import extract_hhmm
from .scheduler import JarvisScheduler
from .web_api import GEMINI_PROXY, get_effective_secret

_LOGGER = logging.getLogger("jarvis_brain.features_ext")


def _get_public_url(db: JarvisDB) -> str:
    env_url = os.environ.get("JARVIS_PUBLIC_URL", "").strip().rstrip("/")
    if env_url:
        return env_url
    host = (db.get_setting("jarvis_host", "") or "").strip()
    if host:
        return host if host.startswith("http") else f"http://{host.rstrip('/')}:8787"
    return "http://127.0.0.1:8787"

_INTERCOM_CLIPS: OrderedDict[str, bytes] = OrderedDict()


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

    url = f"{_get_public_url(scheduler.db)}/api/intercom/clip/{clip_id}.wav"
    target_mp = mp_entity or scheduler.get_default_media_player()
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
    await scheduler._announce_with_optional_volume(
        scheduler.get_default_satellite(), scheduler.get_default_media_player(), message=clean
    )
    return {"ok": True, "text": clean}


async def get_now_playing(scheduler: JarvisScheduler) -> dict:
    """Inspect HA media players and return active track metadata."""
    def_mp = scheduler.get_default_media_player()
    states = await scheduler._ha_get("/api/states")
    if not isinstance(states, list):
        return {"entity_id": def_mp, "state": "unknown", "title": "", "artist": "", "volume_pct": 70}

    mass_eid = await scheduler._find_mass_player_entity(def_mp)
    cands = [mass_eid, def_mp] if mass_eid else [def_mp]
    chosen = None
    for eid in cands:
        st = next((s for s in states if s.get("entity_id") == eid), None)
        if st and st.get("state") in ("playing", "paused", "buffering"):
            chosen = st
            break
    if chosen is None:
        chosen = next((s for s in states if s.get("entity_id") == cands[0]), None)

    if not chosen:
        return {"entity_id": def_mp, "state": "idle", "title": "", "artist": "", "volume_pct": 70}

    attrs = chosen.get("attributes") or {}
    vol = attrs.get("volume_level")
    return {
        "entity_id": chosen.get("entity_id"),
        "state": str(chosen.get("state") or "idle"),
        "title": str(attrs.get("media_title") or ""),
        "artist": str(attrs.get("media_artist") or ""),
        "album": str(attrs.get("media_album_name") or ""),
        "volume_pct": round(float(vol) * 100) if vol is not None else 70,
    }


async def control_media_player(
    action: str,
    scheduler: JarvisScheduler,
    db: JarvisDB,
    volume_pct: int | None = None,
) -> dict:
    """Control Music Assistant playback and persist track likes/dislikes."""
    np = await get_now_playing(scheduler)
    eid = np["entity_id"] or scheduler.get_default_media_player()

    if action == "toggle_play":
        svc = "media_pause" if np["state"] == "playing" else "media_play"
        await scheduler._ha_post(f"/api/services/media_player/{svc}", {"entity_id": eid})
        return {"ok": True, "speech": "Поставил на паузу." if svc == "media_pause" else "Продолжаю воспроизведение."}

    if action == "next":
        await scheduler._ha_post("/api/services/media_player/media_next_track", {"entity_id": eid})
        return {"ok": True, "speech": "Переключил на следующий трек."}

    if action == "prev":
        await scheduler._ha_post("/api/services/media_player/media_previous_track", {"entity_id": eid})
        return {"ok": True, "speech": "Вернул предыдущий трек."}

    if action == "volume" and volume_pct is not None:
        v = max(0.0, min(1.0, float(volume_pct) / 100.0))
        await scheduler._ha_post("/api/services/media_player/volume_set", {"entity_id": eid, "volume_level": round(v, 2)})
        return {"ok": True, "speech": f"Громкость {round(volume_pct)} процентов."}

    if action == "like":
        if not np["title"]:
            return {"ok": False, "speech": "Сейчас ничего не играет, чтобы поставить лайк."}
        saved = db.rate_track(np["title"], np["artist"], "like")
        desc = f"{np['artist']} — {np['title']}" if np["artist"] else np["title"]
        return {"ok": True, "track": saved, "speech": f"Запомнил в любимые: {desc}."}

    if action == "dislike":
        if np["title"]:
            db.rate_track(np["title"], np["artist"], "dislike")
        await scheduler._ha_post("/api/services/media_player/media_next_track", {"entity_id": eid})
        return {"ok": True, "speech": "Пропускаю и больше не буду предлагать этот трек."}

    if action == "play_liked":
        liked = db.list_liked_tracks(limit=15)
        if not liked:
            return {"ok": False, "speech": "Список любимых треков пока пуст. Скажите «лайкни этот трек» во время музыки."}
        import random

        pick = random.choice(liked)
        query = f"{pick['artist']} {pick['title']}".strip() if pick["artist"] else pick["title"]
        mass_eid = await scheduler._find_mass_player_entity(scheduler.get_default_media_player()) or eid
        await scheduler._ha_post(
            "/api/services/music_assistant/play_media",
            {"entity_id": mass_eid, "media_id": query, "media_type": "track"},
        )
        return {"ok": True, "speech": f"Включаю из любимого: {query}."}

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
        if not api_key:
            return None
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
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent?key={api_key}"
        proxy_url = (db.get_setting("proxy_url") or GEMINI_PROXY or "").strip() or None
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10.0)) as session:
                async with session.post(url, json={"contents": [{"parts": [{"text": prompt}]}]}, proxy=proxy_url) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        txt = data["candidates"][0]["content"]["parts"][0]["text"].strip()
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
            _LOGGER.warning("Routine Gemini parse err: %s", e)

    return None
