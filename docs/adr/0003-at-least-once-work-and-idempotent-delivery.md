# ADR 0003: At-least-once work with an idempotent delivery ledger and leased scheduler

## Status

Accepted

## Context

Chat platforms retry webhooks, queues redeliver unacknowledged messages, and containers restart mid-task. A follow-up such as "remind the channel Friday" must arrive once, at the right time, even if the worker that claimed it dies. Exactly-once delivery across a queue and a third-party API is not achievable directly; duplicates have to be absorbed by the consumer.

## Decision

1. Accept at-least-once semantics everywhere and make effects idempotent:
   - inbound activities are deduplicated with an atomic insert on `(platform, tenant, activity_id)`;
   - memory writes, goals and schedules carry a unique `source_key` derived from the originating activity;
   - every outbound message has a deterministic idempotency key (`reply:<activity>`, `goal:<id>`, `schedule:<id>`) recorded in a durable delivery ledger before and after the platform call.
2. Define a `WorkQueue` protocol with leases, visibility timeouts, acknowledgement by lease token, release with backoff and dead-lettering after a maximum number of attempts. The default implementation stores the queue in the application database (SQLite or PostgreSQL) so ingest, queue and ledger share one durable store. An in-process implementation with identical semantics backs fast tests.
3. Store follow-ups in a `schedules` table and claim due rows with a time-bounded lease. A crashed claim expires and is reclaimed; the delivery ledger turns the second attempt into a no-op if the first post succeeded.
4. Keep Azure Service Bus as an optional broker. Terraform can provision it (`enable_service_bus`), and a broker-backed `WorkQueue` adapter can replace the SQL queue without touching the worker.

## Consequences

- Tests prove restart safety directly: a reminder sent before a simulated crash is not sent again after two restarts, and a redelivered work item does not reply twice.
- If a process dies after the platform accepted a message but before the ledger update, the retry reuses the same idempotency key, which the transport forwards as an `Idempotency-Key` header. Platforms that ignore that header could show a duplicate in this narrow window; this is documented rather than hidden.
- A database-backed queue is simple and transactional but polls; high-volume deployments should move to the broker adapter.
