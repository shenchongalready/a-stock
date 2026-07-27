from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text

from src.services.shared.ts_code import code_to_ts_code
from src.infrastructure.postgres import fetch_all, fetch_one, fetch_one_returning, fetch_page, session_scope
from src.infrastructure.sql_identifiers import require_column
from src.services.account.account_workspace_service import assert_account_owned, replay_account_trade_effects
from src.services.stock.stock_metadata_service import get_stock_name


TRADE_PLAN_DIRECTIONS = {"BUY", "SELL", "ADD", "REDUCE"}
TRADE_PLAN_STATUSES = {"DRAFT", "ACTIVE", "QUEUED", "FILLED", "EXPIRED", "ABANDONED"}
TRADE_PLAN_CREATE_STATUSES = {"DRAFT", "ACTIVE"}
TRADE_PLAN_STATUS_TRANSITIONS = {
    "DRAFT": {"ACTIVE", "ABANDONED"},
    "ACTIVE": {"QUEUED", "EXPIRED", "ABANDONED"},
    "QUEUED": {"EXPIRED", "ABANDONED"},
    "FILLED": set(),
    "EXPIRED": set(),
    "ABANDONED": set(),
}
TRADE_PLAN_PATCH_COLUMNS = {
    "status",
    "plan_price",
    "position_pct",
    "position_shares",
    "stop_loss_price",
    "take_profit_price",
    "valid_until",
    "rationale",
}


def _normalize_ts_code(ts_code: str) -> str:
    value = (ts_code or "").strip().upper()
    if not value:
        raise ValueError("ts_code is required")
    return code_to_ts_code(value)  # ST-2 R3(案 B):用户 API 裸码补后缀


def _upper(value: Any) -> str:
    return str(value or "").strip().upper()


