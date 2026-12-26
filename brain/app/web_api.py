"""Web settings, diagnostics, TTS preview, VLESS/proxy checks, and hardware provisioning helpers."""

import asyncio
import glob
import io
import json
import os
import time
from urllib.parse import parse_qs, unquote, urlparse
import wave

import aiohttp

from .db import JarvisDB
from .scheduler import DEFAULT_MEDIA_PLAYER, DEFAULT_SATELLITE, HA_TOKEN, HA_URL, TG_BOT_TOKEN, TG_CHAT_ID

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_PROXY = os.environ.get("GEMINI_PROXY", "http://127.0.0.1:10809").strip()
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
TTS_HOST = os.environ.get("WYOMING_TTS_HOST", "127.0.0.1").strip()
TTS_PORT = int(os.environ.get("WYOMING_TTS_PORT", "10200"))

SECRET_KEYS = (
    "admin_pin",
    "ha_token",
    "llm_api_key",
    "deepseek_api_key",
    "vless_uri",
    "tg_bot_token",
    "search_api_key",
    "wifi_password",
)

SETTINGS_DEFAULTS: dict[str, object] = {
    "user_name": "Сергей",
    "honorific": "Сэр",
    "city": "Москва",
    "timezone": "Europe/Moscow",
    "ha_url": HA_URL or "http://192.168.1.144",
    "ha_satellite": DEFAULT_SATELLITE,
    "ha_media_player": DEFAULT_MEDIA_PLAYER,
    "ha_weather": "weather.forecast_home_assistant",
    "ha_person": "person.sergey_eremin",
    "ha_todo": "todo.shopping_list",
    "ha_tv": "switch.televizor",
    "ha_climate": "climate.konditsioner_v_zale",
    "ha_vacuum": "vacuum.valera_zemleroinaia_mashina",
    "llm_provider": "gemini",
    "llm_model": "gemini-3.5-flash-lite",
    "llm_base_url": "",
    "llm_fallback": "deepseek:deepseek-chat -> ollama:jarvis-qwen3b:latest",
    "llm_persona": "classic",
    "llm_system_prompt": "",
    "proxy_mode": "external" if GEMINI_PROXY else "direct",
    "proxy_url": GEMINI_PROXY or "http://127.0.0.1:10809",
    "route_llm": True,
    "route_tg": False,
    "route_search": False,
    "stt_engine": "gigaam",
    "stt_lang": "ru",
    "tts_engine": "piper",
    "tts_voice": "baranov",
    "tts_speed": 100,
    "tts_dsp": "jarvis_studio",
    "tg_chat_id": TG_CHAT_ID or "",
    "searxng_url": "http://127.0.0.1:8080",
    "calendar_ics_url": "",
    "wifi_ssid": "",
    "jarvis_host": "192.168.1.141",
    "speaker_board": "ESP32-S3-N16R8",
    "wake_word": "Джарвис",
    "wake_sensitivity": 86,
    "frigate_url": "http://192.168.1.142:5000",
    "go2rtc_url": "http://192.168.1.142:1984",
    "mqtt_host": "192.168.1.142",
    "mqtt_port": 1883,
    "frigate_camera": "avtech",
    "camera_cloud_vision": True,
    "camera_stranger_alerts": False,
    "camera_empty_home_alert": True,
    "ha_offline_ignore": "wled, update., _favorite_current_song, backup_, _sda_disk_, _sda1_disk_, _sda2_disk_, _sda3_disk_, _sda4_disk_, _object_classification, _last_camera",
}

BOOL_KEYS = {"route_llm", "route_tg", "route_search", "camera_cloud_vision", "camera_stranger_alerts", "camera_empty_home_alert"}
INT_KEYS = {"tts_speed", "wake_sensitivity", "mqtt_port"}


def mask_secret(val: str) -> str:
    """Return a masked representation without exposing raw credentials."""
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "••••"
    return f"{s[:4]}••••{s[-4:]}"


