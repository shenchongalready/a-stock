from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from math import sqrt
from statistics import mean, pstdev
from typing import Any

from sqlalchemy import text

from src.config import scoring_constants as scoring
from src.infrastructure.postgres import fetch_all, fetch_one, session_scope
from src.infrastructure.sql_identifiers import require_columns
from src.repositories.timescale_store import TimescaleHistoricalStore
from src.services.account import account_workspace_service


ZERO = Decimal("0")
_TIMESCALE_STORE = TimescaleHistoricalStore()


def _decimal(value: Any) -> Decimal:
    return ZERO if value is None else Decimal(str(value))

def _config_decimal(value: int | float) -> Decimal:
    return Decimal(str(value))

def _json(value: dict[str, Any] | None) -> str:
    return json.dumps(value or {}, ensure_ascii=False, default=_json_default)

def _json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    return str(value)

def _owned_portfolio(session: Any, *, user_id: int, portfolio_id: int) -> dict[str, Any]:
    row = session.execute(
        text(
            """
            SELECT p.*, a.account_name AS source_account_name
            FROM research_portfolios p
            LEFT JOIN investment_accounts a
              ON a.id = p.source_account_id AND a.user_id = p.user_id
            WHERE p.id = :portfolio_id AND p.user_id = :user_id
            """
        ),
        {"portfolio_id": portfolio_id, "user_id": user_id},
    ).mappings().one_or_none()
    if row is None:
        raise LookupError("research portfolio not found")
    return dict(row)

def _active_user_by_identifier(session: Any, identifier: str) -> dict[str, Any]:
    value = str(identifier or "").strip()
    if not value:
        raise ValueError("username_or_email is required")
    row = session.execute(
        text(
            """
            SELECT id, username, display_name, email, role, status
            FROM app_users
            WHERE status = 'ACTIVE'
              AND (lower(username) = lower(:identifier) OR lower(COALESCE(email, '')) = lower(:identifier))
            """
        ),
        {"identifier": value},
    ).mappings().one_or_none()
    if row is None:
        raise LookupError("target user not found")
    return dict(row)

def _active_share_for_user(session: Any, *, user_id: int, portfolio_id: int) -> dict[str, Any] | None:
    row = session.execute(
        text(
            """
            SELECT s.*, p.name AS portfolio_name, p.portfolio_type, p.benchmark,
                   p.currency, p.description, p.constraints, p.metadata,
                   u.username AS owner_username, u.display_name AS owner_display_name
            FROM research_portfolio_shares s
            JOIN research_portfolios p ON p.id = s.portfolio_id
            JOIN app_users u ON u.id = s.owner_user_id
            WHERE s.shared_with_user_id = :user_id
              AND s.portfolio_id = :portfolio_id
              AND s.status = 'ACTIVE'
              AND p.status <> 'ARCHIVED'
            """
        ),
        {"user_id": user_id, "portfolio_id": portfolio_id},
    ).mappings().one_or_none()
    return dict(row) if row else None

def _share_row(session: Any, *, owner_user_id: int, share_id: int) -> dict[str, Any]:
    row = session.execute(
        text(
            """
            SELECT s.*, p.name AS portfolio_name,
                   u.username AS shared_with_username,
                   u.display_name AS shared_with_display_name,
                   u.email AS shared_with_email
            FROM research_portfolio_shares s
            JOIN research_portfolios p ON p.id = s.portfolio_id
            JOIN app_users u ON u.id = s.shared_with_user_id
            WHERE s.id = :share_id AND s.owner_user_id = :owner_user_id
            """
        ),
        {"share_id": share_id, "owner_user_id": owner_user_id},
    ).mappings().one_or_none()
    if row is None:
        raise LookupError("research portfolio share not found")
    return dict(row)

__all__ = [name for name in globals() if not name.startswith("__")]
