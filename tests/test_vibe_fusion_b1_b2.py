from pathlib import Path
from datetime import datetime
from decimal import Decimal

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from src.api.auth_dependencies import current_user
from src.api.decision_journal_routes import router as decision_journal_router
from src.api.router import router
from src.infrastructure.postgres import session_scope
from src.infrastructure.sql_identifiers import ALLOWED_TABLE_COLUMNS
from src.services.ops.auth_service import CurrentUser
from src.services.ops import decision_journal_service
from src.services.data_sync.task_handlers import known_task_types
from src.schedulers.jobs import register_default_jobs
from src.services.data_sync.scheduler_service import list_jobs
from src.services import alert_rule_service


def _routes() -> dict[str, set[str]]:
    rows: dict[str, set[str]] = {}
    for route in router.routes:
        if isinstance(route, APIRoute):
            rows.setdefault(route.path, set()).update(route.methods or set())
    return rows


def test_vibe_fusion_b1_b2_migrations_and_schema_are_incremental() -> None:
    b1 = Path("alembic/versions/20260615_038_vibe_fusion_trade_plans.py").read_text(encoding="utf-8")
    b2 = Path("alembic/versions/20260615_039_vibe_fusion_alert_rules.py").read_text(encoding="utf-8")
    schema = Path("src/infrastructure/schema.py").read_text(encoding="utf-8")
    routes = Path("src/api/decision_journal_routes.py").read_text(encoding="utf-8")

    assert 'revision = "20260615_038"' in b1
    assert 'down_revision = "20260611_037"' in b1
    assert "CREATE TABLE IF NOT EXISTS trade_plans" in b1
    assert "idx_trade_plans_portfolio_status" in b1
    assert "计划仓位占比(0–1 小数)" in b1
    assert "计划仓位占比(0–1 小数)" in schema
    assert "position_pct: Decimal | None = Field(default=None, ge=0, le=1)" in routes

    assert 'revision = "20260615_039"' in b2
    assert 'down_revision = "20260615_038"' in b2
    assert "CREATE TABLE IF NOT EXISTS alert_rules" in b2
    assert "CREATE TABLE IF NOT EXISTS alert_triggers" in b2
    assert "CREATE TABLE IF NOT EXISTS action_queue" in b2

    for table in ("trade_plans", "alert_rules", "alert_triggers", "action_queue"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in schema
        assert f'"{table}"' in schema


def test_vibe_fusion_b1_b2_routes_are_registered() -> None:
    routes = _routes()

    assert "POST" in routes["/trade-plans"]
    assert "GET" in routes["/trade-plans"]
    assert "GET" in routes["/trade-plans/{plan_id}"]
    assert "PATCH" in routes["/trade-plans/{plan_id}"]
    assert "POST" in routes["/trade-plans/{plan_id}/link-trade"]
    assert "GET" in routes["/decision-journal"]

    assert "POST" in routes["/alert-rules"]
    assert "GET" in routes["/alert-rules"]
    assert "GET" in routes["/alert-rules/{rule_id}"]
    assert "PATCH" in routes["/alert-rules/{rule_id}"]
    assert "DELETE" in routes["/alert-rules/{rule_id}"]
    assert "GET" in routes["/alert-rules/{rule_id}/triggers"]
    assert "GET" in routes["/action-queue"]
    assert "POST" in routes["/action-queue/{action_id}/ack"]
    assert "POST" in routes["/action-queue/{action_id}/resolve"]


def test_vibe_fusion_routes_map_lookup_failures_to_404() -> None:
    decision_source = Path("src/api/decision_journal_routes.py").read_text(encoding="utf-8")
    alert_source = Path("src/api/alert_rule_routes.py").read_text(encoding="utf-8")

    assert "except LookupError as exc:" in decision_source
    assert "raise HTTPException(status_code=404, detail=str(exc)) from exc" in decision_source
    assert "except LookupError as exc:" in alert_source
    assert "raise HTTPException(status_code=404, detail=str(exc)) from exc" in alert_source
    assert "except ValueError" in decision_source
    assert "except ValueError" in alert_source


def test_trade_plan_position_pct_is_decimal_ratio_contract(monkeypatch) -> None:
    app = FastAPI()
    app.include_router(decision_journal_router)
    app.dependency_overrides[current_user] = lambda: CurrentUser(
        id=7,
        username="pytest",
        display_name=None,
        email=None,
        role="USER",
        status="ACTIVE",
    )
    client = TestClient(app, raise_server_exceptions=False)

    created: dict[str, object] = {}
    updated: dict[str, object] = {}

    def fake_create(user_id: int, payload: dict[str, object]) -> dict[str, object]:
        created.update(payload)
        return {"id": 1, "user_id": user_id, **payload}

    def fake_update(user_id: int, plan_id: int, payload: dict[str, object]) -> dict[str, object]:
        updated.update(payload)
        return {"id": plan_id, "user_id": user_id, **payload}

    monkeypatch.setattr(decision_journal_service, "create_trade_plan", fake_create)
    monkeypatch.setattr(decision_journal_service, "update_trade_plan", fake_update)

    create_overflow = client.post(
        "/trade-plans",
        json={"ts_code": "000001.SZ", "direction": "BUY", "source_report_id": 1, "position_pct": 1.5},
    )
    assert create_overflow.status_code == 400
    assert set(create_overflow.json()) == {"detail"}

    patch_overflow = client.patch("/trade-plans/1", json={"position_pct": 1.5})
    assert patch_overflow.status_code == 400
    assert set(patch_overflow.json()) == {"detail"}

    create_ok = client.post(
        "/trade-plans",
        json={"ts_code": "000001.SZ", "direction": "BUY", "source_report_id": 1, "position_pct": 0.3},
    )
    assert create_ok.status_code == 200
    assert created["position_pct"] == Decimal("0.3")

    patch_ok = client.patch("/trade-plans/1", json={"position_pct": 0.3})
    assert patch_ok.status_code == 200
    assert updated["position_pct"] == Decimal("0.3")


def test_vibe_fusion_dynamic_patch_columns_are_whitelisted() -> None:
    assert {
        "status",
        "plan_price",
        "position_pct",
        "position_shares",
        "stop_loss_price",
        "take_profit_price",
        "valid_until",
        "rationale",
        "linked_trade_id",
        "filled_at",
        "filled_price",
        "realized_pnl",
        "realized_pnl_ratio",
        "evaluated_at",
        "updated_at",
    }.issubset(ALLOWED_TABLE_COLUMNS["trade_plans"])

    assert {
        "status",
        "comparator",
        "threshold_value",
        "params",
        "cooldown_seconds",
        "notify_channels",
        "valid_until",
        "last_evaluated_at",
        "last_eval_price",
        "last_distance_pct",
        "last_triggered_at",
        "updated_at",
    }.issubset(ALLOWED_TABLE_COLUMNS["alert_rules"])

    assert {"status", "priority", "acked_at", "resolved_at", "updated_at"}.issubset(
        ALLOWED_TABLE_COLUMNS["action_queue"]
    )


def test_vibe_fusion_alert_rule_evaluation_status_and_major_negative_guard(monkeypatch) -> None:
    captured: dict[str, object] = {}

    monkeypatch.setattr(alert_rule_service, "get_stock_name", lambda ts_code: "测试股")
    monkeypatch.setattr(alert_rule_service, "assert_account_owned", lambda **_kwargs: {"id": 17})

    def fake_insert(_sql: str, params: dict[str, object]) -> dict[str, object]:
        captured.update(params)
        return {"id": 1, **params}

    monkeypatch.setattr(alert_rule_service, "fetch_one_returning", fake_insert)

    for rule_type in ("DROP_BELOW_COST_PCT", "VALUATION_LOW_PCTL"):
        captured.clear()
        payload = {
            "ts_code": "000001.SZ",
            "rule_type": rule_type,
            "threshold_value": "10",
            "status": "ACTIVE",
            "params": {"source": "pytest"},
        }
        if rule_type == "DROP_BELOW_COST_PCT":
            payload["account_id"] = 17
        row = alert_rule_service.create_alert_rule(
            7,
            payload,
        )

        assert row["status"] == "ACTIVE"
        assert row["evaluation_status"] == "WIRED"
        assert captured["status"] == "ACTIVE"
        assert "unsupported_reason" not in str(captured["params"])

    row = alert_rule_service.create_alert_rule(
        7,
        {
            "ts_code": "000001.SZ",
            "rule_type": "MAJOR_NEGATIVE_EVENT",
            "threshold_value": "10",
            "status": "ACTIVE",
            "params": {"source": "pytest"},
        },
    )

    assert row["evaluation_status"] == "WIRED"
    assert row["status"] == "ACTIVE"
    assert captured["status"] == "ACTIVE"
    assert "unsupported_reason" not in str(captured["params"])


def test_vibe_fusion_alert_rule_list_adds_evaluation_status(monkeypatch) -> None:
    monkeypatch.setattr(
        alert_rule_service,
        "fetch_page",
        lambda *_args, **_kwargs: {
            "rows": [
                {"id": 1, "rule_type": "PRICE_REACH_BUY"},
                {"id": 2, "rule_type": "DROP_BELOW_COST_PCT"},
                {"id": 3, "rule_type": "VALUATION_LOW_PCTL"},
                {"id": 4, "rule_type": "MAJOR_NEGATIVE_EVENT"},
            ],
            "total": 4,
            "limit": 50,
            "offset": 0,
        },
    )

    page = alert_rule_service.list_alert_rules(7)

    assert [row["evaluation_status"] for row in page["rows"]] == [
        "WIRED",
        "WIRED",
        "WIRED",
        "WIRED",
    ]


def test_p3_unknown_alert_rule_evaluation_status_is_not_wired() -> None:
    assert alert_rule_service._evaluation_status("UNKNOWN_RULE_TYPE") == "MODELED_NOT_WIRED"


def test_vibe_fusion_major_negative_event_can_remain_active(monkeypatch) -> None:
    captured: dict[str, object] = {}

    monkeypatch.setattr(alert_rule_service, "get_stock_name", lambda ts_code: "测试股")

    def fake_insert(_sql: str, params: dict[str, object]) -> dict[str, object]:
        captured.update(params)
        return {"id": 1, **params}

    monkeypatch.setattr(alert_rule_service, "fetch_one_returning", fake_insert)

    row = alert_rule_service.create_alert_rule(
        7,
        {
            "ts_code": "000001.SZ",
            "rule_type": "MAJOR_NEGATIVE_EVENT",
            "threshold_value": "0.6",
            "status": "ACTIVE",
            "params": {"source": "pytest"},
        },
    )

    assert row["status"] == "ACTIVE"
    assert row["evaluation_status"] == "WIRED"
    assert captured["status"] == "ACTIVE"
    assert "unsupported_reason" not in str(captured["params"])


def test_vibe_fusion_price_threshold_alert_rules_can_remain_active(monkeypatch) -> None:
    captured: dict[str, object] = {}

    monkeypatch.setattr(alert_rule_service, "get_stock_name", lambda ts_code: "测试股")

    def fake_insert(_sql: str, params: dict[str, object]) -> dict[str, object]:
        captured.update(params)
        return {"id": 2, **params}

    monkeypatch.setattr(alert_rule_service, "fetch_one_returning", fake_insert)

    row = alert_rule_service.create_alert_rule(
        7,
        {
            "ts_code": "000001.SZ",
            "rule_type": "PRICE_REACH_BUY",
            "threshold_value": "10",
            "status": "ACTIVE",
            "params": {"source": "pytest"},
        },
    )

    assert row["status"] == "ACTIVE"
    assert captured["status"] == "ACTIVE"
    assert "unsupported_reason" not in str(captured["params"])


def test_vibe_fusion_alert_rule_responses_include_intraday_price_basis(monkeypatch) -> None:
    captured: dict[str, object] = {}

    monkeypatch.setattr(alert_rule_service, "get_stock_name", lambda ts_code: "测试股")

    def fake_insert(_sql: str, params: dict[str, object]) -> dict[str, object]:
        captured.update(params)
        return {"id": 2, **params}

    monkeypatch.setattr(alert_rule_service, "fetch_one_returning", fake_insert)

    row = alert_rule_service.create_alert_rule(
        7,
        {
            "ts_code": "000001.SZ",
            "rule_type": "PRICE_REACH_BUY",
            "threshold_value": "10",
            "status": "ACTIVE",
        },
    )

    assert row["price_basis"] == "INTRADAY_1M"


def test_vibe_fusion_alert_scheduler_and_task_handler_are_registered() -> None:
    assert "alert.evaluation" in known_task_types()
    assert "alert.watch_conditions_backfill" in known_task_types()
    register_default_jobs()
    jobs = {row["name"]: row for row in list_jobs()}

    assert "alert_evaluation" in jobs
    assert jobs["alert_evaluation"]["interval_seconds"] == 300
    assert jobs["alert_evaluation"]["skip_holidays"] is True


def test_vibe_fusion_services_use_helpers_and_atomic_write_transactions() -> None:
    decision_source = Path("src/services/ops/decision_journal_service.py").read_text(encoding="utf-8")
    alert_source = Path("src/services/alert_rule_service.py").read_text(encoding="utf-8") + "".join(q.read_text(encoding="utf-8") for q in sorted(Path("src/services/alert_rule").glob("*.py")))

    assert decision_source.count("with session_scope() as session:") >= 2
    assert "SELECT * FROM trade_plans" in decision_source
    assert "FOR UPDATE" in decision_source
    assert "replay_account_trade_effects(" in decision_source
    assert "_persist_alert_trigger_transaction" in alert_source
    assert "with session_scope() as session:" in alert_source
    assert "fetch_page(" in decision_source
    assert "fetch_page(" in alert_source
    assert "to_regclass(:table_name)" in alert_source
    assert "backfill_legacy_watch_conditions" in alert_source
    assert "account_positions.watch_conditions" in alert_source
    assert "NULL, CAST(:params AS json), 3600, 'PAUSED'" in alert_source
    assert 'PRICE_BASIS = PRICE_BASIS_INTRADAY_1M' in alert_source
    assert "fetch_latest_intraday_price(ts_code)" in alert_source
    assert "require_column(\"trade_plans\"" in decision_source
    assert "require_column(\"alert_rules\"" in alert_source


def _cleanup_vibe_integration(ts_code: str, user_id: int) -> None:
    with session_scope() as session:
        session.execute(text("DELETE FROM action_queue WHERE ts_code = :ts_code"), {"ts_code": ts_code})
        session.execute(text("DELETE FROM alert_triggers WHERE ts_code = :ts_code"), {"ts_code": ts_code})
        session.execute(
            text("DELETE FROM alert_rules WHERE ts_code = :ts_code AND user_id = :user_id"),
            {"ts_code": ts_code, "user_id": user_id},
        )
        session.execute(
            text("DELETE FROM trade_plans WHERE ts_code = :ts_code AND user_id = :user_id"),
            {"ts_code": ts_code, "user_id": user_id},
        )
        session.execute(
            text("DELETE FROM account_trades WHERE ts_code = :ts_code AND user_id = :user_id"),
            {"ts_code": ts_code, "user_id": user_id},
        )
        session.execute(
            text("DELETE FROM account_positions WHERE ts_code = :ts_code AND user_id = :user_id"),
            {"ts_code": ts_code, "user_id": user_id},
        )
        session.execute(
            text("DELETE FROM reports WHERE title LIKE :title AND user_id = :user_id"),
            {"title": f"pytest vibe {ts_code}%", "user_id": user_id},
        )
        session.execute(
            text("DELETE FROM investment_accounts WHERE id IN (910101, 910102) AND user_id = :user_id"),
            {"user_id": user_id},
        )
        session.execute(text("DELETE FROM ts_daily_basic WHERE ts_code = :ts_code"), {"ts_code": ts_code})
        session.execute(text("DELETE FROM ts_daily_quotes WHERE ts_code = :ts_code"), {"ts_code": ts_code})


@pytest.mark.integration
def test_vibe_fusion_b1_trade_plan_lifecycle_integration() -> None:
    user_id = 910001
    account_id = 910101
    ts_code = "TST001.SZ"
    _cleanup_vibe_integration(ts_code, user_id)
    try:
        with session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO investment_accounts (
                        id, user_id, broker_name, account_name, account_no_masked,
                        account_type, currency, status, metadata
                    )
                    VALUES (
                        :account_id, :user_id, 'PYTEST', 'pytest account', '****',
                        'STOCK', 'CNY', 'ACTIVE', '{}'::jsonb
                    )
                    ON CONFLICT (id) DO UPDATE SET
                        user_id = EXCLUDED.user_id,
                        broker_name = EXCLUDED.broker_name,
                        account_name = EXCLUDED.account_name,
                        status = EXCLUDED.status
                    """
                ),
                {"user_id": user_id, "account_id": account_id},
            )
            report_id = session.execute(
                text(
                    """
                    INSERT INTO reports (user_id, account_id, report_type, title, content_markdown, status)
                    VALUES (:user_id, :account_id, 'stock_analysis', :title, 'pytest report', 'READY')
                    RETURNING id
                    """
                ),
                {"user_id": user_id, "account_id": account_id, "title": f"pytest vibe {ts_code} report"},
            ).scalar_one()
            trade_id = session.execute(
                text(
                    """
                    INSERT INTO account_trades (
                        user_id, account_id, ts_code, stock_name, trade_date, side,
                        price, quantity, amount, source, external_id
                    )
                    VALUES (
                        :user_id, :account_id, :ts_code, '测试股', CURRENT_DATE, 'BUY',
                        11.0000, 100.0000, 1100.0000, 'PYTEST', :external_id
                    )
                    RETURNING id
                    """
                ),
                {"user_id": user_id, "account_id": account_id, "ts_code": ts_code, "external_id": f"pytest-{ts_code}"},
            ).scalar_one()

        plan = decision_journal_service.create_trade_plan(
            user_id,
            {
                "ts_code": ts_code,
                "direction": "BUY",
                "source_report_id": report_id,
                "account_id": account_id,
                "stock_name": "测试股",
                "plan_price": "10.0000",
                "status": "ACTIVE",
            },
        )
        linked = decision_journal_service.link_trade(user_id, int(plan["id"]), int(trade_id))
        journal = decision_journal_service.decision_journal(user_id, ts_code=ts_code)

        assert linked["status"] == "FILLED"
        assert str(linked["filled_price"]) == "11.0000"
        assert str(linked["realized_pnl"]) == "0.0000"
        assert journal["summary"]["total_plans"] == 1
        assert journal["summary"]["filled_plans"] == 1
        assert journal["summary"]["profitable_filled_plans"] == 0
        assert journal["summary"]["advice_win_rate"] == 0.0
        assert journal["summary"]["adoption_rate"] == 1.0
    finally:
        _cleanup_vibe_integration(ts_code, user_id)


@pytest.mark.integration
def test_vibe_fusion_b2_alert_trigger_action_queue_integration(monkeypatch) -> None:
    user_id = 910002
    account_id = 910102
    ts_code = "TST002.SZ"
    _cleanup_vibe_integration(ts_code, user_id)
    monkeypatch.setattr(
        alert_rule_service,
        "fetch_latest_intraday_price",
        lambda _ts_code: {
            "ts_code": ts_code,
            "price": Decimal("9.8000"),
            "price_time": datetime(2026, 6, 15, 9, 32),
            "source": "mootdx.tdx_tcp.1m",
            "price_basis": "INTRADAY_1M",
        },
    )
    try:
        rule = alert_rule_service.create_alert_rule(
            user_id,
            {
                "account_id": account_id,
                "ts_code": ts_code,
                "stock_name": "测试股",
                "rule_type": "PRICE_REACH_BUY",
                "comparator": "LTE",
                "threshold_value": "10.0000",
                "status": "ACTIVE",
            },
        )
        result = alert_rule_service.evaluate_alert_rule(rule)
        triggers = alert_rule_service.list_alert_triggers(user_id, int(rule["id"]))
        queue = alert_rule_service.list_action_queue(user_id, status="PENDING")

        assert result["triggered"] is True
        assert result["price_basis"] == "INTRADAY_1M"
        assert result["notify_status"] == "SKIPPED"
        assert result["trigger"]["notify_status"] == "SKIPPED"
        assert result["trigger"]["price_basis"] == "INTRADAY_1M"
        assert result["action"]["source_type"] == "ALERT"
        assert triggers["total"] == 1
        assert triggers["rows"][0]["price_basis"] == "INTRADAY_1M"
        assert queue["total"] == 1
        assert queue["rows"][0]["source_id"] == result["trigger"]["id"]
        assert "source_report_id" not in queue["rows"][0]["payload"]
        assert "trade_plan_id" not in queue["rows"][0]["payload"]
    finally:
        _cleanup_vibe_integration(ts_code, user_id)


@pytest.mark.integration
def test_vibe_fusion_b2_action_queue_payload_keeps_alert_sources(monkeypatch) -> None:
    user_id = 910006
    account_id = 910106
    ts_code = "TST006.SZ"
    source_report_id = 46006
    trade_plan_id = 56006
    _cleanup_vibe_integration(ts_code, user_id)
    monkeypatch.setattr(
        alert_rule_service,
        "fetch_latest_intraday_price",
        lambda _ts_code: {
            "ts_code": ts_code,
            "price": Decimal("9.8000"),
            "price_time": datetime(2026, 6, 15, 9, 36),
            "source": "mootdx.tdx_tcp.1m",
            "price_basis": "INTRADAY_1M",
        },
    )
    try:
        rule = alert_rule_service.create_alert_rule(
            user_id,
            {
                "account_id": account_id,
                "ts_code": ts_code,
                "stock_name": "测试股",
                "rule_type": "PRICE_REACH_BUY",
                "comparator": "LTE",
                "threshold_value": "10.0000",
                "trade_plan_id": trade_plan_id,
                "status": "ACTIVE",
                "params": {"source_report_id": source_report_id},
            },
        )
        result = alert_rule_service.evaluate_alert_rule(rule)
        queue = alert_rule_service.list_action_queue(user_id, status="PENDING")

        assert result["triggered"] is True
        assert queue["total"] == 1
        payload = queue["rows"][0]["payload"]
        assert payload["source_report_id"] == source_report_id
        assert payload["trade_plan_id"] == trade_plan_id
        assert payload["quote"]["source"] == "mootdx.tdx_tcp.1m"
        assert payload["price_basis"] == "INTRADAY_1M"
        assert payload["threshold_value"] == "10.0000"
    finally:
        _cleanup_vibe_integration(ts_code, user_id)


@pytest.mark.integration
def test_vibe_fusion_b2_drop_below_cost_rule_integration(monkeypatch) -> None:
    user_id = 910003
    account_id = 910103
    ts_code = "TST003.SZ"
    _cleanup_vibe_integration(ts_code, user_id)
    monkeypatch.setattr(
        alert_rule_service,
        "fetch_latest_intraday_price",
        lambda _ts_code: {
            "ts_code": ts_code,
            "price": Decimal("90.0000"),
            "price_time": datetime(2026, 6, 15, 9, 33),
            "source": "mootdx.tdx_tcp.1m",
            "price_basis": "INTRADAY_1M",
        },
    )
    try:
        with session_scope() as session:
            session.execute(
                text(
                    """
                    INSERT INTO account_positions (
                        user_id, account_id, ts_code, stock_name, quantity,
                        available_quantity, avg_cost, status
                    )
                    VALUES (
                        :user_id, :account_id, :ts_code, '测试股', 100.0000,
                        100.0000, 100.0000, 'ACTIVE'
                    )
                    ON CONFLICT (account_id, ts_code) DO UPDATE SET
                        user_id = EXCLUDED.user_id,
                        avg_cost = EXCLUDED.avg_cost,
                        status = 'ACTIVE',
                        updated_at = now()
                    """
                ),
                {"user_id": user_id, "account_id": account_id, "ts_code": ts_code},
            )

        rule = alert_rule_service.create_alert_rule(
            user_id,
            {
                "account_id": account_id,
                "ts_code": ts_code,
                "stock_name": "测试股",
                "rule_type": "DROP_BELOW_COST_PCT",
                "status": "ACTIVE",
                "params": {"cost_pct": 5},
            },
        )
        result = alert_rule_service.evaluate_alert_rule(rule)

        assert rule["evaluation_status"] == "WIRED"
        assert result["triggered"] is True
        assert result["evaluation_status"] == "WIRED"
        assert result["price_basis"] == "INTRADAY_1M"
        assert result["evidence"]["avg_cost"] == "100.0000"
        assert Decimal(result["evidence"]["cost_drop_pct"]) == Decimal("0.1")
        assert result["trigger"]["snapshot"]["evaluation"]["metric"] == "cost_drop_pct"
    finally:
        _cleanup_vibe_integration(ts_code, user_id)


@pytest.mark.integration
def test_vibe_fusion_b2_valuation_low_percentile_rule_integration(monkeypatch) -> None:
    user_id = 910004
    account_id = 910104
    ts_code = "TST004.SZ"
    _cleanup_vibe_integration(ts_code, user_id)
    monkeypatch.setattr(
        alert_rule_service,
        "fetch_latest_intraday_price",
        lambda _ts_code: {
            "ts_code": ts_code,
            "price": Decimal("12.0000"),
            "price_time": datetime(2026, 6, 15, 9, 34),
            "source": "mootdx.tdx_tcp.1m",
            "price_basis": "INTRADAY_1M",
        },
    )
    try:
        with session_scope() as session:
            for offset, pe_ttm in enumerate(["5", "8", "9", "10", "11", "12"]):
                session.execute(
                    text(
                        """
                        INSERT INTO ts_daily_basic (ts_code, trade_date, pe_ttm, pb, ingest_batch_id)
                        VALUES (:ts_code, DATE '2099-01-10' - (:offset * INTERVAL '1 day'), :pe_ttm, 1.5000, 'pytest-be-handoff-006')
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                            pe_ttm = EXCLUDED.pe_ttm,
                            pb = EXCLUDED.pb,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    {"ts_code": ts_code, "offset": offset, "pe_ttm": Decimal(pe_ttm)},
                )

        rule = alert_rule_service.create_alert_rule(
            user_id,
            {
                "account_id": account_id,
                "ts_code": ts_code,
                "stock_name": "测试股",
                "rule_type": "VALUATION_LOW_PCTL",
                "status": "ACTIVE",
                "params": {"metric": "pe_ttm", "pctl_window": 6, "pctl_threshold": 20},
            },
        )
        result = alert_rule_service.evaluate_alert_rule(rule)

        assert rule["evaluation_status"] == "WIRED"
        assert result["triggered"] is True
        assert result["evaluation_status"] == "WIRED"
        assert result["price_basis"] == "INTRADAY_1M"
        assert result["evidence"]["metric"] == "pe_ttm"
        assert result["evidence"]["sample_size"] == 6
        assert Decimal(result["evidence"]["current_percentile"]) == Decimal("1") / Decimal("6")
        assert result["trigger"]["snapshot"]["evaluation"]["metric"] == "pe_ttm"
    finally:
        _cleanup_vibe_integration(ts_code, user_id)
