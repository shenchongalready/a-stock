"""阶段12：资产元数据 instruments，覆盖股票/ETF/可转债/港股/美股。

不同 instrument_type 走相同的 daily_quotes 表（约定 ts_code 唯一），
便于现有持仓 / 工作流 / 报告 / 风险评分都能直接复用。
"""
from __future__ import annotations

from datetime import date
from typing import Any

import json

from sqlalchemy import text

from src.infrastructure.postgres import session_scope


SUPPORTED_TYPES = {"STOCK_A", "ETF", "CONVERTIBLE_BOND", "STOCK_HK", "STOCK_US"}


def upsert_instrument(
    *,
    ts_code: str,
    instrument_type: str,
    name: str,
    exchange: str | None = None,
    currency: str = "CNY",
    list_date: date | None = None,
    delist_date: date | None = None,
    extra: str | None = None,
) -> dict[str, Any]:
    if instrument_type not in SUPPORTED_TYPES:
        raise ValueError(f"unsupported instrument_type: {instrument_type}")
    with session_scope() as session:
        row = session.execute(
            text(
                """
            INSERT INTO instruments (
                ts_code, instrument_type, name, exchange, currency, list_date, delist_date, extra
            )
            VALUES (
                :ts_code, :instrument_type, :name, :exchange, :currency,
                :list_date, :delist_date, CAST(:extra AS jsonb)
            )
            ON CONFLICT (ts_code) DO UPDATE SET
                instrument_type = EXCLUDED.instrument_type,
                name = EXCLUDED.name,
                exchange = EXCLUDED.exchange,
                currency = EXCLUDED.currency,
                list_date = EXCLUDED.list_date,
                delist_date = EXCLUDED.delist_date,
                extra = EXCLUDED.extra,
                updated_at = now()
            RETURNING *
            """,
            ),
            {
                "ts_code": ts_code,
                "instrument_type": instrument_type,
                "name": name,
                "exchange": exchange,
                "currency": currency,
                "list_date": list_date,
                "delist_date": delist_date,
                "extra": extra if extra else json.dumps({}, ensure_ascii=False),
            },
        ).mappings().one()
    return dict(row)


def list_instruments(instrument_type: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    where: list[str] = []
    params: dict[str, Any] = {"limit": int(limit)}
    if instrument_type:
        if instrument_type not in SUPPORTED_TYPES:
            raise ValueError(f"unsupported instrument_type: {instrument_type}")
        where.append("instrument_type = :instrument_type")
        params["instrument_type"] = instrument_type
    sql = "SELECT * FROM instruments"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY ts_code LIMIT :limit"
    with session_scope() as session:
        rows = session.execute(text(sql), params).mappings().all()
    return [dict(row) for row in rows]


def get_instrument(ts_code: str) -> dict[str, Any] | None:
    with session_scope() as session:
        row = session.execute(
            text("SELECT * FROM instruments WHERE ts_code = :ts_code LIMIT 1"),
            {"ts_code": ts_code},
        ).mappings().one_or_none()
    return dict(row) if row else None
