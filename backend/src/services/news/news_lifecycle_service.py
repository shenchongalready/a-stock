from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import execute, session_scope
from src.services.providers.object_storage_service import delete_local_object


# ST-3 案 B ②:两态孪生(仅状态值+时间戳列异)合一;列名走闭集白名单(禁注入)
_SOURCE_STATUS_TS_COLUMN = {"SOURCE_UNAVAILABLE": "unavailable_at", "RETRACTED": "retracted_at"}


def _mark_source_status(news_id: int, *, source_status: str, reason: str | None) -> dict[str, Any]:
    ts_column = _SOURCE_STATUS_TS_COLUMN[source_status]  # KeyError=非法状态(闭集)
    with session_scope() as session:
        # 写口意图[news_articles:lifecycle-状态流转]·source_status+对应时间戳·时钟:bump updated_at(治理动作)
        row = session.execute(
            text(
                f"""
                UPDATE news_articles
                SET source_status = :source_status,
                    {ts_column} = now(),
                    updated_at = now()
                WHERE id = :news_id OR legacy_news_id = :news_id
                RETURNING *
                """
            ),
            {"news_id": news_id, "source_status": source_status},
        ).mappings().one_or_none()
        if row is None:
            raise LookupError("news article not found")
        session.execute(
            text(
                f"""
                UPDATE news_source_links
                SET source_status = :source_status,
                    {ts_column} = now()
                WHERE news_id = :pg_news_id
                """
            ),
            {"pg_news_id": row["id"], "source_status": source_status},
        )
        invalidated: dict[str, int] | None = None
        if source_status == "RETRACTED":
            from src.services.event_query.graph_lifecycle import detach_news_source_and_cleanup_orphans

            invalidated = detach_news_source_and_cleanup_orphans(
                session,
                postgres_news_id=int(row["id"]),
                legacy_news_id=(
                    int(row["legacy_news_id"])
                    if row.get("legacy_news_id") is not None
                    else None
                ),
            )
    out = dict(row)
    if invalidated is not None:
        out["_invalidated_event_graph"] = invalidated
    if reason:
        out["governance_reason"] = reason
    return out


def mark_postgres_news_source_unavailable(news_id: int, *, reason: str | None = None) -> dict[str, Any]:
    return _mark_source_status(news_id, source_status="SOURCE_UNAVAILABLE", reason=reason)


def retract_postgres_news(news_id: int, *, reason: str | None = None) -> dict[str, Any]:
    return _mark_source_status(news_id, source_status="RETRACTED", reason=reason)


def set_news_object_retention(
    *,
    news_id: int,
    object_type: str | None = None,
    retention_days: int,
) -> dict[str, Any]:
    retention_until = datetime.now(timezone.utc) + timedelta(days=retention_days)
    where = ["n.id = :news_id OR n.legacy_news_id = :news_id"]
    params: dict[str, Any] = {"news_id": news_id, "retention_until": retention_until}
    if object_type:
        where.append("r.object_type = :object_type")
        params["object_type"] = object_type
    updated = execute(
        f"""
        UPDATE news_object_refs r
        SET retention_until = :retention_until,
            updated_at = now()
        FROM news_articles n
        WHERE r.news_id = n.id AND {" AND ".join(where)}
        RETURNING r.id
        """,
        params,
    )
    return {"updated": updated, "retention_until": retention_until.isoformat()}


def cleanup_expired_news_objects(*, dry_run: bool = True, limit: int = 200) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    with session_scope() as session:
        refs = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT r.*, a.object_key, a.object_path AS asset_object_path,
                           a.storage_backend AS asset_storage_backend, a.status AS asset_status
                    FROM news_object_refs r
                    LEFT JOIN object_assets a ON a.id = r.asset_id
                    WHERE r.status = 'active'
                      AND r.retention_until IS NOT NULL
                      AND r.retention_until < :now
                    ORDER BY r.retention_until, r.id
                    LIMIT :limit
                    """
                ),
                {"now": now, "limit": max(1, min(limit, 1000))},
            ).mappings().all()
        ]
        if dry_run:
            return {"dry_run": True, "checked": len(refs), "expired_refs": [row["id"] for row in refs]}

        deleted_local = 0
        for row in refs:
            asset_id = row.get("asset_id")
            if asset_id:
                still_referenced = int(
                    session.execute(
                        text(
                            """
                            SELECT COUNT(*)
                            FROM news_object_refs
                            WHERE asset_id = :asset_id AND status = 'active'
                              AND (retention_until IS NULL OR retention_until >= :now)
                            """
                        ),
                        {"asset_id": asset_id, "now": now},
                    ).scalar_one()
                )
                if still_referenced == 0:
                    asset = {
                        "storage_backend": row.get("asset_storage_backend"),
                        "object_path": row.get("asset_object_path"),
                    }
                    if delete_local_object(asset):
                        deleted_local += 1
                    session.execute(
                        text("UPDATE object_assets SET status = 'deleted', updated_at = now() WHERE id = :asset_id"),
                        {"asset_id": asset_id},
                    )
            session.execute(
                text("UPDATE news_object_refs SET status = 'deleted', updated_at = now() WHERE id = :ref_id"),
                {"ref_id": row["id"]},
            )
    return {
        "dry_run": False,
        "checked": len(refs),
        "deleted_refs": len(refs),
        "deleted_local_objects": deleted_local,
    }
