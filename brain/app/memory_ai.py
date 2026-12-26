"""Background AI memory extraction, semantic RAG embeddings, and profile maintenance."""

import asyncio
from collections import OrderedDict
import json
import logging
import os
import re
import time

import aiohttp

from .db import JarvisDB

_LOGGER = logging.getLogger("jarvis_brain.memory_ai")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_PROXY = os.environ.get("GEMINI_PROXY", "http://127.0.0.1:10809").strip()
EMBED_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:embedContent?key={GEMINI_API_KEY}"
FLASH_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={GEMINI_API_KEY}"
FLASH_FALLBACK_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent?key={GEMINI_API_KEY}"

DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_URL = os.environ.get("DEEPSEEK_URL", "https://api.deepseek.com/v1/chat/completions").strip()
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat").strip()
OLLAMA_CHAT_URL = os.environ.get("OLLAMA_CHAT_URL", "http://127.0.0.1:11434/api/chat").strip()
OLLAMA_FALLBACK_MODEL = os.environ.get("OLLAMA_FALLBACK_MODEL", "jarvis-qwen3b:latest").strip()

_EMB_CACHE: OrderedDict[str, list[float]] = OrderedDict()

_TRIVIAL_CMD_RE = re.compile(
    r"^(?:стоп|хватит|отбой|пауза|дальше|продолжай|тише|громче|"
    r"(?:включи|выключи|отключи|поставь|убавь|прибавь)\s+"
    r"(?:свет|подсветку|ночник|телевизор|увлажнитель|кондиционер|радио|музыку|громкость|таймер)\b.*)$",
    re.IGNORECASE,
)


