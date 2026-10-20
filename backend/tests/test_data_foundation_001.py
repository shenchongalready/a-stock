from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from src.infrastructure.postgres import session_scope
from src.services.data_sync import data_foundation_service
from src.services.data_sync.task_handlers import known_task_types


def test_dc1_index_constituents_migration_and_task_registration() -> None:
    migration = Path("alembic/versions/20260617_053_index_constituents_pit.py").read_text(encoding="utf-8")

    assert 'revision = "20260617_053"' in migration
    assert 'down_revision = "20260617_052"' in migration
    assert '"index_constituents"' in migration
    assert '"in_date"' in migration and '"out_date"' in migration
    assert "uq_index_constituents_interval_source" in migration
    assert "idx_index_constituents_asof" in migration
    # 死码删车(2026-07-10):任务型判死·防复活哨兵(逃生门=直调 run_index_constituent_backfill·C 型)
    assert "data_foundation.index_constituents_backfill" not in set(known_task_types())


def test_dc2_industry_membership_migration_and_task_registration() -> None:
    migration = Path("alembic/versions/20260617_054_industry_membership_pit.py").read_text(encoding="utf-8")

    assert 'revision = "20260617_054"' in migration
    assert 'down_revision = "20260617_053"' in migration
    assert '"industry_classification"' in migration
    assert '"industry_membership"' in migration
    assert '"in_date"' in migration and '"out_date"' in migration
    assert "uq_industry_membership_interval_source" in migration
    assert "idx_industry_membership_stock_asof" in migration
    assert "data_foundation.industry_pit_backfill" not in set(known_task_types())  # 判死哨兵(同上)


def test_dc1_normalizes_index_weight_rows_without_inventing_missing_members() -> None:
    rows = data_foundation_service.normalize_index_weight_rows(
        [
            {"index_code": "000300.SH", "con_code": "000001.SZ", "trade_date": "20260131", "weight": "1.25"},
            {"index_code": "000300.SH", "con_code": "", "trade_date": "20260131", "weight": "2.0"},
            {"index_code": "000300.SH", "con_code": "000002.SZ", "trade_date": "", "weight": "2.0"},
        ],
        index_code="000300.SH",
    )

    assert rows == [
        {
            "index_code": "000300.SH",
            "ts_code": "000001.SZ",
            "snapshot_date": rows[0]["snapshot_date"],
            "in_date": rows[0]["in_date"],
            "out_date": None,
            "weight": rows[0]["weight"],
            "source": "tushare:index_weight",
            "metadata": {"raw_trade_date": "20260131"},
        }
    ]
    assert str(rows[0]["snapshot_date"]) == "2026-01-31"
    assert str(rows[0]["weight"]) == "1.25"


def test_dc2_normalizes_industry_rows_without_using_current_snapshot_fallback() -> None:
    classification = data_foundation_service.normalize_industry_classification_rows(
        [
            {"index_code": "801010.SI", "industry_code": "110000", "industry_name": "农林牧渔", "level": "L1"},
            {"index_code": "", "industry_name": "缺代码", "level": "1"},
        ]
    )
    memberships = data_foundation_service.normalize_industry_membership_rows(
        [
            {
                "l1_code": "801010.SI",
                "l1_name": "农林牧渔",
                "ts_code": "000001.SZ",
                "in_date": "20200101",
                "out_date": "20211231",
            },
            {"l1_code": "801010.SI", "ts_code": "000002.SZ", "in_date": "", "out_date": "20211231"},
        ],
        industry_code="801010.SI",
        classification=classification[0],
    )

    assert classification[0]["industry_code"] == "801010.SI"
    assert classification[0]["industry_name"] == "农林牧渔"
    assert classification[0]["level"] == 1
    assert len(memberships) == 1
    assert memberships[0]["ts_code"] == "000001.SZ"
    assert str(memberships[0]["in_date"]) == "2020-01-01"
    assert str(memberships[0]["out_date"]) == "2021-12-31"


class _FakeTushareIndexWeightClient:
    def _call_api(self, api_name: str, **params):
        assert api_name == "index_weight"
        start = str(params["start_date"])
        if start.startswith("2026-01"):
            return [
                {"index_code": params["index_code"], "con_code": "AAA001.SZ", "trade_date": "20260131", "weight": "60"},
                {"index_code": params["index_code"], "con_code": "BBB001.SZ", "trade_date": "20260131", "weight": "40"},
            ]
        if start.startswith("2026-02"):
            return [
                {"index_code": params["index_code"], "con_code": "BBB001.SZ", "trade_date": "20260228", "weight": "55"},
                {"index_code": params["index_code"], "con_code": "CCC001.SZ", "trade_date": "20260228", "weight": "45"},
            ]
        return []


class _FakeTushareIndustryClient:
    def _call_api(self, api_name: str, **params):
        if api_name == "index_classify":
            return [
                {"index_code": "801010.SI", "industry_name": "旧行业", "level": "1"},
                {"index_code": "801020.SI", "industry_name": "新行业", "level": "1"},
            ]
        if api_name == "index_member_all":
            if params["l1_code"] == "801010.SI":
                return [
                    {
                        "l1_code": "801010.SI",
                        "l1_name": "旧行业",
                        "ts_code": "000001.SZ",
                        "in_date": "20200101",
                        "out_date": "20211231",
                    }
                ]
            if params["l1_code"] == "801020.SI":
                return [
                    {
                        "l1_code": "801020.SI",
                        "l1_name": "新行业",
                        "ts_code": "000001.SZ",
                        "in_date": "20211231",
                        "out_date": None,
                    }
                ]
        return []


