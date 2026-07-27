from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403
def list_research_portfolios(user_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT p.*, a.account_name AS source_account_name,
               COALESCE(pos.position_count, 0) AS position_count,
               COALESCE(pos.total_target_weight, 0) AS total_target_weight,
               COALESCE(pos.total_market_value, 0) AS total_market_value
        FROM research_portfolios p
        LEFT JOIN investment_accounts a
          ON a.id = p.source_account_id AND a.user_id = p.user_id
        LEFT JOIN (
            SELECT portfolio_id,
                   COUNT(*) AS position_count,
                   SUM(target_weight) AS total_target_weight,
                   SUM(market_value) AS total_market_value
            FROM research_portfolio_positions
            GROUP BY portfolio_id
        ) pos ON pos.portfolio_id = p.id
        WHERE p.user_id = :user_id AND p.status <> 'ARCHIVED'
        ORDER BY p.updated_at DESC, p.id DESC
        """,
        {"user_id": user_id},
    )

def list_shared_with_me(user_id: int) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT s.*, p.name AS portfolio_name, p.portfolio_type, p.benchmark,
               p.currency, p.description, p.updated_at AS portfolio_updated_at,
               u.username AS owner_username, u.display_name AS owner_display_name,
               COALESCE(pos.position_count, 0) AS position_count,
               COALESCE(pos.total_target_weight, 0) AS total_target_weight
        FROM research_portfolio_shares s
        JOIN research_portfolios p ON p.id = s.portfolio_id
        JOIN app_users u ON u.id = s.owner_user_id
        LEFT JOIN (
            SELECT portfolio_id,
                   COUNT(*) AS position_count,
                   SUM(target_weight) AS total_target_weight
            FROM research_portfolio_positions
            GROUP BY portfolio_id
        ) pos ON pos.portfolio_id = p.id
        WHERE s.shared_with_user_id = :user_id
          AND s.status = 'ACTIVE'
          AND p.status <> 'ARCHIVED'
        ORDER BY s.updated_at DESC, s.id DESC
        """,
        {"user_id": user_id},
    )

def list_portfolio_shares(user_id: int, portfolio_id: int) -> list[dict[str, Any]]:
    with session_scope() as session:
        _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
        rows = session.execute(
            text(
                """
                SELECT s.*, u.username AS shared_with_username,
                       u.display_name AS shared_with_display_name,
                       u.email AS shared_with_email
                FROM research_portfolio_shares s
                JOIN app_users u ON u.id = s.shared_with_user_id
                WHERE s.owner_user_id = :user_id
                  AND s.portfolio_id = :portfolio_id
                  AND s.status = 'ACTIVE'
                ORDER BY s.updated_at DESC, s.id DESC
                """
            ),
            {"user_id": user_id, "portfolio_id": portfolio_id},
        ).mappings().all()
    return [dict(row) for row in rows]

def list_research_positions(user_id: int, portfolio_id: int) -> list[dict[str, Any]]:
    with session_scope() as session:
        _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
        rows = session.execute(
            text(
                """
                SELECT *
                FROM research_portfolio_positions
                WHERE user_id = :user_id AND portfolio_id = :portfolio_id
                ORDER BY target_weight DESC, market_value DESC NULLS LAST, ts_code
                """
            ),
            {"user_id": user_id, "portfolio_id": portfolio_id},
        ).mappings().all()
    return [dict(row) for row in rows]

def get_research_portfolio(user_id: int, portfolio_id: int) -> dict[str, Any]:
    with session_scope() as session:
        portfolio = _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
    portfolio["positions"] = list_research_positions(user_id, portfolio_id)
    return portfolio

__all__ = ['list_research_portfolios', 'list_shared_with_me', 'list_portfolio_shares', 'list_research_positions', 'get_research_portfolio']
