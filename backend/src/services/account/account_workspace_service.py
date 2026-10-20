from __future__ import annotations

import logging
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.config.settings import get_settings
from src.utils.dates import shanghai_business_date
from src.services.account.trade_write import (
    insert_account_trade,
    normalized_trade_fingerprint,
    revert_manual_trade as write_revert_manual_trade,
)
from src.services.account.accounting import (
    signed_cash_flow_amount,
    summarize_cash_flows,
    trade_gross_amount,
    validate_sell_quantity,
    validate_trade_amount,
)
from src.domain.account_ledger import Account, CashFlow, Position, Trade
from src.infrastructure.postgres import fetch_all, fetch_one_returning, session_scope
from src.infrastructure.sql_identifiers import require_columns
from src.repositories import account_ledger_repository
from src.services.account.review_pagination_cursor import decode_review_cursor, encode_review_cursor
from src.services.market.market_data_service import latest_daily_quote_by_codes
from src.services.providers.tencent_quote_service import fetch_realtime_quotes

logger = logging.getLogger(__name__)


ZERO = Decimal("0")
CORPORATE_ACTION_POLICY = "broker_statement_authority"
MANUAL_TRADE_SOURCES = frozenset({"MANUAL"})
_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
_MARKET_CLOSE = dtime(15, 0)
_VALUATION_BASIS = "latest_bounded_quote"
_VALUATION_MAX_QUOTE_AGE_DAYS = 31
_PUBLIC_TRADE_FIELDS = (
    "id",
    "account_id",
    "account_name",
    "ts_code",
    "stock_name",
    "trade_date",
    "trade_time",
    "side",
    "price",
    "quantity",
    "amount",
    "fee",
    "tax",
    "reason",
    "source",
    "status",
    "updated_at",
)


class ImportedTradeRequiresBatchRevert(ValueError):
    """Imported trades can only be reverted through their owning batch."""


class ManualTradeRevertNotAllowed(ValueError):
    """Only explicit manual-source trades support per-row revert."""


def _decimal(value: Any) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def _dict(row: Any) -> dict[str, Any]:
    return dict(row._mapping if hasattr(row, "_mapping") else row)


def _valuation_quote_bound(*, now_utc: datetime | None = None) -> date:
    """Return the latest natural date whose Shanghai close can be consumed."""

    current = now_utc or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    today = shanghai_business_date(now_utc=current)
    shanghai_now = current.astimezone(_SHANGHAI_TZ)
    return today if shanghai_now.time() >= _MARKET_CLOSE else today - timedelta(days=1)


def _positive_finite_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (ValueError, TypeError, ArithmeticError):
        return None
    return parsed if parsed.is_finite() and parsed > ZERO else None


def _quote_date(trade_date: Any) -> date | None:
    if isinstance(trade_date, datetime):
        return trade_date.date()
    return trade_date if isinstance(trade_date, date) else None


def _empty_account_valuation(cash_balance: Any) -> dict[str, Any]:
    return {
        "market_value": ZERO,
        "total_assets": _decimal(cash_balance),
        "as_of": None,
        "freshness": "unknown",
        "coverage": 1.0,
        "status": "complete",
        "basis": _VALUATION_BASIS,
    }


def _unavailable_account_valuation() -> dict[str, Any]:
    return {
        "market_value": None,
        "total_assets": None,
        "as_of": None,
        "freshness": "unknown",
        "coverage": 0.0,
        "status": "unavailable",
        "basis": _VALUATION_BASIS,
    }


def _account_valuation_rows(
    user_id: int,
    account_ids: list[int],
    *,
    quote_start: date,
    quote_bound: date,
) -> list[dict[str, Any]]:
    """Fetch all owned positive positions and their latest bounded close once."""

    if not account_ids:
        return []
    return fetch_all(
        """
        WITH user_accounts AS MATERIALIZED (
            SELECT id
            FROM investment_accounts
            WHERE user_id = :user_id
              AND status <> 'DELETED'
              AND id = ANY(CAST(:account_ids AS bigint[]))
        ),
        owned_positions AS MATERIALIZED (
            SELECT p.account_id, p.ts_code, p.quantity
            FROM account_positions p
            JOIN user_accounts a ON a.id = p.account_id
            WHERE p.user_id = :user_id
              AND p.status = 'ACTIVE'
              AND p.quantity > 0
        ),
        requested_codes AS MATERIALIZED (
            SELECT DISTINCT ts_code
            FROM owned_positions
        ),
        market_target AS (
            SELECT MAX(cal_date) AS closed_trade_date
            FROM trade_calendar
            WHERE exchange = 'SSE'
              AND COALESCE(is_open, 0) = 1
              AND cal_date <= :quote_bound
        ),
        latest_quotes AS (
            SELECT requested.ts_code, quote.trade_date, quote.close
            FROM requested_codes requested
            CROSS JOIN market_target target
            LEFT JOIN LATERAL (
                SELECT daily.trade_date, daily.close
                FROM ts_daily_quotes daily
                WHERE daily.ts_code = requested.ts_code
                  AND daily.trade_date >= :quote_start
                  AND daily.trade_date <= target.closed_trade_date
                ORDER BY daily.trade_date DESC
                LIMIT 1
            ) quote ON TRUE
        )
        SELECT positions.account_id, positions.ts_code, positions.quantity,
               quotes.trade_date, quotes.close, target.closed_trade_date
        FROM owned_positions positions
        CROSS JOIN market_target target
        LEFT JOIN latest_quotes quotes ON quotes.ts_code = positions.ts_code
        ORDER BY positions.account_id, positions.ts_code
        """,
        {
            "user_id": user_id,
            "account_ids": account_ids,
            "quote_start": quote_start,
            "quote_bound": quote_bound,
        },
    )


