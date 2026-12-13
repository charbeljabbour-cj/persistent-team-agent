"""Composition root: wires storage, queue, adapters, policy, memory, scheduler and agent."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver

from persistent_team_agent.adapters.base import (
    ChatAdapter,
    HttpTransport,
    OutboundRequest,
    OutboundTransport,
)
from persistent_team_agent.adapters.teams_style import TeamsStyleAdapter
from persistent_team_agent.adapters.webhook import WebhookAdapter
from persistent_team_agent.agent.checkpoint import CheckpointerHandle, build_checkpointer
from persistent_team_agent.agent.graph import AgentRuntime
from persistent_team_agent.agent.llm import (
    ChatModel,
    DeterministicFakeModel,
    OpenAICompatibleChatModel,
)
from persistent_team_agent.audit import AuditLog
from persistent_team_agent.clock import Clock, SystemClock
from persistent_team_agent.config import Settings
from persistent_team_agent.delivery import OutboundDelivery
from persistent_team_agent.domain.policy import ReplyPolicy
from persistent_team_agent.goals import GoalService
from persistent_team_agent.memory.service import MemoryService
from persistent_team_agent.queue.protocol import WorkQueue
from persistent_team_agent.queue.sql import SqlQueue
from persistent_team_agent.scheduler import DurableScheduler
from persistent_team_agent.security.auth import BearerTokenValidator, KeySource
from persistent_team_agent.storage.database import Database
from persistent_team_agent.storage.sql import SqlRepository

logger = logging.getLogger("persistent_team_agent.outbound")


class LoggingTransport:
    """Default transport for local runs: logs outbound messages instead of calling a platform."""

    def __init__(self) -> None:
        self._count = 0

    def post(self, request: OutboundRequest) -> str:
        self._count += 1
        logger.info("outbound %s key=%s", request.url, request.idempotency_key)
        return f"local-{self._count}"


@dataclass
class Container:
    settings: Settings
    clock: Clock
    db: Database
    repo: SqlRepository
    queue: WorkQueue
    adapters: Mapping[str, ChatAdapter]
    validator: BearerTokenValidator
    policy: ReplyPolicy
    audit: AuditLog
    delivery: OutboundDelivery
    memory: MemoryService
    scheduler: DurableScheduler
    goals: GoalService
    agent: AgentRuntime
    checkpointer: CheckpointerHandle

    def close(self) -> None:
        self.checkpointer.close()
        self.db.close()


def build_model(settings: Settings) -> ChatModel:
    if settings.model_provider == "fake":
        return DeterministicFakeModel()
    if settings.model_provider == "openai-compatible":
        if not (settings.llm_base_url and settings.llm_api_key and settings.llm_model):
            raise ValueError("PTA_LLM_BASE_URL, PTA_LLM_API_KEY and PTA_LLM_MODEL are required")
        return OpenAICompatibleChatModel(
            httpx.Client(timeout=60),
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
        )
    raise ValueError(f"unknown model provider {settings.model_provider!r}")


def build_transport(settings: Settings) -> OutboundTransport:
    if settings.outbound_mode == "log":
        return LoggingTransport()
    if settings.outbound_mode == "http":
        token = settings.outbound_token
        if not token:
            raise ValueError("PTA_OUTBOUND_TOKEN is required for http outbound mode")
        return HttpTransport(httpx.Client(timeout=30), lambda: token)
    raise ValueError(f"unknown outbound mode {settings.outbound_mode!r}")


def build_container(
    settings: Settings,
    *,
    key_source: KeySource,
    transport: OutboundTransport | None = None,
    model: ChatModel | None = None,
    clock: Clock | None = None,
    queue: WorkQueue | None = None,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> Container:
    clock = clock or SystemClock()
    db = Database.connect(settings.database_url)
    repo = SqlRepository(db, clock)
    work_queue = queue or SqlQueue(
        db,
        clock,
        visibility_timeout=settings.queue_visibility_seconds,
        max_attempts=settings.queue_max_attempts,
    )
    outbound = transport or build_transport(settings)
    adapters: dict[str, ChatAdapter] = {
        "teams": TeamsStyleAdapter(outbound, bot_id=settings.bot_id),
        "webhook": WebhookAdapter(
            outbound, bot_id=settings.bot_id, api_base_url=settings.webhook_api_base_url
        ),
    }
    audit = AuditLog(repo, clock)
    delivery = OutboundDelivery(repo, adapters, audit)
    memory = MemoryService(repo, audit)
    scheduler = DurableScheduler(
        repo, delivery, audit, clock, lease_seconds=settings.scheduler_lease_seconds
    )
    goals = GoalService(repo, work_queue, audit)
    handle = (
        CheckpointerHandle(checkpointer)
        if checkpointer is not None
        else build_checkpointer(settings.database_url)
    )
    agent = AgentRuntime(
        model=model or build_model(settings),
        repo=repo,
        memory=memory,
        scheduler=scheduler,
        goals=goals,
        clock=clock,
        checkpointer=handle.saver,
    )
    validator = BearerTokenValidator(
        key_source, issuer=settings.jwt_issuer, audience=settings.jwt_audience
    )
    return Container(
        settings=settings,
        clock=clock,
        db=db,
        repo=repo,
        queue=work_queue,
        adapters=adapters,
        validator=validator,
        policy=ReplyPolicy(reply_without_mention=settings.reply_without_mention),
        audit=audit,
        delivery=delivery,
        memory=memory,
        scheduler=scheduler,
        goals=goals,
        agent=agent,
        checkpointer=handle,
    )