def _env_secret_fallback(key: str) -> str:
    if key == "ha_token":
        return HA_TOKEN
    if key == "llm_api_key":
        return GEMINI_API_KEY
    if key == "deepseek_api_key":
        return DEEPSEEK_API_KEY
    if key == "tg_bot_token":
        return TG_BOT_TOKEN
    return ""


def get_effective_secret(db: JarvisDB, key: str, override: str | None = None) -> str:
    """Resolve real secret value from override -> DB -> environment fallback."""
    ov = (override or "").strip()
    if ov and "••••" not in ov:
        return ov
    db_val = (db.get_setting(key, "") or "").strip()
    if db_val:
        return db_val
    return _env_secret_fallback(key)


def get_public_settings(db: JarvisDB) -> dict:
    """Return all UI configuration values with secrets masked."""
    out: dict[str, object] = {}
    for key, default in SETTINGS_DEFAULTS.items():
        raw = db.get_setting(key)
        if raw is None or raw == "":
            out[key] = default
        elif key in BOOL_KEYS:
            out[key] = raw in ("1", "true", "True", "yes")
        elif key in INT_KEYS:
            try:
                out[key] = int(float(raw))
            except ValueError:
                out[key] = default
        else:
            out[key] = raw

    for sk in SECRET_KEYS:
        val = get_effective_secret(db, sk)
        out[f"has_{sk}"] = bool(val)
        out[f"{sk}_masked"] = mask_secret(val) if sk != "admin_pin" else ("••••" if val else "")

    out["wizard_dismissed"] = db.get_setting("wizard_dismissed", "0") == "1"
    return out


def save_public_settings(db: JarvisDB, payload: dict) -> dict:
    """Persist settings updates while preserving untouched masked secrets."""
    for key in SETTINGS_DEFAULTS:
        if key not in payload:
            continue
        val = payload[key]
        if key in BOOL_KEYS:
            db.set_setting(key, "1" if bool(val) else "0")
        elif key in INT_KEYS:
            try:
                db.set_setting(key, str(int(val)))
            except (TypeError, ValueError):
                pass
        else:
            db.set_setting(key, str(val or "").strip())

    if "wizard_dismissed" in payload:
        db.set_setting("wizard_dismissed", "1" if payload["wizard_dismissed"] else "0")

    for sk in SECRET_KEYS:
        if sk not in payload:
            continue
        val = str(payload.get(sk) or "").strip()
        if not val or "••••" in val:
            continue
        db.set_setting(sk, val)

    return get_public_settings(db)


async def test_ha_connection(db: JarvisDB, ha_url: str | None = None, ha_token: str | None = None) -> dict:
    """Verify HA API reachability and return categorized entity lists."""
    base = (ha_url or db.get_setting("ha_url") or HA_URL or "").strip().rstrip("/")
    tok = get_effective_secret(db, "ha_token", ha_token)
    if not base or not tok:
        return {"ok": False, "error": "Укажите URL и токен Home Assistant"}

    headers = {"Authorization": f"Bearer {tok}"}
    t0 = time.monotonic()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as session:
            async with session.get(f"{base}/api/states", headers=headers) as resp:
                if resp.status >= 300:
                    return {"ok": False, "error": f"HA HTTP {resp.status}"}
                states = await resp.json()
    except Exception as e:
        return {"ok": False, "error": str(e)}

    latency_ms = int((time.monotonic() - t0) * 1000)
    entities: dict[str, list[dict[str, str]]] = {
        "satellites": [],
        "weathers": [],
        "persons": [],
        "todos": [],
        "devices": [],
    }
    for st in states if isinstance(states, list) else []:
        eid = str(st.get("entity_id") or "")
        fname = str((st.get("attributes") or {}).get("friendly_name") or eid)
        item = {"entity_id": eid, "name": fname, "state": str(st.get("state") or "")}
        if eid.startswith(("assist_satellite.", "media_player.")):
            entities["satellites"].append(item)
        elif eid.startswith("weather."):
            entities["weathers"].append(item)
        elif eid.startswith("person."):
            entities["persons"].append(item)
        elif eid.startswith("todo."):
            entities["todos"].append(item)
        elif eid.startswith(("switch.", "climate.", "vacuum.", "fan.", "light.")):
            entities["devices"].append(item)

    for bucket in entities.values():
        bucket.sort(key=lambda x: x["entity_id"])

    return {
        "ok": True,
        "latency_ms": latency_ms,
        "states_count": len(states) if isinstance(states, list) else 0,
        "entities": entities,
    }


