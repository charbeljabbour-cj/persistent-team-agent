"""Local token issuer for tests, the offline demo and development. Never use in production."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from persistent_team_agent.security.auth import JwksKeySource


class MockIssuer:
    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        kid: str = "dev-key-1",
        private_key: rsa.RSAPrivateKey | None = None,
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self.kid = kid
        self._private_key = private_key or rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        )

    def jwks(self) -> dict[str, Any]:
        jwk: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(self._private_key.public_key()))
        jwk.update({"kid": self.kid, "alg": "RS256", "use": "sig"})
        return {"keys": [jwk]}

    def key_source(self) -> JwksKeySource:
        return JwksKeySource(self.jwks())

    def mint(
        self,
        *,
        subject: str = "channel-gateway",
        tenant_id: str | None = None,
        service_url: str | None = None,
        expires_in: int = 300,
        audience: str | None = None,
        issuer: str | None = None,
        kid: str | None = None,
    ) -> str:
        now = int(time.time())
        claims: dict[str, Any] = {
            "iss": issuer or self.issuer,
            "aud": audience or self.audience,
            "sub": subject,
            "iat": now,
            "nbf": now - 5,
            "exp": now + expires_in,
        }
        if tenant_id is not None:
            claims["tid"] = tenant_id
        if service_url is not None:
            claims["serviceurl"] = service_url
        return jwt.encode(
            claims, self._private_key, algorithm="RS256", headers={"kid": kid or self.kid}
        )

    def write(self, directory: str | Path) -> tuple[Path, Path]:
        """Persist the private key and public JWKS for local development servers."""
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        key_path = target / "issuer-key.pem"
        jwks_path = target / "jwks.json"
        key_path.write_bytes(
            self._private_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.PKCS8,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
        jwks_path.write_text(json.dumps(self.jwks(), indent=2), encoding="utf-8")
        return key_path, jwks_path

    @classmethod
    def load(cls, key_path: str | Path, *, issuer: str, audience: str) -> MockIssuer:
        loaded = serialization.load_pem_private_key(Path(key_path).read_bytes(), password=None)
        if not isinstance(loaded, rsa.RSAPrivateKey):
            raise ValueError("development issuer key must be an RSA private key")
        return cls(issuer=issuer, audience=audience, private_key=loaded)
