from __future__ import annotations

import json
from datetime import date
from typing import Any

from src.infrastructure.postgres import session_scope
from src.repositories.data_coverage_summary_repository import (
    acquire_month_locks,
    acquire_table_lock,
    finish_coverage_replace,
    finish_coverage_upsert,
    prepare_coverage_upsert,
)
from src.repositories.timescale_common import _sql
from src.services.account.attribution_input_version_service import (
    ADJ_FACTORS_DOMAIN,
    DAILY_QUOTES_DOMAIN,
    finalize_input_generation_in_session,
)


class IncompleteMarketSnapshotError(ValueError):
    """Reject a destructive date replacement before the old snapshot is touched."""

    def __init__(self, *, row_count: int, minimum_rows: int, reason: str) -> None:
        self.row_count = int(row_count)
        self.minimum_rows = int(minimum_rows)
        super().__init__(
            f"market snapshot incomplete: rows={self.row_count}, "
            f"minimum={self.minimum_rows}, reason={reason}"
        )


def _validated_replacement_payload(
    rows: list[dict[str, Any]],
    *,
    minimum_rows: int,
    required_fields: tuple[str, ...],
) -> list[dict[str, Any]]:
    minimum = max(1, int(minimum_rows))
    payload = [row for row in rows if str(row.get("ts_code") or "").strip()]
    codes = [str(row["ts_code"]).strip().upper() for row in payload]
    if len(payload) < minimum:
        raise IncompleteMarketSnapshotError(
            row_count=len(payload),
            minimum_rows=minimum,
            reason="row_count_below_threshold",
        )
    if len(payload) != len(rows):
        raise IncompleteMarketSnapshotError(
            row_count=len(payload),
            minimum_rows=minimum,
            reason="missing_ts_code",
        )
    if len(set(codes)) != len(codes):
        raise IncompleteMarketSnapshotError(
            row_count=len(payload),
            minimum_rows=minimum,
            reason="duplicate_ts_code",
        )
    if any(row.get(field) is None for row in payload for field in required_fields):
        raise IncompleteMarketSnapshotError(
            row_count=len(payload),
            minimum_rows=minimum,
            reason="missing_required_field",
        )
    return payload


