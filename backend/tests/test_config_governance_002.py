from __future__ import annotations

from datetime import date

import pandas as pd

from src.config import scoring_constants as scoring
from src.services.providers import (
    eastmoney_capital_layer_service,
    eastmoney_research_service,
)
from src.services.factor import factor_history_summary_service
from src.services.report import report_readiness_service
from src.services.account import shadow_account_service, trade_journal_service
from src.services.market import market_validator_service
from src.services.stock import research_conclusion_service, stock_data_quality_service
from src.services.ops import announcement_parser_service
from src.services import research_portfolio_service
from src.workflows import event_driven_news_workflow, premarket_workflow


def test_config_governance_002_market_validation_golden() -> None:
    assert market_validator_service._validation_verdict("positive", [0.2, 1.0]) == (
        "confirmed",
        0.78,
        "positive impact confirmed by post-event return",
    )
    assert market_validator_service._validation_verdict("negative", [0.1, 1.1]) == (
        "contradicted",
        0.30,
        "negative impact contradicted by post-event return",
    )
    assert market_validator_service._validation_verdict(None, [0.2, 3.2]) == (
        "price_reacted",
        0.68,
        "price reacted materially after event",
    )
    assert market_validator_service._validation_verdict(None, [0.2, 1.2]) == (
        "weak_reaction",
        0.56,
        "price had a mild post-event reaction",
    )
    assert market_validator_service._adjust_confidence(None, {"verdict": "confirmed"}) == 0.65
    assert market_validator_service._adjust_confidence(0.50, {"verdict": "price_reacted"}) == 0.53
    assert market_validator_service._adjust_confidence(None, {"verdict": "contradicted"}) == 0.54


def test_config_governance_002_research_conclusion_golden() -> None:
    assert research_conclusion_service._factor_effectiveness(
        {"mean_rank_ic": 0.03, "mean_spread": 0.01, "top_beats_bottom_ratio": 0.52},
        20,
    ) == "近期有效"
    assert research_conclusion_service._factor_effectiveness({"mean_rank_ic": -0.03, "mean_spread": -0.01}, 20) == "反向/失效"
    assert research_conclusion_service._factor_effectiveness({"positive_rank_ic_ratio": 0.44}, 20) == "近期偏弱"
    assert research_conclusion_service._factor_effectiveness({}, 19) == "样本不足"
    assert research_conclusion_service._event_weight(validated=1, avg_score=0.6, win_rate=0.75, t5=50.0) == 0.8


def test_config_governance_002_report_readiness_golden() -> None:
    score = report_readiness_service._readiness_score(
        {"score": 100},
        blocking=[{"x": 1}],
        warnings=[{"x": 1}] * 6,
        missing_factors=["a", "b", "c", "d", "e"],
        event_samples=4,
    )
    assert score == 54.0
    assert report_readiness_service._grade(score, []) == "WEAK"
    assert report_readiness_service._grade(86, []) == "READY"
    assert report_readiness_service._grade(70, []) == "USABLE"
    assert report_readiness_service._grade(49.9, []) == "POOR"
    assert report_readiness_service._grade(100, [{"blocking": True}]) == "BLOCKED"


def test_config_governance_002_research_portfolio_risk_golden() -> None:
    violations = [{"severity": "high"}, {"severity": "medium"}, {"severity": "low"}, {"severity": "unknown"}]
    assert research_portfolio_service._research_portfolio_risk_score(violations) == 55
    assert research_portfolio_service._research_portfolio_risk_level(60) == "HIGH"
    assert research_portfolio_service._research_portfolio_risk_level(30) == "MEDIUM"
    assert research_portfolio_service._research_portfolio_risk_level(29) == "LOW"
    stress = research_portfolio_service._research_portfolio_stress_tests(
        positions=[{"target_weight": "0.2", "ts_code": "000001.SZ"}],
        industry_weights={"银行": research_portfolio_service._decimal("0.3")},
        stock_weight=research_portfolio_service._decimal("0.8"),
    )
    assert [row["shock_pct"] for row in stress["scenarios"]] == [
        research_portfolio_service._decimal("-0.08"),
        research_portfolio_service._decimal("-0.15"),
        research_portfolio_service._decimal("-0.12"),
        research_portfolio_service._decimal("-0.02"),
    ]


