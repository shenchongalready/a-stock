from __future__ import annotations

import math
from datetime import date
from typing import Any

from src.services.market.tradable_universe_service import evaluate_tradable_status
from src.utils.coercion import to_float


RAW_DESCRIPTOR_FIELDS = (
    "total_mv",
    "circ_mv",
    "pb",
    "pe_ttm",
    "turnover_rate",
    "roe",
    "grossprofit_margin",
    "netprofit_margin",
    "debt_to_assets",
    "eps",
    "bps",
    "ocfps",
    "total_revenue",
    "n_income_attr_p",
    "total_assets",
    "total_liab",
    "total_hldr_eqy_inc_min_int",
    "n_cashflow_act",
    "free_cashflow",
)

HISTORY_DESCRIPTOR_FIELDS = (
    "return_history",
    "market_return_history",
    "excess_return_history",
    "turnover_history",
    "total_revenue_history",
    "n_income_attr_p_history",
    "eps_history",
)

ROLLING_DESCRIPTOR_FIELDS = (
    "beta_252d_hl63",
    "rstr_504d_lag21_hl126",
    "dastd_252d_hl42",
    "cmra_12m",
    "hsigma_252d_hl63",
    "stom_21d",
    "stoq_63d",
    "stoa_252d",
)


def assemble_estimation_panel_from_rows(
    rows: list[dict[str, Any]],
    *,
    as_of: date,
    industries: dict[str, dict[str, Any]] | None = None,
    benchmark_memberships: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Assemble the RM-1 point-in-time estimation panel from injected rows.

    The function is intentionally pure: callers provide PIT quote/fundamental
    rows, PIT industry rows and PIT benchmark memberships.  It computes qfq log
    returns from `close * adj_factor`, then subtracts a market-cap-weighted
    all-market return to produce `excess_ret`.
    """
    industry_by_code = {str(code).upper(): value for code, value in (industries or {}).items()}
    benchmark_by_code = _benchmark_by_code(benchmark_memberships or {})

    prepared: list[dict[str, Any]] = []
    market_inputs: list[tuple[float, float]] = []
    for row in rows:
        item = _prepare_row(row, as_of=as_of, industry=industry_by_code.get(_code(row)), benchmarks=benchmark_by_code.get(_code(row), []))
        prepared.append(item)
        if item["ret"] is not None and item["mcap"] is not None and item["mcap"] > 0:
            market_inputs.append((item["ret"], item["mcap"]))

    market_ret = _weighted_mean(market_inputs)
    panel_rows: list[dict[str, Any]] = []
    universe_count = 0
    for item in prepared:
        missing = list(item["missing_reasons"])
        excess_ret = None
        if item["ret"] is None:
            missing.append("missing_qfq_return")
        elif market_ret is None:
            missing.append("missing_market_return")
        else:
            excess_ret = item["ret"] - market_ret
        if item["mcap"] is None or item["mcap"] <= 0:
            missing.append("missing_mcap")
        if not item.get("industry_code"):
            missing.append("missing_industry")
        tradable = item["tradable"]
        if not tradable.get("is_tradable"):
            missing.append("not_tradable")

        in_universe = not missing
        if in_universe:
            universe_count += 1
        panel_rows.append(
            {
                "ts_code": item["ts_code"],
                "as_of": as_of.isoformat(),
                "trade_date": item.get("trade_date"),
                "prev_trade_date": item.get("prev_trade_date"),
                "ret": item["ret"],
                "market_ret": market_ret,
                "excess_ret": excess_ret,
                "mcap": item["mcap"],
                "circ_mcap": item["circ_mcap"],
                "industry_code": item.get("industry_code"),
                "industry_name": item.get("industry_name"),
                "benchmark_memberships": item["benchmark_memberships"],
                "raw_descriptors": item["raw_descriptors"],
                "descriptor_coverage": item["descriptor_coverage"],
                "tradable": tradable,
                "missing_reasons": _dedupe(missing),
                "in_universe": in_universe,
            }
        )

    return {
        "as_of": as_of.isoformat(),
        "rows": panel_rows,
        "market_ret": market_ret,
        "total_count": len(panel_rows),
        "universe_count": universe_count,
        "excluded_count": len(panel_rows) - universe_count,
        "coverage": {
            "qfq_return_count": sum(1 for row in panel_rows if row["ret"] is not None),
            "mcap_count": sum(1 for row in panel_rows if row["mcap"] is not None),
            "industry_count": sum(1 for row in panel_rows if row["industry_code"]),
            "benchmark_count": sum(1 for row in panel_rows if row["benchmark_memberships"]),
        },
        "method": "PIT estimation panel: QC-4 tradable universe, qfq log returns, cap-weighted all-market country return",
    }


def _prepare_row(row: dict[str, Any], *, as_of: date, industry: dict[str, Any] | None, benchmarks: list[dict[str, Any]]) -> dict[str, Any]:
    ts_code = _code(row)
    close_adj = _adjusted_close(row.get("close"), row.get("adj_factor"))
    prev_close_adj = _adjusted_close(row.get("prev_close"), row.get("prev_adj_factor"))
    ret = _log_return(close_adj, prev_close_adj)
    raw_descriptors = {field: to_float(row.get(field)) for field in RAW_DESCRIPTOR_FIELDS}
    raw_descriptors.update(
        {
            field: _float_history(row.get(field))
            for field in HISTORY_DESCRIPTOR_FIELDS
            if row.get(field) is not None
        }
    )
    raw_descriptors.update(
        {
            field: to_float(row.get(field))
            for field in ROLLING_DESCRIPTOR_FIELDS
            if row.get(field) is not None
        }
    )
    descriptor_available = sum(1 for value in raw_descriptors.values() if value is not None)
    tradable = evaluate_tradable_status(
        {
            "ts_code": ts_code,
            "as_of_date": as_of,
            "trade_date": row.get("trade_date"),
            "name": row.get("name"),
            "status": row.get("status"),
            "list_date": row.get("list_date"),
            "close": row.get("close"),
            "pre_close": row.get("pre_close"),
            "pct_chg": row.get("pct_chg"),
            "avg_amount": row.get("avg_amount"),
        }
    )
    missing: list[str] = []
    if close_adj is None or prev_close_adj is None:
        missing.append("missing_qfq_price")
    return {
        "ts_code": ts_code,
        "trade_date": _date_str(row.get("trade_date")),
        "prev_trade_date": _date_str(row.get("prev_trade_date")),
        "ret": ret,
        "mcap": raw_descriptors.get("total_mv"),
        "circ_mcap": raw_descriptors.get("circ_mv"),
        "industry_code": (industry or {}).get("industry_code"),
        "industry_name": (industry or {}).get("industry_name"),
        "benchmark_memberships": benchmarks,
        "raw_descriptors": raw_descriptors,
        "descriptor_coverage": {
            "available": descriptor_available,
            "total": len(RAW_DESCRIPTOR_FIELDS),
            "ratio": descriptor_available / len(RAW_DESCRIPTOR_FIELDS),
            "missing": [field for field, value in raw_descriptors.items() if value is None],
        },
        "tradable": tradable,
        "missing_reasons": missing,
        **{field: _float_history(row.get(field)) for field in HISTORY_DESCRIPTOR_FIELDS if row.get(field) is not None},
    }


def _adjusted_close(close: Any, adj_factor: Any) -> float | None:
    close_value = to_float(close)
    factor = to_float(adj_factor)
    if close_value is None or close_value <= 0 or factor is None or factor <= 0:
        return None
    return close_value * factor


def _log_return(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None or current <= 0 or previous <= 0:
        return None
    return math.log(current / previous)


def _weighted_mean(values: list[tuple[float, float]]) -> float | None:
    total_weight = sum(weight for _, weight in values if weight > 0)
    if total_weight <= 0:
        return None
    return sum(value * weight for value, weight in values if weight > 0) / total_weight


def _benchmark_by_code(memberships: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = {}
    for index_code, rows in memberships.items():
        for row in rows:
            code = _code(row)
            if not code:
                continue
            result.setdefault(code, []).append(
                {
                    "index_code": str(index_code),
                    "weight": to_float(row.get("weight")),
                    "in_date": _date_str(row.get("in_date")),
                    "out_date": _date_str(row.get("out_date")),
                }
            )
    return result


def _code(row: dict[str, Any]) -> str:
    return str(row.get("ts_code") or "").strip().upper()


def _date_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    text = str(value)[:10]
    return text or None


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _float_history(value: Any) -> list[float]:
    if not isinstance(value, (list, tuple)):
        return []
    result: list[float] = []
    for item in value:
        parsed = to_float(item)
        if parsed is not None and math.isfinite(parsed):
            result.append(parsed)
    return result
