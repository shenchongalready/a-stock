"""B-5 T+N 评估自动回填 + 止损止盈扫描(spec §三 B-5 定稿+复核补丁·决策锚·无迁移)。

- **决策锚评估(v1·承重裁定)**:范围=非 DRAFT plans;锚=created_at + plan_price(量「判断质量」);
  plan_price 空 → 回退 created_at 当日(≤)收盘 + anchor_price_source='close'(空值票不溜出评估);
  成交锚(filled_price·量「执行质量」)B-4 后增补——两锚并存不互斥。
- **T+N(洞二·交易日历=该标的实际 bar)**:created_at 后第 N 个该标的有成交 bar(ts_daily_quotes)=T+N
  (停牌无 bar 天然跳过);ret=(close@T+N − anchor)/anchor(SELL/REDUCE 取反);更新 simulated_pnl/return_ratio/
  evaluated_at(存最新 horizon)→ produce_review_due('t{N}')。
- **幂等(洞一·软标记确认)**:horizon 已评标记=action_queue (user, REVIEW_T{N}, plan_id) **行存在
  (任意 status)**——resolve 是 UPDATE status 软标记、行保留 → 不重评、simulated_* 不重写。
- **STOP(洞三)**:每日只扫该标的**最近一个已完成交易日** bar 的 high/low vs 止损/止盈(非全量历史);
  触发键 (user, REVIEW_STOP, plan_id) 终身一次(DO NOTHING);EXPIRED/ARCHIVED plan 出范围。
- **失败域隔离(补丁②)**:EXPIRED/T{N}/STOP/recommendations 各自 try/except、分类计数上报——
  STOP 行情缺口挂了不拖死 T{N} 评估。调度=盘后 scheduler job(非 task handler·registry 快照零动)。
"""
from __future__ import annotations

import logging
from typing import Any

from src.infrastructure.postgres import execute, fetch_all, fetch_one
from src.services.action_queue_producers import produce_review_due, scan_expired_trade_plans

logger = logging.getLogger(__name__)

TN_HORIZONS = (1, 3, 5)
_PLAN_SCAN_WINDOW_DAYS = 45  # T+5 所需日历天远小于此;更老的 plan 各 horizon 已评或已过

# ── 洞一:horizon 已评 = 行存在(任意 status·resolve 软标记行保留) ──


def _review_row_exists(user_id: int, source_type: str, plan_id: int) -> bool:
    row = fetch_one(
        # tenant-ok: 系统评估按 plan 属主查其自身待办行(幂等标记)。
        "SELECT 1 AS x FROM action_queue WHERE user_id = :user_id AND source_type = :source_type AND source_id = :source_id LIMIT 1",
        {"user_id": int(user_id), "source_type": source_type, "source_id": int(plan_id)},
    )
    return row is not None


def _bars_after(ts_code: str, anchor_date: Any, limit: int = 6) -> list[dict[str, Any]]:
    """锚点后该标的实际成交 bar(升序·洞二:停牌无 bar 天然跳过);带同日复权因子(FA3-BT-1 ④)。"""
    return fetch_all(
        """
        SELECT q.trade_date, q.close::double precision AS close,
               q.high::double precision AS high, q.low::double precision AS low,
               af.adj_factor::double precision AS adj_factor
        FROM ts_daily_quotes q
        LEFT JOIN ts_adj_factors af ON af.ts_code = q.ts_code AND af.trade_date = q.trade_date
        WHERE q.ts_code = :ts_code AND q.trade_date > :anchor_date AND q.close IS NOT NULL
        ORDER BY q.trade_date ASC
        LIMIT :limit
        """,
        {"ts_code": str(ts_code).upper(), "anchor_date": anchor_date, "limit": int(limit)},
    )


def _adj_factor_on_or_before(ts_code: str, anchor_date: Any) -> float | None:
    """锚时点复权因子(≤锚日最近·与锚价同时点语义);无行=None(回落 raw·不臆造)。"""
    row = fetch_one(
        """
        SELECT adj_factor::double precision AS adj_factor FROM ts_adj_factors
        WHERE ts_code = :ts_code AND trade_date <= :anchor_date AND adj_factor IS NOT NULL
        ORDER BY trade_date DESC
        LIMIT 1
        """,
        {"ts_code": str(ts_code).upper(), "anchor_date": anchor_date},
    )
    return float(row["adj_factor"]) if row and row.get("adj_factor") else None


