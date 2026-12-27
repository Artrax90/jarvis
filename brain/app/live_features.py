"""Naz Louis (ADA) inspired features for Jarvis Brain:
1) Travel duration / route estimation via OpenStreetMap Nominatim + OSRM (zero API key needed).
2) Live HUD aggregator (SCD41, LD2410, weather, recent turns, display brightness, pc-agent).
3) Safe pc-agent bridge (status, create project folder, allowlisted app launch).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from urllib.parse import quote as url_quote

import aiohttp

from .db import JarvisDB

_LOGGER = logging.getLogger("jarvis_brain.live_features")

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org/route/v1"
USER_AGENT = "JarvisHomeAssistant/1.0"

PC_AGENT_URL = os.environ.get("PC_AGENT_URL", "").strip().rstrip("/")
PC_AGENT_TOKEN = os.environ.get("PC_AGENT_TOKEN", "").strip()

CO2_ENTITY = "sensor.dzharvis_kolonka_test_co2_v_komnate"
TEMP_ENTITY = "sensor.dzharvis_kolonka_test_temperatura_v_komnate"
HUM_ENTITY = "sensor.dzharvis_kolonka_test_vlazhnost_v_komnate"
RADAR_PRES_ENTITY = "binary_sensor.dzharvis_kolonka_test_prisutstvie_radar"
RADAR_MOV_ENTITY = "binary_sensor.dzharvis_kolonka_test_dvizhenie_radar"
RADAR_DIST_ENTITY = "sensor.dzharvis_kolonka_test_rasstoianie_radar"
DISP_BRI_ENTITY = "number.dzharvis_kolonka_test_iarkost_displeia"

_GEO_CACHE: dict[str, tuple[float, float, str]] = {}


def _safe_float(d: dict | None) -> float | None:
    if not isinstance(d, dict):
        return None
    try:
        v = str(d.get("state", "")).strip()
        if v in ("", "unknown", "unavailable", "none", "None"):
            return None
        return float(v)
    except Exception:
        return None


def _fmt_duration_ru(seconds: float) -> str:
    mins = max(1, int(round(seconds / 60.0)))
    if mins < 60:
        return f"{mins} мин"
    hrs = mins // 60
    rem = mins % 60
    return f"{hrs} ч {rem} мин" if rem else f"{hrs} ч"


async def _geocode(place: str) -> tuple[float, float, str] | None:
    key = place.strip().lower()
    if not key:
        return None
    if key in _GEO_CACHE:
        return _GEO_CACHE[key]
    url = f"{NOMINATIM_URL}?q={url_quote(place)}&format=json&limit=1&accept-language=ru"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as session:
            async with session.get(url, headers={"User-Agent": USER_AGENT}) as resp:
                if resp.status != 200:
                    return None
                arr = await resp.json()
                if not isinstance(arr, list) or not arr:
                    return None
                item = arr[0]
                lat, lon = float(item["lat"]), float(item["lon"])
                disp = str(item.get("display_name") or place).split(",")[0].strip()
                res = (lat, lon, disp)
                _GEO_CACHE[key] = res
                return res
    except Exception as e:
        _LOGGER.debug("Nominatim geocode failed for %s: %s", place, e)
        return None


def get_adaptive_display_config(db: JarvisDB) -> dict:
    return {
        "enabled": db.get_setting("adaptive_disp_enabled", "0") == "1",
        "night_start": db.get_setting("adaptive_disp_night_start", "23:30") or "23:30",
        "night_end": db.get_setting("adaptive_disp_night_end", "07:30") or "07:30",
        "night_bri": int(float(db.get_setting("adaptive_disp_night_bri", "20") or 20)),
        "day_bri": int(float(db.get_setting("adaptive_disp_day_bri", "100") or 100)),
        "night_vol": int(float(db.get_setting("adaptive_disp_night_vol", "30") or 30)),
        "day_vol": int(float(db.get_setting("adaptive_disp_day_vol", "50") or 50)),
        "last_phase": db.get_setting("adaptive_disp_last_phase", "") or "",
    }


def _save_traffic_fallback(res: dict) -> dict:
    res.setdefault("traffic_delay_min", 0)
    res.setdefault("source", "osrm")
    return res


async def _try_tomtom_route(
    api_key: str,
    g_orig: tuple[float, float, str],
    g_dest: tuple[float, float, str],
    mode: str,
) -> dict | None:
    travel_mode = "pedestrian" if mode == "walking" else "car"
    coords = f"{g_orig[0]},{g_orig[1]}:{g_dest[0]},{g_dest[1]}"
    url = (
        f"https://api.tomtom.com/routing/1/calculateRoute/{coords}/json"
        f"?key={url_quote(api_key)}&traffic=true&travelMode={travel_mode}"
    )
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as session:
            async with session.get(url, headers={"User-Agent": USER_AGENT}) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                routes = data.get("routes") or []
                if not routes:
                    return None
                summary = routes[0].get("summary") or {}
                dist_km = round(float(summary.get("lengthInMeters") or 0) / 1000.0, 1)
                dur_sec = float(summary.get("travelTimeInSeconds") or 0)
                delay_sec = float(summary.get("trafficDelayInSeconds") or 0)
                delay_min = max(0, int(round(delay_sec / 60.0)))
                dur_txt = _fmt_duration_ru(dur_sec)
                mode_ru = "пешком" if mode == "walking" else "на машине"
                tr_txt = f" (пробки +{delay_min} мин)" if (mode != "walking" and delay_min > 0) else ""
                speech = f"До «{g_dest[2]}» {mode_ru} примерно {dist_km:g} км — около {dur_txt}{tr_txt}."
                return {
                    "ok": True,
                    "origin": g_orig[2],
                    "destination": g_dest[2],
                    "mode": mode,
                    "distance_km": dist_km,
                    "duration_sec": int(round(dur_sec)),
                    "duration_text": dur_txt,
                    "traffic_delay_min": delay_min,
                    "source": "tomtom",
                    "speech": speech,
                }
    except Exception as e:
        _LOGGER.debug("TomTom route failed: %s", e)
        return None


async def estimate_travel(db: JarvisDB, destination: str, mode: str = "driving", origin: str = "") -> dict:
    """Calculate distance and travel duration (with live traffic via TomTom if configured, else OSRM)."""
    dest_clean = destination.strip()
    low_dest = dest_clean.lower()
    city = (db.get_setting("city") or "Москва").strip()
    home_addr = (db.get_setting("home_address") or city).strip()
    work_addr = (db.get_setting("work_address") or "").strip()

    if low_dest in ("работа", "работы", "работу", "на работу", "до работы"):
        if not work_addr:
            return {"ok": False, "error": "Адрес работы не задан. Скажите: «запомни адрес работы: …»"}
        dest_clean = work_addr
    elif low_dest in ("дом", "дома", "домой", "до дома"):
        dest_clean = home_addr
    elif city.lower() not in low_dest and len(dest_clean.split()) <= 4:
        dest_clean = f"{city}, {dest_clean}"

    orig_clean = origin.strip() or home_addr
    if orig_clean.lower() in ("дом", "дома"):
        orig_clean = home_addr

    g_orig, g_dest = await asyncio.gather(_geocode(orig_clean), _geocode(dest_clean))
    if not g_orig or not g_dest:
        return {"ok": False, "error": "Не удалось найти координаты одного из адресов."}

    # Try live traffic via TomTom if user saved a free API key
    tt_key = (db.get_setting("tomtom_api_key") or os.environ.get("TOMTOM_API_KEY", "")).strip()
    if tt_key:
        tt_res = await _try_tomtom_route(tt_key, g_orig, g_dest, mode)
        if tt_res is not None:
            return tt_res

    profile = "foot" if mode == "walking" else "driving"
    # OSRM expects lon,lat order
    osrm_req = f"{OSRM_URL}/{profile}/{g_orig[1]},{g_orig[0]};{g_dest[1]},{g_dest[0]}?overview=false"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6.0)) as session:
            async with session.get(osrm_req, headers={"User-Agent": USER_AGENT}) as resp:
                if resp.status != 200:
                    return {"ok": False, "error": f"OSRM HTTP {resp.status}"}
                data = await resp.json()
                routes = data.get("routes") or []
                if not routes:
                    return {"ok": False, "error": "Маршрут не найден."}
                rt = routes[0]
                dist_km = round(float(rt.get("distance") or 0) / 1000.0, 1)
                dur_sec = float(rt.get("duration") or 0)
                dur_txt = _fmt_duration_ru(dur_sec)
                mode_ru = "пешком" if mode == "walking" else "на машине"
                speech = f"До «{g_dest[2]}» {mode_ru} примерно {dist_km:g} км — около {dur_txt}."
                return _save_traffic_fallback({
                    "ok": True,
                    "origin": g_orig[2],
                    "destination": g_dest[2],
                    "mode": mode,
                    "distance_km": dist_km,
                    "duration_sec": int(round(dur_sec)),
                    "duration_text": dur_txt,
                    "speech": speech,
                })
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _pc_cfg(db: JarvisDB) -> tuple[str, str]:
    url = (db.get_setting("pc_agent_url") or PC_AGENT_URL or "").strip().rstrip("/")
    tok = (db.get_setting("pc_agent_token") or PC_AGENT_TOKEN or "").strip()
    return url, tok


async def call_pc_agent(db: JarvisDB, method: str, path: str, body: dict | None = None, timeout_sec: float = 2.5) -> dict:
    url, tok = _pc_cfg(db)
    if not url or not tok:
        return {"ok": False, "offline": True, "error": "PC-агент не настроен"}
    headers = {"Authorization": f"Bearer {tok}"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_sec)) as session:
            if method.upper() == "GET":
                async with session.get(f"{url}{path}", headers=headers) as resp:
                    if resp.status < 300:
                        return await resp.json()
                    return {"ok": False, "error": f"HTTP {resp.status}"}
            async with session.post(f"{url}{path}", json=body or {}, headers=headers) as resp:
                if resp.status < 300:
                    return await resp.json()
                return {"ok": False, "error": f"HTTP {resp.status}"}
    except Exception:
        return {"ok": False, "offline": True, "error": "ПК сейчас не в сети"}


async def fetch_live_hud(db: JarvisDB, scheduler) -> dict:
    """Compact live snapshot for the Web UI Live Widgets HUD."""
    w_eid = db.get_setting("ha_weather") or "weather.forecast_home_assistant"
    co2_d, tmp_d, hum_d, rp_d, rm_d, rd_d, w_d, db_d, pc_d = await asyncio.gather(
        scheduler._ha_get(f"/api/states/{CO2_ENTITY}"),
        scheduler._ha_get(f"/api/states/{TEMP_ENTITY}"),
        scheduler._ha_get(f"/api/states/{HUM_ENTITY}"),
        scheduler._ha_get(f"/api/states/{RADAR_PRES_ENTITY}"),
        scheduler._ha_get(f"/api/states/{RADAR_MOV_ENTITY}"),
        scheduler._ha_get(f"/api/states/{RADAR_DIST_ENTITY}"),
        scheduler._ha_get(f"/api/states/{w_eid}"),
        scheduler._ha_get(f"/api/states/{DISP_BRI_ENTITY}"),
        call_pc_agent(db, "GET", "/status", timeout_sec=1.5),
    )
    w_attrs = (w_d or {}).get("attributes") or {} if isinstance(w_d, dict) else {}
    turns = db.get_recent_turns(max_age_sec=86400.0, limit=8) if hasattr(db, "get_recent_turns") else []
    return {
        "ok": True,
        "climate": {
            "co2": _safe_float(co2_d),
            "temp": _safe_float(tmp_d),
            "humidity": _safe_float(hum_d),
        },
        "radar": {
            "presence": isinstance(rp_d, dict) and str(rp_d.get("state", "")).lower() == "on",
            "motion": isinstance(rm_d, dict) and str(rm_d.get("state", "")).lower() == "on",
            "distance_cm": _safe_float(rd_d),
        },
        "weather": {
            "city": db.get_setting("city") or "Москва",
            "temp": w_attrs.get("temperature"),
            "condition": (w_d or {}).get("state", "") if isinstance(w_d, dict) else "",
        },
        "display_brightness": int(round(_safe_float(db_d) or 100)),
        "pc": pc_d,
        "turns": turns,
        "home_address": db.get_setting("home_address") or "",
        "work_address": db.get_setting("work_address") or "",
        "has_tomtom_key": bool((db.get_setting("tomtom_api_key") or os.environ.get("TOMTOM_API_KEY", "")).strip()),
        "adaptive_display": get_adaptive_display_config(db),
    }


_APP_ALIASES = {
    "хром": "chrome",
    "chrome": "chrome",
    "браузер": "chrome",
    "блокнот": "notepad",
    "notepad": "notepad",
    "калькулятор": "calc",
    "проводник": "explorer",
    "терминал": "terminal",
    "vscode": "vscode",
    "код": "vscode",
    "блендер": "blender",
    "blender": "blender",
}


async def handle_ada_voice_skill(raw_text: str, t_clean: str, db: JarvisDB) -> dict | None:
    """Handle Naz-Louis-inspired voice skills: travel duration, saved addresses, and pc-agent control."""
    low = (t_clean or "").lower().replace("ё", "е").strip(" .!?")
    raw = (raw_text or t_clean or "").strip()

    # 1. Save home / work address
    m_addr = re.match(
        r"^(?:пожалуйста\s+|джарвис\s+)?запомни\s+(?:адрес\s+(дома|работы)|(домашний)\s+адрес)\s*[:,-]?\s*(.+)$",
        raw,
        re.IGNORECASE,
    )
    if m_addr:
        is_work = (m_addr.group(1) or "").lower() == "работы"
        addr = m_addr.group(3).strip(" «»\"'.")
        if len(addr) >= 3:
            db.set_setting("work_address" if is_work else "home_address", addr)
            lbl = "работы" if is_work else "дома"
            return {"speech": f"Запомнил адрес {lbl}: {addr}.", "route": "skill_save_address"}

    # 2. Travel duration ("сколько ехать до ...", "сколько идти до ...")
    m_tr = re.search(r"сколько\s+(ехать|добираться|идти|пешком\s+до)\s+(?:до\s+|в\s+|на\s+)?(.+)$", low)
    if m_tr:
        verb = m_tr.group(1)
        dest = m_tr.group(2).strip(" ?.,!")
        if dest and len(dest) >= 2:
            mode = "walking" if ("идти" in verb or "пешком" in verb) else "driving"
            res = await estimate_travel(db, dest, mode=mode)
            if res.get("ok"):
                return {"speech": res["speech"], "route": "skill_travel"}
            return {"speech": res.get("error") or "Не удалось посчитать маршрут.", "route": "skill_travel"}

    # 3. PC status ("статус компьютера", "что загружает пк")
    if re.search(r"\b(?:статус\s+(?:компьютера|пк)|что\s+загружает\s+(?:компьютер|пк)|нагрузка\s+на\s+(?:компьютер|пк))\b", low):
        st = await call_pc_agent(db, "GET", "/status", timeout_sec=2.0)
        if not st.get("ok"):
            return {"speech": "Компьютер сейчас не на связи (PC-агент выключен или недоступен).", "route": "skill_pc_status"}
        bits = [f"ПК {st.get('hostname', '')} в сети"]
        if st.get("cpu_pct") is not None:
            bits.append(f"процессор {st['cpu_pct']}%")
        if st.get("ram_pct") is not None:
            bits.append(f"память {st['ram_pct']}%")
        if st.get("disk_free_gb") is not None:
            bits.append(f"свободно на диске {st['disk_free_gb']} ГБ")
        return {"speech": ", ".join(bits) + ".", "route": "skill_pc_status"}

    # 4. Create project folder on PC
    m_proj = re.match(r"^(?:пожалуйста\s+|джарвис\s+)?создай\s+папку\s+(?:проекта\s+)?(.+?)(?:\s+на\s+(?:компьютере|пк))?$", raw, re.IGNORECASE)
    if m_proj:
        name = m_proj.group(1).strip(" «»\"'.")
        res = await call_pc_agent(db, "POST", "/project/create", {"name": name}, timeout_sec=3.0)
        if res.get("ok"):
            return {"speech": f"Создал папку проекта «{res['name']}» на компьютере.", "route": "skill_pc_project"}
        return {"speech": f"Не удалось создать папку на компьютере: {res.get('error', 'нет связи')}.", "route": "skill_pc_project"}

    # 5. Open allowlisted app on PC
    m_app = re.match(r"^(?:пожалуйста\s+|джарвис\s+)?открой\s+(.+?)\s+на\s+(?:компьютере|пк)$", low)
    if m_app:
        word = m_app.group(1).strip()
        app_key = _APP_ALIASES.get(word)
        if not app_key:
            return {"speech": f"Приложение «{word}» не в списке разрешённых для запуска.", "route": "skill_pc_app"}
        res = await call_pc_agent(db, "POST", "/app/open", {"app": app_key}, timeout_sec=2.5)
        if res.get("ok"):
            return {"speech": f"Открываю {word} на компьютере.", "route": "skill_pc_app"}
        return {"speech": "Компьютер сейчас не отвечает.", "route": "skill_pc_app"}

    # 6. Parts & Electronics Inventory ("запиши в инвентарь", "заказал", "приехали", "есть ли у меня", "что едет")
    m_inv_add = re.match(
        r"^(?:пожалуйста\s+|джарвис\s+)?(?:"
        r"(?:запиши|добавь)\s+(?:(?:в|на)\s+)?(?:инвентар\w*|склад\w*|детал\w*)\s*[:,-]?\s*(.+)"
        r"|(заказал\w*|приехал\w*|пришл\w*|купил\w*)\s+(?:(?:нов(?:ый|ую|ое|ые))\s+)?(.+)"
        r")$",
        raw,
        re.IGNORECASE,
    )
    if m_inv_add and hasattr(db, "add_part"):
        verb = (m_inv_add.group(2) or "").lower()
        body = (m_inv_add.group(1) or m_inv_add.group(3) or "").strip(" .!?")
        # Avoid intercepting "купил хлеб" grocery items unless clearly electronics or explicit inventory
        is_explicit = bool(m_inv_add.group(1))
        is_elec = bool(re.search(r"esp|плат\w*|датчик\w*|диод\w*|кольц\w*|резистор\w*|конденсатор\w*|усил\w*|динамик\w*|кабель\w*|провод\w*|экран\w*|диспле\w*|радар\w*|блок\s+питан|бп|шлейф\w*|разъ[её]м\w*|переходник\w*|scd41|ld2410|max98357|es8311|es7210|ws2812|gc9a01|ft6336", body, re.IGNORECASE))
        if is_explicit or is_elec:
            m_loc = re.search(r"\b(?:в|на)\s+([^,.]+(?:коробк\w*|ящик\w*|полк\w*|стол\w*|шкаф\w*|кейс\w*|пакет\w*).*)$", body, re.IGNORECASE)
            loc = m_loc.group(1).strip() if m_loc else ""
            if m_loc:
                body = body[: m_loc.start()].strip(" ,.-")
            m_qty = re.match(r"^(\d+)\s*(?:шт\w*\.?|штук\w*|x|×)?\s*(.+)$", body, re.IGNORECASE)
            qty = int(m_qty.group(1)) if m_qty else 1
            part_name = (m_qty.group(2) if m_qty else body).strip(" ,.-")
            status = "ordered" if verb.startswith("заказ") else "stock"
            if len(part_name) >= 2:
                item = db.add_part(name=part_name, qty=qty, location=loc, status=status)
                st_txt = "отметил в заказах" if status == "ordered" else "добавил на склад"
                loc_txt = f" (место: {loc})" if loc else ""
                return {"speech": f"Готово, {st_txt}: {item['name']} — {item['qty']} шт{loc_txt}.", "route": "skill_inventory_add"}

    if re.search(r"\b(?:что\s+(?:есть\s+)?на\s+складе(?:\s+детал\w*)?|список\s+деталей|покажи\s+склад(?:\s+детал\w*)?)\b", low) and hasattr(db, "list_parts"):
        items = db.list_parts(status="stock")
        if not items:
            return {"speech": "На складе деталей пока пусто.", "route": "skill_inventory_list"}
        summary = ", ".join(f"{it['name']} ({it['qty']} шт.)" for it in items[:8])
        return {"speech": f"На складе сейчас: {summary}.", "route": "skill_inventory_list"}

    if re.search(r"\b(?:что\s+(?:едет|в\s+заказах|заказано)|какие\s+детали\s+едут|список\s+заказов\s+детал)\b", low) and hasattr(db, "list_parts"):
        items = db.list_parts(status="ordered")
        if not items:
            return {"speech": "В списке ожидаемых деталей пока пусто.", "route": "skill_inventory_ordered"}
        summary = ", ".join(f"{it['name']} ({it['qty']} шт.)" for it in items[:6])
        return {"speech": f"Сейчас в заказах: {summary}.", "route": "skill_inventory_ordered"}

    m_inv_find = re.search(r"(?:есть\s+ли\s+у\s+меня|где\s+(?:лежит|лежат|у\s+меня)|сколько\s+у\s+меня\s+(?:осталось\s+)?)\s+(.+)$", low)
    if m_inv_find and hasattr(db, "list_parts"):
        q_part = m_inv_find.group(1).strip(" ?.!")
        # Skip non-hardware queries
        if len(q_part) >= 3 and not re.search(r"\b(?:денег|времени|напоминан|замет|будильник|встреч|дел)\b", q_part):
            hits = db.list_parts(q=q_part)
            if hits:
                parts_txt = []
                for h in hits[:4]:
                    st_lbl = "в наличии" if h["status"] == "stock" else ("едет" if h["status"] == "ordered" else "израсходовано")
                    loc_s = f", лежит: {h['location']}" if h.get("location") else ""
                    parts_txt.append(f"{h['name']} — {h['qty']} шт. ({st_lbl}{loc_s})")
                return {"speech": "На складе нашлось: " + "; ".join(parts_txt) + ".", "route": "skill_inventory_find"}

    return None
