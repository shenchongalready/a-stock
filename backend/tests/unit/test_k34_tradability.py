from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import management_routes
from src.api.auth_dependencies import current_user
from src.services.ops import recommendation_service
from src.services.ops import trade_plan_confirm_service
from src.services.providers import tencent_quote_service
from src.services.report import stock_report_input_service
from src.workflows.stock_analysis import investment, nodes


pytestmark = pytest.mark.unit


class _RecommendationResult:
    def __init__(self, row: dict[str, Any]) -> None:
        self._row = row

    def mappings(self) -> _RecommendationResult:
        return self

    def one(self) -> dict[str, Any]:
        return dict(self._row)


class _RecommendationSession:
    def __init__(self, writes: list[dict[str, Any]]) -> None:
        self._writes = writes

    def execute(self, _sql: Any, params: dict[str, Any]) -> _RecommendationResult:
        self._writes.append(dict(params))
        return _RecommendationResult({"id": 1, **params})


def _session_factory(writes: list[dict[str, Any]]):
    @contextmanager
    def _scope():
        yield _RecommendationSession(writes)

    return _scope


def _recommendation_client() -> TestClient:
    app = FastAPI()
    app.include_router(management_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize(
    ("action", "snapshot"),
    [
        ("BUY", {"can_enter": None, "reasons": ["/Users/private/token=abc"]}),
        ("ADD", {}),
        ("SELL", {"can_exit": False}),
        ("REDUCE", None),
    ],
)
def test_executable_recommendations_fail_closed_before_write(
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    snapshot: dict[str, Any] | None,
) -> None:
    writes: list[dict[str, Any]] = []
    monkeypatch.setattr(recommendation_service, "tradable_snapshot", lambda _code: snapshot)
    monkeypatch.setattr(recommendation_service, "session_scope", _session_factory(writes))

    with pytest.raises(ValueError) as exc_info:
        recommendation_service.record_recommendation(ts_code="000001.SZ", action=action)

    assert str(exc_info.value) == "recommendation is not executable for current tradable universe"
    assert writes == []


def test_tradability_provider_exception_is_safe_and_zero_write(monkeypatch: pytest.MonkeyPatch) -> None:
    writes: list[dict[str, Any]] = []

    def _fail(_code: str) -> dict[str, Any]:
        raise RuntimeError("postgresql://secret@host/db /Users/private.sql")

    monkeypatch.setattr(recommendation_service, "tradable_snapshot", _fail)
    monkeypatch.setattr(recommendation_service, "session_scope", _session_factory(writes))

    with pytest.raises(ValueError) as exc_info:
        recommendation_service.record_recommendation(ts_code="000001.SZ", action="BUY")

    assert str(exc_info.value) == "recommendation is not executable for current tradable universe"
    assert "secret" not in str(exc_info.value)
    assert writes == []


@pytest.mark.parametrize(
    ("action", "snapshot"),
    [
        ("BUY", {"can_enter": True}),
        ("ADD", {"can_enter": True}),
        ("SELL", {"can_exit": True}),
        ("REDUCE", {"can_exit": True}),
    ],
)
def test_explicit_true_gate_allows_exactly_one_write(
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    snapshot: dict[str, Any],
) -> None:
    writes: list[dict[str, Any]] = []
    monkeypatch.setattr(recommendation_service, "tradable_snapshot", lambda _code: snapshot)
    monkeypatch.setattr(recommendation_service, "session_scope", _session_factory(writes))

    row = recommendation_service.record_recommendation(ts_code="000001.SZ", action=action)

    assert row["action"] == action
    assert [write["action"] for write in writes] == [action]


@pytest.mark.parametrize("action", ["WATCH", "HOLD"])
def test_non_executable_directions_keep_existing_write_semantics(
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    writes: list[dict[str, Any]] = []
    monkeypatch.setattr(
        recommendation_service,
        "tradable_snapshot",
        lambda _code: pytest.fail("WATCH/HOLD must not query tradability"),
    )
    monkeypatch.setattr(recommendation_service, "session_scope", _session_factory(writes))

    recommendation_service.record_recommendation(ts_code="000001.SZ", action=action)

    assert [write["action"] for write in writes] == [action]


def test_http_accepts_add_and_persists_after_explicit_entry_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[dict[str, Any]] = []
    monkeypatch.setattr(recommendation_service, "tradable_snapshot", lambda _code: {"can_enter": True})
    monkeypatch.setattr(recommendation_service, "session_scope", _session_factory(writes))

    with _recommendation_client() as client:
        response = client.post(
            "/recommendations",
            json={"ts_code": "000001.SZ", "action": "ADD"},
        )

    assert response.status_code == 200
    assert response.json()["data"]["action"] == "ADD"
    assert [write["action"] for write in writes] == ["ADD"]


@pytest.mark.parametrize("snapshot", [None, {}, {"can_enter": None}, {"can_enter": False}])
def test_http_add_fails_closed_before_write(
    monkeypatch: pytest.MonkeyPatch,
    snapshot: dict[str, Any] | None,
) -> None:
    writes: list[dict[str, Any]] = []
    monkeypatch.setattr(recommendation_service, "tradable_snapshot", lambda _code: snapshot)
    monkeypatch.setattr(recommendation_service, "session_scope", _session_factory(writes))

    with _recommendation_client() as client:
        response = client.post(
            "/recommendations",
            json={"ts_code": "000001.SZ", "action": "ADD"},
        )

    assert response.status_code == 400
    assert response.json() == {"detail": "recommendation is not executable for current tradable universe"}
    assert writes == []


def test_http_add_provider_exception_is_safe_and_zero_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[dict[str, Any]] = []

    def _fail(_code: str) -> dict[str, Any]:
        raise RuntimeError("postgresql://secret@host/db /Users/private.sql")

    monkeypatch.setattr(recommendation_service, "tradable_snapshot", _fail)
    monkeypatch.setattr(recommendation_service, "session_scope", _session_factory(writes))

    with _recommendation_client() as client:
        response = client.post(
            "/recommendations",
            json={"ts_code": "000001.SZ", "action": "ADD"},
        )

    assert response.status_code == 400
    assert response.json() == {"detail": "recommendation is not executable for current tradable universe"}
    assert "secret" not in response.text
    assert writes == []


def _tencent_payload(
    *,
    price: str = "10",
    pre_close: str = "10",
    open_price: str = "0",
    volume_lots: str = "0",
    high: str = "0",
    low: str = "0",
    amount_wan: str = "0",
) -> str:
    fields = [""] * 49
    fields[1] = "测试股票"
    fields[3] = price
    fields[4] = pre_close
    fields[5] = open_price
    fields[6] = volume_lots
    fields[30] = "20260721100000"
    fields[31] = "0"
    fields[32] = "0"
    fields[33] = high
    fields[34] = low
    fields[37] = amount_wan
    return "~".join(fields)


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"volume_lots": ""},
        {"amount_wan": "", "open_price": "", "high": "", "low": ""},
    ],
)
def test_tencent_no_trade_signature_is_suspended(overrides: dict[str, str]) -> None:
    quote = tencent_quote_service._parse_one("sz000001", _tencent_payload(**overrides))

    assert quote.price == quote.pre_close == 10.0
    assert quote.status == "SUSPENDED"