def _anchor_adjusted_ret(anchor: float, anchor_adj: float | None, bar: dict[str, Any]) -> tuple[float, str]:
    """FA3-BT-1 ④:双锚收益基复权——锚定义不动(锚价/锚日原样),只把「锚价 vs close@T+N」搬到
    同一复权尺度比(raw 直比跨除权把断层算收益);两端因子任一缺回落 raw(修前口径·不臆造)。"""
    close = float(bar["close"])
    bar_adj = bar.get("adj_factor")
    if anchor_adj and bar_adj:
        anchor_value = anchor * anchor_adj
        return (close * float(bar_adj) - anchor_value) / anchor_value, "adj_factor"
    return (close - anchor) / anchor, "raw_close"


def _anchor_price(plan: dict[str, Any], anchor_date: Any) -> tuple[float | None, str]:
    """plan_price 优先;空 → created_at 当日(≤)收盘回退(补丁:市价单式决策不溜出评估)。"""
    plan_price = plan.get("plan_price")
    if plan_price is not None:
        try:
            value = float(plan_price)
            if value > 0:
                return value, "plan"
        except (TypeError, ValueError):
            pass
    row = fetch_one(
        """
        SELECT close::double precision AS close FROM ts_daily_quotes
        WHERE ts_code = :ts_code AND trade_date <= :anchor_date AND close IS NOT NULL
        ORDER BY trade_date DESC
        LIMIT 1
        """,
        {"ts_code": str(plan.get("ts_code") or "").upper(), "anchor_date": anchor_date},
    )
    if row and row.get("close"):
        return float(row["close"]), "close"
    return None, "unavailable"


def _signed_ret(raw_ret: float, direction: str | None) -> float:
    return -raw_ret if str(direction or "").upper() in {"SELL", "REDUCE"} else raw_ret


def evaluate_tn_for_plans(*, limit: int = 500) -> dict[str, Any]:
    """② T+N 决策锚评估:非 DRAFT plans;各 horizon 未评(行不存在)才评;存最新 horizon 值。"""
    plans = fetch_all(
        # tenant-ok: 系统评估跨用户扫描,产出只回其属主(produce_review_due 带 user_id)。
        """
        SELECT id, user_id, ts_code, stock_name, direction, plan_price, position_shares, created_at,
               status, filled_at, filled_price
        FROM trade_plans
        WHERE status <> 'DRAFT'
          AND user_id IS NOT NULL
          AND created_at >= now() - make_interval(days => :window_days)
        ORDER BY id ASC
        LIMIT :limit
        """,
        {"window_days": _PLAN_SCAN_WINDOW_DAYS, "limit": int(limit)},
    )
    scanned, created, failed = 0, 0, 0
    for plan in plans:
        scanned += 1
        try:
            created += _evaluate_plan_horizons(plan)
        except Exception:  # noqa: BLE001 - 单 plan 失败不拖死批
            failed += 1
            logger.warning("T+N evaluate failed plan_id=%s", plan.get("id"), exc_info=True)
    return {"scanned": scanned, "created": created, "failed": failed}


