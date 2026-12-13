from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from persistent_team_agent.adapters.base import RecordingTransport
from persistent_team_agent.bootstrap import Container
from persistent_team_agent.domain.models import (
    SERVICE_ACTOR,
    Actor,
    ActorKind,
    ConversationKind,
    ConversationReference,
    MemoryVisibility,
)
from persistent_team_agent.memory.service import AuthorizationError, Principal
from persistent_team_agent.worker.runner import Worker

from .conftest import TENANT, teams_message


def _ref(conversation: str, kind: ConversationKind, tenant: str = TENANT) -> ConversationReference:
    return ConversationReference(
        platform="teams",
        tenant_id=tenant,
        conversation_id=conversation,
        kind=kind,
        service_url="https://teams-gateway.example.com",
        bot_id="team-agent-bot",
    )


AVERY = Actor(id="u-avery", display_name="Avery")
BLAKE = Actor(id="u-blake", display_name="Blake")
CHANNEL = _ref("19:general", ConversationKind.CHANNEL)
OTHER_CHANNEL = _ref("19:finance", ConversationKind.CHANNEL)
AVERY_DM = _ref("a:dm-avery", ConversationKind.PERSONAL)
BLAKE_DM = _ref("a:dm-blake", ConversationKind.PERSONAL)
FOREIGN_CHANNEL = _ref("19:general", ConversationKind.CHANNEL, tenant="tenant-bravo")


def _contents(container: Container, principal: Principal) -> set[str]:
    return {record.content for record in container.memory.recall(principal)}


@pytest.fixture
def seeded(container: Container) -> Container:
    memory = container.memory
    memory.remember(
        Principal(AVERY, CHANNEL),
        "deploys freeze on Fridays",
        MemoryVisibility.SHARED,
        source_key="s1",
    )
    memory.remember(
        Principal(BLAKE, OTHER_CHANNEL),
        "budget review is confidential",
        MemoryVisibility.SHARED,
        source_key="s2",
    )
    memory.remember(
        Principal(AVERY, AVERY_DM),
        "avery prefers async updates",
        MemoryVisibility.PRIVATE,
        source_key="s3",
    )
    memory.remember(
        Principal(Actor(id="u-avery"), FOREIGN_CHANNEL),
        "other tenant fact",
        MemoryVisibility.SHARED,
        source_key="s4",
    )
    return container


def test_shared_memory_is_scoped_to_its_conversation(seeded: Container) -> None:
    assert _contents(seeded, Principal(BLAKE, CHANNEL)) == {"deploys freeze on Fridays"}
    assert _contents(seeded, Principal(AVERY, OTHER_CHANNEL)) == {"budget review is confidential"}


def test_memory_never_crosses_tenants(seeded: Container) -> None:
    assert _contents(seeded, Principal(AVERY, FOREIGN_CHANNEL)) == {"other tenant fact"}
    assert "other tenant fact" not in _contents(seeded, Principal(AVERY, CHANNEL))


def test_private_memory_only_for_owner_in_personal_chat(seeded: Container) -> None:
    assert "avery prefers async updates" in _contents(seeded, Principal(AVERY, AVERY_DM))
    # Not to another user, even in their own 1:1 chat.
    assert _contents(seeded, Principal(BLAKE, BLAKE_DM)) == set()
    # Not into a shared conversation, even when the owner asks.
    assert "avery prefers async updates" not in _contents(seeded, Principal(AVERY, CHANNEL))


def test_service_actor_sees_shared_only_and_cannot_write_private(seeded: Container) -> None:
    assert _contents(seeded, Principal(SERVICE_ACTOR, AVERY_DM)) == set()
    assert _contents(seeded, Principal(SERVICE_ACTOR, CHANNEL)) == {"deploys freeze on Fridays"}
    with pytest.raises(AuthorizationError):
        seeded.memory.remember(
            Principal(SERVICE_ACTOR, AVERY_DM), "x", MemoryVisibility.PRIVATE, source_key="s5"
        )
    bot = Actor(id="other-bot", kind=ActorKind.BOT)
    with pytest.raises(AuthorizationError):
        seeded.memory.remember(
            Principal(bot, CHANNEL), "x", MemoryVisibility.SHARED, source_key="s6"
        )


def test_remember_is_idempotent_per_source_key(container: Container) -> None:
    principal = Principal(AVERY, CHANNEL)
    first = container.memory.remember(principal, "fact", MemoryVisibility.SHARED, source_key="k")
    again = container.memory.remember(principal, "fact", MemoryVisibility.SHARED, source_key="k")
    assert first.id == again.id
    assert len(container.memory.recall(principal)) == 1


def test_agent_cannot_disclose_private_memory_into_channel(
    client: TestClient, container: Container, auth: dict[str, str], transport: RecordingTransport
) -> None:
    dm = {"conversation_id": "a:dm-avery", "kind": "personal"}
    client.post(
        "/api/teams/messages",
        json=teams_message("p1", "remember privately that my salary review is Tuesday", **dm),
        headers=auth,
    )
    client.post(
        "/api/teams/messages",
        json=teams_message("p2", "what do you remember?", mention=True),
        headers=auth,
    )
    Worker(container).drain()
    channel_replies = [
        r.payload["text"] for r in transport.sent if "19:general" in str(r.payload["conversation"])
    ]
    assert channel_replies == ["I have nothing stored for this context yet."]
    assert not any("salary" in str(r.payload["text"]) for r in transport.sent[1:])
