from __future__ import annotations

import csv
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text as sql_text

from src.api.auth_dependencies import current_user
from src.api.router import router
from src.infrastructure import schema
from src.infrastructure.postgres import postgres_health, session_scope
from src.services.account import shadow_account_service, trade_journal_service
from src.services.ops.auth_service import CurrentUser
from src.services.data_sync.task_handlers import known_task_types


def _shadow_rows(start: date) -> list[dict[str, object]]:
    a = "301991.SZ"
    b = "688991.SH"
    return [
        {"datetime": f"{start + timedelta(days=30)} 09:30:00", "symbol": a, "side": "buy", "quantity": 100, "price": 12.0, "amount": 1200, "fee": 1},
        {"datetime": f"{start + timedelta(days=31)} 09:30:00", "symbol": a, "side": "buy", "quantity": 100, "price": 12.4, "amount": 1240, "fee": 1},
        {"datetime": f"{start + timedelta(days=32)} 09:30:00", "symbol": a, "side": "buy", "quantity": 100, "price": 12.8, "amount": 1280, "fee": 1},
        {"datetime": f"{start + timedelta(days=33)} 09:30:00", "symbol": a, "side": "buy", "quantity": 100, "price": 13.4, "amount": 1340, "fee": 1},
        {"datetime": f"{start + timedelta(days=42)} 09:30:00", "symbol": a, "side": "sell", "quantity": 400, "price": 14.2, "amount": 5680, "fee": 1},
        {"datetime": f"{start + timedelta(days=45)} 09:30:00", "symbol": b, "side": "buy", "quantity": 100, "price": 20.0, "amount": 2000, "fee": 1},
        {"datetime": f"{start + timedelta(days=55)} 09:30:00", "symbol": b, "side": "sell", "quantity": 100, "price": 18.5, "amount": 1850, "fee": 1},
        {"datetime": f"{start + timedelta(days=58)} 09:30:00", "symbol": b, "side": "buy", "quantity": 100, "price": 18.8, "amount": 1880, "fee": 1},
        {"datetime": f"{start + timedelta(days=75)} 09:30:00", "symbol": b, "side": "sell", "quantity": 100, "price": 21.0, "amount": 2100, "fee": 1},
    ]


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_vibe_fusion_a5_static_contract_route_task_and_sandbox(tmp_path: Path, monkeypatch) -> None:
    migration = Path("alembic/versions/20260616_046_shadow_accounts.py").read_text(encoding="utf-8")
    service_source = Path("src/services/account/shadow_account_service.py").read_text(encoding="utf-8").lower()
    routes = {
        route.path: route.methods
        for route in router.routes
        if getattr(route, "path", "").startswith("/shadow-account")
    }

    assert 'revision = "20260616_046"' in migration
    assert 'down_revision = "20260616_045"' in migration
    assert "CREATE TABLE IF NOT EXISTS shadow_accounts" in migration
    assert "CREATE TABLE IF NOT EXISTS shadow_accounts" in schema.CORE_SCHEMA_SQL
    assert "shadow_accounts" in schema.CORE_TABLES
    assert routes["/shadow-account/analyze"] == {"POST"}
    assert routes["/shadow-account/{shadow_account_id}"] == {"GET"}
    assert "shadow_account.analyze" in known_task_types()
    for forbidden in ("jinja2", "exec(", "ccxt", "okx", "crypto", "codegen"):
        assert forbidden not in service_source

    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(trade_journal_service, "TRADE_JOURNAL_UPLOAD_ROOT", upload_root)
    other = upload_root / "502" / "journal.csv"
    other.parent.mkdir(parents=True)
    _write_csv(other, _shadow_rows(date(2037, 1, 1)))

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[current_user] = lambda: CurrentUser(
        id=501,
        username="a5-user",
        display_name=None,
        email=None,
        role="USER",
        status="ACTIVE",
    )
    client = TestClient(app)

    response = client.post(
        "/shadow-account/analyze",
        json={"file_path": str(other), "dispatch": False},
    )

    assert response.status_code == 400
    assert "file_path" in response.json()["detail"]


