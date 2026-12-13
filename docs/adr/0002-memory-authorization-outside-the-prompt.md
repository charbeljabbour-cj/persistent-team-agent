# ADR 0002: Memory authorization enforced outside the prompt

## Status

Accepted

## Context

A persistent agent shared by a team accumulates facts from many places: channel decisions, group chats, and private 1:1 requests. A single shared persona must not let one user's private context surface in a shared conversation, and must not mix tenants. Instructions in a system prompt ("do not reveal private notes") are not a security boundary: the model can be confused, jailbroken, or simply wrong. Unattended background work adds another risk: a goal started by one user should not run with that user's private access while posting into a shared space.

## Decision

1. Model every operation with a `Principal` built by code from the authenticated work item: the actor (user, bot or service) and the conversation reference. Model output never changes the principal.
2. Encode the rules as pure functions (`can_read`, `can_write`) in `memory/service.py`:
   - memory never crosses tenants;
   - shared memory is scoped to one conversation;
   - private memory is readable only by its owner and only in a 1:1 conversation, so even the owner cannot pull it into a channel;
   - the service actor and other bots can never read or write private memory.
3. Scope the storage queries by tenant, conversation and owner, then re-check every returned record (defence in depth). Only authorized records are placed into the prompt.
4. Run background goals as the service actor rather than the requester.
5. Redact credentials before memory, message logs, audit records and outbound text are written.

## Consequences

- A prompt injection can at worst misuse data the current principal could already see in that conversation.
- Isolation is unit-testable without a model; the test suite covers tenants, conversations, private vs shared, the service actor and an end-to-end attempt to recall private memory in a channel.
- Some legitimate cross-conversation use cases (for example "share my private note with this channel") need an explicit, audited promotion flow rather than a prompt.
