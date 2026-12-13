from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from persistent_team_agent.bootstrap import Container
from persistent_team_agent.queue.protocol import INTERACTIVE_QUEUE

from .conftest import teams_message, webhook_event


def test_record_activity_once_is_atomic_under_concurrency(container: Container) -> None:
    results: list[bool] = []
    barrier = threading.Barrier(8)

    def claim() -> None:
        barrier.wait()
        results.append(container.repo.record_activity_once("teams", "tenant-alpha", "dup-1"))

    threads = [threading.Thread(target=claim) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 1
    assert results.count(False) == 7


def test_dedup_is_scoped_by_tenant_and_platform(container: Container) -> None:
    repo = container.repo
    assert repo.record_activity_once("teams", "tenant-alpha", "x")
    assert repo.record_activity_once("teams", "tenant-bravo", "x")
    assert repo.record_activity_once("webhook", "tenant-alpha", "x")
    assert not repo.record_activity_once("teams", "tenant-alpha", "x")


def test_duplicate_delivery_enqueues_one_work_item(
    client: TestClient, container: Container, auth: dict[str, str]
) -> None:
    payload = teams_message("m-1", "status?", mention=True)
    statuses = [
        client.post("/api/teams/messages", json=payload, headers=auth).json()["status"]
        for _ in range(3)
    ]
    assert statuses == ["queued", "duplicate", "duplicate"]
    assert container.queue.depth(INTERACTIVE_QUEUE) == 1


def test_message_and_app_mention_events_collapse_to_one(
    client: TestClient, container: Container, auth: dict[str, str]
) -> None:
    message = webhook_event("100.01", "status?", mention=True)
    mention = webhook_event("100.01", "status?", mention=True, event_type="app_mention")
    first = client.post("/api/webhook/messages", json=message, headers=auth).json()
    second = client.post("/api/webhook/messages", json=mention, headers=auth).json()
    assert (first["status"], second["status"]) == ("queued", "duplicate")
    assert container.queue.depth(INTERACTIVE_QUEUE) == 1


def test_failed_enqueue_releases_dedup_marker(
    client: TestClient, container: Container, auth: dict[str, str]
) -> None:
    original_send = container.queue.send
    calls = {"n": 0}

    def flaky_send(queue: str, body: str, *, delay_seconds: float = 0) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("queue unavailable")
        return original_send(queue, body, delay_seconds=delay_seconds)

    container.queue.send = flaky_send  # type: ignore[method-assign]
    payload = teams_message("m-2", "hello", kind="personal")
    assert client.post("/api/teams/messages", json=payload, headers=auth).status_code == 503
    retry = client.post("/api/teams/messages", json=payload, headers=auth)
    assert retry.json()["status"] == "queued"
