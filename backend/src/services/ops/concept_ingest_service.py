"""C-0b 概念板块落库(东财 slist 主源 + F10 fallback·B 型·数据地基·喂 C-0c)。

- **主源 slist(个股→所属板块·探路证稳)**:`push2/api/qt/slist/get?secid=<mkt>.<code>&spt=3&pz=200`
  → `data.diff[]`(f12=BK码/f14=板块名/f128=该板块龙头股名);**不按板块成分反推、不用 clist**(连接级风控)。
  走 `eastmoney_get_json`(Part B 统一节流)之上再加 **slist 专用节流 ≥1.5s/股**(探路证稳的间隔)。
- **落库(钉子二·全量替换)**:每轮**整体覆盖**该票 `concepts`(非增量 merge——一票移出某板块,
  增量永删不掉旧归属;slist 返回当前完整归属);provenance=`source`+`fetched_at`(轮次时间)。
  `concepts` 结构约定:`[{bk_code, name, is_leader}]`;**F10 fallback 行 `source='ths_f10_fallback'`、
  `bk_code` 允许空、以 `name` 为准**(两源 bk_code 体系不同,C-0c 归并凭标记判断 bk_code 可信度)。
- **fallback F10(仅票级失败才走·不双拉全量)**:回落 `baidu_concept_service._parse_ths_concepts`;
  **空解析视为失败不写库**(A-4 202-假绿教训:风控/改版页解析出 0 行,写入会覆盖好数据)。
- **四源种子集(③·防偏食)**:mapping 涉及票 ∪ watchlist[ACTIVE] ∪ 持仓[ACTIVE] ∪ 同花顺热榜近 N 日
  ——「我们知道的 + 市场在炒的」;全市场(~5000·~2h)留后续档。
- **TTL 断点续跑(钉子一)**:断点键 (ts_code, fetched_at),fetched_at 超 7 天视同未跑——只服务
  单轮中断恢复、不豁免周期重刷(不写则 C-0c 在陈旧板块快照上归并)。
- **DE-FAB**:票级失败记 degraded/errors(slist+f10 双错都留),不静默丢不伪造;失败隔离不断轮。
- C-0b 只落库、不做归并(归并是 C-0c);两源均非官方抓取(合规风险已登·限速/断点为生命线)。
"""
from __future__ import annotations

import json
import logging
import random
import threading
import time
from datetime import datetime
from typing import Any, Callable

from src.config.runtime_env import env_interval_seconds
from src.infrastructure.postgres import execute, fetch_all
from src.services.providers.baidu_concept_service import (
    THS_F10_URL,
    _http_get_text,
    _parse_ths_concepts,
)
from src.services.providers.eastmoney_client_service import (
    eastmoney_get_json,
    normalize_ts_code,
    ts_code_to_secid,
)
from src.services.stock.stock_metadata_service import get_stock_metadata_map

logger = logging.getLogger(__name__)

SLIST_URL = (
    "https://push2.eastmoney.com/api/qt/slist/get"
    "?secid={secid}&spt=3&pi=0&pz=200&po=1&fields=f12,f14,f3,f128"
)
SOURCE_SLIST = "eastmoney_slist"
SOURCE_F10_FALLBACK = "ths_f10_fallback"
DEFAULT_TTL_DAYS = 7   # 钉子一:刷新周期=断点 TTL(概念慢变·周刷)
DEFAULT_HOT_DAYS = 7   # ③ 热榜近 N 日 distinct
_ERRORS_CAP = 50       # errors 明细上限(超出记 truncated 计数·不静默丢)


def _slist_min_interval() -> float:
    # ST-5 settings 收口:经 runtime_env 统一读点(调用时读·语义保真)
    return env_interval_seconds("CONCEPT_SLIST_MIN_INTERVAL_SECONDS", 1.5)


# slist 专用节流(≥1.5s/股·探路证稳),叠加在 eastmoney_get_json 的 Part B 全局节流(≥1s)之上:
# 两道只会更慢更安全;锁在 sleep 期间持有 → 并发调用天然串行。
SLIST_MIN_INTERVAL = _slist_min_interval()
_slist_lock = threading.Lock()
_slist_last_call = [0.0]


def _slist_throttle() -> None:
    with _slist_lock:
        wait = SLIST_MIN_INTERVAL - (time.time() - _slist_last_call[0])
        if wait > 0:
            time.sleep(wait + random.uniform(0.05, 0.3))
        _slist_last_call[0] = time.time()


