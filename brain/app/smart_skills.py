"""Built-in contextual, multitasking, everyday, and Tony-Stark smart-speaker skills for Jarvis Brain."""

from __future__ import annotations

import ast
import asyncio
from datetime import datetime, timedelta
import json
import logging
import operator
import re
import time

import aiohttp

from .db import JarvisDB
from .ru_nlp import parse_duration_seconds

_LOGGER = logging.getLogger("jarvis_brain.smart_skills")

NIGHTLIGHT_ENTITY = "switch.dzharvis_kolonka_test_nochnik_koltsa"
CO2_ENTITY = "sensor.dzharvis_kolonka_test_co2_v_komnate"
TEMP_ENTITY = "sensor.dzharvis_kolonka_test_temperatura_v_komnate"
HUM_ENTITY = "sensor.dzharvis_kolonka_test_vlazhnost_v_komnate"
RADAR_PRES_ENTITY = "binary_sensor.dzharvis_kolonka_test_prisutstvie_radar"
RADAR_MOV_ENTITY = "binary_sensor.dzharvis_kolonka_test_dvizhenie_radar"
RADAR_DIST_ENTITY = "sensor.dzharvis_kolonka_test_rasstoianie_radar"

_CBR_CACHE: tuple[float, dict] = (0.0, {})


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


def _fmt_num_ru(val: float, decimals: int = 1) -> str:
    s = f"{val:.{decimals}f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


_COOKING_TIMES: list[tuple[str, str, int, str]] = [
    (r"яйц\w*.*всмятку", "яйца всмятку", 3 * 60, "3 минуты после закипания"),
    (r"яйц\w*.*(?:мешоч\w*|в\s+мешочек)", "яйца в мешочек", 5 * 60, "5 минут после закипания"),
    (r"яйц\w*.*вкрутую", "яйца вкрутую", 9 * 60, "9 минут после закипания"),
    (r"\bяйц\w*|\bяиц\b", "яйца", 9 * 60, "всмятку 3 минуты, в мешочек 5 минут, вкрутую 9 минут после закипания"),
    (r"пельмен\w*", "пельмени", 6 * 60, "5–7 минут после всплытия на среднем огне"),
    (r"вареник\w*", "вареники", 4 * 60, "3–5 минут после всплытия"),
    (r"макарон\w*|спагетт\w*|паст\w*", "макароны", 8 * 60, "7–9 минут до состояния аль денте (или по времени на упаковке)"),
    (r"\bрис\b|риса", "рис", 15 * 60, "15 минут под крышкой на слабом огне, потом ещё 5 минут настояться"),
    (r"гречк\w*|греч\w*", "гречку", 15 * 60, "15 минут на слабом огне под крышкой (пропорция 1 к 2)"),
    (r"картош\w*|картофел\w*", "картошку", 20 * 60, "20–25 минут после закипания (целую — до мягкости вилкой)"),
    (r"сосиск\w*", "сосиски", 4 * 60, "3–5 минут после закипания на медленном огне"),
    (r"куриц\w*|грудк\w*|филе", "куриное филе", 20 * 60, "20 минут после закипания; целую курицу — около 45–50 минут"),
    (r"креветк\w*", "креветки", 3 * 60, "2–3 минуты для очищенных, варёно-мороженые — просто довести до кипения"),
    (r"овсянк\w*|геркулес\w*", "овсянку", 5 * 60, "5–7 минут на медленном огне (или 15 минут для цельных хлопьев)"),
    (r"кукуруз\w*", "кукурузу", 25 * 60, "молодую — 20–25 минут, зрелую — 40–60 минут"),
]

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _eval_math_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_math_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        left = _eval_math_ast(node.left)
        right = _eval_math_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 12:
            raise ValueError("Exponent too large")
        return float(_SAFE_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return float(_SAFE_OPS[type(node.op)](_eval_math_ast(node.operand)))
    raise ValueError("Unsupported expression")


def _try_quick_math(low: str) -> str | None:
    if not re.search(
        r"(?:сколько\s+(?:будет|получится)|посчитай|вычисли|\d+\s*(?:процент|%|плюс|минус|умнож|раздел|\+|\-|\*|/)\s*\d*)",
        low,
    ):
        return None
    # Percent pattern: "15 процентов от 2400"
    m_pct = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:процент\w*|%)\s+(?:от|из)\s+(\d+(?:[.,]\d+)?)", low)
    if m_pct:
        p = float(m_pct.group(1).replace(",", "."))
        base = float(m_pct.group(2).replace(",", "."))
        res = base * p / 100.0
        pw = _ru_plural(int(round(p)), "процент", "процента", "процентов") if abs(p - round(p)) < 1e-6 else "процента"
        return f"{_fmt_num_ru(p, 2)} {pw} от {_fmt_num_ru(base, 2)} — это {_fmt_num_ru(res, 2)}."

    expr = low
    expr = re.sub(r"^(?:пожалуйста\s+|джарвис\s+)?(?:сколько\s+будет|сколько\s+получится|посчитай|вычисли)\s+", "", expr).strip(" .!?=")
    expr = expr.replace(",", ".").replace("×", "*").replace("÷", "/")
    expr = re.sub(r"\bумнож\w*\s+на\b|\bна\b", "*", expr)
    expr = re.sub(r"\bраздел\w*\s+на\b|\bподел\w*\s+на\b|\bделить\s+на\b", "/", expr)
    expr = re.sub(r"\bплюс\b|\bприбавить\b", "+", expr)
    expr = re.sub(r"\bминус\b|\bвычесть\b", "-", expr)
    expr = re.sub(r"\bв\s+квадрате\b", "**2", expr)
    expr = re.sub(r"\bв\s+кубе\b", "**3", expr)
    if not re.fullmatch(r"[\d\s.+\-*/()]+", expr):
        return None
    if not re.search(r"[+\-*/]", expr) or not re.search(r"\d", expr):
        return None
    try:
        tree = ast.parse(expr, mode="eval")
        val = _eval_math_ast(tree)
        if abs(val) > 1e12:
            return None
        return f"Получится {_fmt_num_ru(val, 2)}."
    except Exception:
        return None


