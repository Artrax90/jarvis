"""Dedicated two-way Telegram bot gateway for Jarvis Brain (text + voice via Wyoming GigaAM -> HA/Jarvis)."""

import asyncio
import json
import logging
import os
import struct
import time

import aiohttp

from .features_ext import broadcast_tts_text, convert_and_broadcast_audio
from .scheduler import JarvisScheduler
from .server_inspector import inspect_remote_server, parse_server_intent

_LOGGER = logging.getLogger("jarvis_brain.tg_gateway")


async def _stt_pcm_wyoming(pcm: bytes, host: str | None = None, port: int | None = None) -> str:
    """Send 16kHz 16-bit mono PCM directly to Wyoming STT (GigaAM) and return transcript."""
    stt_host = host or os.environ.get("WYOMING_UPSTREAM_HOST", "127.0.0.1")
    stt_port = port or int(os.environ.get("WYOMING_UPSTREAM_PORT", "10305"))
    reader, writer = await asyncio.open_connection(stt_host, stt_port)
    try:
        async def _send_evt(etype: str, data: dict | None = None, payload: bytes = b"") -> None:
            hdr: dict = {"type": etype}
            if data is not None:
                hdr["data"] = data
            if payload:
                hdr["payload_length"] = len(payload)
            writer.write((json.dumps(hdr, ensure_ascii=False) + "\n").encode("utf-8"))
            if payload:
                writer.write(payload)

        await _send_evt("transcribe", {"language": "ru"})
        await _send_evt("audio-start", {"rate": 16000, "width": 2, "channels": 1})
        for off in range(0, len(pcm), 4096):
            await _send_evt("audio-chunk", {"rate": 16000, "width": 2, "channels": 1}, pcm[off : off + 4096])
        await _send_evt("audio-stop")
        await writer.drain()

        while True:
            line = await asyncio.wait_for(reader.readline(), timeout=20.0)
            if not line:
                break
            hdr = json.loads(line.decode("utf-8"))
            dlen = int(hdr.get("data_length") or 0)
            plen = int(hdr.get("payload_length") or 0)
            if dlen:
                d_bytes = await reader.readexactly(dlen)
                extra = json.loads(d_bytes.decode("utf-8"))
                hdr.setdefault("data", {}).update(extra)
            if plen:
                await reader.readexactly(plen)
            if hdr.get("type") == "transcript":
                return str((hdr.get("data") or {}).get("text") or "").strip()
            if hdr.get("type") == "error":
                break
        return ""
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def _ogg_to_pcm16(ogg_bytes: bytes) -> bytes:
    """Decode Telegram OGG/Opus voice message to 16kHz mono s16le PCM using ffmpeg."""
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-i", "pipe:0", "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await asyncio.wait_for(proc.communicate(ogg_bytes), timeout=15.0)
    return out or b""


async def _ask_ha_jarvis(text: str, conv_id: str, scheduler: JarvisScheduler) -> str:
    """Route a message through Home Assistant conversation agent (configured in Web UI)."""
    return await scheduler.call_ha_conversation(text, conv_id)


