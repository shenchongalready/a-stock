from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text as sql_text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.ops import theme_service, watchlist_service


@pytest.mark.integration
def test_b5_theme_group_watchlist_lifecycle_round_trips_in_postgres():
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"postgres unavailable: {health}")

    marker = uuid4().hex
    user_id = 920_000_000 + int(marker[:5], 16)
    ts_code = f"B5{marker[:6].upper()}.T"
    created_ids: dict[str, int] = {}

    try:
        theme = theme_service.create_theme(
            user_id,
            {
                "slug": f"b5-{marker}",
                "name": f"B5 Theme {marker[:8]}",
                "category": "TEST",
            },
        )
        created_ids["theme_id"] = int(theme["id"])

        member = theme_service.add_theme_member(
            user_id,
            created_ids["theme_id"],
            {
                "ts_code": ts_code,
                "stock_name": "B5 Test Stock",
                "weight": "0.42",
                "source": "TEST",
            },
        )
        assert member["ts_code"] == ts_code
        members = theme_service.list_theme_members(user_id, created_ids["theme_id"])
        assert [row["ts_code"] for row in members] == [ts_code]

        group = theme_service.create_watchlist_group(
            user_id,
            {
                "name": f"B5 Group {marker[:8]}",
                "kind": "CUSTOM",
                "theme_id": created_ids["theme_id"],
            },
        )
        created_ids["group_id"] = int(group["id"])
        assert int(group["theme_id"]) == created_ids["theme_id"]

        watchlist_row = watchlist_service.upsert_watchlist_item(
            ts_code=ts_code,
            stock_name="B5 Test Stock",
            family_id=user_id,
            user_id=user_id,
            group_id=created_ids["group_id"],
            source="TEST",
        )
        assert int(watchlist_row["group_id"]) == created_ids["group_id"]

        watchlist_service.upsert_watchlist_item(
            ts_code=ts_code,
            stock_name="B5 Test Stock Renamed",
            family_id=user_id,
            user_id=user_id,
            source="TEST",
        )
        rows = watchlist_service.list_watchlist(user_id=user_id, group_id=created_ids["group_id"])
        assert len(rows) == 1
        assert rows[0]["ts_code"] == ts_code
        assert int(rows[0]["group_id"]) == created_ids["group_id"]

        with pytest.raises(LookupError):
            theme_service.update_theme(user_id + 1, created_ids["theme_id"], {"name": "forbidden"})
        with pytest.raises(LookupError):
            watchlist_service.upsert_watchlist_item(
                ts_code=f"B5{marker[:5].upper()}X.T",
                family_id=user_id + 1,
                user_id=user_id + 1,
                group_id=created_ids["group_id"],
            )
    finally:
        with session_scope() as session:
            session.execute(
                sql_text("DELETE FROM watchlist WHERE user_id = :user_id OR ts_code = :ts_code"),
                {"user_id": user_id, "ts_code": ts_code},
            )
            session.execute(
                sql_text("DELETE FROM watchlist_groups WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
            if "theme_id" in created_ids:
                session.execute(
                    sql_text("DELETE FROM theme_members WHERE theme_id = :theme_id"),
                    {"theme_id": created_ids["theme_id"]},
                )
            session.execute(
                sql_text("DELETE FROM themes WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
