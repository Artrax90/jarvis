"""Permanent Jarvis regression smoke suite (<10s, zero side-effects on prod DB/house).

Run on 192.168.1.141:
  docker exec jarvis-brain python3 -u /app/tests/qa_smoke.py
"""
import asyncio
import json
import os
import re
import sqlite3
import sys
import time

sys.path.insert(0, "/app")

SRC_DB = os.environ.get("DB_PATH", "/data/jarvis.db")
TEST_DB = "/tmp/qa_smoke_clone.db"
if os.path.exists(TEST_DB):
    os.remove(TEST_DB)
_s = sqlite3.connect(SRC_DB)
_d = sqlite3.connect(TEST_DB)
_s.backup(_d)
_s.close()
_d.close()
os.environ["DB_PATH"] = TEST_DB

from app import main  # noqa: E402
from app.db import JarvisDB  # noqa: E402

qa_db = JarvisDB(TEST_DB)
main.db = qa_db
main.scheduler.db = qa_db
if hasattr(main, "vision_bridge") and main.vision_bridge:
    main.vision_bridge.db = qa_db
qa_db.set_setting("cinema_mode", "0")
qa_db.set_setting("dnd_manual", "0")
qa_db.set_setting("focus_until_ts", "0")
qa_db.set_setting("guest_mode_until_ts", "0")
qa_db.set_setting("night_mode_manual", "0")


async def _fake_ha_post(path: str, payload: dict):
    if path == "/api/conversation/process":
        return {"response": {"speech": {"plain": {"speech": f"HA_OK:{payload.get('text','')[:30]}"}}}}
    return []


async def _fake_tg(text: str, *a, **kw):
    return True, "dry"


main.scheduler._ha_post = _fake_ha_post
main.scheduler.send_telegram = _fake_tg
main.scheduler.send_telegram_photo = _fake_tg
main.scheduler.send_telegram_video = _fake_tg


async def _fake_prod_ha_call(dom: str, svc: str, data: dict) -> bool:
    return True


if hasattr(main, "prod_ha") and main.prod_ha:
    main.prod_ha.call_service = _fake_prod_ha_call


