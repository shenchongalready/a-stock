"""DOMAIN-MODEL-001 DM-2 · market daily/quote typed entities + repo facade.

Pure unit tests (no DB): from_row/to_dict boundary, facade dict == legacy
``dict(row)``, schema-drift guard, repo typed reads + facade, and before/after
equivalence of the market_validator read functions rewired onto the repo.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import date
from decimal import Decimal

import pytest

from src.domain.market_quote import AdjFactor, DailyBasic, DailyQuote
from src.repositories import market_quote_repository
from src.services.market import market_validator_service

pytestmark = pytest.mark.unit


DAILY_QUOTE_ROW = {
    "ts_code": "600519.SH",
    "trade_date": date(2026, 6, 18),
    "open": Decimal("1670.00"),
    "high": Decimal("1690.00"),
    "low": Decimal("1665.00"),
    "close": Decimal("1680.50"),
    "pre_close": Decimal("1668.00"),
    "pct_chg": Decimal("0.7494"),
    "vol": Decimal("32000.00"),
    "amount": Decimal("537000000.0000"),
    "ingest_batch_id": "daily:2026-06-18",
}

DAILY_BASIC_ROW = {
    "ts_code": "600519.SH",
    "trade_date": date(2026, 6, 18),
    "pe_ttm": Decimal("28.5000"),
    "pb": Decimal("9.1000"),
    "ps_ttm": Decimal("12.3000"),
    "total_mv": Decimal("2110000000.0000"),
    "circ_mv": Decimal("2110000000.0000"),
    "turnover_rate": Decimal("0.2500"),
    "ingest_batch_id": "basic:2026-06-18",
    "close": Decimal("1680.50"),
    "turnover_rate_f": Decimal("0.2600"),
    "volume_ratio": Decimal("0.9000"),
    "pe": Decimal("30.1000"),
    "ps": Decimal("12.9000"),
    "dv_ratio": Decimal("1.2000"),
    "dv_ttm": Decimal("1.1000"),
    "total_share": Decimal("1256000000.0000"),
    "float_share": Decimal("1256000000.0000"),
    "free_share": Decimal("1256000000.0000"),
}

ADJ_FACTOR_ROW = {
    "ts_code": "600519.SH",
    "trade_date": date(2026, 6, 18),
    "adj_factor": Decimal("3.456789"),
    "ingest_batch_id": "adj:2026-06-18",
}

CASES = [
    (DailyQuote, DAILY_QUOTE_ROW),
    (DailyBasic, DAILY_BASIC_ROW),
    (AdjFactor, ADJ_FACTOR_ROW),
]


# --- entity boundary -------------------------------------------------------

@pytest.mark.parametrize("entity_cls, row", CASES)
def test_from_row_to_dict_round_trips_table_columns(entity_cls, row) -> None:
    expected = {column: row[column] for column in entity_cls._COLUMNS}
    assert entity_cls.from_row(row).to_dict() == expected


@pytest.mark.parametrize("entity_cls, row", CASES)
def test_from_row_ignores_enriched_keys(entity_cls, row) -> None:
    enriched = {**row, "quote_source": "postgres_timescale", "computed": 1}
    assert entity_cls.from_row(enriched).to_dict() == entity_cls.from_row(row).to_dict()


@pytest.mark.parametrize("entity_cls, row", CASES)
def test_to_dict_preserves_db_native_types(entity_cls, row) -> None:
    result = entity_cls.from_row(row).to_dict()
    for column, value in row.items():
        if value is not None:
            assert type(result[column]) is type(value), column


def test_decimal_and_date_not_coerced() -> None:
    out = DailyQuote.from_row(DAILY_QUOTE_ROW).to_dict()
    assert isinstance(out["close"], Decimal) and out["close"] == Decimal("1680.50")
    assert isinstance(out["trade_date"], date)


@pytest.mark.parametrize(
    "entity_cls, expected_columns",
    [
        (DailyQuote, {"ts_code", "trade_date", "open", "high", "low", "close", "pre_close",
                      "pct_chg", "vol", "amount", "ingest_batch_id"}),
        (DailyBasic, {"ts_code", "trade_date", "pe_ttm", "pb", "ps_ttm", "total_mv", "circ_mv",
                      "turnover_rate", "ingest_batch_id", "close", "turnover_rate_f", "volume_ratio",
                      "pe", "ps", "dv_ratio", "dv_ttm", "total_share", "float_share", "free_share"}),
        (AdjFactor, {"ts_code", "trade_date", "adj_factor", "ingest_batch_id"}),
    ],
)
def test_columns_match_documented_schema(entity_cls, expected_columns) -> None:
    assert set(entity_cls._COLUMNS) == expected_columns
    assert tuple(f.name for f in fields(entity_cls)) == entity_cls._COLUMNS


# --- repo typed reads + dict facade ---------------------------------------

def test_repo_typed_reads_and_facade(monkeypatch) -> None:
    monkeypatch.setattr(market_quote_repository, "fetch_one", lambda sql, params=None: dict(DAILY_QUOTE_ROW))
    monkeypatch.setattr(market_quote_repository, "fetch_all", lambda sql, params=None: [dict(DAILY_QUOTE_ROW)])

    quote = market_quote_repository.base_quote("600519.SH", date(2026, 6, 18))
    assert isinstance(quote, DailyQuote)
    assert market_quote_repository.base_quote_as_dict("600519.SH", date(2026, 6, 18)) == DailyQuote.from_row(DAILY_QUOTE_ROW).to_dict()

    rows = market_quote_repository.quotes_on_or_after("600519.SH", date(2026, 6, 1), 5)
    assert len(rows) == 1 and isinstance(rows[0], DailyQuote)
    assert market_quote_repository.future_quotes_as_dicts("600519.SH", date(2026, 6, 1), 5) == [DailyQuote.from_row(DAILY_QUOTE_ROW).to_dict()]


def test_repo_returns_none_when_absent(monkeypatch) -> None:
    monkeypatch.setattr(market_quote_repository, "fetch_one", lambda sql, params=None: None)
    assert market_quote_repository.base_quote("600519.SH", date(2026, 6, 18)) is None
    assert market_quote_repository.base_quote_as_dict("600519.SH", date(2026, 6, 18)) is None


def test_repo_uppercases_ts_code(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_one(sql, params=None):
        captured.update(params or {})
        return dict(DAILY_QUOTE_ROW)

    monkeypatch.setattr(market_quote_repository, "fetch_one", fake_fetch_one)
    market_quote_repository.base_quote("600519.sh", date(2026, 6, 18))
    assert captured["ts_code"] == "600519.SH"


# --- DM-2 wiring: market_validator readers stay byte-equivalent ------------

LEGACY_QUOTE_VIEW = {  # exactly what the store-backed readers emitted before DM-2
    "trade_date": DAILY_QUOTE_ROW["trade_date"],
    "close": DAILY_QUOTE_ROW["close"],
    "vol": DAILY_QUOTE_ROW["vol"],
    "quote_source": "postgres_timescale",
}


@pytest.mark.parametrize(
    "fn_name, repo_name",
    [
        ("_base_quote", "base_quote"),
        ("_quote_before", "quote_before"),
        ("_quote_on_or_after", "quote_on_or_after"),
    ],
)
def test_validator_single_quote_readers_equivalent(monkeypatch, fn_name, repo_name) -> None:
    monkeypatch.setattr(
        market_validator_service.market_quote_repository,
        repo_name,
        lambda *a, **k: DailyQuote.from_row(DAILY_QUOTE_ROW),
    )
    out = getattr(market_validator_service, fn_name)("600519.SH", date(2026, 6, 18))
    assert out == LEGACY_QUOTE_VIEW
    assert set(out) == {"trade_date", "close", "vol", "quote_source"}  # narrow shape, no entity leak


@pytest.mark.parametrize(
    "fn_name, repo_name",
    [("_quotes_on_or_after", "quotes_on_or_after"), ("_future_quotes", "future_quotes")],
)
def test_validator_list_quote_readers_equivalent(monkeypatch, fn_name, repo_name) -> None:
    monkeypatch.setattr(
        market_validator_service.market_quote_repository,
        repo_name,
        lambda *a, **k: [DailyQuote.from_row(DAILY_QUOTE_ROW)],
    )
    out = getattr(market_validator_service, fn_name)("600519.SH", date(2026, 6, 1), 5)
    assert out == [LEGACY_QUOTE_VIEW]


def test_validator_readers_resilient_to_repo_errors(monkeypatch) -> None:
    def boom(*a, **k):
        raise RuntimeError("db down")

    for repo_name in ("base_quote", "quote_before", "quote_on_or_after", "quotes_on_or_after", "future_quotes"):
        monkeypatch.setattr(market_validator_service.market_quote_repository, repo_name, boom)
    assert market_validator_service._base_quote("600519.SH", date(2026, 6, 18)) is None
    assert market_validator_service._quotes_on_or_after("600519.SH", date(2026, 6, 1), 5) == []
    assert market_validator_service._future_quotes("600519.SH", date(2026, 6, 1), 5) == []


def test_validator_list_readers_empty_on_bad_date(monkeypatch) -> None:
    # _to_date(None) is None -> readers short-circuit to [] without hitting the repo.
    monkeypatch.setattr(
        market_validator_service.market_quote_repository,
        "quotes_on_or_after",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("repo must not be called")),
    )
    assert market_validator_service._quotes_on_or_after("600519.SH", None, 5) == []
