"""Background goals: long-running work that must not block interactive replies."""

from __future__ import annotations

from persistent_team_agent.audit import AuditLog
from persistent_team_agent.domain.models import Goal, GoalStatus, WorkItem, WorkKind
from persistent_team_agent.memory.service import Principal
from persistent_team_agent.queue.protocol import BACKGROUND_QUEUE, WorkQueue
from persistent_team_agent.security.redaction import redact
from persistent_team_agent.storage.protocol import Repository


class GoalService:
    def __init__(self, repo: Repository, queue: WorkQueue, audit: AuditLog) -> None:
        self._repo = repo
        self._queue = queue
        self._audit = audit

    def start(self, principal: Principal, description: str, *, source_key: str) -> Goal:
        goal = self._repo.create_goal(
            reference=principal.reference,
            description=redact(description.strip()),
            requested_by=principal.actor,
            source_key=source_key,
        )
        if goal.status is GoalStatus.QUEUED:
            # Safe to enqueue more than once: the background worker skips finished goals and the
            # delivery ledger prevents a second result message.
            item = WorkItem(
                kind=WorkKind.GOAL,
                source_key=f"goal:{goal.id}",
                reference=goal.reference,
                actor=principal.actor,
                text=goal.description,
                goal_id=goal.id,
            )
            self._queue.send(BACKGROUND_QUEUE, item.model_dump_json())
            self._audit.record(
                event="goal.queued",
                tenant_id=principal.tenant_id,
                actor=principal.actor,
                conversation_key=principal.reference.conversation_key,
                detail={"goal_id": goal.id},
            )
        return goal

    def cancel(self, goal_id: str) -> bool:
        return self._repo.cancel_goal(goal_id)
