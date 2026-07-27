"""B-3 action_queue 多生产者 · REPORT_DONE / EVENT_HIT / REVIEW_* (spec §三 B-3 定稿+补丁①-⑥)。

幂等恒走 `ON CONFLICT (user_id, source_type, source_id) DO NOTHING`(迁移 083 唯一键):
- REPORT_DONE:save_report 成功 hook,仅个股研判类(REPORT_KIND_ALLOW 白名单·③ 排除盘前简报/周度复盘噪声)。
- EVENT_HIT:事件影响落库后,每个命中 ts_code 扇出到 持有(account_positions ACTIVE) ∪ 关注
  (watchlist status ACTIVE 且 stage != 'ARCHIVED'·⑤)的 user(去重);⑥ priority 静态映射 高/中/低→50/100/150。
- REVIEW_*:① trigger_kind 折进 source_type ∈ {REVIEW_EXPIRED,REVIEW_T1,REVIEW_T3,REVIEW_T5,REVIEW_STOP}
  (source_id=trade_plan_id 保 BIGINT)——同 plan 多触发各一行互不吞、同 trigger 重跑 DO NOTHING;
  v1 触发=日调度扫过 valid_until 的已成交 plans(REVIEW_EXPIRED);T+N/止损止盈由 B-5 调同一 producer(唯一入口)。
生产者失败不打挂上游写入(hook 处 best-effort);K-3 分组查询在 alert_rule/queue.py。
"""
from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, fetch_one_returning

logger = logging.getLogger(__name__)

# ③ REPORT_DONE 白名单:仅个股研判类产待办;例行(盘前简报/周度复盘)已在今日页首屏、再进待办=噪声
REPORT_KIND_ALLOW = {"stock_analysis"}

# ⑥ EVENT_HIT priority 静态映射(高/中/低→50/100/150·缺省中档 100);兼容 impact_level 与中英文级别词
EVENT_PRIORITY_MAP = {
    "direct": 50, "high": 50, "高": 50,
    "secondary": 100, "medium": 100, "中": 100,
    "weak": 150, "low": 150, "低": 150,
}
EVENT_PRIORITY_DEFAULT = 100

# ① REVIEW trigger_kind → source_type(折进 source_type·source_id=plan_id 不变)
REVIEW_TRIGGER_SOURCE_TYPES = {
    "expired": "REVIEW_EXPIRED",
    "t1": "REVIEW_T1",
    "t3": "REVIEW_T3",
    "t5": "REVIEW_T5",
    "stop": "REVIEW_STOP",
}


def _report_compensation_sql() -> str:  # tenant-ok: scheduler scans all users, then inserts only each report's user_id.
    return """WITH candidates AS MATERIALIZED (SELECT report.id, report.family_id, report.user_id, report.account_id, report.subject_ts_code FROM reports AS report
 WHERE report.report_type = 'stock_analysis' AND report.id IS NOT NULL AND report.user_id IS NOT NULL AND NULLIF(BTRIM(report.subject_ts_code), '') IS NOT NULL AND UPPER(report.status) NOT IN ('FAILED', 'RETRACTED') AND NOT EXISTS (SELECT 1 FROM action_queue AS action WHERE action.user_id = report.user_id AND action.source_type = 'REPORT_DONE' AND action.source_id = report.id) ORDER BY report.id ASC LIMIT :limit),
inserted AS (INSERT INTO action_queue (family_id, user_id, account_id, ts_code, source_type, source_id, action, priority, payload, due_at)
 SELECT family_id, user_id, account_id, UPPER(BTRIM(subject_ts_code)), 'REPORT_DONE', id, 'REVIEW_REPORT', 100, json_build_object('report_id', id), now() FROM candidates WHERE TRUE ON CONFLICT (user_id, source_type, source_id) DO NOTHING RETURNING id)
SELECT (SELECT COUNT(*) FROM candidates)::integer AS scanned, (SELECT COUNT(*) FROM inserted)::integer AS created"""


