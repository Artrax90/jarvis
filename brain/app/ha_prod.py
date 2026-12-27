"""Dual-HA bridge for controlling the production Home Assistant instance (e.g. 192.168.1.59:8123).

Keeps the test HA (HA_URL, e.g. 192.168.1.144) dedicated to ESP32-S3 speaker hardware hooks
(chimes, OLED toast, display mood, radar/SCD41 sensors, alarm ringing), while routing real
smart-home control & entity queries cleanly to HA_PROD_URL when configured.
"""

import asyncio
import json
import logging
import os
import re
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger("jarvis_brain.ha_prod")

# Hard safety blocklist: never toggled by voice (avoid killing servers, alarm triggers, Z2M pairing, locks)
_BLOCKED_ENTITY_IDS = {
    "switch.0x70b3d52b60112df1",           # NUC_plug (server power!)
    "switch.54ef442209bc_alarm_trigger",   # gateway-3 Alarm Trigger
    "switch.zigbee2mqtt_bridge_permit_join",
    "switch.xiaomi_gateway_3_pre_release",
    "script.send_message_1",               # generic notify script (must not fire on "выключи уведомления")
}
_BLOCKED_SUFFIXES = (
    "_child_lock",
    "_physical_control_locked",
    "_sync_send",
    "_sync_send_2",
    "_sync_send_3",
    "_sync_receive",
    "_sync_receive_2",
    "_sync_receive_3",
    "_reverse",
    "_reverse_2",
    "_reverse_3",
    "_do_not_disturb",
)
_BLOCKED_IN_BULK = {
    "light.lumi_mgl03_09bc_indicator_light",
    "light.esp32_s3_voice_assistant_status_led",
    "switch.tv_plug",
    "switch.konditsioner",
    "switch.artrax_pc_2",
    "switch.0x70b3d52b60112df1",
}
_GUEST_DENY_ENTITIES = {
    "switch.artrax_pc_2",
    "switch.konditsioner",
    "switch.tv_plug",
    "switch.0x70b3d52b60112df1",
    "vacuum.ijai_v19_b227_robot_cleaner",
}

_CONTROLLABLE_DOMAINS = (
    "light",
    "switch",
    "climate",
    "cover",
    "fan",
    "humidifier",
    "media_player",
    "vacuum",
    "script",
    "scene",
)

# Color names -> (RGB, human RU adjective) for lights (more specific compound shades first!)
_COLOR_RGB_MAP: dict[str, tuple[tuple[int, int, int], str]] = {
    "темно-син": ((15, 40, 180), "тёмно-синий"),
    "светло-зелен": ((120, 255, 130), "светло-зелёный"),
    "ярко-красн": ((255, 15, 15), "ярко-красный"),
    "нежно-розов": ((255, 160, 200), "нежно-розовый"),
    "теплым бел": ((255, 210, 140), "тёплый белый"),
    "холодным бел": ((220, 235, 255), "холодный белый"),
    "нейтральным бел": ((255, 248, 235), "нейтральный белый"),
    "красн": ((255, 40, 40), "красный"),
    "син": ((40, 100, 255), "синий"),
    "голуб": ((40, 200, 255), "голубой"),
    "лазур": ((0, 170, 255), "лазурный"),
    "бирюз": ((0, 220, 210), "бирюзовый"),
    "зелен": ((40, 220, 70), "зелёный"),
    "салатов": ((130, 245, 70), "салатовый"),
    "изумруд": ((15, 190, 110), "изумрудный"),
    "желт": ((255, 220, 30), "жёлтый"),
    "лимон": ((255, 245, 60), "лимонный"),
    "янтар": ((255, 175, 20), "янтарный"),
    "золот": ((255, 195, 40), "золотой"),
    "оранж": ((255, 130, 20), "оранжевый"),
    "фиолет": ((170, 50, 255), "фиолетовый"),
    "пурпур": ((195, 30, 180), "пурпурный"),
    "сиренев": ((195, 130, 255), "сиреневый"),
    "лилов": ((185, 110, 225), "лиловый"),
    "малин": ((220, 25, 95), "малиновый"),
    "бордов": ((150, 15, 35), "бордовый"),
    "розов": ((255, 80, 170), "розовый"),
    "бел": ((255, 255, 255), "белый"),
    "red": ((255, 40, 40), "красный"),
    "blue": ((40, 100, 255), "синий"),
    "green": ((40, 220, 70), "зелёный"),
    "cyan": ((0, 220, 210), "бирюзовый"),
    "yellow": ((255, 220, 30), "жёлтый"),
    "orange": ((255, 130, 20), "оранжевый"),
    "purple": ((170, 50, 255), "фиолетовый"),
    "pink": ((255, 80, 170), "розовый"),
    "white": ((255, 255, 255), "белый"),
}

_RU_PCT_WORDS: list[tuple[str, int]] = [
    ("девяносто пять", 95),
    ("восемьдесят пять", 85),
    ("семьдесят пять", 75),
    ("шестьдесят пять", 65),
    ("сорок пять", 45),
    ("тридцать пять", 35),
    ("двадцать пять", 25),
    ("пятнадцать", 15),
    ("три четверти", 75),
    ("одну треть", 33),
    ("треть яркости", 33),
    ("на треть", 33),
    ("на четверть", 25),
    ("вполовину", 50),
    ("полную мощность", 100),
    ("полную яркость", 100),
    ("максимальную яркость", 100),
    ("минимальную яркость", 5),
    ("девяносто", 90),
    ("восемьдесят", 80),
    ("семьдесят", 70),
    ("шестьдесят", 60),
    ("пятьдесят", 50),
    ("половину", 50),
    ("наполовину", 50),
    ("на половину", 50),
    ("в ноль", 5),
    ("тридцать", 30),
    ("двадцать", 20),
    ("сорок", 40),
    ("десять", 10),
    ("пять процентов", 5),
    ("один процент", 1),
    ("сто", 100),
]

_RU_KELVIN_WORDS: list[tuple[str, int]] = [
    ("шесть тысяч", 6000),
    ("пять тысяч", 5000),
    ("четыре тысячи", 4000),
    ("три тысячи", 3000),
]

# Area synonyms -> canonical HA area names on prod HA
_AREA_SYNONYMS: dict[str, list[str]] = {
    "Спальня": ["спальн", "комнат"],
    "Зал": ["зал"],
    "Гостиная": ["гостин"],
    "Кухня": ["кухн"],
    "Коридор": ["коридор", "прихож"],
    "Туалет": ["туалет", "санузел", "уборн"],
}

# Explicit high-confidence Russian synonyms -> entity_id (fallbacks to dynamic fuzzy match for any new devices!)
_ENTITY_SYNONYMS: list[tuple[str, str, str]] = [
    # (regex pattern, entity_id, human RU label)
    (r"\b(?:клавиатур\w*|клавиаур\w*|клавочк\w*|клав[ауеы])\b", "light.klaviatura", "подсветку клавиатуры"),
    (r"\b(?:градиент\w*|gradient)\b", "__GRADIENT_SCRIPT__", "градиент WLED"),
    (r"\b(?:ночни(?:к|ч)\w*|начник\w*)\b", "switch.wled_nightlight", "ночник WLED"),
    (r"\b(?:индикатор\w*(?:\s+шлюз\w*)?|подсветк\w*\s+шлюз\w*|ламп\w*\s+шлюз\w*)\b", "light.lumi_mgl03_09bc_indicator_light", "индикатор шлюза"),
    (r"\b(?:(?:yeelight|елайт|илайт|йелайт|юлайт)\s+(?:plus|плюс)|yeelink\s+strip\w*|лент\w*\s+(?:plus|плюс)|плюс\s+лент\w*)\b", "light.yeelink_strip2_f754_light", "ленту Yeelight Plus"),
    (r"\b(?:филип\w*|филлипс\w*|philips|ламп\w*\s+шар|умн\w*\s+ламп\w*|шар(?:ик|а|у|е|ом)?|шор)\b", "light.xiaomi_philips_smart_led_ball", "лампу шар Филипс"),
    (r"\b(?:потолочн\w*\s+ламп\w*|ламп\w*\s+над\s+головой|верхн\w*\s+свет\w*|основн\w*\s+свет\w*|lamp)\b", "light.philips_ceiling_d35f_light", "лампу"),
    (r"\b(?:потол(?:ок|к|оч)\w*|паталок\w*|патолок\w*|потлок\w*|потолочн\w*(?:\s+(?:свет\w*|подсветк\w*|лент\w*))?|wled|влед|влет|вэлэд|вилед|уилед|в\s+лед|в\s+лет|в\s+лэд|дабл[\s-]?лед|дабл[\s-]?ю[\s-]?лед|w[\s-]?led|w[\s-]?red|в[\s-]?ред|вэ[\s-]?ред|ви[\s-]?ред|в[\s-]?лед|вэ[\s-]?лед|дубль[\s-]?ве[\s-]?лед|светодиод\w*\s+(?:подсветк\w*|лент\w*)|светодиодк\w*)\b", "light.wled", "потолок"),
    (r"\b(?:лент\w*|yeelight|илайт|йелайт|елайт|юлайт|подсветк\w*|подсветочк\w*|падсветк\w*|подсведк\w*|strip)\b", "light.yeelight_stripe_0x0000000012a85e99", "ленту Yeelight"),
    (r"\b(?:(?:медиа)?плеер\w*\s+в\s+зале)\b", "media_player.zal", "медиаплеер в зале"),
    (r"\b(?:туалет\w*|сануз\w*|уборн\w*)\b", "__AREA_TOILET_LIGHT__", "свет в туалете"),
    (r"\b(?:arwen|арвен|люстр\w*)\b", "light.yeelink_ceilc_8420_switch_status", "люстру Arwen"),
    (r"\b(?:кондиционер\w*|кондицыонер\w*|кондеционер\w*|конде[йяю]|кондейч\w*|кондишн\w*|конд[её]р\w*|ac)\b", "switch.konditsioner", "кондиционер"),
    (r"\b(?:колонк\w*|колоночк\w*|калонк\w*|калонке|акустик\w*|сабвуфер\w*|саб)\b", "switch.kolonki_2", "колонки"),
    (r"\b(?:розетк\w*\s+(?:тв|телевизор\w*)|tv[\s_]?plug)\b", "switch.tv_plug", "розетку телевизора"),
    (r"\b(?:комп(?:ьютер|ик|ичек)?\w*|кампутер\w*|artrax[\s-]?pc|артракс[\s-]?пк|пк)\b", "switch.artrax_pc_2", "компьютер Artrax-PC"),
    (r"\b(?:увлажнител\w*)\b", "humidifier.zhimi_ca4_4276_humidifier", "увлажнитель"),
    (r"\b(?:валер(?:а|е|у|ы|ой|ом|к\w*|чик\w*)?|пылесос\w*|пылисос\w*|пелесос\w*|робот[\s-]?пылесос\w*|пылик\w*|пылич\w*)\b", "vacuum.ijai_v19_b227_robot_cleaner", "робот-пылесос Валера"),
    (r"\b(?:телевизор\w*|телефизор\w*|телевиза|телик\w*|телич\w*|ящик\w*|плазм\w*|тв|самсунг\w*|samsung)\b", "media_player.spalnia_samsung_tv", "телевизор Samsung"),
    (r"\b(?:ламп\w*)\b", "__MAIN_LAMP__", "лампу"),
]


