from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest

from persistent_team_agent.clock import ManualClock
from persistent_team_agent.queue.memory import InMemoryQueue
from persistent_team_agent.queue.protocol import WorkQueue
from persistent_team_agent.queue.sql import SqlQueue
from persistent_team_agent.storage.database import Database


@pytest.fixture(params=["memory", "sql"])
def queue(
    request: pytest.FixtureRequest, clock: ManualClock, tmp_path: Path
) -> Iterator[WorkQueue]:
    if request.param == "memory":
        yield InMemoryQueue(clock, visibility_timeout=30, max_attempts=3)
        return
    db = Database.connect(f"sqlite:///{tmp_path / 'queue.db'}")
    yield SqlQueue(db, clock, visibility_timeout=30, max_attempts=3)
    db.close()


def test_unacked_message_is_redelivered_after_visibility_timeout(
    queue: WorkQueue, clock: ManualClock
) -> None:
    queue.send("q", "job")
    first = queue.receive("q")
    assert first is not None and first.attempts == 1
    assert queue.receive("q") is None  # leased
    clock.advance(timedelta(seconds=31))
    second = queue.receive("q")
    assert second is not None and second.body == "job" and second.attempts == 2
    assert not queue.ack(first)  # stale lease cannot ack
    assert queue.ack(second)
    clock.advance(timedelta(minutes=5))
    assert queue.receive("q") is None


def test_release_and_dead_letter(queue: WorkQueue, clock: ManualClock) -> None:
    queue.send("q", "poison")
    for _ in range(3):
        lease = queue.receive("q")
        assert lease is not None
        queue.release(lease)
    assert queue.receive("q") is None
    assert queue.dead_letters("q") == ["poison"]


def test_delay_and_queue_isolation(queue: WorkQueue, clock: ManualClock) -> None:
    queue.send("a", "later", delay_seconds=60)
    queue.send("b", "now")
    assert queue.receive("a") is None
    lease = queue.receive("b")
    assert lease is not None and lease.body == "now"
    clock.advance(timedelta(seconds=61))
    later = queue.receive("a")
    assert later is not None and later.body == "later"


def test_sql_queue_survives_restart(clock: ManualClock, tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'durable.db'}"
    db = Database.connect(url)
    SqlQueue(db, clock).send("q", "persisted")
    db.close()
    db = Database.connect(url)
    lease = SqlQueue(db, clock).receive("q")
    db.close()
    assert lease is not None and lease.body == "persisted"
