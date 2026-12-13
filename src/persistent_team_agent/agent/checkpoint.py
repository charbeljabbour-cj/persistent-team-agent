"""LangGraph checkpointer selection matching the application database."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver


def _noop() -> None:
    return None


@dataclass(frozen=True)
class CheckpointerHandle:
    saver: BaseCheckpointSaver[Any]
    close: Callable[[], None] = _noop


def build_checkpointer(database_url: str) -> CheckpointerHandle:
    if database_url.startswith("sqlite:///"):
        path = database_url.removeprefix("sqlite:///")
        if path == ":memory:":
            return CheckpointerHandle(InMemorySaver())
        conn = sqlite3.connect(path, check_same_thread=False)
        return CheckpointerHandle(SqliteSaver(conn), conn.close)
    if database_url.startswith(("postgresql://", "postgres://")):
        import psycopg
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row

        pg = psycopg.connect(database_url, autocommit=True, row_factory=dict_row)
        saver = PostgresSaver(pg)
        saver.setup()
        return CheckpointerHandle(saver, pg.close)
    raise ValueError("unsupported database URL for checkpointing")