# ---------------------------------------------------------------------------
# slist 解析(纯函数)+ 单票拉取
# ---------------------------------------------------------------------------


def parse_slist_concepts(payload: dict[str, Any], *, stock_name: str | None = None) -> tuple[list[dict[str, Any]], int]:
    """`data.diff[]` → concepts 结构(纯函数):[{bk_code:f12, name:f14, is_leader:bool}]。

    f128=该板块的龙头股名 → is_leader = f128 与本票名**全等**(命中该票;子串会把短名误配)。
    返回 (concepts, data.total);data 缺/diff 空由调用方判失败(个股至少挂行业板块·探路最小 22)。
    """
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return [], 0
    diff = data.get("diff") or []
    if isinstance(diff, dict):  # push2 偶发 {index: row} 形状(与 clist 同族兜底)
        diff = list(diff.values())
    name_norm = str(stock_name or "").strip()
    concepts: list[dict[str, Any]] = []
    for row in diff:
        if not isinstance(row, dict):
            continue
        board_name = str(row.get("f14") or "").strip()
        if not board_name:
            continue
        leader = str(row.get("f128") or "").strip()
        concepts.append(
            {
                "bk_code": str(row.get("f12") or "").strip() or None,
                "name": board_name,
                "is_leader": bool(name_norm) and leader == name_norm,
            }
        )
    total = int(data.get("total") or 0)
    return concepts, total


def _slist_concepts_for(ts_code: str, stock_name: str | None) -> list[dict[str, Any]]:
    _slist_throttle()
    payload = eastmoney_get_json(
        SLIST_URL.format(secid=ts_code_to_secid(ts_code)),
        referer="https://quote.eastmoney.com/",
    )
    concepts, total = parse_slist_concepts(payload, stock_name=stock_name)
    if not concepts:
        # 空 diff=风控/劣化响应(个股维度必挂行业/风格板块)→ 判失败走 fallback,不写空覆盖好数据
        raise ValueError(f"slist empty diff (total={total})")
    return concepts


def _f10_concepts_for(ts_code: str) -> list[dict[str, Any]]:
    """F10 fallback:概念名为准(钉子二)·bk_code 置空;空解析=假绿风险 → 判失败不写库。"""
    short_code = ts_code.split(".")[0]
    html = _http_get_text(
        THS_F10_URL.format(code=short_code),
        encoding="gbk",
        referer="https://stockpage.10jqka.com.cn/",
    )
    items = _parse_ths_concepts(html)
    if not items:
        raise ValueError("F10 concept parse empty")
    return [
        {
            "bk_code": None,  # 钉子二:两源 bk_code 体系不同,fallback 行以 name 为准
            "name": str(item.get("name") or "").strip(),
            "is_leader": any(str(l.get("code") or "") == short_code for l in (item.get("leaders") or [])),
        }
        for item in items
        if str(item.get("name") or "").strip()
    ]


# ---------------------------------------------------------------------------
# 落库(钉子二·全量替换)+ 断点(钉子一)+ 种子集(③ 四源)
# ---------------------------------------------------------------------------


def _save_attribution(
    *,
    ts_code: str,
    stock_name: str | None,
    industry: str | None,
    concepts: list[dict[str, Any]],
    source: str,
) -> None:
    leader_concepts = [c["name"] for c in concepts if c.get("is_leader")]
    leadership = {"is_leader": bool(leader_concepts), "leader_concepts": leader_concepts}
    execute(
        # tenant-ok: 全局概念归属表(非 user-scoped)。
        # 钉子二:concepts = EXCLUDED.concepts 整体覆盖(全量替换·非 merge——增量永删不掉旧归属)
        """
        INSERT INTO stock_concept_attributions (
            ts_code, stock_name, industry, concepts, leadership, source, fetched_at, updated_at
        )
        VALUES (
            :ts_code, :stock_name, :industry, CAST(:concepts AS jsonb),
            CAST(:leadership AS jsonb), :source, CAST(:fetched_at AS timestamptz), now()
        )
        ON CONFLICT (ts_code) DO UPDATE SET
            stock_name = EXCLUDED.stock_name,
            industry = EXCLUDED.industry,
            concepts = EXCLUDED.concepts,
            leadership = EXCLUDED.leadership,
            source = EXCLUDED.source,
            fetched_at = EXCLUDED.fetched_at,
            updated_at = now()
        """,
        {
            "ts_code": ts_code,
            "stock_name": stock_name,
            "industry": industry,
            "concepts": json.dumps(concepts, ensure_ascii=False),
            "leadership": json.dumps(leadership, ensure_ascii=False),
            "source": source,
            "fetched_at": datetime.now().isoformat(timespec="seconds"),
        },
    )


