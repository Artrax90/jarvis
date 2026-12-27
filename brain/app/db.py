"""SQLite persistence layer for jarvis-brain."""

from array import array
from collections import Counter
from datetime import datetime
import json
import math
import os
import re
import shutil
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
                CREATE TABLE IF NOT EXISTS artist_aliases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alias_text TEXT NOT NULL UNIQUE,
                    canonical_artist TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            if cur.execute("SELECT COUNT(*) FROM artist_aliases").fetchone()[0] == 0:
                now_iso = datetime.now().isoformat(timespec="seconds")
                seed_aliases = [
                    ("allenfiel", "Aly & Fila"),
                    ("alan fila", "Aly & Fila"),
                    ("allin fil", "Aly & Fila"),
                    ("alle and filo", "Aly & Fila"),
                    ("алленфил", "Aly & Fila"),
                    ("али фила", "Aly & Fila"),
                    ("али энд фила", "Aly & Fila"),
                    ("alifila", "Aly & Fila"),
                    ("дапа дип", "Dapa Deep"),
                ]
                cur.executemany(
                    "INSERT OR IGNORE INTO artist_aliases (alias_text, canonical_artist, created_at) VALUES (?, ?, ?)",
                    [(a, c, now_iso) for a, c in seed_aliases],
                )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS frigate_watches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    label TEXT NOT NULL,
                    camera TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL DEFAULT '',
                    notify_voice INTEGER NOT NULL DEFAULT 1,
                    notify_tg INTEGER NOT NULL DEFAULT 1,
                    expires_at REAL NOT NULL,
                    fired INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS shopping_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_text TEXT NOT NULL,
                    done INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS expenses (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    amount REAL NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'RUB',
                    category TEXT NOT NULL DEFAULT 'общее',
                    note TEXT NOT NULL DEFAULT '',
                    ts REAL NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS knowledge_docs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual',
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS watchers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    target TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    threshold REAL NOT NULL DEFAULT 0.0,
                    last_value TEXT NOT NULL DEFAULT '',
                    last_checked REAL NOT NULL DEFAULT 0.0,
                    last_alert_ts REAL NOT NULL DEFAULT 0.0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_confirmations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    token TEXT NOT NULL UNIQUE,
                    action_type TEXT NOT NULL,
                    target TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'pending',
                    expires_at REAL NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS integrations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    kind TEXT NOT NULL DEFAULT 'webhook',
                    url TEXT NOT NULL,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS infra_creds (
                    service TEXT PRIMARY KEY,
                    username TEXT NOT NULL DEFAULT '',
                    secret TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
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
                CREATE TABLE IF NOT EXISTS covered_topics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    norm_key TEXT NOT NULL UNIQUE,
                    summary TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL DEFAULT 'fact',
                    hits INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS parts_inventory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'электроника',
                    qty INTEGER NOT NULL DEFAULT 1,
                    location TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'stock',
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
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
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_fired_key TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            vr_cols = {r[1] for r in cur.execute("PRAGMA table_info(voice_routines)").fetchall()}
            if "steps_json" not in vr_cols:
                cur.execute("ALTER TABLE voice_routines ADD COLUMN steps_json TEXT NOT NULL DEFAULT '[]'")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS voice_profiles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL DEFAULT 'owner',
                    embedding_json TEXT NOT NULL,
                    samples_json TEXT NOT NULL DEFAULT '[]',
                    samples_count INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            vp_cols = {r[1] for r in cur.execute("PRAGMA table_info(voice_profiles)").fetchall()}
            if "samples_json" not in vp_cols:
                cur.execute("ALTER TABLE voice_profiles ADD COLUMN samples_json TEXT NOT NULL DEFAULT '[]'")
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
    def add_turn(self, role: str, text: str, max_keep: int = 200) -> None:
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
        enabled: int = 1,
    ) -> int:
        import json as _json
        now_str = datetime.now().isoformat(timespec="seconds")
        trig_json = _json.dumps(triggers, ensure_ascii=False)
        en_val = 1 if enabled else 0
        with self._lock:
            existing = self._conn.execute("SELECT id FROM skills WHERE slug = ?", (slug,)).fetchone()
            if existing:
                self._conn.execute(
                    """
                    UPDATE skills
                    SET title = ?, description = ?, triggers_json = ?, code = ?,
                        enabled = ?, last_test_output = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (title, description, trig_json, code, en_val, last_test_output, now_str, existing["id"]),
                )
                self._conn.commit()
                return int(existing["id"])
            cur = self._conn.execute(
                """
                INSERT INTO skills (slug, title, description, triggers_json, code, enabled, hits, last_test_output, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (slug, title, description, trig_json, code, en_val, last_test_output, now_str, now_str),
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

    def set_skill_enabled(self, skill_id: int, enabled: bool) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT id FROM skills WHERE id = ?", (skill_id,)).fetchone()
            if not row:
                return None
            self._conn.execute("UPDATE skills SET enabled = ? WHERE id = ?", (1 if enabled else 0, skill_id))
            self._conn.commit()
            return self.get_skill_by_id(skill_id)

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

    # --- Voice Routines ("If -> Then" + Multi-step Scenes) ---
    @staticmethod
    def _decode_routine_row(row: sqlite3.Row) -> dict:
        d = dict(row)
        try:
            trig = json.loads(d.get("trigger_json") or "{}")
            d["trigger"] = trig if isinstance(trig, dict) else {}
        except Exception:
            d["trigger"] = {}
        try:
            steps = json.loads(d.get("steps_json") or "[]")
            d["steps"] = steps if isinstance(steps, list) else []
        except Exception:
            d["steps"] = []
        return d

    def add_routine(
        self,
        title: str,
        trigger_type: str,
        trigger_json: str,
        action_text: str,
        steps_json: str = "[]",
    ) -> dict:
        now_str = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO voice_routines (title, trigger_type, trigger_json, action_text, steps_json, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (title.strip()[:120], trigger_type, trigger_json, action_text.strip()[:500], steps_json or "[]", now_str),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM voice_routines WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self._decode_routine_row(row)

    def get_routine(self, rid: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM voice_routines WHERE id = ?", (rid,)).fetchone()
            return self._decode_routine_row(row) if row else None

    def list_routines(self, only_enabled: bool = False) -> list[dict]:
        q = "SELECT * FROM voice_routines" + (" WHERE enabled = 1" if only_enabled else "") + " ORDER BY id DESC"
        with self._lock:
            return [self._decode_routine_row(r) for r in self._conn.execute(q).fetchall()]

    def update_routine(
        self,
        rid: int,
        *,
        title: str | None = None,
        trigger_type: str | None = None,
        trigger_json: str | None = None,
        action_text: str | None = None,
        steps_json: str | None = None,
        enabled: bool | None = None,
    ) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM voice_routines WHERE id = ?", (rid,)).fetchone()
            if not row:
                return None
            sets: list[str] = []
            vals: list[object] = []
            if title is not None:
                sets.append("title = ?")
                vals.append(title.strip()[:120])
            if trigger_type is not None:
                sets.append("trigger_type = ?")
                vals.append(trigger_type)
            if trigger_json is not None:
                sets.append("trigger_json = ?")
                vals.append(trigger_json)
            if action_text is not None:
                sets.append("action_text = ?")
                vals.append(action_text.strip()[:500])
            if steps_json is not None:
                sets.append("steps_json = ?")
                vals.append(steps_json)
            if enabled is not None:
                sets.append("enabled = ?")
                vals.append(1 if enabled else 0)
            if sets:
                vals.append(rid)
                self._conn.execute(f"UPDATE voice_routines SET {', '.join(sets)} WHERE id = ?", vals)
                self._conn.commit()
            return self.get_routine(rid)

    def toggle_routine(self, rid: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM voice_routines WHERE id = ?", (rid,)).fetchone()
            if not row:
                return None
            new_val = 0 if row["enabled"] else 1
            self._conn.execute("UPDATE voice_routines SET enabled = ? WHERE id = ?", (new_val, rid))
            self._conn.commit()
            return self.get_routine(rid)

    def mark_routine_fired(self, rid: int, fired_key: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE voice_routines SET last_fired_key = ? WHERE id = ?", (fired_key, rid))
            self._conn.commit()

    def delete_routine(self, rid: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM voice_routines WHERE id = ?", (rid,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Parts & Electronics Inventory (ada-jarvis-public inspired) ---
    def list_parts(self, status: str = "", q: str = "") -> list[dict]:
        sql = "SELECT * FROM parts_inventory"
        conds: list[str] = []
        args: list[object] = []
        if status and status in ("stock", "ordered", "used"):
            conds.append("status = ?")
            args.append(status)
        if q.strip():
            like = f"%{q.strip().lower()}%"
            conds.append("(LOWER(name) LIKE ? OR LOWER(location) LIKE ? OR LOWER(category) LIKE ? OR LOWER(notes) LIKE ?)")
            args.extend([like, like, like, like])
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY CASE status WHEN 'stock' THEN 0 WHEN 'ordered' THEN 1 ELSE 2 END, LOWER(name) ASC"
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    def add_part(self, name: str, category: str = "электроника", qty: int = 1, location: str = "", status: str = "stock", notes: str = "") -> dict:
        now_str = datetime.now().isoformat(timespec="seconds")
        st = status if status in ("stock", "ordered", "used") else "stock"
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO parts_inventory (name, category, qty, location, status, notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (name.strip()[:120], (category or "электроника").strip()[:40], max(0, int(qty)), location.strip()[:100], st, notes.strip()[:300], now_str),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM parts_inventory WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def update_part(self, pid: int, **fields) -> dict | None:
        allowed = {"name", "category", "qty", "location", "status", "notes"}
        sets: list[str] = []
        vals: list[object] = []
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "qty":
                sets.append("qty = ?")
                vals.append(max(0, int(v)))
            elif k == "status":
                st = str(v) if str(v) in ("stock", "ordered", "used") else "stock"
                sets.append("status = ?")
                vals.append(st)
            else:
                sets.append(f"{k} = ?")
                vals.append(str(v).strip()[:300])
        if not sets:
            with self._lock:
                r = self._conn.execute("SELECT * FROM parts_inventory WHERE id = ?", (pid,)).fetchone()
                return dict(r) if r else None
        sets.append("updated_at = ?")
        vals.append(datetime.now().isoformat(timespec="seconds"))
        vals.append(pid)
        with self._lock:
            self._conn.execute(f"UPDATE parts_inventory SET {', '.join(sets)} WHERE id = ?", vals)
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM parts_inventory WHERE id = ?", (pid,)).fetchone()
            return dict(row) if row else None

    def adjust_part_qty(self, pid: int, delta: int) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT qty FROM parts_inventory WHERE id = ?", (pid,)).fetchone()
            if not row:
                return None
            new_qty = max(0, int(row["qty"]) + int(delta))
            now_str = datetime.now().isoformat(timespec="seconds")
            self._conn.execute("UPDATE parts_inventory SET qty = ?, updated_at = ? WHERE id = ?", (new_qty, now_str, pid))
            self._conn.commit()
            out = self._conn.execute("SELECT * FROM parts_inventory WHERE id = ?", (pid,)).fetchone()
            return dict(out) if out else None

    def delete_part(self, pid: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM parts_inventory WHERE id = ?", (pid,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Speaker Voice Profiles (Speaker ID) ---
    def upsert_voice_profile(self, name: str, role: str, embedding: list[float]) -> dict:
        clean_name = name.strip()[:40]
        clean_role = role if role in ("owner", "family", "guest") else "family"
        now_str = datetime.now().isoformat(timespec="seconds")
        norm_in = sum(x * x for x in embedding) ** 0.5 or 1.0
        unit_in = [round(x / norm_in, 6) for x in embedding]
        with self._lock:
            existing = self._conn.execute("SELECT * FROM voice_profiles WHERE lower(name) = lower(?)", (clean_name,)).fetchone()
            if existing:
                old_emb = json.loads(existing["embedding_json"])
                cnt = int(existing["samples_count"] or 1)
                # Use adaptive EMA (at least 28% weight for new sample) so room/mic updates take effect right away
                alpha = max(0.28, 1.0 / (cnt + 1))
                merged = [((old_emb[i] * (1.0 - alpha)) + (unit_in[i] * alpha)) for i in range(min(len(old_emb), len(unit_in)))]
                norm = sum(x * x for x in merged) ** 0.5 or 1.0
                merged = [round(x / norm, 6) for x in merged]
                try:
                    samples = json.loads(existing["samples_json"] or "[]")
                    if not isinstance(samples, list):
                        samples = []
                except Exception:
                    samples = []
                if not samples and old_emb:
                    samples.append(old_emb)
                # Keep diverse up-to-16 recent unit embeddings alongside centroid
                if not samples or max((sum(a * b for a, b in zip(unit_in, s)) for s in samples if len(s) == len(unit_in)), default=0.0) < 0.96:
                    samples.append(unit_in)
                    samples = samples[-16:]
                self._conn.execute(
                    "UPDATE voice_profiles SET role = ?, embedding_json = ?, samples_json = ?, samples_count = ? WHERE id = ?",
                    (clean_role, json.dumps(merged), json.dumps(samples), cnt + 1, existing["id"]),
                )
                self._conn.commit()
                row = self._conn.execute("SELECT id, name, role, samples_count, created_at FROM voice_profiles WHERE id = ?", (existing["id"],)).fetchone()
                return dict(row)
            cur = self._conn.execute(
                "INSERT INTO voice_profiles (name, role, embedding_json, samples_json, samples_count, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                (clean_name, clean_role, json.dumps(unit_in), json.dumps([unit_in]), now_str),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT id, name, role, samples_count, created_at FROM voice_profiles WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_voice_profiles(self, include_embedding: bool = False) -> list[dict]:
        cols = "id, name, role, samples_count, created_at" + (", embedding_json, samples_json" if include_embedding else "")
        with self._lock:
            rows = self._conn.execute(f"SELECT {cols} FROM voice_profiles ORDER BY id ASC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if include_embedding:
                    d["embedding"] = json.loads(d.pop("embedding_json") or "[]")
                    try:
                        d["samples"] = json.loads(d.pop("samples_json") or "[]")
                    except Exception:
                        d["samples"] = []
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
            self._conn.execute("DELETE FROM voice_events WHERE id NOT IN (SELECT id FROM voice_events ORDER BY id DESC LIMIT 500)")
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

    def list_voice_events(self, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM voice_events ORDER BY id DESC LIMIT ?",
                (max(1, min(500, int(limit))),),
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

    # --- Artist STT aliases ---
    def list_artist_aliases(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, alias_text, canonical_artist, created_at FROM artist_aliases ORDER BY canonical_artist ASC, alias_text ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_artist_alias(self, alias_text: str, canonical_artist: str) -> dict | None:
        alias_norm = re.sub(r"\s+", " ", (alias_text or "").lower().strip(" ,.:;!?\"'«»"))
        canon_clean = re.sub(r"\s+", " ", (canonical_artist or "").strip(" ,.:;!?\"'«»"))
        if len(alias_norm) < 2 or len(canon_clean) < 2:
            return None
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO artist_aliases (alias_text, canonical_artist, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(alias_text) DO UPDATE SET canonical_artist=excluded.canonical_artist, created_at=excluded.created_at
                """,
                (alias_norm, canon_clean, now_iso),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT id, alias_text, canonical_artist, created_at FROM artist_aliases WHERE alias_text = ?",
                (alias_norm,),
            ).fetchone()
            return dict(row) if row else None

    def delete_artist_alias(self, alias_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM artist_aliases WHERE id = ?", (int(alias_id),))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Frigate one-shot event watches ---
    def add_frigate_watch(
        self,
        label: str,
        camera: str = "",
        message: str = "",
        hours: float = 6.0,
        notify_voice: bool = True,
        notify_tg: bool = True,
    ) -> dict:
        now_ts = time.time()
        exp = now_ts + max(0.1, min(48.0, float(hours))) * 3600.0
        now_iso = datetime.now().isoformat(timespec="seconds")
        lbl = (label or "person").strip().lower()
        cam = (camera or "").strip()
        msg = (message or "").strip()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO frigate_watches (label, camera, message, notify_voice, notify_tg, expires_at, fired, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (lbl, cam, msg, 1 if notify_voice else 0, 1 if notify_tg else 0, exp, now_iso),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM frigate_watches WHERE id = ?", (int(cur.lastrowid),)).fetchone()
            return dict(row)

    def list_frigate_watches(self, only_active: bool = True) -> list[dict]:
        now_ts = time.time()
        with self._lock:
            if only_active:
                rows = self._conn.execute(
                    "SELECT * FROM frigate_watches WHERE fired = 0 AND expires_at > ? ORDER BY id DESC",
                    (now_ts,),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM frigate_watches ORDER BY id DESC LIMIT 30").fetchall()
            return [dict(r) for r in rows]

    def mark_frigate_watch_fired(self, watch_id: int) -> None:
        with self._lock:
            self._conn.execute("UPDATE frigate_watches SET fired = 1 WHERE id = ?", (int(watch_id),))
            self._conn.commit()

    def delete_frigate_watch(self, watch_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM frigate_watches WHERE id = ?", (int(watch_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def clear_frigate_watches(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM frigate_watches WHERE fired = 0")
            self._conn.commit()
            return int(cur.rowcount)

    # --- Safe online SQLite backups ---
    def create_backup(self, backup_dir: str = "/data/backups", keep_last: int = 14) -> dict:
        os.makedirs(backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = f"jarvis_backup_{stamp}.db"
        dst_path = os.path.join(backup_dir, fname)
        with self._lock:
            dst_conn = sqlite3.connect(dst_path)
            try:
                self._conn.backup(dst_conn)
            finally:
                dst_conn.close()
        sz = os.path.getsize(dst_path) if os.path.exists(dst_path) else 0
        # Rotate old backups
        files = sorted(
            [
                f for f in os.listdir(backup_dir)
                if f.startswith("jarvis_backup_") and f.endswith(".db")
            ],
            reverse=True,
        )
        for old in files[max(1, keep_last):]:
            try:
                os.remove(os.path.join(backup_dir, old))
            except Exception:
                pass
        return {
            "filename": fname,
            "path": dst_path,
            "size_bytes": sz,
            "created_at": datetime.now().isoformat(timespec="seconds"),
        }

    def list_backups(self, backup_dir: str = "/data/backups") -> list[dict]:
        if not os.path.isdir(backup_dir):
            return []
        out: list[dict] = []
        for f in sorted(os.listdir(backup_dir), reverse=True):
            if not (f.startswith("jarvis_backup_") and f.endswith(".db")):
                continue
            p = os.path.join(backup_dir, f)
            if not os.path.isfile(p):
                continue
            st = os.stat(p)
            out.append({
                "filename": f,
                "size_bytes": int(st.st_size),
                "mtime": float(st.st_mtime),
            })
        return out[:30]

    # --- Shopping list ---
    def add_shopping_item(self, item_text: str) -> dict:
        txt = (item_text or "").strip(" .,!?;:")
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM shopping_items WHERE lower(item_text) = ? AND done = 0 LIMIT 1",
                (txt.lower(),),
            ).fetchone()
            if existing:
                return dict(existing)
            cur = self._conn.execute(
                "INSERT INTO shopping_items (item_text, done, created_at) VALUES (?, 0, ?)",
                (txt, now_iso),
            )
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM shopping_items WHERE id = ?", (int(cur.lastrowid),)).fetchone())

    def list_shopping_items(self, include_done: bool = False) -> list[dict]:
        with self._lock:
            if include_done:
                rows = self._conn.execute("SELECT * FROM shopping_items ORDER BY done ASC, id DESC LIMIT 100").fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM shopping_items WHERE done = 0 ORDER BY id DESC LIMIT 100").fetchall()
            return [dict(r) for r in rows]

    def mark_shopping_done(self, item_id: int | None = None, query: str = "") -> int:
        with self._lock:
            if item_id is not None:
                cur = self._conn.execute("UPDATE shopping_items SET done = 1 WHERE id = ?", (int(item_id),))
            elif query.strip():
                q = f"%{query.strip().lower()}%"
                cur = self._conn.execute("UPDATE shopping_items SET done = 1 WHERE done = 0 AND lower(item_text) LIKE ?", (q,))
            else:
                return 0
            self._conn.commit()
            return int(cur.rowcount)

    def delete_shopping_item(self, item_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM shopping_items WHERE id = ?", (int(item_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def clear_shopping_items(self, only_done: bool = False) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM shopping_items WHERE done = 1" if only_done else "DELETE FROM shopping_items")
            self._conn.commit()
            return int(cur.rowcount)

    # --- Expenses ---
    def add_expense(self, amount: float, category: str = "общее", note: str = "", currency: str = "RUB") -> dict:
        now_ts = time.time()
        now_iso = datetime.now().isoformat(timespec="seconds")
        cat = (category or "общее").strip().lower()[:40]
        cur_c = (currency or "RUB").strip().upper()[:8]
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO expenses (amount, currency, category, note, ts, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (float(amount), cur_c, cat, (note or "").strip()[:240], now_ts, now_iso),
            )
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM expenses WHERE id = ?", (int(cur.lastrowid),)).fetchone())

    def list_expenses(self, days: int = 30, limit: int = 100) -> list[dict]:
        since = time.time() - max(1, int(days)) * 86400.0
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM expenses WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                (since, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    def summarize_expenses(self, days: int = 7) -> dict:
        rows = self.list_expenses(days=days, limit=500)
        total = sum(float(r["amount"]) for r in rows)
        by_cat: dict[str, float] = {}
        for r in rows:
            cat = r.get("category") or "общее"
            by_cat[cat] = by_cat.get(cat, 0.0) + float(r["amount"])
        return {
            "days": int(days),
            "count": len(rows),
            "total": round(total, 2),
            "by_category": {k: round(v, 2) for k, v in sorted(by_cat.items(), key=lambda x: x[1], reverse=True)},
        }

    def delete_expense(self, expense_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM expenses WHERE id = ?", (int(expense_id),))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Knowledge base / lightweight RAG ---
    def upsert_knowledge_doc(self, title: str, content: str, source: str = "manual", tags: str = "") -> dict:
        t = (title or "Без названия").strip()[:160]
        c = (content or "").strip()
        src = (source or "manual").strip()[:200]
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM knowledge_docs WHERE lower(title) = ? AND source = ? LIMIT 1",
                (t.lower(), src),
            ).fetchone()
            if row:
                self._conn.execute(
                    "UPDATE knowledge_docs SET content = ?, tags = ?, updated_at = ? WHERE id = ?",
                    (c, (tags or "").strip()[:200], now_iso, int(row["id"])),
                )
                doc_id = int(row["id"])
            else:
                cur = self._conn.execute(
                    "INSERT INTO knowledge_docs (title, source, content, tags, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (t, src, c, (tags or "").strip()[:200], now_iso),
                )
                doc_id = int(cur.lastrowid)
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM knowledge_docs WHERE id = ?", (doc_id,)).fetchone())

    def list_knowledge_docs(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, source, tags, updated_at, substr(content, 1, 240) AS preview FROM knowledge_docs ORDER BY updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]

    def search_knowledge(self, query: str, limit: int = 3) -> list[dict]:
        q_norm = re.sub(r"[^a-zа-яё0-9\s]", " ", (query or "").lower()).replace("ё", "е")
        tokens = [w for w in q_norm.split() if len(w) >= 3]
        if not tokens:
            return []
        stems = [w[:5] if len(w) >= 6 else w for w in tokens]
        with self._lock:
            rows = self._conn.execute("SELECT * FROM knowledge_docs").fetchall()
        scored: list[tuple[float, dict]] = []
        for r in rows:
            hay_t = (r["title"] or "").lower().replace("ё", "е")
            hay_c = (r["content"] or "").lower().replace("ё", "е")
            hay_tags = (r["tags"] or "").lower().replace("ё", "е")
            sc = 0.0
            for tok, st in zip(tokens, stems):
                if tok in hay_t:
                    sc += 4.0
                elif st in hay_t:
                    sc += 2.5
                if tok in hay_tags:
                    sc += 3.0
                if tok in hay_c:
                    sc += 2.0
                elif st in hay_c:
                    sc += 1.0
            if sc > 0:
                best_line = ""
                for ln in (r["content"] or "").splitlines():
                    ll = ln.lower().replace("ё", "е")
                    if any(st in ll for st in stems):
                        best_line = ln.strip()
                        break
                d = dict(r)
                d["score"] = round(sc, 2)
                d["snippet"] = (best_line or (r["content"] or "").strip())[:280]
                scored.append((sc, d))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [x[1] for x in scored[:limit]]

    def delete_knowledge_doc(self, doc_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM knowledge_docs WHERE id = ?", (int(doc_id),))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Universal background watchers ---
    def add_watcher(self, kind: str, target: str, label: str = "", threshold: float = 0.0) -> dict:
        k = (kind or "url").strip().lower()
        t = (target or "").strip()
        lbl = (label or t).strip()[:120]
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO watchers (kind, target, label, threshold, enabled, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                (k, t, lbl, float(threshold or 0.0), now_iso),
            )
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM watchers WHERE id = ?", (int(cur.lastrowid),)).fetchone())

    def list_watchers(self, only_enabled: bool = False) -> list[dict]:
        with self._lock:
            if only_enabled:
                rows = self._conn.execute("SELECT * FROM watchers WHERE enabled = 1 ORDER BY id DESC").fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM watchers ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

    def update_watcher_state(self, watcher_id: int, last_value: str, alerted: bool = False) -> None:
        now_ts = time.time()
        with self._lock:
            if alerted:
                self._conn.execute(
                    "UPDATE watchers SET last_value = ?, last_checked = ?, last_alert_ts = ? WHERE id = ?",
                    (str(last_value)[:240], now_ts, now_ts, int(watcher_id)),
                )
            else:
                self._conn.execute(
                    "UPDATE watchers SET last_value = ?, last_checked = ? WHERE id = ?",
                    (str(last_value)[:240], now_ts, int(watcher_id)),
                )
            self._conn.commit()

    def delete_watcher(self, watcher_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM watchers WHERE id = ?", (int(watcher_id),))
            self._conn.commit()
            return cur.rowcount > 0

    def toggle_watcher(self, watcher_id: int, enabled: bool) -> bool:
        with self._lock:
            cur = self._conn.execute("UPDATE watchers SET enabled = ? WHERE id = ?", (1 if enabled else 0, int(watcher_id)))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Pending confirmations for dangerous actions (Telegram inline buttons) ---
    def create_confirmation(self, token: str, action_type: str, target: str, summary: str, payload: dict | None = None, ttl_sec: float = 300.0) -> dict:
        now_ts = time.time()
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO pending_confirmations (token, action_type, target, summary, payload_json, status, expires_at, created_at) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)",
                (token, action_type, target, summary, json.dumps(payload or {}, ensure_ascii=False), now_ts + float(ttl_sec), now_iso),
            )
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM pending_confirmations WHERE id = ?", (int(cur.lastrowid),)).fetchone())

    def get_confirmation(self, token: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM pending_confirmations WHERE token = ? LIMIT 1", (token,)).fetchone()
            return dict(row) if row else None

    def set_confirmation_status(self, token: str, status: str) -> None:
        with self._lock:
            self._conn.execute("UPDATE pending_confirmations SET status = ? WHERE token = ?", (status, token))
            self._conn.commit()

    # --- External integrations / MCP / webhook registry ---
    def upsert_integration(self, name: str, kind: str, url: str, config: dict | None = None, enabled: bool = True) -> dict:
        n = (name or "").strip()[:60]
        k = (kind or "webhook").strip().lower()[:30]
        u = (url or "").strip()[:500]
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute("SELECT id FROM integrations WHERE lower(name) = ? LIMIT 1", (n.lower(),)).fetchone()
            if row:
                self._conn.execute(
                    "UPDATE integrations SET kind = ?, url = ?, config_json = ?, enabled = ? WHERE id = ?",
                    (k, u, json.dumps(config or {}, ensure_ascii=False), 1 if enabled else 0, int(row["id"])),
                )
                iid = int(row["id"])
            else:
                cur = self._conn.execute(
                    "INSERT INTO integrations (name, kind, url, config_json, enabled, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (n, k, u, json.dumps(config or {}, ensure_ascii=False), 1 if enabled else 0, now_iso),
                )
                iid = int(cur.lastrowid)
            self._conn.commit()
            return dict(self._conn.execute("SELECT * FROM integrations WHERE id = ?", (iid,)).fetchone())

    def list_integrations(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM integrations ORDER BY id DESC").fetchall()
            return [dict(r) for r in rows]

    def delete_integration(self, integration_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM integrations WHERE id = ?", (int(integration_id),))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Generic service credentials for autonomous infra agent ---
    def upsert_infra_cred(self, service: str, username: str = "", secret: str = "", url: str = "") -> None:
        svc = re.sub(r"[^a-z0-9_.-]+", "_", (service or "").strip().lower()).strip("_")
        if not svc:
            return
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO infra_creds (service, username, secret, url, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(service) DO UPDATE SET
                    username = CASE WHEN excluded.username != '' THEN excluded.username ELSE infra_creds.username END,
                    secret = CASE WHEN excluded.secret != '' THEN excluded.secret ELSE infra_creds.secret END,
                    url = CASE WHEN excluded.url != '' THEN excluded.url ELSE infra_creds.url END,
                    updated_at = excluded.updated_at
                """,
                (svc, (username or "").strip(), secret or "", (url or "").strip(), now_iso),
            )
            self._conn.commit()

    def list_infra_creds(self, include_secrets: bool = False) -> list[dict]:
        with self._lock:
            if include_secrets:
                rows = self._conn.execute("SELECT * FROM infra_creds ORDER BY updated_at DESC").fetchall()
            else:
                rows = self._conn.execute("SELECT service, username, url, updated_at FROM infra_creds ORDER BY updated_at DESC").fetchall()
            return [dict(r) for r in rows]

    # --- Persistent covered topics (prevent repeating facts/stories unless user asks) ---
    @staticmethod
    def _topic_norm_key(topic: str) -> str:
        t = re.sub(r"[^\w\sа-яёa-z0-9]", " ", (topic or "").lower().replace("ё", "е"))
        stop = {"это", "про", "как", "что", "для", "при", "или", "вот", "так", "один", "одна", "еще", "факт", "очень", "был", "была", "были", "самый", "самая", "расскажу", "мир", "мира"}
        toks = [(w[:5] if (len(w) > 5 and re.search(r"[а-я]", w)) else w) for w in t.split() if len(w) >= 3 and w not in stop]
        # deduplicate while preserving order
        toks = list(dict.fromkeys(toks))[:8]
        return " ".join(toks) if toks else " ".join(t.split()[:6])

    def add_covered_topic(self, topic: str, summary: str = "", kind: str = "fact") -> int | None:
        raw_t = " ".join(str(topic or "").strip().split())[:140]
        if len(raw_t) < 4:
            return None
        nk = self._topic_norm_key(raw_t)
        if not nk:
            return None
        now_iso = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            row = self._conn.execute("SELECT id FROM covered_topics WHERE norm_key = ?", (nk,)).fetchone()
            if row:
                self._conn.execute(
                    "UPDATE covered_topics SET hits = hits + 1, last_used_at = ?, summary = CASE WHEN ? != '' THEN ? ELSE summary END WHERE id = ?",
                    (now_iso, summary[:280], summary[:280], int(row["id"])),
                )
                self._conn.commit()
                return int(row["id"])
            cur = self._conn.execute(
                "INSERT INTO covered_topics (topic, norm_key, summary, kind, hits, created_at, last_used_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
                (raw_t, nk, str(summary or "")[:280], str(kind or "fact")[:30], now_iso, now_iso),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def list_covered_topics(self, kind: str | None = None, limit: int = 200) -> list[dict]:
        with self._lock:
            if kind:
                rows = self._conn.execute(
                    "SELECT * FROM covered_topics WHERE kind = ? ORDER BY last_used_at DESC LIMIT ?",
                    (kind, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM covered_topics ORDER BY last_used_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [dict(r) for r in rows]

    def is_topic_covered(self, text: str) -> bool:
        nk = self._topic_norm_key(text)
        if not nk:
            return False
        cand = set(nk.split())
        if len(cand) < 2:
            return False
        with self._lock:
            rows = self._conn.execute("SELECT norm_key FROM covered_topics").fetchall()
        for r in rows:
            existing = set(str(r["norm_key"] or "").split())
            if not existing:
                continue
            ov = len(cand & existing) / max(1, min(len(cand), len(existing)))
            if ov >= 0.50 and len(cand & existing) >= 2:
                return True
        return False

    def clear_covered_topics(self) -> int:
        with self._lock:
            cur = self._conn.execute("DELETE FROM covered_topics")
            self._conn.commit()
            return int(cur.rowcount or 0)

