from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timedelta, timezone

import pytest

from src.api.response_models import PortfolioRiskExposure, PortfolioRiskSnapshot
from src.services.portfolio import portfolio_risk_service as risk
from src.services.portfolio import portfolio_risk_snapshot_service as snapshots
from src.services.report import report_input_snapshot_service as report_inputs


AS_OF = date(2026, 7, 20)
pytestmark = pytest.mark.unit


def test_public_models_document_only_additive_risk_honesty_fields() -> None:
    assert "input_version" in PortfolioRiskSnapshot.model_fields
    assert {"degraded", "degrade_reasons"} <= set(PortfolioRiskExposure.model_fields)


def _factor_document(ts_code: str, *, factor_date: date = AS_OF) -> dict:
    return {
        "document": {
            "ts_code": ts_code,
            "factor_date": factor_date.isoformat(),
            "composite_score": 70.0,
            "composite_direction": "POSITIVE",
            "factors": [{"key": key, "score": 70.0} for key in risk.FACTOR_KEYS],
            "summary": {"missing": [], "missing_actions": [], "missing_diagnostics": {}},
        },
        "data_as_of": factor_date,
        "factor_date": factor_date,
    }


def _overview() -> dict:
    return {
        "account_id": 7,
        "scope": "account",
        "total_market_value": 100_000.0,
        "current_cash": 20_000.0,
        "total_assets": 120_000.0,
        "current_cash_ratio": 1 / 6,
        "current_equity_ratio": 5 / 6,
        "price_source": "realtime",
        "quote_time": "2026-07-20T15:00:00+08:00",
        "top1_weight": 0.6,
        "top3_weight": 1.0,
        "hhi": 0.52,
        "cash_flow_summary": {"net": 20_000.0},
        "industry_exposure": [],
        "positions": [
            {
                "ts_code": "000001.SZ",
                "stock_name": "A",
                "industry": "银行",
                "weight": 0.6,
                "quantity": 6_000,
                "latest_price": 10.0,
                "market_value": 60_000.0,
                "price_source": "realtime",
                "quote_time": "2026-07-20T15:00:00+08:00",
            },
            {
                "ts_code": "600519.SH",
                "stock_name": "B",
                "industry": "食品饮料",
                "weight": 0.4,
                "quantity": 20,
                "latest_price": 2_000.0,
                "market_value": 40_000.0,
                "price_source": "realtime",
                "quote_time": "2026-07-20T15:00:00+08:00",
            },
        ],
    }


def _patch_risk_common(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        risk,
        "compute_market_regime",
        lambda: {"market_phase": "sideways", "dynamic_weights": {}, "style_tilts": []},
    )
    monkeypatch.setattr(risk, "latest_factor_data_date", lambda: AS_OF)
    monkeypatch.setattr(risk, "enqueue_factor_snapshot_refresh", lambda *_args, **_kwargs: None)


