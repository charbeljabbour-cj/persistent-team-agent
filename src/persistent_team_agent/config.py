"""Runtime settings read from ``PTA_*`` environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass


def _flag(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./team-agent.db"
    jwt_issuer: str = "https://issuer.example.com/team-agent-dev"
    jwt_audience: str = "persistent-team-agent"
    jwks_path: str | None = None
    jwks_json: str | None = None
    bot_id: str = "team-agent-bot"
    webhook_api_base_url: str = "https://chat.example.com/api"
    model_provider: str = "fake"
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    outbound_mode: str = "log"
    outbound_token: str | None = None
    reply_without_mention: bool = False
    queue_visibility_seconds: float = 60
    queue_max_attempts: int = 5
    scheduler_lease_seconds: float = 120
    poll_interval_seconds: float = 1.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        source = os.environ if env is None else env
        defaults = cls()

        def get(name: str, default: str) -> str:
            return source.get(f"PTA_{name}", default)

        return cls(
            database_url=get("DATABASE_URL", defaults.database_url),
            jwt_issuer=get("JWT_ISSUER", defaults.jwt_issuer),
            jwt_audience=get("JWT_AUDIENCE", defaults.jwt_audience),
            jwks_path=source.get("PTA_JWKS_PATH") or None,
            jwks_json=source.get("PTA_JWKS_JSON") or None,
            bot_id=get("BOT_ID", defaults.bot_id),
            webhook_api_base_url=get("WEBHOOK_API_BASE_URL", defaults.webhook_api_base_url),
            model_provider=get("MODEL_PROVIDER", defaults.model_provider),
            llm_base_url=source.get("PTA_LLM_BASE_URL") or None,
            llm_api_key=source.get("PTA_LLM_API_KEY") or None,
            llm_model=source.get("PTA_LLM_MODEL") or None,
            outbound_mode=get("OUTBOUND_MODE", defaults.outbound_mode),
            outbound_token=source.get("PTA_OUTBOUND_TOKEN") or None,
            reply_without_mention=_flag(source.get("PTA_REPLY_WITHOUT_MENTION")),
            queue_visibility_seconds=float(get("QUEUE_VISIBILITY_SECONDS", "60")),
            queue_max_attempts=int(get("QUEUE_MAX_ATTEMPTS", "5")),
            scheduler_lease_seconds=float(get("SCHEDULER_LEASE_SECONDS", "120")),
            poll_interval_seconds=float(get("POLL_INTERVAL_SECONDS", "1.0")),
        )
