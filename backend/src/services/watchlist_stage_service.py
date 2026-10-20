"""B-4 状态回写(服务端事件驱动)· advance_watchlist_stage 唯一入口 + 当前态建仓/清仓检测。

spec §三 B-4 定稿+复核补丁:
- forward-only guard:生命周期序 CANDIDATE→VERIFYING→VERIFIED→DECIDED→HOLDING→ARCHIVED 只进不退,
  已 ≥target 幂等 no-op(防 out-of-order 回退);→ARCHIVED 走 archive_watchlist_item(uq 释放纪律)。
- 五转移(best-effort·失败吞异常但必 log+计数·小刀1):
  ③ VERIFYING=研判 enqueue 时(「已派活勿重复」互斥标记·失败不回退);VERIFIED=save_report(白名单);
  DECIDED=plan 离开 DRAFT(确认时点·小刀2·草稿不推进);HOLDING/ARCHIVED=当前态检测(补丁①两处:
  (a) account_trades 导入确认后 hook + (b) 盘后兜底扫自愈·都走同一入口·幂等)。
- 洞二·池外持仓:持有但不在 watchlist → 自动建行置 HOLDING(source='POSITION_SYNC';watchlist 无
  metadata 列 → bypass_funnel 语义由 source 承载 + note 说明,组合页/EVENT_HIT 扇出不漏票)。
- 洞一·复活路径:归档行 status='ARCHIVED' 出偏唯一 → 同票可再 batch 入池成新 CANDIDATE 行(B-2 已然)。
- fill 锚(B-5 联动):建仓时 auto-match 最新未链 open plan → 复用 decision_journal link_trade
  填 filled_at/filled_price/linked_trade_id(成交锚增补执行维度)。无迁移。
"""
from __future__ import annotations

import logging
from typing import Any

from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_one_returning
from src.services.ops.watchlist_service import archive_watchlist_item
from src.services.stock.stock_metadata_service import get_stock_name

logger = logging.getLogger(__name__)

STAGE_ORDER = {"CANDIDATE": 0, "VERIFYING": 1, "VERIFIED": 2, "DECIDED": 3, "HOLDING": 4, "ARCHIVED": 5}

# 小刀1:best-effort 必打点——进程级计数(悄悄不动查都没法查);兜底扫另有分类计数上报
STAGE_METRICS = {"advanced": 0, "noop": 0, "not_in_pool": 0, "hook_failed": 0, "cas_conflict": 0}

# Task creation immediately precedes VERIFYING; accept a fixed pre-stage sliver, while any active task blocks regardless of age.
_VERIFYING_TASK_LINK_LOOKBACK_SECONDS = 5 * 60
# tenant-ok: cross-owner repair; every fact is pinned to the row owner/canonical code.
_VERIFYING_TO_VERIFIED_SQL = """
WITH candidates AS MATERIALIZED (
    SELECT watched.id FROM watchlist AS watched
    WHERE watched.status = 'ACTIVE' AND watched.stage = 'VERIFYING'
      AND EXISTS (SELECT 1 FROM report_documents AS document
        WHERE document.user_id = watched.user_id
          AND UPPER(BTRIM(document.subject_ts_code)) = UPPER(BTRIM(watched.ts_code))
          AND document.report_type = 'stock_analysis' AND UPPER(document.status) <> 'RETRACTED' AND document.created_at >= COALESCE(watched.stage_changed_at, watched.updated_at, watched.created_at))
    ORDER BY watched.id ASC LIMIT :limit FOR UPDATE OF watched SKIP LOCKED
), updated AS (
    UPDATE watchlist AS watched SET stage = 'VERIFIED', stage_changed_at = now(), updated_at = now()
    FROM candidates WHERE watched.id = candidates.id
      AND watched.status = 'ACTIVE' AND watched.stage = 'VERIFYING' RETURNING watched.id
)
SELECT COUNT(*)::integer AS changed FROM updated
"""

