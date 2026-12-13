from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from persistent_team_agent.adapters.base import RecordingTransport
from persistent_team_agent.api.app import create_app
from persistent_team_agent.bootstrap import Container, build_container
from persistent_team_agent.clock import ManualClock
from persistent_team_agent.config import Settings
from persistent_team_agent.security.mock_issuer import MockIssuer

BOT_ID = Settings().bot_id
TENANT = "tenant-alpha"
OTHER_TENANT = "tenant-bravo"
TEAMS_URL = "https://teams-gateway.example.com"
WEBHOOK_URL = Settings().webhook_api_base_url

ContainerFactory = Callable[..., Container]


def teams_message(
    activity_id: str,
    text: str,
    *,
    conversation_id: str = "19:general",
    kind: str = "channel",
    tenant: str = TENANT,
    sender: str = "u-avery",
    mention: bool = False,
    role: str | None = None,
) -> dict[str, Any]:
    sender_obj: dict[str, Any] = {"id": sender, "name": sender.removeprefix("u-").title()}
    if role:
        sender_obj["role"] = role
    payload: dict[str, Any] = {
        "type": "message",
        "id": activity_id,
        "serviceUrl": TEAMS_URL,
        "conversation": {"id": conversation_id, "conversationType": kind, "tenantId": tenant},
        "from": sender_obj,
        "recipient": {"id": BOT_ID},
        "text": f"<at>Team Agent</at> {text}" if mention else text,
    }
    if mention:
        payload["entities"] = [{"type": "mention", "mentioned": {"id": BOT_ID}}]
    return payload


def webhook_event(
    ts: str,
    text: str,
    *,
    channel: str = "C-general",
    channel_type: str = "channel",
    team: str = TENANT,
    user: str | None = "u-avery",
    event_type: str = "message",
    bot_author: str | None = None,
    thread_ts: str | None = None,
    mention: bool = False,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "type": event_type,
        "channel": channel,
        "channel_type": channel_type,
        "ts": ts,
        "text": f"<@{BOT_ID}> {text}" if mention else text,
    }
    if user:
        event["user"] = user
    if bot_author:
        event["bot_id"] = bot_author
    if thread_ts:
        event["thread_ts"] = thread_ts
    return {"type": "event_callback", "team_id": team, "event_id": f"Ev-{ts}", "event": event}


@pytest.fixture(scope="session")
def issuer() -> MockIssuer:
    settings = Settings()
    return MockIssuer(issuer=settings.jwt_issuer, audience=settings.jwt_audience)


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock(datetime(2026, 12, 14, 8, 0, tzinfo=UTC))  # Monday


@pytest.fixture
def transport() -> RecordingTransport:
    return RecordingTransport()


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "agent.db"


@pytest.fixture
def make_container(
    db_path: Path, issuer: MockIssuer, clock: ManualClock, transport: RecordingTransport
) -> Iterator[ContainerFactory]:
    created: list[Container] = []

    def factory(**overrides: Any) -> Container:
        settings = Settings(database_url=f"sqlite:///{db_path}", **overrides)
        container = build_container(
            settings, key_source=issuer.key_source(), transport=transport, clock=clock
        )
        created.append(container)
        return container

    yield factory
    for container in created:
        container.close()


@pytest.fixture
def container(make_container: ContainerFactory) -> Container:
    return make_container()


@pytest.fixture
def client(container: Container) -> TestClient:
    return TestClient(create_app(container))


@pytest.fixture
def auth(issuer: MockIssuer) -> dict[str, str]:
    return {"Authorization": f"Bearer {issuer.mint()}"}