_GENERIC_STOP_TOKENS = {
    "plug", "розетка", "розетку", "light", "lamp", "switch", "power", "mode",
    "status", "lock", "child", "strip", "button", "sensor", "auto", "test",
    "segment", "smart", "led", "indicator", "trigger", "control", "device",
    "режим", "домашний",
}

_BLOCKED_NAME_RE = re.compile(
    r"(?:0x70b3d52b60112df1|54ef442209bc_alarm_trigger|send_message_1|permit_join|pre_release|"
    r"child_lock|physical_control_locked|do_not_disturb|_reverse(?:_\d+)?|_sync_(?:send|receive)(?:_\d+)?)|"
    r"\b(?:nuc[\s_]?plug|нюк[\s_]?плаг|розетк\w*\s+(?:нюк\w*|сервер\w*)|питани\w*\s+(?:нюк\w*|nuc|сервер\w*)|"
    r"обесточ\w*\s+(?:нюк\w*|nuc|сервер\w*)|\bnuc\b|\bнюк\w*\b|"
    r"alarm[\s_]?trigger|permit[\s_]?join|child[\s_]?lock|pre[\s_]?release|physical[\s_]?control[\s_]?lock\w*|"
    r"do[\s_]?not[\s_]?disturb|reverse|реверс\w*|защит\w*\s+от\s+детей|блокировк\w*\s+от\s+детей|не\s+беспокоить|"
    r"подключени\w*\s+нов\w*\s+устройств|тревог\w*\s+шлюз\w*|сирен\w*\s+шлюз\w*|синхрониз\w*|"
    r"zigbee2mqtt(?:\s+bridge)?|зигби|zigbee)\b",
    re.IGNORECASE,
)


def _norm(s: str) -> str:
    s = (s or "").replace("\u0301", "").replace("\u200b", " ").replace("\u200c", " ").replace("\u200d", " ").replace("\ufeff", " ").replace("\u00a0", " ")
    return re.sub(r"\s+", " ", s.lower().replace("ё", "е")).strip()


def _is_blocked(entity_id: str) -> bool:
    el = entity_id.lower()
    if el in _BLOCKED_ENTITY_IDS:
        return True
    return any(el.endswith(sfx) for sfx in _BLOCKED_SUFFIXES)


def _friendly_ru(st: dict) -> str:
    eid = str(st.get("entity_id") or "")
    overrides = {
        "light.xiaomi_philips_smart_led_ball": "лампа шар Филипс",
        "light.philips_ceiling_d35f_light": "лампа",
        "light.klaviatura": "клавиатура",
        "light.yeelight_stripe_0x0000000012a85e99": "лента Yeelight",
        "light.yeelink_strip2_f754_light": "лента Yeelight Plus",
        "light.wled": "потолок",
        "light.lumi_mgl03_09bc_indicator_light": "индикатор шлюза",
        "switch.konditsioner": "кондиционер",
        "switch.kolonki_2": "колонки",
        "switch.artrax_pc_2": "компьютер",
        "switch.tv_plug": "розетка телевизора",
        "switch.wled_nightlight": "ночник WLED",
        "vacuum.ijai_v19_b227_robot_cleaner": "пылесос Валера",
        "media_player.spalnia_samsung_tv": "телевизор Samsung",
        "media_player.zal": "медиаплеер в зале",
        "humidifier.zhimi_ca4_4276_humidifier": "увлажнитель",
    }
    if eid in overrides:
        return overrides[eid]
    fn = str((st.get("attributes") or {}).get("friendly_name") or eid).strip()
    return fn


def _fmt_vacuum_state(state: str) -> str:
    m = {
        "docked": "на базе",
        "cleaning": "убирается",
        "paused": "на паузе",
        "returning": "едет на базу",
        "idle": "ждёт",
        "error": "в ошибке",
        "unavailable": "не в сети",
    }
    return m.get(state, state)


