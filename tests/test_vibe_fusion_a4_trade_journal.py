from __future__ import annotations

import csv
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth_dependencies import current_user
from src.api.router import router
from src.services.stock import quant_backtest_service
from src.services.account import trade_journal_service
from src.services.ops.auth_service import CurrentUser
from src.services._vendor.trade_journal_parsers import parse_file
from src.services.data_sync.task_handlers import known_task_types


def _journal_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = [
        # Short winner, long loser: disposition effect.
        {"datetime": "2026-01-01 09:30:00", "symbol": "000001.SZ", "side": "buy", "quantity": 100, "price": 10.0, "amount": 1000, "fee": 1},
        {"datetime": "2026-01-02 10:00:00", "symbol": "000001.SZ", "side": "sell", "quantity": 100, "price": 11.0, "amount": 1100, "fee": 1},
        {"datetime": "2026-01-01 09:31:00", "symbol": "000002.SZ", "side": "buy", "quantity": 100, "price": 20.0, "amount": 2000, "fee": 1},
        {"datetime": "2026-01-12 10:00:00", "symbol": "000002.SZ", "side": "sell", "quantity": 100, "price": 18.0, "amount": 1800, "fee": 1},
        # Repeat rising buys: chasing momentum, also anchoring source rows when price band is tight enough.
        {"datetime": "2026-01-03 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.00, "amount": 100, "fee": 0},
        {"datetime": "2026-01-04 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.10, "amount": 101, "fee": 0},
        {"datetime": "2026-01-05 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.20, "amount": 102, "fee": 0},
        {"datetime": "2026-01-06 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.50, "amount": 105, "fee": 0},
        {"datetime": "2026-01-07 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.70, "amount": 107, "fee": 0},
        {"datetime": "2026-01-08 09:30:00", "symbol": "000003.SZ", "side": "sell", "quantity": 50, "price": 10.90, "amount": 545, "fee": 0},
        # Busy day losing exits vs quiet day winning exits: overtrading evidence.
        {"datetime": "2026-01-09 09:30:00", "symbol": "000004.SZ", "side": "buy", "quantity": 100, "price": 30.0, "amount": 3000, "fee": 1},
        {"datetime": "2026-01-09 09:31:00", "symbol": "000005.SZ", "side": "buy", "quantity": 100, "price": 40.0, "amount": 4000, "fee": 1},
        {"datetime": "2026-01-10 09:30:00", "symbol": "000004.SZ", "side": "sell", "quantity": 100, "price": 29.0, "amount": 2900, "fee": 1},
        {"datetime": "2026-01-10 09:31:00", "symbol": "000005.SZ", "side": "sell", "quantity": 100, "price": 39.0, "amount": 3900, "fee": 1},
        {"datetime": "2026-01-13 09:30:00", "symbol": "000006.SZ", "side": "buy", "quantity": 100, "price": 8.0, "amount": 800, "fee": 1},
        {"datetime": "2026-01-14 09:30:00", "symbol": "000006.SZ", "side": "sell", "quantity": 100, "price": 9.5, "amount": 950, "fee": 1},
    ]
    return rows


def _write_generic_csv(path: Path, rows: list[dict[str, object]], *, encoding: str = "utf-8") -> None:
    with path.open("w", encoding=encoding, newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_vibe_fusion_a4_parses_gbk_tonghuashun_csv(tmp_path: Path) -> None:
    path = tmp_path / "ths_gbk.csv"
    rows = [
        {
            "成交时间": "2026-01-01 09:35:00",
            "证券代码": "000001",
            "证券名称": "平安银行",
            "操作": "买入",
            "成交数量": "100",
            "成交价格": "10.00",
            "成交金额": "1000.00",
            "手续费": "1.00",
            "印花税": "0",
            "过户费": "0",
        }
    ]
    with path.open("w", encoding="gbk", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    fmt, records = parse_file(path)

    assert fmt == "tonghuashun"
    assert records[0].symbol == "000001.SZ"
    assert records[0].source_row_number == 1


def test_vibe_fusion_a4_analyze_outputs_four_rule_biases_with_sources(tmp_path: Path, monkeypatch) -> None:
    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(trade_journal_service, "TRADE_JOURNAL_UPLOAD_ROOT", upload_root)
    path = upload_root / "501" / "journal.csv"
    path.parent.mkdir(parents=True)
    _write_generic_csv(path, _journal_rows())
    inserted_batches: list[dict[str, object]] = []
    inserted_reviews: list[dict[str, object]] = []

    def fake_batch(**kwargs):
        inserted_batches.append(kwargs)
        return {"id": 1001}

    def fake_reviews(**kwargs):
        inserted_reviews.append(kwargs)
        return [1, 2, 3, 4]

    monkeypatch.setattr(trade_journal_service, "_persist_import_batch", fake_batch)
    monkeypatch.setattr(trade_journal_service, "_persist_trade_reviews", fake_reviews)

    result = trade_journal_service.run_trade_journal_analysis(
        {"user_id": 501, "file_path": str(path), "persist_reviews": True}
    )

    assert result["ok"] is True
    assert result["profile"]["total_trades"] == len(_journal_rows())
    assert {bias["type"] for bias in result["biases"]} == {
        "disposition_effect",
        "overtrading",
        "chasing_momentum",
        "anchoring",
    }
    for bias in result["biases"]:
        assert bias["severity"] in {"low", "medium", "high"}
        assert isinstance(bias["score"], float)
        assert isinstance(bias["evidence"], str) and bias["evidence"]
        assert isinstance(bias["metrics"], dict)
        assert "sources" in bias
    assert result["provenance"]["llm_used"] is False
    assert result["trade_review_ids"] == [1, 2, 3, 4]
    assert inserted_batches and inserted_reviews


def test_vibe_fusion_a4_rejects_cross_user_file_path(tmp_path: Path, monkeypatch) -> None:
    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(trade_journal_service, "TRADE_JOURNAL_UPLOAD_ROOT", upload_root)
    other_path = upload_root / "502" / "journal.csv"
    other_path.parent.mkdir(parents=True)
    _write_generic_csv(other_path, _journal_rows())

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[current_user] = lambda: CurrentUser(
        id=501,
        username="u501",
        display_name=None,
        email=None,
        role="USER",
        status="ACTIVE",
    )
    client = TestClient(app)

    response = client.post(
        "/trade-journal/analyze",
        json={"file_path": str(other_path), "dispatch": False},
    )

    assert response.status_code == 400
    assert "upload directory" in response.json()["detail"]


def test_vibe_fusion_a4_route_and_task_handler_registered() -> None:
    routes = {getattr(route, "path", ""): getattr(route, "methods", set()) for route in router.routes}

    assert "POST" in routes["/trade-journal/analyze"]
    assert "trade_journal.analyze" in known_task_types()


def test_vibe_fusion_a4_cuts_crypto_and_global_branches() -> None:
    combined = "\n".join(
        path.read_text(encoding="utf-8").lower()
        for path in [Path("src/services/account/trade_journal_service.py"), Path("src/services/_vendor/trade_journal_parsers.py")]
    )

    assert "ccxt" not in combined
    assert "okx" not in combined
    assert "crypto" not in combined
    assert "global" not in combined


def test_vibe_fusion_a3_bw1_backtest_fields_match_handoff(monkeypatch) -> None:
    monkeypatch.setattr(quant_backtest_service, "load_market_rows", lambda **_kwargs: _market_rows())

    class FakeStore:
        def insert_backtest_result(self, result, *, ingest_batch_id=None):
            return {"run_id": result["run_id"], "runs": 1, "equity_points": len(result["equity_curve"])}

    monkeypatch.setattr(quant_backtest_service, "_ANALYTICS_STORE", FakeStore())
    result = quant_backtest_service.run_backtest(
        {
            "ts_codes": ["000001.SZ", "000002.SZ"],
            "start_date": "2026-01-01",
            "end_date": "2026-03-15",
            "params": {"fast": 3, "slow": 8},
            "validation": {
                "monte_carlo": {"n_simulations": 50},
                "bootstrap": {"n_bootstrap": 50},
                "walk_forward": {"n_windows": 3},
            },
        }
    )

    assert "final_value" in result["summary"]
    assert "trade_count" in result["summary"]
    assert "calmar" in result["summary"]
    assert "sortino" in result["summary"]
    assert result["monte_carlo"]["p_value"] == result["validation"]["monte_carlo"]["p_value_sharpe"]
    assert result["monte_carlo"]["n_sim"] == result["validation"]["monte_carlo"]["n_simulations"]
    assert result["bootstrap_sharpe_ci"]["lo"] == result["validation"]["bootstrap"]["ci_lower"]
    assert result["bootstrap_sharpe_ci"]["hi"] == result["validation"]["bootstrap"]["ci_upper"]
    assert result["walk_forward"]["consistency"] == result["validation"]["walk_forward"]["consistency_rate"]
    assert "idx" in result["walk_forward"]["windows"][0]


def test_vibe_fusion_a3_bw2_golden_script_uses_upstream_not_local_port() -> None:
    source = Path("scripts/generate_vibe_trading_backtest_golden.py").read_text(encoding="utf-8")

    assert "HKUDS/Vibe-Trading" in source
    assert "c2195b2fb479a9292d2291886045a1f1fc9d4927" in source
    assert "from backtest.validation import bootstrap_sharpe_ci, monte_carlo_test, walk_forward_analysis" in source
    assert "from src.quant.backtest" not in source
    assert "import src.quant.backtest" not in source


def _market_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    start = __import__("datetime").date(2026, 1, 1)
    for day in range(90):
        trade_date = start + __import__("datetime").timedelta(days=day)
        cycle = day % 16
        for code, offset in (("000001.SZ", 0.0), ("000002.SZ", 3.0)):
            close = 10.0 + offset + cycle * 0.18 + day * 0.025
            rows.append(
                {
                    "ts_code": code,
                    "trade_date": trade_date,
                    "open": close - 0.1,
                    "high": close + 0.2,
                    "low": close - 0.2,
                    "close": close,
                    "close_adj": close,
                    "volume": 1000 + day,
                    "amount": close * (1000 + day),
                }
            )
    return rows
