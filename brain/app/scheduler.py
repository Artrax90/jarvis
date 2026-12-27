"""Background scheduler for alarms, reminders, sleep timers, night mode, and home butler."""

import asyncio
from datetime import datetime, timedelta
import json
import logging
import os
import re
import time

from urllib.parse import urlparse

import aiohttp

from .db import JarvisDB
from .memory_ai import consolidate_memories
from .yt_music import yt_music

_LOGGER = logging.getLogger("jarvis_brain.scheduler")


def next_morning_ts(now: datetime | None = None, hour: int = 7, minute: int = 30) -> float:
    """Return unix timestamp for the next morning cutoff (default 07:30)."""
    now = now or datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target.timestamp()

HA_URL = os.environ.get("HA_URL", "http://192.168.1.144").rstrip("/")
HA_TOKEN = os.environ.get("HA_TOKEN", "")
HA_AGENT_ID = os.environ.get("HA_AGENT_ID", "conversation.dzharvis")
DEFAULT_SATELLITE = os.environ.get("DEFAULT_SATELLITE", "assist_satellite.dzharvis_kolonka_test_assist_satellite")
DEFAULT_MEDIA_PLAYER = os.environ.get("DEFAULT_MEDIA_PLAYER", "media_player.dzharvis_kolonka_test_kolonka")
QUIET_WAKE_SWITCH = os.environ.get("QUIET_WAKE_SWITCH", "switch.dzharvis_kolonka_test_tikhii_otklik")
BUTLER_AC_ENTITY = os.environ.get("BUTLER_AC_ENTITY", "switch.konditsioner")
WLED_URL = os.environ.get("WLED_URL", "http://192.168.1.150").rstrip("/")
ESP32_IP = os.environ.get("ESP32_IP", "192.168.1.117").strip()
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()


