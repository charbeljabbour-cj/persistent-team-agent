"""Inbound bearer JWT validation against a configured issuer, audience and key set."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import jwt

ALLOWED_ALGORITHMS = ("RS256",)


class AuthenticationError(Exception):
    """Raised when an inbound request cannot be authenticated. Messages never echo tokens."""


class KeySource(Protocol):
    def key_for(self, kid: str) -> Any: ...


class JwksKeySource:
    """Static JSON Web Key Set. Production deployments refresh this from the issuer metadata."""

    def __init__(self, jwks: Mapping[str, Any]) -> None:
        keys: dict[str, Any] = {}
        for entry in jwks.get("keys", []):
            kid = entry.get("kid")
            if not kid:
                continue
            keys[str(kid)] = jwt.PyJWK(dict(entry)).key
        if not keys:
            raise ValueError("JWKS contains no usable keys")
        self._keys = keys

    @classmethod
    def from_file(cls, path: str | Path) -> JwksKeySource:
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def key_for(self, kid: str) -> Any:
        try:
            return self._keys[kid]
        except KeyError as exc:
            raise AuthenticationError("unknown signing key") from exc


@dataclass(frozen=True)
class TokenClaims:
    subject: str
    issuer: str
    tenant_id: str | None
    service_url: str | None
    raw: Mapping[str, Any] = field(repr=False)


class BearerTokenValidator:
    def __init__(
        self,
        keys: KeySource,
        *,
        issuer: str,
        audience: str,
        leeway_seconds: int = 60,
    ) -> None:
        self._keys = keys
        self._issuer = issuer
        self._audience = audience
        self._leeway = leeway_seconds

    def validate_header(self, header: str | None) -> TokenClaims:
        if not header:
            raise AuthenticationError("missing Authorization header")
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise AuthenticationError("Authorization header must use the Bearer scheme")
        return self.validate(token.strip())

    def validate(self, token: str) -> TokenClaims:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthenticationError("malformed token") from exc
        if header.get("alg") not in ALLOWED_ALGORITHMS:
            raise AuthenticationError("token algorithm is not allowed")
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise AuthenticationError("token has no key id")
        key = self._keys.key_for(kid)
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                key=key,
                algorithms=list(ALLOWED_ALGORITHMS),
                audience=self._audience,
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthenticationError("token expired") from exc
        except jwt.InvalidAudienceError as exc:
            raise AuthenticationError("token audience mismatch") from exc
        except jwt.InvalidIssuerError as exc:
            raise AuthenticationError("token issuer mismatch") from exc
        except jwt.PyJWTError as exc:
            raise AuthenticationError("token validation failed") from exc
        tenant = claims.get("tid")
        service_url = claims.get("serviceurl")
        return TokenClaims(
            subject=str(claims["sub"]),
            issuer=str(claims["iss"]),
            tenant_id=str(tenant) if tenant is not None else None,
            service_url=str(service_url) if service_url is not None else None,
            raw=claims,
        )
