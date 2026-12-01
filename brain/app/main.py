"""FastAPI service for jarvis-brain (alarms, reminders, sleep, habits, notes, night/cinema, butler)."""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import hashlib
import hmac
import logging
import os
import random
import re
import shutil
import time

import aiohttp
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .db import JarvisDB
from .memory_ai import backfill_missing_embeddings, embed_text, enrich_manual_memory, extract_and_store_memory
from .ui_page import DASHBOARD_HTML
from .web_api import (
    GEMINI_PROXY,
    detect_telegram_chat_id,
    fetch_home_snapshot,
    fetch_proxmox_host_info,
    find_firmware_binary,
    get_effective_secret,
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
from .features_ext import (
    broadcast_tts_text,
    control_media_player,
    convert_and_broadcast_audio,
    create_voice_routine,
    get_intercom_clip,
    get_now_playing,
)
from .server_inspector import inspect_remote_server, parse_server_intent
from .skills_engine import create_skill_from_prompt, delete_skill_file, match_and_execute_skill
from .speaker_id import SpeakerIdentifier
from .tg_gateway import JarvisTelegramGateway
from .wyoming_tee import AudioStatsTracker, start_wyoming_tee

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
tracker = AudioStatsTracker(db=db, speaker_id=speaker_id)
scheduler = JarvisScheduler(db)
tg_gateway = JarvisTelegramGateway(scheduler)
_tee_server = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _tee_server
    speaker_id.start_background_warmup()
    scheduler.start()
    tg_gateway.start()
    asyncio.create_task(backfill_missing_embeddings(db))
    try:
        _tee_server = await start_wyoming_tee(
            WYOMING_LISTEN_PORT, WYOMING_UPSTREAM_HOST, WYOMING_UPSTREAM_PORT, tracker
        )
    except Exception as e:
        _LOGGER.warning("Wyoming tee failed to start: %s", e)
    yield
    await tg_gateway.stop()
    await scheduler.stop()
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
    r"^(?:стоп(?:\s+стоп)?|стопэ|сто|отмена|отменить|спасибо|благодарю|вс[её]|хватит|отбой|пока|"
    r"молчи|замолчи|помолчи|тихо|хорошо|ок|ладно|понятно|нет\s+спасибо|ничего(?:\s+не\s+надо)?|забудь|"
    r"(?:спасибо|вс[её])[\s,]+(?:стоп|хватит|вс[её]|отбой|спасибо)|(?:стоп|хватит|вс[её])[\s,]+спасибо)[!?.]*$"
)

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
    if not re.search(r"\b(будильник\w*|разбуди)\b", text_low):
        return None

    # 1. List alarms
    if re.search(r"\b(какие|список|покажи|проверь|есть\s+ли|во\s+сколько)\b", text_low):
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
    if re.search(r"\b(отмен\w*|удал\w*|выключ\w*|убер\w*|сброс\w*|отключ\w*)\b", text_low):
        if scheduler.dismiss_alarm():
            return random.choice(["Отключил будильник.", "Будильник выключен."])
        hhmm = extract_hhmm(text_low)
        target_t = f"{hhmm[0]:02d}:{hhmm[1]:02d}" if hhmm else None
        cnt = db.delete_alarms(target_t)
        if cnt == 0:
            return "Подходящих будильников не нашёл."
        return (f"Убрал будильник на {target_t}." if target_t else f"Удалил будильники, всего {cnt}.")

    # 3. Create alarm (including optional music/radio wake-up)
    spec = parse_alarm_spec(text_low)
    if not spec:
        return "На какое время поставить будильник?"
    mq = spec.get("media_query") or ""
    mt = spec.get("media_type") or ""
    db.add_alarm(spec["time_hhmm"], spec["weekdays"], spec["label"], sat, mp, media_query=mq, media_type=mt)
    wd_str = format_weekdays_ru(spec["weekdays"])
    lbl_str = f" с пометкой «{spec['label']}»" if spec["label"] else ""
    if mq:
        kind = "радио " if mt == "radio" else ""
        return random.choice([
            f"Поставил музыкальный будильник на {spec['time_hhmm']}, {wd_str} — плавно включу {kind}«{mq}».",
            f"Готово, разбужу в {spec['time_hhmm']}, {wd_str} под {kind}«{mq}».",
        ])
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
    if re.search(r"\b(забудь|удали\s+из\s+памяти|очисти\s+память)\b", text_low):
        if re.search(r"\b(вс[её]|память)\b", text_low) and "про" not in text_low:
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
    if re.search(r"\b(что\s+(?:я\s+)?пропустил|пропущенн\w*\s+уведомлен\w*|ночн\w*\s+уведомлен\w*|что\s+приходило\s+ночью)\b", text_low):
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
        return (("Режим фокуса завершил, уведомления снова активны." if was else "Режим фокуса и так не запущен."), False)

    dur = parse_duration_seconds(text_low)
    if not dur:
        dur = 25 * 60  # Classic Pomodoro 25 min default

    wants_rain = bool(re.search(r"\b(дожд\w*|шум\w*)\b", text_low))
    m_lbl = re.search(r"(?:для|на\s+тему|под)\s+([а-яёa-z0-9\s]{2,30})$", text_low)
    label = m_lbl.group(1).strip(" .!?") if m_lbl and "дожд" not in m_lbl.group(1) else ""

    db.set_setting("focus_until_ts", str(time.time() + dur))
    db.set_setting("focus_label", label)
    db.set_setting("focus_sat", sat)
    db.set_setting("focus_mp", mp)

    lbl_s = f" («{label}»)" if label else ""
    rain_s = " и включаю тихий дождь" if wants_rain else ""
    return (
        f"Включил режим фокуса{lbl_s} на {format_duration_ru(dur)} — лишние уведомления отложу{rain_s}. Продуктивной работы!",
        wants_rain,
    )


