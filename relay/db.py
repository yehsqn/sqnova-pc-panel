"""Tiny database layer for the relay: SQLite locally/in tests, PostgreSQL (Neon) in production.

SQL is written once with ``?`` placeholders and translated for psycopg. Calls are
synchronous and run in a worker thread, guarded by a lock; relay traffic is small
and session lookups are cached in memory by the account service.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from typing import Any

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        created_at BIGINT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        user_agent TEXT NOT NULL DEFAULT '',
        created_at BIGINT NOT NULL,
        last_seen_at BIGINT NOT NULL,
        expires_at BIGINT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (user_id)",
    """CREATE TABLE IF NOT EXISTS pcs (
        pc_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        name TEXT NOT NULL DEFAULT '',
        created_at BIGINT NOT NULL,
        last_seen_at BIGINT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_pcs_owner ON pcs (owner_id)",
)


def normalize_database_url(url: str | None) -> str:
    """Empty -> local SQLite file. Accepts postgres:// and postgresql:// (Neon/Supabase)."""
    raw = (url or "").strip()
    if not raw:
        return "sqlite:///relay_data.db"
    return raw


class Database:
    def __init__(self, url: str | None = None) -> None:
        self.url = normalize_database_url(url)
        self.kind = "pg" if self.url.startswith(("postgres://", "postgresql://")) else "sqlite"
        self._lock = threading.Lock()
        self._conn: Any = None

    # -- connection -----------------------------------------------------
    def _connect(self) -> Any:
        if self.kind == "pg":
            import psycopg  # imported lazily: only needed on Render

            return psycopg.connect(self.url, autocommit=True)
        path = self.url.split("sqlite:///", 1)[-1] if self.url.startswith("sqlite:///") else ":memory:"
        conn = sqlite3.connect(path or ":memory:", check_same_thread=False, isolation_level=None)
        if path not in ("", ":memory:"):
            conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.kind == "pg" else sql

    def _run(self, sql: str, params: tuple[Any, ...], fetch: str | None) -> Any:
        with self._lock:
            for attempt in (0, 1):
                if self._conn is None:
                    self._conn = self._connect()
                try:
                    cur = self._conn.execute(self._sql(sql), params)
                    if fetch == "one":
                        return cur.fetchone()
                    if fetch == "all":
                        return cur.fetchall()
                    return cur.rowcount
                except Exception as exc:
                    # Dropped Postgres connections (Neon scales to zero) are retried once.
                    if self.kind == "pg" and attempt == 0 and _is_connection_error(exc):
                        try:
                            self._conn.close()
                        except Exception:
                            pass
                        self._conn = None
                        continue
                    raise
        return None

    # -- public API -----------------------------------------------------
    def init_sync(self) -> None:
        for stmt in SCHEMA:
            self._run(stmt, (), None)

    async def init(self) -> None:
        await asyncio.to_thread(self.init_sync)

    async def execute(self, sql: str, *params: Any) -> int:
        return await asyncio.to_thread(self._run, sql, params, None)

    async def fetchone(self, sql: str, *params: Any) -> tuple[Any, ...] | None:
        return await asyncio.to_thread(self._run, sql, params, "one")

    async def fetchall(self, sql: str, *params: Any) -> list[tuple[Any, ...]]:
        return list(await asyncio.to_thread(self._run, sql, params, "all") or [])

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None


def _is_connection_error(exc: Exception) -> bool:
    name = type(exc).__name__
    return name in ("OperationalError", "InterfaceError") or "closed" in str(exc).lower()


def is_unique_violation(exc: Exception) -> bool:
    text = f"{type(exc).__name__} {exc}".lower()
    return "unique" in text or "integrity" in text or "duplicate" in text
