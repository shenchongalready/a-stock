from __future__ import annotations

from typing import Any

from src.utils.dates import flexible_date_value as _date_value


def _sql(statement: str) -> Any:
    try:
        from sqlalchemy import text
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Timescale store support requires installing the infra extra") from exc
    return text(statement)


def _float_value(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
