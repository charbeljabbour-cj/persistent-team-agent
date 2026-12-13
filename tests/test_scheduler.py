from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from persistent_team_agent.adapters.base import RecordingTransport
from persistent_team_agent.clock import ManualClock
from persistent_team_agent.domain.models import (
    Actor,
    ActorKind,
    ConversationKind,
    ConversationReference,
    ScheduleStatus,
)
from persistent_team_agent.memory.service import AuthorizationError, Principal
from persistent_team_agent.worker.runner import Worker

from .conftest import ContainerFactory

CHANNEL = ConversationReference(
    platform="teams",
    tenant_id="tenant-alpha",
    conversation_id="19:release",
    kind=ConversationKind.CHANNEL,
    service_url="https://teams-gateway.example.com",
    bot_id="team-agent-bot",
)
AVERY = Principal(Actor(id="u-avery"), CHANNEL)
FRIDAY = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)


def _reminders(transport: RecordingTransport) -> list[str]:
    return [t for t in transport.texts() if t.startswith("Reminder:")]


def test_not_delivered_before_due(
    make_container: ContainerFactory, clock: ManualClock, transport: RecordingTransport
) -> None:
    c = make_container()
    c.scheduler.schedule(AVERY, "post notes", FRIDAY, source_key="s1")
    clock.set(FRIDAY - timedelta(minutes=1))
    assert c.scheduler.tick() == []
    clock.set(FRIDAY)
    assert len(c.scheduler.tick()) == 1
    assert _reminders(transport) == ["Reminder: post notes"]


def test_survives_restart_without_duplicate_delivery(
    make_container: ContainerFactory, clock: ManualClock, transport: RecordingTransport
) -> None:
    first = make_container(scheduler_lease_seconds=60)
    follow_up = first.scheduler.schedule(AVERY, "publish release notes", FRIDAY, source_key="s1")
    clock.set(FRIDAY + timedelta(minutes=1))

    # Crash window: the message reached the platform but the process died before the
    # schedule row was marked delivered. Simulate by delivering, then skipping the mark.
    claimed = first.repo.claim_due_schedules(clock.now(), clock.now() + timedelta(seconds=60), 10)
    assert [c.id for c in claimed] == [follow_up.id]
    first.delivery.deliver(
        claimed[0].reference,
        "Reminder: publish release notes",
        idempotency_key=f"schedule:{follow_up.id}",
    )
    first.close()

    # Restart before lease expiry: the row is still leased, nothing happens.
    second = make_container(scheduler_lease_seconds=60)
    assert Worker(second).run_scheduler_once() == 0
    second.close()

    # Restart after lease expiry: reclaimed, the ledger suppresses a second send.
    clock.advance(timedelta(minutes=2))
    third = make_container(scheduler_lease_seconds=60)
    assert Worker(third).run_scheduler_once() == 1
    assert third.repo.get_schedule(follow_up.id).status is ScheduleStatus.DELIVERED  # type: ignore[union-attr]
    assert _reminders(transport) == ["Reminder: publish release notes"]

    clock.advance(timedelta(days=1))
    assert Worker(make_container()).run_scheduler_once() == 0
    assert len(_reminders(transport)) == 1


def test_transport_failure_is_retried_after_lease(
    make_container: ContainerFactory, clock: ManualClock, transport: RecordingTransport
) -> None:
    c = make_container(scheduler_lease_seconds=30)
    c.scheduler.schedule(AVERY, "standup", FRIDAY, source_key="s1")
    clock.set(FRIDAY)
    transport.fail_next = 1
    assert c.scheduler.tick() == []
    clock.advance(timedelta(seconds=31))
    assert len(c.scheduler.tick()) == 1
    assert _reminders(transport) == ["Reminder: standup"]


def test_cancel_prevents_delivery_and_is_conversation_scoped(
    make_container: ContainerFactory, clock: ManualClock, transport: RecordingTransport
) -> None:
    c = make_container()
    follow_up = c.scheduler.schedule(AVERY, "retro", FRIDAY, source_key="s1")
    elsewhere = Principal(Actor(id="u-avery"), CHANNEL.model_copy(update={"conversation_id": "x"}))
    with pytest.raises(AuthorizationError):
        c.scheduler.cancel(elsewhere, follow_up.id)
    assert c.scheduler.cancel(AVERY, follow_up.id)
    clock.set(FRIDAY + timedelta(hours=1))
    assert c.scheduler.tick() == []
    assert _reminders(transport) == []


def test_only_users_or_service_can_schedule(make_container: ContainerFactory) -> None:
    c = make_container()
    bot = Principal(Actor(id="other-bot", kind=ActorKind.BOT), CHANNEL)
    with pytest.raises(AuthorizationError):
        c.scheduler.schedule(bot, "spam", FRIDAY, source_key="s1")
    with pytest.raises(ValueError):
        c.scheduler.schedule(AVERY, "past", datetime(2020, 1, 1, tzinfo=UTC), source_key="s2")
