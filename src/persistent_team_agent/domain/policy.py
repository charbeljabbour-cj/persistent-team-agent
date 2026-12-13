"""Ingest-vs-reply policy.

Receiving a message and answering it are separate decisions. Every human message in a
conversation the agent is installed in may be ingested as shared context, but the agent only
replies when addressed: in a 1:1 chat, or when explicitly mentioned in a group or channel.
"""

from __future__ import annotations

from dataclasses import dataclass

from persistent_team_agent.domain.models import ActorKind, ConversationKind, InboundActivity


@dataclass(frozen=True)
class PolicyDecision:
    ingest: bool
    reply: bool
    reason: str


class ReplyPolicy:
    def __init__(self, *, reply_without_mention: bool = False) -> None:
        # Opt-in proactive mode for group/channel conversations. Off by default.
        self._reply_without_mention = reply_without_mention

    def evaluate(self, activity: InboundActivity) -> PolicyDecision:
        if activity.actor.kind is not ActorKind.USER:
            return PolicyDecision(ingest=False, reply=False, reason="non-human-author")
        if activity.actor.id == activity.reference.bot_id:
            return PolicyDecision(ingest=False, reply=False, reason="own-message")
        if not activity.text.strip():
            return PolicyDecision(ingest=False, reply=False, reason="empty-text")
        if activity.reference.kind is ConversationKind.PERSONAL:
            return PolicyDecision(ingest=True, reply=True, reason="direct-message")
        if activity.mentions_bot:
            return PolicyDecision(ingest=True, reply=True, reason="mentioned")
        if self._reply_without_mention:
            return PolicyDecision(ingest=True, reply=True, reason="proactive-mode")
        return PolicyDecision(ingest=True, reply=False, reason="passive-ingest")
