"""C-2 事件研究自动验证(spec §四定稿+六决策拍定+三补丁·B 型·C 线质量底线)。

- 收益口径 1a(已锁):超额 = 个股 return_pct − 000300.SH 同窗 return;benchmark='csi300';
  基准源 **ts_index_daily**(非 ts_daily_quotes)。**对齐命门**:指数 return 用与个股同一
  base/T+N 交易日——ts_event_returns.metadata 已存 base_trade_date/trade_date(per-horizon 取价日)
  → read-time JOIN 同日双点 _pct_change 同口径;metadata 缺日期或指数 bar 缺 → 该样本诚实跳过
  (不混绝对收益进超额统计·计 skipped_no_benchmark)。不改 market_validator 写路径、不 backfill。
- 样本(②共享统计):affected_topics ∋ topic ∩ event_stock_impacts(ts_code) 的 ts_event_returns;
  链天然只到 (topic, ts_code) 粒度 → 同 (topic,ts_code) 多行映射(不同 node)共享同一份样本与 stats。
- 统计(③):n=**不同事件数**(同 event 同 horizon 只一点);T+1/T+3 各自独立不混 n;
  n<5 → verdict='insufficient' 不出 t(防 n=2 假显著);有事件但该 horizon 0 样本且 sibling 有 →
  'window_not_matured'(自然排除·不计缺口·区别于 insufficient)。
- 判定(④):显著(n≥5 且 |t|≥1.5 且 一致率≥60%)→ 保留(**只降不升**·正显著不加分·上调权留 C-1);
  不显著 → ×0.8 乘性衰减;衰减后 ≤floor 0.3 → 钳 0.3 + verdict_overall='DEMOTED'(不硬删留痕);
  **同窗幂等**:统计快照哈希(_decay_key)标记已衰减·重跑同窗=no-op(防 ×0.64)。
- 调度:滚动 job(每周)全量重验。回写碰 relation_strength/validation_stats/last_validated_at,
  外加 C-0a ⑥:verdict_overall='DEMOTED' → status='DEMOTED'(其余 verdict 不动 status)。
"""
from __future__ import annotations

import hashlib
import json
import logging
from math import sqrt
from typing import Any

from src.infrastructure.postgres import execute, fetch_all

logger = logging.getLogger(__name__)

BENCHMARK_INDEX = "000300.SH"
HORIZONS = (1, 3)
MIN_SAMPLES = 5          # D-5:样本下限
T_THRESHOLD = 1.5        # |t| 显著阈
CONSISTENCY_THRESHOLD = 0.6  # 方向一致率主/辅门
DECAY_FACTOR = 0.8       # 不显著乘性衰减
STRENGTH_FLOOR = 0.3     # 衰减地板 → DEMOTED


def _pct_change(base: float | None, target: float | None) -> float | None:
    """与 market_validator._pct_change 同口径(round 3·百分点)——超额对齐命门:口径必与个股一致。"""
    if base in (None, 0) or target is None:
        return None
    return round((float(target) / float(base) - 1.0) * 100, 3)


# ---------------------------------------------------------------------------
# 样本构建(② 共享统计:per (topic, ts_code) 一份)
# ---------------------------------------------------------------------------


def _mapping_event_samples(topic: str, ts_code: str, *, window_days: int) -> list[dict[str, Any]]:
    """该 (topic,ts_code) 的事件收益样本行(含 metadata 对齐日期·return_pct 非空=已成熟)。"""
    return fetch_all(
        # tenant-ok: 事件研究全局数据(非 user-scoped)。
        """
        SELECT r.event_id, r.horizon_days,
               r.return_pct::double precision AS return_pct,
               r.metadata->>'base_trade_date' AS base_trade_date,
               r.metadata->>'trade_date' AS eval_trade_date,
               i.impact_direction
        FROM ts_event_returns r
        JOIN event_stock_impacts i ON i.event_id = r.event_id AND i.ts_code = r.ts_code
        JOIN event_records e ON e.event_id = r.event_id
        WHERE r.ts_code = :ts_code
          AND e.affected_topics ? :topic
          AND r.event_time >= now() - make_interval(days => :window_days)
          AND r.return_pct IS NOT NULL
        ORDER BY r.event_time ASC
        """,
        {"ts_code": str(ts_code).upper(), "topic": topic, "window_days": int(window_days)},
    )


def _index_closes(trade_dates: set[str]) -> dict[str, float]:
    """000300.SH 指定日 close(基准源 ts_index_daily·非 ts_daily_quotes)。"""
    if not trade_dates:
        return {}
    rows = fetch_all(
        """
        SELECT trade_date, close::double precision AS close
        FROM ts_index_daily
        WHERE ts_code = :index_code AND trade_date = ANY(:dates) AND close IS NOT NULL
        """,
        {"index_code": BENCHMARK_INDEX, "dates": sorted(trade_dates)},
    )
    return {str(r["trade_date"])[:10]: float(r["close"]) for r in rows}