# tenant-ok: cross-owner repair; every fact is pinned to the row owner/canonical code.
_VERIFYING_TO_CANDIDATE_SQL = """
WITH verifying AS MATERIALIZED (
    SELECT watched.id, watched.user_id, UPPER(BTRIM(watched.ts_code)) AS ts_code, COALESCE(watched.stage_changed_at, watched.updated_at, watched.created_at) AS stage_at
    FROM watchlist AS watched
    WHERE watched.status = 'ACTIVE' AND watched.stage = 'VERIFYING'
      AND NOT EXISTS (SELECT 1 FROM report_documents AS document WHERE document.user_id = watched.user_id
        AND UPPER(BTRIM(document.subject_ts_code)) = UPPER(BTRIM(watched.ts_code)) AND document.report_type = 'stock_analysis' AND UPPER(document.status) <> 'RETRACTED' AND document.created_at >= COALESCE(watched.stage_changed_at, watched.updated_at, watched.created_at))
), latest_tasks AS MATERIALIZED (
    SELECT DISTINCT ON (verifying.id) verifying.id AS watchlist_id, task.status
    FROM verifying JOIN task_runs AS task
      ON task.task_type = 'report.stock_analysis' AND task.created_by_user_id = verifying.user_id
     AND UPPER(BTRIM(COALESCE(task.payload->>'ts_code', ''))) = verifying.ts_code AND task.created_at >= verifying.stage_at - make_interval(secs => :task_link_lookback_seconds)
    ORDER BY verifying.id, task.created_at DESC, task.id DESC
), active_tasks AS MATERIALIZED (
    SELECT DISTINCT verifying.id AS watchlist_id
    FROM verifying JOIN task_runs AS active_task
      ON active_task.task_type = 'report.stock_analysis' AND active_task.created_by_user_id = verifying.user_id
     AND UPPER(BTRIM(COALESCE(active_task.payload->>'ts_code', ''))) = verifying.ts_code AND active_task.status IN ('queued', 'running')
), candidates AS MATERIALIZED (
    SELECT watched.id FROM watchlist AS watched
    JOIN verifying ON verifying.id = watched.id
    LEFT JOIN latest_tasks AS latest_task ON latest_task.watchlist_id = watched.id LEFT JOIN active_tasks AS active_task ON active_task.watchlist_id = watched.id
    WHERE watched.status = 'ACTIVE' AND watched.stage = 'VERIFYING'
      AND active_task.watchlist_id IS NULL
      AND (
          latest_task.status IN ('failed', 'cancelled')
          OR ((latest_task.status IS NULL OR latest_task.status = 'succeeded')
            AND verifying.stage_at < now() - make_interval(secs => :grace_seconds))
      )
    ORDER BY watched.id ASC LIMIT :limit FOR UPDATE OF watched SKIP LOCKED
), updated AS (
    UPDATE watchlist AS watched SET stage = 'CANDIDATE', stage_changed_at = now(), updated_at = now()
    FROM candidates WHERE watched.id = candidates.id
      AND watched.status = 'ACTIVE' AND watched.stage = 'VERIFYING' RETURNING watched.id
)
SELECT COUNT(*)::integer AS changed FROM updated
"""

def advance_watchlist_stage(user_id: int, ts_code: str, target: str) -> dict[str, Any]:
    """唯一转移入口。forward-only:已 ≥target → 幂等 no-op;→ARCHIVED 走 archive(uq 纪律)。"""
    target_stage = str(target or "").strip().upper()
    if target_stage not in STAGE_ORDER:
        raise ValueError(f"unknown stage: {target!r}")
    code = str(ts_code or "").strip().upper()
    row = fetch_one(
        # tenant-ok: by user_id + ts_code(事件属主)。
        "SELECT id, stage FROM watchlist WHERE user_id = :user_id AND ts_code = :ts_code AND status = 'ACTIVE' LIMIT 1",
        {"user_id": int(user_id), "ts_code": code},
    )
    if row is None:
        STAGE_METRICS["not_in_pool"] += 1
        return {"skipped": True, "reason": "not_in_pool"}
    current = str(row.get("stage") or "CANDIDATE").upper()
    if STAGE_ORDER.get(current, 0) >= STAGE_ORDER[target_stage]:
        STAGE_METRICS["noop"] += 1
        return {"noop": True, "stage": current}  # forward-only:只进不退、幂等
    if target_stage == "ARCHIVED":
        archive_watchlist_item(code, user_id=int(user_id), row_id=int(row["id"]))
        STAGE_METRICS["advanced"] += 1
        return {"advanced": True, "from": current, "to": "ARCHIVED"}
    updated = execute(
        # tenant-ok: by row id(上方已按 user_id 取行)。
        # 修复车 BZ-1(第一批):CAS 守卫——WHERE 钉住读到的 stage,并发已前进的行不被覆盖回低阶;
        # 修复车A BZ-3 补钉 status='ACTIVE':并发 remove(只改 status 不动 stage)后本 UPDATE 不再命中,
        # 防已离池行被写 stage(读-判-写窗口内 forward-only + 双列一致);rowcount=0 → cas_conflict 放弃。
        "UPDATE watchlist SET stage = :stage, stage_changed_at = now(), updated_at = now() "
        "WHERE id = :id AND status = 'ACTIVE' AND COALESCE(stage, 'CANDIDATE') = :expected",
        {"stage": target_stage, "id": int(row["id"]), "expected": current},
    )
    if not updated:
        STAGE_METRICS["cas_conflict"] += 1
        return {"noop": True, "reason": "concurrent_stage_change", "stage": current}
    STAGE_METRICS["advanced"] += 1
    return {"advanced": True, "from": current, "to": target_stage}