def test_tencent_flat_price_with_positive_volume_is_ok() -> None:
    quote = tencent_quote_service._parse_one(
        "sz000001",
        _tencent_payload(volume_lots="1"),
    )

    assert quote.price == quote.pre_close == 10.0
    assert quote.volume == 100.0
    assert quote.status == "OK"


def test_tencent_zero_price_keeps_existing_suspended_path() -> None:
    quote = tencent_quote_service._parse_one(
        "sz000001",
        _tencent_payload(price="0", pre_close="10"),
    )

    assert quote.status == "SUSPENDED"


def _qfq_meta() -> dict[str, Any]:
    return {
        "adjusted": True,
        "degraded": False,
        "degrade_reasons": [],
        "adj_factor_samples": 1,
        "missing_factor_count": 0,
        "missing_adj_factor_count": 0,
    }


@pytest.mark.parametrize("status", ["SUSPENDED", "NOT_FOUND", "ERROR:timeout"])
def test_stock_analysis_uses_daily_price_for_non_ok_quote(
    monkeypatch: pytest.MonkeyPatch,
    status: str,
) -> None:
    raw_quote = {
        "status": status,
        "price": 12.0,
        "pct_chg": 20.0,
        "quote_time": "2026-07-21T10:00:00",
    }
    state: dict[str, Any] = {
        "ts_code": "000001.SZ",
        "quotes": [{"trade_date": "2026-07-18", "close": 10.0}],
        "adjusted_quotes": {"ok": True, "data": {}},
        "realtime_quote": {"ok": True, "data": raw_quote},
    }
    monkeypatch.setattr(
        "src.services.market.price_adjustment_service.complete_qfq_rows",
        lambda _data: ([{"trade_date": "2026-07-18", "raw_close": 10.0, "close_adj": 10.0}], _qfq_meta()),
    )

    nodes.calculate_indicators_node(state)

    assert state["indicators"]["current_price"] == 10.0
    assert state["indicators"]["price_source"] == "daily_close"
    assert state["indicators"]["quote_time"] is None
    assert state["indicators"]["realtime_pct_chg"] is None
    assert state["realtime_quote"]["data"] == raw_quote


