from src.services.report import stock_report_input_service as service


def test_report_input_snapshot_degrades_when_optional_sources_fail(monkeypatch) -> None:
    monkeypatch.setattr(
        service,
        "stock_data_quality",
        lambda code: {"grade": "B", "score": 76.5},
    )
    monkeypatch.setattr(
        service,
        "fetch_realtime_quote",
        lambda code: {"price": 12.34, "quote_time": "2026-06-06T10:00:00", "status": "OK"},
    )
    monkeypatch.setattr(service, "analyze_valuation", lambda code: {"pe_ttm": 15.2})
    monkeypatch.setattr(
        service,
        "analyze_valuation_percentile",
        lambda **kwargs: {"pe_percentile": 42.0},
    )
    monkeypatch.setattr(service, "detect_signals", lambda code, limit: {"signals": []})
    monkeypatch.setattr(
        service,
        "compute_factor_snapshot",
        lambda **kwargs: {
            "composite_score": 68.0,
            "summary": {"missing": ["growth"]},
        },
    )
    monkeypatch.setattr(
        service,
        "get_factor_history_summary",
        lambda **kwargs: {
            "latest_factor_date": "2026-06-11",
            "summary": {
                "confidence": "medium",
                "effective_positive_factors": [{"factor_name": "composite_score"}],
                "effective_negative_factors": [{"factor_name": "valuation"}],
            },
            "factors": [
                {
                    "factor_name": "composite_score",
                    "market_percentile": 0.82,
                }
            ],
        },
    )
    monkeypatch.setattr(service, "compute_market_regime", lambda: {"regime": "neutral"})

    def fail_research(code):
        raise RuntimeError("research unavailable")

    monkeypatch.setattr(service, "stock_research_conclusions", fail_research)

    result = service.stock_report_input_snapshot("000630.sz")

    assert result["ts_code"] == "000630.SZ"
    assert result["summary"]["current_price"] == 12.34
    assert result["summary"]["composite_score"] == 68.0
    assert result["summary"]["factor_history_latest_date"] == "2026-06-11"
    assert result["summary"]["factor_history_confidence"] == "medium"
    assert result["summary"]["composite_market_percentile"] == 0.82
    assert result["summary"]["factor_effective_positive"] == ["composite_score"]
    assert result["summary"]["factor_effective_negative"] == ["valuation"]
    assert result["summary"]["missing_factors"] == ["growth"]
    assert result["inputs"]["factor_history_summary"]["ok"] is True
    assert result["inputs"]["research_conclusions"]["ok"] is False
    assert result["inputs"]["research_conclusions"]["error"] == "research unavailable"


def test_report_input_snapshot_can_skip_research(monkeypatch) -> None:
    monkeypatch.setattr(service, "stock_data_quality", lambda code: {})
    monkeypatch.setattr(service, "fetch_realtime_quote", lambda code: {})
    monkeypatch.setattr(service, "analyze_valuation", lambda code: {})
    monkeypatch.setattr(service, "analyze_valuation_percentile", lambda **kwargs: {})
    monkeypatch.setattr(service, "detect_signals", lambda code, limit: {})
    monkeypatch.setattr(service, "compute_factor_snapshot", lambda **kwargs: {})
    monkeypatch.setattr(service, "get_factor_history_summary", lambda **kwargs: {})
    monkeypatch.setattr(service, "compute_market_regime", lambda: {})

    result = service.stock_report_input_snapshot("000001.SZ", include_research=False)

    assert result["inputs"]["research_conclusions"] == {"ok": False, "error": "disabled"}
    assert result["inputs"]["factor_history_summary"]["ok"] is True
