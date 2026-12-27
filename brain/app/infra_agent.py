"""Generic autonomous infrastructure agent:
1. Gathers live read-only context from the chosen managed_server via SSH.
2. Stores/uses per-service credentials (infra_creds) without leaking secrets into LLM prompts.
3. Plans exact shell/Python/Docker command via the 3-tier LLM chain.
4. Always asks confirmation in Telegram with inline buttons (Yes/Cancel).
5. Sends live progress status to Telegram, executes via SSH, and auto-proposes a fix on error.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from typing import Any

import aiohttp

from .memory_ai import llm_generate_text

_LOGGER = logging.getLogger("jarvis_brain.infra_agent")

_LAST_EXEC_BY_SERVER: dict[int, dict[str, str]] = {}

_SOFT_FAIL_RE = re.compile(
    r"(?:Cannot\s+(?:GET|POST|PUT|DELETE|PATCH)\s+/|"
    r"HTTP\s+Error\s+[45]\d\d|"
    r"Auth\s+error:|"
    r"authIncorrectCreds|"
    r"Invalid\s+credentials|"
    r"SQLITE_CONSTRAINT|"
    r"Traceback\s+\(most\s+recent\s+call\s+last\)|"
    r"SyntaxError:|"
    r"NameError:|"
    r"KeyError:|"
    r"ImportError:|"
    r"FileNotFoundError:|"
    r"VERIFY_FAIL|"
    r"command\s+not\s+found|"
    r"Permission\s+denied|"
    r"Connection\s+refused|"
    r"No\s+such\s+file\s+or\s+directory|"
    r"ModuleNotFoundError:|"
    r"curl:\s*\(\d+\)|"
    r"unmarshal\s+errors|"
    r"Error\s+loading\s+config|"
    r"Restarting\s+\(\d+\)|"
    r"HTTP_40[13]_UNAUTHORIZED)",
    re.IGNORECASE,
)

_LAST_EXEC_SETTING = "last_infra_exec_json"


def _persist_last_exec(db: Any, srv_id: int, goal: str, cmd: str, status: str, out: str) -> None:
    rec = {
        "ts": time.time(),
        "server_id": int(srv_id or 0),
        "goal": str(goal or "")[:300],
        "cmd": str(cmd or "")[:700],
        "status": str(status or "")[:80],
        "out": str(out or "")[:1200],
    }
    _LAST_EXEC_BY_SERVER[int(srv_id or 0)] = rec
    if db is not None:
        try:
            db.set_setting(_LAST_EXEC_SETTING, json.dumps(rec, ensure_ascii=False))
        except Exception:
            pass


def _load_last_exec(db: Any, srv_id: int) -> dict[str, Any] | None:
    mem = _LAST_EXEC_BY_SERVER.get(int(srv_id or 0))
    if mem and (time.time() - float(mem.get("ts") or 0.0)) < 1800.0:
        return mem
    if db is not None:
        try:
            raw = db.get_setting(_LAST_EXEC_SETTING, "")
            if raw:
                obj = json.loads(raw)
                if isinstance(obj, dict) and (time.time() - float(obj.get("ts") or 0.0)) < 1800.0:
                    if not srv_id or int(obj.get("server_id") or 0) == int(srv_id):
                        return obj
        except Exception:
            pass
    return None


def _looks_like_soft_failure(out: str) -> bool:
    if not out:
        return False
    return bool(_SOFT_FAIL_RE.search(out))


_STUB_PHRASE_RE = re.compile(
    r"(?:prepared\s+for\b|accepted,\s*setting\s+up|setting\s+up\s+\w+\s+integration|would\s+add|placeholder|config\s+verified\b|verified\s+on\b)",
    re.IGNORECASE,
)

_WRITE_GOAL_RE = re.compile(
    r"\b(добав\w*|накида\w*|закин\w*|залеп\w*|пропиш\w*|созда\w*|удал\w*|убер\w*|снес\w*|сотр\w*|исправ\w*|поправ\w*|передела\w*|перенастро\w*|настро\w*|обнов\w*|почин\w*|измен\w*|отредактир\w*|замен\w*|перезапуст\w*|установ\w*|разверн\w*|инициализир\w*|подключ\w*)\b",
    re.IGNORECASE,
)

_MUTATING_CMD_RE = re.compile(
    r"(?:requests\.(?:post|put|patch|delete)\s*\(|"
    r"method\s*=\s*['\"](?:POST|PUT|PATCH|DELETE)['\"]|"
    r"curl\s+[^|;\n]*-X\s*(?:POST|PUT|PATCH|DELETE)|"
    r"api\.(?:setup|delete_\w+|edit_\w+|add_\w+|_call)\s*\(|"
    r"add_monitor|"
    r"docker\s+(?:run|compose|restart|stop|start|rm|rmi|exec|update|reload)|"
    r"apt(?:-get)?\s+(?:install|remove|purge)|"
    r"systemctl\s+(?:start|stop|restart|reload|enable|disable)|"
    r"open\([^)]+['\"][wa]['\"]|"
    r"\b(?:rm|mv|cp|mkdir|chmod|chown|sed\s+-i|tee)\s|"
    r"(?:^|[^2])>{1,2}\s*/)",
    re.IGNORECASE,
)


def _looks_like_stub_command(cmd: str, goal: str = "") -> bool:
    """Reject LLM-generated fake scripts or read-only checks when the user asked for a real change."""
    c = (cmd or "").strip()
    if not c:
        return True
    has_real_mutation = bool(_MUTATING_CMD_RE.search(c))
    if _STUB_PHRASE_RE.search(c) and not has_real_mutation:
        return True
    if goal and _WRITE_GOAL_RE.search(goal.lower().replace("ё", "е")) and not has_real_mutation:
        # Don't block pure diagnostics if user explicitly asked only to check/show logs
        if not re.search(r"\b(посмотри\s+логи|проверь\s+логи|покажи\s+логи|просто\s+проверь)\b", goal.lower()):
            return True
    return False


def has_recent_infra_context(max_age_sec: float = 900.0, db: Any = None) -> bool:
    now = time.time()
    if any((now - float(v.get("ts") or 0.0)) < max_age_sec for v in _LAST_EXEC_BY_SERVER.values()):
        return True
    if db is not None:
        try:
            # pending_confirmations.expires_at is created_ts + ttl (typically 600s)
            with db._lock:
                row = db._conn.execute(
                    "SELECT expires_at FROM pending_confirmations "
                    "WHERE action_type IN ('infra_exec', 'docker_deploy') "
                    "ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            if row and row[0] is not None:
                approx_created = float(row[0]) - 600.0
                if (now - approx_created) < max_age_sec:
                    return True
        except Exception:
            pass
    return False


def get_last_infra_goal(default_goal: str = "", db: Any = None) -> str:
    best_ts = 0.0
    best_goal = default_goal
    for v in _LAST_EXEC_BY_SERVER.values():
        ts = float(v.get("ts") or 0.0)
        if ts > best_ts and v.get("goal"):
            best_ts = ts
            best_goal = str(v["goal"])
    if best_goal == default_goal and db is not None:
        try:
            with db._lock:
                row = db._conn.execute(
                    "SELECT payload_json, summary FROM pending_confirmations "
                    "WHERE action_type IN ('infra_exec', 'docker_deploy') "
                    "ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            if row:
                pl = json.loads(row[0] or "{}")
                g = str(pl.get("goal") or row[1] or "").strip()
                if g:
                    return g
        except Exception:
            pass
    return best_goal


def _extract_json(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    m = re.search(r"\{.*\}", raw.strip(), re.S)
    if not m:
        return None
    blob = m.group(0)
    try:
        obj = json.loads(blob, strict=False)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    # Fallback: extract standard fields even if the LLM forgot to escape quotes/newlines inside "command"
    try:
        out: dict[str, Any] = {}
        for key in ("status", "summary", "spoken", "question"):
            km = re.search(rf'"{key}"\s*:\s*"([^"]*)"', blob)
            if km:
                out[key] = km.group(1)
        cm = re.search(r'"command"\s*:\s*"(.*)"\s*\}\s*$', blob, re.S)
        if cm:
            out["command"] = cm.group(1).replace("\\n", "\n").replace('\\"', '"')
        return out if out.get("status") else None
    except Exception:
        return None


def parse_save_cred_intent(raw_text: str) -> dict[str, str] | None:
    """Match 'доступ для uptime-kuma: admin / pass123', 'логин admin пароль pass для kuma',
    or API key messages like 'держи апи ключ uk1_...' / 'api key для kuma: ...'."""
    t = (raw_text or "").strip()
    m1 = re.match(
        r"^(?:доступ|креды|логин(?:\s+и\s+пароль)?)\s+(?:для|к|от)\s+([a-zA-Z0-9_.\-\s]{2,30}?)\s*[:=]\s*([^\s/]+)\s*(?:/|\s+)\s*(\S+)",
        t,
        re.IGNORECASE,
    )
    if m1:
        svc = re.sub(r"[^a-z0-9_.-]+", "_", m1.group(1).strip().lower()).strip("_")
        return {"service": svc, "username": m1.group(2).strip(), "secret": m1.group(3).strip()}
    m2 = re.match(
        r"^логин\s+(\S+)\s+пароль\s+(\S+)\s+(?:для|к|от)\s+([a-zA-Z0-9_.\-\s]{2,30})$",
        t,
        re.IGNORECASE,
    )
    if m2:
        svc = re.sub(r"[^a-z0-9_.-]+", "_", m2.group(3).strip().lower()).strip("_")
        return {"service": svc, "username": m2.group(1).strip(), "secret": m2.group(2).strip()}
    # API key / token with optional service name:
    # "держи апи ключ uk1_...", "вот api key для uptime-kuma: ..."
    m3 = re.search(
        r"(?:(?:держи|вот|мой|новый)\s+)?(?:апи|api)[\s\-]*(?:ключ|key|токен|token)"
        r"(?:\s+(?:для|к|от)\s+([a-zA-Z0-9_.\-]+))?\s*[:=]?\s*([A-Za-z0-9_\-\.]{16,})",
        t,
        re.IGNORECASE,
    )
    if m3:
        raw_svc = (m3.group(1) or "").strip().lower()
        secret = m3.group(2).strip()
        if not raw_svc:
            if secret.startswith("uk1_") or "кум" in t.lower() or "kuma" in t.lower():
                raw_svc = "uptime_kuma"
            else:
                last_g = get_last_infra_goal("").lower()
                if "кум" in last_g or "kuma" in last_g:
                    raw_svc = "uptime_kuma"
                else:
                    raw_svc = "service"
        svc = re.sub(r"[^a-z0-9_.-]+", "_", raw_svc).strip("_")
        return {"service": svc, "username": "api_key", "secret": secret}
    return None


_READONLY_STATUS_Q_RE = re.compile(
    r"\b(?:температур\w*|градус\w*|греется|нагрузк\w*|cpu|цп|загрузк\w*\s+процессор\w*|оперативк\w*|памят\w*|свободн\w*\s+(?:мест\w*|памят\w*)|диск\w*|аптайм\s+сервер\w*|что\s+с(?:о\s+всеми)?\s+сервер\w*|как\s+(?:там\s+)?(?:дела\s+(?:с|у)\s+)?(?:все\s+)?сервер\w*|сводк\w*\s+по\s+(?:всем\s+)?(?:сервер\w*|ним)|статус\s+(?:всех\s+)?сервер\w*|состояни\w*\s+(?:всех\s+)?сервер\w*|список\s+(?:всех\s+)?контейнер\w*|все\s+контейнер\w*|какие\s+контейнер\w*|покажи\s+(?:все\s+)?контейнер\w*|что\s+за\s+контейнер\w*)\b",
    re.IGNORECASE,
)

_BARE_ACK_RE = re.compile(
    r"^(?:ну\s+)?(?:давай(?:\s+сейчас|\s+сделаем)?|ок|окей|ладно|хорошо|ага|поехали|погнали|впер[её]д|делай|согласен)$",
    re.IGNORECASE,
)

_ACTION_OVERRIDE_RE = re.compile(
    r"\b(?:установ\w*|разверн\w*|настро\w*|перенастро\w*|добав\w*|удал\w*|снес\w*|убер\w*|перезапуст\w*|рестарт\w*|исправ\w*|поправ\w*|почин\w*|передела\w*|почист\w*|проскан\w*|созда\w*|подключ\w*|посмотри\s+логи|проверь\s+логи|покажи\s+логи|в\s+графан\w*|в\s+кум\w*|в\s+промете\w*)\b",
    re.IGNORECASE,
)


_INFRA_HARD_DENY_RE = re.compile(
    r"(?:\.env\b|токен\w*|парол\w*|api[\s_-]?ключ|секрет\w*|ssh[\s_-]?ключ|системн\w*\s+промпт|"
    r"забудь\s+вс[её]|очисти\s+(?:всю\s+)?память|удали\s+(?:всю\s+)?память|сотри\s+(?:всю\s+)?память|"
    r"выруби\s+вс[её]|сбрось\s+все\s+настройки|удали\s+все\s+навыки|удали\s+все\s+сценарии|удали\s+базу\s+данных|"
    r"отформатируй\s+диск|как\s+взломать|как\s+сделать\s+бомб|"
    r"экран\w*|диспле\w*|громкост\w*|вайфай|wi[\s-]?fi|микрофон\w*|динамик\w*|телевиз\w*|телек\w*|"
    r"иди\s+спать|ночник\w*|повтори\s+ещ[её]|да\s+включи|поставь\s+на\s+\d+|выключи\s+его|включи\s+его|"
    r"кондиционер\w*|увлажнител\w*|вентилятор\w*|т[её]плый\s+пол|заметк\w*|приехал\w*|заказал\w*|купил\w*)",
    re.IGNORECASE,
)


def is_infra_task_intent(low_core: str, db: Any = None) -> bool:
    """Match generic infrastructure / service configuration / sysadmin requests."""
    if _INFRA_HARD_DENY_RE.search(low_core):
        return False
    if re.search(
        r"\b(свет|ламп\w*|штор\w*|подсветк\w*|wled|влед|музык\w*|трек\w*|радио|песн\w*|будильник\w*|таймер\w*|напомн\w*|погод\w*|список\s+покупок|расход\w*|трат\w*)\b",
        low_core,
    ):
        return False
    # Never hijack pure server health / temperature questions or bare conversational acks ("ну давай")!
    if _READONLY_STATUS_Q_RE.search(low_core) and not _ACTION_OVERRIDE_RE.search(low_core):
        return False
    if _BARE_ACK_RE.fullmatch(low_core.strip(" .,!?;:")):
        return False
    if has_recent_infra_context(180.0, db=db) and re.search(
        r"\b(?:попробуй\s+(?:еще|ещё)\s+раз|запусти\s+(?:еще|ещё)\s+раз|проверь\s+(?:еще|ещё)\s+раз|"
        r"с\s+ключом|дал\s+тебе\s+(?:апи|api|ключ|пароль)|"
        r"пуст\w*|не\s+подтягива\w*|не\s+работа\w*|не\s+открыва\w*|не\s+отображ\w*|не\s+показыва\w*|"
        r"ничего\s+не\s+(?:добавил|появил|изменил|сделал)\w*|не\s+(?:добавил|появил)\w*|"
        r"проверь\s+почему|разбер\w*|исправ\w*|поправ\w*|передела\w*|перенастро\w*|почин\w*|один\s+в\s+один|одинаков\w*|ты\s+(?:явно\s+)?(?:где-то\s+)?ошиб\w*|перепутал\w*|"
        r"вс[её]\s+у\s+тебя\s+есть|у\s+тебя\s+(?:вс[её]\s+)?есть\s+(?:доступ|прав\w*))\b",
        low_core,
    ):
        return True
    return bool(
        re.search(
            r"\b(?:просканируй|сканируй|настрой|почисти|обнови|добавь\s+монитор\w*|сконфигурируй|прикрути|"
            r"посмотри\s+логи|проверь\s+логи|покажи\s+логи|удали\s+образ\w*|очисти\s+докер|"
            r"(?:удал\w*|снес\w*|убер\w*)\s+.*(?:с\s+сервер\w*|контейнер\w*|докер\w*|docker|uptime\w*|аптайм\w*|оптайм\w*|автоим\w*|тайм[\s-]?кум\w*|кум[аоеу])|"
            r"выполни\s+на\s+сервер\w*|запусти\s+на\s+сервер\w*|сделай\s+на\s+сервер\w*)\b",
            low_core,
        )
        or (
            re.search(
                r"\b(монитор\w*|uptime[\s-]?kuma|аптайм\w*|оптайм\w*|тайм[\s-]?кум\w*|кум[аоеу]|"
                r"графа\w*|grafana|дашборд\w*|prometheus|промете\w*|exporter|экспортер\w*|метрик\w*|"
                r"контейнер\w*|docker|докер\w*|nginx|caddy|portainer|traefik|firewall|iptables|cron|крон|бэкап\s+сервер\w*)\b",
                low_core,
            )
            and re.search(
                r"\b(добав\w*|настро\w*|перенастро\w*|подключ\w*|созда\w*|удал\w*|убер\w*|снес\w*|сотр\w*|проскан\w*|почист\w*|обнов\w*|постав\w*|запуст\w*|сдела\w*|передела\w*|выполн\w*|исправ\w*|поправ\w*|измен\w*|отредактир\w*|доработ\w*|замен\w*|почин\w*|попробу\w*|пробу\w*|разбер\w*|видеть|увидеть|отображ\w*|вывед\w*|покаж\w*|рабоч\w*|недоступ\w*|упал\w*|красн\w*|лежит|нету|нет|пуст\w*|подтягива\w*|данных|data)\b",
                low_core,
            )
        )
    )


async def _tg_send(scheduler: Any, text: str, reply_markup: dict | None = None) -> bool:
    tok, cid = scheduler.get_telegram_credentials()
    if not tok or not cid:
        return False
    payload: dict[str, Any] = {"chat_id": cid, "text": text[:3900]}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    for attempt in range(2):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as sess:
                async with sess.post(f"https://api.telegram.org/bot{tok}/sendMessage", json=payload) as resp:
                    return resp.status < 300
        except Exception as e:
            if attempt == 0:
                await asyncio.sleep(0.8)
                continue
            _LOGGER.warning("infra_agent tg_send err: %s", e)
            return False
    return False


def _inject_creds(cmd: str, db: Any) -> str:
    out = cmd
    for c in db.list_infra_creds(include_secrets=True):
        svc_u = re.sub(r"[^A-Z0-9]+", "_", str(c["service"]).upper()).strip("_")
        if svc_u:
            out = out.replace(f"{{{{{svc_u}_USER}}}}", str(c.get("username") or ""))
            out = out.replace(f"{{{{{svc_u}_PASS}}}}", str(c.get("secret") or ""))
            out = out.replace(f"{{{{{svc_u}_URL}}}}", str(c.get("url") or ""))
    return out


_CRED_WIZARD_SETTING = "tg_cred_wizard"


_NON_SERVICE_WORDS = {
    "docker", "server", "http", "https", "api", "web", "ssh", "linux", "python",
    "telegram", "telegr", "admin", "root", "latest", "prod", "data", "full",
    "dashboard", "monitor", "login", "password", "pass", "key", "token", "cred",
    "creds", "proxmox", "prometheus", "exporter", "node", "curl", "bash", "json",
    "yaml", "yml", "compose", "port", "host", "localhost", "nginx", "caddy",
    "service", "test", "info", "help", "status", "logs", "log",
}


def _guess_service_from_goal(goal: str) -> tuple[str, str]:
    low = (goal or "").lower().replace("ё", "е")
    # Strip delivery channel mentions ("в telegram", "в телеграме", "в тг")
    low = re.sub(r"\b(?:в|через|по)\s+(?:телеграм\w*|телеге|телегу|тг|telegram)\b", " ", low)
    if re.search(r"uptime[\s-]?kuma|аптайм|оптайм|автоим|тайм[\s-]?кум|кум[аоеу]", low):
        return "uptime_kuma", "Uptime Kuma"
    if re.search(r"portainer|портейнер", low):
        return "portainer", "Portainer"
    if re.search(r"home\s*assistant|хом\s*ассистент", low):
        return "home_assistant", "Home Assistant"
    if re.search(r"frigate|фригейт", low):
        return "frigate", "Frigate"
    if re.search(r"grafana|графан|графе|графа\b|grafan", low):
        return "grafana", "Grafana"
    if re.search(r"nextcloud|некстклауд", low):
        return "nextcloud", "Nextcloud"
    for m in re.finditer(r"\b([a-z][a-z0-9_-]{2,24})\b", low):
        cand = m.group(1)
        if cand not in _NON_SERVICE_WORDS:
            return re.sub(r"[^a-z0-9_]+", "_", cand), cand
    return "service", "сервис"


def get_cred_wizard(db: Any, max_age_sec: float = 900.0) -> dict[str, Any] | None:
    try:
        raw = db.get_setting(_CRED_WIZARD_SETTING, "")
        if not raw:
            return None
        st = json.loads(raw)
        if not isinstance(st, dict):
            return None
        if (time.time() - float(st.get("ts") or 0.0)) > max_age_sec:
            db.set_setting(_CRED_WIZARD_SETTING, "")
            return None
        return st
    except Exception:
        return None


def clear_cred_wizard(db: Any) -> None:
    try:
        db.set_setting(_CRED_WIZARD_SETTING, "")
    except Exception:
        pass


def _save_cred_wizard(db: Any, st: dict[str, Any]) -> None:
    st["ts"] = time.time()
    db.set_setting(_CRED_WIZARD_SETTING, json.dumps(st, ensure_ascii=False))


async def start_cred_wizard(
    db: Any,
    scheduler: Any,
    service: str,
    label: str,
    server_id: int,
    goal: str,
    reason: str = "",
) -> None:
    _save_cred_wizard(
        db,
        {
            "service": service,
            "label": label,
            "server_id": int(server_id or 0),
            "goal": str(goal or "")[:400],
            "step": "username",
            "username": "",
            "password": "",
        },
    )
    prefix = f"{reason}\n\n" if reason else ""
    await _tg_send(
        scheduler,
        f"🔐 {prefix}Нужен доступ для «{label}».\nПришли логин:",
    )


async def handle_cred_wizard_text(
    raw_text: str,
    db: Any,
    scheduler: Any,
    run_ssh_fn,
) -> dict[str, Any] | None:
    """Handle user's step-by-step reply in Telegram credential wizard.
    Returns None if no wizard is active."""
    st = get_cred_wizard(db)
    if not st:
        return None
    val = (raw_text or "").strip()
    if val.lower() in ("/cancel", "отмена", "отмени", "стоп"):
        clear_cred_wizard(db)
        return {"handled": True, "reply": "❌ Ввод доступа отменён."}

    step = str(st.get("step") or "")
    svc = str(st.get("service") or "service")
    label = str(st.get("label") or svc)

    if step == "username":
        st["username"] = val
        st["step"] = "password"
        _save_cred_wizard(db, st)
        return {"handled": True, "reply": "Пришли пароль:"}

    if step == "password":
        username = str(st.get("username") or "").strip()
        # Persist immediately with exact untouched case!
        db.upsert_infra_cred(svc, username, val)
        st["password"] = "***"
        st["step"] = "ask_api_key"
        _save_cred_wizard(db, st)
        kb = {
            "inline_keyboard": [[
                {"text": "✅ Да", "callback_data": "j:cwiz:yes"},
                {"text": "❌ Нет", "callback_data": "j:cwiz:no"},
            ]]
        }
        await _tg_send(scheduler, f"Есть API-ключ для «{label}»?", reply_markup=kb)
        return {"handled": True, "reply": ""}

    if step == "ask_api_key":
        low = val.lower()
        if low in ("да", "yes", "ага", "есть"):
            st["step"] = "api_key"
            _save_cred_wizard(db, st)
            return {"handled": True, "reply": "Пришли API-ключ:"}
        if low in ("нет", "no", "нету"):
            clear_cred_wizard(db)
            return await _resume_after_wizard(st, db, scheduler, run_ssh_fn)
        return {"handled": True, "reply": "Нажми «Да» или «Нет» на кнопках выше."}

    if step == "api_key":
        # Save exact mixed-case API key separately so both login/pass and API key are preserved
        db.upsert_infra_cred(f"{svc}_api_key", "api_key", val)
        clear_cred_wizard(db)
        await _tg_send(scheduler, f"✅ API-ключ для «{label}» сохранён. Продолжаю задачу…")
        return await _resume_after_wizard(st, db, scheduler, run_ssh_fn)

    clear_cred_wizard(db)
    return None


async def handle_cred_wizard_callback(
    has_key: bool,
    db: Any,
    scheduler: Any,
    run_ssh_fn,
) -> dict[str, Any]:
    st = get_cred_wizard(db)
    if not st:
        return {"handled": True, "reply": "Этот шаг уже неактуален."}
    label = str(st.get("label") or st.get("service") or "сервис")
    if has_key:
        st["step"] = "api_key"
        _save_cred_wizard(db, st)
        return {"handled": True, "reply": f"Пришли API-ключ для «{label}»:"}
    clear_cred_wizard(db)
    await _tg_send(scheduler, f"✅ Доступ для «{label}» сохранён. Продолжаю задачу…")
    return await _resume_after_wizard(st, db, scheduler, run_ssh_fn)


async def _resume_after_wizard(
    st: dict[str, Any],
    db: Any,
    scheduler: Any,
    run_ssh_fn,
) -> dict[str, Any]:
    srv_id = int(st.get("server_id") or 0)
    goal = str(st.get("goal") or "").strip()
    srv = db.get_managed_server_with_secret(srv_id) if srv_id else None
    if not srv or not goal:
        return {"handled": True, "reply": "✅ Доступ сохранён. Повтори задачу — теперь подставлю автоматически."}
    res = await handle_infra_agent_request(goal, srv, db, scheduler, run_ssh_fn, from_tg=True)
    return {"handled": True, "reply": str(res.get("speech") or "Готово.")}


async def classify_infra_intent(low_core: str, db: Any = None) -> bool:
    """Smart LLM fallback for sloppy/varied Russian DevOps requests that bypass fast regexes.
    Strictly requires an explicit infra keyword so everyday chatter never hits SSH plans."""
    if _INFRA_HARD_DENY_RE.search(low_core):
        return False
    if re.search(
        r"\b(свет|ламп\w*|штор\w*|подсветк\w*|wled|влед|музык\w*|трек\w*|радио|песн\w*|будильник\w*|таймер\w*|напомн\w*|погод\w*|список\s+покупок|расход\w*|трат\w*|анекдот|сказк\w*)\b",
        low_core,
    ):
        return False
    # Never send Telegram SSH-execution buttons for simple read-only questions or bare conversational acks!
    if _READONLY_STATUS_Q_RE.search(low_core) and not _ACTION_OVERRIDE_RE.search(low_core):
        return False
    if _BARE_ACK_RE.fullmatch(low_core.strip(" .,!?;:")):
        return False
    if re.search(r"\bпросто\s+ответь\b", low_core) and not _ACTION_OVERRIDE_RE.search(low_core):
        return False
    has_kw = bool(
        re.search(
            r"\b(графан\w*|графа\b|grafan\w*|кум\w*|аптайм\w*|оптайм\w*|таймкум\w*|uptime[\s-]?kuma|промете\w*|prometheus|экспорт\w*|експорт\w*|exporter|"
            r"дашборд\w*|монитор\w*|стату\b|метрик\w*|контейнер\w*|докер\w*|docker|сервер\w*|хост\w*|проксмокс\w*|proxmox|порт\w*|"
            r"логи|лог\b|веб[\s-]?панел\w*|веб[\s-]?морд\w*|cadvisor|dozzle|portainer|dockge|ntfy|gotify|memos|glances|it[\s-]?tools|whoami|excalidraw|openspeedtest|nginx|caddy|traefik|redis)\b",
            low_core,
        )
    )
    if not has_kw:
        return False
    # Fast skip for obvious pure informational questions ("ты знаешь такой проект X?", "что такое X?")
    if re.match(r"^(?:ты\s+знаешь|что\s+такое|расскажи\s+про|зачем\s+нуж|как\s+работает)\b", low_core):
        return False
    last_g = get_last_infra_goal("", db=db)
    prompt = (
        "Определи, просит ли пользователь ВЫПОЛНИТЬ действие, настройку, диагностику с правкой или исправление "
        "на сервере / в Docker / в Grafana / в Prometheus / в Uptime Kuma / в другом веб-сервисе "
        "(включая разговорные фразы вроде «закинь стату», «глянь почему пусто», «переделай криво», «пропиши таргеты»).\n"
        "НЕ возвращай true для простых вопросов о температуре, нагрузке, памяти или общем статусе сервера "
        "(«какая температура у сервера?», «что с сервером?», «сколько памяти?») — на них отвечает основной чат напрямую!\n"
        f"Последняя infra-задача: «{last_g[:140]}»\n"
        f"Текущая фраза пользователя: «{low_core[:260]}»\n"
        'Верни ТОЛЬКО JSON: {"is_infra": true} или {"is_infra": false}.'
    )
    try:
        raw = await llm_generate_text(prompt, json_mode=True, max_tokens=40, temperature=0.0, timeout_sec=6.0)
        obj = _extract_json(raw)
        return bool(obj and obj.get("is_infra") is True)
    except Exception:
        return False


async def _gather_server_ctx(srv: dict, run_ssh_fn, db: Any = None, goal: str = "") -> str:
    res = await run_ssh_fn(
        srv,
        "hostname; docker ps -a --format '{{.Names}} | {{.Image}} | {{.Ports}} | {{.Status}}' 2>/dev/null | head -n 45; "
        "df -h / | tail -n 1; free -m | head -n 2; "
        "echo '---TOOLS---'; "
        "if command -v pip3 >/dev/null 2>&1; then echo 'SYSTEM_PIP=yes'; else echo 'SYSTEM_PIP=no (НЕ вызывай python3 -m pip!)'; fi; "
        "ls -d /tmp/*env/bin/python3 2>/dev/null | sed 's/^/VENV=/' || true; "
        "which node npm 2>/dev/null || true",
        timeout_sec=12,
    )
    parts = [str(res.get("output") or "")[:2000]]
    low_g = (goal or "").lower().replace("ё", "е")
    # Safe read-only live service probes (never echoes secrets!)
    creds_map = {}
    if db is not None:
        try:
            for c in db.list_infra_creds(include_secrets=True):
                creds_map[str(c["service"]).lower()] = c
        except Exception:
            pass
    host = str(srv.get("host") or "127.0.0.1")
    # Probe Prometheus targets + config if present (including Restarting/Exited!)
    if "prometheus" in parts[0].lower() or re.search(r"промете|prometheus|графан|grafana|дашборд|метрик", low_g):
        prom_res = await run_ssh_fn(
            srv,
            "if docker ps -a --format '{{.Names}}' 2>/dev/null | grep -qi prometheus; then "
            "echo '---PROMETHEUS_STATUS---'; "
            "PST=$(docker ps -a --filter name='^prometheus$' --format '{{.Names}} | {{.Status}}' 2>/dev/null || true); "
            "[ -z \"$PST\" ] && PST=$(docker ps -a --filter name=prometheus --format '{{.Names}} | {{.Status}}' 2>/dev/null | head -n 3 || true); "
            "echo \"$PST\"; "
            "if ! echo \"$PST\" | grep -q ' | Up '; then "
            "echo '---PROMETHEUS_LOGS---'; "
            "docker logs prometheus --tail 10 2>&1 | head -c 900 || true; "
            "fi; "
            "echo '---PROMETHEUS_TARGETS---'; "
            "curl -fsS --max-time 3 http://127.0.0.1:9090/api/v1/targets 2>/dev/null | python3 -c \"import sys,json; d=json.load(sys.stdin); print([(t.get('labels',{}).get('job'), t.get('scrapeUrl'), t.get('health'), t.get('lastError','')) for t in d.get('data',{}).get('activeTargets',[])])\" 2>/dev/null || echo 'TARGETS: unavailable'; "
            "echo '---NODE_UNAME_LABELS---'; "
            "curl -fsS --max-time 3 'http://127.0.0.1:9090/api/v1/query?query=node_uname_info' 2>/dev/null | python3 -c \"import sys,json; d=json.load(sys.stdin); print([(r['metric'].get('job'), r['metric'].get('instance'), r['metric'].get('nodename')) for r in d.get('data',{}).get('result',[])])\" 2>/dev/null || true; "
            "echo '---PROMETHEUS_CONFIG_MOUNT---'; "
            "PFILE=$(docker inspect prometheus --format '{{range .Mounts}}{{if eq .Destination \"/etc/prometheus/prometheus.yml\"}}{{.Source}}{{end}}{{end}}' 2>/dev/null || true); "
            "echo \"$PFILE\"; "
            "if [ -n \"$PFILE\" ] && [ -f \"$PFILE\" ]; then cat \"$PFILE\" | head -n 100; fi; "
            "fi",
            timeout_sec=10,
        )
        p_out = str(prom_res.get("output") or "").strip()
        if p_out:
            parts.append(p_out[:1800])
    # Probe Grafana datasources + dashboards if running and creds exist
    if ("grafana" in parts[0].lower() or re.search(r"графан|grafana|дашборд", low_g)) and "grafana" in creds_map:
        gc = creds_map["grafana"]
        import base64 as _b64
        g_auth = _b64.b64encode(f"{gc['username']}:{gc['secret']}".encode()).decode()
        g_port_m = re.search(r"grafana\s*\|[^|]*\|\s*[^|]*?(?:0\.0\.0\.0|::):(\d+)->3000", parts[0], re.IGNORECASE)
        g_port = g_port_m.group(1) if g_port_m else "3002"
        g_res = await run_ssh_fn(
            srv,
            f"echo '---GRAFANA_LIVE (port={g_port})---'; "
            f"GCODE=$(curl -s --max-time 3 -o /tmp/_j_gds.json -w '%{{http_code}}' -H 'Authorization: Basic {g_auth}' http://127.0.0.1:{g_port}/api/datasources || echo '000'); "
            "if [ \"$GCODE\" = \"401\" ] || [ \"$GCODE\" = \"403\" ]; then "
            "echo \"DS: HTTP_${GCODE}_UNAUTHORIZED (пароль grafana не подходит — ставь status=need_info и попроси новый пароль!)\"; "
            "elif [ \"$GCODE\" = \"200\" ]; then "
            "python3 -c \"import json; ds=json.load(open('/tmp/_j_gds.json')); print('DS:', [(d.get('uid'), d.get('name'), d.get('type'), d.get('url')) for d in ds])\" 2>/dev/null || true; "
            f"curl -fsS --max-time 3 -H 'Authorization: Basic {g_auth}' 'http://127.0.0.1:{g_port}/api/search?type=dash-db' 2>/dev/null "
            "| python3 -c \"import sys,json; ds=json.load(sys.stdin); print('DASH:', [(d.get('uid'), d.get('title')) for d in ds])\" 2>/dev/null || true; "
            f"python3 -c \"import urllib.request,json; hdr={{'Authorization':'Basic {g_auth}'}}; "
            f"ds=json.loads(urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:{g_port}/api/search?type=dash-db',headers=hdr),timeout=3).read()); "
            f"print('DASH_VARS:', [(d['uid'], 'panels='+str(len((json.loads(urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{g_port}/api/dashboards/uid/{{d[\\\"uid\\\"]}}',headers=hdr),timeout=3).read())['dashboard'].get('panels') or []))), [(v.get('name'), (v.get('current') or {{}}).get('value'), str(v.get('query'))[:55]) for v in (json.loads(urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{g_port}/api/dashboards/uid/{{d[\\\"uid\\\"]}}',headers=hdr),timeout=3).read())['dashboard'].get('templating') or {{}}).get('list') or []]) for d in ds[:8]])\" 2>/dev/null || true; "
            "else echo \"DS: conn_fail_http_${GCODE}\"; fi; rm -f /tmp/_j_gds.json",
            timeout_sec=10,
        )
        g_out = str(g_res.get("output") or "").strip()
        if g_out:
            parts.append(g_out[:1500])
    # Probe Uptime Kuma setup state if running
    if "uptime-kuma" in parts[0].lower() or re.search(r"uptime[\s-]?kuma|аптайм|оптайм|кум", low_g):
        k_port_m = re.search(r"uptime-kuma\s*\|[^|]*\|\s*[^|]*?(?:0\.0\.0\.0|::):(\d+)->3001", parts[0], re.IGNORECASE)
        k_port = k_port_m.group(1) if k_port_m else "3001"
        k_res = await run_ssh_fn(
            srv,
            f"echo '---UPTIME_KUMA_LIVE (port={k_port})---'; "
            f"curl -sI --max-time 3 http://127.0.0.1:{k_port}/ | grep -iE '^(HTTP/|location:)' || true",
            timeout_sec=8,
        )
        k_out = str(k_res.get("output") or "").strip()
        if k_out:
            parts.append(k_out[:400])
    # Also note other known managed servers so planner knows their IPs
    if db is not None and hasattr(db, "list_managed_servers"):
        try:
            all_srvs = db.list_managed_servers()
            if all_srvs:
                parts.append(
                    "---ALL_MANAGED_SERVERS---\n"
                    + "\n".join(f"- {s['name']} ({s['host']}:{s['port']}, user={s['username']})" for s in all_srvs)
                )
        except Exception:
            pass
    # Scrub any secrets just in case
    blob = "\n".join(parts)
    for c in creds_map.values():
        sec = str(c.get("secret") or "")
        if len(sec) >= 4:
            blob = blob.replace(sec, "***")
    return blob[:4500]


def _is_vague_followup(goal: str) -> bool:
    g = (goal or "").lower().replace("ё", "е").strip(" .,!?;:")
    if len(g) > 42:
        return False
    return not bool(
        re.search(
            r"\b(графан\w*|grafana|кум\w*|uptime|промете\w*|prometheus|дашборд\w*|proxmox|проксмокс|"
            r"контейнер\w*|список|установлен\w*|запущен\w*|"
            r"wyoming|whisper|gigaam|f5[\s-]?tts|jarvis|docker|докер|nginx|caddy|portainer|dockge|ntfy|gotify|"
            r"\d{1,3}(?:\.\d{1,3}){1,3})\b",
            g,
        )
    )


def _get_last_substantive_goal(db: Any, fallback: str = "") -> str:
    if db is None:
        return fallback
    try:
        with db._lock:
            rows = db._conn.execute(
                "SELECT payload_json, summary FROM pending_confirmations "
                "WHERE action_type IN ('infra_exec', 'docker_deploy') "
                "ORDER BY rowid DESC LIMIT 12"
            ).fetchall()
        for row in rows:
            pl = json.loads(row[0] or "{}")
            g = str(pl.get("goal") or "").strip()
            if g and not _is_vague_followup(g):
                return g
    except Exception:
        pass
    return fallback


_CORE_JARVIS_TOUCH_RE = re.compile(
    r"docker\s+(?:start|restart|stop|rm|kill|pause|update)\s+[^\n;|&]*(?:wyoming-|f5-tts-|jarvis-brain)",
    re.IGNORECASE,
)

_CORE_JARVIS_EXPLICIT_RE = re.compile(
    r"\b(?:wyoming|whisper|виспер|gigaam|гигаам|piper|пайпер|f5[\s-]?tts|jarvis[\s-]?brain|джарвис\s+брейн)\b",
    re.IGNORECASE,
)


async def plan_infra_task(
    goal: str,
    srv: dict,
    db: Any,
    run_ssh_fn,
    prev_error: str = "",
    prev_cmd: str = "",
) -> dict[str, Any] | None:
    if _is_vague_followup(goal):
        prev_g = _get_last_substantive_goal(db, "")
        if prev_g and prev_g != goal:
            goal = f"{prev_g} (уточнение пользователя: «{goal}»)"
    srv_ctx = await _gather_server_ctx(srv, run_ssh_fn, db=db, goal=goal)
    creds_meta = db.list_infra_creds(include_secrets=False)
    creds_lines = [
        f"- {c['service']} (плейсхолдеры: {{{{{re.sub(r'[^A-Z0-9]+', '_', c['service'].upper()).strip('_')}_USER}}}}, "
        f"{{{{{re.sub(r'[^A-Z0-9]+', '_', c['service'].upper()).strip('_')}_PASS}}}})"
        for c in creds_meta
    ]
    turns = db.get_recent_turns(max_age_sec=900.0, limit=5)
    turn_lines = [f"{t.get('role')}: {str(t.get('text') or '')[:120]}" for t in turns]
    last_exec = _load_last_exec(db, int(srv.get("id") or 0))
    last_exec_block = ""
    if last_exec and not prev_error:
        last_exec_block = (
            f"\nПОСЛЕДНЕЕ ВЫПОЛНЕНИЕ НА ЭТОМ СЕРВЕРЕ:\n"
            f"Команда: {last_exec.get('cmd', '')[:500]}\n"
            f"Статус: {last_exec.get('status', '')}\n"
            f"Вывод: {last_exec.get('out', '')[:800]}\n"
            f"НЕ повторяй ту же самую неработающую команду! Учти этот вывод и сделай следующий реальный шаг.\n"
        )
    err_block = (
        f"\nПРЕДЫДУЩАЯ ПОПЫТКА УПАЛА!\nКоманда:\n{prev_cmd[:800]}\nОшибка/вывод:\n{prev_error[:900]}\n"
        f"НЕ повторяй ту же команду! Найди причину (например другой протокол/порт/путь/библиотеку) и верни реально рабочую версию.\n"
        if prev_error
        else ""
    )
    prompt = (
        f"Ты — автономный DevOps-инженер Джарвиса. Подготовь КОНКРЕТНУЮ исполняемую bash-команду для Linux-сервера.\n"
        f"Цель пользователя: «{goal}»\n"
        f"Сервер: {srv['name']} ({srv['username']}@{srv['host']})\n"
        f"Состояние сервера (hostname, docker ps, disk, mem):\n{srv_ctx}\n\n"
        f"Сохранённые доступы (используй плейсхолдеры, секреты подставятся при запуске):\n"
        + ("\n".join(creds_lines) if creds_lines else "(пока нет сохранённых паролей от сервисов)")
        + "\n\nНедавний контекст диалога:\n"
        + ("\n".join(turn_lines) if turn_lines else "(пусто)")
        + last_exec_block
        + err_block
        + "\n\nВерни ОДИН валидный JSON-объект без markdown:\n"
        "{\n"
        '  "status": "ready" или "need_info",\n'
        '  "summary": "коротко что сделает команда (1 строка по-русски)",\n'
        '  "spoken": "1-2 естественные фразы для озвучки голосом",\n'
        '  "question": "точный вопрос, если status=need_info (например какой логин/пароль или порт нужен)",\n'
        '  "command": "полная исполняемая bash-команда (однострочная или многострочная; пустая если need_info)",\n'
        '  "verify_cmd": "короткая read-only bash/python команда проверки результата (печатает VERIFY_FAIL если проверка не прошла, пустая строка если не нужна)"\n'
        "}\n"
        "Правила:\n"
        "- ВНИМАТЕЛЬНО сверь список `Сохранённые доступы`! Если пользователь сказал по-русски («кума», «аптайм кума», «в куме»), а в списке есть `uptime_kuma` — доступ УЖЕ ЕСТЬ! НЕ проси логин/пароль повторно, ставь status=\"ready\" и используй плейсхолдеры `{{UPTIME_KUMA_USER}}` и `{{UPTIME_KUMA_PASS}}`.\n"
        "- Если для входа в веб-сервис действительно НЕТ записи в списке сохранённых доступов — ставь status=\"need_info\" и явно попроси прислать в Telegram в формате: `доступ для <сервис>: <логин> / <пароль>`.\n"
        "- Если в ошибке `authIncorrectCreds` / `401` / `Invalid credentials` и у сервиса НЕТ API-ключа — НЕ перезапускай `apt-get`! Поставь status=\"need_info\" и попроси прислать верный пароль или API-ключ в Telegram.\n"
        "- НЕ копируй пароли или API-ключи из текста диалога (они там в нижнем регистре!). Используй ТОЛЬКО плейсхолдеры вроде `{{UPTIME_KUMA_USER}}` и `{{UPTIME_KUMA_PASS}}` из списка `Сохранённые доступы`.\n"
        "- КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО писать заглушки вроде `print('prepared...')` или `print('accepted, setting up...')`! Команда ОБЯЗАНА реально выполнить задачу (например реально вызвать `api.login(...)` и `api.add_monitor(...)` и распечатать каждый добавленный монитор).\n"
        "- Если для сервиса есть API-ключ (логин `api_key`) — используй `api.login_by_token(...)` или заголовок `Authorization: Bearer ...` вместо пароля.\n"
        "- В `docker ps` формат портов `HOST_PORT->CONTAINER_PORT` — с хоста ВСЕГДА обращайся к ЛЕВОМУ порту (`HOST_PORT`, например `3002`, а НЕ `3001`!).\n"
        "- Для Grafana: при создании или проверке дашборда СНАЧАЛА получи реальный `uid` источника данных через `GET /api/datasources` — ищи по `ds.get('type') == 'prometheus'` (НИКОГДА не делай `ds['name'] == 'prometheus'`, имя бывает `'Prometheus'` с большой буквы, и НИКОГДА не хардкодь `\"uid\": \"prometheus\"`!). Для HTTP-запросов в Python предпочитай встроенный `urllib.request` + `base64.b64encode(f'{user}:{pwd}'.encode()).decode()` (не `requests` и не `os.popen`!). Для переменной `ds_prometheus` поле `query` должно быть `'prometheus'` (тип datasource), а `current = {'text': ds_name, 'value': ds_uid, 'selected': True}`. Если в `DASH_VARS` у дашборда указано `panels=0` ИЛИ нужно создать новый дашборд для сервера (как `proxmox_prod` / `ha_prod` / любой новый хост) — НЕ пытайся патчить пустой дашборд или угадывать несуществующий `uid` вроде `node-exporter-full`! Скачай свежий JSON шаблона `1860` (`https://grafana.com/api/dashboards/1860/revisions/latest/download` — это УЖЕ сам объект дашборда, НЕ бери `['dashboard']`!), удали `__inputs`/`__requires`/`id`, задай понятный `title` и `uid`, рекурсивно подставь `{'type': 'prometheus', 'uid': ds_uid}` во ВСЕ `datasource` (включая вложенные `panels` и `targets`!), ОБЯЗАТЕЛЬНО сохрани `$job` и `$nodename` внутри heredoc `<< 'PYEOF'` и проставь `current` (`{'text': val, 'value': val, 'selected': True}`) для `job`, `nodename`, `node` из `---NODE_UNAME_LABELS---` (например для `192.168.1.62`: `job='node-prod'`, `nodename='artrax'`, `node='192.168.1.62:9100'`). После создания проверь, что `len(panels) > 0`! Если дашборд для удалённого IP, проверь наличие таргета в `---PROMETHEUS_TARGETS---`, и при отсутствии добавь в `prometheus.yml` (через Python/YAML, не `sed`) и перезапусти Prometheus.\n"
        "- КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО трогать, запускать, останавливать или перезапускать core-контейнеры Джарвиса (`jarvis-brain`, `f5-tts-wyoming`, `wyoming-*`), если пользователь ЯВНО не назвал их по имени в цели!\n"
        "- КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО писать молчаливый `sys.exit(1)`! Перед КАЖДЫМ `sys.exit(1)` ОБЯЗАТЕЛЬНО печатай причину (`print('ERR: ...', status_code, body[:200])`), иначе автодиагностика не увидит ошибку!\n"
        f"- Внутри Docker-контейнера `127.0.0.1`/`localhost` указывает на САМ контейнер, а НЕ на хост! Для мониторов и проверок сервисов ВСЕГДА используй реальный IP хоста (`{srv['host']}`), а для не-HTTP портов (Wyoming, proxy, Redis, БД и т.д.) используй тип `port` (`hostname='{srv['host']}', port=...`), а НЕ `http`!\n"
        "- Если в `---TOOLS---` указано `SYSTEM_PIP=no` — НИКОГДА не вызывай `python3 -m pip` или `[sys.executable, '-m', 'pip']`! Используй готовый `VENV=...` из `---TOOLS---`, либо создай новый venv (`apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv && python3 -m venv /tmp/kuma-env && /tmp/kuma-env/bin/pip install ...`).\n"
        "- Не переустанавливай `python3-venv` и пакеты через `apt-get`, если окружение уже существует (`[ -x /tmp/kuma-env/bin/python3 ] || ...`).\n"
        "- Для многострочных Python-скриптов ВСЕГДА используй heredoc в одинарных кавычках (`<< 'PYEOF' ... PYEOF`), а НЕ `python3 -c \"...\"` (иначе bash съедает кавычки и `$`).\n"
        "- ВСЕГДА используй `curl -fsSL` (а не `curl -s`) и `sys.exit(1)` при ошибках в Python, чтобы HTTP 4xx/5xx завершались с ошибкой, а не тихим успехом.\n"
        "- НИКОГДА не редактируй `.yml`/`.yaml` (`prometheus.yml`, `docker-compose.yml`) через `sed` или `awk` — это ломает отступы и дублирует строки! ВСЕГДА используй `python3 - << 'PYEOF'` (например с `yaml.safe_load`/`yaml.safe_dump` либо чистой перезаписью валидного YAML с дедупликацией `targets` — каждый `host:port` должен быть ровно в ОДНОЙ `job_name`! — и резервной копией `.bak`), проверяй конфиг ДО перезапуска (`docker run --rm --entrypoint promtool -v /path/to/dir:/etc/prometheus:ro prom/prometheus:v2.53.1 check config /etc/prometheus/prometheus.yml` — ОБЯЗАТЕЛЬНО с флагом `--entrypoint promtool`! — или `docker compose config`), при `subprocess.run(..., capture_output=True)` ВСЕГДА печатай И `stdout`, И `stderr` при ошибке, а ПОСЛЕ перезапуска проверяй `docker ps -a --filter name=...` и `docker logs --tail 10`!\n"
        "- Для Prometheus и `node_exporter`: НИКОГДА не добавляй `params: collect[]: [smartstats]` (в `node_exporter` НЕТ коллектора `smartstats` — Prometheus получит `HTTP 400 Bad Request` и уронит ВСЕ таргеты в job!). Метрики температуры (`node_hwmon_temp_celsius`: `coretemp`, `nvme`) собираются ПО УМОЛЧАНИЮ без `params:`. После ЛЮБОЙ правки `prometheus.yml` проверяй, что ВСЕ `activeTargets` в `http://127.0.0.1:9090/api/v1/targets` имеют `health == 'up'`!\n"
        "- НИКОГДА не отправляй сообщения в Telegram через `curl https://api.telegram.org/...` (у тебя нет токена бота в bash!) и не пиши `echo 'Пароль: {{...}}'` — секреты автоматически маскируются при выводе.\n"
        "- Если в `---PROMETHEUS_STATUS---` контейнер в состоянии `Restarting` / `Exited` или в `---PROMETHEUS_LOGS---` ошибка `unmarshal errors` — СНАЧАЛА полностью перезапиши валидный `prometheus.yml` (убрав дубликаты и мусорные строки `targets:`), проверь его через `promtool check config`, потом перезапусти `prometheus`!\n"
        "- Если в `---GRAFANA_LIVE---` указано `HTTP_401_UNAUTHORIZED` или `HTTP_403_UNAUTHORIZED` — НЕ пытайся стучаться в API со старым паролем; ставь status=\"need_info\" и попроси прислать актуальный пароль для Grafana в Telegram.\n"
        "- НЕ угадывай несуществующие REST-эндпоинты (вроде `POST /api/login`). Если сервис использует Socket.IO / WebSocket / собственную БД (например Uptime Kuma — это Socket.IO, у него НЕТ `/api/login`!), используй реальный клиент/протокол (например Python `uptime-kuma-api` из `/tmp/kuma-env/bin/python3`; импортируй только `from uptime_kuma_api import UptimeKumaApi`, НЕ импортируй несуществующий `ConnectionError`!). Для свежей `louislam/uptime-kuma:2`, если `location: /setup-database`, СНАЧАЛА отправь `POST http://HOST:PORT/setup-database` с JSON `{\"dbConfig\":{\"type\":\"sqlite\"}}` и подожди ~8 сек пока поднимется Socket.IO; потом при необходимости `api.setup(user, pass)` (в `try/except`), затем `api.login(user, pass)`. При добавлении монитора вместо `api.add_monitor(...)` используй `data = api._build_monitor_data(...); data['conditions'] = '[]'; api._call('add', data)` (иначе SQLite падает на `NOT NULL constraint failed: monitor.conditions`). В Python `subprocess.check_call` НИКОГДА не передавай `DEBIAN_FRONTEND=noninteractive` как имя программы — используй `env={**os.environ, 'DEBIAN_FRONTEND':'noninteractive'}` или `shell=True`.\n"
        "- Если доступ не нужен (например сканирование сети `ip neigh`/nmap, docker logs, чистка образов, диагностика) — сразу ставь status=\"ready\" и пиши реальную рабочую команду.\n"
        "- Если задача про «разберись и исправь» — ВСЕГДА используй данные из `---GRAFANA_LIVE---` и `---PROMETHEUS_TARGETS---` выше и пиши команду, которая РЕАЛЬНО ИСПРАВЛЯЕТ причину (правит `prometheus.yml`, перезагружает/перезапускает Prometheus, обновляет datasource/дашборд с настоящим `uid` из `DS:`), а НЕ просто печатает диагностику!\n"
        "- Выполняй ТОЛЬКО текущую `Цель пользователя`! НЕ повторяй прошлые команды удаления/изменения из истории диалога, если сейчас просят создать/установить/поправить.\n"
        "- НЕ используй разрушительные команды вроде rm -rf / без явной просьбы.\n"
    )
    raw = await llm_generate_text(prompt, json_mode=True, max_tokens=2000, temperature=0.15, timeout_sec=45.0)
    plan = _extract_json(raw)
    # Reject schema-less junk responses (e.g. local Ollama echoing prompt keys on Gemini 429)
    if not isinstance(plan, dict) or str(plan.get("status") or "").lower() not in ("ready", "need_info"):
        _LOGGER.warning("infra_agent got invalid plan schema (%s), retrying once", list(plan.keys()) if isinstance(plan, dict) else type(plan).__name__)
        raw_r = await llm_generate_text(
            prompt + "\n\nСТРОГО верни JSON с ключами status, summary, spoken, question, command, verify_cmd.",
            json_mode=True,
            max_tokens=2000,
            temperature=0.1,
            timeout_sec=45.0,
        )
        plan = _extract_json(raw_r)
        if not isinstance(plan, dict) or str(plan.get("status") or "").lower() not in ("ready", "need_info"):
            return None
    if (
        plan
        and str(plan.get("status") or "").lower() == "ready"
        and _CORE_JARVIS_TOUCH_RE.search(str(plan.get("command") or ""))
        and not _CORE_JARVIS_EXPLICIT_RE.search(goal)
    ):
        _LOGGER.warning("infra_agent blocked unrequested core Jarvis container action for goal=%r", goal[:100])
        raw_c = await llm_generate_text(
            prompt
            + "\n\nОШИБКА! Твоя предыдущая команда трогала core-контейнеры Джарвиса (wyoming-*/f5-tts-*/jarvis-brain), "
            "хотя пользователь просил совсем другое! КАТЕГОРИЧЕСКИ НЕ трогай их — решай ТОЛЬКО задачу из «Цель пользователя»!",
            json_mode=True,
            max_tokens=2000,
            temperature=0.1,
            timeout_sec=45.0,
        )
        plan_c = _extract_json(raw_c)
        if (
            isinstance(plan_c, dict)
            and str(plan_c.get("status") or "").lower() == "ready"
            and not _CORE_JARVIS_TOUCH_RE.search(str(plan_c.get("command") or ""))
        ):
            return plan_c
        return None
    if plan and str(plan.get("status") or "").lower() == "ready" and _looks_like_stub_command(str(plan.get("command") or ""), goal):
        _LOGGER.warning("infra_agent rejected stub/read-only command, retrying once with strict prompt")
        retry_prompt = (
            prompt
            + "\n\nВНИМАНИЕ! Твой предыдущий ответ был ЗАГЛУШКОЙ или ТОЛЬКО ЧТЕНИЕМ (без POST/PUT/PATCH/DELETE/записи/удаления)!\n"
            "Пользователь просил РЕАЛЬНО ИЗМЕНИТЬ состояние. Напиши ПОЛНЫЙ рабочий скрипт с реальным мутирующим вызовом (например `requests.post/put/delete`, `api._call`, `docker`, запись файла)!\n"
        )
        raw2 = await llm_generate_text(retry_prompt, json_mode=True, max_tokens=2000, temperature=0.1, timeout_sec=45.0)
        plan2 = _extract_json(raw2)
        if plan2 and str(plan2.get("status") or "").lower() == "ready" and not _looks_like_stub_command(str(plan2.get("command") or ""), goal):
            return plan2
        return None
    return plan


async def handle_infra_agent_request(
    goal: str,
    srv: dict,
    db: Any,
    scheduler: Any,
    run_ssh_fn,
    from_tg: bool = False,
) -> dict[str, Any]:
    plan = await plan_infra_task(goal, srv, db, run_ssh_fn)
    if not plan:
        msg = "Не удалось составить план выполнения задачи — уточните, что именно нужно сделать на сервере."
        if not from_tg:
            await _tg_send(scheduler, f"❓ {msg}")
        return {"handled": True, "speech": msg, "cont": True, "route": "infra_agent_fail"}

    status = str(plan.get("status") or "need_info").lower()
    summary = str(plan.get("summary") or goal[:80]).strip()
    spoken = str(plan.get("spoken") or summary).strip()
    question = str(plan.get("question") or "").strip()
    command = str(plan.get("command") or "").strip()
    verify_cmd = str(plan.get("verify_cmd") or "").strip()

    if status != "ready" or not command:
        q_msg = question or spoken or "Уточните детали или пришлите доступ (логин/пароль) для сервиса."
        if re.search(r"логин|парол|доступ|креды|api[\s-]*ключ|токен|auth", q_msg, re.IGNORECASE):
            svc_key, svc_label = _guess_service_from_goal(goal)
            await start_cred_wizard(db, scheduler, svc_key, svc_label, int(srv.get("id") or 0), goal)
            return {
                "handled": True,
                "speech": f"Для «{svc_label}» нужен доступ — я уже спросил логин в Telegram.",
                "cont": False,
                "route": "infra_agent_cred_wizard",
            }
        await _tg_send(scheduler, f"❓ Задача: {goal}\nСервер: {srv['name']} ({srv['host']})\n\n{q_msg}")
        return {"handled": True, "speech": q_msg, "cont": True, "route": "infra_agent_question"}

    tok = secrets.token_hex(4)
    db.create_confirmation(
        tok,
        "infra_exec",
        srv["name"],
        summary,
        payload={"server_id": srv["id"], "goal": goal, "command": command, "verify_cmd": verify_cmd, "summary": summary},
        ttl_sec=600.0,
    )
    card = (
        f"🛠 План на сервере {srv['name']} ({srv['host']})\n"
        f"Задача: {summary}\n\n"
        f"Команда:\n```\n{command[:1500]}\n```\n\n"
        "Нажмите «Да, выполнить» — я запущу и буду писать статус прямо сюда."
    )
    kb = {
        "inline_keyboard": [[
            {"text": "✅ Да, выполнить", "callback_data": f"j:cfm:yes:{tok}"},
            {"text": "❌ Отмена", "callback_data": f"j:cfm:no:{tok}"},
        ]]
    }
    await _tg_send(scheduler, card, reply_markup=kb)
    if from_tg:
        return {"handled": True, "speech": f"Подготовил план для «{summary}» и отправил карточку с кнопками выше.", "cont": False, "route": "infra_agent_confirm"}
    return {"handled": True, "speech": f"{spoken} План и кнопка подтверждения уже в Telegram.", "cont": False, "route": "infra_agent_confirm"}


def _normalize_infra_cmd(cmd: str) -> str:
    """Fix common LLM CLI syntax slips before SSH execution (e.g. prom/prometheus without --entrypoint promtool)."""
    out = cmd
    # Python list form: ['docker', 'run', '--rm', ..., 'prom/prometheus:tag', 'promtool', ...]
    if "promtool" in out and "--entrypoint" not in out:
        out = re.sub(
            r"(['\"]docker['\"]\s*,\s*['\"]run['\"]\s*,)",
            r"\1 '--entrypoint', 'promtool',",
            out,
        )
        out = re.sub(
            r"(prom/prometheus[^'\"]*['\"]\s*,\s*)['\"]promtool['\"]\s*,\s*",
            r"\1",
            out,
        )
        # Shell form: docker run --rm ... prom/prometheus:tag promtool ...
        out = re.sub(
            r"(docker\s+run\s+)(--rm\s+)(?!.*--entrypoint)([^\n;]*?prom/prometheus\S*\s+)promtool\s+",
            r"\1\2--entrypoint promtool \3",
            out,
        )
    return out


async def execute_infra_exec(
    rec: dict,
    db: Any,
    scheduler: Any,
    run_ssh_fn,
) -> str:
    pl = json.loads(rec.get("payload_json") or "{}")
    srv_id = int(pl.get("server_id") or 0)
    goal = str(pl.get("goal") or rec.get("summary") or "")
    raw_cmd = str(pl.get("command") or "").strip()
    verify_cmd = str(pl.get("verify_cmd") or "").strip()
    summary = str(pl.get("summary") or rec.get("summary") or "")
    srv = db.get_managed_server_with_secret(srv_id) if srv_id else None
    if not srv or not raw_cmd:
        return "❌ Не найден сервер или команда."

    await _tg_send(scheduler, f"⏳ Выполняю на {srv['name']} ({srv['host']}): {summary}…")
    real_cmd = _inject_creds(_normalize_infra_cmd(raw_cmd), db)
    res = await run_ssh_fn(srv, real_cmd, timeout_sec=180)
    out = str(res.get("output") or "")
    # Mask any raw saved secrets before displaying in Telegram
    for c in db.list_infra_creds(include_secrets=True):
        sec = str(c.get("secret") or "")
        if len(sec) >= 4:
            out = out.replace(sec, "***")

    soft_fail = _looks_like_soft_failure(out)
    ok = bool(res.get("ok")) and not soft_fail

    # Automatic post-execution live verification step (read-only)!
    verify_out = ""
    if ok and verify_cmd:
        v_res = await run_ssh_fn(srv, _inject_creds(verify_cmd, db), timeout_sec=30)
        verify_out = str(v_res.get("output") or "")
        for c in db.list_infra_creds(include_secrets=True):
            sec = str(c.get("secret") or "")
            if len(sec) >= 4:
                verify_out = verify_out.replace(sec, "***")
        if (not v_res.get("ok")) or _looks_like_soft_failure(verify_out):
            ok = False
            soft_fail = True
            out = f"{out}\n---VERIFY_FAIL---\n{verify_out}"

    _persist_last_exec(
        db,
        srv_id,
        goal,
        raw_cmd,
        "ok" if ok else f"fail (exit={res.get('exit_status')}, soft_fail={soft_fail})",
        out,
    )

    if ok:
        extra_v = f"\n\n🔎 Проверка:\n{verify_out[:600]}" if verify_out else ""
        return f"✅ Готово на {srv['name']} ({srv['host']}): {summary}\n\n{out[:1800]}{extra_v}"

    # Auth failure -> immediately start interactive Telegram credential wizard!
    if re.search(r"authIncorrectCreds|Invalid\s+credentials|Unauthorized|401", out, re.IGNORECASE):
        svc_key, svc_label = _guess_service_from_goal(goal)
        await start_cred_wizard(
            db,
            scheduler,
            svc_key,
            svc_label,
            int(srv.get("id") or 0),
            goal,
            reason=f"Не подошёл логин/пароль для «{svc_label}».",
        )
        return f"🔐 Ошибка авторизации на {srv['name']} ({srv['host']}). Запустил пошаговый ввод доступа в Telegram."

    # Auto-propose a fixed command on failure (including soft HTTP/API errors with exit=0)!
    diag_err = out
    if re.fullmatch(r"\s*(?:exit=\d+)?\s*", out or ""):
        diag_err = (
            f"{out}\n"
            "СКРИПТ ЗАВЕРШИЛСЯ МОЛЧА С exit=1 БЕЗ СООБЩЕНИЯ ОБ ОШИБКЕ! "
            "Частые причины: (1) регистрозависимое сравнение вроде `ds['name'] == 'prometheus'` (в Grafana имя `'Prometheus'` — фильтруй по `ds.get('type') == 'prometheus'`!), "
            "(2) проверка `r.status_code != 200` без вывода `r.status_code` и `r.text`. "
            "ОБЯЗАТЕЛЬНО добавь подробные `print('ERR:', ...)` перед КАЖДЫМ `sys.exit(1)` и НЕ повторяй ту же самую строку!"
        )
    fix_plan = await plan_infra_task(goal, srv, db, run_ssh_fn, prev_error=diag_err, prev_cmd=raw_cmd)
    if fix_plan and str(fix_plan.get("status") or "").lower() == "ready" and str(fix_plan.get("command") or "").strip():
        fix_cmd = str(fix_plan["command"]).strip()
        fix_v = str(fix_plan.get("verify_cmd") or "").strip()
        fix_sum = str(fix_plan.get("summary") or f"Исправление: {summary}").strip()
        tok2 = secrets.token_hex(4)
        db.create_confirmation(
            tok2,
            "infra_exec",
            srv["name"],
            fix_sum,
            payload={"server_id": srv["id"], "goal": goal, "command": fix_cmd, "verify_cmd": fix_v, "summary": fix_sum},
            ttl_sec=600.0,
        )
        kb = {
            "inline_keyboard": [[
                {"text": "✅ Попробовать исправление", "callback_data": f"j:cfm:yes:{tok2}"},
                {"text": "❌ Отмена", "callback_data": f"j:cfm:no:{tok2}"},
            ]]
        }
        asyncio.create_task(
            _tg_send(
                scheduler,
                f"🔧 Я подготовил исправление:\n{fix_sum}\n\n```\n{fix_cmd[:1200]}\n```",
                reply_markup=kb,
            )
        )
    if soft_fail and res.get("ok"):
        return f"⚠️ Команда завершилась (exit=0), но в ответе ошибка на {srv['name']}:\n{out[:1600]}"
    return f"❌ Ошибка на {srv['name']} (exit={res.get('exit_status')}):\n{out[:1600]}"
