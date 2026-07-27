from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest

from src.services.market import market_regime_service as regime
from src.services.ops import recommendation_service as recommendations
from src.services.stock import technical_service as technical


pytestmark = pytest.mark.unit


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _Rows:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def one_or_none(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _Session:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def execute(self, *_args: Any, **_kwargs: Any) -> _Rows:
        return _Rows(self.rows)


def _stats(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]) -> dict[str, Any]:
    @contextmanager
    def fake_session_scope():
        yield _Session(rows)

    monkeypatch.setattr(recommendations, "session_scope", fake_session_scope)
    return recommendations.recommendation_stats(user_id=7)


def test_rsi_flat_up_and_down_have_canonical_extremes() -> None:
    assert technical._rsi([10.0] * 15, 14)[-1] == 50.0
    assert technical._rsi([float(value) for value in range(1, 16)], 14)[-1] == 100.0
    assert technical._rsi([float(value) for value in range(15, 0, -1)], 14)[-1] == 0.0


def _indicators(*, close: float, upper: float, lower: float) -> dict[str, Any]:
    length = 30
    return {
        "ts_code": "000001.SZ",
        "samples": length,
        "dates": [f"2026-06-{day:02d}" for day in range(1, length + 1)],
        "close": [close] * length,
        "ma5": [close] * length,
        "ma20": [close] * length,
        "ma60": [None] * length,
        "macd": {"dif": [0.0] * length, "dea": [0.0] * length},
        "rsi14": [50.0] * length,
        "bollinger": {
            "upper": [upper] * length,
            "lower": [lower] * length,
        },
        "degraded": False,
        "degrade_reasons": [],
        "price_adjustment_meta": {},
    }


@pytest.mark.parametrize(
    "close,upper,lower,expected",
    [
        (11.0, 10.0, 10.0, []),
        (10.0, 10.0, 9.0, []),
        (9.0, 10.0, 9.0, []),
        (11.0, 10.0, 9.0, ["BOLL_UPPER_BREAK"]),
        (8.0, 10.0, 9.0, ["BOLL_LOWER_BREAK"]),
    ],
)
def test_bollinger_requires_nonzero_width_and_strict_mutually_exclusive_break(
    monkeypatch: pytest.MonkeyPatch,
    close: float,
    upper: float,
    lower: float,
    expected: list[str],
) -> None:
    monkeypatch.setattr(technical, "compute_indicators", lambda *_args, **_kwargs: _indicators(close=close, upper=upper, lower=lower))

    signals = technical.detect_signals("000001.SZ")["signals"]

    boll_types = [row["type"] for row in signals if str(row["type"]).startswith("BOLL_")]
    assert boll_types == expected
    assert not ({"BOLL_UPPER_BREAK", "BOLL_LOWER_BREAK"} <= set(boll_types))


