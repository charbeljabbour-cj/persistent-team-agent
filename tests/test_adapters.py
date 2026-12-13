"""Contract tests every chat adapter must pass."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from persistent_team_agent.adapters.base import AdapterError, ChatAdapter, RecordingTransport
from persistent_team_agent.adapters.teams_style import TeamsStyleAdapter
from persistent_team_agent.adapters.webhook import WebhookAdapter
from persistent_team_agent.domain.models import ActorKind, ConversationKind

from .conftest import BOT_ID, TENANT, WEBHOOK_URL, teams_message, webhook_event


@dataclass(frozen=True)
class Fixtures:
    make_adapter: Callable[[RecordingTransport], ChatAdapter]
    personal: dict[str, Any]
    channel_mention: dict[str, Any]
    channel_plain: dict[str, Any]
    group_plain: dict[str, Any]
    threaded_mention: dict[str, Any]
    bot_authored: dict[str, Any]
    non_message: dict[str, Any]
    malformed: dict[str, Any]


TEAMS = Fixtures(
    make_adapter=lambda t: TeamsStyleAdapter(t, bot_id=BOT_ID),
    personal=teams_message("t1", "hello", conversation_id="a:dm", kind="personal"),
    channel_mention=teams_message("t2", "status?", mention=True),
    channel_plain=teams_message("t3", "fyi"),
    group_plain=teams_message("t4", "fyi", conversation_id="19:group", kind="groupChat"),
    threaded_mention=teams_message(
        "t5", "and this?", conversation_id="19:general;messageid=root-7", mention=True
    ),
    bot_authored=teams_message("t6", "beep", role="bot", sender="other-bot"),
    non_message={"type": "conversationUpdate", "id": "t7"},
    malformed={"type": "message", "id": "t8", "serviceUrl": "https://x.example.com"},
)

WEBHOOK = Fixtures(
    make_adapter=lambda t: WebhookAdapter(t, bot_id=BOT_ID, api_base_url=WEBHOOK_URL),
    personal=webhook_event("1.1", "hello", channel="D-dm", channel_type="im"),
    channel_mention=webhook_event("1.2", "status?", mention=True),
    channel_plain=webhook_event("1.3", "fyi"),
    group_plain=webhook_event("1.4", "fyi", channel="G-group", channel_type="mpim"),
    threaded_mention=webhook_event("1.5", "and this?", mention=True, thread_ts="root-7"),
    bot_authored=webhook_event("1.6", "beep", user=None, bot_author="B-other"),
    non_message={"type": "url_verification", "challenge": "abc"},
    malformed={"type": "event_callback", "team_id": TENANT, "event": {"type": "message"}},
)


@pytest.fixture(params=[TEAMS, WEBHOOK], ids=["teams-style", "webhook"])
def case(request: pytest.FixtureRequest) -> Fixtures:
    fixtures: Fixtures = request.param
    return fixtures


def test_personal_message(case: Fixtures) -> None:
    activity = case.make_adapter(RecordingTransport()).parse(case.personal)
    assert activity is not None
    assert activity.reference.kind is ConversationKind.PERSONAL
    assert activity.tenant_id == TENANT
    assert activity.actor.kind is ActorKind.USER
    assert activity.text == "hello"


def test_mention_detection_and_markup_stripping(case: Fixtures) -> None:
    adapter = case.make_adapter(RecordingTransport())
    mentioned = adapter.parse(case.channel_mention)
    plain = adapter.parse(case.channel_plain)
    assert mentioned is not None and plain is not None
    assert mentioned.mentions_bot and mentioned.text == "status?"
    assert not plain.mentions_bot
    assert mentioned.reference.kind is ConversationKind.CHANNEL


def test_group_conversation_kind(case: Fixtures) -> None:
    activity = case.make_adapter(RecordingTransport()).parse(case.group_plain)
    assert activity is not None and activity.reference.kind is ConversationKind.GROUP


def test_bot_authors_are_marked(case: Fixtures) -> None:
    activity = case.make_adapter(RecordingTransport()).parse(case.bot_authored)
    assert activity is not None and activity.actor.kind is ActorKind.BOT


def test_non_message_events_are_ignored_and_malformed_rejected(case: Fixtures) -> None:
    adapter = case.make_adapter(RecordingTransport())
    assert adapter.parse(case.non_message) is None
    with pytest.raises(AdapterError):
        adapter.parse(case.malformed)


def test_reply_round_trips_to_same_conversation_and_thread(case: Fixtures) -> None:
    transport = RecordingTransport()
    adapter = case.make_adapter(transport)
    activity = adapter.parse(case.threaded_mention)
    assert activity is not None and activity.reference.thread_id == "root-7"
    message_id = adapter.send(activity.reference, "answer", idempotency_key="reply:x")
    assert message_id == "msg-1"
    [request] = transport.sent
    assert request.idempotency_key == "reply:x"
    assert request.payload["text"] == "answer"
    assert request.url.startswith("https://")
    rendered = str(request.url) + str(request.payload)
    assert activity.reference.conversation_id in rendered
    assert "root-7" in rendered


def test_adapter_rejects_plain_http_service_urls() -> None:
    payload = teams_message("t9", "hi", kind="personal")
    payload["serviceUrl"] = "http://insecure.example.com"
    with pytest.raises(AdapterError):
        TeamsStyleAdapter(RecordingTransport(), bot_id=BOT_ID).parse(payload)
    with pytest.raises(AdapterError):
        WebhookAdapter(RecordingTransport(), bot_id=BOT_ID, api_base_url="http://x.example.com")
