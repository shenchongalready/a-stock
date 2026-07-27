from __future__ import annotations

import ast
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from src.config import factor_anchors as anchors
from src.services.alert_rule import crud as alert_crud
from src.services.factor import factor_service
from src.services.factor.factor_science_prep_parts import financial as science_financial
from src.services.market import market_regime_service
from src.services.ops import decision_journal_service


pytestmark = pytest.mark.unit
_MISSING = object()


@pytest.mark.parametrize(
    ("payload_confidence", "report_confidence", "expected"),
    [
        pytest.param(0, 0.8, 0, id="explicit-zero-wins"),
        pytest.param(None, 0.8, 0.8, id="none-inherits"),
        pytest.param(_MISSING, 0.8, 0.8, id="omitted-inherits"),
        pytest.param(None, None, None, id="both-none-persists-null"),
    ],
)
def test_trade_plan_confidence_bind_preserves_zero_and_only_none_inherits(
    monkeypatch: pytest.MonkeyPatch,
    payload_confidence: object,
    report_confidence: float | None,
    expected: float | int | None,
) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        decision_journal_service,
        "_source_report_for_user",
        lambda user_id, report_id: {"id": report_id, "confidence": report_confidence},
    )
    monkeypatch.setattr(decision_journal_service, "get_stock_name", lambda ts_code: "测试股")

    def insert(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update(params)
        return {"id": 1, **params}

    monkeypatch.setattr(decision_journal_service, "fetch_one_returning", insert)
    payload: dict[str, Any] = {
        "ts_code": "000001.SZ",
        "direction": "BUY",
        "source_report_id": 101,
    }
    if payload_confidence is not _MISSING:
        payload["confidence"] = payload_confidence

    decision_journal_service.create_trade_plan(7, payload)

    assert captured["confidence"] == expected


@pytest.mark.parametrize(
    ("payload_cooldown", "expected"),
    [
        pytest.param(0, 0, id="explicit-zero"),
        pytest.param(None, 3600, id="none-default"),
        pytest.param(_MISSING, 3600, id="omitted-default"),
    ],
)
def test_alert_rule_cooldown_bind_preserves_zero_and_only_none_defaults(
    monkeypatch: pytest.MonkeyPatch,
    payload_cooldown: object,
    expected: int,
) -> None:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(alert_crud, "get_stock_name", lambda ts_code: "测试股")

    def insert(sql: str, params: dict[str, Any]) -> dict[str, Any]:
        captured.update(params)
        return {"id": 1, "rule_type": params["rule_type"]}

    monkeypatch.setattr(alert_crud, "fetch_one_returning", insert)
    payload: dict[str, Any] = {
        "ts_code": "000001.SZ",
        "rule_type": "PRICE_REACH_BUY",
        "threshold_value": 10,
    }
    if payload_cooldown is not _MISSING:
        payload["cooldown_seconds"] = payload_cooldown

    alert_crud.create_alert_rule(7, payload)

    assert captured["cooldown_seconds"] == expected


def _compute_regime(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mean20: float,
    mean60: float,
    up_ratio: float | None,
) -> dict[str, Any]:
    monkeypatch.setattr(market_regime_service, "_latest_trade_date_value", lambda: None)
    monkeypatch.setattr(
        market_regime_service,
        "_market_returns",
        lambda window, sample_limit=0: {
            "window": window,
            "samples": 100,
            "mean_return_pct": mean20 if window == 20 else mean60,
            "latest_up_ratio": up_ratio,
        },
    )
    monkeypatch.setattr(
        market_regime_service,
        "_style_spreads",
        lambda window=20, sample_limit=0: {
            "window": window,
            "samples": 100,
            "small_vs_large_spread_pct": 0,
            "value_vs_growth_spread_pct": 0,
            "industry_leaders": [],
        },
    )
    return market_regime_service.compute_market_regime(force_refresh=True, cache_ttl_seconds=0)


def test_market_regime_zero_up_ratio_can_enter_risk_off(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _compute_regime(monkeypatch, mean20=-4.0, mean60=-6.0, up_ratio=0)

    assert result["market_phase"] == "risk_off"


def test_market_regime_none_up_ratio_is_not_fabricated_for_risk_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result = _compute_regime(monkeypatch, mean20=-4.0, mean60=-6.0, up_ratio=None)

    assert result["market_phase"] == "pullback"


def test_market_regime_nonzero_risk_on_golden_is_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    result = _compute_regime(monkeypatch, mean20=4.0, mean60=6.0, up_ratio=0.56)

    assert result["market_phase"] == "risk_on"


def _online_event_score(monkeypatch: pytest.MonkeyPatch, confidence: float | None) -> float:
    import src.services.event.event_factor_service as event_factor_service

    context = {
        "basic": {"name": "测试股", "industry": "测试"},
        "daily_basic": {},
        "quotes": [],
        "price_adjustment": {"adjusted": False, "mode": "raw", "adj_factor_samples": 0},
        "financial": {},
        "incomes": [],
        "balances": [],
        "cashflows": [],
        "recent_impacts": [{"impact_direction": "POSITIVE", "final_confidence": confidence}],
    }
    monkeypatch.setattr(event_factor_service, "event_factor_context_for_stock", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        factor_service,
        "compute_academic_fundamental_scores_from_rows",
        lambda **kwargs: {"risk_signals": []},
    )
    monkeypatch.setattr(factor_service, "factor_science_predictive_evidence_for_factor", lambda key: None)
    monkeypatch.setattr(factor_service, "factor_science_predictive_evidence_payload", lambda: {})
    monkeypatch.setattr(
        factor_service,
        "tradable_snapshot",
        lambda *args, **kwargs: {"is_tradable": True, "can_enter": True, "can_exit": True},
    )
    snapshot = factor_service.compute_factor_snapshot(
        "000001.SZ",
        persist=False,
        stock_context=context,
        market_regime={
            "dynamic_weights": factor_service.FACTOR_WEIGHTS,
            "latest_trade_date": "2026-07-19",
            "market_phase": "neutral",
        },
    )
    return next(item["score"] for item in snapshot["factors"] if item["key"] == "event")


def _science_event_score(monkeypatch: pytest.MonkeyPatch, confidence: float | None) -> float:
    monkeypatch.setattr(
        science_financial,
        "fetch_all",
        lambda sql, params: [
            {
                "ts_code": "000001.SZ",
                "impact_direction": "POSITIVE",
                "final_confidence": confidence,
            }
        ],
    )
    return science_financial._event_scores(date(2026, 7, 19), ["000001.SZ"])["000001.SZ"]


@pytest.mark.parametrize(
    ("confidence", "expected"),
    [
        pytest.param(0, anchors.EVENT_NEUTRAL_SCORE, id="zero-neutral"),
        pytest.param(
            None,
            anchors.EVENT_POSITIVE_SCORE * anchors.EVENT_DEFAULT_CONFIDENCE
            + anchors.EVENT_NEUTRAL_SCORE * (1 - anchors.EVENT_DEFAULT_CONFIDENCE),
            id="none-default",
        ),
    ],
)
def test_factor_online_and_science_paths_share_zero_none_semantics(
    monkeypatch: pytest.MonkeyPatch,
    confidence: float | None,
    expected: float,
) -> None:
    online = _online_event_score(monkeypatch, confidence)
    science = _science_event_score(monkeypatch, confidence)

    assert online == expected
    assert science == expected
    assert online == science


def test_registered_truthiness_fallbacks_have_targeted_source_and_ast_guards() -> None:
    forbidden = {
        "src/services/ops/decision_journal_service.py": {
            "payload.get('confidence') or report.get('confidence')",
        },
        "src/services/alert_rule/crud.py": {
            "payload.get('cooldown_seconds') or 3600",
        },
        "src/services/market/market_regime_service.py": {
            "up_ratio or 0",
            "up_ratio or 1",
        },
        "src/services/factor/factor_service.py": {
            "_to_float(item.get('final_confidence')) or anchors.EVENT_DEFAULT_CONFIDENCE",
        },
        "src/services/factor/factor_science_prep_parts/financial.py": {
            "factor_mod._to_float(row.get('final_confidence')) or anchors.EVENT_DEFAULT_CONFIDENCE",
        },
    }
    required_source = {
        "src/services/ops/decision_journal_service.py": "if confidence is None:",
        "src/services/alert_rule/crud.py": "if cooldown_seconds is None:",
        "src/services/market/market_regime_service.py": "and up_ratio is not None",
        "src/services/factor/factor_service.py": "if conf is None:",
        "src/services/factor/factor_science_prep_parts/financial.py": "if confidence is None:",
    }

    for filename, forbidden_expressions in forbidden.items():
        source = Path(filename).read_text(encoding="utf-8-sig")
        or_expressions = {
            ast.unparse(node)
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or)
        }
        assert forbidden_expressions.isdisjoint(or_expressions), filename
        assert required_source[filename] in source
