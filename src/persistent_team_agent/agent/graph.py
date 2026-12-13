"""LangGraph agent: gather authorized context, plan with the model, act through guarded tools.

Graph state is checkpointed per conversation thread, so the turn history survives worker
restarts. Authorization never depends on model output: the principal is reconstructed from the
work item, memory is filtered before prompting, and every tool call re-checks permissions.
"""

from __future__ import annotations

import json
import logging
import operator
from dataclasses import dataclass
from typing import Annotated, Any, Literal, TypedDict, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, ValidationError

from persistent_team_agent.agent.llm import ChatMessage, ChatModel
from persistent_team_agent.agent.prompts import build_messages
from persistent_team_agent.agent.timeparse import resolve_when
from persistent_team_agent.clock import Clock
from persistent_team_agent.domain.models import (
    SERVICE_ACTOR,
    Actor,
    ConversationReference,
    Goal,
    MemoryVisibility,
    WorkItem,
)
from persistent_team_agent.goals import GoalService
from persistent_team_agent.memory.service import AuthorizationError, MemoryService, Principal
from persistent_team_agent.scheduler import DurableScheduler
from persistent_team_agent.security.redaction import redact
from persistent_team_agent.storage.protocol import Repository

logger = logging.getLogger("persistent_team_agent.agent")


class AgentState(TypedDict, total=False):
    mode: str
    source_key: str
    actor: dict[str, Any]
    reference: dict[str, Any]
    request: str
    memories: list[str]
    recent: list[str]
    plan: dict[str, Any]
    reply: str
    effects: list[str]
    history: Annotated[list[dict[str, str]], operator.add]


class PlannedAction(BaseModel):
    action: Literal["reply", "remember", "schedule", "start_goal"]
    reply: str = ""
    content: str = ""
    visibility: MemoryVisibility = MemoryVisibility.SHARED
    when: str = ""
    message: str = ""
    goal: str = ""


@dataclass(frozen=True)
class AgentOutcome:
    reply: str
    effects: tuple[str, ...]


