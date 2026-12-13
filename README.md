# persistent-team-agent

[![CI](https://github.com/charbeljabbour-cj/persistent-team-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/charbeljabbour-cj/persistent-team-agent/actions/workflows/ci.yml)

A clean-room, Python 3.12 **persistent AI teammate for team chat platforms**. It lives in 1:1 chats, group chats and channels, quietly ingests conversation context, replies only when addressed, remembers decisions with **tenant- and audience-scoped memory**, runs **background goals** without blocking chat, and delivers **restart-safe scheduled follow-ups** ("remind the channel Friday") exactly once.

The chat platform is an adapter boundary, so the core is not tied to one vendor: a Teams-style activity adapter and a Slack-style webhook adapter ship today, both exercised against mock transports. Everything runs **fully offline** with a deterministic fake model; no paid API key is required.

## Architecture

```mermaid
flowchart LR
    subgraph Platforms
        T["Teams-style activity API"]
        W["Webhook / Slack-style events"]
    end
    subgraph API["API service (FastAPI)"]
        A1["Bearer JWT validation<br/>(issuer, audience, kid, tenant, service URL)"]
        A2["Adapter.parse to InboundActivity"]
        A3{"Ingest-vs-reply policy"}
        A4["Atomic activity dedup<br/>+ conversation reference<br/>+ redacted message log"]
    end
    subgraph Store["Storage (SQLite default / PostgreSQL)"]
        S1[("Activities, references,<br/>messages, memories")]
        S2[("Queue, schedules, goals,<br/>delivery ledger, audit")]
        S3[("LangGraph checkpoints")]
    end
    subgraph Worker
        L1["Interactive loop"]
        L2["Background goal loop"]
        L3["Durable scheduler loop"]
        G["LangGraph agent<br/>gather -> plan -> act"]
        M["ChatModel protocol<br/>(fake offline / OpenAI-compatible)"]
        D["Idempotent outbound delivery"]
    end
    T --> A1
    W --> A1
    A1 --> A2 --> A3
    A3 -->|ingest| A4 --> S1
    A3 -->|reply| S2
    S2 --> L1 --> G
    S2 --> L2 --> G
    S2 --> L3 --> D
    G --> M
    G -->|authorized memory only| S1
    G --> S3
    G --> D
    D -->|adapter.send| Platforms
```

### Request lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant P as Chat platform
    participant API as API service
    participant DB as Storage
    participant Q as Work queue
    participant WK as Worker
    participant AG as LangGraph agent
    participant OUT as Delivery ledger

    P->>API: POST /api/{platform}/messages + Bearer JWT
    API->>API: validate token, adapter.parse, policy.evaluate
    API->>DB: record_activity_once (atomic insert)
    alt duplicate
        API-->>P: 200 duplicate
    else passive channel message
        API->>DB: save reference + redacted message
        API-->>P: 200 ingested (no reply)
    else mentioned or 1:1
        API->>DB: save reference + redacted message
        API->>Q: enqueue WorkItem
        API-->>P: 202 queued
    end
    WK->>Q: receive (lease, visibility timeout)
    WK->>AG: respond(work item)
    AG->>DB: recall memory filtered by Principal
    AG->>AG: model plans JSON action
    AG->>DB: remember / schedule / start goal (idempotent by source key)
    WK->>OUT: deliver(reply:activity_id)
    OUT->>P: adapter.send with Idempotency-Key
    WK->>Q: ack
    Note over WK,OUT: Redelivery or restart finds the key already sent and skips the post
```

## Key capabilities

- **Vendor-neutral adapters (`adapters/`)**: `ChatAdapter` protocol with `TeamsStyleAdapter` (personal, groupChat, channel, `<at>` mentions, `;messageid=` threads) and `WebhookAdapter` (im, mpim, channel, `<@bot>` mentions, `thread_ts`). Slack-style `message` and `app_mention` events for the same post collapse to one activity id, so dedup prevents a double reply. Shared contract tests run against both.
- **Inbound API (`api/`)**: RS256-only bearer JWT validation (issuer, audience, expiry, key id, optional tenant and service URL claims), policy evaluation, atomic dedup in the database, conversation reference persistence and enqueue. Handlers never call the model. If enqueue fails, the dedup marker is released and the platform gets a 503 so its retry is processed.
- **Ingest vs reply (`domain/policy.py`)**: human messages in installed conversations are ingested as shared context; replies happen only in 1:1 chats or when mentioned. Bot-authored and self messages are dropped. Proactive replies are an explicit opt-in.
- **Worker (`worker/runner.py`)**: three independent async loops (interactive replies, background goals, scheduler) over the at-least-once `WorkQueue`. Background goals run as the **service actor**, not the requesting user.
- **Durable scheduler (`scheduler.py`)**: follow-ups live in the database and are claimed with time-bounded leases. Combined with the delivery ledger, a reminder survives restarts and crashes and still posts exactly once.
- **LangGraph agent (`agent/`)**: a `gather -> plan -> act` graph with SQLite or PostgreSQL checkpointing per conversation thread. The LLM sits behind a `ChatModel` protocol; `DeterministicFakeModel` powers tests and the demo, `OpenAICompatibleChatModel` covers hosted providers.
- **Scoped memory (`memory/service.py`)**: authorization runs in code before prompting and again on every record. Shared memory is per conversation; private memory is readable only by its owner in a 1:1 chat; memory never crosses tenants.
- **Storage and queue behind protocols (`storage/`, `queue/`)**: one portable SQL implementation runs on SQLite (default) and PostgreSQL (`docker-compose.yml`). An in-process queue with identical lease semantics backs fast tests.
- **Azure IaC (`infra/azure/`)**: Terraform for Azure Container Apps (API + worker), PostgreSQL Flexible Server, Key Vault secret references, a user-assigned Managed Identity with least-privilege role assignments, Container Registry, Log Analytics, and an optional Service Bus namespace.

## Quickstart

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). No API keys, no network services.

```bash
uv sync --extra dev

uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src
uv run pytest -v

# Offline end-to-end walkthrough: auth, policy, dedup, memory isolation, background goal,
# and a Friday reminder delivered once across two simulated restarts.
uv run team-agent demo
```

### Run the services locally

```bash
uv run team-agent dev-issuer                    # writes .team-agent-dev/ (git-ignored)
export PTA_JWKS_PATH=.team-agent-dev/jwks.json
uv run team-agent serve-api --port 8000         # terminal 1
uv run team-agent worker                        # terminal 2

TOKEN=$(uv run team-agent dev-token)
curl -X POST localhost:8000/api/teams/messages \
  -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
  -d '{"type":"message","id":"m1","serviceUrl":"https://teams-gateway.example.com",
       "conversation":{"id":"a:dm","conversationType":"personal","tenantId":"tenant-alpha"},
       "from":{"id":"u-avery","name":"Avery"},"text":"remember that we ship on Thursday"}'
```

With Docker, `docker compose up --build` runs the same stack on PostgreSQL. To run the optional PostgreSQL integration test:

```bash
docker compose up -d postgres
PTA_TEST_POSTGRES_URL=postgresql://teamagent:local-dev-only@localhost:5432/team_agent uv run pytest tests/test_postgres.py
```

### Validate the Terraform

```bash
terraform fmt -check -recursive infra
cd infra/azure && terraform init -backend=false && terraform validate
```

## Guardrails

| Risk | Control | Where |
| --- | --- | --- |
| Forged or replayed inbound calls | RS256-only JWT validation with issuer, audience, expiry and key id; tenant and service URL claims must match the activity | `security/auth.py`, `api/ingest.py` |
| Answering every message | Ingest and reply are separate decisions; reply only in 1:1 or on mention | `domain/policy.py` |
| Duplicate events and retries | Atomic `INSERT ... ON CONFLICT DO NOTHING` dedup; deterministic idempotency keys for replies, goals, schedules and memory writes | `storage/sql.py`, `delivery.py` |
| Private context leaking into a channel | Memory authorization enforced in code, before and after the query, never by the prompt | `memory/service.py` |
| Unattended work acting as a user | Background goals run as the service actor, which can read shared memory only and cannot write private memory | `agent/graph.py` |
| Cross-conversation actions | Follow-ups always target the requester's own conversation; cancel is conversation-scoped | `scheduler.py` |
| Credentials in logs, storage or replies | Redaction of keys, tokens, JWTs, PEM blocks, URL credentials and key/value secrets in logs, audit details, persisted text, memory and outbound messages | `security/redaction.py` |
| Lost work on crash | At-least-once leases with dead-lettering; scheduler leases expire and are reclaimed | `queue/`, `scheduler.py` |

Known limits: the HTTP outbound transport takes a static bearer token (plug in a platform token provider for production), the Service Bus `WorkQueue` adapter is not implemented yet (the SQL queue is the production default), and PostgreSQL uses a single connection per process rather than a pool.

## Project layout

```text
src/persistent_team_agent/
  adapters/        ChatAdapter protocol, Teams-style and webhook adapters, transports
  agent/           LangGraph runtime, ChatModel providers, prompts, time parsing, checkpointers
  api/             FastAPI app and ingest pipeline
  domain/          Platform-neutral models and ingest-vs-reply policy
  memory/          Scoped memory service and authorization rules
  queue/           WorkQueue protocol, SQL and in-process implementations
  security/        JWT validation, development issuer, credential redaction
  storage/         Portable SQL layer, schema and repository
  worker/          Interactive, background and scheduler loops
  audit.py  delivery.py  scheduler.py  goals.py  bootstrap.py  cli.py
infra/azure/       Terraform for Azure Container Apps, PostgreSQL, Key Vault, Service Bus
docs/adr/          Architecture decision records
```

## Architecture decision records

- [ADR 0001: Chat platforms behind an adapter boundary, with ingest and reply as separate decisions](docs/adr/0001-adapter-boundary-and-ingest-vs-reply.md)
- [ADR 0002: Memory authorization enforced outside the prompt](docs/adr/0002-memory-authorization-outside-the-prompt.md)
- [ADR 0003: At-least-once work with an idempotent delivery ledger and leased scheduler](docs/adr/0003-at-least-once-work-and-idempotent-delivery.md)

## License

MIT License. See [LICENSE](LICENSE).