async def _fetch_cbr_rates() -> dict:
    global _CBR_CACHE
    now_ts = time.time()
    if _CBR_CACHE[1] and (now_ts - _CBR_CACHE[0]) < 1800:
        return _CBR_CACHE[1]
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as session:
            async with session.get("https://www.cbr-xml-daily.ru/daily_json.js") as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    valutes = data.get("Valute") or {}
                    _CBR_CACHE = (now_ts, valutes)
                    return valutes
    except Exception as e:
        _LOGGER.debug("CBR fetch failed: %s", e)
    return _CBR_CACHE[1] or {}


async def _tcp_alive(host: str, port: int, timeout_sec: float = 1.2) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout_sec)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return True
    except Exception:
        return False


async def _http_ok(url: str, timeout_sec: float = 2.0) -> bool:
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_sec)) as session:
            async with session.get(url) as resp:
                return resp.status < 500
    except Exception:
        return False


async def _adjust_lights_brightness(scheduler, delta_pct: int) -> str:
    states = await scheduler._ha_get("/api/states") or []
    active_lights = [
        s for s in states
        if isinstance(s, dict)
        and str(s.get("entity_id", "")).startswith("light.")
        and str(s.get("state", "")).lower() == "on"
        and "dzharvis_kolonka_test" not in str(s.get("entity_id", ""))
    ]
    if not active_lights:
        # Turn on nightlight or first available room light if user says "мне темно"
        if delta_pct > 0:
            await scheduler._ha_post(
                "/api/services/switch/turn_on",
                {"entity_id": NIGHTLIGHT_ENTITY},
            )
            return "Основной свет сейчас выключен — включил тёплый ночник кольца."
        return "Сейчас и так всё выключено — уменьшать нечего."

    changed = 0
    for st in active_lights[:6]:
        eid = str(st["entity_id"])
        attrs = st.get("attributes") or {}
        cur_bri = attrs.get("brightness")
        if cur_bri is None:
            continue
        cur_pct = int(round(float(cur_bri) / 255.0 * 100))
        new_pct = max(5, min(100, cur_pct + delta_pct))
        if new_pct == cur_pct:
            continue
        await scheduler._ha_post(
            "/api/services/light/turn_on",
            {"entity_id": eid, "brightness_pct": new_pct},
        )
        changed += 1
    if changed:
        verb = "прибавил" if delta_pct > 0 else "приглушил"
        return f"Готово, {verb} яркость на {abs(delta_pct)} процентов ({changed} {_ru_plural(changed, 'светильник', 'светильника', 'светильников')})."
    return "Свет сейчас включён, но эти лампы не поддерживают регулировку яркости."


