"""Background AI memory extraction, semantic RAG embeddings, and profile maintenance."""

import asyncio
from collections import OrderedDict
import json
import logging
import os
import re

import aiohttp

from .db import JarvisDB

_LOGGER = logging.getLogger("jarvis_brain.memory_ai")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_PROXY = os.environ.get("GEMINI_PROXY", "http://127.0.0.1:10809").strip()
EMBED_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-embedding-001:embedContent?key={GEMINI_API_KEY}"
FLASH_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent?key={GEMINI_API_KEY}"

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


async def extract_and_store_memory(user_text: str, assistant_text: str, db: JarvisDB) -> None:
    """Save recent turn immediately and run background LLM memory extraction + RAG embedding."""
    u_clean = user_text.strip()
    a_clean = assistant_text.strip()
    if not u_clean:
        return

    # 1. Always update sliding short-term conversation buffer (cross-session memory)
    if not re.fullmatch(r"(?:стоп|хватит|отбой|ок|хорошо|ладно|спасибо)[!?.]*", u_clean.lower()):
        db.add_turn("user", u_clean)
        if a_clean and len(a_clean) >= 2:
            db.add_turn("model", a_clean)

    # 2. Extract durable user facts/preferences only on meaningful conversational turns
    if not GEMINI_API_KEY or not _should_extract_facts(u_clean):
        return

    profile_rows = db.list_profile()
    mem_rows = db.list_memories()[:20]
    prof_str = "\n".join(f"- {p['key_name']} ({p['category']}): {p['value_text']}" for p in profile_rows) or "(пусто)"
    mem_str = "\n".join(f"- id={m['id']}: {m['fact']}" for m in mem_rows) or "(пусто)"

    prompt = (
        "Ты — модуль долговременной памяти домашнего ассистента Джарвис.\n"
        "Проанализируй последнюю реплику пользователя (и ответ ассистента) и извлеки ТОЛЬКО реальные, устойчивые или полезные на будущее факты о пользователе.\n"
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

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": 350, "temperature": 0.1},
    }
    timeout = aiohttp.ClientTimeout(total=8.0)
    connector = aiohttp.TCPConnector(force_close=True)
    parsed: dict | None = None
    try:
        async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
            async with session.post(
                FLASH_URL,
                json=payload,
                proxy=GEMINI_PROXY or None,
                headers={"Content-Type": "application/json", "Connection": "close"},
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                    raw_txt = "".join(p.get("text", "") for p in parts)
                    parsed = _parse_json_block(raw_txt)
    except Exception as e:
        _LOGGER.debug("Memory extractor request failed: %s", e)
        return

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