def test_all_factor_failures_keep_weighted_placeholders_and_degrade(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_risk_common(monkeypatch)
    monkeypatch.setattr(risk, "read_latest_factor_snapshot_documents", lambda _codes: {})

    def fail(ts_code: str, *, persist: bool) -> dict:
        raise RuntimeError(f"raw secret for {ts_code} at /Users/private/input.csv")

    monkeypatch.setattr(risk, "compute_factor_snapshot", fail)

    result = risk.analyze_portfolio_risk_exposure(overview=_overview())

    assert result["freshness"] == "degraded"
    assert result["data_as_of"] is None
    assert result["degraded"] is True
    assert result["confidence"] == {
        "score": 0.0,
        "level": "LOW",
        "missing_weight": 1.0,
        "factor_coverage_avg": 0.0,
        "position_weight_covered": 0.0,
    }
    details = result["position_factor_details"]
    assert [(row["ts_code"], row["weight"], row["market_value"]) for row in details] == [
        ("000001.SZ", 0.6, 60_000.0),
        ("600519.SH", 0.4, 40_000.0),
    ]
    assert all(set(row["missing_factors"]) == set(risk.FACTOR_KEYS) for row in details)
    assert all(set(row["scores"]) == set(risk.FACTOR_KEYS) for row in details)
    assert "/Users" not in str(result["errors"])
    assert "raw secret" not in str(result["errors"])


def test_partial_factor_failure_uses_real_failed_weight_and_success_date(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_risk_common(monkeypatch)
    monkeypatch.setattr(
        risk,
        "read_latest_factor_snapshot_documents",
        lambda _codes: {"000001.SZ": _factor_document("000001.SZ")},
    )
    monkeypatch.setattr(
        risk,
        "compute_factor_snapshot",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("bad second holding")),
    )

    result = risk.analyze_portfolio_risk_exposure(overview=_overview())

    assert result["freshness"] == "degraded"
    assert result["data_as_of"] == AS_OF.isoformat()
    assert result["confidence"]["missing_weight"] == 0.4
    assert result["confidence"]["position_weight_covered"] == 0.6
    assert 0 < result["confidence"]["score"] < 100
    assert len(result["position_factor_details"]) == 2


@pytest.mark.parametrize("cash", [0.0, 100_000.0])
def test_empty_or_cash_only_portfolio_is_not_a_data_failure(monkeypatch: pytest.MonkeyPatch, cash: float) -> None:
    _patch_risk_common(monkeypatch)
    monkeypatch.setattr(risk, "read_latest_factor_snapshot_documents", lambda codes: {} if codes == [] else pytest.fail("unexpected codes"))
    monkeypatch.setattr(risk, "latest_factor_data_date", lambda: pytest.fail("empty portfolio must not read factor date"))
    overview = {
        **_overview(),
        "positions": [],
        "total_market_value": 0.0,
        "current_cash": cash,
        "total_assets": cash,
        "current_cash_ratio": 1.0 if cash else 0.0,
        "current_equity_ratio": 0.0,
        "top1_weight": 0.0,
        "top3_weight": 0.0,
        "hhi": 0.0,
    }

    result = risk.analyze_portfolio_risk_exposure(overview=overview)

    assert result["freshness"] == "fresh"
    assert result["degraded"] is False
    assert result["errors"] == []
    assert result["factor_budget"]["status"] == "OK"
    assert result["risk_drivers"] == []
    assert result["confidence"]["score"] == 100.0


def test_input_version_is_canonical_and_changes_for_every_weight_bearing_input() -> None:
    overview = _overview()
    evidence = {
        "trades": {"row_count": 2, "latest_updated_at": "2026-07-20T08:00:00Z", "content_digest": "trade-a"},
        "factor_documents": [
            {"ts_code": "000001.SZ", "factor_date": "2026-07-20", "document_digest": "factor-a"},
            {"ts_code": "600519.SH", "factor_date": "2026-07-20", "document_digest": "factor-b"},
        ],
    }

    def version(candidate_overview: dict, candidate_evidence: dict) -> str:
        return snapshots._build_input_version(
            user_id=3,
            account_id=7,
            portfolio_id=0,
            overview=candidate_overview,
            evidence=candidate_evidence,
        )

    baseline = version(overview, evidence)
    reversed_overview = deepcopy(overview)
    reversed_overview["positions"].reverse()
    assert version(reversed_overview, deepcopy(evidence)) == baseline

    changes: list[tuple[dict, dict]] = []
    position_changed = deepcopy(overview)
    position_changed["positions"][0]["quantity"] += 1
    changes.append((position_changed, deepcopy(evidence)))
    trade_changed = deepcopy(evidence)
    trade_changed["trades"]["content_digest"] = "trade-b"
    changes.append((deepcopy(overview), trade_changed))
    factor_changed = deepcopy(evidence)
    factor_changed["factor_documents"][0]["document_digest"] = "factor-c"
    changes.append((deepcopy(overview), factor_changed))
    quote_changed = deepcopy(overview)
    quote_changed["positions"][0]["latest_price"] = 10.01
    quote_changed["positions"][0]["quote_time"] = "2026-07-20T15:00:01+08:00"
    changes.append((quote_changed, deepcopy(evidence)))
    cash_changed = deepcopy(overview)
    cash_changed["current_cash"] += 1
    changes.append((cash_changed, deepcopy(evidence)))

    assert all(version(candidate_overview, candidate_evidence) != baseline for candidate_overview, candidate_evidence in changes)


def test_input_evidence_is_one_scoped_query(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_fetch(sql: str, params: dict) -> dict:
        calls.append((sql, params))
        return {"trades": {"row_count": 1}, "factor_documents": []}

    monkeypatch.setattr(snapshots, "fetch_one", fake_fetch)
    result = snapshots._load_input_version_evidence(
        user_id=9,
        account_id=7,
        ts_codes=["600519.SH", "000001.SZ", "600519.SH"],
    )

    assert result["trades"]["row_count"] == 1
    assert len(calls) == 1
    sql, params = calls[0]
    assert "FROM account_trades" in sql and "FROM factor_snapshot_documents" in sql
    assert "user_id = :user_id" in sql and "account_id = :account_id" in sql
    assert params["ts_codes"] == ["000001.SZ", "600519.SH"]


def test_snapshot_db_hit_rejects_wrong_input_version_and_old_query_version(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}
    monkeypatch.setattr(snapshots, "_snapshot_table_exists", lambda: True)

    def fake_fetch(sql: str, params: dict) -> dict:
        captured.update(params)
        return {"snapshot": {"input_version": "old-input"}, "generated_at": datetime.now(timezone.utc)}

    monkeypatch.setattr(snapshots, "fetch_one", fake_fetch)
    assert snapshots._load_snapshot(
        user_id=3,
        account_id=7,
        portfolio_id=0,
        latest_trade_date=AS_OF,
        realtime=True,
        policy_key="policy",
        input_version="new-input",
    ) is None
    assert captured["query_version"] == snapshots.PORTFOLIO_RISK_QUERY_VERSION
    assert captured["query_version"] != "v1"


def test_worker_style_get_without_overview_builds_canonical_input_before_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    overview = _overview()
    calls: dict[str, object] = {}
    monkeypatch.setattr(snapshots.account_workspace_service, "account_analysis_overview", lambda *args, **kwargs: calls.setdefault("overview", overview))
    monkeypatch.setattr(snapshots, "_latest_trade_date", lambda: AS_OF)

    def fake_version(**kwargs):
        calls["version_overview"] = kwargs["overview"]
        return "portfolio_risk_input_v2:abc", True

    monkeypatch.setattr(snapshots, "_resolve_input_version", fake_version)
    monkeypatch.setattr(snapshots, "get_or_set_json", lambda key, _loader, **_kwargs: {"key": key})

    result = snapshots.get_portfolio_risk_snapshot(user_id=3, account_id=7, overview=None)

    assert calls["overview"] is overview
    assert calls["version_overview"] is overview
    assert "portfolio_risk_input_v2:abc" in result["key"]


def _table_gate(status: str = "fresh") -> dict:
    return {
        "status": status,
        "grade": "OK" if status == "fresh" else "DEGRADED",
        "as_of": AS_OF.isoformat(),
        "datasets": [],
        "reasons": [],
        "stale_count": int(status == "stale"),
        "missing_count": int(status == "missing"),
    }


def test_target_gate_missing_and_stale_override_fresh_table_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        {"dataset": "daily", "latest": AS_OF},
        {"dataset": "daily_basic", "latest": AS_OF},
        {"dataset": "adj_factors", "latest": AS_OF},
        {"dataset": "factor_snapshots", "latest": None},
    ]
    monkeypatch.setattr(report_inputs, "fetch_all", lambda *_args, **_kwargs: rows)
    missing = report_inputs._target_input_quality_gate(ts_code="000001.SZ", as_of=AS_OF, include_live_flows=False)
    combined = report_inputs._combine_input_quality_gates(table_gate=_table_gate(), target_gate=missing)
    assert missing["status"] == "missing"
    assert combined["status"] == "missing" and combined["grade"] == "DEGRADED"

    for row in rows:
        row["latest"] = AS_OF.replace(day=19)
    stale = report_inputs._target_input_quality_gate(ts_code="000001.SZ", as_of=AS_OF, include_live_flows=False)
    combined = report_inputs._combine_input_quality_gates(table_gate=_table_gate(), target_gate=stale)
    assert stale["status"] == "stale"
    assert stale["stale_count"] == 4
    assert combined["status"] == "stale"


def test_market_anchor_ignores_target_and_requires_ready_summary_and_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_fetch_one(sql: str) -> dict:
        calls.append(sql)
        return {"registry_latest": AS_OF, "summary_latest": AS_OF, "trusted": True}

    monkeypatch.setattr(report_inputs, "fetch_one", fake_fetch_one)

    anchored = report_inputs._latest_trade_date("000001.SZ")
    assert anchored == AS_OF
    assert report_inputs._anchor_evidence(anchored) == {
        "trusted": True,
        "registry_latest": AS_OF.isoformat(),
        "summary_latest": AS_OF.isoformat(),
        "candidate_date": AS_OF.isoformat(),
        "reason": None,
    }
    assert len(calls) == 1
    sql = calls[0]
    assert "data_coverage_summary_state" in sql
    assert "data_sync_progress" in sql
    assert "status = 'READY'" in sql and "status = 'OK'" in sql
    assert "registry.latest = summary.latest" in sql
    assert "MAX(summary.latest)" in sql
    assert "AS registry_latest" in sql and "AS summary_latest" in sql and "AS trusted" in sql
    assert "WHERE ts_code" not in sql
    assert all(f"FROM {table}" not in sql for table in ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors"))


@pytest.mark.parametrize(
    ("row", "expected_date", "expected_reason"),
    [
        (
            {"registry_latest": AS_OF, "summary_latest": date(2026, 7, 19), "trusted": False},
            AS_OF,
            "market_anchor_mismatch",
        ),
        (
            {"registry_latest": AS_OF, "summary_latest": None, "trusted": False},
            AS_OF,
            "market_anchor_summary_missing",
        ),
        (
            {"registry_latest": None, "summary_latest": date(2026, 7, 19), "trusted": False},
            date(2026, 7, 19),
            "market_anchor_registry_missing",
        ),
        (
            {"registry_latest": None, "summary_latest": None, "trusted": False},
            AS_OF,
            "market_anchor_missing",
        ),
    ],
)
def test_untrusted_market_anchor_uses_candidate_without_raising(
    monkeypatch: pytest.MonkeyPatch,
    row: dict,
    expected_date: date,
    expected_reason: str,
) -> None:
    monkeypatch.setattr(report_inputs, "fetch_one", lambda *_args, **_kwargs: row)
    monkeypatch.setattr(report_inputs, "_shanghai_today", lambda: AS_OF)

    anchored = report_inputs._latest_trade_date("000001.SZ")

    assert anchored == expected_date
    assert report_inputs._anchor_evidence(anchored)["trusted"] is False
    assert report_inputs._anchor_evidence(anchored)["reason"] == expected_reason
    monkeypatch.setattr(
        report_inputs,
        "fetch_all",
        lambda *_args, **_kwargs: [
            {"dataset": dataset, "latest": expected_date}
            for dataset in ("daily", "daily_basic", "adj_factors", "factor_snapshots")
        ],
    )
    gate = report_inputs._target_input_quality_gate(
        ts_code="000001.SZ",
        as_of=anchored,
        include_live_flows=False,
        anchor=report_inputs._anchor_evidence(anchored),
    )
    assert gate["status"] == "missing" and gate["grade"] == "DEGRADED"
    assert gate["missing_count"] == 4
    assert gate["anchor"]["reason"] == expected_reason


def test_market_anchor_query_failure_uses_shanghai_date_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        report_inputs,
        "fetch_one",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("dsn secret")),
    )
    monkeypatch.setattr(report_inputs, "_shanghai_today", lambda: AS_OF)

    anchored = report_inputs._latest_trade_date("000001.SZ")

    assert anchored == AS_OF
    assert report_inputs._anchor_evidence(anchored)["reason"] == "market_anchor_query_failed"
    assert "dsn secret" not in str(report_inputs._anchor_evidence(anchored))
    monkeypatch.setattr(
        report_inputs,
        "fetch_all",
        lambda *_args, **_kwargs: [
            {"dataset": dataset, "latest": AS_OF}
            for dataset in ("daily", "daily_basic", "adj_factors", "factor_snapshots")
        ],
    )
    gate = report_inputs._target_input_quality_gate(
        ts_code="000001.SZ",
        as_of=anchored,
        include_live_flows=False,
        anchor=report_inputs._anchor_evidence(anchored),
    )
    assert gate["status"] == "missing" and gate["grade"] == "DEGRADED"