def advance_stage_safely(user_id: Any, ts_code: Any, target: str, *, hook: str) -> dict[str, Any] | None:
    """hook 用包装:best-effort——失败吞异常但必 log+计数(小刀1)、绝不打挂主写。"""
    if not user_id or not ts_code:
        return None
    try:
        return advance_watchlist_stage(int(user_id), str(ts_code), target)
    except Exception:  # noqa: BLE001
        STAGE_METRICS["hook_failed"] += 1
        logger.warning("stage hook failed hook=%s ts_code=%s target=%s", hook, ts_code, target, exc_info=True)
        return None


def recover_verifying_watchlist(
    *,
    verified_limit: int = 500,
    candidate_limit: int = 500,
    grace_seconds: int = 2 * 60 * 60,
) -> dict[str, int]:
    """Repair VERIFYING rows from committed report/task facts with two bounded DMLs.

    Report facts run first.  Both statements retain their own ACTIVE+VERIFYING
    CAS, so concurrent scanners can change each row at most once.  Database
    errors intentionally propagate and fail the owning scheduler run.
    """
    verified = _recovery_changed_count(
        _VERIFYING_TO_VERIFIED_SQL,
        {"limit": max(int(verified_limit), 1)},
    )
    recovered = _recovery_changed_count(
        _VERIFYING_TO_CANDIDATE_SQL,
        {
            "limit": max(int(candidate_limit), 1),
            "grace_seconds": max(int(grace_seconds), 0),
            "task_link_lookback_seconds": _VERIFYING_TASK_LINK_LOOKBACK_SECONDS,
        },
    )
    return {"verified": verified, "recovered": recovered}


def _recovery_changed_count(sql: str, params: dict[str, Any]) -> int:
    row = fetch_one_returning(sql, params)
    if row is None:
        raise RuntimeError("watchlist VERIFYING recovery returned no summary")
    return int(row["changed"])


# ---------------------------------------------------------------------------
# 当前态建仓/清仓检测(补丁①·两处挂载共用·幂等)+ 洞二池外持仓 + fill 锚
# ---------------------------------------------------------------------------


def _held_positions(user_id: int | None) -> list[dict[str, Any]]:
    where = "status = 'ACTIVE' AND quantity > 0 AND user_id IS NOT NULL"
    params: dict[str, Any] = {}
    if user_id is not None:
        where += " AND user_id = :user_id"
        params["user_id"] = int(user_id)
    # tenant-ok: user_id=None 仅盘后兜底扫(系统自愈·产出仍按行属主),hook 路径必传 user_id。
    # NAME-SYNC:带出持仓 stock_name 供池外建行写名;GROUP BY 保持每 (user_id, ts_code) 一行
    # (同票跨账户多行),MAX(NULLIF(...,'')) 空串归 NULL、多行取非空名。
    return fetch_all(
        f"""
        SELECT user_id, ts_code, MAX(NULLIF(stock_name, '')) AS stock_name
        FROM account_positions WHERE {where}
        GROUP BY user_id, ts_code
        """,
        params,
    )


def _create_bypass_holding_row(user_id: int, ts_code: str, stock_name: str | None = None) -> None:
    """洞二:绕过漏斗直接券商买入 → 建行置 HOLDING(source='POSITION_SYNC' 即 bypass_funnel 标记)。
    NAME-SYNC:stock_name=持仓名;缺 → get_stock_name 回退(best-effort:名字解析失败不挡建行,
    写 NULL 由 list 读侧 COALESCE 兜底)。"""
    name = str(stock_name or "").strip() or None
    if name is None:
        try:
            name = get_stock_name(ts_code)
        except Exception:  # noqa: BLE001
            logger.warning("bypass row name fallback failed ts_code=%s", ts_code, exc_info=True)
            name = None
    execute(
        # tenant-ok: 建行属主=持仓属主。
        """
        INSERT INTO watchlist (user_id, family_id, ts_code, stock_name, source, note, status, stage, stage_changed_at)
        VALUES (:user_id, :user_id, :ts_code, :stock_name, 'POSITION_SYNC', 'bypass_funnel:持仓同步自动入池(未走候选漏斗)', 'ACTIVE', 'HOLDING', now())
        ON CONFLICT DO NOTHING
        """,
        {"user_id": int(user_id), "ts_code": str(ts_code).upper(), "stock_name": name},
    )


