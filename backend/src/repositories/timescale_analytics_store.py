from __future__ import annotations

import json
from datetime import date
from typing import Any

from src.infrastructure.postgres import session_scope
from src.repositories.timescale_common import _date_value, _float_value, _sql


class TimescaleAnalyticsStore:
    def factor_table(self) -> str:
        return "ts_factor_snapshots"

    def event_return_table(self) -> str:
        return "ts_event_returns"

    def backtest_run_table(self) -> str:
        return "ts_backtest_runs"

    def upsert_factor_snapshots(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("ts_code") and row.get("factor_date") and row.get("factor_name")]
        if not payload:
            return 0
        if len(payload) >= 20:
            normalized = [self._factor_snapshot_params(row, ingest_batch_id=ingest_batch_id) for row in payload]
            # 治理④(2026-07-09):同批 conflict-key 重复行 last-wins 去重——jsonb_to_recordset 单语句
            # ON CONFLICT 对同键第二行报 "cannot affect row a second time"(逐行路径天然 last-wins·对齐)
            deduped: dict[tuple, dict[str, Any]] = {}
            for item in normalized:
                deduped[(item["ts_code"], str(item["factor_date"]), item["factor_name"], item["source"])] = item
            normalized = list(deduped.values())
            with session_scope() as session:
                session.execute(
                    _sql(
                        """
                        WITH payload AS (
                            SELECT *
                            FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS x(
                                ts_code text,
                                factor_date date,
                                factor_name text,
                                factor_value double precision,
                                source text,
                                metadata text,
                                ingest_batch_id text
                            )
                        )
                        INSERT INTO ts_factor_snapshots (
                            ts_code, factor_date, factor_name, factor_value,
                            source, metadata, ingest_batch_id
                        )
                        SELECT
                            upper(ts_code), factor_date, factor_name, factor_value,
                            COALESCE(source, 'factor_service'), CAST(COALESCE(metadata, '{}') AS jsonb), ingest_batch_id
                        FROM payload
                        ON CONFLICT (ts_code, factor_date, factor_name, source) DO UPDATE SET
                            factor_value = EXCLUDED.factor_value,
                            metadata = EXCLUDED.metadata,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    {"payload": json.dumps(normalized, ensure_ascii=False, default=str)},
                )
            return len(payload)
        with session_scope() as session:
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_factor_snapshots (
                            ts_code, factor_date, factor_name, factor_value,
                            source, metadata, ingest_batch_id
                        )
                        VALUES (
                            :ts_code, :factor_date, :factor_name, :factor_value,
                            :source, CAST(:metadata AS jsonb), :ingest_batch_id
                        )
                        ON CONFLICT (ts_code, factor_date, factor_name, source) DO UPDATE SET
                            factor_value = EXCLUDED.factor_value,
                            metadata = EXCLUDED.metadata,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    self._factor_snapshot_params(row, ingest_batch_id=ingest_batch_id),
                )
        return len(payload)

    def list_factor_snapshots(
        self, *, ts_code: str, factor_date: date | None = None, limit: int = 50, source: str | None = "factor_service"
    ) -> list[dict[str, Any]]:
        # PK 加 source 后 A/B/zoo 并存;默认只读当日生产 A(source='factor_service')。source=None → 全 source。
        where = ["ts_code = :ts_code"]
        params: dict[str, Any] = {"ts_code": ts_code.upper(), "limit": int(limit)}
        if source is not None:
            where.append("source = :source")
            params["source"] = source
        if factor_date is not None:
            where.append("factor_date = :factor_date")
            params["factor_date"] = factor_date
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    f"""
                    SELECT ts_code, factor_date, factor_name, factor_value,
                           source, metadata, ingest_batch_id
                    FROM ts_factor_snapshots
                    WHERE {" AND ".join(where)}
                    ORDER BY factor_date DESC, factor_name ASC
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings().all()
        return [dict(row) for row in rows]

    def _factor_snapshot_params(self, row: dict[str, Any], *, ingest_batch_id: str | None) -> dict[str, Any]:
        return {
            "ts_code": str(row.get("ts_code")).upper(),
            "factor_date": row.get("factor_date"),
            "factor_name": str(row.get("factor_name")),
            "factor_value": row.get("factor_value"),
            "source": row.get("source") or "factor_service",
            "metadata": json.dumps(row.get("metadata") or {}, ensure_ascii=False, default=str),
            "ingest_batch_id": ingest_batch_id,
        }

    def upsert_event_returns(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("event_id") and row.get("ts_code") and row.get("event_time") and row.get("horizon_days") is not None]
        if not payload:
            return 0
        with session_scope() as session:
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_event_returns (
                            event_id, ts_code, event_time, horizon_days,
                            return_pct, volume_change_pct, verdict,
                            metadata, ingest_batch_id
                        )
                        VALUES (
                            :event_id, :ts_code, :event_time, :horizon_days,
                            :return_pct, :volume_change_pct, :verdict,
                            CAST(:metadata AS jsonb), :ingest_batch_id
                        )
                        ON CONFLICT (event_id, ts_code, event_time, horizon_days) DO UPDATE SET
                            return_pct = EXCLUDED.return_pct,
                            volume_change_pct = EXCLUDED.volume_change_pct,
                            verdict = EXCLUDED.verdict,
                            metadata = EXCLUDED.metadata,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    self._event_return_params(row, ingest_batch_id=ingest_batch_id),
                )
        return len(payload)

    def list_event_returns(
        self,
        *,
        ts_code: str | None = None,
        event_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: dict[str, Any] = {"limit": int(limit)}
        if ts_code:
            where.append("ts_code = :ts_code")
            params["ts_code"] = ts_code.upper()
        if event_id:
            where.append("event_id = :event_id")
            params["event_id"] = event_id
        query = """
            SELECT event_id, ts_code, event_time, horizon_days,
                   return_pct, volume_change_pct, verdict, metadata, ingest_batch_id
            FROM ts_event_returns
        """
        if where:
            query += " WHERE " + " AND ".join(where)
        query += " ORDER BY event_time DESC, horizon_days ASC LIMIT :limit"
        with session_scope() as session:
            rows = session.execute(_sql(query), params).mappings().all()
        return [dict(row) for row in rows]

    def _event_return_params(self, row: dict[str, Any], *, ingest_batch_id: str | None) -> dict[str, Any]:
        import json
        from datetime import datetime

        event_time = row.get("event_time")
        if isinstance(event_time, str):
            try:
                event_time = datetime.fromisoformat(event_time.replace("Z", "+00:00"))
            except ValueError:
                event_time = None
        elif isinstance(event_time, date) and not isinstance(event_time, datetime):
            event_time = datetime.combine(event_time, datetime.min.time())
        return {
            "event_id": str(row.get("event_id")),
            "ts_code": str(row.get("ts_code")).upper(),
            "event_time": event_time,
            "horizon_days": int(row.get("horizon_days")),
            "return_pct": row.get("return_pct"),
            "volume_change_pct": row.get("volume_change_pct"),
            "verdict": row.get("verdict"),
            "metadata": json.dumps(row.get("metadata") or {}, ensure_ascii=False, default=str),
            "ingest_batch_id": ingest_batch_id,
        }

    def insert_backtest_result(self, result: dict[str, Any], *, ingest_batch_id: str | None = None) -> dict[str, Any]:
        run = self._backtest_run_params(result, ingest_batch_id=ingest_batch_id)
        points = self._backtest_equity_params(result, run=run, ingest_batch_id=ingest_batch_id)
        with session_scope() as session:
            session.execute(
                _sql(
                    """
                    INSERT INTO ts_backtest_runs (
                        run_id, run_at, ts_code, strategy, params,
                        start_date, end_date, samples, trades, wins, win_rate,
                        total_return, annual_return, max_drawdown, sharpe, final_equity,
                        source, metadata, ingest_batch_id
                    )
                    VALUES (
                        :run_id, :run_at, :ts_code, :strategy, CAST(:params AS jsonb),
                        :start_date, :end_date, :samples, :trades, :wins, :win_rate,
                        :total_return, :annual_return, :max_drawdown, :sharpe, :final_equity,
                        :source, CAST(:metadata AS jsonb), :ingest_batch_id
                    )
                    ON CONFLICT (run_id, run_at) DO UPDATE SET
                        params = EXCLUDED.params,
                        samples = EXCLUDED.samples,
                        trades = EXCLUDED.trades,
                        wins = EXCLUDED.wins,
                        win_rate = EXCLUDED.win_rate,
                        total_return = EXCLUDED.total_return,
                        annual_return = EXCLUDED.annual_return,
                        max_drawdown = EXCLUDED.max_drawdown,
                        sharpe = EXCLUDED.sharpe,
                        final_equity = EXCLUDED.final_equity,
                        metadata = EXCLUDED.metadata,
                        ingest_batch_id = EXCLUDED.ingest_batch_id
                    """
                ),
                run,
            )
            for point in points:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_backtest_equity_points (
                            run_id, point_date, run_at, ts_code, strategy,
                            equity, drawdown, metadata, ingest_batch_id
                        )
                        VALUES (
                            :run_id, :point_date, :run_at, :ts_code, :strategy,
                            :equity, :drawdown, CAST(:metadata AS jsonb), :ingest_batch_id
                        )
                        ON CONFLICT (run_id, point_date) DO UPDATE SET
                            equity = EXCLUDED.equity,
                            drawdown = EXCLUDED.drawdown,
                            metadata = EXCLUDED.metadata,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    point,
                )
        return {"run_id": run["run_id"], "run_at": run["run_at"], "runs": 1, "equity_points": len(points)}

    def list_backtest_runs(
        self,
        *,
        ts_code: str | None = None,
        strategy: str | None = None,
        run_id: str | None = None,
        run_ids: list[str] | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where: list[str] = []
        params: dict[str, Any] = {"limit": int(limit), "offset": int(offset)}
        if ts_code:
            where.append("ts_code = :ts_code")
            params["ts_code"] = ts_code.upper()
        if strategy:
            where.append("strategy = :strategy")
            params["strategy"] = strategy
        if run_id:
            where.append("run_id = :run_id")
            params["run_id"] = run_id
        if run_ids is not None:
            # CA3 BE-P0-01:per-user 白名单(None=不过滤[admin]·空集=ANY(空)零行=非 admin 无产出)
            where.append("run_id = ANY(:run_ids)")
            params["run_ids"] = [str(r) for r in run_ids]
        query = """
            SELECT run_id, run_at, ts_code, strategy, params, start_date, end_date,
                   samples, trades, wins, win_rate, total_return, annual_return,
                   max_drawdown, sharpe, final_equity, source, metadata, ingest_batch_id
            FROM ts_backtest_runs
        """
        if where:
            query += " WHERE " + " AND ".join(where)
        query += " ORDER BY run_at DESC LIMIT :limit OFFSET :offset"
        with session_scope() as session:
            rows = session.execute(_sql(query), params).mappings().all()
        return [dict(row) for row in rows]

    def count_backtest_runs(
        self,
        *,
        ts_code: str | None = None,
        strategy: str | None = None,
        run_ids: list[str] | None = None,
    ) -> int:
        where: list[str] = []
        params: dict[str, Any] = {}
        if ts_code:
            where.append("ts_code = :ts_code")
            params["ts_code"] = ts_code.upper()
        if strategy:
            where.append("strategy = :strategy")
            params["strategy"] = strategy
        if run_ids is not None:
            where.append("run_id = ANY(:run_ids)")
            params["run_ids"] = [str(r) for r in run_ids]
        query = "SELECT COUNT(*) FROM ts_backtest_runs"
        if where:
            query += " WHERE " + " AND ".join(where)
        with session_scope() as session:
            total = session.execute(_sql(query), params).scalar_one()
        return int(total or 0)

    def list_backtest_equity_points(self, *, run_id: str, limit: int = 1000) -> list[dict[str, Any]]:
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    """
                    SELECT run_id, point_date, run_at, ts_code, strategy,
                           equity, drawdown, metadata, ingest_batch_id
                    FROM ts_backtest_equity_points
                    WHERE run_id = :run_id
                    ORDER BY point_date ASC
                    LIMIT :limit
                    """
                ),
                {"run_id": run_id, "limit": int(limit)},
            ).mappings().all()
        return [dict(row) for row in rows]

    def _backtest_run_params(self, result: dict[str, Any], *, ingest_batch_id: str | None) -> dict[str, Any]:
        import hashlib
        import json
        from datetime import datetime, timezone

        summary = result.get("summary") or {}
        run_at = result.get("run_at")
        if isinstance(run_at, str):
            try:
                run_at = datetime.fromisoformat(run_at.replace("Z", "+00:00"))
            except ValueError:
                run_at = None
        if run_at is None:
            run_at = datetime.now(timezone.utc).replace(microsecond=0)
        ts_code = str(summary.get("ts_code") or result.get("ts_code") or "").upper()
        strategy = str(result.get("strategy") or summary.get("strategy") or "unknown")
        params = result.get("params") or {}
        metadata = {
            "note": summary.get("note"),
            "trades_log": result.get("trades") or [],
            "generated_at": run_at.isoformat(),
        }
        metadata.update(result.get("metadata") or {})
        run_seed = {
            "run_at": run_at.isoformat(),
            "ts_code": ts_code,
            "strategy": strategy,
            "params": params,
            "start": summary.get("start_date"),
            "end": summary.get("end_date"),
            "samples": summary.get("samples"),
        }
        run_id = str(result.get("run_id") or hashlib.sha256(json.dumps(run_seed, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32])
        return {
            "run_id": run_id,
            "run_at": run_at,
            "ts_code": ts_code,
            "strategy": strategy,
            "params": json.dumps(params, ensure_ascii=False, default=str),
            "start_date": _date_value(summary.get("start_date")),
            "end_date": _date_value(summary.get("end_date")),
            "samples": summary.get("samples"),
            "trades": summary.get("trades"),
            "wins": summary.get("wins"),
            "win_rate": summary.get("win_rate"),
            "total_return": summary.get("total_return"),
            "annual_return": summary.get("annual_return"),
            "max_drawdown": summary.get("max_drawdown"),
            "sharpe": summary.get("sharpe"),
            "final_equity": summary.get("final_equity"),
            "source": result.get("source") or "backtest_service",
            "metadata": json.dumps(metadata, ensure_ascii=False, default=str),
            "ingest_batch_id": ingest_batch_id,
        }

    def _backtest_equity_params(
        self,
        result: dict[str, Any],
        *,
        run: dict[str, Any],
        ingest_batch_id: str | None,
    ) -> list[dict[str, Any]]:
        import json

        out: list[dict[str, Any]] = []
        peak: float | None = None
        for index, point in enumerate(result.get("equity_curve") or []):
            point_date = _date_value(point.get("date"))
            if point_date is None:
                continue
            equity = _float_value(point.get("equity"))
            if equity is not None:
                peak = equity if peak is None else max(peak, equity)
            drawdown = (equity / peak - 1.0) if equity is not None and peak not in (None, 0) else None
            out.append(
                {
                    "run_id": run["run_id"],
                    "point_date": point_date,
                    "run_at": run["run_at"],
                    "ts_code": run["ts_code"],
                    "strategy": run["strategy"],
                    "equity": equity,
                    "drawdown": drawdown,
                    "metadata": json.dumps({"index": index}, ensure_ascii=False),
                    "ingest_batch_id": ingest_batch_id,
                }
            )
        return out
