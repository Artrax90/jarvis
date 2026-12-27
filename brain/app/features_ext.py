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
from .ru_nlp import extract_hhmm, format_plural_ru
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
        if _VOL_OVERRIDE and (time.time() - _VOL_OVERRIDE[1]) < 8.0:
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

    # Keep YouTube Music / Radio metadata steady and authoritative across buffering, TTS overlays, and track switches.
    if yt_st.get("active") and yt_st.get("track"):
        tr = yt_st["track"]
        eff_state = "paused" if yt_st.get("paused") else "playing"
        title = tr.get("title", "") or title
        artist = tr.get("artist", "") or artist
        is_rad = bool(yt_st.get("is_radio") or tr.get("radio_url"))
        album = "Радио" if is_rad else "YouTube Music"
        thumb = tr.get("thumb", "")
        source = "radio" if is_rad else "youtube_music"
        up_next = None if is_rad else yt_st.get("up_next")

    return {
        "entity_id": yt_st.get("entity_id") if yt_st.get("active") else (chosen.get("entity_id") if chosen else DEFAULT_MEDIA_PLAYER),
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
            if not want_pause:
                st = await scheduler._ha_get(f"/api/states/{eid}")
                ha_state = str((st or {}).get("state") or "idle")
                mcid = str(((st or {}).get("attributes") or {}).get("media_content_id") or "")
                tr = yt_music.current_track()
                if tr and (ha_state in ("idle", "off", "standby") or ("/media/yt/" not in mcid and "/media/radio/" not in mcid)):
                    if yt_music.is_radio:
                        await yt_music.play_radio(tr.get("title") or yt_music.last_query, scheduler, entity_id=eid)
                    else:
                        await yt_music._send_to_ha(tr, scheduler, eid)
                    return {"ok": True, "speech": "Продолжаю воспроизведение."}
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
        return {"ok": True, "speech": ""}

    if action == "prev":
        if yt_music.active:
            return await yt_music.play_prev(scheduler, db)
        await scheduler._ha_post("/api/services/media_player/media_previous_track", {"entity_id": eid})
        return {"ok": True, "speech": ""}

    if action == "restart":
        if yt_music.active:
            return await yt_music.play_restart(scheduler, db)
        await scheduler._ha_post("/api/services/media_player/media_seek", {"entity_id": eid, "seek_position": 0})
        return {"ok": True, "speech": ""}

    if action == "volume" and volume_pct is not None:
        pct_i = max(0, min(100, round(float(volume_pct))))
        _VOL_OVERRIDE = (pct_i, time.time())
        v = round(pct_i / 100.0, 2)
        # Keep ESPHome template number.speaker_volume in sync BEFORE/alongside media_player.volume_set,
        # otherwise adaptive auto_volume on next TTS start reverts speaker to stale speaker_volume (e.g. 70% - 5% = 65%).
        num_eid = os.environ.get("DEFAULT_VOLUME_NUMBER", "number.dzharvis_kolonka_test_gromkost_kolonki")
        try:
            states = await scheduler._ha_get("/api/states") or []
            for st in states:
                seid = str(st.get("entity_id") or "")
                if seid.startswith("number.") and ("gromkost" in seid or "speaker_volume" in seid) and st.get("state") not in ("unavailable", "unknown"):
                    num_eid = seid
                    break
        except Exception:
            pass
        if num_eid:
            await scheduler._ha_post("/api/services/number/set_value", {"entity_id": num_eid, "value": pct_i})
        targets = [DEFAULT_MEDIA_PLAYER]
        ma_eid = f"{DEFAULT_MEDIA_PLAYER}_2"
        if eid and eid not in targets:
            targets.append(eid)
        if ma_eid not in targets:
            targets.append(ma_eid)
        for t_eid in targets:
            await scheduler._ha_post("/api/services/media_player/volume_set", {"entity_id": t_eid, "volume_level": v})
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


LAST_ROUTINE_SETTING = "last_touched_routine_id"

_SCENE_CREATE_RE = re.compile(
    r"^(?:пожалуйста\s+|джарвис\s+)?(?:"
    r"(?:сделай|создай|добавь|настрой|задай|запомни|сохрани)\s+"
    r"(?:нов(?:ую|ый|ое)\s+)?(?:сцен\w*|сценари\w*|автоматизац\w*|рутин\w*|правил\w*)"
    r"|(?:сделай|настрой|сделаем)\s+так\s*,?\s*чтобы\b"
    r"|(?:когда|если)\s+я\s+(?:говорю|скажу|сказал|произношу|произнесу|спрошу|напишу)\b"
    r")",
    re.IGNORECASE,
)

_ROUTINE_EDIT_RE = re.compile(
    r"\b(?:"
    r"(?:добавь|допиши|включи\s+туда|дополни)\s+(?:в\s+(?:сцен\w*|сценари\w*|автоматизац\w*|правил\w*|рутин\w*)|туда\s*(?:же)?)"
    r"|(?:убери|удали|исключи)\s+(?:из\s+(?:сцен\w*|сценари\w*|автоматизац\w*|правил\w*|рутин\w*)|оттуда)"
    r"|(?:перенес\w*|измен\w*|поменя\w*|исправ\w*|отредактиру\w*)\s+.*?(?:сцен\w*|сценари\w*|автоматизац\w*|правил\w*|рутин\w*|время|туда)"
    r"|перенеси\s+(?:это\s+)?на\s+\d{1,2}"
    r")\b",
    re.IGNORECASE,
)

_ROUTINE_MANAGE_RE = re.compile(
    r"^(?:пожалуйста\s+|джарвис\s+)?(?:"
    r"(?:какие|список|покажи|перечисли)\s+(?:(?:у\s+меня|мои)\s+)?(?:(?:есть|создан\w*|настроен\w*)\s+)?(?:сцен\w*|сценари\w*|автоматизац\w*|правил\w*|рутин\w*)"
    r"|(?:удали|сотри|убери|выключи|отключи|включи|активируй)\s+(?:сцен\w*|сценари\w*|автоматизац\w*|правил\w*|рутин\w+)\b"
    r")",
    re.IGNORECASE,
)


def _norm_phrase(s: str) -> str:
    txt = re.sub(r"[^\w\sа-яёa-z0-9]", " ", (s or "").lower().replace("ё", "е"))
    return " ".join(txt.split())


def _summarize_steps_ru(steps: list[dict], fallback: str = "") -> str:
    labels = [str(st.get("label") or st.get("text") or "").strip() for st in steps if isinstance(st, dict)]
    labels = [x for x in labels if x]
    return "; ".join(labels) if labels else fallback.strip()


def _format_ha_entities_compact(states: list | None) -> str:
    if not isinstance(states, list):
        return ""
    lines: list[str] = []
    for s in states:
        if not isinstance(s, dict):
            continue
        eid = str(s.get("entity_id") or "")
        if not eid.startswith(("light.", "switch.", "climate.", "media_player.", "cover.", "fan.", "script.", "scene.", "person.", "binary_sensor.", "sensor.")):
            continue
        if "192_168_1_" in eid or "favorite_current_song" in eid or "_sda" in eid:
            continue
        fn = str((s.get("attributes") or {}).get("friendly_name") or "").strip()
        lines.append(f"{eid} ({fn}) = {s.get('state')}")
        if len("".join(lines)) > 3400:
            break
    return "\n".join(lines)


def _extract_quoted_or_clause_parts(raw: str) -> tuple[str, str]:
    """Extract (trigger_phrase, actions_body) from natural phrases like 'если я сказал X, то Y'."""
    m_say = re.search(
        r"(?:когда|если)\s+я\s+(?:говорю|скажу|сказал|произношу|произнесу|спрошу|напишу)\s+[«\"']?(.+?)[»\"']?(?:\s*,\s*|\s+)(?:то\s+(?:ты\s+)?|долж\w*\s+|пусть\s+|ты\s+)(.+)$",
        raw,
        re.IGNORECASE,
    )
    if m_say:
        return m_say.group(1).strip(" ,.:«»\"'"), m_say.group(2).strip()
    m_sc = re.search(
        r"(?:сцен\w*|сценари\w*|автоматизац\w*|рутин\w*|правил\w*)\s+[«\"']?([^:«»\"']{2,50})[»\"']?\s*[:\-—]\s*(.+)$",
        raw,
        re.IGNORECASE,
    )
    if m_sc:
        return m_sc.group(1).strip(" ,.:«»\"'"), m_sc.group(2).strip()
    return "", ""


def _split_action_clauses_fallback(actions_raw: str) -> list[dict]:
    """Deterministic fallback splitting compound Russian clauses into runnable Jarvis steps."""
    cleaned = re.sub(r"\b(?:это\s+делает|то\s+это\s+делает|ты\s+делаешь)\s+", "", actions_raw, flags=re.IGNORECASE).strip()
    parts = re.split(r"\s*(?:;|,\s*(?:и|а\s+то|а\s+также|потом|затем)?|\s+(?:а\s+то|а\s+также|потом|затем)\s+|\s+и\s+)\s*", cleaned, flags=re.IGNORECASE)
    steps: list[dict] = []
    for p in parts:
        cl = re.sub(r"^(?:то|а|чтобы|пусть|ты)\s+", "", p.strip(" ,.!?")).strip()
        if len(cl) < 3:
            continue
        m_say = re.match(r"^(?:скажи|ответь|произнеси)\s+[«\"']?(.+?)[»\"']?$", cl, re.IGNORECASE)
        if m_say:
            say_txt = m_say.group(1).strip(" «»\"'")
            steps.append({"kind": "speak", "text": say_txt, "label": f"сказать: {say_txt[:40]}"})
            continue
        m_tg = re.match(r"^(?:напиши|отправь)\s+(?:в\s+)?(?:телеграм\w*|тг|tg)\s+[«\"']?(.+?)[»\"']?$", cl, re.IGNORECASE)
        if m_tg:
            tg_txt = m_tg.group(1).strip(" «»\"'")
            steps.append({"kind": "telegram", "text": tg_txt, "label": f"TG: {tg_txt[:40]}"})
            continue
        m_del = re.match(r"^(?:подожди|пауза)\s+(\d+)\s*(?:сек\w*|с\b)", cl, re.IGNORECASE)
        if m_del:
            sec = max(1, min(60, int(m_del.group(1))))
            steps.append({"kind": "delay", "seconds": sec, "label": f"пауза {sec} сек"})
            continue
        steps.append({"kind": "command", "text": cl, "label": cl[:80]})
    return steps


def _resolve_target_routine(query: str, db: JarvisDB) -> dict | None:
    routines = db.list_routines(only_enabled=False)
    if not routines:
        return None
    q_norm = _norm_phrase(query)
    if re.search(r"\b(туда(?:\s+же)?|оттуда|эт[оау]\s+(?:правил\w*|сцен\w*|сценари\w*|автоматизац\w*|рутин\w*)|последн\w*)\b", q_norm):
        raw_id = db.get_setting(LAST_ROUTINE_SETTING, "")
        if raw_id.isdigit():
            rt = db.get_routine(int(raw_id))
            if rt:
                return rt
    best: tuple[float, dict] | None = None
    q_words = set(q_norm.split()) - {"добавь", "в", "из", "убери", "удали", "перенеси", "измени", "сцену", "сцены", "сценарий", "сценария", "автоматизацию", "автоматизации", "правило", "правила", "рутину", "рутины", "на", "время", "пожалуйста", "джарвис"}
    for rt in routines:
        t_norm = _norm_phrase(rt["title"])
        if t_norm and t_norm in q_norm:
            return rt
        t_words = set(t_norm.split())
        if t_words and q_words:
            sc = len(t_words & q_words) / len(t_words)
            if sc >= 0.5 and (best is None or sc > best[0]):
                best = (sc, rt)
    if best:
        return best[1]
    raw_id = db.get_setting(LAST_ROUTINE_SETTING, "")
    if raw_id.isdigit():
        return db.get_routine(int(raw_id))
    return routines[0] if len(routines) == 1 else None


async def _edit_existing_routine(raw: str, db: JarvisDB, scheduler: JarvisScheduler) -> dict | None:
    target = _resolve_target_routine(raw, db)
    if not target:
        return {"ok": False, "speech": "Не нашёл правило или сценарий, который нужно изменить. Назовите его точнее."}

    low = raw.lower().replace("ё", "е")
    if re.search(r"\b(перенес\w*|время|час\w*)\b", low):
        hhmm_res = extract_hhmm(low)
        if hhmm_res:
            hhmm = f"{hhmm_res[0]:02d}:{hhmm_res[1]:02d}"
            trig = dict(target.get("trigger") or {})
            if target.get("trigger_type") == "cron":
                trig["hhmm"] = hhmm
                upd = db.update_routine(target["id"], trigger_json=json.dumps(trig, ensure_ascii=False))
                db.set_setting(LAST_ROUTINE_SETTING, str(target["id"]))
                return {"ok": True, "routine": upd, "speech": f"Перенёс правило «{target['title']}» на {hhmm}."}

    api_key = get_effective_secret(db, "llm_api_key")
    states = await scheduler._ha_get("/api/states") or []
    ent_summary = _format_ha_entities_compact(states)
    cur_steps = target.get("steps") or ([{"kind": "command", "text": target["action_text"], "label": target["action_text"]}] if target.get("action_text") else [])
    prompt = (
        "Отредактируй существующую многошаговую сцену/рутину умного дома в строгом JSON без markdown.\n"
        f"Текущее правило: id={target['id']}, title={target['title']!r}, trigger_type={target['trigger_type']!r}, "
        f"trigger={json.dumps(target.get('trigger') or {}, ensure_ascii=False)}, "
        f"steps={json.dumps(cur_steps, ensure_ascii=False)}\n"
        f"Запрос пользователя на изменение: {raw}\n"
        f"Доступные сущности HA:\n{ent_summary}\n\n"
        "Допустимые типы шага в steps:\n"
        '1) {"kind":"ha_service","domain":"light|switch|climate|media_player|cover|fan|script|scene","service":"turn_on|turn_off|set_temperature|volume_set","data":{"entity_id":"..."},"label":"краткое описание"}\n'
        '2) {"kind":"command","text":"голосовая команда Джарвису","label":"краткое описание"}\n'
        '3) {"kind":"delay","seconds":5,"label":"пауза 5 сек"}\n'
        'Верни СТРОГО JSON: {"title":"...","trigger_type":"phrase|cron|state","trigger":{...},"steps":[...]}\n'
    )
    proxy_url = (db.get_setting("proxy_url") or GEMINI_PROXY or "").strip()
    try:
        txt = await llm_generate_text(
            prompt,
            json_mode=True,
            max_tokens=500,
            temperature=0.1,
            timeout_sec=14.0,
            gemini_key_override=api_key or None,
            proxy_override=proxy_url,
        )
        if txt:
            txt = re.sub(r"^```json\s*|\s*```$", "", txt, flags=re.S).strip()
            parsed = json.loads(txt)
            if isinstance(parsed, dict) and isinstance(parsed.get("steps"), list) and parsed["steps"]:
                new_steps = parsed["steps"]
                new_trig = parsed.get("trigger") if isinstance(parsed.get("trigger"), dict) else (target.get("trigger") or {})
                new_type = str(parsed.get("trigger_type") or target["trigger_type"])
                new_title = str(parsed.get("title") or target["title"])
                act_txt = _summarize_steps_ru(new_steps, target["action_text"])
                upd = db.update_routine(
                    target["id"],
                    title=new_title,
                    trigger_type=new_type,
                    trigger_json=json.dumps(new_trig, ensure_ascii=False),
                    action_text=act_txt,
                    steps_json=json.dumps(new_steps, ensure_ascii=False),
                )
                db.set_setting(LAST_ROUTINE_SETTING, str(target["id"]))
                return {
                    "ok": True,
                    "routine": upd,
                    "speech": f"Обновил «{new_title}» ({format_plural_ru(len(new_steps), ('шаг', 'шага', 'шагов'))}): {act_txt}.",
                }
    except Exception as e:
        _LOGGER.warning("Routine edit LLM err: %s", e)

    m_add = re.search(r"(?:добавь|допиши)\s+(?:туда\s*(?:же)?|в\s+[^:]+?)\s+(.+)$", raw, re.IGNORECASE)
    if m_add:
        extra_clauses = _split_action_clauses_fallback(m_add.group(1))
        if extra_clauses:
            new_steps = list(cur_steps) + extra_clauses
            act_txt = _summarize_steps_ru(new_steps, target["action_text"])
            upd = db.update_routine(
                target["id"],
                action_text=act_txt,
                steps_json=json.dumps(new_steps, ensure_ascii=False),
            )
            db.set_setting(LAST_ROUTINE_SETTING, str(target["id"]))
            return {
                "ok": True,
                "routine": upd,
                "speech": f"Добавил в «{target['title']}». Теперь шаги: {act_txt}.",
            }

    return {"ok": False, "speech": f"Не удалось понять, как изменить правило «{target['title']}»."}


async def create_voice_routine(text: str, db: JarvisDB, scheduler: JarvisScheduler) -> dict | None:
    """Create, edit, list, toggle, or delete single/multi-step scenes, automations, and schedules."""
    raw = (text or "").strip()
    low = raw.lower().replace("ё", "е")

    # 0a. List / Toggle / Delete routines & scenes
    if _ROUTINE_MANAGE_RE.match(low):
        routines = db.list_routines(only_enabled=False)
        if re.search(r"\b(какие|список|покажи|перечисли)\b", low):
            if not routines:
                return {"ok": True, "speech": "Сохранённых сцен, сценариев и правил пока нет."}
            parts = []
            for rt in routines[:6]:
                kind_lbl = "сцена" if rt["trigger_type"] == "phrase" else ("расписание" if rt["trigger_type"] == "cron" else "триггер")
                st_lbl = "" if rt["enabled"] else " [выкл]"
                parts.append(f"«{rt['title']}» ({kind_lbl}{st_lbl})")
            more = f" и ещё {len(routines) - 6}" if len(routines) > 6 else ""
            return {"ok": True, "speech": f"У вас настроены: {'; '.join(parts)}{more}."}

        target = _resolve_target_routine(raw, db)
        if not target:
            return {"ok": False, "speech": "Не нашёл такую сцену или правило."}
        if re.search(r"\b(удали|сотри|убери)\b", low):
            db.delete_routine(target["id"])
            return {"ok": True, "speech": f"Удалил «{target['title']}»."}
        want_on = bool(re.search(r"\b(включи|активируй)\b", low)) and not re.search(r"\b(выключи|отключи)\b", low)
        upd = db.update_routine(target["id"], enabled=want_on)
        db.set_setting(LAST_ROUTINE_SETTING, str(target["id"]))
        return {"ok": True, "routine": upd, "speech": f"«{target['title']}» {'включён' if want_on else 'выключен'}."}

    # 0b. Edit existing routine in dialogue ("добавь туда же ...", "перенеси на 23:30", "убери из сцены ...")
    if _ROUTINE_EDIT_RE.search(low):
        return await _edit_existing_routine(raw, db, scheduler)

    # 1. Fast regex for single-step recurring cron schedules: "каждый день / по будням в ЧЧ:ММ <действие>"
    has_multi_cue = bool(re.search(r"(?:,\s*|;\s*|\s+и\s+|\s+а\s+то\s+|\s+затем\s+|\s+потом\s+)", low))
    if not _SCENE_CREATE_RE.match(low) and not has_multi_cue and re.search(
        r"\b(кажд\w*\s+(?:день|утро|вечер|будн\w*|выходн\w*|понедельник\w*|вторник\w*|сред\w*|четверг\w*|пятниц\w*|суббот\w*|воскресен\w*)|по\s+(?:будням|выходным))\b",
        low,
    ):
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
                steps = [{"kind": "command", "text": act, "label": act[:80]}]
                rt = db.add_routine(raw[:90], "cron", spec, act, steps_json=json.dumps(steps, ensure_ascii=False))
                db.set_setting(LAST_ROUTINE_SETTING, str(rt["id"]))
                wd_txt = "по будням" if weekdays == "0,1,2,3,4" else ("по выходным" if weekdays == "5,6" else "каждый день")
                return {
                    "ok": True,
                    "routine": rt,
                    "speech": f"Создал постоянное правило: {wd_txt} в {hhmm} буду выполнять «{act}».",
                }

    # 2. Multi-step scene/automation/scenario creation OR conditional rule ("когда ..., то ...")
    is_scene_intent = bool(_SCENE_CREATE_RE.match(low))
    is_cond_intent = bool(
        re.match(r"^(?:пожалуйста\s+|джарвис\s+)?(?:когда|если)\b", low)
        and re.search(r"\b(выключ\w*|включ\w*|откро\w*|закро\w*|приду|уйду|перестан\w*|станет|говорю|скажу|больше|меньше|выше|ниже)\b", low)
    )
    is_cron_multi = bool(
        has_multi_cue
        and re.search(r"\b(кажд\w*\s+(?:день|утро|вечер|будн\w*|выходн\w*)|по\s+(?:будням|выходным))\b", low)
        and extract_hhmm(low)
    )
    if not (is_scene_intent or is_cond_intent or is_cron_multi):
        return None

    api_key = get_effective_secret(db, "llm_api_key")
    states = await scheduler._ha_get("/api/states") or []
    ent_summary = _format_ha_entities_compact(states)
    prompt = (
        "Преобразуй запрос пользователя на создание сцены, сценария или автоматизации умного дома в строгий JSON без markdown.\n"
        f"Фраза пользователя: {raw}\n"
        f"Доступные сущности Home Assistant:\n{ent_summary}\n\n"
        "Определи trigger_type:\n"
        '- "phrase": запуск по ключевой фразе / названию сцены (например "Сделай сцену Пора спать: ...", "Сделай так чтобы когда я говорю X, то Y, а то Z").\n'
        '  trigger={"phrases":["нормализованная фраза 1","синоним 2"]}\n'
        '- "cron": запуск по расписанию (ежедневно/по будням/в HH:MM).\n'
        '  trigger={"hhmm":"23:00","weekdays":""} (weekdays пусто=ежедневно, "0,1,2,3,4"=будни, "5,6"=выходные)\n'
        '- "state": запуск по изменению устройства HA.\n'
        '  trigger={"entity_id":"switch.xxx","to_state":"off","after_hour":null,"before_hour":null}\n\n'
        "Массив steps (может быть от 1 до 6 шагов) — каждый шаг:\n"
        '- Прямой вызов HA (предпочитай, когда entity_id точно есть в списке выше): {"kind":"ha_service","domain":"light|switch|climate|media_player|cover|fan|script|scene","service":"turn_on|turn_off|set_temperature|volume_set","data":{"entity_id":"..."},"label":"кратко по-русски","fallback_text":"команда текстом"}\n'
        '- Или текстовая команда Джарвису (для громкости колонки, погоды, радио, музыки, ночника, будильников, помодоро, напоминаний): {"kind":"command","text":"команда на русском","label":"краткое описание"}\n'
        '- Или озвучить фразу пользователю: {"kind":"speak","text":"готовый текст ответа","label":"сказать фразу"}\n'
        '- Или отправить сообщение в Telegram: {"kind":"telegram","text":"текст уведомления","label":"отправить в Telegram"}\n'
        '- Или пауза: {"kind":"delay","seconds":5,"label":"пауза 5 сек"}\n'
        'Верни СТРОГО JSON:\n'
        '{"title":"Короткое название","trigger_type":"phrase|cron|state","trigger":{...},"steps":[...]}\n'
    )
    proxy_url = (db.get_setting("proxy_url") or GEMINI_PROXY or "").strip()
    try:
        txt = await llm_generate_text(
            prompt,
            json_mode=True,
            max_tokens=550,
            temperature=0.1,
            timeout_sec=15.0,
            gemini_key_override=api_key or None,
            proxy_override=proxy_url,
        )
        if txt:
            txt = re.sub(r"^```json\s*|\s*```$", "", txt, flags=re.S).strip()
            parsed = json.loads(txt)
            ttype = str(parsed.get("trigger_type") or "")
            trig = parsed.get("trigger") if isinstance(parsed.get("trigger"), dict) else {}
            steps = parsed.get("steps") if isinstance(parsed.get("steps"), list) else []
            if ttype in ("phrase", "cron", "state") and steps:
                if ttype == "phrase":
                    phrases = [_norm_phrase(p) for p in (trig.get("phrases") or []) if _norm_phrase(str(p))]
                    title_str = str(parsed.get("title") or (phrases[0] if phrases else "Моя сцена")).strip()
                    t_title_norm = _norm_phrase(title_str)
                    if t_title_norm and t_title_norm not in phrases:
                        phrases.insert(0, t_title_norm)
                    trig = {"phrases": phrases}
                elif ttype == "cron" and not trig.get("hhmm"):
                    hh = extract_hhmm(low)
                    if hh:
                        trig["hhmm"] = f"{hh[0]:02d}:{hh[1]:02d}"
                act_summary = _summarize_steps_ru(steps, raw[:180])
                title_final = str(parsed.get("title") or raw[:80]).strip()
                rt = db.add_routine(
                    title_final,
                    ttype,
                    json.dumps(trig, ensure_ascii=False),
                    act_summary,
                    steps_json=json.dumps(steps, ensure_ascii=False),
                )
                db.set_setting(LAST_ROUTINE_SETTING, str(rt["id"]))
                if ttype == "phrase":
                    say_trig = (trig.get("phrases") or [title_final])[0]
                    return {
                        "ok": True,
                        "routine": rt,
                        "speech": f"Сценарий «{title_final}» создан ({format_plural_ru(len(steps), ('шаг', 'шага', 'шагов'))}): по фразе «{say_trig}» выполню: {act_summary}.",
                    }
                if ttype == "cron":
                    return {
                        "ok": True,
                        "routine": rt,
                        "speech": f"Автоматизация «{title_final}» создана: в {trig.get('hhmm')} выполню ({format_plural_ru(len(steps), ('шаг', 'шага', 'шагов'))}): {act_summary}.",
                    }
                return {
                    "ok": True,
                    "routine": rt,
                    "speech": f"Правило «{title_final}» сохранено ({format_plural_ru(len(steps), ('шаг', 'шага', 'шагов'))}): {act_summary}.",
                }
    except Exception as e:
        _LOGGER.warning("Routine LLM parse err: %s", e)

    trig_phrase, acts_body = _extract_quoted_or_clause_parts(raw)
    if trig_phrase and acts_body:
        steps = _split_action_clauses_fallback(acts_body)
        if steps:
            trig_n = _norm_phrase(trig_phrase)
            act_summary = _summarize_steps_ru(steps)
            rt = db.add_routine(
                trig_phrase[:80],
                "phrase",
                json.dumps({"phrases": [trig_n]}, ensure_ascii=False),
                act_summary,
                steps_json=json.dumps(steps, ensure_ascii=False),
            )
            db.set_setting(LAST_ROUTINE_SETTING, str(rt["id"]))
            return {
                "ok": True,
                "routine": rt,
                "speech": f"Сценарий «{rt['title']}» сохранён ({format_plural_ru(len(steps), ('шаг', 'шага', 'шагов'))}): по фразе «{trig_n}» выполню: {act_summary}.",
            }

    return None


async def _check_extra_conditions(conditions: list, scheduler: JarvisScheduler) -> bool:
    """Verify additional AND conditions (state/time) for compound 'phrase AND state' routines."""
    from datetime import datetime
    now = datetime.now()
    for cond in conditions:
        if not isinstance(cond, dict):
            continue
        ctype = str(cond.get("type") or "").lower()
        if ctype == "state":
            eid = str(cond.get("entity_id") or "").strip()
            want = str(cond.get("to_state") or cond.get("state") or "").strip().lower()
            if not eid or not want:
                continue
            st_obj = await scheduler._ha_get(f"/api/states/{eid}") or {}
            actual = str(st_obj.get("state") or "").strip().lower()
            if actual != want:
                return False
        elif ctype == "time_range":
            ah = cond.get("after_hour")
            bh = cond.get("before_hour")
            hr = now.hour
            if ah is not None and bh is not None:
                ok_hr = (hr >= int(ah) or hr < int(bh)) if int(ah) > int(bh) else (int(ah) <= hr < int(bh))
                if not ok_hr:
                    return False
            elif ah is not None and hr < int(ah):
                return False
            elif bh is not None and hr >= int(bh):
                return False
    return True


async def match_and_execute_phrase_routine(
    t_clean: str,
    db: JarvisDB,
    scheduler: JarvisScheduler,
) -> dict | None:
    """Match an utterance against enabled phrase-triggered (including compound AND) routines and execute it."""
    norm = _norm_phrase(t_clean)
    if not norm:
        return None
    stripped = re.sub(r"^(?:джарвис|пожалуйста)\s+", "", norm).strip()
    stripped_cmd = re.sub(
        r"^(?:включи|запусти|выполни|активируй|поставь)\s+(?:(?:сцену|сценарий|автоматизацию|правило|рутину|режим)\s+)?",
        "",
        stripped,
    ).strip()
    cands = {norm, stripped, stripped_cmd} - {""}

    for rt in db.list_routines(only_enabled=True):
        if rt.get("trigger_type") != "phrase":
            continue
        trig = rt.get("trigger") or {}
        phrases = [_norm_phrase(str(p)) for p in (trig.get("phrases") or []) if str(p).strip()]
        extra_conds: list = []
        raw_conds = trig.get("conditions")
        if isinstance(raw_conds, list):
            for c in raw_conds:
                if isinstance(c, dict) and str(c.get("type") or "") == "phrase":
                    for p in (c.get("phrases") or ([c["phrase"]] if c.get("phrase") else [])):
                        np = _norm_phrase(str(p))
                        if np and np not in phrases:
                            phrases.append(np)
                elif isinstance(c, dict):
                    extra_conds.append(c)
        t_norm = _norm_phrase(rt.get("title") or "")
        if t_norm and t_norm not in phrases:
            phrases.append(t_norm)
        if any(p in cands for p in phrases if len(p) >= 2):
            if extra_conds and not await _check_extra_conditions(extra_conds, scheduler):
                continue
            db.set_setting(LAST_ROUTINE_SETTING, str(rt["id"]))
            res = await scheduler.execute_routine(rt)
            return {**res, "routine": rt}
    return None
