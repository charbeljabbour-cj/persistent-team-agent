"""In-process queue with the same lease semantics as the durable queue. Useful for tests."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from persistent_team_agent.clock import Clock
from persistent_team_agent.queue.protocol import Lease


@dataclass
class _Entry:
    id: str
    queue: str
    body: str
    available_at: datetime
    attempts: int = 0
    token: str | None = None
    dead: bool = False


class InMemoryQueue:
    def __init__(
        self, clock: Clock, *, visibility_timeout: float = 60, max_attempts: int = 5
    ) -> None:
        self._clock = clock
        self._visibility = timedelta(seconds=visibility_timeout)
        self._max_attempts = max_attempts
        self._entries: list[_Entry] = []
        self._lock = threading.Lock()

    def send(self, queue: str, body: str, *, delay_seconds: float = 0) -> str:
        entry = _Entry(
            id=uuid.uuid4().hex,
            queue=queue,
            body=body,
            available_at=self._clock.now() + timedelta(seconds=delay_seconds),
        )
        with self._lock:
            self._entries.append(entry)
        return entry.id

    def receive(self, queue: str) -> Lease | None:
        now = self._clock.now()
        with self._lock:
            for entry in self._entries:
                if entry.queue != queue or entry.dead or entry.available_at > now:
                    continue
                if entry.attempts >= self._max_attempts:
                    entry.dead = True
                    continue
                entry.attempts += 1
                entry.token = uuid.uuid4().hex
                entry.available_at = now + self._visibility
                return Lease(entry.id, queue, entry.body, entry.attempts, entry.token)
        return None

    def ack(self, lease: Lease) -> bool:
        with self._lock:
            for index, entry in enumerate(self._entries):
                if entry.id == lease.message_id and entry.token == lease.token:
                    del self._entries[index]
                    return True
        return False

    def release(self, lease: Lease, *, delay_seconds: float = 0) -> None:
        with self._lock:
            for entry in self._entries:
                if entry.id == lease.message_id and entry.token == lease.token:
                    entry.token = None
                    entry.available_at = self._clock.now() + timedelta(seconds=delay_seconds)

    def dead_letters(self, queue: str) -> list[str]:
        with self._lock:
            return [e.body for e in self._entries if e.queue == queue and e.dead]

    def depth(self, queue: str) -> int:
        with self._lock:
            return sum(1 for e in self._entries if e.queue == queue and not e.dead)
