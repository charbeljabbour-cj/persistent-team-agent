"""Adapter for activity-schema chat platforms (Teams-style ``message`` activities).

Handles ``personal``, ``groupChat`` and ``channel`` conversations, ``<at>`` mention markup and
channel thread ids encoded as ``;messageid=`` suffixes on the conversation id.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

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
    "personal": ConversationKind.PERSONAL,
    "groupChat": ConversationKind.GROUP,
    "channel": ConversationKind.CHANNEL,
}
_MENTION_MARKUP = re.compile(r"<at>.*?</at>", re.S)
_THREAD_MARKER = ";messageid="


class TeamsStyleAdapter:
    def __init__(self, transport: OutboundTransport, *, bot_id: str) -> None:
        self._transport = transport
        self._bot_id = bot_id

    @property
    def platform(self) -> str:
        return "teams"

    def parse(self, payload: Mapping[str, Any]) -> InboundActivity | None:
        if payload.get("type") != "message":
            return None
        activity_id = require_str(payload, "id")
        conversation = require_mapping(payload, "conversation")
        raw_conversation_id = require_str(conversation, "id")
        kind = _KINDS.get(str(conversation.get("conversationType", "personal")))
        if kind is None:
            raise AdapterError("unsupported conversationType")
        tenant_id = conversation.get("tenantId")
        if not tenant_id:
            channel_data = payload.get("channelData")
            if isinstance(channel_data, Mapping):
                tenant = channel_data.get("tenant")
                if isinstance(tenant, Mapping):
                    tenant_id = tenant.get("id")
        if not isinstance(tenant_id, str) or not tenant_id:
            raise AdapterError("activity has no tenant id")

        conversation_id, _, thread_id = raw_conversation_id.partition(_THREAD_MARKER)
        sender = require_mapping(payload, "from")
        sender_id = require_str(sender, "id")
        is_bot = sender.get("role") == "bot" or sender_id == self._bot_id
        actor = Actor(
            id=sender_id,
            display_name=str(sender.get("name", "")),
            kind=ActorKind.BOT if is_bot else ActorKind.USER,
        )
        mentions_bot = False
        for entity in payload.get("entities") or []:
            if not isinstance(entity, Mapping) or entity.get("type") != "mention":
                continue
            mentioned = entity.get("mentioned")
            if isinstance(mentioned, Mapping) and mentioned.get("id") == self._bot_id:
                mentions_bot = True
        text = _MENTION_MARKUP.sub("", str(payload.get("text") or "")).strip()
        reference = ConversationReference(
            platform=self.platform,
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            kind=kind,
            service_url=require_https(require_str(payload, "serviceUrl")),
            bot_id=self._bot_id,
            thread_id=thread_id or None,
        )
        return InboundActivity(
            activity_id=activity_id,
            reference=reference,
            actor=actor,
            text=text,
            mentions_bot=mentions_bot,
        )

    def send(self, reference: ConversationReference, text: str, *, idempotency_key: str) -> str:
        target = reference.conversation_id
        if reference.thread_id:
            target = f"{target}{_THREAD_MARKER}{reference.thread_id}"
        url = f"{reference.service_url}/v3/conversations/{quote(target, safe=':;=@')}/activities"
        payload = {
            "type": "message",
            "text": text,
            "from": {"id": reference.bot_id},
            "conversation": {"id": target},
        }
        return self._transport.post(OutboundRequest(url, payload, idempotency_key))