class _FakePagedIndustryMemberClient:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def _call_api(self, api_name: str, **params):
        assert api_name == "index_member_all"
        self.calls.append(params)
        offset = int(params.get("offset") or 0)
        page_size = data_foundation_service.INDUSTRY_MEMBER_PAGE_SIZE
        if offset == 0:
            return [
                {
                    "l1_code": params["l1_code"],
                    "ts_code": f"{index:06d}.SZ",
                    "in_date": "20210101",
                }
                for index in range(page_size)
            ]
        if offset == page_size:
            return [
                {
                    "l1_code": params["l1_code"],
                    "ts_code": "999999.SZ",
                    "in_date": "20220101",
                }
            ]
        return []


def test_dc2_fetch_industry_members_paginates_past_tushare_cap() -> None:
    client = _FakePagedIndustryMemberClient()

    rows = data_foundation_service.fetch_industry_member_rows(
        client,  # type: ignore[arg-type]
        industry_code="801010.SI",
        level=1,
        start_date=data_foundation_service._date_value("20210101"),  # type: ignore[arg-type]
        end_date=data_foundation_service._date_value("20260617"),  # type: ignore[arg-type]
    )

    assert len(rows) == data_foundation_service.INDUSTRY_MEMBER_PAGE_SIZE + 1
    assert [call["offset"] for call in client.calls] == [0, data_foundation_service.INDUSTRY_MEMBER_PAGE_SIZE]
    assert all(call["limit"] == data_foundation_service.INDUSTRY_MEMBER_PAGE_SIZE for call in client.calls)
    assert all(call["l1_code"] == "801010.SI" for call in client.calls)


@pytest.mark.integration
def test_dc1_single_index_sample_backfill_is_pit_and_idempotent() -> None:
    index_code = "TST300.SH"
    with session_scope() as session:
        session.execute(text("DELETE FROM index_constituents WHERE index_code = :index_code"), {"index_code": index_code})
        session.execute(
            text("DELETE FROM data_sync_units WHERE group_key = :group_key"),
            {"group_key": data_foundation_service.INDEX_CONSTITUENT_TASK_GROUP},
        )

    first = data_foundation_service.run_index_constituent_backfill(
        index_codes=[index_code],
        start_date="2026-01-01",
        end_date="2026-02-28",
        max_units=2,
        client=_FakeTushareIndexWeightClient(),  # type: ignore[arg-type]
    )
    second = data_foundation_service.run_index_constituent_backfill(
        index_codes=[index_code],
        start_date="2026-01-01",
        end_date="2026-02-28",
        max_units=2,
        client=_FakeTushareIndexWeightClient(),  # type: ignore[arg-type]
    )

    jan_members = {row["ts_code"]: row for row in data_foundation_service.constituents_as_of(index_code, "2026-02-01")}
    mar_members = {row["ts_code"]: row for row in data_foundation_service.constituents_as_of(index_code, "2026-03-01")}

    assert first["ok"] == 2
    assert second["claimed"] == 0
    assert set(jan_members) == {"AAA001.SZ", "BBB001.SZ"}
    assert set(mar_members) == {"BBB001.SZ", "CCC001.SZ"}
    assert str(jan_members["AAA001.SZ"]["out_date"]) == "2026-02-28"
    assert str(mar_members["BBB001.SZ"]["in_date"]) == "2026-02-28"
    assert first["unit_counts"]["OK"] >= 2

    with session_scope() as session:
        count = session.execute(
            text("SELECT COUNT(*) FROM index_constituents WHERE index_code = :index_code"),
            {"index_code": index_code},
        ).scalar_one()
        session.execute(text("DELETE FROM index_constituents WHERE index_code = :index_code"), {"index_code": index_code})
        session.execute(
            text("DELETE FROM data_sync_units WHERE group_key = :group_key"),
            {"group_key": data_foundation_service.INDEX_CONSTITUENT_TASK_GROUP},
        )
    assert count == 4


@pytest.mark.integration
def test_dc2_industry_pit_sample_backfill_handles_reclassification_asof() -> None:
    with session_scope() as session:
        session.execute(text("DELETE FROM industry_membership WHERE ts_code = '000001.SZ'"))
        session.execute(text("DELETE FROM industry_classification WHERE industry_code IN ('801010.SI', '801020.SI')"))
        session.execute(
            text("DELETE FROM data_sync_units WHERE group_key = :group_key"),
            {"group_key": data_foundation_service.INDUSTRY_MEMBERSHIP_TASK_GROUP},
        )

    result = data_foundation_service.run_industry_pit_backfill(
        industry_codes=["801010.SI", "801020.SI"],
        start_date="2020-01-01",
        end_date="2026-12-31",
        max_units=2,
        client=_FakeTushareIndustryClient(),  # type: ignore[arg-type]
    )
    old_industry = data_foundation_service.industry_as_of("000001.SZ", "2021-01-01", level=1)
    new_industry = data_foundation_service.industry_as_of("000001.SZ", "2022-01-01", level=1)

    assert result["classification_written"] == 2
    assert result["ok"] == 2
    assert old_industry and old_industry["industry_code"] == "801010.SI"
    assert new_industry and new_industry["industry_code"] == "801020.SI"
    assert data_foundation_service.industry_as_of("000001.SZ", "2019-01-01", level=1) is None

    with session_scope() as session:
        count = session.execute(text("SELECT COUNT(*) FROM industry_membership WHERE ts_code = '000001.SZ'")).scalar_one()
        session.execute(text("DELETE FROM industry_membership WHERE ts_code = '000001.SZ'"))
        session.execute(text("DELETE FROM industry_classification WHERE industry_code IN ('801010.SI', '801020.SI')"))
        session.execute(
            text("DELETE FROM data_sync_units WHERE group_key = :group_key"),
            {"group_key": data_foundation_service.INDUSTRY_MEMBERSHIP_TASK_GROUP},
        )
    assert count == 2