class AgentRuntime:
    def __init__(
        self,
        *,
        model: ChatModel,
        repo: Repository,
        memory: MemoryService,
        scheduler: DurableScheduler,
        goals: GoalService,
        clock: Clock,
        checkpointer: BaseCheckpointSaver[Any],
        history_messages: int = 6,
        recent_messages: int = 10,
    ) -> None:
        self._model = model
        self._repo = repo
        self._memory = memory
        self._scheduler = scheduler
        self._goals = goals
        self._clock = clock
        self._history_messages = history_messages
        self._recent_messages = recent_messages
        builder = StateGraph(AgentState)
        builder.add_node("gather", self._gather)
        builder.add_node("plan", self._plan)
        builder.add_node("act", self._act)
        builder.add_edge(START, "gather")
        builder.add_edge("gather", "plan")
        builder.add_edge("plan", "act")
        builder.add_edge("act", END)
        self._graph = builder.compile(checkpointer=checkpointer)

    # Public API -------------------------------------------------------------------------------
    def respond(self, item: WorkItem) -> AgentOutcome:
        return self._invoke(
            thread_id=item.reference.thread_key,
            mode="reply",
            actor=item.actor,
            reference=item.reference,
            source_key=item.source_key,
            request=item.text,
        )

    def run_goal(self, goal: Goal) -> AgentOutcome:
        # Unattended work runs as the service actor, never as the requesting user.
        return self._invoke(
            thread_id=f"goal:{goal.id}",
            mode="goal",
            actor=SERVICE_ACTOR,
            reference=goal.reference,
            source_key=f"goal:{goal.id}",
            request=goal.description,
        )

    def history(self, reference: ConversationReference) -> list[dict[str, str]]:
        snapshot = self._graph.get_state(self._config(reference.thread_key))
        values = cast(dict[str, Any], snapshot.values)
        return list(values.get("history", []))

    # Graph plumbing ---------------------------------------------------------------------------
    @staticmethod
    def _config(thread_id: str) -> RunnableConfig:
        return {"configurable": {"thread_id": thread_id}}

    def _invoke(
        self,
        *,
        thread_id: str,
        mode: str,
        actor: Actor,
        reference: ConversationReference,
        source_key: str,
        request: str,
    ) -> AgentOutcome:
        state: AgentState = {
            "mode": mode,
            "source_key": source_key,
            "actor": actor.model_dump(mode="json"),
            "reference": reference.model_dump(mode="json"),
            "request": redact(request),
            "effects": [],
        }
        result = cast(dict[str, Any], self._graph.invoke(state, self._config(thread_id)))
        return AgentOutcome(
            reply=str(result.get("reply", "")), effects=tuple(result.get("effects", []))
        )

    @staticmethod
    def _principal(state: AgentState) -> Principal:
        return Principal(
            actor=Actor.model_validate(state["actor"]),
            reference=ConversationReference.model_validate(state["reference"]),
        )

    def _gather(self, state: AgentState) -> dict[str, Any]:
        principal = self._principal(state)
        memories = [record.content for record in self._memory.recall(principal)]
        messages = self._repo.recent_messages(
            principal.reference.conversation_key, self._recent_messages
        )
        recent = [
            f"{m.actor_name or m.actor_id}: {m.text}"
            for m in messages
            if m.activity_id != state["source_key"]
        ]
        return {"memories": memories, "recent": recent}

    def _plan(self, state: AgentState) -> dict[str, Any]:
        principal = self._principal(state)
        history = [
            cast(ChatMessage, {"role": turn["role"], "content": turn["content"]})
            for turn in state.get("history", [])[-self._history_messages :]
        ]
        messages = build_messages(
            mode=state["mode"],
            conversation_kind=principal.reference.kind.value,
            actor_name=principal.actor.display_name,
            memories=state.get("memories", []),
            recent=state.get("recent", []),
            history=history,
            request=state["request"],
        )
        raw = self._model.complete(messages)
        try:
            plan = PlannedAction.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError):
            logger.warning("model returned an unparseable plan; replying with raw text")
            plan = PlannedAction(action="reply", reply=raw.strip()[:2000])
        if state["mode"] == "goal" and plan.action != "reply":
            plan = PlannedAction(action="reply", reply=plan.reply or "Goal finished.")
        return {"plan": plan.model_dump(mode="json")}

    def _act(self, state: AgentState) -> dict[str, Any]:
        principal = self._principal(state)
        plan = PlannedAction.model_validate(state["plan"])
        source_key = state["source_key"]
        effects: list[str] = []
        reply = plan.reply
        if plan.action == "remember":
            try:
                record = self._memory.remember(
                    principal, plan.content, plan.visibility, source_key=f"memory:{source_key}"
                )
                effects.append(f"memory:{record.visibility.value}")
                reply = reply or "Noted."
            except AuthorizationError:
                reply = "I can't store that from this context."
        elif plan.action == "schedule":
            try:
                due = resolve_when(plan.when, self._clock.now())
                follow_up = self._scheduler.schedule(
                    principal, plan.message, due, source_key=f"schedule:{source_key}"
                )
                effects.append(f"schedule:{follow_up.id}")
                reply = (
                    f"Scheduled. I will remind this conversation on "
                    f"{due:%A %d %B at %H:%M} UTC: {follow_up.message}"
                )
            except ValueError:
                reply = "I could not work out when to send that. Try 'friday' or 'in 2 hours'."
            except AuthorizationError:
                reply = "I can't schedule follow-ups from this context."
        elif plan.action == "start_goal":
            goal = self._goals.start(principal, plan.goal, source_key=f"goal:{source_key}")
            effects.append(f"goal:{goal.id}")
            reply = f"Started background goal {goal.id[:8]}. I will post the result here."
        reply = redact(reply or "OK.")
        return {
            "reply": reply,
            "effects": effects,
            "history": [
                {"role": "user", "content": state["request"]},
                {"role": "assistant", "content": reply},
            ],
        }
