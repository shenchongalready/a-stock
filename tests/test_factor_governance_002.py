from __future__ import annotations

from src.services.portfolio import portfolio_risk_service, position_sizing_service


def _representative_overview() -> dict:
    return {
        "account_id": 1,
        "scope": "account",
        "total_market_value": 100000.0,
        "current_cash": 10000.0,
        "total_assets": 110000.0,
        "current_cash_ratio": 0.0909,
        "current_equity_ratio": 0.9091,
        "top1_weight": 0.6,
        "top3_weight": 1.0,
        "hhi": 0.52,
        "industry_exposure": [
            {"industry": "银行", "market_value": 60000.0, "weight": 0.6},
            {"industry": "半导体", "market_value": 40000.0, "weight": 0.4},
        ],
        "positions": [
            {"ts_code": "000001.SZ", "stock_name": "弱票", "industry": "银行", "market_value": 60000.0, "weight": 0.6},
            {"ts_code": "000002.SZ", "stock_name": "强票", "industry": "半导体", "market_value": 40000.0, "weight": 0.4},
        ],
    }


def _install_representative_factors(monkeypatch) -> None:
    monkeypatch.setattr(
        portfolio_risk_service,
        "compute_market_regime",
        lambda: {"market_phase": "weak", "market_label": "弱势"},
    )

    def fake_factor(ts_code: str, persist: bool = True) -> dict:  # persist: PM-3b 子项2 fall-back
        weak = ts_code == "000001.SZ"
        return {
            "composite_score": 38 if weak else 72,
            "composite_direction": "weak" if weak else "strong",
            "summary": {"missing": ["quality"] if weak else []},
            "factors": [
                {"key": "valuation", "score": 30 if weak else 70},
                {"key": "quality", "score": 32 if weak else 68},
                {"key": "growth", "score": 35 if weak else 62},
                {"key": "leverage", "score": 36 if weak else 65},
                {"key": "momentum", "score": 28 if weak else 66},
                {"key": "liquidity", "score": 40 if weak else 70},
                {"key": "event", "score": 30 if weak else 58},
                {"key": "dividend_adjustment", "score": 60},
                {"key": "data_quality", "score": 45 if weak else 80},
            ],
        }

    # PM-3b 子项2 起,analyze 先批读 read_latest_factor_snapshot_documents(真库 doc)、缺/陈旧才
    # fall-back 到 compute_factor_snapshot。本 golden 要的是确定性因子分(上面的 fake_factor),故须把
    # doc-read 路径也打空 → 强制走 fall-back mock,否则真库有这两只真股的新鲜 doc 时 mock 被绕过、
    # 读到真实因子分(breach 5→2),这是测试隔离漏洞(非风控逻辑 bug:doc 打空后 breach 仍为 golden 的 5)。
    monkeypatch.setattr(portfolio_risk_service, "read_latest_factor_snapshot_documents", lambda codes: {})
    monkeypatch.setattr(portfolio_risk_service, "latest_factor_data_date", lambda: None)
    monkeypatch.setattr(portfolio_risk_service, "compute_factor_snapshot", fake_factor)
    monkeypatch.setattr(portfolio_risk_service, "enqueue_factor_snapshot_refresh", lambda *_args, **_kwargs: None)


def test_factor_governance_002_position_and_risk_golden(monkeypatch) -> None:
    _install_representative_factors(monkeypatch)
    exposure = portfolio_risk_service.analyze_portfolio_risk_exposure(overview=_representative_overview())
    suggestions = position_sizing_service.generate_position_suggestions(exposure=exposure, max_drawdown_budget=0.08)

    assert exposure["factor_budget"]["status"] == "BREACH"
    assert exposure["factor_budget"]["breach_count"] == 5
    assert [(row["factor"], row["min_score"], row["status"]) for row in exposure["factor_budget"]["items"]] == [
        ("valuation", 61.714434802517246, "BREACH"),
        ("quality", 61.10293049773085, "BREACH"),
        ("growth", 48.48495551112149, "BREACH"),
        ("leverage", 16.256161087225706, "OK"),
        ("momentum", 50.7516645927452, "BREACH"),
        ("liquidity", 45.35057307079712, "OK"),
        ("event", 35, "OK"),
        ("dividend_adjustment", 45, "OK"),
        ("data_quality", 60, "BREACH"),
    ]
    assert exposure["risk_level"] == "HIGH"
    assert exposure["confidence"] == {
        "score": 79.0,
        "level": "MEDIUM",
        "missing_weight": 0.6,
        "factor_coverage_avg": 1.0,
        "position_weight_covered": 0.4,
    }

    assert suggestions["policy"]["target_equity_exposure"] == 0.35
    assert suggestions["policy"]["suggested_cash_ratio"] == 0.65
    assert suggestions["policy"]["max_single_weight"] == 0.15
    assert suggestions["policy"]["max_industry_weight"] == 0.28
    assert suggestions["summary"]["counts"] == {"REDUCE": 2}
    assert suggestions["summary"]["cash_adjustment_amount"] == 61500.0
    assert [(row["ts_code"], row["action"], row["target_weight_low"], row["target_weight_high"]) for row in suggestions["suggestions"]] == [
        ("000001.SZ", "REDUCE", 0.1125, 0.15),
        ("000002.SZ", "REDUCE", 0.1125, 0.15),
    ]


def test_factor_governance_002_thresholds_are_externalized() -> None:
    assert position_sizing_service.thresholds.POSITION_ADD_COMPOSITE_CUTOFF == 78.15928266417346
    assert position_sizing_service.thresholds.POSITION_HOLD_COMPOSITE_CUTOFF == 68.07734585400108
    assert position_sizing_service.thresholds.POSITION_REDUCE_COMPOSITE_CUTOFF == 46.92898519959983
    assert position_sizing_service.thresholds.POSITION_REDUCE_QUALITY_CUTOFF == 55.137113108515855
    assert position_sizing_service.thresholds.POSITION_REDUCE_MOMENTUM_CUTOFF == 37.457144391267654
    assert position_sizing_service.thresholds.POSITION_WATCH_EVENT_CUTOFF == 70.0
    assert position_sizing_service.thresholds.POSITION_WATCH_VALUATION_CUTOFF == 69.32923529575638
    assert portfolio_risk_service.thresholds.RISK_FACTOR_BUDGET_LIMITS["quality"]["min_score"] == 61.10293049773085
    assert portfolio_risk_service.thresholds.RISK_FACTOR_BUDGET_LIMITS["event"]["min_score"] == 35
    assert portfolio_risk_service.thresholds.RISK_FACTOR_BUDGET_LIMITS["data_quality"]["min_score"] == 60
    assert portfolio_risk_service.thresholds.RISK_CONFIDENCE_MEDIUM_CUTOFF == 60.0