class JarvisTelegramGateway:
    def __init__(self, scheduler: JarvisScheduler) -> None:
        self.scheduler = scheduler
        self.db = scheduler.db
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self._offset = 0
        self._await_intercom_voice: set[str] = set()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def _quick_keyboard(self) -> dict:
        n_lbl = "🌙 Ночь: ВКЛ" if self.scheduler.is_night_active() else "🌙 Ночь: ВЫКЛ"
        d_lbl = "🔕 DND: ВКЛ" if self.scheduler.is_dnd_active() else "🔔 DND: ВЫКЛ"
        return {
            "inline_keyboard": [
                [
                    {"text": "☀️ Брифинг", "callback_data": "j:briefing"},
                    {"text": "🛒 Покупки", "callback_data": "j:shopping"},
                    {"text": "📊 Статус", "callback_data": "j:status"},
                ],
                [
                    {"text": n_lbl, "callback_data": "j:toggle_night"},
                    {"text": d_lbl, "callback_data": "j:toggle_dnd"},
                ],
            ]
        }

    async def _tg_api(self, session: aiohttp.ClientSession, tok: str, method: str, payload: dict | None = None) -> dict | None:
        url = f"https://api.telegram.org/bot{tok}/{method}"
        try:
            async with session.post(url, json=payload or {}) as resp:
                if resp.status < 300:
                    return await resp.json()
                txt = await resp.text()
                _LOGGER.warning("TG %s -> %s: %s", method, resp.status, txt[:180])
        except Exception as e:
            _LOGGER.debug("TG %s err: %s", method, e)
        return None

    async def _handle_text(self, session: aiohttp.ClientSession, tok: str, chat_id: str, text: str) -> None:
        t = text.strip()
        low = t.lower()

        if low in ("/start", "/menu", "меню"):
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": (
                    "🤖 Джарвис на связи (единая память + умный дом + будильники).\n"
                    "Пишите или отправляйте голосовые сообщения обычными фразами.\n\n"
                    "Быстрые команды:\n"
                    "• /briefing — утренняя сводка\n"
                    "• /shopping — список покупок\n"
                    "• /say <текст> — сказать голосом Джарвиса через колонку\n"
                    "• /intercom — следующее голосовое прозвучит дома вашим голосом\n"
                    "• /guard — вкл/выкл акустическую охрану\n"
                    "• /routines — список голосовых правил\n"
                    "• /servers — сохранённые SSH-серверы\n"
                    "• /night · /dnd — режимы тишины"
                ),
                "reply_markup": self._quick_keyboard(),
            })
            return

        if low.startswith("/say "):
            msg_say = t[5:].strip()
            if msg_say:
                await broadcast_tts_text(msg_say, self.scheduler)
                await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": f"📢 Озвучил дома: «{msg_say}»"})
            return

        m_say = re.match(r"^(?:скажи\s+(?:дома|в\s+зале|через\s+колонку)|объяви(?:\s+дома)?)\s*[:,-]?\s+(.+)$", t, re.IGNORECASE)
        if m_say:
            msg_say = m_say.group(1).strip()
            await broadcast_tts_text(msg_say, self.scheduler)
            await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": f"📢 Озвучил дома: «{msg_say}»"})
            return

        if low == "/intercom":
            self._await_intercom_voice.add(chat_id)
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": "🎙 Отправьте голосовое сообщение — оно прозвучит прямо через домашнюю колонку вашим голосом.",
            })
            return

        if low == "/guard":
            nxt = self.db.get_setting("guard_mode", "0") != "1"
            self.db.set_setting("guard_mode", "1" if nxt else "0")
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": "🛡 Акустическая охрана дома ВКЛЮЧЕНА." if nxt else "🔓 Акустическая охрана дома ВЫКЛЮЧЕНА.",
            })
            return

        if low == "/routines":
            rts = self.db.list_routines()
            if not rts:
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": chat_id,
                    "text": "Голосовых сценариев пока нет. Пример: «Каждый будний день в 08:30 включи радио».",
                })
                return
            lines = ["⚡ Голосовые сценарии:"]
            for rt in rts:
                st = "✅" if rt["enabled"] else "⏸"
                lines.append(f"{st} {rt['title']} → {rt['action_text']}")
            await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": "\n".join(lines)})
            return

        if low.startswith("/calendar"):
            arg = t[9:].strip()
            if not arg:
                cur = self.db.get_setting("calendar_ics_url", "") or "не задан"
                await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": f"Текущий ICS-календарь: {cur}"})
                return
            val = "" if arg.lower() in ("off", "clear", "удалить", "нет") else arg
            self.db.set_setting("calendar_ics_url", val)
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": "✅ Календарь сохранён для утреннего брифинга." if val else "🗑 ICS-календарь очищен.",
            })
            return

        if low == "/night":
            nxt = not self.scheduler.is_night_active()
            self.db.set_setting("night_mode_manual", "1" if nxt else "0")
            if not nxt:
                self.db.set_setting("night_mode_auto", "0")
            await self.scheduler.sync_quiet_wake(self.scheduler.is_night_active())
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": "🌙 Ночной режим включён." if self.scheduler.is_night_active() else "☀️ Ночной режим выключен.",
                "reply_markup": self._quick_keyboard(),
            })
            return

        if low == "/dnd":
            nxt = not self.scheduler.is_dnd_active()
            if nxt:
                self.db.set_setting("dnd_off_override", "0")
                self.db.set_setting("dnd_manual", "1")
            else:
                self.db.set_setting("dnd_manual", "0")
                self.db.set_setting("dnd_until_ts", "0")
                self.db.set_setting("focus_until_ts", "0")
                self.db.set_setting("cinema_mode", "0")
                self.db.set_setting("dnd_off_override", "1")
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": "🔕 DND включён." if self.scheduler.is_dnd_active() else "🔔 DND выключен.",
                "reply_markup": self._quick_keyboard(),
            })
            return

        if low in ("/servers", "серверы"):
            srvs = self.db.list_managed_servers()
            if not srvs:
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": chat_id,
                    "text": (
                        "🖥 Сохранённых SSH-серверов пока нет.\n"
                        "Напишите так: «У меня есть сервер 10.0.0.10, логин root, пароль ..., сходи посмотри что с ним» — и я сохраню его зашифрованным и проверю."
                    ),
                })
                return
            lines = ["🖥 Ваши серверы (SSH):"]
            kb = []
            for s in srvs:
                st_ic = "🟢" if s["last_status"] == "ok" else ("🟡" if s["last_status"] == "warn" else "⚪")
                lines.append(f"{st_ic} {s['name']} — {s['username']}@{s['host']}:{s['port']}")
                kb.append([{"text": f"🔍 Проверить {s['name']}", "callback_data": f"j:srv:{s['id']}"}])
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": "\n".join(lines),
                "reply_markup": {"inline_keyboard": kb},
            })
            return

        srv_intent = parse_server_intent(t)
        if srv_intent is not None:
            await self._tg_api(session, tok, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
            act = srv_intent.get("action")
            if act in ("add", "add_and_check"):
                host = str(srv_intent.get("host") or "").strip()
                if not host:
                    await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": "Укажите IP или домен сервера."})
                    return
                srv_row = self.db.upsert_managed_server(
                    name=str(srv_intent.get("name") or host),
                    host=host,
                    username=str(srv_intent.get("username") or "root"),
                    secret=str(srv_intent.get("password") or ""),
                    port=int(srv_intent.get("port") or 22),
                )
                if act == "add":
                    await self._tg_api(session, tok, "sendMessage", {
                        "chat_id": chat_id,
                        "text": f"✅ Сервер «{srv_row['name']}» ({srv_row['username']}@{srv_row['host']}:{srv_row['port']}) сохранён (секрет зашифрован).",
                        "reply_markup": self._quick_keyboard(),
                    })
                    return
                srv = self.db.get_managed_server_with_secret(srv_row["id"])
            else:
                target = str(srv_intent.get("target") or "").strip()
                all_srvs = self.db.list_managed_servers()
                srv = self.db.get_managed_server_with_secret(target) if target else (
                    self.db.get_managed_server_with_secret(all_srvs[0]["id"]) if len(all_srvs) == 1 else None
                )
                if not srv:
                    hint = (
                        f"Уточните сервер: {', '.join(s['name'] for s in all_srvs)}"
                        if all_srvs
                        else "Сервер ещё не сохранён. Напишите: «У меня есть сервер 10.0.0.10, логин root, пароль ...»."
                    )
                    await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": hint})
                    return

            if srv:
                res = await inspect_remote_server(
                    srv["host"], srv["port"], srv["username"], srv["secret"], srv["auth_type"], srv["name"]
                )
                self.db.update_managed_server_check(srv["id"], res["status"], res["spoken_summary"])
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": chat_id,
                    "text": res["detailed_report"],
                    "reply_markup": self._quick_keyboard(),
                })
                return

        mapped = {
            "/briefing": "утренний брифинг",
            "/shopping": "что в списке покупок",
            "/status": "статус сервера",
        }.get(low, t)

        await self._tg_api(session, tok, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
        reply = await _ask_ha_jarvis(mapped, f"tg_jarvis_{chat_id}", self.scheduler)
        await self._tg_api(session, tok, "sendMessage", {
            "chat_id": chat_id,
            "text": reply,
            "reply_markup": self._quick_keyboard(),
        })

    async def _handle_voice(self, session: aiohttp.ClientSession, tok: str, chat_id: str, voice: dict) -> None:
        fid = voice.get("file_id")
        if not fid:
            return
        await self._tg_api(session, tok, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
        f_info = await self._tg_api(session, tok, "getFile", {"file_id": fid})
        fpath = ((f_info or {}).get("result") or {}).get("file_path")
        if not fpath:
            await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": "Не удалось скачать голосовое сообщение."})
            return
        async with session.get(f"https://api.telegram.org/file/bot{tok}/{fpath}") as resp:
            if resp.status >= 300:
                return
            ogg = await resp.read()
        if chat_id in self._await_intercom_voice:
            self._await_intercom_voice.discard(chat_id)
            res = await convert_and_broadcast_audio(ogg, self.scheduler)
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": "📢 Голосовое сообщение воспроизведено дома!" if res.get("ok") else f"Ошибка: {res.get('error')}",
                "reply_markup": self._quick_keyboard(),
            })
            return
        try:
            pcm = await _ogg_to_pcm16(ogg)
            transcript = await _stt_pcm_wyoming(pcm) if pcm else ""
        except Exception as e:
            _LOGGER.warning("Voice STT failed: %s", e)
            transcript = ""
        if not transcript:
            await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": "Не удалось разобрать голосовое сообщение."})
            return
        reply = await _ask_ha_jarvis(transcript, f"tg_jarvis_{chat_id}", self.scheduler)
        await self._tg_api(session, tok, "sendMessage", {
            "chat_id": chat_id,
            "text": f"🎤 «{transcript}»\n\n{reply}",
            "reply_markup": self._quick_keyboard(),
        })

    async def _handle_callback(self, session: aiohttp.ClientSession, tok: str, cb: dict) -> None:
        cid = str((cb.get("message") or {}).get("chat", {}).get("id") or "")
        _, allowed_cid = self.scheduler.get_telegram_credentials()
        if not cid or cid != allowed_cid:
            return
        data = str(cb.get("data") or "")
        await self._tg_api(session, tok, "answerCallbackQuery", {"callback_query_id": cb.get("id")})
        cmd_map = {
            "j:briefing": "/briefing",
            "j:shopping": "/shopping",
            "j:status": "/status",
            "j:toggle_night": "/night",
            "j:toggle_dnd": "/dnd",
        }
        if data.startswith("j:srv:"):
            sid = data.split("j:srv:", 1)[1].strip()
            srv = self.db.get_managed_server_with_secret(sid)
            if srv:
                await self._tg_api(session, tok, "sendChatAction", {"chat_id": cid, "action": "typing"})
                res = await inspect_remote_server(
                    srv["host"], srv["port"], srv["username"], srv["secret"], srv["auth_type"], srv["name"]
                )
                self.db.update_managed_server_check(srv["id"], res["status"], res["spoken_summary"])
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": cid,
                    "text": res["detailed_report"],
                    "reply_markup": self._quick_keyboard(),
                })
            return
        if data in cmd_map:
            await self._handle_text(session, tok, cid, cmd_map[data])

    async def _poll_loop(self) -> None:
        _LOGGER.info("Jarvis two-way Telegram gateway started")
        webhook_cleared_tok = ""
        timeout = aiohttp.ClientTimeout(total=35)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            while not self._stop_event.is_set():
                tok, allowed_cid = self.scheduler.get_telegram_credentials()
                if not tok or not allowed_cid:
                    await asyncio.sleep(10)
                    continue
                if tok != webhook_cleared_tok:
                    await self._tg_api(session, tok, "deleteWebhook", {"drop_pending_updates": False})
                    webhook_cleared_tok = tok
                try:
                    res = await self._tg_api(session, tok, "getUpdates", {
                        "offset": self._offset,
                        "timeout": 25,
                        "allowed_updates": ["message", "callback_query"],
                    })
                    for upd in (res or {}).get("result") or []:
                        self._offset = max(self._offset, int(upd["update_id"]) + 1)
                        if "callback_query" in upd:
                            await self._handle_callback(session, tok, upd["callback_query"])
                            continue
                        msg = upd.get("message") or {}
                        cid = str((msg.get("chat") or {}).get("id") or "")
                        if cid != allowed_cid:
                            continue
                        if msg.get("text"):
                            await self._handle_text(session, tok, cid, msg["text"])
                        elif msg.get("voice"):
                            await self._handle_voice(session, tok, cid, msg["voice"])
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    _LOGGER.debug("TG poll error: %s", e)
                    await asyncio.sleep(3)
