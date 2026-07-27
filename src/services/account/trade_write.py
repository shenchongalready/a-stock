"""account_trades 写口 facade(ST-1·结构第二批·2026-07-10)。

结构收敛:成交指纹 + account_trades 三写入口(手工 INSERT / 导入 INSERT / 导入回撤 UPDATE)
收拢一处。指纹字段序/分隔符/哈希算法是成交去重命门——原 workspace 与 trade_import 逐字节
双实现,任一方改字段集即口径漂移(重复/漏入成交);写口统一后 INSERT 列集与状态流转一份
真相,调用方只传写入意图。**指纹与 INSERT/UPDATE 行为与原双实现逐字节等价(等价测钉)。**
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import text

from src.services.shared.ts_code import code_to_ts_code
from src.services.account.attribution_input_version_service import (
    ACCOUNT_TRADES_DOMAIN,
    account_input_scope,
    finalize_input_generation_in_session,
)


def trade_fingerprint(user_id: int, account_id: int, values: dict[str, Any]) -> str:
    """成交去重指纹——字段序(trade_date/trade_time/ts_code/side/price/quantity/external_id)、
    `str(value or "")` 空值口径、`|` 分隔、sha256 hexdigest 均与原双实现逐字节一致,禁改。
    ★哈希前的**输入归一**走 normalized_trade_fingerprint(ST-2·修复车D)。"""
    raw = "|".join(
        str(value or "")
        for value in (
            user_id,
            account_id,
            values.get("trade_date"),
            values.get("trade_time"),
            values.get("ts_code"),
            values.get("side"),
            values.get("price"),
            values.get("quantity"),
            values.get("external_id"),
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def fingerprint_ts_code(value: Any) -> str:
    """指纹用 ts_code 归一(原 import _normalize_ts_code 收编·单一实现):带后缀原样大写;
    6 位纯数字委托 shared 补后缀;其余原样大写不猜。"""
    code = str(value or "").strip().upper()
    if not code or "." in code:
        return code
    digits = "".join(ch for ch in code if ch.isdigit())
    if len(digits) != 6:
        return code
    return code_to_ts_code(digits)


def normalized_trade_fingerprint(user_id: int, account_id: int, values: dict[str, Any]) -> str:
    """ST-2(修复车D):指纹**输入归一**唯一口径——workspace/import 两径同一化后再哈希,
    同笔交易两径指纹一致(导入去重对手动录入行不再失明)。化法与 import _normalize 产出
    逐字节同:ts_code 归一大写补后缀、date/time→isoformat 文本、side→upper、
    price/quantity→str(Decimal);对 import 已归一 dict 幂等(二次归一不变)。"""
    out = dict(values)
    out["ts_code"] = fingerprint_ts_code(values.get("ts_code"))
    trade_date = values.get("trade_date")
    if isinstance(trade_date, datetime):
        out["trade_date"] = trade_date.date().isoformat()
    elif isinstance(trade_date, date):
        out["trade_date"] = trade_date.isoformat()
    trade_time = values.get("trade_time")
    if isinstance(trade_time, time):
        out["trade_time"] = trade_time.isoformat()
    side = values.get("side")
    if side is not None:
        out["side"] = str(side).strip().upper()
    for key in ("price", "quantity"):
        value = values.get(key)
        if isinstance(value, Decimal):
            out[key] = str(value)
        elif value not in (None, ""):
            try:
                out[key] = str(Decimal(str(value).replace(",", "").strip()))
            except InvalidOperation:
                pass  # 坏形原样进指纹(指纹仍稳定·写入层校验另拦)
    return trade_fingerprint(user_id, account_id, out)


# 统一 INSERT:手工路径 import_batch_id=NULL(原 SQL 省略该列=默认 NULL·终态同);
# 导入路径 plan/market_context/emotion_score/confidence_score=None(原 SQL 字面 NULL·终态同)
_INSERT_TRADE_SQL = text(
    """
    INSERT INTO account_trades (
        user_id, account_id, ts_code, stock_name, trade_date, trade_time,
        side, price, quantity, amount, fee, tax, external_id, reason, plan,
        market_context, emotion_score, confidence_score, source, status,
        import_batch_id, trade_fingerprint
    )
    VALUES (
        :user_id, :account_id, :ts_code, :stock_name, :trade_date, :trade_time,
        :side, :price, :quantity, :amount, :fee, :tax, :external_id, :reason, :plan,
        :market_context, :emotion_score, :confidence_score, :source, 'ACTIVE',
        :import_batch_id, :trade_fingerprint
    )
    RETURNING *
    """
)

# tenant-ok: caller holds the user/account row lock; every inserted row is pinned
# to the same explicit :user_id and :account_id parameters.
_INSERT_TRADES_BULK_SQL = text(
    """
    INSERT INTO account_trades (
        user_id, account_id, ts_code, stock_name, trade_date, trade_time,
        side, price, quantity, amount, fee, tax, external_id, reason,
        plan, market_context, emotion_score, confidence_score, source,
        status, import_batch_id, trade_fingerprint
    )
    SELECT
        :user_id, :account_id, item.ts_code, item.stock_name,
        item.trade_date::date, NULLIF(item.trade_time, '')::time,
        item.side, item.price::numeric, item.quantity::numeric,
        item.amount::numeric, item.fee::numeric, item.tax::numeric,
        item.external_id, item.reason,
        NULL, NULL, NULL, NULL, item.source,
        'ACTIVE', :import_batch_id, item.trade_fingerprint
    FROM jsonb_to_recordset(CAST(:trades AS jsonb)) AS item(
        ts_code text,
        stock_name text,
        trade_date text,
        trade_time text,
        side text,
        price text,
        quantity text,
        amount text,
        fee text,
        tax text,
        external_id text,
        reason text,
        source text,
        trade_fingerprint text
    )
    ON CONFLICT (account_id, trade_fingerprint)
        WHERE trade_fingerprint IS NOT NULL AND status = 'ACTIVE'
    DO NOTHING
    RETURNING id, trade_fingerprint
    """
)

_REVERT_IMPORT_TRADE_SQL = text(
    """
    UPDATE account_trades
    SET status = 'REVERTED',
        updated_at = now()
    WHERE id = :trade_id
      AND user_id = :user_id
      AND account_id = :account_id
      AND import_batch_id = :batch_id
      AND status = 'ACTIVE'
    """
)

_REVERT_MANUAL_TRADE_SQL = text(
    """
    UPDATE account_trades
    SET status = 'REVERTED',
        reason = :reason,
        updated_at = now()
    WHERE id = :trade_id
      AND user_id = :user_id
      AND account_id = :account_id
      AND import_batch_id IS NULL
      AND source = 'MANUAL'
      AND status = 'ACTIVE'
    RETURNING *
    """
)

_TRADE_COLUMNS = (
    "ts_code", "stock_name", "trade_date", "trade_time", "side", "price", "quantity",
    "amount", "fee", "tax", "external_id", "reason", "plan", "market_context",
    "emotion_score", "confidence_score",
)


def insert_account_trade(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    values: dict[str, Any],
    source: str,
    fingerprint: str,
    import_batch_id: int | None = None,
) -> dict[str, Any]:
    """唯一 INSERT 写口。caller 传列值(_TRADE_COLUMNS)+ 写入意图(source/import_batch_id)。"""
    params: dict[str, Any] = {col: values.get(col) for col in _TRADE_COLUMNS}
    params.update(
        user_id=user_id,
        account_id=account_id,
        source=source,
        import_batch_id=import_batch_id,
        trade_fingerprint=fingerprint,
    )
    row = session.execute(_INSERT_TRADE_SQL, params).mappings().one()
    _finalize_trade_generation(
        session,
        user_id=user_id,
        account_id=account_id,
        data_as_of=row.get("trade_date"),
    )
    return dict(row)


def insert_account_trades_bulk(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    import_batch_id: int,
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Set-based import writer with the same columns and ACTIVE uniqueness as the single-row entry."""

    if not rows:
        return []
    result = session.execute(
        _INSERT_TRADES_BULK_SQL,
        {
            "user_id": user_id,
            "account_id": account_id,
            "import_batch_id": import_batch_id,
            "trades": json.dumps(rows, ensure_ascii=False, default=str),
        },
    ).mappings().all()
    _finalize_trade_generation(
        session,
        user_id=user_id,
        account_id=account_id,
        data_as_of=max(
            (row.get("trade_date") for row in rows if row.get("trade_date")),
            default=None,
        ),
    )
    return [dict(row) for row in result]


