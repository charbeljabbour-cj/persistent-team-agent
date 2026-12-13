# ADR 0001: Chat platforms behind an adapter boundary, with ingest and reply as separate decisions

## Status

Accepted

## Context

A team agent is only useful if it can follow a conversation, not just answer direct questions. Platforms that let a bot receive every message in a chat or channel also make it easy to build an agent that answers every message, which quickly becomes noise. Each platform also has its own payload schema, mention syntax, thread model and outbound API, and coupling the core to one of them makes the rest of the system hard to test and hard to move.

## Decision

1. Define a `ChatAdapter` protocol with two operations: `parse(payload) -> InboundActivity | None` and `send(reference, text, idempotency_key) -> message_id`. Platform schemas never leave `adapters/`.
2. Ship two adapters that exercise different shapes: an activity-schema adapter (Teams-style conversation types, `<at>` mentions, thread ids in the conversation id) and an event-callback adapter (Slack-style channel types, `<@id>` mentions, `thread_ts`). Outbound calls go through an `OutboundTransport`, mocked in tests.
3. Run one shared contract test suite against every adapter: conversation kinds, mention detection, bot authors, ignored and malformed events, and reply routing back to the same conversation and thread.
4. Evaluate a separate `ReplyPolicy` after parsing. Human messages are ingested as shared context; the agent replies only in 1:1 chats or when explicitly mentioned. Proactive replies require an explicit setting.
5. Derive activity ids so that platform duplicates collapse (for example the `message` and `app_mention` events for one webhook post share `channel:ts`).

## Consequences

- Adding a platform means one adapter and passing the contract suite; the API, worker, memory and scheduler do not change.
- The agent can build context from a busy channel without posting into it.
- Adapter tests are fully offline and deterministic. Live platform verification still needs a controlled test installation.