class JarvisScheduler:
    def __init__(self, db: JarvisDB) -> None:
        self.db = db
        self._stop_event = asyncio.Event()
        self._alarm_dismissed = asyncio.Event()
        self.is_alarm_ringing = False
        self._alarm_media_entity: str | None = None
        self._alarm_speaker_entity: str | None = None
        self._esp_alarm_svc: str = ""
        self._task: asyncio.Task | None = None
        self._ring_task: asyncio.Task | None = None
        self._last_quiet_state: bool | None = None
        self._last_sleep_fade_vol: float | None = None
        self._last_butler_ts: float = 0.0
        self._last_svc_check_ts: float = 0.0
        self._svc_fail_counts: dict[str, int] = {}
        self._svc_down_alerted: set[str] = set()
        self.svc_status: dict[str, bool] = {}
        self._open_since: dict[str, float] = {}
        self._power_active: set[str] = set()
        self._power_idle_since: dict[str, float] = {}
        self._last_alert_ts: dict[str, float] = {}
        self._last_entity_states: dict[str, str] = {}
        self._noise_hits: int = 0
        self._vacuum_busy: bool = False
        self._last_noise_sample_ts: float = 0.0
        self._last_adaptive_ts: float = 0.0
        self._last_adaptive_cutoff: int | None = None
        self._music_stopped_since: float = 0.0
        self._wake_number_eid: str = "number.dzharvis_kolonka_test_porog_dzharvisa"
        self._mass_mp_eid: str = ""
        self.current_wake_cutoff: int = 92
        self.is_music_playing: bool = False
        self.latest_noise_db: float | None = None
        self._last_tts_mood: tuple[bool, bool] | None = None
        self._prerendered_rem_ids: set[int] = set()
        self._last_prerender_ts: float = 0.0

    def is_night_active(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        if self.db.get_setting("night_mode_manual", "0") == "1":
            until_raw = self.db.get_setting("night_mode_manual_until_ts", "0") or "0"
            try:
                until_ts = float(until_raw)
            except ValueError:
                until_ts = 0.0
            if until_ts > 0 and time.time() >= until_ts:
                self.db.set_setting("night_mode_manual", "0")
                self.db.set_setting("night_mode_manual_until_ts", "0")
            else:
                return True
        if self.db.get_setting("night_mode_auto", "1") == "1":
            return now.hour >= 23 or now.hour < 7
        return False

    def is_focus_active(self) -> bool:
        return self.focus_remaining_sec() > 0

    def focus_remaining_sec(self) -> int:
        raw = self.db.get_setting("focus_until_ts", "0") or "0"
        try:
            until_ts = float(raw)
        except ValueError:
            return 0
        rem = int(until_ts - time.time())
        return rem if rem > 0 else 0

    def is_dnd_active(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        if self.db.get_setting("dnd_manual", "0") == "1":
            return True
        if self.is_focus_active():
            return True
        until_raw = self.db.get_setting("dnd_until_ts", "0") or "0"
        try:
            until_ts = float(until_raw)
        except ValueError:
            until_ts = 0.0
        if until_ts > time.time():
            return True
        if until_ts > 0:
            self.db.set_setting("dnd_until_ts", "0")
        if self.db.get_setting("dnd_off_override", "0") == "1":
            return False
        return self.is_night_active(now) or self.is_cinema_active()

    def is_cinema_active(self) -> bool:
        if self.db.get_setting("cinema_mode", "0") != "1":
            return False
        raw_until = self.db.get_setting("cinema_mode_until_ts", "0")
        try:
            until_ts = float(raw_until or 0)
        except ValueError:
            until_ts = 0.0
        if until_ts > 0 and time.time() >= until_ts:
            self.db.set_setting("cinema_mode", "0")
            self.db.set_setting("cinema_mode_until_ts", "0")
            return False
        return True

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop_event.set()
        self.dismiss_alarm()
        if self._task:
            self._task.cancel()
        sess = getattr(self, "_http_session", None)
        if sess is not None and not sess.closed:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(sess.close())
            except RuntimeError:
                pass

    def dismiss_alarm(self) -> bool:
        was_ringing = self.is_alarm_ringing
        self.is_alarm_ringing = False
        self._alarm_dismissed.set()
        if self._ring_task and not self._ring_task.done():
            self._ring_task.cancel()
        media_eid = self._alarm_media_entity
        self._alarm_media_entity = None
        spk_eid = self._alarm_speaker_entity
        self._alarm_speaker_entity = None
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._set_esp_alarm_flag(False))
            if media_eid:
                loop.create_task(self._stop_alarm_media(media_eid))
            elif spk_eid:
                loop.create_task(self._ha_post("/api/services/media_player/media_stop", {"entity_id": spk_eid}))
        except RuntimeError:
            pass
        return was_ringing

    async def _set_esp_alarm_flag(self, active: bool) -> None:
        svc = self._esp_alarm_svc
        if not svc:
            svcs = await self._ha_get("/api/services")
            if isinstance(svcs, list):
                for item in svcs:
                    if isinstance(item, dict) and item.get("domain") == "esphome":
                        for name in (item.get("services") or {}).keys():
                            if name.endswith("_set_alarm_ringing"):
                                svc = name
                                self._esp_alarm_svc = name
                                break
                        if svc:
                            break
        if not svc:
            svc = "esp32_s3_jarvis_test_set_alarm_ringing"
        await self._ha_post(f"/api/services/esphome/{svc}", {"active": bool(active)})

    async def _stop_alarm_media(self, mp_eid: str) -> None:
        await self._ha_post("/api/services/media_player/media_stop", {"entity_id": mp_eid})
        await asyncio.sleep(0.25)
        await self._ha_post(
            "/api/services/media_player/volume_set",
            {"entity_id": DEFAULT_MEDIA_PLAYER, "volume_level": 0.50},
        )

    def get_telegram_credentials(self) -> tuple[str, str]:
        tok = (self.db.get_setting("tg_bot_token", "") or TG_BOT_TOKEN).strip()
        cid = (self.db.get_setting("tg_chat_id", "") or TG_CHAT_ID).strip()
        return tok, cid

    async def send_telegram(self, text: str, reply_markup: dict | None = None) -> tuple[bool, str]:
        tok, cid = self.get_telegram_credentials()
        if tok and cid:
            url = f"https://api.telegram.org/bot{tok}/sendMessage"
            timeout = aiohttp.ClientTimeout(total=10)
            body: dict = {"chat_id": cid, "text": text}
            if reply_markup:
                body["reply_markup"] = reply_markup
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(url, json=body) as resp:
                        if resp.status < 300:
                            return True, "sent"
                        resp_txt = await resp.text()
                        _LOGGER.warning("Telegram send failed %s: %s", resp.status, resp_txt[:200])
                        return False, f"http_{resp.status}"
            except Exception as e:
                _LOGGER.warning("Telegram request error: %s", e)
                return False, "network_error"

        # Save in HA persistent notifications when Telegram credentials are not set yet
        await self._ha_post(
            "/api/services/persistent_notification/create",
            {"title": "Джарвис", "message": text},
        )
        return False, "telegram_not_configured"

    async def send_telegram_photo(
        self,
        photo_bytes: bytes,
        caption: str = "",
        filename: str = "jarvis_image.jpg",
        reply_markup: dict | None = None,
    ) -> tuple[bool, str]:
        """Send an image buffer to the configured Telegram chat via sendPhoto."""
        tok, cid = self.get_telegram_credentials()
        if not (tok and cid):
            return False, "telegram_not_configured"
        url = f"https://api.telegram.org/bot{tok}/sendPhoto"
        form = aiohttp.FormData()
        form.add_field("chat_id", cid)
        if caption:
            form.add_field("caption", caption[:1024])
        if reply_markup:
            form.add_field("reply_markup", json.dumps(reply_markup, ensure_ascii=False))
        form.add_field("photo", photo_bytes, filename=filename, content_type="image/jpeg")
        timeout = aiohttp.ClientTimeout(total=20)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, data=form) as resp:
                    if resp.status < 300:
                        return True, "sent"
                    body = await resp.text()
                    _LOGGER.warning("Telegram sendPhoto failed %s: %s", resp.status, body[:200])
                    return False, f"http_{resp.status}"
        except Exception as e:
            _LOGGER.warning("Telegram sendPhoto error: %s", e)
            return False, "network_error"

    async def send_telegram_video(
        self,
        video_bytes: bytes,
        caption: str = "",
        filename: str = "frigate_clip.mp4",
    ) -> tuple[bool, str]:
        """Send an MP4 clip buffer to the configured Telegram chat via sendVideo."""
        tok, cid = self.get_telegram_credentials()
        if not (tok and cid):
            return False, "telegram_not_configured"
        url = f"https://api.telegram.org/bot{tok}/sendVideo"
        form = aiohttp.FormData()
        form.add_field("chat_id", cid)
        if caption:
            form.add_field("caption", caption[:1024])
        form.add_field("video", video_bytes, filename=filename, content_type="video/mp4")
        timeout = aiohttp.ClientTimeout(total=30)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, data=form) as resp:
                    if resp.status < 300:
                        return True, "sent"
                    body = await resp.text()
                    _LOGGER.warning("Telegram sendVideo failed %s: %s", resp.status, body[:200])
                    return False, f"http_{resp.status}"
        except Exception as e:
            _LOGGER.warning("Telegram sendVideo error: %s", e)
            return False, "network_error"

    def _get_http_session(self) -> aiohttp.ClientSession:
        sess = getattr(self, "_http_session", None)
        if sess is None or sess.closed:
            conn = aiohttp.TCPConnector(limit=32, keepalive_timeout=60, ttl_dns_cache=300)
            sess = aiohttp.ClientSession(connector=conn)
            self._http_session = sess
        return sess

    def invalidate_states_cache(self) -> None:
        self._states_cache = None
        self._states_cache_ts = 0.0
        self._states_by_id = None

    async def _ha_post(self, path: str, payload: dict) -> dict | list | None:
        headers = {"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"}
        timeout = aiohttp.ClientTimeout(total=25)
        try:
            session = self._get_http_session()
            async with session.post(f"{HA_URL}{path}", json=payload, headers=headers, timeout=timeout) as resp:
                if path.startswith("/api/services/"):
                    self.invalidate_states_cache()
                if resp.status < 300:
                    return await resp.json()
                txt = await resp.text()
                _LOGGER.warning("HA POST %s -> %s: %s", path, resp.status, txt[:200])
        except Exception as e:
            _LOGGER.warning("HA POST %s failed: %s", path, e)
        return None

    async def _ha_get(self, path: str) -> dict | list | None:
        now = time.monotonic()
        cache_ttl = 2.5
        cached_list = getattr(self, "_states_cache", None)
        cache_ts = float(getattr(self, "_states_cache_ts", 0.0) or 0.0)
        if cached_list is not None and (now - cache_ts) < cache_ttl:
            if path == "/api/states":
                return cached_list
            if path.startswith("/api/states/"):
                eid = path[len("/api/states/"):]
                by_id = getattr(self, "_states_by_id", None)
                if by_id is not None and eid in by_id:
                    return by_id[eid]
        headers = {"Authorization": f"Bearer {HA_TOKEN}"}
        timeout = aiohttp.ClientTimeout(total=10)
        try:
            session = self._get_http_session()
            async with session.get(f"{HA_URL}{path}", headers=headers, timeout=timeout) as resp:
                if resp.status < 300:
                    data = await resp.json()
                    if path == "/api/states" and isinstance(data, list):
                        self._states_cache = data
                        self._states_cache_ts = time.monotonic()
                        self._states_by_id = {
                            str(x.get("entity_id")): x for x in data if isinstance(x, dict) and x.get("entity_id")
                        }
                    return data
        except Exception as e:
            _LOGGER.warning("HA GET %s failed: %s", path, e)
        return None

    async def execute_routine(self, rt: dict) -> dict:
        """Execute a single-step or multi-step voice routine (HA service calls + Jarvis commands)."""
        steps = list(rt.get("steps") or [])
        if not steps:
            try:
                raw_steps = json.loads(rt.get("steps_json") or "[]")
                if isinstance(raw_steps, list):
                    steps = raw_steps
            except Exception:
                steps = []
        if not steps and (rt.get("action_text") or "").strip():
            steps = [{"kind": "command", "text": str(rt["action_text"]).strip(), "label": str(rt["action_text"]).strip()}]

        done_labels: list[str] = []
        failed_labels: list[str] = []
        spoken_parts: list[str] = []
        conv_base = f"jarvis_routine_{rt.get('id', 0)}"

        for idx, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            kind = str(step.get("kind") or "command").strip().lower()
            label = str(step.get("label") or step.get("text") or f"шаг {idx + 1}").strip()

            if kind == "delay":
                try:
                    sec = max(0.2, min(60.0, float(step.get("seconds") or 1.0)))
                except (TypeError, ValueError):
                    sec = 1.0
                await asyncio.sleep(sec)
                done_labels.append(f"пауза {sec:g} с")
                continue

            if kind == "speak":
                say_txt = str(step.get("text") or step.get("message") or "").strip()
                if say_txt:
                    spoken_parts.append(say_txt)
                    done_labels.append(label or "озвучка")
                continue

            if kind == "telegram":
                tg_txt = str(step.get("text") or step.get("message") or "").strip()
                if tg_txt:
                    ok_tg, _ = await self.send_telegram(tg_txt)
                    if ok_tg:
                        done_labels.append(label or "Telegram")
                    else:
                        failed_labels.append(label or "Telegram")
                continue

            if kind == "ha_service":
                dom = re.sub(r"[^a-z0-9_]", "", str(step.get("domain") or "").lower())
                svc = re.sub(r"[^a-z0-9_]", "", str(step.get("service") or "").lower())
                data = step.get("data") if isinstance(step.get("data"), dict) else {}
                if dom and svc:
                    res = await self._ha_post(f"/api/services/{dom}/{svc}", data)
                    if res is not None:
                        done_labels.append(label)
                    else:
                        failed_labels.append(label)
                        # Fallback to command text if HA service call rejected
                        if step.get("fallback_text"):
                            await self.call_ha_conversation(str(step["fallback_text"]), f"{conv_base}_{idx}")
                    continue

            cmd_txt = str(step.get("text") or "").strip()
            if cmd_txt:
                sp = await self.call_ha_conversation(cmd_txt, f"{conv_base}_{idx}")
                if sp and "не удалось связаться" not in sp.lower() and "не удалось выполнить команду" not in sp.lower():
                    done_labels.append(label)
                else:
                    failed_labels.append(label)

        title = str(rt.get("title") or "Сценарий").strip()
        if spoken_parts and not failed_labels:
            speech = " ".join(spoken_parts)
        elif done_labels and not failed_labels:
            speech = f"Сценарий «{title}» выполнен, сэр: {', '.join(done_labels[:4])}."
        elif done_labels:
            extra = f" {' '.join(spoken_parts)}" if spoken_parts else ""
            speech = f"Сценарий «{title}» выполнен частично ({len(done_labels)} из {len(done_labels) + len(failed_labels)}): {', '.join(done_labels[:3])}.{extra}"
        elif failed_labels:
            speech = f"Не удалось выполнить шаги сценария «{title}»: {', '.join(failed_labels[:3])}."
        else:
            speech = f"Сценарий «{title}» пуст."
        _LOGGER.info("Executed routine #%s (%s): done=%s failed=%s", rt.get("id"), title, done_labels, failed_labels)
        return {"ok": not failed_labels, "done": done_labels, "failed": failed_labels, "speech": speech}

    async def call_ha_conversation(self, text: str, conv_id: str = "jarvis_routine") -> str:
        """Run a text instruction through Home Assistant conversation.dzharvis."""
        res = await self._ha_post(
            "/api/conversation/process",
            {"text": text, "language": "ru", "agent_id": HA_AGENT_ID, "conversation_id": conv_id},
        )
        if isinstance(res, dict):
            sp = (((res.get("response") or {}).get("speech") or {}).get("plain") or {}).get("speech", "")
            return str(sp or "Готово, сэр.").strip()
        return "Не удалось выполнить команду в Home Assistant."

    async def _announce_with_optional_volume(
        self,
        satellite_entity: str,
        media_player_entity: str,
        message: str | None = None,
        media_id: str | None = None,
        temp_volume: float | None = None,
    ) -> None:
        prev_vol: float | None = None
        if temp_volume is not None and media_player_entity:
            st = await self._ha_get(f"/api/states/{media_player_entity}")
            if st and st.get("attributes", {}).get("volume_level") is not None:
                prev_vol = float(st["attributes"]["volume_level"])
            await self._ha_post(
                "/api/services/media_player/volume_set",
                {"entity_id": media_player_entity, "volume_level": temp_volume},
            )
            await asyncio.sleep(0.15)

        try:
            payload: dict = {"entity_id": satellite_entity}
            if message:
                payload["message"] = message
            if media_id:
                payload["media_id"] = media_id
            await self._ha_post("/api/services/assist_satellite/announce", payload)
        finally:
            if prev_vol is not None and media_player_entity:
                await self._ha_post(
                    "/api/services/media_player/volume_set",
                    {"entity_id": media_player_entity, "volume_level": prev_vol},
                )

    async def _fire_reminder(self, rem: dict) -> None:
        sat = rem.get("satellite_entity") or DEFAULT_SATELLITE
        mp = rem.get("media_player_entity") or DEFAULT_MEDIA_PLAYER
        msg = f"Напоминание, сэр: {rem['text']}."
        # If DND / cinema / late night is active, buffer long-horizon reminders silently unless created very recently (< 1h)
        created_recently = False
        try:
            created_ts = datetime.fromisoformat(rem["created_at"]).timestamp()
            created_recently = (time.time() - created_ts) <= 3600
        except Exception:
            pass
        if self.db.get_setting("dnd_manual", "0") == "1" or (self.is_dnd_active() and not created_recently):
            self.db.add_deferred_notification("напоминание", rem["text"])
            _LOGGER.info("Buffered reminder #%s during DND: %s", rem["id"], rem["text"])
            await self.send_telegram(f"Напоминание (в буфере тишины): {rem['text']}")
            return

        temp_vol = 0.25 if self.is_night_active() else None
        _LOGGER.info("Firing reminder #%s: %s", rem["id"], rem["text"])
        await self._announce_with_optional_volume(
            sat,
            mp,
            message=msg,
            temp_volume=temp_vol,
        )

    async def _execute_scheduled_action(self, act: dict) -> None:
        cmd = act["command_text"]
        _LOGGER.info("Executing scheduled action #%s quietly: %s", act["id"], cmd)
        res = await self._ha_post(
            "/api/conversation/process",
            {"text": cmd, "language": "ru", "agent_id": HA_AGENT_ID},
        )
        if isinstance(res, dict):
            speech = (
                res.get("response", {})
                .get("speech", {})
                .get("plain", {})
                .get("speech", "")
                .strip()
            )
            _LOGGER.info("Scheduled action #%s completed silently (HA: %s)", act["id"], speech)

    async def _find_mass_player_entity(self, fallback_mp: str) -> str | None:
        states = await self._ha_get("/api/states")
        if not isinstance(states, list):
            return None
        fallback_fn = ""
        for s in states:
            if s.get("entity_id") == fallback_mp:
                fallback_fn = (s.get("attributes") or {}).get("friendly_name", "").lower()
                break
        cands = [
            s for s in states
            if str(s.get("entity_id", "")).startswith("media_player.")
            and s.get("state") not in ("unavailable", "unknown")
            and (
                "mass" in str(s.get("entity_id", "")).lower()
                or "dzharvis" in str(s.get("entity_id", "")).lower()
                or (s.get("attributes") or {}).get("mass_player_type") is not None
            )
        ]
        # Prefer the _2 Music Assistant entity if present
        for s in cands:
            eid = str(s.get("entity_id", ""))
            if eid != fallback_mp and ("kolonka" in eid or (fallback_fn and fallback_fn in str((s.get("attributes") or {}).get("friendly_name", "")).lower())):
                return eid
        return None

    async def sync_quiet_wake(self, active: bool, force: bool = False) -> None:
        if not force and self._last_quiet_state is active:
            return
        svc = "turn_on" if active else "turn_off"
        res = await self._ha_post(f"/api/services/switch/{svc}", {"entity_id": QUIET_WAKE_SWITCH})
        if res is not None:
            self._last_quiet_state = active
            asyncio.create_task(self.sync_display_mode_mood(force=True))

    async def sync_display_mode_mood(self, force: bool = False) -> str:
        """Keep ESP32-S3 display color synced with active mode (cinema/focus/dnd/night/guest/normal)."""
        now_ts = time.time()
        # Respect short theatrical overrides (e.g. 12s alert on 'самоуничтожение')
        if not force and now_ts < float(getattr(self, "_display_mood_hold_until", 0.0) or 0.0):
            return str(getattr(self, "_last_display_mood", "") or "")

        guest_until = 0.0
        try:
            guest_until = float(self.db.get_setting("guest_mode_until_ts", "0") or 0)
        except ValueError:
            guest_until = 0.0

        if self.is_cinema_active():
            mood = "sleepy"   # muted breathing blue — clear cinema/movie indicator
            dur = 7200
        elif self.is_focus_active() or self.db.get_setting("dnd_manual", "0") == "1":
            mood = "focus"    # violet — silence / work / focus / DND
            dur = 7200
        elif self.is_night_active():
            mood = "sleepy"   # soft breathing blue — night mode
            dur = 7200
        elif guest_until > now_ts:
            mood = "happy"    # emerald green — guest mode
            dur = 7200
        else:
            mood = ""         # cyan — normal default (or auto co2_warn >= 1200ppm)
            dur = 0

        last_mood = getattr(self, "_last_display_mood", None)
        last_sent = float(getattr(self, "_last_display_mood_ts", 0.0) or 0.0)
        # Re-send only when mood changes, force=True, or every 55 min to extend ESP32 2h cap
        if not force and last_mood == mood and (not mood or (now_ts - last_sent) < 3300.0):
            return mood

        res = await self._ha_post(
            "/api/services/esphome/esp32_s3_jarvis_test_set_display_mood",
            {"mood": mood, "duration_sec": dur},
        )
        if res is not None:
            self._last_display_mood = mood
            self._last_display_mood_ts = now_ts
            _LOGGER.info("Display mood synced -> %r (dur=%ds)", mood or "default_cyan", dur)
        return mood

    async def sync_tts_mood(self, night_active: bool, cinema_active: bool, force: bool = False) -> None:
        state_pair = (bool(night_active), bool(cinema_active))
        if not force and self._last_tts_mood == state_pair:
            return
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0)) as sess:
                async with sess.post(
                    "http://127.0.0.1:10202/mood",
                    json={"night_mode": state_pair[0], "cinema_mode": state_pair[1]},
                ) as resp:
                    if resp.status < 300:
                        self._last_tts_mood = state_pair
        except Exception:
            pass

    async def prerender_f5_phrase(self, text: str) -> None:
        """Ask local TTS gateway to background-render a phrase using F5-TTS Baranov."""
        clean = (text or "").strip()
        if not clean or len(clean) > 500:
            return
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.5)) as sess:
                await sess.post("http://127.0.0.1:10202/prerender", json={"text": clean})
        except Exception:
            pass

    async def _tick_f5_prerender(self, now_ts: float) -> None:
        if (now_ts - self._last_prerender_ts) < 20.0:
            return
        self._last_prerender_ts = now_ts
        try:
            pending = self.db.list_reminders(only_pending=True)
        except Exception:
            return
        for rem in pending:
            rid = int(rem["id"])
            if rid in self._prerendered_rem_ids:
                continue
            delta = float(rem["trigger_at"]) - now_ts
            if 10.0 <= delta <= 180.0:
                self._prerendered_rem_ids.add(rid)
                asyncio.create_task(self.prerender_f5_phrase(f"Напоминание, сэр: {rem['text']}."))
                break

    async def _tick_sleep_timer(self, now_ts: float) -> None:
        st = self.db.get_active_sleep_timer()
        if not st:
            self._last_sleep_fade_vol = None
            return
        rem = st["trigger_at"] - now_ts
        mp = st["media_player_entity"] or DEFAULT_MEDIA_PLAYER
        orig_vol = float(st.get("orig_volume") or 0.7)
        fade_sec = max(5, int(st.get("fade_sec") or 30))

        if rem <= 0:
            self.db.mark_sleep_timer_done(st["id"])
            self._last_sleep_fade_vol = None
            _LOGGER.info("Sleep timer #%s finished, stopping active players cleanly", st["id"])
            states = await self._ha_get("/api/states")
            stopped_any = False
            if isinstance(states, list):
                for s in states:
                    eid = s.get("entity_id", "")
                    if eid.startswith("media_player.") and s.get("state") in ("playing", "paused", "buffering"):
                        await self._ha_post("/api/services/media_player/media_stop", {"entity_id": eid})
                        stopped_any = True
            if not stopped_any:
                await self._ha_post("/api/services/media_player/media_stop", {"entity_id": mp})
            await asyncio.sleep(0.6)
            if 0.05 <= orig_vol <= 1.0:
                await self._ha_post("/api/services/media_player/volume_set", {"entity_id": mp, "volume_level": orig_vol})
            return

        if rem <= fade_sec:
            ratio = max(0.08, rem / fade_sec)
            target_vol = round(max(0.05, orig_vol * ratio), 2)
            if self._last_sleep_fade_vol is None or abs(self._last_sleep_fade_vol - target_vol) >= 0.03:
                self._last_sleep_fade_vol = target_vol
                await self._ha_post("/api/services/media_player/volume_set", {"entity_id": mp, "volume_level": target_vol})

    async def push_oled_toast(self, msg: str, duration_ms: int = 3500) -> None:
        clean = str(msg or "").strip()
        if not clean:
            return
        await self._ha_post(
            "/api/services/esphome/esp32_s3_jarvis_test_show_oled_toast",
            {"msg": clean[:64], "duration_ms": int(duration_ms)},
        )

    async def _notify_butler_event(self, source: str, voice_msg: str, short_msg: str, now: datetime) -> None:
        if self.is_dnd_active(now):
            self.db.add_deferred_notification(source, short_msg)
            await self.send_telegram(f"[{source}] {short_msg}")
            return
        asyncio.create_task(self.push_oled_toast(short_msg, duration_ms=4000))
        await self._announce_with_optional_volume(
            DEFAULT_SATELLITE, DEFAULT_MEDIA_PLAYER, message=voice_msg
        )

    async def pulse_wled_alert(self, rgb: tuple[int, int, int] = (255, 40, 0), flashes: int = 2) -> bool:
        """Briefly flash the WLED strip with an alert color and restore its previous state."""
        if not WLED_URL:
            return False
        timeout = aiohttp.ClientTimeout(total=2.5)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as sess:
                async with sess.get(f"{WLED_URL}/json/state") as r:
                    if r.status != 200:
                        return False
                    prev = await r.json()
                prev_on = bool(prev.get("on", False))
                prev_bri = int(prev.get("bri", 128) or 128)
                prev_ps = prev.get("ps", -1)
                prev_segs = prev.get("seg") if isinstance(prev.get("seg"), list) else []
                s0 = prev_segs[0] if prev_segs and isinstance(prev_segs[0], dict) else {}
                restore_payload: dict = {"on": prev_on, "bri": prev_bri, "transition": 3}
                if isinstance(prev_ps, int) and prev_ps > 0:
                    restore_payload["ps"] = prev_ps
                elif s0:
                    restore_seg: dict = {"id": int(s0.get("id", 0))}
                    for k in ("col", "fx", "sx", "ix", "pal"):
                        if k in s0:
                            restore_seg[k] = s0[k]
                    restore_payload["seg"] = [restore_seg]

                for _ in range(max(1, min(5, flashes))):
                    await sess.post(
                        f"{WLED_URL}/json/state",
                        json={"on": True, "bri": 210, "transition": 0, "seg": [{"id": 0, "fx": 0, "col": [list(rgb)]}]},
                    )
                    await asyncio.sleep(0.28)
                    await sess.post(f"{WLED_URL}/json/state", json={"on": False, "transition": 0})
                    await asyncio.sleep(0.20)

                await sess.post(f"{WLED_URL}/json/state", json=restore_payload)
            return True
        except Exception as e:
            _LOGGER.debug("pulse_wled_alert failed: %s", e)
            return False

    async def _update_service_health(
        self,
        label: str,
        key: str,
        target_desc: str,
        up: bool,
        now: datetime,
        now_ts: float,
        allow_speech_alert: bool = True,
        allow_wled_pulse: bool = True,
        notify_alerts: bool = True,
    ) -> None:
        self.svc_status[label] = up
        if not notify_alerts:
            self._svc_fail_counts.pop(key, None)
            self._svc_down_alerted.discard(key)
            self._last_alert_ts.pop(key, None)
            return
        if up:
            self._svc_fail_counts[key] = 0
            if key in self._svc_down_alerted:
                self._svc_down_alerted.discard(key)
                self._last_alert_ts.pop(key, None)
                await self.send_telegram(f"✅ Восстановлено: {label} ({target_desc}) снова в сети.")
            return
        cnt = self._svc_fail_counts.get(key, 0) + 1
        self._svc_fail_counts[key] = cnt
        if cnt >= 2 and key not in self._svc_down_alerted and (now_ts - self._last_alert_ts.get(key, 0)) >= 1800:
            self._last_alert_ts[key] = now_ts
            self._svc_down_alerted.add(key)
            msg = f"Узел {label} ({target_desc}) не отвечает."
            await self.send_telegram(f"⚠️ Алерт инфраструктуры: {msg}")
            if allow_wled_pulse and self.svc_status.get("Подсветка WLED", True) and not self.is_night_active(now):
                asyncio.create_task(self.pulse_wled_alert((255, 60, 0), flashes=2))
            if allow_speech_alert:
                await self._notify_butler_event("сервер", f"Внимание: {msg}", msg, now)
            else:
                self.db.add_deferred_notification("сервер", msg)

    async def _check_core_services(self, now: datetime, now_ts: float) -> None:
        ha_parsed = urlparse(HA_URL)
        ha_host = ha_parsed.hostname or "192.168.1.144"
        ha_port = ha_parsed.port or (443 if ha_parsed.scheme == "https" else 80)
        wled_parsed = urlparse(WLED_URL)
        wled_host = wled_parsed.hostname or "192.168.1.150"
        wled_port = wled_parsed.port or 80

        # Do NOT raw-TCP probe ESP32 port 6053: closing a bare socket triggers ESPHome API disconnect hooks mid-TTS.
        targets = [
            ("TTS-шлюз (F5)", "127.0.0.1", 10200, True),
            ("Piper TTS", "127.0.0.1", 10201, True),
            ("GigaAM ASR", "127.0.0.1", 10305, True),
            ("Music Assistant", "127.0.0.1", 8095, True),
            ("Home Assistant", ha_host, ha_port, True),
            # Optional room peripherals (often powered off intentionally): track UI status only, never alert.
            ("Подсветка WLED", wled_host, wled_port, False),
        ]
        for label, host, port, notify_alerts in targets:
            up = False
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=1.5)
                writer.close()
                await writer.wait_closed()
                up = True
            except Exception:
                up = False
            await self._update_service_health(
                label=label,
                key=f"svc:{host}:{port}",
                target_desc=f"{host}:{port}",
                up=up,
                now=now,
                now_ts=now_ts,
                allow_speech_alert=(port not in (10200, 10201) and host != ha_host),
                allow_wled_pulse=(host != wled_host),
                notify_alerts=notify_alerts,
            )

        if self.svc_status.get("Home Assistant"):
            sat_st = await self._ha_get(f"/api/states/{DEFAULT_SATELLITE}")
            esp_up = isinstance(sat_st, dict) and str(sat_st.get("state") or "") not in ("unavailable", "unknown", "")
            await self._update_service_health(
                label="Колонка ESP32",
                key=f"svc:{ESP32_IP}:ha",
                target_desc=f"{ESP32_IP} (HA)",
                up=esp_up,
                now=now,
                now_ts=now_ts,
                allow_speech_alert=False,
                allow_wled_pulse=True,
            )

    async def _tick_butler(self, now: datetime, now_ts: float) -> None:
        if self.db.get_setting("butler_enabled", "1") != "1":
            return

        if (now_ts - self._last_svc_check_ts) >= 60.0:
            self._last_svc_check_ts = now_ts
            await self._check_core_services(now, now_ts)

        states = await self._ha_get("/api/states")
        if isinstance(states, list):
            # Re-verify actual HA switch state so reboot race conditions never leave quiet_wake stuck ON
            expected_quiet = self.is_night_active(now)
            for s in states:
                if s.get("entity_id") == QUIET_WAKE_SWITCH:
                    sw_st = str(s.get("state", "")).lower()
                    if sw_st in ("on", "off") and ((sw_st == "on") != expected_quiet):
                        _LOGGER.info("Re-syncing %s: HA=%s expected=%s", QUIET_WAKE_SWITCH, sw_st, expected_quiet)
                        await self.sync_quiet_wake(expected_quiet, force=True)
                    break

            ac_on = any(
                (
                    (s.get("entity_id") == BUTLER_AC_ENTITY and s.get("state") == "on")
                    or (
                        str(s.get("entity_id", "")).startswith("climate.")
                        and str(s.get("state", "")).lower() in ("cool", "heat_cool", "auto")
                    )
                )
                for s in states
            )
            for s in states:
                eid = s.get("entity_id", "")
                st_val = str(s.get("state", ""))
                attrs = s.get("attributes") or {}
                dc = attrs.get("device_class", "")
                fn = attrs.get("friendly_name") or eid

                # 1. Doors / windows open >= 5 minutes (or immediately noted if AC is running)
                if eid.startswith("binary_sensor.") and dc in ("door", "window", "garage_door", "opening"):
                    if st_val == "on":
                        first = self._open_since.setdefault(eid, now_ts)
                        wait_sec = 180 if (ac_on and dc in ("window", "door")) else 300
                        if (now_ts - first) >= wait_sec and (now_ts - self._last_alert_ts.get(eid, 0)) >= 1800:
                            self._last_alert_ts[eid] = now_ts
                            extra = " при работающем кондиционере" if ac_on else ""
                            await self._notify_butler_event(
                                "дом",
                                f"Сэр, {fn} открыта уже несколько минут{extra}.",
                                f"{fn} открыта{extra}",
                                now,
                            )
                    else:
                        self._open_since.pop(eid, None)

                # 2. Washer / dishwasher power cycle finished
                elif eid.startswith("sensor.") and (
                    dc == "power" or re.search(r"(стирал|посудомо|washer|dishwasher)", fn.lower())
                ):
                    try:
                        watts = float(st_val)
                    except (TypeError, ValueError):
                        continue
                    if watts >= 15.0:
                        self._power_active.add(eid)
                        self._power_idle_since.pop(eid, None)
                    elif eid in self._power_active and watts <= 3.0:
                        idle_since = self._power_idle_since.setdefault(eid, now_ts)
                        if (now_ts - idle_since) >= 60 and (now_ts - self._last_alert_ts.get(eid, 0)) >= 1800:
                            self._power_active.discard(eid)
                            self._power_idle_since.pop(eid, None)
                            self._last_alert_ts[eid] = now_ts
                            await self._notify_butler_event(
                                "техника",
                                f"Сэр, {fn} завершила работу.",
                                f"{fn} завершила работу",
                                now,
                            )

                # 3. Server disk / RAM / CPU temperature high watermark
                elif eid.startswith("sensor.") and ("disk_usage" in eid or "memory_usage" in eid or "package_id_0_temperature" in eid or "composite_temperature" in eid):
                    try:
                        val = float(st_val)
                    except (TypeError, ValueError):
                        continue
                    if "temperature" in eid:
                        if val >= 82.0 and (now_ts - self._last_alert_ts.get(eid, 0)) >= 3600:
                            self._last_alert_ts[eid] = now_ts
                            msg = f"температура на сервере достигла {round(val)} градусов"
                            await self._notify_butler_event("сервер", f"Внимание: {msg}.", msg, now)
                    else:
                        thresh = 92.0 if "disk_usage" in eid else 96.0
                        if val >= thresh and (now_ts - self._last_alert_ts.get(eid, 0)) >= 3600:
                            self._last_alert_ts[eid] = now_ts
                            kind = "диска" if "disk_usage" in eid else "памяти"
                            msg = f"загрузка {kind} на сервере {round(val)} процентов"
                            await self._notify_butler_event("сервер", f"Предупреждение сервера: {msg}.", msg, now)

            # 3b. Refresh vacuum, adaptive entities, & ambient noise reading + 24h history sample
            self._vacuum_busy = any(
                str(s.get("entity_id", "")).startswith("vacuum.") and s.get("state") == "cleaning" for s in states
            )
            wake_num = next((s for s in states if "porog_dzharvisa" in str(s.get("entity_id", ""))), None)
            if wake_num:
                self._wake_number_eid = str(wake_num["entity_id"])
                try:
                    self.current_wake_cutoff = round(float(wake_num["state"]))
                except (TypeError, ValueError):
                    pass
            mass_st = next(
                (
                    s for s in states
                    if str(s.get("entity_id", "")).startswith("media_player.")
                    and s.get("entity_id") != DEFAULT_MEDIA_PLAYER
                    and ("kolonka" in str(s.get("entity_id", "")) or (s.get("attributes") or {}).get("mass_player_type") is not None)
                ),
                None,
            )
            if mass_st:
                self._mass_mp_eid = str(mass_st["entity_id"])

            noise_st = next(
                (s for s in states if s.get("entity_id") == "sensor.dzharvis_kolonka_test_uroven_shuma_v_komnate"),
                None,
            )
            if noise_st and noise_st.get("state") not in ("unavailable", "unknown", None):
                try:
                    ndb = round(float(noise_st["state"]), 1)
                    self.latest_noise_db = ndb
                    if (now_ts - self._last_noise_sample_ts) >= 40.0:
                        self._last_noise_sample_ts = now_ts
                        self.db.add_noise_sample(ndb, now_ts)
                except (TypeError, ValueError):
                    pass

            # 3c. State-based Voice Routines ("если ТВ выключен после 22:00 -> ...")
            cur_map = {str(s.get("entity_id", "")): str(s.get("state", "")) for s in states}
            if self._last_entity_states:
                for rt in self.db.list_routines(only_enabled=True):
                    if rt.get("trigger_type") != "state":
                        continue
                    try:
                        spec = json.loads(rt.get("trigger_json") or "{}")
                    except ValueError:
                        continue
                    eid = str(spec.get("entity_id") or "")
                    to_st = str(spec.get("to_state") or "")
                    if not eid or not to_st:
                        continue
                    prev_st = self._last_entity_states.get(eid)
                    now_st = cur_map.get(eid)
                    if prev_st and now_st and prev_st != to_st and now_st == to_st:
                        ah = spec.get("after_hour")
                        bh = spec.get("before_hour")
                        hr = now.hour
                        ok_hr = True
                        if ah is not None and bh is not None:
                            ok_hr = (hr >= int(ah) or hr < int(bh)) if int(ah) > int(bh) else (int(ah) <= hr < int(bh))
                        elif ah is not None:
                            ok_hr = hr >= int(ah)
                        elif bh is not None:
                            ok_hr = hr < int(bh)
                        if ok_hr:
                            # Also check any extra AND conditions stored in trigger.conditions
                            extra_ok = True
                            raw_conds = spec.get("conditions")
                            if isinstance(raw_conds, list):
                                for c in raw_conds:
                                    if not isinstance(c, dict):
                                        continue
                                    ct = str(c.get("type") or "")
                                    if ct == "state":
                                        ceid = str(c.get("entity_id") or "")
                                        cwant = str(c.get("to_state") or c.get("state") or "")
                                        if ceid and ceid != eid and cwant:
                                            if cur_map.get(ceid, "").lower() != cwant.lower():
                                                extra_ok = False
                                                break
                                    elif ct == "time_range":
                                        cah, cbh = c.get("after_hour"), c.get("before_hour")
                                        if cah is not None and cbh is not None:
                                            ok_c = (hr >= int(cah) or hr < int(cbh)) if int(cah) > int(cbh) else (int(cah) <= hr < int(cbh))
                                            if not ok_c:
                                                extra_ok = False
                                                break
                            if extra_ok:
                                _LOGGER.info("Executing state routine #%s: %s", rt["id"], rt["action_text"])
                                asyncio.create_task(self.execute_routine(rt))
            self._last_entity_states = cur_map

        # 4. Habit evening watch reminders
        today_str = now.strftime("%Y-%m-%d")
        logged_today = {h["name"].lower() for h in self.db.list_habits_today(today_str)}
        now_mins = now.hour * 60 + now.minute
        for w in self.db.list_habit_watches():
            if w["last_reminded_date"] == today_str:
                continue
            try:
                wh, wm = (int(x) for x in w["remind_hhmm"].split(":"))
            except ValueError:
                continue
            w_mins = wh * 60 + wm
            if 0 <= (now_mins - w_mins) <= 45:
                hn = w["habit_name"].lower()
                if not any(hn in lt or lt in hn for lt in logged_today):
                    self.db.mark_habit_watch_reminded(w["id"], today_str)
                    msg = f"сегодня вы ещё не отметили «{w['habit_name']}»"
                    if self.is_dnd_active(now):
                        self.db.add_deferred_notification("привычки", msg)
                    else:
                        sat = w.get("satellite_entity") or DEFAULT_SATELLITE
                        mp = w.get("media_player_entity") or DEFAULT_MEDIA_PLAYER
                        await self._announce_with_optional_volume(sat, mp, message=f"Напоминание, сэр: {msg}.")

        # 5. Nightly memory consolidation (around 03:30 AM)
        if now.hour == 3 and 25 <= now.minute <= 45:
            if self.db.get_setting("last_memory_consolidation_date", "") != today_str:
                self.db.set_setting("last_memory_consolidation_date", today_str)
                asyncio.create_task(consolidate_memories(self.db))

        # 6. Nightly safe SQLite backup (around 03:50 AM, keep last 14 snapshots)
        if now.hour == 3 and 48 <= now.minute <= 59:
            if self.db.get_setting("last_db_backup_date", "") != today_str:
                self.db.set_setting("last_db_backup_date", today_str)
                try:
                    info = await asyncio.to_thread(self.db.create_backup)
                    _LOGGER.info("Daily DB backup created: %s (%d bytes)", info["filename"], info["size_bytes"])
                except Exception as ex:
                    _LOGGER.warning("Daily DB backup failed: %s", ex)

        # 7. Universal background watchers (url / disk / price / rss) every 5 minutes
        if now.minute % 5 == 0:
            w_slot = now.strftime("%Y-%m-%d %H:%M")
            if self.db.get_setting("last_watchers_tick_slot", "") != w_slot:
                self.db.set_setting("last_watchers_tick_slot", w_slot)
                try:
                    from .assistant_ext import run_watchers_tick

                    asyncio.create_task(
                        run_watchers_tick(
                            self.db,
                            self,
                            tg_send_fn=lambda msg: self.send_telegram_alert(msg),
                        )
                    )
                except Exception as ex:
                    _LOGGER.debug("Watchers tick failed: %s", ex)

    async def _ring_alarm_loop(self, alarm: dict) -> None:
        self.is_alarm_ringing = True
        self._alarm_dismissed.clear()
        sat = alarm.get("satellite_entity") or DEFAULT_SATELLITE
        mp = alarm.get("media_player_entity") or DEFAULT_MEDIA_PLAYER
        self._alarm_speaker_entity = mp
        asyncio.create_task(self._set_esp_alarm_flag(True))
        media_q = (alarm.get("media_query") or "").strip()
        media_t = (alarm.get("media_type") or "").strip()

        if media_q:
            mass_eid = await self._find_mass_player_entity(mp)
            if mass_eid:
                self._alarm_media_entity = mass_eid
                await self._ha_post(
                    "/api/services/media_player/volume_set",
                    {"entity_id": mp, "volume_level": 0.14},
                )
                payload: dict = {"entity_id": mass_eid, "media_id": media_q}
                if media_t in ("radio", "podcast"):
                    payload["media_type"] = media_t
                res = await self._ha_post("/api/services/music_assistant/play_media", payload)
                if res is not None:
                    try:
                        # Gradual fade-in from 0.14 -> 0.85 and hold up to ~4 minutes until dismissed
                        media_vols = (0.18, 0.25, 0.34, 0.45, 0.58, 0.70, 0.80, 0.85)
                        for idx in range(16):
                            try:
                                await asyncio.wait_for(self._alarm_dismissed.wait(), timeout=15.0)
                                break
                            except asyncio.TimeoutError:
                                step_vol = media_vols[min(idx, len(media_vols) - 1)]
                                await self._ha_post(
                                    "/api/services/media_player/volume_set",
                                    {"entity_id": mp, "volume_level": step_vol},
                                )
                                if idx == 4:
                                    asyncio.create_task(self.pulse_wled_alert((255, 160, 30), flashes=3))
                                if idx == 5:
                                    asyncio.create_task(
                                        self.send_telegram(
                                            f"⏰ Будильник на {alarm['time_hhmm']} ({media_q}) играет уже минуту — скажите «Стоп», чтобы выключить."
                                        )
                                    )
                    except asyncio.CancelledError:
                        pass
                    finally:
                        self.is_alarm_ringing = False
                        self._alarm_speaker_entity = None
                        asyncio.create_task(self._set_esp_alarm_flag(False))
                    return
                self._alarm_media_entity = None

        lbl = f" ({alarm['label']})" if alarm.get("label") else ""
        msg = f"Доброе утро, сэр. Сработал будильник на {alarm['time_hhmm']}{lbl}."
        wake_msg = f"Сэр, пора вставать. Будильник на {alarm['time_hhmm']}{lbl}. Скажите «Стоп», чтобы отключить."

        prev_vol: float | None = None
        if mp:
            st = await self._ha_get(f"/api/states/{mp}")
            if st and st.get("attributes", {}).get("volume_level") is not None:
                prev_vol = float(st["attributes"]["volume_level"])

        try:
            # Persistent escalating ring (~3.5-4.5 min across 36 cycles) until user dismisses
            step_vols = (0.25, 0.35, 0.45, 0.58, 0.70, 0.80, 0.88)
            last_set_vol: float | None = None
            max_cycles = 36
            for cycle in range(max_cycles):
                if self._alarm_dismissed.is_set():
                    break
                cur_v = step_vols[min(cycle // 2, len(step_vols) - 1)]
                if mp and cur_v != last_set_vol:
                    await self._ha_post(
                        "/api/services/media_player/volume_set",
                        {"entity_id": mp, "volume_level": cur_v},
                    )
                    last_set_vol = cur_v
                    await asyncio.sleep(0.15)

                if cycle >= 3 and cycle % 4 == 3:
                    asyncio.create_task(self.pulse_wled_alert((255, 160, 30), flashes=3))

                if cycle == 10:
                    asyncio.create_task(
                        self.send_telegram(
                            f"⏰ Будильник на {alarm['time_hhmm']}{lbl} звонит уже около минуты — скажите «Стоп», чтобы выключить."
                        )
                    )

                await self._ha_post(
                    "/api/services/assist_satellite/announce",
                    {"entity_id": sat, "media_id": f"{HA_URL}/local/alarm_chime.wav"},
                )
                if self._alarm_dismissed.is_set():
                    break

                if cycle % 4 == 0:
                    spoken = msg if cycle == 0 else wake_msg
                    await self._ha_post(
                        "/api/services/assist_satellite/announce",
                        {"entity_id": sat, "message": spoken},
                    )
                    if self._alarm_dismissed.is_set():
                        break

                try:
                    await asyncio.wait_for(self._alarm_dismissed.wait(), timeout=2.2)
                    break
                except asyncio.TimeoutError:
                    continue

            if not self._alarm_dismissed.is_set():
                asyncio.create_task(
                    self.send_telegram(
                        f"⏰ Будильник на {alarm['time_hhmm']}{lbl} завершил {max_cycles} циклов звонка без отключения."
                    )
                )
        except asyncio.CancelledError:
            pass
        finally:
            self.is_alarm_ringing = False
            self._alarm_speaker_entity = None
            asyncio.create_task(self._set_esp_alarm_flag(False))
            if prev_vol is not None and mp:
                await self._ha_post(
                    "/api/services/media_player/volume_set",
                    {"entity_id": mp, "volume_level": prev_vol},
                )

    @staticmethod
    def _is_music_playback(st: dict | None) -> bool:
        if not isinstance(st, dict) or st.get("state") != "playing":
            return False
        attrs = st.get("attributes") or {}
        mcid = str(attrs.get("media_content_id") or "").lower()
        if "tts_proxy" in mcid or "/api/tts" in mcid or "announce" in mcid:
            return False
        mtype = str(attrs.get("media_content_type") or "").lower()
        src = str(attrs.get("source") or "").lower()
        is_mass = (attrs.get("mass_player_type") is not None) or (attrs.get("app_id") == "music_assistant") or ("music assistant" in src)
        if is_mass:
            # Music Assistant mirrors ESPHome speaker state='playing' during TTS/wake sounds,
            # leaving media_position_updated_at frozen from an older session.
            pos_upd = attrs.get("media_position_updated_at")
            last_chg = st.get("last_changed")
            if pos_upd and last_chg:
                try:
                    dt_chg = datetime.fromisoformat(str(last_chg).replace("Z", "+00:00"))
                    dt_pos = datetime.fromisoformat(str(pos_upd).replace("Z", "+00:00"))
                    if (dt_chg - dt_pos).total_seconds() > 20.0:
                        return False
                except ValueError:
                    pass
        elif not mcid and not attrs.get("media_title") and not attrs.get("media_artist"):
            return False
        return mtype == "music" or is_mass or bool(attrs.get("media_artist") or attrs.get("media_title"))

    async def _tick_adaptive_wake(self, now_ts: float, force: bool = False) -> None:
        if not force and (now_ts - self._last_adaptive_ts) < 4.0:
            return
        self._last_adaptive_ts = now_ts
        if not self._wake_number_eid:
            return
        reqs = [
            self._ha_get(f"/api/states/{DEFAULT_MEDIA_PLAYER}"),
            self._ha_get("/api/states/switch.televizor"),
            self._ha_get(f"/api/states/{DEFAULT_SATELLITE}"),
        ]
        if self._mass_mp_eid and self._mass_mp_eid != DEFAULT_MEDIA_PLAYER:
            reqs.append(self._ha_get(f"/api/states/{self._mass_mp_eid}"))
        res_list = await asyncio.gather(*reqs)
        sat_st = res_list[2]
        if not force and isinstance(sat_st, dict) and sat_st.get("state") in ("listening", "processing", "responding"):
            return
        mp_states = [res_list[0], *(res_list[3:] if len(res_list) > 3 else [])]
        tv_st = res_list[1]
        playing = bool((yt_music.active and not yt_music.paused) or any(self._is_music_playback(st) for st in mp_states))
        tv_on = isinstance(tv_st, dict) and tv_st.get("state") == "on"
        cinema_on = self.is_cinema_active()
        self.is_music_playing = playing
        if not force and self.db.get_setting("adaptive_wake_enabled", "1") != "1":
            return
        try:
            base_cut = max(55, min(98, int(float(self.db.get_setting("wake_base_cutoff", "92") or 92))))
            music_cut = max(55, min(95, int(float(self.db.get_setting("wake_music_cutoff", "86") or 86))))
            cinema_cut = max(90, min(98, int(float(self.db.get_setting("wake_cinema_cutoff", "96") or 96))))
        except ValueError:
            base_cut, music_cut, cinema_cut = 92, 86, 96

        target: int | None = None
        if cinema_on or tv_on:
            self._music_stopped_since = 0.0
            target = cinema_cut
        elif playing:
            self._music_stopped_since = 0.0
            target = music_cut
        else:
            if self._music_stopped_since == 0.0:
                self._music_stopped_since = now_ts
            if force or (now_ts - self._music_stopped_since) >= 6.0:
                target = max(base_cut, 95) if self.is_night_active() else base_cut

        if target is not None and (force or self._last_adaptive_cutoff != target):
            res = await self._ha_post(
                "/api/services/number/set_value",
                {"entity_id": self._wake_number_eid, "value": target},
            )
            if res is not None:
                self._last_adaptive_cutoff = target
                self.current_wake_cutoff = target
                _LOGGER.info(
                    "Adaptive wake threshold -> %d%% (cinema=%s, tv=%s, music=%s)",
                    target, cinema_on, tv_on, playing,
                )

    async def _tick_guard(self, now_ts: float) -> None:
        if self.db.get_setting("guard_mode", "0") != "1":
            self._noise_hits = 0
            return
        if self._vacuum_busy:
            self._noise_hits = 0
            return
        noise_st, sat_st = await asyncio.gather(
            self._ha_get("/api/states/sensor.dzharvis_kolonka_test_uroven_shuma_v_komnate"),
            self._ha_get(f"/api/states/{DEFAULT_SATELLITE}"),
        )
        if not noise_st or noise_st.get("state") in ("unavailable", "unknown", None):
            return
        if sat_st and sat_st.get("state") != "idle":
            self._noise_hits = 0
            return
        try:
            ndb = float(noise_st["state"])
        except (TypeError, ValueError):
            return
        self.latest_noise_db = round(ndb, 1)
        try:
            thr_db = float(self.db.get_setting("guard_threshold_db", "-38.0") or -38.0)
        except ValueError:
            thr_db = -38.0
        if ndb >= thr_db:
            self._noise_hits += 1
            sharp_spike = ndb >= (thr_db + 4.0)
            if (sharp_spike or self._noise_hits >= 2) and (now_ts - self._last_alert_ts.get("guard_noise", 0)) >= 60:
                self._last_alert_ts["guard_noise"] = now_ts
                self._noise_hits = 0
                _LOGGER.warning("Acoustic Guard triggered: %.1f dBFS (threshold %.1f dBFS)", ndb, thr_db)
                asyncio.create_task(self.pulse_wled_alert((255, 0, 0), flashes=3))
                ok, reason = await self.send_telegram(
                    f"🚨 Акустическая охрана: в комнате зафиксирован громкий звук ({ndb:.1f} dBFS, порог {thr_db:.0f} dBFS)."
                )
                if not ok:
                    _LOGGER.warning("Acoustic Guard Telegram send failed: %s", reason)
        else:
            self._noise_hits = 0

    async def _tick_focus(self, now: datetime, now_ts: float) -> None:
        raw = self.db.get_setting("focus_until_ts", "0") or "0"
        try:
            until_ts = float(raw)
        except ValueError:
            until_ts = 0.0
        if until_ts <= 0 or until_ts > now_ts:
            return
        label = (self.db.get_setting("focus_label", "") or "").strip()
        sat = self.db.get_setting("focus_sat", DEFAULT_SATELLITE) or DEFAULT_SATELLITE
        mp = self.db.get_setting("focus_mp", DEFAULT_MEDIA_PLAYER) or DEFAULT_MEDIA_PLAYER
        pomo_phase = (self.db.get_setting("focus_pomodoro", "") or "").strip()

        if pomo_phase == "work":
            self.db.set_setting("focus_pomodoro", "break")
            self.db.set_setting("focus_until_ts", str(now_ts + 300))
            msg = "Помодоро завершён, сэр. Время пятиминутного перерыва."
            asyncio.create_task(self.pulse_wled_alert(rgb=(40, 220, 80), flashes=2))
            asyncio.create_task(self.push_oled_toast("ПЕРЕРЫВ 5М", 4500))
            asyncio.create_task(
                self.prerender_f5_phrase(
                    "Пятиминутный перерыв окончен. Если готовы к следующему циклу — скажите «запусти помодоро»."
                )
            )
            if not self.is_night_active(now) and not self.is_cinema_active():
                await self._announce_with_optional_volume(sat, mp, message=msg)
            else:
                await self.send_telegram(msg)
            return

        self.db.set_setting("focus_until_ts", "0")
        self.db.set_setting("focus_label", "")
        self.db.set_setting("focus_pomodoro", "")
        if pomo_phase == "break":
            msg = "Пятиминутный перерыв окончен. Если готовы к следующему циклу — скажите «запусти помодоро»."
            asyncio.create_task(self.pulse_wled_alert(rgb=(60, 150, 255), flashes=2))
            asyncio.create_task(self.push_oled_toast("РАБОТА!", 4000))
        else:
            lbl_part = f" («{label}»)" if label else ""
            msg = f"Время фокуса вышло{lbl_part}. Можно сделать небольшой перерыв."
        missed = self.db.list_deferred_notifications(only_undelivered=True)
        if missed:
            self.db.mark_deferred_delivered([x["id"] for x in missed])
            msg += " За время работы приходило: " + "; ".join(x["text"] for x in missed[:3]) + "."
        if not self.is_night_active(now) and not self.is_cinema_active():
            await self._announce_with_optional_volume(sat, mp, message=msg)
        else:
            await self.send_telegram(msg)

    async def _loop(self) -> None:
        _LOGGER.info("Jarvis scheduler started")
        while not self._stop_event.is_set():
            try:
                now = datetime.now()
                # 1. Due reminders
                for rem in self.db.get_due_reminders():
                    self.db.mark_reminder_fired(rem["id"])
                    asyncio.create_task(self._fire_reminder(rem))

                # 1b. Due delayed HA actions
                for act in self.db.get_due_scheduled_actions():
                    self.db.mark_scheduled_action_done(act["id"])
                    asyncio.create_task(self._execute_scheduled_action(act))

                # 2. Due alarms
                hhmm = now.strftime("%H:%M")
                day_str = str(now.weekday())
                fired_key = now.strftime("%Y-%m-%d %H:%M")
                for al in self.db.list_alarms(only_enabled=True):
                    if al["time_hhmm"] != hhmm:
                        continue
                    if al["last_fired_key"] == fired_key:
                        continue
                    wds = [x for x in al["weekdays"].split(",") if x]
                    if wds and day_str not in wds:
                        continue
                    keep_enabled = bool(wds)
                    self.db.mark_alarm_fired(al["id"], fired_key, keep_enabled=keep_enabled)
                    _LOGGER.info("Triggering alarm #%s at %s", al["id"], fired_key)
                    self._ring_task = asyncio.create_task(self._ring_alarm_loop(al))
                # 2c. Adaptive Display Brightness & Volume Schedule (transitions once per phase)
                if self.db.get_setting("adaptive_disp_enabled", "0") == "1":
                    try:
                        ns = (self.db.get_setting("adaptive_disp_night_start", "23:30") or "23:30").split(":")
                        ne = (self.db.get_setting("adaptive_disp_night_end", "07:30") or "07:30").split(":")
                        cur_m = now.hour * 60 + now.minute
                        s_m = int(ns[0]) * 60 + int(ns[1])
                        e_m = int(ne[0]) * 60 + int(ne[1])
                        is_night = (cur_m >= s_m or cur_m < e_m) if s_m > e_m else (s_m <= cur_m < e_m)
                        phase = "night" if is_night else "day"
                        if self.db.get_setting("adaptive_disp_last_phase", "") != phase:
                            bri = max(0, min(100, int(float(self.db.get_setting(f"adaptive_disp_{phase}_bri", "20" if is_night else "100")))))
                            vol = max(0, min(100, int(float(self.db.get_setting(f"adaptive_disp_{phase}_vol", "30" if is_night else "50")))))
                            self.db.set_setting("adaptive_disp_last_phase", phase)
                            _LOGGER.info("Adaptive display phase -> %s (bri=%d%%, vol=%d%%)", phase, bri, vol)
                            asyncio.create_task(self._ha_post("/api/services/number/set_value", {"entity_id": "number.dzharvis_kolonka_test_iarkost_displeia", "value": bri}))
                            asyncio.create_task(self._ha_post("/api/services/number/set_value", {"entity_id": "number.dzharvis_kolonka_test_gromkost_kolonki", "value": vol}))
                    except Exception as _ade:
                        _LOGGER.debug("adaptive display tick error: %s", _ade)

                # 2b. Cron Voice Routines ("каждый день в HH:MM ...")
                for rt in self.db.list_routines(only_enabled=True):
                    if rt.get("trigger_type") != "cron":
                        continue
                    if rt.get("last_fired_key") == fired_key:
                        continue
                    try:
                        spec = json.loads(rt.get("trigger_json") or "{}")
                    except ValueError:
                        continue
                    if spec.get("hhmm") != hhmm:
                        continue
                    wds = [x for x in str(spec.get("weekdays") or "").split(",") if x]
                    if wds and day_str not in wds:
                        continue
                    self.db.mark_routine_fired(rt["id"], fired_key)
                    _LOGGER.info("Executing cron routine #%s: %s", rt["id"], rt["action_text"])
                    asyncio.create_task(self.execute_routine(rt))

                # 3. Sleep timer fade & stop + Focus timer + Acoustic Guard + Quiet Wake Sync + Butler poll (20s)
                now_ts = time.time()
                await self._tick_sleep_timer(now_ts)
                await self._tick_focus(now, now_ts)
                await self._tick_guard(now_ts)
                await self._tick_adaptive_wake(now_ts)
                await yt_music.tick_auto_advance(self, self.db)
                night_now = self.is_night_active(now)
                await self.sync_quiet_wake(night_now)
                await self.sync_tts_mood(night_now, self.is_cinema_active())
                await self._tick_f5_prerender(now_ts)
                if (now_ts - self._last_butler_ts) >= 20.0:
                    self._last_butler_ts = now_ts
                    asyncio.create_task(self._tick_butler(now, now_ts))
            except Exception as e:
                _LOGGER.warning("Scheduler tick error: %s", e)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                pass