def _event_compensation_sql() -> str:  # tenant-ok: scheduler pairs global impacts only to each relevant user_id.
    return """WITH recent_impacts AS MATERIALIZED (SELECT impact.id, impact.event_id, UPPER(BTRIM(impact.ts_code)) AS ts_code, impact.stock_name, impact.impact_level FROM event_stock_impacts AS impact
 WHERE impact.created_at >= now() - INTERVAL '7 days' AND impact.created_at <= now() AND (impact.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED' AND COALESCE(impact.metadata->>'mapping_status', '') IN ('', 'ACTIVE') AND ((impact.metadata->'hint_only') IS DISTINCT FROM 'true'::jsonb OR (impact.metadata->'severity_qualified') = 'true'::jsonb)),
relevant_users AS (SELECT position.user_id, UPPER(BTRIM(position.ts_code)) AS ts_code FROM account_positions AS position WHERE position.status = 'ACTIVE' AND position.quantity > 0 AND position.user_id IS NOT NULL UNION SELECT watched.user_id, UPPER(BTRIM(watched.ts_code)) AS ts_code FROM watchlist AS watched WHERE watched.status = 'ACTIVE' AND watched.stage != 'ARCHIVED' AND watched.user_id IS NOT NULL),
candidates AS MATERIALIZED (SELECT impact.id, impact.event_id, impact.ts_code, impact.stock_name, impact.impact_level, related.user_id FROM recent_impacts AS impact JOIN relevant_users AS related ON related.ts_code = impact.ts_code WHERE NOT EXISTS (SELECT 1 FROM action_queue AS action WHERE action.user_id = related.user_id AND action.source_type = 'EVENT_HIT' AND action.source_id = impact.id) ORDER BY impact.id ASC, related.user_id ASC LIMIT :limit),
inserted AS (INSERT INTO action_queue (user_id, ts_code, stock_name, source_type, source_id, action, priority, payload, due_at) SELECT user_id, ts_code, stock_name, 'EVENT_HIT', id, '待重估', CASE WHEN LOWER(BTRIM(COALESCE(impact_level, ''))) IN ('direct', 'high', '高') THEN 50 WHEN LOWER(BTRIM(COALESCE(impact_level, ''))) IN ('weak', 'low', '低') THEN 150 ELSE 100 END, json_build_object('event_id', event_id), now() FROM candidates WHERE TRUE ON CONFLICT (user_id, source_type, source_id) DO NOTHING RETURNING id)
SELECT (SELECT COUNT(*) FROM candidates)::integer AS scanned, (SELECT COUNT(*) FROM inserted)::integer AS created"""


# 修复车D ST-3:全库唯一 action_queue INSERT 语句(alert 域两写点并入·闭集测钉)
_ENQUEUE_ACTION_SQL = """
    INSERT INTO action_queue (
        family_id, user_id, account_id, portfolio_id, ts_code, stock_name,
        source_type, source_id, action, priority, payload, due_at
    )
    VALUES (
        :family_id, :user_id, :account_id, :portfolio_id, :ts_code, :stock_name,
        :source_type, :source_id, :action, :priority, CAST(:payload AS json), now()
    )
    ON CONFLICT (user_id, source_type, source_id) DO NOTHING
    RETURNING *
"""


def enqueue_action(
    *,
    user_id: int,
    source_type: str,
    source_id: int,
    ts_code: str,
    action: str,
    priority: int = 100,
    payload: dict[str, Any] | None = None,
    stock_name: str | None = None,
    family_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    session: Any | None = None,
) -> dict[str, Any] | None:
    """统一入队:幂等键 (user_id, source_type, source_id);已存在 → None(DO NOTHING·不覆盖)。
    修复车D ST-3 扩参:portfolio_id(alert 域列保真·其余生产者恒 None=原省列默认 NULL)、
    session(alert 触发链 trigger+action 同事务原子·传入即用调用方事务,不自开 session)。"""
    params = {
        "family_id": family_id,
        "user_id": int(user_id),
        "account_id": account_id,
        "portfolio_id": portfolio_id,
        "ts_code": str(ts_code or "").upper(),
        "stock_name": stock_name,
        "source_type": source_type,
        "source_id": int(source_id),
        "action": action,
        "priority": int(priority),
        "payload": json.dumps(payload or {}, ensure_ascii=False, default=str),
    }
    if session is not None:
        row = session.execute(text(_ENQUEUE_ACTION_SQL), params).mappings().one_or_none()
        return dict(row) if row is not None else None
    return fetch_one_returning(_ENQUEUE_ACTION_SQL, params)