def _evaluate_plan_horizons(plan: dict[str, Any]) -> int:
    plan_id = int(plan["id"])
    user_id = int(plan["user_id"])
    anchor_date = str(plan["created_at"])[:10]
    pending = [n for n in TN_HORIZONS if not _review_row_exists(user_id, f"REVIEW_T{n}", plan_id)]
    if not pending:
        return 0
    anchor, anchor_source = _anchor_price(plan, anchor_date)
    if anchor is None or anchor <= 0:
        return 0  # 无锚价(标的无任何 bar)→ 诚实跳过、不造值
    anchor_adj = _adj_factor_on_or_before(str(plan["ts_code"]), anchor_date)
    bars = _bars_after(str(plan["ts_code"]), anchor_date, limit=max(TN_HORIZONS) + 1)
    created = 0
    for n in pending:
        if len(bars) < n:
            continue  # 该 horizon 尚未到达(标的实际交易日不足 N 个)
        bar = bars[n - 1]
        raw_ret, ret_basis = _anchor_adjusted_ret(anchor, anchor_adj, bar)
        ret = _signed_ret(raw_ret, plan.get("direction"))
        simulated_pnl = None
        shares = plan.get("position_shares")
        try:
            if shares is not None and float(shares) > 0:
                simulated_pnl = round(ret * anchor * float(shares), 4)
        except (TypeError, ValueError):
            simulated_pnl = None
        execute(
            # tenant-ok: by plan id(属主已随行取出)。评估值存最新 horizon(N 升序循环、末次=最大 N);
            # K-23:T+N 是模拟评估，不得覆盖账户 replay 的 realized_*。
            """
            UPDATE trade_plans
            SET simulated_return_ratio = :ratio, simulated_pnl = :pnl,
                evaluated_at = now(), updated_at = now()
            WHERE id = :plan_id
            """,
            {"ratio": round(ret, 8), "pnl": simulated_pnl, "plan_id": plan_id},
        )
        extra = {
            "eval_anchor": "plan",
            "anchor_price_source": anchor_source,
            "anchor_price": anchor,
            "eval_price_date": str(bar["trade_date"])[:10],
            "ret": round(ret, 6),
            "decision_ret": round(ret, 6),  # primary·plan_price 锚·判断质量(= simulated_return_ratio 存值)
            "ret_basis": ret_basis,  # FA3-BT-1 ④:adj_factor=复权收益基/raw_close=因子缺回落(对账用)
        }
        fill_extra = _fill_anchor_extra(plan, bar=bar, decision_anchor=anchor, anchor_source=anchor_source)
        if fill_extra:
            extra.update(fill_extra)
        out = produce_review_due(
            user_id=user_id,
            trade_plan_id=plan_id,
            ts_code=str(plan["ts_code"]),
            trigger_kind=f"t{n}",
            reason=f"T+{n} 决策锚收益 {ret:+.2%}",
            stock_name=plan.get("stock_name"),
            extra=extra,
        )
        if out.get("created"):
            created += 1
    return created


def _fill_anchor_extra(
    plan: dict[str, Any],
    *,
    bar: dict[str, Any],
    decision_anchor: float,
    anchor_source: str,
) -> dict[str, Any] | None:
    """B5-FILL-ANCHOR:FILLED plan 增补成交锚维度(并存不互斥·非切锚·非 FILLED 返 None=无 fill 块)。

    口径一:fill_ret=(close@T+N − filled_price)/filled_price × 方向系数——**同一评估终点日价**
    (从 created_at 量的 T+N·不从 filled_at 另起窗口);filled_at 晚于该 horizon 评估终点日 →
    fill_ret=null 不硬算(slippage 为成交 vs 计划的静态量、照给)。
    口径二:slippage=(filled_price − plan_price)/plan_price × 方向系数(BUY +1/SELL −1·**正=损**:
    买贵/卖便宜);plan_price 空(close 回退锚)→ slippage=null(无计划价基准、不硬算)。
    """
    if str(plan.get("status") or "").upper() != "FILLED":
        return None
    filled_price = plan.get("filled_price")
    filled_at = plan.get("filled_at")
    if filled_price is None or filled_at is None:
        return None
    try:
        fill_price = float(filled_price)
        if fill_price <= 0:
            return None
    except (TypeError, ValueError):
        return None
    direction_sign = -1.0 if str(plan.get("direction") or "").upper() in {"SELL", "REDUCE"} else 1.0
    eval_end_date = str(bar["trade_date"])[:10]
    fill_ret: float | None = None
    fill_ret_basis: str | None = None
    if str(filled_at)[:10] <= eval_end_date:  # 口径一边缘:成交晚于评估终点 → null 不硬算
        # FA3-BT-1 ④:fill 锚收益基同复权(锚=filled_price·时点=filled_at 日·锚定义不动)
        fill_adj = _adj_factor_on_or_before(str(plan.get("ts_code") or ""), str(filled_at)[:10])
        raw_fill_ret, fill_ret_basis = _anchor_adjusted_ret(fill_price, fill_adj, bar)
        fill_ret = round(raw_fill_ret * direction_sign, 6)
    slippage: float | None = None
    if anchor_source == "plan":  # 口径二:仅有真 plan_price 时 slippage 有意义(同时点两价比·无跨期·不涉复权)
        slippage = round((fill_price - decision_anchor) / decision_anchor * direction_sign, 6)
    return {
        "eval_anchor": "plan+fill",  # 增 'fill' 维度(decision 仍 primary)
        "fill_ret": fill_ret,
        "fill_ret_basis": fill_ret_basis,
        "slippage": slippage,  # 正=执行损耗(买贵/卖便宜)
        "filled_price": fill_price,
        "filled_at": str(filled_at)[:10],
    }


