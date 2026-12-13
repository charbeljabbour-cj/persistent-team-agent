"""Audit trail. Every detail payload is redacted before it reaches storage."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping

from persistent_team_agent.clock import Clock
from persistent_team_agent.domain.models import Actor, AuditEvent
from persistent_team_agent.security.redaction import redact, redact_mapping
from persistent_team_agent.storage.protocol import Repository

logger = logging.getLogger("persistent_team_agent.audit")


class AuditLog:
    def __init__(self, repo: Repository, clock: Clock) -> None:
        self._repo = repo
        self._clock = clock

    def record(
        self,
        *,
        event: str,
        tenant_id: str,
        actor: Actor,
        conversation_key: str,
        detail: Mapping[str, object] | None = None,
    ) -> AuditEvent:
        entry = AuditEvent(
            id=uuid.uuid4().hex,
            occurred_at=self._clock.now(),
            tenant_id=tenant_id,
            actor_id=actor.id,
            actor_kind=actor.kind,
            conversation_key=conversation_key,
            event=redact(event),
            detail=redact_mapping(dict(detail or {})),
        )
        self._repo.append_audit(entry)
        logger.info("audit %s actor=%s conversation=%s", entry.event, actor.id, conversation_key)
        return entry
