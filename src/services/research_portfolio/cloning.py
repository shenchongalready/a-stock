from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403
from src.services.research_portfolio.mutations import (
    _create_research_portfolio_in_session,
    _upsert_research_position_in_session,
)
from src.services.research_portfolio.queries import get_research_portfolio


def copy_research_portfolio(
    user_id: int,
    portfolio_id: int,
    *,
    name: str | None = None,
    source_share_id: int | None = None,
) -> dict[str, Any]:
    with session_scope() as session:
        owned = None
        try:
            owned = _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
        except LookupError:
            owned = None
        share = None
        if owned is None:
            share = _active_share_for_user(session, user_id=user_id, portfolio_id=portfolio_id)
            if share is None:
                raise LookupError("research portfolio not found or not shared with you")
            if source_share_id is not None and int(share["id"]) != int(source_share_id):
                raise LookupError("research portfolio share not found")
            source = _portfolio_for_copy(session, portfolio_id=portfolio_id)
        else:
            source = owned
        positions = [
            dict(row)
            for row in session.execute(
                # tenant-ok: owned/shared portfolio access is verified before copying child positions.
                text(
                    """
                    SELECT *
                    FROM research_portfolio_positions
                    WHERE portfolio_id = :portfolio_id
                    ORDER BY target_weight DESC, ts_code
                    """
                ),
                {"portfolio_id": portfolio_id},
            ).mappings().all()
        ]
        new_name = name or f"{source['name']} 副本"
        portfolio = _create_research_portfolio_in_session(
            session,
            user_id,
            {
                "name": new_name,
                "portfolio_type": source.get("portfolio_type") or "TARGET",
                "source_account_id": None,
                "benchmark": source.get("benchmark"),
                "currency": source.get("currency") or "CNY",
                "description": source.get("description"),
                "constraints": source.get("constraints") or {},
                "metadata": {
                    **(source.get("metadata") or {}),
                    "copied_from_portfolio_id": portfolio_id,
                    "copied_from_owner_user_id": source.get("user_id"),
                    "copied_from_share_id": source_share_id,
                },
            },
        )
        for row in positions:
            _upsert_research_position_in_session(
                session,
                user_id,
                int(portfolio["id"]),
                {
                    "ts_code": row["ts_code"],
                    "stock_name": row.get("stock_name"),
                    "target_weight": row.get("target_weight"),
                    "quantity": row.get("quantity"),
                    "avg_cost": row.get("avg_cost"),
                    "snapshot_price": row.get("snapshot_price"),
                    "market_value": row.get("market_value"),
                    "note": row.get("note"),
                    "source": "COPIED",
                    "metadata": {
                        **(row.get("metadata") or {}),
                        "copied_from_position_id": row.get("id"),
                        "copied_from_portfolio_id": portfolio_id,
                    },
                },
            )
        new_portfolio_id = int(portfolio["id"])
    result = get_research_portfolio(user_id, new_portfolio_id)
    result["copied_positions"] = len(positions)
    return result

