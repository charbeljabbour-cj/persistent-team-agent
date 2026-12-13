"""Optional PostgreSQL integration test. Runs only when PTA_TEST_POSTGRES_URL is set."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from persistent_team_agent.clock import ManualClock
from persistent_team_agent.domain.models import ConversationKind, ConversationReference
from persistent_team_agent.queue.sql import SqlQueue
from persistent_team_agent.storage.database import Database
from persistent_team_agent.storage.sql import SqlRepository

POSTGRES_URL = os.environ.get("PTA_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="PTA_TEST_POSTGRES_URL not set")


def test_repository_and_queue_on_postgres() -> None:
    assert POSTGRES_URL is not None
    clock = ManualClock(datetime(2026, 12, 14, 8, 0, tzinfo=UTC))
    db = Database.connect(POSTGRES_URL)
    try:
        repo = SqlRepository(db, clock)
        activity = uuid.uuid4().hex
        assert repo.record_activity_once("teams", "tenant-alpha", activity)
        assert not repo.record_activity_once("teams", "tenant-alpha", activity)
        reference = ConversationReference(
            platform="teams",
            tenant_id="tenant-alpha",
            conversation_id=f"19:{activity}",
            kind=ConversationKind.CHANNEL,
            service_url="https://teams-gateway.example.com",
            bot_id="team-agent-bot",
        )
        due = clock.now() + timedelta(minutes=1)
        schedule = repo.create_schedule(
            reference=reference, message="m", due_at=due, created_by="u", source_key=activity
        )
        claimed = repo.claim_due_schedules(due, due + timedelta(minutes=1), 50)
        assert schedule.id in {c.id for c in claimed}
        queue = SqlQueue(db, clock)
        queue.send(activity, "body")
        lease = queue.receive(activity)
        assert lease is not None and queue.ack(lease)
    finally:
        db.close()
