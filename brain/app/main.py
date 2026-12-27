"""FastAPI service for jarvis-brain (alarms, reminders, sleep, habits, notes, night/cinema, butler)."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import hashlib
import hmac
import io
import json
import logging
import os
import random
import re
import shutil
import time
import wave

import aiohttp
from fastapi import FastAPI, Request, Response
try:
    from shazamio import Shazam
except Exception:
    Shazam = None
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .db import JarvisDB
from .memory_ai import backfill_missing_embeddings, consolidate_memories, embed_text, enrich_manual_memory, extract_and_store_memory, llm_generate_text
from .ui_page import DASHBOARD_HTML
from .web_api import (
    detect_telegram_chat_id,
    fetch_home_snapshot,
    fetch_proxmox_host_info,
    find_firmware_binary,
    get_public_settings,
    list_server_serial_ports,
    save_public_settings,
    synthesize_tts_preview,
    test_ha_connection,
    test_llm_connection,
    test_proxy_connection,
)
from .ru_nlp import (
    extract_hhmm,
    format_duration_ru,
    format_plural_ru,
    format_weekdays_ru,
    parse_alarm_spec,
    parse_delayed_action_spec,
    parse_duration_seconds,
    parse_reminder_spec,
)
from .scheduler import DEFAULT_MEDIA_PLAYER, DEFAULT_SATELLITE, JarvisScheduler, next_morning_ts
from .assistant_ext import (
    get_local_docker_summary,
    handle_fast_local_intent,
    run_watchers_tick,
    sync_knowledge_dir,
)
from .features_ext import (
    broadcast_tts_text,
    control_media_player,
    convert_and_broadcast_audio,
    create_voice_routine,
    get_intercom_clip,
    get_now_playing,
    match_and_execute_phrase_routine,
)
from .ha_inspector import (
    analyze_climate_trends,
    get_offline_ignore_list,
    handle_ha_insights_voice,
    run_ha_tech_inspection,
    save_offline_ignore_list,
)
from .server_inspector import inspect_remote_server, parse_server_intent
from urllib.parse import quote as _url_quote
from .skills_engine import (
    FLASH_URL,
    GEMINI_API_KEY,
    GEMINI_PROXY,
    create_skill_from_prompt,
    delete_skill_file,
    execute_skill_by_ref,
    match_and_execute_skill,
)
from .live_features import handle_ada_voice_skill
from .routers_ext import build_live_router
from .ha_prod import ProdHAClient
from .smart_skills import handle_smart_speaker_skill
from .speaker_id import SpeakerIdentifier
from .smart_turn import SmartTurnDetector
from .tg_gateway import JarvisTelegramGateway
from .vision_frigate import LAST_VISION_CTX_KEY, FrigateVisionBridge, set_cloud_vision_enabled
from .wyoming_tee import AudioStatsTracker, start_wyoming_tee
from .yt_music import VALID_VID_RE, yt_music

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
_LOGGER = logging.getLogger("jarvis_brain.main")

WHISPER_THRESHOLD_DBFS = float(os.environ.get("WHISPER_THRESHOLD_DBFS", "-34.0"))
WYOMING_LISTEN_PORT = int(os.environ.get("WYOMING_LISTEN_PORT", "10306"))
WYOMING_UPSTREAM_HOST = os.environ.get("WYOMING_UPSTREAM_HOST", "127.0.0.1")
WYOMING_UPSTREAM_PORT = int(os.environ.get("WYOMING_UPSTREAM_PORT", "10305"))

db = JarvisDB()
speaker_id = SpeakerIdentifier()
smart_turn = SmartTurnDetector()
tracker = AudioStatsTracker(db=db, speaker_id=speaker_id, smart_turn=smart_turn)
scheduler = JarvisScheduler(db)
prod_ha = ProdHAClient()
tg_gateway = JarvisTelegramGateway(scheduler)
vision_bridge = FrigateVisionBridge(db, scheduler)
scheduler.vision_bridge = vision_bridge
_tee_server = None
_DS_SESSION: aiohttp.ClientSession | None = None
_FACT_POOL: list[str] = []
_FACT_SEEN: list[str] = []
_FACT_REFILL_TASK: asyncio.Task | None = None


def _get_ds_session() -> aiohttp.ClientSession:
    global _DS_SESSION
    if _DS_SESSION is None or _DS_SESSION.closed:
        _DS_SESSION = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=16, keepalive_timeout=60, ttl_dns_cache=300)
        )
    return _DS_SESSION


_WEATHER_RU_MAP = {
    "clear-night": "ясно",
    "cloudy": "пасмурно",
    "exceptional": "непогода",
    "fog": "туман",
    "hail": "град",
    "lightning": "гроза",
    "lightning-rainy": "гроза с дождём",
    "partlycloudy": "переменная облачность",
    "pouring": "сильный дождь",
    "rainy": "дождь",
    "snowy": "снег",
    "snowy-rainy": "снег с дождём",
    "sunny": "солнечно",
    "windy": "ветрено",
    "windy-variant": "ветрено и облачно",
}


def _extract_short_topic(text: str) -> str:
    t = re.sub(r"^\s*\[(?:warm|dry|soft|urgent|curious|cheerful)\]\s*", "", str(text or ""), flags=re.IGNORECASE).strip()
    t = re.sub(r"(?i)^(?:хм+|ну+|что\s+ж|давайте|кстати|держите|принято|а\s+вот|хорошие\s+у\s+вас)[^.!?—–:]{0,45}[.,!…—–:]+\s*", "", t).strip()
    # Grab first sentence/clause up to ~80 chars as readable topic label
    part = re.split(r"(?<=[.!?])\s+|\s+[—–]\s+", t)[0].strip(" .,!?;:")
    return part[:110] if len(part) >= 10 else t[:110]


async def _fast_ha_weather() -> str | None:
    sts = await scheduler._ha_get("/api/states") or []
    w = next((s for s in sts if isinstance(s, dict) and str(s.get("entity_id", "")).startswith("weather.")), None)
    if not w:
        return None
    cond_raw = str(w.get("state") or "").lower()
    cond = _WEATHER_RU_MAP.get(cond_raw, cond_raw or "неизвестно")
    attrs = w.get("attributes") or {}
    temp = attrs.get("temperature")
    wind = attrs.get("wind_speed")
    hum = attrs.get("humidity")
    if temp is None:
        return None
    ti = int(round(float(temp)))
    # Feels-like wind chill approximation
    feels = ti
    try:
        wk = float(wind or 0)
        if ti <= 10 and wk >= 4.8:
            feels = int(round(13.12 + 0.6215 * ti - 11.37 * (wk ** 0.16) + 0.3965 * ti * (wk ** 0.16)))
    except Exception:
        pass
    def _gr(n: int) -> str:
        a = abs(n)
        if 11 <= (a % 100) <= 14:
            return "градусов"
        if a % 10 == 1:
            return "градус"
        if 2 <= (a % 10) <= 4:
            return "градуса"
        return "градусов"
    feels_txt = f", ощущается как {feels} {_gr(feels)}" if feels != ti else ""
    hum_txt = f", влажность {int(round(float(hum)))} процентов" if hum is not None and float(hum) >= 0 else ""
    return f"За окном {cond}, {ti} {_gr(ti)}{feels_txt}{hum_txt}."


async def _refill_fact_pool() -> None:
    """Prefetch fresh short Russian facts in background so 'расскажи факт' returns in ~1ms."""
    global _FACT_POOL, _FACT_SEEN
    ds_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not ds_key or len(_FACT_POOL) >= 5:
        return
    try:
        ds_url = os.environ.get("DEEPSEEK_URL", "https://api.deepseek.com/v1/chat/completions").strip()
        ds_mod = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat"
        db_topics = [str(r.get("topic") or "").strip() for r in db.list_covered_topics(limit=80) if r.get("topic")]
        avoid_list = list(dict.fromkeys(db_topics + _FACT_SEEN[-15:]))[:60]
        avoid = "; ".join(avoid_list) if avoid_list else "нет"
        prompt = (
            "Придумай 5 РАЗНЫХ, малоизвестных, удивительных реальных фактов (наука, природа, история, космос, техника). "
            "Без банальностей (не про Венеру, не про осьминога, не про банан, не про Эйфелеву башню). "
            f"Не повторяй: {avoid}. "
            "Каждый факт — 1–2 живые русские фразы (до 240 символов), без markdown и списков. "
            'Верни ТОЛЬКО JSON: {"facts": ["...", "...", "...", "...", "..."]}'
        )
        sess = _get_ds_session()
        async with sess.post(
            ds_url,
            json={
                "model": ds_mod,
                "messages": [{"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
                "temperature": 0.95,
                "max_tokens": 700,
            },
            headers={"Authorization": f"Bearer {ds_key}", "Content-Type": "application/json"},
            timeout=aiohttp.ClientTimeout(total=15.0),
        ) as r:
            if r.status == 200:
                j = await r.json()
                raw = str((((j.get("choices") or [{}])[0]).get("message") or {}).get("content") or "")
                arr = (json.loads(raw).get("facts") or []) if raw else []
                for f_txt in arr:
                    ft = str(f_txt or "").strip()
                    if len(ft) >= 30 and ft not in _FACT_SEEN and not db.is_topic_covered(ft):
                        _FACT_POOL.append(ft)
                        _FACT_SEEN.append(ft)
                if len(_FACT_SEEN) > 50:
                    _FACT_SEEN = _FACT_SEEN[-50:]
                _LOGGER.info("Fact pool refilled: %d ready", len(_FACT_POOL))
    except Exception as e:
        _LOGGER.debug("fact pool refill skipped: %s", e)


def _schedule_fact_refill() -> None:
    global _FACT_REFILL_TASK
    if len(_FACT_POOL) < 4 and (_FACT_REFILL_TASK is None or _FACT_REFILL_TASK.done()):
        try:
            _FACT_REFILL_TASK = asyncio.get_running_loop().create_task(_refill_fact_pool())
        except RuntimeError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _tee_server
    speaker_id.start_background_warmup()
    smart_turn.start_background_warmup()
    scheduler.start()
    tg_gateway.start()
    vision_bridge.start()
    asyncio.create_task(backfill_missing_embeddings(db))
    _schedule_fact_refill()
    asyncio.create_task(scheduler.sync_display_mode_mood(force=True))
    if prod_ha.enabled:
        asyncio.create_task(prod_ha.get_states(force=True))
    try:
        _tee_server = await start_wyoming_tee(
            WYOMING_LISTEN_PORT, WYOMING_UPSTREAM_HOST, WYOMING_UPSTREAM_PORT, tracker
        )
    except Exception as e:
        _LOGGER.warning("Wyoming tee failed to start: %s", e)
    yield
    await vision_bridge.stop()
    await tg_gateway.stop()
    await scheduler.stop()
    await prod_ha.close()
    if _DS_SESSION is not None and not _DS_SESSION.closed:
        await _DS_SESSION.close()
    if _tee_server:
        _tee_server.close()
        await _tee_server.wait_closed()


app = FastAPI(title="jarvis-brain", lifespan=lifespan)


class ProcessRequest(BaseModel):
    text: str
    raw_text: str | None = None
    conversation_id: str | None = None
    device_id: str | None = None
    satellite_entity: str | None = None
    media_player_entity: str | None = None
    is_follow_up: bool = False
    follow_up_enabled: bool = True
    whisper_mode_enabled: bool = True
    tv_on: bool = False
    last_turn_age_sec: float | None = None
    current_volume: float | None = None
    has_active_media: bool = False
    has_active_timer: bool = False
    source: str = "speaker"


class ProcessResponse(BaseModel):
    handled: bool = False
    speech: str | None = None
    silent_close: bool = False
    continue_conversation: bool = False
    is_whisper: bool = False
    night_mode: bool = False
    cinema_mode: bool = False
    cinema_action: str | None = None
    trigger_morning_briefing: bool = False
    unread_notes_count: int = 0
    memory_context: str = ""
    profile_context: str = ""
    brain_context: str = ""
    recent_turns: list[dict] = []
    focus_mode: bool = False
    focus_rain: bool = False
    audio_rms_dbfs: float | None = None
    speaker_name: str = ""
    speaker_role: str = "unknown"
    speaker_score: float | None = None
    brain_latency_ms: int = 0


STOP_FOLLOWUP_RE = re.compile(
    r"^(?:(?:стоп|stop)(?:[\s,.!?]+(?:стоп|stop))*|стопэ|сто|отмена|отменить|спасибо|благодарю|вс[её]|хватит|отбой|пока|"
    r"молчи|замолчи|помолчи|тихо|остановись|перестань|достаточно|заткнись|"
    r"хорошо|ок|ладно|понятно|нет\s+спасибо|ничего(?:\s+не\s+надо)?|забудь|"
    r"(?:(?:вс[её]|ок|ладно|хорошо|ну)[\s,]+)*(?:спасибо|благодарю)[\s,]+(?:стоп|stop|хватит|вс[её]|отбой|тихо)|"
    r"(?:стоп|stop|хватит|вс[её])(?:[\s,.!?]+(?:спасибо|благодарю|хватит|вс[её]|отбой))+)[!?.]*$"
)

_STOP_TOKEN_PAT = r"(?:стоп|stop|стопэ|сто|отмена|отменить|хватит|отбой|молчи|замолчи|помолчи|тихо|остановись|перестань|достаточно|заткнись)"
_STOP_CORE_RE = re.compile(rf"^{_STOP_TOKEN_PAT}(?:\s+{_STOP_TOKEN_PAT})*$")
_STOP_CONTEXT_EXCLUDE_RE = re.compile(
    r"\b(таймер\w*|будильник\w*|свет\w*|подсветк\w*|лент\w*|телевизор\w*|кондиционер\w*|увлажнител\w*|пылесос\w*|музык\w*|радио|трек\w*|песн\w*|фильм\w*|истор\w*|сказк\w*)\b"
)


def _is_explicit_stop_phrase(t_clean: str) -> bool:
    s = re.sub(r"[^\w\sа-яёa-z]", " ", t_clean.lower()).strip()
    s = re.sub(r"\bstop\b", "стоп", s)
    if not s or _STOP_CONTEXT_EXCLUDE_RE.search(s):
        return False
    stripped = re.sub(
        r"\b(?:джарвис|jarvis|пожалуйста|вс[её]|спасибо|благодарю|ладно|хорошо|ок|ну|да|ага)\b",
        " ",
        s,
    )
    stripped = " ".join(stripped.split())
    return bool(stripped and _STOP_CORE_RE.fullmatch(stripped))

NOISE_FILLER_RE = re.compile(
    r"^(?:ага|угу|ну|эм|мм+|ой|ээ+|да\s+нет|так|ну\s+вот|погоди|подожди|секунду)[!?.]*$"
)


def _detect_whisper(text_low: str, whisper_enabled: bool) -> tuple[bool, float | None]:
    rms = tracker.recent_rms(max_age_sec=15.0)
    if not whisper_enabled:
        return False, rms
    explicit = bool(re.search(r"\b(ш[её]потом|тише\s+ответь|ответь\s+тихо)\b", text_low))
    by_audio = rms is not None and rms <= WHISPER_THRESHOLD_DBFS
    return (explicit or by_audio), rms


def _handle_alarms(text_low: str, sat: str, mp: str) -> str | None:
    has_alarm_word = bool(re.search(r"\b(будильник\w*|разбуди)\b", text_low))
    is_correction = bool(
        re.search(r"\b(не\s+(?:в|на)\s+\S.+?\bа\s+(?:в|на|через)|перестав\w*|перенес\w*|исправ\w*|я\s+(?:же\s+)?(?:сказал|просил)\b)", text_low)
    )
    last_meta: dict = {}
    raw_meta = db.get_setting("last_alarm_meta_json", "")
    if raw_meta:
        try:
            d = json.loads(raw_meta)
            if isinstance(d, dict) and (time.time() - float(d.get("ts") or 0)) <= 300.0:
                last_meta = d
        except Exception:
            pass

    if not has_alarm_word and not (is_correction and last_meta):
        return None
    if not is_correction and re.search(r"\b(?:не\s+(?:став\w*|включ\w*|завод\w*)|сколько\s+сто\w*|где\s+купить|кто\s+изобр[её]л|что\s+такое)\b", text_low):
        return None

    # 1. List alarms
    if has_alarm_word and re.search(r"\b(какие|список|покажи|проверь|есть\s+ли|во\s+сколько)\b", text_low) and not is_correction:
        alarms = db.list_alarms(only_enabled=True)
        if not alarms:
            return "Активных будильников сейчас нет."
        parts = []
        for a in alarms:
            wd = format_weekdays_ru(a["weekdays"])
            lbl = f" «{a['label']}»" if a["label"] else ""
            mq = f" под «{a['media_query']}»" if a.get("media_query") else ""
            parts.append(f"на {a['time_hhmm']}, {wd}{mq}{lbl}")
        return f"Сейчас стоят будильники: {'; '.join(parts)}."

    # 2. Delete / cancel alarm
    if has_alarm_word and re.search(r"\b(отмен\w*|удал\w*|выключ\w*|убер\w*|сброс\w*|отключ\w*)\b", text_low) and not is_correction:
        if scheduler.dismiss_alarm():
            return random.choice(["Отключил будильник.", "Будильник выключен."])
        hhmm = extract_hhmm(text_low)
        target_t = f"{hhmm[0]:02d}:{hhmm[1]:02d}" if hhmm else None
        cnt = db.delete_alarms(target_t)
        if cnt == 0:
            return "Подходящих будильников не нашёл."
        return (f"Убрал будильник на {target_t}." if target_t else f"Удалил будильники, всего {cnt}.")

    # 3. Create or replace (correction) alarm (including optional music/radio wake-up)
    spec = parse_alarm_spec(text_low)
    if not spec:
        if is_correction and not has_alarm_word:
            return None
        return "На какое время поставить будильник?"

    replaced_old = ""
    if is_correction:
        if last_meta.get("id"):
            if db.delete_alarm_by_id(int(last_meta["id"])):
                replaced_old = str(last_meta.get("time_hhmm") or "")
        if not replaced_old:
            active_now = db.list_alarms(only_enabled=True)
            if active_now:
                latest = max(active_now, key=lambda x: int(x.get("id") or 0))
                if db.delete_alarm_by_id(int(latest["id"])):
                    replaced_old = str(latest.get("time_hhmm") or "")

    mq = spec.get("media_query") or ""
    mt = spec.get("media_type") or ""
    aid = db.add_alarm(spec["time_hhmm"], spec["weekdays"], spec["label"], sat, mp, media_query=mq, media_type=mt)
    db.set_setting(
        "last_alarm_meta_json",
        json.dumps({"id": aid, "time_hhmm": spec["time_hhmm"], "ts": time.time()}, ensure_ascii=False),
    )
    wd_str = format_weekdays_ru(spec["weekdays"])
    lbl_str = f" с пометкой «{spec['label']}»" if spec["label"] else ""
    if replaced_old:
        if spec.get("relative_sec"):
            return f"Убрал старый будильник на {replaced_old} и переставил через {format_duration_ru(spec['relative_sec'])} — на {spec['time_hhmm']}{lbl_str}."
        return f"Убрал старый будильник на {replaced_old} и переставил на {spec['time_hhmm']}, {wd_str}{lbl_str}."
    if mq:
        kind = "радио " if mt == "radio" else ""
        return random.choice([
            f"Поставил музыкальный будильник на {spec['time_hhmm']}, {wd_str} — плавно включу {kind}«{mq}».",
            f"Готово, разбужу в {spec['time_hhmm']}, {wd_str} под {kind}«{mq}».",
        ])
    if spec.get("relative_sec"):
        return f"Готово, разбужу через {format_duration_ru(spec['relative_sec'])} — в {spec['time_hhmm']}{lbl_str}."
    return random.choice([
        f"Поставил будильник на {spec['time_hhmm']}, {wd_str}{lbl_str}.",
        f"Готово, разбужу в {spec['time_hhmm']}, {wd_str}{lbl_str}.",
    ])


def _handle_reminders(text_low: str, sat: str, mp: str) -> str | None:
    if not re.search(r"\b(напомн\w*|напоминани\w*)\b", text_low):
        return None

    # 1. List reminders
    if re.search(r"\b(какие|список|покажи|проверь|есть\s+ли|что\s+надо|что\s+у\s+меня)\b", text_low):
        rems = db.list_reminders(only_pending=True)
        if not rems:
            return "Напоминаний пока нет."
        items = []
        for r in rems:
            dt = datetime.fromtimestamp(r["trigger_at"])
            items.append(f"в {dt.strftime('%H:%M')} — {r['text']}")
        return f"Запланировано на ближайшее время: {'; '.join(items)}."

    # 2. Delete reminders
    if re.search(r"\b(отмен\w*|удал\w*|убер\w*|очист\w*)\b", text_low):
        kw = re.sub(r"\b(отмен\w*|удал\w*|убер\w*|очист\w*|напоминани\w*|про|о|все|пожалуйста)\b", " ", text_low)
        kw = re.sub(r"\s+", " ", kw).strip(" ,.!?")
        cnt = db.delete_reminders(kw if len(kw) >= 2 else None)
        if cnt == 0:
            return "Подходящих напоминаний не нашёл."
        return "Убрал напоминание." if cnt == 1 else f"Удалил {cnt} напоминания."

    # 3. Create reminder
    spec = parse_reminder_spec(text_low)
    if not spec:
        return "Когда именно вам напомнить?"
    db.add_reminder(spec["trigger_at"], spec["text"], sat, mp)
    dt: datetime = spec["trigger_dt"]
    now = datetime.now()
    if dt.date() == now.date():
        when_str = f"сегодня в {dt.strftime('%H:%M')}"
    elif (dt.date() - now.date()).days == 1:
        when_str = f"завтра в {dt.strftime('%H:%M')}"
    else:
        when_str = dt.strftime("%d.%m в %H:%M")
    return random.choice([
        f"Хорошо, напомню {when_str}: {spec['text']}.",
        f"Записал, {when_str} скажу вам: {spec['text']}.",
    ])


def _handle_memory(text: str, text_low: str) -> str | None:
    if re.search(r"\b(произношени\w*|(?:этот|текущ\w*)\s+(?:трек|песн\w*|радио|станци\w*))\b", text_low):
        return None
    # 1. Remember fact
    m_rem = re.match(r"^(?:пожалуйста\s+|джарвис\s+)?запомни(?:,\s*что|\s+что|\s*,)?\s+(.+)$", text.strip(), re.IGNORECASE)
    if m_rem:
        fact = m_rem.group(1).strip(" .")
        if len(fact) < 3:
            return "Что именно мне запомнить?"
        mid = db.add_memory(fact)
        try:
            asyncio.get_running_loop().create_task(enrich_manual_memory(mid, fact, db))
        except RuntimeError:
            pass
        return random.choice([f"Запомнил: {fact}.", f"Хорошо, буду иметь в виду: {fact}."])

    # 2. Recall memories + user profile
    if re.search(r"\b(что\s+ты\s+(?:помнишь|знаешь\s+обо\s+мне)|что\s+запомнил|вспомни|напомни\s+про|какие\s+заметки|моя\s+память|мой\s+профиль)\b", text_low):
        kw = re.sub(r"\b(что|ты|помнишь|знаешь|запомнил|вспомни|обо\s+мне|про|о|все|всё|пожалуйста|джарвис|мой|профиль)\b", " ", text_low)
        kw = re.sub(r"\s+", " ", kw).strip(" ,.!?")
        prof = db.list_profile()
        mems = db.search_memories(kw, limit=6) if kw else db.list_memories()[:6]
        parts = []
        if not kw and prof:
            parts.append("По профилю: " + "; ".join(p["value_text"] for p in prof[:6]))
        if mems:
            parts.append("Из фактов: " + "; ".join(m["fact"] for m in mems))
        if not parts:
            return "В моей памяти пока пусто."
        return " ".join(parts) + "."

    # 3. Forget memory
    if re.search(r"\b(забудь|удали\s+(?:из\s+памяти|(?:всю\s+)?память)|очисти\s+(?:всю\s+)?память|сотри\s+(?:всю\s+)?память)\b", text_low):
        if re.search(r"\b(вс[её]|память)\b", text_low) and "про" not in text_low:
            if not re.search(r"\b(?:подтвержда\w*|точно|уверен\w*)\b", text_low):
                cur_cnt = len(db.list_memories()) if hasattr(db, "list_memories") else 0
                return (
                    f"Не буду стирать всю память случайно ({cur_cnt} {('запись' if (cur_cnt % 10 == 1 and cur_cnt % 100 != 11) else ('записи' if (2 <= cur_cnt % 10 <= 4 and not 12 <= cur_cnt % 100 <= 14) else 'записей'))}). "
                    "Если точно хотите очистить всё — скажите «подтверждаю, очисти всю память»."
                )
            cnt = db.delete_memories(None)
            return f"Память очищена, убрал записей: {cnt}."
        kw = re.sub(r"\b(забудь|удали|из\s+памяти|про|о|что|пожалуйста|джарвис)\b", " ", text_low)
        kw = re.sub(r"\s+", " ", kw).strip(" ,.!?")
        if not kw:
            return "Уточните, что именно нужно забыть?"
        cnt = db.delete_memories(kw)
        if cnt == 0:
            return f"Про «{kw}» я ничего не находил."
        return "Забыл, убрал из памяти."

    return None


ROOM_STOPWORDS = {
    "кухня", "кухню", "кухне", "спальня", "спальню", "спальне", "зал", "зале",
    "гостиная", "гостиную", "гостиной", "коридор", "коридоре", "ванна", "ванную",
    "ванной", "туалет", "туалете", "детская", "детскую", "детской", "кабинет",
    "привет", "всем", "везде", "дому", "комнатах",
}


def _handle_sleep_timer(text_low: str, mp: str, cur_vol: float | None) -> str | None:
    is_sleep_kw = bool(
        re.search(r"\b(таймер\w*\s+сна|сонн\w*\s+таймер)\b", text_low)
        or (
            re.search(r"\b(таймер\w*|постав\w*|засеки|выключ\w*|останов\w*|отмен\w*|сколько\s+осталось)\b", text_low)
            and re.search(r"\b(перед\s+сном|до\s+сна|на\s+ночь|сна)\b", text_low)
        )
    )
    is_media_off_in = bool(
        re.search(
            r"\b(выключ\w*|останов\w*|отключ\w*|убер\w*)\s+(?:всю\s+)?(музык\w*|радио|шум\w*|звук\w*|плеер\w*|воспроизведен\w*)\s+через\b",
            text_low,
        )
    )
    if not (is_sleep_kw or is_media_off_in):
        return None

    if re.search(r"\b(отмен\w*|удал\w*|сброс\w*|убер\w*\s+таймер)\b", text_low) and "через" not in text_low:
        cnt = db.cancel_sleep_timer()
        return "Таймер сна отменил." if cnt else "Таймер сна и не был включён."

    if re.search(r"\b(сколько|осталось|статус|проверь|есть\s+ли)\b", text_low):
        st = db.get_active_sleep_timer()
        if not st:
            return "Таймер сна сейчас не запущен."
        rem = max(0, int(st["trigger_at"] - time.time()))
        return f"До выключения осталось {format_duration_ru(rem)}."

    dur = parse_duration_seconds(text_low)
    if not dur:
        return "Через сколько минут выключить музыку?"
    vol = cur_vol if (cur_vol is not None and 0.05 <= cur_vol <= 1.0) else 0.7
    fade_sec = min(30, max(5, dur // 3))
    db.set_sleep_timer(time.time() + dur, mp, orig_volume=vol, fade_sec=fade_sec)
    return random.choice([
        f"Хорошо, через {format_duration_ru(dur)} музыка плавно затихнет и выключится.",
        f"Поставил таймер сна на {format_duration_ru(dur)} — потом всё тихо выключу.",
    ])


async def _handle_night_mode(text_low: str) -> str | None:
    if re.search(r"\b(ночн\w*\s+уведомлен\w*|что\s+приходило\s+ночью)\b", text_low):
        items = db.list_deferred_notifications(only_undelivered=True)
        if not items:
            return "За время тишины ничего нового не приходило."
        db.mark_deferred_delivered([x["id"] for x in items])
        summary = "; ".join(f"{x['text']}" for x in items[:5])
        return f"Пока был тихий режим, накопилось: {summary}."

    if not re.search(r"\b(ночн\w*\s+режим\w*|режим\w*\s+тишин\w*|не\s+беспоко\w*)\b", text_low):
        return None
    if re.search(r"\b(статус|включ[её]н\s+ли|какой|работает\s+ли)\b", text_low):
        return "Режим тишины сейчас включён." if scheduler.is_dnd_active() else "Режим тишины сейчас выключен."
    if re.search(r"\b(выключ\w*|отключ\w*|отмен\w*|сними)\b", text_low):
        db.set_setting("night_mode_manual", "0")
        db.set_setting("night_mode_manual_until_ts", "0")
        if datetime.now().hour >= 23 or datetime.now().hour < 7:
            db.set_setting("night_mode_auto", "0")
        db.set_setting("dnd_manual", "0")
        db.set_setting("dnd_until_ts", "0")
        db.set_setting("dnd_off_override", "0")
        await scheduler.sync_quiet_wake(scheduler.is_night_active())
        missed = db.list_deferred_notifications(only_undelivered=True)
        if missed:
            db.mark_deferred_delivered([x["id"] for x in missed])
            summary = "; ".join(x["text"] for x in missed[:4])
            return f"Режим тишины выключил. За это время накопилось: {summary}."
        return "Режим тишины выключил, вернул обычный звук."

    if re.search(r"\b(?:экран\w*|диспле\w*)\b", text_low):
        return None
    # Temporary DND: "не беспокой меня 2 часа" / "до утра"
    dur = parse_duration_seconds(text_low)
    if dur:
        db.set_setting("dnd_off_override", "0")
        db.set_setting("dnd_until_ts", str(time.time() + dur))
        return f"Включил режим «не беспокоить» на {format_duration_ru(dur)} — уведомления соберу в тихий буфер."
    if re.search(r"\bдо\s+утра\b", text_low):
        now = datetime.now()
        morning = now.replace(hour=8, minute=0, second=0, microsecond=0)
        if morning <= now:
            from datetime import timedelta
            morning += timedelta(days=1)
        db.set_setting("dnd_off_override", "0")
        db.set_setting("dnd_until_ts", str(morning.timestamp()))
        await scheduler.sync_quiet_wake(True)
        return "Понял, не беспокою до утра. Всё несрочное зачитаю потом."

    if re.search(r"\b(включ\w*|активиру\w*|постав\w*)\b", text_low) or "не беспоко" in text_low or len(text_low.split()) <= 3:
        is_dnd_phrase = "не беспоко" in text_low or "тишин" in text_low
        db.set_setting("dnd_off_override", "0")
        if is_dnd_phrase:
            db.set_setting("dnd_manual", "1")
        else:
            db.set_setting("night_mode_manual", "1")
            db.set_setting("night_mode_manual_until_ts", str(next_morning_ts()))
        await scheduler.sync_quiet_wake(True)
        return "Включил тихий режим — уведомления буду откладывать, отклик без звона."
    return None


def _humanize_delayed_cmd(cmd: str) -> str:
    """Convert imperative command like 'выключи свет в зале' -> 'выключу свет в зале'."""
    verb_map = [
        (r"^выключ[иь](?:те)?\b", "выключу"),
        (r"^включ[иь](?:те)?\b", "включу"),
        (r"^отключ[иь](?:те)?\b", "отключу"),
        (r"^постав[ьи](?:те)?\b", "поставлю"),
        (r"^запуст[иь](?:те)?\b", "запущу"),
        (r"^останов[иь](?:те)?\b", "остановлю"),
        (r"^откр(?:ой|ойте)\b", "открою"),
        (r"^закр(?:ой|ойте)\b", "закрою"),
        (r"^убав[ьи](?:те)?\b", "убавлю"),
        (r"^прибав[ьи](?:те)?\b", "прибавлю"),
        (r"^переключ[иь](?:те)?\b", "переключу"),
        (r"^сдела[й](?:те)?\b", "сделаю"),
        (r"^убер[иь](?:те)?\b", "уберу"),
        (r"^активиру[й](?:те)?\b", "активирую"),
    ]
    c = cmd.strip()
    for pat, repl in verb_map:
        nc = re.sub(pat, repl, c, count=1, flags=re.IGNORECASE)
        if nc != c:
            return nc
    return f"выполню: {c}"


def _handle_delayed_actions(text_low: str, sat: str, mp: str) -> str | None:
    if re.search(r"\b(какие|список|покажи)\s+(?:отложенн\w*|запланированн\w*)\s+(?:команд\w*|действи\w*)\b", text_low):
        acts = db.list_scheduled_actions(only_pending=True)
        if not acts:
            return "Отложенных команд сейчас нет."
        lines = []
        for a in acts[:5]:
            dt = datetime.fromtimestamp(a["trigger_at"])
            lines.append(f"в {dt.strftime('%H:%M')} — {a['command_text']}")
        return f"Запланировано: {'; '.join(lines)}."

    if re.search(r"\b(отмен\w*|удал\w*|убер\w*)\s+отложенн\w*\b", text_low):
        kw = re.sub(r"\b(отмен\w*|удал\w*|убер\w*|отложенн\w*|команд\w*|действи\w*|все|пожалуйста)\b", " ", text_low)
        kw = re.sub(r"\s+", " ", kw).strip(" ,.!?")
        cnt = db.delete_scheduled_actions(kw if len(kw) >= 2 else None)
        if cnt == 0:
            return "Подходящих отложенных команд не нашёл."
        return "Отложенную команду отменил." if cnt == 1 else f"Отменил отложенных команд: {cnt}."

    spec = parse_delayed_action_spec(text_low)
    if not spec:
        return None
    db.add_scheduled_action(spec["trigger_at"], spec["command_text"], sat, mp)
    dt: datetime = spec["trigger_dt"]
    now = datetime.now()
    if spec["delay_sec"] <= 7200 and "через" in text_low:
        when_str = f"через {format_duration_ru(spec['delay_sec'])}"
    elif dt.date() == now.date():
        when_str = f"сегодня в {dt.strftime('%H:%M')}"
    else:
        when_str = f"завтра в {dt.strftime('%H:%M')}"
    spoken_act = _humanize_delayed_cmd(spec["command_text"])
    return random.choice([
        f"Хорошо, {spoken_act} {when_str}.",
        f"Договорились, {spoken_act} {when_str}.",
    ])


def _handle_focus_mode(text_low: str, sat: str, mp: str) -> tuple[str, bool] | None:
    is_focus_kw = bool(
        re.search(r"\b(режим\w*\s+фокус\w*|фокус\s+на\s+\d+|помодор\w*|я\s+работаю|режим\w*\s+работ\w*)\b", text_low)
        or (re.search(r"\b(фокус\w*|поработа\w*|сосредоточ\w*)\b", text_low) and re.search(r"\b(включ\w*|постав\w*|запуст\w*|отмен\w*|выключ\w*|стоп|осталось|сколько|на\s+\d+)\b", text_low))
    )
    if not is_focus_kw:
        return None

    if re.search(r"\b(сколько|осталось|статус|идет\s+ли|включ[её]н\s+ли)\b", text_low):
        rem = scheduler.focus_remaining_sec()
        if rem <= 0:
            return ("Режим фокуса сейчас не включён.", False)
        lbl = db.get_setting("focus_label", "") or ""
        lbl_s = f" («{lbl}»)" if lbl else ""
        return (f"До конца фокуса{lbl_s} осталось {format_duration_ru(rem)}.", False)

    if re.search(r"\b(отмен\w*|выключ\w*|отключ\w*|останов\w*|законч\w*|стоп|хватит)\b", text_low):
        was = scheduler.focus_remaining_sec() > 0
        db.set_setting("focus_until_ts", "0")
        db.set_setting("focus_label", "")
        db.set_setting("focus_pomodoro", "")
        return (("Режим фокуса завершил, уведомления снова активны." if was else "Режим фокуса и так не запущен."), False)

    dur = parse_duration_seconds(text_low)
    if not dur:
        dur = 25 * 60  # Classic Pomodoro 25 min default

    wants_rain = bool(re.search(r"\b(дожд\w*|шум\w*)\b", text_low))
    is_pomodoro = bool("помодор" in text_low and dur == 25 * 60)
    m_lbl = re.search(r"(?:для|на\s+тему|под)\s+([а-яёa-z0-9\s]{2,30})$", text_low)
    label = m_lbl.group(1).strip(" .!?") if m_lbl and "дожд" not in m_lbl.group(1) else ""

    db.set_setting("focus_until_ts", str(time.time() + dur))
    db.set_setting("focus_label", label)
    db.set_setting("focus_sat", sat)
    db.set_setting("focus_mp", mp)
    db.set_setting("focus_pomodoro", "work" if is_pomodoro else "")
    try:
        asyncio.create_task(scheduler.push_oled_toast("ПОМОДОРО 25М" if is_pomodoro else "ФОКУС", 3000))
    except RuntimeError:
        pass

    lbl_s = f" («{label}»)" if label else ""
    rain_s = " и включаю тихий дождь" if wants_rain else ""
    if is_pomodoro:
        try:
            asyncio.create_task(scheduler.prerender_f5_phrase("Помодоро завершён, сэр. Время пятиминутного перерыва."))
        except RuntimeError:
            pass
        return (
            f"Запустил Помодоро{lbl_s}: {format_duration_ru(dur)} работы, затем 5 минут перерыва{rain_s}. Лишние уведомления отложу.",
            wants_rain,
        )
    return (
        f"Включил режим фокуса{lbl_s} на {format_duration_ru(dur)} — лишние уведомления отложу{rain_s}. Продуктивной работы!",
        wants_rain,
    )


def _handle_cinema_mode(text_low: str) -> tuple[str, str] | None:
    if not re.search(
        r"\b(режим\w*\s+(?:кино|сериал\w*)|кинорежим\w*|мы\s+смотрим\s+(?:фильм|кино|сериал\w*)|смотрим\s+(?:фильм|кино|сериал\w*))\b",
        text_low,
    ):
        return None
    if re.search(r"\b(?:не\s+включай|не\s+надо|не\s+запускай)\b", text_low):
        return None
    if re.search(r"\b(выключ\w*|отключ\w*|отмен\w*|закончили)\b", text_low):
        db.set_setting("cinema_mode", "0")
        db.set_setting("cinema_mode_until_ts", "0")
        return ("Режим кино отключил, порог срабатывания вернул к обычному. Я на связи.", "off")
    db.set_setting("cinema_mode", "1")
    db.set_setting("cinema_mode_until_ts", str(int(time.time() + 4 * 3600)))
    c_cut = int(float(db.get_setting("wake_cinema_cutoff", "97") or 97))
    return (f"Включаю режим кино на 4 часа. Поднимаю порог срабатывания до {c_cut}%, приглушаю свет и откладываю уведомления.", "on")


def _normalize_habit_name(raw: str) -> str:
    r = raw.lower().strip(" .!?")
    if re.search(r"таблет|лекарств|витамин|пилюл", r):
        if "витамин" in r:
            return "приём витаминов"
        return "приём таблетки"
    if re.search(r"кот|кошк|собак|питомц|корм", r):
        return "кормление питомца"
    if re.search(r"цвет|растен", r):
        return "полив цветов"
    if "зарядк" in r or "трениров" in r:
        return "зарядка"
    return r


def _handle_habits(text_low: str, sat: str, mp: str) -> str | None:
    # 1. Evening watch rule: "напоминай о витаминах в 21:00 если не отметил"
    if re.search(r"\bнапомина\w*\b", text_low) and re.search(r"\b(если\s+не\s+отмет\w*|каждый\s+вечер|каждый\s+день)\b", text_low):
        hhmm = extract_hhmm(text_low)
        if hhmm:
            t_str = f"{hhmm[0]:02d}:{hhmm[1]:02d}"
            kw = re.sub(r"\b(напомина\w*|мне|о|про|об|если\s+не\s+отмет\w*|каждый\s+(?:день|вечер)|пожалуйста|джарвис)\b", " ", text_low)
            kw = kw.replace(hhmm[2], " ")
            kw = re.sub(r"\s+", " ", kw).strip(" ,.!?")
            h_name = _normalize_habit_name(kw or "привычка")
            db.add_habit_watch(h_name, t_str, sat, mp)
            return f"Хорошо, если до {t_str} не отметите {h_name}, я напомню."

    # 2. Query today's or last habit
    if re.search(r"\b(что\s+я\s+сегодня\s+отмечал|история\s+привычек|список\s+привычек)\b", text_low):
        today = db.list_habits_today()
        if not today:
            return "Сегодня вы ещё ничего не отмечали."
        parts = [f"{h['name']} в {datetime.fromtimestamp(h['logged_at']).strftime('%H:%M')}" for h in today]
        return f"Сегодня отмечено: {', '.join(parts)}."

    if re.search(r"\b(когда\s+я\s+(?:последний\s+раз|сегодня)|я\s+сегодня|сегодня\s+ли\s+я)\b", text_low) and re.search(
        r"\b(пил\w*|выпил\w*|принял\w*|принимал\w*|кормил\w*|покормил\w*|полил\w*|поливал\w*|отмечал\w*|дел\w*|таблет\w*|витамин\w*|кот\w*|цвет\w*|зарядк\w*)\b",
        text_low,
    ):
        kw = _normalize_habit_name(text_low)
        last = db.get_last_habit(kw)
        if not last:
            return f"Пока не вижу отметок про {kw}."
        dt = datetime.fromtimestamp(last["logged_at"])
        today_str = datetime.now().strftime("%Y-%m-%d")
        if last["date_str"] == today_str:
            return f"Да, сегодня в {dt.strftime('%H:%M')} вы это уже отметили."
        return f"Последняя отметка была {dt.strftime('%d.%m в %H:%M')}."

    # 3. Log habit event
    m_log = re.match(
        r"^(?:пожалуйста\s+|джарвис\s+)?(?:я\s+(?:уже\s+)?)?(выпил\w*|принял\w*|покормил\w*|накормил\w*|полил\w*|сделал\w*|отметь(?:\s+привычку)?|запиши\s+привычку)\s+(.+)$",
        text_low,
    )
    if m_log:
        verb, obj = m_log.group(1), m_log.group(2)
        if re.search(r"\b(таймер|будильник|напомн|список\s+покупок|свет|музык)\b", obj):
            return None
        canon = _normalize_habit_name(f"{verb} {obj}")
        db.log_habit(canon)
        now_hm = datetime.now().strftime("%H:%M")
        return random.choice([
            f"Отметил в {now_hm}: {canon}.",
            f"Хорошо, записал время — {now_hm}, {canon}.",
        ])

    return None


def _handle_notes(text: str, text_low: str) -> str | None:
    # 1. Clear / delete notes
    if re.search(r"\b(удали|очисти|убери)\b", text_low) and re.search(r"\b(записк\w*|доск\w*\s+записок|сообщени\w*\s+(?:для|с\s+доски))\b", text_low):
        cnt = db.delete_notes()
        return "Доску записок очистил." if cnt else "На доске записок и так пусто."

    # 2. Read notes
    if re.search(
        r"\b(есть\s+ли\s+(?:сообщени\w*|записк\w*)|какие\s+(?:есть\s+)?(?:записк\w*|сообщени\w*)|прочита\w*\s+(?:записк\w*|сообщени\w*|доск\w*)|доск\w*\s+записок|сообщени\w*\s+для\s+[а-яёa-z]+)\b",
        text_low,
    ):
        m_rec = re.search(r"\bдля\s+([а-яёa-z]+)\b", text_low)
        rec = m_rec.group(1) if m_rec else None
        notes = db.list_notes(recipient=rec, only_unread=True)
        if not notes:
            notes = db.list_notes(recipient=rec, only_unread=False)
        if not notes:
            return f"Для {rec} пока ничего не оставляли." if rec else "Новых записок нет."
        parts = [
            (f"Для {n['recipient']} — {n['text']}" if n["recipient"] else n["text"])
            for n in notes[:6]
        ]
        db.mark_notes_read(recipient=rec)
        return ". ".join(parts) + "."

    # 3. Add note: "оставь сообщение/записку для Имя: текст" OR "передай Имя, что текст"
    m_note = re.match(
        r"^(?:пожалуйста\s+|джарвис\s+)?(?:оставь|запиши)\s+(?:сообщени\w*|записк\w*|заметк\w*)(?:\s+для)?\s+([а-яёa-z]+)(?:[:,]?\s*(?:что\s+)?)?(.+)$",
        text.strip(),
        re.IGNORECASE,
    )
    if not m_note:
        m_note = re.match(
            r"^(?:пожалуйста\s+|джарвис\s+)?передай\s+(?:для\s+)?([а-яёa-z]+)\s*,?\s*что\s+(.+)$",
            text.strip(),
            re.IGNORECASE,
        )
    if m_note:
        rec = m_note.group(1).strip(" ,:")
        body = m_note.group(2).strip(" .")
        if rec.lower() in ROOM_STOPWORDS:
            return None
        if len(body) < 2:
            return "Что именно передать?"
        db.add_note(rec.capitalize(), body)
        return random.choice([
            f"Записал для {rec.capitalize()}: {body}.",
            f"Хорошо, оставлю для {rec.capitalize()}: {body}.",
        ])

    return None


class MemoryAddRequest(BaseModel):
    fact: str
    tags: str = ""


class TelegramSendRequest(BaseModel):
    text: str


class TelegramConfigRequest(BaseModel):
    bot_token: str
    chat_id: str


class ProfileUpsertRequest(BaseModel):
    key_name: str
    value_text: str
    category: str = "manual"


class PronunciationPayload(BaseModel):
    word: str
    pronunciation: str = ""


class SkillCreatePayload(BaseModel):
    prompt: str


class SkillExecutePayload(BaseModel):
    skill: str
    query: str = ""


class SkillManagePayload(BaseModel):
    skill: str
    action: str = "toggle"


class ImaginePayload(BaseModel):
    prompt: str
    caption: str = ""
    send_telegram: bool = True
    dry_run: bool = False


async def _handle_skills_voice(text: str, text_low: str) -> str | None:
    # 1. Create a new self-coded Python skill
    if re.match(
        r"^(?:пожалуйста\s+|джарвис\s+)?(?:(?:напиши|создай|добавь|сделай|сгенерируй)\s+(?:себе\s+|новый\s+|новое\s+|новую\s+)*(?:навык|скилл|умени[ея]|способност[ьи]|функци[юя]|модул[ья])|научись)\b",
        text_low,
    ):
        async def _tg_cb(msg: str, reply_markup: dict | None = None) -> None:
            await scheduler.send_telegram(msg, reply_markup=reply_markup)

        _, reply, _ = await create_skill_from_prompt(text, db, notify_telegram=_tg_cb)
        return reply

    # 2. List skills
    if re.search(
        r"\b(какие|список|покажи|перечисли)\s+(?:у\s+тебя\s+|тво[их]+\s+|есть\s+)*(?:навык\w*|скилл\w*|умени\w*|способност\w*)\b",
        text_low,
    ):
        skills = db.list_skills()
        if not skills:
            return "Самописных навыков пока нет. Можете сказать: напиши себе навык или умение — и я добавлю новый."
        names = [f"{s['title']}{' (выкл)' if not s['enabled'] else ''}" for s in skills[:6]]
        return f"Мои навыки: {', '.join(names)}."

    # 3. Rollback / Delete / Toggle skills
    if re.search(r"\b(откати|удали|убери|отключи|выключи|включи)\b", text_low) and re.search(
        r"\b(навык\w*|скилл\w*|умени\w*|способност\w*)\b", text_low
    ):
        skills = db.list_skills()
        if not skills:
            return "У меня пока нет ни одного самописного навыка."
        is_rollback_last = bool(re.search(r"\b(последн\w*|откати)\b", text_low))
        target_sk = None
        if is_rollback_last:
            target_sk = skills[0]
        else:
            kw = re.sub(
                r"\b(пожалуйста|джарвис|откати|удали|убери|отключи|выключи|включи|навык\w*|скилл\w*|умени\w*|способност\w*|свой|своё|мой)\b",
                " ",
                text_low,
            )
            kw = re.sub(r"\s+", " ", kw).strip(" ,.!?")
            if kw:
                for sk in skills:
                    if kw in sk["title"].lower() or kw in sk["slug"].lower() or any(kw in t for t in sk["triggers"]):
                        target_sk = sk
                        break
        if not target_sk:
            return "Не нашёл такой навык."
        if re.search(r"\b(откати|удали|убери)\b", text_low):
            slug = db.delete_skill_by_id(target_sk["id"])
            if slug:
                delete_skill_file(slug)
            return f"Навык «{target_sk['title']}» удалён и откатан, сэр."
        want_en = bool(re.search(r"\bвключи\b", text_low)) and not re.search(r"\b(отключи|выключи)\b", text_low)
        if bool(target_sk["enabled"]) != want_en:
            db.toggle_skill(target_sk["id"])
        return f"Навык «{target_sk['title']}» {'включён' if want_en else 'отключён'}."

    return None


F5_API_URL = os.environ.get("F5_API_URL", "http://127.0.0.1:10202")
WEB_DIST_DIR = os.environ.get("WEB_DIST_DIR", "/app/web_dist")
_SESSION_SECRET = hashlib.sha256((os.environ.get("HA_TOKEN", "") or "jarvis-local-salt").encode("utf-8")).digest()

if os.path.isdir(os.path.join(WEB_DIST_DIR, "_next")):
    app.mount("/_next", StaticFiles(directory=os.path.join(WEB_DIST_DIR, "_next")), name="next_static")


def _sign_pin_token(pin: str) -> str:
    return hmac.new(_SESSION_SECRET, pin.encode("utf-8"), hashlib.sha256).hexdigest()


def _is_pin_authenticated(request: Request) -> bool:
    pin = (db.get_setting("admin_pin", "") or "").strip()
    if not pin:
        return True
    cookie = (request.cookies.get("jarvis_session") or "").strip()
    return bool(cookie and hmac.compare_digest(cookie, _sign_pin_token(pin)))


@app.get("/", response_class=HTMLResponse)
@app.get("/ui", response_class=HTMLResponse)
def ui_dashboard():
    index_path = os.path.join(WEB_DIST_DIR, "index.html")
    if os.path.isfile(index_path):
        return FileResponse(index_path, media_type="text/html")
    return HTMLResponse(DASHBOARD_HTML)


def _serve_web_asset(asset_name: str):
    path = os.path.join(WEB_DIST_DIR, asset_name)
    if os.path.isfile(path):
        return FileResponse(path)
    return JSONResponse({"detail": "Not Found"}, status_code=404)


@app.get("/icon.svg")
def web_icon_svg():
    return _serve_web_asset("icon.svg")


@app.get("/icon-light-32x32.png")
def web_icon_light():
    return _serve_web_asset("icon-light-32x32.png")


@app.get("/icon-dark-32x32.png")
def web_icon_dark():
    return _serve_web_asset("icon-dark-32x32.png")


@app.get("/apple-icon.png")
def web_apple_icon():
    return _serve_web_asset("apple-icon.png")


@app.get("/ui/state")
@app.get("/api/ui/state")
async def ui_state() -> dict:
    with db._lock:
        emb_ids = {
            r[0]
            for r in db._conn.execute("SELECT id FROM memories WHERE embedding IS NOT NULL").fetchall()
        }
    mems = db.list_memories()
    for m in mems:
        m["has_vector"] = m["id"] in emb_ids

    rems = db.list_reminders(only_pending=True)
    for r in rems:
        r["trigger_str"] = datetime.fromtimestamp(r["trigger_at"]).strftime("%d.%m %H:%M")

    acts = db.list_scheduled_actions(only_pending=True)
    for a in acts:
        a["trigger_str"] = datetime.fromtimestamp(a["trigger_at"]).strftime("%d.%m %H:%M:%S")

    prons = {}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.5)) as session:
            async with session.get(f"{F5_API_URL}/pronunciations") as resp:
                if resp.status == 200:
                    prons = (await resp.json()).get("items") or {}
    except Exception:
        pass

    home_snap = await fetch_home_snapshot(db)
    media_snap = await get_now_playing(scheduler)
    svc_map = dict(scheduler.svc_status or {})
    svc_map["Home Assistant"] = bool(home_snap.get("ha_online"))
    tok, cid = scheduler.get_telegram_credentials()
    svc_map["Telegram Bot"] = bool(tok and cid)

    try:
        guard_thr = float(db.get_setting("guard_threshold_db", "-38.0") or -38.0)
    except ValueError:
        guard_thr = -38.0

    return {
        "health": health(),
        "system": _local_system_metrics(),
        "services": svc_map,
        "home": home_snap,
        "media": media_snap,
        "guard": {
            "enabled": db.get_setting("guard_mode", "0") == "1",
            "threshold_db": guard_thr,
            "noise_db": scheduler.latest_noise_db,
        },
        "adaptive_wake": {
            "enabled": db.get_setting("adaptive_wake_enabled", "1") == "1",
            "playing": scheduler.is_music_playing,
            "active_cutoff": scheduler.current_wake_cutoff,
            "base_cutoff": int(float(db.get_setting("wake_base_cutoff", "86") or 86)),
            "music_cutoff": int(float(db.get_setting("wake_music_cutoff", "80") or 80)),
        },
        "voice_profiles": db.list_voice_profiles(include_embedding=False),
        "guest_guard": db.get_setting("guest_guard", "1") == "1",
        "modes": {
            "night_mode": scheduler.is_night_active(),
            "night_manual": db.get_setting("night_mode_manual", "0") == "1",
            "night_auto": db.get_setting("night_mode_auto", "1") == "1",
            "dnd_mode": scheduler.is_dnd_active(),
            "dnd_manual": db.get_setting("dnd_manual", "0") == "1",
            "dnd_off_override": db.get_setting("dnd_off_override", "0") == "1",
            "cinema_mode": scheduler.is_cinema_active(),
            "calendar_ics_url": db.get_setting("calendar_ics_url", "") or "",
        },
        "focus": {
            "active": scheduler.is_focus_active(),
            "remaining_sec": scheduler.focus_remaining_sec(),
            "label": db.get_setting("focus_label", "") or "",
        },
        "profile": db.list_profile(),
        "memories": mems,
        "memories_with_vectors": len(emb_ids),
        "pronunciations": prons,
        "artist_aliases": db.list_artist_aliases(),
        "backups": db.list_backups(),
        "frigate_watches": db.list_frigate_watches(only_active=True),
        "alarms": db.list_alarms(only_enabled=True),
        "all_alarms": db.list_alarms(only_enabled=False),
        "reminders": rems,
        "scheduled_actions": acts,
        "deferred_notifications": db.list_deferred_notifications(only_undelivered=True),
        "recent_turns": db.get_recent_turns(max_age_sec=86400 * 3, limit=120),
        "skills": db.list_skills(),
        "routines": db.list_routines(),
        "liked_tracks": db.list_liked_tracks(limit=20),
    }


class UiModesRequest(BaseModel):
    night_mode: bool | None = None
    night_auto: bool | None = None
    dnd_mode: bool | None = None
    cinema_mode: bool | None = None


class CalendarConfigRequest(BaseModel):
    ics_url: str = ""


class AlarmCreateRequest(BaseModel):
    time_hhmm: str
    weekdays: str = ""
    label: str = "Будильник"


class ReminderCreateRequest(BaseModel):
    text: str
    minutes: int = 30


class PinLoginRequest(BaseModel):
    pin: str = ""


class TtsPreviewRequest(BaseModel):
    text: str = "К вашим услугам, сэр. Все системы работают штатно."
    voice: str = "jarvis"


class ManagedServerPayload(BaseModel):
    name: str
    host: str
    port: int = 22
    username: str = "root"
    secret: str = ""
    auth_type: str = "password"


@app.get("/api/servers")
def list_servers_api(request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    return {"ok": True, "servers": db.list_managed_servers()}


@app.post("/api/servers")
def upsert_server_api(req: ManagedServerPayload, request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    if not req.host.strip():
        return JSONResponse({"ok": False, "error": "Укажите IP или домен сервера"}, status_code=400)
    srv = db.upsert_managed_server(req.name, req.host, req.username, req.secret, req.port, req.auth_type)
    return {"ok": True, "server": srv}


@app.post("/api/servers/test")
async def test_server_api(req: ManagedServerPayload, request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    if not req.host.strip():
        return JSONResponse({"ok": False, "error": "Укажите IP или домен сервера"}, status_code=400)
    res = await inspect_remote_server(
        req.host.strip(),
        int(req.port or 22),
        (req.username or "root").strip(),
        req.secret or "",
        req.auth_type or "password",
        (req.name or req.host).strip(),
    )
    return res


@app.delete("/api/servers/{srv_id}")
def delete_server_api(srv_id: int, request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    return {"ok": db.delete_managed_server(srv_id)}


@app.post("/api/servers/{srv_id}/check")
async def check_server_api(srv_id: int, request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    srv = db.get_managed_server_with_secret(srv_id)
    if not srv:
        return JSONResponse({"ok": False, "error": "Сервер не найден"}, status_code=404)
    res = await inspect_remote_server(
        srv["host"], srv["port"], srv["username"], srv["secret"], srv["auth_type"], srv["name"]
    )
    db.update_managed_server_check(srv["id"], res["status"], res["spoken_summary"])
    return {**res, "servers": db.list_managed_servers()}


class MediaControlPayload(BaseModel):
    action: str
    volume_pct: int | None = None


class YtPlayPayload(BaseModel):
    query: str = ""
    entity_id: str | None = None
    defer_after_tts: bool = False
    satellite_entity_id: str | None = None


class YtStopPayload(BaseModel):
    stop_player: bool = False
    entity_id: str | None = None


class IntercomSpeakPayload(BaseModel):
    text: str


class GuardConfigPayload(BaseModel):
    enabled: bool | None = None
    threshold_db: float | None = None


class RoutineCreatePayload(BaseModel):
    text: str = ""
    title: str = ""
    trigger_type: str = "phrase"
    trigger_json: str = "{}"
    action_text: str = ""
    steps_json: str = ""
    steps: list[dict] | None = None
    enabled: bool | None = None


@app.get("/api/media/now_playing")
async def api_media_now_playing() -> dict:
    return {"ok": True, "media": await get_now_playing(scheduler)}


@app.post("/api/media/control")
async def api_media_control(req: MediaControlPayload) -> dict:
    res = await control_media_player(req.action, scheduler, db, req.volume_pct)
    res["media"] = await get_now_playing(scheduler)
    res["liked_tracks"] = db.list_liked_tracks(limit=20)
    return res


@app.get("/media/yt/file/{video_id}.mp3")
async def media_yt_file(video_id: str, start: float = 0.0):
    if not VALID_VID_RE.match(video_id or ""):
        return Response(status_code=400, content="Invalid video_id")
    try:
        path = await yt_music.ensure_track_mp3(video_id)
    except Exception as e:
        _LOGGER.warning("media_yt_file failed for %s: %s", video_id, e)
        return Response(status_code=502, content=f"Audio fetch failed: {e}")
    if start >= 3.0:
        seek_s = round(float(start), 1)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-loglevel", "error",
            "-ss", str(seek_s),
            "-i", str(path),
            "-vn", "-acodec", "copy",
            "-f", "mp3", "pipe:1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

        async def _gen_seek():
            try:
                while proc.stdout is not None:
                    chunk = await proc.stdout.read(8192)
                    if not chunk:
                        break
                    yield chunk
            finally:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    try:
                        await proc.wait()
                    except Exception:
                        pass

        return StreamingResponse(_gen_seek(), media_type="audio/mpeg")
    return FileResponse(str(path), media_type="audio/mpeg", filename=f"{video_id}.mp3")


@app.get("/media/yt/status")
@app.get("/api/media/yt/status")
async def media_yt_status() -> dict:
    return {"ok": True, **yt_music.status()}


@app.get("/media/yt/search")
@app.get("/api/media/yt/search")
async def media_yt_search(q: str = "", limit: int = 6) -> dict:
    tracks = await yt_music.search_tracks(q, db=db, limit=max(1, min(20, limit)))
    return {"ok": True, "count": len(tracks), "tracks": tracks}


@app.post("/media/yt/play")
@app.post("/api/media/yt/play")
async def media_yt_play(req: YtPlayPayload) -> dict:
    return await yt_music.play_query(
        req.query,
        scheduler,
        db,
        entity_id=req.entity_id,
        defer_after_tts=req.defer_after_tts,
        satellite_entity_id=req.satellite_entity_id,
    )


@app.post("/media/radio/play")
@app.post("/api/media/radio/play")
async def media_radio_play(req: YtPlayPayload) -> dict:
    return await yt_music.play_radio(
        req.query,
        scheduler,
        entity_id=req.entity_id,
        defer_after_tts=req.defer_after_tts,
        satellite_entity_id=req.satellite_entity_id,
    )


@app.get("/media/radio/stream/{radio_id}.mp3")
async def media_radio_stream(radio_id: str):
    if not VALID_VID_RE.match(radio_id or ""):
        return Response(status_code=400, content="Invalid radio_id")
    st = yt_music.get_radio_stream(radio_id)
    if not st or not st.get("url"):
        return Response(status_code=404, content="Radio station not active")
    src_url = str(st["url"])
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-loglevel", "error",
        "-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5",
        "-user_agent", "VLC/3.0",
        "-i", src_url,
        "-vn", "-acodec", "libmp3lame", "-ar", "48000", "-ac", "1", "-ab", "128k",
        "-f", "mp3", "pipe:1",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )

    async def _gen():
        try:
            while proc.stdout is not None:
                chunk = await proc.stdout.read(4096)
                if not chunk:
                    break
                yield chunk
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    await proc.wait()
                except Exception:
                    pass

    return StreamingResponse(_gen(), media_type="audio/mpeg")


@app.post("/media/yt/queue")
@app.post("/api/media/yt/queue")
async def media_yt_queue(req: YtPlayPayload) -> dict:
    return await yt_music.queue_query(req.query, scheduler, db, entity_id=req.entity_id)


class MemorySearchPayload(BaseModel):
    query: str = ""
    limit: int = 6


@app.post("/api/memory/search")
async def api_memory_search(req: MemorySearchPayload) -> dict:
    q = (req.query or "").strip()
    lim = max(1, min(12, int(req.limit or 6)))
    q_emb = await embed_text(q, timeout_sec=0.8) if len(q.split()) >= 2 else None
    mems = db.search_memories(q, limit=lim, query_embedding=q_emb) if q else db.list_memories()[:lim]
    notes = db.list_notes(only_unread=False)
    q_low = q.lower()
    matched_notes = [
        {"recipient": n["recipient"], "text": n["text"], "read": bool(n["read"])}
        for n in notes
        if not q_low or q_low in n["text"].lower() or q_low in (n["recipient"] or "").lower()
    ][:5]
    turns = db.get_recent_turns(max_age_sec=86400.0, limit=12)
    matched_turns = [
        {"role": t["role"], "text": t["text"]}
        for t in turns
        if not q_low or any(w in t["text"].lower() for w in q_low.split() if len(w) >= 3)
    ][-5:]
    return {
        "ok": True,
        "memories": [m["fact"] for m in mems],
        "notes": matched_notes,
        "recent_turns": matched_turns,
    }


@app.post("/media/yt/next")
@app.post("/api/media/yt/next")
async def media_yt_next() -> dict:
    return await yt_music.play_next(scheduler, db)


@app.post("/media/yt/restart")
@app.post("/api/media/yt/restart")
async def media_yt_restart() -> dict:
    return await yt_music.play_restart(scheduler, db)


@app.post("/media/yt/prev")
@app.post("/api/media/yt/prev")
async def media_yt_prev() -> dict:
    return await yt_music.play_prev(scheduler, db)


@app.post("/media/yt/stop")
@app.post("/api/media/yt/stop")
async def media_yt_stop(req: YtStopPayload | None = None) -> dict:
    yt_eid = yt_music.entity_id
    yt_music.stop()
    if req and req.stop_player:
        eid = (req.entity_id or "").strip() or yt_eid or DEFAULT_MEDIA_PLAYER
        await scheduler._ha_post("/api/services/media_player/media_stop", {"entity_id": eid})
    return {"ok": True, "speech": "Остановил музыку.", **yt_music.status()}


@app.post("/media/yt/pause")
@app.post("/api/media/yt/pause")
async def media_yt_pause() -> dict:
    yt_music.set_paused(True)
    return {"ok": True, **yt_music.status()}


@app.post("/media/yt/resume")
@app.post("/api/media/yt/resume")
async def media_yt_resume(req: YtPlayPayload | None = None) -> dict:
    r = await yt_music.resume(
        scheduler,
        db,
        entity_id=req.entity_id if req else None,
        defer_after_tts=req.defer_after_tts if req else False,
        satellite_entity_id=req.satellite_entity_id if req else None,
    )
    return {**yt_music.status(), **r}


@app.post("/api/intercom/speak")
async def api_intercom_speak(req: IntercomSpeakPayload) -> dict:
    return await broadcast_tts_text(req.text, scheduler)


@app.post("/api/intercom/audio")
async def api_intercom_audio(request: Request) -> dict:
    raw = await request.body()
    if not raw or len(raw) < 100:
        return {"ok": False, "error": "Пустой аудиопоток"}
    return await convert_and_broadcast_audio(raw, scheduler)


@app.get("/api/intercom/clip/{clip_id}.wav")
def api_intercom_clip(clip_id: str):
    data = get_intercom_clip(clip_id)
    if not data:
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return Response(content=data, media_type="audio/wav")


@app.post("/api/guard")
def api_guard_config(req: GuardConfigPayload) -> dict:
    if req.enabled is not None:
        db.set_setting("guard_mode", "1" if req.enabled else "0")
    if req.threshold_db is not None:
        db.set_setting("guard_threshold_db", str(round(float(req.threshold_db), 1)))
    try:
        thr = float(db.get_setting("guard_threshold_db", "-38.0") or -38.0)
    except ValueError:
        thr = -38.0
    return {
        "ok": True,
        "enabled": db.get_setting("guard_mode", "0") == "1",
        "threshold_db": thr,
        "noise_db": scheduler.latest_noise_db,
    }


@app.get("/api/routines")
def api_list_routines() -> dict:
    return {"ok": True, "routines": db.list_routines()}


@app.post("/api/routines")
async def api_create_routine(req: RoutineCreatePayload) -> dict:
    if req.text.strip():
        res = await create_voice_routine(req.text.strip(), db, scheduler)
        if res:
            return {**res, "routines": db.list_routines()}
        return {"ok": False, "error": "Не удалось распознать условие или расписание. Пример: «если я сказал \"пора спать\", то выключи свет и включи ночник на 20 минут»"}
    steps_list = req.steps if isinstance(req.steps, list) else []
    steps_raw = req.steps_json.strip() if req.steps_json.strip() else (json.dumps(steps_list, ensure_ascii=False) if steps_list else "[]")
    if not req.action_text.strip() and steps_list:
        act_txt = "; ".join(str(s.get("label") or s.get("text") or s.get("kind") or "").strip() for s in steps_list if isinstance(s, dict) and (s.get("label") or s.get("text")))
    else:
        act_txt = req.action_text.strip()
    if not act_txt and steps_raw == "[]":
        return {"ok": False, "error": "Укажите хотя бы одно действие"}
    rt = db.add_routine(
        req.title or act_txt or "Новая автоматизация",
        req.trigger_type or "phrase",
        req.trigger_json or "{}",
        act_txt or req.title or "Сценарий",
        steps_json=steps_raw,
    )
    if req.enabled is False:
        rt = db.update_routine(rt["id"], enabled=False) or rt
    return {"ok": True, "routine": rt, "routines": db.list_routines()}


@app.put("/api/routines/{rid}")
async def api_update_routine(rid: int, req: RoutineCreatePayload) -> dict:
    existing = db.get_routine(rid)
    if not existing:
        return JSONResponse({"ok": False, "error": "Рутина не найдена"}, status_code=404)
    steps_list = req.steps if isinstance(req.steps, list) else None
    steps_raw = req.steps_json.strip() if req.steps_json.strip() else (json.dumps(steps_list, ensure_ascii=False) if steps_list is not None else None)
    act_txt = req.action_text.strip() if req.action_text.strip() else None
    if act_txt is None and steps_list is not None:
        act_txt = "; ".join(str(s.get("label") or s.get("text") or "").strip() for s in steps_list if isinstance(s, dict) and (s.get("label") or s.get("text")))
    rt = db.update_routine(
        rid,
        title=req.title if req.title.strip() else None,
        trigger_type=req.trigger_type if req.trigger_type else None,
        trigger_json=req.trigger_json if req.trigger_json else None,
        action_text=act_txt,
        steps_json=steps_raw,
        enabled=req.enabled,
    )
    return {"ok": rt is not None, "routine": rt, "routines": db.list_routines()}


@app.post("/api/routines/{rid}/toggle")
def api_toggle_routine(rid: int) -> dict:
    rt = db.toggle_routine(rid)
    return {"ok": rt is not None, "routine": rt, "routines": db.list_routines()}


@app.post("/api/routines/{rid}/run")
async def api_run_routine(rid: int) -> dict:
    rt = db.get_routine(rid)
    if not rt:
        return JSONResponse({"ok": False, "error": "Рутина не найдена"}, status_code=404)
    res = await scheduler.execute_routine(rt)
    return {**res, "routine": rt, "routines": db.list_routines()}


@app.delete("/api/routines/{rid}")
def api_delete_routine(rid: int) -> dict:
    return {"ok": db.delete_routine(rid), "routines": db.list_routines()}


class HaIgnorePayload(BaseModel):
    pattern: str = ""
    action: str = "add"
    patterns: list[str] | None = None


@app.get("/api/ha/inspect")
async def api_ha_inspect() -> dict:
    return await run_ha_tech_inspection(db, scheduler)


@app.post("/api/ha/ignore")
async def api_ha_ignore(req: HaIgnorePayload) -> dict:
    cur = get_offline_ignore_list(db)
    if req.patterns is not None:
        updated = save_offline_ignore_list(db, req.patterns)
    elif req.action == "remove":
        pat = req.pattern.strip().lower()
        updated = save_offline_ignore_list(db, [p for p in cur if p != pat])
    else:
        pat = req.pattern.strip().lower()
        updated = save_offline_ignore_list(db, cur + ([pat] if pat else []))
    return {"ok": True, "patterns": updated}


@app.get("/api/ha/climate")
async def api_ha_climate(hours: int = 48, kind: str = "all") -> dict:
    return await analyze_climate_trends(db, scheduler, hours=hours, focus_kind=kind)


@app.get("/api/vision/absence_digest")
async def api_vision_absence_digest(hours: int | None = None, camera: str = "") -> dict:
    return await vision_bridge.build_absence_digest_ru(hours=hours, camera=camera or None)


class VoiceEnrollPayload(BaseModel):
    name: str
    role: str = "owner"


class VoiceConfigPayload(BaseModel):
    guest_guard: bool | None = None
    speaker_match_threshold: float | None = None


class AdaptiveWakePayload(BaseModel):
    enabled: bool | None = None
    base_cutoff: int | None = None
    music_cutoff: int | None = None


class TurnTelemetryPayload(BaseModel):
    transcript: str
    route: str = "llm"
    llm_ms: int = 0
    total_ms: int = 0


def _build_analytics_payload(events_limit: int = 200) -> dict:
    age_sec = round(time.time() - tracker.last_updated, 1) if tracker.last_updated else None
    try:
        thr = float(db.get_setting("speaker_match_threshold", "0.46") or 0.46)
    except ValueError:
        thr = 0.46
    return {
        "ok": True,
        "events": db.list_voice_events(limit=events_limit),
        "noise_history": db.list_noise_samples(hours=24),
        "voice_profiles": db.list_voice_profiles(include_embedding=False),
        "guest_guard": db.get_setting("guest_guard", "1") == "1",
        "speaker_match_threshold": thr,
        "last_sample": {
            "ready": bool(tracker.last_embedding),
            "age_sec": age_sec,
            "duration_sec": tracker.last_duration_sec,
            "matched_speaker": tracker.last_speaker_name,
            "matched_role": tracker.last_speaker_role,
            "matched_score": tracker.last_speaker_score,
            "rms_dbfs": round(tracker.last_rms_dbfs, 1) if tracker.last_updated else None,
        },
        "adaptive_wake": {
            "enabled": db.get_setting("adaptive_wake_enabled", "1") == "1",
            "playing": scheduler.is_music_playing,
            "active_cutoff": scheduler.current_wake_cutoff,
            "base_cutoff": int(float(db.get_setting("wake_base_cutoff", "92") or 92)),
            "music_cutoff": int(float(db.get_setting("wake_music_cutoff", "86") or 86)),
        },
    }


@app.get("/api/analytics")
def api_get_analytics(request: Request, limit: int = 200) -> dict:
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    return _build_analytics_payload(events_limit=limit)


@app.post("/api/voice-profiles/enroll")
def api_enroll_voice(req: VoiceEnrollPayload, request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    name = req.name.strip()
    if not name:
        return {"ok": False, "error": "Укажите имя"}
    if not tracker.last_embedding:
        return {"ok": False, "error": "Сначала скажите любую фразу колонке (от 0.5 сек), чтобы захватить образец голоса."}
    prof = db.upsert_voice_profile(name, req.role, tracker.last_embedding)
    tracker.last_speaker_name = prof["name"]
    tracker.last_speaker_role = prof["role"]
    tracker.last_speaker_score = 1.0
    return {"ok": True, "profile": prof, **_build_analytics_payload()}


@app.delete("/api/voice-profiles/{pid}")
def api_delete_voice_profile(pid: int, request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    return {"ok": db.delete_voice_profile(pid), **_build_analytics_payload()}


@app.post("/api/voice-profiles/config")
def api_voice_config(req: VoiceConfigPayload, request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    if req.guest_guard is not None:
        db.set_setting("guest_guard", "1" if req.guest_guard else "0")
    if req.speaker_match_threshold is not None:
        val = max(0.35, min(0.85, float(req.speaker_match_threshold)))
        db.set_setting("speaker_match_threshold", str(round(val, 2)))
    return _build_analytics_payload()


@app.post("/api/adaptive-wake")
def api_adaptive_wake(req: AdaptiveWakePayload, request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    if req.enabled is not None:
        db.set_setting("adaptive_wake_enabled", "1" if req.enabled else "0")
    if req.base_cutoff is not None:
        db.set_setting("wake_base_cutoff", str(max(55, min(98, int(req.base_cutoff)))))
    if req.music_cutoff is not None:
        db.set_setting("wake_music_cutoff", str(max(55, min(95, int(req.music_cutoff)))))
    scheduler._last_adaptive_cutoff = None
    return _build_analytics_payload()


@app.post("/internal/turn_telemetry")
def internal_turn_telemetry(req: TurnTelemetryPayload) -> dict:
    db.update_latest_voice_event(req.transcript, req.route, req.llm_ms, req.total_ms)
    return {"ok": True}


@app.post("/ui/calendar")
@app.post("/api/ui/calendar")
def ui_set_calendar(req: CalendarConfigRequest) -> dict:
    db.set_setting("calendar_ics_url", req.ics_url.strip())
    return {"ok": True, "ics_url": req.ics_url.strip()}


@app.post("/ui/modes")
@app.post("/api/ui/modes")
async def ui_set_modes(req: UiModesRequest) -> dict:
    if req.night_auto is not None:
        db.set_setting("night_mode_auto", "1" if req.night_auto else "0")
    if req.night_mode is False:
        db.set_setting("night_mode_manual", "0")
        db.set_setting("night_mode_manual_until_ts", "0")
        if datetime.now().hour >= 23 or datetime.now().hour < 7:
            db.set_setting("night_mode_auto", "0")
    elif req.night_mode is True:
        db.set_setting("night_mode_manual", "1")
        db.set_setting("night_mode_manual_until_ts", str(next_morning_ts()))
        db.set_setting("dnd_off_override", "0")

    if req.dnd_mode is False:
        db.set_setting("dnd_manual", "0")
        db.set_setting("dnd_until_ts", "0")
        db.set_setting("focus_until_ts", "0")
        db.set_setting("cinema_mode", "0")
        db.set_setting("dnd_off_override", "1")
    elif req.dnd_mode is True:
        db.set_setting("dnd_off_override", "0")
        db.set_setting("dnd_manual", "1")

    if req.cinema_mode is not None:
        db.set_setting("cinema_mode", "1" if req.cinema_mode else "0")
        db.set_setting("cinema_mode_until_ts", str(int(time.time() + 4 * 3600)) if req.cinema_mode else "0")
        if req.cinema_mode:
            db.set_setting("dnd_off_override", "0")

    await scheduler.sync_quiet_wake(scheduler.is_night_active())
    await scheduler._tick_adaptive_wake(time.time(), force=True)
    return {
        "ok": True,
        "night_mode": scheduler.is_night_active(),
        "night_manual": db.get_setting("night_mode_manual", "0") == "1",
        "night_auto": db.get_setting("night_mode_auto", "1") == "1",
        "dnd_mode": scheduler.is_dnd_active(),
        "dnd_manual": db.get_setting("dnd_manual", "0") == "1",
        "dnd_off_override": db.get_setting("dnd_off_override", "0") == "1",
        "cinema_mode": scheduler.is_cinema_active(),
    }


@app.post("/ui/profile")
@app.post("/api/ui/profile")
def ui_profile_upsert(req: ProfileUpsertRequest) -> dict:
    db.upsert_profile(req.key_name, req.category, req.value_text)
    return {"ok": True}


@app.delete("/ui/profile/{key_name}")
@app.delete("/api/ui/profile/{key_name}")
def ui_profile_delete(key_name: str) -> dict:
    return {"ok": db.delete_profile_key(key_name)}


@app.delete("/ui/memories/{mem_id}")
@app.delete("/api/ui/memories/{mem_id}")
def ui_memory_delete(mem_id: int) -> dict:
    return {"ok": db.delete_memory_by_id(mem_id)}


@app.post("/ui/alarms")
@app.post("/api/ui/alarms")
def ui_alarm_create(req: AlarmCreateRequest) -> dict:
    from .scheduler import DEFAULT_MEDIA_PLAYER, DEFAULT_SATELLITE

    hhmm = req.time_hhmm.strip()
    if not re.match(r"^\d{1,2}:\d{2}$", hhmm):
        return {"ok": False, "error": "Формат времени ЧЧ:ММ"}
    h, m = [int(x) for x in hhmm.split(":")]
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return {"ok": False, "error": "Некорректное время"}
    norm = f"{h:02d}:{m:02d}"
    aid = db.add_alarm(norm, req.weekdays.strip(), req.label.strip() or "Будильник", DEFAULT_SATELLITE, DEFAULT_MEDIA_PLAYER)
    return {"ok": True, "id": aid, "time_hhmm": norm}


@app.post("/ui/alarms/{alarm_id}/toggle")
@app.post("/api/ui/alarms/{alarm_id}/toggle")
def ui_alarm_toggle(alarm_id: int) -> dict:
    row = db.toggle_alarm_by_id(alarm_id)
    return {"ok": row is not None, "alarm": row}


@app.delete("/ui/alarms/{alarm_id}")
@app.delete("/api/ui/alarms/{alarm_id}")
def ui_alarm_delete(alarm_id: int) -> dict:
    return {"ok": db.delete_alarm_by_id(alarm_id)}


@app.post("/ui/reminders")
@app.post("/api/ui/reminders")
def ui_reminder_create(req: ReminderCreateRequest) -> dict:
    from .scheduler import DEFAULT_MEDIA_PLAYER, DEFAULT_SATELLITE

    mins = max(1, min(10080, int(req.minutes)))
    trig = time.time() + mins * 60
    rid = db.add_reminder(trig, req.text.strip(), DEFAULT_SATELLITE, DEFAULT_MEDIA_PLAYER)
    return {"ok": True, "id": rid}


@app.delete("/ui/reminders/{rem_id}")
@app.delete("/api/ui/reminders/{rem_id}")
def ui_reminder_delete(rem_id: int) -> dict:
    return {"ok": db.delete_reminder_by_id(rem_id)}


@app.delete("/ui/actions/{act_id}")
@app.delete("/api/ui/actions/{act_id}")
def ui_action_delete(act_id: int) -> dict:
    return {"ok": db.delete_scheduled_action_by_id(act_id)}


@app.get("/skills")
@app.get("/api/skills")
def list_skills_api() -> dict:
    return {"skills": db.list_skills()}


@app.post("/skills/create")
@app.post("/api/skills/create")
async def create_skill_api(req: SkillCreatePayload) -> dict:
    async def _tg_cb(msg: str, reply_markup: dict | None = None) -> None:
        await scheduler.send_telegram(msg, reply_markup=reply_markup)

    ok, msg, sk = await create_skill_from_prompt(req.prompt, db, notify_telegram=_tg_cb)
    return {"ok": ok, "message": msg, "skill": sk}


@app.post("/skills/{skill_id}/toggle")
@app.post("/api/skills/{skill_id}/toggle")
def toggle_skill_api(skill_id: int) -> dict:
    sk = db.toggle_skill(skill_id)
    return {"ok": sk is not None, "skill": sk}


@app.delete("/skills/{skill_id}")
@app.delete("/api/skills/{skill_id}")
def delete_skill_api(skill_id: int) -> dict:
    slug = db.delete_skill_by_id(skill_id)
    if slug:
        delete_skill_file(slug)
        return {"ok": True, "slug": slug}
    return {"ok": False}


@app.post("/skills/execute")
@app.post("/api/skills/execute")
async def execute_skill_api(req: SkillExecutePayload) -> dict:
    ok, res, sk = await execute_skill_by_ref(req.skill, req.query, db)
    return {
        "ok": ok,
        "result": res,
        "skill": {"id": sk["id"], "slug": sk["slug"], "title": sk["title"]} if sk else None,
    }


@app.post("/skills/manage")
@app.post("/api/skills/manage")
def manage_skill_api(req: SkillManagePayload) -> dict:
    ref = str(req.skill or "").strip().lower()
    action = str(req.action or "toggle").strip().lower()
    skills = db.list_skills()
    target = None
    for sk in skills:
        if str(sk["id"]) == ref or sk["slug"].lower() == ref or ref in sk["title"].lower():
            target = sk
            break
    if not target:
        return {"ok": False, "message": f"Навык «{req.skill}» не найден."}
    if action == "delete":
        slug = db.delete_skill_by_id(target["id"])
        if slug:
            delete_skill_file(slug)
        return {"ok": True, "action": "delete", "message": f"Навык «{target['title']}» удалён."}
    updated = db.toggle_skill(target["id"])
    state_ru = "включён" if (updated and updated.get("enabled")) else "выключен"
    return {"ok": True, "action": "toggle", "skill": updated, "message": f"Навык «{target['title']}» {state_ru}."}


async def _translate_image_prompt(prompt: str) -> str:
    txt = str(prompt or "").strip()
    if not txt or (all(ord(c) < 128 for c in txt) and len(txt.split()) >= 3):
        return txt
    t_prompt = (
        "Translate and expand slightly into a concise English image generation prompt "
        "(max 25 words, no quotes, only the prompt): " + txt
    )
    out = await llm_generate_text(t_prompt, json_mode=False, max_tokens=60, temperature=0.2, timeout_sec=6.0)
    return out.strip().strip('"').strip("'") if out else txt


async def _generate_image_bytes(prompt_en: str) -> bytes | None:
    enc = _url_quote(prompt_en[:300], safe="")
    urls = [
        f"https://image.pollinations.ai/prompt/{enc}?width=768&height=768&nologo=true",
        f"https://image.pollinations.ai/prompt/{enc}?width=512&height=512&nologo=true",
    ]
    headers = {"User-Agent": "Mozilla/5.0"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=22.0)) as session:
        for url in urls:
            try:
                async with session.get(url, proxy=GEMINI_PROXY or None, headers=headers) as resp:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if resp.status == 200 and ctype.startswith("image/"):
                        data = await resp.read()
                        if len(data) >= 1024:
                            return data
            except Exception as e:
                _LOGGER.warning("Image fetch error (%s): %s", url[:60], e)
    return None


class RecognizeMusicPayload(BaseModel):
    duration: int = 9
    mode: str = "auto"  # "auto" | "instant" | "listen"
    query: str = ""
    is_test: bool = False


class HaServicePayload(BaseModel):
    domain: str
    service: str
    data: dict = Field(default_factory=dict)
    is_test: bool = False


_SAFE_HA_DOMAINS = {
    "light",
    "switch",
    "climate",
    "cover",
    "fan",
    "humidifier",
    "media_player",
    "number",
    "select",
    "scene",
    "script",
    "button",
}


_MUSIC_CAPTURE_EVENT: asyncio.Event | None = None
_MUSIC_CAPTURE_WAV: bytes = b""
_MUSIC_CAPTURE_TASK: asyncio.Task | None = None


def _pcm16_to_wav(pcm: bytes, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return buf.getvalue()


async def _wait_and_recognize_music(instant: bool = False) -> None:
    global _MUSIC_CAPTURE_WAV
    evt = _MUSIC_CAPTURE_EVENT
    try:
        if not evt:
            return
        await asyncio.wait_for(evt.wait(), timeout=8.0 if instant else 17.0)
        wav_bytes = _MUSIC_CAPTURE_WAV
        if len(wav_bytes) < 16000:
            msg = (
                "В кольцевом буфере пока слишком мало аудио — подождите пару секунд и повторите."
                if instant
                else "Не удалось получить достаточно звука с микрофона колонки."
            )
        elif Shazam is None:
            msg = "Модуль распознавания музыки Shazam не установлен на сервере."
        else:
            res = None
            last_err = None
            for px in (GEMINI_PROXY or None, None):
                try:
                    shazam = Shazam()
                    res = await asyncio.wait_for(shazam.recognize(wav_bytes, proxy=px), timeout=12.0)
                    if res and res.get("track"):
                        break
                except Exception as ex:
                    last_err = ex
                    _LOGGER.warning("Shazam recognize error (proxy=%s): %s", px, ex)
            track = (res or {}).get("track") if isinstance(res, dict) else None
            if track and track.get("title"):
                title = str(track.get("title") or "").strip()
                artist = str(track.get("subtitle") or "").strip()
                label = f"{artist} — {title}" if artist else title
                try:
                    db.set_setting(
                        "last_shazam_track",
                        json.dumps({"title": title, "artist": artist, "label": label, "ts": time.time()}, ensure_ascii=False),
                    )
                except Exception:
                    pass
                prefix = "Только что играло: " if instant else "Сейчас играет "
                msg = f"{prefix}{label}."
                asyncio.create_task(scheduler.push_oled_toast(f"Трек:\n{label[:22]}", duration_ms=4500))
            elif last_err and not res:
                msg = "Не удалось связаться с сервисом распознавания музыки."
            else:
                msg = "К сожалению, не удалось определить этот трек. Попробуйте сделать музыку погромче."
    except asyncio.TimeoutError:
        msg = "Колонка не успела передать запись с микрофона. Проверьте подключение."
    except asyncio.CancelledError:
        return
    except Exception as e:
        _LOGGER.warning("Recognize music background task failed: %s", e)
        msg = "Произошла ошибка при распознавании музыки."

    try:
        db.add_recent_turn("model", msg)
    except Exception:
        pass
    await scheduler._announce_with_optional_volume(DEFAULT_SATELLITE, DEFAULT_MEDIA_PLAYER, message=msg)


@app.post("/media/upload_pcm")
async def media_upload_pcm(request: Request, rate: int = 16000) -> dict:
    global _MUSIC_CAPTURE_WAV
    pcm = await request.body()
    _LOGGER.info("Received music capture PCM: %d bytes (rate=%d)", len(pcm), rate)
    if len(pcm) < 8000:
        return {"ok": False, "error": "pcm too short"}
    _MUSIC_CAPTURE_WAV = _pcm16_to_wav(pcm, rate=rate)
    if _MUSIC_CAPTURE_EVENT is not None:
        _MUSIC_CAPTURE_EVENT.set()
    return {"ok": True, "bytes": len(pcm)}


@app.get("/media/last_recognized")
@app.get("/api/media/last_recognized")
async def media_last_recognized() -> dict:
    raw = db.get_setting("last_shazam_track", "") or ""
    if not raw:
        return {"ok": False, "track": None}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not data.get("title"):
            return {"ok": False, "track": None}
        return {"ok": True, "track": data}
    except Exception:
        return {"ok": False, "track": None}


@app.post("/media/recognize_music")
@app.post("/api/media/recognize_music")
async def media_recognize_music(req: RecognizeMusicPayload | None = None) -> dict:
    global _MUSIC_CAPTURE_EVENT, _MUSIC_CAPTURE_WAV, _MUSIC_CAPTURE_TASK
    is_test = bool(req.is_test) if req else False
    q_low = (req.query or "").lower().replace("ё", "е") if req else ""
    req_mode = (req.mode or "auto").strip().lower() if req else "auto"
    use_instant = req_mode == "instant" or (
        req_mode == "auto"
        and bool(re.search(r"\b(только\s+что|минуту?\s+назад|секунду?\s+назад|мгновенн\w*|из\s+буфер\w*|буфер\w*|предыдущ\w*\s+(?:трек|песн\w*))\b", q_low))
    )
    if is_test:
        mode_lbl = "instant-ring" if use_instant else "listen"
        return {
            "ok": True,
            "mode": mode_lbl,
            "speech": f"Тестовый режим распознавания музыки ({mode_lbl}) активен. В реальном режиме я использую микрофон колонки.",
        }

    if not use_instant:
        try:
            np = await get_now_playing(scheduler)
            if np.get("state") in ("playing", "paused") and np.get("title"):
                artist = str(np.get("artist") or "").strip()
                title = str(np.get("title") or "").strip()
                who = f"{artist} — «{title}»" if artist else f"«{title}»"
                return {"ok": True, "track": title, "artist": artist, "speech": f"Сейчас играет {who}."}
        except Exception:
            pass

    if _MUSIC_CAPTURE_TASK and not _MUSIC_CAPTURE_TASK.done():
        _MUSIC_CAPTURE_TASK.cancel()
    _MUSIC_CAPTURE_WAV = b""
    _MUSIC_CAPTURE_EVENT = asyncio.Event()

    btn_eid = (
        "button.dzharvis_kolonka_test_mgnovennyi_shazam_bufer"
        if use_instant
        else "button.dzharvis_kolonka_test_slushat_muzyku_shazam"
    )
    ha_res = await scheduler._ha_post("/api/services/button/press", {"entity_id": btn_eid})
    if ha_res is None:
        return {"ok": False, "speech": "Не удалось включить прослушивание на колонке в Home Assistant."}

    _MUSIC_CAPTURE_TASK = asyncio.create_task(_wait_and_recognize_music(instant=use_instant))
    return {
        "ok": True,
        "listening": True,
        "mode": "instant" if use_instant else "listen",
        "speech": "Секунду, проверяю буфер..." if use_instant else "Секунду, слушаю музыку...",
    }


app.include_router(build_live_router(db, scheduler))


@app.get("/ha/states")
async def ha_states_proxy(domain: str = "", prefix: str = "", source: str = "") -> dict:
    """Safe read-only HA state snapshot for self-coded skills."""
    if source.strip().lower() == "prod" and prod_ha.enabled:
        states = await prod_ha.get_states()
    else:
        states = await scheduler._ha_get("/api/states")
    if not isinstance(states, list):
        return {"ok": False, "error": "HA unavailable", "states": []}
    dom = domain.strip().lower()
    pref = prefix.strip().lower()
    out: list[dict] = []
    for s in states:
        eid = str(s.get("entity_id") or "")
        if dom and not eid.startswith(f"{dom}."):
            continue
        if pref and not eid.lower().startswith(pref):
            continue
        attrs = s.get("attributes") or {}
        out.append(
            {
                "entity_id": eid,
                "state": s.get("state"),
                "friendly_name": attrs.get("friendly_name", eid),
                "attributes": {
                    k: attrs[k]
                    for k in ("unit_of_measurement", "brightness", "temperature", "current_temperature", "media_title", "media_artist", "options", "min", "max")
                    if k in attrs
                },
            }
        )
        if len(out) >= 150:
            break
    return {"ok": True, "count": len(out), "states": out}


@app.post("/ha/service")
async def ha_service_proxy(req: HaServicePayload) -> dict:
    """Safe HA service proxy for self-coded skills (allowlisted smart-home domains only)."""
    dom = req.domain.strip().lower()
    svc = req.service.strip().lower()
    if dom not in _SAFE_HA_DOMAINS or not re.fullmatch(r"[a-z0-9_]+", svc):
        return {"ok": False, "error": f"domain or service not allowed: {dom}.{svc}"}
    if req.is_test:
        return {"ok": True, "dry_run": True, "domain": dom, "service": svc, "data": req.data}
    res = await scheduler._ha_post(f"/api/services/{dom}/{svc}", req.data or {})
    if res is None:
        return {"ok": False, "error": f"HA service call failed: {dom}.{svc}"}
    return {"ok": True, "domain": dom, "service": svc}


@app.post("/media/imagine")
@app.post("/api/media/imagine")
async def media_imagine_api(req: ImaginePayload) -> dict:
    raw_prompt = str(req.prompt or "").strip()
    if len(raw_prompt) < 2:
        return {"ok": False, "speech": "Опишите, что именно нужно нарисовать."}
    if req.dry_run:
        return {"ok": True, "dry_run": True, "speech": f"Тест рисования по запросу «{raw_prompt[:50]}» пройден."}

    prompt_en = await _translate_image_prompt(raw_prompt)
    img_bytes = await _generate_image_bytes(prompt_en)
    if not img_bytes:
        return {"ok": False, "prompt_en": prompt_en, "speech": "Не удалось сгенерировать картинку, сервис рисования сейчас недоступен."}

    sent_tg = False
    tg_reason = "skipped"
    if req.send_telegram:
        cap = (req.caption or raw_prompt).strip()
        sent_tg, tg_reason = await scheduler.send_telegram_photo(img_bytes, caption=f"🎨 {cap}")

    speech = (
        f"Нарисовал «{raw_prompt[:60]}» и отправил картинку в Телеграм."
        if sent_tg
        else f"Картинка готова ({len(img_bytes)} байт), но отправить в Телеграм не получилось ({tg_reason})."
    )
    return {
        "ok": True,
        "sent_telegram": sent_tg,
        "telegram_reason": tg_reason,
        "prompt_en": prompt_en,
        "bytes": len(img_bytes),
        "speech": speech,
    }


@app.post("/ui/pronunciations")
class ArtistAliasPayload(BaseModel):
    alias_text: str
    canonical_artist: str


@app.get("/api/ui/artist_aliases")
async def api_list_artist_aliases() -> dict:
    return {"ok": True, "aliases": db.list_artist_aliases()}


@app.post("/api/ui/artist_aliases")
async def api_upsert_artist_alias(req: ArtistAliasPayload) -> dict:
    row = db.upsert_artist_alias(req.alias_text, req.canonical_artist)
    if not row:
        return JSONResponse({"ok": False, "error": "Укажите алиас и исполнителя"}, status_code=400)
    return {"ok": True, "alias": row, "aliases": db.list_artist_aliases()}


@app.delete("/api/ui/artist_aliases/{alias_id}")
async def api_delete_artist_alias(alias_id: int) -> dict:
    ok = db.delete_artist_alias(alias_id)
    return {"ok": ok, "aliases": db.list_artist_aliases()}


class FrigateWatchPayload(BaseModel):
    label: str = "person"
    camera: str = ""
    message: str = ""
    hours: float = 6.0
    notify_voice: bool = True
    notify_tg: bool = True


@app.get("/api/vision/watches")
async def api_list_frigate_watches() -> dict:
    return {"ok": True, "watches": db.list_frigate_watches(only_active=True)}


@app.post("/api/vision/watches")
async def api_add_frigate_watch(req: FrigateWatchPayload) -> dict:
    w = db.add_frigate_watch(
        label=req.label,
        camera=req.camera,
        message=req.message,
        hours=req.hours,
        notify_voice=req.notify_voice,
        notify_tg=req.notify_tg,
    )
    return {"ok": True, "watch": w, "watches": db.list_frigate_watches(only_active=True)}


@app.delete("/api/vision/watches/{watch_id}")
async def api_delete_frigate_watch(watch_id: int) -> dict:
    ok = db.delete_frigate_watch(watch_id)
    return {"ok": ok, "watches": db.list_frigate_watches(only_active=True)}


@app.get("/api/ui/backups")
async def api_list_backups() -> dict:
    return {"ok": True, "backups": db.list_backups()}


@app.post("/api/ui/backups/create")
async def api_create_backup() -> dict:
    info = await asyncio.to_thread(db.create_backup)
    return {"ok": True, "backup": info, "backups": db.list_backups()}


@app.get("/api/ui/backups/download/{filename}")
async def api_download_backup(filename: str):
    if not re.fullmatch(r"jarvis_backup_\d{8}_\d{6}\.db", filename or ""):
        return Response(status_code=400, content="Invalid backup filename")
    path = os.path.join("/data/backups", filename)
    if not os.path.isfile(path):
        return Response(status_code=404, content="Backup not found")
    return FileResponse(path, media_type="application/octet-stream", filename=filename)


@app.post("/api/ui/pronunciations")
async def ui_pron_add(req: PronunciationPayload) -> dict:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0)) as session:
            async with session.post(f"{F5_API_URL}/pronunciations", json={"word": req.word, "pronunciation": req.pronunciation}) as resp:
                return await resp.json()
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/ui/pronunciations/delete")
@app.post("/api/ui/pronunciations/delete")
async def ui_pron_del(req: PronunciationPayload) -> dict:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0)) as session:
            async with session.post(f"{F5_API_URL}/pronunciations/delete", json={"word": req.word}) as resp:
                return await resp.json()
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/health")
@app.get("/api/health")
def health() -> dict:
    tok, cid = scheduler.get_telegram_credentials()
    return {
        "status": "ok",
        "alarm_ringing": scheduler.is_alarm_ringing,
        "night_mode": scheduler.is_night_active(),
        "dnd_mode": scheduler.is_dnd_active(),
        "cinema_mode": scheduler.is_cinema_active(),
        "telegram_configured": bool(tok and cid),
        "pending_scheduled_actions": len(db.list_scheduled_actions(only_pending=True)),
        "pending_deferred_notifications": len(db.list_deferred_notifications(only_undelivered=True)),
    }


class MemoryIngestRequest(BaseModel):
    user_text: str
    assistant_text: str = ""
    source: str = "voice"


@app.post("/memories/add")
@app.post("/api/memories/add")
def add_memory_api(req: MemoryAddRequest) -> dict:
    mid = db.add_memory(req.fact, req.tags)
    try:
        asyncio.get_running_loop().create_task(enrich_manual_memory(mid, req.fact, db))
    except RuntimeError:
        pass
    return {"id": mid, "fact": req.fact}


@app.post("/memory/ingest")
async def ingest_memory_api(req: MemoryIngestRequest) -> dict:
    allow_turn = True
    allow_extract = True
    if req.source == "voice":
        existing_voices = db.list_voice_profiles(include_embedding=False)
        if existing_voices:
            _, sp_role, _sp_score = await tracker.get_recent_speaker(max_age_sec=35.0)
            if sp_role == "guest":
                allow_extract = False
    asyncio.create_task(
        extract_and_store_memory(
            req.user_text,
            req.assistant_text,
            db,
            allow_turn=allow_turn,
            allow_extract=allow_extract,
            on_saved_cb=lambda: scheduler.push_oled_toast("Запомнил!", 2800),
        )
    )
    try:
        ut_l = (req.user_text or "").lower().replace("ё", "е")
        at_s = (req.assistant_text or "").strip()
        if len(at_s) >= 65 and re.search(r"\b(?:факт\w*|давай\s+ещ[её]|уже\s+был\w*|расскаж\w*|интересн\w*|новост\w*)\b", ut_l):
            _t_label = _extract_short_topic(at_s)
            if _t_label:
                db.add_covered_topic(_t_label, summary=at_s[:260], kind="fact")
    except Exception:
        pass
    return {"queued": True, "allow_extract": allow_extract}



@app.get("/api/covered_topics")
def api_list_covered_topics(limit: int = 100) -> dict:
    return {"items": db.list_covered_topics(limit=limit)}


@app.delete("/api/covered_topics")
def api_clear_covered_topics() -> dict:
    return {"deleted": db.clear_covered_topics()}

@app.get("/memory/dump")
def dump_memory_api() -> dict:
    with db._lock:
        emb_cnt = db._conn.execute("SELECT COUNT(*) FROM memories WHERE embedding IS NOT NULL").fetchone()[0]
    return {
        "profile": db.list_profile(),
        "memories": db.list_memories(),
        "memories_with_vectors": emb_cnt,
        "recent_turns": db.get_recent_turns(max_age_sec=86400, limit=15),
    }


@app.post("/telegram/config")
def config_telegram_api(req: TelegramConfigRequest) -> dict:
    db.set_setting("tg_bot_token", req.bot_token.strip())
    db.set_setting("tg_chat_id", req.chat_id.strip())
    return {"configured": bool(req.bot_token.strip() and req.chat_id.strip())}


class TelegramImageSearchRequest(BaseModel):
    query: str
    caption: str = ""


@app.post("/telegram/send")
@app.post("/api/telegram/send")
async def send_telegram_api(req: TelegramSendRequest) -> dict:
    ok, reason = await scheduler.send_telegram(req.text)
    return {"sent": ok, "reason": reason}


@app.post("/telegram/send_image")
@app.post("/api/telegram/send_image")
async def send_telegram_image_api(req: TelegramImageSearchRequest) -> dict:
    q = (req.query or "").strip()
    if not q:
        return {"sent": False, "reason": "empty_query"}
    searx_url = (db.get_setting("searxng_url") or "http://127.0.0.1:8080").strip().rstrip("/")
    proxy_url = (db.get_setting("proxy_url") or GEMINI_PROXY or "").strip()
    if db.get_setting("proxy_mode", "external") == "direct":
        proxy_url = ""

    img_results: list[dict] = []
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as sess:
            async with sess.get(
                f"{searx_url}/search",
                params={"q": q, "categories": "images", "format": "json"},
                headers={"User-Agent": "Mozilla/5.0 Jarvis/1.0"},
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    img_results = [r for r in (data.get("results") or []) if isinstance(r, dict) and r.get("img_src")]
    except Exception as e:
        _LOGGER.warning("SearXNG image search err (%s): %s", q, e)

    if not img_results:
        return {"sent": False, "reason": "no_images_found"}

    img_bytes: bytes | None = None
    picked_title = ""
    hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

    async def _try_fetch_item(sess: aiohttp.ClientSession, item: dict, px: str | None) -> tuple[bytes, str] | None:
        src = str(item.get("img_src") or "").strip()
        if not src.startswith("http"):
            return None
        try:
            async with sess.get(src, proxy=px, headers=hdrs, timeout=aiohttp.ClientTimeout(total=4.0)) as r:
                if r.status == 200:
                    ct = (r.headers.get("Content-Type") or "").lower()
                    raw = await r.read()
                    if 4000 <= len(raw) <= 10 * 1024 * 1024 and ("image" in ct or src.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))):
                        if "webp" in ct or src.lower().endswith(".webp"):
                            p = await asyncio.create_subprocess_exec(
                                "ffmpeg", "-y", "-i", "pipe:0", "-f", "mjpeg", "pipe:1",
                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                            )
                            conv, _ = await asyncio.wait_for(p.communicate(raw), timeout=5.0)
                            if conv and len(conv) > 2000:
                                raw = conv
                        return raw, str(item.get("title") or q).strip()[:120]
        except Exception:
            pass
        return None

    async with aiohttp.ClientSession() as sess:
        # Fetch top SearXNG candidates in parallel, but pick the HIGHEST-RANKED valid image (index 0, 1, ...)
        # rather than racing as_completed (which let unrelated lower-ranked CDN images win on latency).
        px_order = [proxy_url, None] if proxy_url else [None]
        for px in px_order:
            tasks = [asyncio.create_task(_try_fetch_item(sess, it, px)) for it in img_results[:6]]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for got in results:
                if isinstance(got, tuple) and len(got) == 2 and got[0]:
                    img_bytes, picked_title = got
                    break
            if img_bytes:
                break

    if not img_bytes:
        return {"sent": False, "reason": "image_download_failed"}

    cap = (req.caption or picked_title or q)[:900]
    ok, reason = await scheduler.send_telegram_photo(img_bytes, caption=cap, filename="jarvis_photo.jpg")
    return {"sent": ok, "reason": reason, "title": picked_title}


@app.post("/dnd/flush")
@app.post("/api/dnd/flush")
async def flush_dnd_api() -> dict:
    items = db.list_deferred_notifications(only_undelivered=True)
    if items:
        db.mark_deferred_delivered([x["id"] for x in items])
        summary = "\n".join(f"• [{x['source']}] {x['text']}" for x in items)
        await scheduler.send_telegram(f"🔔 Отложенные уведомления ({len(items)}):\n{summary}")
    return {"ok": True, "count": len(items), "items": [{"source": x["source"], "text": x["text"]} for x in items]}


@app.get("/api/auth/status")
def auth_status_api(request: Request) -> dict:
    pin = (db.get_setting("admin_pin", "") or "").strip()
    return {"required": bool(pin), "authenticated": _is_pin_authenticated(request)}


@app.post("/api/auth/login")
def auth_login_api(req: PinLoginRequest, response: Response) -> dict:
    pin = (db.get_setting("admin_pin", "") or "").strip()
    if not pin or hmac.compare_digest(req.pin.strip(), pin):
        resp = JSONResponse({"ok": True, "authenticated": True})
        if pin:
            resp.set_cookie("jarvis_session", _sign_pin_token(pin), httponly=True, samesite="lax", max_age=2592000)
        return resp
    return JSONResponse({"ok": False, "error": "Неверный PIN-код"}, status_code=401)


@app.post("/api/auth/logout")
def auth_logout_api() -> Response:
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("jarvis_session")
    return resp


@app.get("/api/settings")
def get_settings_api(request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    return {"ok": True, "settings": get_public_settings(db)}


@app.post("/api/settings")
async def save_settings_api(request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    payload = await request.json()
    p_dict = payload if isinstance(payload, dict) else {}
    old_mqtt_h = db.get_setting("mqtt_host", "")
    old_mqtt_p = db.get_setting("mqtt_port", "")
    updated = save_public_settings(db, p_dict)
    if "camera_cloud_vision" in p_dict:
        await set_cloud_vision_enabled(db, scheduler, bool(p_dict["camera_cloud_vision"]))
    if db.get_setting("mqtt_host", "") != old_mqtt_h or db.get_setting("mqtt_port", "") != old_mqtt_p:
        await vision_bridge.restart_mqtt()
    return {"ok": True, "settings": updated}


@app.post("/api/settings/test-ha")
async def test_ha_api(request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    payload = await request.json()
    return await test_ha_connection(db, payload.get("ha_url"), payload.get("ha_token"))


@app.post("/api/settings/test-llm")
async def test_llm_api(request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    payload = await request.json()
    return await test_llm_connection(db, payload if isinstance(payload, dict) else {})


@app.post("/api/settings/test-proxy")
async def test_proxy_api(request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    payload = await request.json()
    return await test_proxy_connection(db, payload if isinstance(payload, dict) else {})


@app.post("/api/settings/test-tts")
async def test_tts_api(req: TtsPreviewRequest):
    try:
        wav_bytes = await synthesize_tts_preview(req.text, req.voice)
        return Response(content=wav_bytes, media_type="audio/wav")
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)}, status_code=500)


@app.post("/api/settings/detect-telegram")
async def detect_telegram_api(request: Request):
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    payload = await request.json()
    return await detect_telegram_chat_id(db, payload.get("tg_bot_token"))


@app.get("/api/flash/info")
def flash_info_api() -> dict:
    fw_path = find_firmware_binary()
    return {
        "firmware_available": bool(fw_path),
        "firmware_filename": os.path.basename(fw_path) if fw_path else None,
        "firmware_size": os.path.getsize(fw_path) if fw_path else 0,
        "server_ports": list_server_serial_ports(),
        "saved_board": db.get_setting("speaker_board", "ESP32-S3-Korvo-2"),
    }


@app.get("/api/flash/firmware.factory.bin")
def flash_firmware_download():
    fw_path = find_firmware_binary()
    if not fw_path:
        return JSONResponse({"ok": False, "error": "Образ прошивки не найден на сервере"}, status_code=404)
    return FileResponse(fw_path, media_type="application/octet-stream", filename="jarvis-esp32s3.factory.bin")


def _local_system_metrics() -> dict:
    load_1m = None
    try:
        with open("/proc/loadavg", "r", encoding="utf-8") as f:
            load_1m = round(float(f.read().split()[0]), 2)
    except Exception:
        pass
    cpu_model = ""
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    cpu_model = line.split(":", 1)[1].strip()
                    break
    except Exception:
        pass
    mem_pct = None
    mem_avail_gb = None
    mem_total_gb = None
    try:
        meminfo: dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                k, v = line.split(":", 1)
                meminfo[k] = int(v.strip().split()[0])
        tot = meminfo.get("MemTotal", 0)
        avail = meminfo.get("MemAvailable", 0)
        if tot > 0:
            mem_pct = round(((tot - avail) / tot) * 100, 1)
            mem_avail_gb = round(avail / (1024 * 1024), 1)
            mem_total_gb = round(tot / (1024 * 1024), 1)
    except Exception:
        pass
    du = shutil.disk_usage("/")
    disk_pct = round((du.used / du.total) * 100, 1) if du.total else None
    disk_free_gb = round(du.free / (1024 ** 3), 1)
    disk_total_gb = round(du.total / (1024 ** 3), 1)
    return {
        "load_1m": load_1m,
        "cpu_model": cpu_model,
        "cpu_cores": os.cpu_count() or 0,
        "mem_used_pct": mem_pct,
        "mem_avail_gb": mem_avail_gb,
        "mem_total_gb": mem_total_gb,
        "disk_used_pct": disk_pct,
        "disk_free_gb": disk_free_gb,
        "disk_total_gb": disk_total_gb,
        "night_mode": scheduler.is_night_active(),
        "cinema_mode": scheduler.is_cinema_active(),
        "sleep_timer_active": db.get_active_sleep_timer() is not None,
    }


@app.get("/system/status")
async def system_status() -> dict:
    data = _local_system_metrics()
    data["host"] = await fetch_proxmox_host_info()
    return data


_ICS_CACHE: tuple[float, str, list[dict]] = (0.0, "", [])


async def _fetch_ics_events_today() -> list[dict]:
    """Fetch and parse today's events from optional calendar_ics_url in DB (cached 10 min)."""
    global _ICS_CACHE
    ics_url = (db.get_setting("calendar_ics_url", "") or "").strip()
    if not ics_url:
        return []
    now_ts = time.time()
    if _ICS_CACHE[1] == ics_url and (now_ts - _ICS_CACHE[0]) < 600:
        return _ICS_CACHE[2]
    events: list[dict] = []
    today_ymd = datetime.now().strftime("%Y%m%d")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as session:
            async with session.get(ics_url) as resp:
                if resp.status >= 300:
                    return []
                raw_text = await resp.text()
        unfolded = re.sub(r"\r?\n[ \t]", "", raw_text)
        cur_dt = ""
        cur_sum = ""
        in_ev = False
        for line in unfolded.splitlines():
            if line == "BEGIN:VEVENT":
                in_ev = True; cur_dt = ""; cur_sum = ""
            elif line == "END:VEVENT" and in_ev:
                in_ev = False
                if cur_sum and cur_dt[:8] == today_ymd:
                    hhmm = f"{cur_dt[9:11]}:{cur_dt[11:13]}" if len(cur_dt) >= 13 and "T" in cur_dt else ""
                    events.append({"time": hhmm, "summary": cur_sum})
            elif in_ev:
                if line.startswith("DTSTART"):
                    val = line.split(":", 1)[1].strip() if ":" in line else ""
                    cur_dt = val
                elif line.startswith("SUMMARY"):
                    cur_sum = line.split(":", 1)[1].strip().replace("\\,", ",").replace("\\n", " ")
        events.sort(key=lambda x: x["time"])
        _ICS_CACHE = (now_ts, ics_url, events)
    except Exception as e:
        _LOGGER.debug("ICS fetch err: %s", e)
    return events


