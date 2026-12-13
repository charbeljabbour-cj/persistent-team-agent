from __future__ import annotations

import jwt
import pytest
from fastapi.testclient import TestClient

from persistent_team_agent.security.auth import AuthenticationError, BearerTokenValidator
from persistent_team_agent.security.mock_issuer import MockIssuer

from .conftest import TEAMS_URL, TENANT, teams_message


def _validator(issuer: MockIssuer) -> BearerTokenValidator:
    return BearerTokenValidator(
        issuer.key_source(), issuer=issuer.issuer, audience=issuer.audience, leeway_seconds=0
    )


def test_valid_token_yields_claims(issuer: MockIssuer) -> None:
    claims = _validator(issuer).validate_header(
        f"Bearer {issuer.mint(tenant_id=TENANT, service_url=TEAMS_URL)}"
    )
    assert claims.tenant_id == TENANT
    assert claims.service_url == TEAMS_URL


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"expires_in": -120}, "expired"),
        ({"audience": "someone-else"}, "audience"),
        ({"issuer": "https://issuer.example.org/other"}, "issuer"),
        ({"kid": "rotated-away"}, "unknown signing key"),
    ],
)
def test_invalid_tokens_are_rejected(
    issuer: MockIssuer, kwargs: dict[str, object], message: str
) -> None:
    token = issuer.mint(**kwargs)  # type: ignore[arg-type]
    with pytest.raises(AuthenticationError, match=message):
        _validator(issuer).validate(token)


def test_symmetric_and_unsigned_tokens_are_rejected(issuer: MockIssuer) -> None:
    claims = {"iss": issuer.issuer, "aud": issuer.audience, "sub": "x", "iat": 1, "exp": 2**31}
    hmac_token = jwt.encode(claims, "shared-value-for-test-padded-to-32-bytes", algorithm="HS256")
    unsigned = jwt.encode(claims, None, algorithm="none")
    for token in (hmac_token, unsigned):
        with pytest.raises(AuthenticationError, match="algorithm"):
            _validator(issuer).validate(token)


def test_token_from_a_different_key_is_rejected(issuer: MockIssuer) -> None:
    impostor = MockIssuer(issuer=issuer.issuer, audience=issuer.audience, kid=issuer.kid)
    with pytest.raises(AuthenticationError):
        _validator(issuer).validate(impostor.mint())


@pytest.mark.parametrize("header", [None, "", "Basic abc", "Bearer "])
def test_missing_or_malformed_header(issuer: MockIssuer, header: str | None) -> None:
    with pytest.raises(AuthenticationError):
        _validator(issuer).validate_header(header)


def test_api_enforces_tenant_and_service_url_claims(client: TestClient, issuer: MockIssuer) -> None:
    payload = teams_message("t1", "hello", kind="personal")
    wrong_tenant = {"Authorization": f"Bearer {issuer.mint(tenant_id='tenant-bravo')}"}
    assert client.post("/api/teams/messages", json=payload, headers=wrong_tenant).status_code == 403
    wrong_url = {
        "Authorization": f"Bearer {issuer.mint(service_url='https://elsewhere.example.com')}"
    }
    assert client.post("/api/teams/messages", json=payload, headers=wrong_url).status_code == 403
    missing = client.post("/api/teams/messages", json=payload)
    assert missing.status_code == 401
