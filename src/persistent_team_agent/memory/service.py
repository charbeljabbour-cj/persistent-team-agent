"""Tenant- and audience-scoped durable memory with authorization enforced in code.

The model never decides who may see a memory. :class:`MemoryService` only hands the agent records
that :func:`can_read` allows for the current principal, and refuses writes :func:`can_write`
rejects. Rules:

* Memory never crosses tenants.
* Shared memory belongs to one conversation and is readable by anyone acting in it, including
  the unattended service actor.
* Private memory belongs to one user and is readable only by that user in a 1:1 conversation, so
  it cannot be disclosed into a group or channel, even by its owner.
* The service actor and other bots can never read or write private memory.
"""

from __future__ import annotations

from dataclasses import dataclass

from persistent_team_agent.audit import AuditLog
from persistent_team_agent.domain.models import (
    Actor,
    ActorKind,
    ConversationKind,
    ConversationReference,
    MemoryRecord,
    MemoryVisibility,
)
from persistent_team_agent.security.redaction import redact
from persistent_team_agent.storage.protocol import Repository


class AuthorizationError(PermissionError):
    pass


@dataclass(frozen=True)
class Principal:
    actor: Actor
    reference: ConversationReference

    @property
    def tenant_id(self) -> str:
        return self.reference.tenant_id


def can_read(principal: Principal, record: MemoryRecord) -> bool:
    if record.tenant_id != principal.tenant_id:
        return False
    if record.visibility is MemoryVisibility.SHARED:
        return record.conversation_key == principal.reference.conversation_key
    return (
        principal.actor.kind is ActorKind.USER
        and record.owner_actor_id == principal.actor.id
        and principal.reference.kind is ConversationKind.PERSONAL
    )


def can_write(principal: Principal, visibility: MemoryVisibility) -> bool:
    if visibility is MemoryVisibility.SHARED:
        return principal.actor.kind in (ActorKind.USER, ActorKind.SERVICE)
    return principal.actor.kind is ActorKind.USER


class MemoryService:
    def __init__(self, repo: Repository, audit: AuditLog) -> None:
        self._repo = repo
        self._audit = audit

    def remember(
        self,
        principal: Principal,
        content: str,
        visibility: MemoryVisibility,
        *,
        source_key: str,
    ) -> MemoryRecord:
        if not can_write(principal, visibility):
            self._audit.record(
                event="memory.write_denied",
                tenant_id=principal.tenant_id,
                actor=principal.actor,
                conversation_key=principal.reference.conversation_key,
                detail={"visibility": visibility.value},
            )
            raise AuthorizationError(f"{principal.actor.kind} may not write {visibility} memory")
        shared = visibility is MemoryVisibility.SHARED
        record = self._repo.insert_memory(
            tenant_id=principal.tenant_id,
            visibility=visibility,
            conversation_key=principal.reference.conversation_key if shared else None,
            owner_actor_id=None if shared else principal.actor.id,
            content=redact(content.strip()),
            created_by=principal.actor.id,
            source_key=source_key,
        )
        self._audit.record(
            event="memory.written",
            tenant_id=principal.tenant_id,
            actor=principal.actor,
            conversation_key=principal.reference.conversation_key,
            detail={"memory_id": record.id, "visibility": visibility.value},
        )
        return record

    def recall(self, principal: Principal) -> list[MemoryRecord]:
        records = self._repo.shared_memories(
            principal.tenant_id, principal.reference.conversation_key
        )
        if (
            principal.actor.kind is ActorKind.USER
            and principal.reference.kind is ConversationKind.PERSONAL
        ):
            records = records + self._repo.private_memories(principal.tenant_id, principal.actor.id)
        # Defence in depth: re-check every record even though the queries are already scoped.
        return [record for record in records if can_read(principal, record)]