def test_target_gate_fresh_and_live_flow_switch_use_one_bounded_union(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_fetch(sql: str, params: dict) -> list[dict]:
        calls.append((sql, params))
        datasets = ["daily", "daily_basic", "adj_factors", "factor_snapshots"]
        if "ts_stock_fund_flows" in sql:
            datasets.append("stock_fund_flow_daily")
        assert params == {
            "ts_code": "000001.SZ",
            "as_of": AS_OF,
            "flow_start": AS_OF - timedelta(days=45),
            "flow_end": AS_OF,
        }
        return [{"dataset": dataset, "latest": AS_OF} for dataset in datasets]

    monkeypatch.setattr(report_inputs, "fetch_all", fake_fetch)
    base = report_inputs._target_input_quality_gate(ts_code="000001.SZ", as_of=AS_OF, include_live_flows=False)
    live = report_inputs._target_input_quality_gate(ts_code="000001.SZ", as_of=AS_OF, include_live_flows=True)

    assert base["status"] == live["status"] == "fresh"
    base_sql, live_params = calls[0][0], calls[1][1]
    live_sql = calls[1][0]
    assert "ts_stock_fund_flows" not in base_sql
    assert "ts_stock_fund_flows" in live_sql
    assert "data_coverage_summary_state" in live_sql
    assert "data_coverage_summary" in live_sql
    assert "factor_snapshot_documents" in live_sql
    assert "ts_factor_snapshots" not in live_sql
    assert "document ? 'composite_score'" in live_sql
    assert "jsonb_typeof(document -> 'summary') = 'object'" in live_sql
    assert "jsonb_typeof(document -> 'summary' -> 'missing') = 'array'" in live_sql
    assert "jsonb_array_length(document -> 'factors') > 0" in live_sql
    for table in ("ts_daily_quotes", "ts_daily_basic", "ts_adj_factors"):
        assert f"FROM {table}" not in live_sql
        assert f"MAX({table}" not in live_sql
    assert "trade_date >= :flow_start" in live_sql
    assert "trade_date <= :flow_end" in live_sql
    assert live_params["flow_start"] == date(2026, 6, 5)
    assert live_params["flow_end"] == AS_OF
    assert len(calls) == 2  # exactly one target-coverage query per helper invocation


@pytest.mark.parametrize(
    ("document", "expected_status"),
    [
        (
            {
                "composite_score": 70.0,
                "factors": [{"key": "quality", "score": 70.0}],
                "summary": {"missing": []},
            },
            "fresh",
        ),
        ({"composite_score": 70.0, "factors": [], "summary": {"missing": []}}, "missing"),
        ({"composite_score": 70.0, "factors": [{"key": "quality"}], "summary": None}, "missing"),
        ({"factors": [{"key": "quality"}], "summary": {"missing": []}}, "missing"),
        (
            {
                "composite_score": 70.0,
                "factors": [{"key": "quality"}],
                "summary": {"missing": "quality"},
            },
            "missing",
        ),
    ],
)
def test_factor_target_gate_requires_complete_canonical_document(
    monkeypatch: pytest.MonkeyPatch,
    document: dict,
    expected_status: str,
) -> None:
    from src.services.report.report_readiness_service import _readiness_factor_document

    readiness_complete = _readiness_factor_document({"document": document}) is not None
    factors_complete = isinstance(document.get("factors"), list) and bool(document.get("factors"))
    latest = AS_OF if readiness_complete and factors_complete else None
    monkeypatch.setattr(
        report_inputs,
        "fetch_all",
        lambda *_args, **_kwargs: [
            {"dataset": "daily", "latest": AS_OF},
            {"dataset": "daily_basic", "latest": AS_OF},
            {"dataset": "adj_factors", "latest": AS_OF},
            {"dataset": "factor_snapshots", "latest": latest},
        ],
    )

    gate = report_inputs._target_input_quality_gate(
        ts_code="000001.SZ",
        as_of=AS_OF,
        include_live_flows=False,
    )

    assert gate["status"] == expected_status
    factor = next(row for row in gate["datasets"] if row["dataset"] == "factor_snapshots")
    assert factor["latest_trade_date"] == (AS_OF.isoformat() if expected_status == "fresh" else None)


def test_target_gate_query_failure_is_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(report_inputs, "fetch_all", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("dsn secret")))
    result = report_inputs._target_input_quality_gate(ts_code="000001.SZ", as_of=AS_OF, include_live_flows=False)
    assert result["status"] == "missing"
    assert result["missing_count"] == 4
    assert "dsn secret" not in str(result)