def test_config_governance_002_scan_additions_golden() -> None:
    assert announcement_parser_service._value_tier(70) == "high"
    assert announcement_parser_service._value_tier(40) == "medium"
    assert announcement_parser_service._score_announcement_value(
        {"published_at": date.today().isoformat()},
        "金额 1 亿元",
        "litigation",
        recent_days=90,
    )["value_score"] == 35
    assert eastmoney_research_service._metric_record_score({"context": "预计 2026E-2027E 前三季度", "metric": "net_profit", "value": 0.5}) == 1
    assert eastmoney_capital_layer_service.build_capital_layer_signal(
        {"margin_trading": {"latest": {"rzrqye": 1}, "latest_balance_change_pct": 2.0}}
    ) == {
        "signal_count": 1,
        "risk_count": 0,
        "confidence": 0.43,
        "signals": [{"type": "margin_balance", "direction": "rising", "value": 1, "change_pct": 2.0}],
    }
    assert factor_history_summary_service._effectiveness_conclusion(0.1, 0.55, 20) == "历史有效"
    assert factor_history_summary_service._effectiveness_conclusion(-0.1, 0.45, 20) == "历史反向"
    assert stock_data_quality_service._quality_grade(85) == "A"
    assert stock_data_quality_service._quality_grade(70) == "B"
    assert stock_data_quality_service._quality_grade(50) == "C"
    assert stock_data_quality_service._quality_grade(49.9) == "D"


def test_config_governance_002_shadow_account_golden() -> None:
    profile = {"total_roundtrips": 6, "avg_holding_days": 8.0}
    roundtrips = pd.DataFrame({"entry_row": [1], "exit_row": [2]})
    holding = shadow_account_service._holding_period_rule(profile, roundtrips)
    assert holding["params"] == {"fast": 5, "slow": 20}
    assert holding["confidence"] == 0.65

    entry = shadow_account_service._entry_style_rule(
        [{"type": "chasing_momentum", "score": 0.6, "sources": [{"row_number": 3}], "severity": "medium"}],
        {"fast": 5, "slow": 20},
    )
    assert entry["params"] == {"fast": 10, "slow": 50}
    assert entry["confidence"] == 0.75

    universe = shadow_account_service._universe_rule(pd.DataFrame({"symbol": ["000001.SZ", "600000.SH"], "source_row_number": [1, 2]}))
    assert universe["params"] == {"ts_codes": ["000001.SZ", "600000.SH"], "max_symbols": 2}
    assert universe["confidence"] == 0.6

    position = shadow_account_service._position_rule(
        pd.DataFrame({"side": ["buy", "buy"], "amount": [10_000.0, 20_000.0], "source_row_number": [1, 2]}),
        universe,
    )
    assert position["params"] == {"initial_capital": 30_000.0}
    assert position["confidence"] == 0.5


def test_config_governance_002_trade_and_workflow_golden() -> None:
    assert trade_journal_service._severity(1.2, (scoring.TRADE_JOURNAL_DISPOSITION_MEDIUM, scoring.TRADE_JOURNAL_DISPOSITION_HIGH)) == "medium"
    assert trade_journal_service._severity(1.5, (scoring.TRADE_JOURNAL_DISPOSITION_MEDIUM, scoring.TRADE_JOURNAL_DISPOSITION_HIGH)) == "high"
    assert trade_journal_service._score_to_int({"severity": "low"}) == 70
    assert trade_journal_service._score_to_int({"severity": "medium"}) == 45
    assert trade_journal_service._score_to_int({"severity": "high"}) == 20

    assert event_driven_news_workflow._mapping_impact_level(0.8) == "direct"
    assert event_driven_news_workflow._mapping_impact_level(0.6) == "secondary"
    assert event_driven_news_workflow._mapping_impact_level(0.59) == "weak"

    bearish = premarket_workflow.analyze_global_market_node({
        "global_news": [
            {"sentiment": "NEGATIVE", "impact_level": "LOW"},
            {"sentiment": "NEGATIVE", "impact_level": "LOW"},
            {"sentiment": "POSITIVE", "impact_level": "LOW"},
        ]
    })
    assert bearish["global_market"]["tone"] == "BEARISH"
    bullish = premarket_workflow.analyze_global_market_node({
        "global_news": [
            {"sentiment": "POSITIVE", "impact_level": "LOW"},
            {"sentiment": "POSITIVE", "impact_level": "LOW"},
            {"sentiment": "NEGATIVE", "impact_level": "LOW"},
        ]
    })
    assert bullish["global_market"]["tone"] == "BULLISH"


def test_config_governance_002_modules_use_externalized_constants() -> None:
    assert scoring.EVENT_VALIDATION_CONFIDENCE_BASE == 0.60
    for module in (
        market_validator_service,
        research_conclusion_service,
        report_readiness_service,
        research_portfolio_service,
        announcement_parser_service,
        eastmoney_research_service,
        eastmoney_capital_layer_service,
        factor_history_summary_service,
        stock_data_quality_service,
        shadow_account_service,
        trade_journal_service,
        premarket_workflow,
        event_driven_news_workflow,
    ):
        source = module.__loader__.get_source(module.__name__)  # type: ignore[union-attr]
        if module is announcement_parser_service:
            # GFS-R2: scoring.* usage moved into announcement_parser_parts/ (insights.py).
            from pathlib import Path as _Path
            source += "".join(
                p.read_text(encoding="utf-8")
                for p in sorted(_Path("src/services/ops/announcement_parser_parts").glob("*.py"))
            )
        assert "scoring." in source
