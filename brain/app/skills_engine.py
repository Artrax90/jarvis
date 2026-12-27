"""Sandboxed self-coding skill engine for Jarvis Brain."""

import ast
import asyncio
from datetime import datetime
import json
import logging
import os
import re
import sys

import aiohttp

from .db import JarvisDB
from .memory_ai import llm_generate_text

_LOGGER = logging.getLogger("jarvis_brain.skills")

SKILLS_DIR = os.environ.get("SKILLS_DIR", "/data/skills")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_PROXY = os.environ.get("GEMINI_PROXY", "http://127.0.0.1:10809").strip()
FLASH_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent?key={GEMINI_API_KEY}"

ALLOWED_IMPORTS = {
    "math",
    "random",
    "datetime",
    "time",
    "calendar",
    "json",
    "re",
    "statistics",
    "decimal",
    "fractions",
    "itertools",
    "functools",
    "collections",
    "hashlib",
    "base64",
    "urllib",
    "urllib.request",
    "urllib.parse",
    "urllib.error",
    "xml.etree.ElementTree",
}

FORBIDDEN_NAMES = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "memoryview",
    "exit",
    "quit",
}

FORBIDDEN_ATTRS = {
    "__subclasses__",
    "__globals__",
    "__builtins__",
    "__import__",
    "__code__",
    "__closure__",
    "__dict__",
    "system",
    "popen",
    "spawn",
}

_RUNNER_STUB = r"""
import json, sys, traceback
payload = json.loads(sys.stdin.read())
ns = {}
try:
    exec(compile(payload["code"], "<jarvis_skill>", "exec"), ns, ns)
    fn = ns.get("run")
    if not callable(fn):
        raise ValueError("Skill missing callable run(query, context)")
    res = fn(payload["query"], payload.get("context") or {})
    if res is None:
        raise ValueError("Skill returned None")
    print(json.dumps({"ok": True, "result": str(res)}, ensure_ascii=False))
except Exception as e:
    print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
    sys.exit(1)
"""


