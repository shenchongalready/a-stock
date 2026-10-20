"""阶段7：盘前分析工作流。

这是 LangGraph 风格的轻量实现：每个节点是一个纯函数，接受并返回 state dict，
通过显式 DAG 顺序执行。不依赖 LangGraph 包本身，但保留与 LangGraph 兼容的写法，
后续可以无缝替换为 `from langgraph.graph import StateGraph`。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Callable

from src.config import scoring_constants as scoring
from src.domain.schemas import LLMChatRequest
from src.infrastructure.llm_client import LLMClientError
from src.services.account import account_workspace_service
from src.services.data_sync.data_freshness import latest_closed_trade_date
from src.services.data_sync.data_quality_gate_service import assess_required_datasets
from src.services.llm.llm_service import PROMPT_TEMPLATES, chat as llm_chat
from src.services.news_service import list_holding_related_news, list_news
from src.services.ops.notification_service import notify
from src.services.public_error_service import (
    PREMARKET_LLM,
    PREMARKET_NODE,
    capture_public_exception,
    project_premarket_degrade_reasons,
    project_public_error,
)
from src.services.report.report_service import find_existing_report_by_business_key, save_report
from src.services.providers.ths_hot_service import attribute_strong_stocks, fetch_hot_stocks
from src.workflows.engine import run_workflow
from src.workflows.report_input_budget import budget_markdown_prompt
from src.utils.coercion import to_float_loose as _to_float

logger = logging.getLogger(__name__)


PreMarketState = dict[str, Any]
PREMARKET_PROMPT_TOKEN_BUDGET = 16_000
_PREMARKET_PROMPT_PRIORITY = (
    "投资组合",
    "持仓明细",
    "已识别风险",
    "全局市场氛围",
    "持仓相关新闻",
    "强势股归因（同花顺热榜·上一交易日涨幅 ≥ 7%）",
    "全局新闻",
)


def load_portfolio_node(state: PreMarketState) -> PreMarketState:
    account_id = state.get("account_id")
    user_id = state.get("user_id")

    if user_id is not None:
        if account_id is not None:
            account = account_workspace_service.assert_account_owned(int(user_id), int(account_id))
            positions = account_workspace_service.list_positions(int(user_id), int(account_id), realtime=True)
        else:
            account = {
                "id": None,
                "account_name": "全部投资账户",
                "broker_name": "ALL",
            }
            positions = account_workspace_service.list_positions(int(user_id), None, realtime=True)
        state["portfolio"] = {
            "id": account.get("id"),
            "name": account.get("account_name") or "投资账户",
            "strategy": account.get("broker_name") or "ACCOUNT",
            "account_id": account.get("id"),
            "scope": "account" if account_id is not None else "all_accounts",
        }
        state["positions"] = positions
        state["holding_ts_codes"] = sorted({str(row.get("ts_code")) for row in positions if row.get("ts_code")})
        return state

    state["portfolio"] = {"id": None, "name": "系统公共市场", "strategy": "SYSTEM", "account_id": None, "scope": "system"}
    state["positions"] = []
    state["holding_ts_codes"] = []
    return state


def fetch_market_data_node(state: PreMarketState) -> PreMarketState:
    ts_codes: list[str] = state.get("holding_ts_codes") or []
    quotes: dict[str, dict[str, Any]] = {}
    if ts_codes:
        from src.services.market.market_data_service import latest_daily_quote_by_codes

        latest = latest_daily_quote_by_codes(ts_codes)
        for ts_code in ts_codes:
            row = latest.get(ts_code.upper())
            if row:
                quotes[ts_code] = row
    state["latest_quotes"] = quotes
    return state


def fetch_holding_news_node(state: PreMarketState) -> PreMarketState:
    related = list_holding_related_news(
        portfolio_id=None,
        account_id=state.get("account_id"),
        ts_codes=state.get("holding_ts_codes") or [],
        limit=20,
    )
    state["holding_news"] = related.get("news") or []
    return state


def fetch_global_news_node(state: PreMarketState) -> PreMarketState:
    state["global_news"] = list_news(limit=15)
    return state


def fetch_hot_attribution_node(state: PreMarketState) -> PreMarketState:
    """抓同花顺热榜 + 归因今日强势股，给报告作为题材线索。

    失败不阻塞 workflow（接口偶发 502 可能），但须打 degraded 标记（修复车 SF-3·对齐
    sector_digest 惯例）——「热榜源失败」与「今日无强势股」在报告里可区分。
    """
    try:
        rows = fetch_hot_stocks(hot_type="hour", limit=100)
        strong = attribute_strong_stocks(rows, min_pct_chg=7.0, top_n=15)
        state["hot_stocks"] = rows[:30]
        state["strong_stocks"] = strong
        state["hot_attribution_meta"] = {"degraded": False}
    except Exception as exc:  # noqa: BLE001
        reason = capture_public_exception(
            logger,
            exc,
            category=PREMARKET_NODE,
            context="premarket.fetch_hot_attribution",
        )
        state["hot_stocks"] = []
        state["strong_stocks"] = []
        state["hot_attribution_meta"] = {
            "degraded": True,
            "degrade_reasons": [{"stage": "node", "reason": reason}],
        }
    return state


def analyze_global_market_node(state: PreMarketState) -> PreMarketState:
    """汇总全局新闻的情绪与影响等级，给出粗粒度的市场氛围标签。"""
    news = state.get("global_news") or []
    if not news:
        state["global_market"] = {
            "tone": "UNKNOWN",
            "positive": 0,
            "negative": 0,
            "neutral": 0,
            "high_impact": 0,
            "headlines": [],
        }
        return state

    positive = sum(1 for n in news if (n.get("sentiment") or "").upper() == "POSITIVE")
    negative = sum(1 for n in news if (n.get("sentiment") or "").upper() == "NEGATIVE")
    neutral = sum(1 for n in news if (n.get("sentiment") or "").upper() in {"NEUTRAL", "MIXED", ""})
    high_impact = sum(1 for n in news if (n.get("impact_level") or "").upper() in {"HIGH", "CRITICAL"})

    dominance = scoring.PREMARKET_SENTIMENT_DOMINANCE_RATIO
    if negative > positive * dominance or high_impact >= scoring.PREMARKET_HIGH_IMPACT_BEARISH_MIN:
        tone = "BEARISH"
    elif positive > negative * dominance:
        tone = "BULLISH"
    else:
        tone = "NEUTRAL"

    headlines = [
        {
            "title": n.get("title"),
            "source": n.get("source"),
            "sentiment": n.get("sentiment"),
            "impact_level": n.get("impact_level"),
        }
        for n in news[:5]
    ]
    state["global_market"] = {
        "tone": tone,
        "positive": positive,
        "negative": negative,
        "neutral": neutral,
        "high_impact": high_impact,
        "headlines": headlines,
    }
    return state


def analyze_portfolio_node(state: PreMarketState) -> PreMarketState:
    positions: list[dict[str, Any]] = state.get("positions") or []
    total_value = 0.0
    total_pnl = 0.0
    enriched: list[dict[str, Any]] = []
    for pos in positions:
        market_value = _to_float(pos.get("market_value")) or 0.0
        floating_pnl = _to_float(pos.get("floating_pnl")) or 0.0
        floating_pnl_ratio = _to_float(pos.get("floating_pnl_ratio"))
        total_value += market_value
        total_pnl += floating_pnl
        enriched.append(
            {
                "ts_code": pos.get("ts_code"),
                "stock_name": pos.get("stock_name"),
                "quantity": _to_float(pos.get("quantity")),
                "avg_cost": _to_float(pos.get("avg_cost")),
                "latest_price": _to_float(pos.get("latest_price")),
                "market_value": market_value,
                "floating_pnl": floating_pnl,
                "floating_pnl_ratio": floating_pnl_ratio,
                "strategy_tags": pos.get("strategy_tags"),
            }
        )

    enriched.sort(key=lambda p: p["floating_pnl_ratio"] if p["floating_pnl_ratio"] is not None else -1e9, reverse=True)
    summary = {
        "position_count": len(enriched),
        "total_market_value": total_value,
        "total_floating_pnl": total_pnl,
        # B2(2026-07-10):口径统一 hero(account_workspace floating_pnl/cost_amount)——盈亏比=浮盈/成本,
        # cost=市值−浮盈;原 pnl/市值 为市值基准(亏损时分母同缩→夸大亏损率·两处口径打架)
        "total_floating_pnl_ratio": (total_pnl / (total_value - total_pnl)) if (total_value - total_pnl) else None,
        "top_gainers": enriched[:3],
        "top_losers": list(reversed(enriched[-3:])) if len(enriched) >= 1 else [],
    }
    state["portfolio_summary"] = summary
    state["positions_enriched"] = enriched
    return state


def assess_risk_node(state: PreMarketState) -> PreMarketState:
    holding_news: list[dict[str, Any]] = state.get("holding_news") or []
    risks: list[dict[str, Any]] = []
    for news in holding_news:
        impact = (news.get("impact_level") or "").upper()
        sentiment = (news.get("sentiment") or "").upper()
        if impact in {"HIGH", "CRITICAL"} or sentiment == "NEGATIVE":
            risks.append(
                {
                    "title": news.get("title"),
                    "source": news.get("source"),
                    "impact_level": impact or "LOW",
                    "sentiment": sentiment or "NEUTRAL",
                    "matched_ts_codes": news.get("matched_ts_codes"),
                    "url": news.get("url"),
                }
            )
    for pos in state.get("positions_enriched") or []:
        ratio = pos.get("floating_pnl_ratio")
        if ratio is not None and ratio <= scoring.PREMARKET_FLOATING_LOSS_WARN:
            risks.append(
                {
                    "title": f"持仓 {pos.get('ts_code')} 浮亏 {ratio:.2%}",
                    "source": "portfolio",
                    "impact_level": "HIGH" if ratio <= scoring.PREMARKET_FLOATING_LOSS_HIGH else "MEDIUM",
                    "sentiment": "NEGATIVE",
                    "matched_ts_codes": [pos.get("ts_code")],
                }
            )
    state["risks"] = risks
    return state


def _build_user_prompt(state: PreMarketState) -> str:
    portfolio = state.get("portfolio") or {}
    summary = state.get("portfolio_summary") or {}
    positions = state.get("positions_enriched") or []
    holding_news = state.get("holding_news") or []
    global_news = state.get("global_news") or []
    global_market = state.get("global_market") or {}
    risks = state.get("risks") or []
    today = state.get("trade_date") or date.today().isoformat()

    lines: list[str] = []
    lines.append(f"# 盘前分析输入 (报告日 {today})")
    # PREMARKET-DATE-SEMANTICS ②(2026-07-16 红线):双 as-of 显式标注——盘前时刻行情/
    # 涨跌幅全是上一交易日收盘值,不标注则模型把昨收写成「今日」(report 136 实锤)。
    lines.append(
        f"- ★数据口径:行情/估值/涨跌幅数据截至 {state.get('market_data_as_of') or 'N/A'}(最新已收盘交易日·非报告日);"
        f"新闻/热榜信息截至 {state.get('news_cutoff_at') or 'N/A'}"
    )
    lines.append("")
    lines.append("## 全局市场氛围")
    lines.append(f"- tone: {global_market.get('tone', 'UNKNOWN')}")
    lines.append(
        f"- 新闻分布: positive={global_market.get('positive', 0)}, "
        f"negative={global_market.get('negative', 0)}, neutral={global_market.get('neutral', 0)}, "
        f"high_impact={global_market.get('high_impact', 0)}"
    )
    lines.append("")
    lines.append("## 投资组合")
    lines.append(f"- 名称: {portfolio.get('name') or 'N/A'}")
    lines.append(f"- 策略: {portfolio.get('strategy') or 'N/A'}")
    lines.append(f"- 持仓数: {summary.get('position_count')}")
    lines.append(f"- 总市值: {summary.get('total_market_value')}")
    lines.append(f"- 总浮盈: {summary.get('total_floating_pnl')}")
    ratio = summary.get("total_floating_pnl_ratio")
    lines.append(f"- 浮盈率: {'N/A' if ratio is None else f'{ratio:.2%}'}")

    lines.append("")
    lines.append("## 持仓明细")
    if not positions:
        lines.append("- 当前无持仓")
    else:
        for pos in positions[:20]:
            r = pos.get("floating_pnl_ratio")
            lines.append(
                f"- {pos.get('ts_code')} {pos.get('stock_name') or ''} 数量={pos.get('quantity')} "
                f"成本={pos.get('avg_cost')} 现价={pos.get('latest_price')} "
                f"浮盈={pos.get('floating_pnl')} 浮盈率={'N/A' if r is None else f'{r:.2%}'}"
            )

    lines.append("")
    lines.append("## 持仓相关新闻")
    if not holding_news:
        lines.append("- 暂无")
    else:
        for news in holding_news[:10]:
            lines.append(
                f"- [{news.get('impact_level')}/{news.get('sentiment')}] {news.get('title')}"
                f"（来源 {news.get('source')}, 涉及 {news.get('matched_ts_codes')}）"
            )

    lines.append("")
    lines.append("## 全局新闻")
    if not global_news:
        lines.append("- 暂无")
    else:
        for news in global_news[:10]:
            lines.append(
                f"- [{news.get('impact_level')}/{news.get('sentiment')}] {news.get('title')}（来源 {news.get('source')}）"
            )

    lines.append("")
    # PREMARKET-DATE-SEMANTICS ③:热榜涨跌幅是上一交易日收盘值——段名/文案禁「今日」
    lines.append("## 强势股归因（同花顺热榜·上一交易日涨幅 ≥ 7%）")
    strong = state.get("strong_stocks") or []
    if (state.get("hot_attribution_meta") or {}).get("degraded"):
        # SF-3:源失败与「真无强势股」区分——线索缺失如实告知,不许模型当「无强势股」解读
        lines.append("- 热榜数据源获取失败，本段题材线索缺失（非「无强势股」）。")
    elif not strong:
        lines.append("- 无（盘前/接口未返回）")
    else:
        for s in strong[:10]:
            pct = s.get("pct_chg")
            tags = ",".join(s.get("reason_tags") or []) or "—"
            title = s.get("analyse_title") or "—"
            lines.append(
                f"- {s.get('name')}（{s.get('ts_code')}）上一交易日 "
                f"{'+' if (pct or 0) > 0 else ''}{pct:.2f}%"
                f"  归因={title}  概念=[{tags}]"
            )

    lines.append("")
    lines.append("## 已识别风险")
    if not risks:
        lines.append("- 暂无显著风险信号")
    else:
        for risk in risks[:10]:
            lines.append(
                f"- [{risk.get('impact_level')}/{risk.get('sentiment')}] {risk.get('title')}"
                f"（来源 {risk.get('source')}, 涉及 {risk.get('matched_ts_codes')}）"
            )

    lines.append("")
    lines.append("## 输出要求")
    lines.append("请结合以上事实数据，生成 Markdown 格式的盘前简报，分四节：")
    lines.append("1. 全球与 A 股市场环境")
    lines.append("2. 持仓概览")
    lines.append("3. 风险提醒")
    lines.append("4. 操作建议（保守稳健）")
    lines.append("不得编造数据，未知项写 N/A，控制在 600 字以内。")

    prompt, budget_meta = budget_markdown_prompt(
        "\n".join(lines),
        token_budget=PREMARKET_PROMPT_TOKEN_BUDGET,
        fixed_prompt=PROMPT_TEMPLATES["premarket_summary"]["system"],
        section_priority=_PREMARKET_PROMPT_PRIORITY,
    )
    state["prompt_budget"] = budget_meta
    return prompt


def build_sector_digest_node(state: PreMarketState) -> PreMarketState:
    """K-5:赛道要点(sector_hint 分组·N≥3 门槛·交易日历窗口·5.5 批合成·cites 硬校验)。

    契约层恒有 sector_digests(失败/无料=空数组);degraded 信号进 sector_digest_meta
    (钉⑤·LLM 失败≠真无新闻);skip_llm 时诚实跳过(不调 LLM·非 degraded)。
    """
    from src.services.report.sector_digest_service import build_sector_digests

    if state.get("skip_llm"):
        state["sector_digests"] = []
        state["sector_digest_meta"] = {
            "skipped": True,
            "degraded": False,
            "degrade_reasons": [],
            # SECTOR-DIGEST-COVERAGE:跳过态覆盖率诚实 0(未扫≠全覆盖)
            "structural_coverage": {"covered": 0, "total": 12},
            "evidence_backed_coverage": {"covered": 0, "total": 12},
            "llm_omitted": 0,
        }
        return state
    try:
        result = build_sector_digests(
            family_id=state.get("family_id"),
            user_id=state.get("user_id"),
            llm_profile_id=state.get("llm_profile_id"),
        )
    except Exception as exc:  # noqa: BLE001 - K-5 是附加节,失败不打挂盘前主流程(fast_fail 政策外)
        reason = capture_public_exception(
            logger,
            exc,
            category=PREMARKET_NODE,
            context="premarket.sector_digest_node",
        )
        result = {"sector_digests": [], "degraded": True,
                  "degrade_reasons": [{"stage": "node", "reason": reason}], "stats": {},
                  "structural_coverage": {"covered": 0, "total": 12},
                  "evidence_backed_coverage": {"covered": 0, "total": 12},
                  "llm_omitted": 0}
    state["sector_digests"] = result["sector_digests"]
    # SECTOR-DIGEST-COVERAGE:双覆盖率+llm_omitted 随 meta 投影(契约 K-5·FE-HANDOFF-047)
    state["sector_digest_meta"] = {
        k: (
            project_premarket_degrade_reasons(result[k])
            if k == "degrade_reasons"
            else result[k]
        )
        for k in ("degraded", "degrade_reasons", "stats", "structural_coverage", "evidence_backed_coverage", "llm_omitted")
        if k in result
    }
    return state


def generate_report_node(state: PreMarketState) -> PreMarketState:
    user_prompt = _build_user_prompt(state)
    state["llm_user_prompt"] = user_prompt

    if state.get("skip_llm"):
        state["llm_content"] = None
        state["llm_meta"] = None
        return state

    request = LLMChatRequest(
        task_type="premarket_summary",
        prompt=user_prompt,
        temperature=0.2,
        max_tokens=900,
        family_id=state.get("family_id"),
        user_id=state.get("user_id"),
        llm_profile_id=state.get("llm_profile_id"),
        model=state.get("model"),
    )
    try:
        result = llm_chat(request)
        input_budget = state.get("prompt_budget") or {}
        input_degraded = bool(input_budget.get("degraded"))
        provider_degraded = bool(result.get("llm_degraded"))
        degraded_reasons: list[str] = []
        if provider_degraded:
            degraded_reasons.append(
                project_public_error(result.get("degraded_reason"), category=PREMARKET_LLM)
            )
        if input_budget.get("reason"):
            degraded_reasons.append(str(input_budget["reason"]))
        state["llm_content"] = result.get("content")
        state["llm_meta"] = {
            "model": result.get("model"),
            "provider": result.get("provider"),
            "usage": result.get("usage"),
            "latency_ms": result.get("latency_ms"),
            "audit_id": result.get("audit_id"),
            "external_audit_id": result.get("external_audit_id"),
            "profile_id": result.get("profile_id"),
            "profile_name": result.get("profile_name"),
            "llm_degraded": provider_degraded,
            "input_degraded": input_degraded,
            "degraded": provider_degraded or input_degraded,
            "degraded_reason": "；".join(degraded_reasons) or None,
            "prompt_budget": input_budget,
        }
    except LLMClientError as exc:
        reason = capture_public_exception(
            logger,
            exc,
            category=PREMARKET_LLM,
            context="premarket.generate_report",
        )
        state["llm_content"] = None
        state["llm_meta"] = {
            "error": reason,
            "degraded": True,
            "degraded_reason": reason,
            "input_degraded": bool((state.get("prompt_budget") or {}).get("degraded")),
            "prompt_budget": state.get("prompt_budget") or {},
        }
    return state


def _compose_markdown(state: PreMarketState) -> str:
    today = state.get("trade_date") or date.today().isoformat()
    portfolio = state.get("portfolio") or {}
    summary = state.get("portfolio_summary") or {}
    risks = state.get("risks") or []
    llm_content = state.get("llm_content")
    llm_meta = state.get("llm_meta")
    data_quality = state.get("data_quality") or {}
    data_quality_reasons = data_quality.get("reasons") or []

    md: list[str] = []
    md.append(f"# 盘前分析简报 - {today}")
    md.append("")
    # PREMARKET-DATE-SEMANTICS ②:报告正文双 as-of(用户可见·与 prompt 标注同源)
    md.append("## 数据口径")
    md.append(f"- 行情/估值/涨跌幅数据截至: {state.get('market_data_as_of') or 'N/A'}（最新已收盘交易日·非报告日）")
    md.append(f"- 新闻/热榜信息截至: {state.get('news_cutoff_at') or 'N/A'}")
    md.append("")
    md.append(f"- 组合: {portfolio.get('name') or 'N/A'}")
    md.append(f"- 持仓数: {summary.get('position_count', 0)}")
    md.append(f"- 总市值: {summary.get('total_market_value')}")
    ratio = summary.get("total_floating_pnl_ratio")
    md.append(f"- 浮盈率: {'N/A' if ratio is None else f'{ratio:.2%}'}")
    md.append("")
    md.append("## LLM 分析")
    md.append(llm_content or "（LLM 未启用或调用失败，使用基础数据快照）")
    md.append("")
    md.append("## LLM 调用状态")
    if state.get("skip_llm"):
        md.append("- 状态: SKIPPED")
    elif llm_content:
        md.append("- 状态: OK")
        if isinstance(llm_meta, dict):
            md.append(f"- 模型: {llm_meta.get('model') or 'N/A'}")
            md.append(f"- 服务: {llm_meta.get('provider') or 'N/A'}")
            md.append(f"- LLM 配置: {llm_meta.get('profile_name') or 'N/A'}（ID={llm_meta.get('profile_id') or 'N/A'}）")
            md.append(f"- 延迟: {llm_meta.get('latency_ms') or 'N/A'} ms")
            md.append(f"- 审计ID: {llm_meta.get('audit_id') or 'N/A'}")
            md.append(f"- 外部调用审计ID: {llm_meta.get('external_audit_id') or 'N/A'}")
            if llm_meta.get("input_degraded"):
                md.append(f"- ⚠️ {llm_meta.get('degraded_reason') or '输入已裁剪'}")
    else:
        md.append("- 状态: FAILED")
        if isinstance(llm_meta, dict) and llm_meta.get("error"):
            md.append(f"- 错误: {llm_meta.get('error')}")
    md.append("")
    md.append("## 数据质量门禁")
    md.append(f"- 状态: {data_quality.get('status') or 'unknown'}")
    md.append(f"- 等级: {data_quality.get('grade') or 'N/A'}")
    md.append(f"- as_of: {data_quality.get('as_of') or 'N/A'}")
    md.extend([f"- 原因: {reason}" for reason in data_quality_reasons] if data_quality_reasons else ["- 原因: 暂无"])
    md.append("")
    md.append("## 风险信号")
    if not risks:
        md.append("- 暂无")
    else:
        for risk in risks:
            md.append(f"- [{risk.get('impact_level')}/{risk.get('sentiment')}] {risk.get('title')}")
    md.append("")
    md.append("## 数据快照")
    md.append("```")
    md.append(state.get("llm_user_prompt", ""))
    md.append("```")
    return "\n".join(md)


def persist_report_node(state: PreMarketState) -> PreMarketState:
    portfolio = state.get("portfolio") or {}
    today = state.get("trade_date") or date.today().isoformat()
    state["data_quality"] = _premarket_quality_gate(today)
    title = f"盘前简报 - {portfolio.get('name') or '默认组合'} - {today}"
    content = _compose_markdown(state)
    digest_meta = state.get("sector_digest_meta") or {}
    safe_digest_reasons = project_premarket_degrade_reasons(digest_meta.get("degrade_reasons"))
    record = save_report(
        report_type="premarket",
        title=title,
        content_markdown=content,
        family_id=state.get("family_id"),
        user_id=state.get("user_id"),
        account_id=state.get("account_id") or portfolio.get("account_id"),
        portfolio_id=state.get("portfolio_id"),
        directory="premarket",
        filename_hint=f"{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_portfolio{state.get('portfolio_id') or 'all'}",
        # K-5 钉④:sector_digests 进 sections JSON(迁移 044 已有列·无新迁移);
        # /reports/premarket/latest 组装时投影到契约顶层;degraded 信号随存(运维分两种空)
        sections=[
            {
                "key": "sector_digests",
                "title": "赛道要点",
                "digests": state.get("sector_digests") or [],
                "degraded": bool(digest_meta.get("degraded")),
                "degrade_reasons": safe_digest_reasons,
                # SECTOR-DIGEST-COVERAGE:双覆盖率随存(读侧投影到 sector_digests_meta·契约 K-5)
                "structural_coverage": digest_meta.get("structural_coverage"),
                "evidence_backed_coverage": digest_meta.get("evidence_backed_coverage"),
                "llm_omitted": digest_meta.get("llm_omitted"),
            },
            # PREMARKET-DATE-SEMANTICS ⑤:三时间口径随存(读侧投影 report_dates·additive·
            # 前端可显「行情截至昨收」徽标·存量报告无此 section=键缺省诚实)
            {
                "key": "report_dates",
                "title": "数据口径",
                "report_date": today,
                "market_data_as_of": state.get("market_data_as_of"),
                "news_cutoff_at": state.get("news_cutoff_at"),
            },
        ],
    )
    record["grade"] = (state.get("data_quality") or {}).get("grade")
    record["data_quality"] = state.get("data_quality")
    state["report"] = record
    return state


def _premarket_quality_gate(as_of: str | date) -> dict[str, Any]:
    return assess_required_datasets(["daily", "daily_basic", "adj_factors"], as_of=as_of)


def notify_node(state: PreMarketState) -> PreMarketState:
    if state.get("skip_notify"):
        state["notifications"] = []
        return state
    report = state.get("report") or {}
    summary = state.get("portfolio_summary") or {}
    risks = state.get("risks") or []
    title = report.get("title") or "盘前简报"
    content = report.get("content_markdown") or ""
    payload = {
        "report_id": report.get("id"),
        "file_path": report.get("file_path"),
        "position_count": summary.get("position_count"),
        "total_market_value": summary.get("total_market_value"),
        "total_floating_pnl_ratio": summary.get("total_floating_pnl_ratio"),
        "risk_count": len(risks),
        "llm_profile_id": (state.get("llm_meta") or {}).get("profile_id") or state.get("llm_profile_id"),
        "external_audit_id": (state.get("llm_meta") or {}).get("external_audit_id"),
    }
    channels = state.get("notify_channels") or ["local_log"]
    state["notifications"] = notify(
        title=title,
        content=content,
        channels=channels,
        payload=payload,
        family_id=report.get("family_id"),
        user_id=report.get("user_id"),
        account_id=report.get("account_id"),
        report_id=report.get("id"),
    )
    return state


PREMARKET_NODES: list[tuple[str, Callable[[PreMarketState], PreMarketState]]] = [
    ("LoadPortfolioNode", load_portfolio_node),
    ("FetchMarketDataNode", fetch_market_data_node),
    ("FetchGlobalNewsNode", fetch_global_news_node),
    ("FetchHoldingNewsNode", fetch_holding_news_node),
    ("FetchHotAttributionNode", fetch_hot_attribution_node),
    ("AnalyzeGlobalMarketNode", analyze_global_market_node),
    ("AnalyzePortfolioNode", analyze_portfolio_node),
    ("AssessRiskNode", assess_risk_node),
    ("SectorDigestNode", build_sector_digest_node),  # K-5:fetch 后·generate_report 前
    ("GenerateReportNode", generate_report_node),
    ("PersistReportNode", persist_report_node),
    ("NotifyNode", notify_node),
]


def run_premarket_workflow(
    *,
    portfolio_id: int | None = None,
    account_id: int | None = None,
    family_id: int | None = None,
    user_id: int | None = None,
    model: str | None = None,
    skip_llm: bool = False,
    skip_notify: bool = False,
    notify_channels: list[str] | None = None,
    trade_date: str | None = None,
    llm_profile_id: int | None = None,
) -> dict[str, Any]:
    # Thin shell over the shared run_workflow engine (CONSOLIDATE-001 P4c). premarket is the
    # fast_fail policy: any node exception traces ok=False then re-raises — NO _degraded_nodes
    # check, NO missing ledger (those belong to the resilient policy; fast_fail must stay pure).
    # The premarket-specific pieces (idempotency key, init state, output keys) are injected.
    effective_trade_date = trade_date or date.today().isoformat()

    def idempotency_gate() -> dict[str, Any] | None:
        existing_report = find_existing_report_by_business_key(
            report_type="premarket",
            subject_ts_code=None,
            trade_date=effective_trade_date,
            user_id=user_id,
            account_id=account_id,
            portfolio_id=portfolio_id,
        )
        if existing_report is None:
            return None
        return {
            "portfolio_id": portfolio_id,
            "account_id": account_id,
            "report": existing_report,
            "summary": None,
            "global_market": None,
            "risks": None,
            "strong_stocks": None,
            "llm_meta": None,
            "llm_profile_id": llm_profile_id,
            "notifications": [],
            "trace": [{"node": "IdempotencyGate", "ok": True}],
        }

    # PREMARKET-DATE-SEMANTICS(2026-07-16 红线):三时间口径——report_date(=trade_date·
    # 报告服务日)/market_data_as_of(行情截至=最新已收盘交易日·盘前=上一交易日)/
    # news_cutoff_at(新闻截至=生成时刻)。日历读失败不挡报告(as_of 缺=N/A 诚实)。
    run_now = datetime.now()
    try:
        market_as_of = latest_closed_trade_date(run_now)
    except Exception:  # noqa: BLE001
        market_as_of = None
    init_state: PreMarketState = {
        "portfolio_id": portfolio_id,
        "account_id": account_id,
        "family_id": family_id,
        "user_id": user_id,
        "llm_profile_id": llm_profile_id,
        "model": model,
        "skip_llm": skip_llm,
        "skip_notify": skip_notify,
        "notify_channels": notify_channels,
        "trade_date": effective_trade_date,
        "market_data_as_of": market_as_of.isoformat() if market_as_of else None,
        "news_cutoff_at": run_now.isoformat(timespec="minutes"),
        "trace": [],
    }

    def output_builder(state: PreMarketState) -> dict[str, Any]:
        return {
            "portfolio_id": portfolio_id,
            "account_id": account_id,
            "report": state.get("report"),
            "summary": state.get("portfolio_summary"),
            "global_market": state.get("global_market"),
            "risks": state.get("risks"),
            "strong_stocks": state.get("strong_stocks"),
            "hot_attribution_meta": state.get("hot_attribution_meta"),
            "sector_digests": state.get("sector_digests"),
            "sector_digest_meta": state.get("sector_digest_meta"),
            "llm_meta": state.get("llm_meta"),
            "llm_profile_id": state.get("llm_profile_id"),
            "notifications": state.get("notifications"),
            "trace": state["trace"],
        }

    return run_workflow(
        nodes=PREMARKET_NODES,
        init_state=init_state,
        idempotency_gate=idempotency_gate,
        degrade_policy="fast_fail",
        output_builder=output_builder,
        logger_label="premarket workflow",
    )
