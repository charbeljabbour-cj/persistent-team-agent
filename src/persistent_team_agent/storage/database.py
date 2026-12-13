"""Thin, thread-safe SQL access layer over SQLite (default) or PostgreSQL (optional extra).

SQL is written once with ``?`` placeholders and portable constructs (``ON CONFLICT``,
string ids, ISO-8601 UTC timestamps) so the same repository runs on both engines.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Literal

Dialect = Literal["sqlite", "postgres"]


class Database:
    def __init__(self, connection: Any, dialect: Dialect) -> None:
        self._conn = connection
        self.dialect: Dialect = dialect
        self._lock = threading.RLock()
        self._depth = 0

    @classmethod
    def connect(cls, url: str) -> Database:
        if url.startswith("sqlite:///"):
            path = url.removeprefix("sqlite:///")
            conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA foreign_keys = ON")
            if path != ":memory:":
                conn.execute("PRAGMA journal_mode = WAL")
            return cls(conn, "sqlite")
        if url.startswith(("postgresql://", "postgres://")):
            import psycopg

            return cls(psycopg.connect(url, autocommit=True), "postgres")
        raise ValueError("unsupported database URL scheme; use sqlite:/// or postgresql://")

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.dialect == "postgres" else sql

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self._lock:
            cursor = self._conn.execute(self._sql(sql), tuple(params))
            return int(cursor.rowcount)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
        with self._lock:
            cursor = self._conn.execute(self._sql(sql), tuple(params))
            return [tuple(row) for row in cursor.fetchall()]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> tuple[Any, ...] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Serialize a unit of work. Nested calls join the outer transaction."""
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self._depth = 1
            try:
                if self.dialect == "sqlite":
                    self._conn.execute("BEGIN IMMEDIATE")
                    try:
                        yield
                    except BaseException:
                        self._conn.execute("ROLLBACK")
                        raise
                    self._conn.execute("COMMIT")
                else:
                    with self._conn.transaction():
                        yield
            finally:
                self._depth = 0

    def close(self) -> None:
        with self._lock:
            self._conn.close()