def _handle_cinema_mode(text_low: str) -> tuple[str, str] | None:
    if not re.search(r"\b(режим\w*\s+кино|кинорежим\w*|мы\s+смотрим\s+(?:фильм|кино)|смотрим\s+(?:фильм|кино))\b", text_low):
        return None
    if re.search(r"\b(выключ\w*|отключ\w*|отмен\w*|закончили)\b", text_low):
        db.set_setting("cinema_mode", "0")
        return ("Режим кино отключил. Если что — я на связи.", "off")
    db.set_setting("cinema_mode", "1")
    return ("Включаю режим кино. Приглушаю свет и не буду отвлекать уведомлениями.", "on")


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


async def _handle_skills_voice(text: str, text_low: str) -> str | None:
    # 1. Create a new self-coded Python skill
    if re.match(
        r"^(?:пожалуйста\s+|джарвис\s+)?(?:(?:напиши|создай|добавь|сделай|сгенерируй)\s+(?:себе\s+|новый\s+)*(?:навык|скилл)|научись)\b",
        text_low,
    ):
        async def _tg_cb(msg: str) -> None:
            await scheduler.send_telegram(msg)

        _, reply, _ = await create_skill_from_prompt(text, db, notify_telegram=_tg_cb)
        return reply

    # 2. List skills
    if re.search(r"\b(какие|список|покажи|перечисли)\s+(?:у\s+тебя\s+|тво[их]+\s+|есть\s+)*(?:навык\w*|скилл\w*)\b", text_low):
        skills = db.list_skills()
        if not skills:
            return "Самописных навыков пока нет. Можете сказать: напиши себе навык — и я добавлю новый."
        names = [f"{s['title']}{' (выкл)' if not s['enabled'] else ''}" for s in skills[:6]]
        return f"Мои навыки: {', '.join(names)}."

    # 3. Rollback / Delete / Toggle skills
    if re.search(r"\b(откати|удали|убери|отключи|выключи|включи)\b", text_low) and re.search(r"\b(навык\w*|скилл\w*)\b", text_low):
        skills = db.list_skills()
        if not skills:
            return "У меня пока нет ни одного самописного навыка."
        is_rollback_last = bool(re.search(r"\b(последн\w*|откати)\b", text_low))
        target_sk = None
        if is_rollback_last:
            target_sk = skills[0]
        else:
            kw = re.sub(
                r"\b(пожалуйста|джарвис|откати|удали|убери|отключи|выключи|включи|навык\w*|скилл\w*|свой|мой)\b",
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
            "base_cutoff": int(float(db.get_setting("wake_base_cutoff", "78") or 78)),
            "music_cutoff": int(float(db.get_setting("wake_music_cutoff", "68") or 68)),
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
        "alarms": db.list_alarms(only_enabled=True),
        "all_alarms": db.list_alarms(only_enabled=False),
        "reminders": rems,
        "scheduled_actions": acts,
        "deferred_notifications": db.list_deferred_notifications(only_undelivered=True),
        "recent_turns": db.get_recent_turns(max_age_sec=86400, limit=25),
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


class IntercomSpeakPayload(BaseModel):
    text: str


class GuardConfigPayload(BaseModel):
    enabled: bool | None = None
    threshold_db: float | None = None


class RoutineCreatePayload(BaseModel):
    text: str = ""
    title: str = ""
    trigger_type: str = "cron"
    trigger_json: str = "{}"
    action_text: str = ""


@app.get("/api/media/now_playing")
async def api_media_now_playing() -> dict:
    return {"ok": True, "media": await get_now_playing(scheduler)}


@app.post("/api/media/control")
async def api_media_control(req: MediaControlPayload) -> dict:
    res = await control_media_player(req.action, scheduler, db, req.volume_pct)
    res["media"] = await get_now_playing(scheduler)
    res["liked_tracks"] = db.list_liked_tracks(limit=20)
    return res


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
        return {"ok": False, "error": "Не удалось распознать условие или расписание. Пример: «Каждый будний день в 08:30 включи радио»"}
    if not req.action_text.strip():
        return {"ok": False, "error": "Укажите действие"}
    rt = db.add_routine(req.title or req.action_text, req.trigger_type, req.trigger_json, req.action_text)
    return {"ok": True, "routine": rt, "routines": db.list_routines()}


@app.post("/api/routines/{rid}/toggle")
def api_toggle_routine(rid: int) -> dict:
    rt = db.toggle_routine(rid)
    return {"ok": rt is not None, "routine": rt, "routines": db.list_routines()}


@app.delete("/api/routines/{rid}")
def api_delete_routine(rid: int) -> dict:
    return {"ok": db.delete_routine(rid), "routines": db.list_routines()}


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


def _build_analytics_payload() -> dict:
    age_sec = round(time.time() - tracker.last_updated, 1) if tracker.last_updated else None
    try:
        thr = float(db.get_setting("speaker_match_threshold", "0.56") or 0.56)
    except ValueError:
        thr = 0.56
    return {
        "ok": True,
        "events": db.list_voice_events(limit=50),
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
            "base_cutoff": int(float(db.get_setting("wake_base_cutoff", "78") or 78)),
            "music_cutoff": int(float(db.get_setting("wake_music_cutoff", "68") or 68)),
        },
    }


