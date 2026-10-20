from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo


FLEXIBLE_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d")
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def shanghai_business_date(*, now_utc: datetime | None = None) -> date:
    """Project one UTC instant onto the Asia/Shanghai business date.

    ``now_utc`` is injectable for deterministic PIT callers and tests. Naive
    historical instants retain the previous factor-boundary convention and
    are interpreted as UTC rather than the process-local timezone.
    """

    current = now_utc or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(_SHANGHAI_TZ).date()


def flexible_date_value(value: Any, *, formats: tuple[str, ...] = FLEXIBLE_DATE_FORMATS) -> date | None:
    """Parse common market-data date encodings while treating invalid values as missing."""
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)[:10]
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def iso_date_value(value: Any) -> date | None:
    """Parse ISO date text using the legacy ISO-only helper semantics."""
    if isinstance(value, date):
        return value
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None