class TimescaleHistoricalQuoteWriteMixin:
    def upsert_index_daily(self, rows: list[dict[str, Any]]) -> int:
        """⑳ 指数日线 upsert(last-wins);无 amount/复权列。行=fetch_index_daily 产出。"""
        payload = [row for row in rows if row.get("ts_code") and row.get("trade_date")]
        if not payload:
            return 0
        with session_scope() as session:
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_index_daily (
                            ts_code, trade_date, open, high, low, close, volume, source, updated_at
                        )
                        VALUES (
                            :ts_code, :trade_date, :open, :high, :low, :close, :volume, :source, now()
                        )
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                            open = EXCLUDED.open,
                            high = EXCLUDED.high,
                            low = EXCLUDED.low,
                            close = EXCLUDED.close,
                            volume = EXCLUDED.volume,
                            source = EXCLUDED.source,
                            updated_at = now()
                        """
                    ),
                    {
                        "ts_code": str(row["ts_code"]).upper(),
                        "trade_date": row["trade_date"],
                        "open": row.get("open"),
                        "high": row.get("high"),
                        "low": row.get("low"),
                        "close": row.get("close"),
                        "volume": row.get("volume"),
                        "source": row.get("source"),
                    },
                )
        return len(payload)

    def upsert_daily_quotes(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("ts_code") and row.get("trade_date")]
        if not payload:
            return 0
        if len(payload) >= 20:
            # task#13 批量路径（照搬 PA-5-3 upsert_stock_fund_flows 范式）：全市场日线 ~5000 行/日的写,
            # jsonb_to_recordset 单 INSERT 替 per-row 循环。recordset 列类型对齐表（numeric(20,4)、
            # pct_chg numeric(20,8)）→ 解析+舍入与 per-row bind→表插入逐位等价。
            normalized = [{**self._daily_quote_params(row), "ingest_batch_id": ingest_batch_id} for row in payload]
            # 单 INSERT...ON CONFLICT 不能同一冲突键碰两次；Python 按 (ts_code, trade_date) 去重保 LAST,
            # 复刻 per-row 循环的 last-write-wins（最终表态一致）。
            deduped: dict[tuple[Any, Any], dict[str, Any]] = {}
            for params in normalized:
                deduped[(params["ts_code"], params["trade_date"])] = params
            with session_scope() as session:
                coverage = prepare_coverage_upsert(session, "ts_daily_quotes", deduped.values())
                session.execute(
                    _sql(
                        """
                        WITH payload AS (
                            SELECT *
                            FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS x(
                                ts_code text,
                                trade_date date,
                                open numeric(20,4),
                                high numeric(20,4),
                                low numeric(20,4),
                                close numeric(20,4),
                                pre_close numeric(20,4),
                                pct_chg numeric(20,8),
                                vol numeric(20,4),
                                amount numeric(20,4),
                                ingest_batch_id text
                            )
                        )
                        INSERT INTO ts_daily_quotes (
                            ts_code, trade_date, open, high, low, close, pre_close,
                            pct_chg, vol, amount, ingest_batch_id
                        )
                        SELECT
                            ts_code, trade_date, open, high, low, close, pre_close,
                            pct_chg, vol, amount, ingest_batch_id
                        FROM payload
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                            open = EXCLUDED.open,
                            high = EXCLUDED.high,
                            low = EXCLUDED.low,
                            close = EXCLUDED.close,
                            pre_close = EXCLUDED.pre_close,
                            pct_chg = EXCLUDED.pct_chg,
                            vol = EXCLUDED.vol,
                            amount = EXCLUDED.amount,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    {"payload": json.dumps(list(deduped.values()), ensure_ascii=False, default=str)},
                )
                finish_coverage_upsert(session, coverage)
                finalize_input_generation_in_session(
                    session,
                    domain=DAILY_QUOTES_DOMAIN,
                    data_as_of=max(
                        (row.get("trade_date") for row in payload),
                        default=None,
                    ),
                )
            return len(payload)
        with session_scope() as session:
            coverage = prepare_coverage_upsert(session, "ts_daily_quotes", payload)
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_daily_quotes (
                            ts_code, trade_date, open, high, low, close, pre_close,
                            pct_chg, vol, amount, ingest_batch_id
                        )
                        VALUES (
                            :ts_code, :trade_date, :open, :high, :low, :close, :pre_close,
                            :pct_chg, :vol, :amount, :ingest_batch_id
                        )
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                            open = EXCLUDED.open,
                            high = EXCLUDED.high,
                            low = EXCLUDED.low,
                            close = EXCLUDED.close,
                            pre_close = EXCLUDED.pre_close,
                            pct_chg = EXCLUDED.pct_chg,
                            vol = EXCLUDED.vol,
                            amount = EXCLUDED.amount,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    {**self._daily_quote_params(row), "ingest_batch_id": ingest_batch_id},
                )
            finish_coverage_upsert(session, coverage)
            finalize_input_generation_in_session(
                session,
                domain=DAILY_QUOTES_DOMAIN,
                data_as_of=max(
                    (row.get("trade_date") for row in payload),
                    default=None,
                ),
            )
        return len(payload)

    def _daily_quote_params(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "ts_code": str(row.get("ts_code")).upper(),
            "trade_date": row.get("trade_date"),
            "open": row.get("open"),
            "high": row.get("high"),
            "low": row.get("low"),
            "close": row.get("close"),
            "pre_close": row.get("pre_close"),
            "pct_chg": row.get("pct_chg"),
            "vol": row.get("vol"),
            "amount": row.get("amount"),
        }

    def upsert_daily_basic(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("ts_code") and row.get("trade_date")]
        if not payload:
            return 0
        with session_scope() as session:
            coverage = prepare_coverage_upsert(session, "ts_daily_basic", payload)
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_daily_basic (
                            ts_code, trade_date, close, turnover_rate, turnover_rate_f,
                            volume_ratio, pe, pe_ttm, pb, ps, ps_ttm, dv_ratio,
                            dv_ttm, total_share, float_share, free_share,
                            total_mv, circ_mv, ingest_batch_id
                        )
                        VALUES (
                            :ts_code, :trade_date, :close, :turnover_rate, :turnover_rate_f,
                            :volume_ratio, :pe, :pe_ttm, :pb, :ps, :ps_ttm, :dv_ratio,
                            :dv_ttm, :total_share, :float_share, :free_share,
                            :total_mv, :circ_mv, :ingest_batch_id
                        )
                        ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                            close = EXCLUDED.close,
                            turnover_rate = EXCLUDED.turnover_rate,
                            turnover_rate_f = EXCLUDED.turnover_rate_f,
                            volume_ratio = EXCLUDED.volume_ratio,
                            pe = EXCLUDED.pe,
                            pe_ttm = EXCLUDED.pe_ttm,
                            pb = EXCLUDED.pb,
                            ps = EXCLUDED.ps,
                            ps_ttm = EXCLUDED.ps_ttm,
                            dv_ratio = EXCLUDED.dv_ratio,
                            dv_ttm = EXCLUDED.dv_ttm,
                            total_share = EXCLUDED.total_share,
                            float_share = EXCLUDED.float_share,
                            free_share = EXCLUDED.free_share,
                            total_mv = EXCLUDED.total_mv,
                            circ_mv = EXCLUDED.circ_mv,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    {**self._daily_basic_params(row), "ingest_batch_id": ingest_batch_id},
                )
            finish_coverage_upsert(session, coverage)
        return len(payload)

    def replace_daily_basic_for_date(
        self,
        *,
        trade_date: date,
        rows: list[dict[str, Any]],
        ingest_batch_id: str | None = None,
        minimum_rows: int = 1,
    ) -> int:
        payload = _validated_replacement_payload(
            rows,
            minimum_rows=minimum_rows,
            required_fields=("close",),
        )
        with session_scope() as session:
            acquire_table_lock(session, "ts_daily_basic", exclusive=False)
            acquire_month_locks(session, "ts_daily_basic", [trade_date])
            deleted = session.execute(
                _sql("DELETE FROM ts_daily_basic WHERE trade_date = :trade_date RETURNING ts_code"),
                {"trade_date": trade_date},
            ).mappings().all()
            session.execute(
                _sql(
                    """
                    INSERT INTO ts_daily_basic (
                        ts_code, trade_date, close, turnover_rate, turnover_rate_f,
                        volume_ratio, pe, pe_ttm, pb, ps, ps_ttm, dv_ratio,
                        dv_ttm, total_share, float_share, free_share,
                        total_mv, circ_mv, ingest_batch_id
                    )
                    VALUES (
                        :ts_code, :trade_date, :close, :turnover_rate, :turnover_rate_f,
                        :volume_ratio, :pe, :pe_ttm, :pb, :ps, :ps_ttm, :dv_ratio,
                        :dv_ttm, :total_share, :float_share, :free_share,
                        :total_mv, :circ_mv, :ingest_batch_id
                    )
                    """
                ),
                [
                    {**self._daily_basic_params({**row, "trade_date": trade_date}), "ingest_batch_id": ingest_batch_id}
                    for row in payload
                ],
            )
            finish_coverage_replace(
                session,
                "ts_daily_basic",
                trade_date=trade_date,
                old_codes=[row["ts_code"] for row in deleted],
                new_codes=[str(row["ts_code"]).upper() for row in payload],
            )
        return len(payload)

    def _daily_basic_params(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            "ts_code": str(row.get("ts_code")).upper(),
            "trade_date": row.get("trade_date"),
            "close": row.get("close"),
            "turnover_rate": row.get("turnover_rate"),
            "turnover_rate_f": row.get("turnover_rate_f"),
            "volume_ratio": row.get("volume_ratio"),
            "pe": row.get("pe"),
            "pe_ttm": row.get("pe_ttm"),
            "pb": row.get("pb"),
            "ps": row.get("ps"),
            "ps_ttm": row.get("ps_ttm"),
            "dv_ratio": row.get("dv_ratio"),
            "dv_ttm": row.get("dv_ttm"),
            "total_share": row.get("total_share"),
            "float_share": row.get("float_share"),
            "free_share": row.get("free_share"),
            "total_mv": row.get("total_mv"),
            "circ_mv": row.get("circ_mv"),
        }

    def upsert_adj_factors(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("ts_code") and row.get("trade_date")]
        if not payload:
            return 0
        with session_scope() as session:
            coverage = prepare_coverage_upsert(session, "ts_adj_factors", payload)
            session.execute(
                _sql(
                    """
                    INSERT INTO ts_adj_factors (ts_code, trade_date, adj_factor, ingest_batch_id)
                    VALUES (:ts_code, :trade_date, :adj_factor, :ingest_batch_id)
                    ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                        adj_factor = EXCLUDED.adj_factor,
                        ingest_batch_id = EXCLUDED.ingest_batch_id
                    """
                ),
                [
                    {
                        "ts_code": str(row.get("ts_code")).upper(),
                        "trade_date": row.get("trade_date"),
                        "adj_factor": row.get("adj_factor"),
                        "ingest_batch_id": ingest_batch_id,
                    }
                    for row in payload
                ],
            )
            finish_coverage_upsert(session, coverage)
            finalize_input_generation_in_session(
                session,
                domain=ADJ_FACTORS_DOMAIN,
                data_as_of=max(
                    (row.get("trade_date") for row in payload),
                    default=None,
                ),
            )
        return len(payload)

    def upsert_daily_limits(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        """任务④: upsert Tushare authoritative price-limit prices (mirror upsert_adj_factors)."""
        payload = [row for row in rows if row.get("ts_code") and row.get("trade_date")]
        if not payload:
            return 0
        with session_scope() as session:
            session.execute(
                _sql(
                    """
                    INSERT INTO ts_daily_limits (ts_code, trade_date, pre_close, up_limit, down_limit, ingest_batch_id)
                    VALUES (:ts_code, :trade_date, :pre_close, :up_limit, :down_limit, :ingest_batch_id)
                    ON CONFLICT (ts_code, trade_date) DO UPDATE SET
                        pre_close = EXCLUDED.pre_close,
                        up_limit = EXCLUDED.up_limit,
                        down_limit = EXCLUDED.down_limit,
                        ingest_batch_id = EXCLUDED.ingest_batch_id
                    """
                ),
                [
                    {
                        "ts_code": str(row.get("ts_code")).upper(),
                        "trade_date": row.get("trade_date"),
                        "pre_close": row.get("pre_close"),
                        "up_limit": row.get("up_limit"),
                        "down_limit": row.get("down_limit"),
                        "ingest_batch_id": ingest_batch_id,
                    }
                    for row in payload
                ],
            )
        return len(payload)

    def replace_daily_quotes_for_date(
        self,
        *,
        trade_date: date,
        rows: list[dict[str, Any]],
        ingest_batch_id: str | None = None,
        minimum_rows: int = 1,
    ) -> int:
        payload = _validated_replacement_payload(
            rows,
            minimum_rows=minimum_rows,
            required_fields=("open", "high", "low", "close", "pre_close"),
        )
        with session_scope() as session:
            acquire_table_lock(session, "ts_daily_quotes", exclusive=False)
            acquire_month_locks(session, "ts_daily_quotes", [trade_date])
            deleted = session.execute(
                _sql("DELETE FROM ts_daily_quotes WHERE trade_date = :trade_date RETURNING ts_code"),
                {"trade_date": trade_date},
            ).mappings().all()
            session.execute(
                _sql(
                    """
                    INSERT INTO ts_daily_quotes (
                        ts_code, trade_date, open, high, low, close, pre_close,
                        pct_chg, vol, amount, ingest_batch_id
                    )
                    VALUES (
                        :ts_code, :trade_date, :open, :high, :low, :close, :pre_close,
                        :pct_chg, :vol, :amount, :ingest_batch_id
                    )
                    """
                ),
                [
                    {
                        "ts_code": str(row.get("ts_code")).upper(),
                        "trade_date": trade_date,
                        "open": row.get("open"),
                        "high": row.get("high"),
                        "low": row.get("low"),
                        "close": row.get("close"),
                        "pre_close": row.get("pre_close"),
                        "pct_chg": row.get("pct_chg"),
                        "vol": row.get("vol"),
                        "amount": row.get("amount"),
                        "ingest_batch_id": ingest_batch_id,
                    }
                    for row in payload
                ],
            )
            finish_coverage_replace(
                session,
                "ts_daily_quotes",
                trade_date=trade_date,
                old_codes=[row["ts_code"] for row in deleted],
                new_codes=[str(row["ts_code"]).upper() for row in payload],
            )
            finalize_input_generation_in_session(
                session,
                domain=DAILY_QUOTES_DOMAIN,
                data_as_of=trade_date,
            )
        return len(payload)

    def base_quote(self, *, ts_code: str, event_date: date) -> dict[str, Any] | None:
        with session_scope() as session:
            row = session.execute(
                _sql(
                    """
                    SELECT trade_date, close, vol
                    FROM ts_daily_quotes
                    WHERE ts_code = :ts_code AND trade_date <= :event_date
                    ORDER BY trade_date DESC
                    LIMIT 1
                    """
                ),
                {"ts_code": ts_code.upper(), "event_date": event_date},
            ).mappings().one_or_none()
        return dict(row) if row else None

    def quote_before(self, *, ts_code: str, trade_date: date) -> dict[str, Any] | None:
        with session_scope() as session:
            row = session.execute(
                _sql(
                    """
                    SELECT trade_date, close, vol
                    FROM ts_daily_quotes
                    WHERE ts_code = :ts_code AND trade_date < :trade_date
                    ORDER BY trade_date DESC
                    LIMIT 1
                    """
                ),
                {"ts_code": ts_code.upper(), "trade_date": trade_date},
            ).mappings().one_or_none()
        return dict(row) if row else None

    def quote_on_or_after(self, *, ts_code: str, trade_date: date) -> dict[str, Any] | None:
        with session_scope() as session:
            row = session.execute(
                _sql(
                    """
                    SELECT trade_date, close, vol
                    FROM ts_daily_quotes
                    WHERE ts_code = :ts_code AND trade_date >= :trade_date
                    ORDER BY trade_date ASC
                    LIMIT 1
                    """
                ),
                {"ts_code": ts_code.upper(), "trade_date": trade_date},
            ).mappings().one_or_none()
        return dict(row) if row else None

    def quotes_on_or_after(self, *, ts_code: str, trade_date: date, limit: int) -> list[dict[str, Any]]:
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    """
                    SELECT trade_date, close, vol
                    FROM ts_daily_quotes
                    WHERE ts_code = :ts_code AND trade_date >= :trade_date
                    ORDER BY trade_date ASC
                    LIMIT :limit
                    """
                ),
                {"ts_code": ts_code.upper(), "trade_date": trade_date, "limit": int(limit)},
            ).mappings().all()
        return [dict(row) for row in rows]

    def future_quotes(self, *, ts_code: str, base_trade_date: date, limit: int) -> list[dict[str, Any]]:
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    """
                    SELECT trade_date, close, vol
                    FROM ts_daily_quotes
                    WHERE ts_code = :ts_code AND trade_date > :base_trade_date
                    ORDER BY trade_date ASC
                    LIMIT :limit
                    """
                ),
                {"ts_code": ts_code.upper(), "base_trade_date": base_trade_date, "limit": int(limit)},
            ).mappings().all()
        return [dict(row) for row in rows]

    def volumes_before(self, *, ts_code: str, base_trade_date: date, limit: int) -> list[float]:
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    """
                    SELECT vol
                    FROM ts_daily_quotes
                    WHERE ts_code = :ts_code AND trade_date < :base_trade_date AND vol IS NOT NULL
                    ORDER BY trade_date DESC
                    LIMIT :limit
                    """
                ),
                {"ts_code": ts_code.upper(), "base_trade_date": base_trade_date, "limit": int(limit)},
            ).mappings().all()
        out: list[float] = []
        for row in rows:
            try:
                out.append(float(row["vol"]))
            except (TypeError, ValueError):
                continue
        return out
