"""K-5 盘前简报 sector_digests(五钉 + SECTOR-DIGEST-COVERAGE 覆盖重构·CONTRACT-FINAL K-5)。

契约(覆盖重构 2026-07-15):`sector_digests: [{sector, status, reason?, points}]`——
**每个结构赛道恒有一条**·status 五态:ready / no_actionable_signal / insufficient_news /
llm_omitted / invalid_citations。核心地基:**代码保结构覆盖(12/12)·模型保观点覆盖(不设
100% 硬目标)**;★禁 prompt「必须 12 赛道」逼补造(DE-FAB)——信任模型放弃、审查模型断言。
- 钉① sector 口径=`news_articles.sector_hint`(A-4 rss_track 12 赛道·非 mapping topics);
  取数改**均衡**:PARTITION BY sector_hint 每赛道封顶(替全局最新 500·防 macro/tech 挤压小赛道)。
- 钉② LLM=报告线(REPORT-LINE-SWITCH:DeepSeek v4-pro override);批合成首轮单 call +
  missing 赛道**补问一轮**(仅缺失赛道·同赛道证据·上限一轮不递归·仍缺=llm_omitted 定态)。
- 钉③ 门槛 N≥3 + 交易日历窗口 + cites 硬校验保留——但**丢弃转状态**(赛道不凭空消失:
  引用全废=invalid_citations·模型显式弃权=no_actionable_signal)。
- 钉⑤ 诚实降级:LLM 失败/解析失败才 degraded=true+reason;「真无新闻」=正常态
  (insufficient_news 显式可见·非隐形)。meta 双覆盖率:structural(恒 12/12)/
  evidence_backed(=ready 数)+ llm_omitted 计数(模型质量哨兵)。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, time
from typing import Any, Callable

from src.infrastructure.postgres import fetch_all, fetch_val
from src.services.public_error_service import PREMARKET_SECTOR_LLM, capture_public_exception

logger = logging.getLogger(__name__)

TASK_TYPE = "sector_digest"               # 报告线预算键(REPORT-LINE-SWITCH 096cdac:走 DeepSeek v4-pro override·5.5 退场)
SECTOR_DIGEST_MIN_NEWS = 3                # 钉③:sector 近窗 news ≥3 才出 digest
_WINDOW_CUTOFF = time(15, 0)              # 上一交易日收盘时刻(窗口起点)
_PER_SECTOR_NEWS_LIMIT = 35               # 覆盖重构①:每赛道近窗上限(30-40 档取中·均衡取数)
_TITLE_MAX = 120
_SUMMARY_MAX = 200

# 覆盖重构③:结构赛道全集(=data/rss_track_sources.json industries 12 keys·契约覆盖分母;
# 变更需同步该 json——单测有对账哨兵防漂移)。
STRUCTURAL_SECTORS: tuple[str, ...] = (
    "ai", "semi", "robot", "auto", "energy", "bio",
    "space", "security", "tech", "consumer", "macro", "science",
)

STATUS_READY = "ready"
STATUS_NO_SIGNAL = "no_actionable_signal"
STATUS_INSUFFICIENT = "insufficient_news"
STATUS_LLM_OMITTED = "llm_omitted"
STATUS_INVALID_CITATIONS = "invalid_citations"

_SYSTEM_PROMPT = (
    "你是 A 股盘前简报的赛道要点撰写助手。输入是若干赛道(sector)各自的隔夜/近日新闻列表"
    "(带 news_id)。任务:为每个赛道提炼 1-3 条盘前要点。规则:"
    "1) 每条要点必须给 cites(支撑该要点的 news_id 列表·只能用输入里的 id·禁止编造);"
    "2) 要点写「发生了什么+对 A 股该赛道的含义」,一句话一条,不堆砌;"
    # 覆盖重构②:弃权显式化——「跳过不返」与「诚实弃权」要可分(前者=遗漏经补问后判
    # llm_omitted·后者=no_actionable_signal)。★不逼输出观点:空数组=合法弃权·凑数即造假。
    "3) 输入中的每个赛道都在输出里给一个条目;某赛道提炼不出可执行要点,就把该赛道的 points"
    " 设为空数组(诚实弃权),禁止为凑数编造要点;"
    # REPORT-LINE-SWITCH 钉③a(保真守卫·2026-07-15):防实体幻觉/确定性升级(抽审曾见「GPT-5.6」类编造)
    "4) 未经输入确认的措辞不得升级确定性(输入为传闻/拟/预期就不得写成已发生/将发生),"
    "且不得出现输入之外的公司、产品、型号等实体名;"
    '只返回合法 JSON:{"sectors":[{"sector":"赛道key","points":[{"text":"...","cites":[123]}]}]}'
)


def previous_trade_date(today: date) -> date | None:
    """上一交易日(严格 < today 的最近开市日·trade_calendar 口径)。表缺/无行 → None(降级)。"""
    value = fetch_val(
        # tenant-ok: 全局交易日历。
        """
        SELECT MAX(cal_date)
        FROM trade_calendar
        WHERE cal_date < :today AND COALESCE(is_open, 0) = 1
        """,
        {"today": today},
    )
    return value if isinstance(value, date) else None


def _window_start(now: datetime) -> datetime | None:
    prev = previous_trade_date(now.date())
    if prev is None:
        return None
    return datetime.combine(prev, _WINDOW_CUTOFF)


def _load_sector_news(window_start: datetime) -> list[dict[str, Any]]:
    """钉①+覆盖重构①:近窗赛道 RSS 新闻**均衡取数**——PARTITION BY sector_hint 每赛道
    封顶 _PER_SECTOR_NEWS_LIMIT(替原「全局最新 500」:macro/tech 高产赛道会把小赛道挤出
    窗口=结构覆盖被取数层先破坏);RETRACTED 排除。"""
    return fetch_all(
        # tenant-ok: 全局新闻语料(共享盘前简报输入·无用户数据)。
        """
        SELECT id, title, summary, sector_hint
        FROM (
            SELECT id, title, summary, sector_hint,
                   ROW_NUMBER() OVER (
                       PARTITION BY sector_hint
                       ORDER BY COALESCE(published_at, created_at) DESC, id DESC
                   ) AS rn
            FROM news_articles
            WHERE sector_hint IS NOT NULL AND sector_hint <> ''
              AND COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'
              AND COALESCE(published_at, created_at) >= :window_start
        ) ranked
        WHERE rn <= :per_sector
        ORDER BY sector_hint, rn
        """,
        {"window_start": window_start, "per_sector": _PER_SECTOR_NEWS_LIMIT},
    )


def _group_qualified_sectors(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """钉③门槛:按 sector_hint 分组·N≥3 才出(不足的 sector 静默不出=正常空非降级)。"""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row["sector_hint"]), []).append(row)
    return {sector: news for sector, news in sorted(grouped.items()) if len(news) >= SECTOR_DIGEST_MIN_NEWS}


def _digest_prompt(qualified: dict[str, list[dict[str, Any]]]) -> str:
    payload = {
        "sectors": [
            {
                "sector": sector,
                "news": [
                    {
                        "news_id": int(row["id"]),
                        "title": str(row.get("title") or "")[:_TITLE_MAX],
                        "summary": str(row.get("summary") or "")[:_SUMMARY_MAX],
                    }
                    for row in news
                ],
            }
            for sector, news in qualified.items()
        ]
    }
    return (
        "以下是各赛道近窗新闻,请按系统规则输出每个赛道的盘前要点 JSON:\n"
        + json.dumps(payload, ensure_ascii=False)
    )


_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _parse_digest_reply(content: str | None) -> list[dict[str, Any]] | None:
    if not content:
        return None
    match = _JSON_OBJECT_RE.search(str(content))
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except (TypeError, ValueError):
        return None
    sectors = parsed.get("sectors") if isinstance(parsed, dict) else None
    return sectors if isinstance(sectors, list) else None


def _validate_cites(
    sectors_reply: list[dict[str, Any]],
    qualified: dict[str, list[dict[str, Any]]],
    input_ids: set[int],
) -> dict[str, dict[str, Any]]:
    """钉③ cites 硬校验(确定性·LLM 后代码执行)+覆盖重构④:**丢弃转状态、赛道不凭空消失**。
    - point 保留条件 = cites 非空 且 全部 ∈ 本次输入集;幻觉 id / 空 cites → point 整条丢弃;
    - LLM 编造/越界 sector 名照旧整条丢(输入集外无据);
    - 返回 per-sector `{sector: {"raw_count": 模型返的 point 数, "points": 过门的}}`——
      raw_count>0 且 points 空 = 引用全废(invalid_citations);raw_count==0 = 显式弃权
      (no_actionable_signal);sector 不在 map = 模型未返(llm_omitted 候选·先补问)。
    """
    out: dict[str, dict[str, Any]] = {}
    for entry in sectors_reply:
        if not isinstance(entry, dict):
            continue
        sector = str(entry.get("sector") or "")
        if sector not in qualified:
            continue  # LLM 编造/越界 sector 丢弃(输入集外无据)
        raw_points = [p for p in (entry.get("points") or []) if isinstance(p, dict)]
        points: list[dict[str, Any]] = []
        for point in raw_points:
            text = str(point.get("text") or "").strip()
            raw_cites = point.get("cites") or []
            cites = [int(c) for c in raw_cites if isinstance(c, (int, str)) and str(c).lstrip("-").isdigit()]
            if not text or not cites:
                continue  # 无据不入:空 text/空 cites 整条丢
            if any(cite not in input_ids for cite in cites):
                continue  # 幻觉 id 整条丢(确定性·非 prompt 自觉)
            points.append({"text": text, "cites": cites})
        slot = out.setdefault(sector, {"raw_count": 0, "points": []})
        slot["raw_count"] += len(raw_points)
        slot["points"].extend(points)
    return out


def _assemble_digests(
    *,
    qualified: dict[str, list[dict[str, Any]]],
    reply_map: dict[str, dict[str, Any]],
    rows_by_sector: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], int, int]:
    """覆盖重构③:每个结构赛道恒一条(五态)。返回 (digests, ready 数, llm_omitted 数)。"""
    digests: list[dict[str, Any]] = []
    ready = 0
    omitted = 0
    for sector in STRUCTURAL_SECTORS:
        news_count = len(rows_by_sector.get(sector) or [])
        if sector not in qualified:
            digests.append(
                {
                    "sector": sector,
                    "status": STATUS_INSUFFICIENT,
                    "reason": f"近窗新闻 {news_count} 条(门槛 {SECTOR_DIGEST_MIN_NEWS})",
                    "points": [],
                }
            )
            continue
        info = reply_map.get(sector)
        if info is None:
            omitted += 1
            digests.append(
                {
                    "sector": sector,
                    "status": STATUS_LLM_OMITTED,
                    "reason": "模型两轮均未返回该赛道(质量哨兵)",
                    "points": [],
                }
            )
        elif info["points"]:
            ready += 1
            digests.append({"sector": sector, "status": STATUS_READY, "points": info["points"]})
        elif info["raw_count"] > 0:
            digests.append(
                {
                    "sector": sector,
                    "status": STATUS_INVALID_CITATIONS,
                    "reason": f"{info['raw_count']} 条要点引用校验未过(幻觉 id/空 cites 整条丢)",
                    "points": [],
                }
            )
        else:
            digests.append(
                {
                    "sector": sector,
                    "status": STATUS_NO_SIGNAL,
                    "reason": "达标语料下模型诚实弃权",
                    "points": [],
                }
            )
    return digests, ready, omitted


def _default_llm_call(
    *,
    family_id: int | None,
    user_id: int | None,
    llm_profile_id: int | None,
) -> Callable[[str], str]:
    def call(prompt: str) -> str:
        from src.domain.schemas import LLMChatRequest
        from src.services.llm.llm_service import chat

        out = chat(
            LLMChatRequest(
                task_type=TASK_TYPE,  # 报告线 5.5(不在 TASK_PROVIDER_OVERRIDE·闭集测试守)
                system=_SYSTEM_PROMPT,
                prompt=prompt,
                temperature=0.2,
                max_tokens=2500,  # 批合成:12 赛道×≤3 条要点·单 call 盘前时延预算内
                family_id=family_id,
                user_id=user_id,
                llm_profile_id=llm_profile_id,
            )
        )
        if out.get("llm_degraded"):
            raise RuntimeError(str(out.get("degraded_reason") or "llm degraded"))
        return str(out.get("content") or "")

    return call


def _coverage_meta(*, ready: int, omitted: int, structural_covered: int) -> dict[str, Any]:
    total = len(STRUCTURAL_SECTORS)
    return {
        "structural_coverage": {"covered": structural_covered, "total": total},
        "evidence_backed_coverage": {"covered": ready, "total": total},
        "llm_omitted": omitted,
    }


def build_sector_digests(
    llm_call: Callable[[str], str] | None = None,
    *,
    now: datetime | None = None,
    family_id: int | None = None,
    user_id: int | None = None,
    llm_profile_id: int | None = None,
) -> dict[str, Any]:
    """返回 {sector_digests, degraded, degrade_reasons, stats, structural_coverage,
    evidence_backed_coverage, llm_omitted}。正常径 sector_digests **恒 12 条**(五态);
    degraded(LLM 首轮/解析/日历失败)保持空数组 + 覆盖率 0(O-A 诚实态·钉⑤)。"""
    now = now or datetime.now()
    empty = {
        "sector_digests": [],
        "degraded": False,
        "degrade_reasons": [],
        "stats": {},
        **_coverage_meta(ready=0, omitted=0, structural_covered=0),
    }
    window_start = _window_start(now)
    if window_start is None:
        # 日历缺失=基础设施异常(非「真无新闻」)→ degraded 让运维分得出两种空
        return {**empty, "degraded": True, "degrade_reasons": [{"stage": "calendar", "reason": "trade_calendar 无上一交易日"}]}
    rows = _load_sector_news(window_start)
    rows_by_sector: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        rows_by_sector.setdefault(str(row["sector_hint"]), []).append(row)
    qualified = _group_qualified_sectors(rows)
    stats = {
        "window_start": window_start.isoformat(timespec="seconds"),
        "news_total": len(rows),
        "sectors_qualified": sorted(qualified),
        "sectors_below_threshold": sorted(set(rows_by_sector) - set(qualified)),
    }
    if not qualified:
        # 覆盖重构:真无达标语料 ≠ 隐形——12 条全 insufficient_news(结构覆盖仍 12/12·非 degraded)
        digests, ready, omitted = _assemble_digests(qualified={}, reply_map={}, rows_by_sector=rows_by_sector)
        return {
            **empty,
            "sector_digests": digests,
            "stats": stats,
            **_coverage_meta(ready=ready, omitted=omitted, structural_covered=len(digests)),
        }

    if llm_call is None:
        llm_call = _default_llm_call(family_id=family_id, user_id=user_id, llm_profile_id=llm_profile_id)
    try:
        content = llm_call(_digest_prompt(qualified))  # 批合成:首轮一次 call 带全部达标 sector
    except Exception as exc:  # noqa: BLE001 - 钉⑤:LLM 失败显式降级·不静默混同真空
        reason = capture_public_exception(
            logger,
            exc,
            category=PREMARKET_SECTOR_LLM,
            context="sector_digest.initial_llm",
        )
        return {**empty, "stats": stats, "degraded": True,
                "degrade_reasons": [{"stage": "llm", "reason": reason}]}
    sectors_reply = _parse_digest_reply(content)
    if sectors_reply is None:
        return {**empty, "stats": stats, "degraded": True,
                "degrade_reasons": [{"stage": "parse", "reason": "llm 输出不可解析"}]}
    input_ids = {int(row["id"]) for news in qualified.values() for row in news}
    reply_map = _validate_cites(sectors_reply, qualified, input_ids)

    # 覆盖重构②:missing 赛道补问一轮(仅缺失赛道·喂同赛道证据保确定性·上限一轮不递归;
    # 补问失败/仍缺 → llm_omitted 定态·不翻整体 degraded[首轮主产出在],降级理由留痕)。
    degrade_reasons: list[dict[str, Any]] = []
    missing = [sector for sector in qualified if sector not in reply_map]
    if missing:
        stats["followup_sectors"] = sorted(missing)
        followup_input = {sector: qualified[sector] for sector in missing}
        try:
            followup_content = llm_call(_digest_prompt(followup_input))
            followup_reply = _parse_digest_reply(followup_content)
        except Exception as exc:  # noqa: BLE001 - 补问是增量·失败不毁首轮产出
            followup_reply = None
            reason = capture_public_exception(
                logger,
                exc,
                category=PREMARKET_SECTOR_LLM,
                context="sector_digest.followup_llm",
            )
            degrade_reasons.append({"stage": "followup_llm", "reason": reason})
        if followup_reply is not None:
            followup_map = _validate_cites(followup_reply, followup_input, input_ids)
            for sector, info in followup_map.items():
                reply_map.setdefault(sector, info)  # 只补缺·不覆盖首轮

    digests, ready, omitted = _assemble_digests(
        qualified=qualified, reply_map=reply_map, rows_by_sector=rows_by_sector
    )
    return {
        "sector_digests": digests,
        "degraded": False,
        "degrade_reasons": degrade_reasons,
        "stats": stats,
        **_coverage_meta(ready=ready, omitted=omitted, structural_covered=len(digests)),
    }