@pytest.mark.integration
def test_vibe_fusion_a5_shadow_account_round_trip(tmp_path: Path, monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"postgres unavailable: {health}")

    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(trade_journal_service, "TRADE_JOURNAL_UPLOAD_ROOT", upload_root)
    start = date(2037, 1, 2)
    end = start + timedelta(days=119)
    codes = ["301991.SZ", "688991.SH"]
    path = upload_root / "501" / "shadow.csv"
    path.parent.mkdir(parents=True)
    _write_csv(path, _shadow_rows(start))
    shadow_account_id: int | None = None
    run_id: str | None = None
    import_batch_id: int | None = None
    _cleanup(codes, start, end, shadow_account_id=None, run_id=None, import_batch_id=None)
    try:
        with session_scope() as session:
            for day in range(120):
                trade_date = start + timedelta(days=day)
                for idx, code in enumerate(codes, start=1):
                    close = 10.0 + idx * 4.0 + day * 0.08 + (day % 12) * 0.05
                    session.execute(
                        sql_text(
                            """
                            INSERT INTO ts_daily_quotes (
                                ts_code, trade_date, open, high, low, close, vol, amount
                            )
                            VALUES (
                                :ts_code, :trade_date, :open, :high, :low, :close, :vol, :amount
                            )
                            ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                                open = EXCLUDED.open,
                                high = EXCLUDED.high,
                                low = EXCLUDED.low,
                                close = EXCLUDED.close,
                                vol = EXCLUDED.vol,
                                amount = EXCLUDED.amount
                            """
                        ),
                        {
                            "ts_code": code,
                            "trade_date": trade_date,
                            "open": close * 0.998,
                            "high": close * 1.01,
                            "low": close * 0.99,
                            "close": close,
                            "vol": 3000 + day,
                            "amount": close * (3000 + day),
                        },
                    )

        result = shadow_account_service.run_shadow_account_analysis(
            {
                "user_id": 501,
                "file_path": str(path),
                "validation": {
                    "monte_carlo": {"n_simulations": 50},
                    "bootstrap": {"n_bootstrap": 50},
                    "walk_forward": {"n_windows": 3},
                },
            }
        )
        shadow_account_id = int(result["shadow_account_id"])
        run_id = str(result["shadow_backtest_run_id"])
        import_batch_id = int(result["backtest_run"]["run_card"]["provenance"].get("input_rows") or 0)

        assert result["ok"] is True
        assert result["shadow_backtest_run_id"]
        assert result["backtest_run"]["run_card"]["strategy"] == "ma_cross_long_only"
        assert result["backtest_run"]["run_card"]["market_scope"] == "A_SHARE_ONLY"
        assert set(result["inferred_strategy"]["params"]["ts_codes"]) == set(codes)
        for rule in result["inferred_strategy"]["rules"]:
            assert "evidence" in rule and rule["evidence"]
            assert 0 <= rule["confidence"] <= 1
            assert "sources" in rule
        assert set(result["actual_vs_shadow"]) == {"total_return", "sharpe", "win_rate"}
        for metric in result["actual_vs_shadow"].values():
            assert set(metric) == {
                "actual",
                "shadow",
                "delta",
                "comparable",
                "reason",
                "actual_basis",
                "shadow_basis",
            }
        provenance = result["inferred_strategy"]["provenance"]
        assert provenance["query_version"] == "shadow_account_a5_v2"
        assert provenance["evaluation_start"] == str(start + timedelta(days=55))

        stored = shadow_account_service.get_shadow_account(shadow_account_id, user_id=501)
        assert stored is not None
        assert stored["shadow_backtest_run_id"] == run_id
        assert stored["audit_id"] == result["audit_id"]
        assert stored["actual_vs_shadow"]["win_rate"]["shadow"] is not None

        with session_scope() as session:
            import_batch_id = session.execute(
                sql_text("SELECT import_batch_id FROM shadow_accounts WHERE id = :id"),
                {"id": shadow_account_id},
            ).scalar_one()
            run_count = session.execute(
                sql_text("SELECT COUNT(*) FROM ts_backtest_runs WHERE run_id = :run_id"),
                {"run_id": run_id},
            ).scalar_one()
        assert int(run_count) == 1
        assert import_batch_id is not None
    finally:
        _cleanup(codes, start, end, shadow_account_id=shadow_account_id, run_id=run_id, import_batch_id=import_batch_id)


def _cleanup(
    codes: list[str],
    start: date,
    end: date,
    *,
    shadow_account_id: int | None,
    run_id: str | None,
    import_batch_id: int | None,
) -> None:
    with session_scope() as session:
        if shadow_account_id is not None:
            session.execute(sql_text("DELETE FROM shadow_accounts WHERE id = :id"), {"id": shadow_account_id})
        if run_id:
            session.execute(sql_text("DELETE FROM ts_backtest_equity_points WHERE run_id = :run_id"), {"run_id": run_id})
            session.execute(sql_text("DELETE FROM ts_backtest_runs WHERE run_id = :run_id"), {"run_id": run_id})
        if import_batch_id is not None:
            session.execute(sql_text("DELETE FROM raw_import_records WHERE batch_id = :batch_id"), {"batch_id": import_batch_id})
            session.execute(sql_text("DELETE FROM import_batches WHERE id = :batch_id"), {"batch_id": import_batch_id})
        session.execute(
            sql_text(
                """
                DELETE FROM ts_daily_quotes
                WHERE ts_code = ANY(:codes)
                  AND trade_date BETWEEN :start AND :end
                """
            ),
            {"codes": codes, "start": start, "end": end},
        )
