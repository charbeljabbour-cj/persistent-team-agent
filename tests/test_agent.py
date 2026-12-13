from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import pytest

from persistent_team_agent.adapters.base import RecordingTransport
from persistent_team_agent.agent.llm import ChatMessage
from persistent_team_agent.agent.timeparse import resolve_when
from persistent_team_agent.clock import ManualClock
from persistent_team_agent.domain.models import (
    Actor,
    ConversationKind,
    ConversationReference,
    WorkItem,
    WorkKind,
)

from .conftest import ContainerFactory

DM = ConversationReference(
    platform="teams",
    tenant_id="tenant-alpha",
    conversation_id="a:dm-avery",
    kind=ConversationKind.PERSONAL,
    service_url="https://teams-gateway.example.com",
    bot_id="team-agent-bot",
)


def _item(source: str, text: str) -> WorkItem:
    return WorkItem(
        kind=WorkKind.REPLY, source_key=source, reference=DM, actor=Actor(id="u-avery"), text=text
    )


def test_checkpointed_history_survives_restart(make_container: ContainerFactory) -> None:
    first = make_container()
    first.agent.respond(_item("h1", "hello there"))
    first.agent.respond(_item("h2", "remember that I like short updates"))
    first.close()
    restarted = make_container()
    history = restarted.agent.history(DM)
    assert [turn["role"] for turn in history] == ["user", "assistant"] * 2
    assert history[2]["content"] == "remember that I like short updates"


def test_unparseable_model_output_falls_back_to_plain_reply(
    make_container: ContainerFactory, transport: RecordingTransport
) -> None:
    class Rambler:
        name = "rambler"

        def complete(self, messages: Sequence[ChatMessage]) -> str:
            return "Sure! Here is some prose instead of JSON."

    container = make_container()
    container.agent._model = Rambler()  # swap provider behind the protocol
    outcome = container.agent.respond(_item("f1", "hi"))
    assert outcome.reply == "Sure! Here is some prose instead of JSON."
    assert outcome.effects == ()


def test_unknown_time_expression_is_handled(make_container: ContainerFactory) -> None:
    outcome = make_container().agent.respond(_item("t1", "remind me someday to stretch"))
    assert "could not work out when" in outcome.reply
    assert outcome.effects == ()


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("friday", datetime(2026, 12, 18, 9, 0, tzinfo=UTC)),
        ("on monday", datetime(2026, 12, 21, 9, 0, tzinfo=UTC)),
        ("tomorrow", datetime(2026, 12, 15, 9, 0, tzinfo=UTC)),
        ("in 2 hours", datetime(2026, 12, 14, 10, 0, tzinfo=UTC)),
        ("in 30 minutes", datetime(2026, 12, 14, 8, 30, tzinfo=UTC)),
    ],
)
def test_resolve_when(clock: ManualClock, expression: str, expected: datetime) -> None:
    assert resolve_when(expression, clock.now()) == expected