async def fetch_home_snapshot(db: JarvisDB) -> dict:
    """Fetch compact real-time home summary (weather + active lights/devices) from HA."""
    base = (db.get_setting("ha_url") or HA_URL or "").strip().rstrip("/")
    tok = get_effective_secret(db, "ha_token")
    weather_eid = db.get_setting("ha_weather") or "weather.forecast_home_assistant"
    if not base or not tok:
        return {"ha_online": False, "temperature": None, "condition": "", "active_devices": 0}

    headers = {"Authorization": f"Bearer {tok}"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0)) as session:
            async with session.get(f"{base}/api/states", headers=headers) as resp:
                if resp.status >= 300:
                    return {"ha_online": False, "temperature": None, "condition": "", "active_devices": 0}
                states = await resp.json()
    except Exception:
        return {"ha_online": False, "temperature": None, "condition": "", "active_devices": 0}

    temp = None
    cond = ""
    active_devs = 0
    for st in states if isinstance(states, list) else []:
        eid = str(st.get("entity_id") or "")
        val = str(st.get("state") or "")
        if eid == weather_eid or (temp is None and eid.startswith("weather.")):
            attrs = st.get("attributes") or {}
            temp = attrs.get("temperature")
            cond = val
        elif eid.startswith(("light.", "switch.", "media_player.", "fan.", "climate.")) and val in ("on", "playing", "cool", "heat"):
            active_devs += 1

    return {
        "ha_online": True,
        "temperature": temp,
        "condition": cond,
        "active_devices": active_devs,
        "city": db.get_setting("city") or "Москва",
    }


def parse_vless_uri(uri: str) -> dict:
    """Safely parse metadata from a vless:// link without exposing credentials."""
    raw = (uri or "").strip().splitlines()[0].strip() if uri else ""
    if not raw.lower().startswith("vless://"):
        return {"valid": False, "error": "Ссылка должна начинаться с vless://"}
    p = urlparse(raw)
    qs = parse_qs(p.query)
    if not p.hostname or not p.port:
        return {"valid": False, "error": "Не указан хост или порт сервера"}
    return {
        "valid": True,
        "host": p.hostname,
        "port": p.port,
        "security": (qs.get("security") or ["none"])[0],
        "network": (qs.get("type") or ["tcp"])[0],
        "sni": (qs.get("sni") or [""])[0],
        "remark": unquote(p.fragment or ""),
    }


def _resolve_proxy_for_test(db: JarvisDB, payload: dict) -> str | None:
    mode = str(payload.get("proxy_mode") or db.get_setting("proxy_mode") or "external")
    if mode == "direct":
        return None
    purl = str(payload.get("proxy_url") or db.get_setting("proxy_url") or GEMINI_PROXY or "").strip()
    return purl or None


async def test_proxy_connection(db: JarvisDB, payload: dict) -> dict:
    """Validate VLESS URI metadata and probe live proxy reachability."""
    vless_uri = str(payload.get("vless_uri") or "").strip()
    parsed = None
    if vless_uri and "••••" not in vless_uri:
        parsed = parse_vless_uri(vless_uri)
        if not parsed.get("valid"):
            return {"ok": False, "parsed": parsed, "error": parsed.get("error")}
    else:
        saved_vless = get_effective_secret(db, "vless_uri")
        if saved_vless:
            parsed = parse_vless_uri(saved_vless)

    proxy_url = _resolve_proxy_for_test(db, payload)
    if not proxy_url:
        return {"ok": True, "mode": "direct", "parsed": parsed, "exit_ip": "Direct LAN", "latency_ms": 0}

    t0 = time.monotonic()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as session:
            async with session.get("https://api.ipify.org?format=json", proxy=proxy_url) as resp:
                data = await resp.json()
                exit_ip = str(data.get("ip") or "")
        latency_ms = int((time.monotonic() - t0) * 1000)
        return {"ok": True, "proxy_url": proxy_url, "exit_ip": exit_ip, "latency_ms": latency_ms, "parsed": parsed}
    except Exception as e:
        return {"ok": False, "proxy_url": proxy_url, "parsed": parsed, "error": str(e)}


