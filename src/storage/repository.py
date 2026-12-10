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

    def close(self) -> None:
        with self._lock:
            self._conn.close()
