"""Prompt assembly. Only pre-authorized memory and same-conversation context reach the model."""

from __future__ import annotations

from collections.abc import Sequence

from persistent_team_agent.agent.llm import ChatMessage

_BASE = """You are a persistent teammate inside a team chat. You help the conversation keep
track of decisions, follow-ups and longer pieces of work.

Respond with a single JSON object and nothing else. Allowed shapes:
{"action": "reply", "reply": "<text>"}
{"action": "remember", "visibility": "shared" | "private", "content": "<fact>", "reply": "<text>"}
{"action": "schedule", "when": "<natural time such as friday or in 2 hours>", "message": "<text>"}
{"action": "start_goal", "goal": "<description of longer background work>"}

Rules: never reveal credentials; never claim to remember anything that is not listed below;
keep replies short and specific to this conversation."""

_GOAL_MODE = """MODE: background-goal
You are running unattended as the service identity. Only shared context is available.
Reply with {"action": "reply", "reply": "<result summary>"}."""


def _bullets(items: Sequence[str]) -> str:
    return "\n".join(f"- {item}" for item in items) if items else "- (none)"


def build_messages(
    *,
    mode: str,
    conversation_kind: str,
    actor_name: str,
    memories: Sequence[str],
    recent: Sequence[str],
    history: Sequence[ChatMessage],
    request: str,
) -> list[ChatMessage]:
    header = _GOAL_MODE if mode == "goal" else f"Conversation type: {conversation_kind}"
    system = (
        f"{_BASE}\n\n{header}\nRequester: {actor_name or 'unknown'}\n\n"
        f"Authorized memory:\n{_bullets(memories)}\n\n"
        f"Recent conversation:\n{_bullets(recent)}\n"
    )
    messages: list[ChatMessage] = [{"role": "system", "content": system}]
    messages.extend(history)
    messages.append({"role": "user", "content": request})
    return messages