def copy_shared_research_portfolio(user_id: int, share_id: int, *, name: str | None = None) -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT *
        FROM research_portfolio_shares
        WHERE id = :share_id
          AND shared_with_user_id = :user_id
          AND status = 'ACTIVE'
        """,
        {"share_id": share_id, "user_id": user_id},
    )
    if row is None:
        raise LookupError("research portfolio share not found")
    return copy_research_portfolio(
        user_id,
        int(row["portfolio_id"]),
        name=name,
        source_share_id=share_id,
    )

def _portfolio_for_copy(session: Any, *, portfolio_id: int) -> dict[str, Any]:
    row = session.execute(
        # tenant-ok: caller verified owned portfolio or active share before loading source portfolio.
        text(
            """
            SELECT *
            FROM research_portfolios
            WHERE id = :portfolio_id AND status <> 'ARCHIVED'
            """
        ),
        {"portfolio_id": portfolio_id},
    ).mappings().one_or_none()
    if row is None:
        raise LookupError("research portfolio not found")
    return dict(row)

def create_snapshot_from_account(
    user_id: int,
    *,
    account_id: int | None,
    name: str,
    benchmark: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    overview = account_workspace_service.account_overview(user_id, account_id, realtime=True)
    positions = overview["positions"]
    with session_scope() as session:
        portfolio = _create_research_portfolio_in_session(
            session,
            user_id,
            {
                "name": name,
                "portfolio_type": "SNAPSHOT",
                "source_account_id": account_id,
                "benchmark": benchmark,
                "currency": "CNY",
                "description": description,
                "metadata": {
                    "source": "account_snapshot",
                    "account_scope": overview["scope"],
                    "account_id": account_id,
                    "total_assets": str(overview["total_assets"]),
                    "market_value": str(overview["market_value"]),
                },
            },
        )
        total_assets = _decimal(overview["total_assets"])
        for row in positions:
            market_value = _decimal(row.get("market_value"))
            _upsert_research_position_in_session(
                session,
                user_id,
                int(portfolio["id"]),
                {
                    "ts_code": row["ts_code"],
                    "stock_name": row.get("stock_name"),
                    "target_weight": market_value / total_assets if total_assets else ZERO,
                    "quantity": row.get("quantity"),
                    "avg_cost": row.get("avg_cost"),
                    "snapshot_price": row.get("latest_price"),
                    "market_value": market_value,
                    "source": "ACCOUNT_SNAPSHOT",
                    "metadata": {
                        "source_account_id": account_id,
                        "price_source": row.get("price_source"),
                        "quote_time": row.get("quote_time"),
                    },
                },
            )
        new_portfolio_id = int(portfolio["id"])
    return get_research_portfolio(user_id, new_portfolio_id)

def create_target_from_position_suggestions(
    user_id: int,
    *,
    account_id: int | None,
    name: str,
    benchmark: str | None = None,
    description: str | None = None,
    target_mode: str = "HIGH",
) -> dict[str, Any]:
    from src.services.portfolio.portfolio_risk_service import analyze_portfolio_risk_exposure
    from src.services.portfolio.position_sizing_service import generate_position_suggestions

    overview = account_workspace_service.account_analysis_overview(user_id, account_id, realtime=True)
    exposure = analyze_portfolio_risk_exposure(realtime=True, overview=overview)
    sizing = generate_position_suggestions(realtime=True, exposure=exposure)
    mode = str(target_mode or "HIGH").upper()
    with session_scope() as session:
        portfolio = _create_research_portfolio_in_session(
            session,
            user_id,
            {
                "name": name,
                "portfolio_type": "TARGET",
                "source_account_id": account_id,
                "benchmark": benchmark,
                "currency": "CNY",
                "description": description or "由仓位建议引擎生成的目标组合。",
                "constraints": {
                    "cash_ratio_target": sizing.get("suggested_cash_ratio"),
                    "max_single_weight": sizing.get("max_single_weight"),
                    "max_industry_weight": sizing.get("max_industry_weight"),
                    "max_drawdown_budget": sizing.get("max_drawdown_budget"),
                    "min_trade_amount": 0,
                },
                "metadata": {
                    "source": "position_suggestions",
                    "target_mode": mode,
                    "account_id": account_id,
                    "market_phase": sizing.get("market_phase"),
                    "market_regime_label": sizing.get("market_regime_label"),
                    "risk_off": sizing.get("risk_off"),
                    "summary": sizing.get("summary"),
                    "cash": sizing.get("cash"),
                },
            },
        )
        portfolio_id = int(portfolio["id"])
        saved = 0
        for suggestion in sizing.get("suggestions") or []:
            ts_code = suggestion.get("ts_code")
            if not ts_code:
                continue
            target_weight = _suggestion_target_weight(suggestion, mode)
            if target_weight <= 0:
                continue
            _upsert_research_position_in_session(
                session,
                user_id,
                portfolio_id,
                {
                    "ts_code": ts_code,
                    "stock_name": suggestion.get("stock_name"),
                    "target_weight": target_weight,
                    "source": "POSITION_SUGGESTION",
                    "note": suggestion.get("action_label"),
                    "metadata": {
                        "action": suggestion.get("action"),
                        "action_label": suggestion.get("action_label"),
                        "current_weight": suggestion.get("current_weight"),
                        "target_weight_low": suggestion.get("target_weight_low"),
                        "target_weight_high": suggestion.get("target_weight_high"),
                        "composite_score": suggestion.get("composite_score"),
                        "key_reasons": suggestion.get("key_reasons") or [],
                        "risk_notes": suggestion.get("risk_notes") or [],
                        "risk_budget": suggestion.get("risk_budget") or {},
                    },
                },
            )
            saved += 1
    result = get_research_portfolio(user_id, portfolio_id)
    result["source_suggestions"] = {
        "saved_positions": saved,
        "summary": sizing.get("summary"),
        "cash": sizing.get("cash"),
        "policy": sizing.get("policy"),
    }
    return result

__all__ = ['copy_research_portfolio', 'copy_shared_research_portfolio', '_portfolio_for_copy', 'create_snapshot_from_account', 'create_target_from_position_suggestions']