def _recent_ingested_ts_codes(*, ttl_days: int = DEFAULT_TTL_DAYS) -> set[str]:
    """钉子一:断点键 (ts_code, fetched_at)——fetched_at 超 TTL 视同未跑(只服务单轮中断恢复)。

    只认 C-0b 两来源的行:交互路径(baidu_concept_service)写的行结构不同(无 bk_code),
    不算 C-0b「已跑」,照常重拉覆盖成结构化行。
    """
    rows = fetch_all(
        # tenant-ok: 全局概念归属表。
        """
        SELECT ts_code FROM stock_concept_attributions
        WHERE source IN (:src_main, :src_fb)
          AND fetched_at >= now() - make_interval(days => CAST(:ttl_days AS integer))
        """,
        {"src_main": SOURCE_SLIST, "src_fb": SOURCE_F10_FALLBACK, "ttl_days": int(ttl_days)},
    )
    return {str(r["ts_code"]).upper() for r in rows if r.get("ts_code")}


def concept_seed_universe(*, hot_days: int = DEFAULT_HOT_DAYS) -> list[str]:
    """③ 四源种子集(防偏食):mapping 涉及票 ∪ 候选池 ∪ 持仓 ∪ 热榜近 N 日。

    「我们知道的 + 市场在炒的」——纯三源会让 C-0c 归并出存量视野回声。
    a_share_mappings 不过滤 status(采集范围豁免:DEMOTED 票的概念归属仍有采集价值,
    非事件消费链;消费侧 status 纪律见 test_mapping_snapshot 封闭清单)。
    """
    rows = fetch_all(
        # tenant-ok: 种子集=全体用户并集(全局拉一次·概念数据全局共享)。
        """
        SELECT DISTINCT ts_code FROM (
            SELECT ts_code FROM a_share_mappings
            UNION
            SELECT ts_code FROM watchlist WHERE status = 'ACTIVE'
            UNION
            SELECT ts_code FROM account_positions WHERE status = 'ACTIVE' AND quantity > 0
            UNION
            SELECT ts_code FROM ts_ths_hot_stocks
            WHERE list_type = 'normal'
              AND trade_date >= CURRENT_DATE - CAST(:hot_days AS integer)
        ) t
        WHERE ts_code IS NOT NULL
        ORDER BY ts_code
        """,
        {"hot_days": int(hot_days)},
    )
    return [str(r["ts_code"]).upper() for r in rows if r.get("ts_code")]


def concept_coverage_stats() -> dict[str, Any]:
    """收口统计(C-0b→C-0c 交接):票数/fallback 占比/去重板块数(LLM 归并预算+denylist 定参依据)。"""
    counts = fetch_all(
        # tenant-ok: 全局概念归属表聚合。
        """
        SELECT count(*) AS stocks,
               count(*) FILTER (WHERE source = :src_fb) AS fallback_stocks
        FROM stock_concept_attributions
        WHERE source IN (:src_main, :src_fb)
        """,
        {"src_main": SOURCE_SLIST, "src_fb": SOURCE_F10_FALLBACK},
    )
    boards = fetch_all(
        # tenant-ok: 全局概念归属表聚合(concepts 列是 JSON → CAST 后展开)。
        """
        SELECT count(DISTINCT elem->>'name') AS distinct_boards
        FROM stock_concept_attributions,
             LATERAL jsonb_array_elements(CAST(concepts AS jsonb)) AS elem
        WHERE source IN (:src_main, :src_fb)
        """,
        {"src_main": SOURCE_SLIST, "src_fb": SOURCE_F10_FALLBACK},
    )
    stocks = int((counts[0] if counts else {}).get("stocks") or 0)
    fallback_stocks = int((counts[0] if counts else {}).get("fallback_stocks") or 0)
    return {
        "stocks": stocks,
        "fallback_stocks": fallback_stocks,
        "fallback_ratio": round(fallback_stocks / stocks, 3) if stocks else None,
        "distinct_boards": int((boards[0] if boards else {}).get("distinct_boards") or 0),
    }


# ---------------------------------------------------------------------------
# 主入口(批量 job 调·serial ≥1.5s·断点续跑·健康登记)
# ---------------------------------------------------------------------------


