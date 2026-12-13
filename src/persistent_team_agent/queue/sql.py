"""Durable queue stored in the application database (SQLite or PostgreSQL)."""

from __future__ import annotations

import uuid
from datetime import timedelta

from persistent_team_agent.clock import Clock, to_iso
from persistent_team_agent.queue.protocol import Lease
from persistent_team_agent.storage.database import Database
from persistent_team_agent.storage.schema import migrate


class SqlQueue:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        *,
        visibility_timeout: float = 60,
        max_attempts: int = 5,
    ) -> None:
        self._db = db
        self._clock = clock
        self._visibility = timedelta(seconds=visibility_timeout)
        self._max_attempts = max_attempts
        migrate(db)

    def send(self, queue: str, body: str, *, delay_seconds: float = 0) -> str:
        message_id = uuid.uuid4().hex
        now = self._clock.now()
        self._db.execute(
            "INSERT INTO queue_messages (id, queue, body, status, available_at, attempts, "
            "enqueued_at) VALUES (?, ?, ?, 'ready', ?, 0, ?)",
            (
                message_id,
                queue,
                body,
                to_iso(now + timedelta(seconds=delay_seconds)),
                to_iso(now),
            ),
        )
        return message_id

    def receive(self, queue: str) -> Lease | None:
        now = self._clock.now()
        now_iso = to_iso(now)
        with self._db.transaction():
            self._db.execute(
                "UPDATE queue_messages SET status = 'dead' WHERE queue = ? AND status = 'ready' "
                "AND available_at <= ? AND attempts >= ?",
                (queue, now_iso, self._max_attempts),
            )
            rows = self._db.query(
                "SELECT id, body, attempts FROM queue_messages WHERE queue = ? "
                "AND status = 'ready' AND available_at <= ? ORDER BY available_at, enqueued_at "
                "LIMIT 5",
                (queue, now_iso),
            )
            for message_id, body, attempts in rows:
                token = uuid.uuid4().hex
                won = self._db.execute(
                    "UPDATE queue_messages SET attempts = attempts + 1, lease_token = ?, "
                    "available_at = ? WHERE id = ? AND status = 'ready' AND available_at <= ?",
                    (token, to_iso(now + self._visibility), message_id, now_iso),
                )
                if won == 1:
                    return Lease(message_id, queue, body, int(attempts) + 1, token)
        return None

    def ack(self, lease: Lease) -> bool:
        deleted = self._db.execute(
            "DELETE FROM queue_messages WHERE id = ? AND lease_token = ?",
            (lease.message_id, lease.token),
        )
        return deleted == 1

    def release(self, lease: Lease, *, delay_seconds: float = 0) -> None:
        self._db.execute(
            "UPDATE queue_messages SET lease_token = NULL, available_at = ? "
            "WHERE id = ? AND lease_token = ?",
            (
                to_iso(self._clock.now() + timedelta(seconds=delay_seconds)),
                lease.message_id,
                lease.token,
            ),
        )

    def dead_letters(self, queue: str) -> list[str]:
        rows = self._db.query(
            "SELECT body FROM queue_messages WHERE queue = ? AND status = 'dead' "
            "ORDER BY enqueued_at",
            (queue,),
        )
        return [str(r[0]) for r in rows]

    def depth(self, queue: str) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) FROM queue_messages WHERE queue = ? AND status = 'ready'", (queue,)
        )
        return int(row[0]) if row else 0
