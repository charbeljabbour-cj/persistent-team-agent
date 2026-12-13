"""Platform-neutral domain model shared by the API, worker and agent."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ConversationKind(StrEnum):
    PERSONAL = "personal"
    GROUP = "group"
    CHANNEL = "channel"


class ActorKind(StrEnum):
    USER = "user"
    BOT = "bot"
    SERVICE = "service"


class Actor(BaseModel):
    """Who caused an action. Users act for themselves; the service acts for unattended work."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    display_name: str = ""
    kind: ActorKind = ActorKind.USER


SERVICE_ACTOR = Actor(
    id="service:persistent-team-agent",
    display_name="Team agent (unattended)",
    kind=ActorKind.SERVICE,
)


class ConversationReference(BaseModel):
    """Everything needed to route a later message back to the same conversation and thread."""

    model_config = ConfigDict(frozen=True)

    platform: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    conversation_id: str = Field(min_length=1)
    kind: ConversationKind
    service_url: str = Field(min_length=1)
    bot_id: str = Field(min_length=1)
    thread_id: str | None = None

    @property
    def conversation_key(self) -> str:
        return f"{self.platform}|{self.tenant_id}|{self.conversation_id}"

    @property
    def thread_key(self) -> str:
        return f"{self.conversation_key}|{self.thread_id or 'root'}"

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, text: str) -> ConversationReference:
        return cls.model_validate_json(text)


class InboundActivity(BaseModel):
    """A normalized inbound chat message produced by a platform adapter."""

    model_config = ConfigDict(frozen=True)

    activity_id: str = Field(min_length=1)
    reference: ConversationReference
    actor: Actor
    text: str
    mentions_bot: bool = False

    @property
    def platform(self) -> str:
        return self.reference.platform

    @property
    def tenant_id(self) -> str:
        return self.reference.tenant_id


class WorkKind(StrEnum):
    REPLY = "reply"
    GOAL = "goal"


class WorkItem(BaseModel):
    """Queue payload. Carries the actor so authorization can be re-evaluated in the worker."""

    model_config = ConfigDict(frozen=True)

    kind: WorkKind
    source_key: str = Field(min_length=1)
    reference: ConversationReference
    actor: Actor
    text: str
    goal_id: str | None = None


class MemoryVisibility(StrEnum):
    SHARED = "shared"
    PRIVATE = "private"


class MemoryRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    tenant_id: str
    visibility: MemoryVisibility
    conversation_key: str | None
    owner_actor_id: str | None
    content: str
    created_by: str
    created_at: datetime


class StoredMessage(BaseModel):
    model_config = ConfigDict(frozen=True)

    activity_id: str
    conversation_key: str
    actor_id: str
    actor_name: str
    text: str
    created_at: datetime


class ScheduleStatus(StrEnum):
    PENDING = "pending"
    CLAIMED = "claimed"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class ScheduledFollowUp(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    tenant_id: str
    reference: ConversationReference
    message: str
    due_at: datetime
    status: ScheduleStatus
    attempts: int
    created_by: str


class GoalStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    CANCELLED = "cancelled"
    FAILED = "failed"


class Goal(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    tenant_id: str
    reference: ConversationReference
    description: str
    requested_by: Actor
    status: GoalStatus
    result: str | None = None


class DeliveryStatus(StrEnum):
    NEW = "new"
    PENDING = "pending"
    SENT = "sent"


class AuditEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    occurred_at: datetime
    tenant_id: str
    actor_id: str
    actor_kind: ActorKind
    conversation_key: str
    event: str
    detail: dict[str, Any]