async def test_llm_connection(db: JarvisDB, payload: dict) -> dict:
    """Send a short health-check prompt to the selected LLM provider."""
    provider = str(payload.get("llm_provider") or db.get_setting("llm_provider") or "gemini").lower()
    model = str(payload.get("llm_model") or db.get_setting("llm_model") or "gemini-3.5-flash-lite").strip()
    if provider == "deepseek":
        api_key = get_effective_secret(db, "deepseek_api_key", str(payload.get("deepseek_api_key") or payload.get("llm_api_key") or ""))
    else:
        api_key = get_effective_secret(db, "llm_api_key", payload.get("llm_api_key"))
    use_proxy = payload.get("route_llm")
    if use_proxy is None:
        use_proxy = db.get_setting("route_llm", "1") == "1"
    # DeepSeek connects directly without requiring Xray proxy
    proxy_url = None if provider == "deepseek" else (_resolve_proxy_for_test(db, payload) if use_proxy else None)

    prompt = "Ответь одной короткой фразой до 6 слов: Система готова к работе."
    t0 = time.monotonic()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12.0)) as session:
            if provider == "gemini":
                if not api_key:
                    return {"ok": False, "error": "Не указан Gemini API Key"}
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                body = {"contents": [{"parts": [{"text": prompt}]}]}
                async with session.post(url, json=body, proxy=proxy_url) as resp:
                    data = await resp.json()
                    if resp.status >= 300:
                        return {"ok": False, "error": data.get("error", {}).get("message") or f"HTTP {resp.status}"}
                    text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            elif provider == "ollama":
                base = (str(payload.get("llm_base_url") or db.get_setting("llm_base_url") or "http://127.0.0.1:11434")).rstrip("/")
                body = {"model": model or "qwen2.5:7b", "prompt": prompt, "stream": False}
                async with session.post(f"{base}/api/generate", json=body) as resp:
                    data = await resp.json()
                    if resp.status >= 300:
                        return {"ok": False, "error": f"Ollama HTTP {resp.status}"}
                    text = str(data.get("response") or "").strip()
            elif provider == "anthropic":
                if not api_key:
                    return {"ok": False, "error": "Не указан Anthropic API Key"}
                headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
                body = {"model": model or "claude-3-5-haiku-latest", "max_tokens": 64, "messages": [{"role": "user", "content": prompt}]}
                async with session.post("https://api.anthropic.com/v1/messages", json=body, headers=headers, proxy=proxy_url) as resp:
                    data = await resp.json()
                    if resp.status >= 300:
                        return {"ok": False, "error": data.get("error", {}).get("message") or f"HTTP {resp.status}"}
                    text = data["content"][0]["text"].strip()
            else:
                if not api_key and provider != "custom":
                    return {"ok": False, "error": "Не указан API Key"}
                base = str(payload.get("llm_base_url") or db.get_setting("llm_base_url") or "").strip().rstrip("/")
                if not base:
                    if provider == "deepseek":
                        base = "https://api.deepseek.com/v1"
                    elif provider == "openrouter":
                        base = "https://openrouter.ai/api/v1"
                    else:
                        base = "https://api.openai.com/v1"
                headers = {"Content-Type": "application/json"}
                if api_key:
                    headers["Authorization"] = f"Bearer {api_key}"
                body = {"model": model or "gpt-4o-mini", "messages": [{"role": "user", "content": prompt}], "max_tokens": 64}
                async with session.post(f"{base}/chat/completions", json=body, headers=headers, proxy=proxy_url) as resp:
                    data = await resp.json()
                    if resp.status >= 300:
                        return {"ok": False, "error": data.get("error", {}).get("message") or f"HTTP {resp.status}"}
                    text = data["choices"][0]["message"]["content"].strip()
        return {"ok": True, "latency_ms": int((time.monotonic() - t0) * 1000), "reply": text, "model": model}
    except Exception as e:
        return {"ok": False, "error": str(e)}


