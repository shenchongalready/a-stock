from __future__ import annotations

from datetime import date

from src.config import scoring_constants as scoring
from src.services.shared import confidence_engine
from src.services.stock import analytics_service
from src.services.market import market_regime_service
from src.services.event import event_extractor_service, event_factor_service


def test_config_governance_confidence_engine_golden() -> None:
    assert confidence_engine.source_profile("dragon_tiger") == {
        "priority": 78,
        "confidence": 0.80,
        "source_type": "market_signal",
        "tier": "market_signal",
        "label": "dragon_tiger",
    }
    assert confidence_engine.source_profile("missing") == {
        "priority": 10,
        "confidence": 0.60,
        "source_type": "unknown",
        "tier": "unknown",
        "label": "未知来源",
    }
    assert confidence_engine.mapping_confidence_for_source("eastmoney_stock", direct=True) == 0.86
    assert confidence_engine.mapping_confidence_for_source("manual", direct=True) == 0.58
    assert confidence_engine.mapping_confidence_for_source("eastmoney_stock", direct=False) == 0.60
    assert confidence_engine.compute_event_confidence(
        source_confidence=0.82,
        extraction_confidence=0.74,
        mapping_confidence=0.86,
    ) == {
        "final_confidence": 0.765,
        "breakdown": {
            "source": 0.82,
            "extraction": 0.74,
            "mapping": 0.86,
            "freshness": 0.8,
            "consistency": 0.7,
            "market_validation": 0.5,
        },
        "weights": {
            "source": 0.22,
            "extraction": 0.20,
            "mapping": 0.24,
            "freshness": 0.12,
            "consistency": 0.12,
            "market_validation": 0.10,
        },
    }


def test_config_governance_market_regime_golden(monkeypatch) -> None:
    # PM-3b 子项3：regime 缓存改 Redis;此处 compute 用 force_refresh=True 已跳缓存读，无需重置进程缓存。
    monkeypatch.setattr(market_regime_service, "_latest_trade_date_value", lambda: date(2026, 6, 11))
    monkeypatch.setattr(market_regime_service, "_load_regime_snapshot", lambda _date: None)
    monkeypatch.setattr(market_regime_service, "_save_regime_snapshot", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        market_regime_service,
        "_market_returns",
        lambda window, sample_limit=0: {
            "window": window,
            "samples": 100,
            "mean_return_pct": 4.0 if window == 20 else 6.0,
            "latest_up_ratio": 0.56,
        },
    )
    monkeypatch.setattr(
        market_regime_service,
        "_style_spreads",
        lambda window=20, sample_limit=0: {
            "window": window,
            "samples": 100,
            "small_vs_large_spread_pct": 3.0,
            "value_vs_growth_spread_pct": -3.0,
            "industry_leaders": [{"style": "growth_theme"}, {"style": "growth_theme"}, {"style": "broad_market"}],
        },
    )

    result = market_regime_service.compute_market_regime(force_refresh=True)

    assert result["market_phase"] == "risk_on"
    assert result["style_tilts"] == ["small_cap", "growth", "growth_theme"]
    assert result["dynamic_weights"] == {
        "valuation": 0.1283,
        "quality": 0.1416,
        "growth": 0.1593,
        "leverage": 0.0752,
        "momentum": 0.1858,
        "liquidity": 0.1018,
        "event": 0.1195,
        "dividend_adjustment": 0.0442,
        "data_quality": 0.0442,
    }


def test_config_governance_analytics_risk_and_trend_golden(monkeypatch) -> None:
    monkeypatch.setattr(
        analytics_service,
        "analyze_financial_trends",
        lambda _ts_code: {
            "periods": 1,
            "trends": {
                "roe": {"latest": 4.0, "improving": False},
                "debt_to_assets": {"latest": 80},
                "netprofit_margin": {"latest": -1},
                "grossprofit_margin": {"latest": 8},
            },
        },
    )
    monkeypatch.setattr(
        analytics_service,
        "analyze_valuation_percentile",
        lambda _ts_code: {"samples": 1, "percentiles": {"pe_ttm": {"percentile": 0.95}, "pb": {"percentile": 0.80}}},
    )

    assert analytics_service.calculate_stock_risk_score("000001.SZ") == {
        "ts_code": "000001.SZ",
        "score": 65.0,
        "grade": "HIGH",
        "breakdown": [
            {"factor": "roe<5", "delta": 12},
            {"factor": "debt_to_assets>70", "delta": 10},
            {"factor": "netprofit_margin<0", "delta": 12},
            {"factor": "grossprofit_margin<10", "delta": 6},
            {"factor": "roe下行", "delta": 5},
            {"factor": "PE 分位 >90%", "delta": 15},
            {"factor": "PB 分位 >75%", "delta": 5},
        ],
        "input": {
            "trends_summary": {"roe": 4.0, "debt_to_assets": 80, "netprofit_margin": -1, "grossprofit_margin": 8},
            "valuation_percentiles": {"pe_ttm": 0.95, "pb": 0.8},
        },
    }

    assert scoring.ANALYTICS_TREND_FLAT_RELATIVE_THRESHOLD == 0.02