@app.get("/briefing/context")
async def briefing_context() -> dict:
    today_str = datetime.now().strftime("%Y-%m-%d")
    rems = []
    for r in db.list_reminders(only_pending=True):
        dt = datetime.fromtimestamp(r["trigger_at"])
        if dt.strftime("%Y-%m-%d") == today_str:
            rems.append({"time": dt.strftime("%H:%M"), "text": r["text"]})
    notes = db.list_notes(only_unread=True)
    deferred = db.list_deferred_notifications(only_undelivered=True)
    if deferred:
        db.mark_deferred_delivered([x["id"] for x in deferred])

    sys_stat = _local_system_metrics()
    sys_alerts: list[str] = []
    if (sys_stat.get("disk_used_pct") or 0) >= 88:
        sys_alerts.append(f"диск VM200 заполнен на {round(sys_stat['disk_used_pct'])}%")
    if (sys_stat.get("mem_used_pct") or 0) >= 93:
        sys_alerts.append(f"память VM200 занята на {round(sys_stat['mem_used_pct'])}%")
    for svc, ok in (scheduler.svc_status or {}).items():
        if ok is False:
            sys_alerts.append(f"сервис {svc} недоступен")

    cal_events = await _fetch_ics_events_today()
    return {
        "reminders_today": rems,
        "alarms_count": len(db.list_alarms(only_enabled=True)),
        "unread_notes": [{"recipient": n["recipient"], "text": n["text"]} for n in notes],
        "deferred_notifications": [{"source": d["source"], "text": d["text"]} for d in deferred],
        "habits_today": [h["name"] for h in db.list_habits_today(today_str)],
        "calendar_events_today": cal_events,
        "system_alerts": sys_alerts,
        "night_mode": scheduler.is_night_active(),
        "dnd_mode": scheduler.is_dnd_active(),
        "cinema_mode": scheduler.is_cinema_active(),
    }


