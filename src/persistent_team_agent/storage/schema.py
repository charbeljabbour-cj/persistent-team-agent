"""Portable DDL shared by SQLite and PostgreSQL."""

from __future__ import annotations

from persistent_team_agent.storage.database import Database

STATEMENTS: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS processed_activities (
        platform TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        activity_id TEXT NOT NULL,
        received_at TEXT NOT NULL,
        PRIMARY KEY (platform, tenant_id, activity_id)
    )""",
    """CREATE TABLE IF NOT EXISTS conversation_references (
        conversation_key TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        reference_json TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS messages (
        id TEXT PRIMARY KEY,
        conversation_key TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        activity_id TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        actor_name TEXT NOT NULL,
        text TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (conversation_key, activity_id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_messages_conv ON messages (conversation_key, created_at)",
    """CREATE TABLE IF NOT EXISTS memories (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        visibility TEXT NOT NULL,
        conversation_key TEXT,
        owner_actor_id TEXT,
        content TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        source_key TEXT NOT NULL UNIQUE
    )""",
    "CREATE INDEX IF NOT EXISTS ix_memories_scope ON memories (tenant_id, visibility)",
    """CREATE TABLE IF NOT EXISTS goals (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        conversation_key TEXT NOT NULL,
        reference_json TEXT NOT NULL,
        description TEXT NOT NULL,
        requested_by_json TEXT NOT NULL,
        status TEXT NOT NULL,
        result TEXT,
        source_key TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS schedules (
        id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        conversation_key TEXT NOT NULL,
        reference_json TEXT NOT NULL,
        message TEXT NOT NULL,
        due_at TEXT NOT NULL,
        status TEXT NOT NULL,
        lease_until TEXT,
        attempts INTEGER NOT NULL DEFAULT 0,
        created_by TEXT NOT NULL,
        source_key TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        delivered_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_schedules_due ON schedules (status, due_at)",
    """CREATE TABLE IF NOT EXISTS deliveries (
        idempotency_key TEXT PRIMARY KEY,
        conversation_key TEXT NOT NULL,
        status TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        message_id TEXT,
        created_at TEXT NOT NULL,
        sent_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS audit_events (
        id TEXT PRIMARY KEY,
        occurred_at TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        actor_id TEXT NOT NULL,
        actor_kind TEXT NOT NULL,
        conversation_key TEXT NOT NULL,
        event TEXT NOT NULL,
        detail_json TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS queue_messages (
        id TEXT PRIMARY KEY,
        queue TEXT NOT NULL,
        body TEXT NOT NULL,
        status TEXT NOT NULL,
        available_at TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        lease_token TEXT,
        enqueued_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_queue_ready ON queue_messages (queue, status, available_at)",
)


def migrate(db: Database) -> None:
    with db.transaction():
        for statement in STATEMENTS:
            db.execute(statement)