def _valuation_for_account(
    account: dict[str, Any],
    rows: list[dict[str, Any]],
    *,
    quote_start: date,
) -> dict[str, Any]:
    expected_count = int(account.get("position_count") or 0)
    if expected_count <= 0:
        return _empty_account_valuation(account.get("cash_balance"))

    accepted_count = 0
    accepted_value = ZERO
    accepted_dates: list[date] = []
    target: date | None = None
    stale = False
    for row in rows:
        row_target = row.get("closed_trade_date")
        if isinstance(row_target, datetime):
            row_target = row_target.date()
        if isinstance(row_target, date):
            target = row_target
        price = _positive_finite_decimal(row.get("close"))
        quantity = _positive_finite_decimal(row.get("quantity"))
        quote_day = _quote_date(row.get("trade_date"))
        if (
            price is None
            or quantity is None
            or quote_day is None
            or quote_day < quote_start
        ):
            continue
        accepted_count += 1
        accepted_value += quantity * price
        accepted_dates.append(quote_day)
        if target is not None and quote_day < target:
            stale = True

    coverage = min(accepted_count / expected_count, 1.0)
    as_of = (
        datetime.combine(min(accepted_dates), _MARKET_CLOSE, tzinfo=_SHANGHAI_TZ).isoformat()
        if accepted_dates
        else None
    )
    if accepted_count == 0:
        status = "unavailable"
    elif accepted_count == expected_count:
        status = "complete"
    else:
        status = "partial"
    if not accepted_dates or target is None:
        freshness = "unknown"
    else:
        freshness = "stale" if stale else "fresh"
    complete = status == "complete"
    return {
        "market_value": accepted_value if complete else None,
        "total_assets": _decimal(account.get("cash_balance")) + accepted_value if complete else None,
        "as_of": as_of,
        "freshness": freshness,
        "coverage": coverage,
        "status": status,
        "basis": _VALUATION_BASIS,
    }


def project_account_trade(
    row: dict[str, Any],
    *,
    account_name: str | None = None,
) -> dict[str, Any]:
    """Copy one internal trade into the closed public account-trade shape."""

    source = dict(row)
    if account_name is not None:
        source["account_name"] = account_name
    return {field: source.get(field) for field in _PUBLIC_TRADE_FIELDS}


def _position_row(row: Any) -> dict[str, Any]:
    """DM-1: account_positions base columns via the typed Position entity, with the
    enrichment columns (account_name / display_stock_name / industry / sw_industry_l*
    / concept_count / concepts / leadership / is_leader / leader_concepts) re-attached
    unchanged. ``{**base, **enrichment}`` equals ``dict(row)`` (key-order aside), so the
    downstream stock_name override and realtime price overrides stay byte-equivalent.
    """
    base = Position.from_row(row).to_dict()
    enrichment = {key: row[key] for key in row.keys() if key not in Position._COLUMNS}
    return {**base, **enrichment}


def replay_account_positions(
    trades: list[dict[str, Any]],
    *,
    apply_corporate_actions: bool = False,
) -> dict[str, dict[str, Any]]:
    positions, _effects = _replay_accounting(trades, apply_corporate_actions=apply_corporate_actions)
    return positions


def replay_account_trade_effects(
    trades: list[dict[str, Any]],
    *,
    apply_corporate_actions: bool = False,
) -> list[dict[str, Any]]:
    _positions, effects = _replay_accounting(trades, apply_corporate_actions=apply_corporate_actions)
    return effects


