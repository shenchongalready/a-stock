from __future__ import annotations

import logging
import resource
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable

from sqlalchemy import text

from src.config import factor_anchors as anchors
from src.infrastructure.postgres import fetch_all, fetch_val, session_scope


ProgressCallback = Callable[[int, int, str], None]
CancelCheck = Callable[[], bool]

FACTOR_HISTORY_SOURCE = "factor_history_asof"
FACTOR_HISTORY_VERSION = "factor_history_asof_v1_market_daily"
FACTOR_HISTORY_DEFAULT_CHUNK_DAYS = 120
FACTOR_HISTORY_FACTORS = (
    "valuation",
    "liquidity",
    "momentum_20d",
    "momentum_60d",
    "momentum",
    "data_quality",
    "composite_score_pit4",
)
# 2026-07-27 的目标压缩 chunk 当前有 203,344 个逻辑行，其中本任务的
# 七类 factor 候选为 167,272 行。250k 留出有限余量，同时锁死单事务规模。
FACTOR_HISTORY_DECOMPRESSION_ROW_LIMIT = 250_000

logger = logging.getLogger(__name__)


class decompress_over_limit(RuntimeError):  # noqa: N801 - task error_code is this exact contract value
    """Fail closed before compressed DML would exceed the bounded row budget."""

    code = "decompress_over_limit"

    def __init__(self, *, candidate_rows: int, limit: int, compressed_chunk_count: int) -> None:
        self.candidate_rows = int(candidate_rows)
        self.limit = int(limit)
        self.compressed_chunk_count = int(compressed_chunk_count)
        self.terminal_result = {
            "error_code": self.code,
            "timescale_dml": {
                "compressed_chunk_count": self.compressed_chunk_count,
                "decompression_candidate_rows": self.candidate_rows,
                "decompression_row_limit": self.limit,
                "dml_started": False,
            },
        }
        super().__init__(
            f"{self.code}: compressed DML candidate rows exceed the bounded transaction limit"
        )


