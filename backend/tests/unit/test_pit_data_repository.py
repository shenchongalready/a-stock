from __future__ import annotations

from datetime import date

import pytest

from src.repositories import pit_data_repository


pytestmark = pytest.mark.unit


def test_interval_contains_uses_left_closed_right_open_pit_window() -> None:
    assert pit_data_repository.interval_contains("2020-01-01", "2021-01-01", "2020-01-01") is True
    assert pit_data_repository.interval_contains("2020-01-01", "2021-01-01", "2020-12-31") is True
    assert pit_data_repository.interval_contains("2020-01-01", "2021-01-01", "2021-01-01") is False
    assert pit_data_repository.interval_contains("2020-01-01", None, "2030-01-01") is True
    assert pit_data_repository.interval_contains(None, "2021-01-01", "2020-06-01") is False


def test_date_value_accepts_common_pit_date_formats_without_guessing_invalid_values() -> None:
    assert pit_data_repository.date_value("20260131") == date(2026, 1, 31)
    assert pit_data_repository.date_value("2026-01-31") == date(2026, 1, 31)
    assert pit_data_repository.date_value("2026/01/31") == date(2026, 1, 31)
    assert pit_data_repository.date_value("not-a-date") is None


def test_repository_queries_encode_pit_interval_predicates() -> None:
    source = open("src/repositories/pit_data_repository.py", encoding="utf-8").read()

    assert "in_date <= :as_of" in source
    assert ":as_of < out_date" in source
    assert "stock_metadata" not in source
    assert "sw_industry_l1" not in source
    assert "JOIN LATERAL" in source
    assert "ORDER BY m.in_date DESC, m.industry_code" in source
    assert "DISTINCT ON (m.ts_code)" not in source
