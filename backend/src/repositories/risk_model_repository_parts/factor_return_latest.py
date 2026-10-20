"""SkipScan-free latest factor-return reader used by the repository facade."""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

from src.repositories import pit_data_repository

FetchRows = Callable[[str, dict[str, Any]], list[dict[str, Any]]]


def load_factor_returns_as_of(
    as_of: date,
    *,
    exact: bool,
    fetch_rows: FetchRows,
) -> list[dict[str, Any]]:
    if exact:
        return fetch_rows(
            """
            SELECT trade_date, factor, ret
            FROM factor_returns
            WHERE trade_date = :as_of
            ORDER BY factor
            """,
            {"as_of": as_of},
        )

    # DISTINCT ON(factor) can be rewritten to Timescale SkipScan, whose plan has produced
    # stale rows under low random_page_cost. Resolve the exact target date for every factor
    # first, then batch through the cheap PK-leading exact-date path. The target rows and
    # exact read are bounded by the factor universe (not history length); unlike a fixed
    # recent-K window this preserves arbitrarily skewed factor dates.
    targets = fetch_rows(
        """
        SELECT factor, MAX(trade_date)::date AS trade_date
        FROM factor_returns
        WHERE trade_date <= :as_of
        GROUP BY factor
        ORDER BY factor
        """,
        {"as_of": as_of},
    )
    target_by_factor = {
        str(row["factor"]): target_date
        for row in targets
        if row.get("factor")
        and (target_date := pit_data_repository.date_value(row.get("trade_date"))) is not None
    }
    target_dates = sorted(set(target_by_factor.values()))
    if not target_dates:
        return []
    rows = fetch_rows(
        """
        SELECT trade_date, factor, ret
        FROM factor_returns
        WHERE trade_date = ANY(:target_dates)
        ORDER BY trade_date DESC, factor
        """,
        {"target_dates": target_dates},
    )
    selected: dict[str, dict[str, Any]] = {}
    for row in rows:
        factor = str(row.get("factor") or "")
        trade_date = pit_data_repository.date_value(row.get("trade_date"))
        if factor and trade_date == target_by_factor.get(factor):
            selected[factor] = row
    return [selected[factor] for factor in sorted(selected)]