def scan_stop_triggers(*, limit: int = 500) -> dict[str, Any]:
    """④ 止损止盈:每 plan 只看该标的最近一个已完成交易日 bar(洞三·非全量历史);
    触及 → REVIEW_STOP(终身一次·DO NOTHING);EXPIRED/ARCHIVED 出范围。"""
    plans = fetch_all(
        # tenant-ok: 系统扫描,产出只回属主。
        """
        SELECT id, user_id, ts_code, stock_name, direction, stop_loss_price, take_profit_price, created_at
        FROM trade_plans
        WHERE status NOT IN ('DRAFT', 'EXPIRED', 'ARCHIVED', 'ABANDONED')
          AND user_id IS NOT NULL
          AND (stop_loss_price IS NOT NULL OR take_profit_price IS NOT NULL)
          AND created_at >= now() - make_interval(days => :window_days)
        ORDER BY id ASC
        LIMIT :limit
        """,
        {"window_days": _PLAN_SCAN_WINDOW_DAYS, "limit": int(limit)},
    )
    scanned, created, failed = 0, 0, 0
    for plan in plans:
        scanned += 1
        try:
            bar = fetch_one(
                """
                SELECT trade_date, high::double precision AS high, low::double precision AS low
                FROM ts_daily_quotes
                WHERE ts_code = :ts_code AND trade_date > :anchor_date
                ORDER BY trade_date DESC
                LIMIT 1
                """,
                {"ts_code": str(plan["ts_code"]).upper(), "anchor_date": str(plan["created_at"])[:10]},
            )
            if not bar:
                continue
            hit_reason = _stop_hit_reason(plan, bar)
            if not hit_reason:
                continue
            out = produce_review_due(
                user_id=int(plan["user_id"]),
                trade_plan_id=int(plan["id"]),
                ts_code=str(plan["ts_code"]),
                trigger_kind="stop",
                reason=hit_reason,
                stock_name=plan.get("stock_name"),
                extra={"trigger_date": str(bar["trade_date"])[:10]},
            )
            if out.get("created"):
                created += 1
        except Exception:  # noqa: BLE001
            failed += 1
            logger.warning("stop scan failed plan_id=%s", plan.get("id"), exc_info=True)
    return {"scanned": scanned, "created": created, "failed": failed}


def _stop_hit_reason(plan: dict[str, Any], bar: dict[str, Any]) -> str | None:
    stop_loss = plan.get("stop_loss_price")
    take_profit = plan.get("take_profit_price")
    low = bar.get("low")
    high = bar.get("high")
    is_short = str(plan.get("direction") or "").upper() in {"SELL", "REDUCE"}
    if is_short:
        if stop_loss is not None and high is not None and float(high) >= float(stop_loss):
            return f"触及止损 {float(stop_loss):.4g}(当日最高 {float(high):.4g})"
        if take_profit is not None and low is not None and float(low) <= float(take_profit):
            return f"触及止盈 {float(take_profit):.4g}(当日最低 {float(low):.4g})"
    else:
        if stop_loss is not None and low is not None and float(low) <= float(stop_loss):
            return f"触及止损 {float(stop_loss):.4g}(当日最低 {float(low):.4g})"
        if take_profit is not None and high is not None and float(high) >= float(take_profit):
            return f"触及止盈 {float(take_profit):.4g}(当日最高 {float(high):.4g})"
    return None


def scan_plan_reviews(*, limit: int = 500) -> dict[str, Any]:
    """① 合并盘后「plan review scan」:EXPIRED + T{N} + STOP + recommendations 一趟;
    失败域隔离(补丁②)——每类各自 try/except、分类计数上报,任一类挂不拖死其余。"""
    out: dict[str, Any] = {}
    try:
        out["expired"] = scan_expired_trade_plans(limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("plan review scan: expired leg failed", exc_info=True)
        out["expired"] = {"failed_leg": True, "error": str(exc)[:200]}
    try:
        out["tn"] = evaluate_tn_for_plans(limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("plan review scan: T+N leg failed", exc_info=True)
        out["tn"] = {"failed_leg": True, "error": str(exc)[:200]}
    try:
        out["stop"] = scan_stop_triggers(limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("plan review scan: stop leg failed", exc_info=True)
        out["stop"] = {"failed_leg": True, "error": str(exc)[:200]}
    try:
        from src.services.ops.recommendation_service import evaluate_recommendations

        out["recommendations"] = evaluate_recommendations(only_due=True)  # ⑤ 并入同机制
    except Exception as exc:  # noqa: BLE001
        logger.warning("plan review scan: recommendations leg failed", exc_info=True)
        out["recommendations"] = {"failed_leg": True, "error": str(exc)[:200]}
    return out
