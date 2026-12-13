from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from persistent_team_agent.adapters.base import RecordingTransport
from persistent_team_agent.bootstrap import Container
from persistent_team_agent.security.redaction import RedactingFilter, redact, redact_value
from persistent_team_agent.worker.runner import Worker

from .conftest import teams_message

# Credential-shaped fixtures are assembled at runtime so no literal key lives in the repo.
API_KEY = "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0"
CLOUD_KEY = "AK" + "IA" + "Q" * 16
REPO_TOKEN = "gh" + "p_" + "x" * 36
CHAT_TOKEN = "xo" + "xb-" + "1234-abcd-efgh"
JWT_LIKE = "ey" + "JhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl"
PEM = "-" * 5 + "BEGIN PRIVATE KEY" + "-" * 5 + "\nMIIEv\n" + "-" * 5 + "END PRIVATE KEY" + "-" * 5


@pytest.mark.parametrize("secret", [API_KEY, CLOUD_KEY, REPO_TOKEN, CHAT_TOKEN, JWT_LIKE, PEM])
def test_known_credential_shapes_are_redacted(secret: str) -> None:
    result = redact(f"before {secret} after")
    assert secret not in result
    assert result.startswith("before ") and result.endswith(" after")


def test_key_value_pairs_bearer_and_url_credentials() -> None:
    text = (
        "password=hunter22 api_key: 'abc123' Authorization: Bearer abcdefghijkl "
        "postgresql://app:s3cr3tvalue@db.example.com/app"
    )
    result = redact(text)
    for leaked in ("hunter22", "abc123", "abcdefghijkl", "s3cr3tvalue"):
        assert leaked not in result
    assert "db.example.com/app" in result


def test_redact_value_blanks_sensitive_keys_recursively() -> None:
    value = {"headers": {"Authorization": "anything"}, "items": [f"key {API_KEY}"], "n": 3}
    assert redact_value(value) == {
        "headers": {"Authorization": "[REDACTED]"},
        "items": ["key [REDACTED_API_KEY]"],
        "n": 3,
    }


def test_logging_filter_redacts_arguments(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("test.redaction")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO, logger="test.redaction"):
        logger.info("calling provider with %s", API_KEY)
    assert API_KEY not in caplog.text
    assert "[REDACTED_API_KEY]" in caplog.text


def test_secrets_never_reach_storage_audit_or_outbound(
    client: TestClient,
    container: Container,
    auth: dict[str, str],
    transport: RecordingTransport,
) -> None:
    text = f"remember that the staging key is {API_KEY}"
    client.post("/api/teams/messages", json=teams_message("r1", text, mention=True), headers=auth)
    Worker(container).drain()
    stored = container.repo.recent_messages("teams|tenant-alpha|19:general", 10)
    memories = container.repo.shared_memories("tenant-alpha", "teams|tenant-alpha|19:general")
    audit = container.repo.list_audit("tenant-alpha")
    haystack = " ".join(
        [m.text for m in stored]
        + [m.content for m in memories]
        + [str(a.detail) for a in audit]
        + [str(r.payload) for r in transport.sent]
    )
    assert API_KEY not in haystack
    assert "[REDACTED_API_KEY]" in memories[0].content