@app.get("/stats")
def stats() -> dict:
    return {
        "audio_rms_dbfs": tracker.last_rms_dbfs,
        "audio_peak_dbfs": tracker.last_peak_dbfs,
        "audio_age_sec": round(datetime.now().timestamp() - tracker.last_updated, 1) if tracker.last_updated else None,
        "alarms_count": len(db.list_alarms(only_enabled=True)),
        "pending_reminders": len(db.list_reminders(only_pending=True)),
        "memories_count": len(db.list_memories()),
        "alarm_ringing": scheduler.is_alarm_ringing,
    }


@app.post("/alarms/dismiss")
def dismiss_alarm() -> dict:
    return {"was_ringing": scheduler.dismiss_alarm()}


class VisionInspectRequest(BaseModel):
    action: str = "analyze_frame"
    question: str = ""
    camera: str = ""
    enabled: bool = True


@app.get("/api/vision/status")
async def vision_status(camera: str = "") -> dict:
    return await vision_bridge.get_live_status(camera=camera or None)


@app.get("/api/vision/snapshot.jpg")
async def vision_snapshot(camera: str = ""):
    img_bytes, _ = await vision_bridge.fetch_snapshot(camera=camera or None, full_res=True)
    if not img_bytes:
        return JSONResponse({"ok": False, "error": "Snapshot unavailable"}, status_code=503)
    return Response(
        content=img_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.post("/api/vision/inspect")
async def vision_inspect(req: VisionInspectRequest) -> dict:
    act = (req.action or "analyze_frame").strip().lower()
    cam = (req.camera or "").strip() or None
    if act == "local_status":
        speech = await vision_bridge.format_local_status_ru(camera=cam)
        return {"ok": True, "speech": speech}
    if act == "send_telegram":
        return await vision_bridge.send_snapshot_to_telegram(
            camera=cam,
            caption=req.question,
        )
    if act == "search_events":
        return await vision_bridge.search_events_ru(req.question or "person")
    if act == "visit_history":
        return await vision_bridge.get_visit_history_ru(hours=16, camera=cam)
    if act == "set_privacy":
        await set_cloud_vision_enabled(db, scheduler, bool(req.enabled))
        return {
            "ok": True,
            "cloud_vision_enabled": bool(req.enabled),
            "speech": "Облачный взгляд включён." if req.enabled else "Глаза закрыты, облако заблокировано.",
        }
    return await vision_bridge.analyze_live_frame(req.question, camera=cam)


_LAST_OWNER_MATCH: tuple[str, float] | None = None
_EMBED_CACHE: dict[str, tuple[float, list[float] | None]] = {}
_MEM_RECALL_RE = re.compile(
    r"\b(?:вспомн\w*|помни\w*|запомн\w*|говор\w*|любит|нрав\w*|предпочита\w*|куда\s+я|где\s+я|когда\s+я|как\s+зовут|мо[йяеё]|моего|моей)\b"
)


@app.post("/process", response_model=ProcessResponse)
async def process_query(req: ProcessRequest) -> ProcessResponse:
    t0 = time.monotonic()
    sat = req.satellite_entity or DEFAULT_SATELLITE
    mp = req.media_player_entity or DEFAULT_MEDIA_PLAYER
    t_clean = req.text.lower().strip(" .!?")
    is_whisper, rms = _detect_whisper(t_clean, req.whisper_mode_enabled)
    # Kick off speaker ID lookup immediately; run embedding lookup concurrently below when needed
    sp_task = asyncio.create_task(tracker.get_recent_speaker(max_age_sec=15.0))
    night_active = scheduler.is_night_active()
    cinema_active = scheduler.is_cinema_active()
    unread_notes = len(db.list_notes(only_unread=True))
    sp_name, sp_role, sp_score = await sp_task

    # Effective Follow-Up state (auto-paused only when explicit cinema mode is active)
    follow_up_active = bool(req.follow_up_enabled and not cinema_active and not req.has_active_media)

    def _resp(
        handled: bool = False,
        speech: str | None = None,
        silent_close: bool = False,
        cont: bool = False,
        mem_ctx: str = "",
        prof_ctx: str = "",
        br_ctx: str = "",
        rec_turns: list[dict] | None = None,
        cinema_action: str | None = None,
        morning_briefing: bool = False,
        focus_rain: bool = False,
        route: str | None = None,
    ) -> ProcessResponse:
        brain_ms = int((time.monotonic() - t0) * 1000)
        if req.text.strip() and not silent_close:
            eff_route = route or ("brain" if handled else "ha_pending")
            try:
                db.add_voice_event(
                    transcript=req.text.strip(),
                    speaker_name=sp_name,
                    speaker_role=sp_role,
                    speaker_score=sp_score,
                    rms_dbfs=rms,
                    wake_cutoff=scheduler.current_wake_cutoff,
                    route=eff_route,
                    brain_ms=brain_ms,
                    total_ms=brain_ms if handled else 0,
                )
            except Exception:
                pass
        if speech:
            speech = re.sub(r"\s*[—–-]\s*датчик\s+`[^`]+`(?:\s+в\s+Home\s+Assistant)?", "", speech)
            speech = re.sub(r"`?(?:sensor|binary_sensor|light|switch|climate|cover|number|input_boolean|media_player|automation|script)\.[a-z0-9_]+`?", "", speech)
            speech = re.sub(r"\(\s*\)", "", speech)
            speech = speech.replace("**", "").replace("__", "").replace("`", "")
            speech = re.sub(r"\s{2,}", " ", speech).strip()
        return ProcessResponse(
            handled=handled,
            speech=speech,
            silent_close=silent_close,
            continue_conversation=cont,
            is_whisper=is_whisper,
            night_mode=scheduler.is_night_active(),
            cinema_mode=scheduler.is_cinema_active(),
            cinema_action=cinema_action,
            trigger_morning_briefing=morning_briefing,
            unread_notes_count=unread_notes,
            memory_context=mem_ctx,
            profile_context=prof_ctx,
            brain_context=br_ctx,
            recent_turns=rec_turns or [],
            focus_mode=scheduler.is_focus_active(),
            focus_rain=focus_rain,
            audio_rms_dbfs=rms,
            speaker_name=sp_name,
            speaker_role=sp_role,
            speaker_score=sp_score,
            brain_latency_ms=brain_ms,
        )

    # 1. Dismiss ringing alarm on stop words (trigger morning briefing if 05:00-11:59)
    if scheduler.is_alarm_ringing and (
        STOP_FOLLOWUP_RE.match(t_clean)
        or re.search(
            r"\b(?:стоп\w*|хватит|отбой|тихо|молч\w*|замолч\w*|заткн\w*|выключ\w*|отключ\w*|убер\w*|останов\w*|сброс\w*)\b",
            t_clean,
        )
    ):
        scheduler.dismiss_alarm()
        now_dt = datetime.now()
        is_morning = 5 <= now_dt.hour < 12
        if is_morning:
            db.set_setting("last_morning_briefing_date", now_dt.strftime("%Y-%m-%d"))
        return _resp(
            handled=True,
            speech="Будильник отключён, сэр.",
            cont=False,
            morning_briefing=is_morning,
        )

    # 1b. Self-echo guard: ignore STT transcripts that echo Jarvis's own just-spoken TTS reply
    _last_turns = db.get_recent_turns(max_age_sec=35.0, limit=2)
    if _last_turns and _last_turns[-1].get("role") == "model":
        _m_txt = (_last_turns[-1].get("text") or "").lower().replace("ё", "е")
        _u_norm = t_clean.replace("ё", "е")
        _u_words = re.findall(r"[а-яa-z0-9]+", _u_norm)
        _m_words = re.findall(r"[а-яa-z0-9]+", _m_txt)
        if len(_u_words) >= 4 and _m_words:
            _overlap = len(set(_u_words) & set(_m_words)) / float(len(set(_u_words)))
            if " ".join(_u_words) in " ".join(_m_words) or _overlap >= 0.65:
                _LOGGER.info("Self-echo ignored (overlap=%.2f): %s", _overlap, req.text)
                return _resp(handled=True, speech="", silent_close=True, cont=False)

    # 2. Immediate silent close on stop/cancel phrases (remember long reply ONLY when no media was playing)
    if _is_explicit_stop_phrase(t_clean):
        if not req.has_active_media and not yt_music.active:
            try:
                rec_stop = db.get_recent_turns(max_age_sec=90.0, limit=2)
                if rec_stop and rec_stop[-1].get("role") == "model":
                    last_m = str(rec_stop[-1].get("text") or "").strip()
                    if len(last_m) >= 75:
                        db.set_setting("interrupted_speech_json", json.dumps({"text": last_m, "ts": time.time()}))
            except Exception:
                pass
        if not req.has_active_media:
            return _resp(handled=True, speech="", silent_close=True, cont=False)
        # Active media is running: let HA stop it silently without follow-up listening
        follow_up_active = False

    # 2a. Resume interrupted reply ("договори", "продолжай" when no media is paused or recently stopped)
    if re.fullmatch(
        r"(?:джарвис\s+)?(?:договори|дочитай|что\s+(?:там\s+)?дальше|продолжай(?:\s+(?:говорить|читать))?|продолжи(?:\s+(?:говорить|читать))?)[!?.]*",
        t_clean,
    ):
        explicit_talk_resume = bool(re.search(r"договори|дочитай|дальше|говорить|читать", t_clean))
        if explicit_talk_resume or (not req.has_active_media and not yt_music.can_resume()):
            raw_int = db.get_setting("interrupted_speech_json", "")
            if raw_int:
                try:
                    info = json.loads(raw_int)
                    if isinstance(info, dict) and (time.time() - float(info.get("ts") or 0)) <= 180.0:
                        full_txt = str(info.get("text") or "").strip()
                        db.set_setting("interrupted_speech_json", "")
                        if full_txt:
                            sents = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", full_txt) if s.strip()]
                            tail = " ".join(sents[1:]) if len(sents) >= 2 else full_txt
                            return _resp(
                                handled=True,
                                speech=f"Продолжаю. {tail}",
                                cont=follow_up_active,
                                route="resume_interrupted",
                            )
                except Exception:
                    pass

    # 2b. Speaker ID commands & Guest security gate
    existing_voices = db.list_voice_profiles(include_embedding=False)
    global _LAST_OWNER_MATCH
    if sp_role == "owner" and sp_name and (sp_score or 0.0) >= 0.46:
        _LAST_OWNER_MATCH = (sp_name, time.time())
    elif (
        sp_role == "guest"
        and sp_score is not None
        and sp_score >= 0.34
        and _LAST_OWNER_MATCH is not None
        and (time.time() - _LAST_OWNER_MATCH[1]) <= 120.0
    ):
        # Owner spoke confidently within the last 2 min; avoid false guest downgrade on a brief/quiet follow-up
        sp_name = _LAST_OWNER_MATCH[0]
        sp_role = "owner"
    if re.search(r"\b(кто\s+(?:сейчас\s+)?говорит|узна[её]шь\s+(?:мой\s+)?голос|чей\s+это\s+голос)\b", t_clean):
        if not existing_voices:
            return _resp(
                handled=True,
                speech="Голосовые профили ещё не настроены. Скажите «запомни мой голос как» и ваше имя.",
                cont=follow_up_active,
            )
        if sp_name and sp_role in ("owner", "family"):
            pct = round((sp_score or 0.0) * 100)
            return _resp(handled=True, speech=f"Это {sp_name}, уверенность {pct} процентов.", cont=follow_up_active)
        return _resp(handled=True, speech="Голос не распознан в базе — определён как гость.", cont=follow_up_active)

    enr_m = re.search(r"\bзапомни\s+(?:мой\s+)?голос(?:\s+как)?\s+([а-яa-z0-9_-]{2,25})", t_clean)
    if enr_m:
        if existing_voices and sp_role != "owner" and db.get_setting("guest_guard", "1") == "1":
            return _resp(handled=True, speech="Добавлять новые голоса может только владелец.", route="guest_blocked", cont=False)
        if not tracker.last_embedding:
            return _resp(handled=True, speech="Не хватило длины фразы для снятия слепка голоса, повторите чуть длиннее.", cont=follow_up_active)
        raw_name = enr_m.group(1).strip().capitalize()
        role = "owner" if not existing_voices else ("guest" if "гост" in t_clean else "family")
        prof = db.upsert_voice_profile(raw_name, role, tracker.last_embedding)
        tracker.last_speaker_name = prof["name"]
        tracker.last_speaker_role = prof["role"]
        tracker.last_speaker_score = 1.0
        return _resp(handled=True, speech=f"Запомнил голос: {prof['name']} (образцов: {prof['samples_count']}).", cont=follow_up_active)

    if existing_voices and sp_role == "guest" and db.get_setting("guest_guard", "1") == "1":
        if re.search(
            r"\b(ssh|логин\w*|парол\w*|секрет\w*|(?:api|апи|ssh)\s+ключ\w*|ключ\w*\s+(?:api|апи|ssh|доступ\w*)|"
            r"(?:перезагруз|выключ|отключ|рестарт|останов|удал|сним|перенастро)\w*\s+(?:сервер\w*|хост\w*|контейнер\w*|докер\w*|docker|frigate|фригейт|охран\w*|правил\w*|рутин\w*|навык\w*|память)|"
            r"(?:выключ|отключ|сним)\w*\s+охран\w*|удал\w*\s+(?:правил|рутин|навык|(?:всю\s+)?память)|(?:очист|сотр)\w*\s+(?:всю\s+)?память|забудь\s+вс[её])\b",
            t_clean,
        ):
            return _resp(handled=True, speech="Извините, эта команда доступна только владельцу.", route="guest_blocked", cont=False)

    # 2b-fast. Instant 0-LLM local intents (time, date, rates, shopping, expenses, knowledge RAG, watchers, DevOps, home digest)
    _ext_res = await handle_fast_local_intent(
        req.text,
        t_clean,
        db,
        scheduler,
        sp_name=sp_name,
        sp_role=sp_role,
        follow_up_active=follow_up_active,
        conversation_id=req.conversation_id or "",
    )
    if _ext_res is not None:
        return _resp(
            handled=True,
            speech=_ext_res["speech"],
            cont=bool(_ext_res.get("cont", follow_up_active)),
            route=str(_ext_res.get("route") or "assistant_ext"),
        )

    # 2c. TV / Series dialogue chatter guard (protects follow-up and cinema mode from TV background chatter)
    if existing_voices and sp_role == "guest" and sp_score is not None:
        t_norm_ch = t_clean.replace("ё", "е")
        is_direct_ctrl = bool(
            _is_explicit_stop_phrase(t_clean)
            or STOP_FOLLOWUP_RE.match(t_clean)
            or re.search(
                r"\b(режим\w*\s+(?:кино|сериал\w*)|(?:включ|выключ|отключ)\w*\s+(?:свет|подсветк\w*|камер\w*|зрен\w*)|"
                r"тише|громче|громкость|стоп|stop|закрой\s+глаза|открой\s+глаза|"
                r"(?:включ|постав|запуст|зада|расскаж|найди)\w*\s+(?:\S+\s+){0,5}\S+$|"
                r"(?:посмотр\w*|глян\w*)\s+(?:в\s+камер\w*|на\s+камер\w*|на\s+стол|что\s+(?:на|в))|"
                r"следи\s+за\s+столом|смотри\s+за\s+столом|хватит\s+смотреть|"
                r"(?:что[\s\-]?нибудь\s+)?похож(?:ее|ую)\s*(?:музык\w*|трек\w*)?|в\s+таком\s+же\s+(?:духе|стиле)|"
                r"что\s+(?:ты\s+)?(?:сейчас\s+)?видишь|что\s+я\s+пропустил\w*|кто\s+(?:сейчас\s+)?(?:в\s+кадре|перед\s+камерой|перед\s+тобой|передо\s+мной|в\s+комнате|там)|"
                r"(?:пришл|скин|отправ|вышл|перешл)\w*.*(?:фото\w*|снимок|снимк\w*|кадр\w*))\b",
                t_norm_ch,
            )
        )
        # In follow-up (open mic without wake word) require higher speaker confidence in cinema/TV/music mode;
        # outside media mode keep threshold moderate so normal user replies at room distance aren't dropped.
        score_thr = (0.36 if cinema_active else 0.28) if req.is_follow_up else (0.34 if cinema_active else 0.22)
        if not is_direct_ctrl and (cinema_active or req.tv_on or req.has_active_media):
            if sp_score < score_thr and "джарвис" not in t_norm_ch:
                _LOGGER.info("Background media/TV chatter ignored (score=%.3f, fu=%s, media=%s): %s", sp_score, req.is_follow_up, req.has_active_media, req.text)
                return _resp(handled=True, speech="", route="tv_chatter_ignored", silent_close=True, cont=False)

    # 2c-0 & 2c-1 (ALL speakers, including owner!): quiet music-bleed guard + Alice-style addressee detection
    _t_norm_addr = t_clean.replace("ё", "е")
    _is_direct_addr = bool(
        _is_explicit_stop_phrase(t_clean)
        or STOP_FOLLOWUP_RE.match(t_clean)
        or re.search(
            r"\b(режим\w*\s+(?:кино|сериал\w*)|(?:включ|выключ|отключ|постав|запуст|выруб|отруб|потуш|погас|гаси|туши|зажг|зажги|подруб|вруб|щ[её]лкн|дерн|перекрас|убер\w*\s+свет)\w*(?:\s+\S+)?|"
            r"тише|потише|громче|погромче|убав\w*|прибав\w*|громкость|переключ\w*|следующ\w*|предыдущ\w*|дальше|назад|сначала|заново|скип|пауз\w*|продолж\w*|стоп|stop|"
            r"закрой\s+глаза|открой\s+глаза|таймер\w*|будильник\w*|напомн\w*|заметк\w*|"
            r"(?:пришл|скин|отправ|вышл|перешл)\w*.*(?:фото\w*|снимок|кадр\w*|адрес|парол|список)|"
            r"посмотр\w*|глян\w*|кто\s+(?:в\s+кадре|там|перед)|что\s+ты\s+видишь|"
            r"погод\w*|ч[её]\s+(?:там|по)|давай\s+ещ[её]|уже\s+был\w*|температур\w*|прогноз\w*|врем\w*|котор\w*\s+час|анекдот\w*|шутк\w*|факт\w*|новост\w*|курс\w*|дату|число|какой\s+день|"
            r"расскаж\w*|подскаж\w*|скаж\w*|объясн\w*|посовету\w*|напомни\w*|"
            r"режим\w*\s+(?:работы|тишины|гостей|самоуничтожен\w*|ночн\w*|фокус\w*|экрана|дисплея)|"
            r"протокол\w*\s+\S+|самоуничтожен\w*|полн\w*\s+диагностик\w*|полн\w*\s+отчет\w*|проверь\s+(?:все\s+систем\w*|свет)|"
            r"душно|жарко|холодно|мне\s+темно|слишком\s+ярко|кто\s+дома|найди\s+(?:мой\s+)?телефон|"
            r"(?:свет|цвет|яркость)\s+(?:ламп\w*|потол(?:ок|к)\w*|лент\w*|подсветк\w*|wled|влед|yeelight(?:\s+plus)?|yeelink\s+strip\w*|елайт|илайт|йелайт|юлайт|клавиатур\w*|шар\w*)|(?:потол(?:ок|к)\w*|ламп\w*|лент\w*|подсветк\w*|клавиатур\w*|шар\w*|wled|влед|yeelight(?:\s+plus)?|yeelink\s+strip\w*|елайт|илайт|йелайт|юлайт)\s+(?:красн|син|голуб|бирюз|лазур|малин|бордов|салатов|изумруд|янтар|лимон|пурпур|сиренев|лилов|золот|зелен|желт|оранж|фиолет|розов|бел|тепл|холодн|нейтральн|ярче|поярче|светлее|тусклее|потусклее|потемнее|яркость|дай\s+\S+\s+цвет|-?\d{1,3}\s*%)\w*|сделай\s+(?:свет|цвет|ламп\w*|потол(?:ок|к)\w*|лент\w*|подсветк\w*|клавиатур\w*|шар\w*|wled|влед|yeelight(?:\s+plus)?|yeelink\s+strip\w*|елайт|илайт|йелайт|юлайт|ярче|поярче|светлее|потемнее|потусклее|тепл\w*|холодн\w*|нейтральн\w*)|"
            r"(?:приглуш\w*|пригас\w*|уменьш\w*\s+яркость|увелич\w*\s+яркость|скин\w*\s+яркость|подним\w*\s+яркость|опуст\w*\s+яркость|подкрут\w*\s+яркость)|"
            r"(?:а\s+теперь\s+)?(?:сделай\s+|на\s+(?:\d+|минимум|минималку|максимум|полную|полный|сотку)|поярче|ярче|светлее|потусклее|тусклее|потемнее|темнее|обратно\s+(?:выключи|включи))|^(?:а\s+теперь\s+)?(?:красн|син|голуб|бирюз|зелен|желт|оранж|фиолет|розов|бел|тепл|холодн|нейтральн)\w*$|"
            r"валер(?:а|е|у|ы|ой|ом)?|пылесос\w*|пылик\w*|пропылесос\w*|уборк\w*|какой\s+свет|какие\s+(?:лампы|лампочк\w*|устройств|прибор)\w*|что\s+(?:сейчас\s+)?(?:осталось\s+)?(?:горит|включено|работает|работать)|есть\s+ли\s+(?:что-?то\s+)?включенн\w*|весь\s+ли\s+свет|все\s+ли\s+ламп\w*|весь\s+свет\s+погашен|сколько\s+(?:сейчас\s+)?(?:ламп\w*|светильник\w*|прибор\w*)|(?:покажи|перечисли)\s+(?:статус\s+света|включенн\w*)|проверь\s+все\s+лампы|(?:горит|работает|включ[её]н[аоы]?|выключен[аоы]?)\s+ли\s+(?:свет|ламп|потол|подсветк|лент|шар|клавиатур|колонк|комп(?:ьютер)?|пк|розетк|кондиц|пылесос|валер|телик|телевизор|тв|yeelight|wled|влед|ночник|увлажнител)\w*|а\s+(?:потол(?:ок|к)\w*|ламп\w*|шар\w*|лент\w*|подсветк\w*|wled|влед|yeelight(?:\s+plus)?|клавиатур\w*|кондиционер\w*|колонк\w*|комп(?:ьютер)?\w*|телевизор\w*|телик\w*|тв|розетк\w*(?:\s+(?:телевизор\w*|тв))?|валер(?:а|е|у|ы|ой|ом)?|пылесос\w*|ночник\w*|медиаплеер\w*(?:\s+в\s+зале)?|увлажнител\w*)\s+(?:сейчас\s+)?(?:работает|горит|включен[аоы]?|выключен[аоы]?)|(?:статус|состояние|проверь|как\s+там|что\s+с)\s+(?:потол(?:ок|к)\w*|ламп\w*|шар\w*|лент\w*|подсветк\w*|wled|влед|yeelight(?:\s+plus)?|клавиатур\w*|кондиционер\w*|колонк\w*|комп(?:ьютер)?\w*|телевизор\w*|телик\w*|тв|розетк\w*|валер(?:а|е|у|ы|ой|ом)?|пылесос\w*|ночник\w*|медиаплеер\w*|увлажнител\w*)|свет\s+включ[её]н|"
            r"не\s+(?:на|в)\s+\d|заказал\w*|приехал\w*|забудь\s+про|запомни\s+(?:этот\s+)?трек|штор\w*|открой\s+\S+|закрой\s+\S+|склад\w*|инвентар\w*|детал\w*|что\s+едет|что\s+заказано|потерял\s+телефон|смотрим\s+фильм|пришли\s+гости|гости\s+ушли|очень\s+темно|слишком\s+темно|темновато|очень\s+ярко|слепит|режет\s+глаза|что\s+с\s+воздухом|свежо\s+ли|проветри\w*|зябко|замерз|какое\s+давление|во\s+сколько\s+(?:сегодня\s+)?(?:рассвет|закат)|что\s+(?:сейчас\s+)?играет|что\s+за\s+песня|лайкни|были\s+ли\s+люди|пропорци\w*\s+воды|чем\s+заменить|какой\s+(?:трек|песн\w*)|яркость\s+(?:экран\w*|диспле\w*)|экран\w*\s+(?:поярче|потемнее|ночн\w*)|"
            r"я\s+дома|мы\s+дома|я\s+приш[ее]л|я\s+вернулс\w*|я\s+ухожу|спокойной\s+ночи|добр\w+\s+(?:утро|день|вечер)|спасибо|благодарю)(?:\b|(?<=%))",
            _t_norm_addr,
        )
    )
    _audio_age = (time.time() - tracker.last_updated) if tracker.last_updated else 999.0
    if (
        not _is_direct_addr
        and _audio_age < 6.0
        and req.has_active_media
        and (sp_score is None or sp_score < 0.40)
        and "джарвис" not in _t_norm_addr
    ):
        if tracker.last_peak_dbfs < -26.0 or (tracker.last_rms_dbfs < -50.0 and (sp_score is None or sp_score < 0.25)):
            _LOGGER.info(
                "Background music/quiet bleed ignored (rms=%.1f peak=%.1f score=%s fu=%s media=%s): %s",
                tracker.last_rms_dbfs, tracker.last_peak_dbfs, sp_score, req.is_follow_up, req.has_active_media, req.text,
            )
            return _resp(handled=True, speech="", route="quiet_bleed_ignored", silent_close=True, cont=False)

    # 2a-pre. Never silently drop an utterance that matches a user's saved phrase automation (e.g. "полночь")
    if not str(req.conversation_id or "").startswith("jarvis_routine_"):
        _pre_ph = await match_and_execute_phrase_routine(t_clean, db, scheduler)
        if _pre_ph is not None:
            return _resp(handled=True, speech=_pre_ph["speech"], cont=follow_up_active, route="phrase_routine")

    if (
        not _is_direct_addr
        and "джарвис" not in _t_norm_addr
        and len(t_clean) >= 4
        and (req.is_follow_up or req.has_active_media or req.tv_on or cinema_active)
        and not (
            req.is_follow_up
            and not req.tv_on
            and not req.has_active_media
            and not cinema_active
            and re.search(r"\b(?:а\s+завтра|а\s+почему|а\s+проще|а\s+сколько|а\s+если|еще\s+один|повтори|подробнее|не\s+понял|да\s+включи)\b", _t_norm_addr)
        )
        and not re.match(r"^(?:привет|здравствуй|добр\w+|как\s+дела|что\s+нового|помоги|скажи|подскажи|расскажи|найди|поищи|сколько|когда|какая|какой|какие|где|кто|почему|зачем|что\s+такое|переведи)\b", _t_norm_addr)
    ):
        try:
            _prev_turns = db.get_recent_turns(max_age_sec=90.0, limit=2)
            _prev_txt = " | ".join(f"{tr.get('role')}: {str(tr.get('text') or '')[:100]}" for tr in _prev_turns) or "(нет)"
            _addr_prompt = (
                "Определи, обращена ли эта фраза к голосовому ассистенту «Джарвис», или это разговор человека с кем-то рядом, "
                "реплика из фильма/ТВ, текст песни или случайный шум.\n"
                f"Недавний диалог с Джарвисом: {_prev_txt}\n"
                f"Открыт ли диалог (follow-up): {bool(req.is_follow_up)}. Играет ли музыка: {bool(req.has_active_media)}.\n"
                f"Фраза: «{req.text[:220]}»\n"
                'Верни ТОЛЬКО JSON: {"to_jarvis": true} или {"to_jarvis": false}.'
            )
            _addr_raw = ""
            _ds_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
            if _ds_key:
                _ds_url = os.environ.get("DEEPSEEK_URL", "https://api.deepseek.com/v1/chat/completions").strip()
                _ds_mod = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat"
                _ds_s = _get_ds_session()
                if True:
                    async with _ds_s.post(
                        _ds_url,
                        json={
                            "model": _ds_mod,
                            "messages": [{"role": "user", "content": _addr_prompt}],
                            "response_format": {"type": "json_object"},
                            "temperature": 0.0,
                            "max_tokens": 12,
                        },
                        headers={"Authorization": f"Bearer {_ds_key}", "Content-Type": "application/json"},
                        timeout=aiohttp.ClientTimeout(total=1.8),
                    ) as _ds_r:
                        if _ds_r.status == 200:
                            _ds_j = await _ds_r.json()
                            _addr_raw = str((((_ds_j.get("choices") or [{}])[0]).get("message") or {}).get("content") or "")
            else:
                _addr_raw = await llm_generate_text(_addr_prompt, json_mode=True, max_tokens=20, temperature=0.0, timeout_sec=2.5)
            if _addr_raw and re.search(r'"to_jarvis"\s*:\s*false', _addr_raw, re.IGNORECASE):
                _LOGGER.info("Not addressed to Jarvis (Alice-style silent close): %s", req.text)
                return _resp(handled=True, speech="", route="not_addressed_silent_close", silent_close=True, cont=False)
        except Exception as _ae:
            _LOGGER.debug("addressee check skipped: %s", _ae)

    if req.is_follow_up:
        if (_is_explicit_stop_phrase(t_clean) or STOP_FOLLOWUP_RE.match(t_clean)) and not req.has_active_media:
            return _resp(handled=True, speech="", silent_close=True, cont=False)
        if NOISE_FILLER_RE.match(t_clean) or (len(t_clean) <= 2):
            return _resp(handled=True, speech="", silent_close=True, cont=False)
    elif not req.tv_on and not req.has_active_media and re.fullmatch(r"(?:угу|ага|ок|окей|ладно|ясно|понятно|понял|хорошо)[.!?]*", t_clean):
        return _resp(handled=True, speech="На связи, сэр.", cont=False, route="fast_ack")
    elif len(t_clean) <= 2 or re.fullmatch(r"(?:и|а|ну|э|эм|в|на|по|к|с|у|о|не)[!?.]*", t_clean):
        if not _is_explicit_stop_phrase(t_clean):
            return _resp(
                handled=True,
                speech=random.choice([
                    "Прослушал вас, повторите пожалуйста чуть разборчивее.",
                    "Связь чуть оборвалась — повторите, пожалуйста.",
                    "Не расслышал начало фразы, повторите?",
                ]),
                cont=True,
                route="stt_unclear",
            )

    # 2d. Instant local backchannel on brief presence / attention checks (zero LLM latency)
    if re.fullmatch(
        r"(?:джарвис[\s,]*)?(?:ты\s+(?:тут|здесь|на\s+связи|слушаешь)|на\s+связи|слушай(?:\s+меня)?|при[её]м|ау)[!?.]*",
        t_clean,
    ):
        return _resp(
            handled=True,
            speech=random.choice(["Да, слушаю.", "Угу, на связи.", "Я здесь, говорите."]),
            cont=True,
            route="local_backchannel",
        )

    # 2d-alias. Voice STT artist alias learning (MUST run before create_voice_routine so "когда я говорю X..." saves alias instead of a scene!)
    al_m = re.match(
        r"^(?:пожалуйста\s+|джарвис\s+)?(?:когда\s+я\s+(?:говорю|прошу|называю)\s+(.+?)\s*(?:—|-|,|\s+то\s+|\s+я\s+)\s*(?:имею\s+в\s+виду|это|значит|включай)\s+(.+)|запомни\s+(?:исполнител\w*|артист\w*|алиас)\s+(.+?)\s+как\s+(.+))$",
        req.text.strip(" .!?"),
        flags=re.IGNORECASE,
    )
    if al_m:
        raw_alias = (al_m.group(1) or al_m.group(3) or "").strip(" ,.:;!?\"'«»")
        raw_canon = (al_m.group(2) or al_m.group(4) or "").strip(" ,.:;!?\"'«»")
        saved = db.upsert_artist_alias(raw_alias, raw_canon)
        if saved:
            return _resp(
                handled=True,
                speech=f"Запомнил: когда скажете «{saved['alias_text']}», буду включать {saved['canonical_artist']}.",
                cont=False,
                route="artist_alias",
            )

    # 2e. Voice Routines, Multi-step Scenes & Dialogue Editing (must run before alarm/reminder/guard/music keywords inside steps)
    rt_res = await create_voice_routine(req.raw_text or req.text, db, scheduler)
    if rt_res is not None:
        return _resp(handled=True, speech=rt_res["speech"], cont=follow_up_active, route="routine_manage")

    # 2f. HA Tech Inspection, Failure Diagnostics, Offline Whitelist & Climate Trends
    ha_ins = await handle_ha_insights_voice(req.raw_text or req.text, t_clean, db, scheduler, create_voice_routine)
    if ha_ins is not None:
        return _resp(handled=True, speech=ha_ins["speech"], cont=bool(ha_ins.get("cont", follow_up_active)), route=ha_ins.get("route", "ha_insights"))

    # 2g. Execute saved phrase-triggered custom scenes/automations (skip inside routine sub-calls)
    if not str(req.conversation_id or "").startswith("jarvis_routine_"):
        ph_res = await match_and_execute_phrase_routine(t_clean, db, scheduler)
        if ph_res is not None:
            return _resp(handled=True, speech=ph_res["speech"], cont=follow_up_active, route="phrase_routine")

    # 2b. Sleep Timer, Night Mode, Cinema Mode
    sleep_resp = _handle_sleep_timer(t_clean, mp, req.current_volume)
    if sleep_resp is not None:
        return _resp(handled=True, speech=sleep_resp, cont=follow_up_active)

    night_resp = await _handle_night_mode(t_clean)
    if night_resp is not None:
        asyncio.create_task(scheduler.sync_display_mode_mood(force=True))
        return _resp(handled=True, speech=night_resp, cont=follow_up_active)

    cinema_res = _handle_cinema_mode(t_clean)
    if cinema_res is not None:
        asyncio.create_task(scheduler._tick_adaptive_wake(time.time(), force=True))
        asyncio.create_task(scheduler.sync_display_mode_mood(force=True))
        return _resp(handled=True, speech=cinema_res[0], cont=False, cinema_action=cinema_res[1])

    focus_res = _handle_focus_mode(t_clean, sat, mp)
    if focus_res is not None:
        return _resp(handled=True, speech=focus_res[0], cont=False, focus_rain=focus_res[1])

    # 3. Alarms
    alarm_resp = _handle_alarms(t_clean, sat, mp)
    if alarm_resp is not None:
        return _resp(handled=True, speech=alarm_resp, cont=follow_up_active)

    # 3b. Delayed HA Actions ("выключи увлажнитель через 40 минут")
    delayed_resp = _handle_delayed_actions(t_clean, sat, mp)
    if delayed_resp is not None:
        return _resp(handled=True, speech=delayed_resp, cont=follow_up_active)

    # 4. Reminders
    rem_resp = _handle_reminders(t_clean, sat, mp)
    if rem_resp is not None:
        return _resp(handled=True, speech=rem_resp, cont=follow_up_active)

    # 4b. Habit tracker & Family notice board
    habit_resp = _handle_habits(t_clean, sat, mp)
    if habit_resp is not None:
        return _resp(handled=True, speech=habit_resp, cont=follow_up_active)

    note_resp = _handle_notes(req.text, t_clean)
    if note_resp is not None:
        return _resp(handled=True, speech=note_resp, cont=follow_up_active)

    # 4c. Remote SSH Server Inventory & Inspection
    srv_intent = parse_server_intent(req.raw_text or req.text)
    if srv_intent is not None:
        act = srv_intent.get("action")
        if act in ("add", "add_and_check"):
            host = str(srv_intent.get("host") or "").strip()
            if not host:
                return _resp(handled=True, speech="Укажите IP или адрес сервера, который нужно сохранить.", cont=True)
            srv_row = db.upsert_managed_server(
                name=str(srv_intent.get("name") or host),
                host=host,
                username=str(srv_intent.get("username") or "root"),
                secret=str(srv_intent.get("password") or ""),
                port=int(srv_intent.get("port") or 22),
            )
            if act == "add":
                return _resp(
                    handled=True,
                    speech=f"Сервер {srv_row['name']} сохранён. Теперь можете сказать: проверь сервер {srv_row['name']}.",
                    cont=follow_up_active,
                )
            srv = db.get_managed_server_with_secret(srv_row["id"])
        else:
            target = str(srv_intent.get("target") or "").strip()
            all_srvs = db.list_managed_servers()
            srv = db.get_managed_server_with_secret(target) if target else (
                db.get_managed_server_with_secret(all_srvs[0]["id"]) if len(all_srvs) == 1 else None
            )
            if not srv:
                if all_srvs:
                    names = ", ".join(s["name"] for s in all_srvs[:5])
                    return _resp(handled=True, speech=f"Уточните, какой сервер проверить: {names}.", cont=True)
                return _resp(
                    handled=True,
                    speech="Этот сервер ещё не сохранён. Отправьте адрес, логин и пароль в Telegram или добавьте его в веб-панели.",
                    cont=False,
                )

        if srv:
            res = await inspect_remote_server(
                srv["host"], srv["port"], srv["username"], srv["secret"], srv["auth_type"], srv["name"]
            )
            db.update_managed_server_check(srv["id"], res["status"], res["spoken_summary"])
            if res.get("alerts") or srv_intent.get("wants_telegram"):
                await scheduler.send_telegram(res["detailed_report"])
            speech_txt = res["spoken_summary"]
            if res.get("alerts"):
                speech_txt += " Подробный отчёт отправил в Telegram."
            return _resp(handled=True, speech=speech_txt, cont=follow_up_active)

    # 4d. Music Assistant DJ ("что сейчас играет", "лайк/дизлайк трек", "любимые треки")
    if re.search(r"\b(что\s+сейчас\s+игра\w*|какой\s+(?:трек|песн\w*)\s+(?:сейчас|игра\w*))\b", t_clean):
        np = await get_now_playing(scheduler)
        if np["state"] in ("playing", "paused") and np["title"]:
            who = f"{np['artist']} — «{np['title']}»" if np["artist"] else f"«{np['title']}»"
            return _resp(handled=True, speech=f"Сейчас играет {who}.", cont=follow_up_active)
        # If Music Assistant isn't playing, fall through to skills (music_recognition Shazam via room mic)!
    if re.search(r"\b(лайкни|поставь\s+лайк|нравится\s+этот\s+трек|запомни\s+(?:эту\s+песн\w*|этот\s+трек))\b", t_clean):
        dj = await control_media_player("like", scheduler, db)
        if not dj.get("ok"):
            last_raw = db.get_setting("last_shazam_track", "") or ""
            try:
                last_sh = json.loads(last_raw) if last_raw else None
            except Exception:
                last_sh = None
            if isinstance(last_sh, dict) and last_sh.get("label"):
                db.add_memory(f"Понравившийся трек (Shazam): {last_sh['label']}", tags="music", source="voice")
                return _resp(handled=True, speech=f"Запомнил распознанный трек: {last_sh['label']}.", cont=follow_up_active)
        return _resp(handled=True, speech=dj["speech"], cont=follow_up_active)
    if re.search(r"\b(дизлайк|не\s+нравится\s+этот\s+трек|больше\s+не\s+(?:ставь|включай)\s+(?:это|эту|этот)|пропусти\s+(?:и\s+)?забудь)\b", t_clean):
        dj = await control_media_player("dislike", scheduler, db)
        return _resp(handled=True, speech=dj["speech"], cont=follow_up_active)
    if re.search(r"\b(включи|поставь)\s+(?:мои\s+)?(?:любим\w*\s+трек\w*|что\s+мне\s+нравится|избранн\w*)\b", t_clean):
        dj = await control_media_player("play_liked", scheduler, db)
        return _resp(handled=True, speech=dj["speech"], cont=False)

    # 4e. Acoustic Home Guard ("включи охрану" / "выключи охрану")
    if re.search(r"\b(включи\s+охран\w*|поставь\s+(?:дом\s+|квартир\w*\s+)?на\s+охран\w*|режим\s+охран\w*\s+вкл)\b", t_clean):
        db.set_setting("guard_mode", "1")
        return _resp(handled=True, speech="Акустическая охрана дома включена. При громком звуке пришлю уведомление в Telegram.", cont=follow_up_active)
    if re.search(r"\b(выключи\s+охран\w*|отключи\s+охран\w*|сними\s+(?:дом\s+|квартир\w*\s+)?с\s+охран\w*)\b", t_clean):
        db.set_setting("guard_mode", "0")
        return _resp(handled=True, speech="Акустическая охрана выключена.", cont=follow_up_active)
    if re.search(r"\b(статус\s+охран\w*|дом\s+на\s+охран\w*)\b", t_clean):
        on = db.get_setting("guard_mode", "0") == "1"
        return _resp(handled=True, speech="Охрана дома включена." if on else "Охрана дома сейчас выключена.", cont=follow_up_active)

    # 4f. LED Ring Nightlight ("ночник", "режим ночника", "на X минут", "включи/выключи через X минут")
    if re.search(r"\b(ночник\w*|режим\w*\s+ночник\w*)\b", t_clean):
        _nl_eid = "switch.dzharvis_kolonka_test_nochnik_koltsa"
        _nl_is_off = bool(re.search(r"\b(выключ\w*|отключ\w*|выруб\w*|убер\w*|погас\w*|потуш\w*|стоп)\b", t_clean))

        def _parse_nl_delay(txt: str) -> int | None:
            m = re.search(r"\b(?:на|через)\s+(полтора\s+час\w*|полчаса|час|минуту|(\d+)\s*(сек\w*|мин\w*|час\w*|ч|м|с))\b", txt)
            if not m:
                return None
            raw = m.group(1)
            if raw.startswith("полтора"):
                return 5400
            if raw == "полчаса":
                return 1800
            if raw == "час":
                return 3600
            if raw == "минуту":
                return 60
            num = int(m.group(2) or 0)
            unit = m.group(3) or ""
            if num <= 0:
                return None
            if unit.startswith(("час", "ч")):
                return num * 3600
            if unit.startswith(("мин", "м")):
                return num * 60
            return num

        _nl_sec = _parse_nl_delay(t_clean)
        _sat = req.satellite_entity or DEFAULT_SATELLITE
        _mp = req.media_player_entity or DEFAULT_MEDIA_PLAYER

        if _nl_sec is not None and re.search(r"\bчерез\b", t_clean):
            _trig = time.time() + _nl_sec
            _cmd = "выключи ночник" if _nl_is_off else "включи ночник"
            db.add_scheduled_action(_trig, _cmd, _sat, _mp)
            _w = format_duration_ru(_nl_sec)
            return _resp(
                handled=True,
                speech=f"{'Выключу' if _nl_is_off else 'Включу'} режим ночника через {_w}.",
                cont=False,
                route="ring_nightlight_sched",
            )
        if _nl_sec is not None and not _nl_is_off and re.search(r"\bна\b", t_clean):
            await scheduler._ha_post("/api/services/switch/turn_on", {"entity_id": _nl_eid})
            db.add_scheduled_action(time.time() + _nl_sec, "выключи ночник", _sat, _mp)
            _w = format_duration_ru(_nl_sec)
            return _resp(
                handled=True,
                speech=f"Включил режим ночника на {_w}.",
                cont=False,
                route="ring_nightlight_for",
            )
        if re.search(r"\b(?:прекрати|перестань|не)\s+(?:включа\w*|зажига\w*)\b", t_clean):
            return _resp(handled=True, speech="Хорошо, ночник не включаю.", cont=False, route="ring_nightlight_noop")
        if _nl_is_off:
            await scheduler._ha_post("/api/services/switch/turn_off", {"entity_id": _nl_eid})
            return _resp(handled=True, speech="Выключил режим ночника.", cont=False, route="ring_nightlight_off")
        await scheduler._ha_post("/api/services/switch/turn_on", {"entity_id": _nl_eid})
        return _resp(handled=True, speech="Включил режим ночника.", cont=False, route="ring_nightlight_on")

    # 4f2. Room Climate / SCD41 Air Quality (CO2, room temperature, room humidity)
    _aq_norm = t_clean.replace("ё", "е")
    _aq_is_air = bool(
        re.search(
            r"\b(?:качеств\w*\s+воздух\w*|воздух\w*\s+в\s+комнат\w*|что\s+с\s+воздух\w*|как\w*\s+воздух\w*|душно\s+ли|свежо\s+ли|пора\s+ли\s+проветри\w*|нужно\s+ли\s+проветри\w*|co2|со2|цо2|углекисл\w*\s+газ\w*)\b",
            _aq_norm,
        )
        and not re.search(r"\b(?:норм\w*|оптимальн\w*|должн\w*|что\s+такое|почему|зачем|в\s+офисе|в\s+машин\w*|на\s+улиц\w*)\b", _aq_norm)
    )
    _aq_is_temp_room = bool(re.search(
        r"\b(?:температур\w*\s+(?:в\s+комнат\w*|дома|в\s+спальн\w*|в\s+квартир\w*|тут|здесь)|сколько\s+градусов\s+(?:в\s+комнат\w*|дома|в\s+спальн\w*|в\s+квартир\w*|тут|здесь))\b",
        _aq_norm,
    ))
    _aq_is_hum_room = bool(
        re.search(
            r"\b(?:влажност\w*(?:\s+в\s+комнат\w*|\s+дома|\s+воздух\w*|\s+тут|\s+здесь)?)\b",
            _aq_norm,
        )
        and not re.search(r"\b(?:норм\w*|должн\w*|оптимальн\w*|рекоменд\w*|почему|зачем|что\s+такое|как\s+устроен\w*|на\s+улиц\w*|за\s+окном|для\s+дерев\w*|для\s+гитар\w*|для\s+человек\w*)\b", _aq_norm)
    )
    if _aq_is_air or _aq_is_temp_room or _aq_is_hum_room:
        _co2_d = await scheduler._ha_get("/api/states/sensor.dzharvis_kolonka_test_co2_v_komnate") or {}
        _tmp_d = await scheduler._ha_get("/api/states/sensor.dzharvis_kolonka_test_temperatura_v_komnate") or {}
        _hum_d = await scheduler._ha_get("/api/states/sensor.dzharvis_kolonka_test_vlazhnost_v_komnate") or {}
        def _flt(d: dict) -> float | None:
            try:
                v = str(d.get("state", "")).strip()
                if v in ("", "unknown", "unavailable", "none", "None"):
                    return None
                return float(v)
            except Exception:
                return None
        def _ru_plural(n: int, one: str, few: str, many: str) -> str:
            n = abs(int(n))
            if 11 <= (n % 100) <= 14:
                return many
            r = n % 10
            if r == 1:
                return one
            if 2 <= r <= 4:
                return few
            return many
        def _fmt_temp_ru(val: float) -> str:
            rounded = round(val, 1)
            if abs(rounded - round(rounded)) < 0.05:
                ti = int(round(rounded))
                return f"{ti} {_ru_plural(ti, 'градус', 'градуса', 'градусов')}"
            return f"{rounded:.1f} градуса".replace(".", ",")
        def _fmt_pct_ru(val: float) -> str:
            pi = int(round(val))
            return f"{pi} {_ru_plural(pi, 'процент', 'процента', 'процентов')}"
        _co2 = _flt(_co2_d)
        _tmp = _flt(_tmp_d)
        _hum = _flt(_hum_d)
        if _co2 is None and _tmp is None and _hum is None:
            return _resp(
                handled=True,
                speech="Датчик воздуха в комнате сейчас недоступен или ещё не прислал свежие данные.",
                cont=follow_up_active,
                route="scd41_unavailable",
            )
        if _aq_is_hum_room and not _aq_is_air and not _aq_is_temp_room and _hum is not None:
            return _resp(
                handled=True,
                speech=f"Влажность в комнате сейчас {_fmt_pct_ru(_hum)}.",
                cont=follow_up_active,
                route="scd41_humidity",
            )
        if _aq_is_temp_room and not _aq_is_air and _tmp is not None:
            _parts_t = [f"В комнате сейчас {_fmt_temp_ru(_tmp)}"]
            if _hum is not None:
                _parts_t.append(f"влажность {_fmt_pct_ru(_hum)}")
            return _resp(
                handled=True,
                speech=", ".join(_parts_t) + ".",
                cont=follow_up_active,
                route="scd41_temp",
            )
        _parts_aq: list[str] = []
        if _co2 is not None:
            _ci = int(round(_co2))
            if _ci < 800:
                _verdict = "воздух свежий"
            elif _ci < 1200:
                _verdict = "воздух в норме, но скоро можно проветрить"
            elif _ci < 1600:
                _verdict = "душновато, лучше проветрить"
            else:
                _verdict = "высокий уровень углекислого газа, пора проветрить"
            _parts_aq.append(f"В комнате {_verdict}: CO2 {_ci} ppm")
        else:
            _parts_aq.append("Показатели в комнате")
        if _tmp is not None:
            _parts_aq.append(f"температура {_fmt_temp_ru(_tmp)}")
        if _hum is not None:
            _parts_aq.append(f"влажность {_fmt_pct_ru(_hum)}")
        return _resp(
            handled=True,
            speech=", ".join(_parts_aq) + ".",
            cont=follow_up_active,
            route="scd41_air",
        )

    # 4f3. Presence / Motion / Distance via HLK-LD2410 mmWave Radar
    _rd_norm = t_clean.replace("ё", "е")
    _rd_is_presence = bool(re.search(
        r"\b(?:датчик\w*\s+(?:присутств\w*|движен\w*)|что\s+(?:показывает|говорит|видит)\s+радар\w*|что\s+(?:по|с)\s+радар\w*|есть\s+(?:ли\s+)?кто(?:\-нибудь|\s+нибудь)?\s+(?:в\s+комнат\w*|дома|рядом|тут|здесь)|кто(?:\-нибудь|\s+нибудь)?\s+(?:есть\s+)?в\s+комнат\w*|видишь\s+(?:ли\s+)?(?:меня|кого(?:\-нибудь)?)\s+по\s+радар\w*|как\w*\s+расстояни\w*\s+(?:до\s+меня|до\s+человек\w*|до\s+цел\w*|по\s+радар\w*|от\s+колонк\w*)|на\s+каком\s+(?:я\s+)?расстояни\w*|далеко\s+ли\s+я)\b",
        _rd_norm,
    ))
    if _rd_is_presence:
        _r_pres = await scheduler._ha_get("/api/states/binary_sensor.dzharvis_kolonka_test_prisutstvie_radar") or {}
        _r_mov  = await scheduler._ha_get("/api/states/binary_sensor.dzharvis_kolonka_test_dvizhenie_radar") or {}
        _r_stl  = await scheduler._ha_get("/api/states/binary_sensor.dzharvis_kolonka_test_statika_radar") or {}
        _r_dist = await scheduler._ha_get("/api/states/sensor.dzharvis_kolonka_test_rasstoianie_radar") or {}
        _r_sdst = await scheduler._ha_get("/api/states/sensor.dzharvis_kolonka_test_distantsiia_statiki_radar") or {}
        def _rd_on(d: dict) -> bool:
            return str(d.get("state", "")).lower() == "on"
        def _rd_cm(d: dict) -> int | None:
            try:
                v = str(d.get("state", "")).strip()
                if v in ("", "unknown", "unavailable", "none", "None"):
                    return None
                return int(round(float(v)))
            except Exception:
                return None
        def _cm_ru(cm: int) -> str:
            n = abs(cm)
            if 11 <= (n % 100) <= 14:
                w = "сантиметрах"
            elif (n % 10) == 1:
                w = "сантиметре"
            else:
                w = "сантиметрах"
            return f"{cm} {w}"
        _is_pres = _rd_on(_r_pres)
        _is_mov  = _rd_on(_r_mov)
        _is_stl  = _rd_on(_r_stl)
        _cm_gen  = _rd_cm(_r_dist)
        _cm_stl  = _rd_cm(_r_sdst)
        _is_dist_q = bool(
            re.search(r"\b(?:расстояни\w*|далеко\s+ли)\b", _rd_norm)
            and (
                re.search(r"\b(?:радар\w*|датчик\w*|цел\w*|колонк\w*|до\s+меня|до\s+человек\w*|в\s+комнат\w*|передо\s+мной|перед\s+собой)\b", _rd_norm)
                or re.fullmatch(r"(?:джарвис\s+)?(?:какое\s+)?расстояни\w*", _rd_norm.strip(" .!?"))
            )
            and not re.search(r"\bдо\s+(?:лун\w*|солнц\w*|марс\w*|венер\w*|юпитер\w*|звезд\w*|земл\w*|москв\w*|питер\w*|санкт|работ\w*|дом\w*|магазин\w*|аэропорт\w*|метро)\b", _rd_norm)
        )
        if _is_dist_q:
            if _is_pres and _cm_gen is not None and _cm_gen > 0:
                return _resp(
                    handled=True,
                    speech=f"По радару цель сейчас примерно в {_cm_ru(_cm_gen)}.",
                    cont=follow_up_active,
                    route="radar_distance",
                )
            return _resp(
                handled=True,
                speech="Радар сейчас никого не видит в зоне обнаружения.",
                cont=follow_up_active,
                route="radar_empty",
            )
        if _is_mov:
            _d_txt = f" примерно в {_cm_ru(_cm_gen)}" if _cm_gen and _cm_gen > 0 else ""
            return _resp(
                handled=True,
                speech=f"Да, в комнате есть движение — радар фиксирует цель{_d_txt}.",
                cont=follow_up_active,
                route="radar_motion",
            )
        if _is_stl or _is_pres:
            _c = _cm_stl if (_cm_stl and _cm_stl > 0) else _cm_gen
            _d_txt = f" примерно в {_cm_ru(_c)}" if _c and _c > 0 else ""
            return _resp(
                handled=True,
                speech=f"Да, в комнате кто-то есть: движения сейчас нет, но радар видит неподвижное присутствие{_d_txt}.",
                cont=follow_up_active,
                route="radar_still",
            )
        return _resp(
            handled=True,
            speech="Нет, по радару в комнате сейчас никого нет.",
            cont=follow_up_active,
            route="radar_empty",
        )

    # 4f3b. Instant 0ms bare acks (avoid 5-6s LLM roundtrip for "угу", "ага", "ок") & prefetched facts
    if not req.tv_on and not req.has_active_media and re.fullmatch(r"(?:угу|ага|ок|окей|ладно|ясно|понятно|понял|хорошо)[.!?]*", t_clean):
        return _resp(handled=True, speech="На связи, сэр.", cont=False, route="fast_ack")
    # Fast colloquial weather ("чё там с погодой", "что по погоде", "как там на улице")
    if re.search(r"\b(?:ч[её]|что|как)\s+(?:там\s+|сейчас\s+)?(?:с|по)\s+погод\w*\b|\bкак\s+там\s+(?:погода|на\s+улице)\b", t_clean) and not re.search(r"\b(?:завтра|недел|в\s+[а-яё]+е)\b", t_clean):
        _w_sp = await _fast_ha_weather()
        if _w_sp:
            return _resp(handled=True, speech=_w_sp, cont=follow_up_active, route="fast_weather")

    # Fast unseen facts from DB-deduplicated background pool + "давай ещё" / "этот факт уже был"
    _wants_fact = bool(re.search(r"\b(?:расскажи|скажи|дай|хочу|ещ[её](?:\s+один)?)\s+(?:(?:ещ[её]|нов\w*|друг\w*|какой[-\s]?нибудь|интересн\w*|удивительн\w*|крут\w*)\s+)*факт\b", t_clean))
    _wants_more_fact = bool(
        re.search(r"\b(?:этот\s+факт\s+уже\s+был|такой\s+факт\s+уже\s+был|уже\s+было|другой\s+факт|ещ[её]\s+факт)\b", t_clean)
        or (
            re.search(r"\b(?:давай\s+ещ[её]|ещ[её]\s+давай|ещ[её]\s+один)\b", t_clean)
            and any(db.is_topic_covered(tr.get("text", "")) or "факт" in tr.get("text", "").lower() for tr in db.get_recent_turns(max_age_sec=180.0, limit=3))
        )
    )
    if _wants_fact or _wants_more_fact:
        while _FACT_POOL:
            _ft = _FACT_POOL.pop(0)
            if db.is_topic_covered(_ft):
                continue
            db.add_covered_topic(_extract_short_topic(_ft), summary=_ft[:260], kind="fact")
            _schedule_fact_refill()
            prefix = "Прошу прощения за повтор — вот новый факт. " if "уже был" in t_clean else ""
            return _resp(handled=True, speech=prefix + _ft, cont=follow_up_active, route="fast_fact_pool")
        _schedule_fact_refill()

    # 4f4. Built-in Smart Speaker Skills (contextual, everyday, conditional, Tony Stark modes, full diagnostics)
    _ss_res = await handle_smart_speaker_skill(req.raw_text or req.text, t_clean, db, scheduler, sat, mp)
    if _ss_res is not None:
        return _resp(
            handled=True,
            speech=_ss_res["speech"],
            cont=follow_up_active,
            route=_ss_res.get("route", "smart_skill"),
        )

    # 4f5. Naz Louis (ADA) inspired skills (travel duration, saved addresses, pc-agent)
    _ada_res = await handle_ada_voice_skill(req.raw_text or req.text, t_clean, db)
    if _ada_res is not None:
        return _resp(
            handled=True,
            speech=_ada_res["speech"],
            cont=follow_up_active,
            route=_ada_res.get("route", "ada_skill"),
        )

    # 4g. Frigate Camera & On-Demand Vision (Variant B privacy)
    cam_res = await vision_bridge.handle_voice_command(t_clean, req.raw_text or req.text)
    if cam_res is not None:
        return _resp(handled=True, speech=cam_res["speech"], cont=follow_up_active, route="vision")

    # 4h. "Что я пропустил?" — unified digest (notes + DND buffer + service alerts + camera absence digest)
    if re.search(
        r"\b(?:что\s+я\s+пропустил\w*|что\s+(?:случилось|было|происходило)\s+(?:пока\s+меня\s+не\s+было|без\s+меня|дома)|сводк\w*\s+по\s+дому|пропущен\w*\s+(?:уведомлен\w*|событи\w*))\b",
        t_clean.replace("ё", "е"),
    ):
        d_parts: list[str] = []
        notes = db.list_notes(only_unread=True)
        if notes:
            n_txt = "; ".join(f"для {n['recipient']}: {n['text']}" if n["recipient"] else n["text"] for n in notes[:4])
            db.mark_notes_read()
            d_parts.append(f"Непрочитанные заметки: {n_txt}")
        deferred = db.list_deferred_notifications(only_undelivered=True)
        if deferred:
            db.mark_deferred_delivered([x["id"] for x in deferred])
            d_parts.append(f"Отложенные уведомления: {'; '.join(d['text'] for d in deferred[:4])}")
        down_svcs = [k for k, ok in (scheduler.svc_status or {}).items() if ok is False]
        if down_svcs:
            d_parts.append(f"Недоступны сервисы: {', '.join(down_svcs)}")
        vis_dig = await vision_bridge.build_absence_digest_ru()
        if vis_dig.get("summary"):
            d_parts.append(f"По камере ({vis_dig.get('hours', 12)} ч): {vis_dig['summary']}")
        if not d_parts:
            return _resp(handled=True, speech="За время вашего отсутствия ничего важного не происходило, сэр.", cont=follow_up_active, route="digest")
        return _resp(handled=True, speech=". ".join(d_parts) + ".", cont=follow_up_active, route="digest")

    # 4i. Voice YouTube Music Queue ("поставь следующим ...", "добавь в очередь ...")
    q_m = re.match(
        r"^(?:пожалуйста\s+|джарвис\s+)?(?:(?:поставь|включи|сыграй)\s+следующ(?:им|ей)(?:\s+(?:трек\w*|песн\w*))?|добавь\s+в\s+очередь(?:\s+(?:трек|песню))?)\s+(.+)$",
        t_clean,
    )
    if q_m:
        q_res = await yt_music.queue_query(q_m.group(1).strip(), scheduler, db, entity_id=mp)
        return _resp(handled=True, speech=q_res.get("speech") or "Добавил в очередь.", cont=follow_up_active, route="yt_queue")

    # 4j. Voice YouTube Music Similar ("включи что-нибудь похожее", "в таком же духе")
    if re.search(
        r"^(?:пожалуйста\s+|джарвис\s+)?"
        r"(?:(?:включ\w*|постав\w*|запуст\w*|сыгра\w*|подбер\w*|давай)\s+(?:что[\s\-]?нибудь\s+)?(?:похож\w*|в\s+таком\s+же\s+(?:духе|стиле))"
        r"|(?:похож(?:ую|ие|ее)\s+(?:музык\w*|трек\w*|песн\w*|радио)|что[\s\-]?нибудь\s+в\s+таком\s+же\s+(?:духе|стиле)))\b",
        t_clean,
    ):
        sim_res = await yt_music.play_similar(scheduler, db, entity_id=mp)
        return _resp(handled=True, speech=sim_res.get("speech") or "Подобрал похожую музыку.", cont=follow_up_active, route="yt_similar")

    # 5. Long-term Memory & Self-Coded Skills
    sk_ctrl = await _handle_skills_voice(req.text, t_clean)
    if sk_ctrl is not None:
        return _resp(handled=True, speech=sk_ctrl, cont=follow_up_active)

    mem_resp = _handle_memory(req.text, t_clean)
    if mem_resp is not None:
        return _resp(handled=True, speech=mem_resp, cont=follow_up_active)

    sk_exec = await match_and_execute_skill(req.text, t_clean, db)
    if sk_exec is not None:
        return _resp(handled=True, speech=sk_exec[0], cont=follow_up_active)

    # 5a. Production Home Assistant control & queries (lights, switches, vacuum, TV, climate, dynamic entities)
    if prod_ha.enabled:
        _prod_res = await prod_ha.handle_command(
            req.raw_text or req.text,
            sp_role=sp_role,
            from_speaker=(req.source == "speaker"),
            satellite_entity=sat,
            device_id=req.device_id,
            db=db,
        )
        if _prod_res is not None:
            _pr_route = str(_prod_res.get("route") or "prod_ha")
            _pr_fx = _prod_res.get("fx")
            if (
                req.source == "speaker"
                and _pr_fx in ("on", "off")
                and _pr_route in ("prod_ha_ctrl", "prod_ha_area", "prod_ha_script")
            ):
                _fx_svc = (
                    "esp32_s3_jarvis_test_play_device_on_sound"
                    if _pr_fx == "on"
                    else "esp32_s3_jarvis_test_play_device_off_sound"
                )
                asyncio.create_task(scheduler._ha_post(f"/api/services/esphome/{_fx_svc}", {}))
                try:
                    db.add_voice_event(
                        transcript=req.text.strip(),
                        speaker_name=sp_name,
                        speaker_role=sp_role,
                        speaker_score=sp_score,
                        rms_dbfs=rms,
                        wake_cutoff=scheduler.current_wake_cutoff,
                        route=f"{_pr_route}_fx",
                        brain_ms=int((time.monotonic() - t0) * 1000),
                        total_ms=int((time.monotonic() - t0) * 1000),
                    )
                except Exception:
                    pass
                return _resp(handled=True, speech="", silent_close=True, cont=False, route=f"{_pr_route}_fx")
            return _resp(handled=True, speech=_prod_res["speech"], cont=follow_up_active, route=_pr_route)

    # 5b. Proactive first-morning briefing (06:00-11:30, once per day on short morning greeting)
    now_dt = datetime.now()
    now_mins = now_dt.hour * 60 + now_dt.minute
    if (6 * 60) <= now_mins <= (11 * 60 + 30) and len(t_clean.split()) <= 4:
        today_str = now_dt.strftime("%Y-%m-%d")
        is_morning_greet = bool(
            re.fullmatch(
                r"(?:джарвис\s*,?\s*)?(?:доброе\s+утро|утро\s+доброе|с\s+добрым\s+утром|привет(?:\s+джарвис)?|здравствуй(?:\s+джарвис)?|как\s+дела(?:\s+у\s+тебя)?|я\s+проснул(?:ся|ась)|что\s+нового(?:\s+на\s+сегодня)?)",
                t_clean.replace("ё", "е"),
            )
        )
        if is_morning_greet and db.get_setting("last_morning_briefing_date", "") != today_str:
            db.set_setting("last_morning_briefing_date", today_str)
            who_greet = f", {sp_name}" if (sp_name and sp_role in ("owner", "family")) else ""
            return _resp(
                handled=True,
                speech=f"Доброе утро{who_greet}.",
                cont=False,
                morning_briefing=True,
            )

    # 6. Return context (User Profile + Speaker ID + Hybrid Semantic RAG + Cross-session recent turns)
    prof_rows = db.list_profile()
    prof_lines = [f"- {p['key_name']}: {p['value_text']}" for p in prof_rows] if prof_rows else []
    if sp_name and sp_role in ("owner", "family"):
        prof_lines.insert(0, f"- Текущий собеседник по голосу: {sp_name} ({sp_role})")
    elif sp_role == "guest" and existing_voices:
        prof_lines.insert(0, "- Текущий собеседник по голосу: Гость (не владелец)")
    cam_face = vision_bridge.get_confident_live_face()
    if cam_face:
        prof_lines.insert(0, f"- Камера сейчас видит в кадре: {cam_face}")
    try:
        kb_hits = db.search_knowledge(req.text, limit=2)
        for kh in kb_hits:
            if float(kh.get("score") or 0) >= 3.0:
                prof_lines.append(f"- Из личной базы знаний («{kh['title']}»): {kh['snippet']}")
    except Exception:
        pass
    prof_ctx = "\n".join(prof_lines)

    all_mems = db.list_memories()
    q_emb: list[float] | None = None
    is_trivial_hw = bool(
        re.match(
            r"^(?:джарвис[\s,]+)?(?:включи|выключи|отключи|поставь|открой|закрой|убавь|прибавь|погромче|потише|громкость|звук|установи\s+громкость|сделай\s+(?:по)?(?:громче|тише))\b",
            t_clean,
        )
        or re.search(
            r"\b(?:погод\w*|прогноз\w*|который\s+час|сколько\s+времен\w*|статус\s+сервер\w*|температур\w*\s+(?:сервер|на\s+улиц|дома|в\s+зале|в\s+спальн)|таймер\w*)\b",
            t_clean,
        )
        or (
            re.match(
                r"^(?:джарвис[\s,]+)?(?:привет|здравствуй|как\s+дела|что\s+нового|спасибо|молодец|добрый\s+(?:день|вечер)|расскажи\s+(?:интересн\w*\s+факт|факт|истори\w*|анекдот|шутк\w*|сказк\w*))\b",
                t_clean.replace("ё", "е"),
            )
            and not re.search(r"\b(?:вспомн\w*|помни\w*|запомн\w*|говорил|куда\s+я|где\s+я)\b", t_clean)
        )
    )
    needs_embed = bool(
        all_mems
        and not is_trivial_hw
        and (
            _MEM_RECALL_RE.search(t_clean)
            or (len(t_clean.split()) >= 5)
        )
    )
    if needs_embed:
        now_ec = time.time()
        ec_hit = _EMBED_CACHE.get(t_clean)
        if ec_hit and (now_ec - ec_hit[0]) < 600.0:
            q_emb = ec_hit[1]
        else:
            q_emb = await embed_text(t_clean, timeout_sec=0.28)
            if len(_EMBED_CACHE) >= 128:
                oldest_ec = min(_EMBED_CACHE, key=lambda k: _EMBED_CACHE[k][0])
                _EMBED_CACHE.pop(oldest_ec, None)
            _EMBED_CACHE[t_clean] = (now_ec, q_emb)
    relevant = db.search_memories(t_clean, limit=5, query_embedding=q_emb)
    mem_ctx = "\n".join(f"- {m['fact']}" for m in relevant) if relevant else ""

    # Build compact live state summary from jarvis_brain for LLM situational awareness
    br_bits: list[str] = []
    if scheduler.is_focus_active():
        f_rem = scheduler.focus_remaining_sec()
        br_bits.append(f"активен режим фокуса (осталось {format_duration_ru(f_rem)})")
    elif scheduler.is_dnd_active():
        br_bits.append("активен тихий режим (DND)")
    alarms = db.list_alarms(only_enabled=True)
    if alarms:
        br_bits.append("будильники: " + ", ".join(a["time_hhmm"] for a in alarms[:3]))
    rems = db.list_reminders(only_pending=True)
    if rems:
        r0 = rems[0]
        br_bits.append(f"ближайшее напоминание в {datetime.fromtimestamp(r0['trigger_at']).strftime('%H:%M')}: {r0['text']}")
    sched_acts = db.list_scheduled_actions(only_pending=True)
    if sched_acts:
        br_bits.append(
            "отложенные команды: "
            + ", ".join(
                f"{a['command_text']} в {datetime.fromtimestamp(a['trigger_at']).strftime('%H:%M')}"
                for a in sched_acts[:3]
            )
        )
    st_timer = db.get_active_sleep_timer()
    if st_timer:
        s_rem = max(0, int(st_timer["trigger_at"] - time.time()))
        br_bits.append(f"таймер сна выключит музыку через {format_duration_ru(s_rem)}")
    act_skills = db.list_skills(only_enabled=True)
    if act_skills:
        br_bits.append(
            "самописные навыки: " + ", ".join(f"{s['slug']} ({s['title']})" for s in act_skills[:8])
        )
    # Unified Telegram -> Speaker photo context (if sent within last 2 hours)
    try:
        raw_ph = db.get_setting("last_tg_photo_context", "")
        if raw_ph:
            ph = json.loads(raw_ph)
            if isinstance(ph, dict) and (time.time() - float(ph.get("ts") or 0)) <= 7200:
                cap_s = f" (подпись: {ph['caption']})" if ph.get("caption") else ""
                br_bits.append(f"недавнее фото в Telegram{cap_s}: {ph.get('summary', '')}")
    except Exception:
        pass
    try:
        br_bits.append(vision_bridge.build_brain_hint())
        raw_cam = db.get_setting(LAST_VISION_CTX_KEY, "")
        if raw_cam:
            cv = json.loads(raw_cam)
            if isinstance(cv, dict) and (time.time() - float(cv.get("ts") or 0)) <= 900:
                br_bits.append(f"недавний взгляд через камеру: {cv.get('summary', '')}")
    except Exception:
        pass

    # Piggyback proactivity on first owner dialogue after >= 3h silence
    is_owner_turn = (not existing_voices) or (sp_role in ("owner", "family"))
    if is_owner_turn and not req.is_follow_up:
        now_ts_chk = time.time()
        try:
            prev_owner_ts = float(db.get_setting("last_owner_voice_ts", "0") or 0)
        except ValueError:
            prev_owner_ts = 0.0
        if prev_owner_ts > 0 and (now_ts_chk - prev_owner_ts) >= 3 * 3600 and not night_active and not scheduler.is_dnd_active():
            hrs_away = round((now_ts_chk - prev_owner_ts) / 3600)
            def_notes = db.list_deferred_notifications(only_undelivered=True) if hasattr(db, "list_deferred_notifications") else []
            extra_p = []
            if unread_notes:
                extra_p.append(f"непрочитанных заметок: {unread_notes}")
            if def_notes:
                extra_p.append(f"отложенных уведомлений: {len(def_notes)}")
            tail = ("; " + ", ".join(extra_p)) if extra_p else ""
            br_bits.append(
                f"владелец обратился впервые за ~{hrs_away} ч{tail} — по желанию в конце ответа коротко и естественно добавь 1 полезную фразу о возвращении или заметках"
            )
        if (now_ts_chk - prev_owner_ts) >= 60.0:
            db.set_setting("last_owner_voice_ts", str(int(now_ts_chk)))

    # 7. Semantic end-of-turn guard (Smart Turn v3.2): if user paused mid-sentence before finishing
    _turn_complete, _turn_prob = await tracker.get_recent_turn_status(max_age_sec=15.0)
    if (
        _turn_prob is not None
        and _turn_prob < 0.25
        and not cinema_active
        and follow_up_active
        and not t_clean.endswith("?")
        and (
            re.search(
                r"(?:\.\.\.|…|,|\b(?:и|а|но|или|что|чтобы|если|когда|про|о|об|в|на|для|как|почему|зачем|может|хочу|скажи|расскажи|напомни|включи|поставь))$",
                req.text.strip().lower(),
            )
        )
    ):
        _LOGGER.info("Smart Turn incomplete pause (prob=%.3f): %s", _turn_prob, req.text)
        return _resp(
            handled=True,
            speech=random.choice(["Договаривайте, слушаю.", "Слушаю дальше."]),
            cont=True,
            route="smart_turn_incomplete",
        )

    _user_asks_repeat = bool(re.search(r"\b(?:повтори|ещ[её]\s+про|подробнее\s+про|снова\s+про|опять\s+про|напомни\s+про|продолжи\s+про)\b", t_clean))
    if prod_ha.enabled:
        try:
            _ph_sum = await prod_ha.build_prompt_summary()
            if _ph_sum:
                br_bits.append(_ph_sum)
        except Exception:
            pass
    if not _user_asks_repeat:
        _cov_rows = db.list_covered_topics(limit=35)
        if _cov_rows:
            _cov_str = "; ".join(str(r.get("topic") or "")[:65] for r in _cov_rows if r.get("topic"))
            if _cov_str:
                br_bits.append(f"уже рассказанные темы (НЕ повторяй их, пока пользователь сам не попросит): {_cov_str}")
    br_ctx = "; ".join(br_bits)

    recent = db.get_recent_turns(max_age_sec=7200.0, limit=8)
    return _resp(
        handled=False,
        cont=follow_up_active,
        mem_ctx=mem_ctx,
        prof_ctx=prof_ctx,
        br_ctx=br_ctx,
        rec_turns=recent,
    )


# --- Assistant Extensions REST API (shopping, expenses, knowledge RAG, watchers, integrations, DevOps) ---
@app.get("/api/ui/shopping")
async def ui_list_shopping(include_done: bool = False) -> dict:
    return {"items": db.list_shopping_items(include_done=include_done)}


@app.post("/api/ui/shopping")
async def ui_add_shopping(payload: dict) -> dict:
    item = str(payload.get("item") or payload.get("item_text") or "").strip()
    if not item:
        return {"ok": False, "error": "empty_item"}
    return {"ok": True, "item": db.add_shopping_item(item)}


@app.post("/api/ui/shopping/{item_id}/done")
async def ui_done_shopping(item_id: int) -> dict:
    return {"ok": db.mark_shopping_done(item_id=item_id) > 0}


@app.delete("/api/ui/shopping/{item_id}")
async def ui_del_shopping(item_id: int) -> dict:
    return {"ok": db.delete_shopping_item(item_id)}


@app.get("/api/ui/expenses")
async def ui_list_expenses(days: int = 30) -> dict:
    return {
        "items": db.list_expenses(days=days),
        "summary_7d": db.summarize_expenses(days=7),
        "summary_30d": db.summarize_expenses(days=30),
    }


@app.post("/api/ui/expenses")
async def ui_add_expense(payload: dict) -> dict:
    try:
        amount = float(payload.get("amount") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_amount"}
    if amount <= 0:
        return {"ok": False, "error": "bad_amount"}
    rec = db.add_expense(
        amount=amount,
        category=str(payload.get("category") or "общее"),
        note=str(payload.get("note") or ""),
        currency=str(payload.get("currency") or "RUB"),
    )
    return {"ok": True, "item": rec}


@app.delete("/api/ui/expenses/{expense_id}")
async def ui_del_expense(expense_id: int) -> dict:
    return {"ok": db.delete_expense(expense_id)}


@app.get("/api/ui/knowledge")
async def ui_list_knowledge(q: str = "") -> dict:
    if q.strip():
        return {"items": db.search_knowledge(q.strip(), limit=10)}
    return {"items": db.list_knowledge_docs()}


@app.post("/api/ui/knowledge")
async def ui_upsert_knowledge(payload: dict) -> dict:
    title = str(payload.get("title") or "").strip()
    content = str(payload.get("content") or "").strip()
    if not title or not content:
        return {"ok": False, "error": "title_and_content_required"}
    doc = db.upsert_knowledge_doc(
        title=title,
        content=content,
        source=str(payload.get("source") or "manual"),
        tags=str(payload.get("tags") or ""),
    )
    return {"ok": True, "item": doc}


@app.post("/api/ui/knowledge/sync")
async def ui_sync_knowledge() -> dict:
    cnt = await asyncio.to_thread(sync_knowledge_dir, db)
    return {"ok": True, "indexed": cnt}


@app.delete("/api/ui/knowledge/{doc_id}")
async def ui_del_knowledge(doc_id: int) -> dict:
    return {"ok": db.delete_knowledge_doc(doc_id)}


@app.get("/api/ui/watchers")
async def ui_list_watchers() -> dict:
    return {"items": db.list_watchers(only_enabled=False)}


@app.post("/api/ui/watchers")
async def ui_add_watcher(payload: dict) -> dict:
    target = str(payload.get("target") or "").strip()
    if not target:
        return {"ok": False, "error": "target_required"}
    try:
        thr = float(payload.get("threshold") or 0)
    except (TypeError, ValueError):
        thr = 0.0
    w = db.add_watcher(
        kind=str(payload.get("kind") or "url"),
        target=target,
        label=str(payload.get("label") or target),
        threshold=thr,
    )
    return {"ok": True, "item": w}


@app.post("/api/ui/watchers/{watcher_id}/toggle")
async def ui_toggle_watcher(watcher_id: int, payload: dict) -> dict:
    enabled = bool(payload.get("enabled", True))
    return {"ok": db.toggle_watcher(watcher_id, enabled)}


@app.post("/api/ui/watchers/run")
async def ui_run_watchers() -> dict:
    fired = await run_watchers_tick(
        db,
        scheduler,
        tg_send_fn=lambda msg: scheduler.send_telegram_alert(msg),
    )
    return {"ok": True, "fired": fired}


@app.delete("/api/ui/watchers/{watcher_id}")
async def ui_del_watcher(watcher_id: int) -> dict:
    return {"ok": db.delete_watcher(watcher_id)}


@app.get("/api/ui/integrations")
async def ui_list_integrations() -> dict:
    return {"items": db.list_integrations()}


@app.post("/api/ui/integrations")
async def ui_upsert_integration(payload: dict) -> dict:
    name = str(payload.get("name") or "").strip()
    url = str(payload.get("url") or "").strip()
    if not name or not url:
        return {"ok": False, "error": "name_and_url_required"}
    cfg = payload.get("config") if isinstance(payload.get("config"), dict) else {}
    rec = db.upsert_integration(
        name=name,
        kind=str(payload.get("kind") or "webhook"),
        url=url,
        config=cfg,
        enabled=bool(payload.get("enabled", True)),
    )
    return {"ok": True, "item": rec}


@app.delete("/api/ui/integrations/{integration_id}")
async def ui_del_integration(integration_id: int) -> dict:
    return {"ok": db.delete_integration(integration_id)}


@app.get("/api/ui/devops/docker")
async def ui_devops_docker() -> dict:
    return await get_local_docker_summary()


# --- Production Home Assistant Integration Endpoints (for custom_components/jarvis_brain) ---
class ProdHaConversePayload(BaseModel):
    text: str
    conversation_id: str | None = None
    device_id: str | None = None
    language: str = "ru"


@app.get("/api/ha_prod/status")
async def api_ha_prod_status() -> dict:
    if not prod_ha.enabled:
        return {"ok": False, "enabled": False}
    states = await prod_ha.get_states()
    lights_on = [
        x["entity_id"] for x in states
        if str(x.get("entity_id", "")).startswith("light.") and x.get("state") == "on"
    ]
    return {
        "ok": bool(states),
        "enabled": True,
        "url": prod_ha.url,
        "total_entities": len(states),
        "lights_on": lights_on,
    }


@app.get("/api/ha_prod/entities")
async def api_ha_prod_entities(domain: str = "") -> dict:
    if not prod_ha.enabled:
        return {"ok": False, "entities": []}
    states = await prod_ha.get_states()
    dom = domain.strip().lower()
    items = []
    for s in states:
        eid = str(s.get("entity_id") or "")
        if dom and not eid.startswith(f"{dom}."):
            continue
        items.append({
            "entity_id": eid,
            "state": s.get("state"),
            "friendly_name": (s.get("attributes") or {}).get("friendly_name", eid),
            "area": prod_ha._entity_area.get(eid, ""),
        })
    return {"ok": True, "count": len(items), "entities": items}


@app.post("/api/ha_prod/service")
async def api_ha_prod_service(req: HaServicePayload) -> dict:
    if not prod_ha.enabled:
        return {"ok": False, "error": "HA_PROD_URL not configured"}
    dom = req.domain.strip().lower()
    svc = req.service.strip().lower()
    if dom not in _SAFE_HA_DOMAINS or not re.fullmatch(r"[a-z0-9_]+", svc):
        return {"ok": False, "error": f"domain or service not allowed: {dom}.{svc}"}
    if req.is_test:
        return {"ok": True, "dry_run": True, "domain": dom, "service": svc, "data": req.data}
    ok = await prod_ha.call_service(dom, svc, req.data or {})
    return {"ok": ok, "domain": dom, "service": svc}


@app.post("/api/ha_prod/converse")
async def api_ha_prod_converse(req: ProdHaConversePayload) -> dict:
    raw = (req.text or "").strip()
    if not raw:
        return {"speech": "Я слушаю, сэр.", "continue_conversation": False}
    pr = await process_query(
        ProcessRequest(
            text=raw,
            raw_text=raw,
            conversation_id=req.conversation_id or "ha_prod_assist",
            device_id=req.device_id,
            source="ha_prod_assist",
        )
    )
    if pr.handled and (pr.speech or "").strip():
        return {"speech": pr.speech, "continue_conversation": pr.continue_conversation}
    # Fallback to 3-tier LLM with Jarvis persona, memory & live prod HA state
    ctx_parts = []
    if pr.profile_context:
        ctx_parts.append(pr.profile_context)
    if pr.memory_context:
        ctx_parts.append("Память:\n" + pr.memory_context)
    if pr.brain_context:
        ctx_parts.append("Текущее состояние: " + pr.brain_context)
    sys_prompt = (
        "Ты — Джарвис, умный голосовой ассистент дома (обращение на «вы» или «сэр», коротко, по-русски, без markdown и эмодзи, 1–3 предложения). "
        "Отвечай естественно и по делу.\n"
        + ("\n".join(ctx_parts) + "\n" if ctx_parts else "")
        + f"\nВопрос пользователя: {raw}"
    )
    reply = await llm_generate_text(sys_prompt, max_tokens=260, temperature=0.5, timeout_sec=12.0)
    if reply:
        reply = re.sub(r"\*\*|__|`|#", "", reply).strip()
        return {"speech": reply, "continue_conversation": pr.continue_conversation}
    return {"speech": "Не понял запрос, уточните, пожалуйста.", "continue_conversation": False}
