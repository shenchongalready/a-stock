"""阶段11/12：系统建议追踪。

在 LLM 报告或人工录入时调用 `record_recommendation` 把"建议买入/卖出"动作存进
`system_recommendations` 表。后续可定时调用 `evaluate_recommendations` 用本地市场数据层
计算实际涨跌幅，写入 `actual_return / status / evaluated_at`。

供阶段11 「系统建议后的真实表现追踪」 使用。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.infrastructure.postgres import session_scope
from src.services.market.price_adjustment_service import load_adjusted_quotes
from src.services.market.tradable_universe_service import tradable_snapshot
from src.utils.coercion import to_float_loose as _to_float


SUPPORTED_ACTIONS = {"BUY", "SELL", "ADD", "WATCH", "HOLD", "REDUCE"}
_NON_EXECUTABLE_RECOMMENDATION = "recommendation is not executable for current tradable universe"
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")


def _shanghai_today() -> date:
    return datetime.now(_SHANGHAI_TZ).date()


def _shanghai_business_date(value: Any) -> date | None:
    """Project a recommendation timestamp onto its A-share business date.

    Aware values represent absolute instants and are converted to Shanghai first.
    Historical naive values retain the database's existing local-wall-clock meaning.
    """
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None and value.utcoffset() is not None:
            return value.astimezone(_SHANGHAI_TZ).date()
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw)
    except ValueError:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return _shanghai_business_date(parsed)


def record_recommendation(
    *,
    ts_code: str,
    action: str,
    rationale: str | None = None,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    report_id: int | None = None,
    horizon_days: int = 30,
    reference_price: Decimal | float | None = None,
    target_price: Decimal | float | None = None,
    stop_loss_price: Decimal | float | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    if action not in SUPPORTED_ACTIONS:
        raise ValueError(f"unsupported action: {action}")
    action = action.upper()
    _ensure_recommendation_executable(ts_code=ts_code, action=action)
    with session_scope() as session:
        row = session.execute(
            text(
                """
            INSERT INTO system_recommendations (
                family_id, user_id, account_id, portfolio_id, report_id, ts_code, action,
                rationale, horizon_days, reference_price, target_price, stop_loss_price, notes
            )
            VALUES (
                :family_id, :user_id, :account_id, :portfolio_id, :report_id, :ts_code, :action,
                :rationale, :horizon_days, :reference_price, :target_price, :stop_loss_price, :notes
            )
            RETURNING *
            """,
            ),
            {
                "family_id": family_id,
                "user_id": user_id,
                "account_id": account_id,
                "portfolio_id": portfolio_id,
                "report_id": report_id,
                "ts_code": ts_code,
                "action": action,
                "rationale": rationale,
                "horizon_days": int(horizon_days),
                "reference_price": reference_price,
                "target_price": target_price,
                "stop_loss_price": stop_loss_price,
                "notes": notes,
            },
        ).mappings().one()
    return dict(row)


def list_recommendations(
    *,
    user_id: int,
    family_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    status: str | None = None,
    ts_code: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    if user_id is None:
        raise ValueError("user_id is required for recommendation listing")
    where: list[str] = ["user_id = :user_id"]
    params: dict[str, Any] = {"limit": int(limit), "user_id": int(user_id)}
    if family_id is not None:
        where.append("family_id = :family_id")
        params["family_id"] = family_id
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = account_id
    if portfolio_id is not None:
        where.append("portfolio_id = :portfolio_id")
        params["portfolio_id"] = portfolio_id
    if status:
        where.append("status = :status")
        params["status"] = status
    if ts_code:
        where.append("ts_code = :ts_code")
        params["ts_code"] = ts_code
    # tenant-ok: where list is seeded with user_id and user_id is required at service boundary.
    sql = "SELECT * FROM system_recommendations"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT :limit"
    with session_scope() as session:
        rows = session.execute(text(sql), params).mappings().all()
    return [dict(row) for row in rows]


def _ensure_recommendation_executable(*, ts_code: str, action: str) -> None:
    if action in {"BUY", "ADD"}:
        gate = "can_enter"
    elif action in {"SELL", "REDUCE"}:
        gate = "can_exit"
    else:
        return
    try:
        tradable = tradable_snapshot(ts_code)
    except Exception:  # noqa: BLE001
        raise ValueError(_NON_EXECUTABLE_RECOMMENDATION) from None
    if not isinstance(tradable, dict) or tradable.get(gate) is not True:
        raise ValueError(_NON_EXECUTABLE_RECOMMENDATION)


def _recommendation_price_pair(
    *,
    ts_code: str,
    recommended_at: datetime | date | str | None,
    fallback_reference_price: Any,
    limit: int = 800,
) -> tuple[float | None, float | None]:
    evidence = _recommendation_return_evidence(
        ts_code=ts_code,
        recommended_at=recommended_at,
        horizon_days=0,
        fallback_reference_price=fallback_reference_price,
        limit=limit,
    )
    return evidence.get("latest_price"), evidence.get("reference_price")


def _recommendation_return_evidence(
    *,
    ts_code: str,
    recommended_at: datetime | date | str | None,
    horizon_days: int,
    fallback_reference_price: Any,
    limit: int = 800,
    adjusted: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # perf 修车 F10:adjusted 可由调用方预取(evaluate 批按 ts_code memoize·同码多建议免重复两查)
    if adjusted is None:
        adjusted = load_adjusted_quotes(ts_code, limit=limit, mode="qfq")
    rows = adjusted.get("rows") or []
    valid: list[dict[str, Any]] = []
    for row in rows:
        price = _to_float(row.get("close_adj"))
        trade_day = _trade_date(row.get("trade_date"))
        if price not in (None, 0) and trade_day is not None:
            valid.append({"trade_date": trade_day, "price": price})
    valid.sort(key=lambda row: row["trade_date"])

    rec_date = _shanghai_business_date(recommended_at)
    reference_price = None
    reference_date = None
    if rec_date is not None:
        for row in valid:
            if row["trade_date"] >= rec_date:
                reference_price = row["price"]
                reference_date = row["trade_date"]
                break
    if reference_price is None:
        reference_price = _to_float(fallback_reference_price)
    horizon = max(0, int(horizon_days))
    due_date = (rec_date + timedelta(days=horizon)) if rec_date is not None else None
    due_price = None
    due_trade_date = None
    if horizon == 0 and valid:
        due_price = valid[-1]["price"]
        due_trade_date = valid[-1]["trade_date"]
    elif due_date is not None:
        for row in valid:
            if row["trade_date"] >= due_date:
                due_price = row["price"]
                due_trade_date = row["trade_date"]
                break
    latest_price = valid[-1]["price"] if valid else None
    latest_trade_date = valid[-1]["trade_date"] if valid else None
    due_return = (due_price - reference_price) / reference_price if due_price is not None and reference_price else None
    floating_return = (latest_price - reference_price) / reference_price if latest_price is not None and reference_price else None
    is_due = due_price is not None
    return {
        "reference_price": reference_price,
        "reference_trade_date": reference_date,
        "due_date": due_date,
        "due_price": due_price,
        "due_trade_date": due_trade_date,
        "latest_price": latest_price,
        "latest_trade_date": latest_trade_date,
        "due_return": due_return,
        "floating_return": floating_return,
        "is_due": is_due,
    }


def _trade_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def evaluate_recommendations(*, only_due: bool = True) -> dict[str, Any]:
    """评估处于 OPEN 状态、horizon 已到期的建议，写入 actual_return / status。

    BUY/ADD → 当 actual_return > 0 视作 SUCCESS。
    SELL → 当 actual_return < 0 视作 SUCCESS（避免下跌）。
    其它 → 仅写 actual_return，状态置 EVALUATED。
    """
    evaluation_date = _shanghai_today()

    # perf 修车 F10:到期过滤下推 SQL(原取全 OPEN 再 Python 过滤=逐票白取价);
    # SQL/Python 双保险均按上海业务日做 date arithmetic，避免 naive/aware 瞬间相减。
    due_filter = (
        " AND (recommended_at IS NULL"
        "      OR ((recommended_at AT TIME ZONE 'Asia/Shanghai')::date"
        "          + GREATEST(COALESCE(horizon_days, 30), 0)) <= :evaluation_date)"
        if only_due
        else ""
    )
    with session_scope() as session:
        rows = [
            dict(row)
            # tenant-ok: internal evaluator scans OPEN recommendations globally; not a user-facing list.
            for row in session.execute(
                text(f"SELECT * FROM system_recommendations WHERE status = 'OPEN'{due_filter}"),
                {"evaluation_date": evaluation_date} if only_due else {},
            )
            .mappings()
            .all()
        ]

    evaluated: list[dict[str, Any]] = []
    adjusted_cache: dict[str, dict[str, Any]] = {}  # F10:同码多建议共享一次 load_adjusted_quotes
    for rec in rows:
        raw_recommended_at = rec.get("recommended_at")
        recommended_date = _shanghai_business_date(raw_recommended_at)
        if raw_recommended_at is not None and recommended_date is None:
            evaluated.append({"id": rec["id"], "skipped": True, "reason": "invalid_recommended_at"})
            continue
        horizon_days = max(0, 30 if rec.get("horizon_days") is None else int(rec.get("horizon_days") or 0))
        if (
            only_due
            and recommended_date is not None
            and recommended_date + timedelta(days=horizon_days) > evaluation_date
        ):
            continue

        ts_code = rec["ts_code"]
        adjusted = adjusted_cache.get(ts_code)
        if adjusted is None:
            adjusted = load_adjusted_quotes(ts_code, limit=800, mode="qfq")
            adjusted_cache[ts_code] = adjusted
        evidence = _recommendation_return_evidence(
            ts_code=ts_code,
            recommended_at=recommended_date,
            horizon_days=horizon_days,
            fallback_reference_price=rec.get("reference_price"),
            adjusted=adjusted,
        )
        ref_price = evidence.get("reference_price")
        if evidence.get("latest_price") is None or not ref_price:
            evaluated.append({"id": rec["id"], "skipped": True, "reason": "missing_price"})
            continue
        if not evidence.get("is_due"):
            evaluated.append(
                {
                    "id": rec["id"],
                    "skipped": True,
                    "reason": "not_due",
                    "floating_return": evidence.get("floating_return"),
                    "due_date": evidence.get("due_date"),
                    "latest_trade_date": evidence.get("latest_trade_date"),
                    "return_kind": "floating_return",
                }
            )
            continue

        actual_return = evidence.get("due_return")
        if actual_return is None:
            evaluated.append({"id": rec["id"], "skipped": True, "reason": "missing_due_price", "evidence": evidence})
            continue
        action = (rec.get("action") or "").upper()
        if action in {"BUY", "ADD"}:
            new_status = "SUCCESS" if actual_return > 0 else "FAILED"
        elif action in {"SELL", "REDUCE"}:
            new_status = "SUCCESS" if actual_return < 0 else "FAILED"
        else:
            new_status = "EVALUATED"

        with session_scope() as session:
            updated_row = session.execute(
                # tenant-ok: internal evaluator updates the recommendation row it just loaded by id.
                text(
                    """
                UPDATE system_recommendations
                SET actual_return = :actual_return, status = :status, evaluated_at = now()
                WHERE id = :id
                RETURNING *
                """,
                ),
                {"actual_return": actual_return, "status": new_status, "id": rec["id"]},
            ).mappings().one_or_none()
        updated = dict(updated_row) if updated_row else None
        evaluated.append(
            {
                "id": rec["id"],
                "skipped": False,
                "actual_return": actual_return,
                "due_return": actual_return,
                "floating_return": evidence.get("floating_return"),
                "return_kind": "due_return",
                "due_date": evidence.get("due_date"),
                "due_trade_date": evidence.get("due_trade_date"),
                "latest_trade_date": evidence.get("latest_trade_date"),
                "status": new_status,
                "row": updated,
            }
        )
    return {"evaluated_count": sum(1 for r in evaluated if not r.get("skipped")), "details": evaluated}


def recommendation_stats(
    *,
    user_id: int,
    family_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
) -> dict[str, Any]:
    """统计 SUCCESS / FAILED 占比、平均 actual_return。"""
    if user_id is None:
        raise ValueError("user_id is required for recommendation stats")
    where = ["status IN ('SUCCESS', 'FAILED', 'EVALUATED')", "user_id = :user_id"]
    params: dict[str, Any] = {"user_id": int(user_id)}
    if family_id is not None:
        where.append("family_id = :family_id")
        params["family_id"] = family_id
    if account_id is not None:
        where.append("account_id = :account_id")
        params["account_id"] = account_id
    if portfolio_id is not None:
        where.append("portfolio_id = :portfolio_id")
        params["portfolio_id"] = portfolio_id
    # tenant-ok: where list is seeded with user_id and user_id is required at service boundary.
    sql = "SELECT * FROM system_recommendations"
    if where:
        sql += " WHERE " + " AND ".join(where)
    with session_scope() as session:
        rows = [dict(row) for row in session.execute(text(sql), params).mappings().all()]
    success = sum(1 for r in rows if r.get("status") == "SUCCESS")
    failed = sum(1 for r in rows if r.get("status") == "FAILED")
    evaluated = sum(1 for r in rows if r.get("status") == "EVALUATED")
    total = success + failed + evaluated
    returns = [_to_float(r.get("actual_return")) for r in rows]
    returns = [v for v in returns if v is not None]
    avg_return = sum(returns) / len(returns) if returns else None
    direction_adjusted_returns: list[float] = []
    for row in rows:
        actual_return = _to_float(row.get("actual_return"))
        if actual_return is None:
            continue
        action = str(row.get("action") or "").upper()
        if action in {"BUY", "ADD"}:
            direction_adjusted_returns.append(actual_return)
        elif action in {"SELL", "REDUCE"}:
            direction_adjusted_returns.append(-actual_return)
    return {
        "total_evaluated": total,
        "success": success,
        "failed": failed,
        "evaluated": evaluated,
        "win_rate": (success / (success + failed)) if (success + failed) else None,
        "avg_return": avg_return,
        "direction_adjusted_return": (
            sum(direction_adjusted_returns) / len(direction_adjusted_returns)
            if direction_adjusted_returns
            else None
        ),
    }
