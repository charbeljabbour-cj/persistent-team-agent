"""Idempotent outbound delivery backed by a durable delivery ledger.

Each outbound message has a deterministic idempotency key (``reply:<activity>``,
``goal:<id>``, ``schedule:<id>``). Once the ledger records a key as sent, every later attempt is
a no-op, so queue redelivery and scheduler restarts cannot post twice. If a process dies between
the platform call and the ledger update the next attempt retries with the same key, which the
transport forwards as an ``Idempotency-Key`` header for platforms that honour it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from persistent_team_agent.adapters.base import ChatAdapter
from persistent_team_agent.audit import AuditLog
from persistent_team_agent.domain.models import (
    SERVICE_ACTOR,
    ConversationReference,
    DeliveryStatus,
)
from persistent_team_agent.security.redaction import redact
from persistent_team_agent.storage.protocol import Repository


@dataclass(frozen=True)
class DeliveryResult:
    key: str
    sent: bool
    message_id: str | None = None


class OutboundDelivery:
    def __init__(
        self, repo: Repository, adapters: Mapping[str, ChatAdapter], audit: AuditLog
    ) -> None:
        self._repo = repo
        self._adapters = adapters
        self._audit = audit

    def deliver(
        self, reference: ConversationReference, text: str, *, idempotency_key: str
    ) -> DeliveryResult:
        status = self._repo.begin_delivery(idempotency_key, reference.conversation_key)
        if status is DeliveryStatus.SENT:
            return DeliveryResult(key=idempotency_key, sent=False)
        adapter = self._adapters.get(reference.platform)
        if adapter is None:
            raise LookupError(f"no adapter registered for platform {reference.platform!r}")
        message_id = adapter.send(reference, redact(text), idempotency_key=idempotency_key)
        self._repo.complete_delivery(idempotency_key, message_id)
        self._audit.record(
            event="message.delivered",
            tenant_id=reference.tenant_id,
            actor=SERVICE_ACTOR,
            conversation_key=reference.conversation_key,
            detail={"key": idempotency_key, "message_id": message_id, "retry": status.value},
        )
        return DeliveryResult(key=idempotency_key, sent=True, message_id=message_id)
