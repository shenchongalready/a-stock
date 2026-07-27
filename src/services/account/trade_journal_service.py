"""Trade Journal Analyzer service.

Adapted from HKUDS/Vibe-Trading (MIT):
agent/src/tools/trade_journal_tool.py @ c2195b2fb479a9292d2291886045a1f1fc9d4927.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque
from datetime import date
from pathlib import Path
from typing import Any, Callable

import pandas as pd
from sqlalchemy import text

from src.config import scoring_constants as scoring
from src.config.settings import PROJECT_ROOT, project_relative_path, resolve_project_path
from src.infrastructure.postgres import session_scope
from src.infrastructure.task_queue import enqueue_task_run
from src.services._vendor.trade_journal_parsers import parse_file, records_to_dataframe
from src.services.account.account_workspace_service import assert_account_owned
from src.services.data_sync.task_run_service import (
    create_task_run,
    get_task_run,
    mark_task_failed,
    task_run_should_dispatch,
)
from src.utils.upload_limits import ensure_upload_path_size


TRADE_JOURNAL_SOURCE = "vibe_fusion_a4"
TRADE_JOURNAL_QUERY_VERSION = "trade_journal_a4_v1"
SUPPORTED_BIAS_TYPES = ("disposition_effect", "overtrading", "chasing_momentum", "anchoring")
TRADE_JOURNAL_UPLOAD_ROOT = PROJECT_ROOT / "data" / "import_uploads" / "trade_journal"

ProgressCallback = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]


def enqueue_trade_journal_analysis(
    *,
    payload: dict[str, Any],
    created_by_user_id: int | None = None,
    account_id: int | None = None,
    idempotency_key: str | None = None,
    dispatch: bool = True,
) -> dict[str, Any]:
    request = _analysis_payload(payload)
    task = create_task_run(
        task_type="trade_journal.analyze",
        payload=request,
        idempotency_key=idempotency_key,
        created_by_user_id=created_by_user_id,
        account_id=account_id,
        max_retries=0,
        timeout_seconds=int(payload.get("timeout_seconds") or 1800),
    )
    dispatch_result = None
    if dispatch and task_run_should_dispatch(task):
        try:
            dispatch_result = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise
    return {"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch_result}


def run_trade_journal_analysis(
    payload: dict[str, Any],
    *,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict[str, Any]:
    request = _analysis_payload(payload)
    if progress_callback:
        progress_callback(0, 4, "trade journal payload prepared")

    path = resolve_project_path(request["file_path"])
    fmt, records = parse_file(path)
    if progress_callback:
        progress_callback(1, 4, "trade journal parsed")
    if cancel_check and cancel_check():
        return {"cancelled": True, "stage": "trade journal parsed"}

    all_df = records_to_dataframe(records)
    valid_df, invalid_rows = _valid_rows(all_df)
    if valid_df.empty:
        raise ValueError("no valid trade journal rows parsed")
    filtered = _apply_filter(valid_df, request["filter_expr"])
    if filtered.empty:
        raise ValueError("no trade journal rows after filter")

    profile = _compute_profile(filtered)
    roundtrips = pair_trades_fifo(filtered)
    roundtrips_df = pd.DataFrame(roundtrips)
    biases = _compute_biases(filtered, roundtrips_df)
    if progress_callback:
        progress_callback(2, 4, "trade journal analyzed")
    if cancel_check and cancel_check():
        return {"cancelled": True, "stage": "trade journal analyzed"}

    with session_scope() as session:
        batch = _persist_import_batch(
            session=session,
            request=request,
            format_detected=fmt,
            all_df=all_df,
            invalid_rows=invalid_rows,
        )
        analysis_id = _analysis_id(request=request, batch_id=int(batch["id"]), biases=biases)
        review_ids = (
            _persist_trade_reviews(
                session=session,
                request=request,
                analysis_id=analysis_id,
                biases=biases,
            )
            if request["persist_reviews"]
            else []
        )

    result = {
        "ok": True,
        "analysis_id": analysis_id,
        "import_batch_id": int(batch["id"]),
        "format_detected": fmt,
        "total_records": int(len(filtered)),
        "profile": profile,
        "biases": biases,
        "provenance": {
            "query_version": TRADE_JOURNAL_QUERY_VERSION,
            "source": TRADE_JOURNAL_SOURCE,
            "parser_source": "HKUDS/Vibe-Trading agent/src/tools/trade_journal_parsers.py c2195b2fb479a9292d2291886045a1f1fc9d4927",
            "rules_source": "HKUDS/Vibe-Trading agent/src/tools/trade_journal_tool.py c2195b2fb479a9292d2291886045a1f1fc9d4927",
            "file_name": Path(request["file_path"]).name,
            "file_path": project_relative_path(request["file_path"]),
            "encoding_policy": "csv utf-8 -> utf-8-sig -> gbk -> gb2312",
            "format_detected": fmt,
            "statistics_basis": "FIFO roundtrips from parsed broker fills; unmatched open positions ignored for closed-trade PnL",
            "sample_range": _format_range(filtered),
            "row_count": int(len(all_df)),
            "valid_row_count": int(len(valid_df)),
            "invalid_rows": invalid_rows,
            "source_rows": sorted(int(v) for v in filtered["source_row_number"].dropna().unique().tolist()),
            "bias_types": list(SUPPORTED_BIAS_TYPES),
            "llm_used": False,
        },
        "trade_review_ids": review_ids,
        "source": TRADE_JOURNAL_SOURCE,
    }
    if progress_callback:
        progress_callback(4, 4, "trade journal persisted")
    return result


def pair_trades_fifo(df: pd.DataFrame) -> list[dict[str, Any]]:
    queues: dict[str, deque] = defaultdict(deque)
    roundtrips: list[dict[str, Any]] = []
    for row in df.sort_values("datetime").itertuples(index=False):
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
        q = queues[row.symbol]
        while remaining > 1e-9 and q:
            lot = q[0]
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
                q.popleft()
    return roundtrips


def _safe_div(a: float, b: float) -> float:
    return float(a) / float(b) if b else 0.0


def _compute_profile(df: pd.DataFrame) -> dict[str, Any]:
    roundtrips = pair_trades_fifo(df)
    rts_df = pd.DataFrame(roundtrips)
    total_trades = int(len(df))
    span_days = max(1, int((df["datetime"].max() - df["datetime"].min()).days))
    freq_per_week = round(total_trades / span_days * 7, 2)

    if not rts_df.empty:
        wins = rts_df[rts_df["pnl"] > 0]
        losses = rts_df[rts_df["pnl"] < 0]
        avg_win = float(wins["pnl"].mean()) if len(wins) else 0.0
        avg_loss = float(losses["pnl"].mean()) if len(losses) else 0.0
        win_rate = round(len(wins) / len(rts_df), 4)
        pnl_ratio = round(_safe_div(avg_win, abs(avg_loss)), 2) if avg_loss else None
        avg_hold = round(float(rts_df["hold_days"].mean()), 2)
        total_pnl = round(float(rts_df["pnl"].sum()), 2)
        cumulative = rts_df.sort_values("sell_dt")["pnl"].cumsum()
        drawdown = (cumulative - cumulative.cummax()).min()
        max_drawdown = round(float(drawdown), 2) if pd.notna(drawdown) else 0.0
    else:
        win_rate = avg_hold = total_pnl = max_drawdown = 0.0
        pnl_ratio = None

    top_symbols = (
        df.groupby("symbol")
        .agg(trades=("symbol", "count"), total_amount=("amount", "sum"))
        .sort_values("total_amount", ascending=False)
        .head(10)
        .round(2)
        .reset_index()
        .to_dict(orient="records")
    )
    market_dist = {str(key): int(value) for key, value in df["market"].value_counts().to_dict().items()}
    sample = rts_df.head(5).copy()
    if not sample.empty:
        sample["buy_dt"] = sample["buy_dt"].astype(str)
        sample["sell_dt"] = sample["sell_dt"].astype(str)
    return {
        "total_trades": total_trades,
        "total_roundtrips": int(len(rts_df)),
        "avg_holding_days": avg_hold,
        "trade_frequency_per_week": freq_per_week,
        "win_rate": win_rate,
        "profit_loss_ratio": pnl_ratio,
        "total_pnl": total_pnl,
        "max_drawdown": max_drawdown,
        "top_symbols": top_symbols,
        "market_distribution": market_dist,
        "hourly_distribution": {int(k): int(v) for k, v in df["datetime"].dt.hour.value_counts().sort_index().to_dict().items()},
        "roundtrips_sample": sample.to_dict(orient="records") if not sample.empty else [],
    }


def _severity(score: float, thresholds: tuple[float, float]) -> str:
    med, high = thresholds
    if score >= high:
        return "high"
    if score >= med:
        return "medium"
    return "low"


def _bias(kind: str, severity: str, score: float, evidence: str, metrics: dict[str, Any], sources: list[int]) -> dict[str, Any]:
    return {
        "type": kind,
        "severity": severity,
        "score": round(float(score), 4),
        "evidence": evidence,
        "metrics": metrics,
        "sources": [{"row_number": int(row)} for row in sorted(set(sources))[:50]],
    }


def _compute_biases(df: pd.DataFrame, rts_df: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        _disposition_effect(rts_df),
        _overtrading(df, rts_df),
        _chasing_momentum(df),
        _anchoring(df),
    ]


def _disposition_effect(rts_df: pd.DataFrame) -> dict[str, Any]:
    if rts_df.empty:
        return _bias("disposition_effect", "low", 0.0, "no closed roundtrips", {}, [])
    wins = rts_df[rts_df["pnl"] > 0]
    losses = rts_df[rts_df["pnl"] < 0]
    if wins.empty or losses.empty:
        return _bias(
            "disposition_effect",
            "low",
            0.0,
            "not enough winners and losers to compare holding times",
            {"winning_roundtrips": int(len(wins)), "losing_roundtrips": int(len(losses))},
            _roundtrip_sources(rts_df),
        )
    win_hold = float(wins["hold_days"].mean())
    loss_hold = float(losses["hold_days"].mean())
    ratio = loss_hold / win_hold if win_hold > 0 else 0.0
    severity = _severity(ratio, (scoring.TRADE_JOURNAL_DISPOSITION_MEDIUM, scoring.TRADE_JOURNAL_DISPOSITION_HIGH))
    return _bias(
        "disposition_effect",
        severity,
        ratio,
        f"Losing roundtrips held {loss_hold:.1f}d vs winning {win_hold:.1f}d (ratio {ratio:.2f}).",
        {
            "ratio_loss_to_win_hold": round(ratio, 2),
            "avg_winner_hold_days": round(win_hold, 2),
            "avg_loser_hold_days": round(loss_hold, 2),
            "winning_roundtrips": int(len(wins)),
            "losing_roundtrips": int(len(losses)),
        },
        _roundtrip_sources(pd.concat([wins, losses])),
    )


def _overtrading(df: pd.DataFrame, rts_df: pd.DataFrame) -> dict[str, Any]:
    if df.empty or rts_df.empty:
        return _bias("overtrading", "low", 0.0, "insufficient data", {}, [])
    daily_trades = df.groupby(df["datetime"].dt.date).size()
    if len(daily_trades) < scoring.TRADE_JOURNAL_OVERTRADING_MIN_DAYS:
        return _bias(
            "overtrading",
            "low",
            0.0,
            f"fewer than {scoring.TRADE_JOURNAL_OVERTRADING_MIN_DAYS} trading days",
            {"trading_days": int(len(daily_trades))},
            [],
        )

    busy_cut = daily_trades.quantile(scoring.TRADE_JOURNAL_OVERTRADING_BUSY_QUANTILE)
    quiet_cut = daily_trades.quantile(scoring.TRADE_JOURNAL_OVERTRADING_QUIET_QUANTILE)
    busy_days = set(daily_trades[daily_trades >= busy_cut].index)
    quiet_days = set(daily_trades[daily_trades <= quiet_cut].index)
    scoped = rts_df.copy()
    scoped["sell_date"] = pd.to_datetime(scoped["sell_dt"]).dt.date
    busy = scoped[scoped["sell_date"].isin(busy_days)]
    quiet = scoped[scoped["sell_date"].isin(quiet_days)]
    if busy.empty or quiet.empty:
        return _bias(
            "overtrading",
            "low",
            0.0,
            "roundtrips not spread across busy/quiet days",
            {"busy_day_trade_threshold": round(float(busy_cut), 1), "quiet_day_trade_threshold": round(float(quiet_cut), 1)},
            _roundtrip_sources(scoped),
        )

    busy_avg = float(busy["pnl"].mean())
    quiet_avg = float(quiet["pnl"].mean())
    gap = quiet_avg - busy_avg
    base = abs(quiet_avg) if quiet_avg else 1.0
    score = gap / base if busy_avg < quiet_avg else 0.0
    severity = _severity(score, (scoring.TRADE_JOURNAL_OVERTRADING_MEDIUM, scoring.TRADE_JOURNAL_OVERTRADING_HIGH))
    return _bias(
        "overtrading",
        severity,
        max(score, 0.0),
        f"Busy days avg PnL {busy_avg:+.2f}; quiet days avg PnL {quiet_avg:+.2f}.",
        {
            "busy_day_avg_pnl": round(busy_avg, 2),
            "quiet_day_avg_pnl": round(quiet_avg, 2),
            "busy_day_trade_threshold": round(float(busy_cut), 1),
            "quiet_day_trade_threshold": round(float(quiet_cut), 1),
            "busy_roundtrips": int(len(busy)),
            "quiet_roundtrips": int(len(quiet)),
        },
        _roundtrip_sources(pd.concat([busy, quiet])),
    )


def _chasing_momentum(df: pd.DataFrame) -> dict[str, Any]:
    buys = df[df["side"] == "buy"].sort_values(["symbol", "datetime"]).copy()
    if buys.empty:
        return _bias("chasing_momentum", "low", 0.0, "no buys", {}, [])
    buys["prev3_price"] = buys.groupby("symbol")["price"].shift(scoring.TRADE_JOURNAL_CHASING_LOOKBACK_TRADES)
    matured = buys.dropna(subset=["prev3_price"])
    if matured.empty:
        return _bias(
            "chasing_momentum",
            "low",
            0.0,
            "not enough repeat buys per symbol to evaluate chasing",
            {"buy_count": int(len(buys)), "buys_evaluated": 0},
            [int(v) for v in buys["source_row_number"].dropna().tolist()],
        )
    chased = matured[matured["price"] > matured["prev3_price"] * scoring.TRADE_JOURNAL_CHASING_RUNUP_MULTIPLIER]
    ratio = len(chased) / len(matured)
    severity = _severity(ratio, (scoring.TRADE_JOURNAL_CHASING_MEDIUM, scoring.TRADE_JOURNAL_CHASING_HIGH))
    return _bias(
        "chasing_momentum",
        severity,
        ratio,
        f"{len(chased)}/{len(matured)} buys ({ratio:.0%}) came after a >{(scoring.TRADE_JOURNAL_CHASING_RUNUP_MULTIPLIER - 1):.0%} same-symbol run-up.",
        {"chase_ratio": round(ratio, 3), "buys_evaluated": int(len(matured)), "chasing_buys": int(len(chased))},
        [int(v) for v in chased["source_row_number"].dropna().tolist()],
    )


def _anchoring(df: pd.DataFrame) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    sources: list[int] = []
    for symbol, sub in df.groupby("symbol"):
        if len(sub) < scoring.TRADE_JOURNAL_ANCHORING_MIN_TRADES:
            continue
        mean = float(sub["price"].mean())
        std = float(sub["price"].std())
        if not mean:
            continue
        cv = std / mean
        item = {"symbol": symbol, "trades": int(len(sub)), "mean_price": round(mean, 2), "cv": round(cv, 4)}
        rows.append(item)
        if cv < scoring.TRADE_JOURNAL_ANCHORING_CV_MAX:
            sources.extend(int(v) for v in sub["source_row_number"].dropna().tolist())
    if not rows:
        return _bias(
            "anchoring",
            "low",
            0.0,
            f"no symbol has at least {scoring.TRADE_JOURNAL_ANCHORING_MIN_TRADES} trades to evaluate anchoring",
            {},
            [],
        )
    anchored = [row for row in rows if row["cv"] < scoring.TRADE_JOURNAL_ANCHORING_CV_MAX]
    ratio = len(anchored) / len(rows)
    severity = _severity(ratio, (scoring.TRADE_JOURNAL_ANCHORING_MEDIUM, scoring.TRADE_JOURNAL_ANCHORING_HIGH))
    return _bias(
        "anchoring",
        severity,
        ratio,
        f"{len(anchored)}/{len(rows)} frequently traded symbols stayed in a narrow price band (CV<{scoring.TRADE_JOURNAL_ANCHORING_CV_MAX:.0%}).",
        {"anchored_symbol_ratio": round(ratio, 3), "symbols_evaluated": len(rows), "anchored_symbols": anchored[:5]},
        sources,
    )


def _apply_filter(df: pd.DataFrame, expr: str) -> pd.DataFrame:
    expr = expr.strip()
    if not expr:
        return df
    if " to " in expr:
        try:
            lo_raw, hi_raw = (part.strip() for part in expr.split(" to ", 1))
            lo = pd.to_datetime(lo_raw)
            hi = pd.to_datetime(hi_raw) + pd.Timedelta(days=1)
            return df[(df["datetime"] >= lo) & (df["datetime"] < hi)]
        except Exception:  # noqa: BLE001
            return df
    if "=" in expr:
        key, value = (part.strip() for part in expr.split("=", 1))
        if key in df.columns:
            return df[df[key].astype(str).str.upper() == value.upper()]
    return df


def _valid_rows(df: pd.DataFrame) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    if df.empty:
        return df, []
    valid_mask = (
        df["datetime"].notna()
        & df["symbol"].astype(str).str.strip().ne("")
        & df["side"].isin(["buy", "sell"])
        & (pd.to_numeric(df["quantity"], errors="coerce") > 0)
        & (pd.to_numeric(df["price"], errors="coerce") > 0)
    )
    invalid = []
    for row in df[~valid_mask].itertuples(index=False):
        invalid.append({"row_number": int(row.source_row_number), "reason": "invalid datetime/symbol/side/quantity/price"})
    return df[valid_mask].copy(), invalid


def _analysis_payload(payload: dict[str, Any]) -> dict[str, Any]:
    user_id = int(payload.get("user_id") or payload.get("created_by_user_id") or 0)
    if user_id <= 0:
        raise ValueError("user_id is required")
    account_id = int(payload["account_id"]) if payload.get("account_id") is not None else None
    if account_id is not None:
        assert_account_owned(user_id, account_id)
    file_path = str(payload.get("file_path") or "").strip()
    if not file_path:
        raise ValueError("file_path is required")
    path = _sandboxed_upload_path(user_id=user_id, file_path=file_path)
    if path.suffix.lower() not in {".csv", ".xlsx", ".xls"}:
        raise ValueError("unsupported file extension: expected .csv/.xlsx/.xls")
    if not path.exists():
        raise FileNotFoundError(f"trade journal file not found: {file_path}")
    ensure_upload_path_size(path)
    persist_reviews = bool(payload.get("persist_reviews", True))
    if persist_reviews and account_id is None:
        raise ValueError("account_id is required when persist_reviews is true")
    analysis_type = str(payload.get("analysis_type") or "full").strip().lower()
    if analysis_type not in {"full", "profile", "behavior"}:
        raise ValueError("unsupported analysis_type: expected full/profile/behavior")
    return {
        "user_id": user_id,
        "family_id": int(payload.get("family_id") or user_id),
        "account_id": account_id,
        "file_path": str(path),
        "source_type": str(payload.get("source_type") or "TRADE_JOURNAL").strip().upper(),
        "analysis_type": analysis_type,
        "filter_expr": str(payload.get("filter_expr") or ""),
        "persist_reviews": persist_reviews,
    }


def _sandboxed_upload_path(*, user_id: int, file_path: str) -> Path:
    root = (TRADE_JOURNAL_UPLOAD_ROOT / str(user_id)).resolve()
    candidate = resolve_project_path(file_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError("file_path must point to the authenticated user's trade journal upload directory") from exc
    return candidate


def _persist_import_batch(
    *,
    session: Any,
    request: dict[str, Any],
    format_detected: str,
    all_df: pd.DataFrame,
    invalid_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    success_count = max(0, int(len(all_df) - len(invalid_rows)))
    batch = session.execute(
        text(
            """
            INSERT INTO import_batches (
                family_id, user_id, account_id, source_type, file_path,
                status, total_count, success_count, failed_count
            )
            VALUES (
                :family_id, :user_id, :account_id, :source_type, :file_path,
                'SUCCEEDED', :total_count, :success_count, :failed_count
            )
            RETURNING *
            """
        ),
        {
            "family_id": request["family_id"],
            "user_id": request["user_id"],
            "account_id": request["account_id"],
            "source_type": f"{request['source_type']}:{format_detected}",
            "file_path": project_relative_path(request["file_path"]),
            "total_count": int(len(all_df)),
            "success_count": success_count,
            "failed_count": int(len(invalid_rows)),
        },
    ).mappings().one_or_none()
    if batch is None:
        raise RuntimeError("failed to create import batch")
    invalid_by_row = {int(row["row_number"]): row["reason"] for row in invalid_rows}
    for row in all_df.itertuples(index=False):
        parsed = _row_payload(row)
        row_number = int(row.source_row_number)
        error = invalid_by_row.get(row_number)
        session.execute(
            text(
                """
                INSERT INTO raw_import_records (
                    batch_id, row_number, raw_payload, parsed_payload, status, error_message
                )
                VALUES (
                    :batch_id, :row_number, :raw_payload, :parsed_payload, :status, :error_message
                )
                """
            ),
            {
                "batch_id": int(batch["id"]),
                "row_number": row_number,
                "raw_payload": _json({"source_row_number": row_number, "record": parsed}),
                "parsed_payload": _json(parsed),
                "status": "FAILED" if error else "SUCCEEDED",
                "error_message": error,
            },
        )
    return dict(batch)


def _persist_trade_reviews(
    *,
    session: Any,
    request: dict[str, Any],
    analysis_id: str,
    biases: list[dict[str, Any]],
) -> list[int]:
    ids: list[int] = []
    for bias in biases:
        row = session.execute(
            # DM-4 P1-①: 复盘 canonical 表统一为 account_trade_reviews(现代 account_* 族,
            # 前端 /reviews 经 account_workspace 读取)。journal 产出的是家庭级行为偏差复盘,
            # 无按笔链接,故 trade_id=0、ts_code 占位;读取侧 LEFT JOIN account_trades 兼容显示。
            text(
                """
                INSERT INTO account_trade_reviews (
                    user_id, account_id, trade_id, ts_code, review_date,
                    mistake_tags, lesson, next_action, score, llm_summary
                )
                VALUES (
                    :user_id, :account_id, 0, 'TRADE_JOURNAL', :review_date,
                    :mistake_tags, :lesson, :next_action, :score, :llm_summary
                )
                RETURNING id
                """
            ),
            {
                "account_id": request["account_id"],
                "user_id": request["user_id"],
                "review_date": date.today(),
                "mistake_tags": str(bias["type"]),
                "lesson": _json({"analysis_id": analysis_id, "evidence": bias["evidence"], "metrics": bias["metrics"], "sources": bias["sources"]}),
                "next_action": _next_action(bias),
                "score": _score_to_int(bias),
                "llm_summary": f"rule:{bias['type']} severity:{bias['severity']}",
            },
        ).mappings().one_or_none()
        if row is None:
            raise RuntimeError("failed to create trade review")
        ids.append(int(row["id"]))
    return ids


def _next_action(bias: dict[str, Any]) -> str:
    if bias["severity"] == "high":
        return "Add a pre-trade checklist and size limit for this behavior before the next trade."
    if bias["severity"] == "medium":
        return "Review the cited rows and add a soft guardrail for this behavior."
    return "Monitor this behavior; no strong rule breach detected."


def _score_to_int(bias: dict[str, Any]) -> int:
    base = {
        "low": scoring.TRADE_JOURNAL_REVIEW_SCORE_LOW,
        "medium": scoring.TRADE_JOURNAL_REVIEW_SCORE_MEDIUM,
        "high": scoring.TRADE_JOURNAL_REVIEW_SCORE_HIGH,
    }.get(str(bias.get("severity")), scoring.TRADE_JOURNAL_REVIEW_SCORE_LOW)
    return max(scoring.TRADE_JOURNAL_REVIEW_SCORE_MIN, min(scoring.TRADE_JOURNAL_REVIEW_SCORE_MAX, base))


def _analysis_id(*, request: dict[str, Any], batch_id: int, biases: list[dict[str, Any]]) -> str:
    seed = {
        "query_version": TRADE_JOURNAL_QUERY_VERSION,
        "batch_id": batch_id,
        "file_path": project_relative_path(request["file_path"]),
        "biases": [(bias["type"], bias["severity"], bias["score"]) for bias in biases],
    }
    return hashlib.sha256(_json(seed).encode("utf-8")).hexdigest()[:32]


def _roundtrip_sources(frame: pd.DataFrame) -> list[int]:
    sources: list[int] = []
    for column in ("buy_source_row", "sell_source_row"):
        if column in frame:
            sources.extend(int(v) for v in frame[column].dropna().tolist())
    return sources


def _format_range(df: pd.DataFrame) -> dict[str, str] | None:
    if df.empty:
        return None
    return {"start": str(df["datetime"].min().date()), "end": str(df["datetime"].max().date())}


def _row_payload(row: Any) -> dict[str, Any]:
    return {
        "datetime": row.datetime.isoformat() if hasattr(row.datetime, "isoformat") else str(row.datetime),
        "symbol": row.symbol,
        "name": row.name,
        "side": row.side,
        "quantity": float(row.quantity),
        "price": float(row.price),
        "amount": float(row.amount),
        "fee": float(row.fee),
        "market": row.market,
        "source_row_number": int(row.source_row_number),
    }


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)
