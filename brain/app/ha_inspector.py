"""Home Assistant Tech Inspection ('Техосмотр'), Failure Diagnostics, and Climate Trend Analyzer."""

from datetime import datetime, timedelta, timezone
import json
import logging
import re
import time
from urllib.parse import quote

from .db import JarvisDB
from .memory_ai import llm_generate_text
from .scheduler import JarvisScheduler

_LOGGER = logging.getLogger("jarvis_brain.ha_inspector")

OFFLINE_IGNORE_SETTING = "ha_offline_ignore"
PENDING_CLIMATE_RULE_KEY = "pending_climate_rule_json"

DEFAULT_OFFLINE_PATTERNS = [
    "wled",
    "update.",
    "_favorite_current_song",
    "backup_",
    "_sda_disk_",
    "_sda1_disk_",
    "_sda2_disk_",
    "_sda3_disk_",
    "_sda4_disk_",
    "_object_classification",
    "_last_camera",
]

_CHECK_DOMAINS = (
    "light",
    "switch",
    "binary_sensor",
    "sensor",
    "climate",
    "cover",
    "fan",
    "vacuum",
    "lock",
    "media_player",
    "person",
    "assist_satellite",
)

_SERVER_TEMP_RE = re.compile(
    r"(?:192_168_|core_\d+|package_id|acpitz|composite|nvme|cpu|gpu|disk|ssd|hdd|_sensor_[12]\b)",
    re.IGNORECASE,
)


def get_offline_ignore_list(db: JarvisDB) -> list[str]:
    """Return user whitelist of intentionally powered-off devices/prefixes."""
    raw = db.get_setting(OFFLINE_IGNORE_SETTING, "")
    if not raw.strip():
        return list(DEFAULT_OFFLINE_PATTERNS)
    items = [x.strip().lower() for x in re.split(r"[,;\n]+", raw) if x.strip()]
    return items


