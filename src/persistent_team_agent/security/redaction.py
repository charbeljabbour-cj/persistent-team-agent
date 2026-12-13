"""Credential redaction for logs, audit records, persisted text and outbound messages.

Patterns are written so the source itself never contains a literal credential prefix.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence

REDACTED = "[REDACTED]"

_SENSITIVE_KEYS = frozenset(
    {
        "authorization",
        "password",
        "passwd",
        "secret",
        "client_secret",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "apikey",
        "connection_string",
    }
)

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"-{5}BEGIN [A-Z ]*PRIVATE KEY-{5}.*?-{5}END [A-Z ]*PRIVATE KEY-{5}", re.S),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer " + REDACTED),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*"), "[REDACTED_JWT]"),
    (re.compile(r"\bs[k]-[A-Za-z0-9_-]{16,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAK[I]A[0-9A-Z]{16}\b"), "[REDACTED_CLOUD_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED_REPO_TOKEN]"),
    (re.compile(r"\bxo[x][abposr]-[A-Za-z0-9-]{10,}"), "[REDACTED_CHAT_TOKEN]"),
    (
        re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^/\s:@]+):[^@\s/]+@"),
        r"\1:" + REDACTED + "@",
    ),
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|client[_-]?secret|api[_-]?key|access[_-]?token)"
            r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
        ),
        r"\1\2" + REDACTED,
    ),
)


def redact(text: str) -> str:
    """Return ``text`` with credential-shaped substrings replaced."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact_value(value: object) -> object:
    """Recursively redact strings inside JSON-like structures and blank sensitive keys."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, Mapping):
        result: dict[str, object] = {}
        for key, item in value.items():
            name = str(key)
            if name.lower().replace("-", "_") in _SENSITIVE_KEYS:
                result[name] = REDACTED
            else:
                result[name] = redact_value(item)
        return result
    if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
        return [redact_value(item) for item in value]
    return value


def redact_mapping(value: Mapping[str, object]) -> dict[str, object]:
    redacted = redact_value(value)
    assert isinstance(redacted, dict)
    return redacted


class RedactingFilter(logging.Filter):
    """Logging filter that renders the message, redacts it and drops the raw arguments."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def install_redacting_log_filter(logger: logging.Logger | None = None) -> RedactingFilter:
    target = logger or logging.getLogger()
    log_filter = RedactingFilter()
    for handler in target.handlers:
        handler.addFilter(log_filter)
    target.addFilter(log_filter)
    return log_filter
