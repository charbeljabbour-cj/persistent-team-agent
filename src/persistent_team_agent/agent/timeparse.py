"""Deterministic natural-time resolution for follow-ups. All times are UTC."""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta

DEFAULT_HOUR = 9
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_RELATIVE = re.compile(r"^in\s+(\d{1,4})\s+(minute|minutes|hour|hours|day|days)$")
_UNITS = {"minute": "minutes", "hour": "hours", "day": "days"}


def resolve_when(expression: str, now: datetime) -> datetime:
    text = " ".join(expression.lower().strip().split())
    text = re.sub(r"^(on|next|this)\s+", "", text)
    if match := _RELATIVE.match(text):
        unit = _UNITS.get(match[2], match[2])
        return now + timedelta(**{unit: int(match[1])})
    if text == "tomorrow":
        return _at_default_hour(now + timedelta(days=1))
    if text in _WEEKDAYS:
        days_ahead = (_WEEKDAYS.index(text) - now.weekday()) % 7 or 7
        return _at_default_hour(now + timedelta(days=days_ahead))
    raise ValueError(f"unrecognised time expression: {expression!r}")


def _at_default_hour(day: datetime) -> datetime:
    return datetime.combine(day.date(), time(hour=DEFAULT_HOUR), tzinfo=day.tzinfo)