def run_concept_attribution_sync(
    ts_codes: list[str] | None = None,
    *,
    ttl_days: int = DEFAULT_TTL_DAYS,
    hot_days: int = DEFAULT_HOT_DAYS,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """v1 种子集串行拉取:slist 主源 → 票级失败 F10 fallback → 双失败记 errors(DE-FAB·失败隔离)。"""
    if ts_codes:
        codes = [normalize_ts_code(str(c)) for c in ts_codes if str(c).strip()]
    else:
        codes = concept_seed_universe(hot_days=hot_days)
    codes = [c for c in codes if c]
    fresh = _recent_ingested_ts_codes(ttl_days=ttl_days) if ttl_days > 0 else set()
    pending = [c for c in codes if c not in fresh]
    meta = get_stock_metadata_map(pending) if pending else {}

    ok_slist = 0
    fallback_ok = 0
    fallback_attempted = 0
    failed = 0
    errors: list[dict[str, Any]] = []
    errors_truncated = 0
    cancelled = False
    for idx, code in enumerate(pending):
        if cancel_check is not None and cancel_check():
            cancelled = True  # 断点续跑(钉子一)接手:下轮跳过已入库的新鲜票
            break
        local = meta.get(code) or {}
        stock_name = local.get("name")
        industry = local.get("industry")
        slist_error: str | None = None
        try:
            concepts = _slist_concepts_for(code, stock_name)
            _save_attribution(ts_code=code, stock_name=stock_name, industry=industry, concepts=concepts, source=SOURCE_SLIST)
            ok_slist += 1
            continue
        except Exception as exc:  # noqa: BLE001 - 票级失败走 fallback·不断轮
            slist_error = str(exc)[:200]
        fallback_attempted += 1
        try:
            concepts = _f10_concepts_for(code)
            _save_attribution(ts_code=code, stock_name=stock_name, industry=industry, concepts=concepts, source=SOURCE_F10_FALLBACK)
            fallback_ok += 1
        except Exception as f10_exc:  # noqa: BLE001 - DE-FAB:双失败如实记·继续下一票
            failed += 1
            if len(errors) < _ERRORS_CAP:
                errors.append({"ts_code": code, "slist_error": slist_error, "f10_error": str(f10_exc)[:200]})
            else:
                errors_truncated += 1
        if (idx + 1) % 50 == 0:
            logger.info("concept ingest progress %s/%s (slist=%s f10=%s failed=%s)", idx + 1, len(pending), ok_slist, fallback_ok, failed)

    _report_health(ok_slist=ok_slist, slist_attempted=ok_slist + fallback_attempted, fallback_ok=fallback_ok, fallback_attempted=fallback_attempted, errors=errors)
    coverage: dict[str, Any] | None
    try:
        coverage = concept_coverage_stats()
    except Exception as exc:  # noqa: BLE001 - 统计失败不吞主结果
        logger.warning("concept coverage stats failed: %s", exc)
        coverage = None
    return {
        "universe": len(codes),
        "skipped_fresh": len(codes) - len(pending),  # 钉子一:TTL 内已跑
        "pending": len(pending),
        "ok_slist": ok_slist,
        "fallback_f10": fallback_ok,
        "failed": failed,
        "cancelled": cancelled,
        "degraded": bool(errors or errors_truncated or cancelled),
        "errors": errors,
        "errors_truncated": errors_truncated,
        "coverage": coverage,
    }


def _report_health(*, ok_slist: int, slist_attempted: int, fallback_ok: int, fallback_attempted: int, errors: list[dict[str, Any]]) -> None:
    """⑤ 数据源健康登记(slist/F10 各源成功率);上报失败不影响主流程。"""
    try:
        from src.services.data_sync.data_source_health_service import record_source_health

        if slist_attempted:
            status = "OK" if ok_slist == slist_attempted else ("DEGRADED" if ok_slist else "FAIL")
            record_source_health(
                source_key="concept:eastmoney_slist",
                label="概念归属·东财 slist(主源)",
                category="concept_attribution",
                status=status,
                sample_size=ok_slist,
                error_message=(errors[0].get("slist_error") if (errors and status != "OK") else None),
            )
        if fallback_attempted:
            status = "OK" if fallback_ok == fallback_attempted else ("DEGRADED" if fallback_ok else "FAIL")
            record_source_health(
                source_key="concept:ths_f10_fallback",
                label="概念归属·同花顺 F10(fallback)",
                category="concept_attribution",
                status=status,
                sample_size=fallback_ok,
                error_message=(errors[0].get("f10_error") if (errors and status != "OK") else None),
            )
    except Exception:  # noqa: BLE001
        logger.debug("concept health report failed", exc_info=True)