async def synthesize_tts_preview(text: str, voice: str = "jarvis") -> bytes:
    """Synthesize short WAV preview via local Wyoming TTS gateway."""
    reader, writer = await asyncio.open_connection(TTS_HOST, TTS_PORT)
    pcm_chunks: list[bytes] = []
    rate, width, channels = 22050, 2, 1
    try:
        async def _send_evt(etype: str, data: dict | None = None) -> None:
            hdr: dict = {"type": etype}
            if data is not None:
                hdr["data"] = data
            writer.write((json.dumps(hdr, ensure_ascii=False) + "\n").encode("utf-8"))

        await _send_evt("synthesize", {"text": text.strip()[:300], "voice": {"name": voice or "jarvis"}})
        await writer.drain()

        while True:
            line = await asyncio.wait_for(reader.readline(), timeout=20.0)
            if not line:
                break
            hdr = json.loads(line.decode("utf-8"))
            dlen = int(hdr.get("data_length") or 0)
            plen = int(hdr.get("payload_length") or 0)
            if dlen:
                extra = json.loads((await reader.readexactly(dlen)).decode("utf-8"))
                hdr.setdefault("data", {}).update(extra)
            payload = await reader.readexactly(plen) if plen else b""
            etype = hdr.get("type")
            if etype == "audio-start":
                d = hdr.get("data") or {}
                rate = int(d.get("rate") or 22050)
                width = int(d.get("width") or 2)
                channels = int(d.get("channels") or 1)
            elif etype == "audio-chunk" and payload:
                pcm_chunks.append(payload)
            elif etype in ("audio-stop", "synthesize-stopped", "error"):
                break
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(width)
        wf.setframerate(rate)
        wf.writeframes(b"".join(pcm_chunks))
    return buf.getvalue()


async def detect_telegram_chat_id(db: JarvisDB, bot_token: str | None = None) -> dict:
    """Check recent bot updates or active gateway state to detect Telegram chat_id."""
    tok = get_effective_secret(db, "tg_bot_token", bot_token)
    if not tok:
        return {"ok": False, "error": "Сначала укажите Telegram Bot Token"}
    existing_cid = (db.get_setting("tg_chat_id", "") or TG_CHAT_ID or "").strip()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as session:
            async with session.get(f"https://api.telegram.org/bot{tok}/getMe") as resp:
                me = await resp.json()
                if not me.get("ok"):
                    return {"ok": False, "error": "Неверный токен Telegram-бота"}
                username = (me.get("result") or {}).get("username", "")
            # If current token matches running gateway, polling conflicts with getUpdates -> use active/existing chat_id first
            if tok == TG_BOT_TOKEN and existing_cid:
                return {"ok": True, "chat_id": existing_cid, "bot_username": username}
            async with session.get(f"https://api.telegram.org/bot{tok}/getUpdates?limit=5") as resp:
                upd = await resp.json()
                for item in reversed(upd.get("result") or []):
                    msg = item.get("message") or item.get("callback_query", {}).get("message") or {}
                    cid = (msg.get("chat") or {}).get("id")
                    if cid is not None:
                        return {"ok": True, "chat_id": str(cid), "bot_username": username}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": bool(existing_cid),
        "chat_id": existing_cid,
        "error": "" if existing_cid else "Напишите боту /start в Telegram и повторите проверку",
    }


