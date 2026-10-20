"""ADMIN-only AUTO theme candidate listing.

The public ``GET /themes`` visibility rules deliberately exclude AUTO themes.
This module provides the separate admin discovery read path without expanding
the existing theme CRUD service.
"""

from __future__ import annotations

from typing import Any

from src.infrastructure.postgres import fetch_all, fetch_one
from src.services.ops import theme_service


AUTO_CANDIDATE_STATUSES = frozenset({"ACTIVE", "ARCHIVED", "REMOVED"})


def list_auto_theme_candidates(
    *,
    status: str = "ACTIVE",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Return one stable page of global AUTO themes and page-local stats."""

    normalized_status = _candidate_status(status)
    normalized_limit = int(limit)
    normalized_offset = int(offset)
    if normalized_limit < 1 or normalized_limit > 100:
        raise ValueError("limit must be between 1 and 100")
    if normalized_offset < 0:
        raise ValueError("offset must be non-negative")

    params = {
        "status": normalized_status,
        "limit": normalized_limit,
        "offset": normalized_offset,
    }
    rows = fetch_all(
        # tenant-ok: admin-only route; AUTO candidates are global rows whose
        # ownership boundary is exactly user_id IS NULL.
        """
        SELECT id, family_id, user_id, slug, name, name_en, category,
               parent_id, kind, description, sort_order, status, evidence,
               created_at, updated_at
        FROM themes
        WHERE kind = 'AUTO'
          AND user_id IS NULL
          AND status = :status
        ORDER BY id DESC
        LIMIT :limit OFFSET :offset
        """,
        params,
    )
    total_row = fetch_one(
        # tenant-ok: same global AUTO boundary and status as the page query.
        """
        SELECT COUNT(*) AS total
        FROM themes
        WHERE kind = 'AUTO'
          AND user_id IS NULL
          AND status = :status
        """,
        {"status": normalized_status},
    )

    candidates = [dict(row) for row in rows]
    stats = (
        theme_service._theme_member_stats(  # noqa: SLF001 - canonical batch helper
            [int(candidate["id"]) for candidate in candidates]
        )
        if candidates
        else {}
    )
    for candidate in candidates:
        stat = stats.get(int(candidate["id"]))
        candidate["member_count"] = int(stat["member_count"]) if stat else 0
        avg = stat.get("avg_pct_chg") if stat else None
        candidate["avg_pct_chg"] = round(float(avg), 2) if avg is not None else None

    return {
        "rows": candidates,
        "total": int(total_row["total"]) if total_row is not None else 0,
        "limit": normalized_limit,
        "offset": normalized_offset,
    }


def _candidate_status(value: Any) -> str:
    normalized = str(value or "").strip().upper()
    if normalized not in AUTO_CANDIDATE_STATUSES:
        raise ValueError(f"unsupported AUTO candidate status: {value}")
    return normalized