def build_excess_samples(
    raw_samples: list[dict[str, Any]], index_closes: dict[str, float]
) -> tuple[dict[int, list[dict[str, Any]]], int]:
    """1a 超额构建(纯函数):excess = return_pct − 指数同窗 _pct_change(base,eval)。

    metadata 缺对齐日期 / 指数 bar 缺任一端 → 样本跳过(诚实·计 skipped);同 (event,horizon) 去重(③a)。
    返回 ({horizon: [{event_id, excess, impact_direction}]}, skipped_no_benchmark)。
    """
    by_horizon: dict[int, list[dict[str, Any]]] = {h: [] for h in HORIZONS}
    seen: set[tuple[str, int]] = set()
    skipped = 0
    for row in raw_samples:
        horizon = int(row.get("horizon_days") or 0)
        if horizon not in by_horizon:
            continue
        key = (str(row.get("event_id")), horizon)
        if key in seen:
            continue  # ③a:同事件同 horizon 只贡献一个样本点
        seen.add(key)
        base_date = str(row.get("base_trade_date") or "")[:10]
        eval_date = str(row.get("eval_trade_date") or "")[:10]
        idx_base = index_closes.get(base_date)
        idx_eval = index_closes.get(eval_date)
        idx_ret = _pct_change(idx_base, idx_eval) if base_date and eval_date else None
        if idx_ret is None:
            skipped += 1  # 对齐不到基准 → 不混绝对收益进超额
            continue
        by_horizon[horizon].append(
            {
                "event_id": str(row.get("event_id")),
                "excess": round(float(row["return_pct"]) - idx_ret, 3),
                "impact_direction": row.get("impact_direction"),
            }
        )
    return by_horizon, skipped


# ---------------------------------------------------------------------------
# 统计(③·纯函数)
# ---------------------------------------------------------------------------


def compute_horizon_stats(samples: list[dict[str, Any]], *, sibling_has_samples: bool) -> dict[str, Any]:
    """单 horizon 统计:n=不同事件数;n<5→insufficient 不出 t;0 样本且 sibling 有→window_not_matured。"""
    n = len({s["event_id"] for s in samples})
    if n == 0:
        verdict = "window_not_matured" if sibling_has_samples else "insufficient"
        return {"n": 0, "mean_ret": None, "t": None, "consistency": None, "verdict": verdict, "benchmark": "csi300"}
    values = [float(s["excess"]) for s in samples]
    mean_ret = sum(values) / len(values)
    if n < MIN_SAMPLES:
        return {"n": n, "mean_ret": round(mean_ret, 3), "t": None, "consistency": None, "verdict": "insufficient", "benchmark": "csi300"}
    variance = sum((v - mean_ret) ** 2 for v in values) / (len(values) - 1) if len(values) > 1 else 0.0
    std = sqrt(variance)
    t_stat = round(mean_ret / (std / sqrt(n)), 3) if std > 0 else None
    directional = [s for s in samples if str(s.get("impact_direction") or "") in ("positive", "negative")]
    consistent = sum(
        1
        for s in directional
        if (float(s["excess"]) > 0) == (str(s["impact_direction"]) == "positive")
    )
    consistency = round(consistent / len(directional), 3) if directional else None
    significant = (
        t_stat is not None
        and abs(t_stat) >= T_THRESHOLD
        and consistency is not None
        and consistency >= CONSISTENCY_THRESHOLD
    )
    return {
        "n": n,
        "mean_ret": round(mean_ret, 3),
        "t": t_stat,
        "consistency": consistency,
        "verdict": "validated" if significant else "not_significant",
        "benchmark": "csi300",
    }


def _decay_key(stats_by_horizon: dict[str, dict[str, Any]], window_days: int) -> str:
    """④ 幂等:统计快照哈希——同窗同据重跑 key 不变 → no-op;新事件进窗 key 变 → 允许再衰减。"""
    canonical = json.dumps({"window_days": window_days, "stats": stats_by_horizon}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:16]