async def handle_smart_speaker_skill(
    raw_text: str,
    t_clean: str,
    db: JarvisDB,
    scheduler,
    sat: str,
    mp: str,
) -> dict | None:
    """Handle built-in contextual, everyday, conditional, and fun smart-speaker skills."""
    low = (t_clean or "").lower().replace("ё", "е").strip(" .!?")
    raw = (raw_text or t_clean or "").strip()
    if len(low) < 3:
        return None

    # 1. Contextual: "тут душно / душновато / пора проветрить"
    if re.search(r"\b(?:тут\s+душно|мне\s+душно|душновато|стало\s+душно|пора\s+проветрить|надо\s+проветрить|запахло\s+духотой)\b", low):
        co2 = _safe_float(await scheduler._ha_get(f"/api/states/{CO2_ENTITY}"))
        tmp = _safe_float(await scheduler._ha_get(f"/api/states/{TEMP_ENTITY}"))
        hum = _safe_float(await scheduler._ha_get(f"/api/states/{HUM_ENTITY}"))
        if co2 is None:
            return {"speech": "Датчик CO₂ сейчас не отвечает, не могу точно оценить воздух.", "route": "skill_stuffy"}
        ci = int(round(co2))
        parts = [f"Углекислый газ сейчас {ci} ppm"]
        if tmp is not None:
            parts.append(f"температура {_fmt_num_ru(tmp, 1)}°")
        if hum is not None:
            parts.append(f"влажность {int(round(hum))}%")
        if ci >= 1200:
            adv = "Да, действительно душно — лучше открыть окно на 10–15 минут."
        elif ci >= 800:
            adv = "Воздух уже слегка спёртый, скоро стоит ненадолго проветрить."
        else:
            adv = "По CO₂ воздух вполне свежий, возможно просто тепло или сухо."
        return {"speech": f"{', '.join(parts)}. {adv}", "route": "skill_stuffy"}

    # 2. Contextual: "мне темно / слишком ярко / посветлее / приглуши свет"
    if not re.search(r"\b(?:диспле\w*|экран\w*)\b", low) and re.search(r"\b(?:мне\s+темно|слишком\s+темно|очень\s+темно|сделай\s+посветлее|сделай\s+поярче|поярче)\b", low):
        sp = await _adjust_lights_brightness(scheduler, +30)
        return {"speech": sp, "route": "skill_brightness_up"}
    if not re.search(r"\b(?:диспле\w*|экран\w*)\b", low) and re.search(r"\b(?:слишком\s+ярко|очень\s+ярко|слепит|режет\s+глаза|приглуши\s+свет|сделай\s+потемнее|потемнее)\b", low):
        sp = await _adjust_lights_brightness(scheduler, -30)
        return {"speech": sp, "route": "skill_brightness_down"}

    # 2b. Speaker Display Brightness ("яркость дисплея 30", "приглуши экран", "погаси дисплей", "верни яркость экрана")
    if re.search(r"\b(?:диспле\w*|экран\w*)\b", low) and re.search(
        r"\b(?:ярк\w*|поярч\w*|посветл\w*|приглуш\w*|убав\w*|уменьш\w*|потемне\w*|прибав\w*|увелич\w*|погас\w*|выключ\w*|включ\w*|верн\w*|ночн\w*)\b",
        low,
    ):
        disp_eid = "number.dzharvis_kolonka_test_iarkost_displeia"
        m_num = re.search(r"\b(\d{1,3})\b", low)
        if m_num:
            pct = max(0, min(100, int(m_num.group(1))))
            await scheduler._ha_post("/api/services/number/set_value", {"entity_id": disp_eid, "value": pct})
            return {"speech": f"Поставил яркость дисплея на {pct} процентов.", "route": "skill_display_brightness"}
        if re.search(r"\b(?:погас\w*|выключ\w*)\b", low):
            await scheduler._ha_post("/api/services/number/set_value", {"entity_id": disp_eid, "value": 0})
            return {"speech": "Дисплей погасил.", "route": "skill_display_brightness"}
        if re.search(r"\b(?:приглуш\w*|убав\w*|уменьш\w*|потемне\w*|ночн\w*)\b", low):
            await scheduler._ha_post("/api/services/number/set_value", {"entity_id": disp_eid, "value": 25})
            return {"speech": "Приглушил дисплей до 25 процентов.", "route": "skill_display_brightness"}
        if re.search(r"\b(?:включ\w*|верн\w*|максим\w*|полн\w*)\b", low):
            await scheduler._ha_post("/api/services/number/set_value", {"entity_id": disp_eid, "value": 100})
            return {"speech": "Вернул яркость дисплея на 100 процентов.", "route": "skill_display_brightness"}
        if re.search(r"\b(?:прибав\w*|увелич\w*|поярч\w*|посветле\w*)\b", low):
            await scheduler._ha_post("/api/services/number/set_value", {"entity_id": disp_eid, "value": 100})
            return {"speech": "Сделал дисплей ярче — 100 процентов.", "route": "skill_display_brightness"}

    # 3. Contextual: "кто сейчас дома / где я сижу"
    if re.search(r"\b(?:кто\s+(?:сейчас\s+)?дома|где\s+я\s+сижу|кто\s+в\s+квартире)\b", low):
        states = await scheduler._ha_get("/api/states") or []
        home_people: list[str] = []
        for s in states:
            if isinstance(s, dict) and str(s.get("entity_id", "")).startswith("person.") and str(s.get("state", "")).lower() == "home":
                fn = str((s.get("attributes") or {}).get("friendly_name") or s["entity_id"])
                home_people.append(fn)
        r_pres = await scheduler._ha_get(f"/api/states/{RADAR_PRES_ENTITY}") or {}
        r_dist = _safe_float(await scheduler._ha_get(f"/api/states/{RADAR_DIST_ENTITY}"))
        radar_on = str(r_pres.get("state", "")).lower() == "on"
        parts = []
        if home_people:
            parts.append(f"По трекерам дома: {', '.join(home_people)}")
        if radar_on:
            d_txt = f" примерно в {int(round(r_dist))} см от колонки" if r_dist and r_dist > 0 else ""
            parts.append(f"радар в комнате видит присутствие{d_txt}")
        else:
            parts.append("в комнате радар никого не фиксирует")
        return {"speech": ". ".join(parts) + ".", "route": "skill_who_home"}

    # 4. Find my phone
    if re.search(r"\b(?:найди\s+(?:мой\s+)?телефон|где\s+мой\s+телефон|позвони\s+на\s+(?:мой\s+)?телефон|пингани\s+телефон)\b", low):
        ok_tg, _ = await scheduler.send_telegram("📱 ЭЙ! Твой телефон здесь! (запрос «найди мой телефон» от Джарвиса)")
        # Also try HA mobile_app notify if any service exists (best-effort)
        services = await scheduler._ha_get("/api/services") or []
        notified_ha = 0
        for dom_obj in services:
            if isinstance(dom_obj, dict) and dom_obj.get("domain") == "notify":
                for svc_name in (dom_obj.get("services") or {}):
                    if svc_name.startswith("mobile_app_"):
                        await scheduler._ha_post(
                            f"/api/services/notify/{svc_name}",
                            {"title": "Джарвис ищет телефон", "message": "Телефон здесь! 🔔"},
                        )
                        notified_ha += 1
        if ok_tg or notified_ha:
            return {"speech": "Отправил громкий сигнал на ваш телефон через Telegram" + (" и пуш Home Assistant." if notified_ha else "."), "route": "skill_find_phone"}
        return {"speech": "Не удалось отправить сигнал — проверьте подключение Telegram.", "route": "skill_find_phone"}

    # 5. Cooking times (+ optional instant timer)
    if re.search(r"\b(?:сколько\s+варить|как\s+долго\s+варить|время\s+варки)\b", low):
        for pat, name, sec, desc in _COOKING_TIMES:
            if re.search(pat, low):
                if re.search(r"\b(?:таймер|поставь|засеки)\b", low):
                    trigger_at = time.time() + sec
                    db.add_scheduled_action(
                        trigger_at=trigger_at,
                        command_text=f"notify:Пора снимать {name}!",
                        satellite_entity=sat,
                        media_player_entity=mp,
                    )
                    mins = max(1, int(round(sec / 60)))
                    return {"speech": f"Варить {name}: {desc}. Таймер на {mins} {_ru_plural(mins, 'минуту', 'минуты', 'минут')} поставил.", "route": "skill_cooking"}
                return {"speech": f"Варить {name}: {desc}. Если нужно, скажите «поставь таймер».", "route": "skill_cooking"}

    # 6. Currency rates (CBR daily JSON, cached)
    m_cur = re.search(r"(?:курс\s+(доллар\w*|евро|юан\w*|фунт\w*)|сколько\s+рубл\w*\s+в\s+(\d+(?:[.,]\d+)?)\s*(доллар\w*|евро|юан\w*))", low)
    if m_cur:
        valutes = await _fetch_cbr_rates()
        if not valutes:
            return {"speech": "Не удалось получить свежий курс ЦБ прямо сейчас.", "route": "skill_currency"}
        word = (m_cur.group(1) or m_cur.group(3) or "").lower()
        code = "USD" if "доллар" in word else ("EUR" if "евро" in word else ("CNY" if "юан" in word else "GBP"))
        v_obj = valutes.get(code)
        if not v_obj:
            return {"speech": "Не нашёл эту валюту в сводке ЦБ.", "route": "skill_currency"}
        rate = float(v_obj["Value"]) / float(v_obj.get("Nominal") or 1)
        if m_cur.group(2):
            amt = float(m_cur.group(2).replace(",", "."))
            total = amt * rate
            return {"speech": f"{_fmt_num_ru(amt, 2)} {code} по курсу ЦБ — это примерно {_fmt_num_ru(total, 2)} рубля.", "route": "skill_currency"}
        return {"speech": f"Курс {v_obj.get('Name', code)} по ЦБ — {_fmt_num_ru(rate, 2)} рубля.", "route": "skill_currency"}

    # 7. Time Capsule ("запиши капсулу времени на завтра: ...")
    m_cap = re.match(r"^(?:пожалуйста\s+|джарвис\s+)?(?:запиши\s+|создай\s+|отправь\s+)?капсул\w*\s+времени(?:\s+(?:на|через)\s+([^:,-]+))?\s*[:,-]\s*(.+)$", raw, re.IGNORECASE)
    if m_cap:
        when_raw = (m_cap.group(1) or "завтра").strip().lower()
        msg_body = m_cap.group(2).strip()
        delay_sec = parse_duration_seconds(when_raw)
        if delay_sec is None:
            if "недел" in when_raw:
                delay_sec = 7 * 86400
            elif "месяц" in when_raw:
                delay_sec = 30 * 86400
            elif "год" in when_raw:
                delay_sec = 365 * 86400
            elif "послезавтра" in when_raw:
                delay_sec = 2 * 86400
            else:
                delay_sec = 86400
        trigger_at = time.time() + max(60, delay_sec)
        when_dt = datetime.fromtimestamp(trigger_at).strftime("%d.%m.%Y %H:%M")
        db.add_scheduled_action(
            trigger_at=trigger_at,
            command_text=f"telegram:⏳ Капсула времени:\n{msg_body}",
            satellite_entity=sat,
            media_player_entity=mp,
        )
        return {"speech": f"Капсула времени запечатана. Пришлю её вам в Telegram {when_dt}.", "route": "skill_time_capsule"}

    # 8. Conditional sleep shutoff ("выключи всё через 20 минут, если я усну")
    m_sleep_if = re.search(r"(?:выключи|погаси)\s+(?:всё|все|свет|музыку).*?через\s+(.+?)\s*,?\s*если\s+(?:я\s+)?(?:усну|засну|никого)", low)
    if m_sleep_if:
        dur = parse_duration_seconds(m_sleep_if.group(1)) or 20 * 60
        mins = max(1, int(round(dur / 60)))
        asyncio.create_task(_delayed_sleep_if_still(dur, scheduler))
        return {
            "speech": f"Хорошо, через {mins} {_ru_plural(mins, 'минуту', 'минуты', 'минут')} проверю радар: если движения не будет, выключу свет и музыку.",
            "route": "skill_conditional_sleep",
        }

    # 9. Quick math (safe AST)
    math_res = _try_quick_math(low)
    if math_res:
        return {"speech": math_res, "route": "skill_quick_math"}

    # 10. Tony Stark: "протокол тишины / режим работы / фокус"
    if re.search(r"\b(?:протокол\s+тишин\w*|режим\s+работ\w*|протокол\s+фокус\w*)\b", low):
        db.set_setting("dnd_off_override", "0")
        db.set_setting("dnd_manual", "1")
        db.set_setting("focus_until_ts", str(time.time() + 90 * 60))
        await scheduler.sync_quiet_wake(True)
        asyncio.create_task(scheduler.sync_display_mode_mood(force=True))
        return {"speech": "Протокол тишины активирован на полтора часа: режим «Не беспокоить» и тихий отклик включены. Удачной работы, сэр.", "route": "skill_protocol_focus"}

    # 11. Tony Stark: "к нам гости / режим гостей"
    if re.search(r"\b(?:к\s+нам\s+гост\w*|режим\s+гост\w*|у\s+нас\s+гост\w*)\b", low):
        db.set_setting("guest_mode_until_ts", str(time.time() + 3 * 3600))
        db.set_setting("dnd_manual", "0")
        await scheduler._ha_post("/api/services/switch/turn_on", {"entity_id": NIGHTLIGHT_ENTITY})
        asyncio.create_task(scheduler.sync_display_mode_mood(force=True))
        return {"speech": "Режим гостей включён на три часа: строгая проверка голоса ослаблена, подсветка активирована. Хорошего вечера, сэр.", "route": "skill_guest_mode"}

    if re.search(r"\b(?:выключ\w*|отключ\w*)\s+режим\s+гост\w*|\bгости\s+ушли\b", low):
        db.set_setting("guest_mode_until_ts", "0")
        asyncio.create_task(scheduler.sync_display_mode_mood(force=True))
        return {"speech": "Режим гостей выключен, вернул обычную защиту голоса.", "route": "skill_guest_off"}

    # 12. Tony Stark: "самоуничтожение" (fun theatrical response!)
    if re.search(r"\b(?:самоуничтожен\w*|протокол\s+самоуничтожения)\b", low):
        asyncio.create_task(_play_self_destruct_flash(scheduler))
        scheduler._display_mood_hold_until = time.time() + 13.0
        asyncio.create_task(scheduler._ha_post("/api/services/esphome/esp32_s3_jarvis_test_set_display_mood", {"mood": "alert", "duration_sec": 12}))
        return {
            "speech": "Принято. Активация протокола самоуничтожения. Пять... четыре... три... два... один... Шучу, сэр. Не буду же я портить такой красивый корпус из ореха.",
            "route": "skill_self_destruct",
        }

    # 13. Full System Diagnostics ("полная диагностика систем / полный отчёт")
    if re.search(r"\b(?:полн\w*\s+диагностик\w*|полный\s+отч[её]т|проверь\s+все\s+системы|статус\s+всех\s+систем)\b", low):
        co2_t = scheduler._ha_get(f"/api/states/{CO2_ENTITY}")
        tmp_t = scheduler._ha_get(f"/api/states/{TEMP_ENTITY}")
        hum_t = scheduler._ha_get(f"/api/states/{HUM_ENTITY}")
        rad_t = scheduler._ha_get(f"/api/states/{RADAR_PRES_ENTITY}")
        st_t = scheduler._ha_get("/api/states")
        p133_t = _tcp_alive("192.168.1.133", 22)
        p141_t = _tcp_alive("192.168.1.141", 22)
        p196_t = _tcp_alive("192.168.1.196", 22)
        fr_t = _http_ok("http://192.168.1.142:5000/")
        co2_d, tmp_d, hum_d, rad_d, states, p133, p141, p196, fr_ok = await asyncio.gather(
            co2_t, tmp_t, hum_t, rad_t, st_t, p133_t, p141_t, p196_t, fr_t
        )
        co2 = _safe_float(co2_d)
        tmp = _safe_float(tmp_d)
        hum = _safe_float(hum_d)
        rad_on = isinstance(rad_d, dict) and str(rad_d.get("state", "")).lower() == "on"
        lights_on = sum(
            1 for s in (states or [])
            if isinstance(s, dict) and str(s.get("entity_id", "")).startswith("light.") and str(s.get("state", "")).lower() == "on"
        )
        pending_notes = len(db.list_notes()) if hasattr(db, "list_notes") else 0
        srvs_ok = sum([bool(p133), bool(p141), bool(p196)])
        parts = [f"Серверы в строю: {srvs_ok} из 3"]
        parts.append("Frigate работает" if fr_ok else "Frigate не отвечает")
        if co2 is not None:
            parts.append(f"CO₂ {int(round(co2))} ppm")
        if tmp is not None:
            parts.append(f"в комнате {_fmt_num_ru(tmp, 1)}°")
        if hum is not None:
            parts.append(f"влажность {int(round(hum))}%")
        parts.append("радар видит присутствие" if rad_on else "радар: комната пуста")
        parts.append(f"включено светильников: {lights_on}")
        if pending_notes:
            parts.append(f"заметок на доске: {pending_notes}")
        return {"speech": "Полная диагностика завершена. " + ", ".join(parts) + ".", "route": "skill_full_diagnostics"}

    # 14. Default "пора спать / ночной протокол" (only if user didn't create a custom phrase routine for it)
    if re.search(r"^(?:джарвис\s+|пожалуйста\s+)?(?:пора\s+спать|ночной\s+протокол)$", low):
        # Turn off lights
        await scheduler._ha_post("/api/services/light/turn_off", {"entity_id": "all"})
        # Turn on ring nightlight and schedule auto-off in 20 min
        await scheduler._ha_post("/api/services/switch/turn_on", {"entity_id": NIGHTLIGHT_ENTITY})
        db.add_scheduled_action(
            trigger_at=time.time() + 20 * 60,
            command_text="выключи ночник",
            satellite_entity=sat,
            media_player_entity=mp,
        )
        db.set_setting("night_mode_manual", "1")
        await scheduler.sync_quiet_wake(True)
        # Close covers if any exist
        states = await scheduler._ha_get("/api/states") or []
        covers = [s["entity_id"] for s in states if isinstance(s, dict) and str(s.get("entity_id", "")).startswith("cover.")]
        for cv in covers:
            await scheduler._ha_post("/api/services/cover/close_cover", {"entity_id": cv})
        # Weather summary
        w_eid = db.get_setting("ha_weather") or "weather.forecast_home_assistant"
        w_st = await scheduler._ha_get(f"/api/states/{w_eid}") or {}
        w_temp = (w_st.get("attributes") or {}).get("temperature")
        w_txt = f" Сейчас на улице {_fmt_num_ru(float(w_temp), 0)}°." if w_temp is not None else ""
        return {
            "speech": f"Ночной протокол активирован: свет погашен, ночник кольца включён на 20 минут, включён тихий режим.{w_txt} Если нужно поставить будильник — скажите время.",
            "route": "skill_bedtime_protocol",
        }

    return None