def backfill_factor_history_asof(
    *,
    start_date: date,
    end_date: date | None = None,
    ts_codes: list[str] | None = None,
    max_symbols: int = 10000,
    chunk_days: int = FACTOR_HISTORY_DEFAULT_CHUNK_DAYS,
    progress_callback: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
) -> dict[str, Any]:
    """Backfill daily as-of factor panel from historical market inputs.

    This intentionally computes only factors that can be replayed without
    future leakage from local daily data: valuation, liquidity and momentum.
    Current-report-only factors such as event loop and fundamental quality stay
    in `factor.snapshot_backfill` until disclosure-date as-of semantics are
    available.
    """
    start = _coerce_date(start_date) or date.today()
    end = _coerce_date(end_date) or date.today()
    if start > end:
        start, end = end, start
    codes = _normalize_codes(ts_codes)
    if not codes:
        codes = list_factor_history_universe(start_date=start, end_date=end, max_symbols=max_symbols)
    total_chunks = max(1, ((end - start).days // max(1, chunk_days)) + 1)
    if progress_callback:
        progress_callback(0, total_chunks, "factor history as-of prepared")

    results: list[dict[str, Any]] = []
    current = start
    completed = 0
    while current <= end:
        if cancel_check and cancel_check():
            break
        win_end = min(end, current + timedelta(days=max(1, chunk_days) - 1))
        window_result = _backfill_factor_history_window_observed(
            start_date=current,
            end_date=win_end,
            ts_codes=codes,
            ingest_batch_id=f"factor_history_asof:{current.isoformat()}:{win_end.isoformat()}:{datetime.now().isoformat(timespec='seconds')}",
        )
        results.append(
            {
                "start_date": current.isoformat(),
                "end_date": win_end.isoformat(),
                "ok": True,
                "rows_written": window_result["rows_written"],
                "timescale_dml": window_result["timescale_dml"],
            }
        )
        completed += 1
        if progress_callback:
            progress_callback(completed, total_chunks, f"factor history {current.isoformat()}~{win_end.isoformat()}")
        current = win_end + timedelta(days=1)

    cancelled = current <= end
    total_written = sum(int(item.get("rows_written") or 0) for item in results)
    return {
        "task": "factor.history_backfill",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "ts_code_count": len(codes),
        "chunk_days": max(1, int(chunk_days or 20)),
        "chunk_count": total_chunks,
        "processed_chunks": len(results),
        "total_rows_written": total_written,
        "cancelled": cancelled,
        "source": FACTOR_HISTORY_SOURCE,
        "query_version": FACTOR_HISTORY_VERSION,
        "factors": list(FACTOR_HISTORY_FACTORS),
        "sample": results[:20],
        "note": "as-of history uses only daily quotes, adj_factor and daily_basic; fundamental/event current snapshot factors remain in factor.snapshot_backfill",
    }


def list_factor_history_universe(*, start_date: date, end_date: date, max_symbols: int = 10000) -> list[str]:
    rows = fetch_all(
        """
        SELECT q.ts_code
        FROM (
            SELECT ts_code, MAX(trade_date) AS latest_trade_date
            FROM ts_daily_quotes
            WHERE trade_date BETWEEN :start_date AND :end_date
            GROUP BY ts_code
        ) q
        LEFT JOIN stock_metadata m ON m.ts_code = q.ts_code
        WHERE COALESCE(m.status, 'L') = 'L'
        ORDER BY q.latest_trade_date DESC, q.ts_code
        LIMIT :limit
        """,
        {"start_date": start_date, "end_date": end_date, "limit": max(1, min(int(max_symbols or 10000), 10000))},
    )
    return [str(row.get("ts_code")).upper() for row in rows if row.get("ts_code")]


def _backfill_factor_history_window_observed(
    *,
    start_date: date,
    end_date: date,
    ts_codes: list[str],
    ingest_batch_id: str,
) -> dict[str, Any]:
    """Write one window and bound Timescale decompression only when required.

    The chunk probe is read-only and deliberately counts all sources in matching
    compressed segments. ``source`` is not a compression segment key, so counting
    only factor-history rows would understate the tuples Timescale may decompress.
    """
    if not ts_codes:
        return {
            "rows_written": 0,
            "timescale_dml": _timescale_dml_metadata(
                compressed_chunks=[],
                started_at=time.perf_counter(),
                rss_before=_rss_snapshot(),
                rows_written=0,
                limit_applied=False,
            ),
        }

    compressed_chunks = _compressed_chunk_candidates(
        start_date=start_date,
        end_date=end_date,
        ts_codes=ts_codes,
    )
    candidate_rows = sum(int(row.get("candidate_rows") or 0) for row in compressed_chunks)
    if candidate_rows > FACTOR_HISTORY_DECOMPRESSION_ROW_LIMIT:
        logger.warning(
            "factor_history_compressed_dml_rejected compressed_chunks=%s candidate_rows=%s limit=%s",
            len(compressed_chunks),
            candidate_rows,
            FACTOR_HISTORY_DECOMPRESSION_ROW_LIMIT,
        )
        raise decompress_over_limit(
            candidate_rows=candidate_rows,
            limit=FACTOR_HISTORY_DECOMPRESSION_ROW_LIMIT,
            compressed_chunk_count=len(compressed_chunks),
        )

    started_at = time.perf_counter()
    rss_before = _rss_snapshot()
    if not compressed_chunks:
        # Preserve the established helper/transaction path when no compressed
        # chunk intersects this write window.
        written = _backfill_factor_history_window(
            start_date=start_date,
            end_date=end_date,
            ts_codes=ts_codes,
            ingest_batch_id=ingest_batch_id,
        )
        limit_applied = False
    else:
        with session_scope() as session:
            session.execute(
                text(
                    "SELECT set_config("
                    "'timescaledb.max_tuples_decompressed_per_dml_transaction', "
                    ":row_limit, true)"
                ),
                {"row_limit": str(FACTOR_HISTORY_DECOMPRESSION_ROW_LIMIT)},
            )

            def _same_transaction_write(sql: str, params: dict[str, Any]) -> Any:
                return session.execute(text(sql), params).scalar_one_or_none()

            written = _backfill_factor_history_window(
                start_date=start_date,
                end_date=end_date,
                ts_codes=ts_codes,
                ingest_batch_id=ingest_batch_id,
                write_executor=_same_transaction_write,
            )
        limit_applied = True

    metadata = _timescale_dml_metadata(
        compressed_chunks=compressed_chunks,
        started_at=started_at,
        rss_before=rss_before,
        rows_written=written,
        limit_applied=limit_applied,
    )
    logger.info(
        "factor_history_window_dml compressed_chunks=%s candidate_rows=%s row_limit=%s "
        "limit_applied=%s rows_written=%s elapsed_ms=%s rss_before_bytes=%s "
        "rss_after_bytes=%s rss_peak_bytes=%s",
        metadata["compressed_chunk_count"],
        metadata["decompression_candidate_rows"],
        metadata["decompression_row_limit"],
        metadata["limit_applied"],
        written,
        metadata["elapsed_ms"],
        metadata["rss_before_bytes"],
        metadata["rss_after_bytes"],
        metadata["rss_peak_bytes"],
    )
    return {"rows_written": written, "timescale_dml": metadata}


def _compressed_chunk_candidates(
    *,
    start_date: date,
    end_date: date,
    ts_codes: list[str],
) -> list[dict[str, Any]]:
    return fetch_all(
        """
        SELECT
            c.chunk_schema,
            c.chunk_name,
            COUNT(*)::bigint AS candidate_rows
        FROM timescaledb_information.chunks c
        JOIN ts_factor_snapshots snapshot
          ON snapshot.tableoid = format('%I.%I', c.chunk_schema, c.chunk_name)::regclass
        WHERE c.hypertable_schema = 'public'
          AND c.hypertable_name = 'ts_factor_snapshots'
          AND c.is_compressed IS TRUE
          AND c.range_start::date <= :end_date
          AND c.range_end::date > :start_date
          AND snapshot.ts_code = ANY(:ts_codes)
          AND snapshot.factor_name = ANY(:factor_names)
        GROUP BY c.chunk_schema, c.chunk_name
        ORDER BY c.chunk_schema, c.chunk_name
        """,
        {
            "start_date": start_date,
            "end_date": end_date,
            "ts_codes": ts_codes,
            "factor_names": list(FACTOR_HISTORY_FACTORS),
        },
    )


def _timescale_dml_metadata(
    *,
    compressed_chunks: list[dict[str, Any]],
    started_at: float,
    rss_before: dict[str, int | None],
    rows_written: int,
    limit_applied: bool,
) -> dict[str, Any]:
    rss_after = _rss_snapshot()
    observed = [
        value
        for value in (
            rss_before.get("rss_bytes"),
            rss_before.get("rss_peak_bytes"),
            rss_after.get("rss_bytes"),
            rss_after.get("rss_peak_bytes"),
        )
        if value is not None
    ]
    return {
        "compressed_chunk_count": len(compressed_chunks),
        "decompression_candidate_rows": sum(
            int(row.get("candidate_rows") or 0) for row in compressed_chunks
        ),
        "decompression_row_limit": (
            FACTOR_HISTORY_DECOMPRESSION_ROW_LIMIT if limit_applied else None
        ),
        "limit_applied": bool(limit_applied),
        "rows_written": int(rows_written),
        "elapsed_ms": round((time.perf_counter() - started_at) * 1000, 3),
        "rss_before_bytes": rss_before.get("rss_bytes"),
        "rss_after_bytes": rss_after.get("rss_bytes"),
        "rss_peak_bytes": max(observed) if observed else None,
    }


def _rss_snapshot() -> dict[str, int | None]:
    rss_bytes: int | None = None
    peak_bytes: int | None = None
    try:
        status = {}
        with open("/proc/self/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    status["rss_bytes"] = int(line.split()[1]) * 1024
                elif line.startswith("VmHWM:"):
                    status["rss_peak_bytes"] = int(line.split()[1]) * 1024
        rss_bytes = status.get("rss_bytes")
        peak_bytes = status.get("rss_peak_bytes")
    except (OSError, ValueError, IndexError):
        # macOS reports ru_maxrss in bytes; Linux reports KiB. This fallback is
        # only used where /proc is unavailable (local developer/test hosts).
        try:
            peak_bytes = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        except (OSError, ValueError):
            peak_bytes = None
    return {"rss_bytes": rss_bytes, "rss_peak_bytes": peak_bytes}


def _backfill_factor_history_window(
    *,
    start_date: date,
    end_date: date,
    ts_codes: list[str],
    ingest_batch_id: str,
    write_executor: Callable[[str, dict[str, Any]], Any] | None = None,
) -> int:
    if not ts_codes:
        return 0
    lookback_start = start_date - timedelta(days=90)
    rows = (write_executor or fetch_val)(
        """
        WITH raw AS (
                    SELECT
                        q.ts_code,
                        q.trade_date AS factor_date,
                        q.close::double precision AS close_price,
                        (q.close::double precision * COALESCE(NULLIF(af.adj_factor::double precision, 0), 1.0)) AS adj_close,
                        db.pe_ttm::double precision AS pe_ttm,
                        db.pb::double precision AS pb,
                        db.ps_ttm::double precision AS ps_ttm,
                        db.turnover_rate::double precision AS turnover_rate
                    FROM ts_daily_quotes q
                    LEFT JOIN ts_adj_factors af
                      ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
                    LEFT JOIN ts_daily_basic db
                      ON db.ts_code = q.ts_code AND db.trade_date = q.trade_date
                    WHERE q.trade_date BETWEEN :lookback_start AND :end_date
                      AND q.ts_code = ANY(:ts_codes)
                      AND q.close IS NOT NULL
                ),
                panel AS (
                    SELECT
                        *,
                        LAG(adj_close, 20) OVER (PARTITION BY ts_code ORDER BY factor_date) AS adj_close_20,
                        LAG(adj_close, 60) OVER (PARTITION BY ts_code ORDER BY factor_date) AS adj_close_60
                    FROM raw
                ),
                scored AS (
                    SELECT
                        ts_code,
                        factor_date,
                        pe_ttm,
                        pb,
                        ps_ttm,
                        turnover_rate,
                        -- 口径=**简单**20/60 日累计收益(%)。仅喂动量 band 序数打分(momentum_20d/60d),
                        -- 非与对数 RM 对比;序数分对简单/对数几乎不敏感 → 保留简单、不重刷 ts_factor_snapshots。
                        CASE WHEN adj_close_20 IS NOT NULL AND adj_close_20 <> 0 THEN (adj_close - adj_close_20) / adj_close_20 * 100 END AS ret_20d_pct,
                        CASE WHEN adj_close_60 IS NOT NULL AND adj_close_60 <> 0 THEN (adj_close - adj_close_60) / adj_close_60 * 100 END AS ret_60d_pct,
                        (
                            SELECT AVG(v)
                            FROM unnest(ARRAY[
                                -- valuation 锚点从 factor_anchors 注入(消手抄魔数 8/80、0.8/8、0.5/10);公式 ==
                                -- _score_lower_better = clamp((worst-x)/(worst-best)*100)、与生产 9 维 valuation 同锚同式。
                                CASE WHEN pe_ttm IS NULL THEN NULL ELSE GREATEST(0, LEAST(100, (:pe_worst - pe_ttm) / (:pe_worst - :pe_best) * 100)) END,
                                CASE WHEN pb IS NULL THEN NULL ELSE GREATEST(0, LEAST(100, (:pb_worst - pb) / (:pb_worst - :pb_best) * 100)) END,
                                CASE WHEN ps_ttm IS NULL THEN NULL ELSE GREATEST(0, LEAST(100, (:ps_worst - ps_ttm) / (:ps_worst - :ps_best) * 100)) END
                            ]) AS scores(v)
                            WHERE v IS NOT NULL
                        ) AS valuation_score,
                        -- liquidity/momentum band 也从 anchor 注入(现数值与 anchor 一致、本改值-preserving;消手抄、防将来漂移)
                        CASE
                            WHEN turnover_rate IS NULL THEN NULL
                            WHEN turnover_rate BETWEEN :liq_ideal_low AND :liq_ideal_high THEN 100
                            WHEN turnover_rate < :liq_ideal_low THEN GREATEST(0, LEAST(100, (turnover_rate - :liq_low) / (:liq_ideal_low - :liq_low) * 100))
                            ELSE GREATEST(0, LEAST(100, (:liq_high - turnover_rate) / (:liq_high - :liq_ideal_high) * 100))
                        END AS liquidity_score,
                        CASE
                            WHEN adj_close_20 IS NULL OR adj_close_20 = 0 THEN NULL
                            WHEN ((adj_close - adj_close_20) / adj_close_20 * 100) BETWEEN :mom20_ideal_low AND :mom20_ideal_high THEN 100
                            WHEN ((adj_close - adj_close_20) / adj_close_20 * 100) < :mom20_ideal_low THEN GREATEST(0, LEAST(100, (((adj_close - adj_close_20) / adj_close_20 * 100) - :mom20_low) / (:mom20_ideal_low - :mom20_low) * 100))
                            ELSE GREATEST(0, LEAST(100, (:mom20_high - ((adj_close - adj_close_20) / adj_close_20 * 100)) / (:mom20_high - :mom20_ideal_high) * 100))
                        END AS momentum_20d_score,
                        CASE
                            WHEN adj_close_60 IS NULL OR adj_close_60 = 0 THEN NULL
                            WHEN ((adj_close - adj_close_60) / adj_close_60 * 100) BETWEEN :mom60_ideal_low AND :mom60_ideal_high THEN 100
                            WHEN ((adj_close - adj_close_60) / adj_close_60 * 100) < :mom60_ideal_low THEN GREATEST(0, LEAST(100, (((adj_close - adj_close_60) / adj_close_60 * 100) - :mom60_low) / (:mom60_ideal_low - :mom60_low) * 100))
                            ELSE GREATEST(0, LEAST(100, (:mom60_high - ((adj_close - adj_close_60) / adj_close_60 * 100)) / (:mom60_high - :mom60_ideal_high) * 100))
                        END AS momentum_60d_score
                    FROM panel
                    WHERE factor_date BETWEEN :start_date AND :end_date
                ),
                composite AS (
                    -- composite 为 PIT 4 维口径(valuation/liquidity/momentum/data_quality;权重 0.30/0.15/0.35/0.20)
                    -- **by design**——B 路径只算可 PIT 重放、无未来泄漏的 4 维,与生产 9 维(含 quality/growth/leverage/
                    -- event/dividend 等当日/财报因子)不同;此处保留 4 维口径,不收敛到 9 维。
                    SELECT
                        *,
                        (
                            SELECT AVG(v)
                            FROM unnest(ARRAY[momentum_20d_score, momentum_60d_score]) AS scores(v)
                            WHERE v IS NOT NULL
                        ) AS momentum_score,
                        GREATEST(
                            0,
                            100
                            - CASE WHEN valuation_score IS NULL THEN 18 ELSE 0 END
                            - CASE WHEN liquidity_score IS NULL THEN 12 ELSE 0 END
                            - CASE WHEN momentum_20d_score IS NULL THEN 10 ELSE 0 END
                            - CASE WHEN momentum_60d_score IS NULL THEN 10 ELSE 0 END
                        )::double precision AS data_quality_score
                    FROM scored
                ),
                final_scores AS (
                    SELECT
                        *,
                        CASE
                            WHEN (
                                (CASE WHEN valuation_score IS NOT NULL THEN 0.30 ELSE 0 END) +
                                (CASE WHEN liquidity_score IS NOT NULL THEN 0.15 ELSE 0 END) +
                                (CASE WHEN momentum_score IS NOT NULL THEN 0.35 ELSE 0 END) +
                                (CASE WHEN data_quality_score IS NOT NULL THEN 0.20 ELSE 0 END)
                            ) > 0
                            THEN (
                                COALESCE(valuation_score * 0.30, 0) +
                                COALESCE(liquidity_score * 0.15, 0) +
                                COALESCE(momentum_score * 0.35, 0) +
                                COALESCE(data_quality_score * 0.20, 0)
                            ) / (
                                (CASE WHEN valuation_score IS NOT NULL THEN 0.30 ELSE 0 END) +
                                (CASE WHEN liquidity_score IS NOT NULL THEN 0.15 ELSE 0 END) +
                                (CASE WHEN momentum_score IS NOT NULL THEN 0.35 ELSE 0 END) +
                                (CASE WHEN data_quality_score IS NOT NULL THEN 0.20 ELSE 0 END)
                            )
                        END AS composite_score
                    FROM composite
                ),
                factor_rows AS (
                    SELECT ts_code, factor_date, 'valuation' AS factor_name, valuation_score AS factor_value,
                           jsonb_build_object('query_version', CAST(:query_version AS text), 'as_of', true, 'category', 'fundamental') AS metadata
                    FROM final_scores
                    UNION ALL
                    SELECT ts_code, factor_date, 'liquidity', liquidity_score,
                           jsonb_build_object('query_version', CAST(:query_version AS text), 'as_of', true, 'category', 'market')
                    FROM final_scores
                    UNION ALL
                    SELECT ts_code, factor_date, 'momentum_20d', momentum_20d_score,
                           jsonb_build_object('query_version', CAST(:query_version AS text), 'as_of', true, 'category', 'market', 'adjusted', true)
                    FROM final_scores
                    UNION ALL
                    SELECT ts_code, factor_date, 'momentum_60d', momentum_60d_score,
                           jsonb_build_object('query_version', CAST(:query_version AS text), 'as_of', true, 'category', 'market', 'adjusted', true)
                    FROM final_scores
                    UNION ALL
                    SELECT ts_code, factor_date, 'momentum', momentum_score,
                           jsonb_build_object('query_version', CAST(:query_version AS text), 'as_of', true, 'category', 'market', 'weights', jsonb_build_object('momentum_20d', 0.5, 'momentum_60d', 0.5))
                    FROM final_scores
                    UNION ALL
                    SELECT ts_code, factor_date, 'data_quality', data_quality_score,
                           jsonb_build_object('query_version', CAST(:query_version AS text), 'as_of', true, 'category', 'data')
                    FROM final_scores
                    UNION ALL
                    -- 治理①(2026-07-09)·B 路径 4 维 composite 改名 composite_score_pit4——与 A 路径(factor_service
                    -- 5 维 FACTOR_WEIGHTS)同名双义消除;存量行改名归 Codex(source='factor_history_asof')
                    -- (BUG-FACTORHIST-BINDPARAM 教训：text() 连注释也扫绑定参数,「非词字符+ASCII冒号+字母」即中招、曾致本查询必炸;SQL 注释内冒号一律用全角)
                    SELECT ts_code, factor_date, 'composite_score_pit4', composite_score,
                           jsonb_build_object('query_version', CAST(:query_version AS text), 'as_of', true, 'weights', jsonb_build_object('valuation', 0.30, 'liquidity', 0.15, 'momentum', 0.35, 'data_quality', 0.20))
                    FROM final_scores
                ),
                upserted AS (
                    INSERT INTO ts_factor_snapshots (
                        ts_code, factor_date, factor_name, factor_value,
                        source, metadata, ingest_batch_id
                    )
                    SELECT
                        ts_code,
                        factor_date,
                        factor_name,
                        factor_value,
                        CAST(:source AS text),
                        metadata,
                        CAST(:ingest_batch_id AS text)
                    FROM factor_rows
                    WHERE factor_value IS NOT NULL
                    ON CONFLICT (ts_code, factor_date, factor_name, source) DO UPDATE SET
                        factor_value = EXCLUDED.factor_value,
                        metadata = EXCLUDED.metadata,
                        ingest_batch_id = EXCLUDED.ingest_batch_id
                    WHERE ts_factor_snapshots.factor_value IS DISTINCT FROM EXCLUDED.factor_value
                       OR ts_factor_snapshots.metadata IS DISTINCT FROM EXCLUDED.metadata
                    RETURNING 1
                )
                SELECT COUNT(*) AS written FROM upserted
        """,
        {
            "start_date": start_date,
            "end_date": end_date,
            "lookback_start": lookback_start,
            "ts_codes": ts_codes,
            "source": FACTOR_HISTORY_SOURCE,
            "query_version": FACTOR_HISTORY_VERSION,
            "ingest_batch_id": ingest_batch_id,
            # task#18 乙修:valuation/liquidity/momentum band 锚点从 factor_anchors 注入(改 anchor → SQL 自动跟、不再手抄)
            "pe_best": anchors.VALUATION_PE_TTM.best, "pe_worst": anchors.VALUATION_PE_TTM.worst,
            "pb_best": anchors.VALUATION_PB.best, "pb_worst": anchors.VALUATION_PB.worst,
            "ps_best": anchors.VALUATION_PS_TTM.best, "ps_worst": anchors.VALUATION_PS_TTM.worst,
            "liq_low": anchors.LIQUIDITY_TURNOVER_RATE.low, "liq_high": anchors.LIQUIDITY_TURNOVER_RATE.high,
            "liq_ideal_low": anchors.LIQUIDITY_TURNOVER_RATE.ideal_low, "liq_ideal_high": anchors.LIQUIDITY_TURNOVER_RATE.ideal_high,
            "mom20_low": anchors.MOMENTUM_RET_20D.low, "mom20_high": anchors.MOMENTUM_RET_20D.high,
            "mom20_ideal_low": anchors.MOMENTUM_RET_20D.ideal_low, "mom20_ideal_high": anchors.MOMENTUM_RET_20D.ideal_high,
            "mom60_low": anchors.MOMENTUM_RET_60D.low, "mom60_high": anchors.MOMENTUM_RET_60D.high,
            "mom60_ideal_low": anchors.MOMENTUM_RET_60D.ideal_low, "mom60_ideal_high": anchors.MOMENTUM_RET_60D.ideal_high,
        },
    )
    return int(rows or 0)


def _normalize_codes(values: list[str] | None) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        code = str(value or "").strip().upper()
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(code)
    return out


def _coerce_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    text_value = str(value)
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text_value[:10], fmt).date()
        except ValueError:
            continue
    return None
