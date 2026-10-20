from datetime import date, datetime

from src.services.stock.stock_data_quality_service import _date_str, _parse_date, _reason, _status


def test_quality_status_thresholds() -> None:
    assert _status(count=0, age_days=None, ok=7, warn=30) == "FAIL"
    assert _status(count=1, age_days=None, ok=7, warn=30) == "WARN"
    assert _status(count=1, age_days=7, ok=7, warn=30) == "OK"
    assert _status(count=1, age_days=30, ok=7, warn=30) == "WARN"
    assert _status(count=1, age_days=31, ok=7, warn=30) == "FAIL"


def test_quality_reason_keeps_business_context() -> None:
    spec = {"need": "价格和动量"}

    assert _reason(status="FAIL", count=0, age_days=None, spec=spec) == "没有本地数据，会影响价格和动量。"
    assert "8 天" in _reason(status="WARN", count=1, age_days=8, spec=spec)


def test_date_parsing_accepts_database_and_tushare_formats() -> None:
    assert _parse_date("2026-06-06") == date(2026, 6, 6)
    assert _parse_date("20260606") == date(2026, 6, 6)
    assert _parse_date(datetime(2026, 6, 6, 15, 0)) == date(2026, 6, 6)
    assert _date_str("20260606") == "2026-06-06"
    assert _parse_date("not-a-date") is None
