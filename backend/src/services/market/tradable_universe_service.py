from __future__ import annotations

from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_all, fetch_val
from src.services.market.price_limit import is_limit_down_by_pct, is_limit_up_by_pct


TRADABLE_MIN_LISTING_DAYS = 60
TRADABLE_ADV_WINDOW_DAYS = 20
TRADABLE_MIN_ADV_AMOUNT = 1.0


def latest_trade_date() -> date | None:
    value = fetch_val("SELECT MAX(trade_date) FROM ts_daily_quotes")
    return _date_value(value)


def tradable_snapshot(ts_code: str, *, as_of_date: date | None = None) -> dict[str, Any]:
    rows = tradable_statuses([ts_code], as_of_date=as_of_date)
    if rows:
        return rows[0]
    as_of = as_of_date or latest_trade_date()
    return evaluate_tradable_status({"ts_code": str(ts_code or "").upper(), "as_of_date": as_of})


def tradable_statuses(ts_codes: list[str], *, as_of_date: date | None = None) -> list[dict[str, Any]]:
    codes = _normalize_codes(ts_codes)
    if not codes:
        return []
    as_of = as_of_date or latest_trade_date()
    if as_of is None:
        return [evaluate_tradable_status({"ts_code": code, "as_of_date": None}) for code in codes]
    rows = fetch_all(
        """
        WITH requested AS (
            SELECT UNNEST(CAST(:ts_codes AS text[])) AS ts_code
        )
        SELECT
            r.ts_code,
            CAST(:as_of_date AS date) AS as_of_date,
            m.name,
            m.status,
            m.list_date,
            q.trade_date,
            q.close::double precision AS close,
            q.pre_close::double precision AS pre_close,
            q.pct_chg::double precision AS pct_chg,
            q.amount::double precision AS amount,
            adv.avg_amount::double precision AS avg_amount
        FROM requested r
        LEFT JOIN stock_metadata m ON m.ts_code = r.ts_code
        LEFT JOIN LATERAL (
            SELECT trade_date, close, pre_close, pct_chg, amount
            FROM ts_daily_quotes q
            WHERE q.ts_code = r.ts_code
              AND q.trade_date <= :as_of_date
            ORDER BY q.trade_date DESC
            LIMIT 1
        ) q ON TRUE
        LEFT JOIN LATERAL (
            SELECT AVG(amount) AS avg_amount
            FROM ts_daily_quotes qa
            WHERE qa.ts_code = r.ts_code
              AND qa.trade_date <= :as_of_date
              AND qa.trade_date > CAST(:as_of_date AS date) - (CAST(:adv_window_days AS integer) * INTERVAL '1 day')
              AND qa.amount IS NOT NULL
        ) adv ON TRUE
        ORDER BY r.ts_code
        """,
        {"ts_codes": codes, "as_of_date": as_of, "adv_window_days": TRADABLE_ADV_WINDOW_DAYS},
    )
    by_code = {str(row.get("ts_code") or "").upper(): dict(row) for row in rows}
    return [evaluate_tradable_status(by_code.get(code) or {"ts_code": code, "as_of_date": as_of}) for code in codes]


def filter_tradable_codes(
    ts_codes: list[str],
    *,
    as_of_date: date | None = None,
    require_entry: bool = True,
) -> dict[str, Any]:
    statuses = tradable_statuses(ts_codes, as_of_date=as_of_date)
    key = "can_enter" if require_entry else "is_tradable"
    allowed = [str(row["ts_code"]) for row in statuses if row.get(key)]
    return {
        "as_of_date": statuses[0].get("as_of_date") if statuses else (as_of_date.isoformat() if as_of_date else None),
        "before_count": len(_normalize_codes(ts_codes)),
        "after_count": len(allowed),
        "filtered_count": len(_normalize_codes(ts_codes)) - len(allowed),
        "ts_codes": allowed,
        "statuses": statuses,
    }


def evaluate_tradable_status(row: dict[str, Any]) -> dict[str, Any]:
    ts_code = str(row.get("ts_code") or "").upper()
    as_of = _date_value(row.get("as_of_date"))
    trade_date = _date_value(row.get("trade_date"))
    list_date = _date_value(row.get("list_date"))
    name = str(row.get("name") or "")
    status = str(row.get("status") or "L").upper()
    pct_chg = _float(row.get("pct_chg"))
    close = _float(row.get("close"))
    pre_close = _float(row.get("pre_close"))
    avg_amount = _float(row.get("avg_amount"))
    if pct_chg is None and close is not None and pre_close not in (None, 0):
        pct_chg = (close / float(pre_close) - 1.0) * 100.0

    reasons: list[str] = []
    is_listed = status in {"", "L", "LISTED", "ACTIVE"}
    if not is_listed:
        reasons.append("not_listed")
    is_st = "ST" in name.upper()
    if is_st:
        reasons.append("st_stock")
    listing_days = (as_of - list_date).days if as_of is not None and list_date is not None else None
    is_recent_ipo = listing_days is not None and listing_days < TRADABLE_MIN_LISTING_DAYS
    if is_recent_ipo:
        reasons.append("recent_ipo")
    is_suspended = as_of is None or trade_date != as_of
    if is_suspended:
        reasons.append("suspended_or_no_quote")
    adv_pass = avg_amount is not None and avg_amount >= TRADABLE_MIN_ADV_AMOUNT
    if not adv_pass:
        reasons.append("low_adv")

    # 涨跌停板档按板块分档(price_limit helper·小数)。新股首日/次新(is_recent_ipo)无板/涨跌幅巨大 → 不判封板。
    limit_return = (pct_chg or 0.0) / 100.0
    is_limit_up = (not is_recent_ipo) and is_limit_up_by_pct(limit_return, ts_code, name)
    is_limit_down = (not is_recent_ipo) and is_limit_down_by_pct(limit_return, ts_code, name)
    base_tradable = is_listed and not is_st and not is_recent_ipo and not is_suspended and adv_pass
    return {
        "ts_code": ts_code,
        "as_of_date": as_of.isoformat() if as_of else None,
        "trade_date": trade_date.isoformat() if trade_date else None,
        "is_tradable": base_tradable,
        "can_enter": base_tradable and not is_limit_up,
        "can_exit": base_tradable and not is_limit_down,
        "is_listed": is_listed,
        "is_st": is_st,
        "is_recent_ipo": is_recent_ipo,
        "is_suspended": is_suspended,
        "is_limit_up": is_limit_up,
        "is_limit_down": is_limit_down,
        "adv_amount": avg_amount,
        "adv_pass": adv_pass,
        "listing_days": listing_days,
        "reasons": reasons,
    }


def _normalize_codes(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        code = str(value or "").strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(code)
    return out


def _float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _date_value(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None
