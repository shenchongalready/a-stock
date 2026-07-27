from __future__ import annotations

from src.services.research_portfolio.common import *  # noqa: F403
def share_research_portfolio(
    user_id: int,
    portfolio_id: int,
    *,
    username_or_email: str,
    note: str | None = None,
) -> dict[str, Any]:
    with session_scope() as session:
        _owned_portfolio(session, user_id=user_id, portfolio_id=portfolio_id)
        target = _active_user_by_identifier(session, username_or_email)
        if int(target["id"]) == int(user_id):
            raise ValueError("cannot share a research portfolio with yourself")
        existing = session.execute(
            # tenant-ok: owner_user_id is verified by _owned_portfolio before share lookup.
            text(
                """
                SELECT id
                FROM research_portfolio_shares
                WHERE portfolio_id = :portfolio_id
                  AND shared_with_user_id = :shared_with_user_id
                  AND status = 'ACTIVE'
                """
            ),
            {"portfolio_id": portfolio_id, "shared_with_user_id": target["id"]},
        ).scalar_one_or_none()
        if existing is not None:
            row = session.execute(
                # tenant-ok: share id comes from lookup after owner portfolio verification.
                text(
                    """
                    UPDATE research_portfolio_shares
                    SET note = :note, updated_at = now()
                    WHERE id = :share_id
                    RETURNING *
                    """
                ),
                {"share_id": existing, "note": note},
            ).mappings().one()
        else:
            row = session.execute(
                # tenant-ok: share is created only after parent portfolio ownership verification.
                text(
                    """
                    INSERT INTO research_portfolio_shares (
                        portfolio_id, owner_user_id, shared_with_user_id, permission, status, note
                    )
                    VALUES (:portfolio_id, :owner_user_id, :shared_with_user_id, 'VIEW', 'ACTIVE', :note)
                    RETURNING *
                    """
                ),
                {
                    "portfolio_id": portfolio_id,
                    "owner_user_id": user_id,
                    "shared_with_user_id": target["id"],
                    "note": note,
                },
            ).mappings().one()
    result = dict(row)
    result["shared_with_username"] = target["username"]
    result["shared_with_display_name"] = target.get("display_name")
    result["shared_with_email"] = target.get("email")
    return result

def revoke_research_portfolio_share(user_id: int, share_id: int) -> dict[str, Any]:
    with session_scope() as session:
        _share_row(session, owner_user_id=user_id, share_id=share_id)
        row = session.execute(
            text(
                """
                UPDATE research_portfolio_shares
                SET status = 'REVOKED', updated_at = now()
                WHERE id = :share_id AND owner_user_id = :user_id
                RETURNING id
                """
            ),
            {"share_id": share_id, "user_id": user_id},
        ).mappings().one()
    return {"revoked": True, "id": row["id"]}

__all__ = ['share_research_portfolio', 'revoke_research_portfolio_share']
