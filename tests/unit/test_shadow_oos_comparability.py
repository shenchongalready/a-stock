"""K-26 goldens for honest shadow-account OOS evaluation and metric bases."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi import HTTPException

from src.api import shadow_routes
from src.services.account import shadow_account_service as service

pytestmark = pytest.mark.unit

A = "000001.SZ"
B = "600000.SH"


def _rows() -> pd.DataFrame:
    base = datetime(2026, 1, 1, 9, 30)
    rows: list[dict] = []

    def add(day: int, symbol: str, side: str, price: float, source: int) -> None:
        rows.append(
            {
                "datetime": base + timedelta(days=day),
                "symbol": symbol,
                "side": side,
                "quantity": 100.0,
                "price": price,
                "amount": price * 100.0,
                "fee": 1.0,
                "market": "A_SHARE",
                "source_row_number": source,
            }
        )

    add(0, A, "buy", 10.0, 1)
    add(1, A, "sell", 11.0, 2)
    add(2, A, "buy", 10.0, 3)
    add(3, A, "sell", 9.0, 4)
    add(4, B, "buy", 10.0, 5)
    add(5, B, "sell", 12.0, 6)
    add(6, B, "buy", 10.0, 7)  # Cross-split position: never borrowed by evaluation.
    add(7, B, "sell", 11.0, 8)
    add(7, A, "buy", 10.0, 9)
    add(8, A, "sell", 11.0, 10)
    # Same timestamp: source row number must deterministically put buy before sell.
    add(9, A, "buy", 10.0, 11)
    add(9, A, "sell", 12.0, 12)
    return pd.DataFrame(rows[::-1])


def _inference(frame: pd.DataFrame) -> tuple[dict, pd.DataFrame, pd.DataFrame, dict]:
    training, evaluation, provenance = service._split_trade_windows(frame)
    training_roundtrips = pd.DataFrame(service._pair_trades_fifo_stable(training))
    evaluation_roundtrips = pd.DataFrame(service._pair_trades_fifo_stable(evaluation))
    service._validate_oos_samples(
        training=training,
        evaluation=evaluation,
        training_roundtrips_df=training_roundtrips,
        evaluation_roundtrips_df=evaluation_roundtrips,
    )
    provenance.update(
        {
            "training_roundtrip_count": len(training_roundtrips),
            "evaluation_roundtrip_count": len(evaluation_roundtrips),
        }
    )
    profile = service._window_profile(training, training_roundtrips)
    biases = service._compute_biases(training, training_roundtrips)
    inferred = service.infer_shadow_strategy(
        training,
        training_roundtrips,
        profile,
        biases,
        split_provenance=provenance,
    )
    return inferred, training, evaluation, provenance


def _strategy_sha(inferred: dict) -> str:
    payload = {"params": inferred["params"], "rules": inferred["rules"]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def test_stable_70_30_split_and_cross_window_fifo_exclusion() -> None:
    inferred, training, evaluation, provenance = _inference(_rows())
    evaluation_roundtrips = service._pair_trades_fifo_stable(evaluation)

    assert provenance == {
        "split_policy": "unique_trade_dates_70_30_train_before_evaluation_start",
        "training_start": "2026-01-01",
        "training_end": "2026-01-07",
        "evaluation_start": "2026-01-08",
        "evaluation_end": "2026-01-10",
        "training_row_count": 7,
        "evaluation_row_count": 5,
        "training_roundtrip_count": 3,
        "evaluation_roundtrip_count": 2,
    }
    assert training["source_row_number"].tolist() == list(range(1, 8))
    assert evaluation["source_row_number"].tolist() == list(range(8, 13))
    assert set(training["source_row_number"]).isdisjoint(set(evaluation["source_row_number"]))
    assert [(row["buy_source_row"], row["sell_source_row"]) for row in evaluation_roundtrips] == [
        (9, 10),
        (11, 12),
    ]
    assert all(source["row_number"] <= 7 for rule in inferred["rules"] for source in rule["sources"])


def test_split_rejects_source_row_overlap_across_windows() -> None:
    frame = _rows()
    frame.loc[frame["source_row_number"] == 12, "source_row_number"] = 1

    with pytest.raises(ValueError, match="source rows must not overlap"):
        service._split_trade_windows(frame)


def test_evaluation_values_do_not_contaminate_inference_but_training_values_can() -> None:
    baseline, _training, _evaluation, _provenance = _inference(_rows())
    evaluation_changed = _rows()
    evaluation_mask = evaluation_changed["source_row_number"] >= 8
    evaluation_changed.loc[evaluation_mask, "price"] *= 3
    evaluation_changed.loc[evaluation_mask, "amount"] *= 7
    changed_evaluation, *_ = _inference(evaluation_changed)
    training_changed = _rows()
    training_mask = training_changed["source_row_number"].isin([1, 3, 5, 7])
    training_changed.loc[training_mask, "amount"] *= 9
    changed_training, *_ = _inference(training_changed)

    assert _strategy_sha(changed_evaluation) == _strategy_sha(baseline)
    assert _strategy_sha(changed_training) != _strategy_sha(baseline)


def test_run_uses_one_evaluation_only_backtest_and_preserves_top_level_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict] = []
    persisted: list[dict] = []
    monkeypatch.setattr(service, "_load_import_batch", lambda **_kwargs: {"id": 41})
    monkeypatch.setattr(service, "_load_import_dataframe", lambda _batch_id: (_rows(), []))

    def fake_backtest(payload: dict, **_kwargs) -> dict:
        calls.append(payload)
        return {
            "run_id": "oos-run-1",
            "summary": {"total_return": 0.2, "sharpe": 1.5, "win_rate": 0.5},
            "equity_curve": [{"date": payload["start_date"], "equity": 1000.0}],
            "trades": [
                {
                    "entry_time": f"{payload['start_date']}T09:30:00",
                    "exit_time": f"{payload['end_date']}T15:00:00",
                }
            ],
        }

    def fake_persist(**kwargs) -> dict:
        persisted.append(kwargs)
        return {"id": 73}

    monkeypatch.setattr(service, "run_backtest", fake_backtest)
    monkeypatch.setattr(service, "_persist_shadow_account", fake_persist)

    result = service.run_shadow_account_analysis({"user_id": 7, "import_batch_id": 41})

    assert len(calls) == 1
    assert calls[0]["start_date"] == "2026-01-08"
    assert calls[0]["end_date"] == "2026-01-10"
    assert set(calls[0]["ts_codes"]) == {A, B}
    assert result["backtest_run"]["equity_curve"][0]["date"] == "2026-01-08"
    assert result["backtest_run"]["trades"][0]["entry_time"].startswith("2026-01-08")
    assert len(persisted) == 1
    stored_actual = persisted[0]["actual_summary"]
    assert stored_actual["roundtrips"] == 2
    assert stored_actual["total_pnl"] == 296.0
    assert stored_actual["buy_amount"] == 2000.0
    assert stored_actual["total_return"] == 0.148
    assert set(result) == {
        "ok",
        "shadow_account_id",
        "inferred_strategy",
        "shadow_backtest_run_id",
        "backtest_run",
        "actual_vs_shadow",
        "audit_id",
        "source",
    }
    assert result["inferred_strategy"]["provenance"]["query_version"] == "shadow_account_a5_v2"
    assert result["actual_vs_shadow"]["win_rate"]["comparable"] is True


@pytest.mark.parametrize("bad_window", ["training", "evaluation"])
def test_insufficient_oos_sample_fails_before_backtest_or_shadow_persist(
    monkeypatch: pytest.MonkeyPatch,
    bad_window: str,
) -> None:
    frame = _rows()
    if bad_window == "training":
        frame.loc[frame["source_row_number"] == 6, "side"] = "buy"
        expected = "training window requires at least"
    else:
        frame.loc[frame["source_row_number"].isin([10, 12]), "side"] = "buy"
        expected = "evaluation window requires at least"
    monkeypatch.setattr(service, "_load_import_batch", lambda **_kwargs: {"id": 41})
    monkeypatch.setattr(service, "_load_import_dataframe", lambda _batch_id: (frame, []))
    backtest_calls = 0
    persist_calls = 0

    def forbidden_backtest(*_args, **_kwargs):
        nonlocal backtest_calls
        backtest_calls += 1

    def forbidden_persist(**_kwargs):
        nonlocal persist_calls
        persist_calls += 1

    monkeypatch.setattr(service, "run_backtest", forbidden_backtest)
    monkeypatch.setattr(service, "_persist_shadow_account", forbidden_persist)

    with pytest.raises(ValueError, match=expected):
        service.run_shadow_account_analysis({"user_id": 7, "import_batch_id": 41})

    assert backtest_calls == 0
    assert persist_calls == 0


@pytest.mark.parametrize("bad_window", ["training", "evaluation"])
def test_both_windows_require_a_share_positive_price(bad_window: str) -> None:
    training, evaluation, _provenance = service._split_trade_windows(_rows())
    training_roundtrips = pd.DataFrame(service._pair_trades_fifo_stable(training))
    evaluation_roundtrips = pd.DataFrame(service._pair_trades_fifo_stable(evaluation))
    target = training if bad_window == "training" else evaluation
    target.loc[:, "symbol"] = "NOT-A-SHARE"

    with pytest.raises(ValueError, match=rf"{bad_window} window requires at least one valid A-share"):
        service._validate_oos_samples(
            training=training,
            evaluation=evaluation,
            training_roundtrips_df=training_roundtrips,
            evaluation_roundtrips_df=evaluation_roundtrips,
        )


def test_comparability_matrix_keeps_values_but_only_deltas_net_win_rate() -> None:
    comparable = service._compare_actual_shadow(
        {"total_return": 0.1, "sharpe": 0.3, "win_rate": 0.5},
        {"total_return": 0.2, "sharpe": 1.5, "win_rate": 0.75},
        evaluation_symbols={A},
        training_universe={A, B},
    )

    assert comparable["total_return"] == {
        "actual": 0.1,
        "shadow": 0.2,
        "delta": None,
        "comparable": False,
        "reason": "different_return_denominator",
        "actual_basis": "evaluation_fifo_closed_net_pnl_over_closed_buy_amount",
        "shadow_basis": "evaluation_fee_adjusted_equity_return",
    }
    assert comparable["sharpe"]["actual"] == 0.3
    assert comparable["sharpe"]["shadow"] == 1.5
    assert comparable["sharpe"]["delta"] is None
    assert comparable["sharpe"]["comparable"] is False
    assert comparable["win_rate"]["delta"] == 0.25
    assert comparable["win_rate"]["comparable"] is True

    uncovered = service._compare_actual_shadow(
        {"win_rate": 0.0},
        {"win_rate": 0.0},
        evaluation_symbols={"300001.SZ"},
        training_universe={A},
    )
    assert uncovered["win_rate"]["actual"] == 0.0
    assert uncovered["win_rate"]["shadow"] == 0.0
    assert uncovered["win_rate"]["delta"] is None
    assert uncovered["win_rate"]["comparable"] is False
    assert uncovered["win_rate"]["reason"] == "evaluation_universe_not_covered_by_training_universe"

    missing = service._compare_actual_shadow(
        {"total_return": None, "sharpe": None, "win_rate": None},
        {"total_return": None, "sharpe": None, "win_rate": None},
        evaluation_symbols={A},
        training_universe={A},
    )
    assert all(metric["actual"] is None and metric["shadow"] is None for metric in missing.values())
    assert all(metric["delta"] is None for metric in missing.values())
    assert missing["win_rate"]["reason"] == "missing_metric_value"


def test_audit_id_is_stable_and_split_sensitive() -> None:
    inferred, *_ = _inference(_rows())

    first = service._audit_id(user_id=7, batch_id=41, inferred=inferred, backtest_run_id="run-1")
    second = service._audit_id(user_id=7, batch_id=41, inferred=inferred, backtest_run_id="run-1")
    changed = json.loads(json.dumps(inferred))
    changed["provenance"]["evaluation_start"] = "2026-01-09"

    assert service.SHADOW_ACCOUNT_QUERY_VERSION == "shadow_account_a5_v2"
    assert first == second
    assert service._audit_id(user_id=7, batch_id=41, inferred=changed, backtest_run_id="run-1") != first


def test_get_owner_filter_and_non_owner_route_remain_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[tuple[str, dict]] = []

    def fake_fetch(sql: str, params: dict) -> None:
        captured.append((sql, params))
        return None

    monkeypatch.setattr(service, "fetch_one", fake_fetch)
    assert service.get_shadow_account(9, user_id=7) is None
    assert "user_id = :user_id" in captured[0][0]
    assert captured[0][1] == {"id": 9, "user_id": 7}

    monkeypatch.setattr(shadow_routes, "get_shadow_account", lambda *_args, **_kwargs: None)
    with pytest.raises(HTTPException) as exc_info:
        shadow_routes.get_shadow_account_api(9, SimpleNamespace(id=8))
    assert exc_info.value.status_code == 404
