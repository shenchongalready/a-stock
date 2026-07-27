from __future__ import annotations

from datetime import date, datetime

import pytest

from src.utils.dates import flexible_date_value, iso_date_value


pytestmark = pytest.mark.unit


def test_flexible_date_value_matches_legacy_market_date_helpers() -> None:
    assert flexible_date_value(None) is None
    assert flexible_date_value("") is None
    assert flexible_date_value(date(2026, 1, 31)) == date(2026, 1, 31)
    assert flexible_date_value(datetime(2026, 1, 31, 15, 30)) == date(2026, 1, 31)
    assert flexible_date_value("2026-01-31") == date(2026, 1, 31)
    assert flexible_date_value("20260131") == date(2026, 1, 31)
    assert flexible_date_value("2026/01/31") == date(2026, 1, 31)
    assert flexible_date_value("2026-01-31 15:00:00") == date(2026, 1, 31)
    assert flexible_date_value("not-a-date") is None


def test_iso_date_value_matches_legacy_risk_model_helpers() -> None:
    moment = datetime(2026, 1, 31, 15, 30)

    assert iso_date_value(None) is None
    assert iso_date_value("") is None
    assert iso_date_value(date(2026, 1, 31)) == date(2026, 1, 31)
    assert iso_date_value(moment) is moment
    assert iso_date_value("2026-01-31") == date(2026, 1, 31)
    assert iso_date_value("2026-01-31 15:00:00") == date(2026, 1, 31)
    assert iso_date_value("20260131") == date(2026, 1, 31)
    assert iso_date_value("2026/01/31") is None
    assert iso_date_value("not-a-date") is None
