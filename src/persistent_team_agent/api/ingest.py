"""Inbound pipeline: authenticate, normalize, apply policy, dedup, persist, enqueue."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from persistent_team_agent.adapters.base import AdapterError
from persistent_team_agent.bootstrap import Container
from persistent_team_agent.domain.models import WorkItem, WorkKind
from persistent_team_agent.queue.protocol import INTERACTIVE_QUEUE
from persistent_team_agent.security.auth import AuthenticationError
from persistent_team_agent.security.redaction import redact

logger = logging.getLogger("persistent_team_agent.api")


@dataclass(frozen=True)
class IngestResult:
    status_code: int
    body: dict[str, Any] = field(default_factory=dict)


class IngestService:
    def __init__(self, container: Container) -> None:
        self._c = container

    def handle(
        self, platform: str, authorization: str | None, payload: Mapping[str, Any]
    ) -> IngestResult:
        adapter = self._c.adapters.get(platform)
        if adapter is None:
            return IngestResult(404, {"error": "unknown platform"})
        try:
            claims = self._c.validator.validate_header(authorization)
        except AuthenticationError as exc:
            logger.warning("rejected %s request: %s", platform, exc)
            return IngestResult(401, {"error": "unauthorized"})
        try:
            activity = adapter.parse(payload)
        except AdapterError as exc:
            return IngestResult(400, {"error": str(exc)})
        if activity is None:
            return IngestResult(200, {"status": "ignored", "reason": "not-a-message"})
        if claims.tenant_id is not None and claims.tenant_id != activity.tenant_id:
            return IngestResult(403, {"error": "tenant mismatch"})
        if claims.service_url is not None and (
            claims.service_url.rstrip("/") != activity.reference.service_url
        ):
            return IngestResult(403, {"error": "service URL mismatch"})

        decision = self._c.policy.evaluate(activity)
        if not decision.ingest:
            return IngestResult(200, {"status": "ignored", "reason": decision.reason})

        repo = self._c.repo
        if not repo.record_activity_once(
            activity.platform, activity.tenant_id, activity.activity_id
        ):
            return IngestResult(200, {"status": "duplicate"})
        try:
            repo.save_reference(activity.reference)
            repo.append_message(activity, redact(activity.text))
            self._c.audit.record(
                event="activity.ingested",
                tenant_id=activity.tenant_id,
                actor=activity.actor,
                conversation_key=activity.reference.conversation_key,
                detail={"activity_id": activity.activity_id, "reply": decision.reply},
            )
            if decision.reply:
                item = WorkItem(
                    kind=WorkKind.REPLY,
                    source_key=activity.activity_id,
                    reference=activity.reference,
                    actor=activity.actor,
                    text=redact(activity.text),
                )
                self._c.queue.send(INTERACTIVE_QUEUE, item.model_dump_json())
        except Exception:
            # Undo the dedup marker so the platform's retry is processed instead of dropped.
            repo.release_activity(activity.platform, activity.tenant_id, activity.activity_id)
            logger.exception("ingest failed for activity %s", activity.activity_id)
            return IngestResult(503, {"error": "temporarily unavailable"})
        if decision.reply:
            return IngestResult(202, {"status": "queued", "reason": decision.reason})
        return IngestResult(200, {"status": "ingested", "reason": decision.reason})