def _json_param(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def _business_date(value: Any, *, field: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a valid date") from exc


def _decimal(value: Any, *, field: str) -> Decimal:
    try:
        normalized = Decimal(str(value))
    except Exception as exc:  # noqa: BLE001 - normalized as one public validation error
        raise ValueError(f"{field} must be numeric") from exc
    if not normalized.is_finite():
        raise ValueError(f"{field} must be finite")
    return normalized


def _expected_trade_side(direction: Any) -> str | None:
    normalized = _upper(direction)
    if normalized in {"BUY", "ADD"}:
        return "BUY"
    if normalized in {"SELL", "REDUCE"}:
        return "SELL"
    return None


def _validate_trade_link(plan: dict[str, Any], trade: dict[str, Any]) -> int:
    plan_user_id = plan.get("user_id")
    trade_user_id = trade.get("user_id")
    if plan_user_id is None or trade_user_id is None or int(trade_user_id) != int(plan_user_id):
        raise ValueError("trade and plan must have the same owner")
    trade_account_id = trade.get("account_id")
    if trade_account_id is None:
        raise ValueError("trade account_id is required")
    plan_account_id = plan.get("account_id")
    if plan_account_id is not None and int(plan_account_id) != int(trade_account_id):
        raise ValueError("trade and plan must use the same account")
    if _upper(trade.get("ts_code")) != _upper(plan.get("ts_code")):
        raise ValueError("trade and plan must use the same ts_code")
    expected_side = _expected_trade_side(plan.get("direction"))
    if expected_side is None or _upper(trade.get("side")) != expected_side:
        raise ValueError("trade side does not match plan direction")
    if _upper(trade.get("status")) != "ACTIVE":
        raise ValueError("trade must be ACTIVE")
    quantity = _decimal(trade.get("quantity"), field="trade quantity")
    if quantity <= 0:
        raise ValueError("trade quantity must be positive")
    trade_date = _business_date(trade.get("trade_date"), field="trade_date")
    created_date = _business_date(plan.get("created_at"), field="plan created_at")
    if trade_date < created_date:
        raise ValueError("trade_date cannot be earlier than the plan creation date")
    valid_until = plan.get("valid_until")
    if valid_until is not None and trade_date > _business_date(valid_until, field="valid_until"):
        raise ValueError("trade_date cannot be later than valid_until")
    return int(trade_account_id)


def _linked_fills_realized_pnl(trades: list[dict[str, Any]]) -> tuple[Decimal, Decimal | None]:
    linked_ids = {str(row.get("id")) for row in trades if row.get("_is_plan_fill")}
    effects = replay_account_trade_effects(trades)
    matched = [effect for effect in effects if str(effect.get("trade_id")) in linked_ids]
    if len(matched) != len(linked_ids):
        raise ValueError("account replay did not produce every linked trade")
    pnl = sum((Decimal(str(item.get("realized_pnl_delta") or "0")) for item in matched), Decimal("0"))
    basis = sum(
        (
            Decimal(str(item.get("avg_cost_before") or "0"))
            * Decimal(str(item.get("closed_quantity") or "0"))
            for item in matched
        ),
        Decimal("0"),
    )
    return pnl, pnl / basis if basis else None


def _source_report_for_user(user_id: int, report_id: int) -> dict[str, Any]:
    """BE-018(2026-07-16·裁定=方案 B):采纳源统一 report_documents.id——原查 reports.id
    使纯新体系报告(legacy_report_id=null·reports 无行)采纳彻底断。
    继承供给:citations/confidence/audit_id/external_audit_id/account_id 直供(044 列);
    legacy_report_id 非空 → 回查 reports 一次补 family_id/portfolio_id(过渡);
    legacy null(纯新)→ 两字段 None(终态·legacy scope 退役先例)。"""
    report = fetch_one(
        """
        SELECT *
        FROM report_documents
        WHERE id = :report_id
          AND (user_id = :user_id OR user_id IS NULL)
          AND status <> 'RETRACTED'  -- 钉子1:退役报告不可作决策计划源(走既有 not-found)
        LIMIT 1
        """,
        {"report_id": int(report_id), "user_id": int(user_id)},
    )
    if report is None:
        raise LookupError(f"report {report_id} not found")
    report = dict(report)
    legacy_id = report.get("legacy_report_id")
    # tenant-ok: rid=已过 user 门的 documents 行自带的 legacy_report_id(影子指针·非用户输入),
    # 权限已在 documents 层判定;此回查仅取 family/portfolio 两个 scope 字段(过渡继承)
    legacy_row = (
        fetch_one("SELECT family_id, portfolio_id FROM reports WHERE id = :rid", {"rid": int(legacy_id)})
        if legacy_id is not None
        else None
    )
    report["family_id"] = (legacy_row or {}).get("family_id")
    report["portfolio_id"] = (legacy_row or {}).get("portfolio_id")
    return report


def _resolve_source_document_id(user_id: int, legacy_report_id: int) -> int:
    """BE-018 ③兼容窗:前端旧缓存的 reports.id 经显式 source_legacy_report_id 字段进——
    按 legacy_report_id 影子映射取 documents.id(写入归一)。★不做两段猜查:id_collisions=8
    (documents.id 与别家 reports.id 同值双行)·猜必错;无影子(系统报告/不存在)=404 诚实。"""
    row = fetch_one(
        """
        SELECT id
        FROM report_documents
        WHERE legacy_report_id = :legacy_id
          AND (user_id = :user_id OR user_id IS NULL)
          AND status <> 'RETRACTED'
        LIMIT 1
        """,
        {"legacy_id": int(legacy_report_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError(f"report {legacy_report_id} not found")
    return int(row["id"])


def create_trade_plan(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    ts_code = _normalize_ts_code(str(payload.get("ts_code") or ""))
    direction = _upper(payload.get("direction"))
    if direction not in TRADE_PLAN_DIRECTIONS:
        raise ValueError(f"unsupported trade plan direction: {direction}")
    # BE-018 ③:双字段兼容窗——source_report_id 恒 report_documents.id;source_legacy_report_id
    # (可选)承接前端旧缓存的 reports.id(经影子映射归一);二选一必填·都传=冲突(route 层
    # Pydantic 校验先拦 422·此处服务层同判兜底);写入恒存 documents.id。
    report_id = payload.get("source_report_id")
    legacy_report_id = payload.get("source_legacy_report_id")
    if report_id is not None and legacy_report_id is not None:
        raise ValueError("source_report_id and source_legacy_report_id are mutually exclusive")
    if report_id is None and legacy_report_id is None:
        raise ValueError("source_report_id is required")
    if report_id is None:
        report_id = _resolve_source_document_id(user_id, int(legacy_report_id))
    report = _source_report_for_user(user_id, int(report_id))
    status = _upper(payload.get("status") or "DRAFT")
    if status not in TRADE_PLAN_CREATE_STATUSES:
        raise ValueError(f"trade plan creation status must be one of {sorted(TRADE_PLAN_CREATE_STATUSES)}")
    report_subject = report.get("subject_ts_code")
    if report_subject and _normalize_ts_code(str(report_subject)) != ts_code:
        raise ValueError("source report subject_ts_code does not match trade plan ts_code")
    # BE-018 回炉(B-P2-01 实例):route model_dump 后键恒在值 None → dict.get default 永不
    # 生效=继承 source 失效(真核 FAIL:account_id 未继承)。service 层 None-coalesce(不动
    # route model_dump·避免影响 create 其他字段);传真值=用户胜。
    account_id = payload.get("account_id")
    if account_id is None:
        account_id = report.get("account_id")
    if account_id is not None:
        assert_account_owned(user_id=int(user_id), account_id=int(account_id))
    portfolio_id = payload.get("portfolio_id")
    if portfolio_id is None:
        portfolio_id = report.get("portfolio_id")
    confidence = payload.get("confidence")
    if confidence is None:
        confidence = report.get("confidence")

    row = fetch_one_returning(
        """
        INSERT INTO trade_plans (
            family_id, user_id, account_id, portfolio_id, ts_code, stock_name, direction,
            source_report_id, source_recommendation_id, audit_id, external_audit_id,
            citations, confidence, plan_price, position_pct, position_shares,
            stop_loss_price, take_profit_price, valid_until, rationale, status
        )
        VALUES (
            :family_id, :user_id, :account_id, :portfolio_id, :ts_code, :stock_name, :direction,
            :source_report_id, :source_recommendation_id, :audit_id, :external_audit_id,
            CAST(:citations AS json), :confidence, :plan_price, :position_pct, :position_shares,
            :stop_loss_price, :take_profit_price, :valid_until, :rationale, :status
        )
        RETURNING *
        """,
        {
            "family_id": report.get("family_id") or payload.get("family_id"),
            "user_id": user_id,
            "account_id": account_id,
            "portfolio_id": portfolio_id,
            "ts_code": ts_code,
            "stock_name": payload.get("stock_name") or get_stock_name(ts_code),
            "direction": direction,
            "source_report_id": int(report_id),
            "source_recommendation_id": payload.get("source_recommendation_id"),
            "audit_id": payload.get("audit_id") or report.get("audit_id"),
            "external_audit_id": payload.get("external_audit_id") or report.get("external_audit_id"),
            "citations": _json_param(payload.get("citations") or report.get("citations")),
            "confidence": confidence,
            "plan_price": payload.get("plan_price"),
            "position_pct": payload.get("position_pct"),
            "position_shares": payload.get("position_shares"),
            "stop_loss_price": payload.get("stop_loss_price"),
            "take_profit_price": payload.get("take_profit_price"),
            "valid_until": payload.get("valid_until"),
            "rationale": payload.get("rationale"),
            "status": status,
        },
    )
    # B-4 小刀2:DECIDED 挂 plan 离开 DRAFT(确认时点)——非草稿创建即确认;草稿建了又删不推进
    if status != "DRAFT":
        from src.services.watchlist_stage_service import advance_stage_safely

        advance_stage_safely(user_id, ts_code, "DECIDED", hook="create_trade_plan")
    return row or {}


def list_trade_plans(
    user_id: int,
    *,
    status: str | None = None,
    ts_code: str | None = None,
    portfolio_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    where = ["user_id = :user_id"]
    params: dict[str, Any] = {"user_id": int(user_id)}
    if status:
        where.append("status = :status")
        params["status"] = _upper(status)
    if ts_code:
        where.append("ts_code = :ts_code")
        params["ts_code"] = _normalize_ts_code(ts_code)
    if portfolio_id is not None:
        where.append("portfolio_id = :portfolio_id")
        params["portfolio_id"] = int(portfolio_id)
    where_sql = " AND ".join(where)
    return fetch_page(
        f"SELECT * FROM trade_plans WHERE {where_sql} ORDER BY id DESC LIMIT :limit OFFSET :offset",
        f"SELECT COUNT(*) FROM trade_plans WHERE {where_sql}",
        params,
        limit=limit,
        offset=offset,
        max_limit=200,
    )


def get_trade_plan(user_id: int, plan_id: int) -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT tp.*, rd.title AS source_report_title, rd.report_type AS source_report_type
        FROM trade_plans tp
        LEFT JOIN report_documents rd ON rd.id = tp.source_report_id
        WHERE tp.id = :plan_id AND tp.user_id = :user_id
        LIMIT 1
        """,
        {"plan_id": int(plan_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError(f"trade plan {plan_id} not found")
    return row


def update_trade_plan(user_id: int, plan_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    updates = {key: value for key, value in patch.items() if key in TRADE_PLAN_PATCH_COLUMNS and value is not None}
    if not updates:
        return get_trade_plan(user_id, plan_id)
    if "status" in updates:
        updates["status"] = _upper(updates["status"])
        if updates["status"] not in TRADE_PLAN_STATUSES:
            raise ValueError(f"unsupported trade plan status: {updates['status']}")
    set_parts: list[str] = []
    params: dict[str, Any] = {"plan_id": int(plan_id), "user_id": int(user_id)}
    for idx, (column, value) in enumerate(updates.items()):
        safe_column = require_column("trade_plans", column)
        key = f"value_{idx}"
        set_parts.append(f"{safe_column} = :{key}")
        params[key] = value
    set_parts.append("updated_at = now()")
    with session_scope() as session:
        current_row = session.execute(
            text(
                """
                SELECT * FROM trade_plans
                WHERE id = :plan_id AND user_id = :user_id
                FOR UPDATE
                """
            ),
            {"plan_id": int(plan_id), "user_id": int(user_id)},
        ).mappings().one_or_none()
        if current_row is None:
            raise LookupError(f"trade plan {plan_id} not found")
        current = dict(current_row)
        if "status" in updates:
            current_status = _upper(current.get("status"))
            target_status = str(updates["status"])
            if target_status not in TRADE_PLAN_STATUS_TRANSITIONS.get(current_status, set()):
                raise ValueError(f"invalid trade plan status transition: {current_status} -> {target_status}")
        updated_row = session.execute(
            text(
                f"""
                UPDATE trade_plans
                SET {", ".join(set_parts)}
                WHERE id = :plan_id AND user_id = :user_id
                RETURNING *
                """
            ),
            params,
        ).mappings().one_or_none()
        if updated_row is None:
            raise LookupError(f"trade plan {plan_id} not found")
        row = dict(updated_row)
    # B-4 小刀2:status 更新且离开 DRAFT(确认时点)→ DECIDED(forward-only 幂等·重复无害)
    if updates.get("status") and str(row.get("status") or "").upper() != "DRAFT":
        from src.services.watchlist_stage_service import advance_stage_safely

        advance_stage_safely(user_id, row.get("ts_code"), "DECIDED", hook="update_trade_plan")
    return row


def link_trade(user_id: int, plan_id: int, trade_id: int) -> dict[str, Any]:
    with session_scope() as session:
        locked_plan = session.execute(
            text(
                """
                SELECT * FROM trade_plans
                WHERE id = :plan_id AND user_id = :user_id
                FOR UPDATE
                """
            ),
            {"plan_id": int(plan_id), "user_id": int(user_id)},
        ).mappings().one_or_none()
        if locked_plan is None:
            raise LookupError(f"trade plan {plan_id} not found")
        plan = dict(locked_plan)

        locked_trade = session.execute(
            text(
                """
                SELECT * FROM account_trades
                WHERE id = :trade_id AND user_id = :user_id
                FOR UPDATE
                """
            ),
            {"trade_id": int(trade_id), "user_id": int(user_id)},
        ).mappings().one_or_none()
        if locked_trade is None:
            raise LookupError(f"trade {trade_id} not found")
        trade = dict(locked_trade)

        fill_rows = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT plan_id, trade_id
                    FROM trade_plan_fills
                    WHERE plan_id = :plan_id OR trade_id = :trade_id
                    ORDER BY plan_id, trade_id
                    FOR UPDATE
                    """
                ),
                {"plan_id": int(plan_id), "trade_id": int(trade_id)},
            ).mappings().all()
        ]
        existing = next((row for row in fill_rows if int(row["trade_id"]) == int(trade_id)), None)
        if existing is not None:
            if int(existing["plan_id"]) != int(plan_id):
                raise ValueError("trade is already linked to another trade plan")
            return plan

        current_status = _upper(plan.get("status"))
        if current_status not in {"ACTIVE", "QUEUED"}:
            raise ValueError("only ACTIVE or QUEUED trade plans can link a new trade")
        account_id = _validate_trade_link(plan, trade)
        if plan.get("account_id") is None and fill_rows:
            raise ValueError("an account-less plan can only be claimed by its first fill")

        session.execute(
            text(
                """
                INSERT INTO trade_plan_fills (plan_id, trade_id)
                VALUES (:plan_id, :trade_id)
                """
            ),
            {"plan_id": int(plan_id), "trade_id": int(trade_id)},
        )
        aggregate = session.execute(
            text(
                """
                WITH fill_stats AS (
                    SELECT SUM(t.quantity) AS filled_shares,
                           COUNT(*)::integer AS fill_count,
                           SUM(t.price * t.quantity) / NULLIF(SUM(t.quantity), 0) AS filled_price
                    FROM trade_plan_fills f
                    JOIN account_trades t ON t.id = f.trade_id
                    WHERE f.plan_id = :plan_id
                      AND t.user_id = :user_id
                ), latest_fill AS (
                    SELECT t.id AS linked_trade_id,
                           t.trade_date::timestamp + COALESCE(t.trade_time, TIME '00:00') AS filled_at
                    FROM trade_plan_fills f
                    JOIN account_trades t ON t.id = f.trade_id
                    WHERE f.plan_id = :plan_id
                      AND t.user_id = :user_id
                    ORDER BY t.trade_date DESC,
                             COALESCE(t.trade_time, TIME '00:00') DESC,
                             t.id DESC
                    LIMIT 1
                )
                SELECT fill_stats.*, latest_fill.linked_trade_id, latest_fill.filled_at
                FROM fill_stats CROSS JOIN latest_fill
                """
            ),
            {"plan_id": int(plan_id), "user_id": int(user_id)},
        ).mappings().one()
        aggregate = dict(aggregate)

        account_trades = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT t.*, (f.trade_id IS NOT NULL) AS _is_plan_fill
                    FROM account_trades t
                    LEFT JOIN trade_plan_fills f
                      ON f.trade_id = t.id AND f.plan_id = :plan_id
                    WHERE t.user_id = :user_id
                      AND t.account_id = :account_id
                      AND t.ts_code = :ts_code
                      AND t.status = 'ACTIVE'
                    ORDER BY t.trade_date, t.trade_time NULLS FIRST, t.id
                    """
                ),
                {
                    "plan_id": int(plan_id),
                    "user_id": int(user_id),
                    "account_id": account_id,
                    "ts_code": str(plan["ts_code"]),
                },
            ).mappings().all()
        ]
        realized_pnl, realized_pnl_ratio = _linked_fills_realized_pnl(account_trades)
        filled_shares = _decimal(aggregate.get("filled_shares"), field="filled_shares")
        target_shares = plan.get("position_shares")
        completed = target_shares is None or _decimal(target_shares, field="position_shares") <= filled_shares
        status = "FILLED" if completed else "QUEUED"
        updated = session.execute(
            text(
                """
                UPDATE trade_plans
                SET account_id = :account_id,
                    linked_trade_id = :linked_trade_id,
                    filled_at = :filled_at,
                    filled_price = :filled_price,
                    filled_shares = :filled_shares,
                    fill_count = :fill_count,
                    realized_pnl = :realized_pnl,
                    realized_pnl_ratio = :realized_pnl_ratio,
                    status = :status,
                    updated_at = now()
                WHERE id = :plan_id AND user_id = :user_id
                RETURNING *
                """
            ),
            {
                "account_id": account_id,
                "linked_trade_id": int(aggregate["linked_trade_id"]),
                "filled_at": aggregate["filled_at"],
                "filled_price": aggregate["filled_price"],
                "filled_shares": filled_shares,
                "fill_count": int(aggregate["fill_count"]),
                "realized_pnl": realized_pnl,
                "realized_pnl_ratio": realized_pnl_ratio,
                "status": status,
                "plan_id": int(plan_id),
                "user_id": int(user_id),
            },
        ).mappings().one_or_none()
        if updated is None:
            raise RuntimeError(f"trade plan {plan_id} disappeared while linking trade")
        return dict(updated)


def decision_journal(
    user_id: int,
    *,
    ts_code: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    where = ["user_id = :user_id"]
    params: dict[str, Any] = {"user_id": int(user_id)}
    if ts_code:
        where.append("ts_code = :ts_code")
        params["ts_code"] = _normalize_ts_code(ts_code)
    if start_date:
        where.append("created_at >= CAST(:start_date AS timestamp)")
        params["start_date"] = start_date
    if end_date:
        where.append("created_at < CAST(:end_date AS timestamp) + INTERVAL '1 day'")
        params["end_date"] = end_date
    where_sql = " AND ".join(where)
    summary = fetch_one(
        f"""
        SELECT
            COUNT(*) AS total_plans,
            COUNT(*) FILTER (WHERE status = 'FILLED') AS filled_plans,
            COUNT(*) FILTER (WHERE status = 'FILLED' AND COALESCE(realized_pnl, 0) > 0) AS profitable_filled_plans,
            AVG(realized_pnl) FILTER (WHERE status = 'FILLED') AS avg_realized_pnl,
            SUM(realized_pnl) FILTER (WHERE status = 'FILLED') AS total_realized_pnl
        FROM trade_plans
        WHERE {where_sql}
        """,
        params,
    ) or {}
    total = int(summary.get("total_plans") or 0)
    filled = int(summary.get("filled_plans") or 0)
    profitable = int(summary.get("profitable_filled_plans") or 0)
    by_symbol = fetch_all(
        f"""
        SELECT ts_code, MAX(stock_name) AS stock_name, COUNT(*) AS total_plans,
               COUNT(*) FILTER (WHERE status = 'FILLED') AS filled_plans,
               COUNT(*) FILTER (WHERE status = 'FILLED' AND COALESCE(realized_pnl, 0) > 0) AS profitable_filled_plans,
               SUM(realized_pnl) AS total_realized_pnl
        FROM trade_plans
        WHERE {where_sql}
        GROUP BY ts_code
        ORDER BY total_plans DESC, ts_code
        LIMIT 100
        """,
        params,
    )
    recent = fetch_all(
        f"""
        SELECT *
        FROM trade_plans
        WHERE {where_sql}
        ORDER BY created_at DESC, id DESC
        LIMIT 50
        """,
        params,
    )
    adoption_rate = float(filled / total) if total else None
    return {
        "summary": {
            **summary,
            "advice_win_rate": float(profitable / filled) if filled else None,
            "adoption_rate": adoption_rate,
        },
        # compliance = 采纳率(已填/总计):用户是否按计划执行,与 adoption_rate 同值、置顶便于合规视图消费。
        "compliance": adoption_rate,
        "by_symbol": by_symbol,
        # 逐条裁决:从 realized_pnl_ratio 诚实分档(>0 win / <0 loss / =0 flat / null pending),不造 sub 副行。
        "recent": [{**row, "verdict": _verdict(row.get("realized_pnl_ratio"))} for row in recent],
    }


def _verdict(realized_pnl_ratio: Any) -> str:
    """从已实现盈亏比诚实分档;None(未平仓/未回填)→ pending,不臆造胜负。"""
    if realized_pnl_ratio is None:
        return "pending"
    try:
        ratio = float(realized_pnl_ratio)
    except (TypeError, ValueError):
        return "pending"
    if ratio > 0:
        return "win"
    if ratio < 0:
        return "loss"
    return "flat"