@pytest.mark.parametrize(
    ("anchor_row", "anchor_raises", "expected_date", "expected_reason"),
    [
        (
            {"registry_latest": AS_OF, "summary_latest": date(2026, 7, 19), "trusted": False},
            False,
            AS_OF,
            "market_anchor_mismatch",
        ),
        (
            {"registry_latest": AS_OF, "summary_latest": None, "trusted": False},
            False,
            AS_OF,
            "market_anchor_summary_missing",
        ),
        (
            {"registry_latest": None, "summary_latest": date(2026, 7, 19), "trusted": False},
            False,
            date(2026, 7, 19),
            "market_anchor_registry_missing",
        ),
        (
            {"registry_latest": None, "summary_latest": None, "trusted": False},
            False,
            AS_OF,
            "market_anchor_missing",
        ),
        ({}, True, AS_OF, "market_anchor_query_failed"),
    ],
)
def test_untrusted_anchor_get_and_public_route_keep_success_shape(
    monkeypatch: pytest.MonkeyPatch,
    anchor_row: dict,
    anchor_raises: bool,
    expected_date: date,
    expected_reason: str,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.api import analytics_routes
    from src.services.ops.auth_service import CurrentUser

    calls = {"anchor": 0, "target": 0}

    def fake_fetch_one(sql: str, *_args, **_kwargs) -> dict:
        assert "AS registry_latest" in sql
        calls["anchor"] += 1
        if anchor_raises:
            raise RuntimeError("dsn secret")
        return anchor_row

    def fake_fetch_all(_sql: str, _params: dict) -> list[dict]:
        calls["target"] += 1
        return [
            {"dataset": dataset, "latest": expected_date}
            for dataset in ("daily", "daily_basic", "adj_factors", "factor_snapshots")
        ]

    monkeypatch.setattr(report_inputs, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(report_inputs, "fetch_all", fake_fetch_all)
    monkeypatch.setattr(report_inputs, "_snapshot_table_exists", lambda: False)
    monkeypatch.setattr(report_inputs, "_save_snapshot", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(report_inputs, "set_json", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(report_inputs, "get_or_set_json", lambda _key, loader, **_kwargs: loader())
    monkeypatch.setattr(report_inputs, "_shanghai_today", lambda: AS_OF)
    monkeypatch.setattr(report_inputs, "assess_required_datasets", lambda *_args, **_kwargs: _table_gate())
    monkeypatch.setattr(
        report_inputs,
        "stock_report_input_snapshot",
        lambda *_args, **_kwargs: {"summary": {}, "inputs": {}, "data_quality": {}},
    )

    user = CurrentUser(7, "owner", None, None, "USER", "ACTIVE")
    app = FastAPI()
    app.include_router(analytics_routes.router)
    app.dependency_overrides[analytics_routes.current_user] = lambda: user
    response = TestClient(app).get(
        "/analytics/stocks/000001.SZ/report-input-snapshot",
        params={"include_research": "true", "include_live_flows": "false", "force_refresh": "false"},
    )

    assert response.status_code == 200
    envelope = response.json()
    assert envelope["success"] is True and envelope["message"] == "ok"
    data = envelope["data"]
    assert data["status"] == "missing" and data["grade"] == "DEGRADED"
    assert data["latest_trade_date"] == expected_date.isoformat()
    assert data["target_gate"]["anchor"]["trusted"] is False
    assert data["target_gate"]["anchor"]["reason"] == expected_reason
    assert data["snapshot"]["snapshot_hit"] is False
    assert calls == {"anchor": 1, "target": 1}


def test_target_gate_version_keeps_redis_and_db_hits_bound_to_exact_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target_gate = {
        "status": "fresh",
        "as_of": AS_OF.isoformat(),
        "anchor": report_inputs._trusted_explicit_anchor(AS_OF),
        "datasets": [{"dataset": "daily", "latest_trade_date": AS_OF.isoformat()}],
    }
    target_version = report_inputs._target_gate_version(target_gate)
    observed: dict[str, object] = {}

    def fake_fetch_one(_sql: str, params: dict) -> dict:
        observed.update(params)
        return {
            "snapshot": {"target_gate": deepcopy(target_gate), "status": "fresh"},
            "input_summary": {},
            "generated_at": datetime(2026, 7, 20, tzinfo=timezone.utc),
        }

    monkeypatch.setattr(report_inputs, "_snapshot_table_exists", lambda: True)
    monkeypatch.setattr(report_inputs, "fetch_one", fake_fetch_one)
    hit = report_inputs._load_snapshot(
        ts_code="000001.SZ",
        account_id=7,
        latest_trade_date=AS_OF,
        include_research=True,
        include_live_flows=False,
        target_version=target_version,
    )
    assert hit is not None and hit["snapshot"]["snapshot_hit"] is True
    assert observed["query_version"] == report_inputs.REPORT_INPUT_QUERY_VERSION == "target_coverage_v3"

    old_gate = deepcopy(target_gate)
    old_gate.pop("anchor")  # pre-R2 fresh snapshot did not bind anchor trust evidence
    assert report_inputs._load_snapshot(
        ts_code="000001.SZ",
        account_id=7,
        latest_trade_date=AS_OF,
        include_research=True,
        include_live_flows=False,
        target_version=report_inputs._target_gate_version(old_gate),
    ) is None

    current_key = report_inputs._redis_key(
        ts_code="000001.SZ",
        account_id=7,
        latest_trade_date=AS_OF,
        include_research=True,
        include_live_flows=False,
        target_version=target_version,
    )
    old_key = report_inputs._redis_key(
        ts_code="000001.SZ",
        account_id=7,
        latest_trade_date=AS_OF,
        include_research=True,
        include_live_flows=False,
        target_version=report_inputs._target_gate_version(old_gate),
    )
    assert current_key != old_key

    untrusted_gate = deepcopy(target_gate)
    untrusted_gate["status"] = "missing"
    untrusted_gate["anchor"] = {
        "trusted": False,
        "registry_latest": AS_OF.isoformat(),
        "summary_latest": "2026-07-19",
        "candidate_date": AS_OF.isoformat(),
        "reason": "market_anchor_mismatch",
    }
    untrusted_version = report_inputs._target_gate_version(untrusted_gate)
    assert untrusted_version not in {target_version, report_inputs._target_gate_version(old_gate)}
    assert report_inputs._load_snapshot(
        ts_code="000001.SZ",
        account_id=7,
        latest_trade_date=AS_OF,
        include_research=True,
        include_live_flows=False,
        target_version=untrusted_version,
    ) is None
