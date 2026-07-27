from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403


def create_research_portfolio(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    with session_scope() as session:
        return _create_research_portfolio_in_session(session, user_id, payload)


def _create_research_portfolio_in_session(
    session: Any,
    user_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    portfolio_type = str(payload.get("portfolio_type") or "TARGET").upper()
    if portfolio_type not in {"TARGET", "SIMULATION", "SNAPSHOT"}:
        raise ValueError("portfolio_type must be TARGET, SIMULATION or SNAPSHOT")
    source_account_id = payload.get("source_account_id")
    if source_account_id is not None:
        account_workspace_service._owned_account(session, user_id=user_id, account_id=int(source_account_id))
    row = session.execute(
        text(
            """
            INSERT INTO research_portfolios (
                user_id, name, portfolio_type, source_account_id, benchmark,
                currency, description, constraints, metadata, status
            )
            VALUES (
                :user_id, :name, :portfolio_type, :source_account_id, :benchmark,
                :currency, :description, CAST(:constraints AS jsonb), CAST(:metadata AS jsonb), 'ACTIVE'
            )
            RETURNING *
            """
        ),
        {
            "user_id": user_id,
            "name": payload["name"],
            "portfolio_type": portfolio_type,
            "source_account_id": source_account_id,
            "benchmark": payload.get("benchmark"),
            "currency": payload.get("currency") or "CNY",
            "description": payload.get("description"),
            "constraints": _json(payload.get("constraints")),
            "metadata": _json(payload.get("metadata")),
        },
    ).mappings().one()
    return dict(row)

def update_research_portfolio(user_id: int, portfolio_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {"name", "benchmark", "currency", "description", "constraints", "status"}
    values = {key: value for key, value in payload.items() if key in allowed and value is not None}
    if "status" in values:
        values["status"] = str(values["status"]).upper()
        if values["status"] not in {"ACTIVE", "ARCHIVED"}:
            raise ValueError("status must be ACTIVE or ARCHIVED")
    if "constraints" in values:
        values["constraints"] = _json(values["constraints"])
    if not values:
        with session_scope() as session:
            return _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)

    safe_keys = require_columns("research_portfolios", values.keys())
    assignments = []
    params: dict[str, Any] = {"portfolio_id": portfolio_id, "user_id": user_id}
    for key in safe_keys:
        value = values[key]
        if key == "constraints":
            assignments.append("constraints = CAST(:constraints AS jsonb)")
        else:
            assignments.append(f"{key} = :{key}")
        params[key] = value
    with session_scope() as session:
        _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
        row = session.execute(
            text(
                f"""
                UPDATE research_portfolios
                SET {", ".join(assignments)}, updated_at = now()
                WHERE id = :portfolio_id AND user_id = :user_id
                RETURNING *
                """
            ),
            params,
        ).mappings().one()
    return dict(row)

def upsert_research_position(user_id: int, portfolio_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    with session_scope() as session:
        return _upsert_research_position_in_session(session, user_id, portfolio_id, payload)


def _upsert_research_position_in_session(
    session: Any,
    user_id: int,
    portfolio_id: int,
    payload: dict[str, Any],
) -> dict[str, Any]:
    _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
    row = session.execute(
        text(
            """
            INSERT INTO research_portfolio_positions (
                portfolio_id, user_id, ts_code, stock_name, target_weight,
                quantity, avg_cost, snapshot_price, market_value, note, source, metadata
            )
            VALUES (
                :portfolio_id, :user_id, :ts_code, :stock_name, :target_weight,
                :quantity, :avg_cost, :snapshot_price, :market_value, :note, :source,
                CAST(:metadata AS jsonb)
            )
            ON CONFLICT (portfolio_id, ts_code) DO UPDATE SET
                stock_name = EXCLUDED.stock_name,
                target_weight = EXCLUDED.target_weight,
                quantity = EXCLUDED.quantity,
                avg_cost = EXCLUDED.avg_cost,
                snapshot_price = EXCLUDED.snapshot_price,
                market_value = EXCLUDED.market_value,
                note = EXCLUDED.note,
                source = EXCLUDED.source,
                metadata = EXCLUDED.metadata,
                updated_at = now()
            RETURNING *
            """
        ),
        {
            "portfolio_id": portfolio_id,
            "user_id": user_id,
            "ts_code": str(payload["ts_code"]).upper(),
            "stock_name": payload.get("stock_name"),
            "target_weight": _decimal(payload.get("target_weight")),
            "quantity": payload.get("quantity"),
            "avg_cost": payload.get("avg_cost"),
            "snapshot_price": payload.get("snapshot_price"),
            "market_value": payload.get("market_value"),
            "note": payload.get("note"),
            "source": payload.get("source") or "MANUAL",
            "metadata": _json(payload.get("metadata")),
        },
    ).mappings().one()
    # tenant-ok: parent portfolio ownership was asserted before touching its timestamp.
    session.execute(
        text("UPDATE research_portfolios SET updated_at = now() WHERE id = :portfolio_id"),
        {"portfolio_id": portfolio_id},
    )
    return dict(row)

def bulk_upsert_research_positions(
    user_id: int,
    portfolio_id: int,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    with session_scope() as session:
        saved = [
            _upsert_research_position_in_session(session, user_id, portfolio_id, row)
            for row in rows
        ]
    return {"saved": len(saved), "positions": saved}

def delete_research_position(user_id: int, portfolio_id: int, ts_code: str) -> dict[str, Any]:
    with session_scope() as session:
        _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
        deleted = session.execute(
            text(
                """
                DELETE FROM research_portfolio_positions
                WHERE user_id = :user_id AND portfolio_id = :portfolio_id AND ts_code = :ts_code
                RETURNING id
                """
            ),
            {"user_id": user_id, "portfolio_id": portfolio_id, "ts_code": ts_code.upper()},
        ).scalar_one_or_none()
        # tenant-ok: parent portfolio ownership was asserted before touching its timestamp.
        session.execute(
            text("UPDATE research_portfolios SET updated_at = now() WHERE id = :portfolio_id"),
            {"portfolio_id": portfolio_id},
        )
    if deleted is None:
        raise LookupError("research portfolio position not found")
    return {"deleted": True, "id": deleted}

def archive_research_portfolio(user_id: int, portfolio_id: int) -> dict[str, Any]:
    return update_research_portfolio(user_id, portfolio_id, {"status": "ARCHIVED"})

def delete_research_portfolio(user_id: int, portfolio_id: int) -> dict[str, Any]:
    with session_scope() as session:
        _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
        deleted = session.execute(
            text(
                """
                DELETE FROM research_portfolios
                WHERE id = :portfolio_id AND user_id = :user_id
                RETURNING id
                """
            ),
            {"portfolio_id": portfolio_id, "user_id": user_id},
        ).scalar_one()
    return {"deleted": True, "id": deleted}

__all__ = ['create_research_portfolio', '_create_research_portfolio_in_session', 'update_research_portfolio', 'upsert_research_position', '_upsert_research_position_in_session', 'bulk_upsert_research_positions', 'delete_research_position', 'archive_research_portfolio', 'delete_research_portfolio']