def decide_strength(
    current_strength: float,
    stats_by_horizon: dict[str, dict[str, Any]],
    *,
    prev_decay_key: str | None,
    new_decay_key: str,
) -> tuple[float, str]:
    """④ 判定(纯函数):(新 strength, verdict_overall)。只降不升;同窗幂等;floor→DEMOTED 不硬删。"""
    verdicts = {h: s.get("verdict") for h, s in stats_by_horizon.items()}
    if "validated" in verdicts.values():
        return current_strength, "validated"  # 显著 → 保留(只降不升·正显著不加分)
    if "not_significant" not in verdicts.values():
        return current_strength, "insufficient"  # 全 insufficient/未成熟 → 无据不罚
    if prev_decay_key == new_decay_key:
        return current_strength, "not_significant"  # 同窗重跑 → 不二次衰减(防 ×0.64)
    decayed = round(current_strength * DECAY_FACTOR, 4)
    if decayed <= STRENGTH_FLOOR:
        return STRENGTH_FLOOR, "DEMOTED"  # 钳地板+标记·不硬删留痕
    return decayed, "not_significant"


# ---------------------------------------------------------------------------
# 主入口(滚动 job 调)
# ---------------------------------------------------------------------------


def validate_all_mappings(*, window_days: int = 365) -> dict[str, Any]:
    """全量 mapping 重验:② 共享统计 per (topic,ts_code) 算一次、多行(不同 node)复用。"""
    mappings = fetch_all(
        # tenant-ok: a_share_mappings 全局图谱(非 user-scoped)。
        # 不加 status='ACTIVE' 过滤(消费侧纪律豁免):验证器是 status 的写方,
        # 非 ACTIVE 行也重验保 stats 新鲜(status 只降不升·复活权归 C-1/C-0f)。
        "SELECT id, topic, ts_code, relation_strength, validation_stats FROM a_share_mappings ORDER BY id",
        {},
    )
    stats_cache: dict[tuple[str, str], tuple[dict[str, dict[str, Any]], int]] = {}
    counts = {"mappings": len(mappings), "validated": 0, "decayed": 0, "demoted": 0, "insufficient": 0, "noop_same_window": 0, "skipped_no_benchmark": 0}
    for mapping in mappings:
        topic = str(mapping.get("topic") or "")
        ts_code = str(mapping.get("ts_code") or "").upper()
        cache_key = (topic, ts_code)
        if cache_key not in stats_cache:
            raw = _mapping_event_samples(topic, ts_code, window_days=window_days)
            dates = {str(r.get("base_trade_date") or "")[:10] for r in raw} | {str(r.get("eval_trade_date") or "")[:10] for r in raw}
            index_closes = _index_closes({d for d in dates if d})
            by_horizon, skipped = build_excess_samples(raw, index_closes)
            stats = {
                f"T+{h}": compute_horizon_stats(
                    by_horizon[h], sibling_has_samples=any(by_horizon[o] for o in HORIZONS if o != h)
                )
                for h in HORIZONS
            }
            stats_cache[cache_key] = (stats, skipped)
            counts["skipped_no_benchmark"] += skipped  # 仅首次构建计一次(共享统计不重复计)
        stats, _ = stats_cache[cache_key]

        prev_stats = mapping.get("validation_stats")
        if isinstance(prev_stats, str):
            try:
                prev_stats = json.loads(prev_stats)
            except (TypeError, ValueError):
                prev_stats = {}
        prev_key = (prev_stats or {}).get("_decay_key")
        new_key = _decay_key(stats, window_days)
        current = float(mapping.get("relation_strength") or 0.5)
        new_strength, overall = decide_strength(current, stats, prev_decay_key=prev_key, new_decay_key=new_key)

        if overall == "validated":
            counts["validated"] += 1
        elif overall == "DEMOTED":
            counts["demoted"] += 1
        elif overall == "not_significant" and new_strength < current:
            counts["decayed"] += 1
        elif overall == "not_significant":
            counts["noop_same_window"] += 1
        else:
            counts["insufficient"] += 1

        payload = {**stats, "verdict_overall": overall, "_decay_key": new_key, "window_days": window_days}
        execute(
            # tenant-ok: 全局图谱回写;C-2 三列 + C-0a ⑥ status 接线:
            # 仅 DEMOTED 落 status(消费侧 ACTIVE 过滤自动排除);
            # validated/not_significant/insufficient 不动 status(MANUAL_LEGACY 保 ACTIVE)。
            """
                        -- 写口意图[a_share_mappings:C-2-验证回写]·strength/stats/last_validated_at+CASE DEMOTED·时钟:**不 bump updated_at**(C-0f 归档时钟不变式·抹平即归档周周重置)
            UPDATE a_share_mappings
            SET relation_strength = :strength,
                validation_stats = CAST(:stats AS jsonb),
                last_validated_at = now(),
                status = CASE WHEN :overall = 'DEMOTED' THEN 'DEMOTED' ELSE status END
            WHERE id = :id
            """,
            {"strength": new_strength, "stats": json.dumps(payload, ensure_ascii=False), "id": mapping["id"], "overall": overall},
        )
    return counts
