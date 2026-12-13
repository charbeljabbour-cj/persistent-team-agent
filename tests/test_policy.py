from __future__ import annotations

import pytest

from persistent_team_agent.domain.models import (
    Actor,
    ActorKind,
    ConversationKind,
    ConversationReference,
    InboundActivity,
)
from persistent_team_agent.domain.policy import ReplyPolicy

BOT = "team-agent-bot"


def _activity(
    kind: ConversationKind, *, actor_kind: ActorKind, mention: bool, text: str = "hi"
) -> InboundActivity:
    actor_id = BOT if actor_kind is ActorKind.BOT else "u-avery"
    return InboundActivity(
        activity_id="a1",
        reference=ConversationReference(
            platform="teams",
            tenant_id="tenant-alpha",
            conversation_id="c1",
            kind=kind,
            service_url="https://teams-gateway.example.com",
            bot_id=BOT,
        ),
        actor=Actor(id=actor_id, kind=actor_kind),
        text=text,
        mentions_bot=mention,
    )


P, G, C = ConversationKind.PERSONAL, ConversationKind.GROUP, ConversationKind.CHANNEL
U, B, S = ActorKind.USER, ActorKind.BOT, ActorKind.SERVICE


@pytest.mark.parametrize(
    ("kind", "actor_kind", "mention", "ingest", "reply", "reason"),
    [
        (P, U, False, True, True, "direct-message"),
        (P, U, True, True, True, "direct-message"),
        (G, U, False, True, False, "passive-ingest"),
        (G, U, True, True, True, "mentioned"),
        (C, U, False, True, False, "passive-ingest"),
        (C, U, True, True, True, "mentioned"),
        (C, B, True, False, False, "non-human-author"),
        (P, B, False, False, False, "non-human-author"),
        (G, S, True, False, False, "non-human-author"),
    ],
)
def test_ingest_vs_reply_matrix(
    kind: ConversationKind,
    actor_kind: ActorKind,
    mention: bool,
    ingest: bool,
    reply: bool,
    reason: str,
) -> None:
    decision = ReplyPolicy().evaluate(_activity(kind, actor_kind=actor_kind, mention=mention))
    assert (decision.ingest, decision.reply, decision.reason) == (ingest, reply, reason)


def test_empty_text_is_neither_ingested_nor_answered() -> None:
    decision = ReplyPolicy().evaluate(_activity(P, actor_kind=U, mention=False, text="   "))
    assert (decision.ingest, decision.reply) == (False, False)


def test_proactive_mode_is_opt_in() -> None:
    activity = _activity(C, actor_kind=U, mention=False)
    assert ReplyPolicy().evaluate(activity).reply is False
    assert ReplyPolicy(reply_without_mention=True).evaluate(activity).reply is True


def test_user_spoofing_bot_id_is_ignored() -> None:
    activity = _activity(C, actor_kind=U, mention=True).model_copy(
        update={"actor": Actor(id=BOT, kind=ActorKind.USER)}
    )
    assert ReplyPolicy().evaluate(activity).reason == "own-message"
