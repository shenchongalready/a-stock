from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime, time as dt_time
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.config import scoring_constants as scoring
from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.domain.market_quote import DailyQuote
from src.infrastructure.postgres import session_scope
from src.repositories import market_quote_repository
from src.repositories.timescale_store import TimescaleAnalyticsStore, TimescaleHistoricalStore
from src.services.ops import config_service
from src.services.shared.confidence_engine import clamp
from src.services.data_sync.data_sync_unit_service import (
    mark_unit_failed,
    mark_unit_ok,
    mark_unit_skipped,
    prepare_sync_units,
    reclaim_stale_units,
    unit_status_counts,
)
from src.services.data_sync.unit_runner import run_unit_claim_loop
from src.services.event_query_service import (
    load_candidate_event_impacts,
    update_event_market_validation,
)
from src.utils.coercion import parse_json as _parse_json

logger = logging.getLogger(__name__)


HORIZONS = (1, 3, 5)
REACTION_HORIZONS = (0, *HORIZONS)
MARKET_OPEN_TIME = (9, 30)
MARKET_CLOSE_TIME = (15, 0)
_MIDNIGHT = dt_time(0, 0)
_A_SHARE_TS_CODE_RE = re.compile(r"^\d{6}\.(SZ|SH|BJ)$")
_TIMESCALE_STORE = TimescaleHistoricalStore()
_TIMESCALE_ANALYTICS = TimescaleAnalyticsStore()
_CN_TZ = ZoneInfo("Asia/Shanghai")


def pending_market_validation() -> dict[str, Any]:
    return {
        "status": "pending",
        "reason": "T+0/T+1/T+3/T+5 market validation will be calculated after enough daily_quotes are available.",
    }