@app.get("/api/analytics")
def api_get_analytics(request: Request) -> dict:
    if not _is_pin_authenticated(request):
        return JSONResponse({"ok": False, "error": "Требуется авторизация"}, status_code=401)
    return _build_analytics_payload()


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
        db.set_setting("wake_base_cutoff", str(max(50, min(95, int(req.base_cutoff)))))
    if req.music_cutoff is not None:
        db.set_setting("wake_music_cutoff", str(max(50, min(90, int(req.music_cutoff)))))
    scheduler._last_adaptive_cutoff = None
    return _build_analytics_payload()


@app.post("/internal/turn_telemetry")
def internal_turn_telemetry(req: TurnTelemetryPayload) -> dict:
    db.update_latest_voice_event(req.transcript, req.route, req.llm_ms, req.total_ms)
    return {"ok": True}


@app.post("/internal/gemini")
async def internal_gemini_proxy(request: Request) -> Response:
    """Forward Gemini generateContent requests from ha-agent using Web UI key and proxy."""
    api_key = get_effective_secret(db, "llm_api_key")
    if not api_key:
        return JSONResponse({"error": "llm_api_key_not_configured"}, status_code=503)
    model = (db.get_setting("llm_model", "") or "gemini-flash-lite-latest").strip()
    proxy_mode = (db.get_setting("proxy_mode", "direct") or "direct").strip()
    proxy_url = ((db.get_setting("proxy_url", "") or GEMINI_PROXY or "").strip() or None) if proxy_mode != "direct" else None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    raw_body = await request.body()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10.0)) as session:
            async with session.post(
                url,
                data=raw_body,
                proxy=proxy_url,
                headers={"Content-Type": "application/json", "Connection": "close"},
            ) as resp:
                txt = await resp.text()
                return Response(content=txt, status_code=resp.status, media_type="application/json")
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=502)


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
        if req.cinema_mode:
            db.set_setting("dnd_off_override", "0")

    await scheduler.sync_quiet_wake(scheduler.is_night_active())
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
    hhmm = req.time_hhmm.strip()
    if not re.match(r"^\d{1,2}:\d{2}$", hhmm):
        return {"ok": False, "error": "Формат времени ЧЧ:ММ"}
    h, m = [int(x) for x in hhmm.split(":")]
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return {"ok": False, "error": "Некорректное время"}
    norm = f"{h:02d}:{m:02d}"
    aid = db.add_alarm(
        norm,
        req.weekdays.strip(),
        req.label.strip() or "Будильник",
        scheduler.get_default_satellite(),
        scheduler.get_default_media_player(),
    )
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
    mins = max(1, min(10080, int(req.minutes)))
    trig = time.time() + mins * 60
    rid = db.add_reminder(
        trig,
        req.text.strip(),
        scheduler.get_default_satellite(),
        scheduler.get_default_media_player(),
    )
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
    async def _tg_cb(msg: str) -> None:
        await scheduler.send_telegram(msg)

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


@app.post("/ui/pronunciations")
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
    asyncio.create_task(extract_and_store_memory(req.user_text, req.assistant_text, db))
    return {"queued": True}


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


@app.post("/telegram/send")
@app.post("/api/telegram/send")
async def send_telegram_api(req: TelegramSendRequest) -> dict:
    ok, reason = await scheduler.send_telegram(req.text)
    return {"sent": ok, "reason": reason}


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
    updated = save_public_settings(db, payload if isinstance(payload, dict) else {})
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