def audit_skill_ast(code: str) -> tuple[bool, str]:
    """Static AST security check for LLM-generated Python skills."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return False, f"SyntaxError line {e.lineno}: {e.msg}"

    has_run = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "run":
            has_run = True
        elif isinstance(node, ast.Import):
            for alias in node.names:
                mod = alias.name
                top = mod.split(".", 1)[0]
                if mod not in ALLOWED_IMPORTS and top not in ALLOWED_IMPORTS:
                    return False, f"Forbidden import: {mod}"
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            top = mod.split(".", 1)[0]
            if mod not in ALLOWED_IMPORTS and top not in ALLOWED_IMPORTS:
                return False, f"Forbidden import from: {mod}"
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES:
                return False, f"Forbidden symbol: {node.id}"
        elif isinstance(node, ast.Attribute):
            if node.attr in FORBIDDEN_ATTRS:
                return False, f"Forbidden attribute: {node.attr}"

    if not has_run:
        return False, "Missing def run(query: str, context: dict) -> str"
    return True, "OK"


async def run_skill_sandboxed(
    code: str,
    query: str,
    context: dict | None = None,
    timeout_sec: float = 6.0,
) -> tuple[bool, str]:
    """Execute validated skill code inside an isolated subprocess without secret env vars."""
    ok_ast, ast_msg = audit_skill_ast(code)
    if not ok_ast:
        return False, ast_msg

    clean_env = {
        "TZ": os.environ.get("TZ", "Europe/Moscow"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
    }
    payload_bytes = json.dumps(
        {"code": code, "query": query, "context": context or {}},
        ensure_ascii=False,
    ).encode("utf-8")

    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        _RUNNER_STUB,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=clean_env,
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            proc.communicate(payload_bytes),
            timeout=timeout_sec,
        )
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except Exception:
            pass
        return False, f"Timeout after {timeout_sec}s"

    out_txt = stdout_b.decode("utf-8", "replace").strip()
    if out_txt:
        last_line = out_txt.splitlines()[-1]
        try:
            parsed = json.loads(last_line)
            if parsed.get("ok"):
                return True, str(parsed.get("result", "")).strip()
            return False, str(parsed.get("error", "Unknown skill error"))
        except json.JSONDecodeError:
            pass
    err_txt = stderr_b.decode("utf-8", "replace").strip()
    return False, err_txt[:300] or f"Exit code {proc.returncode}"


def save_skill_file(slug: str, code: str) -> str:
    os.makedirs(SKILLS_DIR, exist_ok=True)
    safe_slug = re.sub(r"[^a-z0-9_]", "_", slug.lower()).strip("_") or "custom_skill"
    path = os.path.join(SKILLS_DIR, f"{safe_slug}.py")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(code.rstrip() + "\n")
    return path


def delete_skill_file(slug: str) -> None:
    safe_slug = re.sub(r"[^a-z0-9_]", "_", slug.lower()).strip("_")
    path = os.path.join(SKILLS_DIR, f"{safe_slug}.py")
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def _parse_json_obj(raw: str) -> dict | None:
    txt = raw.strip()
    m = re.search(r"\{.*\}", txt, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


async def _call_gemini_skill_author(spec_text: str, prev_error: str = "") -> dict | None:
    err_hint = f"\nПредыдущая попытка не прошла проверку: {prev_error}. Исправь код строго." if prev_error else ""
    prompt = (
        "Ты — инженер саморасширяемой системы Джарвис. Пользователь просит добавить новый навык (или обновить существующий) на Python.\n"
        f"Запрос: «{spec_text}»{err_hint}\n\n"
        "Сгенерируй ОДИН JSON-объект (без пояснений вокруг) с полями:\n"
        '- "slug": короткий латинский id snake_case (например days_to_new_year)\n'
        '- "title": короткое русское название (2-4 слова)\n'
        '- "description": что делает навык в 1 предложении\n'
        '- "triggers": список 3-6 коротких русских фраз-триггеров в нижнем регистре, по которым пользователь будет вызывать этот навык голосом\n'
        '- "test_query": пример реального голосового запроса для автотеста\n'
        '- "code": валидный Python 3 модуль с функцией `def run(query: str, context: dict) -> str:`\n\n'
        "Жёсткие требования к `code`:\n"
        "1) Импортируй ТОЛЬКО безопасные стандартные модули (datetime, time, calendar, math, random, json, re, statistics, urllib.request, urllib.parse, urllib.error).\n"
        "2) ЗАПРЕЩЕНЫ os, sys, subprocess, pathlib, socket, open, eval, exec, compile, getattr.\n"
        "3) Функция `run(query, context)` ДОЛЖНА возвращать короткий естественный русский текст для озвучки голосом (без markdown, звёздочек, списков).\n"
        "4) Если используется сеть через urllib.request, обязательно ставь timeout=15 и обрабатывай исключения.\n"
        "5) `context` содержит `now_iso` (текущее локальное время строкой), `user_text` и `is_test` (bool: True во время автотеста, не спамь в Telegram при `context.get('is_test')`).\n"
        "6) При необходимости навык может обращаться по HTTP к локальным сервисам Джарвиса:\n"
        "   - Распознать музыку в комнате (Shazam с микрофона колонки; mode='instant' для буфера последних 9 сек, 'listen' для нового прослушивания, 'auto' по умолчанию): POST http://127.0.0.1:8787/media/recognize_music с JSON {\"query\": query, \"mode\": \"auto\", \"is_test\": bool(context.get(\"is_test\"))} -> вернёт {\"ok\": True, \"speech\": \"...\"}\n"
        "   - Получить состояния устройств и датчиков Home Assistant: GET http://127.0.0.1:8787/ha/states (или ?domain=sensor&prefix=light.wled)\n"
        "   - Вызвать сервис Home Assistant (свет, розетки, шторы, климат, WLED, медиаплееры): POST http://127.0.0.1:8787/ha/service с JSON {\"domain\": \"light\", \"service\": \"turn_on\", \"data\": {\"entity_id\": \"light.wled\", \"brightness_pct\": 60}, \"is_test\": bool(context.get(\"is_test\"))}\n"
        "   - Нарисовать картинку и отправить в Telegram: POST http://127.0.0.1:8787/media/imagine с JSON {\"prompt\": \"...\", \"caption\": \"...\", \"dry_run\": bool(context.get(\"is_test\"))}\n"
        "   - Отправить сообщение в Telegram: POST http://127.0.0.1:8787/telegram/send с JSON {\"text\": \"...\"} (только если not context.get(\"is_test\"))\n"
        "   - Покупки / расходы / база знаний / наблюдатели / интеграции / Docker:\n"
        "     GET/POST http://127.0.0.1:8787/api/ui/shopping, /api/ui/expenses, /api/ui/knowledge?q=..., /api/ui/watchers, /api/ui/integrations, GET /api/ui/devops/docker\n"
        "   - Поиск в интернете (SearXNG): GET http://127.0.0.1:8080/search?q=<urlencode>&format=json\n"
        "7) Если у устройства/сервиса есть прямой HTTP/JSON REST API в локальной сети (например, WLED http://192.168.1.150/json/state с `psave` для сохранения реальных пресетов, роутер, камера, умная розетка, любой внешний API) — обращайся к нему НАПРЯМУЮ через urllib.request, НЕ ограничивайся только /ha/service и НЕ пиши заглушки."
    )
    raw = await llm_generate_text(prompt, json_mode=True, max_tokens=1400, temperature=0.25, timeout_sec=20.0)
    return _parse_json_obj(raw) if raw else None


async def create_skill_from_prompt(
    spec_text: str,
    db: JarvisDB,
    notify_telegram=None,
) -> tuple[bool, str, dict | None]:
    """Generate, AST-audit, sandbox-test, persist, and notify about a new Python skill."""
    last_err = ""
    spec_clean = re.sub(
        r"^(?:пожалуйста\s+|джарвис\s+)?(?:напиши|создай|добавь|сделай|сгенерируй)\s+(?:себе\s+|новый\s+|новое\s+|новую\s+)*(?:навык|скилл|умени[ея]|способност[ьи]|функци[юя]|модул[ья])\s*",
        "",
        spec_text.strip(),
        flags=re.IGNORECASE,
    ).strip(" :.-")
    spec_clean = re.sub(r"^(?:научись\s+)", "", spec_clean, flags=re.IGNORECASE).strip()
    if len(spec_clean) < 4:
        return False, "Уточните, какой именно навык нужно создать?", None

    for attempt in range(2):
        obj = await _call_gemini_skill_author(spec_clean, prev_error=last_err)
        if not obj or not obj.get("code") or not obj.get("slug"):
            last_err = "Gemini did not return valid skill JSON"
            continue

        code = str(obj["code"]).strip()
        slug = re.sub(r"[^a-z0-9_]", "_", str(obj["slug"]).lower()).strip("_") or "skill"
        title = str(obj.get("title") or slug).strip()
        desc = str(obj.get("description") or spec_clean).strip()
        triggers = [str(t).lower().strip(" .!?") for t in (obj.get("triggers") or []) if str(t).strip()]
        if not triggers:
            triggers = [spec_clean.lower()[:40]]
        test_q = str(obj.get("test_query") or triggers[0]).strip()

        ok_ast, ast_msg = audit_skill_ast(code)
        if not ok_ast:
            last_err = ast_msg
            _LOGGER.warning("Skill AST rejected (%s) on attempt %d: %s", slug, attempt + 1, ast_msg)
            continue

        ctx = {"now_iso": datetime.now().isoformat(timespec="seconds"), "user_text": test_q, "is_test": True}
        ok_run, run_out = await run_skill_sandboxed(code, test_q, ctx, timeout_sec=8.0)
        if not ok_run or not run_out:
            last_err = f"Smoke test failed: {run_out}"
            _LOGGER.warning("Skill smoke test failed (%s) on attempt %d: %s", slug, attempt + 1, run_out)
            continue

        file_path = save_skill_file(slug, code)
        # Approval gate (Ada-SI inspired): save disabled until user approves via Telegram button or Web UI
        require_approval = bool(notify_telegram)
        skill_id = db.upsert_skill(slug, title, desc, triggers, code, last_test_output=run_out, enabled=(0 if require_approval else 1))
        saved = db.get_skill_by_id(skill_id)
        _LOGGER.info("Self-coded skill staged (approval=%s): %s (%s) -> %s", require_approval, slug, file_path, run_out[:80])

        if notify_telegram:
            preview = code if len(code) <= 1400 else code[:1400] + "\n# ..."
            tg_msg = (
                f"🧠 Новый навык ждёт одобрения: «{title}» (`{slug}`)\n"
                f"Триггеры: {', '.join(triggers[:5])}\n"
                f"Автотест («{test_q}»): {run_out}\n\n"
                f"```python\n{preview}\n```"
            )
            markup = {
                "inline_keyboard": [
                    [
                        {"text": f"✅ Включить #{skill_id}", "callback_data": f"j:sk_ok:{skill_id}"},
                        {"text": f"🗑 Отклонить #{skill_id}", "callback_data": f"j:sk_del:{skill_id}"},
                    ]
                ]
            }
            try:
                asyncio.create_task(notify_telegram(tg_msg, markup))
            except TypeError:
                asyncio.create_task(notify_telegram(tg_msg))

        return (
            True,
            f"Навык «{title}» написан и прошёл проверку в песочнице. Отправил код в Telegram на подтверждение — нажмите «Включить», и он сразу активируется.",
            saved,
        )

    return False, f"Не удалось безопасно собрать навык: {last_err or 'ошибка генерации'}.", None


_SKIP_SKILL_MATCH_RE = re.compile(
    r"^(?:стоп|хватит|отбой|пауза|тише|громче|включи\s+свет|выключи\s+свет|"
    r"таймер|будильник|напомни|запомни)\b",
    re.IGNORECASE,
)

_META_SKILL_FEEDBACK_RE = re.compile(
    r"\b(?:навык\w*|скилл\w*|умени\w*|код\w*|ошибк\w*|проблем\w*|перепиш\w*|исправ\w*|почин\w*|"
    r"криво|некорректн\w*|не\s+работа\w*|как\s+(?:он|это)\s+работа\w*|почему\s+ты|"
    r"ты\s+же\s+(?:написал|сделал)|слушай\s+меня|давай\s+так|когда\s+я\s+(?:у\s+тебя|тебе)\s+буду)\b",
    re.IGNORECASE,
)


def _tokenize_ru(text: str) -> set[str]:
    words = re.findall(r"[a-zа-яё0-9]+", text.lower().replace("ё", "е"))
    return {w[:5] if len(w) >= 6 else w for w in words if len(w) >= 2}


def find_matching_skill(text_low: str, db: JarvisDB) -> dict | None:
    """Find best matching active skill by phrase substring or token overlap."""
    q = text_low.lower().replace("ё", "е").strip(" .!?")
    if len(q) < 4 or _SKIP_SKILL_MATCH_RE.match(q) or _META_SKILL_FEEDBACK_RE.search(q):
        return None
    q_toks = _tokenize_ru(q)
    if not q_toks:
        return None

    best_skill: dict | None = None
    best_score = 0.0
    for sk in db.list_skills(only_enabled=True):
        triggers = sk.get("triggers") or []
        for trig in triggers:
            tr = str(trig).lower().replace("ё", "е").strip(" .!?")
            if not tr:
                continue
            if tr == q:
                return sk
            if len(tr) >= 6 and tr in q:
                sc = 0.95
                if sc > best_score:
                    best_score = sc
                    best_skill = sk
                continue
            tr_toks = _tokenize_ru(tr)
            if not tr_toks:
                continue
            overlap = len(q_toks & tr_toks)
            ratio = overlap / max(1, len(tr_toks))
            if overlap >= 2 and ratio >= 0.72 and ratio > best_score:
                best_score = ratio
                best_skill = sk

    return best_skill


async def _execute_loaded_skill(sk: dict, text_raw: str, db: JarvisDB) -> tuple[bool, str]:
    ctx = {"now_iso": datetime.now().isoformat(timespec="seconds"), "user_text": text_raw, "is_test": False}
    ok, res = await run_skill_sandboxed(sk["code"], text_raw, ctx, timeout_sec=18.0)
    if ok and res:
        db.increment_skill_hit(sk["id"])
        return True, res
    _LOGGER.warning("Skill %s runtime error: %s", sk["slug"], res)
    return False, res or "Ошибка выполнения навыка"


async def execute_skill_by_ref(skill_ref: str, query: str, db: JarvisDB) -> tuple[bool, str, dict | None]:
    """Resolve an active skill by id, slug, or title and execute it in sandbox."""
    ref = str(skill_ref or "").strip().lower()
    if not ref:
        return False, "Не указан навык.", None
    skills = db.list_skills(only_enabled=True)
    target = None
    for sk in skills:
        if str(sk["id"]) == ref or sk["slug"].lower() == ref:
            target = sk
            break
    if not target:
        for sk in skills:
            if ref in sk["title"].lower() or ref in sk["slug"].lower():
                target = sk
                break
    if not target:
        return False, f"Активный навык «{skill_ref}» не найден.", None
    ok, res = await _execute_loaded_skill(target, query, db)
    return ok, res, target


async def match_and_execute_skill(text_raw: str, text_low: str, db: JarvisDB) -> tuple[str, dict] | None:
    """Match an enabled custom skill and run it inside the sandbox."""
    sk = find_matching_skill(text_low, db)
    if not sk:
        return None
    ok, res = await _execute_loaded_skill(sk, text_raw, db)
    if ok and res:
        return res, sk
    return None
