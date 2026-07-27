from datetime import date, datetime

from src.utils.coercion import date_string, parse_date, parse_json, to_float


def test_to_float_handles_valid_and_missing_values() -> None:
    assert to_float(12) == 12.0
    assert to_float("12.5") == 12.5
    assert to_float(None) is None
    assert to_float("") is None
    assert to_float("not-a-number") is None


def test_date_helpers_accept_database_and_tushare_formats() -> None:
    assert parse_date("2026-06-06") == date(2026, 6, 6)
    assert parse_date("20260606") == date(2026, 6, 6)
    assert parse_date(datetime(2026, 6, 6, 10, 30)) == date(2026, 6, 6)
    assert date_string("20260606") == "2026-06-06"
    assert parse_date("invalid") is None


def test_parse_json_preserves_structures_and_fallbacks() -> None:
    assert parse_json('{"value": 7}', {}) == {"value": 7}
    assert parse_json([1, 2], []) == [1, 2]
    assert parse_json("invalid", {"missing": True}) == {"missing": True}
