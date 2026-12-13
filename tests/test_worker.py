from __future__ import annotations

import asyncio
from datetime import timedelta

from fastapi.testclient import TestClient

from persistent_team_agent.adapters.base import RecordingTransport
from persistent_team_agent.bootstrap import Container
from persistent_team_agent.clock import ManualClock
from persistent_team_agent.domain.models import GoalStatus
from persistent_team_agent.queue.protocol import BACKGROUND_QUEUE, INTERACTIVE_QUEUE
from persistent_team_agent.worker.runner import Worker

from .conftest import teams_message


def test_redelivered_work_item_does_not_reply_twice(
    client: TestClient,
    container: Container,
    auth: dict[str, str],
    transport: RecordingTransport,
    clock: ManualClock,
) -> None:
    client.post("/api/teams/messages", json=teams_message("w1", "hi", mention=True), headers=auth)
    lease = container.queue.receive(INTERACTIVE_QUEUE)
    assert lease is not None
    # Simulate a worker that delivered but crashed before acking.
    worker = Worker(container)
    container.queue.release(lease)
    assert worker.process_interactive_once()
    container.queue.send(INTERACTIVE_QUEUE, lease.body)  # broker redelivers a copy
    assert worker.process_interactive_once()
    assert len(transport.sent) == 1


def test_failed_reply_is_retried(
    client: TestClient,
    container: Container,
    auth: dict[str, str],
    transport: RecordingTransport,
    clock: ManualClock,
) -> None:
    client.post("/api/teams/messages", json=teams_message("w2", "hi", mention=True), headers=auth)
    transport.fail_next = 1
    worker = Worker(container, retry_delay_seconds=10)
    assert worker.process_interactive_once()
    assert transport.sent == []
    clock.advance(timedelta(seconds=11))
    assert worker.process_interactive_once()
    assert len(transport.sent) == 1


def test_background_goal_runs_separately_and_once(
    client: TestClient,
    container: Container,
    auth: dict[str, str],
    transport: RecordingTransport,
) -> None:
    text = "research compare the two rollout plans"
    client.post("/api/teams/messages", json=teams_message("g1", text, mention=True), headers=auth)
    worker = Worker(container)
    assert worker.process_interactive_once()
    assert transport.texts()[0].startswith("Started background goal")
    assert container.queue.depth(BACKGROUND_QUEUE) == 1
    assert worker.process_background_once()
    assert "Background goal finished: compare the two rollout plans" in transport.texts()[1]
    audit = container.repo.list_audit("tenant-alpha")
    delivered = [e for e in audit if e.event == "message.delivered"]
    assert {e.actor_kind.value for e in delivered} == {"service"}


def test_cancelled_goal_is_skipped(
    client: TestClient,
    container: Container,
    auth: dict[str, str],
    transport: RecordingTransport,
) -> None:
    client.post(
        "/api/teams/messages",
        json=teams_message("g2", "research slow thing", mention=True),
        headers=auth,
    )
    worker = Worker(container)
    worker.process_interactive_once()
    goal_id = transport.texts()[0].split()[3].rstrip(".")
    goal = next(
        g
        for g in (
            container.repo.get_goal(row[0]) for row in container.db.query("SELECT id FROM goals")
        )
        if g is not None and g.id.startswith(goal_id)
    )
    assert container.goals.cancel(goal.id)
    worker.process_background_once()
    assert len(transport.sent) == 1
    assert container.repo.get_goal(goal.id).status is GoalStatus.CANCELLED  # type: ignore[union-attr]


def test_async_loops_process_work_and_stop(
    client: TestClient,
    container: Container,
    auth: dict[str, str],
    transport: RecordingTransport,
) -> None:
    client.post(
        "/api/teams/messages", json=teams_message("w3", "hi", kind="personal"), headers=auth
    )

    async def scenario() -> None:
        stop = asyncio.Event()
        task = asyncio.create_task(Worker(container).run(stop))
        for _ in range(200):
            if transport.sent:
                break
            await asyncio.sleep(0.01)
        stop.set()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(scenario())
    assert len(transport.sent) == 1
