"""Chat platform adapter boundary.

Adapters translate one platform's wire format into :class:`InboundActivity` and render outbound
messages into a transport request. Nothing outside ``adapters`` knows a platform's schema.
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from persistent_team_agent.domain.models import ConversationReference, InboundActivity


class AdapterError(ValueError):
    """Raised for payloads that claim to be messages but are malformed."""


@dataclass(frozen=True)
class OutboundRequest:
    url: str
    payload: Mapping[str, Any]
    idempotency_key: str


class OutboundTransport(Protocol):
    def post(self, request: OutboundRequest) -> str:
        """Send a request and return the platform message id."""
        ...


class ChatAdapter(Protocol):
    @property
    def platform(self) -> str: ...

    def parse(self, payload: Mapping[str, Any]) -> InboundActivity | None:
        """Return a normalized activity, ``None`` for events to ignore, or raise AdapterError."""
        ...

    def send(self, reference: ConversationReference, text: str, *, idempotency_key: str) -> str:
        """Deliver text to the referenced conversation and return the platform message id."""
        ...


def require_str(mapping: Mapping[str, Any], key: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise AdapterError(f"missing or invalid field: {key}")
    return value


def require_mapping(mapping: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = mapping.get(key)
    if not isinstance(value, Mapping):
        raise AdapterError(f"missing or invalid object: {key}")
    return value


def require_https(url: str) -> str:
    if not url.startswith("https://"):
        raise AdapterError("service URL must use https")
    return url.rstrip("/")


@dataclass
class RecordingTransport:
    """Mock transport that records requests instead of calling a platform.

    ``honor_idempotency`` mimics a platform that deduplicates on the idempotency key. It is off by
    default so tests prove that exactly-once delivery comes from our own outbox ledger.
    ``fail_next`` makes the next N calls raise, to exercise retries.
    """

    honor_idempotency: bool = False
    fail_next: int = 0
    sent: list[OutboundRequest] = field(default_factory=list)
    _ids: dict[str, str] = field(default_factory=dict)
    _counter: itertools.count[int] = field(default_factory=lambda: itertools.count(1))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def post(self, request: OutboundRequest) -> str:
        with self._lock:
            if self.fail_next > 0:
                self.fail_next -= 1
                raise ConnectionError("simulated transport failure")
            if self.honor_idempotency and request.idempotency_key in self._ids:
                return self._ids[request.idempotency_key]
            message_id = f"msg-{next(self._counter)}"
            self._ids[request.idempotency_key] = message_id
            self.sent.append(request)
            return message_id

    def texts(self) -> list[str]:
        return [str(r.payload.get("text", "")) for r in self.sent]


class HttpTransport:
    """HTTP transport. ``token_provider`` returns an outbound bearer token for each call."""

    def __init__(
        self,
        client: httpx.Client,
        token_provider: Callable[[], str],
        *,
        message_id_field: str = "id",
    ) -> None:
        self._client = client
        self._token_provider = token_provider
        self._message_id_field = message_id_field

    def post(self, request: OutboundRequest) -> str:
        response = self._client.post(
            request.url,
            json=dict(request.payload),
            headers={
                "Authorization": f"Bearer {self._token_provider()}",
                "Idempotency-Key": request.idempotency_key,
            },
        )
        response.raise_for_status()
        body = response.json() if response.content else {}
        value = body.get(self._message_id_field) if isinstance(body, dict) else None
        return str(value or request.idempotency_key)