def test_config_governance_event_extractor_and_factor_golden() -> None:
    assert event_extractor_service._extraction_confidence({"source": "cninfo"}, direct_ts_codes=True) == 0.88
    assert event_extractor_service._extraction_confidence({"source": "ths_hot"}, direct_ts_codes=True) == 0.76
    assert event_extractor_service._extraction_confidence({"source": "industry_fund_flow"}, direct_ts_codes=False) == 0.72
    assert event_extractor_service._extraction_confidence({"source": "unknown"}, direct_ts_codes=False) == 0.64
    assert scoring.EVENT_EXTRACTOR_DIRECT_MAPPING_CONFIDENCE == 0.85
    assert scoring.EVENT_EXTRACTOR_ENTITY_CONFIDENCE == 0.70

    assert [event_factor_service._validation_score({"verdict": value}) for value in [
        "confirmed",
        "contradicted",
        "price_reacted",
        "weak_reaction",
        "neutral",
        "unknown",
    ]] == [0.78, 0.30, 0.68, 0.56, 0.50, None]


def test_config_governance_modules_use_externalized_constants() -> None:
    assert confidence_engine.SOURCE_PROFILES is scoring.CONFIDENCE_SOURCE_PROFILES
    assert market_regime_service.BASE_FACTOR_WEIGHTS is scoring.MARKET_REGIME_BASE_FACTOR_WEIGHTS
    for module in (analytics_service, event_extractor_service, event_factor_service):
        source = module.__loader__.get_source(module.__name__)  # type: ignore[union-attr]
        assert "scoring." in source


def _stub_regime_compute(monkeypatch) -> dict[str, int]:
    """让 compute_market_regime 走全算路径（DB 快照=None），统计重算次数。"""
    from src.services.market import market_regime_service as mr

    calls = {"compute": 0}

    def fake_returns(window, sample_limit=0):
        calls["compute"] += 1
        return {"mean_return_pct": 1.0, "latest_up_ratio": 0.6, "samples": 100, "latest_trade_date": "2026-06-11"}

    monkeypatch.setattr(mr, "_latest_trade_date_value", lambda: date(2026, 6, 11))
    monkeypatch.setattr(mr, "_load_regime_snapshot", lambda _d: None)
    monkeypatch.setattr(mr, "_save_regime_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(mr, "_market_returns", fake_returns)
    monkeypatch.setattr(
        mr, "_style_spreads",
        lambda w, sample_limit=0: {"samples": 100, "small_minus_large": 0.5, "growth_minus_value": 0.3, "top_industry": "AI"},
    )
    return calls


def test_market_regime_redis_cache_hit_returns_bare_value(monkeypatch) -> None:
    """态1 命中：返 Redis 缓存裸 dict，不重算，不带 redis_cache 元字段。"""
    from src.infrastructure.cache import CacheRead
    from src.services.market import market_regime_service as mr

    calls = _stub_regime_compute(monkeypatch)
    cached = {"market_phase": "CACHED", "dynamic_weights": {"x": 1.0}}
    monkeypatch.setattr(mr, "get_json", lambda key: CacheRead(hit=True, value=dict(cached)))
    monkeypatch.setattr(mr, "set_json", lambda *a, **k: True)

    result = mr.compute_market_regime()
    assert result == cached
    assert calls["compute"] == 0  # 未重算
    assert "redis_cache" not in result  # 裸 dict，输出形不变


def test_market_regime_redis_cache_miss_computes_and_writes(monkeypatch) -> None:
    """态2 未命中：落实时算 + 按 latest_trade_date key 写 Redis。"""
    from src.infrastructure.cache import CacheRead
    from src.services.market import market_regime_service as mr

    calls = _stub_regime_compute(monkeypatch)
    writes: list[tuple[str, int]] = []
    monkeypatch.setattr(mr, "get_json", lambda key: CacheRead(hit=False))
    monkeypatch.setattr(mr, "set_json", lambda key, val, *, ttl_seconds: writes.append((key, ttl_seconds)) or True)

    result = mr.compute_market_regime()
    assert calls["compute"] > 0
    assert "redis_cache" not in result
    assert len(writes) == 1
    assert writes[0][0].endswith("market_regime:v1:2026-06-11")  # key 按 trade_date 单值


def test_market_regime_redis_unavailable_degrades_to_live_compute(monkeypatch) -> None:
    """态3 Redis 故障/断路：get_json hit=False+error → honest 落实时算，不抛、不造假。"""
    from src.infrastructure.cache import CacheRead
    from src.services.market import market_regime_service as mr

    calls = _stub_regime_compute(monkeypatch)
    monkeypatch.setattr(mr, "get_json", lambda key: CacheRead(hit=False, error="redis unavailable"))
    monkeypatch.setattr(mr, "set_json", lambda *a, **k: False)  # 写也失败

    result = mr.compute_market_regime()
    assert calls["compute"] > 0  # honest 实时算
    assert "market_phase" in result  # 返完整 regime，非报错/空


def test_market_regime_force_refresh_skips_read_and_overwrites(monkeypatch) -> None:
    """force_refresh：跳 Redis 读、重算、用默认 TTL 写（覆盖同 key 陈旧值）。"""
    from src.services.market import market_regime_service as mr

    calls = _stub_regime_compute(monkeypatch)
    writes: list[int] = []

    def _no_read(key):
        raise AssertionError("force_refresh 不应读 Redis")

    monkeypatch.setattr(mr, "get_json", _no_read)
    monkeypatch.setattr(mr, "set_json", lambda key, val, *, ttl_seconds: writes.append(ttl_seconds) or True)

    result = mr.compute_market_regime(force_refresh=True, cache_ttl_seconds=0)
    assert calls["compute"] > 0
    assert writes == [mr.MARKET_REGIME_CACHE_TTL_SECONDS]  # ttl=0 的 refresh 用默认窗口覆盖
    assert "market_phase" in result
