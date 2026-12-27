"""Unified DeepSeek tool-calling DevOps agent for Jarvis.

Replaces fragile regex-per-question patching with a real multi-step tool loop:
- Read-only tools execute immediately without Telegram confirmations:
  list_servers, list_saved_creds, ha_states, prometheus_query,
  grafana_api_get, ssh_read, send_telegram.
- Mutating actions ALWAYS go through propose_ssh_action -> Telegram Yes/Cancel buttons.
- Hard safety guards block destructive operations on 192.168.1.196 (ha_prod)
  and unrequested restarts of core Jarvis containers (jarvis-brain, f5-tts-wyoming, wyoming-*).
- Secrets from infra_creds are injected only locally in code and scrubbed from all tool outputs.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import secrets
import urllib.parse
from typing import Any

import aiohttp

_LOGGER = logging.getLogger("jarvis_brain.devops_agent")

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_URL = os.environ.get("DEEPSEEK_URL", "https://api.deepseek.com/v1/chat/completions").strip()
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat"

PROM_BASE = os.environ.get("PROMETHEUS_URL", "http://192.168.1.141:9090").rstrip("/")
GRAFANA_BASE = os.environ.get("GRAFANA_URL", "http://192.168.1.141:3001").rstrip("/")

# Quick non-DevOps exclusion so smart home / media / lifestyle never hit DeepSeek unnecessarily.
_NON_DEVOPS_RE = re.compile(
    r"\b(?:свет|ламп\w*|штор\w*|подсветк\w*|wled|влед|телевизор|тв|музык\w*|трек\w*|радио|песн\w*|"
    r"будильник\w*|таймер\w*|напомн\w*|погод\w*|список\s+покупок|куп[иь]|расход\w*|трат\w*|"
    r"анекдот\w*|сказк\w*|рецепт\w*|переведи|сколько\s+(?:сейчас\s+)?врем\w*|который\s+час|"
    r"какое\s+сегодня\s+число|курс\s+(?:доллар|евро|юан)|поговорим|доброе\s+утро|спокойной\s+ночи|"
    r"улучшить\s+памят\w*|тренировать\s+памят\w*|памят\w*\s+человек\w*|памят\w*\s+телефон\w*|"
    r"очисти\s+(?:всю\s+)?памят\w*|удали\s+(?:всю\s+)?памят\w*|сотри\s+(?:всю\s+)?памят\w*|забудь\s+вс[её]|"
    r"запиши\s+в\s+заметк\w*|приехал\w*\s+\d|заказал\w*\s+\d|купил\w*\s+|кондиционер\w*|т[её]плый\s+пол|"
    r"холодильник\w*|морозилк\w*|духовк\w*|кипени\w*|плавлени\w*|тел[ае]\b|на\s+улице|в\s+москв\w*|в\s+комнат\w*|в\s+спальн\w*|в\s+ванн\w*|"
    r"esp32|esphome|ld2410|scd41|inmp441|max98357|ws2812|gc9a01|ft6336|экран\w*|диспле\w*|микрофон\w*|динамик\w*|"
    r"норма\s+(?:влажност|температур|co2|сахар|давлени|шум|витамин)|что\s+такое\s+ppm|ddr5|sd\s+карт\w*|в\s+браузер\w*|браузер\w*|хром\w*|windows|макбук|ноутбук|айфон|андроид|на\s+телефоне|чем\s+можно\s+заменить|в\s+двух\s+словах\s+зачем|какая\s+частая\s+ошибка\s+при\s+подключении)\b",
    re.IGNORECASE,
)

_BARE_ACK_RE = re.compile(
    r"^(?:ну\s+)?(?:давай(?:\s+сейчас|\s+сделаем)?|ок|окей|ладно|хорошо|ага|угу|поехали|погнали|впер[её]д|делай|согласен|спасибо|пожалуйста|привет|здравствуй|пока)[!?.]*$",
    re.IGNORECASE,
)

_DEVOPS_KW_RE = re.compile(
    r"\b(?:сервер\w*|хост\w*|нод[аыуе]|узел|узл\w*|проксмокс\w*|proxmox|контейнер\w*|докер\w*|docker|compose|"
    r"образ\w*|images|том[аыу]?|volume\w*|порт\w*|процесс\w*|служб\w*|сервис\w*|systemd|journalctl|"
    r"логи|лог\b|ошибк\w*\s+в\s+лог|ядр[оа]|kernel|верси\w*|аптайм\w*|uptime|"
    r"нагрузк\w*|load|cpu|цп|процессор\w*|памят\w*|ram|озу|своп|swap|диск\w*|раздел\w*|мест[оа]\s+на|inode|"
    r"температур\w*\s+(?:сервер|процессор|цп|cpu|диск|хост)|сеть|сет[иь]|ip|айпи|ping|пинг|маршрут\w*|dns|firewall|iptables|ufw|"
    r"графан\w*|grafana|дашборд\w*|панел\w*|промете\w*|prometheus|promql|метрик\w*|таргет\w*|target\w*|экспорт\w*|exporter|"
    r"кум[аоеу]|аптайм[\s-]?кум\w*|оптайм\w*|uptime[\s-]?kuma|монитор\w*|"
    r"nginx|caddy|traefik|redis|postgres\w*|sqlite|loki|cadvisor|dockge|portainer|dozzle|ntfy|gotify|"
    r"filebrowser|vaultwarden|adminer|openspeedtest|frigate|фригейт|ssh|cron|крон|бэкап\w*|backup|"
    r"веб[\s-]?морд\w*|веб[\s-]?панел\w*|конфиг\w*|yaml|yml|192\.168\.\d+\.\d+|\b1\.\d{2,3}\b)\b",
    re.IGNORECASE,
)

# Strict read-only guard for ssh_read.
_SSH_WRITE_DENY_RE = re.compile(
    r"(?:"
    r"(?:^|[^2])>>?\s*[^&\s]|"          # output redirection (allow 2>/dev/null or 2>&1)
    r"\|\s*tee\b|"
    r"\b(?:rm|rmdir|mv|cp|mkdir|touch|chmod|chown|chgrp|ln|dd|mkfs|fdisk|parted|truncate)\b|"
    r"\bsed\s+(?:-[a-z]*i|--in-place)|"
    r"\bperl\s+-[a-z]*i|"
    r"\b(?:apt|apt-get|dpkg|yum|dnf|apk|pip|pip3|npm|snap)\s+(?:install|remove|purge|upgrade|dist-upgrade|autoremove|uninstall|add|del)|"
    r"\bdocker\s+(?:run|create|start|stop|restart|rm|rmi|kill|pause|unpause|exec|pull|push|build|compose|system\s+prune|volume\s+rm|network\s+rm|update|rename|cp|commit)\b|"
    r"\bsystemctl\s+(?:start|stop|restart|reload|enable|disable|mask|unmask|daemon-reload|kill|reset-failed)\b|"
    r"\bservice\s+\S+\s+(?:start|stop|restart|reload)\b|"
    r"\b(?:reboot|shutdown|poweroff|halt|init\s+[06]|kill|killall|pkill|useradd|userdel|usermod|passwd|chpasswd|crontab\s+-[er])\b|"
    r"\b(?:python|python3|node|perl|ruby|php|bash|sh|zsh|dash)\b|"
    r"\bcurl\b[^|;\n]*(?:-X\s*(?:POST|PUT|PATCH|DELETE)|--data|-d\s|-F\s|-T\s|-o\s|-O\b)|"
    r"\bwget\b[^|;\n]*(?:--post|-O\s+(?!-))|"
    r"\bfind\b[^|;\n]*(?:-delete|-exec\b|-execdir\b|-ok\b)"
    r")",
    re.IGNORECASE,
)

# Extra hard guard on .196 destructive ops and unrequested core Jarvis restarts.
_DESTRUCTIVE_RE = re.compile(
    r"\b(?:rm\s+-|docker\s+(?:rm|rmi|system\s+prune|volume\s+rm|compose\s+down)|apt(?:-get)?\s+(?:remove|purge)|systemctl\s+(?:disable|mask)|drop\s+table|truncate)\b",
    re.IGNORECASE,
)
_CORE_JARVIS_TOUCH_RE = re.compile(
    r"docker\s+(?:start|restart|stop|rm|kill|pause|update)\s+[^\n;|&]*(?:wyoming-|f5-tts-|jarvis-brain)",
    re.IGNORECASE,
)
_CORE_JARVIS_EXPLICIT_RE = re.compile(
    r"\b(?:wyoming|whisper|виспер|gigaam|гигаам|piper|пайпер|f5[\s-]?tts|jarvis[\s-]?brain|джарвис\s+брейн)\b",
    re.IGNORECASE,
)


def is_deepseek_ready() -> bool:
    return bool(DEEPSEEK_API_KEY)


def should_route_to_devops(low_core: str, db: Any = None) -> bool:
    """Fast check: should this utterance be handled by the DeepSeek tool-calling DevOps agent?"""
    if not DEEPSEEK_API_KEY:
        return False
    low = (low_core or "").lower().replace("ё", "е").strip()
    if not low or _BARE_ACK_RE.fullmatch(low):
        return False
    # Never hijack obvious smart-home / media / lifestyle commands without explicit infra words.
    if _NON_DEVOPS_RE.search(low) and not re.search(
        r"\b(сервер\w*|докер\w*|docker|контейнер\w*|графан\w*|grafana|промете\w*|prometheus|uptime|кум[аоеу]|proxmox|ssh)\b",
        low,
    ):
        return False
    if _DEVOPS_KW_RE.search(low):
        return True
    # Dynamic check: mentions any user-added managed server name!
    if db is not None and hasattr(db, "list_managed_servers"):
        try:
            for sm in db.list_managed_servers():
                nm = str(sm.get("name") or "").lower().strip()
                if len(nm) >= 3 and re.sub(r"[_.\-]+", " ", nm) in re.sub(r"[_.\-]+", " ", low):
                    return True
                host = str(sm.get("host") or "").strip()
                if host and host in low:
                    return True
        except Exception:
            pass
    return False


def _scrub_secrets(text: str, db: Any) -> str:
    out = str(text or "")
    if db is None:
        return out
    try:
        for c in db.list_infra_creds(include_secrets=True):
            sec = str(c.get("secret") or "")
            if len(sec) >= 4:
                out = out.replace(sec, "***")
    except Exception:
        pass
    return out


def _resolve_server(db: Any, hint: str) -> dict[str, Any] | None:
    srvs = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
    if not srvs:
        return None
    h = (hint or "").strip().lower()
    if not h:
        return next((s for s in srvs if str(s.get("host") or "") == "192.168.1.141"), srvs[0])
    # Exact match by id, host, or name
    for s in srvs:
        if h == str(s.get("id")) or h == str(s.get("host") or "").lower() or h == str(s.get("name") or "").lower():
            return db.get_managed_server_with_secret(int(s["id"]))
    # Substring / octet match
    for s in sorted(srvs, key=lambda x: len(str(x.get("name") or "")), reverse=True):
        host = str(s.get("host") or "").lower()
        name = str(s.get("name") or "").lower()
        last_oct = host.split(".")[-1] if "." in host else host
        if host in h or (len(name) >= 2 and name in h) or (len(last_oct) >= 2 and re.search(rf"(?<!\d){re.escape(last_oct)}(?!\d)", h)):
            return db.get_managed_server_with_secret(int(s["id"]))
    return None


def _is_safe_readonly_cmd(cmd: str) -> tuple[bool, str]:
    c = (cmd or "").strip()
    if not c:
        return False, "Пустая команда"
    if len(c) > 600:
        return False, "Команда слишком длинная для read-only режима"
    # Neutralize benign stderr redirects before checking redirections
    c_chk = re.sub(r"2>/dev/null|2>&1|1>/dev/null", "", c)
    if _SSH_WRITE_DENY_RE.search(c_chk):
        return False, "Команда содержит потенциально изменяющее действие — используй propose_ssh_action."
    return True, ""


_TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_servers",
            "description": "Вернуть список всех подключённых SSH-серверов пользователя (id, name, host, port, username).",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_saved_creds",
            "description": "Узнать, для каких сервисов сохранены логины/пароли/API-ключи (без вывода самих секретов).",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ha_states",
            "description": "Найти живые датчики и сущности Home Assistant по подстроке (например '133', 'temp', 'cpu', 'mem').",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Подстрока для фильтрации entity_id или friendly_name"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "prometheus_query",
            "description": "Выполнить read-only PromQL запрос к Prometheus (http://192.168.1.141:9090). Передай '__targets__' чтобы получить статус всех activeTargets.",
            "parameters": {
                "type": "object",
                "properties": {"expr": {"type": "string", "description": "PromQL выражение или '__targets__'"}},
                "required": ["expr"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grafana_api_get",
            "description": "Выполнить read-only GET к API Grafana (авторизация подставляется автоматически). Примеры path: '/api/datasources', '/api/search?type=dash-db', '/api/dashboards/uid/<uid>'.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Путь, начинающийся с /api/"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ssh_read",
            "description": (
                "Выполнить БЕЗОПАСНУЮ read-only bash-команду по SSH на любом управляемом сервере. "
                "Используй для docker ps/logs/inspect/stats --no-stream/images/system df, df, free, uptime, ps, "
                "ss -tulpn, uname, ls, cat, head, tail, grep, journalctl, systemctl status, curl GET, sensors, pveversion, qm list, pct list. "
                "НЕ используй python/bash -c/sed -i/rm/restart/запись в файлы."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "server": {"type": "string", "description": "Имя, IP или последний октет сервера (например 'HA', '141', 'ha_prod', '196', 'proxmox_prod', '62', 'prod', '133')"},
                    "command": {"type": "string", "description": "Read-only bash-команда"},
                },
                "required": ["server", "command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_ssh_action",
            "description": (
                "Подготовить ИЗМЕНЯЮЩУЮ команду (установка, правка конфига, создание/обновление дашборда, добавление монитора, перезапуск, удаление). "
                "НЕ выполняется сразу — отправляет карточку с кнопками «Да, выполнить» / «Отмена» в Telegram! "
                "В команде можно использовать плейсхолдеры {{SERVICE_USER}} и {{SERVICE_PASS}} из list_saved_creds."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "server": {"type": "string", "description": "Целевой сервер (для Grafana/Prometheus/Uptime Kuma это Docker-хост HA / 192.168.1.141)"},
                    "summary": {"type": "string", "description": "Краткое понятное описание действия по-русски (1 строка)"},
                    "command": {"type": "string", "description": "Полная исполняемая bash-команда"},
                    "verify_cmd": {"type": "string", "description": "Опциональная read-only команда проверки результата (печатает VERIFY_FAIL при сбое)"},
                },
                "required": ["server", "summary", "command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_credentials",
            "description": "Запустить в Telegram пошаговый мастер запроса логина, пароля и API-ключа для сервиса, если доступа не хватает или он неверный (401).",
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {"type": "string", "description": "Имя сервиса (например 'grafana', 'uptime_kuma')"},
                    "server": {"type": "string", "description": "Целевой сервер (по умолчанию HA)"},
                    "reason": {"type": "string", "description": "Короткая причина по-русски"},
                },
                "required": ["service"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_telegram",
            "description": "Отправить текстовое сообщение напрямую пользователю в Telegram (если пользователь явно попросил прислать результат туда).",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": "Чистый читаемый текст сообщения"}},
                "required": ["text"],
            },
        },
    },
]


def _make_system_prompt(from_tg: bool) -> str:
    return (
        "Ты — автономный DevOps-инженер Джарвиса с прямым доступом к серверам пользователя через инструменты.\n"
        "Главное правило: НИКОГДА не галлюцинируй и не выдумывай контейнеры, порты, метрики, версии, ошибки или конфиги! "
        "Всегда сначала вызови read-only инструмент (`list_servers`, `ssh_read`, `prometheus_query`, `grafana_api_get`, `ha_states`), "
        "проверь живые факты и отвечай ТОЛЬКО на основе реальных данных.\n"
        "Правила безопасности и поведения:\n"
        "- НИКОГДА не говори «у меня нет доступа» или «сделай сам» — у тебя есть все нужные инструменты!\n"
        "- На любые read-only вопросы (порты, память, процессы, логи, ядро, образы, дашборды, метрики, статус, ошибки) отвечай СРАЗУ после вызова read-only инструментов — НЕ вызывай `propose_ssh_action` и НЕ проси подтверждений!\n"
        "- Для ЛЮБЫХ изменений (правка файлов, установка, удаление, рестарт, настройка Grafana/Prometheus/Uptime Kuma) сначала при необходимости проверь текущее состояние read-only, затем вызови `propose_ssh_action`.\n"
        "- ЗАПРЕЩЕНО предлагать удаление чего-либо на `192.168.1.196` (`ha_prod`)!\n"
        "- ЗАПРЕЩЕНО перезапускать/останавливать `jarvis-brain`, `f5-tts-wyoming`, `wyoming-*`, если пользователь явно не попросил про них.\n"
        "- Для Prometheus и `node_exporter`: НИКОГДА не добавляй `params: collect[]: [smartstats]` — такого коллектора нет (валит HTTP 400). Метрики температуры `node_hwmon_temp_celsius` (`coretemp`, `nvme`) собираются по умолчанию! YAML правь только через Python (`yaml.safe_load`/`yaml.safe_dump`), НЕ через `sed`.\n"
        "- Для валидации `prometheus.yml` используй `docker run --rm --entrypoint promtool -v /root/docker/prometheus:/etc/prometheus:ro prom/prometheus:v2.53.1 check config /etc/prometheus/prometheus.yml`.\n"
        "- Для Grafana: datasource ищи по `ds['type'] == 'prometheus'` (имя бывает `'Prometheus'` с большой P!). При создании/исправлении дашборда 1860 скачивай `https://grafana.com/api/dashboards/1860/revisions/latest/download` (это уже объект дашборда, не `['dashboard']`), удаляй `__inputs`/`__requires`/`id`, ставь реальный `uid` и проверяй `len(panels) > 0`.\n"
        "- Для Uptime Kuma v2 (Socket.IO, нет REST `/api/login`): используй `/tmp/kuma-env/bin/python3` с `UptimeKumaApi`, при добавлении монитора `data = api._build_monitor_data(...); data['conditions'] = '[]'; api._call('add', data)`.\n"
        "- Используй плейсхолдеры `{{GRAFANA_USER}}`, `{{GRAFANA_PASS}}`, `{{UPTIME_KUMA_USER}}`, `{{UPTIME_KUMA_PASS}}` вместо паролей. Никогда не выводи пароли в ответе.\n"
        + (
            "Формат ответа (Telegram): отвечай кратко, структурированно и красиво — с нормальными цифрами, списками и эмодзи по делу, без markdown-мусора и без лишней воды.\n"
            if from_tg
            else "Формат ответа (Голос): отвечай коротко и естественно по-русски (1–3 предложения). Если данных много — отправь красивую карточку через `send_telegram` и скажи голосом самое главное.\n"
        )
    )


async def run_devops_agent(
    goal: str,
    db: Any,
    scheduler: Any,
    run_ssh_fn,
    from_tg: bool = False,
    max_steps: int = 8,
) -> dict[str, Any] | None:
    """Run multi-step DeepSeek tool-calling DevOps agent.
    Returns dict compatible with handle_fast_local_intent ({handled, speech, tg_text, cont, route})
    or None if DeepSeek is unavailable / failed."""
    if not DEEPSEEK_API_KEY:
        return None

    from .infra_agent import _normalize_infra_cmd, _tg_send, start_cred_wizard

    # Build concise recent context so follow-ups ("а там?", "покажи подробнее") work naturally
    ctx_lines: list[str] = []
    try:
        for tr in db.get_recent_turns(max_age_sec=900.0, limit=6):
            role_lbl = "Пользователь" if tr.get("role") == "user" else "Джарвис"
            ctx_lines.append(f"{role_lbl}: {str(tr.get('text') or '')[:220]}")
    except Exception:
        pass
    user_content = (
        ("Недавний контекст:\n" + "\n".join(ctx_lines) + "\n\n") if ctx_lines else ""
    ) + f"Текущий запрос пользователя: {goal}"

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _make_system_prompt(from_tg=from_tg)},
        {"role": "user", "content": user_content},
    ]

    proposed_action: dict[str, Any] | None = None
    wizard_started: str | None = None
    sent_tg_text = ""

    async def _exec_tool(name: str, args: dict[str, Any]) -> str:
        nonlocal proposed_action, wizard_started, sent_tg_text
        try:
            if name == "list_servers":
                srvs = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
                return json.dumps(srvs, ensure_ascii=False)

            if name == "list_saved_creds":
                creds = db.list_infra_creds(include_secrets=False) if hasattr(db, "list_infra_creds") else []
                out_c = []
                for c in creds:
                    svc = str(c["service"])
                    ph = re.sub(r"[^A-Z0-9]+", "_", svc.upper()).strip("_")
                    out_c.append({
                        "service": svc,
                        "username": c.get("username"),
                        "placeholders": [f"{{{{{ph}_USER}}}}", f"{{{{{ph}_PASS}}}}"],
                    })
                return json.dumps(out_c, ensure_ascii=False)

            if name == "ha_states":
                q = str(args.get("query") or "").lower().strip()
                ha_url = os.environ.get("HA_URL", "").rstrip("/")
                ha_tok = os.environ.get("HA_TOKEN", "")
                if not ha_url or not ha_tok:
                    return "HA_URL/HA_TOKEN не настроены"
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as sess:
                    async with sess.get(f"{ha_url}/api/states", headers={"Authorization": f"Bearer {ha_tok}"}) as resp:
                        if resp.status != 200:
                            return f"HA HTTP {resp.status}"
                        states = await resp.json()
                hits = []
                for s in states:
                    eid = str(s.get("entity_id") or "")
                    fn = str((s.get("attributes") or {}).get("friendly_name") or "")
                    if not q or q in eid.lower() or q in fn.lower():
                        hits.append({
                            "entity_id": eid,
                            "state": s.get("state"),
                            "unit": (s.get("attributes") or {}).get("unit_of_measurement", ""),
                            "name": fn,
                        })
                return json.dumps(hits[:35], ensure_ascii=False)

            if name == "prometheus_query":
                expr = str(args.get("expr") or "").strip()
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as sess:
                    if expr == "__targets__":
                        async with sess.get(f"{PROM_BASE}/api/v1/targets") as resp:
                            if resp.status != 200:
                                return f"Prometheus HTTP {resp.status}"
                            js = await resp.json()
                        ts = [
                            {
                                "job": (t.get("labels") or {}).get("job"),
                                "url": t.get("scrapeUrl"),
                                "health": t.get("health"),
                                "lastError": str(t.get("lastError") or "")[:160],
                            }
                            for t in (js.get("data") or {}).get("activeTargets") or []
                        ]
                        return json.dumps(ts, ensure_ascii=False)
                    url = f"{PROM_BASE}/api/v1/query?query=" + urllib.parse.quote(expr)
                    async with sess.get(url) as resp:
                        txt = await resp.text()
                        if resp.status != 200:
                            return f"Prometheus HTTP {resp.status}: {txt[:300]}"
                        return txt[:3000]

            if name == "grafana_api_get":
                path = str(args.get("path") or "").strip()
                if not path.startswith("/api/"):
                    return "Ошибка: path должен начинаться с /api/"
                creds = db.list_infra_creds(include_secrets=True) if hasattr(db, "list_infra_creds") else []
                gc = next((c for c in creds if str(c["service"]).lower() == "grafana"), None)
                if not gc:
                    return "NO_CREDS: нет сохранённого доступа для grafana (используй request_credentials)"
                auth_b64 = base64.b64encode(f"{gc['username']}:{gc['secret']}".encode()).decode()
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as sess:
                    async with sess.get(f"{GRAFANA_BASE}{path}", headers={"Authorization": f"Basic {auth_b64}"}) as resp:
                        txt = await resp.text()
                        if resp.status in (401, 403):
                            return f"HTTP_{resp.status}_UNAUTHORIZED: пароль grafana не подходит (используй request_credentials)"
                        if resp.status != 200:
                            return f"Grafana HTTP {resp.status}: {txt[:400]}"
                        # Compact dashboards search/payload so we don't blow token budget
                        if path.startswith("/api/dashboards/uid/"):
                            try:
                                js = json.loads(txt)
                                d = js.get("dashboard") or {}
                                compact = {
                                    "uid": d.get("uid"),
                                    "title": d.get("title"),
                                    "panels_count": len(d.get("panels") or []),
                                    "templating": [
                                        {
                                            "name": v.get("name"),
                                            "current": (v.get("current") or {}).get("value"),
                                            "query": str(v.get("query"))[:90],
                                        }
                                        for v in (d.get("templating") or {}).get("list") or []
                                    ],
                                }
                                return json.dumps(compact, ensure_ascii=False)
                            except Exception:
                                pass
                        return txt[:3000]

            if name == "ssh_read":
                srv_hint = str(args.get("server") or "")
                cmd = str(args.get("command") or "").strip()
                ok_ro, why = _is_safe_readonly_cmd(cmd)
                if not ok_ro:
                    return f"BLOCKED_READONLY: {why}"
                srv = _resolve_server(db, srv_hint)
                if not srv:
                    srvs = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
                    avail = ", ".join(f"{s['name']} ({s['host']})" for s in srvs)
                    return f"Сервер '{srv_hint}' не найден. Доступные: {avail}"
                res = await run_ssh_fn(srv, cmd, timeout_sec=15)
                out = _scrub_secrets(str(res.get("output") or ""), db)
                status = "OK" if res.get("ok") else f"EXIT={res.get('exit_status')}"
                return f"[{srv['name']} {srv['host']} | {status}]\n{out[:3200]}"

            if name == "propose_ssh_action":
                srv_hint = str(args.get("server") or "")
                summary = str(args.get("summary") or goal[:80]).strip()
                cmd = _normalize_infra_cmd(str(args.get("command") or "").strip())
                verify_cmd = str(args.get("verify_cmd") or "").strip()
                srv = _resolve_server(db, srv_hint)
                if not srv:
                    return f"Сервер '{srv_hint}' не найден."
                # Hard safety locks!
                if str(srv.get("host") or "") == "192.168.1.196" and _DESTRUCTIVE_RE.search(cmd):
                    return "BLOCKED_POLICY: удаление на сервере 192.168.1.196 (ha_prod) строго запрещено!"
                if _CORE_JARVIS_TOUCH_RE.search(cmd) and not _CORE_JARVIS_EXPLICIT_RE.search(goal):
                    return "BLOCKED_POLICY: запрещено трогать core-контейнеры Джарвиса (jarvis-brain, f5-tts-wyoming, wyoming-*) без явной просьбы."
                tok = secrets.token_hex(4)
                db.create_confirmation(
                    tok,
                    "infra_exec",
                    srv["name"],
                    summary,
                    payload={"server_id": srv["id"], "goal": goal, "command": cmd, "verify_cmd": verify_cmd, "summary": summary},
                    ttl_sec=600.0,
                )
                card = (
                    f"🛠 План на сервере {srv['name']} ({srv['host']})\n"
                    f"Задача: {summary}\n\n"
                    f"Команда:\n```\n{cmd[:1500]}\n```\n\n"
                    "Нажмите «Да, выполнить» — я запущу и напишу результат сюда."
                )
                kb = {
                    "inline_keyboard": [[
                        {"text": "✅ Да, выполнить", "callback_data": f"j:cfm:yes:{tok}"},
                        {"text": "❌ Отмена", "callback_data": f"j:cfm:no:{tok}"},
                    ]]
                }
                await _tg_send(scheduler, card, reply_markup=kb)
                proposed_action = {"token": tok, "server": srv["name"], "summary": summary}
                return f"CONFIRMATION_SENT token={tok} server={srv['name']} ({srv['host']})"

            if name == "request_credentials":
                svc = str(args.get("service") or "service").strip().lower()
                srv_hint = str(args.get("server") or "HA")
                reason = str(args.get("reason") or "").strip()
                srv = _resolve_server(db, srv_hint)
                await start_cred_wizard(db, scheduler, svc, svc, int((srv or {}).get("id") or 0), goal, reason=reason)
                wizard_started = svc
                return f"CRED_WIZARD_STARTED for {svc}"

            if name == "send_telegram":
                txt = _scrub_secrets(str(args.get("text") or "").strip(), db)
                if not txt:
                    return "Пустой текст"
                if from_tg:
                    sent_tg_text = txt
                    return "Будет показано прямо в ответе Telegram"
                ok_tg = await _tg_send(scheduler, txt)
                sent_tg_text = txt
                return "OK" if ok_tg else "Ошибка отправки в Telegram"

            return f"Неизвестный инструмент: {name}"
        except Exception as e:
            _LOGGER.warning("devops_agent tool %s failed: %s", name, e)
            return f"TOOL_ERROR: {type(e).__name__}: {e}"

    final_text = ""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as sess:
            for step in range(max_steps):
                payload: dict[str, Any] = {
                    "model": DEEPSEEK_MODEL,
                    "messages": messages,
                    "tools": _TOOLS_SPEC,
                    "tool_choice": "auto",
                    "temperature": 0.15,
                    "max_tokens": 1600,
                }
                async with sess.post(
                    DEEPSEEK_URL,
                    json=payload,
                    headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"},
                ) as resp:
                    if resp.status != 200:
                        body = (await resp.text())[:240]
                        _LOGGER.warning("devops_agent DeepSeek HTTP %s: %s", resp.status, body)
                        return None
                    data = await resp.json()

                msg = ((data.get("choices") or [{}])[0]).get("message") or {}
                tool_calls = msg.get("tool_calls") or []
                content = str(msg.get("content") or "").strip()

                if not tool_calls:
                    final_text = content
                    break

                messages.append({
                    "role": "assistant",
                    "content": msg.get("content"),
                    "tool_calls": tool_calls,
                })

                stop_after_confirm = False
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    t_name = str(fn.get("name") or "")
                    try:
                        t_args = json.loads(fn.get("arguments") or "{}")
                        if not isinstance(t_args, dict):
                            t_args = {}
                    except Exception:
                        t_args = {}
                    _LOGGER.info("devops_agent step=%d tool=%s args=%s", step + 1, t_name, str(t_args)[:180])
                    t_out = await _exec_tool(t_name, t_args)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", ""),
                        "content": str(t_out)[:3600],
                    })
                    if t_name in ("propose_ssh_action", "request_credentials") and (proposed_action or wizard_started):
                        stop_after_confirm = True
                if stop_after_confirm and proposed_action:
                    final_text = (
                        f"Подготовил план для «{proposed_action['summary']}» на {proposed_action['server']} — карточка с кнопками в Telegram."
                        if not from_tg
                        else f"Подготовил план для «{proposed_action['summary']}» ({proposed_action['server']}) — кнопки подтверждения выше."
                    )
                    break
                if stop_after_confirm and wizard_started:
                    final_text = f"Для «{wizard_started}» нужен доступ — уже запустил пошаговый запрос логина в Telegram."
                    break
            # If the agent hit max_steps gathering facts, force one final synthesis call without tools.
            if not final_text and not proposed_action and not wizard_started:
                messages.append({
                    "role": "user",
                    "content": "Подведи краткий, точный и честный итог строго на основе уже полученных данных инструментов. Ничего не выдумывай.",
                })
                async with sess.post(
                    DEEPSEEK_URL,
                    json={"model": DEEPSEEK_MODEL, "messages": messages, "temperature": 0.15, "max_tokens": 1200},
                    headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"},
                ) as resp_f:
                    if resp_f.status == 200:
                        df = await resp_f.json()
                        final_text = str((((df.get("choices") or [{}])[0]).get("message") or {}).get("content") or "").strip()
    except Exception as e:
        _LOGGER.warning("devops_agent error: %s", e)
        return None

    clean_out = _scrub_secrets((final_text or sent_tg_text).strip(), db)
    if not clean_out:
        return None

    route = "devops_agent_confirm" if proposed_action else ("devops_agent_cred" if wizard_started else "devops_agent")
    res: dict[str, Any] = {
        "handled": True,
        "speech": clean_out,
        "cont": False,
        "route": route,
    }
    res["tg_text"] = sent_tg_text if (from_tg and sent_tg_text) else clean_out
    return res
