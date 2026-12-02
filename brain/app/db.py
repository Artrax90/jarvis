"""SQLite persistence layer for jarvis-brain."""

from array import array
from collections import Counter
from datetime import datetime
import json
import math
import os
import re
import sqlite3
import threading
import time

DB_PATH = os.environ.get("DB_PATH", "/data/jarvis.db")


class JarvisDB:
    def __init__(self, path: str = DB_PATH) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS alarms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    time_hhmm TEXT NOT NULL,
                    weekdays TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL DEFAULT '',
                    media_query TEXT NOT NULL DEFAULT '',
                    media_type TEXT NOT NULL DEFAULT '',
                    satellite_entity TEXT NOT NULL,
                    media_player_entity TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_fired_key TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            cols = {r[1] for r in cur.execute("PRAGMA table_info(alarms)").fetchall()}
            if "media_query" not in cols:
                cur.execute("ALTER TABLE alarms ADD COLUMN media_query TEXT NOT NULL DEFAULT ''")
            if "media_type" not in cols:
                cur.execute("ALTER TABLE alarms ADD COLUMN media_type TEXT NOT NULL DEFAULT ''")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS scheduled_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_at REAL NOT NULL,
                    command_text TEXT NOT NULL,
                    satellite_entity TEXT NOT NULL,
                    media_player_entity TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS deferred_notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL DEFAULT '',
                    text TEXT NOT NULL,
                    delivered INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_at REAL NOT NULL,
                    text TEXT NOT NULL,
                    satellite_entity TEXT NOT NULL,
                    media_player_entity TEXT NOT NULL,
                    fired INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fact TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    embedding BLOB,
                    importance INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            mem_cols = {r[1] for r in cur.execute("PRAGMA table_info(memories)").fetchall()}
            if "embedding" not in mem_cols:
                cur.execute("ALTER TABLE memories ADD COLUMN embedding BLOB")
            if "importance" not in mem_cols:
                cur.execute("ALTER TABLE memories ADD COLUMN importance INTEGER NOT NULL DEFAULT 1")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS user_profile (
                    key_name TEXT PRIMARY KEY,
                    category TEXT NOT NULL DEFAULT 'general',
                    value_text TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS recent_turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    ts REAL NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sleep_timers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_at REAL NOT NULL,
                    media_player_entity TEXT NOT NULL,
                    orig_volume REAL NOT NULL DEFAULT 0.7,
                    fade_sec INTEGER NOT NULL DEFAULT 30,
                    done INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS habits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    logged_at REAL NOT NULL,
                    date_str TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS habit_watches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    habit_name TEXT UNIQUE NOT NULL,
                    remind_hhmm TEXT NOT NULL,
                    satellite_entity TEXT NOT NULL,
                    media_player_entity TEXT NOT NULL,
                    last_reminded_date TEXT NOT NULL DEFAULT ''
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recipient TEXT NOT NULL DEFAULT '',
                    text TEXT NOT NULL,
                    read INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS skills (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    triggers_json TEXT NOT NULL DEFAULT '[]',
                    code TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    hits INTEGER NOT NULL DEFAULT 0,
                    last_test_output TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS managed_servers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL,
                    host TEXT NOT NULL,
                    port INTEGER NOT NULL DEFAULT 22,
                    username TEXT NOT NULL DEFAULT 'root',
                    secret_enc TEXT NOT NULL DEFAULT '',
                    auth_type TEXT NOT NULL DEFAULT 'password',
                    last_status TEXT NOT NULL DEFAULT '',
                    last_summary TEXT NOT NULL DEFAULT '',
                    last_checked_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS track_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    artist TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    rating TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(artist, title)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS voice_routines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    trigger_type TEXT NOT NULL DEFAULT 'cron',
                    trigger_json TEXT NOT NULL DEFAULT '{}',
                    action_text TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_fired_key TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS voice_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL DEFAULT 'owner',
                    embedding_json TEXT NOT NULL,
                    samples_count INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS voice_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    transcript TEXT NOT NULL DEFAULT '',
                    speaker_name TEXT NOT NULL DEFAULT '',
                    speaker_role TEXT NOT NULL DEFAULT 'unknown',
                    speaker_score REAL,
                    rms_dbfs REAL,
                    wake_cutoff INTEGER,
                    route TEXT NOT NULL DEFAULT 'brain',
                    brain_ms INTEGER NOT NULL DEFAULT 0,
                    llm_ms INTEGER NOT NULL DEFAULT 0,
                    total_ms INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS noise_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    db REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    # --- Alarms ---
    def add_alarm(
        self,
        time_hhmm: str,
        weekdays: str,
        label: str,
        satellite_entity: str,
        media_player_entity: str,
        media_query: str = "",
        media_type: str = "",
    ) -> int:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO alarms (time_hhmm, weekdays, label, media_query, media_type, satellite_entity, media_player_entity, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (time_hhmm, weekdays, label, media_query, media_type, satellite_entity, media_player_entity, now_str),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_alarms(self, only_enabled: bool = True) -> list[dict]:
        q = "SELECT * FROM alarms" + (" WHERE enabled = 1" if only_enabled else "") + " ORDER BY time_hhmm ASC"
        with self._lock:
            return [dict(r) for r in self._conn.execute(q).fetchall()]

    def mark_alarm_fired(self, alarm_id: int, fired_key: str, keep_enabled: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE alarms SET last_fired_key = ?, enabled = ? WHERE id = ?",
                (fired_key, 1 if keep_enabled else 0, alarm_id),
            )
            self._conn.commit()

    def delete_alarms(self, time_hhmm: str | None = None) -> int:
        with self._lock:
            if time_hhmm:
                cur = self._conn.execute("DELETE FROM alarms WHERE time_hhmm = ?", (time_hhmm,))
            else:
                cur = self._conn.execute("DELETE FROM alarms")
            self._conn.commit()
            return cur.rowcount

    # --- Reminders ---
    def add_reminder(
        self,
        trigger_at: float,
        text: str,
        satellite_entity: str,
        media_player_entity: str,
    ) -> int:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO reminders (trigger_at, text, satellite_entity, media_player_entity, fired, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (trigger_at, text, satellite_entity, media_player_entity, now_str),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_reminders(self, only_pending: bool = True) -> list[dict]:
        q = "SELECT * FROM reminders" + (" WHERE fired = 0" if only_pending else "") + " ORDER BY trigger_at ASC"
        with self._lock:
            return [dict(r) for r in self._conn.execute(q).fetchall()]

    def get_due_reminders(self, now_ts: float | None = None) -> list[dict]:
        ts = now_ts if now_ts is not None else time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM reminders WHERE fired = 0 AND trigger_at <= ? ORDER BY trigger_at ASC",
                (ts,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_reminder_fired(self, rem_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE reminders SET fired = 1 WHERE id = ?", (rem_id,))
            self._conn.commit()

    def delete_reminders(self, keyword: str | None = None) -> int:
        with self._lock:
            if keyword:
                kw = keyword.lower().strip()
                rows = self._conn.execute("SELECT id, text FROM reminders WHERE fired = 0").fetchall()
                ids = [r["id"] for r in rows if kw in r["text"].lower()]
                if not ids:
                    return 0
                ph = ",".join("?" for _ in ids)
                cur = self._conn.execute(f"DELETE FROM reminders WHERE id IN ({ph})", ids)
            else:
                cur = self._conn.execute("DELETE FROM reminders WHERE fired = 0")
            self._conn.commit()
            return cur.rowcount

    # --- Vector / Hybrid Helpers ---
    @staticmethod
    def pack_embedding(vec: list[float] | None) -> bytes | None:
        if not vec:
            return None
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 1e-9:
            vec = [x / norm for x in vec]
        return array("f", vec).tobytes()

    @staticmethod
    def unpack_embedding(blob: bytes | None) -> list[float] | None:
        if not blob:
            return None
        arr = array("f")
        arr.frombytes(blob)
        return list(arr)

    @staticmethod
    def _char_3grams(text: str) -> Counter:
        cleaned = re.sub(r"[^a-zа-яё0-9]+", " ", text.lower()).strip()
        grams: Counter = Counter()
        for w in cleaned.split():
            if len(w) <= 3:
                grams[w] += 1
            else:
                padded = f" {w} "
                for i in range(len(padded) - 2):
                    grams[padded[i : i + 3]] += 1
        return grams

    @classmethod
    def _trigram_cosine(cls, a: Counter, b: Counter) -> float:
        if not a or not b:
            return 0.0
        dot = sum(v * b[k] for k, v in a.items() if k in b)
        if dot <= 0:
            return 0.0
        na = math.sqrt(sum(v * v for v in a.values()))
        nb = math.sqrt(sum(v * v for v in b.values()))
        return dot / (na * nb) if (na > 0 and nb > 0) else 0.0

    # --- Long-term Memories + Hybrid RAG ---
    def add_memory(
        self,
        fact: str,
        tags: str = "",
        embedding: list[float] | None = None,
        importance: int = 1,
    ) -> int:
        now_str = datetime.now().isoformat(timespec="seconds")
        emb_blob = self.pack_embedding(embedding)
        with self._lock:
            existing = self._conn.execute(
                "SELECT id, tags, embedding FROM memories WHERE lower(fact) = lower(?)", (fact.strip(),)
            ).fetchone()
            if existing:
                if (tags and not existing["tags"]) or (emb_blob and not existing["embedding"]):
                    self._conn.execute(
                        "UPDATE memories SET tags = ?, embedding = COALESCE(embedding, ?), importance = MAX(importance, ?) WHERE id = ?",
                        (tags.strip() or existing["tags"], emb_blob, importance, existing["id"]),
                    )
                    self._conn.commit()
                return int(existing["id"])
            cur = self._conn.execute(
                "INSERT INTO memories (fact, tags, embedding, importance, created_at) VALUES (?, ?, ?, ?, ?)",
                (fact.strip(), tags.strip(), emb_blob, importance, now_str),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_memory(
        self,
        mem_id: int,
        fact: str | None = None,
        tags: str | None = None,
        embedding: list[float] | None = None,
    ) -> None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (mem_id,)).fetchone()
            if not row:
                return
            new_fact = fact.strip() if fact is not None else row["fact"]
            new_tags = tags.strip() if tags is not None else row["tags"]
            new_emb = self.pack_embedding(embedding) if embedding is not None else row["embedding"]
            self._conn.execute(
                "UPDATE memories SET fact = ?, tags = ?, embedding = ? WHERE id = ?",
                (new_fact, new_tags, new_emb, mem_id),
            )
            self._conn.commit()

    def list_memories(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT id, fact, tags, importance, created_at FROM memories ORDER BY id DESC").fetchall()]

    def search_memories(
        self,
        query: str,
        limit: int = 6,
        query_embedding: list[float] | None = None,
    ) -> list[dict]:
        q_clean = query.strip().lower()
        words = [w for w in re.findall(r"[а-яёa-z0-9]+", q_clean) if len(w) >= 3]
        with self._lock:
            all_rows = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT id, fact, tags, embedding, importance, created_at FROM memories ORDER BY id DESC"
                ).fetchall()
            ]
        if not all_rows:
            return []
        if not words and not query_embedding:
            return all_rows[:limit]

        q_vec_blob = self.pack_embedding(query_embedding) if query_embedding else None
        q_vec = self.unpack_embedding(q_vec_blob) if q_vec_blob else None
        q_grams = self._char_3grams(q_clean)

        scored: list[tuple[float, dict]] = []
        for idx, m in enumerate(all_rows):
            blob_txt = f"{m['fact']} {m.get('tags', '')}".lower()
            stem_hits = sum(1 for w in words if (w[:4] if len(w) >= 4 else w) in blob_txt)
            lex_score = (stem_hits / max(1, len(words))) * 0.55 + 0.45 * self._trigram_cosine(
                q_grams, self._char_3grams(blob_txt)
            )

            sem_score = 0.0
            if q_vec and m.get("embedding"):
                m_vec = self.unpack_embedding(m["embedding"])
                if m_vec and len(m_vec) == len(q_vec):
                    # Vectors are pre-normalized on pack
                    sem_score = max(0.0, sum(a * b for a, b in zip(q_vec, m_vec)))

            if q_vec and m.get("embedding"):
                total_score = 0.72 * sem_score + 0.28 * lex_score
            else:
                total_score = lex_score

            # Slight recency & importance boost
            total_score += 0.02 * min(3, int(m.get("importance") or 1)) + max(0.0, (20 - idx) * 0.001)
            scored.append((total_score, {k: v for k, v in m.items() if k != "embedding"}))

        scored.sort(key=lambda x: (x[0], x[1]["id"]), reverse=True)
        # Filter noisy zero-overlap matches when using lexical only
        min_thresh = 0.26 if q_vec else 0.09
        top = [m for sc, m in scored if sc >= min_thresh][:limit]
        return top if top else [{k: v for k, v in m.items() if k != "embedding"} for m in all_rows[: min(2, len(all_rows))]]

    def delete_memories(self, keyword: str | None = None) -> int:
        with self._lock:
            if keyword:
                all_mems = self.list_memories()
                kw = keyword.lower().strip()
                ids = [
                    m["id"]
                    for m in all_mems
                    if kw in m["fact"].lower()
                    or kw in (m.get("tags") or "").lower()
                    or any(w[:4] in f"{m['fact']} {m.get('tags', '')}".lower() for w in kw.split() if len(w) >= 3)
                ]
                deleted_mems = 0
                if ids:
                    placeholders = ",".join("?" for _ in ids)
                    cur = self._conn.execute(f"DELETE FROM memories WHERE id IN ({placeholders})", ids)
                    deleted_mems = cur.rowcount
                prof_rows = self._conn.execute("SELECT key_name, value_text FROM user_profile").fetchall()
                p_keys = [
                    r["key_name"]
                    for r in prof_rows
                    if kw in r["key_name"].lower() or kw in r["value_text"].lower()
                ]
                for pk in p_keys:
                    self._conn.execute("DELETE FROM user_profile WHERE key_name = ?", (pk,))
                self._conn.commit()
                return deleted_mems + len(p_keys)
            cur = self._conn.execute("DELETE FROM memories")
            cur_p = self._conn.execute("DELETE FROM user_profile")
            self._conn.commit()
            return cur.rowcount + cur_p.rowcount

    def delete_memory_by_id(self, mem_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- User Profile (Always-in-context Structured Memory) ---
    def upsert_profile(self, key_name: str, category: str, value_text: str) -> None:
        now_str = datetime.now().isoformat(timespec="seconds")
        k = key_name.strip().lower()[:64]
        v = value_text.strip()[:300]
        c = (category or "general").strip().lower()[:32]
        if not k or not v:
            return
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO user_profile (key_name, category, value_text, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key_name) DO UPDATE SET
                    category = excluded.category,
                    value_text = excluded.value_text,
                    updated_at = excluded.updated_at
                """,
                (k, c, v, now_str),
            )
            self._conn.commit()

    def list_profile(self) -> list[dict]:
        with self._lock:
            return [
                dict(r)
                for r in self._conn.execute(
                    "SELECT key_name, category, value_text, updated_at FROM user_profile ORDER BY category, key_name"
                ).fetchall()
            ]

    def delete_profile_key(self, key_name: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM user_profile WHERE key_name = ?", (key_name.strip().lower(),))
            self._conn.commit()
            return cur.rowcount > 0

    def delete_alarm_by_id(self, alarm_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM alarms WHERE id = ?", (alarm_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def toggle_alarm_by_id(self, alarm_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM alarms WHERE id = ?", (alarm_id,)).fetchone()
            if not row:
                return None
            new_val = 0 if row["enabled"] else 1
            self._conn.execute("UPDATE alarms SET enabled = ? WHERE id = ?", (new_val, alarm_id))
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM alarms WHERE id = ?", (alarm_id,)).fetchone()
            return dict(updated) if updated else None

    def delete_reminder_by_id(self, rem_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM reminders WHERE id = ?", (rem_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def delete_scheduled_action_by_id(self, act_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM scheduled_actions WHERE id = ?", (act_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Sliding Conversation Memory (Across Wake-Word Sessions) ---
    def add_turn(self, role: str, text: str, max_keep: int = 30) -> None:
        t = text.strip()
        if not t:
            return
        now_ts = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO recent_turns (role, text, ts) VALUES (?, ?, ?)",
                (role.strip(), t[:800], now_ts),
            )
            self._conn.execute(
                "DELETE FROM recent_turns WHERE id NOT IN (SELECT id FROM recent_turns ORDER BY id DESC LIMIT ?)",
                (max_keep,),
            )
            self._conn.commit()

    def get_recent_turns(self, max_age_sec: float = 7200.0, limit: int = 8) -> list[dict]:
        cutoff = time.time() - max_age_sec
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, text, ts FROM recent_turns WHERE ts >= ? ORDER BY id DESC LIMIT ?",
                (cutoff, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # --- Settings ---
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
            self._conn.commit()

    # --- Sleep Timers ---
    def set_sleep_timer(
        self,
        trigger_at: float,
        media_player_entity: str,
        orig_volume: float = 0.7,
        fade_sec: int = 30,
    ) -> int:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute("UPDATE sleep_timers SET done = 1 WHERE done = 0")
            cur = self._conn.execute(
                """
                INSERT INTO sleep_timers (trigger_at, media_player_entity, orig_volume, fade_sec, done, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (trigger_at, media_player_entity, orig_volume, fade_sec, now_str),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_active_sleep_timer(self) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sleep_timers WHERE done = 0 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def cancel_sleep_timer(self) -> int:
        with self._lock:
            cur = self._conn.execute("UPDATE sleep_timers SET done = 1 WHERE done = 0")
            self._conn.commit()
            return cur.rowcount

    def mark_sleep_timer_done(self, timer_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE sleep_timers SET done = 1 WHERE id = ?", (timer_id,))
            self._conn.commit()

    # --- Habit Tracker ---
    def log_habit(self, name: str) -> int:
        now = datetime.now()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO habits (name, logged_at, date_str, created_at) VALUES (?, ?, ?, ?)",
                (name.strip(), now.timestamp(), now.strftime("%Y-%m-%d"), now.isoformat(timespec="seconds")),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_last_habit(self, keyword: str) -> dict | None:
        kw = keyword.lower().strip()
        with self._lock:
            rows = self._conn.execute("SELECT * FROM habits ORDER BY logged_at DESC LIMIT 200").fetchall()
            for r in rows:
                nl = r["name"].lower()
                if kw in nl or nl in kw or any(w[:4] in nl for w in kw.split() if len(w) >= 3):
                    return dict(r)
            return None

    def list_habits_today(self, date_str: str | None = None) -> list[dict]:
        ds = date_str or datetime.now().strftime("%Y-%m-%d")
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM habits WHERE date_str = ? ORDER BY logged_at DESC", (ds,)
            ).fetchall()
            return [dict(r) for r in rows]

    def add_habit_watch(
        self, habit_name: str, remind_hhmm: str, satellite_entity: str, media_player_entity: str
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO habit_watches (habit_name, remind_hhmm, satellite_entity, media_player_entity, last_reminded_date)
                VALUES (?, ?, ?, ?, '')
                ON CONFLICT(habit_name) DO UPDATE SET remind_hhmm = excluded.remind_hhmm
                """,
                (habit_name.strip(), remind_hhmm, satellite_entity, media_player_entity),
            )
            self._conn.commit()

    def list_habit_watches(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute("SELECT * FROM habit_watches ORDER BY remind_hhmm ASC").fetchall()]

    def mark_habit_watch_reminded(self, watch_id: int, date_str: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE habit_watches SET last_reminded_date = ? WHERE id = ?", (date_str, watch_id))
            self._conn.commit()

    def delete_habit_watch(self, keyword: str | None = None) -> int:
        with self._lock:
            if keyword:
                kw = keyword.lower().strip()
                rows = self._conn.execute("SELECT id, habit_name FROM habit_watches").fetchall()
                ids = [r["id"] for r in rows if kw in r["habit_name"].lower()]
                if not ids:
                    return 0
                ph = ",".join("?" for _ in ids)
                cur = self._conn.execute(f"DELETE FROM habit_watches WHERE id IN ({ph})", ids)
            else:
                cur = self._conn.execute("DELETE FROM habit_watches")
            self._conn.commit()
            return cur.rowcount

    # --- Family Notice Board ---
    def add_note(self, recipient: str, text: str) -> int:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO notes (recipient, text, read, created_at) VALUES (?, ?, 0, ?)",
                (recipient.strip(), text.strip(), now_str),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_notes(self, recipient: str | None = None, only_unread: bool = True) -> list[dict]:
        with self._lock:
            q = "SELECT * FROM notes" + (" WHERE read = 0" if only_unread else "") + " ORDER BY id ASC"
            rows = [dict(r) for r in self._conn.execute(q).fetchall()]
            if recipient:
                rl = recipient.lower().strip()
                rows = [r for r in rows if not r["recipient"] or rl in r["recipient"].lower() or r["recipient"].lower() in rl]
            return rows

    def mark_notes_read(self, recipient: str | None = None) -> int:
        with self._lock:
            if recipient:
                rl = recipient.lower().strip()
                rows = self._conn.execute("SELECT id, recipient FROM notes WHERE read = 0").fetchall()
                ids = [r["id"] for r in rows if rl in r["recipient"].lower() or r["recipient"].lower() in rl]
                if not ids:
                    return 0
                ph = ",".join("?" for _ in ids)
                cur = self._conn.execute(f"UPDATE notes SET read = 1 WHERE id IN ({ph})", ids)
            else:
                cur = self._conn.execute("UPDATE notes SET read = 1 WHERE read = 0")
            self._conn.commit()
            return cur.rowcount

    def delete_notes(self, recipient: str | None = None) -> int:
        with self._lock:
            if recipient:
                rl = recipient.lower().strip()
                rows = self._conn.execute("SELECT id, recipient FROM notes").fetchall()
                ids = [r["id"] for r in rows if rl in r["recipient"].lower() or r["recipient"].lower() in rl]
                if not ids:
                    return 0
                ph = ",".join("?" for _ in ids)
                cur = self._conn.execute(f"DELETE FROM notes WHERE id IN ({ph})", ids)
            else:
                cur = self._conn.execute("DELETE FROM notes")
            self._conn.commit()
            return cur.rowcount

    # --- Scheduled Actions (Delayed Commands) ---
    def add_scheduled_action(
        self,
        trigger_at: float,
        command_text: str,
        satellite_entity: str,
        media_player_entity: str,
    ) -> int:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO scheduled_actions (trigger_at, command_text, satellite_entity, media_player_entity, done, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (trigger_at, command_text.strip(), satellite_entity, media_player_entity, now_str),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_scheduled_actions(self, only_pending: bool = True) -> list[dict]:
        q = "SELECT * FROM scheduled_actions" + (" WHERE done = 0" if only_pending else "") + " ORDER BY trigger_at ASC"
        with self._lock:
            return [dict(r) for r in self._conn.execute(q).fetchall()]

    def get_due_scheduled_actions(self, now_ts: float | None = None) -> list[dict]:
        ts = now_ts if now_ts is not None else time.time()
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM scheduled_actions WHERE done = 0 AND trigger_at <= ? ORDER BY trigger_at ASC",
                (ts,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_scheduled_action_done(self, action_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE scheduled_actions SET done = 1 WHERE id = ?", (action_id,))
            self._conn.commit()

    def delete_scheduled_actions(self, keyword: str | None = None) -> int:
        with self._lock:
            if keyword:
                kw = keyword.lower().strip()
                rows = self._conn.execute("SELECT id, command_text FROM scheduled_actions WHERE done = 0").fetchall()
                ids = [r["id"] for r in rows if kw in r["command_text"].lower() or any(w[:4] in r["command_text"].lower() for w in kw.split() if len(w) >= 3)]
                if not ids:
                    return 0
                ph = ",".join("?" for _ in ids)
                cur = self._conn.execute(f"DELETE FROM scheduled_actions WHERE id IN ({ph})", ids)
            else:
                cur = self._conn.execute("DELETE FROM scheduled_actions WHERE done = 0")
            self._conn.commit()
            return cur.rowcount

    # --- Deferred Notifications (Night/DND Buffer) ---
    def add_deferred_notification(self, source: str, text: str) -> int:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM deferred_notifications WHERE delivered = 0 AND text = ?",
                (text.strip(),),
            ).fetchone()
            if existing:
                return int(existing["id"])
            cur = self._conn.execute(
                "INSERT INTO deferred_notifications (source, text, delivered, created_at) VALUES (?, ?, 0, ?)",
                (source.strip(), text.strip(), now_str),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_deferred_notifications(self, only_undelivered: bool = True) -> list[dict]:
        q = "SELECT * FROM deferred_notifications" + (" WHERE delivered = 0" if only_undelivered else "") + " ORDER BY id ASC"
        with self._lock:
            return [dict(r) for r in self._conn.execute(q).fetchall()]

    def mark_deferred_delivered(self, ids: list[int] | None = None) -> int:
        with self._lock:
            if ids:
                ph = ",".join("?" for _ in ids)
                cur = self._conn.execute(f"UPDATE deferred_notifications SET delivered = 1 WHERE id IN ({ph})", ids)
            else:
                cur = self._conn.execute("UPDATE deferred_notifications SET delivered = 1 WHERE delivered = 0")
            self._conn.commit()
            return cur.rowcount

    # --- Self-Coding Skills ---
    def upsert_skill(
        self,
        slug: str,
        title: str,
        description: str,
        triggers: list[str],
        code: str,
        last_test_output: str = "",
    ) -> int:
        import json as _json
        now_str = datetime.now().isoformat(timespec="seconds")
        trig_json = _json.dumps(triggers, ensure_ascii=False)
        with self._lock:
            existing = self._conn.execute("SELECT id FROM skills WHERE slug = ?", (slug,)).fetchone()
            if existing:
                self._conn.execute(
                    """
                    UPDATE skills
                    SET title = ?, description = ?, triggers_json = ?, code = ?,
                        enabled = 1, last_test_output = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (title, description, trig_json, code, last_test_output, now_str, existing["id"]),
                )
                self._conn.commit()
                return int(existing["id"])
            cur = self._conn.execute(
                """
                INSERT INTO skills (slug, title, description, triggers_json, code, enabled, hits, last_test_output, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, 0, ?, ?, ?)
                """,
                (slug, title, description, trig_json, code, last_test_output, now_str, now_str),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    @staticmethod
    def _decode_skill_row(r: sqlite3.Row) -> dict:
        import json as _json
        d = dict(r)
        try:
            d["triggers"] = _json.loads(d.get("triggers_json") or "[]")
        except Exception:
            d["triggers"] = []
        return d

    def list_skills(self, only_enabled: bool = False) -> list[dict]:
        q = "SELECT * FROM skills" + (" WHERE enabled = 1" if only_enabled else "") + " ORDER BY id DESC"
        with self._lock:
            return [self._decode_skill_row(r) for r in self._conn.execute(q).fetchall()]

    def get_skill_by_id(self, skill_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM skills WHERE id = ?", (skill_id,)).fetchone()
            return self._decode_skill_row(row) if row else None

    def toggle_skill(self, skill_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM skills WHERE id = ?", (skill_id,)).fetchone()
            if not row:
                return None
            new_en = 0 if row["enabled"] else 1
            self._conn.execute("UPDATE skills SET enabled = ? WHERE id = ?", (new_en, skill_id))
            self._conn.commit()
            return self.get_skill_by_id(skill_id)

    def delete_skill_by_id(self, skill_id: int) -> str | None:
        with self._lock:
            row = self._conn.execute("SELECT slug FROM skills WHERE id = ?", (skill_id,)).fetchone()
            if not row:
                return None
            slug = row["slug"]
            self._conn.execute("DELETE FROM skills WHERE id = ?", (skill_id,))
            self._conn.commit()
            return str(slug)

    def increment_skill_hit(self, skill_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE skills SET hits = hits + 1 WHERE id = ?", (skill_id,))
            self._conn.commit()

    # --- Managed Remote SSH Servers ---
    def _get_vault_fernet(self):
        from cryptography.fernet import Fernet

        with self._lock:
            key = self.get_setting("server_vault_key", "")
            if not key:
                key = Fernet.generate_key().decode("ascii")
                self.set_setting("server_vault_key", key)
            return Fernet(key.encode("ascii"))

    def _encrypt_server_secret(self, raw: str) -> str:
        val = (raw or "").strip()
        if not val:
            return ""
        return "fernet:" + self._get_vault_fernet().encrypt(val.encode("utf-8")).decode("ascii")

    def _decrypt_server_secret(self, enc: str) -> str:
        s = (enc or "").strip()
        if not s:
            return ""
        if s.startswith("fernet:"):
            return self._get_vault_fernet().decrypt(s[7:].encode("ascii")).decode("utf-8")
        return s

    def upsert_managed_server(
        self,
        name: str,
        host: str,
        username: str = "root",
        secret: str = "",
        port: int = 22,
        auth_type: str = "password",
    ) -> dict:
        clean_name = (name or host).strip()
        clean_host = host.strip()
        clean_user = (username or "root").strip()
        clean_port = max(1, min(65535, int(port or 22)))
        clean_auth = "key" if str(auth_type).lower().startswith("k") else "password"
        now_str = datetime.now().isoformat(timespec="seconds")

        with self._lock:
            existing = self._conn.execute(
                "SELECT id, secret_enc FROM managed_servers WHERE LOWER(name) = LOWER(?) OR host = ?",
                (clean_name, clean_host),
            ).fetchone()
            sec = (secret or "").strip()
            if existing:
                sec_enc = existing["secret_enc"] if (not sec or "••••" in sec) else self._encrypt_server_secret(sec)
                self._conn.execute(
                    """
                    UPDATE managed_servers
                    SET name = ?, host = ?, port = ?, username = ?, secret_enc = ?, auth_type = ?
                    WHERE id = ?
                    """,
                    (clean_name, clean_host, clean_port, clean_user, sec_enc, clean_auth, existing["id"]),
                )
                self._conn.commit()
                srv_id = int(existing["id"])
            else:
                sec_enc = self._encrypt_server_secret(sec) if sec and "••••" not in sec else ""
                cur = self._conn.execute(
                    """
                    INSERT INTO managed_servers (name, host, port, username, secret_enc, auth_type, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (clean_name, clean_host, clean_port, clean_user, sec_enc, clean_auth, now_str),
                )
                self._conn.commit()
                srv_id = int(cur.lastrowid)
            row = self._conn.execute(
                "SELECT id, name, host, port, username, secret_enc, auth_type, last_status, last_summary, last_checked_at, created_at FROM managed_servers WHERE id = ?",
                (srv_id,),
            ).fetchone()
            return {
                "id": row["id"],
                "name": row["name"],
                "host": row["host"],
                "port": row["port"],
                "username": row["username"],
                "auth_type": row["auth_type"],
                "has_secret": bool(row["secret_enc"]),
                "last_status": row["last_status"],
                "last_summary": row["last_summary"],
                "last_checked_at": row["last_checked_at"],
                "created_at": row["created_at"],
            }

    def list_managed_servers(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, name, host, port, username, secret_enc, auth_type, last_status, last_summary, last_checked_at, created_at FROM managed_servers ORDER BY id ASC"
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "name": r["name"],
                    "host": r["host"],
                    "port": r["port"],
                    "username": r["username"],
                    "auth_type": r["auth_type"],
                    "has_secret": bool(r["secret_enc"]),
                    "last_status": r["last_status"],
                    "last_summary": r["last_summary"],
                    "last_checked_at": r["last_checked_at"],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def get_managed_server_with_secret(self, identifier: str | int) -> dict | None:
        ident = str(identifier or "").strip()
        if not ident:
            return None
        with self._lock:
            row = None
            if ident.isdigit():
                row = self._conn.execute("SELECT * FROM managed_servers WHERE id = ?", (int(ident),)).fetchone()
            if not row:
                row = self._conn.execute(
                    "SELECT * FROM managed_servers WHERE LOWER(name) = LOWER(?) OR host = ?",
                    (ident, ident),
                ).fetchone()
            if not row:
                rows = self._conn.execute("SELECT * FROM managed_servers").fetchall()
                il = ident.lower()
                for r in rows:
                    if il in r["name"].lower() or r["name"].lower() in il or il in r["host"].lower():
                        row = r
                        break
            if not row:
                return None
            out = dict(row)
            out["secret"] = self._decrypt_server_secret(row["secret_enc"])
            return out

    def update_managed_server_check(self, srv_id: int, status: str, summary: str) -> None:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "UPDATE managed_servers SET last_status = ?, last_summary = ?, last_checked_at = ? WHERE id = ?",
                (status, summary[:500], now_str, srv_id),
            )
            self._conn.commit()

    def delete_managed_server(self, srv_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM managed_servers WHERE id = ?", (srv_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Music Assistant Track Feedback ---
    def rate_track(self, title: str, artist: str = "", rating: str = "like") -> dict:
        clean_title = (title or "").strip()
        clean_artist = (artist or "").strip()
        clean_rating = "dislike" if rating == "dislike" else "like"
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO track_feedback (artist, title, rating, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(artist, title) DO UPDATE SET rating = excluded.rating, updated_at = excluded.updated_at
                """,
                (clean_artist, clean_title, clean_rating, now_str),
            )
            self._conn.commit()
        return {"artist": clean_artist, "title": clean_title, "rating": clean_rating}

    def list_liked_tracks(self, limit: int = 30) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, artist, title, rating, updated_at FROM track_feedback WHERE rating = 'like' ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_track_feedback(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, artist, title, rating, updated_at FROM track_feedback ORDER BY updated_at DESC LIMIT 60"
            ).fetchall()
            return [dict(r) for r in rows]

    # --- Voice Routines ("If -> Then") ---
    def add_routine(self, title: str, trigger_type: str, trigger_json: str, action_text: str) -> dict:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO voice_routines (title, trigger_type, trigger_json, action_text, enabled, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (title.strip()[:120], trigger_type, trigger_json, action_text.strip()[:300], now_str),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM voice_routines WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_routines(self, only_enabled: bool = False) -> list[dict]:
        q = "SELECT * FROM voice_routines" + (" WHERE enabled = 1" if only_enabled else "") + " ORDER BY id DESC"
        with self._lock:
            return [dict(r) for r in self._conn.execute(q).fetchall()]

    def toggle_routine(self, rid: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM voice_routines WHERE id = ?", (rid,)).fetchone()
            if not row:
                return None
            new_val = 0 if row["enabled"] else 1
            self._conn.execute("UPDATE voice_routines SET enabled = ? WHERE id = ?", (new_val, rid))
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM voice_routines WHERE id = ?", (rid,)).fetchone())

    def mark_routine_fired(self, rid: int, fired_key: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE voice_routines SET last_fired_key = ? WHERE id = ?", (fired_key, rid))
            self._conn.commit()

    def delete_routine(self, rid: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM voice_routines WHERE id = ?", (rid,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Speaker Voice Profiles (Speaker ID) ---
    def upsert_voice_profile(self, name: str, role: str, embedding: list[float]) -> dict:
        clean_name = name.strip()[:40]
        clean_role = role if role in ("owner", "family", "guest") else "family"
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            existing = self._conn.execute("SELECT * FROM voice_profiles WHERE lower(name) = lower(?)", (clean_name,)).fetchone()
            if existing:
                old_emb = json.loads(existing["embedding_json"])
                cnt = int(existing["samples_count"] or 1)
                merged = [((old_emb[i] * cnt) + embedding[i]) / (cnt + 1) for i in range(min(len(old_emb), len(embedding)))]
                norm = sum(x * x for x in merged) ** 0.5 or 1.0
                merged = [round(x / norm, 6) for x in merged]
                self._conn.execute(
                    "UPDATE voice_profiles SET role = ?, embedding_json = ?, samples_count = ? WHERE id = ?",
                    (clean_role, json.dumps(merged), cnt + 1, existing["id"]),
                )
                self._conn.commit()
                row = self._conn.execute("SELECT id, name, role, samples_count, created_at FROM voice_profiles WHERE id = ?", (existing["id"],)).fetchone()
                return dict(row)
            norm = sum(x * x for x in embedding) ** 0.5 or 1.0
            unit = [round(x / norm, 6) for x in embedding]
            cur = self._conn.execute(
                "INSERT INTO voice_profiles (name, role, embedding_json, samples_count, created_at) VALUES (?, ?, ?, 1, ?)",
                (clean_name, clean_role, json.dumps(unit), now_str),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT id, name, role, samples_count, created_at FROM voice_profiles WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_voice_profiles(self, include_embedding: bool = False) -> list[dict]:
        cols = "id, name, role, samples_count, created_at" + (", embedding_json" if include_embedding else "")
        with self._lock:
            rows = self._conn.execute(f"SELECT {cols} FROM voice_profiles ORDER BY id ASC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if include_embedding:
                    d["embedding"] = json.loads(d.pop("embedding_json") or "[]")
                out.append(d)
            return out

    def delete_voice_profile(self, pid: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM voice_profiles WHERE id = ?", (pid,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Live Voice Analytics & 24h Noise History ---
    def add_voice_event(
        self,
        transcript: str,
        speaker_name: str = "",
        speaker_role: str = "unknown",
        speaker_score: float | None = None,
        rms_dbfs: float | None = None,
        wake_cutoff: int | None = None,
        route: str = "brain",
        brain_ms: int = 0,
        llm_ms: int = 0,
        total_ms: int = 0,
    ) -> int:
        now_ts = time.time()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO voice_events (ts, transcript, speaker_name, speaker_role, speaker_score, rms_dbfs, wake_cutoff, route, brain_ms, llm_ms, total_ms)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_ts,
                    transcript[:240],
                    speaker_name,
                    speaker_role,
                    round(speaker_score, 3) if speaker_score is not None else None,
                    round(rms_dbfs, 1) if rms_dbfs is not None else None,
                    wake_cutoff,
                    route,
                    int(brain_ms),
                    int(llm_ms),
                    int(total_ms),
                ),
            )
            self._conn.execute("DELETE FROM voice_events WHERE id NOT IN (SELECT id FROM voice_events ORDER BY id DESC LIMIT 120)")
            self._conn.commit()
            return int(cur.lastrowid)

    def update_latest_voice_event(self, transcript: str, route: str, llm_ms: int, total_ms: int) -> None:
        clean = transcript.strip().lower()[:240]
        with self._lock:
            row = self._conn.execute(
                "SELECT id, transcript FROM voice_events WHERE ts >= ? ORDER BY id DESC LIMIT 3",
                (time.time() - 30.0,),
            ).fetchall()
            target_id = None
            for r in row:
                if r["transcript"].strip().lower() == clean:
                    target_id = r["id"]
                    break
            if target_id is None and row:
                target_id = row[0]["id"]
            if target_id is not None:
                self._conn.execute(
                    "UPDATE voice_events SET route = ?, llm_ms = ?, total_ms = ? WHERE id = ?",
                    (route[:32], int(llm_ms), int(total_ms), target_id),
                )
                self._conn.commit()

    def list_voice_events(self, limit: int = 40) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM voice_events ORDER BY id DESC LIMIT ?",
                (max(1, min(120, int(limit))),),
            ).fetchall()
            return [dict(r) for r in rows]

    def add_noise_sample(self, db_val: float, ts: float | None = None) -> None:
        now_ts = ts or time.time()
        cutoff = now_ts - 86400.0
        with self._lock:
            self._conn.execute("INSERT INTO noise_samples (ts, db) VALUES (?, ?)", (now_ts, round(float(db_val), 1)))
            self._conn.execute("DELETE FROM noise_samples WHERE ts < ?", (cutoff,))
            self._conn.commit()

    def list_noise_samples(self, hours: int = 24) -> list[dict]:
        since = time.time() - max(1, min(24, hours)) * 3600.0
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, db FROM noise_samples WHERE ts >= ? ORDER BY ts ASC",
                (since,),
            ).fetchall()
            return [dict(r) for r in rows]