async def embed_text(text: str, timeout_sec: float = 0.85, output_dim: int = 768) -> list[float] | None:
    """Compute a normalized semantic embedding via Gemini gemini-embedding-001 with tight timeout."""
    if not GEMINI_API_KEY:
        return None
    key = text.strip().lower()[:300]
    if not key:
        return None
    if key in _EMB_CACHE:
        _EMB_CACHE.move_to_end(key)
        return _EMB_CACHE[key]

    payload = {
        "model": "models/gemini-embedding-001",
        "content": {"parts": [{"text": text.strip()[:1200]}]},
        "outputDimensionality": output_dim,
    }
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    connector = aiohttp.TCPConnector(force_close=True)
    try:
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
            async with session.post(
                EMBED_URL,
                json=payload,
                proxy=GEMINI_PROXY or None,
                headers={"Content-Type": "application/json", "Connection": "close"},
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    vals = data.get("embedding", {}).get("values")
                    if isinstance(vals, list) and vals:
                        _EMB_CACHE[key] = vals
                        if len(_EMB_CACHE) > 128:
                            _EMB_CACHE.popitem(last=False)
                        return vals
    except Exception as e:
        _LOGGER.debug("embed_text fallback (%s): %s", type(e).__name__, e)
    return None


async def enrich_manual_memory(mem_id: int, fact: str, db: JarvisDB) -> None:
    """Attach semantic embedding to a manually added memory in the background."""
    emb = await embed_text(fact, timeout_sec=4.0)
    if emb:
        db.update_memory(mem_id, embedding=emb)


def _should_extract_facts(user_text: str) -> bool:
    t = user_text.strip()
    if len(t) < 6 or len(t.split()) < 2:
        return False
    if _TRIVIAL_CMD_RE.match(t):
        return False
    return True


def _parse_json_block(raw: str) -> dict | None:
    txt = raw.strip()
    m = re.search(r"\{.*\}", txt, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


_GEMINI_429_UNTIL: dict[str, float] = {}
_GEMINI_UTILITY_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
)


async def llm_generate_text(
    prompt: str,
    *,
    json_mode: bool = False,
    max_tokens: int = 400,
    temperature: float = 0.2,
    timeout_sec: float = 10.0,
    gemini_key_override: str | None = None,
    proxy_override: str | None = None,
) -> str | None:
    """Shared 3-tier LLM chain for background/utility tasks: 1. Gemini -> 2. DeepSeek -> 3. Local Ollama."""
    gem_key = (gemini_key_override or GEMINI_API_KEY).strip()
    proxy = (proxy_override if proxy_override is not None else GEMINI_PROXY).strip() or None
    timeout = aiohttp.ClientTimeout(total=timeout_sec)
    connector = aiohttp.TCPConnector(force_close=True)

    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        # 1. Google Gemini (with per-model 429 cooldown so exhausted quotas fail over in 0ms)
        if gem_key:
            now_m = time.monotonic()
            for model_name in _GEMINI_UTILITY_MODELS:
                if _GEMINI_429_UNTIL.get(model_name, 0.0) > now_m:
                    continue
                eff_max = max(max_tokens, 2048) if (json_mode and "lite" not in model_name) else max_tokens
                gen_cfg: dict = {"maxOutputTokens": eff_max, "temperature": temperature}
                if json_mode:
                    gen_cfg["responseMimeType"] = "application/json"
                payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": gen_cfg}
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={gem_key}"
                try:
                    async with session.post(
                        url,
                        json=payload,
                        proxy=proxy,
                        headers={"Content-Type": "application/json", "Connection": "close"},
                    ) as resp:
                        if resp.status == 429:
                            _GEMINI_429_UNTIL[model_name] = time.monotonic() + 180.0
                            _LOGGER.warning("Gemini (%s) hit 429 quota, cooling down 180s and falling over", model_name)
                            continue
                        if resp.status == 200:
                            data = await resp.json()
                            parts = (data.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
                            txt = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                            if txt:
                                return txt
                except Exception as e:
                    _LOGGER.debug("Gemini (%s) utility call fallback: %s", model_name, e)

        # 2. DeepSeek API
        if DEEPSEEK_API_KEY:
            ds_body: dict = {
                "model": DEEPSEEK_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            if json_mode:
                ds_body["response_format"] = {"type": "json_object"}
            try:
                async with session.post(
                    DEEPSEEK_URL,
                    json=ds_body,
                    headers={
                        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                        "Content-Type": "application/json",
                        "Connection": "close",
                    },
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        txt = str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                        if txt:
                            _LOGGER.info("DeepSeek (%s) handled utility LLM task", DEEPSEEK_MODEL)
                            return txt
                    else:
                        _LOGGER.warning("DeepSeek utility call HTTP %s: %s", resp.status, (await resp.text())[:150])
            except Exception as e:
                _LOGGER.warning("DeepSeek utility call error: %s", e)

        # 3. Local Ollama
        oll_body: dict = {
            "model": OLLAMA_FALLBACK_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        }
        if json_mode:
            oll_body["format"] = "json"
        try:
            async with session.post(OLLAMA_CHAT_URL, json=oll_body, timeout=aiohttp.ClientTimeout(total=18.0)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    txt = str((data.get("message") or {}).get("content") or "").strip()
                    if txt:
                        _LOGGER.info("Local Ollama (%s) handled utility LLM task", OLLAMA_FALLBACK_MODEL)
                        return txt
        except Exception as e:
            _LOGGER.warning("Local Ollama utility call error: %s", e)

    return None


async def extract_and_store_memory(
    user_text: str,
    assistant_text: str,
    db: JarvisDB,
    allow_turn: bool = True,
    allow_extract: bool = True,
    on_saved_cb=None,
) -> None:
    """Save recent turn immediately and run background LLM memory extraction + RAG embedding."""
    u_clean = user_text.strip()
    a_clean = assistant_text.strip()
    if not u_clean or not allow_turn:
        return

    # 1. Always update sliding short-term conversation buffer (cross-session memory)
    if not re.fullmatch(r"(?:стоп|хватит|отбой|ок|хорошо|ладно|спасибо)[!?.]*", u_clean.lower()):
        db.add_turn("user", u_clean)
        if a_clean and len(a_clean) >= 2:
            db.add_turn("model", a_clean)

    # 2. Extract durable user facts/preferences only on meaningful conversational turns by owner/family
    if not allow_extract or not _should_extract_facts(u_clean):
        return

    profile_rows = db.list_profile()
    mem_rows = db.list_memories()[:20]
    prof_str = "\n".join(f"- {p['key_name']} ({p['category']}): {p['value_text']}" for p in profile_rows) or "(пусто)"
    mem_str = "\n".join(f"- id={m['id']}: {m['fact']}" for m in mem_rows) or "(пусто)"

    prompt = (
        "Ты — модуль долговременной памяти домашнего ассистента Джарвис.\n"
        "Проанализируй последнюю реплику пользователя и извлеки ТОЛЬКО реальные, устойчивые или полезные на будущее факты О САМОМ ПОЛЬЗОВАТЕЛЕ.\n"
        "КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО сохранять технические утверждения из ответа Джарвиса (какие контейнеры, БД, сервисы, порты или параметры установлены на сервере) — извлекай факты ТОЛЬКО из слов пользователя!\n"
        "НЕ сохраняй одноразовые команды («включи свет», «погода сегодня»), пустую болтовню и то, что уже точно есть в профиле/памяти.\n\n"
        f"[Текущий профиль]:\n{prof_str}\n\n"
        f"[Последние факты (memories)]:\n{mem_str}\n\n"
        f"[Диалог]:\nПользователь: {u_clean}\nДжарвис: {a_clean[:500]}\n\n"
        "Верни СТРОГО JSON (без markdown) по схеме:\n"
        "{\n"
        '  "profile_updates": [{"key": "латинский_ключ_например_city_name_pet_music_hobby_food", "category": "identity|home|preferences|people|plans", "value": "краткое значение"}],\n'
        '  "add_facts": [{"fact": "Факт о пользователе на русском (например: Не любит кинзу; Болеет за Локомотив; Планирует поездку к стоматологу завтра утром)", "tags": "ключевые слова и синонимы через пробел", "importance": 1, "replaces_id": null}],\n'
        '  "forget_ids": []\n'
        "}\n"
        "Если запоминать нечего — верни {\"profile_updates\": [], \"add_facts\": [], \"forget_ids\": []}."
    )

    u_low = u_clean.lower()
    # Skip auto-memory pollution on plain playback requests ("включи ...", "поставь ..."),
    # unless the user explicitly asks to remember something or states a preference.
    if re.search(r"\b(?:включи|поставь|запусти|сыграй|вруби)\b", u_low) and not re.search(
        r"\b(?:запомни|любим\w*|обожаю|нравится|я\s+слушаю)\b",
        u_low,
    ):
        if re.search(r"(?:youtube\s+music|радио|включаю\s+на|продолжаю:)", a_clean.lower()):
            return

    raw_txt = await llm_generate_text(prompt, json_mode=True, max_tokens=350, temperature=0.1, timeout_sec=8.0)
    parsed: dict | None = _parse_json_block(raw_txt) if raw_txt else None

    if not parsed:
        return

    # 3. Apply forget / profile updates / new semantic RAG facts
    for fid in parsed.get("forget_ids") or []:
        if isinstance(fid, int):
            db.delete_memory_by_id(fid)

    for pu in parsed.get("profile_updates") or []:
        if isinstance(pu, dict) and pu.get("key") and pu.get("value"):
            db.upsert_profile(str(pu["key"]), str(pu.get("category") or "general"), str(pu["value"]))
            _LOGGER.info("Profile updated: %s = %s", pu["key"], pu["value"])

    saved_any = False
    for af in parsed.get("add_facts") or []:
        if not isinstance(af, dict):
            continue
        fact_txt = str(af.get("fact") or "").strip()
        if len(fact_txt) < 4:
            continue
        tags_txt = str(af.get("tags") or "").strip()
        imp = int(af.get("importance") or 1)
        rep_id = af.get("replaces_id")
        emb = await embed_text(f"{fact_txt} {tags_txt}".strip(), timeout_sec=4.0)
        if isinstance(rep_id, int):
            db.update_memory(rep_id, fact=fact_txt, tags=tags_txt, embedding=emb)
            _LOGGER.info("Memory replaced #%s: %s", rep_id, fact_txt)
        else:
            mid = db.add_memory(fact_txt, tags=tags_txt, embedding=emb, importance=imp)
            _LOGGER.info("Memory added #%s (emb=%s): %s", mid, bool(emb), fact_txt)
        saved_any = True

    if saved_any and on_saved_cb is not None:
        try:
            res_cb = on_saved_cb()
            if asyncio.iscoroutine(res_cb):
                await res_cb
        except Exception:
            pass


async def consolidate_memories(db: JarvisDB) -> dict:
    """Nightly cleanup: merge duplicates and remove obsolete/TV-noise facts via LLM chain."""
    rows = db.list_memories()
    if len(rows) < 8:
        return {"skipped": True, "count": len(rows)}

    mem_dump = "\n".join(f"- id={m['id']}: {m['fact']}" for m in rows[:80])
    prompt = (
        "Ты — ночной модуль консолидации памяти домашнего ассистента Джарвис.\n"
        "Просмотри сохранённые факты о владельце/доме и найди ТОЛЬКО:\n"
        "1) явные дубликаты (оставь более полный, старые ID удали),\n"
        "2) случайный мусор из обрывков телепередач/видео, не относящийся к жизни владельца,\n"
        "3) явно устаревшие или взаимоисключающие факты.\n"
        "Будь осторожен: НЕ удаляй реальные факты о семье, доме, сервере, вкусах и планах!\n\n"
        f"[Список фактов]:\n{mem_dump}\n\n"
        'Верни СТРОГО JSON (без markdown): {"forget_ids": [числа], "updates": [{"id": число, "fact": "объединённый факт"}]}'
    )
    raw_txt = await llm_generate_text(prompt, json_mode=True, max_tokens=450, temperature=0.1, timeout_sec=12.0)
    parsed = _parse_json_block(raw_txt) if raw_txt else None

    if not parsed:
        return {"ok": False}

    deleted = 0
    updated = 0
    existing_ids = {m["id"] for m in rows}
    for fid in parsed.get("forget_ids") or []:
        if isinstance(fid, int) and fid in existing_ids:
            db.delete_memory_by_id(fid)
            deleted += 1
    for upd in parsed.get("updates") or []:
        if isinstance(upd, dict) and isinstance(upd.get("id"), int) and upd["id"] in existing_ids:
            ft = str(upd.get("fact") or "").strip()
            if len(ft) >= 4:
                emb = await embed_text(ft, timeout_sec=3.0)
                db.update_memory(upd["id"], fact=ft, embedding=emb)
                updated += 1
    _LOGGER.info("Nightly memory consolidation finished: deleted=%d updated=%d", deleted, updated)
    return {"ok": True, "deleted": deleted, "updated": updated}


async def backfill_missing_embeddings(db: JarvisDB) -> int:
    """Compute embeddings for existing memories that do not have vectors yet."""
    if not GEMINI_API_KEY:
        return 0
    rows = db.list_memories()
    count = 0
    for m in rows:
        # Check whether embedding exists via raw query
        with db._lock:
            has_emb = db._conn.execute("SELECT embedding FROM memories WHERE id = ?", (m["id"],)).fetchone()
        if has_emb and has_emb["embedding"]:
            continue
        emb = await embed_text(f"{m['fact']} {m.get('tags', '')}".strip(), timeout_sec=3.0)
        if emb:
            db.update_memory(m["id"], embedding=emb)
            count += 1
        await asyncio.sleep(0.15)
    return count
