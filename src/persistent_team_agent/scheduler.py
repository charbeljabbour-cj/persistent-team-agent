"""Durable, restart-safe follow-up scheduler.

Schedules live in the database. ``tick`` claims due rows with a time-bounded lease, delivers via
the idempotent outbox using ``schedule:<id>`` as the key, then marks them delivered. If a worker
dies mid-flight the lease expires, another tick reclaims the row, and the ledger guarantees the
channel still sees exactly one message.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from persistent_team_agent.audit import AuditLog
from persistent_team_agent.clock import Clock
from persistent_team_agent.delivery import OutboundDelivery
from persistent_team_agent.domain.models import ActorKind, ScheduledFollowUp
from persistent_team_agent.memory.service import AuthorizationError, Principal
from persistent_team_agent.security.redaction import redact
from persistent_team_agent.storage.protocol import Repository

logger = logging.getLogger("persistent_team_agent.scheduler")


class DurableScheduler:
    def __init__(
        self,
        repo: Repository,
        delivery: OutboundDelivery,
        audit: AuditLog,
        clock: Clock,
        *,
        lease_seconds: float = 120,
        batch_size: int = 20,
    ) -> None:
        self._repo = repo
        self._delivery = delivery
        self._audit = audit
        self._clock = clock
        self._lease = timedelta(seconds=lease_seconds)
        self._batch_size = batch_size

    def schedule(
        self, principal: Principal, message: str, due_at: datetime, *, source_key: str
    ) -> ScheduledFollowUp:
        """Create a follow-up. The destination is always the principal's own conversation."""
        if principal.actor.kind not in (ActorKind.USER, ActorKind.SERVICE):
            raise AuthorizationError("only users or the service actor may schedule follow-ups")
        if due_at <= self._clock.now():
            raise ValueError("follow-up must be scheduled in the future")
        follow_up = self._repo.create_schedule(
            reference=principal.reference.model_copy(update={"thread_id": None}),
            message=redact(message.strip()),
            due_at=due_at,
            created_by=principal.actor.id,
            source_key=source_key,
        )
        self._audit.record(
            event="schedule.created",
            tenant_id=principal.tenant_id,
            actor=principal.actor,
            conversation_key=principal.reference.conversation_key,
            detail={"schedule_id": follow_up.id, "due_at": follow_up.due_at.isoformat()},
        )
        return follow_up

    def cancel(self, principal: Principal, schedule_id: str) -> bool:
        follow_up = self._repo.get_schedule(schedule_id)
        if follow_up is None:
            return False
        if follow_up.reference.conversation_key != principal.reference.conversation_key:
            raise AuthorizationError("follow-ups can only be cancelled from their conversation")
        cancelled = self._repo.cancel_schedule(schedule_id)
        if cancelled:
            self._audit.record(
                event="schedule.cancelled",
                tenant_id=principal.tenant_id,
                actor=principal.actor,
                conversation_key=principal.reference.conversation_key,
                detail={"schedule_id": schedule_id},
            )
        return cancelled

    def tick(self) -> list[str]:
        """Deliver due follow-ups. Returns ids of follow-ups completed in this tick."""
        now = self._clock.now()
        claimed = self._repo.claim_due_schedules(now, now + self._lease, self._batch_size)
        completed: list[str] = []
        for follow_up in claimed:
            try:
                self._delivery.deliver(
                    follow_up.reference,
                    f"Reminder: {follow_up.message}",
                    idempotency_key=f"schedule:{follow_up.id}",
                )
            except Exception:
                # Leave the lease in place; it expires and the follow-up is retried.
                logger.exception("follow-up %s delivery failed; will retry", follow_up.id)
                continue
            self._repo.mark_schedule_delivered(follow_up.id, self._clock.now())
            completed.append(follow_up.id)
        return completed