@app.post("/process", response_model=ProcessResponse)
async def process_query(req: ProcessRequest) -> ProcessResponse:
    t0 = time.monotonic()
    sat = req.satellite_entity or scheduler.get_default_satellite()
    mp = req.media_player_entity or scheduler.get_default_media_player()
    t_clean = req.text.lower().strip(" .!?")
    is_whisper, rms = _detect_whisper(t_clean, req.whisper_mode_enabled)
    sp_name, sp_role, sp_score = await tracker.get_recent_speaker(max_age_sec=15.0)
    night_active = scheduler.is_night_active()
    cinema_active = scheduler.is_cinema_active()
    unread_notes = len(db.list_notes(only_unread=True))

    # Effective Follow-Up state (auto-paused when TV is on or cinema mode active)
    follow_up_active = bool(req.follow_up_enabled and not req.tv_on and not cinema_active)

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
    if scheduler.is_alarm_ringing and STOP_FOLLOWUP_RE.match(t_clean):
        scheduler.dismiss_alarm()
        hr = datetime.now().hour
        is_morning = 5 <= hr < 12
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

    # 2. Immediate silent close on stop/cancel phrases (both follow-up and fresh triggers)
    _is_explicit_stop = bool(re.fullmatch(
        r"(?:стоп(?:\s+стоп)?|стопэ|сто|отмена|отменить|хватит|отбой|молчи|замолчи|помолчи|тихо)",
        t_clean,
    ))
    if _is_explicit_stop and not req.has_active_media:
        return _resp(handled=True, speech="", silent_close=True, cont=False)

    # 2b. Speaker ID commands & Guest security gate
    existing_voices = db.list_voice_profiles(include_embedding=False)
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
        if re.search(r"\b(сервер\w*|хост\w*|ssh|логин|пароль|(?:выключ|отключ|сним)\w*\s+охран\w*|удал\w*\s+(?:правил|рутин|навык|память))\b", t_clean):
            return _resp(handled=True, speech="Извините, эта команда доступна только владельцу.", route="guest_blocked", cont=False)

    if req.is_follow_up:
        if STOP_FOLLOWUP_RE.match(t_clean) and not req.has_active_media:
            return _resp(handled=True, speech="", silent_close=True, cont=False)
        if NOISE_FILLER_RE.match(t_clean) or (len(t_clean) <= 2):
            return _resp(handled=True, speech="", silent_close=True, cont=False)

    # 2b. Sleep Timer, Night Mode, Cinema Mode
    sleep_resp = _handle_sleep_timer(t_clean, mp, req.current_volume)
    if sleep_resp is not None:
        return _resp(handled=True, speech=sleep_resp, cont=follow_up_active)

    night_resp = await _handle_night_mode(t_clean)
    if night_resp is not None:
        return _resp(handled=True, speech=night_resp, cont=follow_up_active)

    cinema_res = _handle_cinema_mode(t_clean)
    if cinema_res is not None:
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
        return _resp(handled=True, speech="Сейчас музыка не играет.", cont=follow_up_active)
    if re.search(r"\b(лайкни|поставь\s+лайк|нравится\s+этот\s+трек|запомни\s+(?:эту\s+песн\w*|этот\s+трек))\b", t_clean):
        dj = await control_media_player("like", scheduler, db)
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

    # 4f. Voice Routines ("каждый день в 08:30 ...", "когда выключаю ТВ ...")
    rt_res = await create_voice_routine(req.raw_text or req.text, db, scheduler)
    if rt_res is not None:
        return _resp(handled=True, speech=rt_res["speech"], cont=follow_up_active)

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

    # 6. Return context (User Profile + Speaker ID + Hybrid Semantic RAG + Cross-session recent turns)
    prof_rows = db.list_profile()
    prof_lines = [f"- {p['key_name']}: {p['value_text']}" for p in prof_rows] if prof_rows else []
    if sp_name and sp_role in ("owner", "family"):
        prof_lines.insert(0, f"- Текущий собеседник по голосу: {sp_name} ({sp_role})")
    elif sp_role == "guest" and existing_voices:
        prof_lines.insert(0, "- Текущий собеседник по голосу: Гость (не владелец)")
    prof_ctx = "\n".join(prof_lines)

    all_mems = db.list_memories()
    q_emb: list[float] | None = None
    is_trivial_hw = bool(
        re.match(r"^(?:включи|выключи|отключи|поставь|убавь|прибавь)\s+(?:свет|подсветк|ночник|таймер|громкость)", t_clean)
    )
    if all_mems and len(t_clean.split()) >= 2 and not is_trivial_hw:
        q_emb = await embed_text(t_clean, timeout_sec=0.65)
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
