"""M14 data repository: SQLite implementation with a storage-agnostic interface.

SQLite is used as the zero-dependency local backend. The ``Repository`` protocol
keeps callers independent of the concrete store, so a PostgreSQL implementation
can be dropped in during S5 without touching callers (design rule: all persistence
goes through M14).

Tables follow design section 5. Only the subset Phase 2 needs is created here;
remaining tables are added in their respective steps.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Protocol


class Repository(Protocol):
    """Storage-agnostic interface. Every persistence call goes through this."""

    def save_session(self, key: str, tenant_id: str, user_id: str, persona_id: str,
                     channel: str, chat_id: str, state: dict[str, Any]) -> None: ...

    def load_session(self, key: str) -> dict[str, Any] | None: ...

    def append_message(self, session_id: str, role: str, segments: list[dict[str, Any]],
                       model: str = "", tokens: int = 0) -> int: ...

    def get_messages(self, session_id: str, limit: int | None = None) -> list[dict[str, Any]]: ...

    def put_config(self, key: str, value: Any) -> None: ...

    def get_config(self, key: str, default: Any = None) -> Any: ...

    def append_audit(self, actor: str, action: str, target: str,
                     risk_level: str, detail: dict[str, Any]) -> None: ...


SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    key TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    persona_id TEXT DEFAULT '',
    channel TEXT NOT NULL,
    chat_id TEXT NOT NULL,
    state_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    segments_json TEXT NOT NULL,
    model TEXT DEFAULT '',
    tokens INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id TEXT NOT NULL,
    session_key TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    user_id TEXT NOT NULL DEFAULT 'user',
    persona_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_episodes_session ON episodes(session_key, id);
CREATE INDEX IF NOT EXISTS idx_episodes_scope ON episodes(tenant_id, user_id, persona_id);
CREATE TABLE IF NOT EXISTS emotion_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    user_id TEXT NOT NULL DEFAULT 'user',
    source TEXT NOT NULL DEFAULT 'text',
    label TEXT NOT NULL DEFAULT 'neutral',
    vad_json TEXT NOT NULL DEFAULT '{}',
    confidence REAL NOT NULL DEFAULT 0.0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_emotion_session ON emotion_events(session_id, id);
CREATE TABLE IF NOT EXISTS memory_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    user_id TEXT NOT NULL DEFAULT 'user',
    persona_id TEXT NOT NULL DEFAULT '',
    fact TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'preference',
    importance REAL NOT NULL DEFAULT 0.5,
    confidence REAL NOT NULL DEFAULT 1.0,
    embedding_id TEXT DEFAULT '',
    valid_from REAL NOT NULL,
    superseded_by INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_scope ON memory_facts(tenant_id, user_id, persona_id);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL DEFAULT '',
    session_key TEXT NOT NULL,
    message TEXT NOT NULL,
    fire_at REAL NOT NULL,
    recurrence TEXT NOT NULL DEFAULT 'once',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    fired_at REAL
);
CREATE INDEX IF NOT EXISTS idx_reminders_pending
    ON reminders(status, fire_at);
CREATE TABLE IF NOT EXISTS app_config (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT DEFAULT '',
    risk_level TEXT DEFAULT 'info',
    detail_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL DEFAULT '',
    kdf TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'user',
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS personas (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    name TEXT NOT NULL DEFAULT '',
    card_json TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS worldbook_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    persona_id TEXT NOT NULL DEFAULT '',
    keys_json TEXT NOT NULL DEFAULT '[]',
    content TEXT NOT NULL DEFAULT '',
    order_no INTEGER NOT NULL DEFAULT 0,
    position TEXT NOT NULL DEFAULT 'before',
    scan_depth INTEGER NOT NULL DEFAULT 4,
    sticky INTEGER NOT NULL DEFAULT 0,
    cooldown INTEGER NOT NULL DEFAULT 0,
    token_budget INTEGER NOT NULL DEFAULT 0,
    vectorized INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_worldbook_scope ON worldbook_entries(persona_id, order_no);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    kind TEXT NOT NULL,
    cron_expr TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run REAL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS secrets (
    name TEXT PRIMARY KEY,
    ciphertext BLOB NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""


class SQLiteRepository:
    """SQLite-backed repository with a single shared connection and lock.

    ``check_same_thread=False`` allows the FastAPI worker threads and asyncio
    tasks to share one connection; a lock serializes writes for safety.
    """

    def __init__(self, db_path: str | Path = "./data/ilour.db") -> None:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    @contextmanager
    def _cursor(self) -> Iterator[sqlite3.Cursor]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                yield cur
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
            finally:
                cur.close()

    # --- sessions ---------------------------------------------------------
    def save_session(self, key: str, tenant_id: str, user_id: str, persona_id: str,
                     channel: str, chat_id: str, state: dict[str, Any]) -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO sessions (key, tenant_id, user_id, persona_id, channel,
                       chat_id, state_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET
                       tenant_id=excluded.tenant_id, user_id=excluded.user_id,
                       persona_id=excluded.persona_id, channel=excluded.channel,
                       chat_id=excluded.chat_id, state_json=excluded.state_json,
                       updated_at=excluded.updated_at""",
                (key, tenant_id, user_id, persona_id, channel, chat_id,
                 json.dumps(state, ensure_ascii=False), time.time()),
            )

    def load_session(self, key: str) -> dict[str, Any] | None:
        with self._cursor() as cur:
            row = cur.execute("SELECT * FROM sessions WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["state"] = json.loads(data.pop("state_json"))
        return data

    def list_sessions(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            if tenant_id:
                rows = cur.execute(
                    "SELECT * FROM sessions WHERE tenant_id = ? ORDER BY updated_at DESC",
                    (tenant_id,),
                ).fetchall()
            else:
                rows = cur.execute("SELECT * FROM sessions ORDER BY updated_at DESC").fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["state"] = json.loads(data.pop("state_json"))
            result.append(data)
        return result

    # --- messages ---------------------------------------------------------
    def append_message(self, session_id: str, role: str, segments: list[dict[str, Any]],
                       model: str = "", tokens: int = 0) -> int:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO messages (session_id, role, segments_json, model, tokens, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (session_id, role, json.dumps(segments, ensure_ascii=False), model, tokens, time.time()),
            )
            return int(cur.lastrowid or 0)

    def get_messages(self, session_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM messages WHERE session_id = ? ORDER BY id ASC"
        params: list[Any] = [session_id]
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._cursor() as cur:
            rows = cur.execute(sql, params).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["segments"] = json.loads(data.pop("segments_json"))
            result.append(data)
        return result

    def get_messages_since(self, session_id: str, since_id: int) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            rows = cur.execute(
                "SELECT * FROM messages WHERE session_id = ? AND id > ? ORDER BY id ASC",
                (session_id, since_id),
            ).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["segments"] = json.loads(data.pop("segments_json"))
            result.append(data)
        return result

    # --- L2 episodes ------------------------------------------------------
    def append_episode(self, round_id: str, session_key: str, role: str, content: str,
                       tenant_id: str = "default", user_id: str = "user",
                       persona_id: str = "", metadata: dict[str, Any] | None = None) -> int:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO episodes (round_id, session_key, tenant_id, user_id,
                       persona_id, role, content, metadata_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (round_id, session_key, tenant_id, user_id, persona_id, role, content,
                 json.dumps(metadata or {}, ensure_ascii=False), time.time()),
            )
            return int(cur.lastrowid or 0)

    def get_episodes(
        self,
        session_key: str | None = None,
        round_id: str | None = None,
        since: float | None = None,
        until: float | None = None,
        tenant_id: str | None = None,
        user_id: str | None = None,
        persona_id: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_key is not None:
            clauses.append("session_key = ?")
            params.append(session_key)
        if round_id is not None:
            clauses.append("round_id = ?")
            params.append(round_id)
        if since is not None:
            clauses.append("created_at >= ?")
            params.append(since)
        if until is not None:
            clauses.append("created_at <= ?")
            params.append(until)
        if tenant_id:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if user_id:
            clauses.append("user_id = ?")
            params.append(user_id)
        if persona_id:
            clauses.append("persona_id = ?")
            params.append(persona_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM episodes{where} ORDER BY id ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._cursor() as cur:
            rows = cur.execute(sql, params).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["metadata"] = json.loads(data.pop("metadata_json"))
            result.append(data)
        return result

    # --- emotion events ---------------------------------------------------
    def append_emotion(self, session_id: str, tenant_id: str, user_id: str,
                       source: str, label: str, vad: dict[str, float],
                       confidence: float = 0.0) -> int:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO emotion_events (session_id, tenant_id, user_id, source,
                       label, vad_json, confidence, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (session_id, tenant_id, user_id, source, label,
                 json.dumps(vad, ensure_ascii=False), confidence, time.time()),
            )
            return int(cur.lastrowid or 0)

    def get_emotions(self, session_id: str | None = None,
                     tenant_id: str | None = None,
                     user_id: str | None = None,
                     limit: int | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if tenant_id:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if user_id:
            clauses.append("user_id = ?")
            params.append(user_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM emotion_events{where} ORDER BY id ASC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        with self._cursor() as cur:
            rows = cur.execute(sql, params).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["vad"] = json.loads(data.pop("vad_json"))
            result.append(data)
        return result

    # --- semantic facts ---------------------------------------------------
    def add_fact(self, fact: str, tenant_id: str = "default", user_id: str = "user",
                 persona_id: str = "", kind: str = "preference", importance: float = 0.5,
                 confidence: float = 1.0, embedding_id: str = "") -> int:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO memory_facts (tenant_id, user_id, persona_id, fact, kind,
                       importance, confidence, embedding_id, valid_from, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (tenant_id, user_id, persona_id, fact, kind, importance, confidence,
                 embedding_id, time.time(), time.time()),
            )
            return int(cur.lastrowid or 0)

    def get_facts(self, tenant_id: str, user_id: str, persona_id: str | None = None,
                  include_superseded: bool = False) -> list[dict[str, Any]]:
        clauses = ["tenant_id = ?", "user_id = ?"]
        params: list[Any] = [tenant_id, user_id]
        if persona_id is not None:
            clauses.append("persona_id = ?")
            params.append(persona_id)
        if not include_superseded:
            clauses.append("superseded_by = 0")
        with self._cursor() as cur:
            rows = cur.execute(
                f"SELECT * FROM memory_facts WHERE {' AND '.join(clauses)} ORDER BY id ASC",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def supersede_fact(self, old_id: int, new_id: int) -> None:
        with self._cursor() as cur:
            cur.execute("UPDATE memory_facts SET superseded_by = ? WHERE id = ?", (new_id, old_id))

    def remove_fact(self, fact_id: int) -> None:
        with self._cursor() as cur:
            cur.execute("DELETE FROM memory_facts WHERE id = ?", (fact_id,))

    # --- reminders (M11) ----------------------------------------------------
    def add_reminder(
        self,
        tenant_id: str,
        user_id: str,
        session_key: str,
        message: str,
        fire_at: float,
        recurrence: str = "once",
        created_at: float | None = None,
    ) -> int:
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO reminders (tenant_id, user_id, session_key, message,"
                " fire_at, recurrence, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)",
                (tenant_id, user_id, session_key, message, fire_at, recurrence,
                 created_at if created_at is not None else time.time()),
            )
            return int(cur.lastrowid)

    def list_reminders(
        self,
        tenant_id: str | None = None,
        user_id: str | None = None,
        session_key: str | None = None,
        status: str | None = "pending",
        due_before: float | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(user_id)
        if session_key is not None:
            clauses.append("session_key = ?")
            params.append(session_key)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if due_before is not None:
            clauses.append("fire_at <= ?")
            params.append(due_before)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._cursor() as cur:
            rows = cur.execute(
                f"SELECT * FROM reminders{where} ORDER BY fire_at ASC", params
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_reminder_fired(self, reminder_id: int, fired_at: float | None = None) -> None:
        with self._cursor() as cur:
            cur.execute(
                "UPDATE reminders SET status = 'fired', fired_at = ? WHERE id = ?",
                (fired_at if fired_at is not None else time.time(), reminder_id),
            )

    def cancel_reminder(self, reminder_id: int) -> bool:
        with self._cursor() as cur:
            cur.execute(
                "UPDATE reminders SET status = 'canceled' WHERE id = ? AND status = 'pending'",
                (reminder_id,),
            )
            return cur.rowcount > 0

    def next_recurrence_fire(self, reminder_id: int, next_fire_at: float) -> None:
        """Re-arm a recurring reminder: back to pending with the next fire time."""
        with self._cursor() as cur:
            cur.execute(
                "UPDATE reminders SET status = 'pending', fire_at = ?, fired_at = NULL"
                " WHERE id = ?",
                (next_fire_at, reminder_id),
            )

    # --- config / audit ---------------------------------------------------
    def put_config(self, key: str, value: Any) -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO app_config (key, value_json, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,
                   updated_at=excluded.updated_at""",
                (key, json.dumps(value, ensure_ascii=False), time.time()),
            )

    def get_config(self, key: str, default: Any = None) -> Any:
        with self._cursor() as cur:
            row = cur.execute("SELECT value_json FROM app_config WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def append_audit(self, actor: str, action: str, target: str,
                     risk_level: str, detail: dict[str, Any]) -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO audit_logs (actor, action, target, risk_level, detail_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (actor, action, target, risk_level,
                 json.dumps(detail, ensure_ascii=False), time.time()),
            )

    # --- dashboard ---------------------------------------------------------
    def stats(self) -> dict[str, int]:
        """Coarse counters for the console overview; no raw rows exposed."""
        tables = {
            "sessions": "sessions", "messages": "messages",
            "personas": "personas", "worldbook_entries": "worldbook_entries",
            "tasks": "tasks", "users": "users",
        }
        with self._cursor() as cur:
            counts = {key: int(cur.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                      for key, table in tables.items()}
            counts["reminders_pending"] = int(cur.execute(
                "SELECT COUNT(*) FROM reminders WHERE status = 'pending'"
            ).fetchone()[0])
        return counts

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            rows = cur.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["detail"] = json.loads(data.pop("detail_json"))
            result.append(data)
        return result

    # --- users (M15 accounts page) ----------------------------------------
    def add_user(self, user_id: str, tenant_id: str, username: str,
                 role: str = "user", password_hash: str = "", kdf: str = "") -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO users (id, tenant_id, username, password_hash, kdf,
                       role, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)
                   ON CONFLICT(id) DO UPDATE SET username=excluded.username,
                       role=excluded.role""",
                (user_id, tenant_id, username, password_hash, kdf, role, time.time()),
            )

    def list_users(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            if tenant_id:
                rows = cur.execute(
                    "SELECT id, tenant_id, username, role, status, created_at FROM users"
                    " WHERE tenant_id = ? ORDER BY created_at", (tenant_id,)
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT id, tenant_id, username, role, status, created_at FROM users"
                    " ORDER BY created_at"
                ).fetchall()
        return [dict(r) for r in rows]

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._cursor() as cur:
            row = cur.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def set_user_role(self, user_id: str, role: str) -> bool:
        with self._cursor() as cur:
            cur.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
            return cur.rowcount > 0

    def set_user_status(self, user_id: str, status: str) -> bool:
        with self._cursor() as cur:
            cur.execute("UPDATE users SET status = ? WHERE id = ?", (status, user_id))
            return cur.rowcount > 0

    def delete_user(self, user_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("DELETE FROM users WHERE id = ?", (user_id,))
            return cur.rowcount > 0

    # --- personas (M15 roles page) ----------------------------------------
    def save_persona_card(self, card_id: str, name: str, card: dict[str, Any],
                          tenant_id: str = "default", version: int = 1) -> None:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO personas (id, tenant_id, name, card_json, version, active, created_at)
                   VALUES (?, ?, ?, ?, ?, 0, ?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name,
                       card_json=excluded.card_json, version=excluded.version""",
                (card_id, tenant_id, name,
                 json.dumps(card, ensure_ascii=False), version, time.time()),
            )

    def list_personas(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            if tenant_id:
                rows = cur.execute(
                    "SELECT id, name, version, active, created_at FROM personas"
                    " WHERE tenant_id = ? ORDER BY created_at", (tenant_id,)
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT id, name, version, active, created_at FROM personas ORDER BY created_at"
                ).fetchall()
        return [dict(r) for r in rows]

    def get_persona_card(self, card_id: str) -> dict[str, Any] | None:
        with self._cursor() as cur:
            row = cur.execute("SELECT * FROM personas WHERE id = ?", (card_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["card"] = json.loads(data.pop("card_json"))
        return data

    def active_persona(self) -> dict[str, Any] | None:
        with self._cursor() as cur:
            row = cur.execute("SELECT id FROM personas WHERE active = 1 LIMIT 1").fetchone()
        return self.get_persona_card(row["id"]) if row else None

    def activate_persona(self, card_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("UPDATE personas SET active = 0")
            cur.execute("UPDATE personas SET active = 1 WHERE id = ?", (card_id,))
            return cur.rowcount > 0

    def delete_persona(self, card_id: str) -> bool:
        with self._cursor() as cur:
            cur.execute("DELETE FROM personas WHERE id = ?", (card_id,))
            return cur.rowcount > 0

    # --- world book (M15 worldbook page) ------------------------------------
    def add_worldbook_entry(self, entry: dict[str, Any], persona_id: str = "",
                            tenant_id: str = "default") -> int:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO worldbook_entries (tenant_id, persona_id, keys_json, content,
                       order_no, position, scan_depth, sticky, cooldown, token_budget,
                       vectorized, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (tenant_id, persona_id,
                 json.dumps(entry.get("keys", []), ensure_ascii=False),
                 entry.get("content", ""), int(entry.get("order", 0)),
                 entry.get("position", "before"), int(entry.get("scan_depth", 4)),
                 int(entry.get("sticky", 0)), int(entry.get("cooldown", 0)),
                 int(entry.get("token_budget", 0)), int(bool(entry.get("vectorized", False))),
                 time.time()),
            )
            return int(cur.lastrowid)

    def list_worldbook_entries(self, persona_id: str | None = None) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            if persona_id is None:
                rows = cur.execute(
                    "SELECT * FROM worldbook_entries ORDER BY order_no DESC, id ASC"
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT * FROM worldbook_entries WHERE persona_id = ?"
                    " ORDER BY order_no DESC, id ASC", (persona_id,)
                ).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["keys"] = json.loads(data.pop("keys_json"))
            data["vectorized"] = bool(data["vectorized"])
            result.append(data)
        return result

    def update_worldbook_entry(self, entry_id: int, patch: dict[str, Any]) -> bool:
        allowed = {"content", "order_no", "position", "scan_depth", "sticky",
                   "cooldown", "token_budget", "vectorized"}
        updates = {k: v for k, v in patch.items() if k in allowed}
        if "keys" in patch:
            updates["keys_json"] = json.dumps(patch["keys"], ensure_ascii=False)
        if "vectorized" in updates:
            updates["vectorized"] = int(bool(updates["vectorized"]))
        if not updates:
            return False
        sql = "UPDATE worldbook_entries SET " + ", ".join(f"{k} = ?" for k in updates) + " WHERE id = ?"
        with self._cursor() as cur:
            cur.execute(sql, (*updates.values(), entry_id))
            return cur.rowcount > 0

    def delete_worldbook_entry(self, entry_id: int) -> bool:
        with self._cursor() as cur:
            cur.execute("DELETE FROM worldbook_entries WHERE id = ?", (entry_id,))
            return cur.rowcount > 0

    # --- generic tasks (M15 tasks page) --------------------------------------
    def add_task(self, kind: str, tenant_id: str = "default", cron_expr: str = "",
                 payload: dict[str, Any] | None = None) -> int:
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO tasks (tenant_id, kind, cron_expr, payload_json, enabled, created_at)
                   VALUES (?, ?, ?, ?, 1, ?)""",
                (tenant_id, kind, cron_expr,
                 json.dumps(payload or {}, ensure_ascii=False), time.time()),
            )
            return int(cur.lastrowid)

    def list_tasks(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        with self._cursor() as cur:
            if tenant_id:
                rows = cur.execute(
                    "SELECT * FROM tasks WHERE tenant_id = ? ORDER BY id", (tenant_id,)
                ).fetchall()
            else:
                rows = cur.execute("SELECT * FROM tasks ORDER BY id").fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["payload"] = json.loads(data.pop("payload_json"))
            data["enabled"] = bool(data["enabled"])
            result.append(data)
        return result

    def set_task_enabled(self, task_id: int, enabled: bool) -> bool:
        with self._cursor() as cur:
            cur.execute("UPDATE tasks SET enabled = ? WHERE id = ?", (int(enabled), task_id))
            return cur.rowcount > 0

    def mark_task_run(self, task_id: int) -> None:
        with self._cursor() as cur:
            cur.execute("UPDATE tasks SET last_run = ? WHERE id = ?", (time.time(), task_id))

    # --- secret ring (M13/S5.2) ---------------------------------------------
    def put_secret(self, name: str, ciphertext: bytes) -> None:
        now = time.time()
        with self._cursor() as cur:
            cur.execute(
                """INSERT INTO secrets (name, ciphertext, created_at, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET ciphertext=excluded.ciphertext,
                   updated_at=excluded.updated_at""",
                (name, ciphertext, now, now),
            )

    def get_secret(self, name: str) -> bytes | None:
        with self._cursor() as cur:
            row = cur.execute("SELECT ciphertext FROM secrets WHERE name = ?", (name,)).fetchone()
        return bytes(row[0]) if row else None

    def list_secret_names(self) -> list[str]:
        with self._cursor() as cur:
            rows = cur.execute("SELECT name FROM secrets ORDER BY name").fetchall()
        return [str(r[0]) for r in rows]

    def delete_secret(self, name: str) -> bool:
        with self._cursor() as cur:
            cur.execute("DELETE FROM secrets WHERE name = ?", (name,))
            return cur.rowcount > 0

    # --- privacy (M13/S6.4) --------------------------------------------------
    def export_user_data(self, user_id: str, tenant_id: str) -> dict[str, Any]:
        """Return all rows tied to one user, across every user-data table.

        Sessions are selected by owner, then messages follow session keys;
        scope tables are filtered by tenant + user. Secrets and personas are
        instance config, not user data, and are intentionally excluded.
        """
        with self._cursor() as cur:
            sessions = [dict(r) for r in cur.execute(
                "SELECT * FROM sessions WHERE user_id = ? AND tenant_id = ?",
                (user_id, tenant_id)).fetchall()]
            keys = [s["key"] for s in sessions]
            placeholders = ",".join("?" for _ in keys)
            messages: list[dict[str, Any]] = []
            if keys:
                messages = [dict(r) for r in cur.execute(
                    f"SELECT * FROM messages WHERE session_id IN ({placeholders})",
                    keys).fetchall()]
            episodes = [dict(r) for r in cur.execute(
                "SELECT * FROM episodes WHERE user_id = ? AND tenant_id = ?",
                (user_id, tenant_id)).fetchall()]
            emotions = [dict(r) for r in cur.execute(
                "SELECT * FROM emotion_events WHERE user_id = ? AND tenant_id = ?",
                (user_id, tenant_id)).fetchall()]
            facts = [dict(r) for r in cur.execute(
                "SELECT * FROM memory_facts WHERE user_id = ? AND tenant_id = ?",
                (user_id, tenant_id)).fetchall()]
            reminders = [dict(r) for r in cur.execute(
                "SELECT * FROM reminders WHERE user_id = ? AND tenant_id = ?",
                (user_id, tenant_id)).fetchall()]
        return {
            "user_id": user_id, "tenant_id": tenant_id,
            "sessions": sessions, "messages": messages, "episodes": episodes,
            "emotion_events": emotions, "memory_facts": facts,
            "reminders": reminders,
        }

    def delete_user_data(self, user_id: str, tenant_id: str) -> dict[str, int]:
        """Erase all rows tied to one user; returns per-table deletion counts."""
        counts: dict[str, int] = {}
        with self._cursor() as cur:
            keys = [r[0] for r in cur.execute(
                "SELECT key FROM sessions WHERE user_id = ? AND tenant_id = ?",
                (user_id, tenant_id)).fetchall()]
            if keys:
                placeholders = ",".join("?" for _ in keys)
                cur.execute(f"DELETE FROM messages WHERE session_id IN ({placeholders})", keys)
                counts["messages"] = cur.rowcount
            cur.execute("DELETE FROM sessions WHERE user_id = ? AND tenant_id = ?",
                        (user_id, tenant_id))
            counts["sessions"] = cur.rowcount
            for table in ("episodes", "emotion_events", "memory_facts", "reminders"):
                cur.execute(
                    f"DELETE FROM {table} WHERE user_id = ? AND tenant_id = ?",
                    (user_id, tenant_id))
                counts[table] = cur.rowcount
        return counts

    def purge_before(self, cutoff: float) -> dict[str, int]:
        """Retention enforcement: delete conversation data older than cutoff."""
        counts: dict[str, int] = {}
        with self._cursor() as cur:
            cur.execute("SELECT key FROM sessions WHERE updated_at < ?", (cutoff,))
            keys = [r[0] for r in cur.fetchall()]
            if keys:
                placeholders = ",".join("?" for _ in keys)
                cur.execute(f"DELETE FROM messages WHERE session_id IN ({placeholders})", keys)
                counts["messages"] = cur.rowcount
            cur.execute("DELETE FROM sessions WHERE updated_at < ?", (cutoff,))
            counts["sessions"] = cur.rowcount
            for table in ("episodes", "emotion_events", "memory_facts", "reminders"):
                cur.execute(f"DELETE FROM {table} WHERE created_at < ?", (cutoff,))
                counts[table] = cur.rowcount
        return counts

    def close(self) -> None:
        with self._lock:
            self._conn.close()