# ---------------------------------------------------------------------------
# REPORT_DONE
# ---------------------------------------------------------------------------


def produce_report_done(report: dict[str, Any]) -> dict[str, Any]:
    """save_report 成功 hook。仅白名单个股研判类;user/subject 缺 → 诚实 skip(不猜)。"""
    report_type = str(report.get("report_type") or "")
    if report_type not in REPORT_KIND_ALLOW:
        return {"skipped": True, "reason": "report_kind_not_allowed", "report_type": report_type}
    user_id = report.get("user_id")
    ts_code = report.get("subject_ts_code")
    report_id = report.get("id")
    if not user_id or not ts_code or not report_id:
        return {"skipped": True, "reason": "missing user_id/subject_ts_code/report_id"}
    row = enqueue_action(
        user_id=int(user_id),
        source_type="REPORT_DONE",
        source_id=int(report_id),
        ts_code=str(ts_code),
        action="REVIEW_REPORT",
        payload={"report_id": int(report_id)},
        stock_name=report.get("stock_name"),
        family_id=report.get("family_id"),
        account_id=report.get("account_id"),
    )
    return {"created": row is not None, "source_id": int(report_id)}


# ---------------------------------------------------------------------------
# EVENT_HIT(⑤ 扇出口径 + ⑥ priority)
# ---------------------------------------------------------------------------


def _users_watching_or_holding(ts_code: str) -> list[int]:
    """持有(ACTIVE 持仓) ∪ 关注(watchlist ACTIVE 且 stage != 'ARCHIVED'·⑤)的 user,UNION 去重。"""
    rows = fetch_all(
        # tenant-ok: 系统生产者按设计跨用户扇出(事件命中 → 关心该标的的每个用户各得一条待办)。
        """
        SELECT user_id FROM account_positions
        WHERE ts_code = :ts_code AND status = 'ACTIVE' AND quantity > 0 AND user_id IS NOT NULL
        UNION
        SELECT user_id FROM watchlist
        WHERE ts_code = :ts_code AND status = 'ACTIVE' AND stage != 'ARCHIVED' AND user_id IS NOT NULL
        """,
        {"ts_code": str(ts_code or "").upper()},
    )
    return sorted({int(r["user_id"]) for r in rows})


def event_priority(impact_level: str | None) -> int:
    return EVENT_PRIORITY_MAP.get(str(impact_level or "").strip().lower(), EVENT_PRIORITY_DEFAULT)


def produce_event_hits(
    *,
    event_impact_id: int,
    event_id: str,
    ts_code: str,
    impact_level: str | None = None,
    stock_name: str | None = None,
) -> dict[str, Any]:
    """事件影响落库后扇出:每个关心 ts_code 的用户各一条(幂等键含 user_id·迁移 083 前提)。"""
    users = _users_watching_or_holding(ts_code)
    created = 0
    for user_id in users:
        row = enqueue_action(
            user_id=user_id,
            source_type="EVENT_HIT",
            source_id=int(event_impact_id),
            ts_code=ts_code,
            action="待重估",
            priority=event_priority(impact_level),
            payload={"event_id": event_id},
            stock_name=stock_name,
        )
        if row is not None:
            created += 1
    return {"fanout_users": len(users), "created": created}


def compensate_action_queue(*, report_limit: int = 500, event_limit: int = 1000) -> dict[str, Any]:
    """Bounded, idempotent repair of missing after-commit REPORT_DONE/EVENT_HIT hooks."""
    return {"reports": _compensation_counts(_report_compensation_sql(), report_limit), "events": _compensation_counts(_event_compensation_sql(), event_limit)}