def revert_import_trade(session: Any, *, trade_id: int, user_id: int, account_id: int, batch_id: int) -> int:
    """导入回撤:ACTIVE→REVERTED 状态流转(账本不删行);返回命中行数(0=已撤/不匹配)。"""
    result = session.execute(
        _REVERT_IMPORT_TRADE_SQL,
        {"trade_id": int(trade_id), "user_id": user_id, "account_id": account_id, "batch_id": batch_id},
    )
    matched = int(result.rowcount or 0)
    if matched:
        _finalize_trade_generation(
            session,
            user_id=user_id,
            account_id=account_id,
            data_as_of=None,
        )
    return matched


def revert_manual_trade(
    session: Any,
    *,
    trade_id: int,
    user_id: int,
    account_id: int,
    reason: str,
) -> dict[str, Any] | None:
    """Soft-revert one ACTIVE manual trade and return the transitioned row."""

    row = session.execute(
        _REVERT_MANUAL_TRADE_SQL,
        {
            "trade_id": int(trade_id),
            "user_id": int(user_id),
            "account_id": int(account_id),
            "reason": reason,
        },
    ).mappings().one_or_none()
    if row is not None:
        _finalize_trade_generation(
            session,
            user_id=user_id,
            account_id=account_id,
            data_as_of=row.get("trade_date"),
        )
    return dict(row) if row is not None else None


def _finalize_trade_generation(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    data_as_of: Any,
) -> None:
    finalize_input_generation_in_session(
        session,
        domain=ACCOUNT_TRADES_DOMAIN,
        scope_key=account_input_scope(user_id, account_id),
        data_as_of=data_as_of,
    )