def test_style_buckets_use_each_dimension_own_valid_sample_count(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = []
    for index in range(10):
        row = {
            "latest_close": 100 + index,
            "prev_close": 100,
            "pct_chg": index,
            "total_mv": index + 1,
            "industry": "行业",
        }
        if index < 5:
            row.update(pe_ttm=index + 1, pb=1)
        rows.append(row)

    class _Store:
        def style_spread_rows(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return rows

    monkeypatch.setattr(regime, "_TIMESCALE_STORE", _Store())
    result = regime._style_spreads()

    assert result["small_cap_return_pct"] == 0.5
    assert result["large_cap_return_pct"] == 8.5
    assert result["value_return_pct"] == 0.0
    assert result["growth_proxy_return_pct"] == 4.0


def test_zero_up_ratio_is_valid_not_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Store:
        def market_return_rows(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return [
                {"latest_close": 10, "prev_close": 10, "pct_chg": 0},
                {"latest_close": 9, "prev_close": 10, "pct_chg": -10},
            ]

    monkeypatch.setattr(regime, "_TIMESCALE_STORE", _Store())
    assert regime._market_returns(20)["latest_up_ratio"] == 0.0


def test_recommendation_direction_adjustment_is_additive_and_keeps_old_stats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        {"status": "SUCCESS", "action": "BUY", "actual_return": 0.1},
        {"status": "FAILED", "action": "SELL", "actual_return": -0.2},
        {"status": "EVALUATED", "action": "REDUCE", "actual_return": 0},
        {"status": "EVALUATED", "action": "WATCH", "actual_return": 0.3},
        {"status": "EVALUATED", "action": "HOLD", "actual_return": -0.4},
        {"status": "EVALUATED", "action": None, "actual_return": 0.5},
    ]

    result = _stats(monkeypatch, rows)

    assert result == {
        "total_evaluated": 6,
        "success": 1,
        "failed": 1,
        "evaluated": 4,
        "win_rate": 0.5,
        "avg_return": pytest.approx(0.05),
        "direction_adjusted_return": pytest.approx(0.1),
    }


def test_recommendation_direction_adjustment_empty_is_null_and_zero_is_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    no_direction = _stats(
        monkeypatch,
        [{"status": "EVALUATED", "action": "WATCH", "actual_return": 0}],
    )
    assert no_direction["avg_return"] == 0
    assert no_direction["direction_adjusted_return"] is None

    zero_buy = _stats(
        monkeypatch,
        [{"status": "FAILED", "action": "BUY", "actual_return": 0}],
    )
    assert zero_buy["direction_adjusted_return"] == 0


@pytest.mark.parametrize("actual_return", [0.2, -0.2, 0])
def test_add_direction_adjustment_matches_buy_for_positive_negative_and_zero(
    monkeypatch: pytest.MonkeyPatch,
    actual_return: float,
) -> None:
    result = _stats(
        monkeypatch,
        [{"status": "SUCCESS", "action": "ADD", "actual_return": actual_return}],
    )

    assert result["avg_return"] == pytest.approx(actual_return)
    assert result["direction_adjusted_return"] == pytest.approx(actual_return)


@pytest.mark.parametrize(
    ("actual_return", "expected_status"),
    [(0.2, "SUCCESS"), (-0.2, "FAILED"), (0, "FAILED")],
)
def test_due_add_evaluation_matches_buy_long_direction(
    monkeypatch: pytest.MonkeyPatch,
    actual_return: float,
    expected_status: str,
) -> None:
    recommendation = {
        "id": 91,
        "ts_code": "000001.SZ",
        "action": "ADD",
        "status": "OPEN",
        "recommended_at": "2026-07-01T10:00:00+08:00",
        "horizon_days": 1,
        "reference_price": 10,
    }
    updates: list[dict[str, Any]] = []

    class _EvaluationSession:
        def execute(self, sql: Any, params: dict[str, Any] | None = None) -> _Rows:
            if "SELECT * FROM system_recommendations" in str(sql):
                return _Rows([recommendation])
            updates.append(dict(params or {}))
            return _Rows([{**recommendation, "actual_return": actual_return, "status": expected_status}])

    @contextmanager
    def fake_session_scope():
        yield _EvaluationSession()

    monkeypatch.setattr(recommendations, "session_scope", fake_session_scope)
    monkeypatch.setattr(recommendations, "_shanghai_today", lambda: date(2026, 7, 21))
    monkeypatch.setattr(recommendations, "load_adjusted_quotes", lambda *_args, **_kwargs: {"rows": []})
    monkeypatch.setattr(
        recommendations,
        "_recommendation_return_evidence",
        lambda **_kwargs: {
            "reference_price": 10,
            "latest_price": 10 * (1 + actual_return),
            "is_due": True,
            "due_return": actual_return,
            "floating_return": actual_return,
            "due_date": "2026-07-02",
            "due_trade_date": "2026-07-02",
            "latest_trade_date": "2026-07-21",
        },
    )

    result = recommendations.evaluate_recommendations(only_due=True)

    assert updates == [{"actual_return": actual_return, "status": expected_status, "id": 91}]
    assert result["details"][0]["actual_return"] == actual_return
    assert result["details"][0]["status"] == expected_status
