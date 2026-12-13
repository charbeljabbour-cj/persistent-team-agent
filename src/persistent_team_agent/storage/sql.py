"""SQL implementation of :class:`Repository` for SQLite and PostgreSQL."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from persistent_team_agent.clock import Clock, from_iso, to_iso
from persistent_team_agent.domain.models import (
    Actor,
    ActorKind,
    AuditEvent,
    ConversationReference,
    DeliveryStatus,
    Goal,
    GoalStatus,
    InboundActivity,
    MemoryRecord,
    MemoryVisibility,
    ScheduledFollowUp,
    ScheduleStatus,
    StoredMessage,
)
from persistent_team_agent.storage.database import Database
from persistent_team_agent.storage.schema import migrate

_MEMORY_COLUMNS = (
    "id, tenant_id, visibility, conversation_key, owner_actor_id, content, created_by, created_at"
)
_SCHEDULE_COLUMNS = "id, tenant_id, reference_json, message, due_at, status, attempts, created_by"
_GOAL_COLUMNS = "id, tenant_id, reference_json, description, requested_by_json, status, result"


def _new_id() -> str:
    return uuid.uuid4().hex


def _memory(row: tuple[Any, ...]) -> MemoryRecord:
    return MemoryRecord(
        id=row[0],
        tenant_id=row[1],
        visibility=MemoryVisibility(row[2]),
        conversation_key=row[3],
        owner_actor_id=row[4],
        content=row[5],
        created_by=row[6],
        created_at=from_iso(row[7]),
    )


def _schedule(row: tuple[Any, ...]) -> ScheduledFollowUp:
    return ScheduledFollowUp(
        id=row[0],
        tenant_id=row[1],
        reference=ConversationReference.from_json(row[2]),
        message=row[3],
        due_at=from_iso(row[4]),
        status=ScheduleStatus(row[5]),
        attempts=int(row[6]),
        created_by=row[7],
    )


def _goal(row: tuple[Any, ...]) -> Goal:
    return Goal(
        id=row[0],
        tenant_id=row[1],
        reference=ConversationReference.from_json(row[2]),
        description=row[3],
        requested_by=Actor.model_validate_json(row[4]),
        status=GoalStatus(row[5]),
        result=row[6],
    )


class SqlRepository:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock
        migrate(db)

    def _now(self) -> str:
        return to_iso(self._clock.now())

    # Activity dedup ---------------------------------------------------------------------------
    def record_activity_once(self, platform: str, tenant_id: str, activity_id: str) -> bool:
        inserted = self._db.execute(
            "INSERT INTO processed_activities (platform, tenant_id, activity_id, received_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (platform, tenant_id, activity_id, self._now()),
        )
        return inserted == 1

    def release_activity(self, platform: str, tenant_id: str, activity_id: str) -> None:
        self._db.execute(
            "DELETE FROM processed_activities WHERE platform = ? AND tenant_id = ? "
            "AND activity_id = ?",
            (platform, tenant_id, activity_id),
        )

    # Conversation references ------------------------------------------------------------------
    def save_reference(self, reference: ConversationReference) -> None:
        root = reference.model_copy(update={"thread_id": None})
        self._db.execute(
            "INSERT INTO conversation_references "
            "(conversation_key, tenant_id, reference_json, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (conversation_key) DO UPDATE SET "
            "reference_json = excluded.reference_json, updated_at = excluded.updated_at",
            (root.conversation_key, root.tenant_id, root.to_json(), self._now()),
        )

    def get_reference(self, conversation_key: str) -> ConversationReference | None:
        row = self._db.query_one(
            "SELECT reference_json FROM conversation_references WHERE conversation_key = ?",
            (conversation_key,),
        )
        return ConversationReference.from_json(row[0]) if row else None

    # Passive message log ----------------------------------------------------------------------
    def append_message(self, activity: InboundActivity, text: str) -> None:
        self._db.execute(
            "INSERT INTO messages (id, conversation_key, tenant_id, activity_id, actor_id, "
            "actor_name, text, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT DO NOTHING",
            (
                _new_id(),
                activity.reference.conversation_key,
                activity.tenant_id,
                activity.activity_id,
                activity.actor.id,
                activity.actor.display_name,
                text,
                self._now(),
            ),
        )

    def recent_messages(self, conversation_key: str, limit: int) -> list[StoredMessage]:
        rows = self._db.query(
            "SELECT activity_id, conversation_key, actor_id, actor_name, text, created_at "
            "FROM messages WHERE conversation_key = ? ORDER BY created_at DESC, id LIMIT ?",
            (conversation_key, limit),
        )
        messages = [
            StoredMessage(
                activity_id=r[0],
                conversation_key=r[1],
                actor_id=r[2],
                actor_name=r[3],
                text=r[4],
                created_at=from_iso(r[5]),
            )
            for r in rows
        ]
        return list(reversed(messages))

    # Memory -----------------------------------------------------------------------------------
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
    ) -> MemoryRecord:
        with self._db.transaction():
            self._db.execute(
                "INSERT INTO memories (id, tenant_id, visibility, conversation_key, "
                "owner_actor_id, content, created_by, created_at, source_key) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (
                    _new_id(),
                    tenant_id,
                    visibility.value,
                    conversation_key,
                    owner_actor_id,
                    content,
                    created_by,
                    self._now(),
                    source_key,
                ),
            )
            row = self._db.query_one(
                f"SELECT {_MEMORY_COLUMNS} FROM memories WHERE source_key = ?", (source_key,)
            )
        assert row is not None
        return _memory(row)

    def shared_memories(self, tenant_id: str, conversation_key: str) -> list[MemoryRecord]:
        rows = self._db.query(
            f"SELECT {_MEMORY_COLUMNS} FROM memories WHERE tenant_id = ? AND visibility = ? "
            "AND conversation_key = ? ORDER BY created_at, id",
            (tenant_id, MemoryVisibility.SHARED.value, conversation_key),
        )
        return [_memory(r) for r in rows]

    def private_memories(self, tenant_id: str, owner_actor_id: str) -> list[MemoryRecord]:
        rows = self._db.query(
            f"SELECT {_MEMORY_COLUMNS} FROM memories WHERE tenant_id = ? AND visibility = ? "
            "AND owner_actor_id = ? ORDER BY created_at, id",
            (tenant_id, MemoryVisibility.PRIVATE.value, owner_actor_id),
        )
        return [_memory(r) for r in rows]

    # Schedules --------------------------------------------------------------------------------
    def create_schedule(
        self,
        *,
        reference: ConversationReference,
        message: str,
        due_at: datetime,
        created_by: str,
        source_key: str,
    ) -> ScheduledFollowUp:
        with self._db.transaction():
            self._db.execute(
                "INSERT INTO schedules (id, tenant_id, conversation_key, reference_json, message, "
                "due_at, status, attempts, created_by, source_key, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?) ON CONFLICT DO NOTHING",
                (
                    _new_id(),
                    reference.tenant_id,
                    reference.conversation_key,
                    reference.to_json(),
                    message,
                    to_iso(due_at),
                    ScheduleStatus.PENDING.value,
                    created_by,
                    source_key,
                    self._now(),
                ),
            )
            row = self._db.query_one(
                f"SELECT {_SCHEDULE_COLUMNS} FROM schedules WHERE source_key = ?", (source_key,)
            )
        assert row is not None
        return _schedule(row)

    def get_schedule(self, schedule_id: str) -> ScheduledFollowUp | None:
        row = self._db.query_one(
            f"SELECT {_SCHEDULE_COLUMNS} FROM schedules WHERE id = ?", (schedule_id,)
        )
        return _schedule(row) if row else None

    def claim_due_schedules(
        self, now: datetime, lease_until: datetime, limit: int
    ) -> list[ScheduledFollowUp]:
        now_iso = to_iso(now)
        claimable = "(status = 'pending' OR (status = 'claimed' AND lease_until < ?))"
        candidates = self._db.query(
            f"SELECT id FROM schedules WHERE due_at <= ? AND {claimable} "
            "ORDER BY due_at, id LIMIT ?",
            (now_iso, now_iso, limit),
        )
        claimed: list[ScheduledFollowUp] = []
        for (schedule_id,) in candidates:
            won = self._db.execute(
                "UPDATE schedules SET status = 'claimed', lease_until = ?, "
                f"attempts = attempts + 1 WHERE id = ? AND {claimable}",
                (to_iso(lease_until), schedule_id, now_iso),
            )
            if won == 1:
                schedule = self.get_schedule(schedule_id)
                if schedule is not None:
                    claimed.append(schedule)
        return claimed

    def mark_schedule_delivered(self, schedule_id: str, now: datetime) -> None:
        self._db.execute(
            "UPDATE schedules SET status = 'delivered', delivered_at = ?, lease_until = NULL "
            "WHERE id = ? AND status = 'claimed'",
            (to_iso(now), schedule_id),
        )

    def cancel_schedule(self, schedule_id: str) -> bool:
        changed = self._db.execute(
            "UPDATE schedules SET status = 'cancelled', lease_until = NULL "
            "WHERE id = ? AND status IN ('pending', 'claimed')",
            (schedule_id,),
        )
        return changed == 1

    # Goals ------------------------------------------------------------------------------------
    def create_goal(
        self,
        *,
        reference: ConversationReference,
        description: str,
        requested_by: Actor,
        source_key: str,
    ) -> Goal:
        now = self._now()
        with self._db.transaction():
            self._db.execute(
                "INSERT INTO goals (id, tenant_id, conversation_key, reference_json, description, "
                "requested_by_json, status, source_key, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (
                    _new_id(),
                    reference.tenant_id,
                    reference.conversation_key,
                    reference.to_json(),
                    description,
                    requested_by.model_dump_json(),
                    GoalStatus.QUEUED.value,
                    source_key,
                    now,
                    now,
                ),
            )
            row = self._db.query_one(
                f"SELECT {_GOAL_COLUMNS} FROM goals WHERE source_key = ?", (source_key,)
            )
        assert row is not None
        return _goal(row)

    def get_goal(self, goal_id: str) -> Goal | None:
        row = self._db.query_one(f"SELECT {_GOAL_COLUMNS} FROM goals WHERE id = ?", (goal_id,))
        return _goal(row) if row else None

    def set_goal_status(self, goal_id: str, status: GoalStatus, result: str | None = None) -> None:
        self._db.execute(
            "UPDATE goals SET status = ?, result = COALESCE(?, result), updated_at = ? "
            "WHERE id = ? AND status <> 'cancelled'",
            (status.value, result, self._now(), goal_id),
        )

    def cancel_goal(self, goal_id: str) -> bool:
        changed = self._db.execute(
            "UPDATE goals SET status = 'cancelled', updated_at = ? "
            "WHERE id = ? AND status IN ('queued', 'running')",
            (self._now(), goal_id),
        )
        return changed == 1

    # Outbound delivery ledger -----------------------------------------------------------------
    def begin_delivery(self, key: str, conversation_key: str) -> DeliveryStatus:
        with self._db.transaction():
            inserted = self._db.execute(
                "INSERT INTO deliveries (idempotency_key, conversation_key, status, attempts, "
                "created_at) VALUES (?, ?, 'pending', 1, ?) ON CONFLICT DO NOTHING",
                (key, conversation_key, self._now()),
            )
            if inserted == 1:
                return DeliveryStatus.NEW
            status = self.delivery_status(key)
            if status is DeliveryStatus.PENDING:
                self._db.execute(
                    "UPDATE deliveries SET attempts = attempts + 1 WHERE idempotency_key = ?",
                    (key,),
                )
            return status

    def complete_delivery(self, key: str, message_id: str) -> None:
        self._db.execute(
            "UPDATE deliveries SET status = 'sent', message_id = ?, sent_at = ? "
            "WHERE idempotency_key = ?",
            (message_id, self._now(), key),
        )

    def delivery_status(self, key: str) -> DeliveryStatus:
        row = self._db.query_one("SELECT status FROM deliveries WHERE idempotency_key = ?", (key,))
        return DeliveryStatus(row[0]) if row else DeliveryStatus.NEW

    # Audit ------------------------------------------------------------------------------------
    def append_audit(self, event: AuditEvent) -> None:
        self._db.execute(
            "INSERT INTO audit_events (id, occurred_at, tenant_id, actor_id, actor_kind, "
            "conversation_key, event, detail_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.id,
                to_iso(event.occurred_at),
                event.tenant_id,
                event.actor_id,
                event.actor_kind.value,
                event.conversation_key,
                event.event,
                json.dumps(event.detail, sort_keys=True),
            ),
        )

    def list_audit(self, tenant_id: str) -> list[AuditEvent]:
        rows = self._db.query(
            "SELECT id, occurred_at, tenant_id, actor_id, actor_kind, conversation_key, event, "
            "detail_json FROM audit_events WHERE tenant_id = ? ORDER BY occurred_at, id",
            (tenant_id,),
        )
        return [
            AuditEvent(
                id=r[0],
                occurred_at=from_iso(r[1]),
                tenant_id=r[2],
                actor_id=r[3],
                actor_kind=ActorKind(r[4]),
                conversation_key=r[5],
                event=r[6],
                detail=json.loads(r[7]),
            )
            for r in rows
        ]
