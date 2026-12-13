"""Persistence contract. SQL-backed today; any store that honours these semantics can replace it."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from persistent_team_agent.domain.models import (
    Actor,
    AuditEvent,
    ConversationReference,
    DeliveryStatus,
    Goal,
    GoalStatus,
    InboundActivity,
    MemoryRecord,
    MemoryVisibility,
    ScheduledFollowUp,
    StoredMessage,
)


class Repository(Protocol):
    # Activity dedup: returns True exactly once per (platform, tenant, activity).
    def record_activity_once(self, platform: str, tenant_id: str, activity_id: str) -> bool: ...
    def release_activity(self, platform: str, tenant_id: str, activity_id: str) -> None: ...

    def save_reference(self, reference: ConversationReference) -> None: ...
    def get_reference(self, conversation_key: str) -> ConversationReference | None: ...

    def append_message(self, activity: InboundActivity, text: str) -> None: ...
    def recent_messages(self, conversation_key: str, limit: int) -> list[StoredMessage]: ...

    def insert_memory(
        self,
        *,
        tenant_id: str,
        visibility: MemoryVisibility,
        conversation_key: str | None,
        owner_actor_id: str | None,
        content: str,
        created_by: str,
        source_key: str,
    ) -> MemoryRecord: ...
    def shared_memories(self, tenant_id: str, conversation_key: str) -> list[MemoryRecord]: ...
    def private_memories(self, tenant_id: str, owner_actor_id: str) -> list[MemoryRecord]: ...

    def create_schedule(
        self,
        *,
        reference: ConversationReference,
        message: str,
        due_at: datetime,
        created_by: str,
        source_key: str,
    ) -> ScheduledFollowUp: ...
    def get_schedule(self, schedule_id: str) -> ScheduledFollowUp | None: ...
    def claim_due_schedules(
        self, now: datetime, lease_until: datetime, limit: int
    ) -> list[ScheduledFollowUp]: ...
    def mark_schedule_delivered(self, schedule_id: str, now: datetime) -> None: ...
    def cancel_schedule(self, schedule_id: str) -> bool: ...

    def create_goal(
        self,
        *,
        reference: ConversationReference,
        description: str,
        requested_by: Actor,
        source_key: str,
    ) -> Goal: ...
    def get_goal(self, goal_id: str) -> Goal | None: ...
    def set_goal_status(
        self, goal_id: str, status: GoalStatus, result: str | None = None
    ) -> None: ...
    def cancel_goal(self, goal_id: str) -> bool: ...

    def begin_delivery(self, key: str, conversation_key: str) -> DeliveryStatus: ...
    def complete_delivery(self, key: str, message_id: str) -> None: ...
    def delivery_status(self, key: str) -> DeliveryStatus: ...

    def append_audit(self, event: AuditEvent) -> None: ...
    def list_audit(self, tenant_id: str) -> list[AuditEvent]: ...
