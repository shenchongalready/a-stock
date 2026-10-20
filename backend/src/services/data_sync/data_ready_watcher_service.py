"""ADJ-T0 ⑦ 数据就绪 watcher(2026-07-15 增补裁定·设计已裁)。

事件驱动提前触发(现有 20:00/20:30/21:00/23:00 定时任务**一律保留兜底不删**):
- 锚股微查询探针:对锚股(默认 000001.SZ+600519.SH·多锚防单股停牌假阴)拉当日单股
  daily/adj_factor——任一锚有行=远端就绪;
- 有界窗口(handler 每 10min tick·本模块判窗):adj_factors 09:20-10:30 / daily 15:05-20:00·
  命中即停(Redis 标记·丢失=多探一次幂等无害)·env 可配窗口/锚/行数阈;
- 就绪链:probe 命中 → enqueue sync(幂等按日)→ 三集(daily/daily_basic/adj_factors)
  当日行数全过阈(~5525 容差·短不标 done 下一 tick 自愈)→ enqueue research pipeline
  (与 21:00 定时 job **同幂等键** = 恒不重跑·谁先到谁建)。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Callable

from src.config.runtime_env import runtime_env_str
from src.infrastructure.cache import cache_key, get_json as cache_get_json, set_json as cache_set_json
from src.infrastructure.postgres import fetch_all

logger = logging.getLogger(__name__)

DEFAULT_PROBE_ANCHORS = ("000001.SZ", "600519.SH")
DEFAULT_ADJ_WINDOW = "09:20-10:30"
DEFAULT_DAILY_WINDOW = "15:05-20:00"
DEFAULT_MIN_ROWS = 5000  # 全市场 ~5525·容差阈(短=部分入库·不标 done 下一 tick 自愈)
_MARK_TTL_SECONDS = 24 * 3600
READY_TABLES = {"daily": "ts_daily_quotes", "daily_basic": "ts_daily_basic", "adj_factors": "ts_adj_factors"}


def _env(name: str, default: str) -> str:
    return runtime_env_str(name) or default


def probe_anchors() -> list[str]:
    return [item.strip().upper() for item in _env("DATA_READY_PROBE_ANCHORS", ",".join(DEFAULT_PROBE_ANCHORS)).split(",") if item.strip()]


def _parse_window(text: str) -> tuple[tuple[int, int], tuple[int, int]]:
    start_text, end_text = text.split("-", 1)
    sh, sm = start_text.strip().split(":")
    eh, em = end_text.strip().split(":")
    return (int(sh), int(sm)), (int(eh), int(em))


def _in_window(now: datetime, window_text: str) -> bool:
    (sh, sm), (eh, em) = _parse_window(window_text)
    minutes = now.hour * 60 + now.minute
    return sh * 60 + sm <= minutes <= eh * 60 + em


def _mark_key(kind: str, target: date) -> str:
    return cache_key("data_ready_watcher", kind, target.isoformat())


def _is_marked(kind: str, target: date) -> bool:
    return bool(cache_get_json(_mark_key(kind, target)).hit)


def _mark_done(kind: str, target: date) -> None:
    cache_set_json(_mark_key(kind, target), {"done_at": datetime.now().isoformat(timespec="seconds")}, ttl_seconds=_MARK_TTL_SECONDS)


def probe_remote_ready(dataset: str, target: date, *, client: Any, anchors: list[str] | None = None) -> dict[str, Any]:
    """锚股微查询:任一锚当日有行=远端就绪(★多锚防单锚停牌假阴);全锚空=未就绪
    (可能全市场未入库·也可能锚全停牌——多锚把后者概率压到可忽略)。探针异常=未就绪
    (诚实·下一 tick 再试),绝不因探针失败误触发。"""
    checked = 0
    for anchor in anchors or probe_anchors():
        checked += 1
        try:
            if dataset == "adj_factors":
                rows = client.get_adj_factor(anchor, start_date=target, end_date=target)
            else:
                rows = client.get_daily_quotes(anchor, start_date=target, end_date=target)
        except Exception as exc:  # noqa: BLE001
            logger.info("data-ready probe error dataset=%s anchor=%s: %s", dataset, anchor, exc)
            continue
        if rows:
            return {"ready": True, "anchor": anchor, "probed": checked}
    return {"ready": False, "probed": checked}


def local_ready_counts(target: date, *, min_rows: int) -> dict[str, Any]:
    """三集当日本地行数对账(watcher 的 data_sync_progress 面):全过阈=all_ok。"""
    selects = [
        f"SELECT '{dataset}' AS dataset, COUNT(*) AS row_count FROM {table} WHERE trade_date = :target"
        for dataset, table in READY_TABLES.items()  # 表名闭集常量·非动态输入
    ]
    rows = fetch_all(" UNION ALL ".join(selects), {"target": target})
    counts = {str(row["dataset"]): int(row.get("row_count") or 0) for row in rows}
    ok = {dataset: counts.get(dataset, 0) >= int(min_rows) for dataset in READY_TABLES}
    return {"counts": counts, "ok": ok, "all_ok": all(ok.values()), "min_rows": int(min_rows)}


def run_data_ready_watcher_tick(
    *,
    now: datetime,
    target: date,
    client_factory: Callable[[], Any],
    enqueue_sync: Callable[[str, list[str], date], dict[str, Any]],
    enqueue_research: Callable[[date], dict[str, Any]],
) -> dict[str, Any]:
    """单 tick:按窗探针(命中即停)→ enqueue sync → 三集行数全 OK → enqueue research。
    enqueue_* 由 jobs 层注入(research 与 21:00 定时 job 同幂等键=恒不重跑)。"""
    actions: list[str] = []
    adj_window = _env("DATA_READY_ADJ_WINDOW", DEFAULT_ADJ_WINDOW)
    daily_window = _env("DATA_READY_DAILY_WINDOW", DEFAULT_DAILY_WINDOW)
    min_rows = int(_env("DATA_READY_MIN_ROWS", str(DEFAULT_MIN_ROWS)))

    probe_plan = [
        ("adj_factors", adj_window, "adj_factors", ["adj_factors"]),
        ("daily", daily_window, "core", ["daily", "daily_basic", "fund_daily"]),
    ]
    in_any_window = False
    client = None
    for dataset, window_text, sync_kind, sync_datasets in probe_plan:
        if not _in_window(now, window_text):
            continue  # 窗外不探(窗末自然放弃·兜底归定时任务)
        in_any_window = True
        if _is_marked(f"probe:{dataset}", target):
            continue  # 命中即停:当日已触发过 sync·不再耗探针调用
        if client is None:
            client = client_factory()
        probe = probe_remote_ready(dataset, target, client=client)
        if not probe.get("ready"):
            actions.append(f"probe:{dataset}:not_ready")
            continue
        enqueue_sync(sync_kind, sync_datasets, target)
        _mark_done(f"probe:{dataset}", target)
        actions.append(f"probe:{dataset}:hit->sync_enqueued(anchor={probe.get('anchor')})")

    research_result: dict[str, Any] | None = None
    if not _is_marked("research", target):
        readiness = local_ready_counts(target, min_rows=min_rows)
        if readiness["all_ok"]:  # 三集齐才触发;部分入库不标 done → 下一 tick 自愈
            research_result = enqueue_research(target)
            _mark_done("research", target)
            actions.append("research:enqueued")
        else:
            research_result = {"pending": True, **readiness}
            actions.append("research:waiting_local_rows")
    else:
        actions.append("research:already_done")

    return {
        "target_trade_date": target.isoformat(),
        "in_any_window": in_any_window,
        "actions": actions,
        "research": research_result,
    }
