"""LLM provider boundary plus a deterministic offline model for tests and demos."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any, Literal, Protocol, TypedDict

import httpx


class ChatMessage(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatModel(Protocol):
    @property
    def name(self) -> str: ...

    def complete(self, messages: Sequence[ChatMessage]) -> str:
        """Return the assistant message content (expected to be a JSON action object)."""
        ...


class OpenAICompatibleChatModel:
    """Any provider exposing an OpenAI-compatible ``/chat/completions`` endpoint."""

    def __init__(self, client: httpx.Client, *, base_url: str, api_key: str, model: str) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model = model

    @property
    def name(self) -> str:
        return f"openai-compatible:{self._model}"

    def complete(self, messages: Sequence[ChatMessage]) -> str:
        response = self._client.post(
            f"{self._base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._api_key}"},
            json={
                "model": self._model,
                "messages": list(messages),
                "temperature": 0,
                "response_format": {"type": "json_object"},
            },
        )
        response.raise_for_status()
        body: dict[str, Any] = response.json()
        return str(body["choices"][0]["message"]["content"])


_REMEMBER_PRIVATE = re.compile(r"^remember privately(?: that)?\s+(?P<content>.+)$", re.I | re.S)
_REMEMBER = re.compile(r"^remember(?: that)?\s+(?P<content>.+)$", re.I | re.S)
_REMIND = re.compile(
    r"^remind (?:the channel|the team|the chat|us|me|everyone)\s+(?P<when>.+?)\s+"
    r"(?:to|that|about)\s+(?P<message>.+)$",
    re.I | re.S,
)
_GOAL = re.compile(r"^(?:in the background|background goal|research)[:,]?\s+(?P<goal>.+)$", re.I)
_RECALL = re.compile(r"\b(what do you (?:remember|know)|recall)\b", re.I)


def _section(system: str, title: str) -> list[str]:
    lines = system.splitlines()
    try:
        start = lines.index(f"{title}:") + 1
    except ValueError:
        return []
    items: list[str] = []
    for line in lines[start:]:
        if not line.startswith("- "):
            break
        items.append(line[2:])
    return items


class DeterministicFakeModel:
    """Rule-based stand-in for an LLM. Same input, same JSON output, no network, no key."""

    @property
    def name(self) -> str:
        return "deterministic-fake"

    def complete(self, messages: Sequence[ChatMessage]) -> str:
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        request = next(
            (m["content"] for m in reversed(messages) if m["role"] == "user"), ""
        ).strip()
        memories = [m for m in _section(system, "Authorized memory") if m != "(none)"]
        recent = [m for m in _section(system, "Recent conversation") if m != "(none)"]
        return json.dumps(self._plan(system, request, memories, recent))

    def _plan(
        self, system: str, request: str, memories: list[str], recent: list[str]
    ) -> dict[str, str]:
        if "MODE: background-goal" in system:
            return {
                "action": "reply",
                "reply": (
                    f"Background goal finished: {request}. Reviewed {len(memories)} shared "
                    f"notes and {len(recent)} recent messages."
                ),
            }
        if match := _REMEMBER_PRIVATE.match(request):
            return {
                "action": "remember",
                "visibility": "private",
                "content": match["content"].strip(),
                "reply": "Saved privately. I will only bring it up in our 1:1 chat.",
            }
        if match := _REMEMBER.match(request):
            return {
                "action": "remember",
                "visibility": "shared",
                "content": match["content"].strip(),
                "reply": "Noted for this conversation.",
            }
        if match := _REMIND.match(request):
            return {
                "action": "schedule",
                "when": match["when"].strip(),
                "message": match["message"].strip(),
            }
        if match := _GOAL.match(request):
            return {"action": "start_goal", "goal": match["goal"].strip()}
        if _RECALL.search(request):
            if not memories:
                return {"action": "reply", "reply": "I have nothing stored for this context yet."}
            return {"action": "reply", "reply": "Here is what I know: " + "; ".join(memories)}
        return {
            "action": "reply",
            "reply": (
                f"Got it. I am tracking {len(memories)} notes and {len(recent)} recent messages "
                "here. Mention me with 'remember', 'remind', or 'research' to act on something."
            ),
        }
