"""Dedicated two-way Telegram bot gateway for Jarvis Brain (text + voice via Wyoming GigaAM -> HA/Jarvis)."""

import asyncio
import base64
import json
import logging
import os
import re
import struct
import time

import aiohttp

from .features_ext import broadcast_tts_text, convert_and_broadcast_audio
from .memory_ai import GEMINI_API_KEY, GEMINI_PROXY
from .scheduler import HA_AGENT_ID, HA_TOKEN, HA_URL, JarvisScheduler
from .server_inspector import inspect_remote_server, parse_server_intent

_LOGGER = logging.getLogger("jarvis_brain.tg_gateway")


async def _stt_pcm_wyoming(pcm: bytes, host: str = "127.0.0.1", port: int = 10305) -> str:
    """Send 16kHz 16-bit mono PCM directly to Wyoming STT (GigaAM) and return transcript."""
    reader, writer = await asyncio.open_connection(host, port)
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


async def _ask_ha_jarvis(text: str, conv_id: str) -> str:
    """Route a message through Home Assistant conversation.dzharvis (which includes jarvis-brain + smart home)."""
    headers = {"Authorization": f"Bearer {HA_TOKEN}", "Content-Type": "application/json"}
    payload = {
        "text": text,
        "language": "ru",
        "agent_id": HA_AGENT_ID,
        "conversation_id": conv_id,
    }
    timeout = aiohttp.ClientTimeout(total=45)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(f"{HA_URL}/api/conversation/process", json=payload, headers=headers) as resp:
            if resp.status >= 300:
                body = await resp.text()
                _LOGGER.warning("HA conversation/process %s: %s", resp.status, body[:200])
                return "Не удалось связаться с ядром Джарвиса в Home Assistant."
            data = await resp.json()
            speech = (
                ((data.get("response") or {}).get("speech") or {}).get("plain") or {}
            ).get("speech", "")
            return str(speech or "Готово, сэр.").strip()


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

        if low in ("/routines", "автоматизации", "сценарии", "рутины"):
            await self._send_routines_menu(session, tok, chat_id)
            return

        if low.startswith("/routine "):
            arg_rt = t[9:].strip()
            if arg_rt.lower().startswith(("add ", "добавь ")):
                rule_txt = arg_rt.split(" ", 1)[1].strip()
            else:
                rule_txt = arg_rt
            from .features_ext import create_voice_routine

            res_rt = await create_voice_routine(rule_txt, self.db, self.scheduler)
            if res_rt:
                await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": f"✅ {res_rt['speech']}"})
                await self._send_routines_menu(session, tok, chat_id)
            else:
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": chat_id,
                    "text": (
                        "Не удалось распознать правило. Примеры:\n"
                        "• /routine если я сказал «пора спать», то выключи свет и включи ночник на 20 минут\n"
                        "• /routine каждый будний день в 08:30 включи радио"
                    ),
                })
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
                        "Напишите так: «У меня есть сервер 192.168.1.50, логин root, пароль ..., сходи посмотри что с ним» — и я сохраню его зашифрованным и проверю."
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
                        else "Сервер ещё не сохранён. Напишите: «У меня есть сервер 192.168.1.50, логин root, пароль ...»."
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

        # Active step-by-step credential wizard (логин -> пароль -> API-ключ Да/Нет)
        try:
            from .assistant_ext import run_ssh_command
            from .infra_agent import handle_cred_wizard_text

            wiz_res = await handle_cred_wizard_text(t, self.db, self.scheduler, run_ssh_command)
            if wiz_res is not None:
                reply_txt = str(wiz_res.get("reply") or "").strip()
                if reply_txt:
                    await self._tg_api(session, tok, "sendMessage", {
                        "chat_id": chat_id,
                        "text": reply_txt,
                        "reply_markup": self._quick_keyboard(),
                    })
                return
        except Exception as e:
            _LOGGER.warning("tg cred wizard text failed: %s", e)

        # Preserve exact casing for service credentials / API keys sent via Telegram
        try:
            from .infra_agent import parse_save_cred_intent

            cred_spec = parse_save_cred_intent(t)
            if cred_spec:
                self.db.upsert_infra_cred(cred_spec["service"], cred_spec["username"], cred_spec["secret"])
                if cred_spec["username"] == "api_key":
                    msg_ok = f"✅ Сохранил API-ключ для «{cred_spec['service']}» (регистр сохранён). Теперь напиши «попробуй ещё раз» — я подставлю его автоматически."
                else:
                    msg_ok = f"✅ Сохранил доступ для «{cred_spec['service']}» (логин: {cred_spec['username']}, регистр пароля сохранён). Теперь напиши «попробуй ещё раз» — я подставлю его автоматически."
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": chat_id,
                    "text": msg_ok,
                    "reply_markup": self._quick_keyboard(),
                })
                return
        except Exception as e:
            _LOGGER.warning("tg cred intercept failed: %s", e)

        # Direct clean formatting in Telegram for server status / containers / URLs / credentials (bypasses HA TTS wordification!)
        if re.search(
            r"\b(?:что\s+с(?:о\s+всеми)?\s+сервер\w*|температур\w*\s+(?:у\s+|на\s+)?сервер\w*|статус\s+(?:всех\s+)?сервер\w*|состояни\w*\s+(?:всех\s+)?сервер\w*|как\s+(?:там\s+)?(?:все\s+)?сервер\w*|"
            r"сводк\w*\s+по\s+(?:всем\s+)?(?:сервер\w*|ним)|что\s+у\s+них\s+с\s+(?:нагрузк\w*|памят\w*|диск\w*|температур\w*)|покажи\s+все\s+сервер\w*|"
            r"список\s+(?:всех\s+)?контейнер\w*|все\s+контейнер\w*|какие\s+контейнер\w*|покажи\s+(?:все\s+)?контейнер\w*|что\s+(?:установлено|запущено|крутится)\s+в\s+докер\w*|что\s+за\s+контейнер\w*|"
            r"на\s+каком\s+(?:адресе|порту|хосте|сервере)|какой\s+(?:у\s+нас\s+|локальный\s+)?(?:адрес|url|порт|линк)|"
            r"(?:логин|пароль|доступ\w*)\s+(?:от|для|к|в|на|у))\b",
            mapped.lower().replace("ё", "е"),
        ):
            try:
                from .assistant_ext import handle_fast_local_intent

                fast_res = await handle_fast_local_intent(
                    mapped,
                    mapped.lower(),
                    self.db,
                    self.scheduler,
                    sp_name="Сергей",
                    sp_role="owner",
                    conversation_id=f"tg_jarvis_{chat_id}",
                )
                if fast_res and fast_res.get("route") in (
                    "server_health_all",
                    "server_health_ha",
                    "server_health_prom",
                    "server_health_ssh",
                    "server_health_unreachable",
                    "docker_containers_list",
                    "infra_service_url_lookup",
                    "infra_cred_lookup",
                ):
                    tg_msg = str(fast_res.get("tg_text") or fast_res.get("speech") or "").strip()
                    if tg_msg:
                        try:
                            self.db.add_turn("user", mapped[:400])
                            self.db.add_turn("model", tg_msg[:600])
                        except Exception:
                            pass
                        await self._tg_api(session, tok, "sendMessage", {
                            "chat_id": chat_id,
                            "text": tg_msg,
                            "reply_markup": self._quick_keyboard(),
                        })
                        return
            except Exception as e:
                _LOGGER.warning("tg pretty fast intent failed: %s", e)

        # Direct Telegram routing to DeepSeek tool-calling DevOps agent (bypasses HA TTS wordification for ANY infra question!)
        try:
            from .assistant_ext import run_ssh_command
            from .devops_agent import run_devops_agent, should_route_to_devops

            if should_route_to_devops(mapped.lower(), self.db):
                await self._tg_api(session, tok, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
                dv_res = await run_devops_agent(mapped, self.db, self.scheduler, run_ssh_command, from_tg=True)
                if dv_res is not None:
                    tg_msg = str(dv_res.get("tg_text") or dv_res.get("speech") or "").strip()
                    if tg_msg:
                        try:
                            self.db.add_turn("user", mapped[:400])
                            self.db.add_turn("model", tg_msg[:600])
                        except Exception:
                            pass
                        await self._tg_api(session, tok, "sendMessage", {
                            "chat_id": chat_id,
                            "text": tg_msg[:3900],
                            "reply_markup": self._quick_keyboard(),
                        })
                        return
        except Exception as e:
            _LOGGER.warning("tg devops_agent failed: %s", e)

        await self._tg_api(session, tok, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
        reply = await _ask_ha_jarvis(mapped, f"tg_jarvis_{chat_id}")
        reply = re.sub(r"\[(?:warm|dry|soft|urgent|curious|cheerful)\]\s*", "", reply or "", flags=re.IGNORECASE).strip()
        await self._tg_api(session, tok, "sendMessage", {
            "chat_id": chat_id,
            "text": reply,
            "reply_markup": self._quick_keyboard(),
        })

    async def _handle_photo(self, session: aiohttp.ClientSession, tok: str, chat_id: str, msg: dict) -> None:
        photos = msg.get("photo") or []
        if not photos:
            return
        fid = photos[-1].get("file_id")
        if not fid:
            return
        caption = str(msg.get("caption") or "").strip()
        await self._tg_api(session, tok, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
        f_info = await self._tg_api(session, tok, "getFile", {"file_id": fid})
        fpath = ((f_info or {}).get("result") or {}).get("file_path")
        if not fpath:
            await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": "Не удалось скачать фото из Telegram."})
            return
        async with session.get(f"https://api.telegram.org/file/bot{tok}/{fpath}") as resp:
            if resp.status >= 300:
                await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": "Ошибка загрузки фото."})
                return
            img_bytes = await resp.read()

        face_match = re.search(
            r"(?:запомни|добавь|сохрани|запиши|обучи)\s+лиц[оа]?\s+[:\-]?\s*(.+)$"
            r"|(?:это|новое)\s+лицо\s+[:\-]?\s*(.+)$"
            r"|^лицо\s+[:\-]?\s*(.+)$",
            caption,
            re.IGNORECASE,
        )
        if face_match:
            raw_name = next((g for g in face_match.groups() if g), "").strip(" .!?,\"'«»")
            vb = getattr(self.scheduler, "vision_bridge", None)
            if not vb:
                await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": "Модуль распознавания лиц (Frigate) не подключён."})
                return
            res = await vb.register_face(raw_name, img_bytes)
            prefix = "✅ " if res.get("ok") else "❌ "
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": prefix + str(res.get("message") or "Готово."),
                "reply_markup": self._quick_keyboard(),
            })
            return

        if not GEMINI_API_KEY:
            await self._tg_api(session, tok, "sendMessage", {"chat_id": chat_id, "text": "Ключ Gemini API не настроен для анализа фото."})
            return

        prompt_txt = (
            f"Ты — Джарвис. Проанализируй изображение и ответь пользователю по-русски чётко и по делу (без лишней воды).\n"
            + (f"Вопрос/подпись пользователя: {caption}" if caption else "Опиши, что на изображении. Если там текст, показания приборов, схема или ошибка — перечисли ключевые цифры и детали.")
        )
        payload = {
            "contents": [{
                "role": "user",
                "parts": [
                    {"text": prompt_txt},
                    {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(img_bytes).decode("ascii")}},
                ],
            }],
            "generationConfig": {"maxOutputTokens": 600, "temperature": 0.2},
        }
        reply = ""
        for model_name in ("gemini-3.5-flash-lite", "gemini-flash-lite-latest"):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}"
            try:
                async with session.post(
                    url,
                    json=payload,
                    proxy=GEMINI_PROXY or None,
                    timeout=aiohttp.ClientTimeout(total=20),
                    headers={"Content-Type": "application/json"},
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                        reply = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                        if reply:
                            break
            except Exception as ex:
                _LOGGER.warning("TG vision (%s) failed: %s", model_name, ex)

        if not reply:
            reply = "Не удалось проанализировать фото, попробуйте чуть позже."
        else:
            try:
                self.db.set_setting(
                    "last_tg_photo_context",
                    json.dumps({"ts": time.time(), "caption": caption, "summary": reply[:700]}, ensure_ascii=False),
                )
                u_turn = f"[Фото в Telegram{': ' + caption if caption else ''}]"
                self.db.add_turn("user", u_turn)
                self.db.add_turn("model", reply[:500])
            except Exception:
                pass

        await self._tg_api(session, tok, "sendMessage", {
            "chat_id": chat_id,
            "text": reply[:3900],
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
        reply = await _ask_ha_jarvis(transcript, f"tg_jarvis_{chat_id}")
        await self._tg_api(session, tok, "sendMessage", {
            "chat_id": chat_id,
            "text": f"🎤 «{transcript}»\n\n{reply}",
            "reply_markup": self._quick_keyboard(),
        })

    async def _send_routines_menu(self, session: aiohttp.ClientSession, tok: str, chat_id: str) -> None:
        rts = self.db.list_routines()
        if not rts:
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": chat_id,
                "text": (
                    "⚡ Автоматизаций пока нет.\n\n"
                    "Создайте прямо здесь обычной фразой:\n"
                    "• «если я сказал «пора спать», то выключи свет, включи ночник на 20 минут и скажи спокойной ночи»\n"
                    "• «каждый будний день в 08:30 включи радио»\n"
                    "Или в веб-интерфейсе на вкладке «Автоматизации»."
                ),
            })
            return
        lines = ["⚡ Автоматизации и сценарии:"]
        kb = []
        for rt in rts[:12]:
            st = "✅" if rt["enabled"] else "⏸"
            ttype = rt.get("trigger_type") or "phrase"
            trig = rt.get("trigger") or {}
            if ttype == "phrase":
                ph_list = trig.get("phrases") or []
                t_info = f"фраза «{ph_list[0]}»" if ph_list else "фраза"
            elif ttype == "cron":
                t_info = f"в {trig.get('hhmm', '--:--')}"
            else:
                t_info = f"{trig.get('entity_id', 'датчик')} → {trig.get('to_state', 'off')}"
            n_steps = len(rt.get("steps") or []) or 1
            lines.append(f"{st} #{rt['id']} {rt['title']} ({t_info}, {n_steps} ш.)\n   → {rt['action_text']}")
            kb.append([
                {"text": f"▶️ #{rt['id']}", "callback_data": f"j:rt_run:{rt['id']}"},
                {"text": "⏸ Выкл" if rt["enabled"] else "▶️ Вкл", "callback_data": f"j:rt_tog:{rt['id']}"},
                {"text": "🗑", "callback_data": f"j:rt_del:{rt['id']}"},
            ])
        lines.append("\nДобавить: просто напишите «если я сказал X, то Y» или /routine <текст>")
        await self._tg_api(session, tok, "sendMessage", {
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "reply_markup": {"inline_keyboard": kb},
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
        if data.startswith("j:cwiz:"):
            has_key = data == "j:cwiz:yes"
            from .assistant_ext import run_ssh_command
            from .infra_agent import handle_cred_wizard_callback

            wiz_res = await handle_cred_wizard_callback(has_key, self.db, self.scheduler, run_ssh_command)
            reply_txt = str(wiz_res.get("reply") or "").strip()
            if reply_txt:
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": cid,
                    "text": reply_txt,
                    "reply_markup": self._quick_keyboard(),
                })
            return
        if data.startswith("j:cfm:"):
            parts = data.split(":", 3)
            if len(parts) == 4:
                approved = parts[2] == "yes"
                token = parts[3].strip()
                from .assistant_ext import execute_confirmed_action

                res_txt = await execute_confirmed_action(token, approved, self.db, self.scheduler)
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": cid,
                    "text": res_txt,
                    "reply_markup": self._quick_keyboard(),
                })
            return
        if data.startswith("j:sk_ok:"):
            sid_s = data.split("j:sk_ok:", 1)[1].strip()
            if sid_s.isdigit():
                sk = self.db.set_skill_enabled(int(sid_s), True)
                if sk:
                    await self._tg_api(session, tok, "sendMessage", {
                        "chat_id": cid,
                        "text": f"✅ Навык «{sk['title']}» (#{sid_s}) одобрен и активирован!",
                    })
                else:
                    await self._tg_api(session, tok, "sendMessage", {"chat_id": cid, "text": "Навык не найден."})
            return

        if data.startswith("j:sk_del:"):
            sid_s = data.split("j:sk_del:", 1)[1].strip()
            if sid_s.isdigit():
                from .skills_engine import delete_skill_file

                slug = self.db.delete_skill_by_id(int(sid_s))
                if slug:
                    delete_skill_file(slug)
                    await self._tg_api(session, tok, "sendMessage", {
                        "chat_id": cid,
                        "text": f"🗑 Навык #{sid_s} (`{slug}`) отклонён и удалён.",
                    })
                else:
                    await self._tg_api(session, tok, "sendMessage", {"chat_id": cid, "text": "Навык не найден."})
            return

        if data.startswith("j:rt_run:"):
            rid_s = data.split("j:rt_run:", 1)[1].strip()
            if rid_s.isdigit():
                rt = self.db.get_routine(int(rid_s))
                if rt:
                    await self._tg_api(session, tok, "sendChatAction", {"chat_id": cid, "action": "typing"})
                    res = await self.scheduler.execute_routine(rt)
                    await self._tg_api(session, tok, "sendMessage", {"chat_id": cid, "text": f"▶️ {res.get('speech', 'Выполнено.')}"})
            return

        if data.startswith("j:rt_tog:"):
            rid_s = data.split("j:rt_tog:", 1)[1].strip()
            if rid_s.isdigit():
                rt = self.db.toggle_routine(int(rid_s))
                if rt:
                    await self._send_routines_menu(session, tok, cid)
            return

        if data.startswith("j:rt_del:"):
            rid_s = data.split("j:rt_del:", 1)[1].strip()
            if rid_s.isdigit():
                ok_d = self.db.delete_routine(int(rid_s))
                await self._tg_api(session, tok, "sendMessage", {
                    "chat_id": cid,
                    "text": f"🗑 Автоматизация #{rid_s} удалена." if ok_d else "Не найдена.",
                })
                if ok_d:
                    await self._send_routines_menu(session, tok, cid)
            return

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
        if data == "j:cam_say":
            await broadcast_tts_text("Кто там? Пожалуйста, представьтесь.", self.scheduler)
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": cid,
                "text": "🔊 Озвучил на колонке: «Кто там? Пожалуйста, представьтесь.»",
            })
            return
        if data == "j:cam_wled":
            await self.scheduler.pulse_wled_alert(rgb=(255, 40, 0), flashes=4)
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": cid,
                "text": "🚨 Запустил тревожный импульс WLED.",
            })
            return
        if data == "j:cam_lights_off":
            await self._tg_api(session, tok, "sendChatAction", {"chat_id": cid, "action": "typing"})
            reply = await _ask_ha_jarvis("выключи весь свет и телевизор", f"tg_jarvis_{cid}")
            await self._tg_api(session, tok, "sendMessage", {
                "chat_id": cid,
                "text": f"💡 {reply}",
                "reply_markup": self._quick_keyboard(),
            })
            return
        if data == "j:cam_snap":
            vb = getattr(self.scheduler, "vision_bridge", None)
            if vb:
                res = await vb.send_snapshot_to_telegram(describe=False)
                if not res.get("ok"):
                    await self._tg_api(session, tok, "sendMessage", {"chat_id": cid, "text": res.get("speech", "Не удалось сделать снимок.")})
            else:
                await self._tg_api(session, tok, "sendMessage", {"chat_id": cid, "text": "Модуль камеры не подключён."})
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
                        elif msg.get("photo"):
                            await self._handle_photo(session, tok, cid, msg)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    _LOGGER.debug("TG poll error: %s", e)
                    await asyncio.sleep(3)
