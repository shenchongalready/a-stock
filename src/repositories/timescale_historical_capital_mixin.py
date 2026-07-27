from __future__ import annotations

import json
from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_all, fetch_val, session_scope
from src.repositories.timescale_common import _sql

class TimescaleHistoricalCapitalMixin:
    def list_stock_fund_flows(
        self,
        *,
        ts_code: str,
        start: date | None = None,
        end: date | None = None,
        provider: str | None = None,
        frequency: str = "daily",
        limit: int = 60,
    ) -> list[dict[str, Any]]:
        where = ["ts_code = :ts_code", "frequency = :frequency"]
        params: dict[str, Any] = {"ts_code": ts_code.upper(), "frequency": frequency, "limit": int(limit)}
        if start:
            where.append("trade_date >= :start")
            params["start"] = start
        if end:
            where.append("trade_date <= :end")
            params["end"] = end
        if provider:
            where.append("provider = :provider")
            params["provider"] = provider
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    f"""
                    SELECT ts_code, trade_date, provider, frequency, trade_time,
                           main_net, small_net, medium_net, big_net, super_big_net,
                           buy_lg_amount, sell_lg_amount, buy_elg_amount,
                           sell_elg_amount, net_mf_amount, source_quality, raw
                    FROM ts_stock_fund_flows
                    WHERE {" AND ".join(where)}
                    ORDER BY trade_date DESC
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings().all()
        return [dict(row) for row in rows]

    def upsert_stock_fund_flows(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("ts_code") and row.get("trade_date")]
        if not payload:
            return 0
        if len(payload) >= 20:
            # Batch path for large writes (daily full-market moneyflow ~5000 rows/day via
            # market_backfill writers); mirrors upsert_factor_snapshots. The recordset column
            # types match the table (Numeric(24,4) -> numeric, trade_time -> timestamptz, raw
            # -> text then CAST to jsonb) so values round-trip identically to the per-row bind.
            normalized = [self._stock_fund_flow_params(row, ingest_batch_id=ingest_batch_id) for row in payload]
            # A single INSERT ... ON CONFLICT cannot touch the same conflict key twice; dedupe by
            # (ts_code, trade_date, provider, frequency) keeping the LAST occurrence to replicate the
            # per-row loop's last-write-wins semantics (identical final table state).
            deduped: dict[tuple[Any, Any, Any, Any], dict[str, Any]] = {}
            for params in normalized:
                deduped[(params["ts_code"], params["trade_date"], params["provider"], params["frequency"])] = params
            with session_scope() as session:
                session.execute(
                    _sql(
                        """
                        WITH payload AS (
                            SELECT *
                            FROM jsonb_to_recordset(CAST(:payload AS jsonb)) AS x(
                                ts_code text,
                                trade_date date,
                                provider text,
                                frequency text,
                                trade_time timestamptz,
                                main_net numeric,
                                small_net numeric,
                                medium_net numeric,
                                big_net numeric,
                                super_big_net numeric,
                                buy_lg_amount numeric,
                                sell_lg_amount numeric,
                                buy_elg_amount numeric,
                                sell_elg_amount numeric,
                                net_mf_amount numeric,
                                source_quality text,
                                raw text,
                                ingest_batch_id text
                            )
                        )
                        INSERT INTO ts_stock_fund_flows (
                            ts_code, trade_date, provider, frequency, trade_time,
                            main_net, small_net, medium_net, big_net, super_big_net,
                            buy_lg_amount, sell_lg_amount, buy_elg_amount,
                            sell_elg_amount, net_mf_amount, source_quality, raw,
                            ingest_batch_id
                        )
                        SELECT
                            ts_code, trade_date, provider, frequency, trade_time,
                            main_net, small_net, medium_net, big_net, super_big_net,
                            buy_lg_amount, sell_lg_amount, buy_elg_amount,
                            sell_elg_amount, net_mf_amount, source_quality,
                            CAST(raw AS jsonb), ingest_batch_id
                        FROM payload
                        ON CONFLICT (ts_code, trade_date, provider, frequency) DO UPDATE SET
                            trade_time = EXCLUDED.trade_time,
                            main_net = EXCLUDED.main_net,
                            small_net = EXCLUDED.small_net,
                            medium_net = EXCLUDED.medium_net,
                            big_net = EXCLUDED.big_net,
                            super_big_net = EXCLUDED.super_big_net,
                            buy_lg_amount = EXCLUDED.buy_lg_amount,
                            sell_lg_amount = EXCLUDED.sell_lg_amount,
                            buy_elg_amount = EXCLUDED.buy_elg_amount,
                            sell_elg_amount = EXCLUDED.sell_elg_amount,
                            net_mf_amount = EXCLUDED.net_mf_amount,
                            source_quality = EXCLUDED.source_quality,
                            raw = EXCLUDED.raw,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    {"payload": json.dumps(list(deduped.values()), ensure_ascii=False, default=str)},
                )
            return len(payload)
        with session_scope() as session:
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_stock_fund_flows (
                            ts_code, trade_date, provider, frequency, trade_time,
                            main_net, small_net, medium_net, big_net, super_big_net,
                            buy_lg_amount, sell_lg_amount, buy_elg_amount,
                            sell_elg_amount, net_mf_amount, source_quality, raw,
                            ingest_batch_id
                        )
                        VALUES (
                            :ts_code, :trade_date, :provider, :frequency, :trade_time,
                            :main_net, :small_net, :medium_net, :big_net, :super_big_net,
                            :buy_lg_amount, :sell_lg_amount, :buy_elg_amount,
                            :sell_elg_amount, :net_mf_amount, :source_quality,
                            CAST(:raw AS jsonb), :ingest_batch_id
                        )
                        ON CONFLICT (ts_code, trade_date, provider, frequency) DO UPDATE SET
                            trade_time = EXCLUDED.trade_time,
                            main_net = EXCLUDED.main_net,
                            small_net = EXCLUDED.small_net,
                            medium_net = EXCLUDED.medium_net,
                            big_net = EXCLUDED.big_net,
                            super_big_net = EXCLUDED.super_big_net,
                            buy_lg_amount = EXCLUDED.buy_lg_amount,
                            sell_lg_amount = EXCLUDED.sell_lg_amount,
                            buy_elg_amount = EXCLUDED.buy_elg_amount,
                            sell_elg_amount = EXCLUDED.sell_elg_amount,
                            net_mf_amount = EXCLUDED.net_mf_amount,
                            source_quality = EXCLUDED.source_quality,
                            raw = EXCLUDED.raw,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    self._stock_fund_flow_params(row, ingest_batch_id=ingest_batch_id),
                )
        return len(payload)

    def _stock_fund_flow_params(self, row: dict[str, Any], *, ingest_batch_id: str | None) -> dict[str, Any]:
        import json
        from datetime import datetime

        trade_time = row.get("trade_time") or row.get("time")
        parsed_trade_time = None
        if isinstance(trade_time, datetime):
            parsed_trade_time = trade_time
        elif trade_time:
            try:
                parsed_trade_time = datetime.fromisoformat(str(trade_time))
            except ValueError:
                parsed_trade_time = None
        return {
            "ts_code": str(row.get("ts_code")).upper(),
            "trade_date": row.get("trade_date"),
            "provider": row.get("provider") or "unknown",
            "frequency": row.get("frequency") or "daily",
            "trade_time": parsed_trade_time,
            "main_net": row.get("main_net"),
            "small_net": row.get("small_net"),
            "medium_net": row.get("medium_net"),
            "big_net": row.get("big_net"),
            "super_big_net": row.get("super_big_net"),
            "buy_lg_amount": row.get("buy_lg_amount"),
            "sell_lg_amount": row.get("sell_lg_amount"),
            "buy_elg_amount": row.get("buy_elg_amount"),
            "sell_elg_amount": row.get("sell_elg_amount"),
            "net_mf_amount": row.get("net_mf_amount"),
            "source_quality": row.get("source_quality"),
            "raw": json.dumps(row.get("raw") or {}, ensure_ascii=False, default=str),
            "ingest_batch_id": ingest_batch_id,
        }

    def list_stock_fund_flow_minutes(
        self,
        *,
        ts_code: str,
        start: Any | None = None,
        end: Any | None = None,
        provider: str | None = None,
        klt: int = 1,
        limit: int = 240,
    ) -> list[dict[str, Any]]:
        where = ["ts_code = :ts_code", "klt = :klt"]
        params: dict[str, Any] = {"ts_code": ts_code.upper(), "klt": int(klt), "limit": int(limit)}
        if start:
            where.append("trade_time >= :start")
            params["start"] = start
        if end:
            where.append("trade_time <= :end")
            params["end"] = end
        if provider:
            where.append("provider = :provider")
            params["provider"] = provider
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    f"""
                    SELECT ts_code, trade_time, trade_date, provider, klt, frequency,
                           main_net, small_net, medium_net, big_net, super_big_net,
                           net_mf_amount, source_quality, raw
                    FROM ts_stock_fund_flow_minutes
                    WHERE {" AND ".join(where)}
                    ORDER BY trade_time DESC
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings().all()
        return [dict(row) for row in rows]

    def upsert_stock_fund_flow_minutes(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("ts_code") and (row.get("trade_time") or row.get("time"))]
        if not payload:
            return 0
        with session_scope() as session:
            for row in payload:
                params = self._stock_fund_flow_minute_params(row, ingest_batch_id=ingest_batch_id)
                if not params["trade_time"] or not params["trade_date"]:
                    continue
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_stock_fund_flow_minutes (
                            ts_code, trade_time, provider, klt, trade_date, frequency,
                            main_net, small_net, medium_net, big_net, super_big_net,
                            net_mf_amount, source_quality, raw, ingest_batch_id
                        )
                        VALUES (
                            :ts_code, :trade_time, :provider, :klt, :trade_date, :frequency,
                            :main_net, :small_net, :medium_net, :big_net, :super_big_net,
                            :net_mf_amount, :source_quality, CAST(:raw AS jsonb), :ingest_batch_id
                        )
                        ON CONFLICT (ts_code, trade_time, provider, klt) DO UPDATE SET
                            trade_date = EXCLUDED.trade_date,
                            frequency = EXCLUDED.frequency,
                            main_net = EXCLUDED.main_net,
                            small_net = EXCLUDED.small_net,
                            medium_net = EXCLUDED.medium_net,
                            big_net = EXCLUDED.big_net,
                            super_big_net = EXCLUDED.super_big_net,
                            net_mf_amount = EXCLUDED.net_mf_amount,
                            source_quality = EXCLUDED.source_quality,
                            raw = EXCLUDED.raw,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    params,
                )
        return len(payload)

    def _stock_fund_flow_minute_params(self, row: dict[str, Any], *, ingest_batch_id: str | None) -> dict[str, Any]:
        import json
        from datetime import date as date_type
        from datetime import datetime

        trade_time = row.get("trade_time") or row.get("time")
        parsed_trade_time = None
        if isinstance(trade_time, datetime):
            parsed_trade_time = trade_time
        elif trade_time:
            text_value = str(trade_time).replace("Z", "+00:00")
            try:
                parsed_trade_time = datetime.fromisoformat(text_value)
            except ValueError:
                parsed_trade_time = None
        trade_date = row.get("trade_date")
        if isinstance(trade_date, str):
            try:
                parsed_trade_date = datetime.fromisoformat(trade_date[:10]).date()
            except ValueError:
                parsed_trade_date = parsed_trade_time.date() if parsed_trade_time else None
        elif isinstance(trade_date, datetime):
            parsed_trade_date = trade_date.date()
        elif isinstance(trade_date, date_type):
            parsed_trade_date = trade_date
        else:
            parsed_trade_date = parsed_trade_time.date() if parsed_trade_time else None
        return {
            "ts_code": str(row.get("ts_code")).upper(),
            "trade_time": parsed_trade_time,
            "provider": row.get("provider") or "eastmoney",
            "klt": int(row.get("klt") or 1),
            "trade_date": parsed_trade_date,
            "frequency": row.get("frequency") or "realtime_minute",
            "main_net": row.get("main_net"),
            "small_net": row.get("small_net"),
            "medium_net": row.get("medium_net"),
            "big_net": row.get("big_net"),
            "super_big_net": row.get("super_big_net"),
            "net_mf_amount": row.get("net_mf_amount"),
            "source_quality": row.get("source_quality"),
            "raw": json.dumps(row.get("raw") or {}, ensure_ascii=False, default=str),
            "ingest_batch_id": ingest_batch_id,
        }

    def list_ths_hot_stocks(
        self,
        *,
        hot_type: str = "hour",
        list_type: str = "normal",
        trade_date: date | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        where = ["hot_type = :hot_type", "list_type = :list_type"]
        params: dict[str, Any] = {
            "hot_type": hot_type,
            "list_type": list_type,
            "limit": int(limit),
        }
        if trade_date is not None:
            where.append("trade_date = :trade_date")
            params["trade_date"] = trade_date
        where_sql = " AND ".join(where)
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    f"""
                    WITH latest AS (
                        SELECT MAX(snapshot_time) AS snapshot_time
                        FROM ts_ths_hot_stocks
                        WHERE {where_sql}
                    )
                    SELECT snapshot_time, trade_date, ts_code, hot_type, list_type,
                           provider, rank_order, code, name, market_flag,
                           hot_score, pct_chg, hot_rank_chg, popularity_tag,
                           concept_tags, analyse_title, "analyse", raw
                    FROM ts_ths_hot_stocks h
                    WHERE {where_sql}
                      AND h.snapshot_time = (SELECT snapshot_time FROM latest)
                    ORDER BY rank_order ASC NULLS LAST, hot_score DESC NULLS LAST
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings().all()
        return [dict(row) for row in rows]

    def upsert_ths_hot_stocks(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("ts_code") and row.get("snapshot_time")]
        if not payload:
            return 0
        with session_scope() as session:
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_ths_hot_stocks (
                            snapshot_time, trade_date, ts_code, hot_type, list_type,
                            provider, rank_order, code, name, market_flag, hot_score,
                            pct_chg, hot_rank_chg, popularity_tag, concept_tags,
                            analyse_title, "analyse", raw, ingest_batch_id
                        )
                        VALUES (
                            :snapshot_time, :trade_date, :ts_code, :hot_type, :list_type,
                            :provider, :rank_order, :code, :name, :market_flag, :hot_score,
                            :pct_chg, :hot_rank_chg, :popularity_tag,
                            CAST(:concept_tags AS jsonb), :analyse_title, :analyse,
                            CAST(:raw AS jsonb), :ingest_batch_id
                        )
                        ON CONFLICT (snapshot_time, ts_code, hot_type, list_type) DO UPDATE SET
                            trade_date = EXCLUDED.trade_date,
                            provider = EXCLUDED.provider,
                            rank_order = EXCLUDED.rank_order,
                            code = EXCLUDED.code,
                            name = EXCLUDED.name,
                            market_flag = EXCLUDED.market_flag,
                            hot_score = EXCLUDED.hot_score,
                            pct_chg = EXCLUDED.pct_chg,
                            hot_rank_chg = EXCLUDED.hot_rank_chg,
                            popularity_tag = EXCLUDED.popularity_tag,
                            concept_tags = EXCLUDED.concept_tags,
                            analyse_title = EXCLUDED.analyse_title,
                            "analyse" = EXCLUDED."analyse",
                            raw = EXCLUDED.raw,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    self._ths_hot_stock_params(row, ingest_batch_id=ingest_batch_id),
                )
        return len(payload)

    def _ths_hot_stock_params(self, row: dict[str, Any], *, ingest_batch_id: str | None) -> dict[str, Any]:
        import json
        from datetime import datetime

        snapshot_time = row.get("snapshot_time")
        if isinstance(snapshot_time, str):
            try:
                snapshot_time = datetime.fromisoformat(snapshot_time)
            except ValueError:
                snapshot_time = None
        return {
            "snapshot_time": snapshot_time,
            "trade_date": row.get("trade_date"),
            "ts_code": str(row.get("ts_code")).upper(),
            "hot_type": row.get("hot_type") or "hour",
            "list_type": row.get("list_type") or "normal",
            "provider": row.get("provider") or "ths",
            "rank_order": row.get("rank_order") if row.get("rank_order") is not None else row.get("order"),
            "code": row.get("code"),
            "name": row.get("name"),
            "market_flag": row.get("market_flag"),
            "hot_score": row.get("hot_score"),
            "pct_chg": row.get("pct_chg"),
            "hot_rank_chg": row.get("hot_rank_chg"),
            "popularity_tag": row.get("popularity_tag"),
            "concept_tags": json.dumps(row.get("concept_tags") or [], ensure_ascii=False, default=str),
            "analyse_title": row.get("analyse_title"),
            "analyse": row.get("analyse"),
            "raw": json.dumps(row.get("raw") or {}, ensure_ascii=False, default=str),
            "ingest_batch_id": ingest_batch_id,
        }

    def list_dragon_tiger_details(
        self,
        *,
        start: date | None = None,
        end: date | None = None,
        ts_code: str | None = None,
        provider: str = "eastmoney",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        where = ["provider = :provider"]
        params: dict[str, Any] = {"provider": provider, "limit": int(limit)}
        if start:
            where.append("trade_date >= :start")
            params["start"] = start
        if end:
            where.append("trade_date <= :end")
            params["end"] = end
        if ts_code:
            where.append("ts_code = :ts_code")
            params["ts_code"] = ts_code.upper()
        with session_scope() as session:
            rows = session.execute(
                _sql(
                    f"""
                    SELECT trade_date, ts_code, reason_key, provider, name, close,
                           pct_chg, net_buy_amt, buy_amt, sell_amt, turnover,
                           reason, raw
                    FROM ts_dragon_tiger_details
                    WHERE {" AND ".join(where)}
                    ORDER BY trade_date DESC, ABS(COALESCE(net_buy_amt, 0)) DESC
                    LIMIT :limit
                    """
                ),
                params,
            ).mappings().all()
        return [dict(row) for row in rows]

    def upsert_dragon_tiger_details(self, rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
        payload = [row for row in rows if row.get("ts_code") and row.get("trade_date")]
        if not payload:
            return 0
        with session_scope() as session:
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_dragon_tiger_details (
                            trade_date, ts_code, reason_key, provider, name, close,
                            pct_chg, net_buy_amt, buy_amt, sell_amt, turnover,
                            reason, raw, ingest_batch_id
                        )
                        VALUES (
                            :trade_date, :ts_code, :reason_key, :provider, :name, :close,
                            :pct_chg, :net_buy_amt, :buy_amt, :sell_amt, :turnover,
                            :reason, CAST(:raw AS jsonb), :ingest_batch_id
                        )
                        ON CONFLICT (trade_date, ts_code, reason_key, provider) DO UPDATE SET
                            name = EXCLUDED.name,
                            close = EXCLUDED.close,
                            pct_chg = EXCLUDED.pct_chg,
                            net_buy_amt = EXCLUDED.net_buy_amt,
                            buy_amt = EXCLUDED.buy_amt,
                            sell_amt = EXCLUDED.sell_amt,
                            turnover = EXCLUDED.turnover,
                            reason = EXCLUDED.reason,
                            raw = EXCLUDED.raw,
                            ingest_batch_id = EXCLUDED.ingest_batch_id
                        """
                    ),
                    self._dragon_tiger_params(row, ingest_batch_id=ingest_batch_id),
                )
        return len(payload)

    def upsert_dragon_tiger_seats(self, rows: list[dict[str, Any]]) -> int:
        """⑲ 席位 upsert(last-wins)。行=fetch_seats 产出(含 side/seat_rank/seat_name/买卖/net/is_institution)。"""
        payload = [
            row for row in rows
            if row.get("ts_code") and row.get("trade_date") and row.get("side") and row.get("seat_rank") is not None
        ]
        if not payload:
            return 0
        with session_scope() as session:
            for row in payload:
                session.execute(
                    _sql(
                        """
                        INSERT INTO ts_dragon_tiger_seats (
                            ts_code, trade_date, side, seat_rank, seat_name,
                            buy_amt, sell_amt, net, is_institution, source, updated_at
                        )
                        VALUES (
                            :ts_code, :trade_date, :side, :seat_rank, :seat_name,
                            :buy_amt, :sell_amt, :net, :is_institution, :source, now()
                        )
                        ON CONFLICT (ts_code, trade_date, side, seat_rank) DO UPDATE SET
                            seat_name = EXCLUDED.seat_name,
                            buy_amt = EXCLUDED.buy_amt,
                            sell_amt = EXCLUDED.sell_amt,
                            net = EXCLUDED.net,
                            is_institution = EXCLUDED.is_institution,
                            source = EXCLUDED.source,
                            updated_at = now()
                        """
                    ),
                    {
                        "ts_code": str(row["ts_code"]).upper(),
                        "trade_date": row["trade_date"],
                        "side": str(row["side"]),
                        "seat_rank": int(row["seat_rank"]),
                        "seat_name": row.get("seat_name"),
                        "buy_amt": row.get("buy_amt"),
                        "sell_amt": row.get("sell_amt"),
                        "net": row.get("net"),
                        "is_institution": row.get("is_institution"),
                        "source": row.get("source"),
                    },
                )
        return len(payload)

    def list_seats_by_stock(self, *, ts_code: str, trade_date: Any) -> list[dict[str, Any]]:
        """某股某日全席位(buy+sell、按 side/rank)。"""
        return fetch_all(
            """
            SELECT ts_code, trade_date, side, seat_rank, seat_name,
                   buy_amt, sell_amt, net, is_institution, source
            FROM ts_dragon_tiger_seats
            WHERE ts_code = :ts_code AND trade_date = :trade_date
            ORDER BY side, seat_rank
            """,
            {"ts_code": str(ts_code).upper(), "trade_date": trade_date},
        )

    def list_appearances_by_desk(self, *, seat_name: str, limit: int = 100) -> list[dict[str, Any]]:
        """游资追踪:某席位跨股跨日上榜记录(走 seat_name 索引)。"""
        return fetch_all(
            """
            SELECT ts_code, trade_date, side, seat_rank, seat_name,
                   buy_amt, sell_amt, net, is_institution
            FROM ts_dragon_tiger_seats
            WHERE seat_name = :seat_name
            ORDER BY trade_date DESC, ts_code, side, seat_rank
            LIMIT :limit
            """,
            {"seat_name": str(seat_name), "limit": int(limit)},
        )

    def _dragon_tiger_params(self, row: dict[str, Any], *, ingest_batch_id: str | None) -> dict[str, Any]:
        import hashlib
        import json

        reason = str(row.get("reason") or row.get("explanation") or "").strip()
        reason_key = row.get("reason_key")
        if not reason_key:
            digest = hashlib.sha1(reason.encode("utf-8")).hexdigest()[:16] if reason else "default"
            reason_key = digest
        return {
            "trade_date": row.get("trade_date"),
            "ts_code": str(row.get("ts_code")).upper(),
            "reason_key": str(reason_key)[:160],
            "provider": row.get("provider") or "eastmoney",
            "name": row.get("name"),
            "close": row.get("close"),
            "pct_chg": row.get("pct_chg"),
            "net_buy_amt": row.get("net_buy_amt"),
            "buy_amt": row.get("buy_amt"),
            "sell_amt": row.get("sell_amt"),
            "turnover": row.get("turnover"),
            "reason": reason or None,
            "raw": json.dumps(row.get("raw") or {}, ensure_ascii=False, default=str),
            "ingest_batch_id": ingest_batch_id,
        }