def _compensation_counts(sql: str, limit: int) -> dict[str, int]:
    if (row := fetch_one_returning(sql, {"limit": max(int(limit), 1)})) is None:
        raise RuntimeError("action queue compensation returned no summary")
    return {"scanned": int(row["scanned"]), "created": int(row["created"])}


# ---------------------------------------------------------------------------
# REVIEW_*(① 计划×触发类型粒度)
# ---------------------------------------------------------------------------


def produce_review_due(
    *,
    user_id: int,
    trade_plan_id: int,
    ts_code: str,
    trigger_kind: str,
    reason: str,
    stock_name: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """待复盘唯一入口(v1 过期扫描与 B-5 T+N/止损止盈都走这)。trigger_kind 折进 source_type(①)。

    extra(B-5·加法):评估元数据折进 payload(eval_anchor/anchor_price_source/eval_price_date/ret…)。"""
    source_type = REVIEW_TRIGGER_SOURCE_TYPES.get(str(trigger_kind or "").strip().lower())
    if not source_type:
        raise ValueError(f"unknown review trigger_kind: {trigger_kind!r} (allowed: {sorted(REVIEW_TRIGGER_SOURCE_TYPES)})")
    row = enqueue_action(
        user_id=int(user_id),
        source_type=source_type,
        source_id=int(trade_plan_id),
        ts_code=ts_code,
        action="待复盘",
        payload={"trade_plan_id": int(trade_plan_id), "reason": reason, **(extra or {})},
        stock_name=stock_name,
    )
    return {"created": row is not None, "source_type": source_type}


def scan_expired_trade_plans(*, limit: int = 500) -> dict[str, Any]:
    """到期状态推进 + REVIEW_EXPIRED 补偿。

    ACTIVE/QUEUED 先用状态 CAS 转 EXPIRED；FILLED 只产复盘、不改状态。复盘候选以
    action_queue 缺行为准，因此状态推进后入队失败也能在下一轮补偿，而不借用
    evaluated_at（该字段只属于 T+N 模拟评估）。
    """
    fetch_all(
        # tenant-ok: 系统扫描按设计跨用户；短 CTE 锁定后仍以旧状态作 CAS，避免并发覆盖。
        """
        WITH candidates AS (
            SELECT id
            FROM trade_plans
            WHERE status IN ('ACTIVE', 'QUEUED')
              AND valid_until IS NOT NULL AND valid_until < CURRENT_DATE
            ORDER BY valid_until ASC, id ASC
            LIMIT :limit
            FOR UPDATE SKIP LOCKED
        )
        UPDATE trade_plans AS plan
        SET status = 'EXPIRED', updated_at = now()
        FROM candidates
        WHERE plan.id = candidates.id
          AND plan.status IN ('ACTIVE', 'QUEUED')
        RETURNING plan.id
        """,
        {"limit": int(limit)},
    )
    rows = fetch_all(
        # tenant-ok:补偿扫描仍跨用户，但只给 plan 自身 user_id 产待办；单条有界查询。
        """
        SELECT plan.id, plan.user_id, plan.ts_code, plan.stock_name, plan.valid_until
        FROM trade_plans AS plan
        WHERE plan.status IN ('EXPIRED', 'FILLED')
          AND plan.valid_until IS NOT NULL AND plan.valid_until < CURRENT_DATE
          AND plan.user_id IS NOT NULL
          AND NOT EXISTS (
              SELECT 1
              FROM action_queue AS action
              WHERE action.user_id = plan.user_id
                AND action.source_type = 'REVIEW_EXPIRED'
                AND action.source_id = plan.id
          )
        ORDER BY plan.valid_until ASC, plan.id ASC
        LIMIT :limit
        """,
        {"limit": int(limit)},
    )
    created = 0
    for row in rows:
        out = produce_review_due(
            user_id=int(row["user_id"]),
            trade_plan_id=int(row["id"]),
            ts_code=str(row["ts_code"]),
            trigger_kind="expired",
            reason=f"计划有效期 {row.get('valid_until')} 已过、未复盘",
            stock_name=row.get("stock_name"),
        )
        if out.get("created"):
            created += 1
    return {"scanned": len(rows), "created": created}