def list_server_serial_ports() -> list[str]:
    """Return USB serial devices attached directly to the backend host."""
    ports: list[str] = []
    for pattern in ("/dev/ttyUSB*", "/dev/ttyACM*"):
        ports.extend(sorted(glob.glob(pattern)))
    return ports


def find_firmware_binary() -> str | None:
    """Return path to compiled ESP32-S3 Jarvis firmware binary if bundled."""
    candidates = [
        os.environ.get("FIRMWARE_BIN_PATH", ""),
        "/app/firmware/esp32-s3-jarvis-test.factory.bin",
        "/data/firmware/esp32-s3-jarvis-test.factory.bin",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


GLANCES_URL = os.environ.get("GLANCES_URL", "http://192.168.1.133:61208").rstrip("/")
HOST_PLATFORM = os.environ.get("HOST_PLATFORM", "Rikor Group G3 U01T")
HOST_BOARD = os.environ.get("HOST_BOARD", "Rikor Intel Motherboard")
HOST_CPU = os.environ.get("HOST_CPU", "12th Gen Intel Core i5-12400 (6 ядер / 12 потоков)")
HOST_RAM_SPEC = os.environ.get("HOST_RAM_SPEC", "16 ГБ DDR4-3200 (2×8 ГБ)")
HOST_DISK_SPEC = os.environ.get("HOST_DISK_SPEC", "NVMe NE-512 (477 ГБ)")
HOST_GPU = os.environ.get("HOST_GPU", "Intel UHD Graphics 730")
_HOST_CACHE: tuple[float, dict] = (0.0, {})


async def fetch_proxmox_host_info() -> dict:
    """Return Proxmox host hardware specs plus live telemetry from Glances v4 API."""
    global _HOST_CACHE
    now_ts = time.time()
    if _HOST_CACHE[1] and (now_ts - _HOST_CACHE[0]) < 15.0:
        return _HOST_CACHE[1]

    info: dict = {
        "platform": HOST_PLATFORM,
        "motherboard": HOST_BOARD,
        "cpu_model": HOST_CPU,
        "ram_spec": HOST_RAM_SPEC,
        "disk_spec": HOST_DISK_SPEC,
        "gpu": HOST_GPU,
        "online": False,
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0)) as session:
            async def _get(ep: str):
                async with session.get(f"{GLANCES_URL}/api/4/{ep}") as r:
                    return await r.json() if r.status == 200 else None

            cpu_d, mem_d, fs_d, sens_d = await asyncio.gather(
                _get("cpu"), _get("mem"), _get("fs"), _get("sensors"), return_exceptions=True
            )
            if isinstance(cpu_d, dict) and "total" in cpu_d:
                info["online"] = True
                info["cpu_pct"] = round(float(cpu_d["total"]), 1)
                info["cpu_cores"] = int(cpu_d.get("cpucore") or 12)
            if isinstance(mem_d, dict) and mem_d.get("total"):
                info["mem_total_gb"] = round(float(mem_d["total"]) / (1024 ** 3), 1)
                info["mem_used_gb"] = round(float(mem_d.get("used") or 0) / (1024 ** 3), 1)
                info["mem_pct"] = round(float(mem_d.get("percent") or 0), 1)
            if isinstance(fs_d, list) and fs_d:
                root_fs = next((x for x in fs_d if x.get("mnt_point") == "/"), fs_d[0])
                info["disk_free_gb"] = round(float(root_fs.get("free") or 0) / (1024 ** 3), 1)
                info["disk_pct"] = round(float(root_fs.get("percent") or 0), 1)
            if isinstance(sens_d, list):
                pkg = next((s for s in sens_d if "package" in str(s.get("label", "")).lower()), None)
                if not pkg:
                    pkg = next((s for s in sens_d if s.get("type") == "temperature_core"), None)
                if pkg and pkg.get("value") is not None:
                    info["temp_c"] = round(float(pkg["value"]))
    except Exception:
        pass
    _HOST_CACHE = (now_ts, info)
    return info
