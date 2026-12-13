"""Adapter for event-callback webhook platforms (Slack-style events API).

Both a ``message`` event and an ``app_mention`` event can arrive for one user message, so the
activity id is derived from ``channel`` plus the message timestamp. The second event is then
removed by the API's atomic dedup instead of causing a second reply.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from persistent_team_agent.adapters.base import (
    AdapterError,
    OutboundRequest,
    OutboundTransport,
    require_https,
    require_mapping,
    require_str,
)
from persistent_team_agent.domain.models import (
    Actor,
    ActorKind,
    ConversationKind,
    ConversationReference,
    InboundActivity,
)

_KINDS = {
    "im": ConversationKind.PERSONAL,
    "mpim": ConversationKind.GROUP,
    "group": ConversationKind.CHANNEL,
    "channel": ConversationKind.CHANNEL,
}
_IGNORED_SUBTYPES = frozenset({"message_changed", "message_deleted", "channel_join"})


class WebhookAdapter:
    def __init__(self, transport: OutboundTransport, *, bot_id: str, api_base_url: str) -> None:
        self._transport = transport
        self._bot_id = bot_id
        self._api_base_url = require_https(api_base_url)

    @property
    def platform(self) -> str:
        return "webhook"

    def parse(self, payload: Mapping[str, Any]) -> InboundActivity | None:
        if payload.get("type") != "event_callback":
            return None
        event = require_mapping(payload, "event")
        event_type = event.get("type")
        if event_type not in ("message", "app_mention"):
            return None
        if event.get("subtype") in _IGNORED_SUBTYPES:
            return None
        tenant_id = require_str(payload, "team_id")
        channel = require_str(event, "channel")
        timestamp = require_str(event, "ts")
        kind = _KINDS.get(str(event.get("channel_type", "channel")))
        if kind is None:
            raise AdapterError("unsupported channel_type")

        bot_author = event.get("bot_id")
        user_id = event.get("user") or bot_author
        if not isinstance(user_id, str) or not user_id:
            raise AdapterError("event has no author")
        is_bot = bool(bot_author) or user_id == self._bot_id
        mention_token = f"<@{self._bot_id}>"
        raw_text = str(event.get("text") or "")
        mentions_bot = event_type == "app_mention" or mention_token in raw_text
        thread = event.get("thread_ts")
        reference = ConversationReference(
            platform=self.platform,
            tenant_id=tenant_id,
            conversation_id=channel,
            kind=kind,
            service_url=self._api_base_url,
            bot_id=self._bot_id,
            thread_id=str(thread) if thread else None,
        )
        return InboundActivity(
            activity_id=f"{channel}:{timestamp}",
            reference=reference,
            actor=Actor(
                id=user_id,
                display_name=str(event.get("username", "")),
                kind=ActorKind.BOT if is_bot else ActorKind.USER,
            ),
            text=raw_text.replace(mention_token, "").strip(),
            mentions_bot=mentions_bot,
        )

    def send(self, reference: ConversationReference, text: str, *, idempotency_key: str) -> str:
        payload: dict[str, Any] = {"channel": reference.conversation_id, "text": text}
        if reference.thread_id:
            payload["thread_ts"] = reference.thread_id
        url = f"{reference.service_url}/chat.postMessage"
        return self._transport.post(OutboundRequest(url, payload, idempotency_key))
