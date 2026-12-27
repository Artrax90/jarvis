"""Unified assistant extensions: instant local intents, shopping, expenses, knowledge RAG,
universal background watchers, DevOps confirmations via Telegram, and home digest."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import time
from typing import Any, Callable, Coroutine

import aiohttp

_LOGGER = logging.getLogger("jarvis_brain.assistant_ext")

_WEEKDAYS_RU = (
    "понедельник",
    "вторник",
    "среда",
    "четверг",
    "пятница",
    "суббота",
    "воскресенье",
)
_MONTHS_GEN_RU = (
    "",
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)

_CBR_CACHE: dict[str, Any] = {"ts": 0.0, "rates": {}}
KNOWLEDGE_DIR = Path(os.environ.get("KNOWLEDGE_DIR", "/data/knowledge"))

_SAFE_RESTART_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,63}$")


def _plural(n: int, forms: tuple[str, str, str]) -> str:
    n_abs = abs(int(n)) % 100
    n1 = n_abs % 10
    if 10 < n_abs < 20:
        return forms[2]
    if 1 < n1 < 5:
        return forms[1]
    if n1 == 1:
        return forms[0]
    return forms[2]


def _guess_expense_category(text: str) -> str:
    low = (text or "").lower()
    mapping = [
        ("еда", ("кофе", "обед", "ужин", "завтрак", "еда", "продукт", "молок", "хлеб", "пицц", "суши", "бургер", "ресторан", "кафе", "магазин", "пятерочк", "вкусвилл", "перекрест")),
        ("транспорт", ("такси", "uber", "яндекс го", "метро", "автобус", "бензин", "азс", "парковк", "билет", "поезд")),
        ("дом", ("свет", "вода", "жкх", "коммунал", "интернет", "аренда", "квартплат", "порошок", "бытов")),
        ("техника", ("кабель", "esp", "датчик", "роутер", "диск", "флешк", "зарядк", "наушник", "мышь", "клавиатур", "желез")),
        ("здоровье", ("аптек", "лекарств", "таблетк", "врач", "клиник", "анализ", "витамин")),
        ("развлечения", ("кино", "игр", "подписк", "spotify", "youtube", "концерт", "бар")),
    ]
    for cat, kws in mapping:
        if any(kw in low for kw in kws):
            return cat
    return "общее"


async def fetch_cbr_rates(force: bool = False) -> dict[str, float]:
    now = time.time()
    if not force and _CBR_CACHE["rates"] and (now - float(_CBR_CACHE["ts"])) < 3600.0:
        return dict(_CBR_CACHE["rates"])
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
            async with session.get("https://www.cbr-xml-daily.ru/daily_json.js") as resp:
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    val = data.get("Valute") or {}
                    rates = {
                        "USD": float((val.get("USD") or {}).get("Value") or 0.0),
                        "EUR": float((val.get("EUR") or {}).get("Value") or 0.0),
                        "CNY": float((val.get("CNY") or {}).get("Value") or 0.0),
                    }
                    rates = {k: round(v, 2) for k, v in rates.items() if v > 0}
                    if rates:
                        _CBR_CACHE["ts"] = now
                        _CBR_CACHE["rates"] = rates
                        return dict(rates)
    except Exception as e:
        _LOGGER.debug("CBR rates fetch failed: %s", e)
    return dict(_CBR_CACHE["rates"])


def sync_knowledge_dir(db: Any) -> int:
    """Index .md and .txt files placed under /data/knowledge into SQLite knowledge_docs."""
    if not KNOWLEDGE_DIR.is_dir():
        return 0
    count = 0
    for p in sorted(KNOWLEDGE_DIR.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".md", ".txt"):
            continue
        if p.stat().st_size > 512 * 1024:
            continue
        try:
            content = p.read_text(encoding="utf-8", errors="ignore").strip()
            if not content:
                continue
            rel = p.relative_to(KNOWLEDGE_DIR).as_posix()
            db.upsert_knowledge_doc(
                title=p.stem,
                content=content,
                source=f"file:{rel}",
                tags=p.parent.name if p.parent != KNOWLEDGE_DIR else "",
            )
            count += 1
        except Exception as e:
            _LOGGER.warning("Knowledge index error %s: %s", p, e)
    return count


async def _docker_api(method: str, path: str) -> tuple[int, Any]:
    sock = "/var/run/docker.sock"
    if not os.path.exists(sock):
        return 0, {"error": "docker.sock не смонтирован в jarvis-brain"}
    try:
        conn = aiohttp.UnixConnector(path=sock)
        async with aiohttp.ClientSession(connector=conn, timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.request(method, f"http://localhost{path}") as resp:
                if resp.content_type == "application/json":
                    return resp.status, await resp.json()
                return resp.status, await resp.text()
    except Exception as e:
        return 0, {"error": str(e)}


async def get_local_docker_summary() -> dict[str, Any]:
    code, data = await _docker_api("GET", "/containers/json?all=1")
    if code == 200 and isinstance(data, list):
        running = []
        stopped = []
        for c in data:
            names = [n.lstrip("/") for n in (c.get("Names") or [])]
            nm = names[0] if names else (c.get("Id") or "")[:12]
            state = (c.get("State") or "").lower()
            status = str(c.get("Status") or "")
            item = {"name": nm, "state": state, "status": status}
            if state == "running":
                running.append(item)
            else:
                stopped.append(item)
        return {"ok": True, "source": "docker.sock", "running": running, "stopped": stopped}
    return {"ok": False, "error": str((data or {}).get("error") if isinstance(data, dict) else data)}


async def restart_local_container(name: str) -> dict[str, Any]:
    if not _SAFE_RESTART_RE.match(name or ""):
        return {"ok": False, "message": f"Недопустимое имя контейнера: {name}"}
    code, data = await _docker_api("POST", f"/containers/{name}/restart?t=10")
    if code in (200, 204):
        return {"ok": True, "message": f"Контейнер {name} перезапущен."}
    return {"ok": False, "message": f"Не удалось перезапустить {name} (код {code}): {data}"}


async def send_tg_confirmation(
    scheduler: Any,
    token: str,
    text: str,
) -> bool:
    tg_tok, tg_cid = scheduler.get_telegram_credentials()
    if not tg_tok or not tg_cid:
        return False
    url = f"https://api.telegram.org/bot{tg_tok}/sendMessage"
    payload = {
        "chat_id": tg_cid,
        "text": text,
        "reply_markup": {
            "inline_keyboard": [[
                {"text": "✅ Да, выполнить", "callback_data": f"j:cfm:yes:{token}"},
                {"text": "❌ Отмена", "callback_data": f"j:cfm:no:{token}"},
            ]]
        },
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.post(url, json=payload) as resp:
                return resp.status < 300
    except Exception as e:
        _LOGGER.warning("send_tg_confirmation err: %s", e)
        return False


async def run_ssh_command(srv: dict, command: str, timeout_sec: int = 120) -> dict[str, Any]:
    """Execute an approved shell command on a saved managed_server via SSH (password or key)."""
    import asyncssh

    # Prevent asyncssh INFO logs from printing injected passwords / Basic auth headers into docker logs
    logging.getLogger("asyncssh").setLevel(logging.WARNING)

    kwargs: dict[str, Any] = {
        "host": str(srv["host"]),
        "port": int(srv.get("port") or 22),
        "username": str(srv.get("username") or "root"),
        "known_hosts": None,
        "connect_timeout": 12,
    }
    secret = str(srv.get("secret") or "")
    if str(srv.get("auth_type") or "password") == "key" and secret:
        kwargs["client_keys"] = [asyncssh.import_private_key(secret)]
    elif secret:
        kwargs["password"] = secret
    try:
        async with asyncssh.connect(**kwargs) as conn:
            res = await conn.run(command, check=False, timeout=timeout_sec)
            out = (res.stdout or "").strip()
            err = (res.stderr or "").strip()
            ok = res.exit_status == 0
            tail = (out or err or f"exit={res.exit_status}")[-1200:]
            return {"ok": ok, "exit_status": res.exit_status, "output": tail}
    except Exception as e:
        return {"ok": False, "exit_status": -1, "output": str(e)}


def _pick_managed_server(db: Any, text_low: str) -> dict | None:
    from .ru_nlp import replace_ru_numbers

    servers = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
    if not servers:
        return None
    # Strip negated server phrases ("не на проде, а на 141" -> "а на 141")
    norm = replace_ru_numbers((text_low or "").lower().replace("ё", "е"))
    norm = re.sub(r"\b(?:сто|100)\s+(\d{1,2})\b", lambda m: str(100 + int(m.group(1))), norm)
    m_neg = re.search(r"\bне\s+на\s+[^,;]+[,;]?\s*а\s+(.+)$", norm)
    if m_neg:
        norm = m_neg.group(1).strip()
    norm = re.sub(r"\b(?:точка|тчк)\b", ".", norm)
    norm = re.sub(r"\.\s+", ".", norm)
    # Strip target IPs/hosts that are the object being monitored/scraped rather than the execution server
    # e.g. "в графане для нашего сервера 133", "в куме для .133", "настрой prometheus на сервере 141 чтобы собирал с 192.168.1.133:9100"
    is_control_plane_task = bool(
        re.search(r"\b(?:графа\w*|grafana|дашборд\w*|аптайм\w*|оптайм\w*|кум\w*|uptime[\s-]?kuma|prometheus|промете\w*|метрик\w*)\b", norm)
    )
    if is_control_plane_task:
        norm = re.sub(
            r"\b(?:для|про|по|с|со|от|из)\s+(?:[а-яa-z0-9_-]+\s+){0,3}?(?:сервер\w*\s+|хост\w*\s+)?(?:\d+\.\d+\.\d+\.\d+(?::\d+)?|\.?\d{2,3}(?::\d+)?)\b",
            " ",
            norm,
        )

    chosen = None
    # Pass 1: explicit execution location ("на сервере 141", "на наш проксмокс 133", "на 141", "на проде", "на ha")
    for s in servers:
        nm = str(s.get("name") or "").lower()
        hst = str(s.get("host") or "").lower()
        last_oct = hst.split(".")[-1] if "." in hst else ""
        if nm and re.search(rf"\bна\s+(?:[а-яa-z0-9_-]+\s+){{0,3}}?{re.escape(nm)}\b", norm):
            chosen = s
            break
        if hst and re.search(rf"\bна\s+(?:[а-яa-z0-9_-]+\s+){{0,3}}?{re.escape(hst)}\b", norm):
            chosen = s
            break
        if last_oct and re.search(rf"\bна\s+(?:[а-яa-z0-9_-]+\s+){{0,3}}?\.?{re.escape(last_oct)}\b", norm):
            chosen = s
            break
    # Pass 1b: if task is inside Grafana/Uptime Kuma/Prometheus ("в графане", "из графаны", "в куме")
    # and user did NOT explicitly say "на сервере X", always route to the Docker/homelab host (HA .141)!
    if chosen is None and is_control_plane_task:
        for s in servers:
            nm = str(s.get("name") or "").lower()
            if any(k in nm for k in ("ha", "docker", "homelab", "home", "test", "lab")):
                chosen = s
                break
    # Pass 2: general mention of server name / IP / last octet
    if chosen is None:
        for s in servers:
            nm = str(s.get("name") or "").lower()
            hst = str(s.get("host") or "").lower()
            last_oct = hst.split(".")[-1] if "." in hst else ""
            if (nm and re.search(rf"\b{re.escape(nm)}", norm)) or (hst and hst in norm):
                chosen = s
                break
            if last_oct and (f".{last_oct}" in norm or re.search(rf"(?:на|заканчивается\s+на|айпи|ip|сервер\w*)\s+{re.escape(last_oct)}\b", norm)):
                chosen = s
                break
    if chosen is None:
        # Dashboard/monitoring control planes (Grafana, Uptime Kuma, Prometheus) live on the Docker/homelab host
        if re.search(r"\b(?:графа\w*|grafana|дашборд\w*|аптайм\w*|оптайм\w*|кум\w*|uptime[\s-]?kuma|prometheus|промете\w*)\b", norm):
            for s in servers:
                nm = str(s.get("name") or "").lower()
                if any(k in nm for k in ("ha", "docker", "homelab", "home", "test", "lab")):
                    chosen = s
                    break
    if chosen is None:
        # Next priority: reuse the server from the most recent infra_exec/docker_deploy confirmation (last 15 min)
        # so follow-ups like "всё равно неправильно, исправь" stay on HA (.141) instead of grabbing target IPs from turns.
        try:
            with db._lock:
                r_last = db._conn.execute(
                    "SELECT payload_json, expires_at FROM pending_confirmations "
                    "WHERE action_type IN ('infra_exec', 'docker_deploy') ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            if r_last and r_last[0] and (time.time() - (float(r_last[1] or 0) - 600.0)) < 180.0:
                sid = int(json.loads(r_last[0]).get("server_id") or 0)
                if sid:
                    _cand = next((s for s in servers if int(s["id"]) == sid), None)
                    if _cand and str(_cand.get("host") or "") != "192.168.1.196":
                        chosen = _cand
        except Exception:
            pass
    if chosen is None:
        # Check recent turns (newest first) if user said "там" / didn't repeat the server name.
        # Pick the server mentioned LAST in the most recent turn that names any server
        # (e.g. "почему на 1.133, если у нас на 141?" -> 141).
        try:
            recent = db.get_recent_turns(max_age_sec=600.0, limit=6)
            for t in reversed(recent):
                t_norm = replace_ru_numbers(str(t.get("text") or "").lower().replace("ё", "е"))
                t_norm = re.sub(r"\b(?:сто|100)\s+(\d{1,2})\b", lambda m: str(100 + int(m.group(1))), t_norm)
                best_pos = -1
                best_srv = None
                for s in servers:
                    hst = str(s.get("host") or "").lower()
                    last_oct = hst.split(".")[-1] if "." in hst else ""
                    pos = -1
                    if hst and hst in t_norm:
                        pos = max(pos, t_norm.rfind(hst))
                    if last_oct:
                        for m in re.finditer(rf"\b{re.escape(last_oct)}\b", t_norm):
                            pos = max(pos, m.start())
                    if pos > best_pos:
                        best_pos = pos
                        best_srv = s
                if best_srv is not None:
                    chosen = best_srv
                    break
        except Exception:
            pass
    if chosen is None:
        # Prefer Docker/homelab host over bare Proxmox 'prod'
        for s in servers:
            nm = str(s.get("name") or "").lower()
            if any(k in nm for k in ("ha", "docker", "homelab", "home", "test", "lab")):
                chosen = s
                break
    if chosen is None:
        chosen = servers[0]
    return db.get_managed_server_with_secret(int(chosen["id"]))


def _extract_json_obj(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE).strip()
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0), strict=False)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


async def _plan_docker_compose(proj: str, snippets: str, used_ports: list[int]) -> dict[str, Any] | None:
    from .memory_ai import llm_generate_text

    avoid = sorted(set(used_ports + [22, 80, 443, 5000, 8000, 8080, 8787, 10200, 10201, 10305, 10306, 10808, 10809, 11434]))
    prompt = (
        f"Ты — DevOps-инженер. Пользователь просит развернуть в Docker проект: «{proj}».\n"
        f"Контекст из поиска (если есть):\n{snippets[:1800]}\n\n"
        f"Занятые порты на сервере (НЕ использовать для хоста!): {avoid[:60]}\n\n"
        "Верни ОДИН валидный JSON-объект без markdown:\n"
        "{\n"
        '  "slug": "короткий-latin-slug",\n'
        '  "title": "Человекочитаемое название",\n'
        '  "image": "официальный docker image (актуальная стабильная версия, напр. louislam/uptime-kuma:2, НЕ устаревший :1)",\n'
        '  "host_port": 3001,\n'
        '  "compose_yaml": "полный валидный docker-compose.yml (без устаревшего поля version, с restart: unless-stopped, с volume ./data если нужно)",\n'
        '  "config_files": {"prometheus.yml": "содержимое если compose монтирует локальный конфиг-файл ./prometheus.yml, иначе {}"},\n'
        '  "notes": "1 короткая строка что будет развёрнуто",\n'
        '  "question": ""\n'
        "}\n"
        "ВАЖНО: `host_port` ВСЕГДА выбирай >= 1024 (например 3001, 3002, 8085; НЕ используй номер сервера вроде 141 или 133 как порт!). В volumes пиши корректный формат `HOST_PATH:CONTAINER_PATH[:ro]` (например `/:/rootfs:ro`, НЕ `//rootfs:ro`!). В ports ВСЕГДА публикуй на все интерфейсы (`\"HOST:CONTAINER\"`, НЕ `\"127.0.0.1:HOST:CONTAINER\"`). Если монтируешь локальный конфиг-файл `./file.yml:/path`, ОБЯЗАТЕЛЬНО положи его валидное стартовое содержимое в `config_files`!\n"
        "Если проект неоднозначен или не хватает критичных параметров (например обязательного API-ключа/БД) — всё равно составь минимальный рабочий compose, а вопрос положи в поле question. Если образ точно неизвестен — верни host_port=0 и compose_yaml=\"\" и задай точный вопрос в question."
    )
    raw = await llm_generate_text(prompt, json_mode=True, max_tokens=1100, temperature=0.15, timeout_sec=30.0)
    plan = _extract_json_obj(raw)
    if plan and isinstance(plan, dict):
        # Always use Uptime Kuma v2 (:latest on Docker Hub is still v1!)
        img = str(plan.get("image") or "")
        yml = str(plan.get("compose_yaml") or "")
        if re.search(r"louislam/uptime-kuma(?::(?:1[\w.-]*|latest))?(?![:\w.-])", img):
            plan["image"] = re.sub(r"louislam/uptime-kuma(?::(?:1[\w.-]*|latest))?(?![:\w.-])", "louislam/uptime-kuma:2", img)
        if re.search(r"louislam/uptime-kuma(?::(?:1[\w.-]*|latest))?(?![:\w.-])", yml):
            plan["compose_yaml"] = re.sub(r"louislam/uptime-kuma(?::(?:1[\w.-]*|latest))?(?![:\w.-])", "louislam/uptime-kuma:2", yml)
    return plan


async def _fetch_used_ports(srv: dict) -> list[int]:
    res = await run_ssh_command(srv, "ss -tlnH 2>/dev/null | awk '{print $4}' | rev | cut -d: -f1 | rev | sort -nu | head -n 80", timeout_sec=10)
    if not res.get("ok"):
        return []
    out: list[int] = []
    for ln in str(res.get("output") or "").splitlines():
        try:
            p = int(ln.strip())
            if 1 <= p <= 65535:
                out.append(p)
        except ValueError:
            pass
    return out


async def execute_confirmed_action(
    token: str,
    approved: bool,
    db: Any,
    scheduler: Any,
) -> str:
    rec = db.get_confirmation(token)
    if not rec:
        return "Запрос подтверждения не найден."
    if rec.get("status") != "pending":
        return f"Уже обработано ({rec.get('status')})."
    if time.time() > float(rec.get("expires_at") or 0):
        db.set_confirmation_status(token, "expired")
        return "Время подтверждения истекло (10 минут)."
    if not approved:
        db.set_confirmation_status(token, "rejected")
        return f"Отменено: {rec.get('summary')}"

    db.set_confirmation_status(token, "approved")
    atype = str(rec.get("action_type") or "")
    target = str(rec.get("target") or "")
    if atype == "docker_restart":
        res = await restart_local_container(target)
        return ("✅ " if res.get("ok") else "❌ ") + str(res.get("message") or "Готово.")
    if atype == "infra_exec":
        from .infra_agent import execute_infra_exec

        return await execute_infra_exec(rec, db, scheduler, run_ssh_command)
    if atype == "docker_deploy":
        try:
            pl = json.loads(rec.get("payload_json") or "{}")
            srv_id = int(pl.get("server_id") or 0)
            slug = re.sub(r"[^a-z0-9_-]+", "-", str(pl.get("slug") or target).lower()).strip("-") or "app"
            compose_yaml = str(pl.get("compose_yaml") or "").strip()
            # Fix classic LLM typo: "- //rootfs:ro" -> "- /:/rootfs:ro"
            compose_yaml = re.sub(r"-\s*//([a-zA-Z0-9_-]+)(:ro|:rw)?\s*$", r"- /:/\1\2", compose_yaml, flags=re.MULTILINE)
            # Ensure published web UI ports are reachable on LAN, not bound only to 127.0.0.1
            compose_yaml = re.sub(r'(-\s*["\']?)127\.0\.0\.1:(\d+:\d+["\']?)', r"\1\2", compose_yaml)
            config_files = pl.get("config_files") if isinstance(pl.get("config_files"), dict) else {}
            host_port = int(pl.get("host_port") or 0)
            srv = db.get_managed_server_with_secret(srv_id) if srv_id else None
            if not srv or not compose_yaml:
                return "❌ Не найден сервер или docker-compose.yml."
            cfg_cmds: list[str] = []
            for fname, fcontent in config_files.items():
                clean_fn = str(fname or "").strip().lstrip("./")
                if not clean_fn or ".." in clean_fn or clean_fn.startswith("/"):
                    continue
                parent = "/".join(clean_fn.split("/")[:-1])
                fb64 = base64.b64encode(str(fcontent or "").encode("utf-8")).decode("ascii")
                if parent:
                    cfg_cmds.append(f"mkdir -p /root/docker/{slug}/{parent}")
                # Remove bogus directory if Docker previously created one for a missing config file
                cfg_cmds.append(f"if [ -d /root/docker/{slug}/{clean_fn} ]; then rm -rf /root/docker/{slug}/{clean_fn}; fi")
                cfg_cmds.append(f"echo '{fb64}' | base64 -d > /root/docker/{slug}/{clean_fn}")
            b64 = base64.b64encode(compose_yaml.encode("utf-8")).decode("ascii")
            cmd = (
                f"set -e; mkdir -p /root/docker/{slug}; "
                + ("; ".join(cfg_cmds) + "; " if cfg_cmds else "")
                + f"echo '{b64}' | base64 -d > /root/docker/{slug}/docker-compose.yml; "
                f"cd /root/docker/{slug}; "
                f"docker compose up -d; "
                f"sleep 4; "
                f"docker compose ps --format 'table {{{{.Name}}}}\\t{{{{.Status}}}}\\t{{{{.Ports}}}}'"
            )
            res = await run_ssh_command(srv, cmd, timeout_sec=300)
            if not res.get("ok"):
                return f"❌ Ошибка развёртывания {slug} на {srv['name']}:\n{res.get('output', '')[:1200]}"
            ps_out = str(res.get("output") or "")
            if re.search(r"\b(Restarting|Exit(?:ed)?|Created|Dead)\b", ps_out, re.IGNORECASE):
                return f"⚠️ Контейнер {slug} на {srv['name']} запустился с ошибкой:\n{ps_out[:1200]}"
            url_line = f"\n🌐 Веб-интерфейс: http://{srv['host']}:{host_port}" if host_port > 0 else ""
            if host_port > 0:
                try:
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as sess:
                        async with sess.get(f"http://{srv['host']}:{host_port}") as r:
                            url_line += f" (HTTP {r.status})"
                except Exception:
                    url_line += " (поднимается, проверьте через 10–15 сек)"
            try:
                from .infra_agent import _persist_last_exec
                _persist_last_exec(db, srv["id"], f"deploy {slug}", f"docker compose up -d ({slug})", "ok", str(res.get("output") or "")[:600])
            except Exception:
                pass
            return f"✅ Развёрнуто «{slug}» на {srv['name']} ({srv['host']}):{url_line}\n\n{res.get('output', '')[:900]}"
        except Exception as e:
            return f"❌ Ошибка развёртывания: {e}"
    if atype == "ssh_cmd":
        try:
            pl = json.loads(rec.get("payload_json") or "{}")
            srv_id = int(pl.get("server_id") or 0)
            cmd = str(pl.get("cmd") or "").strip()
            srv = db.get_managed_server_with_secret(srv_id) if srv_id else None
            if not srv or not cmd:
                return "❌ Не найден сервер или команда для выполнения."
            res = await run_ssh_command(srv, cmd)
            icon = "✅" if res.get("ok") else "❌"
            return f"{icon} {srv['name']} ({srv['host']}):\n{res.get('output', '')[:1200]}"
        except Exception as e:
            return f"❌ Ошибка выполнения SSH: {e}"
    if atype == "webhook_post":
        try:
            pl = json.loads(rec.get("payload_json") or "{}")
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.post(target, json=pl) as resp:
                    return f"✅ Webhook вызван ({resp.status})."
        except Exception as e:
            return f"❌ Ошибка webhook: {e}"
    return f"✅ Подтверждено: {rec.get('summary')}"


def build_home_digest(db: Any) -> str:
    now = time.time()
    since_24h = now - 86400.0
    parts: list[str] = []

    try:
        evs = db.list_voice_events(limit=40) if hasattr(db, "list_voice_events") else []
        recent_evs = [e for e in evs if float(e.get("ts") or 0) >= since_24h]
        if recent_evs:
            parts.append(f"За сутки зафиксировано {len(recent_evs)} {_plural(len(recent_evs), ('голосовое событие', 'голосовых события', 'голосовых событий'))}.")
    except Exception:
        pass

    try:
        sh = db.list_shopping_items(include_done=False)
        if sh:
            parts.append(f"В списке покупок {len(sh)} {_plural(len(sh), ('позиция', 'позиции', 'позиций'))}.")
    except Exception:
        pass

    try:
        exp = db.summarize_expenses(days=1)
        if exp["count"] > 0:
            parts.append(f"Траты за сутки: {exp['total']:.0f} ₽.")
    except Exception:
        pass

    try:
        ws = db.list_watchers(only_enabled=True)
        alerted = [w for w in ws if float(w.get("last_alert_ts") or 0) >= since_24h]
        if alerted:
            lbls = ", ".join(w["label"] for w in alerted[:3])
            parts.append(f"Срабатывали наблюдатели: {lbls}.")
        elif ws:
            parts.append(f"Активных наблюдателей: {len(ws)}, всё спокойно.")
    except Exception:
        pass

    if not parts:
        return "За последние сутки всё было спокойно, событий для сводки нет."
    return " ".join(parts)


async def run_watchers_tick(
    db: Any,
    scheduler: Any,
    tg_send_fn: Callable[[str], Coroutine[Any, Any, bool]] | None = None,
) -> int:
    """Evaluate enabled universal watchers (url, disk, price, rss) with 2h alert cooldown."""
    ws = db.list_watchers(only_enabled=True)
    if not ws:
        return 0
    now = time.time()
    fired = 0
    cooldown_sec = 7200.0
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
        for w in ws:
            wid = int(w["id"])
            kind = str(w.get("kind") or "url").lower()
            target = str(w.get("target") or "").strip()
            label = str(w.get("label") or target)
            thr = float(w.get("threshold") or 0.0)
            last_alert = float(w.get("last_alert_ts") or 0.0)
            can_alert = (now - last_alert) >= cooldown_sec
            alert_msg = ""
            val_str = ""

            try:
                if kind == "url":
                    url = target if target.startswith(("http://", "https://")) else f"https://{target}"
                    async with session.get(url, allow_redirects=True) as resp:
                        val_str = f"HTTP {resp.status}"
                        if resp.status >= 500 and can_alert:
                            alert_msg = f"Наблюдатель: {label} вернул ошибку {resp.status}."
                elif kind == "disk":
                    path = target if target.startswith("/") else "/"
                    usage = shutil.disk_usage(path)
                    pct = (usage.used / usage.total) * 100.0 if usage.total else 0.0
                    val_str = f"{pct:.1f}%"
                    limit = thr if thr > 0 else 90.0
                    if pct >= limit and can_alert:
                        alert_msg = f"Наблюдатель: диск {label} заполнен на {pct:.0f}% (порог {limit:.0f}%)."
                elif kind == "price":
                    searx = os.environ.get("SEARXNG_URL", "http://127.0.0.1:8080").rstrip("/")
                    async with session.get(
                        f"{searx}/search",
                        params={"q": f"{target} цена купить руб", "format": "json", "language": "ru-RU"},
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            prices: list[float] = []
                            for it in (data.get("results") or [])[:6]:
                                blob = f"{it.get('title', '')} {it.get('content', '')}"
                                for m in re.finditer(r"(\d[\d\s]{2,8})\s*(?:₽|руб\.?|р\.)", blob, re.IGNORECASE):
                                    digits = re.sub(r"\s+", "", m.group(1))
                                    try:
                                        pv = float(digits)
                                        if 50 <= pv <= 5_000_000:
                                            prices.append(pv)
                                    except ValueError:
                                        pass
                            if prices:
                                best = min(prices)
                                val_str = f"{best:.0f} ₽"
                                if thr > 0 and best <= thr and can_alert:
                                    alert_msg = f"Наблюдатель: цена на {label} опустилась до {best:.0f} ₽ (цель ≤ {thr:.0f} ₽)."
                            else:
                                val_str = "не найдено"
                elif kind == "rss":
                    async with session.get(target) as resp:
                        if resp.status == 200:
                            xml = await resp.text()
                            m_t = re.search(r"<item[^>]*>.*?<title[^>]*>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", xml, re.S | re.I)
                            if m_t:
                                title = re.sub(r"\s+", " ", m_t.group(1)).strip()[:140]
                                prev = str(w.get("last_value") or "").strip()
                                val_str = title
                                if prev and title != prev and can_alert:
                                    alert_msg = f"Новость в {label}: {title}"
            except Exception as e:
                val_str = f"ERR: {str(e)[:80]}"
                if kind == "url" and can_alert:
                    alert_msg = f"Наблюдатель: сайт {label} недоступен ({str(e)[:60]})."

            if alert_msg:
                db.update_watcher_state(wid, val_str, alerted=True)
                fired += 1
                if tg_send_fn is not None:
                    try:
                        await tg_send_fn(f"👀 {alert_msg}")
                    except Exception:
                        pass
            else:
                db.update_watcher_state(wid, val_str, alerted=False)
    return fired


async def handle_fast_local_intent(
    raw_text: str,
    t_clean: str,
    db: Any,
    scheduler: Any,
    sp_name: str | None = None,
    sp_role: str = "unknown",
    follow_up_active: bool = True,
    conversation_id: str = "",
) -> dict[str, Any] | None:
    """Handle instant 0-LLM local intents: time, date, rates, shopping, expenses, knowledge RAG,
    universal watchers, DevOps docker checks/restarts/deploys, and home digest."""
    txt = (raw_text or "").strip()
    low = (t_clean or txt).lower().replace("ё", "е").strip(" .,!?;:")
    low_core = re.sub(r"^(?:джарвис[\s,]+)+", "", low).strip()
    from_tg = str(conversation_id or "").startswith("tg_jarvis_")

    def _ok(speech: str, route: str, cont: bool = follow_up_active) -> dict[str, Any]:
        return {"handled": True, "speech": speech, "cont": cont, "route": route}

    # --- PHASE 1: Instant time / date / currency rates (0 LLM calls) ---
    if re.fullmatch(
        r"(?:скажи|подскажи)?\s*(?:пожалуйста\s+)?(?:сколько\s+(?:сейчас\s+)?врем(?:я|ени)|который\s+(?:сейчас\s+)?час|какое\s+(?:сейчас\s+)?время|время\s+подскажи|время)",
        low_core,
    ):
        now = datetime.now()
        return _ok(f"[warm] Сейчас {now.strftime('%H:%M')}.", "local_time", cont=False)

    if re.fullmatch(
        r"(?:скажи|подскажи)?\s*(?:какое\s+сегодня\s+число|какая\s+сегодня\s+дата|какой\s+сегодня\s+день(?:\s+недели)?|сегодня\s+какое\s+число|какой\s+день\s+недели)",
        low_core,
    ):
        now = datetime.now()
        wd = _WEEKDAYS_RU[now.weekday()]
        mon = _MONTHS_GEN_RU[now.month]
        return _ok(f"[warm] Сегодня {wd}, {now.day} {mon} {now.year} года.", "local_date", cont=False)

    if re.search(r"\b(?:курс|почем)\s+(?:доллар\w*|евро|юан\w*|валют\w*)\b", low_core):
        rates = await fetch_cbr_rates()
        if rates:
            if "доллар" in low_core and "USD" in rates:
                return _ok(f"Доллар сейчас {rates['USD']:.2f} ₽ по курсу ЦБ.", "local_rates", cont=False)
            if "евро" in low_core and "EUR" in rates:
                return _ok(f"Евро сейчас {rates['EUR']:.2f} ₽ по курсу ЦБ.", "local_rates", cont=False)
            if "юан" in low_core and "CNY" in rates:
                return _ok(f"Юань сейчас {rates['CNY']:.2f} ₽ по курсу ЦБ.", "local_rates", cont=False)
            parts = []
            if "USD" in rates:
                parts.append(f"доллар {rates['USD']:.2f}")
            if "EUR" in rates:
                parts.append(f"евро {rates['EUR']:.2f}")
            if "CNY" in rates:
                parts.append(f"юань {rates['CNY']:.2f}")
            return _ok(f"По курсу ЦБ: {', '.join(parts)} ₽.", "local_rates", cont=False)

    # --- PHASE 2: Shopping list ---
    m_shop_add = re.match(
        r"^(?:добавь|запиши|положи|внеси|нужно\s+купить|надо\s+купить)\s+(.+?)\s+(?:в\s+(?:мой\s+)?список(?:\s+покупок)?|к\s+покупкам)$",
        low_core,
    )
    if not m_shop_add:
        m_shop_add = re.match(r"^(?:в\s+список\s+покупок\s+(?:добавь|запиши))\s+(.+)$", low_core)
    if m_shop_add:
        raw_items = m_shop_add.group(1).strip()
        items = [x.strip(" .,!") for x in re.split(r"\s*,\s*|\s+и\s+", raw_items) if x.strip(" .,!")]
        for it in items[:8]:
            db.add_shopping_item(it)
        if len(items) == 1:
            return _ok(f"Добавил в список покупок: {items[0]}.", "shopping_add", cont=False)
        return _ok(f"Добавил в список покупок: {', '.join(items)}.", "shopping_add", cont=False)

    if re.search(r"^(?:что\s+(?:у\s+меня\s+)?в\s+списке(?:\s+покупок)?|покажи\s+список\s+покупок|список\s+покупок|что\s+нужно\s+купить)$", low_core):
        rows = db.list_shopping_items(include_done=False)
        if not rows:
            return _ok("Список покупок пока пуст.", "shopping_list", cont=False)
        names = [r["item_text"] for r in rows[:10]]
        extra = f" и ещё {len(rows) - 10}" if len(rows) > 10 else ""
        return _ok(f"В списке покупок: {', '.join(names)}{extra}.", "shopping_list", cont=False)

    m_shop_done = re.match(
        r"^(?:вычеркни|убери|удали|купил|купила)\s+(.+?)\s+(?:из\s+списка(?:\s+покупок)?)$",
        low_core,
    )
    if m_shop_done:
        q = m_shop_done.group(1).strip()
        cnt = db.mark_shopping_done(query=q)
        if cnt:
            return _ok(f"Вычеркнул «{q}» из списка покупок.", "shopping_done", cont=False)
        return _ok(f"Не нашёл «{q}» в списке покупок.", "shopping_done", cont=False)

    if re.fullmatch(r"(?:очисти|удали\s+весь)\s+список\s+покупок", low_core):
        cnt = db.clear_shopping_items(only_done=False)
        return _ok(f"Список покупок очищен ({cnt}).", "shopping_clear", cont=False)

    # --- PHASE 2: Expenses tracker ---
    m_exp = re.match(
        r"^(?:купил|купила|потратил|потратила|запиши\s+трату|добавь\s+трату|запиши\s+расход)\s+(.+)$",
        low_core,
    )
    if m_exp:
        body = m_exp.group(1).strip()
        m_num = re.search(r"(\d+(?:[.,]\d{1,2})?)", body)
        if m_num:
            amount = float(m_num.group(1).replace(",", "."))
            if 1.0 <= amount <= 10_000_000.0:
                note = re.sub(r"\b(?:за|на|рубл\w*|руб\.?|р\.?|₽)\b", " ", body)
                note = note.replace(m_num.group(1), " ")
                note = re.sub(r"\s+", " ", note).strip(" .,:-") or "покупка"
                cat = _guess_expense_category(note)
                db.add_expense(amount=amount, category=cat, note=note)
                return _ok(f"Записал расход: {note} — {amount:.0f} ₽ ({cat}).", "expense_add", cont=False)

    if re.search(r"(?:сколько\s+(?:я\s+)?потратил[аи]?|мои\s+(?:траты|расходы)|сводка\s+(?:по\s+)?расход\w*)", low_core):
        if "сегодня" in low_core or "сутки" in low_core:
            days, period = 1, "сегодня"
        elif "месяц" in low_core:
            days, period = 30, "за месяц"
        else:
            days, period = 7, "за неделю"
        s = db.summarize_expenses(days=days)
        if s["count"] == 0:
            return _ok(f"Записанных трат {period} пока нет.", "expense_sum", cont=False)
        top_cats = ", ".join(f"{k} {v:.0f} ₽" for k, v in list(s["by_category"].items())[:3])
        return _ok(f"Траты {period}: всего {s['total']:.0f} ₽ ({s['count']} {_plural(s['count'], ('запись', 'записи', 'записей'))}). Основное: {top_cats}.", "expense_sum", cont=False)

    # --- PHASE 2: Knowledge Base / RAG ---
    m_kb_q = re.match(
        r"^(?:найди\s+в\s+(?:базе\s+знаний|документах|заметках)|что\s+(?:у\s+меня\s+)?в\s+(?:базе\s+знаний|документах|заметках)|по\s+моим\s+заметкам)\s*(?:про|о|об|по)?\s+(.+)$",
        low_core,
    )
    if m_kb_q:
        q = m_kb_q.group(1).strip(" ?.!")
        hits = db.search_knowledge(q, limit=2)
        if not hits:
            return _ok(f"В базе знаний пока ничего не нашёл по запросу «{q}».", "knowledge_search", cont=False)
        best = hits[0]
        return _ok(f"Нашёл в «{best['title']}»: {best['snippet']}", "knowledge_search", cont=False)

    # --- PHASE 3: Universal background watchers ---
    m_w_url = re.match(r"^следи\s+за\s+(?:сайтом|сервером)\s+(\S+)", txt, re.IGNORECASE)
    if m_w_url:
        target = m_w_url.group(1).strip(" .,!?")
        db.add_watcher(kind="url", target=target, label=target)
        return _ok(f"Поставил наблюдатель на сайт {target}. Если станет недоступен — сообщу в Telegram.", "watcher_add", cont=False)

    m_w_price = re.match(r"^следи\s+за\s+ценой\s+(?:на\s+)?(.+?)\s+(?:ниже|до|дешевле)\s+(\d[\d\s]*)", low_core)
    if m_w_price:
        item = m_w_price.group(1).strip()
        thr = float(re.sub(r"\s+", "", m_w_price.group(2)))
        db.add_watcher(kind="price", target=item, label=item, threshold=thr)
        return _ok(f"Слежу за ценой на «{item}». Если опустится до {thr:.0f} ₽ или ниже — маякну в Telegram.", "watcher_add", cont=False)

    if re.search(r"^(?:следи\s+за\s+(?:местом\s+на\s+)?диск\w*)$", low_core):
        db.add_watcher(kind="disk", target="/", label="диск /", threshold=90.0)
        return _ok("Слежу за местом на диске: предупрежу в Telegram, если заполнение превысит 90%.", "watcher_add", cont=False)

    if re.search(r"^(?:мои\s+наблюдатели|список\s+наблюдателей|за\s+чем\s+ты\s+следишь)$", low_core):
        ws = db.list_watchers(only_enabled=True)
        if not ws:
            return _ok("Активных фоновых наблюдателей сейчас нет.", "watcher_list", cont=False)
        lbls = ", ".join(f"{w['label']} ({w['last_value'] or 'ожидает проверки'})" for w in ws[:5])
        return _ok(f"Активные наблюдатели: {lbls}.", "watcher_list", cont=False)

    # --- PHASE 4: Generic service credentials save ("доступ для uptime-kuma: admin / pass") ---
    from .infra_agent import handle_infra_agent_request, is_infra_task_intent, parse_save_cred_intent

    cred_spec = parse_save_cred_intent(txt)
    if cred_spec:
        db.upsert_infra_cred(cred_spec["service"], cred_spec["username"], cred_spec["secret"])
        return _ok(
            f"Сохранил доступ для «{cred_spec['service']}» (логин: {cred_spec['username']}). Теперь можете повторить задачу — я подставлю его автоматически.",
            "infra_cred_saved",
            cont=False,
        )

    # --- PHASE 4: Honest 0-LLM lookup for saved service credentials (and optional URL) ---
    if re.search(
        r"\b(?:какой|какие|напомни|покажи|скажи|пришли|скинь|дай)\s+(?:у\s+(?:меня|тебя)\s+|мне\s+)?(?:(?:адрес|ссылк\w*|url|порт)\s+(?:и\s+)?)?(?:логин(?:\s+и\s+пароль|\s*/\s*пароль)?|пароль|доступ\w*|апи[\s-]*ключ|api[\s-]*key|токен)\s+(?:от|для|к|в|на|у)\b",
        low_core,
    ):
        if sp_role == "guest":
            return _ok("Извините, просмотр доступов доступен только владельцу.", "guest_blocked", cont=False)
        from .infra_agent import _guess_service_from_goal, _tg_send

        svc_key, svc_label = _guess_service_from_goal(txt)
        svc_norm = re.sub(r"[^a-z0-9]+", "", svc_key.lower())
        creds = db.list_infra_creds(include_secrets=True) if hasattr(db, "list_infra_creds") else []
        match = next((c for c in creds if re.sub(r"[^a-z0-9]+", "", str(c["service"]).lower()) == svc_norm), None)
        want_url = bool(re.search(r"\b(адрес|ссылк\w*|url|порт)\b", low_core))
        url_line = ""
        if want_url:
            cname = svc_key.replace("_", "-")
            for sm in (db.list_managed_servers() if hasattr(db, "list_managed_servers") else []):
                s_full = db.get_managed_server_with_secret(int(sm["id"]))
                if not s_full:
                    continue
                r_u = await run_ssh_command(
                    s_full,
                    f"docker ps -a --filter name={cname} --format '{{{{.Names}}}}|{{{{.Ports}}}}|{{{{.Status}}}}' 2>/dev/null | head -n 3",
                    timeout_sec=6,
                )
                for line in str(r_u.get("output") or "").splitlines():
                    p = line.split("|")
                    if len(p) >= 2 and cname in p[0].lower():
                        pm = re.search(r"(?:0\.0\.0\.0|::):(\d+)->\d+", p[1])
                        if pm:
                            url_line = f"http://{s_full['host']}:{pm.group(1)}"
                            break
                if url_line:
                    break
        if not match:
            saved_names = ", ".join(c["service"] for c in creds) or "пока пусто"
            prefix = f"Адрес {svc_label}: {url_line}. " if url_line else ""
            return _ok(f"{prefix}Доступ для «{svc_label}» не найден. Сохранённые сервисы: {saved_names}.", "infra_cred_lookup", cont=False)
        api_key_row = next((c for c in creds if re.sub(r"[^a-z0-9]+", "", str(c["service"]).lower()) == f"{svc_norm}apikey"), None)
        tg_lines = [f"🔐 Доступ для «{svc_label}»:"]
        if url_line:
            tg_lines.append(f"Адрес: {url_line}")
        tg_lines.extend([f"Логин: `{match['username']}`", f"Пароль: `{match['secret']}`"])
        if api_key_row:
            tg_lines.append(f"API-ключ: `{api_key_row['secret']}`")
        sent = await _tg_send(scheduler, "\n".join(tg_lines))
        if from_tg:
            return _ok("\n".join(tg_lines), "infra_cred_lookup", cont=False)
        addr_part = f" Адрес: {url_line}." if url_line else ""
        if sent:
            return _ok(f"Доступ для «{svc_label}» сохранён (логин: {match['username']}).{addr_part} Пароль отправил в Telegram.", "infra_cred_lookup", cont=False)
        return _ok(f"Доступ для «{svc_label}» сохранён (логин: {match['username']}).{addr_part} Отправить пароль в Telegram не удалось.", "infra_cred_lookup", cont=False)

    # --- PHASE 4: Instant 0-LLM summary across ALL managed servers (dynamic, no LLM hallucinations!) ---
    if re.search(
        r"\b(?:сводк\w*\s+по\s+(?:всем\s+)?(?:сервер\w*|ним)|что\s+со\s+всеми\s+сервер\w*|статус\s+всех\s+сервер\w*|"
        r"состояни\w*\s+всех\s+сервер\w*|как\s+(?:там\s+)?все\s+сервер\w*|покажи\s+все\s+сервер\w*|"
        r"что\s+у\s+них\s+с\s+(?:нагрузк\w*|памят\w*|диск\w*|температур\w*)|сводк\w*\s+по\s+серверам)\b",
        low_core,
    ) and not re.search(r"\b(установ\w*|настро\w*|перезапуст\w*|исправ\w*|удал\w*|добав\w*|графан\w*|кум\w*|промете\w*)\b", low_core):
        import os as _os
        import urllib.parse as _uparse
        import aiohttp as _aio

        srvs_all = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
        if not srvs_all:
            return _ok("В списке пока нет ни одного сервера.", "server_health_all", cont=False)

        ha_smap: dict[str, str] = {}
        ha_url = _os.environ.get("HA_URL", "").rstrip("/")
        ha_tok = _os.environ.get("HA_TOKEN", "")
        if ha_url and ha_tok:
            try:
                async with _aio.ClientSession(timeout=_aio.ClientTimeout(total=3)) as sess:
                    async with sess.get(f"{ha_url}/api/states", headers={"Authorization": f"Bearer {ha_tok}"}) as resp:
                        if resp.status == 200:
                            for s in await resp.json():
                                st = str(s.get("state", ""))
                                if st not in ("unavailable", "unknown", ""):
                                    ha_smap[str(s.get("entity_id", ""))] = st
            except Exception:
                pass

        prom_base = "http://192.168.1.141:9090/api/v1/query?query="

        async def _prom_q(sess: _aio.ClientSession, q: str) -> float | None:
            try:
                async with sess.get(prom_base + _uparse.quote(q)) as resp:
                    if resp.status == 200:
                        js = await resp.json()
                        rl = (js.get("data") or {}).get("result") or []
                        if rl:
                            return float(rl[0]["value"][1])
            except Exception:
                pass
            return None

        cards: list[str] = [f"📊 Сводка по серверам ({len(srvs_all)}):"]
        speech_parts: list[str] = []
        async with _aio.ClientSession(timeout=_aio.ClientTimeout(total=3)) as sess:
            for sm in srvs_all:
                host = str(sm.get("host") or "").strip()
                name = str(sm.get("name") or host).strip()
                label = f"{name} ({host})" if name and name != host else host
                ip_key = host.replace(".", "_")
                lines = [f"\n🖥 {label}"]

                pkg_t = ha_smap.get(f"sensor.{ip_key}_package_id_0_temperature")
                ssd_t = ha_smap.get(f"sensor.{ip_key}_composite_temperature")
                cpu_u = ha_smap.get(f"sensor.{ip_key}_cpu_usage")
                mem_u = ha_smap.get(f"sensor.{ip_key}_memory_usage")
                mem_f = ha_smap.get(f"sensor.{ip_key}_memory_free")
                mem_used = ha_smap.get(f"sensor.{ip_key}_memory_use")

                inst = f"{host}:9100"
                p_up = await _prom_q(sess, f'up{{instance="{inst}"}}')
                p_load = await _prom_q(sess, f'node_load1{{instance="{inst}"}}')
                p_mp = await _prom_q(sess, f'100 * (1 - node_memory_MemAvailable_bytes{{instance="{inst}"}} / node_memory_MemTotal_bytes{{instance="{inst}"}})')
                p_mf = await _prom_q(sess, f'node_memory_MemAvailable_bytes{{instance="{inst}"}} / 1073741824')
                p_mt = await _prom_q(sess, f'node_memory_MemTotal_bytes{{instance="{inst}"}} / 1073741824')
                p_dp = await _prom_q(sess, f'100 * (1 - node_filesystem_avail_bytes{{instance="{inst}",mountpoint="/"}} / node_filesystem_size_bytes{{instance="{inst}",mountpoint="/"}})')
                p_df = await _prom_q(sess, f'node_filesystem_avail_bytes{{instance="{inst}",mountpoint="/"}} / 1073741824')
                p_dt = await _prom_q(sess, f'node_filesystem_size_bytes{{instance="{inst}",mountpoint="/"}} / 1073741824')
                p_up_d = await _prom_q(sess, f'(node_time_seconds{{instance="{inst}"}} - node_boot_time_seconds{{instance="{inst}"}}) / 86400')
                p_temp = await _prom_q(sess, f'max(node_hwmon_temp_celsius{{instance="{inst}",chip=~".*coretemp.*"}})')

                if pkg_t or cpu_u or (p_up is not None and p_up >= 1):
                    if pkg_t:
                        lines.append(f"🌡 CPU: {pkg_t} °C" + (f" | SSD: {ssd_t} °C" if ssd_t else ""))
                    elif p_temp is not None:
                        lines.append(f"🌡 CPU: {p_temp:.0f} °C")
                    row_cpu = []
                    if cpu_u:
                        row_cpu.append(f"ЦП: {cpu_u}%")
                    elif p_load is not None:
                        row_cpu.append(f"Нагрузка: {p_load:.2f}")
                    if p_up_d is not None:
                        if p_up_d >= 1:
                            d_int = int(round(p_up_d))
                            row_cpu.append(f"Аптайм: {d_int} {_plural(d_int, ('день', 'дня', 'дней'))}")
                        else:
                            row_cpu.append(f"Аптайм: {p_up_d * 24:.1f} ч")
                    if row_cpu:
                        lines.append("⚙️ " + " | ".join(row_cpu))
                    if p_mp is not None and p_mf is not None and p_mt is not None:
                        lines.append(f"🧠 Память: {p_mp:.1f}% (свободно {p_mf:.1f} из {p_mt:.1f} ГБ)")
                    elif mem_u:
                        extra = f" (свободно {float(mem_f) / 1024:.1f} из {(float(mem_f) + float(mem_used)) / 1024:.1f} ГБ)" if (mem_f and mem_used) else ""
                        lines.append(f"🧠 Память: {mem_u}%{extra}")
                    if p_dp is not None and p_df is not None and p_dt is not None:
                        lines.append(f"💾 Диск (/): {p_dp:.1f}% (свободно {p_df:.1f} из {p_dt:.1f} ГБ)")
                    speech_parts.append(f"{name}: на связи" + (f", нагрузка {p_load:.2f}" if p_load is not None else (f", ЦП {cpu_u}%" if cpu_u else "")))
                else:
                    s_full = db.get_managed_server_with_secret(int(sm["id"])) if sm.get("id") else None
                    if s_full:
                        sr = await run_ssh_command(
                            s_full,
                            "uptime | sed 's/.*up /up /' | cut -d',' -f1-2; "
                            "free -m | awk 'NR==2{printf \"RAM: %.1f%% (свободно %.1f из %.1f ГБ)\\n\", ($3/$2)*100, $7/1024, $2/1024}'; "
                            "df -h / | awk 'NR==2{printf \"Диск (/): %s (свободно %s из %s)\\n\", $5, $4, $2}'",
                            timeout_sec=5,
                        )
                        out_s = str(sr.get("output") or "").strip()
                        if out_s:
                            lines.append("🟢 На связи (SSH)" + (" | ⚠️ в Prometheus down" if (p_up is not None and p_up < 1) else ""))
                            for ln in out_s.splitlines():
                                lines.append(ln)
                            speech_parts.append(f"{name}: на связи по SSH")
                        else:
                            lines.append("🔴 Не отвечает (Prometheus и SSH)")
                            speech_parts.append(f"{name}: не отвечает")
                    else:
                        lines.append("🔴 Не отвечает в Prometheus")
                        speech_parts.append(f"{name}: не отвечает")
                cards.append("\n".join(lines))

        res_all = _ok(f"Проверил {len(srvs_all)} серв.: " + "; ".join(speech_parts) + ".", "server_health_all", cont=False)
        res_all["tg_text"] = "\n".join(cards)
        return res_all

    # --- PHASE 4: Instant 0-LLM server health / temperature status (server-aware: HA for .133, Prometheus/SSH for others) ---
    if re.search(
        r"\b(?:какая|какой|сколько|покажи|скажи|просто\s+ответь[,:\s]+(?:какая\s+)?)(?:у\s+нас\s+|сейчас\s+)?(?:температур\w*|нагрузк\w*|статус|состояни\w*|загрузк\w*|свободн\w*\s+памят\w*)\s+(?:у\s+|на\s+|для\s+)?сервер\w*|"
        r"\b(?:температур\w*\s+(?:у\s+|на\s+)?сервер\w*|что\s+с\s+сервер\w*|как\s+(?:там\s+)?сервер)\b",
        low_core,
    ) and not re.search(r"\b(установ\w*|настро\w*|перезапуст\w*|исправ\w*|удал\w*|добав\w*|графан\w*|кум\w*|промете\w*)\b", low_core):
        import os as _os
        import urllib.parse as _uparse
        import aiohttp as _aio

        # 1) Determine WHICH managed server the user asked about (100% dynamic from managed_servers!)
        def _translit_ru_lat(s: str) -> str:
            tbl = {
                "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
                "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
                "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
                "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
                "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
            }
            return "".join(tbl.get(ch, ch) for ch in s.lower())

        def _phonetic_key(s: str) -> str:
            t = _translit_ru_lat(s)
            t = t.replace("x", "ks").replace("ck", "k").replace("qu", "kw").replace("ph", "f").replace("w", "v").replace("c", "k").replace("y", "i").replace("j", "zh")
            t = re.sub(r"[_.\-]+", " ", t)
            return re.sub(r"\s+", " ", t).strip()

        low_lat = _phonetic_key(low_core)
        srvs_all = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
        srvs_sorted = sorted(srvs_all, key=lambda s: len(str(s.get("name") or "")), reverse=True)
        target_srv: dict[str, Any] | None = None

        # Pass A: Exact host / last 2 octets / last octet (any subnet, any future server!)
        for sm in srvs_sorted:
            host = str(sm.get("host") or "").strip()
            parts = host.split(".")
            last_oct = parts[-1] if parts else ""
            last_two = ".".join(parts[-2:]) if len(parts) >= 2 else host
            if host and (
                host in low_core
                or (last_two and len(last_two) >= 3 and re.search(rf"(?<!\d){re.escape(last_two)}(?!\d)", low_core))
                or (last_oct and len(last_oct) >= 2 and re.search(rf"(?<!\d){re.escape(last_oct)}(?!\d)", low_core))
            ):
                target_srv = sm
                break

        # Pass B: Dynamic name match (longest name first, handles underscores/hyphens & Cyrillic STT transliteration!)
        if target_srv is None:
            for sm in srvs_sorted:
                sname = str(sm.get("name") or "").strip().lower()
                if not sname:
                    continue
                s_words = re.sub(r"[_.\-]+", " ", sname).strip()
                s_lat = _phonetic_key(sname)
                if len(s_words) >= 2 and (
                    re.search(rf"(?<![a-zа-я0-9]){re.escape(s_words)}(?![a-zа-я0-9])", re.sub(r"[_.\-]+", " ", low_core))
                    or (len(s_lat) >= 2 and re.search(rf"(?<![a-z0-9]){re.escape(s_lat)}(?![a-z0-9])", low_lat))
                ):
                    target_srv = sm
                    break
                # Common Russian aliases for existing defaults
                if sname == "prod" and re.search(r"\b(?:проксмокс\w*|proxmox)\b", low_core):
                    target_srv = sm
                    break
                if sname == "ha" and re.search(r"\b(?:домашн\w*)\b", low_core):
                    target_srv = sm
                    break

        if target_srv is None:
            # Pass C: Explicit full IPv4 or x.y even if not added to managed_servers yet -> still query Prometheus!
            m_full = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", low_core)
            m_short = re.search(r"\b(\d{1,3})\.(\d{1,3})\b", low_core)
            if m_full:
                target_srv = {"id": 0, "name": m_full.group(1), "host": m_full.group(1)}
            elif m_short and 0 <= int(m_short.group(1)) <= 255 and 0 <= int(m_short.group(2)) <= 255:
                target_srv = {"id": 0, "name": f"{m_short.group(1)}.{m_short.group(2)}", "host": f"192.168.{m_short.group(1)}.{m_short.group(2)}"}

        target_host = str((target_srv or {}).get("host") or "192.168.1.133")
        target_label = f"{target_srv['name']} ({target_host})" if target_srv and target_srv.get("name") and target_srv["name"] != target_host else target_host
        asked_temp = bool(re.search(r"\b(?:температур\w*|градус\w*|греется)\b", low_core))

        # 2) Dynamic Home Assistant Glances/sensor check for ANY host (picks up .133 and any future server added to HA!)
        ip_key = target_host.replace(".", "_")
        ha_url = _os.environ.get("HA_URL", "").rstrip("/")
        ha_tok = _os.environ.get("HA_TOKEN", "")
        if ha_url and ha_tok:
            try:
                async with _aio.ClientSession(timeout=_aio.ClientTimeout(total=4)) as sess:
                    async with sess.get(f"{ha_url}/api/states", headers={"Authorization": f"Bearer {ha_tok}"}) as resp:
                        if resp.status == 200:
                            states = await resp.json()
                            smap = {
                                str(s.get("entity_id", "")): s.get("state")
                                for s in states
                                if str(s.get("state", "")) not in ("unavailable", "unknown", "")
                            }
                            pkg_t = smap.get(f"sensor.{ip_key}_package_id_0_temperature")
                            ssd_t = smap.get(f"sensor.{ip_key}_composite_temperature")
                            cpu_u = smap.get(f"sensor.{ip_key}_cpu_usage")
                            mem_u = smap.get(f"sensor.{ip_key}_memory_usage")
                            mem_f = smap.get(f"sensor.{ip_key}_memory_free")
                            mem_used = smap.get(f"sensor.{ip_key}_memory_use")
                            if pkg_t or cpu_u or mem_u:
                                bits: list[str] = []
                                tg_lines: list[str] = [f"🖥 {target_label}"]
                                if pkg_t:
                                    bits.append(f"процессор {pkg_t} °C")
                                    temp_str = f"CPU: {pkg_t} °C" + (f" | SSD: {ssd_t} °C" if ssd_t else "")
                                    tg_lines.append(f"🌡 {temp_str}")
                                elif ssd_t:
                                    tg_lines.append(f"🌡 SSD: {ssd_t} °C")
                                if ssd_t:
                                    bits.append(f"SSD {ssd_t} °C")
                                if cpu_u:
                                    bits.append(f"загрузка ЦП {cpu_u}%")
                                    tg_lines.append(f"⚙️ Загрузка ЦП: {cpu_u}%")
                                if mem_u:
                                    if mem_f and mem_used:
                                        tot_gb = (float(mem_f) + float(mem_used)) / 1024
                                        extra = f" (свободно {float(mem_f) / 1024:.1f} из {tot_gb:.1f} ГБ)"
                                    elif mem_f:
                                        extra = f" (свободно {float(mem_f) / 1024:.1f} ГБ)"
                                    else:
                                        extra = ""
                                    bits.append(f"память {mem_u}%{extra}")
                                    tg_lines.append(f"🧠 Память: {mem_u}%{extra}")
                                out_ha = _ok(
                                    f"Сервер {target_label}: {', '.join(bits)}.",
                                    "server_health_ha",
                                    cont=False,
                                )
                                out_ha["tg_text"] = "\n".join(tg_lines)
                                return out_ha
            except Exception as _e:
                _LOGGER.warning("server_health_ha err: %s", _e)

        # 3) For ANY server (especially .196, .141), query Prometheus read-only first (0 SSH mutations, instant)
        try:
            prom_base = "http://192.168.1.141:9090/api/v1/query?query="
            inst = f"{target_host}:9100"
            queries = {
                "up": f'up{{instance="{inst}"}}',
                "load1": f'node_load1{{instance="{inst}"}}',
                "mem_pct": f'100 * (1 - node_memory_MemAvailable_bytes{{instance="{inst}"}} / node_memory_MemTotal_bytes{{instance="{inst}"}})',
                "mem_free": f'node_memory_MemAvailable_bytes{{instance="{inst}"}} / 1073741824',
                "mem_total": f'node_memory_MemTotal_bytes{{instance="{inst}"}} / 1073741824',
                "disk_pct": f'100 * (1 - node_filesystem_avail_bytes{{instance="{inst}",mountpoint="/"}} / node_filesystem_size_bytes{{instance="{inst}",mountpoint="/"}})',
                "disk_free": f'node_filesystem_avail_bytes{{instance="{inst}",mountpoint="/"}} / 1073741824',
                "disk_total": f'node_filesystem_size_bytes{{instance="{inst}",mountpoint="/"}} / 1073741824',
                "uptime_d": f'(node_time_seconds{{instance="{inst}"}} - node_boot_time_seconds{{instance="{inst}"}}) / 86400',
                "temp": f'node_hwmon_temp_celsius{{instance="{inst}"}}',
            }
            vals: dict[str, float] = {}
            async with _aio.ClientSession(timeout=_aio.ClientTimeout(total=3.5)) as sess:
                for k, q in queries.items():
                    async with sess.get(prom_base + _uparse.quote(q)) as resp:
                        if resp.status == 200:
                            js = await resp.json()
                            res_list = (js.get("data") or {}).get("result") or []
                            if res_list:
                                vals[k] = float(res_list[0]["value"][1])
            if vals:
                bits = []
                tg_lines = [f"🖥 {target_label}"]
                if "up" in vals:
                    bits.append("на связи" if vals["up"] >= 1 else "не отвечает в Prometheus")
                    tg_lines.append("🟢 Статус: на связи" if vals["up"] >= 1 else "🔴 Статус: не отвечает")
                if "temp" in vals:
                    bits.append(f"температура {vals['temp']:.0f} °C")
                    tg_lines.append(f"🌡 Температура: {vals['temp']:.0f} °C")
                elif asked_temp:
                    bits.append("датчики температуры не прокинуты (виртуальная машина)")
                    tg_lines.append("🌡 Температура: датчики не прокинуты (VM)")
                if "load1" in vals:
                    bits.append(f"нагрузка {vals['load1']:.2f}")
                    tg_lines.append(f"⚙️ Нагрузка: {vals['load1']:.2f}")
                if "mem_pct" in vals:
                    if "mem_free" in vals and "mem_total" in vals:
                        extra = f" (свободно {vals['mem_free']:.1f} из {vals['mem_total']:.1f} ГБ)"
                    elif "mem_free" in vals:
                        extra = f" (свободно {vals['mem_free']:.1f} ГБ)"
                    else:
                        extra = ""
                    bits.append(f"память {vals['mem_pct']:.1f}%{extra}")
                    tg_lines.append(f"🧠 Память: {vals['mem_pct']:.1f}%{extra}")
                if "disk_pct" in vals:
                    if "disk_free" in vals and "disk_total" in vals:
                        extra_d = f" (свободно {vals['disk_free']:.1f} из {vals['disk_total']:.1f} ГБ)"
                    elif "disk_free" in vals:
                        extra_d = f" (свободно {vals['disk_free']:.1f} ГБ)"
                    else:
                        extra_d = ""
                    bits.append(f"диск {vals['disk_pct']:.1f}%{extra_d}")
                    tg_lines.append(f"💾 Диск (/): {vals['disk_pct']:.1f}%{extra_d}")
                if "uptime_d" in vals:
                    if vals["uptime_d"] >= 1:
                        d_int = int(round(vals["uptime_d"]))
                        d_word = _plural(d_int, ("день", "дня", "дней"))
                        bits.append(f"аптайм {d_int} {d_word}")
                        tg_lines.append(f"⏱ Аптайм: {d_int} {d_word}")
                    else:
                        h_val = vals["uptime_d"] * 24
                        bits.append(f"аптайм {h_val:.1f} ч")
                        tg_lines.append(f"⏱ Аптайм: {h_val:.1f} ч")
                out_p = _ok(
                    f"Сервер {target_label}: {', '.join(bits).rstrip('.')}.",
                    "server_health_prom",
                    cont=False,
                )
                out_p["tg_text"] = "\n".join(tg_lines)
                return out_p
        except Exception as _e:
            _LOGGER.warning("server_health_prom err (%s): %s", target_host, _e)

        # 4) Fallback: quick read-only SSH status check (no Telegram buttons, no changes)
        if target_srv and int(target_srv.get("id") or 0) > 0:
            s_full = db.get_managed_server_with_secret(int(target_srv["id"]))
            if s_full:
                sr = await run_ssh_command(
                    s_full,
                    "uptime; free -m | awk 'NR==2{printf \"RAM: %.1f%% (свободно %.1f из %.1f ГБ)\\n\", ($3/$2)*100, $7/1024, $2/1024}'; "
                    "df -h / | awk 'NR==2{printf \"Диск: %s (свободно %s из %s)\\n\", $5, $4, $2}'",
                    timeout_sec=6,
                )
                out_s = str(sr.get("output") or "").strip().replace("\n", "; ")
                if out_s:
                    out_sh = _ok(f"Сервер {target_label}: {out_s}.", "server_health_ssh", cont=False)
                    out_sh["tg_text"] = f"🖥 {target_label}\n" + "\n".join(str(sr.get("output") or "").strip().splitlines())
                    return out_sh
        if target_srv is not None:
            out_u = _ok(f"Сервер {target_label} сейчас не отвечает ни в Prometheus, ни по SSH.", "server_health_unreachable", cont=False)
            out_u["tg_text"] = f"🖥 {target_label}\n🔴 Не отвечает ни в Prometheus, ни по SSH."
            return out_u

    # --- PHASE 4: Honest 0-LLM lookup for live web UI / service URL across managed servers ---
    if (
        re.search(
            r"\b(?:на\s+каком\s+(?:адресе|порту|хосте|сервере|ip|айпи)|какой\s+(?:у\s+нас\s+|локальный\s+)?(?:адрес|url|порт|линк)|где\s+(?:жив[её]т|крутится|висит|лежит|работает)|пришли\s+(?:мне\s+)?(?:адрес|ссылку|url|порт)|скинь\s+(?:адрес|ссылку|url))\b",
            low_core,
        )
        and re.search(
            r"\b(графан\w*|графа\b|grafana|кум\w*|аптайм\w*|оптайм\w*|uptime[\s-]?kuma|промете\w*|prometheus|dockge|докдж|ntfy|gotify|filebrowser|vaultwarden|adminer|openspeedtest|cadvisor|portainer|dozzle|frigate|фригейт)\b",
            low_core,
        )
    ):
        from .infra_agent import _tg_send

        svc_aliases = [
            (r"uptime[\s-]?kuma|аптайм|оптайм|кум[аоеу]", "uptime-kuma", "Uptime Kuma", "3001"),
            (r"графан|графа\b|grafana", "grafana", "Grafana", "3000"),
            (r"промете|prometheus", "prometheus", "Prometheus", "9090"),
            (r"dockge|докдж", "dockge", "Dockge", "5001"),
            (r"ntfy", "ntfy", "ntfy", "80"),
            (r"gotify", "gotify", "Gotify", "80"),
            (r"filebrowser", "filebrowser", "FileBrowser", "80"),
            (r"vaultwarden", "vaultwarden", "Vaultwarden", "80"),
            (r"adminer", "adminer", "Adminer", "8080"),
            (r"openspeedtest", "openspeedtest", "OpenSpeedTest", "3000"),
            (r"cadvisor", "cadvisor", "cAdvisor", "8080"),
            (r"portainer", "portainer", "Portainer", "9000"),
            (r"dozzle", "dozzle", "Dozzle", "8080"),
            (r"frigate|фригейт", "frigate", "Frigate", "5000"),
        ]
        target_name, target_label, target_cport = "", "", ""
        for pat, cname, label, cport in svc_aliases:
            if re.search(pat, low_core):
                target_name, target_label, target_cport = cname, label, cport
                break
        if target_name:
            found_urls: list[str] = []
            srvs = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
            for sm in srvs:
                s_full = db.get_managed_server_with_secret(int(sm["id"]))
                if not s_full:
                    continue
                r = await run_ssh_command(
                    s_full,
                    f"docker ps -a --filter name={target_name} --format '{{{{.Names}}}}|{{{{.Ports}}}}|{{{{.Status}}}}' 2>/dev/null | head -n 5",
                    timeout_sec=8,
                )
                for line in str(r.get("output") or "").splitlines():
                    parts = line.split("|")
                    if len(parts) < 3 or target_name not in parts[0].lower():
                        continue
                    pm = re.search(rf"(?:0\.0\.0\.0|::):(\d+)->{re.escape(target_cport)}\b", parts[1])
                    if not pm:
                        pm = re.search(r"(?:0\.0\.0\.0|::):(\d+)->\d+", parts[1])
                    port_str = pm.group(1) if pm else target_cport
                    st_str = parts[2].strip()
                    found_urls.append(f"http://{s_full['host']}:{port_str} ({s_full['name']}, {st_str})")
            if found_urls:
                url_text = f"🌐 {target_label}: " + "; ".join(found_urls)
                want_tg = bool(re.search(r"\b(телеграм\w*|телеге|телегу|тг|telegram)\b", low_core))
                if want_tg or from_tg:
                    await _tg_send(scheduler, url_text)
                reply_txt = (
                    f"{target_label} доступен по адресу {found_urls[0]}."
                    + (" Ссылку также отправил в Telegram." if want_tg and not from_tg else "")
                )
                return _ok(reply_txt, "infra_service_url_lookup", cont=False)
            return _ok(f"Контейнер {target_label} не найден ни на одном из подключённых серверов.", "infra_service_url_lookup", cont=False)

    # --- PHASE 4: List managed SSH servers & real access check (0-LLM, exact DB facts) ---
    if re.search(
        r"\b(?:каким|какие|список|названи\w*)\s+(?:к\s+)?(?:сервер\w*|айпи\w*|ip|хост\w*)|"
        r"доступ\s+к\s+каким\s+сервер\w*|"
        r"(?:в\s+таблице|в\s+базе)\s+.*сервер\w*|"
        r"(?:у\s+тебя\s+)?есть\s+(?:туда\s+|к\s+\S+\s+)?(?:прямой\s+)?доступ\b|"
        r"ты\s+можешь\s+(?:зайти|подключиться)\s+(?:на|к|в)\b",
        low_core,
    ):
        srvs = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
        creds = db.list_infra_creds(include_secrets=False) if hasattr(db, "list_infra_creds") else []
        if not srvs:
            return _ok("В моей таблице пока нет ни одного сохранённого сервера — добавьте во вкладке «Серверы (SSH)».", "devops_servers_list", cont=False)
        items = [f"{s['name']} ({s['host']})" for s in srvs]
        msg = f"Да, у меня есть прямой SSH-доступ к серверам: {', '.join(items)}."
        if creds:
            msg += " Сохранённые доступы к сервисам: " + ", ".join(c["service"] for c in creds) + "."
        msg += " Назови задачу — сразу отправлю план в Telegram."
        return _ok(msg, "devops_servers_list", cont=False)

    # --- PHASE 4: Cancel pending deployment / action confirmation ---
    if re.search(r"\bотмен\w*\s+(?:установк\w*|разв[её]ртыван\w*|депло\w*|подтвержден\w*|операци\w*)\b", low_core):
        cancelled = 0
        try:
            with db._lock:
                cur = db._conn.execute("UPDATE pending_confirmations SET status = 'rejected' WHERE status = 'pending'")
                db._conn.commit()
                cancelled = int(cur.rowcount)
        except Exception:
            pass
        if cancelled > 0:
            return _ok(f"Отменил {cancelled} {_plural(cancelled, ('ожидающий запрос', 'ожидающих запроса', 'ожидающих запросов'))}. Ничего не запускал.", "devops_cancel", cont=False)
        return _ok("Сейчас нет ожидающих запросов на установку или развёртывание.", "devops_cancel", cont=False)

    # --- PHASE 4: Instant 0-LLM FULL Docker containers list (any managed server, zero hallucinations!) ---
    if re.search(
        r"\b(?:список\s+(?:всех\s+)?контейнер\w*|все\s+контейнер\w*|какие\s+контейнер\w*|покажи\s+(?:все\s+)?контейнер\w*|"
        r"пришли\s+(?:список\s+)?(?:всех\s+)?контейнер\w*|скинь\s+(?:список\s+)?(?:всех\s+)?контейнер\w*|"
        r"что\s+(?:установлено|запущено|крутится)\s+в\s+докер\w*|что\s+за\s+контейнер\w*|"
        r"контейнер\w*\s+(?:установлен\w*|запущен\w*|крутят\w*|работают|на\s+сервер\w*|на\s+\.?\d))\b",
        low_core,
    ) and not re.search(r"\b(установ\w+\s+контейнер|разверн\w*|удал\w*|снес\w*|перезапуст\w*|рестарт\w*|добав\w*.*(?:кум|монитор|графан|дашборд)|останов\w*)\b", low_core):
        from .infra_agent import _tg_send

        srvs_all = db.list_managed_servers() if hasattr(db, "list_managed_servers") else []
        srvs_sorted = sorted(srvs_all, key=lambda s: len(str(s.get("name") or "")), reverse=True)

        def _t_ru_lat(s: str) -> str:
            tbl = {
                "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
                "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
                "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
                "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
                "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
            }
            t = "".join(tbl.get(ch, ch) for ch in s.lower())
            t = t.replace("x", "ks").replace("ck", "k").replace("qu", "kw").replace("ph", "f").replace("w", "v").replace("c", "k").replace("y", "i").replace("j", "zh")
            return re.sub(r"\s+", " ", re.sub(r"[_.\-]+", " ", t)).strip()

        target_srv = None
        low_ph = _t_ru_lat(low_core)
        for sm in srvs_sorted:
            host = str(sm.get("host") or "").strip()
            parts = host.split(".")
            last_oct = parts[-1] if parts else ""
            last_two = ".".join(parts[-2:]) if len(parts) >= 2 else host
            if host and (
                host in low_core
                or (last_two and len(last_two) >= 3 and re.search(rf"(?<!\d){re.escape(last_two)}(?!\d)", low_core))
                or (last_oct and len(last_oct) >= 2 and re.search(rf"(?<!\d){re.escape(last_oct)}(?!\d)", low_core))
            ):
                target_srv = sm
                break
        if target_srv is None:
            for sm in srvs_sorted:
                sname = str(sm.get("name") or "").strip().lower()
                if not sname:
                    continue
                sw = re.sub(r"[_.\-]+", " ", sname).strip()
                sl = _t_ru_lat(sname)
                if len(sw) >= 2 and (
                    re.search(rf"(?<![a-zа-я0-9]){re.escape(sw)}(?![a-zа-я0-9])", re.sub(r"[_.\-]+", " ", low_core))
                    or (len(sl) >= 2 and re.search(rf"(?<![a-z0-9]){re.escape(sl)}(?![a-z0-9])", low_ph))
                ):
                    target_srv = sm
                    break
        if target_srv is None:
            # Default to HA (.141) Docker host if no server was explicitly named
            target_srv = next((s for s in srvs_all if str(s.get("host") or "") == "192.168.1.141"), None) or (srvs_all[0] if srvs_all else None)

        rows_run: list[str] = []
        rows_stop: list[str] = []
        srv_label = f"{target_srv['name']} ({target_srv['host']})" if target_srv else "локальный хост"
        ssh_ok = False
        if target_srv and int(target_srv.get("id") or 0) > 0:
            s_full = db.get_managed_server_with_secret(int(target_srv["id"]))
            if s_full:
                sr = await run_ssh_command(
                    s_full,
                    "docker ps -a --format '{{.Names}}|{{.Ports}}|{{.Status}}' 2>/dev/null | sort",
                    timeout_sec=8,
                )
                raw_out = str(sr.get("output") or "").strip()
                if sr.get("ok") and raw_out:
                    ssh_ok = True
                    for ln in raw_out.splitlines():
                        ps = ln.split("|")
                        if len(ps) < 3:
                            continue
                        nm, prt, st = ps[0].strip(), ps[1].strip(), ps[2].strip()
                        pm = re.findall(r"(?:0\.0\.0\.0|::):(\d+)->\d+", prt)
                        p_tag = f" (:{','.join(dict.fromkeys(pm))})" if pm else ""
                        if st.startswith("Up "):
                            rows_run.append(f"• {nm}{p_tag} — {st}")
                        else:
                            rows_stop.append(f"• {nm} — {st}")
                elif sr.get("ok") and not raw_out:
                    ssh_ok = True
        if not ssh_ok:
            ds = await get_local_docker_summary()
            if ds.get("ok"):
                for x in ds.get("running") or []:
                    rows_run.append(f"• {x['name']} — {x.get('status', 'Up')}")
                for x in ds.get("stopped") or []:
                    rows_stop.append(f"• {x['name']} — {x.get('status', 'Exited')}")
                ssh_ok = True

        if not ssh_ok:
            return _ok(f"Не удалось получить список контейнеров на {srv_label} — проверьте, установлен ли Docker.", "docker_containers_list", cont=False)
        total = len(rows_run) + len(rows_stop)
        if total == 0:
            txt_empty = f"🐳 На {srv_label} Docker-контейнеров нет."
            out_e = _ok(txt_empty, "docker_containers_list", cont=False)
            out_e["tg_text"] = txt_empty
            return out_e

        tg_parts = [f"🐳 Контейнеры на {srv_label} — всего {total}:"]
        if rows_run:
            tg_parts.append(f"\n🟢 Работают ({len(rows_run)}):\n" + "\n".join(rows_run))
        if rows_stop:
            tg_parts.append(f"\n⚪ Остановлены ({len(rows_stop)}):\n" + "\n".join(rows_stop))
        tg_card = "\n".join(tg_parts)

        want_tg = bool(re.search(r"\b(телеграм\w*|телеге|телегу|тг|telegram|пришли|скинь)\b", low_core))
        if want_tg and not from_tg:
            await _tg_send(scheduler, tg_card)
        names_preview = ", ".join(r.split(" — ")[0].lstrip("• ").split(" (")[0] for r in rows_run[:8])
        speech = (
            f"На {srv_label} всего {total} {('контейнер' if (total % 10 == 1 and total % 100 != 11) else ('контейнера' if (2 <= total % 10 <= 4 and not 12 <= total % 100 <= 14) else 'контейнеров'))}: работают {len(rows_run)}, остановлены {len(rows_stop)}. "
            + ("Полный список отправил в Telegram." if (want_tg and not from_tg) else f"Основные: {names_preview}.")
        )
        out_c = _ok(speech, "docker_containers_list", cont=False)
        out_c["tg_text"] = tg_card
        return out_c

    # --- PHASE 4: DevOps Docker inspection + TG confirmation for restarts ---
    if re.search(r"\b(?:что\s+упало\s+в\s+докер\w*|статус\s+контейнер\w*|какие\s+контейнеры\s+упали|упавшие\s+контейнеры)\b", low_core):
        ds = await get_local_docker_summary()
        if not ds.get("ok"):
            return _ok(f"Локальный Docker API недоступен: {ds.get('error', 'нет доступа')}.", "devops_status", cont=False)
        stopped = ds["stopped"]
        running = ds["running"]
        if not stopped:
            return _ok(f"Все {len(running)} {_plural(len(running), ('контейнер работает', 'контейнера работают', 'контейнеров работают'))} штатно, упавших нет.", "devops_status", cont=False)
        st_names = ", ".join(x["name"] for x in stopped[:5])
        return _ok(f"Работают {len(running)}, остановлены {len(stopped)}: {st_names}.", "devops_status", cont=False)

    m_restart = re.match(r"^перезапусти\s+контейнер\s+([a-zA-Z0-9_.-]+)", txt, re.IGNORECASE)
    if m_restart:
        cname = m_restart.group(1).strip()
        if not _SAFE_RESTART_RE.match(cname):
            return _ok("Некорректное имя контейнера.", "devops_restart", cont=False)
        tok = secrets.token_hex(4)
        srv = _pick_managed_server(db, low_core)
        summary = f"Перезапустить контейнер {cname}" + (f" на {srv['name']} ({srv['host']})" if srv else "")
        if srv:
            db.create_confirmation(tok, "ssh_cmd", cname, summary, payload={"server_id": srv["id"], "cmd": f"docker restart {cname}"}, ttl_sec=300.0)
        else:
            db.create_confirmation(tok, "docker_restart", cname, summary, ttl_sec=300.0)
        src_lbl = "Telegram" if from_tg else "колонки"
        sent = await send_tg_confirmation(scheduler, tok, f"⚠️ Запрос с {src_lbl}:\n{summary}?")
        if sent:
            msg = f"Запрос на перезапуск {cname} ожидает подтверждения в Telegram." if from_tg else f"Отправил запрос на перезапуск {cname} в Telegram. Подтвердите кнопкой «Да»."
            return _ok(msg, "devops_restart_confirm", cont=False)
        return _ok("Не удалось отправить подтверждение в Telegram — проверьте токен бота.", "devops_restart_confirm", cont=False)

    m_rm = re.match(r"^удали\s+контейнер\s+([a-zA-Z0-9_.-]+)", txt, re.IGNORECASE)
    if m_rm:
        cname = m_rm.group(1).strip()
        if not _SAFE_RESTART_RE.match(cname):
            return _ok("Некорректное имя контейнера.", "devops_remove", cont=False)
        srv = _pick_managed_server(db, low_core)
        if not srv:
            return _ok("Сначала добавьте сервер в веб-панели во вкладке «Серверы (SSH)».", "devops_remove", cont=False)
        tok = secrets.token_hex(4)
        cmd = f"docker rm -f {cname}"
        summary = f"Удалить контейнер {cname} на {srv['name']} ({srv['host']})"
        db.create_confirmation(tok, "ssh_cmd", cname, summary, payload={"server_id": srv["id"], "cmd": cmd}, ttl_sec=300.0)
        sent = await send_tg_confirmation(scheduler, tok, f"🗑 Подтвердите удаление:\n{summary}\nКоманда: `{cmd}`")
        if sent:
            msg = f"Подтвердите удаление {cname} кнопкой в Telegram." if from_tg else f"Отправил запрос на удаление контейнера {cname} в Telegram. Подтвердите кнопкой «Да»."
            return _ok(msg, "devops_remove_confirm", cont=False)
        return _ok("Не удалось отправить подтверждение в Telegram.", "devops_remove_confirm", cont=False)

    m_deploy = re.search(
        r"\b(?:разверн(?:и|уть|ул|ула)|установ(?:и|ить|ил|ила)|подним(?:и|ать|ишь)|поднял|постав(?:ь|ить|ил)|накат(?:и|ить)|закин(?:ь|уть)|запуст(?:и|ить))\s+"
        r"(?:там\s+|тут\s+|туда\s+|у\s+нас\s+|на\s+(?:нашем\s+)?сервер\w*\s+(?:\S+\s+)?|на\s+прод\w*\s+)?"
        r"(?:проект\s+|контейнер\s+|сервис\s+)?(.+?)"
        r"(?:\s+(?:в\s+докер\w*|в\s+docker|через\s+докер\w*|на\s+(?:нашем\s+)?сервер\w*.*|на\s+прод\w*.*|у\s+нас.*|там.*))?$",
        low_core,
    )
    deploy_has_ctx = bool(
        re.search(r"\b(докер\w*|docker|контейнер\w*|сервер\w*|прод\w*|prod)\b", low_core)
    )
    # Never spin up a brand new container when the user asked to add a dashboard/monitor INSIDE an existing app!
    is_inside_app_action = bool(
        re.search(r"\b(дашборд\w*|монитор\w*|в\s+графан\w*|в\s+кум\w*|в\s+аптайм\w*|в\s+промете\w*|в\s+портейнер\w*|в\s+доззл\w*|в\s+докге)\b", low_core)
    )
    if m_deploy and deploy_has_ctx and not is_inside_app_action:
        proj = m_deploy.group(1).strip(" .,!?«»\"'")
        proj = re.sub(r"^(?:новый|этот|проект|контейнер|сервис|на\s+нашем\s+сервере|на\s+сервере|на\s+прод\w*|там|тут|туда)\s+", "", proj).strip(" .,!?«»\"'")
        proj = re.sub(r"\s*,?\s*(?:в\s+докер\w*|в\s+docker|разумеется|пожалуйста)$", "", proj).strip(" .,!?«»\"'")
        # Resolve pronoun/negation/version-update references ("этот проект", "самую последнюю", "его")
        is_pronoun = (not proj) or proj.startswith("не ") or bool(
            re.fullmatch(
                r"(?:не|нет|неправильно|ничего|этот|это|эта|эти|его|её|ее|их|него|неё|нее|проект|контейнер|сервис|там|тут|туда|"
                r"(?:самую\s+)?последн\w*(?:\s+верси\w*)?|нов\w*(?:\s+верси\w*)?|свеж\w*(?:\s+верси\w*)?|актуальн\w*(?:\s+верси\w*)?|обновл[её]нн\w*)",
                proj,
            )
            or re.search(r"\b(?:стар\w+\s+верси\w*|самую\s+последн\w*|последн\w+\s+верси\w*|актуальн\w+\s+верси\w*)\b", low_core)
        )
        if is_pronoun:
            proj = ""
            # First check the most recently approved docker_deploy (e.g. "uptime-kuma")
            try:
                with db._lock:
                    row_dep = db._conn.execute(
                        "SELECT target FROM pending_confirmations WHERE action_type = 'docker_deploy' AND status = 'approved' ORDER BY rowid DESC LIMIT 1"
                    ).fetchone()
                if row_dep and row_dep[0]:
                    proj = str(row_dep[0]).strip()
            except Exception:
                pass
        if is_pronoun and not proj:
            try:
                turns = db.get_recent_turns(max_age_sec=900.0, limit=10)
                for tr in reversed(turns):
                    tt = str(tr.get("text") or "")
                    # Skip our own correction prompt containing 'не'
                    if "для проекта 'не'" in tt or "для Не на" in tt:
                        continue
                    m_prev = re.search(r"\b(?:проект|контейнер|сервис|приложени\w*|такой\s+проект(?:\s*,?\s*как)?|docker-compose\s+для)\s+[«\"']?([a-zA-Zа-яА-Я0-9][a-zA-Zа-яА-Я0-9._\-\s]{1,40}?)[»\"'?.!,]*(?:\s+на\s+сервере|\s|$)", tt, re.IGNORECASE)
                    if m_prev:
                        cand = m_prev.group(1).strip(" .,!?«»\"'")
                        if cand.lower() not in ("не", "нет", "этот", "это", "в", "на", "для", "docker", "докер", "у", "нас", "прод"):
                            proj = cand
                            break
                    # Fallback: known Latin project name mentioned in recent turns
                    m_lat = re.search(r"\b([a-zA-Z][a-zA-Z0-9_-]{2,20}(?:\s+[a-zA-Z][a-zA-Z0-9_-]{2,15})?)\b", tt)
                    if m_lat and m_lat.group(1).lower() not in ("docker", "compose", "server", "prod", "jarvis", "telegram", "home", "assistant", "http", "https", "yaml", "yml"):
                        proj = m_lat.group(1).strip()
                        break
            except Exception:
                pass
        # Cancel any prior pending docker_deploy before replacing with the corrected one
        try:
            with db._lock:
                db._conn.execute("UPDATE pending_confirmations SET status = 'rejected' WHERE status = 'pending' AND action_type = 'docker_deploy'")
                db._conn.commit()
        except Exception:
            pass
        if not proj or len(proj) < 2:
            return _ok("Уточните название проекта или ссылку на GitHub, который нужно развернуть.", "devops_deploy", cont=True)
        srv = _pick_managed_server(db, low_core)
        if not srv:
            note = "Сначала добавьте сервер (IP, логин, пароль) в веб-панели во вкладке «Серверы (SSH)» — и я смогу разворачивать проекты с подтверждением в Telegram."
            if not from_tg:
                await send_tg_confirmation(scheduler, secrets.token_hex(4), f"ℹ️ Для развёртывания «{proj}» добавьте сервер во вкладке «Серверы (SSH)».")
            return _ok(note, "devops_deploy_need_server", cont=False)
        slug = re.sub(r"[^a-z0-9_-]+", "-", proj.lower()).strip("-") or "app"
        # Look up project info via SearXNG + check free ports on target server
        snippets_parts: list[str] = []
        ref_url = ""
        try:
            searx = os.environ.get("SEARXNG_URL", "http://127.0.0.1:8080").rstrip("/")
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=7)) as sess:
                async with sess.get(f"{searx}/search", params={"q": f"{proj} docker-compose.yml official image github", "format": "json"}) as r:
                    if r.status == 200:
                        data = await r.json()
                        for it in (data.get("results") or [])[:4]:
                            if not ref_url and it.get("url"):
                                ref_url = str(it.get("url"))
                            snippets_parts.append(f"- {it.get('title', '')}: {it.get('content', '')[:250]} ({it.get('url', '')})")
        except Exception:
            pass
        used_ports = await _fetch_used_ports(srv)
        # If target server has no Docker installed (e.g. bare Proxmox/Debian host), delegate to infra_agent (apt/systemd)!
        if not re.search(r"\b(докер\w*|docker|контейнер\w*)\b", low_core):
            chk_dk = await run_ssh_command(srv, "command -v docker >/dev/null 2>&1 && echo YES || echo NO", timeout_sec=8)
            if "NO" in str(chk_dk.get("output") or ""):
                return await handle_infra_agent_request(txt, srv, db, scheduler, run_ssh_command, from_tg=from_tg)
        plan = await _plan_docker_compose(proj, "\n".join(snippets_parts), used_ports)
        if not plan or not str(plan.get("compose_yaml") or "").strip():
            q_txt = str((plan or {}).get("question") or f"Уточните официальный Docker-образ или ссылку на GitHub для «{proj}» и нужный порт.")
            await send_tg_confirmation(scheduler, secrets.token_hex(4), f"❓ Для развёртывания «{proj}» на {srv['name']} нужно уточнение:\n{q_txt}")
            if from_tg:
                return _ok(q_txt, "devops_deploy_question", cont=True)
            return _ok(q_txt, "devops_deploy_question", cont=True)

        p_slug = re.sub(r"[^a-z0-9_-]+", "-", str(plan.get("slug") or slug).lower()).strip("-") or slug
        p_title = str(plan.get("title") or proj).strip()
        p_image = str(plan.get("image") or "").strip()
        p_port = int(plan.get("host_port") or 0)
        p_yaml = str(plan.get("compose_yaml") or "").strip()
        p_cfgs = plan.get("config_files") if isinstance(plan.get("config_files"), dict) else {}
        p_notes = str(plan.get("notes") or "").strip()
        p_q = str(plan.get("question") or "").strip()

        tok = secrets.token_hex(4)
        summary = f"Развернуть «{p_title}» ({p_image or p_slug}) на {srv['name']} ({srv['host']}:{p_port})"
        db.create_confirmation(
            tok,
            "docker_deploy",
            p_slug,
            summary,
            payload={
                "server_id": srv["id"],
                "slug": p_slug,
                "host_port": p_port,
                "compose_yaml": p_yaml,
                "config_files": p_cfgs,
            },
            ttl_sec=600.0,
        )
        tg_text = (
            f"🐳 Готов план развёртывания: {p_title}\n"
            f"Сервер: {srv['name']} ({srv['username']}@{srv['host']})\n"
            + (f"Образ: {p_image}\n" if p_image else "")
            + (f"Порт веб-интерфейса: http://{srv['host']}:{p_port}\n" if p_port > 0 else "")
            + (f"Источник: {ref_url}\n" if ref_url else "")
            + (f"\n📄 docker-compose.yml:\n```\n{p_yaml[:1100]}\n```\n" if p_yaml else "")
            + (f"\n❓ Уточнение: {p_q}\n" if p_q else "")
            + "\nНажмите «Да, выполнить», чтобы записать файл и запустить `docker compose up -d`."
        )
        await send_tg_confirmation(scheduler, tok, tg_text)
        if from_tg:
            return _ok(f"Подготовил docker-compose.yml для «{p_title}» (порт {p_port}). Карточка с кнопками в Telegram.", "devops_deploy_confirm", cont=False)
        spoken = f"Подготовил docker-compose для {p_title} на сервере {srv['name']}" + (f", порт {p_port}." if p_port > 0 else ".")
        if p_q:
            spoken += f" Уточнение: {p_q}"
        spoken += " План и кнопки подтверждения уже в Telegram — нажмите «Да», и я всё подниму."
        return _ok(spoken, "devops_deploy_confirm", cont=False)

    # --- PHASE 4: Explicit request to trigger Telegram credential wizard ---
    if re.search(r"\b(?:запроси|спроси|возьми)\s+(?:у\s+меня\s+)?(?:логин|пароль|ключ\w*|апи|api|доступ\w*|креды)\b", low_core):
        from .infra_agent import _guess_service_from_goal, get_last_infra_goal, start_cred_wizard

        svc_key, svc_label = _guess_service_from_goal(txt)
        ref_goal = txt
        if svc_key == "service":
            ref_goal = get_last_infra_goal("", db=db)
            if not ref_goal or _guess_service_from_goal(ref_goal)[0] == "service":
                try:
                    for tr in reversed(db.get_recent_turns(max_age_sec=900.0, limit=12)):
                        tt = str(tr.get("text") or "")
                        if re.search(r"uptime|аптайм|оптайм|кум|grafana|графан|grafan|графе|portainer|frigate|home\s*assistant", tt, re.IGNORECASE):
                            ref_goal = tt
                            break
                except Exception:
                    pass
            svc_key, svc_label = _guess_service_from_goal(ref_goal or "service")
        srv = _pick_managed_server(db, (ref_goal or low_core).lower())
        await start_cred_wizard(db, scheduler, svc_key, svc_label, int((srv or {}).get("id") or 0), ref_goal or txt)
        return _ok(f"Уже отправил запрос логина для «{svc_label}» в Telegram.", "infra_cred_wizard_manual", cont=False)

    # --- PHASE 4b: Unified DeepSeek tool-calling DevOps agent (handles ANY novel infra/server/docker/monitoring question!) ---
    from .devops_agent import run_devops_agent, should_route_to_devops

    if should_route_to_devops(low_core, db=db):
        dv_res = await run_devops_agent(txt, db, scheduler, run_ssh_command, from_tg=from_tg)
        if dv_res is not None:
            return dv_res

    # --- PHASE 4c: Fallback autonomous infrastructure task planner (if DeepSeek unavailable) ---
    from .infra_agent import classify_infra_intent

    if is_infra_task_intent(low_core, db=db) or await classify_infra_intent(low_core, db=db):
        srv = _pick_managed_server(db, low_core)
        if not srv:
            note = "Сначала добавьте сервер (IP, логин, пароль) во вкладке «Серверы (SSH)» веб-панели."
            return _ok(note, "infra_agent_need_server", cont=False)
        return await handle_infra_agent_request(txt, srv, db, scheduler, run_ssh_command, from_tg=from_tg)

    # --- PHASE 5: Home event digest ---
    if re.search(r"(?:что\s+(?:происходило|было)\s+дома|дайджест\s+(?:событий|дома)|пока\s+меня\s+не\s+было)", low_core):
        return _ok(build_home_digest(db), "home_digest", cont=False)

    return None