def test_investment_context_hides_non_ok_realtime_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_quote = {
        "status": "SUSPENDED",
        "price": 12.0,
        "pct_chg": 20.0,
        "quote_time": "2026-07-21T10:00:00",
    }
    state: dict[str, Any] = {
        "ts_code": "000001.SZ",
        "quotes": [{"trade_date": "2026-07-18", "close": 10.0}],
        "adjusted_quotes": {"ok": True, "data": {}},
        "realtime_quote": {"ok": True, "data": raw_quote},
        "indicators": {},
    }
    monkeypatch.setattr(
        investment,
        "complete_qfq_rows",
        lambda _data: ([{"trade_date": "2026-07-18", "raw_close": 10.0, "close_adj": 10.0}], _qfq_meta()),
    )
    monkeypatch.setattr(investment, "_safe_context", lambda *_args, **_kwargs: {"ok": False})
    monkeypatch.setattr(investment, "list_news", lambda **_kwargs: [])
    monkeypatch.setattr(investment, "list_event_impacts", lambda **_kwargs: [])
    monkeypatch.setattr(investment, "list_announcement_insights", lambda *_args, **_kwargs: [])

    investment.load_investment_context_node(state)

    price = state["investment_context"]["price"]
    assert price["current_price"] == 10.0
    assert price["price_source"] == "daily_close"
    assert price["quote_time"] is None
    assert price["realtime_pct_chg"] is None
    assert state["realtime_quote"]["data"] == raw_quote


def _wire_report_sources(
    monkeypatch: pytest.MonkeyPatch,
    *,
    quote: dict[str, Any],
) -> None:
    monkeypatch.setattr(stock_report_input_service, "stock_data_quality", lambda _code: {})
    monkeypatch.setattr(stock_report_input_service, "fetch_realtime_quote", lambda _code: quote)
    monkeypatch.setattr(stock_report_input_service, "analyze_valuation", lambda _code: {})
    monkeypatch.setattr(stock_report_input_service, "analyze_valuation_percentile", lambda **_kwargs: {})
    monkeypatch.setattr(
        stock_report_input_service,
        "detect_signals",
        lambda _code, _limit: {"latest_close": 10.0, "signals": []},
    )
    monkeypatch.setattr(stock_report_input_service, "compute_factor_snapshot", lambda **_kwargs: {})
    monkeypatch.setattr(stock_report_input_service, "get_factor_history_summary", lambda **_kwargs: {})
    monkeypatch.setattr(stock_report_input_service, "compute_market_regime", lambda: {})


def test_report_summary_falls_back_to_daily_but_preserves_raw_quote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_quote = {
        "status": "SUSPENDED",
        "price": 12.0,
        "pct_chg": 20.0,
        "quote_time": "2026-07-21T10:00:00",
        "raw": {"provider": "tencent"},
    }
    before = deepcopy(raw_quote)
    _wire_report_sources(monkeypatch, quote=raw_quote)

    result = stock_report_input_service.stock_report_input_snapshot(
        "000001.SZ",
        include_research=False,
    )

    assert result["summary"]["current_price"] == 10.0
    assert result["summary"]["quote_time"] is None
    assert result["inputs"]["realtime_quote"] == {"ok": True, "data": before}
    assert raw_quote == before


def test_report_summary_uses_ok_realtime_quote(monkeypatch: pytest.MonkeyPatch) -> None:
    raw_quote = {
        "status": "OK",
        "price": 12.0,
        "pct_chg": 20.0,
        "quote_time": "2026-07-21T10:00:00",
    }
    _wire_report_sources(monkeypatch, quote=raw_quote)

    result = stock_report_input_service.stock_report_input_snapshot(
        "000001.SZ",
        include_research=False,
    )

    assert result["summary"]["current_price"] == 12.0
    assert result["summary"]["quote_time"] == "2026-07-21T10:00:00"


@pytest.mark.parametrize("direction", ["SELL", "REDUCE"])
def test_short_direction_stop_target_matrix_remains_unchanged(direction: str) -> None:
    valid = trade_plan_confirm_service._check_price_sanity(
        direction=direction,
        price=Decimal("100"),
        stop=Decimal("105"),
        target=Decimal("90"),
        last_price=Decimal("100"),
    )
    invalid = trade_plan_confirm_service._check_price_sanity(
        direction=direction,
        price=Decimal("100"),
        stop=Decimal("95"),
        target=Decimal("110"),
        last_price=Decimal("100"),
    )

    assert valid is not None and valid["status"] == "pass"
    assert invalid is not None and invalid["status"] == "fail"
    assert "目标 < 委托价 < 止损" in invalid["message"]