async def _delayed_sleep_if_still(delay_sec: float, scheduler) -> None:
    try:
        await asyncio.sleep(max(10.0, min(6 * 3600.0, delay_sec)))
        r_mov = await scheduler._ha_get(f"/api/states/{RADAR_MOV_ENTITY}") or {}
        if str(r_mov.get("state", "")).lower() != "on":
            await scheduler._ha_post("/api/services/light/turn_off", {"entity_id": "all"})
            await scheduler._ha_post("/api/services/media_player/media_pause", {"entity_id": "all"})
            _LOGGER.info("Conditional sleep shutoff fired: no motion detected")
        else:
            _LOGGER.info("Conditional sleep shutoff skipped: motion still detected")
    except Exception as e:
        _LOGGER.debug("Conditional sleep error: %s", e)


async def _play_self_destruct_flash(scheduler) -> None:
    try:
        await scheduler._ha_post("/api/services/switch/turn_on", {"entity_id": NIGHTLIGHT_ENTITY})
        await asyncio.sleep(0.4)
        await scheduler._ha_post("/api/services/switch/turn_off", {"entity_id": NIGHTLIGHT_ENTITY})
        await asyncio.sleep(0.4)
        await scheduler._ha_post("/api/services/switch/turn_on", {"entity_id": NIGHTLIGHT_ENTITY})
        await asyncio.sleep(0.4)
        await scheduler._ha_post("/api/services/switch/turn_off", {"entity_id": NIGHTLIGHT_ENTITY})
    except Exception:
        pass
