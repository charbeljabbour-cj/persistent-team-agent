"""At-least-once work queue contract.

``receive`` leases a message for a visibility timeout. A consumer must ``ack`` after its side
effects are durable; an unacknowledged lease becomes visible again and is redelivered. Messages
that exceed ``max_attempts`` move to a dead-letter state instead of looping forever.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

INTERACTIVE_QUEUE = "interactive"
BACKGROUND_QUEUE = "background"


@dataclass(frozen=True)
class Lease:
    message_id: str
    queue: str
    body: str
    attempts: int
    token: str


class WorkQueue(Protocol):
    def send(self, queue: str, body: str, *, delay_seconds: float = 0) -> str: ...
    def receive(self, queue: str) -> Lease | None: ...
    def ack(self, lease: Lease) -> bool: ...
    def release(self, lease: Lease, *, delay_seconds: float = 0) -> None: ...
    def dead_letters(self, queue: str) -> list[str]: ...
    def depth(self, queue: str) -> int: ...