def validate_event_impacts(
    *,
    limit: int = 500,
    force: bool = False,
    days: int | None = None,
    workers: int | None = None,
    task_run_id: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Validate event impacts with local daily_quotes and write the result back.

    Validation is intentionally local-only: it does not fetch quotes. If the
    required T+N quote is not cached yet, the row stays pending/partial.
    """
    if checkpoint is not None:
        checkpoint("event_validation.before_load")
    rows = _load_candidate_impacts(limit=limit, force=force, days=days)
    group_key = _event_validation_group_key(limit=limit, force=force, days=days, task_run_id=task_run_id)
    units = _event_validation_units(group_key=group_key, rows=rows)
    if checkpoint is not None:
        checkpoint("event_validation.before_prepare_claims")
    prepared = prepare_sync_units(group_key=group_key, units=units, task_run_id=task_run_id)
    if checkpoint is not None:
        checkpoint("event_validation.before_reclaim")
    reclaimed = reclaim_stale_units(group_key=group_key, stale_minutes=60)
    initial_counts = unit_status_counts(group_key)
    details: list[dict[str, Any]] = []
    total = sum(initial_counts.values()) or len(units)
    if progress_callback is not None:
        done = initial_counts.get("OK", 0) + initial_counts.get("SKIPPED", 0)
        progress_callback(done, total, "event validation units prepared")
    if not units:
        return {
            "checked": 0,
            "updated": 0,
            "pending": 0,
            "skipped": 0,
            "event_returns_synced": 0,
            "details": [],
            "group_key": group_key,
            "planned_units": 0,
            "prepared": prepared,
            "reclaimed_stale_units": reclaimed,
            "unit_status_counts": initial_counts,
        }

    worker_count = 1 if workers is None else max(1, min(config_service.get_system_tushare_parallel_workers(workers), 8))

    def run_one(unit: dict[str, Any]) -> dict[str, Any]:
        if checkpoint is not None:
            checkpoint("event_validation.unit.before")
        unit_id = int(unit["id"])
        metadata = _metadata_dict(unit.get("metadata"))
        row = metadata.get("impact") if isinstance(metadata.get("impact"), dict) else {}
        impact_id = row.get("id") or unit.get("entity_id")
        try:
            if not row:
                raise ValueError("event validation unit missing impact metadata")
            validation = validate_one_impact(row)
            entry = {
                "id": impact_id,
                "ts_code": row.get("ts_code"),
                "status": validation["status"],
                "verdict": validation.get("verdict"),
                "event_returns_synced": 0,
            }
            if validation["status"] == "skipped":
                new_confidence = _adjust_confidence(row.get("final_confidence"), validation)
                if checkpoint is not None:
                    checkpoint("event_validation.before_impact_write")
                _write_market_validation(int(row["id"]), validation, new_confidence)
                entry["confidence"] = new_confidence
                if checkpoint is not None:
                    checkpoint("event_validation.before_unit_mark")
                mark_unit_skipped(unit_id, reason=str(validation.get("reason") or "skipped"), metadata={"result": entry})
                return entry
            new_confidence = _adjust_confidence(row.get("final_confidence"), validation)
            if checkpoint is not None:
                checkpoint("event_validation.before_impact_write")
            _write_market_validation(int(row["id"]), validation, new_confidence)
            if checkpoint is not None:
                checkpoint("event_validation.before_returns_write")
            synced = _persist_event_returns(row, validation)
            entry["confidence"] = new_confidence
            entry["event_returns_synced"] = synced
            if checkpoint is not None:
                checkpoint("event_validation.before_unit_mark")
            mark_unit_ok(unit_id, rows_fetched=1, rows_written=1 + synced, metadata={"result": entry})
        except TaskExecutionHalt:
            raise
        except Exception as exc:  # noqa: BLE001
            entry = {"id": impact_id, "ok": False, "error": str(exc)[:300]}
            mark_unit_failed(
                unit_id,
                error_code=type(exc).__name__,
                error_summary=str(exc)[:1000],
                metadata={"result": entry},
            )
        return entry

    # Thin shell over run_unit_claim_loop's batch-drain cadence (CONSOLIDATE-001 P3d-2):
    # claim a batch (limit=worker_count) → drain via one run_parallel_pool call (or inline
    # serial at worker_count<=1) → re-claim. reclaim + the prepared emit + empty-plan return
    # stay in the shell above; the self-marking run_one (incl. mark_unit_skipped) and summary
    # stay here. 性能铁律: claim limit (=worker_count), batch submit-all/drain, per-round
    # progress, top-of-round cancel are transcribed verbatim.
    def _emit_running(stage: str) -> None:
        counts = unit_status_counts(group_key)
        processed = counts.get("OK", 0) + counts.get("FAILED", 0) + counts.get("SKIPPED", 0)
        progress_callback(processed, sum(counts.values()), stage)

    outcome = run_unit_claim_loop(
        group_key=group_key,
        run_one=run_one,
        worker_count=worker_count,
        reclaim="none",
        marking="per_unit",
        rounds="batch_drain",
        batch_claim_limit=worker_count,
        cancel_check=cancel_check,
        progress_emit=_emit_running if progress_callback is not None else None,
        progress_running="event validation units running",
        task_run_id=task_run_id,
        thread_name_prefix="event-validation-units",
        checkpoint=checkpoint,
    )
    details.extend(outcome.results)
    cancelled = outcome.cancelled
    final_counts = outcome.counts
    processed = final_counts.get("OK", 0) + final_counts.get("FAILED", 0) + final_counts.get("SKIPPED", 0)
    pending = sum(1 for item in details if item.get("status") in {"pending", "insufficient_data"})
    event_returns_synced = sum(int(item.get("event_returns_synced") or 0) for item in details)
    return {
        "checked": processed if cancelled else total,
        "updated": final_counts.get("OK", 0),
        "pending": pending,
        "skipped": final_counts.get("SKIPPED", 0),
        "event_returns_synced": event_returns_synced,
        "details": details[:50],
        "cancelled": cancelled or bool(final_counts.get("PENDING", 0) or final_counts.get("RUNNING", 0)),
        "group_key": group_key,
        "planned_units": len(units),
        "prepared": prepared,
        "reclaimed_stale_units": reclaimed,
        "unit_status_counts": final_counts,
        "parallel_workers": worker_count,
    }


def _event_validation_group_key(*, limit: int, force: bool, days: int | None, task_run_id: int | None) -> str:
    run_scope = str(task_run_id) if task_run_id is not None else datetime.now().isoformat(timespec="microseconds")
    digest = hashlib.sha1(f"{int(limit)}|{bool(force)}|{days or 'all'}|{run_scope}|v1".encode("utf-8")).hexdigest()[:16]
    return f"event-validation:{days or 'all'}:{int(limit)}:{digest}"


def _event_validation_units(*, group_key: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for row in rows:
        impact_id = row.get("id")
        if impact_id is None:
            continue
        event_date = _to_date(row.get("event_time") or row.get("created_at"))
        entity_id = str(impact_id)
        units.append(
            {
                "dataset": "event_market_validation",
                "provider": "local_timescale",
                "entity_type": "event_impact",
                "entity_id": entity_id,
                "window_start": event_date,
                "window_end": event_date,
                "max_attempts": 3,
                "idempotency_key": f"{group_key}:impact:{entity_id}",
                "metadata": {
                    "impact_id": impact_id,
                    "event_id": row.get("event_id"),
                    "ts_code": row.get("ts_code"),
                    "event_time": row.get("event_time"),
                    "impact": row,
                },
            }
        )
    return units


def _metadata_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    parsed = _parse_json(value, {})
    return parsed if isinstance(parsed, dict) else {}


def validate_one_impact(row: dict[str, Any]) -> dict[str, Any]:
    ts_code = str(row.get("ts_code") or "").upper()
    event_time_value = row.get("event_time") or row.get("created_at")
    event_dt = _to_datetime(event_time_value)
    event_has_time = _has_explicit_time(event_time_value)
    event_date = event_dt.date() if event_dt else _to_date(event_time_value)
    if not ts_code or not event_date:
        return {"status": "skipped", "reason": "missing ts_code or event_date"}
    if not _is_supported_a_share_ts_code(ts_code):
        return {
            "status": "skipped",
            "reason": "unsupported ts_code format for A-share market validation",
            "event_date": event_date.isoformat(),
            "ts_code": ts_code,
        }

    calendar = _resolve_event_trading_window(
        ts_code=ts_code,
        event_time=event_dt,
        event_date=event_date,
        event_has_time=event_has_time,
    )
    base = calendar.get("base_quote")
    effective = calendar.get("effective_quote")
    if not base or base.get("close") in (None, 0) or not effective:
        coverage = _quote_coverage(ts_code)
        if not _stock_metadata_exists(ts_code) and int(coverage.get("quote_rows") or 0) <= 0:
            return {
                "status": "skipped",
                "reason": "ts_code not found in stock_metadata or daily quote history",
                "event_date": event_date.isoformat(),
                "ts_code": ts_code,
            }
        if int(coverage.get("quote_rows") or 0) <= 0:
            return {
                "status": "insufficient_data",
                "reason": "no daily quote history for ts_code",
                "event_date": event_date.isoformat(),
                "ts_code": ts_code,
            }
        min_quote = _to_date(coverage.get("min_quote"))
        max_quote = _to_date(coverage.get("max_quote"))
        if max_quote and event_date >= max_quote:
            return {
                "status": "pending",
                "reason": "future daily quotes not cached yet",
                "event_date": event_date.isoformat(),
                "ts_code": ts_code,
                "max_cached_trade_date": max_quote.isoformat(),
                **_calendar_public_fields(calendar),
            }
        if min_quote and event_date < min_quote:
            return {
                "status": "insufficient_data",
                "reason": "event date is before cached daily quote history",
                "event_date": event_date.isoformat(),
                "ts_code": ts_code,
                "min_cached_trade_date": min_quote.isoformat(),
                **_calendar_public_fields(calendar),
            }
        return {
            "status": "insufficient_data",
            "reason": "missing base daily quote",
            "event_date": event_date.isoformat(),
            "ts_code": ts_code,
            **_calendar_public_fields(calendar),
        }

    reaction_quotes = _quotes_on_or_after(ts_code, effective["trade_date"], max(REACTION_HORIZONS) + 1)
    before_avg_vol = _avg_volume_before(ts_code, base["trade_date"], days=20)
    quote_source = _quote_source([base, effective, *reaction_quotes])
    adj_by_date = _adj_factors_by_date(ts_code, base.get("trade_date"), [q.get("trade_date") for q in reaction_quotes])
    horizons: dict[str, Any] = {}
    for horizon in REACTION_HORIZONS:
        key = f"T+{horizon}"
        if len(reaction_quotes) <= horizon:
            horizons[key] = {"available": False}
            continue
        q = reaction_quotes[horizon]
        pct, return_basis = _adjusted_pct_change(base, q, adj_by_date)
        vol_change = _pct_change(before_avg_vol, q.get("vol")) if before_avg_vol else None
        horizons[key] = {
            "available": True,
            "trade_date": _date_str(q.get("trade_date")),
            "close": _float(q.get("close")),
            "return_pct": pct,
            "return_basis": return_basis,
            "volume_change_pct": vol_change,
        }

    available_returns = [
        item["return_pct"]
        for item in horizons.values()
        if item.get("available") and item.get("return_pct") is not None
    ]
    if not available_returns:
        return {
            "status": "pending",
            "reason": "future daily quotes not cached yet",
            "event_date": event_date.isoformat(),
            "base_trade_date": _date_str(base.get("trade_date")),
            "base_close": _float(base.get("close")),
            "effective_trade_date": _date_str(effective.get("trade_date")),
            "quote_source": quote_source,
            "horizons": horizons,
            **_calendar_public_fields(calendar),
        }

    verdict, score, reason = _validation_verdict(row.get("impact_direction"), available_returns)
    status = "validated" if all(horizons[f"T+{h}"].get("available") for h in HORIZONS) else "partial"
    return {
        "status": status,
        "verdict": verdict,
        "score": score,
        "reason": reason,
        "event_date": event_date.isoformat(),
        "base_trade_date": _date_str(base.get("trade_date")),
        "base_close": _float(base.get("close")),
        "effective_trade_date": _date_str(effective.get("trade_date")),
        "quote_source": quote_source,
        "horizons": horizons,
        "validated_at": datetime.now().isoformat(timespec="seconds"),
        **_calendar_public_fields(calendar),
    }


def _load_candidate_impacts(*, limit: int, force: bool, days: int | None = None) -> list[dict[str, Any]]:
    return load_candidate_event_impacts(limit=limit, force=force, days=days)


def _write_market_validation(impact_id: int, validation: dict[str, Any], final_confidence: float) -> None:
    update_event_market_validation(impact_id, validation, final_confidence)


def _persist_event_returns(row: dict[str, Any], validation: dict[str, Any]) -> int:
    event_id = row.get("event_id")
    ts_code = str(row.get("ts_code") or "").upper()
    event_time = row.get("event_time") or row.get("created_at") or validation.get("event_date")
    if not event_id or not ts_code or not event_time:
        return 0
    horizons = validation.get("horizons") or {}
    payload: list[dict[str, Any]] = []
    for key, item in horizons.items():
        if not isinstance(item, dict):
            continue
        try:
            horizon_days = int(str(key).replace("T+", ""))
        except ValueError:
            continue
        payload.append(
            {
                "event_id": event_id,
                "ts_code": ts_code,
                "event_time": event_time,
                "horizon_days": horizon_days,
                "return_pct": item.get("return_pct") if item.get("available") else None,
                "volume_change_pct": item.get("volume_change_pct") if item.get("available") else None,
                "verdict": validation.get("verdict"),
                "metadata": {
                    "impact_id": row.get("id"),
                    "status": validation.get("status"),
                    "score": validation.get("score"),
                    "reason": validation.get("reason"),
                    "event_time": str(event_time),
                    "event_date": validation.get("event_date"),
                    "event_session": validation.get("event_session"),
                    "effective_trade_date": validation.get("effective_trade_date"),
                    "reaction_window_policy": validation.get("reaction_window_policy"),
                    "daily_granularity_limit": validation.get("daily_granularity_limit"),
                    "base_trade_date": validation.get("base_trade_date"),
                    "base_close": validation.get("base_close"),
                    "quote_source": validation.get("quote_source"),
                    "trade_date": item.get("trade_date"),
                    "close": item.get("close"),
                    "return_basis": item.get("return_basis"),
                    "available": item.get("available"),
                    "validated_at": validation.get("validated_at"),
                },
            }
        )
    if not payload:
        return 0
    # 修复车B SF-2:持久化失败不再吞成 0(与「本就无 payload」不可分·unit 照 mark_ok 无对账信号)——
    # 上抛给唯一调用点 run-one 既有 except → mark_unit_failed(error_code/summary 留痕)
    return _TIMESCALE_ANALYTICS.upsert_event_returns(
        payload,
        ingest_batch_id=f"event_returns:{event_id}:{ts_code}:{datetime.now().isoformat(timespec='seconds')}",
    )


def _resolve_event_trading_window(
    *,
    ts_code: str,
    event_time: datetime | None,
    event_date: date,
    event_has_time: bool,
) -> dict[str, Any]:
    event_day_quote = _quote_on_or_after(ts_code, event_date)
    is_event_trade_day = bool(event_day_quote and _to_date(event_day_quote.get("trade_date")) == event_date)
    previous_quote = _quote_before(ts_code, event_date)
    same_or_previous_quote = _base_quote(ts_code, event_date)
    session = _event_session(event_time=event_time, event_has_time=event_has_time, is_event_trade_day=is_event_trade_day)
    daily_granularity_limit = False

    if not is_event_trade_day:
        base = previous_quote or same_or_previous_quote
        effective = event_day_quote
        policy = "non_trading_to_next_trade_date"
    elif session == "pre_open":
        base = previous_quote
        effective = event_day_quote
        policy = "pre_open_to_same_trade_date"
    elif session == "intraday":
        base = previous_quote
        effective = event_day_quote
        policy = "intraday_daily_bar_approximation"
        daily_granularity_limit = True
    elif session == "after_close":
        base = same_or_previous_quote
        next_rows = _future_quotes(ts_code, event_date, 1)
        effective = next_rows[0] if next_rows else None
        policy = "after_close_to_next_trade_date"
    else:
        base = previous_quote
        effective = event_day_quote
        policy = "date_only_to_same_trade_date" if is_event_trade_day else "date_only_to_next_trade_date"

    return {
        "event_time": event_time.isoformat(timespec="seconds") if event_time else None,
        "event_date": event_date.isoformat(),
        "event_session": session,
        "is_event_trade_day": is_event_trade_day,
        "base_quote": base,
        "effective_quote": effective,
        "base_trade_date": _date_str(base.get("trade_date")) if base else None,
        "effective_trade_date": _date_str(effective.get("trade_date")) if effective else None,
        "reaction_window_policy": policy,
        "daily_granularity_limit": daily_granularity_limit,
    }


def _event_session(*, event_time: datetime | None, event_has_time: bool, is_event_trade_day: bool) -> str:
    if not is_event_trade_day:
        return "non_trading"
    if not event_time or not event_has_time:
        return "date_only"
    # ES-1(公式科学性维修复车E·2026-07-11):midnight(00:00:00 整)=日级时间戳占位
    # (存量占比 71.88%·龙虎榜等日级源 date 直转 timestamp),真实时刻不可知——按「披露日
    # 盘后可得(17:00 口径)」保守归 after_close:base=触发日收盘、反应窗自次一交易日起。
    # 修前落 pre_open 导致反应窗含触发日 T+0(信号可得前收益入窗=前视·T+3/T+5 虚高探针坐实)。
    if event_time.time() == _MIDNIGHT:
        return "after_close"
    hour_minute = (event_time.hour, event_time.minute)
    if hour_minute < MARKET_OPEN_TIME:
        return "pre_open"
    if hour_minute >= MARKET_CLOSE_TIME:
        return "after_close"
    return "intraday"


def _calendar_public_fields(calendar: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_time": calendar.get("event_time"),
        "event_session": calendar.get("event_session"),
        "is_event_trade_day": calendar.get("is_event_trade_day"),
        "base_trade_date": calendar.get("base_trade_date"),
        "effective_trade_date": calendar.get("effective_trade_date"),
        "reaction_window_policy": calendar.get("reaction_window_policy"),
        "daily_granularity_limit": calendar.get("daily_granularity_limit"),
    }


def _quote_view(quote: DailyQuote) -> dict[str, Any]:
    """Project a typed quote to the legacy validator row shape.

    DM-2: readers now go through ``market_quote_repository`` (typed entities);
    the validator keeps emitting exactly the historical ``{trade_date, close,
    vol, quote_source}`` dict it always did, so downstream validation is byte
    equivalent.
    """
    return {
        "trade_date": quote.trade_date,
        "close": quote.close,
        "vol": quote.vol,
        "quote_source": "postgres_timescale",
    }


def _base_quote(ts_code: str, event_date: date) -> dict[str, Any] | None:
    try:
        quote = market_quote_repository.base_quote(ts_code, event_date)
        if quote:
            return _quote_view(quote)
    except Exception:
        pass
    return None


def _quote_before(ts_code: str, trade_date: date) -> dict[str, Any] | None:
    try:
        quote = market_quote_repository.quote_before(ts_code, trade_date)
        if quote:
            return _quote_view(quote)
    except Exception:
        pass
    return None


def _quote_on_or_after(ts_code: str, trade_date: date) -> dict[str, Any] | None:
    try:
        quote = market_quote_repository.quote_on_or_after(ts_code, trade_date)
        if quote:
            return _quote_view(quote)
    except Exception:
        pass
    return None


def _quotes_on_or_after(ts_code: str, trade_date: Any, limit: int) -> list[dict[str, Any]]:
    start_date = _to_date(trade_date)
    if start_date is not None:
        try:
            quotes = market_quote_repository.quotes_on_or_after(ts_code, start_date, limit)
            if quotes:
                return [_quote_view(quote) for quote in quotes]
        except Exception:
            pass
    return []


def _is_supported_a_share_ts_code(ts_code: str) -> bool:
    return bool(_A_SHARE_TS_CODE_RE.match(ts_code.upper()))


def _stock_metadata_exists(ts_code: str) -> bool:
    with session_scope() as session:
        return bool(
            session.execute(
                text("SELECT 1 FROM stock_metadata WHERE ts_code = :ts_code LIMIT 1"),
                {"ts_code": ts_code.upper()},
            ).scalar_one_or_none()
        )


def _quote_coverage(ts_code: str) -> dict[str, Any]:
    with session_scope() as session:
        row = session.execute(
            text(
                """
                SELECT MIN(trade_date) AS min_quote,
                       MAX(trade_date) AS max_quote,
                       COUNT(*) AS quote_rows
                FROM ts_daily_quotes
                WHERE ts_code = :ts_code
                """
            ),
            {"ts_code": ts_code.upper()},
        ).mappings().one()
    return dict(row)


def _future_quotes(ts_code: str, base_trade_date: Any, limit: int) -> list[dict[str, Any]]:
    base_date = _to_date(base_trade_date)
    if base_date is not None:
        try:
            quotes = market_quote_repository.future_quotes(ts_code, base_date, limit)
            if quotes:
                return [_quote_view(quote) for quote in quotes]
        except Exception:
            pass
    return []


def _avg_volume_before(ts_code: str, base_trade_date: Any, *, days: int) -> float | None:
    base_date = _to_date(base_trade_date)
    if base_date is not None:
        try:
            vols = _TIMESCALE_STORE.volumes_before(ts_code=ts_code, base_trade_date=base_date, limit=days)
            if vols:
                return sum(vols) / len(vols)
        except Exception:
            pass
    return None


def _quote_source(rows: list[dict[str, Any]]) -> str:
    sources = {str(row.get("quote_source") or "") for row in rows if row}
    if "postgres_timescale" in sources:
        return "postgres_timescale"
    return "unknown"


def _validation_verdict(direction: object, returns: list[float]) -> tuple[str, float, str]:
    final_return = returns[-1]
    max_abs = max(abs(v) for v in returns)
    direction_text = str(direction or "").lower()
    scores = scoring.EVENT_VALIDATION_VERDICT_SCORES
    # GROUNDED: ±1% and 3% are event-study T+N return reaction cutoffs.
    # CONFIG-GOVERNANCE-002 externalizes only confidence scoring, not this
    # validation口径.
    if direction_text == "positive":
        if final_return >= 1.0:
            return "confirmed", scores["confirmed"], "positive impact confirmed by post-event return"
        if final_return <= -1.0:
            return "contradicted", scores["contradicted"], "positive impact contradicted by post-event return"
        return "neutral", scores["neutral"], "post-event return is too small to confirm"
    if direction_text == "negative":
        if final_return <= -1.0:
            return "confirmed", scores["confirmed"], "negative impact confirmed by post-event return"
        if final_return >= 1.0:
            return "contradicted", scores["contradicted"], "negative impact contradicted by post-event return"
        return "neutral", scores["neutral"], "post-event return is too small to confirm"
    if max_abs >= 3.0:
        return "price_reacted", scores["price_reacted"], "price reacted materially after event"
    if max_abs >= 1.0:
        return "weak_reaction", scores["weak_reaction"], "price had a mild post-event reaction"
    return "neutral", scores["neutral"], "no material post-event price reaction"


def _adjust_confidence(current: object, validation: dict[str, Any]) -> float:
    base = _float(current)
    if base is None:
        base = scoring.EVENT_VALIDATION_CONFIDENCE_BASE
    verdict = validation.get("verdict")
    delta = scoring.EVENT_VALIDATION_CONFIDENCE_DELTAS.get(str(verdict or ""), 0.0)
    return round(clamp(base + delta), 3)


def _pct_change(base: object, target: object) -> float | None:
    base_float = _float(base)
    target_float = _float(target)
    if base_float in (None, 0) or target_float is None:
        return None
    return round((target_float / base_float - 1.0) * 100, 3)


def _adj_factors_by_date(ts_code: str, base_trade_date: object, reaction_trade_dates: list[object]) -> dict[date, float]:
    """反应窗复权因子批读(每 impact 一次)→ {trade_date: adj_factor}。

    ES-2(公式科学性维修复车E·2026-07-11):ts_daily_quotes.close 为 raw 价,跨除权直接
    _pct_change 会把除权断层算成收益(探针 P-12:333 行符号翻转·污染 C-2 verdict)。
    """
    dates = [d for d in (_to_date(base_trade_date), *(_to_date(v) for v in reaction_trade_dates)) if d is not None]
    if not dates:
        return {}
    try:
        factors = market_quote_repository.adj_factors_between(ts_code, min(dates), max(dates))
    except Exception:
        return {}
    return {
        factor.trade_date: float(factor.adj_factor)
        for factor in factors
        if factor.trade_date is not None and factor.adj_factor is not None
    }


def _adjusted_pct_change(
    base_row: dict[str, Any],
    target_row: dict[str, Any],
    adj_by_date: dict[date, float],
) -> tuple[float | None, str]:
    """复权收益:两端 adj_factor 齐备用 close*adj 两点比;任一缺回落 raw close(等价于窗口内
    因子恒定假设·与修前口径同,不臆造因子),basis 标记随行落 metadata 供回填对账。"""
    base_close = _float(base_row.get("close"))
    target_close = _float(target_row.get("close"))
    base_adj = adj_by_date.get(_to_date(base_row.get("trade_date")))
    target_adj = adj_by_date.get(_to_date(target_row.get("trade_date")))
    if base_close not in (None, 0) and target_close is not None and base_adj not in (None, 0) and target_adj:
        return _pct_change(base_close * base_adj, target_close * target_adj), "adj_factor"
    return _pct_change(base_close, target_close), "raw_close"


def _to_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _to_datetime(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(_CN_TZ).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    text_value = str(value).strip()
    if not text_value:
        return None
    normalized = text_value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        parsed_date = _to_date(text_value)
        return datetime.combine(parsed_date, datetime.min.time()) if parsed_date else None
    return parsed.astimezone(_CN_TZ).replace(tzinfo=None) if parsed.tzinfo else parsed


def _has_explicit_time(value: object) -> bool:
    if isinstance(value, datetime):
        return True
    if isinstance(value, date):
        return False
    text_value = str(value or "").strip()
    if not text_value:
        return False
    return bool(re.search(r"[T\s]\d{1,2}:\d{2}", text_value))


def _date_str(value: object) -> str | None:
    parsed = _to_date(value)
    return parsed.isoformat() if parsed else None


def _float(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