def _match_fill_anchor(user_id: int, ts_code: str) -> dict[str, Any] | None:
    """建仓时 auto-match:最新未链 open plan × 该票最新 BUY 成交 → link_trade 填 fill 锚(B-5 联动)。"""
    plan = fetch_one(
        # tenant-ok: by user_id。
        """
        SELECT id, direction FROM trade_plans
        WHERE user_id = :user_id AND ts_code = :ts_code
          AND status NOT IN ('DRAFT', 'FILLED', 'EXPIRED', 'ABANDONED')
          AND linked_trade_id IS NULL
        ORDER BY id DESC
        LIMIT 1
        """,
        {"user_id": int(user_id), "ts_code": str(ts_code).upper()},
    )
    if plan is None:
        return None
    trade = fetch_one(
        # tenant-ok: by user_id。
        """
        SELECT id FROM account_trades
        WHERE user_id = :user_id AND ts_code = :ts_code AND side = :side
        ORDER BY trade_date DESC, id DESC
        LIMIT 1
        """,
        {"user_id": int(user_id), "ts_code": str(ts_code).upper(), "side": str(plan.get("direction") or "BUY").upper()},
    )
    if trade is None:
        return None
    from src.services.ops.decision_journal_service import link_trade

    return link_trade(int(user_id), int(plan["id"]), int(trade["id"]))


def sync_stages_from_positions(*, user_id: int | None = None) -> dict[str, Any]:
    """当前态检测(两处挂载共用·幂等):持有 → HOLDING(池外建行·fill 锚);曾 HOLDING 现 0 → ARCHIVED。"""
    held = _held_positions(user_id)
    held_keys = {(int(r["user_id"]), str(r["ts_code"]).upper()) for r in held}
    # NAME-SYNC:持仓名随建行落 watchlist.stock_name(治 POSITION_SYNC 行空名)
    held_names = {
        (int(r["user_id"]), str(r["ts_code"]).upper()): (str(r.get("stock_name") or "").strip() or None)
        for r in held
    }
    counts = {"advanced_holding": 0, "created_bypass": 0, "fill_linked": 0, "archived": 0, "failed": 0}

    for uid, code in sorted(held_keys):
        try:
            out = advance_watchlist_stage(uid, code, "HOLDING")
            if out.get("advanced"):
                counts["advanced_holding"] += 1
            elif out.get("skipped"):  # 洞二:池外持仓 → 自动建 HOLDING 行
                _create_bypass_holding_row(uid, code, stock_name=held_names.get((uid, code)))
                counts["created_bypass"] += 1
            if out.get("advanced") or out.get("skipped"):  # 新建仓(非已 HOLDING)才试 fill 锚
                if _match_fill_anchor(uid, code):
                    counts["fill_linked"] += 1
        except Exception:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("position→HOLDING sync failed user=%s ts=%s", uid, code, exc_info=True)

    where = "status = 'ACTIVE' AND stage = 'HOLDING'"
    params: dict[str, Any] = {}
    if user_id is not None:
        where += " AND user_id = :user_id"
        params["user_id"] = int(user_id)
    holding_rows = fetch_all(
        # tenant-ok: 同上·兜底扫系统自愈。
        f"SELECT user_id, ts_code FROM watchlist WHERE {where}", params
    )
    for row in holding_rows:
        uid, code = int(row["user_id"]), str(row["ts_code"]).upper()
        if (uid, code) in held_keys:
            continue
        try:  # 清仓(现持仓 0)→ ARCHIVED(v1 裁定:清仓即归档、复盘待办 B-5 已生成不阻塞)
            advance_watchlist_stage(uid, code, "ARCHIVED")
            counts["archived"] += 1
        except Exception:  # noqa: BLE001
            counts["failed"] += 1
            logger.warning("position→ARCHIVED sync failed user=%s ts=%s", uid, code, exc_info=True)
    return counts