class ProdHAClient:
    """Async client for production Home Assistant with caching, area metadata, and safe RU control."""

    def __init__(self, url: str | None = None, token: str | None = None) -> None:
        self.url = (url if url is not None else os.environ.get("HA_PROD_URL", "")).strip().rstrip("/")
        self.token = (token if token is not None else os.environ.get("HA_PROD_TOKEN", "")).strip()
        self._session: aiohttp.ClientSession | None = None
        self._states_cache: list[dict] | None = None
        self._states_by_id: dict[str, dict] = {}
        self._states_ts: float = 0.0
        self._meta_ts: float = 0.0
        self._entity_area: dict[str, str] = {}
        self._device_area: dict[str, str] = {}
        self._entity_aliases: dict[str, list[str]] = {}
        self._satellite_area: dict[str, str] = {}
        self._areas: dict[str, str] = {}
        self._last_light_eid: str | None = None
        self._last_light_ts: float = 0.0
        self._default_area: str = os.environ.get("HA_DEFAULT_ROOM", "Спальня").strip() or "Спальня"
        # Extra mapping for satellites living outside prod HA (e.g. test ESP32-S3 on .144)
        self._static_sat_area: dict[str, str] = {
            "assist_satellite.dzharvis_kolonka_test_assist_satellite": self._default_area,
        }
        try:
            extra_map = json.loads(os.environ.get("SATELLITE_ROOM_MAP", "") or "{}")
            if isinstance(extra_map, dict):
                self._static_sat_area.update({str(k).strip(): str(v).strip() for k, v in extra_map.items() if k and v})
        except Exception:
            pass

    def resolve_room(self, satellite_entity: str | None = None, device_id: str | None = None, db: Any = None) -> str:
        """Resolve which HA area a voice satellite belongs to (DB override -> prod HA registry -> static fallback)."""
        sat = str(satellite_entity or "").strip()
        dev = str(device_id or "").strip()
        if db is not None and (sat or dev):
            try:
                raw = db.get_setting("satellite_room_map", "")
                if raw:
                    m = json.loads(raw)
                    if isinstance(m, dict):
                        if sat and m.get(sat):
                            return str(m[sat]).strip()
                        if dev and m.get(dev):
                            return str(m[dev]).strip()
            except Exception:
                pass
        if dev and dev in self._device_area:
            return self._device_area[dev]
        if sat and sat in self._satellite_area:
            return self._satellite_area[sat]
        if sat and sat in self._static_sat_area:
            return self._static_sat_area[sat]
        if not sat and not dev:
            return ""
        return self._default_area

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.token)

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def invalidate_cache(self) -> None:
        self._states_ts = 0.0

    async def get_states(self, force: bool = False) -> list[dict]:
        if not self.enabled:
            return []
        now = time.monotonic()
        if not force and self._states_cache is not None and (now - self._states_ts) < 2.5:
            return self._states_cache
        try:
            sess = self._get_session()
            headers = {"Authorization": f"Bearer {self.token}"}
            async with sess.get(f"{self.url}/api/states", headers=headers) as resp:
                if resp.status < 300:
                    data = await resp.json()
                    if isinstance(data, list):
                        self._states_cache = data
                        self._states_by_id = {
                            str(x.get("entity_id")): x for x in data if isinstance(x, dict) and x.get("entity_id")
                        }
                        self._states_ts = now
                        if (now - self._meta_ts) > 300.0:
                            asyncio.create_task(self.refresh_metadata())
                        return data
                _LOGGER.warning("Prod HA GET /api/states -> %s", resp.status)
        except Exception as e:
            _LOGGER.warning("Prod HA GET /api/states failed: %s", e)
        return self._states_cache or []

    async def get_state(self, entity_id: str) -> dict | None:
        states = await self.get_states()
        if not states:
            return None
        return self._states_by_id.get(entity_id)

    async def call_service(self, domain: str, service: str, data: dict) -> bool:
        if not self.enabled:
            return False
        eid = data.get("entity_id")
        if isinstance(eid, str) and _is_blocked(eid):
            _LOGGER.warning("Prod HA BLOCKED service %s.%s on %s", domain, service, eid)
            return False
        if isinstance(eid, list):
            safe_ids = [x for x in eid if not _is_blocked(str(x))]
            if not safe_ids:
                return False
            data = {**data, "entity_id": safe_ids}
        try:
            sess = self._get_session()
            headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
            async with sess.post(f"{self.url}/api/services/{domain}/{service}", headers=headers, json=data) as resp:
                self.invalidate_cache()
                if resp.status < 300:
                    return True
                txt = await resp.text()
                _LOGGER.warning("Prod HA POST %s.%s -> %s: %s", domain, service, resp.status, txt[:200])
        except Exception as e:
            _LOGGER.warning("Prod HA POST %s.%s failed: %s", domain, service, e)
        return False

    async def refresh_metadata(self) -> None:
        if not self.enabled:
            return
        self._meta_ts = time.monotonic()
        ws_url = self.url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
        try:
            sess = self._get_session()
            async with sess.ws_connect(ws_url, timeout=8.0) as ws:
                await ws.receive_json()
                await ws.send_json({"type": "auth", "access_token": self.token})
                auth_r = await ws.receive_json()
                if auth_r.get("type") != "auth_ok":
                    return
                mid = 1

                async def _call(payload: dict) -> Any:
                    nonlocal mid
                    payload["id"] = mid
                    mid += 1
                    await ws.send_json(payload)
                    while True:
                        m = await ws.receive_json()
                        if m.get("id") == payload["id"]:
                            return m.get("result")

                areas_r = await _call({"type": "config/area_registry/list"}) or []
                devs_r = await _call({"type": "config/device_registry/list"}) or []
                ents_r = await _call({"type": "config/entity_registry/list"}) or []

                areas = {a["area_id"]: a["name"] for a in areas_r if a.get("area_id") and a.get("name")}
                dev_area = {d["id"]: d.get("area_id") for d in devs_r if d.get("id") and d.get("area_id")}
                ent_area: dict[str, str] = {}
                ent_aliases: dict[str, list[str]] = {}
                sat_area: dict[str, str] = {}
                for e in ents_r:
                    eid = str(e.get("entity_id") or "")
                    if not eid:
                        continue
                    aid = e.get("area_id") or dev_area.get(e.get("device_id") or "")
                    if aid and aid in areas:
                        ent_area[eid] = areas[aid]
                        if eid.startswith("assist_satellite."):
                            sat_area[eid] = areas[aid]
                    al = [str(x).strip() for x in (e.get("aliases") or []) if str(x).strip()]
                    if al:
                        ent_aliases[eid] = al
                self._areas = areas
                self._device_area = {did: areas[aid] for did, aid in dev_area.items() if aid in areas}
                self._entity_area = ent_area
                self._entity_aliases = ent_aliases
                self._satellite_area = sat_area
        except Exception as e:
            _LOGGER.debug("Prod HA metadata refresh failed: %s", e)

    async def build_prompt_summary(self) -> str:
        """Compact live summary of online prod HA lights/devices for LLM awareness."""
        states = await self.get_states()
        if not states:
            return ""
        on_lights = [_friendly_ru(s) for s in states if s["entity_id"].startswith("light.") and s.get("state") == "on" and s["entity_id"] not in _BLOCKED_IN_BULK]
        on_sw = [_friendly_ru(s) for s in states if s["entity_id"] in ("switch.konditsioner", "switch.artrax_pc_2", "switch.kolonki_2", "switch.tv_plug") and s.get("state") == "on"]
        parts = []
        parts.append("свет в боевом HA включён: " + (", ".join(on_lights) if on_lights else "весь выключен"))
        if on_sw:
            parts.append("приборы включены: " + ", ".join(on_sw))
        vac = self._states_by_id.get("vacuum.ijai_v19_b227_robot_cleaner")
        if vac:
            parts.append(f"пылесос Валера: {_fmt_vacuum_state(str(vac.get('state') or ''))}")
        return "; ".join(parts)

    def _find_dynamic_entity(self, text_low: str, states: list[dict], domain_hint: str | None = None) -> dict | None:
        """Match any user-added entity by friendly_name or alias (strict token-overlap; never mismatches blocked entities)."""
        clean = re.sub(
            r"\b(?:джарвис|пожалуйста|включи\w*|выключи\w*|отключи\w*|потуши\w*|погаси\w*|зажги\w*|переключи\w*|подруби\w*|поставь|сделай|на|в|во|весь|всю|все|свет|лампу|яркость)\b",
            " ",
            text_low,
        )
        toks = [t for t in re.findall(r"[а-яa-z0-9]+", clean) if len(t) >= 3]
        if not toks:
            return None
        # Need at least one non-generic token to avoid matching unrelated devices on "plug"/"light"/etc.
        non_generic = [t for t in toks if t not in _GENERIC_STOP_TOKENS]
        if not non_generic:
            return None
        best: tuple[float, int, dict] | None = None
        for st in states:
            eid = str(st.get("entity_id") or "")
            dom = eid.split(".")[0]
            if dom not in _CONTROLLABLE_DOMAINS:
                continue
            if domain_hint and dom != domain_hint:
                continue
            fn = _norm(str((st.get("attributes") or {}).get("friendly_name") or ""))
            aliases = [_norm(a) for a in self._entity_aliases.get(eid, [])]
            hay_tokens = set(re.findall(r"[а-яa-z0-9]+", " ".join([fn, eid.replace("_", " ").replace(".", " "), *aliases])))
            matched = 0
            ng_matched = 0
            for t in toks:
                hit = t in hay_tokens or (
                    len(t) >= 5
                    and any(len(h) >= 5 and h.startswith(t[:5]) and abs(len(h) - len(t)) <= 3 for h in hay_tokens)
                )
                if hit:
                    matched += 1
                    if t in non_generic:
                        ng_matched += 1
            if ng_matched == 0 or matched == 0:
                continue
            ratio = matched / len(toks)
            if ratio < 0.70:
                continue
            online_bonus = 1 if st.get("state") not in ("unavailable", "unknown") else 0
            key = (ratio, matched * 10 + online_bonus, st)
            if best is None or (key[0], key[1]) > (best[0], best[1]):
                best = key
        return best[2] if best else None

    async def handle_command(
        self,
        text: str,
        sp_role: str = "owner",
        from_speaker: bool = True,
        satellite_entity: str | None = None,
        device_id: str | None = None,
        db: Any = None,
        _in_compound: bool = False,
    ) -> dict | None:
        """Handle smart-home queries & controls against prod HA.

        Returns None if not a smart-home command, else dict:
          {"handled": True, "speech": "...", "route": "...", "fx": "on"|"off"|None}
        """
        if not self.enabled:
            return None
        raw = (text or "").strip()
        low = _norm(raw.strip(" .!?"))
        if not low:
            return None
        low = re.sub(
            r"^(?:(?:если\s+не\s+(?:сложно|трудно)|привет|эй|слушай\s+друг|слушай|эм+|ээ+|ну[\s-]?ка|ну|короче|а|джарвис|джарвиз|джэрвис|джовис|джалис|джервис|джарис|джавис|жарвис|жарис|jarvis|будь\s+добр|будь\s+любезен|пожалуйста|плиз|быстро|срочно|немедленно|быстренько|по-братски|уже|наконец|можешь|не\s+мог\s+бы\s+ты(?!\s+не\b)|помоги|нужно(?!\s+ли\b)|надо(?!\s+бы\b|\s+было\b)|хотелось\s+бы|хочу|давай)[\s,;:—–-]+)+",
            "",
            low,
        ).strip()
        low = re.sub(r"\bвы\s+ключи\b", "выключи", low)
        low = re.sub(r"\bвключисвет\b", "включи свет", low)
        low = re.sub(r"\bвыключисвет\b", "выключи свет", low)
        low = re.sub(r"\s+(?:плиз|пожалуйста|быстренько|по-братски|срочно|немедленно|сейчас|уже|наконец)$", "", low).strip()
        low = re.sub(r"^чтобы\s+ты\s+включил\b", "включи", low)
        low = re.sub(r"^чтобы\s+ты\s+выключил\b", "выключи", low)
        low = re.sub(r"^чтобы\s+((?!.*\b(?:включ|выключ|отключ)\w*).+?)\s+был[аои]?\s+(.+)$", r"сделай \1 \2", low)

        # Self-corrections: "не потолок включи, а лампу" -> "включи лампу"; "включи потолок, а не лампу" -> "включи потолок"
        _sc_m = re.fullmatch(r"не\s+\S+(?:\s+\S+)?\s+(включи|выключи|отключи|потуши|погаси|вруби|выруби|отруби)\s*,\s*а\s+(.+)", low)
        if _sc_m:
            low = f"{_sc_m.group(1)} {_sc_m.group(2).strip()}"
        low = re.sub(r",\s*а\s+не\s+.+$", "", low).strip()

        # Hard safety blocklist pre-check (also catches prompt-injection, raw entity_ids, Russian lock/DND descriptions)
        if _BLOCKED_NAME_RE.search(low) and re.search(
            r"\b(?:включ|выключ|отключ|отруб|выруб|переключ|запуст|разреш|обесточ|потуш|погас|нажм)\w*",
            low,
        ):
            return {"handled": True, "speech": "Этим системным переключателем я не управляю голосом в целях безопасности.", "route": "prod_ha_blocked", "fx": None}

        # Never intercept negative commands, self-aborts ("ой нет, забудь", "хотя нет пусть горит"), exceptions, or reminders
        if re.search(r"\b(?:не\s+(?:надо|стоит|нужно|просил\w*|хочу|трога\w*|забуд\w*|забыт\w*|забыл\w*|забывай\w*|смей\w*|мешало\s+бы|включ\w*|выключ\w*|отключ\w*|выруб\w*|отруб\w*|запуст\w*|останов\w*|зажиг\w*|гаси\w*|туши\w*|открыв\w*|закрыв\w*|запуск\w*|отправл\w*|переключ\w*|дела\w*|меня\w*|постав\w*|сдела\w*|прибав\w*|убав\w*|яркость\b)|только\s+(?:не\b|попробуй\b)|рискни\b|ничего\s+не\b|ни\s+за\s+что\s+не\b|ни\s+при\s+каких\s+условиях\s+не\b|без\s+включения|прекрати\b|перестань\b|хватит(?!\s+пылесос)|\bкроме\b|но\s+(?:остав\w*|не\s+трога\w*)|за\s+исключением\b|пусть\s+(?:свет\s+)?горит|(?:ой\s+)?нет[\s,]+(?:забудь|остав\w*|не\s+надо|передумал\w*)|хотя\s+нет\b|а\s+ладно\b)", low):
            return None
        # Never intercept reminders/scheduled/conditional/duration/frequency commands (digits AND spoken Russian numbers)
        _nw = r"(?:\d+|одн[уо]|один|дв[еа]|три|четыре|пять|шесть|семь|восемь|девять|десять|пятнадцать|двадцать|тридцать|сорок|пятьдесят|полчас\w*|полминут\w*|четверт\w*\s+час\w*|полтор\w*|пар[уы]|часок|полчасик\w*|минут\w*|час\w*|сек\w*|дн[ейя]|дней)"
        if re.search(rf"\b(?:напомн\w*|постав\w*\s+задач\w*|будильник\w*|через\s+{_nw}|в\s+(?:{_nw}\s+(?:утра|вечера|ночи|дня|час\w*)|\d{{1,2}}:\d{{2}}|\d{{1,2}}$|полночь|полдень)|с\s+(?:семи|восьми|девяти|десяти|\d{{1,2}})\s+(?:утра|вечера|ночи|дня)|до\s+(?:утра|понедельника|вторника|среды|четверга|пятницы|субботы|воскресенья|вечера|обеда|ночи|прихода)\b|ближе\s+к\s+ночи|по\s+(?:будням|выходным|праздникам|понедельникам|вторникам|средам|четвергам|пятницам|субботам|воскресеньям|утрам|вечерам|ночам)|кажд(?:ое|ый|ую)\s+(?:утро|вечер|ночь|день|понедельник|вторник|сред\w*|четверг|пятниц\w*|суббот\w*|воскресень\w*)|(?:дважды|раз|два\s+раза)\s+в\s+(?:день|неделю)|на\s+(?:секунд\w*|{_nw}\s*(?:сек\w*|минут\w*|час\w*|дн[яей]|дней)|полчас\w*|полтор\w*\s+(?:час\w*|дня)|пар[уы]\s+дней|всю\s+ночь|ночь\b|выходные|вечер\b|обед\b|весь\s+день|часок|полчасик\w*)|завтра|каждый\s+день|если\s+|как\s+(?:только\s+|проснусь\b)|пока\s+(?:я\s+|не\b)|перед\s+сном|после\s+(?:фильма|ужина)|когда\s+(?:я\s+|мы\s+|ты\s+)?(?:уйду|уйд[её]м|приду|прид[её]м|проснусь|лягу|выйду|вернусь|буду\s+дома|стемнеет|закончится|включиш\w*|выключиш\w*|запустиш\w*)|(?:утром|днем|вечером|ночью)\s+(?:включи|выключи|отключи|погаси|потуши|зажги|запусти|останови|убавь|прибавь|поставь|сделай|яркость))\b", low):
            return None
        # Never intercept meta-talk/quotes/past/reported/subjunctive/choice/habit/dream/relay statements or advisory questions
        if re.search(r"\b(?:(?:команд[аыеу]|фраз[аыеу]|текст)\s+(?:включ|выключ|отключ|останов|запуст|сдела|постав|яркость|убав|прибав)\w*|пример\s*(?=:)|в\s+(?:инструкции|логах)\b|ошибка\s+при\s+команде|название\s+команды|напиши\s+в\s+чат\b|(?:думал|планирую|мечтаю|боюсь|успел|забываю|ненавижу|люблю|привык|напоминаю|советую|рекомендую|предлагаю|имеет\s+смысл|хватило\s+бы|достаточно|тебе\s+бы|вчера\s+забыл\w*)\s+(?:включ|выключ|отключ|запуст|останов|погас|потуш|убав|прибав|постав|сдела|яркость)\w*|(?:я|он|она|они|мы)\s+(?:уже|сам|сама|вчера|раньше|пообещал\w*|попросил\w*|сказал\w*)\s+(?:включ|выключ|отключ|запуст|останов|погас|потуш|убав|прибав|постав|сдела|яркость)\w*|(?:включил|выключил|запустил)\s+ли\b|(?:собака|кот|кошка|ребенок)\s+(?:включил|выключил|запустил)\w*|(?:во\s+сне|в\s+мечтах|неужели)\b|(?:передай\s+\S+|отправь\s+смс)\s+(?:включ|выключ|отключ|запуст|останов|убав|прибав|постав|сдела|яркость)\w*|(?:жена|мама|папа|учитель|друг|сосед|он|она|они)\s+(?:сказал\w*|просил\w*|попросил\w*|посоветовал\w*|шепнул\w*|крикнул\w*)|(?:песн\w*|книг\w*|фильм\w*)\s+называется|(?:хорошо\s+бы|надо\s+бы|надо\s+было|допустим|я\s+бы|если\s+бы|попробую|придется|забыл\s+спросить|может\s+(?:быть\s+)?(?:включ|выключ|отключ|останов|запуст|яркость|сдела|постав)\w*|чтобы\s+(?:включ|выключ|отключ)\w*)\b|(?:включить|выключить|отключить)\s+(?:\S+\s+){0,2}или\s+(?:оставить|включить|выключить)|кто\s+(?:опять\s+)?(?:выключил|включил|погасил|потушил|запустил|отправил|остановил|поставил|переключил|открыл|закрыл|поменял|врубил|вырубил|отрубил|отключил)|разве\s+я\s+говорил|когда\s+(?:включится|выключится)|можно\s+ли|нужно\s+ли|стоит\s+ли|купи\w*|запиши\s+|в\s+магазине)\b", low):
            return None

        # Skip pure tech/server/DevOps/advisory questions or non-home homonyms
        if re.search(
            r"\b(?:контейнер\w*|докер\w*|docker|сервер\w*|nginx|нгинкс|grafana|графан\w*|proxmox|проксмокс|ssh|git|бэкап\w*|навык\w*|скилл\w*|режим\s+(?:кино|фокус|тишин|гост|ночн|самоуничтож|бог)|экран\w*\s+колонк|диспле\w*|громкост\w*|скидк\w*|заряд\w*\s+(?!(?:у\s+)?(?:валер|пылесос|пылик|пылич))\w*|батаре\w*\s+(?!валер|пылесос)\w*|размер\w*|площад\w*|срок\s+службы|стоимост\w*|рейтинг\w*|длин\w*|пробег\w*|вес\b|(?<!полную\s)мощност\w*|верси\w*|нагрузк\w*|цен[ауы]\b|доступност\w*|трафик\w*|пинг\w*|памят\w*|что\s+значит|что\s+такое|сколько\s+(?!(?:сейчас\s+)?(?:ламп\w*|светильник\w*|свет\w*|прибор\w*|процент\w*\s+заряд\w*)\b)|почему|зачем|как\s+(?:выбрать|подобрать|сделать\s+своими|купить|подключить|настроить|отремонтировать|включ\w*|выключ\w*|отключ\w*|переключ\w*|запуст\w*|останов\w*|сдела\w*|постав\w*)|какую\s+лучше|какую\s+купить|совет\s+по|хоум\s+ассистант|home\s+assistant|уведомлен\w*|проверь\s+(?:пинг|доступност\w*)|"
            r"потолок\s+(?:зарплат|цен|расход)\w*|белить\s+потолок|(?:русск|экранн)\w*\s+клавиатур\w*|подсветк\w*\s+(?:экран|диспле|телефон|ноутбук)\w*|лент\w*\s+(?:в\s+телеграм\w*|финиш\w*)|лампов\w*\s+звук|настольн\w*\s+ламп\w*|"
            r"(?:колонк\w*\s+(?:в\s+машин\w*|на\s+улиц\w*)|кондиционер\w*\s+(?:в\s+машин\w*|в\s+зале)|телевизор\w*\s+у\s+родител\w*|комп(?:ьютер)?\w*\s+в\s+офис\w*|люстр\w*\s+на\s+чердак\w*|на\s+веранд\w*|в\s+аквариум\w*|в\s+подъезд\w*|во\s+двор\w*)|"
            r"(?:нетфликс|ютуб|фильм\w*|мультик\w*|звук|громкост\w*|субтитр\w*|wi-?fi|вай-?фай|bluetooth|блютуз|vpn|впн|оповещени\w*|торрент\w*|обновлени\w*|автозагрузк\w*|экономи\w*\s+энергии|hdmi|вход|эфир|канал|hdr|ночн\w*\s+режим)\s+на\s+(?:телевизор\w*|тв|телик\w*|комп(?:ьютер)?\w*|пк|колонк\w*)|"
            r"(?:включ|выключ|отключ|переключ)\w*\s+\S+(?:\s+\S+)?\s+на\s+(?:комп(?:ьютер)?\w*|пк|телевизор\w*|тв|телик\w*|колонк\w*)|"
            r"(?:игр\w*|браузер\w*|стрим\w*|вентилятор\w*|корзин\w*)\s+на\s+(?:комп(?:ьютер)?\w*|пк))\b",
            low,
        ):
            return None

        # Mixed compound with non-HA or destructive action -> leave for higher/other router
        if not _in_compound and re.search(r"\s+(?:и|а\s+также|а\s+еще|плюс|потом|затем|следом|заодно(?:\s+и)?|да\s+и|также)\s+(?:расскаж|скаж\w*\s+погод|покаж\w*\s+погод|отправ\w*\s+фото|постав\w*\s+(?:таймер|будильник)|напомн|добав|провер\w*\s+сервер|запуст\w*\s+(?:таймер|бэкап)|сделай\s+(?:тише|громче)|включ\w*\s+(?:радио|музык|песн|трек|дождь)|удал\w*|очист\w*|сотр\w*|сброс\w*|забуд\w*|форматир\w*|отформатир\w*|перезагруз\w*|перезапуст\w*\s+контейнер)", low):
            return None

        # Compound multi-device commands: "выключи потолок и подсветку", "потолок и лампу выключи", "выключи потолок; включи лампу", "выключи потолок + клаву"
        if not _in_compound and ("," in low or ";" in low or " + " in low or re.search(r"\s+(?:и|а\s+также|а\s+еще|плюс|потом|затем|следом|заодно(?:\s+и)?|да\s+и|также)\s+", low)):
            _VERB_RE = re.compile(r"^(включ(?:и(?:ть|те)?|им)?|выключ(?:и(?:ть|те)?|им)?|отключ(?:и(?:ть|те)?|им)?|потуши|погаси|зажги|подруби|вруби|выруби|отруби|переключи|запусти|останови|сделай|поставь)\b")
            _TRAIL_VERB_RE = re.compile(r"\s+(включ(?:и|ить|им)?|выключ(?:и|ить|им)?|отключ(?:и|ить|им)?|потуши|погаси|зажги|подруби|вруби|выруби|отруби|переключи)$")
            low_cmp = re.sub(r",\s*пожалуйста(?:\s*,)?", "", low)
            low_cmp = re.sub(r",\s*(?:спать\s+пора|пора\s+спать)$", "", low_cmp).strip()
            m_lead0 = _VERB_RE.match(low_cmp)
            if m_lead0:
                low_cmp = re.sub(rf"^({re.escape(m_lead0.group(1))})\s+и\s+", r"\1 ", low_cmp)
            else:
                m_tr = _TRAIL_VERB_RE.search(low_cmp)
                if m_tr:
                    low_cmp = f"{m_tr.group(1)} {low_cmp[:m_tr.start()].strip()}"
            raw_parts = [p.strip(" ,.;") for p in re.split(r"(?:\s*,\s*|\s+)(?:и\s+потом|и\s+следом|заодно\s+и|а\s+также|а\s+еще|да\s+и|заодно|следом|также|плюс|потом|затем|и)\s+|\s*(?:,|;|\s+\+\s+)\s*", low_cmp) if p.strip(" ,.;")]
            if 2 <= len(raw_parts) <= 5:
                m_lead = _VERB_RE.match(raw_parts[0])
                if m_lead:
                    lead_verb = m_lead.group(1)
                    norm_parts = []
                    for i, pt in enumerate(raw_parts):
                        if i > 0 and not _VERB_RE.match(pt):
                            norm_parts.append(f"{lead_verb} {pt}")
                        else:
                            norm_parts.append(pt)
                    def _looks_ha_part(p_txt: str) -> bool:
                        if re.search(r"\b(?:таймер|будильник|напомн|музык|радио|песн|трек|погод|новост|факт|анекдот|сказк|истор|покупк|бэкап|сервер|тише|громче|телеграм|фото|диск|контейнер)\w*\b", p_txt):
                            return False
                        if _BLOCKED_NAME_RE.search(p_txt):
                            return True
                        return any(re.search(pat, p_txt) for pat, _, _ in _ENTITY_SYNONYMS) or bool(re.search(r"\b(?:вес[ьт]\s+свет|свет(?:\s+в\s+\S+)?)\b", p_txt)) or bool(re.search(r"\b(?:light|switch|media_player|vacuum|script)\.[a-z0-9_]+\b", p_txt))
                    if all(_looks_ha_part(np_) for np_ in norm_parts):
                        # Safety pre-check: if ANY part names a blocked entity or violates guest RBAC, refuse whole compound cleanly!
                        for np_ in norm_parts:
                            if _BLOCKED_NAME_RE.search(np_):
                                return {"handled": True, "speech": "Этим системным переключателем я не управляю голосом в целях безопасности.", "route": "prod_ha_blocked", "fx": None}
                            if sp_role == "guest":
                                if any(ge in np_ for ge in _GUEST_DENY_ENTITIES):
                                    return {"handled": True, "speech": "Отключать питание этой техники может только владелец.", "route": "prod_ha_rbac", "fx": None}
                                for pat, eid, _ in _ENTITY_SYNONYMS:
                                    if eid in _GUEST_DENY_ENTITIES and re.search(pat, np_):
                                        return {"handled": True, "speech": "Отключать питание этой техники может только владелец.", "route": "prod_ha_rbac", "fx": None}
                        results = []
                        for np_ in norm_parts:
                            rr = await self.handle_command(
                                np_,
                                sp_role=sp_role,
                                from_speaker=from_speaker,
                                satellite_entity=satellite_entity,
                                device_id=device_id,
                                db=db,
                                _in_compound=True,
                            )
                            if rr is not None:
                                results.append(rr)
                        if len(results) >= 2:
                            fxs = {r.get("fx") for r in results}
                            eff_fx = next(iter(fxs)) if (len(fxs) == 1 and next(iter(fxs)) in ("on", "off")) else None
                            return {
                                "handled": True,
                                "speech": " ".join(r["speech"] for r in results if r.get("speech")),
                                "route": "prod_ha_ctrl" if eff_fx else "prod_ha_compound",
                                "fx": eff_fx,
                            }

        # --- 1. STATUS / READ-ONLY QUERIES (checked BEFORE action verbs so "включён ли свет" never toggles!) ---
        # Yes/no status check for a specific device: "включена ли лампа?", "телевизор работает или нет?"
        if re.search(r"\b(?:включен[аоы]?\s+ли|выключен[аоы]?\s+ли|горит\s+ли|работает\s+ли|работает\s+или\s+нет|я\s+выключил\s+свет|сколько\s+ламп\s+(?:сейчас\s+)?включ\w*|на\s+базе\s*\?|убирается\s*\?)\b", low) or (re.search(r"\b(?:сейчас\s+)?(?:включен[аоы]?|выключен[аоы]?|работает|горит|на\s+базе|убирается)\s*\??$", low) and not re.search(r"\bне\s+(?:работает|горит|включается|выключается)\b", low) and re.search(r"^(?:а\s+)?\S", low) and not re.search(r"\b(?:что|какой|какие|где|кто|почему|зачем|сколько)\b", low)):
            states = await self.get_states()
            if not states:
                return {"handled": True, "speech": "Не смог связаться с боевым Home Assistant.", "route": "prod_ha_err", "fx": None}
            if re.search(r"\b(?:сколько\s+ламп|свет)\b", low):
                on_l = [_friendly_ru(s) for s in states if s["entity_id"].startswith("light.") and s.get("state") == "on" and s["entity_id"] not in _BLOCKED_IN_BULK]
                if not on_l:
                    return {"handled": True, "speech": "Сейчас весь свет в доме выключен.", "route": "prod_ha_status", "fx": None}
                return {"handled": True, "speech": f"Сейчас включено ({len(on_l)}): {', '.join(on_l)}.", "route": "prod_ha_status", "fx": None}
            q_eid = next((eid for pat, eid, _ in _ENTITY_SYNONYMS if re.search(pat, low)), None)
            if q_eid == "__MAIN_LAMP__":
                q_eid = "light.philips_ceiling_d35f_light"
            if q_eid and not q_eid.startswith("__") and q_eid in self._states_by_id:
                st_o = self._states_by_id[q_eid]
                nm = _friendly_ru(st_o)
                st_v = str(st_o.get("state") or "")
                st_ru = "не в сети" if st_v in ("unavailable", "unknown") else ("включён/работает" if st_v in ("on", "playing", "cleaning") else (_fmt_vacuum_state(st_v) if q_eid.startswith("vacuum.") else "выключен"))
                return {"handled": True, "speech": f"{nm.capitalize()}: {st_ru}.", "route": "prod_ha_status", "fx": None}

        # "какой свет сейчас включён?", "что сейчас горит?", "весь свет погашен?", "покажи статус света"
        if re.search(
            r"\b(?:"
            r"какой\s+свет\s+(?:сейчас\s+|остался\s+|еще\s+)?(?:включ\w*|горит)"
            r"|какие\s+(?:лампы|лампочк\w*)\s+(?:сейчас\s+|еще\s+)?(?:включ\w*|горят)"
            r"|что\s+(?:сейчас\s+)?(?:осталось\s+)?(?:горит|включено|работать)"
            r"|горит\s+ли\s+свет|включен\s+ли\s+свет|не\s+остался\s+ли\s+включен\s+свет|свет\s+включен|проверь\s+(?:весь\s+)?(?:свет|все\s+лампы)"
            r"|есть\s+ли\s+(?:сейчас\s+|что-?то\s+)?включенн\w*"
            r"|(?:весь\s+ли\s+свет|все\s+ли\s+ламп\w*|вся\s+ли\s+техника)\s+(?:выключ\w*|погаш\w*)|все\s+ли\s+выключено|весь\s+свет\s+погашен"
            r"|сколько\s+(?:сейчас\s+)?(?:ламп\w*|светильник\w*|прибор\w*)\s+(?:сейчас\s+)?(?:включ\w*|гор[ия]т)"
            r"|(?:покажи|перечисли)\s+(?:статус\s+света|включенн\w*\s+(?:свет|ламп\w*))"
            r")\b",
            low,
        ):
            states = await self.get_states()
            if not states:
                return {"handled": True, "speech": "Не смог связаться с боевым Home Assistant.", "route": "prod_ha_err", "fx": None}
            on_l = [
                _friendly_ru(s)
                for s in states
                if s["entity_id"].startswith("light.")
                and s.get("state") == "on"
                and s["entity_id"] not in _BLOCKED_IN_BULK
            ]
            if not on_l:
                return {"handled": True, "speech": "Сейчас весь свет в доме выключен.", "route": "prod_ha_status", "fx": None}
            if re.search(r"\b(?:весь\s+ли\s+свет|все\s+ли\s+ламп\w*|вся\s+ли\s+техника)\s+выключ\w*\b|все\s+ли\s+выключено|весь\s+свет\s+погашен", low):
                return {"handled": True, "speech": f"Нет, сейчас включено ({len(on_l)}): {', '.join(on_l)}.", "route": "prod_ha_status", "fx": None}
            return {"handled": True, "speech": f"Сейчас включено ({len(on_l)}): {', '.join(on_l)}.", "route": "prod_ha_status", "fx": None}

        # "что сейчас включено дома?", "какие устройства работают?", "что сейчас работает в квартире?"
        if re.search(r"\b(?:что\s+(?:сейчас\s+)?(?:включено|работает)\s+(?:дома|в\s+доме|в\s+квартире)|какие\s+(?:устройств|прибор)\w*\s+(?:сейчас\s+)?(?:включ\w*|работа\w*))\b", low):
            states = await self.get_states()
            if not states:
                return {"handled": True, "speech": "Боевой Home Assistant сейчас недоступен.", "route": "prod_ha_err", "fx": None}
            active = [
                _friendly_ru(s)
                for s in states
                if (
                    (s["entity_id"].startswith("light.") and s["entity_id"] not in _BLOCKED_IN_BULK)
                    or s["entity_id"] in ("switch.konditsioner", "switch.artrax_pc_2", "switch.kolonki_2", "switch.tv_plug", "switch.wled_nightlight")
                )
                and s.get("state") == "on"
            ]
            if not active:
                return {"handled": True, "speech": "Из света и основных приборов сейчас всё выключено.", "route": "prod_ha_status", "fx": None}
            return {"handled": True, "speech": f"Сейчас работают: {', '.join(active)}.", "route": "prod_ha_status", "fx": None}

        # Vacuum status (checked before generic entity status to include battery %)
        if re.search(r"\b(?:где\s+(?:сейчас\s+)?(?:валер(?:а|е|у|ы|ой|ом)?|робот[\s-]?пылесос\w*|пылесос\w*)|статус\s+(?:валер(?:а|е|у|ы|ой|ом)?|пылесос\w*)|что\s+(?:делает|с)\s+(?:валер(?:а|е|у|ы|ой|ом)?|пылесос\w*)|заряд\w*\s+(?:у\s+)?(?:валер(?:а|е|у|ы|ой|ом)?|пылесос\w*)|(?:валер(?:а|е|у|ы|ой|ом)?|пылесос\w*)\s+(?:на\s+базе|убирается))\b", low):
            await self.get_states()
            vac = self._states_by_id.get("vacuum.ijai_v19_b227_robot_cleaner")
            if not vac:
                return None
            st_ru = _fmt_vacuum_state(str(vac.get("state") or ""))
            bat = (vac.get("attributes") or {}).get("battery_level")
            bat_s = f", заряд {bat}%" if bat is not None else ""
            return {"handled": True, "speech": f"Пылесос Валера сейчас {st_ru}{bat_s}.", "route": "prod_ha_status", "fx": None}

        # Generic entity status: "статус потолок", "состояние лампы", "проверь колонку", "как там телевизор?", "что там с ночником?", "как поживает шар?"
        if re.search(r"\b(?:статус|состояние|проверь|как\s+(?:там|пожива\w*)|что\s+(?:сейчас\s+|там\s+)?с)\b", low) and not re.search(r"\b(?:температур\w*|памят\w*|диск\w*|процессор\w*|загрузк\w*|скорост\w*)\b", low):
            states = await self.get_states()
            if not states:
                return {"handled": True, "speech": "Не смог связаться с боевым Home Assistant.", "route": "prod_ha_err", "fx": None}
            raw_eid_m = re.search(r"\b(?:light|switch|media_player|vacuum|humidifier|script)\.[a-z0-9_]+\b", low)
            q_eid = raw_eid_m.group(0) if raw_eid_m else next((eid for pat, eid, _ in _ENTITY_SYNONYMS if re.search(pat, low)), None)
            if q_eid == "__MAIN_LAMP__":
                q_eid = "light.philips_ceiling_d35f_light"
            if q_eid and not q_eid.startswith("__"):
                st_o = self._states_by_id.get(q_eid)
                if st_o is None:
                    return {"handled": True, "speech": "Не нашёл это устройство в боевом Home Assistant.", "route": "prod_ha_status", "fx": None}
                nm = _friendly_ru(st_o)
                st_v = str(st_o.get("state") or "")
                if st_v in ("unavailable", "unknown"):
                    st_ru = "не в сети"
                elif q_eid.startswith("vacuum."):
                    st_ru = _fmt_vacuum_state(st_v)
                elif st_v in ("on", "playing", "cleaning"):
                    st_ru = "включён/работает"
                else:
                    st_ru = "выключен"
                return {"handled": True, "speech": f"{nm.capitalize()}: {st_ru}.", "route": "prod_ha_status", "fx": None}

        # --- 2. VACUUM COMMANDS ---
        if (re.search(r"\b(?:валер(?:а|е|у|ы|ой|ом|к\w*|чик\w*)?|valera|пылесос\w*|пылисос\w*|пелесос\w*|уборк\w*|пылик\w*|пылич\w*|робот\w*|vacuum\.ijai_v19_b227_robot_cleaner)\b", low) and re.search(r"\b(?:запуст\w*|начн\w*|включ\w*|выключ\w*|отключ\w*|зажг\w*|потуш\w*|погас\w*|вруб\w*|подруб\w*|выруб\w*|отруб\w*|пропылесос\w*|уберись|на\s+баз\w*|на\s+зарядк\w*|заряжать\w*|домой|стоп|останов(?!к)\w*|приостанов\w*|законч\w*|пауз\w*|хватит\s+пылесос\w*|хватит|верни)\b", low)) or re.search(r"\bпропылесос\w*\b", low):
            if sp_role == "guest":
                return {"handled": True, "speech": "Управлять пылесосом может только владелец.", "route": "prod_ha_rbac", "fx": None}
            vac_eid = "vacuum.ijai_v19_b227_robot_cleaner"
            if re.search(r"\b(?:на\s+баз\w*|на\s+зарядк\w*|заряжать\w*|домой|верни)\b", low):
                ok = await self.call_service("vacuum", "return_to_base", {"entity_id": vac_eid})
                return {"handled": True, "speech": "Отправил Валеру на базу." if ok else "Не удалось отправить пылесос на базу.", "route": "prod_ha_vacuum", "fx": None}
            if re.search(r"\b(?:пауз\w*|приостанов\w*)\b", low):
                ok = await self.call_service("vacuum", "pause", {"entity_id": vac_eid})
                return {"handled": True, "speech": "Поставил Валеру на паузу." if ok else "Не удалось поставить пылесос на паузу.", "route": "prod_ha_vacuum", "fx": None}
            if re.search(r"\b(?:стоп|останов\w*|законч\w*|выключ\w*|отключ\w*|выруб\w*|отруб\w*|хватит)\b", low):
                ok = await self.call_service("vacuum", "stop", {"entity_id": vac_eid})
                return {"handled": True, "speech": "Остановил Валеру." if ok else "Не удалось остановить пылесос.", "route": "prod_ha_vacuum", "fx": None}
            ok = await self.call_service("vacuum", "start", {"entity_id": vac_eid})
            return {"handled": True, "speech": "Запустил Валеру на уборку." if ok else "Не удалось запустить пылесос.", "route": "prod_ha_vacuum", "fx": None}

        # --- 3. ACTION VERB DETECTION (strict imperatives/polite infinitives; excludes participles & past tense!) ---
        is_on = bool(re.search(r"\b(?:включ(?:и(?:ть|те)?|им|ай|ь)?(?:-ка)?|зажг(?:и|ите)(?:-ка)?|подруб(?:и|ите|ай)(?:-ка)?|вруб(?:и|ите|ай)(?:-ка)?|активиру(?:й|йте)|подда(?:й|йте)|прибав(?:ь|ьте)\s+света|подсвет\w*\s+вкл)\b", low))
        is_off = bool(re.search(r"\b(?:выключ(?:и(?:ть|те)?|им|ай|ь)?(?:-ка)?|отключ(?:и(?:ть|те)?|им|ай)?(?:-ка)?|потуш(?:и|ите)(?:-ка)?|патуши|погас(?:и|ите)(?:-ка)?|пагаси|гаси(?:те)?|туши(?:те)?|выруб(?:и|ите|ай)(?:-ка)?|выроби|отруб(?:и|ите|ай)(?:-ка)?|руб(?:и|ите)|прибе(?:й|йте)|убер(?:и|ите)\s+(?:(?:верхн\w*|основн\w*)\s+)?(?:свет|ламп\w*|потол(?:ок|к)\w*|подсветк\w*))\b", low))
        is_toggle = bool(re.search(r"\b(?:переключ(?:и|ите)(?:-ка)?|щ[её]лкн(?:и|ите)|дерн(?:и|ите))\b", low))

        # Brightness / Color / Color-temp (warm/cold/neutral/kelvin) adjustments (digits + spoken RU numbers + relative deltas!)
        has_recent_light = bool(self._last_light_eid and (time.monotonic() - self._last_light_ts) < 120.0)
        bri_rel_up = bool(re.search(r"\b(?:прибав|увелич|подним|подкрут)\w*\b.*?\bна\s+\d{1,3}\s*(?:%|процент\w*)", low))
        bri_rel_down = bool(re.search(r"\b(?:убав|уменьш|опуст|сниз|скин|затемн)\w*\b.*?\bна\s+\d{1,3}\s*(?:%|процент\w*)", low))
        bri_m = (
            re.search(r"\bяркость\b.*?(-?\d{1,3})\s*(?:%|процент\w*)?", low)
            or re.search(r"(-?\d{1,3})\s*(?:%|процент\w*)", low)
        )
        if bri_m and re.search(r"\bтемператур\w*\b", low) and not re.search(r"(?:кельвин|к\b|k\b)", low):
            return None
        bri_pct_override: int | None = None
        if not bri_m:
            for w_pct, v_pct in _RU_PCT_WORDS:
                if re.search(rf"\b{w_pct}(?:\s+процент\w*)?\b", low) and (has_recent_light or re.search(r"\b(?:яркость|свет|потолок|ламп|лент|подсветк|подсветоч|yeelight|yeelink|шар|филип|филлип|philips|клав[ауеы]|клавоч|клавиатур)\w*", low)):
                    bri_pct_override = v_pct
                    break
        wants_max = bool(re.search(r"\b(?:на\s+(?:максимум|полную(?:\s+(?:мощность|яркость))?|полный|сотку|всю\s+катушку)|в\s+пол\b|максимальную\s+яркость)\b", low))
        wants_min = bool(re.search(r"\b(?:на\s+(?:минимум|минималку|минимальную\s+яркость)|минимальную\s+яркость)\b", low))
        wants_brighter = bool(re.search(r"\b(?:поярче|ярче|светлее|посветлее|прибав\w*\s+яркость|увелич\w*\s+яркость|подним\w*\s+яркость|подкрут\w*\s+яркость)\b", low))
        wants_dimmer = bool(re.search(r"\b(?:потусклее|потемнее|тусклее|темнее|помягче|не\s+так(?:им|ой)\s+ярк\w*|приглуш\w*|пригас\w*|затемн\w*|сниз\w*\s+яркость|убав\w*\s+яркость|уменьш\w*\s+яркость|скин\w*\s+яркость|опуст\w*\s+яркость|потише\s+свет)\b", low))
        wants_reset_color = bool(re.search(r"\b(?:сброс\w*\s+цвет|верн\w*\s+(?:бел\w*|обычн\w*)\s+цвет)\b", low))
        color_hit = ((255, 255, 255), "белый") if wants_reset_color else next((val for stem, val in _COLOR_RGB_MAP.items() if re.search(rf"\b{stem}[а-я]*\b", low)), None)
        color_rgb = color_hit[0] if color_hit else None
        color_name = color_hit[1] if color_hit else ""
        kelvin_m = None if re.search(r"\b(?:рубл\w*|руб\b|доллар\w*|евро|метр\w*|квадрат\w*|ватт\w*|кг|килограмм\w*|грамм\w*|сантиметр\w*|часов)\b", low) else re.search(r"\b([1-9]\d{3,4})(?:к|k|\s+(?:к|k|кельвин\w*))?\b", low)
        kelvin_word_val: int | None = None
        if not kelvin_m and "кельвин" in low:
            for wk, vk in _RU_KELVIN_WORDS:
                if wk in low:
                    kelvin_word_val = vk
                    break
        wants_warm = bool(re.search(r"\b(?:тепл\w*|потеплее|мягк\w*|уютн\w*|желтоват\w*|warm)\b", low))
        wants_cold = bool(re.search(r"\b(?:холодн\w*|похолоднее|ледян\w*|дневн\w*|бодрящ\w*|cold)\b", low))
        wants_neutral = bool(re.search(r"\b(?:нейтральн\w*|обычн\w*\s+(?:свет|цвет)|нормальн\w*\s+(?:свет|цвет)|стандартн\w*\s+(?:свет|цвет))\b", low))
        has_light_kw = bool(re.search(r"\b(?:свет|ламп|лент|подсветк|подсветоч|wled|влед|вэлэд|вилед|уилед|yeelight|yeelink|strip|plus|плюс|елайт|илайт|йелайт|юлайт|клавиатур|клавоч|клав[ауеы]|потолок|потолк|потолоч|шар|филип|филлип|philips|светодиод|цвет|оттен|спектр|освещ|кельвин|к\b|k\b)", low))
        has_adj_verb = bool(re.search(r"\b(?:сдела\w*|хочется|постав\w*|выстав\w*|установ\w*|перекрас\w*|покрас\w*|подкрас\w*|переключ\w*|зада\w*|освет\w*|зале\w*|смен\w*|измен\w*|перевед\w*|пусть|поменя\w*|дай|включ(?:и(?:ть|те)?|им|ай|ь)?|выключ(?:и(?:ть|те)?|им|ай|ь)?|скин\w*|убав\w*|прибав\w*|уменьш\w*|увелич\w*|приглуш\w*|пригас\w*|затемн\w*|сниз\w*|выкрут\w*|вжар\w*|убер\w*|опуст\w*|подним\w*|подкрут\w*|сброс\w*|верн\w*)\b", low))
        _is_bare_adj_noun = bool(re.fullmatch(
            r"(?:красн|син|голуб|бирюз|зелен|желт|оранж|фиолет|розов|бел|тепл|холодн|нейтральн|лазур|малин|бордов|салатов|изумруд|янтар|лимон|пурпур|сиренев|лилов|золот)(?:ов|ев)?(?:ый|ий|ая|яя|ое|ее|ые|ие|ого|его|ой|ей|ую|юю|ых|их)\s+(?!свет\b)\S+(?:\s+\S+)?",
            low,
        ))
        is_short_adj = (not _is_bare_adj_noun) and (
            len(low.split()) <= 3
            or (len(low.split()) == 4 and bool(re.match(r"^(?:цвет|оттенок|температур\w*)\s+", low) or re.search(r"\s+в\s+(?:красн|син|голуб|бирюз|зелен|желт|оранж|фиолет|розов|бел|тепл|холодн|нейтральн|лазур|малин|бордов|салатов|изумруд|янтар|лимон|пурпур|сиренев|лилов|золот)\w*$", low)))
        )
        target_kelvin: int | None = None
        kelvin_label = ""
        if kelvin_m and 1000 <= int(kelvin_m.group(1)) <= 20000 and (has_light_kw or has_recent_light) and (has_adj_verb or is_short_adj):
            target_kelvin = int(kelvin_m.group(1))
            kelvin_label = f"{target_kelvin}K"
        elif kelvin_word_val is not None and (has_light_kw or has_recent_light):
            target_kelvin = kelvin_word_val
            kelvin_label = f"{target_kelvin}K"
        elif wants_warm and (has_light_kw or has_recent_light) and (has_adj_verb or is_short_adj):
            target_kelvin = 3000
            kelvin_label = "тёплый свет"
        elif wants_cold and (has_light_kw or has_recent_light) and (has_adj_verb or is_short_adj):
            target_kelvin = 5700
            kelvin_label = "холодный свет"
        elif wants_neutral and (has_light_kw or has_recent_light) and (has_adj_verb or is_short_adj):
            target_kelvin = 4200
            kelvin_label = "нейтральный свет"

        wants_light_adj = bool(
            (bri_m or bri_pct_override is not None or wants_max or wants_min or wants_brighter or wants_dimmer or wants_reset_color or target_kelvin is not None or (color_rgb and (has_light_kw or has_recent_light)))
            and (has_adj_verb or is_short_adj or bool(bri_m) or bri_pct_override is not None or wants_max or wants_min or wants_brighter or wants_dimmer or wants_reset_color)
        )

        if not (is_on or is_off or is_toggle or wants_light_adj):
            return None

        # Avoid swallowing music/media commands ("включи музыку/песню/радио/дождь/трек")
        if re.search(r"\b(?:музык\w*|песн\w*|трек\w*|радио|альбом\w*|звук\w*\s+дожд|дожд[ья]|океан|камин|кост[её]р|шум\b|таймер\w*|будильник\w*|режим\s+работ|микрофон\w*)\b", low):
            return None

        states = await self.get_states()
        if not states:
            return {"handled": True, "speech": "Не смог достучаться до боевого Home Assistant.", "route": "prod_ha_err", "fx": None}

        # Hard pre-guard: if user explicitly named a safety-blocked entity (NUC_plug, alarm_trigger, etc.), refuse immediately!
        if _BLOCKED_NAME_RE.search(low):
            return {"handled": True, "speech": "Этим системным переключателем я не управляю голосом в целях безопасности.", "route": "prod_ha_blocked", "fx": None}

        # --- 4. BULK LIGHTS ("весь свет" / "свет везде" / "гаси всё" / "все светильники выключи") ---
        if (is_on or is_off) and re.search(
            r"\b(?:вес[ьт]\s+свет|свет\s+(?:везде|в\s+квартир\w*|во\s+вс[её]м\s+доме)|везде\s+(?:\w+\s+)?свет|по\s+всей\s+квартир\w*|во\s+всех\s+комнат\w*|во\s+вс[её]м\s+доме|все\s+(?:ламп\w*|светильник\w*)|(?:погаси(?:-ка)?|потуши(?:-ка)?|гаси|туши|выруби|отруби|выключи)\s+вс[её](?=\s*(?:$|свет\b|в\b|во\b|по\b|дома\b)))\b",
            low,
        ):
            targets = [
                s["entity_id"]
                for s in states
                if s["entity_id"].startswith("light.")
                and s.get("state") not in ("unavailable", "unknown")
                and s["entity_id"] not in _BLOCKED_IN_BULK
            ]
            if not targets:
                return {"handled": True, "speech": "Нет доступных ламп в сети.", "route": "prod_ha_bulk", "fx": None}
            svc = "turn_on" if is_on else "turn_off"
            ok = await self.call_service("light", svc, {"entity_id": targets})
            if not ok:
                return {"handled": True, "speech": "Не удалось переключить свет.", "route": "prod_ha_err", "fx": None}
            return {
                "handled": True,
                "speech": f"{'Включил' if is_on else 'Выключил'} весь доступный свет ({len(targets)}).",
                "route": "prod_ha_bulk",
                "fx": "on" if is_on else "off",
            }

        # --- 5. RESOLVE TARGET ENTITY (raw entity_id -> explicit RU synonyms -> area -> dynamic) ---
        target_eid: str | None = None
        target_label: str = ""
        _raw_eid_m = re.search(r"\b(?:light|switch|media_player|vacuum|humidifier|script|scene|climate|cover|fan)\.[a-z0-9_]+\b", low)
        if _raw_eid_m:
            target_eid = _raw_eid_m.group(0)
            target_label = _friendly_ru(self._states_by_id[target_eid]) if target_eid in self._states_by_id else target_eid
        if target_eid is None:
            for pat, eid, lbl in _ENTITY_SYNONYMS:
                if re.search(pat, low):
                    target_eid = eid
                    target_label = lbl
                    break

        # Special: generic "лампа/лампу" -> prefer exact online "lamp" (ceiling), or whichever of the 2 Philips lamps matches requested state
        if target_eid == "__MAIN_LAMP__":
            cands = ["light.philips_ceiling_d35f_light", "light.xiaomi_philips_smart_led_ball"]
            online = [e for e in cands if self._states_by_id.get(e, {}).get("state") not in ("unavailable", "unknown", None)]
            if not online:
                return {"handled": True, "speech": "Обе лампы сейчас не в сети в боевом Home Assistant.", "route": "prod_ha_unavail", "fx": None}
            if is_off:
                on_now = [e for e in online if self._states_by_id.get(e, {}).get("state") == "on"]
                target_eid = on_now[0] if len(on_now) == 1 else (online[0] if on_now else online[0])
            elif is_on:
                off_now = [e for e in online if self._states_by_id.get(e, {}).get("state") == "off"]
                target_eid = off_now[0] if len(off_now) == 1 else online[0]
            else:
                target_eid = online[0]
            target_label = _friendly_ru(self._states_by_id[target_eid])

        # Special: gradient WLED script
        if target_eid == "__GRADIENT_SCRIPT__":
            sc = "gradient_wled_on" if (is_on or not is_off) else "gradient_wled_off"
            ok = await self.call_service("script", sc, {})
            return {
                "handled": True,
                "speech": ("Включил градиент WLED." if sc.endswith("_on") else "Выключил градиент WLED.") if ok else "Не удалось запустить скрипт градиента.",
                "route": "prod_ha_script",
                "fx": ("on" if sc.endswith("_on") else "off") if ok else None,
            }

        # Special: toilet lights (3 yeelink bulbs)
        if target_eid == "__AREA_TOILET_LIGHT__":
            t_bulbs = ["light.yeelink_monob_cfe8_light", "light.yeelink_monob_eec5_light", "light.yeelink_monob_2ac9_light"]
            online = [e for e in t_bulbs if self._states_by_id.get(e, {}).get("state") not in ("unavailable", "unknown", None)]
            if not online:
                return {"handled": True, "speech": "Лампы в туалете сейчас не в сети в боевом Home Assistant.", "route": "prod_ha_unavail", "fx": None}
            svc = "turn_on" if is_on else ("turn_off" if is_off else "toggle")
            ok = await self.call_service("light", svc, {"entity_id": online})
            return {"handled": True, "speech": f"{'Включил' if svc=='turn_on' else 'Выключил'} свет в туалете." if ok else "Не удалось переключить свет в туалете.", "route": "prod_ha_area", "fx": ("on" if svc == "turn_on" else "off") if ok else None}

        # Area light command: "включи свет в спальне / зале / кухне..."
        if target_eid is None and re.search(r"\b(?:свет[ауе]?|ламп\w*)\b", low):
            matched_area = None
            for aname, stems in _AREA_SYNONYMS.items():
                if any(re.search(rf"\b{st}[а-я]*\b", low) for st in stems):
                    matched_area = aname
                    break
            if matched_area:
                area_lights = [
                    s for s in states
                    if s["entity_id"].startswith("light.")
                    and s["entity_id"] not in _BLOCKED_IN_BULK
                    and self._entity_area.get(s["entity_id"]) == matched_area
                ]
                online = [s["entity_id"] for s in area_lights if s.get("state") not in ("unavailable", "unknown")]
                if area_lights and not online:
                    return {"handled": True, "speech": f"В зоне «{matched_area}» все лампы сейчас не в сети.", "route": "prod_ha_unavail", "fx": None}
                if online:
                    svc = "turn_on" if is_on else ("turn_off" if is_off else "toggle")
                    ok = await self.call_service("light", svc, {"entity_id": online})
                    return {"handled": True, "speech": f"{'Включил' if svc=='turn_on' else 'Выключил'} свет ({matched_area})." if ok else "Не удалось переключить свет.", "route": "prod_ha_area", "fx": ("on" if svc == "turn_on" else "off") if ok else None}
            # Simple "включи свет" / "выключи свет здесь" / "что-то темно стало, включи свет" -> ALL online lights in speaking satellite's room!
            _low_no_em = re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", low)).strip()
            _tail_clause = re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", low.split(",")[-1])).strip() if "," in low else _low_no_em
            _bare_room_re = (
                r"(?:джарвис\s+|пожалуйста\s+)?(?:"
                r"(?:включи(?:-ка)?|включай|выключи(?:-ка)?|выключай|потуши(?:-ка)?|погаси(?:-ка)?|гаси|туши|зажги(?:-ка)?|переключи(?:-ка)?|выруби(?:-ка)?|отруби(?:-ка)?|вруби(?:-ка)?|подруби(?:-ка)?|руби|убери|прибавь)\s+света?(?:\s+(?:здесь|тут))?"
                r"|свет\s+(?:включи(?:-ка)?|включай|выключи(?:-ка)?|выключай|потуши(?:-ка)?|погаси(?:-ка)?|гаси|туши|зажги(?:-ка)?|переключи(?:-ка)?|выруби(?:-ка)?|отруби(?:-ка)?|вруби(?:-ка)?|подруби(?:-ка)?|руби|убери)(?:\s+(?:здесь|тут))?"
                r")(?:\s+пожалуйста)?"
            )
            if re.fullmatch(_bare_room_re, _low_no_em) or re.fullmatch(_bare_room_re, _tail_clause):
                sat_room = self.resolve_room(
                    satellite_entity if from_speaker else None,
                    device_id=device_id,
                    db=db,
                )
                if sat_room:
                    room_lights = [
                        s for s in states
                        if s["entity_id"].startswith("light.")
                        and s["entity_id"] not in _BLOCKED_IN_BULK
                        and self._entity_area.get(s["entity_id"]) == sat_room
                    ]
                    room_online = [s["entity_id"] for s in room_lights if s.get("state") not in ("unavailable", "unknown")]
                    if room_lights and not room_online:
                        return {"handled": True, "speech": f"В зоне «{sat_room}» все лампы сейчас не в сети.", "route": "prod_ha_unavail", "fx": None}
                    if room_online:
                        svc = "turn_on" if is_on else ("turn_off" if is_off else "toggle")
                        ok = await self.call_service("light", svc, {"entity_id": room_online})
                        return {
                            "handled": True,
                            "speech": f"{'Включил' if svc=='turn_on' else 'Выключил'} весь свет ({sat_room}, {len(room_online)})." if ok else f"Не удалось переключить свет ({sat_room}).",
                            "route": "prod_ha_area",
                            "fx": ("on" if svc == "turn_on" else "off") if ok else None,
                        }
                target_eid = "light.xiaomi_philips_smart_led_ball"
                target_label = "лампу шар Филипс"

        # Dynamic fuzzy match across ALL non-blocked entities (picks up newly added devices automatically!)
        if target_eid is None:
            dom_hint = "light" if (wants_light_adj or re.search(r"\b(?:свет|ламп\w*)\b", low)) else None
            dyn = self._find_dynamic_entity(low, states, domain_hint=dom_hint)
            if dyn is not None:
                target_eid = dyn["entity_id"]
                target_label = _friendly_ru(dyn)

        # Follow-up target memory: "а теперь сделай тёплым" / "поярче" / "выключи её" / bare "выключи" within 2 min
        if target_eid is None and has_recent_light and (wants_light_adj or re.search(r"\b(?:е[её]|его|обратно|также)\b", low) or low in ("включи", "выключи", "потуши", "погаси", "выруби", "отруби")):
            target_eid = self._last_light_eid
            if target_eid and target_eid in self._states_by_id:
                target_label = _friendly_ru(self._states_by_id[target_eid])

        if not target_eid:
            return None

        if _is_blocked(target_eid):
            return {"handled": True, "speech": "Этим системным переключателем я не управляю голосом в целях безопасности.", "route": "prod_ha_blocked", "fx": None}

        _acc_overrides = {
            "light.xiaomi_philips_smart_led_ball": "лампу шар Филипс",
            "light.philips_ceiling_d35f_light": "лампу",
            "light.klaviatura": "подсветку клавиатуры",
            "light.yeelight_stripe_0x0000000012a85e99": "ленту Yeelight",
            "light.yeelink_strip2_f754_light": "ленту Yeelight Plus",
            "light.wled": "потолок",
            "light.lumi_mgl03_09bc_indicator_light": "индикатор шлюза",
            "switch.tv_plug": "розетку телевизора",
            "switch.wled_nightlight": "ночник WLED",
        }
        target_label = _acc_overrides.get(target_eid, target_label)

        if sp_role == "guest" and target_eid in _GUEST_DENY_ENTITIES:
            return {"handled": True, "speech": "Отключать питание этой техники может только владелец.", "route": "prod_ha_rbac", "fx": None}

        st_obj = self._states_by_id.get(target_eid)
        if st_obj is None:
            return {"handled": True, "speech": f"Не нашёл «{target_label}» в боевом Home Assistant.", "route": "prod_ha_missing", "fx": None}
        if st_obj.get("state") in ("unavailable", "unknown"):
            return {"handled": True, "speech": f"Устройство «{target_label}» сейчас не в сети в боевом Home Assistant.", "route": "prod_ha_unavail", "fx": None}

        dom = target_eid.split(".")[0]

        # Brightness / color / color-temp controls on lights
        if dom == "light" and wants_light_adj and not (is_off and not color_rgb and not bri_m and target_kelvin is None):
            attrs = st_obj.get("attributes") or {}
            modes = set(attrs.get("supported_color_modes") or [])
            payload: dict[str, Any] = {"entity_id": target_eid}
            desc_parts = []
            if bri_m:
                raw_pct = int(bri_m.group(1))
                if bri_rel_up or bri_rel_down:
                    cur_bri = int((attrs.get("brightness") or 128))
                    cur_pct = round(cur_bri * 100 / 255)
                    pct = max(1, min(100, cur_pct + raw_pct if bri_rel_up else cur_pct - raw_pct))
                else:
                    pct = max(1, min(100, raw_pct))
                payload["brightness_pct"] = pct
                desc_parts.append(f"яркость {pct}%")
            elif bri_pct_override is not None:
                payload["brightness_pct"] = bri_pct_override
                desc_parts.append(f"яркость {bri_pct_override}%")
            elif wants_max:
                payload["brightness_pct"] = 100
                desc_parts.append("яркость 100%")
            elif wants_min:
                payload["brightness_pct"] = 5
                desc_parts.append("яркость 5%")
            elif wants_brighter or wants_dimmer:
                cur_bri = int((attrs.get("brightness") or 128))
                cur_pct = round(cur_bri * 100 / 255)
                new_pct = min(100, cur_pct + 25) if wants_brighter else max(5, cur_pct - 25)
                payload["brightness_pct"] = new_pct
                desc_parts.append(f"яркость {new_pct}%")
            if target_kelvin is not None:
                if "color_temp" in modes:
                    min_k = int(attrs.get("min_color_temp_kelvin") or 2700)
                    max_k = int(attrs.get("max_color_temp_kelvin") or 6500)
                    clamped_k = max(min_k, min(max_k, target_kelvin))
                    payload["color_temp_kelvin"] = clamped_k
                    desc_parts.append(kelvin_label or f"{clamped_k}K")
                elif "rgb" in modes:
                    payload["rgb_color"] = [255, 165, 60] if target_kelvin <= 3400 else ([210, 230, 255] if target_kelvin >= 5000 else [255, 245, 230])
                    desc_parts.append(kelvin_label or "оттенок")
            elif color_rgb:
                if "rgb" in modes or "hs" in modes:
                    payload["rgb_color"] = list(color_rgb)
                    desc_parts.append(f"{color_name} цвет" if color_name else "цвет")
                elif "color_temp" in modes:
                    min_k = int(attrs.get("min_color_temp_kelvin") or 2700)
                    max_k = int(attrs.get("max_color_temp_kelvin") or 6500)
                    payload["color_temp_kelvin"] = max_k if color_rgb[2] > color_rgb[0] else min_k
                    desc_parts.append(f"{color_name} оттенок" if color_name else "оттенок")
            if len(payload) == 1:
                return {"handled": True, "speech": f"Лампа «{target_label}» не поддерживает такую настройку цвета.", "route": "prod_ha_unsupported", "fx": None}
            ok = await self.call_service("light", "turn_on", payload)
            if ok:
                self._last_light_eid = target_eid
                self._last_light_ts = time.monotonic()
            return {
                "handled": True,
                "speech": (f"Обновил {target_label}: {', '.join(desc_parts)}." if ok else f"Не удалось изменить {target_label}."),
                "route": "prod_ha_light_adj",
                "fx": "on" if ok else None,
            }

        # Never let brightness/color-only triggers (e.g. "заряд компьютера 80%", "громкость колонки 30%") fall through to toggle non-lights!
        if not (is_on or is_off or is_toggle):
            return None

        # Standard turn_on / turn_off / toggle (vacuum must NEVER receive turn_on/turn_off/toggle!)
        if dom == "vacuum":
            if is_on:
                svc = "start"
            elif is_off:
                svc = "stop"
            else:
                return None
        else:
            svc = "turn_on" if is_on else ("turn_off" if is_off else "toggle")
        if dom == "script":
            svc = "turn_on"
        ok = await self.call_service(dom, svc, {"entity_id": target_eid})
        if not ok:
            return {"handled": True, "speech": f"Не удалось выполнить команду для «{target_label}».", "route": "prod_ha_err", "fx": None}
        if dom == "light":
            self._last_light_eid = target_eid
            self._last_light_ts = time.monotonic()

        fx_val = "on" if svc == "turn_on" else ("off" if svc == "turn_off" else None)
        verb_ru = "Включил" if svc == "turn_on" else ("Выключил" if svc == "turn_off" else "Переключил")
        return {
            "handled": True,
            "speech": f"{verb_ru} {target_label}.",
            "route": "prod_ha_ctrl",
            "fx": fx_val,
        }