def _replay_accounting(
    trades: list[dict[str, Any]],
    *,
    apply_corporate_actions: bool = False,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    corporate_action_context = corporate_action_adjustment_context(
        trades,
        apply_system_adjustment=apply_corporate_actions,
    )
    positions: dict[str, dict[str, Any]] = {}
    effects: list[dict[str, Any]] = []
    for trade in trades:
        ts_code = str(trade["ts_code"])
        item = positions.setdefault(
            ts_code,
            {
                "quantity": ZERO,
                "cost": ZERO,
                "stock_name": trade.get("stock_name"),
                "realized_pnl": ZERO,
                "corporate_action_adjustment": corporate_action_context,
            },
        )
        quantity = _decimal(trade["quantity"])
        gross_amount = trade_gross_amount(trade)
        average_before = item["cost"] / item["quantity"] if item["quantity"] else ZERO
        realized_delta = ZERO
        closed_quantity = ZERO
        fee_tax_allocated = ZERO
        side = str(trade["side"]).upper()
        if side == "BUY":
            item["cost"] += gross_amount + _decimal(trade.get("fee")) + _decimal(trade.get("tax"))
            item["quantity"] += quantity
        elif side == "SELL":
            validate_sell_quantity(requested_quantity=quantity, available_quantity=item["quantity"])
            fee_tax_allocated = _decimal(trade.get("fee")) + _decimal(trade.get("tax"))
            realized_delta = gross_amount - average_before * quantity - fee_tax_allocated
            closed_quantity = quantity
            item["realized_pnl"] += realized_delta
            item["quantity"] -= quantity
            item["cost"] -= average_before * quantity
        else:
            raise ValueError(f"unsupported trade side: {side}")
        effects.append(
            {
                "trade_id": trade.get("id"),
                "ts_code": ts_code,
                "side": str(trade.get("side") or "").upper(),
                "quantity": quantity,
                "closed_quantity": closed_quantity,
                "avg_cost_before": average_before,
                "realized_pnl_delta": realized_delta,
                "fee_tax_allocated": fee_tax_allocated,
                "position_quantity_after": item["quantity"],
                "position_cost_after": item["cost"],
                "corporate_action_adjustment": corporate_action_context,
            }
        )
    return positions, effects


def corporate_action_adjustment_context(
    trades: list[dict[str, Any]],
    *,
    apply_system_adjustment: bool = False,
) -> dict[str, Any]:
    """Return the account replay corporate-action policy.

    Local adj_factors are price-continuity factors, not split/dividend/cash
    event records. They cannot safely update share quantity, cost basis and cash
    dividends without risking double adjustment against broker statements.
    """

    if apply_system_adjustment:
        raise ValueError(
            "system corporate-action replay is disabled: adj_factors do not encode split/dividend cash components"
        )
    return {
        "policy": CORPORATE_ACTION_POLICY,
        "system_adjustment_applied": False,
        "broker_statement_assumed_adjusted": True,
        "missing": ["corporate_action_event_breakdown"] if trades else ["no_trades"],
        "note": "account replay treats broker/imported statements as post-corporate-action authority; adj_factors are not used to mutate quantity/cost/cash",
    }


def trade_cash_delta(trades: list[dict[str, Any]]) -> Decimal:
    return sum((_trade_cash_delta(trade) for trade in trades), ZERO)


def _trade_cash_delta(trade: dict[str, Any]) -> Decimal:
    amount = trade_gross_amount(trade)
    fee_tax = _decimal(trade.get("fee")) + _decimal(trade.get("tax"))
    side = str(trade.get("side") or "").upper()
    if side == "BUY":
        return -(amount + fee_tax)
    if side == "SELL":
        return amount - fee_tax
    return ZERO


def _owned_account(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    for_update: bool = False,
) -> dict[str, Any]:
    lock_clause = "FOR UPDATE" if for_update else ""
    row = session.execute(
        text(
            f"""
            SELECT id, user_id, legacy_account_id, broker_name,
                   account_name, account_no_masked, account_type, currency, status,
                   metadata, created_at, updated_at
            FROM investment_accounts
            WHERE id = :account_id AND user_id = :user_id
            {lock_clause}
            """
        ),
        {"account_id": account_id, "user_id": user_id},
    ).mappings().one_or_none()
    if row is None:
        raise LookupError("investment account not found")
    return Account.from_row(row).to_dict()


def owned_account_in_session(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    for_update: bool = False,
) -> dict[str, Any]:
    """Shared tenant/lock gate for multi-table account transactions."""

    return _owned_account(
        session,
        user_id=user_id,
        account_id=account_id,
        for_update=for_update,
    )


def list_accounts(user_id: int) -> list[dict[str, Any]]:
    rows = fetch_all(
        """
        -- PERF-AUDIT ③：3 聚合子查询下推 user_id(WHERE account_id IN user_accounts)→ 只扫本人账户行。
        -- 手工流水先按原始类型聚合，再由共享 classifier 统一中英文类型与方向符号。
        WITH user_accounts AS (
            SELECT id FROM investment_accounts WHERE user_id = :user_id AND status <> 'DELETED'
        )
        SELECT a.*,
               COALESCE(p.position_count, 0) AS position_count,
               COALESCE(p.market_value, 0) AS market_value,
               COALESCE(c.cash_by_type, '{}'::jsonb) AS cash_by_type,
               COALESCE(t.trade_cash_delta, 0) AS trade_cash_delta
        FROM investment_accounts a
        LEFT JOIN (
            SELECT account_id, COUNT(*) FILTER (WHERE status = 'ACTIVE' AND quantity > 0) AS position_count,
                   SUM(market_value) FILTER (WHERE status = 'ACTIVE') AS market_value
            FROM account_positions WHERE account_id IN (SELECT id FROM user_accounts) GROUP BY account_id
        ) p ON p.account_id = a.id
        LEFT JOIN (
            SELECT account_id,
                   jsonb_object_agg(flow_type, amount) FILTER (WHERE amount IS NOT NULL) AS cash_by_type
            FROM (
                SELECT account_id, flow_type,
                       SUM(amount) FILTER (WHERE status = 'ACTIVE') AS amount
                FROM account_cash_flows
                WHERE account_id IN (SELECT id FROM user_accounts)
                GROUP BY account_id, flow_type
            ) grouped_cash_flows
            GROUP BY account_id
        ) c ON c.account_id = a.id
        LEFT JOIN (
            SELECT account_id,
                   SUM(
                       CASE
                           WHEN UPPER(side) = 'BUY' THEN -(COALESCE(amount, price * quantity) + COALESCE(fee, 0) + COALESCE(tax, 0))
                           WHEN UPPER(side) = 'SELL' THEN COALESCE(amount, price * quantity) - COALESCE(fee, 0) - COALESCE(tax, 0)
                           ELSE 0
                       END
                   ) FILTER (WHERE status = 'ACTIVE') AS trade_cash_delta
            FROM account_trades WHERE account_id IN (SELECT id FROM user_accounts) GROUP BY account_id
        ) t ON t.account_id = a.id
        WHERE a.user_id = :user_id AND a.status <> 'DELETED'
        ORDER BY a.id
        """,
        {"user_id": user_id},
    )
    for row in rows:
        raw_by_type = row.pop("cash_by_type", {}) or {}
        manual_cash = sum(
            (signed_cash_flow_amount(flow_type, amount) for flow_type, amount in raw_by_type.items()),
            ZERO,
        )
        trade_delta = _decimal(row.get("trade_cash_delta"))
        row["manual_cash_balance"] = manual_cash
        row["cash_balance"] = manual_cash + trade_delta
    return rows


def list_accounts_with_valuation(user_id: int) -> list[dict[str, Any]]:
    """Return the account-list projection with bounded quote valuation."""

    rows = list_accounts(user_id)
    accounts_with_positions = [
        int(row["id"])
        for row in rows
        if int(row.get("position_count") or 0) > 0
    ]
    valuation_rows: list[dict[str, Any]] = []
    quote_start: date | None = None
    if accounts_with_positions:
        try:
            quote_bound = _valuation_quote_bound()
            quote_start = quote_bound - timedelta(
                days=_VALUATION_MAX_QUOTE_AGE_DAYS
            )
            valuation_rows = _account_valuation_rows(
                user_id,
                accounts_with_positions,
                quote_start=quote_start,
                quote_bound=quote_bound,
            )
        except Exception:
            logger.exception(
                "account list valuation query failed",
                extra={"user_id": user_id},
            )
    valuations_by_account: dict[int, list[dict[str, Any]]] = {}
    for valuation_row in valuation_rows:
        account_id = int(valuation_row["account_id"])
        if account_id in accounts_with_positions:
            valuations_by_account.setdefault(account_id, []).append(valuation_row)
    for row in rows:
        account_id = int(row["id"])
        if int(row.get("position_count") or 0) <= 0:
            row["valuation"] = _empty_account_valuation(row.get("cash_balance"))
        elif not valuation_rows:
            row["valuation"] = _unavailable_account_valuation()
        else:
            assert quote_start is not None
            row["valuation"] = _valuation_for_account(
                row,
                valuations_by_account.get(account_id, []),
                quote_start=quote_start,
            )
    return rows


def assert_account_owned(user_id: int, account_id: int) -> dict[str, Any]:
    account = account_ledger_repository.fetch_account(user_id, account_id)
    if account is None:
        raise LookupError("investment account not found")
    return account.to_dict()


def create_account(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    row = fetch_one_returning(
        """
        INSERT INTO investment_accounts (
            user_id, broker_name, account_name, account_no_masked,
            account_type, currency, status, metadata
        )
        VALUES (
            :user_id, :broker_name, :account_name, :account_no_masked,
            :account_type, :currency, 'ACTIVE', CAST(:metadata AS jsonb)
        )
        RETURNING *
        """,
        {"user_id": user_id, **payload},
    )
    return Account.from_row(row).to_dict() if row else {}


def update_account(user_id: int, account_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {"broker_name", "account_name", "account_no_masked", "account_type", "currency", "status"}
    values = {key: value for key, value in payload.items() if key in allowed and value is not None}
    if not values:
        with session_scope() as session:
            return _owned_account(session, user_id=user_id, account_id=account_id)
    safe_keys = require_columns("investment_accounts", values.keys())
    assignments = ", ".join(f"{key} = :{key}" for key in safe_keys)
    with session_scope() as session:
        _owned_account(session, user_id=user_id, account_id=account_id)
        row = session.execute(
            text(
                f"""
                UPDATE investment_accounts
                SET {assignments}, updated_at = now()
                WHERE id = :account_id AND user_id = :user_id
                RETURNING *
                """
            ),
            {"account_id": account_id, "user_id": user_id, **{key: values[key] for key in safe_keys}},
        ).mappings().one()
        return Account.from_row(row).to_dict()


def list_positions(user_id: int, account_id: int | None = None, *, realtime: bool = True) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"user_id": user_id}
    where = "p.user_id = :user_id AND p.status = 'ACTIVE' AND p.quantity > 0"
    if account_id is not None:
        params["account_id"] = account_id
        where += " AND p.account_id = :account_id"
    with session_scope() as session:
        if account_id is not None:
            _owned_account(session, user_id=user_id, account_id=account_id)
        rows = [
            _position_row(row)
            for row in session.execute(
                text(
                    f"""
                    SELECT p.*, a.account_name,
                           COALESCE(m.name, p.stock_name) AS display_stock_name,
                           m.industry,
                           im1.industry_name AS sw_industry_l1,
                           im2.industry_name AS sw_industry_l2,
                           im3.industry_name AS sw_industry_l3,
                           COALESCE(jsonb_array_length(sca.concepts), 0) AS concept_count,
                           sca.concepts,
                           sca.leadership,
                           COALESCE((sca.leadership->>'is_leader')::boolean, false) AS is_leader,
                           sca.leadership->'leader_concepts' AS leader_concepts
                    FROM account_positions p
                    JOIN investment_accounts a ON a.id = p.account_id
                    LEFT JOIN stock_metadata m ON m.ts_code = p.ts_code
                    -- DM-4 P0: 富化列改读真实源表(stock_metadata 镜像列永空)。
                    -- 概念/龙头来自 stock_concept_attributions;申万三级来自 industry_membership
                    -- (level 1/2/3 = 申万一/二/三级,out_date IS NULL 取当前在册)。
                    LEFT JOIN stock_concept_attributions sca ON sca.ts_code = p.ts_code
                    LEFT JOIN industry_membership im1 ON im1.ts_code = p.ts_code AND im1.level = 1 AND im1.out_date IS NULL
                    LEFT JOIN industry_membership im2 ON im2.ts_code = p.ts_code AND im2.level = 2 AND im2.out_date IS NULL
                    LEFT JOIN industry_membership im3 ON im3.ts_code = p.ts_code AND im3.level = 3 AND im3.out_date IS NULL
                    WHERE {where}
                    ORDER BY p.market_value DESC NULLS LAST, p.ts_code
                    """
                ),
                params,
            ).mappings().all()
        ]

    for row in rows:
        if row.get("display_stock_name"):
            row["stock_name"] = row.pop("display_stock_name")

    quotes: dict[str, dict[str, Any]] = {}
    if realtime and rows:
        try:
            quotes = {
                str(item["ts_code"]): item
                for item in fetch_realtime_quotes(sorted({str(row["ts_code"]) for row in rows}))
                if item.get("ts_code")
            }
        except Exception:
            logger.warning(
                "failed to enrich account positions with realtime quotes user_id=%s account_id=%s ts_codes=%s",
                user_id,
                account_id,
                sorted({str(row["ts_code"]) for row in rows}),
                exc_info=True,
            )
            quotes = {}

    for row in rows:
        quote = quotes.get(str(row["ts_code"]))
        # BE-024 ①(2026-07-17·惊吓级):price 无效(0/None/非正)的 quote 不当 realtime——
        # 原「quote 在即 realtime」使坏价票显现价 0.00/浮亏 -100%(用户面);该票走 stored
        # 回退 latest_price+price_source="stored"(如实·前端标识链 a14acb5 已就位);
        # 只有 price 有效(正数)才标 realtime。
        quote_price = _decimal(quote.get("price")) if quote and quote.get("price") is not None else None
        quote_valid = quote_price is not None and quote_price > 0
        price = quote_price if quote_valid else _decimal(row.get("latest_price"))
        quantity = _decimal(row.get("quantity"))
        avg_cost = _decimal(row.get("avg_cost"))
        market_value = price * quantity
        pnl = (price - avg_cost) * quantity
        row.update(
            {
                "latest_price": price,
                "market_value": market_value,
                "floating_pnl": pnl,
                "floating_pnl_ratio": (price / avg_cost - 1) if avg_cost else None,
                "price_source": "realtime" if quote_valid else "stored",
                "quote_time": quote.get("quote_time") if quote_valid else None,
            }
        )
    return rows


def list_position_ts_codes(user_id: int, account_id: int | None = None) -> list[str]:
    return sorted({str(row["ts_code"]) for row in list_positions(user_id, account_id, realtime=False)})


def account_overview(user_id: int, account_id: int | None = None, *, realtime: bool = True) -> dict[str, Any]:
    accounts = list_accounts(user_id)
    if account_id is not None and not any(int(item["id"]) == account_id for item in accounts):
        raise LookupError("investment account not found")
    selected = [item for item in accounts if account_id is None or int(item["id"]) == account_id]
    positions = list_positions(user_id, account_id, realtime=realtime)
    aggregated: dict[str, dict[str, Any]] = {}
    for row in positions:
        key = str(row["ts_code"])
        item = aggregated.setdefault(
            key,
            {
                "ts_code": key,
                "stock_name": row.get("stock_name"),
                "quantity": ZERO,
                "cost_amount": ZERO,
                "market_value": ZERO,
                "floating_pnl": ZERO,
                "source_accounts": [],
                "latest_price": row.get("latest_price"),
                "price_source": row.get("price_source"),
                "quote_time": row.get("quote_time"),
            },
        )
        quantity = _decimal(row.get("quantity"))
        item["quantity"] += quantity
        item["cost_amount"] += quantity * _decimal(row.get("avg_cost"))
        item["market_value"] += _decimal(row.get("market_value"))
        item["floating_pnl"] += _decimal(row.get("floating_pnl"))
        item["source_accounts"].append({"id": row["account_id"], "name": row["account_name"]})
    for item in aggregated.values():
        item["avg_cost"] = item["cost_amount"] / item["quantity"] if item["quantity"] else ZERO
        item["floating_pnl_ratio"] = item["floating_pnl"] / item["cost_amount"] if item["cost_amount"] else None
        del item["cost_amount"]

    market_value = sum((_decimal(row.get("market_value")) for row in positions), ZERO)
    cash_balance = sum((_decimal(row.get("cash_balance")) for row in selected), ZERO)
    floating_pnl = sum((_decimal(row.get("floating_pnl")) for row in positions), ZERO)
    cost_amount = market_value - floating_pnl

    # ③ today_pnl = Σ持仓量×(最新价−昨收)。昨收一次批量取(ts_code=ANY,消 per-股 N+1);
    #   缺最新价或缺昨收的股跳过、不造 0,coverage 诚实标注实际计入只数。
    codes = [item["ts_code"] for item in aggregated.values()]
    pre_close_quotes = latest_daily_quote_by_codes(codes) if codes else {}
    today_pnl = ZERO
    today_pnl_covered = 0
    for item in aggregated.values():
        latest_price = item.get("latest_price")
        quote = pre_close_quotes.get(item["ts_code"]) or {}
        pre_close = quote.get("pre_close")
        if latest_price is not None and pre_close is not None and item["quantity"]:
            today_pnl += item["quantity"] * (_decimal(latest_price) - _decimal(pre_close))
            today_pnl_covered += 1

    # 组合集中度(下沉自 analysis_overview):按**个股聚合**市值权重算 top1/top3/hhi(多账户同股合并、比 per-position 更准)。
    # 空持仓 / 总市值 0 → None(无集中度、诚实,非造 0)。
    weights = (
        sorted((_decimal(item["market_value"]) / market_value for item in aggregated.values()), reverse=True)
        if market_value
        else []
    )
    top1_weight = weights[0] if weights else None
    top3_weight = sum(weights[:3], ZERO) if weights else None
    hhi = sum((w * w for w in weights), ZERO) if weights else None

    return {
        "scope": "account" if account_id is not None else "all_accounts",
        "account_id": account_id,
        "account_count": len(selected),
        "position_count": len(aggregated),
        "cash_balance": cash_balance,
        "market_value": market_value,
        "total_assets": cash_balance + market_value,
        "floating_pnl": floating_pnl,
        "floating_pnl_ratio": floating_pnl / cost_amount if cost_amount else None,
        "today_pnl": today_pnl if today_pnl_covered else None,
        "today_pnl_coverage": {"covered": today_pnl_covered, "total": len(aggregated)},
        "top1_weight": top1_weight,
        "top3_weight": top3_weight,
        "hhi": hhi,
        "accounts": selected,
        "positions": sorted(aggregated.values(), key=lambda item: item["market_value"], reverse=True),
    }


def account_analysis_overview(
    user_id: int,
    account_id: int | None = None,
    *,
    realtime: bool = True,
) -> dict[str, Any]:
    """Build the legacy analytics shape from the PostgreSQL account authority."""
    overview = account_overview(user_id, account_id, realtime=realtime)
    positions = list_positions(user_id, account_id, realtime=realtime)
    total_value = _decimal(overview["market_value"])
    total_assets = _decimal(overview["total_assets"])
    industry_value: dict[str, Decimal] = {}
    entries: list[dict[str, Any]] = []
    concentration: list[dict[str, Any]] = []
    for row in positions:
        market_value = _decimal(row.get("market_value"))
        industry = row.get("industry") or "UNKNOWN"
        weight = market_value / total_value if total_value else ZERO
        asset_weight = market_value / total_assets if total_assets else ZERO
        entry = {
            **row,
            "industry": industry,
            "weight": weight,
            "asset_weight": asset_weight,
        }
        entries.append(entry)
        concentration.append(
            {
                "ts_code": row["ts_code"],
                "weight": weight,
                "asset_weight": asset_weight,
                "market_value": market_value,
            }
        )
        industry_value[industry] = industry_value.get(industry, ZERO) + market_value

    concentration.sort(key=lambda item: item["weight"], reverse=True)
    cash = _decimal(overview["cash_balance"])
    cash_flows = list_cash_flows(user_id, account_id)
    trade_delta = sum(
        (_decimal(account.get("trade_cash_delta")) for account in overview["accounts"]),
        ZERO,
    )
    cash_summary = summarize_cash_flows(cash_flows, trade_cash_delta=trade_delta)
    return {
        "account_id": account_id,
        "scope": overview["scope"],
        "price_source": "realtime" if any(item.get("price_source") == "realtime" for item in entries) else "stored",
        "quote_time": max([str(item.get("quote_time")) for item in entries if item.get("quote_time")] or [None]),
        "position_count": len(entries),
        "total_market_value": total_value,
        "current_cash": cash,
        "total_assets": total_assets,
        "current_cash_ratio": cash / total_assets if total_assets else ZERO,
        "current_equity_ratio": total_value / total_assets if total_assets else ZERO,
        "cash_flow_summary": cash_summary,
        "asset_allocation": {
            "stock_market_value": total_value,
            "cash": cash,
            "total_assets": total_assets,
            "stock_ratio": total_value / total_assets if total_assets else ZERO,
            "cash_ratio": cash / total_assets if total_assets else ZERO,
        },
        "total_floating_pnl": overview["floating_pnl"],
        "total_floating_pnl_ratio": overview["floating_pnl_ratio"],
        # 集中度已下沉 account_overview(个股聚合口径),此处复用、不重复算。
        "top1_weight": overview["top1_weight"],
        "top3_weight": overview["top3_weight"],
        "hhi": overview["hhi"],
        "concentration": concentration,
        "industry_exposure": sorted(
            [
                {
                    "industry": industry,
                    "market_value": value,
                    "weight": value / total_value if total_value else ZERO,
                    "asset_weight": value / total_assets if total_assets else ZERO,
                }
                for industry, value in industry_value.items()
            ],
            key=lambda item: item["weight"],
            reverse=True,
        ),
        "positions": entries,
    }


def list_trades(
    user_id: int,
    account_id: int | None = None,
    *,
    include_reverted: bool = False,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"user_id": user_id}
    clause = ""
    if account_id is not None:
        params["account_id"] = account_id
        clause = "AND t.account_id = :account_id"
    with session_scope() as session:
        if account_id is not None:
            _owned_account(session, user_id=user_id, account_id=account_id)
        status_clause = (
            "t.status IN ('ACTIVE', 'REVERTED')"
            if include_reverted
            else "t.status = 'ACTIVE'"
        )
        rows = session.execute(
            text(
                f"""
                SELECT t.*, a.account_name
                FROM account_trades t
                JOIN investment_accounts a ON a.id = t.account_id
                WHERE t.user_id = :user_id AND {status_clause} {clause}
                ORDER BY t.trade_date DESC, t.trade_time DESC NULLS LAST, t.id DESC
                """
            ),
            params,
        ).mappings().all()
    return [
        project_account_trade(
            Trade.from_row(row).to_dict(),
            account_name=str(row["account_name"]),
        )
        for row in rows
    ]


def _fingerprint(user_id: int, account_id: int, payload: dict[str, Any]) -> str:
    # ST-1:委托 trade_write 唯一指纹实现;ST-2(修复车D):改先归一后哈希——原用原始 payload
    # 哈希,与 import 先归一后哈希两径指纹必不同,导入去重对手动录入行失明;存量指纹兼容归 Codex P-23
    return normalized_trade_fingerprint(user_id, account_id, payload)


def create_trade(user_id: int, account_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    side = str(payload["side"]).upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError("side must be BUY or SELL")
    price = _decimal(payload["price"])
    quantity = _decimal(payload["quantity"])
    amount = validate_trade_amount(
        price=price,
        quantity=quantity,
        amount=payload.get("amount"),
        tolerance_ratio=get_settings().account_trade_amount_tolerance_ratio,
    )
    fingerprint = _fingerprint(user_id, account_id, payload)
    with session_scope() as session:
        account = _owned_account(
            session,
            user_id=user_id,
            account_id=account_id,
            for_update=True,
        )
        if side == "SELL":
            available_quantity = _available_quantity_for_update(
                session,
                user_id=user_id,
                account_id=account_id,
                ts_code=str(payload["ts_code"]),
            )
            validate_sell_quantity(
                requested_quantity=quantity,
                available_quantity=available_quantity,
            )
        # ST-1:INSERT 走 trade_write 唯一写口(手工路径 import_batch_id=None=原省列默认 NULL)
        row = insert_account_trade(
            session,
            user_id=user_id,
            account_id=account_id,
            values={
                **payload,
                "side": side,
                "price": price,
                "quantity": quantity,
                "amount": amount,
                "fee": _decimal(payload.get("fee")),
                "tax": _decimal(payload.get("tax")),
            },
            source=payload.get("source") or "MANUAL",
            fingerprint=fingerprint,
        )
        _recalculate_account(session, user_id=user_id, account_id=account_id)
        return project_account_trade(
            Trade.from_row(row).to_dict(),
            account_name=str(account.get("account_name") or ""),
        )


def revert_manual_trade(
    user_id: int,
    account_id: int,
    trade_id: int,
    *,
    reason: str,
) -> dict[str, Any]:
    normalized_reason = str(reason).strip()
    if not 1 <= len(normalized_reason) <= 500:
        raise ValueError("reason must contain 1 to 500 characters")
    with session_scope() as session:
        account = _owned_account(
            session,
            user_id=user_id,
            account_id=account_id,
            for_update=True,
        )
        trade = session.execute(
            text(
                """
                SELECT *
                FROM account_trades
                WHERE id = :trade_id
                  AND user_id = :user_id
                  AND account_id = :account_id
                FOR UPDATE
                """
            ),
            {
                "trade_id": trade_id,
                "user_id": user_id,
                "account_id": account_id,
            },
        ).mappings().one_or_none()
        if trade is None:
            raise LookupError("account trade not found")
        current = dict(trade)
        if current.get("import_batch_id") is not None:
            raise ImportedTradeRequiresBatchRevert(
                "imported trade requires batch revert"
            )
        if str(current.get("source") or "").upper() not in MANUAL_TRADE_SOURCES:
            raise ManualTradeRevertNotAllowed(
                "only manual trades support per-trade revert"
            )
        if str(current.get("status") or "") == "REVERTED":
            return {
                "trade": project_account_trade(
                    Trade.from_row(current).to_dict(),
                    account_name=str(account.get("account_name") or ""),
                ),
                "reverted": False,
                "recalculation": None,
            }
        if str(current.get("status") or "") != "ACTIVE":
            raise ManualTradeRevertNotAllowed("trade status cannot be reverted")
        reverted = write_revert_manual_trade(
            session,
            trade_id=trade_id,
            user_id=user_id,
            account_id=account_id,
            reason=normalized_reason,
        )
        if reverted is None:
            raise RuntimeError("manual trade revert lost its account lock")
        recalculation = _recalculate_account(
            session,
            user_id=user_id,
            account_id=account_id,
        )
        return {
            "trade": project_account_trade(
                Trade.from_row(reverted).to_dict(),
                account_name=str(account.get("account_name") or ""),
            ),
            "reverted": True,
            "recalculation": recalculation,
        }


def _available_quantity_for_update(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    ts_code: str,
) -> Decimal:
    value = session.execute(
        text(
            """
            SELECT available_quantity
            FROM account_positions
            WHERE user_id = :user_id
              AND account_id = :account_id
              AND ts_code = :ts_code
              AND status = 'ACTIVE'
            FOR UPDATE
            """
        ),
        {
            "user_id": user_id,
            "account_id": account_id,
            "ts_code": ts_code,
        },
    ).scalar_one_or_none()
    return _decimal(value)


def list_cash_flows(user_id: int, account_id: int | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"user_id": user_id}
    clause = ""
    if account_id is not None:
        params["account_id"] = account_id
        clause = "AND c.account_id = :account_id"
    with session_scope() as session:
        if account_id is not None:
            _owned_account(session, user_id=user_id, account_id=account_id)
        rows = session.execute(
            text(
                f"""
                SELECT c.*, a.account_name
                FROM account_cash_flows c
                JOIN investment_accounts a ON a.id = c.account_id
                WHERE c.user_id = :user_id AND c.status = 'ACTIVE' {clause}
                ORDER BY c.flow_date DESC, c.id DESC
                """
            ),
            params,
        ).mappings().all()
    # facade: typed CashFlow per base row, account_name (join) re-attached unchanged.
    return [{**CashFlow.from_row(row).to_dict(), "account_name": row["account_name"]} for row in rows]


def create_cash_flow(user_id: int, account_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    with session_scope() as session:
        _owned_account(session, user_id=user_id, account_id=account_id)
        row = session.execute(
            text(
                """
                INSERT INTO account_cash_flows (
                    user_id, account_id, flow_type, flow_date, amount, currency,
                    ts_code, note, source, status
                )
                VALUES (
                    :user_id, :account_id, :flow_type, :flow_date, :amount, :currency,
                    :ts_code, :note, :source, 'ACTIVE'
                )
                RETURNING *
                """
            ),
            {"user_id": user_id, "account_id": account_id, **payload},
        ).mappings().one()
        return CashFlow.from_row(row).to_dict()


def list_reviews(user_id: int, account_id: int | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"user_id": user_id}
    clause = ""
    if account_id is not None:
        params["account_id"] = account_id
        clause = "AND r.account_id = :account_id"
    with session_scope() as session:
        if account_id is not None:
            _owned_account(session, user_id=user_id, account_id=account_id)
        rows = session.execute(
            text(
                f"""
                SELECT r.*, a.account_name, t.side, t.price, t.quantity,
                       t.reason, t.confidence_score, t.emotion_score
                FROM account_trade_reviews r
                JOIN investment_accounts a ON a.id = r.account_id
                LEFT JOIN account_trades t ON t.id = r.trade_id
                WHERE r.user_id = :user_id {clause}
                ORDER BY r.review_date DESC, r.id DESC
                """
            ),
            params,
        ).mappings().all()
    return [dict(row) for row in rows]


def list_reviews_page(
    user_id: int,
    account_id: int | None = None,
    *,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    page_limit = int(limit)
    if page_limit < 1 or page_limit > 100:
        raise ValueError("review page limit must be between 1 and 100")
    account_clause = "AND r.account_id = :account_id" if account_id is not None else ""
    params: dict[str, Any] = {"user_id": int(user_id), "account_id": account_id}

    with session_scope() as session:
        if account_id is not None:
            _owned_account(session, user_id=user_id, account_id=account_id)
        decoded = (
            decode_review_cursor(cursor, user_id=user_id, account_id=account_id)
            if cursor
            else None
        )
        if decoded is None:
            snapshot = session.execute(
                text(
                    f"""
                    SELECT COALESCE(MAX(r.id), 0) AS snapshot_max_id,
                           COUNT(*) AS snapshot_total
                    FROM account_trade_reviews r
                    WHERE r.user_id = :user_id {account_clause}
                    """
                ),
                params,
            ).mappings().one()
            snapshot_max_id = int(snapshot["snapshot_max_id"] or 0)
            snapshot_total = int(snapshot["snapshot_total"] or 0)
        else:
            snapshot_max_id = int(decoded["snapshot_max_id"])
            snapshot_total = int(decoded["snapshot_total"])

        keyset_clause = ""
        if decoded is not None:
            keyset_clause = """
                AND (
                    r.review_date < CAST(:last_review_date AS date)
                    OR (
                        r.review_date = CAST(:last_review_date AS date)
                        AND r.id < :last_id
                    )
                )
            """
            params["last_review_date"] = decoded["last_review_date"]
            params["last_id"] = int(decoded["last_id"])
        params["snapshot_max_id"] = snapshot_max_id
        params["page_limit"] = page_limit + 1
        rows = session.execute(
            text(
                f"""
                WITH page_reviews AS MATERIALIZED (
                    SELECT r.*
                    FROM account_trade_reviews r
                    WHERE r.user_id = :user_id
                      {account_clause}
                      AND r.id <= :snapshot_max_id
                      {keyset_clause}
                    ORDER BY r.review_date DESC, r.id DESC
                    LIMIT :page_limit
                )
                SELECT r.*, a.account_name, t.side, t.price, t.quantity,
                       t.reason, t.confidence_score, t.emotion_score
                FROM page_reviews r
                JOIN investment_accounts a
                  ON a.id = r.account_id AND a.user_id = :user_id
                LEFT JOIN account_trades t
                  ON t.id = r.trade_id AND t.user_id = :user_id
                ORDER BY r.review_date DESC, r.id DESC
                """
            ),
            params,
        ).mappings().all()

    has_more = len(rows) > page_limit
    items = [dict(row) for row in rows[:page_limit]]
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = encode_review_cursor(
            user_id=user_id,
            account_id=account_id,
            snapshot_max_id=snapshot_max_id,
            snapshot_total=snapshot_total,
            last_review_date=last["review_date"],
            last_id=int(last["id"]),
        )
    return {
        "items": items,
        "total": snapshot_total,
        "limit": page_limit,
        "has_more": has_more,
        "next_cursor": next_cursor,
    }


def _recalculate_account(session: Any, *, user_id: int, account_id: int) -> dict[str, int]:
    trades = session.execute(
        text(
            """
            SELECT * FROM account_trades
            WHERE user_id = :user_id AND account_id = :account_id AND status = 'ACTIVE'
            ORDER BY trade_date, trade_time NULLS FIRST, id
            """
        ),
        {"user_id": user_id, "account_id": account_id},
    ).mappings().all()
    positions = replay_account_positions([dict(trade) for trade in trades])

    session.execute(
        text(
            """
            UPDATE account_positions
            SET status = 'CLOSED', quantity = 0, available_quantity = 0,
                market_value = 0, floating_pnl = 0, realized_pnl = 0, updated_at = now()
            WHERE user_id = :user_id AND account_id = :account_id
            """
        ),
        {"user_id": user_id, "account_id": account_id},
    )
    active = 0
    for ts_code, item in positions.items():
        is_active = item["quantity"] > 0
        if is_active:
            active += 1
        average = item["cost"] / item["quantity"] if is_active else ZERO
        session.execute(
            text(
                """
                INSERT INTO account_positions (
                    user_id, account_id, ts_code, stock_name, quantity,
                    available_quantity, avg_cost, realized_pnl, status
                )
                VALUES (
                    :user_id, :account_id, :ts_code, :stock_name, :quantity,
                    :available_quantity, :avg_cost, :realized_pnl, :status
                )
                ON CONFLICT (account_id, ts_code) DO UPDATE SET
                    user_id = EXCLUDED.user_id, stock_name = EXCLUDED.stock_name,
                    quantity = EXCLUDED.quantity, available_quantity = EXCLUDED.available_quantity,
                    avg_cost = EXCLUDED.avg_cost, realized_pnl = EXCLUDED.realized_pnl,
                    status = EXCLUDED.status, updated_at = now()
                """
            ),
            {
                "user_id": user_id,
                "account_id": account_id,
                "ts_code": ts_code,
                "stock_name": item["stock_name"],
                "quantity": item["quantity"],
                "available_quantity": item["quantity"] if is_active else ZERO,
                "avg_cost": average,
                "realized_pnl": item["realized_pnl"],
                "status": "ACTIVE" if is_active else "CLOSED",
            },
        )
    return {"trades_replayed": len(trades), "positions_active": active}


def recalculate_account_in_session(
    session: Any,
    *,
    user_id: int,
    account_id: int,
) -> dict[str, int]:
    """Replay one account without opening or committing a second transaction."""

    return _recalculate_account(
        session,
        user_id=user_id,
        account_id=account_id,
    )


def recalculate_positions(user_id: int, account_id: int | None = None) -> dict[str, int]:
    with session_scope() as session:
        if account_id is not None:
            _owned_account(session, user_id=user_id, account_id=account_id)
            account_ids = [account_id]
        else:
            account_ids = [
                int(value)
                for value in session.execute(
                    text("SELECT id FROM investment_accounts WHERE user_id = :user_id AND status = 'ACTIVE'"),
                    {"user_id": user_id},
                ).scalars().all()
            ]
        totals = {"accounts": len(account_ids), "trades_replayed": 0, "positions_active": 0}
        for current_id in account_ids:
            result = _recalculate_account(session, user_id=user_id, account_id=current_id)
            totals["trades_replayed"] += result["trades_replayed"]
            totals["positions_active"] += result["positions_active"]
        return totals