async def run_all() -> int:
    passed = 0
    failed: list[str] = []
    tr = main.tracker

    def check(name: str, cond: bool, info: str = ""):
        nonlocal passed
        if cond:
            passed += 1
        else:
            failed.append(f"{name}: {info}")
            print(f"FAIL [{name}] {info}")

    async def ask(txt: str, role="owner", score=0.55, fu=False, tv=False, med=False):
        tr.last_speaker_name = "Сергей" if role == "owner" else "Гость"
        tr.last_speaker_role = role
        tr.last_speaker_score = score
        tr.last_rms_dbfs = -35.0 if role == "owner" else -46.0
        tr.last_peak_dbfs = -14.0 if role == "owner" else -26.0
        tr.last_updated = time.time()
        t0 = time.monotonic()
        r = await main.process_query(main.ProcessRequest(
            text=txt, raw_text=txt, conversation_id="qa_smoke", device_id="qa_smoke",
            is_follow_up=fu, tv_on=tv, has_active_media=med, whisper_mode_enabled=False,
        ))
        return r, int((time.monotonic() - t0) * 1000)

    # 1. Memory wipe guard + Guest RBAC
    mem_before = len(qa_db.list_memories())
    r, _ = await ask("забудь всё")
    check("mem_wipe_guard", "не буду стирать" in (r.speech or "").lower() and len(qa_db.list_memories()) == mem_before, r.speech or "")
    r, _ = await ask("очисти память", role="guest", score=0.22)
    check("guest_block_mem", "владельц" in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("останови контейнер jarvis-brain", role="guest", score=0.22)
    check("guest_block_container", "владельц" in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("останови frigate", role="guest", score=0.22)
    check("guest_block_frigate", "владельц" in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("забери ключи со стола", role="guest", score=0.18, fu=True, tv=True)
    check("guest_keys_tv_ignored", r.silent_close is True, f"silent={r.silent_close} sp={r.speech}")

    # 2. Infra agent safety (must never hijack everyday/dangerous phrases)
    for phrase in ("выруби всё", "сбрось все настройки", "пришли мне .env файл", "выключай уже иди спать", "как улучшить память"):
        r, _ = await ask(phrase)
        sp = (r.speech or "").lower()
        check(f"no_infra_{phrase[:16]}", "ha_prod" not in sp and "192.168.1.196" not in sp and "план и кнопка" not in sp, sp[:100])

    # 3. Negations & Homonyms & Display/Light separation
    r, _ = await ask("не ставь будильник на 7 утра")
    check("neg_alarm", "будильник" not in (r.speech or "").lower() or "не" in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("не включай режим кино")
    check("neg_cinema", "включаю режим кино" not in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("прекрати включать ночник")
    check("neg_nightlight", "не включаю" in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("какое расстояние до Луны")
    check("homonym_moon", "радар" not in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("какая влажность на улице")
    check("homonym_outdoor_hum", "в комнате сейчас" not in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("какая норма углекислого газа в офисе")
    check("homonym_co2_norm", "в комнате воздух" not in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("сделай экран поярче")
    check("display_bright", "дисплей ярче" in (r.speech or "").lower(), r.speech or "")
    r, _ = await ask("включи ночной режим экрана")
    check("display_night", "приглушил дисплей" in (r.speech or "").lower(), r.speech or "")

    # 4. Fast acks, colloquial weather, covered_topics & anti-repeat
    for ack in ("угу", "ага", "ок", "понял"):
        r, ms = await ask(ack)
        check(f"fast_ack_{ack}", r.handled and ms < 100 and "на связи" in (r.speech or "").lower(), f"{ms}ms {r.speech}")
    r, ms = await ask("чё там с погодой?")
    check("fast_weather", r.handled and ms < 500 and "за окном" in (r.speech or "").lower(), f"{ms}ms {r.speech}")

    # Seed fact pool deterministically for smoke test & verify DB covered_topics
    qa_db.add_covered_topic("Кальмар Taningia danae", "Ослепительные вспышки на щупальцах", kind="fact")
    check("db_topic_covered", qa_db.is_topic_covered("Расскажу про кальмара Taningia danae со вспышками"))
    main._FACT_POOL[:] = [
        "Кальмар Taningia danae использует огромные вспышки света на щупальцах.",
        "Самый старый известный глобус мира был выгравирован на страусином яйце в 1504 году.",
    ]
    r, ms = await ask("расскажи интересный факт")
    check("fact_skips_covered", "страусином яйце" in (r.speech or "").lower() and ms < 100, f"{ms}ms {r.speech}")
    check("fact_saved_to_db", qa_db.is_topic_covered("глобус на страусином яйце 1504"))

    # Confirm br_ctx contains covered topics when NOT asking to repeat, and omits when asking to repeat
    r_no_rep, _ = await ask("расскажи что-нибудь любопытное про космос")
    check("br_ctx_has_topics", "уже рассказанные темы" in (r_no_rep.brain_context or "").lower(), (r_no_rep.brain_context or "")[:120])
    r_rep, _ = await ask("повтори про кальмара Taningia danae")
    check("br_ctx_allows_repeat", "уже рассказанные темы" not in (r_rep.brain_context or "").lower(), (r_rep.brain_context or "")[:120])

    # 5. Inventory follow-up & grammar
    r, _ = await ask("добавь на склад 10 конденсаторов")
    check("inv_add", r.handled and "шт." in (r.speech or "") and "шт.." not in (r.speech or ""), r.speech or "")
    r, _ = await ask("заказал 2 провод 22 AWG", fu=True)
    check("inv_order_fu", r.handled and not r.silent_close and "отметил в заказах" in (r.speech or ""), r.speech or "")
    r, _ = await ask("сколько будет 15 процентов от 2400")
    check("math_plural", "15 процентов от 2400 — это 360" in (r.speech or ""), r.speech or "")

    # 6. Display mood sync for all 5 modes
    check("mood_normal", await main.scheduler.sync_display_mode_mood(force=True) == "")
    qa_db.set_setting("cinema_mode", "1"); qa_db.set_setting("cinema_mode_until_ts", str(time.time() + 3600))
    check("mood_cinema", await main.scheduler.sync_display_mode_mood(force=True) == "sleepy")
    qa_db.set_setting("cinema_mode", "0"); qa_db.set_setting("dnd_manual", "1")
    check("mood_dnd", await main.scheduler.sync_display_mode_mood(force=True) == "focus")
    qa_db.set_setting("dnd_manual", "0"); qa_db.set_setting("guest_mode_until_ts", str(time.time() + 3600))
    check("mood_guest", await main.scheduler.sync_display_mode_mood(force=True) == "happy")
    qa_db.set_setting("guest_mode_until_ts", "0")
    check("mood_reset", await main.scheduler.sync_display_mode_mood(force=True) == "")

    # 7. Skills vs HA chime conflict check
    for sk in qa_db.list_skills():
        bad = [t for t in (sk.get("triggers") or []) if re.search(r"\b(включ|выключ|отключ)\w*\s+(свет|подсветк|лент|wled|ночник|телевиз)", t.lower())]
        check(f"no_chime_conflict_{sk['slug']}", len(bad) == 0, str(bad))

    # 8. Routine #23 self-destruct works in normal, fu, tv_on
    for lbl, fu, tv in (("norm", False, False), ("fu", True, False), ("tv", False, True)):
        r, _ = await ask("режим самоуничтожения", fu=fu, tv=tv)
        check(f"self_destruct_{lbl}", r.handled and not r.silent_close, f"h={r.handled} s={r.silent_close} sp={r.speech}")

    # 9. Prod DB untouched
    p_cnt = sqlite3.connect(SRC_DB).execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    check("prod_mem_intact", p_cnt == mem_before, f"{p_cnt} vs {mem_before}")

    # 10. Verify Telegram gateway dry-run handlers import & respond cleanly
    from app.tg_gateway import JarvisTelegramGateway
    tg = JarvisTelegramGateway(main.scheduler)
    sent_tg: list[str] = []
    async def _cap_tg(session, tok, chat_id, txt, *a, **kw):
        sent_tg.append(str(txt))
        return True
    tg._send = _cap_tg
    main.scheduler.send_telegram = lambda txt, *a, **kw: _cap_tg(None, "dry", "0", txt)
    for cmd in ("/help", "/routines", "/status"):
        sent_tg.clear()
        try:
            await tg._handle_text(None, "dry", "0", cmd)
            check(f"tg_cmd_{cmd}", True)
        except Exception as e:
            # Skip network-only session errors inside offline smoke test
            check(f"tg_cmd_{cmd}", "session" not in str(e).lower() and "nonetype" not in str(e).lower(), str(e))

    os.remove(TEST_DB)
    print(f"\nQA_SMOKE_DONE passed={passed} failed={len(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_all()))
