from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict, deque
from datetime import date, datetime
from pathlib import Path
from statistics import mean, stdev
from typing import Any, Callable

import pandas as pd

from src.config import scoring_constants as scoring
from src.config.settings import project_relative_path
from src.infrastructure.postgres import fetch_all, fetch_one, fetch_one_returning
from src.infrastructure.task_queue import enqueue_task_run
from src.services.account.account_workspace_service import assert_account_owned
from src.services.stock.quant_backtest_service import run_backtest
from src.services.data_sync.task_run_service import create_task_run, get_task_run, mark_task_failed
from src.services.account.trade_journal_service import (
    _apply_filter,
    _compute_biases,
    _compute_profile,
    _json,
    _roundtrip_sources,
    _sandboxed_upload_path,
    _valid_rows,
    run_trade_journal_analysis,
)
from src.utils.upload_limits import ensure_upload_path_size


SHADOW_ACCOUNT_QUERY_VERSION = "shadow_account_a5_v2"
SHADOW_ACCOUNT_SOURCE = "vibe_fusion_a5"
DEFAULT_FAST = 5
DEFAULT_SLOW = 20
_A_SHARE_RE = re.compile(r"^\d{6}\.(SZ|SH|BJ)$")

ProgressCallback = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


def enqueue_shadow_account_analysis(
    *,
    payload: dict[str, Any],
    created_by_user_id: int | None = None,
    account_id: int | None = None,
    idempotency_key: str | None = None,
    dispatch: bool = True,
) -> dict[str, Any]:
    request = _analysis_payload(payload)
    task = create_task_run(
        task_type="shadow_account.analyze",
        payload=request,
        idempotency_key=idempotency_key,
        created_by_user_id=created_by_user_id,
        account_id=account_id,
        max_retries=0,
        timeout_seconds=int(payload.get("timeout_seconds") or 1800),
    )
    dispatch_result = None
    if dispatch and task.get("status") == "queued":
        try:
            dispatch_result = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise
    return {"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch_result}


def run_shadow_account_analysis(
    payload: dict[str, Any],
    *,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict[str, Any]:
    request = _analysis_payload(payload)
    if progress_callback:
        progress_callback(0, 5, "shadow account payload prepared")

    batch_id = request.get("import_batch_id")
    if batch_id is None:
        journal = run_trade_journal_analysis(
            {
                **request,
                "persist_reviews": False,
            }
        )
        batch_id = int(journal["import_batch_id"])
    batch = _load_import_batch(batch_id=int(batch_id), user_id=request["user_id"], account_id=request.get("account_id"))
    if progress_callback:
        progress_callback(1, 5, "trade journal rows loaded")
    if cancel_check and cancel_check():
        return {"cancelled": True, "stage": "trade journal rows loaded"}

    all_df, parse_skipped_rows = _load_import_dataframe(int(batch["id"]))
    valid_df, invalid_rows = _valid_rows(all_df)
    invalid_rows = parse_skipped_rows + invalid_rows  # DF-5:数值解析失败剔行并入报出
    filtered = _apply_filter(valid_df, request["filter_expr"])
    if filtered.empty:
        raise ValueError("no valid trade journal rows for shadow account analysis")
    training, evaluation, split_provenance = _split_trade_windows(filtered)
    training_roundtrips_df = pd.DataFrame(_pair_trades_fifo_stable(training))
    evaluation_roundtrips_df = pd.DataFrame(_pair_trades_fifo_stable(evaluation))
    _validate_oos_samples(
        training=training,
        evaluation=evaluation,
        training_roundtrips_df=training_roundtrips_df,
        evaluation_roundtrips_df=evaluation_roundtrips_df,
    )
    split_provenance.update(
        {
            "training_roundtrip_count": int(len(training_roundtrips_df)),
            "evaluation_roundtrip_count": int(len(evaluation_roundtrips_df)),
        }
    )
    training_profile = _window_profile(training, training_roundtrips_df)
    training_biases = _compute_biases(training, training_roundtrips_df)
    inferred = infer_shadow_strategy(
        training,
        training_roundtrips_df,
        training_profile,
        training_biases,
        split_provenance=split_provenance,
    )
    if progress_callback:
        progress_callback(2, 5, "shadow strategy inferred")
    if cancel_check and cancel_check():
        return {"cancelled": True, "stage": "shadow strategy inferred"}

    backtest_payload = _backtest_payload(
        request=request,
        evaluation=evaluation,
        evaluation_start=pd.Timestamp(split_provenance["evaluation_start"]).date(),
        inferred=inferred,
    )
    backtest = run_backtest(
        backtest_payload,
        progress_callback=None,
        cancel_check=cancel_check,
    )
    if backtest.get("cancelled"):
        return {"cancelled": True, "stage": "shadow backtest", "result": backtest}
    if progress_callback:
        progress_callback(4, 5, "shadow backtest completed")

    evaluation_profile = _window_profile(evaluation, evaluation_roundtrips_df)
    actual_summary = _actual_summary(evaluation_roundtrips_df, evaluation_profile)
    evaluation_symbols = {
        str(symbol).upper()
        for symbol in evaluation_roundtrips_df.get("symbol", pd.Series(dtype=str)).dropna().tolist()
    }
    training_universe = {str(code).upper() for code in (inferred.get("params") or {}).get("ts_codes") or []}
    actual_vs_shadow = _compare_actual_shadow(
        actual_summary,
        backtest.get("summary") or {},
        evaluation_symbols=evaluation_symbols,
        training_universe=training_universe,
    )
    audit_id = _audit_id(
        user_id=request["user_id"],
        batch_id=int(batch["id"]),
        inferred=inferred,
        backtest_run_id=str(backtest["run_id"]),
    )
    row = _persist_shadow_account(
        request=request,
        import_batch_id=int(batch["id"]),
        inferred=inferred,
        backtest_run_id=str(backtest["run_id"]),
        actual_summary={
            **actual_summary,
            "actual_vs_shadow": actual_vs_shadow,
            "invalid_rows": invalid_rows,
        },
        audit_id=audit_id,
    )
    if progress_callback:
        progress_callback(5, 5, "shadow account persisted")
    return {
        "ok": True,
        "shadow_account_id": int(row["id"]),
        "inferred_strategy": inferred,
        "shadow_backtest_run_id": str(backtest["run_id"]),
        "backtest_run": backtest,
        "actual_vs_shadow": actual_vs_shadow,
        "audit_id": audit_id,
        "source": SHADOW_ACCOUNT_SOURCE,
    }


def infer_shadow_strategy(
    df: pd.DataFrame,
    roundtrips_df: pd.DataFrame,
    profile: dict[str, Any],
    biases: list[dict[str, Any]],
    *,
    split_provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    params = {"fast": DEFAULT_FAST, "slow": DEFAULT_SLOW}
    rules: list[dict[str, Any]] = []
    hold_rule = _holding_period_rule(profile, roundtrips_df)
    params.update(hold_rule["params"])
    rules.append(hold_rule)
    entry_rule = _entry_style_rule(biases, params)
    params.update(entry_rule["params"])
    rules.append(entry_rule)
    universe_rule = _universe_rule(df)
    params.update(universe_rule["params"])
    rules.append(universe_rule)
    position_rule = _position_rule(df, universe_rule)
    rules.append(position_rule)
    params["initial_capital"] = position_rule["params"]["initial_capital"]
    confidence_values = [float(rule["confidence"]) for rule in rules if rule.get("status") != "unknown"]
    confidence = round(mean(confidence_values), 3) if confidence_values else 0.0
    return {
        "name": "Shadow MA cross inferred from trade journal",
        "summary": _strategy_summary(rules, params),
        "template": "ma_cross_long_only",
        "market_scope": "A_SHARE_ONLY",
        "params": params,
        "rules": rules,
        "confidence": confidence,
        "provenance": {
            "query_version": SHADOW_ACCOUNT_QUERY_VERSION,
            "source": SHADOW_ACCOUNT_SOURCE,
            "llm_used": False,
            "template_policy": "A3 vetted ma_cross_long_only parameters only",
            **(split_provenance or {}),
        },
    }


def get_shadow_account(shadow_account_id: int, *, user_id: int) -> dict[str, Any] | None:
    row = fetch_one(
        """
        SELECT *
        FROM shadow_accounts
        WHERE id = :id AND user_id = :user_id
        """,
        {"id": int(shadow_account_id), "user_id": int(user_id)},
    )
    if row is None:
        return None
    inferred = _json_dict(row.get("inferred_strategy"))
    actual_summary = _json_dict(row.get("actual_summary"))
    return {
        "id": int(row["id"]),
        "import_batch_id": row.get("import_batch_id"),
        "inferred_strategy": inferred,
        "shadow_backtest_run_id": row.get("backtest_run_id"),
        "actual_vs_shadow": actual_summary.get("actual_vs_shadow") or {},
        "audit_id": row.get("audit_id"),
        "status": row.get("status"),
        "generated_at": _iso(row.get("created_at")),
    }


def _analysis_payload(payload: dict[str, Any]) -> dict[str, Any]:
    user_id = int(payload.get("user_id") or payload.get("created_by_user_id") or 0)
    if user_id <= 0:
        raise ValueError("user_id is required")
    account_id = int(payload["account_id"]) if payload.get("account_id") is not None else None
    if account_id is not None:
        assert_account_owned(user_id, account_id)
    import_batch_id = int(payload["import_batch_id"]) if payload.get("import_batch_id") is not None else None
    file_path = str(payload.get("file_path") or "").strip()
    if import_batch_id is None and not file_path:
        raise ValueError("import_batch_id or file_path is required")
    if import_batch_id is not None:
        _load_import_batch(batch_id=import_batch_id, user_id=user_id, account_id=account_id)
    resolved_file_path: str | None = None
    if file_path:
        path = _sandboxed_upload_path(user_id=user_id, file_path=file_path)
        if path.suffix.lower() not in {".csv", ".xlsx", ".xls"}:
            raise ValueError("unsupported file extension: expected .csv/.xlsx/.xls")
        if not path.exists():
            raise FileNotFoundError(f"trade journal file not found: {file_path}")
        ensure_upload_path_size(path)
        resolved_file_path = str(path)
    return {
        "user_id": user_id,
        "family_id": int(payload.get("family_id") or user_id),
        "account_id": account_id,
        "import_batch_id": import_batch_id,
        "file_path": resolved_file_path,
        "source_type": str(payload.get("source_type") or "SHADOW_ACCOUNT").strip().upper(),
        "filter_expr": str(payload.get("filter_expr") or ""),
        "validation": payload.get("validation"),
        "seed": int(payload.get("seed") or 42),
        "timeout_seconds": int(payload.get("timeout_seconds") or 1800),
    }


def _load_import_batch(*, batch_id: int, user_id: int, account_id: int | None) -> dict[str, Any]:
    params: dict[str, Any] = {"id": int(batch_id), "user_id": int(user_id)}
    account_clause = ""
    if account_id is not None:
        account_clause = "AND (account_id = :account_id OR account_id IS NULL)"
        params["account_id"] = int(account_id)
    row = fetch_one(
        f"""
        SELECT *
        FROM import_batches
        WHERE id = :id AND user_id = :user_id
          {account_clause}
        """,
        params,
    )
    if row is None:
        raise LookupError("import batch not found")
    return row


def _load_import_dataframe(batch_id: int) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    rows = fetch_all(
        """
        SELECT row_number, parsed_payload, raw_payload, status
        FROM raw_import_records
        WHERE batch_id = :batch_id
        ORDER BY row_number
        """,
        {"batch_id": int(batch_id)},
    )
    payloads: list[dict[str, Any]] = []
    for row in rows:
        if str(row.get("status") or "").upper() != "SUCCEEDED":
            continue
        parsed = _json_dict(row.get("parsed_payload"))
        if not parsed:
            raw = _json_dict(row.get("raw_payload"))
            parsed = raw.get("record") if isinstance(raw.get("record"), dict) else {}
        if parsed:
            parsed.setdefault("source_row_number", row.get("row_number"))
            payloads.append(parsed)
    if not payloads:
        raise ValueError("import batch has no valid parsed trade rows")
    frame = pd.DataFrame(payloads)
    if "datetime" in frame:
        frame["datetime"] = pd.to_datetime(frame["datetime"], errors="coerce")
    numeric_columns = [column for column in ("quantity", "price", "amount", "fee") if column in frame]
    for column in numeric_columns:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    if "side" in frame:
        frame["side"] = frame["side"].astype(str).str.lower()
    if "source_row_number" in frame:
        frame["source_row_number"] = pd.to_numeric(frame["source_row_number"], errors="coerce").fillna(0).astype(int)
    # 修复车C DF-5:数值解析失败不再 fillna(0.0)——0 元/0 股/0 费交易会静默塑形 FIFO roundtrip 与
    # 影子画像(amount/fee 清零可穿过 _valid_rows 的 quantity/price>0 门);NaN 整行剔除并报出行号
    skipped_invalid_rows: list[dict[str, Any]] = []
    if numeric_columns:
        bad_mask = frame[numeric_columns].isna().any(axis=1)
        if bool(bad_mask.any()):
            if "source_row_number" in frame:
                skipped_invalid_rows = [
                    {"row_number": int(row_number), "reason": "numeric_parse_failed"}
                    for row_number in frame.loc[bad_mask, "source_row_number"]
                ]
            else:
                skipped_invalid_rows = [{"row_number": None, "reason": "numeric_parse_failed"}] * int(bad_mask.sum())
            frame = frame[~bad_mask].copy()
    return frame, skipped_invalid_rows


def _split_trade_windows(filtered: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    ordered = filtered.sort_values(["datetime", "source_row_number"], kind="mergesort").reset_index(drop=True)
    trade_dates = ordered["datetime"].dt.normalize().drop_duplicates().tolist()
    if len(trade_dates) < 2:
        raise ValueError("shadow account out-of-sample split requires at least 2 distinct trade dates")
    split_index = int(len(trade_dates) * scoring.SHADOW_ACCOUNT_TRAIN_RATIO)
    if split_index <= 0 or split_index >= len(trade_dates):
        raise ValueError("shadow account out-of-sample split requires non-empty training and evaluation windows")
    evaluation_start = pd.Timestamp(trade_dates[split_index])
    normalized_dates = ordered["datetime"].dt.normalize()
    training = ordered[normalized_dates < evaluation_start].copy()
    evaluation = ordered[normalized_dates >= evaluation_start].copy()
    training_sources = {int(value) for value in training["source_row_number"].dropna().tolist()}
    evaluation_sources = {int(value) for value in evaluation["source_row_number"].dropna().tolist()}
    if training_sources & evaluation_sources:
        raise ValueError("shadow account training and evaluation source rows must not overlap")
    return training, evaluation, {
        "split_policy": "unique_trade_dates_70_30_train_before_evaluation_start",
        "training_start": str(training["datetime"].min().date()),
        "training_end": str(training["datetime"].max().date()),
        "evaluation_start": str(evaluation_start.date()),
        "evaluation_end": str(evaluation["datetime"].max().date()),
        "training_row_count": int(len(training)),
        "evaluation_row_count": int(len(evaluation)),
    }


def _pair_trades_fifo_stable(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Pair fills after the canonical datetime/source-row stable ordering."""
    queues: dict[str, deque[dict[str, Any]]] = defaultdict(deque)
    roundtrips: list[dict[str, Any]] = []
    ordered = df.sort_values(["datetime", "source_row_number"], kind="mergesort")
    for row in ordered.itertuples(index=False):
        if row.side == "buy":
            queues[row.symbol].append(
                {
                    "dt": row.datetime,
                    "qty": float(row.quantity),
                    "price": float(row.price),
                    "fee": float(row.fee),
                    "source_row_number": int(row.source_row_number),
                }
            )
            continue
        remaining = float(row.quantity)
        queue = queues[row.symbol]
        while remaining > 1e-9 and queue:
            lot = queue[0]
            take = min(float(lot["qty"]), remaining)
            hold = (row.datetime - lot["dt"]).total_seconds() / 86400.0
            gross = (float(row.price) - float(lot["price"])) * take
            buy_fee = float(lot["fee"]) * (take / float(lot["qty"])) if lot["qty"] else 0.0
            sell_fee = float(row.fee) * (take / float(row.quantity)) if row.quantity else 0.0
            pnl = gross - buy_fee - sell_fee
            cost = float(lot["price"]) * take
            roundtrips.append(
                {
                    "symbol": row.symbol,
                    "buy_dt": lot["dt"],
                    "sell_dt": row.datetime,
                    "qty": take,
                    "buy_price": float(lot["price"]),
                    "sell_price": float(row.price),
                    "hold_days": round(hold, 2),
                    "pnl": round(pnl, 2),
                    "pnl_pct": round(pnl / cost, 4) if cost else 0.0,
                    "buy_source_row": int(lot["source_row_number"]),
                    "sell_source_row": int(row.source_row_number),
                }
            )
            lot["qty"] = float(lot["qty"]) - take
            remaining -= take
            if lot["qty"] <= 1e-9:
                queue.popleft()
    return roundtrips


def _validate_oos_samples(
    *,
    training: pd.DataFrame,
    evaluation: pd.DataFrame,
    training_roundtrips_df: pd.DataFrame,
    evaluation_roundtrips_df: pd.DataFrame,
) -> None:
    for label, frame in (("training", training), ("evaluation", evaluation)):
        symbols = frame["symbol"].astype(str).str.upper()
        prices = pd.to_numeric(frame["price"], errors="coerce")
        if not bool((symbols.map(_is_a_share) & prices.gt(0)).any()):
            raise ValueError(
                f"shadow account {label} window requires at least one valid A-share trade with a positive price"
            )
    if len(training_roundtrips_df) < scoring.SHADOW_ACCOUNT_MIN_ROUNDTRIPS:
        raise ValueError(
            "shadow account training window requires at least "
            f"{scoring.SHADOW_ACCOUNT_MIN_ROUNDTRIPS} complete FIFO roundtrips"
        )
    if evaluation_roundtrips_df.empty:
        raise ValueError("shadow account evaluation window requires at least 1 complete FIFO roundtrip")


def _window_profile(df: pd.DataFrame, roundtrips_df: pd.DataFrame) -> dict[str, Any]:
    """Reuse journal profile dimensions while pinning FIFO metrics to stable pairs."""
    profile = dict(_compute_profile(df))
    if roundtrips_df.empty:
        profile.update(
            {
                "total_roundtrips": 0,
                "avg_holding_days": 0.0,
                "win_rate": 0.0,
                "profit_loss_ratio": None,
                "total_pnl": 0.0,
                "max_drawdown": 0.0,
                "roundtrips_sample": [],
            }
        )
        return profile
    wins = roundtrips_df[roundtrips_df["pnl"] > 0]
    losses = roundtrips_df[roundtrips_df["pnl"] < 0]
    avg_win = float(wins["pnl"].mean()) if len(wins) else 0.0
    avg_loss = float(losses["pnl"].mean()) if len(losses) else 0.0
    pnl_ratio = round(avg_win / abs(avg_loss), 2) if avg_loss else None
    cumulative = roundtrips_df.sort_values(["sell_dt", "sell_source_row"], kind="mergesort")["pnl"].cumsum()
    drawdown = (cumulative - cumulative.cummax()).min()
    sample = roundtrips_df.head(5).copy()
    sample["buy_dt"] = sample["buy_dt"].astype(str)
    sample["sell_dt"] = sample["sell_dt"].astype(str)
    profile.update(
        {
            "total_roundtrips": int(len(roundtrips_df)),
            "avg_holding_days": round(float(roundtrips_df["hold_days"].mean()), 2),
            "win_rate": round(len(wins) / len(roundtrips_df), 4),
            "profit_loss_ratio": pnl_ratio,
            "total_pnl": round(float(roundtrips_df["pnl"].sum()), 2),
            "max_drawdown": round(float(drawdown), 2) if pd.notna(drawdown) else 0.0,
            "roundtrips_sample": sample.to_dict(orient="records"),
        }
    )
    return profile


def _holding_period_rule(profile: dict[str, Any], roundtrips_df: pd.DataFrame) -> dict[str, Any]:
    count = int(profile.get("total_roundtrips") or 0)
    avg_hold = float(profile.get("avg_holding_days") or 0.0)
    if count < scoring.SHADOW_ACCOUNT_MIN_ROUNDTRIPS or avg_hold <= 0:
        return _rule(
            "holding_period",
            {"fast": DEFAULT_FAST, "slow": DEFAULT_SLOW},
            scoring.SHADOW_ACCOUNT_UNKNOWN_CONFIDENCE,
            "unknown",
            f"样本不足：少于 {scoring.SHADOW_ACCOUNT_MIN_ROUNDTRIPS} 个 FIFO roundtrips，使用 A3 默认均线窗口。",
            {"roundtrips": count, "avg_holding_days": avg_hold},
            _roundtrip_sources(roundtrips_df) if not roundtrips_df.empty else [],
        )
    if avg_hold <= scoring.SHADOW_ACCOUNT_HOLD_SHORT_DAYS:
        params = {"fast": 3, "slow": 12}
    elif avg_hold <= scoring.SHADOW_ACCOUNT_HOLD_MEDIUM_DAYS:
        params = {"fast": 5, "slow": 20}
    elif avg_hold <= scoring.SHADOW_ACCOUNT_HOLD_LONG_DAYS:
        params = {"fast": 10, "slow": 50}
    else:
        params = {"fast": 20, "slow": 100}
    confidence = min(
        scoring.SHADOW_ACCOUNT_HOLD_CONFIDENCE_CAP,
        scoring.SHADOW_ACCOUNT_CONFIDENCE_BASE + count / scoring.SHADOW_ACCOUNT_HOLD_CONFIDENCE_DIVISOR,
    )
    return _rule(
        "holding_period",
        params,
        confidence,
        "inferred",
        f"平均持有 {avg_hold:.2f} 天，映射到 ma_cross_long_only fast={params['fast']} slow={params['slow']}。",
        {"roundtrips": count, "avg_holding_days": avg_hold},
        _roundtrip_sources(roundtrips_df),
    )


def _entry_style_rule(biases: list[dict[str, Any]], current_params: dict[str, Any]) -> dict[str, Any]:
    chasing = next((bias for bias in biases if bias.get("type") == "chasing_momentum"), None)
    if not chasing:
        return _rule(
            "entry_style",
            {"fast": current_params["fast"], "slow": current_params["slow"]},
            scoring.SHADOW_ACCOUNT_UNKNOWN_CONFIDENCE,
            "unknown",
            "样本不足：没有 chasing_momentum 指标，保留当前均线参数。",
            {},
            [],
        )
    score = float(chasing.get("score") or 0.0)
    if score >= scoring.SHADOW_ACCOUNT_CHASING_HIGH_CUTOFF:
        params = {"fast": max(int(current_params["fast"]), 10), "slow": max(int(current_params["slow"]), 50)}
        evidence = "追涨倾向高，采用更慢的趋势跟随窗口。"
    elif score <= scoring.SHADOW_ACCOUNT_CHASING_LOW_CUTOFF:
        params = {"fast": min(int(current_params["fast"]), 5), "slow": min(int(current_params["slow"]), 20)}
        evidence = "追涨倾向低，采用偏短均线窗口。"
    else:
        params = {"fast": int(current_params["fast"]), "slow": int(current_params["slow"])}
        evidence = "追涨倾向中性，保留持有期推断窗口。"
    sources = [int(item["row_number"]) for item in chasing.get("sources") or [] if item.get("row_number") is not None]
    confidence = min(
        scoring.SHADOW_ACCOUNT_CHASING_CONFIDENCE_CAP,
        scoring.SHADOW_ACCOUNT_CONFIDENCE_BASE + abs(score - scoring.SHADOW_ACCOUNT_CHASING_CONFIDENCE_CENTER),
    )
    return _rule(
        "entry_style",
        params,
        confidence,
        "inferred" if sources else "unknown",
        f"{evidence} chasing_momentum score={score:.3f}。",
        {"chase_ratio": score, "severity": chasing.get("severity")},
        sources,
    )


def _universe_rule(df: pd.DataFrame) -> dict[str, Any]:
    symbols = sorted({str(value).upper() for value in df.get("symbol", []) if _is_a_share(str(value).upper())})
    if not symbols:
        return _rule(
            "universe",
            {"ts_codes": []},
            0.0,
            "unknown",
            "样本不足：流水中没有可用于 A 股回测的 ts_code。",
            {"a_share_symbols": 0},
            [],
        )
    sources = [int(v) for v in df[df["symbol"].astype(str).str.upper().isin(symbols)]["source_row_number"].dropna().tolist()]
    return _rule(
        "universe",
        {"ts_codes": symbols, "max_symbols": min(len(symbols), scoring.SHADOW_ACCOUNT_UNIVERSE_MAX_SYMBOLS)},
        min(
            scoring.SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_CAP,
            scoring.SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_BASE + len(symbols) / scoring.SHADOW_ACCOUNT_UNIVERSE_CONFIDENCE_DIVISOR,
        ),
        "inferred",
        f"股票池取流水实际 A 股标的，共 {len(symbols)} 只。",
        {"a_share_symbols": len(symbols), "ts_codes": symbols},
        sources,
    )


def _position_rule(df: pd.DataFrame, universe_rule: dict[str, Any]) -> dict[str, Any]:
    buys = df[df["side"] == "buy"] if "side" in df else pd.DataFrame()
    buy_amounts = buys["amount"].dropna().astype(float).abs().tolist() if "amount" in buys else []
    if len(buy_amounts) < scoring.SHADOW_ACCOUNT_POSITION_MIN_BUYS:
        return _rule(
            "position_sizing",
            {"initial_capital": scoring.SHADOW_ACCOUNT_POSITION_DEFAULT_CAPITAL},
            scoring.SHADOW_ACCOUNT_UNKNOWN_CONFIDENCE,
            "unknown",
            f"样本不足：买入金额样本少于 {scoring.SHADOW_ACCOUNT_POSITION_MIN_BUYS} 笔，使用 A3 默认初始资金。",
            {"buy_count": len(buy_amounts)},
            [int(v) for v in buys.get("source_row_number", pd.Series(dtype=int)).dropna().tolist()],
        )
    median_amount = float(pd.Series(buy_amounts).median())
    symbol_count = max(1, len((universe_rule.get("params") or {}).get("ts_codes") or []))
    initial_capital = max(
        scoring.SHADOW_ACCOUNT_POSITION_CAPITAL_FLOOR,
        round(median_amount * min(symbol_count, scoring.SHADOW_ACCOUNT_POSITION_SYMBOL_CAP), 2),
    )
    return _rule(
        "position_sizing",
        {"initial_capital": initial_capital},
        min(
            scoring.SHADOW_ACCOUNT_POSITION_CONFIDENCE_CAP,
            scoring.SHADOW_ACCOUNT_CONFIDENCE_BASE + len(buy_amounts) / scoring.SHADOW_ACCOUNT_POSITION_CONFIDENCE_DIVISOR,
        ),
        "inferred",
        f"买入金额中位数 {median_amount:.2f}，按股票池规模近似影子初始资金 {initial_capital:.2f}。",
        {"buy_count": len(buy_amounts), "median_buy_amount": round(median_amount, 2), "symbol_count": symbol_count},
        [int(v) for v in buys["source_row_number"].dropna().tolist()],
    )


def _backtest_payload(
    *,
    request: dict[str, Any],
    evaluation: pd.DataFrame,
    evaluation_start: date,
    inferred: dict[str, Any],
) -> dict[str, Any]:
    ts_codes = list((inferred.get("params") or {}).get("ts_codes") or [])
    if not ts_codes:
        raise ValueError("A-share ts_codes are required for shadow backtest")
    end = pd.to_datetime(evaluation["datetime"].max()).date()
    params = inferred["params"]
    return {
        "strategy": "ma_cross_long_only",
        "ts_codes": ts_codes,
        "start_date": evaluation_start.isoformat(),
        "end_date": end.isoformat(),
        "params": {"fast": int(params.get("fast") or DEFAULT_FAST), "slow": int(params.get("slow") or DEFAULT_SLOW)},
        "initial_capital": float(params.get("initial_capital") or 1_000_000.0),
        "seed": int(request.get("seed") or 42),
        "validation": request.get("validation"),
        "max_symbols": min(len(ts_codes), 200),
    }


def _actual_summary(roundtrips_df: pd.DataFrame, profile: dict[str, Any]) -> dict[str, Any]:
    total_pnl = float(profile.get("total_pnl") or 0.0)
    buy_amount = (
        float((roundtrips_df["buy_price"].astype(float) * roundtrips_df["qty"].astype(float)).sum())
        if not roundtrips_df.empty
        else 0.0
    )
    total_return = total_pnl / buy_amount if buy_amount else None
    pnl_pcts = roundtrips_df["pnl_pct"].astype(float).tolist() if "pnl_pct" in roundtrips_df else []
    sharpe = None
    if len(pnl_pcts) > 1 and stdev(pnl_pcts) > 1e-12:
        sharpe = mean(pnl_pcts) / stdev(pnl_pcts)
    return {
        "total_return": _round_or_none(total_return),
        "sharpe": _round_or_none(sharpe),
        "win_rate": _round_or_none(profile.get("win_rate")),
        "total_pnl": total_pnl,
        "buy_amount": round(buy_amount, 4),
        "roundtrips": int(profile.get("total_roundtrips") or 0),
        "statistics_basis": (
            "evaluation-only A4 FIFO roundtrips; actual total_return uses net closed-trade PnL "
            "divided by closed-roundtrip buy amount"
        ),
    }


def _compare_actual_shadow(
    actual: dict[str, Any],
    shadow_summary: dict[str, Any],
    *,
    evaluation_symbols: set[str],
    training_universe: set[str],
) -> dict[str, Any]:
    universe_covered = evaluation_symbols.issubset(training_universe)
    win_actual = _float_or_none(actual.get("win_rate"))
    win_shadow = _float_or_none(shadow_summary.get("win_rate"))
    if win_actual is None or win_shadow is None:
        win_comparable = False
        win_reason = "missing_metric_value"
    elif not universe_covered:
        win_comparable = False
        win_reason = "evaluation_universe_not_covered_by_training_universe"
    else:
        win_comparable = True
        win_reason = "same_net_closed_trade_basis"
    return {
        "total_return": _metric_pair(
            actual.get("total_return"),
            shadow_summary.get("total_return"),
            comparable=False,
            reason="different_return_denominator",
            actual_basis="evaluation_fifo_closed_net_pnl_over_closed_buy_amount",
            shadow_basis="evaluation_fee_adjusted_equity_return",
        ),
        "sharpe": _metric_pair(
            actual.get("sharpe"),
            shadow_summary.get("sharpe"),
            comparable=False,
            reason="different_sampling_and_annualization",
            actual_basis="evaluation_fifo_per_trade_net_return_unannualized",
            shadow_basis="evaluation_daily_fee_adjusted_equity_return_annualized",
        ),
        "win_rate": _metric_pair(
            win_actual,
            win_shadow,
            comparable=win_comparable,
            reason=win_reason,
            actual_basis="evaluation_fifo_closed_trades_net_of_fees",
            shadow_basis="evaluation_shadow_closed_trades_net_of_fees",
        ),
    }


def _persist_shadow_account(
    *,
    request: dict[str, Any],
    import_batch_id: int,
    inferred: dict[str, Any],
    backtest_run_id: str,
    actual_summary: dict[str, Any],
    audit_id: str,
) -> dict[str, Any]:
    row = fetch_one_returning(
        """
        INSERT INTO shadow_accounts (
            family_id, user_id, account_id, import_batch_id,
            inferred_strategy, confidence, backtest_run_id,
            actual_summary, audit_id, status, created_at, updated_at
        )
        VALUES (
            :family_id, :user_id, :account_id, :import_batch_id,
            CAST(:inferred_strategy AS json), :confidence, :backtest_run_id,
            CAST(:actual_summary AS json), :audit_id, 'SUCCEEDED', now(), now()
        )
        RETURNING *
        """,
        {
            "family_id": request["family_id"],
            "user_id": request["user_id"],
            "account_id": request.get("account_id"),
            "import_batch_id": import_batch_id,
            "inferred_strategy": _json(inferred),
            "confidence": inferred.get("confidence"),
            "backtest_run_id": backtest_run_id,
            "actual_summary": _json(actual_summary),
            "audit_id": audit_id,
        },
    )
    if row is None:
        raise RuntimeError("failed to persist shadow account")
    return row


def _rule(
    kind: str,
    params: dict[str, Any],
    confidence: float,
    status: str,
    evidence: str,
    metrics: dict[str, Any],
    sources: list[int],
) -> dict[str, Any]:
    return {
        "type": kind,
        "params": params,
        "confidence": round(max(0.0, min(float(confidence), 1.0)), 3),
        "status": status,
        "evidence": evidence,
        "metrics": metrics,
        "sources": [{"row_number": int(row)} for row in sorted(set(sources))[:100]],
    }


def _strategy_summary(rules: list[dict[str, Any]], params: dict[str, Any]) -> str:
    unknown = [rule["type"] for rule in rules if rule.get("status") == "unknown"]
    suffix = f" Unknown rules: {', '.join(unknown)}." if unknown else ""
    return f"Use A3 ma_cross_long_only with fast={params['fast']} slow={params['slow']} over inferred A-share universe.{suffix}"


def _metric_pair(
    actual_value: Any,
    shadow_value: Any,
    *,
    comparable: bool,
    reason: str,
    actual_basis: str,
    shadow_basis: str,
) -> dict[str, Any]:
    actual = _float_or_none(actual_value)
    shadow = _float_or_none(shadow_value)
    metric_comparable = bool(comparable and actual is not None and shadow is not None)
    delta = round(shadow - actual, 6) if metric_comparable else None
    return {
        "actual": actual,
        "shadow": shadow,
        "delta": delta,
        "comparable": metric_comparable,
        "reason": reason,
        "actual_basis": actual_basis,
        "shadow_basis": shadow_basis,
    }


def _json_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if value in (None, ""):
        return {}
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _audit_id(*, user_id: int, batch_id: int, inferred: dict[str, Any], backtest_run_id: str) -> str:
    provenance = inferred.get("provenance") or {}
    seed = {
        "query_version": SHADOW_ACCOUNT_QUERY_VERSION,
        "user_id": user_id,
        "batch_id": batch_id,
        "params": inferred.get("params"),
        "split_provenance": {
            key: provenance.get(key)
            for key in (
                "split_policy",
                "training_start",
                "training_end",
                "evaluation_start",
                "evaluation_end",
                "training_row_count",
                "evaluation_row_count",
                "training_roundtrip_count",
                "evaluation_roundtrip_count",
            )
        },
        "backtest_run_id": backtest_run_id,
    }
    return hashlib.sha256(json.dumps(seed, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]


def _is_a_share(value: str) -> bool:
    return bool(_A_SHARE_RE.match(value.upper()))


def _round_or_none(value: Any) -> float | None:
    value = _float_or_none(value)
    return round(value, 6) if value is not None else None


def _float_or_none(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass
    return float(value)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def sandboxed_shadow_upload_path(*, user_id: int, file_path: str) -> Path:
    return _sandboxed_upload_path(user_id=user_id, file_path=file_path)


def shadow_upload_relative_path(path: Path) -> str:
    return project_relative_path(path)