def save_offline_ignore_list(db: JarvisDB, patterns: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for p in patterns:
        s = str(p or "").strip().lower()
        if s and s not in seen:
            seen.add(s)
            cleaned.append(s)
    db.set_setting(OFFLINE_IGNORE_SETTING, ", ".join(cleaned))
    return cleaned


def _is_ignored_offline(entity_id: str, friendly_name: str, patterns: list[str]) -> bool:
    eid_l = entity_id.lower()
    fn_l = friendly_name.lower()
    return any(pat in eid_l or (fn_l and pat in fn_l) for pat in patterns)


def _fmt_dt_ru(iso_str: str | None) -> str:
    if not iso_str:
        return "никогда"
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        local = dt.astimezone()
        return local.strftime("%d.%m в %H:%M")
    except Exception:
        return str(iso_str)[:16]


async def _fetch_ha_audit(scheduler: JarvisScheduler) -> dict | None:
    """Query custom Jarvis audit endpoint hosted inside Home Assistant."""
    res = await scheduler._ha_get("/api/jarvis/audit")
    return res if isinstance(res, dict) and res.get("ok") else None


async def run_ha_tech_inspection(db: JarvisDB, scheduler: JarvisScheduler) -> dict:
    """Run full Home Assistant health check: broken refs, batteries, offline devices, traces."""
    states = await scheduler._ha_get("/api/states")
    if not isinstance(states, list):
        return {
            "ok": False,
            "spoken_summary": "Home Assistant сейчас не отвечает, не могу провести техосмотр.",
            "detailed_report": "❌ Home Assistant недоступен.",
            "broken_refs": [],
            "offline_entities": [],
            "ignored_offline": [],
            "low_battery": [],
            "trace_errors": [],
            "disabled_automations": [],
        }

    audit = await _fetch_ha_audit(scheduler)
    ignore_patterns = get_offline_ignore_list(db)

    state_map = {str(s.get("entity_id") or ""): s for s in states if isinstance(s, dict)}
    known_eids = set(state_map.keys())
    if audit and isinstance(audit.get("known_entities"), list):
        known_eids.update(str(e) for e in audit["known_entities"])

    broken_refs: list[dict] = []
    if audit and isinstance(audit.get("config_items"), list):
        for item in audit["config_items"]:
            title = str(item.get("title") or item.get("id") or "Без названия")
            kind = str(item.get("kind") or "automation")
            for ref in item.get("entities") or []:
                ref_s = str(ref).strip()
                if not ref_s or "." not in ref_s or "{{" in ref_s:
                    continue
                if ref_s not in known_eids:
                    broken_refs.append({
                        "source_kind": kind,
                        "source_title": title,
                        "entity_id": ref_s,
                        "reason": "отсутствует в HA",
                    })
                else:
                    st = state_map.get(ref_s)
                    if st and str(st.get("state")) in ("unavailable", "unknown"):
                        fn = str((st.get("attributes") or {}).get("friendly_name") or ref_s)
                        if not _is_ignored_offline(ref_s, fn, ignore_patterns):
                            broken_refs.append({
                                "source_kind": kind,
                                "source_title": title,
                                "entity_id": ref_s,
                                "reason": str(st.get("state")),
                            })

    offline_entities: list[dict] = []
    ignored_offline: list[dict] = []
    low_battery: list[dict] = []
    disabled_automations: list[dict] = []

    for eid, s in state_map.items():
        dom = eid.split(".", 1)[0]
        val = str(s.get("state") or "")
        attrs = s.get("attributes") or {}
        fn = str(attrs.get("friendly_name") or eid)
        dc = str(attrs.get("device_class") or "").lower()
        unit = str(attrs.get("unit_of_measurement") or "")

        if dom == "automation" and val == "off":
            disabled_automations.append({"entity_id": eid, "name": fn})

        if dc == "battery" or (dom == "sensor" and "battery" in eid.lower() and unit == "%"):
            try:
                pct = float(val)
                if pct <= 20.0:
                    low_battery.append({"entity_id": eid, "name": fn, "level": round(pct, 1)})
            except (TypeError, ValueError):
                if val in ("unavailable", "unknown"):
                    low_battery.append({"entity_id": eid, "name": fn, "level": None, "state": val})

        if dom in _CHECK_DOMAINS and val in ("unavailable", "unknown"):
            entry = {"entity_id": eid, "name": fn, "state": val, "domain": dom}
            if _is_ignored_offline(eid, fn, ignore_patterns):
                ignored_offline.append(entry)
            else:
                offline_entities.append(entry)

    trace_errors: list[dict] = list(audit.get("trace_errors") or []) if audit else []

    # Check Jarvis voice routines that reference missing/unavailable state entities
    for rt in db.list_routines(only_enabled=True):
        if rt.get("trigger_type") == "state":
            trig_eid = str((rt.get("trigger") or {}).get("entity_id") or "")
            if trig_eid and (trig_eid not in state_map or str(state_map[trig_eid].get("state")) in ("unavailable", "unknown")):
                broken_refs.append({
                    "source_kind": "voice_routine",
                    "source_title": rt["title"],
                    "entity_id": trig_eid,
                    "reason": "отсутствует" if trig_eid not in state_map else str(state_map[trig_eid].get("state")),
                })

    issues_total = len(broken_refs) + len(offline_entities) + len(low_battery) + len(trace_errors)
    speech_parts: list[str] = []
    if issues_total == 0:
        speech_parts.append("Техосмотр Home Assistant завершён: критических проблем не найдено.")
    else:
        bits: list[str] = []
        if broken_refs:
            top = broken_refs[0]
            bits.append(f"битых ссылок в сценариях: {len(broken_refs)} (например {top['source_title']} -> {top['entity_id']})")
        if low_battery:
            b0 = low_battery[0]
            lvl = f" ({b0['level']}%)" if b0.get("level") is not None else ""
            bits.append(f"садятся батарейки: {len(low_battery)} ({b0['name']}{lvl})")
        if offline_entities:
            names = ", ".join(x["name"] for x in offline_entities[:3])
            more = f" и ещё {len(offline_entities) - 3}" if len(offline_entities) > 3 else ""
            bits.append(f"недоступно устройств: {len(offline_entities)} ({names}{more})")
        if trace_errors:
            bits.append(f"ошибок в последних запусках автоматизаций: {len(trace_errors)}")
        speech_parts.append("Техосмотр обнаружил: " + "; ".join(bits) + ".")

    if ignored_offline:
        speech_parts.append(f"Пропущено по списку исключений: {len(ignored_offline)}.")

    rep_lines = [
        f"🔧 Техосмотр Home Assistant ({datetime.now().strftime('%d.%m %H:%M')})",
        f"• Всего сущностей: {len(state_map)} | Отключённых автоматизаций: {len(disabled_automations)}",
    ]
    if broken_refs:
        rep_lines.append("\n❌ Битые ссылки в сценариях:")
        for br in broken_refs[:10]:
            rep_lines.append(f"  - [{br['source_kind']}] {br['source_title']}: `{br['entity_id']}` ({br['reason']})")
    if low_battery:
        rep_lines.append("\n🪫 Низкий заряд батареек:")
        for lb in low_battery[:10]:
            lvl = f"{lb['level']}%" if lb.get("level") is not None else lb.get("state", "?")
            rep_lines.append(f"  - {lb['name']} (`{lb['entity_id']}`): {lvl}")
    if offline_entities:
        rep_lines.append("\n⚠️ Недоступные устройства/датчики:")
        for oe in offline_entities[:15]:
            rep_lines.append(f"  - {oe['name']} (`{oe['entity_id']}` = {oe['state']})")
    if trace_errors:
        rep_lines.append("\n🐞 Ошибки трассировок автоматизаций:")
        for te in trace_errors[:6]:
            rep_lines.append(f"  - {te.get('item_id')}: {te.get('error') or te.get('state')}")
    if ignored_offline:
        rep_lines.append(f"\n🙈 В белом списке (пропущено): {len(ignored_offline)} шт.")

    return {
        "ok": True,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "total_entities": len(state_map),
        "issues_total": issues_total,
        "broken_refs": broken_refs,
        "offline_entities": offline_entities,
        "ignored_offline": ignored_offline,
        "ignore_patterns": ignore_patterns,
        "low_battery": low_battery,
        "trace_errors": trace_errors,
        "disabled_automations": disabled_automations,
        "spoken_summary": " ".join(speech_parts),
        "detailed_report": "\n".join(rep_lines),
    }


def _match_best_by_name(query: str, items: list[tuple[str, object]]) -> tuple[str, object] | None:
    q_words = set(re.findall(r"[а-яёa-z0-9]+", query.lower().replace("ё", "е")))
    stop = {"почему", "не", "сработал", "сработала", "сработало", "вчера", "вечером", "утром", "ночью", "сегодня", "сценарий", "автоматизация", "правило", "сцена", "скрипт"}
    q_core = q_words - stop
    best: tuple[float, str, object] | None = None
    for name, obj in items:
        n_low = name.lower().replace("ё", "е")
        n_words = set(re.findall(r"[а-яёa-z0-9]+", n_low))
        if not n_words:
            continue
        inter = len(q_core & n_words) if q_core else 0
        score = inter / max(1, len(n_words))
        if n_low in query.lower().replace("ё", "е"):
            score += 1.5
        if score > 0 and (best is None or score > best[0]):
            best = (score, name, obj)
    return (best[1], best[2]) if best and best[0] >= 0.3 else None


async def diagnose_automation_failure(query: str, db: JarvisDB, scheduler: JarvisScheduler) -> dict:
    """Explain why an automation, script, or voice routine did or did not trigger."""
    states = await scheduler._ha_get("/api/states") or []
    state_map = {str(s.get("entity_id") or ""): s for s in states if isinstance(s, dict)}
    audit = await _fetch_ha_audit(scheduler)

    routines = db.list_routines(only_enabled=False)
    autos = [s for s in states if isinstance(s, dict) and str(s.get("entity_id", "")).startswith(("automation.", "script."))]

    rt_cands = [(str(r["title"]), r) for r in routines]
    ha_cands = [(str((a.get("attributes") or {}).get("friendly_name") or a["entity_id"]), a) for a in autos]

    matched_rt = _match_best_by_name(query, rt_cands)
    matched_ha = _match_best_by_name(query, ha_cands)

    facts: list[str] = []
    entity_ids_for_log: list[str] = []

    if matched_rt:
        rt_name, rt = matched_rt
        trig = rt.get("trigger") or {}
        facts.append(
            f"Рутина Джарвиса «{rt_name}» (#{rt['id']}, тип={rt['trigger_type']}, включена={'да' if rt['enabled'] else 'НЕТ'}, "
            f"последний запуск={rt.get('last_fired_key') or 'никогда'})."
        )
        if not rt["enabled"]:
            facts.append("Причина: рутина отключена пользователем.")
        if rt["trigger_type"] == "state":
            teid = str(trig.get("entity_id") or "")
            if teid:
                entity_ids_for_log.append(teid)
                st = state_map.get(teid)
                if not st:
                    facts.append(f"Триггерная сущность {teid} отсутствует в Home Assistant.")
                else:
                    facts.append(
                        f"Триггерная сущность {teid}: сейчас '{st.get('state')}', ждёт '{trig.get('to_state')}', "
                        f"окно часов={trig.get('after_hour')}..{trig.get('before_hour')}."
                    )

    if matched_ha:
        ha_name, st = matched_ha
        eid = str(st["entity_id"])
        entity_ids_for_log.append(eid)
        attrs = st.get("attributes") or {}
        facts.append(
            f"Сущность HA «{ha_name}» ({eid}): статус={st.get('state')}, "
            f"последний запуск={_fmt_dt_ru(attrs.get('last_triggered'))}."
        )
        if st.get("state") == "off" and eid.startswith("automation."):
            facts.append("Причина: автоматизация выключена (state=off).")
        if audit and isinstance(audit.get("config_items"), list):
            for item in audit["config_items"]:
                if item.get("id") == attrs.get("id") or item.get("title") == ha_name:
                    refs = [str(x) for x in (item.get("entities") or []) if isinstance(x, str)]
                    entity_ids_for_log.extend(refs[:6])
                    for ref in refs:
                        rst = state_map.get(ref)
                        if not rst:
                            facts.append(f"Внутри конфигурации указан несуществующий entity_id: {ref}.")
                        elif rst.get("state") in ("unavailable", "unknown"):
                            facts.append(f"Участвующее устройство {ref} сейчас в статусе {rst.get('state')}.")
                    break
        if audit and isinstance(audit.get("trace_errors"), list):
            for te in audit["trace_errors"]:
                if eid in str(te.get("item_id")) or str(attrs.get("id") or "") in str(te.get("item_id")):
                    facts.append(f"В трассировке запуска найдена ошибка: {te.get('error') or te.get('state')}.")

    # Pull last 24h HA logbook entries for relevant entities or automation events
    start_iso = (datetime.now(timezone.utc) - timedelta(hours=36)).isoformat()
    lb_path = f"/api/logbook/{quote(start_iso)}"
    if entity_ids_for_log:
        lb_path += "?entity=" + quote(",".join(dict.fromkeys(entity_ids_for_log[:5])))
    logbook = await scheduler._ha_get(lb_path)
    if isinstance(logbook, list) and logbook:
        tail = [
            f"{_fmt_dt_ru(e.get('when'))}: {e.get('name')} -> {e.get('message') or e.get('state')}"
            for e in logbook[-12:]
            if isinstance(e, dict)
        ]
        if tail:
            facts.append("Последние записи журнала HA:\n" + "\n".join(tail))

    if not facts:
        return {
            "ok": False,
            "speech": "Не нашёл подходящую автоматизацию или правило по вашему описанию. Назовите точное название сценария или проверьте техосмотр.",
        }

    # Summarize cleanly (use LLM if complex, or direct if crystal clear)
    prompt = (
        "Ты — диагност умного дома Джарвис. На основе точных фактов из Home Assistant "
        "коротко (1–3 естественные русские фразы, без markdown) объясни владельцу, почему сценарий или автоматизация "
        "могли не сработать или когда они срабатывали в последний раз.\n"
        f"Вопрос пользователя: {query}\n"
        f"Собранные факты:\n" + "\n".join(facts)
    )
    api_key = db.get_setting("llm_api_key", "") or ""
    proxy_url = (db.get_setting("proxy_url") or "").strip()
    ai_ans = await llm_generate_text(
        prompt,
        max_tokens=220,
        temperature=0.2,
        timeout_sec=8.0,
        gemini_key_override=api_key or None,
        proxy_override=proxy_url or None,
    )
    speech = re.sub(r"[*_`#]", "", ai_ans).strip() if ai_ans else " ".join(facts[:3])
    return {"ok": True, "speech": speech, "facts": facts}


def _is_room_climate_sensor(eid: str, fn: str, dc: str) -> bool:
    if not eid.startswith("sensor.") or dc not in ("temperature", "humidity"):
        return False
    if _SERVER_TEMP_RE.search(eid) or _SERVER_TEMP_RE.search(fn):
        return False
    return True


def _build_climate_rule_suggestion(sensor_stats: list[dict], states: list[dict]) -> dict | None:
    """Suggest an actionable Jarvis rule based on measured temperature/humidity excursions."""
    state_eids = {str(s.get("entity_id") or "") for s in states if isinstance(s, dict)}
    has_ac = "climate.konditsioner_v_zale" in state_eids or "switch.konditsioner" in state_eids
    has_floor = "climate.teplyi_pol_v_spalne" in state_eids
    humidifier = next(
        (
            str(s.get("entity_id"))
            for s in states
            if isinstance(s, dict)
            and re.search(r"(uvlazhnit|humidif)", str(s.get("entity_id", "")).lower())
            and str(s.get("entity_id", "")).startswith(("switch.", "humidifier."))
        ),
        None,
    )

    for st in sensor_stats:
        dc = st["device_class"]
        name = st["name"]
        mx = st["max"]
        mn = st["min"]
        cur = st["current"]
        if dc == "temperature":
            if ("зал" in name.lower() or "zal" in st["entity_id"]) and has_ac and (mx >= 24.8 or cur >= 24.8):
                return {
                    "rule_text": "когда температура в зале станет 25 градусов, то включи кондиционер в зале на 22 градуса",
                    "pitch": f"Могу настроить правило: если температура в зале поднимется до 25°, включать кондиционер. Настроить?",
                }
            if ("спальн" in name.lower() or "spaln" in st["entity_id"]) and has_floor and (mn <= 20.5 or cur <= 20.5):
                return {
                    "rule_text": "когда температура в спальне станет 20 градусов, то включи тёплый пол в спальне",
                    "pitch": f"Могу настроить правило: при падении температуры в спальне до 20° включать тёплый пол. Настроить?",
                }
        elif dc == "humidity":
            if (mn < 38.0 or cur < 38.0) and humidifier:
                return {
                    "rule_text": f"когда влажность в зале станет ниже 38 процентов, то включи увлажнитель",
                    "pitch": "Влажность проседала ниже 38% — могу создать правило для автоматического включения увлажнителя. Настроить?",
                }
            if mn < 35.0 or cur < 35.0:
                return {
                    "rule_text": "каждый день в 21:00 проверь влажность в зале и если меньше 38 процентов напомни включить увлажнитель",
                    "pitch": "Влажность опускалась ниже 35% — могу добавить вечернюю проверку влажности с напоминанием. Добавить?",
                }
    return None


async def analyze_climate_trends(
    db: JarvisDB,
    scheduler: JarvisScheduler,
    hours: int = 48,
    focus_kind: str = "all",
) -> dict:
    """Analyze HA history for room temperature & humidity sensors and recommend automation rules."""
    states = await scheduler._ha_get("/api/states")
    if not isinstance(states, list):
        return {"ok": False, "speech": "Home Assistant сейчас не отвечает, не могу прочитать историю климата."}

    sensors: list[dict] = []
    for s in states:
        if not isinstance(s, dict):
            continue
        eid = str(s.get("entity_id") or "")
        attrs = s.get("attributes") or {}
        fn = str(attrs.get("friendly_name") or eid)
        dc = str(attrs.get("device_class") or "").lower()
        if not _is_room_climate_sensor(eid, fn, dc):
            continue
        if focus_kind == "humidity" and dc != "humidity":
            continue
        if focus_kind == "temperature" and dc != "temperature":
            continue
        sensors.append({"entity_id": eid, "name": fn, "device_class": dc, "unit": str(attrs.get("unit_of_measurement") or "")})

    if not sensors:
        return {"ok": False, "speech": "Подходящих комнатных датчиков температуры или влажности в Home Assistant не нашёл."}

    hrs = max(6, min(168, int(hours)))
    start_iso = (datetime.now(timezone.utc) - timedelta(hours=hrs)).isoformat()
    filter_ids = ",".join(s["entity_id"] for s in sensors[:10])
    hist_raw = await scheduler._ha_get(
        f"/api/history/period/{quote(start_iso)}?filter_entity_id={quote(filter_ids)}&minimal_response&no_attributes"
    )
    if not isinstance(hist_raw, list):
        return {"ok": False, "speech": "Не удалось получить историю датчиков из Home Assistant."}

    by_eid: dict[str, list[tuple[datetime, float]]] = {}
    for series in hist_raw:
        if not isinstance(series, list) or not series:
            continue
        eid = str(series[0].get("entity_id") or "")
        pts: list[tuple[datetime, float]] = []
        for pt in series:
            if not isinstance(pt, dict):
                continue
            try:
                val = float(pt.get("state"))
                ts_raw = pt.get("last_changed") or pt.get("last_updated")
                dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00")).astimezone() if ts_raw else datetime.now().astimezone()
                pts.append((dt, val))
            except (TypeError, ValueError):
                continue
        if pts:
            by_eid[eid] = pts

    stats_list: list[dict] = []
    now_local = datetime.now().astimezone()
    for s in sensors:
        eid = s["entity_id"]
        pts = by_eid.get(eid) or []
        if not pts:
            st_cur = next((x for x in states if x.get("entity_id") == eid), None)
            try:
                v_now = float((st_cur or {}).get("state"))
                pts = [(now_local, v_now)]
            except (TypeError, ValueError):
                continue
        vals = [v for _, v in pts]
        night_vals = [v for dt, v in pts if dt.hour >= 23 or dt.hour < 7]
        recent_6h = [v for dt, v in pts if (now_local - dt).total_seconds() <= 6 * 3600]
        cur = vals[-1]
        mn = min(vals)
        mx = max(vals)
        avg = sum(vals) / len(vals)
        trend_delta = round(cur - recent_6h[0], 1) if len(recent_6h) >= 2 else 0.0
        unit = "°" if s["device_class"] == "temperature" else "%"
        stats_list.append({
            "entity_id": eid,
            "name": s["name"],
            "device_class": s["device_class"],
            "unit": unit,
            "points": len(pts),
            "current": round(cur, 1),
            "min": round(mn, 1),
            "max": round(mx, 1),
            "avg": round(avg, 1),
            "night_avg": round(sum(night_vals) / len(night_vals), 1) if night_vals else None,
            "trend_6h": trend_delta,
        })

    if not stats_list:
        return {"ok": False, "speech": "За выбранный период числовых показаний климата в истории нет."}

    period_lbl = "неделю" if hrs >= 140 else (f"{hrs} часов" if hrs != 48 else "48 часов")
    phrases: list[str] = []
    for st in stats_list[:4]:
        u = st["unit"]
        nm = st["name"]
        if st["points"] <= 1 or abs(st["max"] - st["min"]) < 0.2:
            phrases.append(f"{nm}: стабильно {st['current']}{u}")
        else:
            tr = ""
            if abs(st["trend_6h"]) >= 0.6:
                tr = f", тренд {'+' if st['trend_6h'] > 0 else ''}{st['trend_6h']}{u}"
            phrases.append(f"{nm}: от {st['min']}{u} до {st['max']}{u} (сейчас {st['current']}{u}{tr})")

    suggestion = _build_climate_rule_suggestion(stats_list, states)
    speech = f"По истории за {period_lbl}: " + "; ".join(phrases) + "."
    if suggestion:
        db.set_setting(
            PENDING_CLIMATE_RULE_KEY,
            json.dumps({"ts": time.time(), "rule_text": suggestion["rule_text"]}, ensure_ascii=False),
        )
        speech += " " + suggestion["pitch"]

    return {
        "ok": True,
        "hours": hrs,
        "sensors": stats_list,
        "suggestion": suggestion,
        "speech": speech,
    }


async def handle_ha_insights_voice(
    raw_text: str,
    t_clean: str,
    db: JarvisDB,
    scheduler: JarvisScheduler,
    create_routine_cb=None,
) -> dict | None:
    """Fast voice/Telegram router for HA Tech Inspection, Failure Diagnostics, Whitelist, and Climate Trends."""
    norm = t_clean.replace("ё", "е")

    # 0. Confirm pending climate suggestion ("да / сделай / настрой / давай")
    if re.fullmatch(r"(?:да|давай|сделай|настрой|создай|добавь|согласен|подключай|ок|хорошо)[!?.]*", norm):
        raw_pend = db.get_setting(PENDING_CLIMATE_RULE_KEY, "")
        if raw_pend:
            try:
                pend = json.loads(raw_pend)
            except Exception:
                pend = None
            if isinstance(pend, dict) and (time.time() - float(pend.get("ts") or 0)) <= 300.0 and pend.get("rule_text"):
                db.set_setting(PENDING_CLIMATE_RULE_KEY, "")
                if create_routine_cb is not None:
                    res = await create_routine_cb(str(pend["rule_text"]), db, scheduler)
                    if res and res.get("ok"):
                        return {"speech": res["speech"], "cont": True, "route": "climate_rule_created"}

    # 1. Manage offline ignore whitelist ("не следи за WLED / добавь телевизор в исключения техосмотра")
    m_ign = re.search(
        r"(?:добавь|внеси)\s+(.+?)\s+в\s+(?:исключен\w*|белый\s+список)\s*(?:техосмотр\w*|оффлайн\w*)?",
        norm,
    ) or re.search(
        r"(?:не\s+следи\s+за|игнорируй\s+отключени\w*|исключи\s+из\s+техосмотр\w*)\s+(.+)$",
        norm,
    )
    if m_ign:
        pat = re.sub(r"\b(устройств\w*|лент\w*|датчик\w*|подсветк\w*)\b", "", m_ign.group(1)).strip(" .!?\"'«»")
        if "влед" in pat or "в лед" in pat or "wled" in pat:
            pat = "wled"
        elif "телевизор" in pat:
            pat = "televizor"
        if len(pat) >= 2:
            lst = save_offline_ignore_list(db, get_offline_ignore_list(db) + [pat])
            return {"speech": f"Добавил «{pat}» в исключения техосмотра (всего правил: {len(lst)}).", "cont": True, "route": "ha_ignore"}

    # 2. Full HA Tech Inspection ("техосмотр умного дома", "проверь битые сценарии / батарейки / датчики")
    if re.search(
        r"\b(?:техосмотр\w*|аудит\s+(?:умного\s+дома|home\s+assistant|ха)|диагностик\w*\s+(?:умного\s+дома|home\s+assistant|сценари\w*)|"
        r"битые\s+(?:ссылки|сценари\w*|автоматизац\w*)|какие\s+датчики\s+отвалил\w*|проверь\s+(?:батарейк\w*|датчики|автоматизац\w*))\b",
        norm,
    ):
        res = await run_ha_tech_inspection(db, scheduler)
        wants_tg = bool(re.search(r"\b(телеграм|телегу|тг|подробн\w*|отч[её]т)\b", norm))
        if res.get("ok") and (wants_tg or res.get("issues_total", 0) > 0):
            await scheduler.send_telegram(res["detailed_report"])
        return {"speech": res["spoken_summary"], "cont": True, "route": "ha_tech_inspection"}

    # 3. "Почему не сработал сценарий / автоматизация?"
    if re.search(
        r"\bпочему\s+(?:не\s+)?(?:сработал\w*|запустил\w*|выполнил\w*|включил\w*|отработал\w*)\s+.*?(?:сценари\w*|автоматизац\w*|правил\w*|сцен\w*|скрипт\w*)"
        r"|\bчто\s+со?\s+(?:сценари\w*|автоматизац\w*|правил\w*)\b",
        norm,
    ):
        diag = await diagnose_automation_failure(raw_text or t_clean, db, scheduler)
        return {"speech": diag["speech"], "cont": True, "route": "ha_diag"}

    # 4. Climate trend analysis ("что с влажностью/температурой за неделю и что настроить")
    has_climate_noun = bool(re.search(r"\b(влажност\w*|температур\w*|климат\w*)\b", norm))
    has_trend_cue = bool(
        re.search(
            r"\b(за\s+(?:недел\w*|сутки|день|вчера|\d+\s*(?:ч|час\w*|дн\w*))|тренд\w*|анализ\w*|истори\w*|статистик\w*|динамик\w*|что\s+(?:настроить|посовету\w*)|как\s+менял\w*)\b",
            norm,
        )
    )
    if has_climate_noun and has_trend_cue:
        hours = 168 if "недел" in norm else (24 if re.search(r"\b(сутки|сегодня|день|вчера)\b", norm) else 48)
        m_h = re.search(r"за\s+(\d+)\s*час", norm)
        m_d = re.search(r"за\s+(\d+)\s*д", norm)
        if m_h:
            hours = int(m_h.group(1))
        elif m_d:
            hours = int(m_d.group(1)) * 24
        focus = "humidity" if ("влажн" in norm and "температур" not in norm) else ("temperature" if ("температур" in norm and "влажн" not in norm) else "all")
        res = await analyze_climate_trends(db, scheduler, hours=hours, focus_kind=focus)
        return {"speech": res["speech"], "cont": bool(res.get("suggestion")), "route": "ha_climate"}

    return None
