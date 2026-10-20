from __future__ import annotations

import json
from typing import Any

from src.workflows.report_input_budget import budget_markdown_prompt


STOCK_ANALYSIS_PROMPT_TOKEN_BUDGET = 32_000
FULL_FETCHED_ITEM_LIMIT = 3
FULL_FETCHED_ITEM_CHAR_LIMIT = 800
STOCK_ANALYSIS_SYSTEM_PROMPT = (
    "你是一名偏买方视角的 A 股投研助手。你的任务不是写公司简介，而是把输入数据转成"
    "当前和未来 3/5/10 个交易日可执行、可验证的条件式投资框架。必须严格按用户提示里的"
    "九个二级标题输出，不能缺段，不能改标题。不能编造输入中没有的数据；不能承诺收益；"
    "必须说明数据缺口、事件验证、因子有效性和仓位建议。"
    # STOCK-ANALYSIS-SWITCH(保真守卫·2026-07-15):报告线通用契约同款(premarket 钉③a)
    "未经输入确认的措辞不得升级确定性（输入为传闻/拟/预期就不得写成已发生/将发生）；"
    "不得出现输入之外的公司、产品、型号等实体名。"
    # GUARD-V2(2026-07-15·抽审两处升级封口):a. MA 输入是静态位置快照(无前一日关系·
    # 时序穿越推断=编造);b. 符号不同分项被概括成单一方向=方向性失真。
    "MA 均线数据仅为静态位置关系（如 ABOVE/BELOW），禁止据此推断金叉、死叉等时序穿越事件"
    "（输入不含前一日关系）；分项数值（如 T+1/T+5 平均收益）必须分别如实陈述，"
    "禁止将符号不同的分项概括为统一方向。"
)
_SECTION_PRIORITY = (
    "基础信息",
    "技术指标",
    "近期价格位置与交易背景",
    "多因子输入层",
    "基本面风险（规则识别）",
    "估值结论与历史分位",
    "市场状态 / 风格 Regime",
    "资金层与筹码压力",
    "分红送转 / 除权除息因子",
    "事件因子闭环",
    "研报结构化信号",
    "公告结构化解析",
    "过去 7 天事件驱动摘要",
    "技术信号",
    "概念与近期消息",
    "最近财务指标 (近 4 期)",
    "行业对比 (同行业市值前 10)",
    "公告完整性与自动全文拉取",
)


def append_announcement_fetch(
    lines: list[str],
    announcement_fetch: dict[str, Any],
    announcement_fetch_data: dict[str, Any],
) -> None:
    lines.extend(["", "## 公告完整性与自动全文拉取"])
    if not announcement_fetch_data:
        lines.append(
            f"- 自动拉取不可用: {announcement_fetch.get('error') if isinstance(announcement_fetch, dict) else 'no data'}"
        )
        return
    lines.append(
        f"- 自动拉取: candidates={announcement_fetch_data.get('candidate_count')}, "
        f"full_fetched={announcement_fetch_data.get('full_fetched_count')}, "
        f"light_filled={announcement_fetch_data.get('light_filled_count')}, "
        f"errors={announcement_fetch_data.get('error_count')}"
    )
    if announcement_fetch_data.get("full_fetched"):
        lines.append(f"- full_fetched_items: {_bounded_full_fetched_items(announcement_fetch_data['full_fetched'])}")
    if announcement_fetch_data.get("errors"):
        lines.append(f"- fetch_errors: {announcement_fetch_data.get('errors')}")
    if announcement_fetch_data.get("skipped"):
        lines.append(f"- skipped_or_already_available: {announcement_fetch_data.get('skipped')[:5]}")


def append_output_requirements(lines: list[str]) -> None:
    lines.extend(
        [
            "",
            "## 输出要求",
            "请输出真正能服务当前或近期投资决策的 Markdown，不要复述数据清单。报告必须固定使用以下 9 个二级标题，标题文字不得改名：",
            "1. 当前结论：只能在【买入 / 持有 / 观察 / 减仓】中选择一个，并给出一句话理由。",
            "2. 置信度：给出 HIGH / MEDIUM / LOW，并说明数据完整性、因子一致性、事件样本对置信度的影响。",
            "3. 关键驱动：列出 3-5 个当前最重要的正向或中性驱动，必须引用输入里的价格、估值、基本面、资金、事件或因子证据。",
            "4. 反向风险：列出 3-5 个最可能推翻结论的风险，必须包含技术失效位或数据缺口导致的不确定性。",
            "5. 数据缺口：明确写出缺失因子、缺失财务/公告/事件样本；没有则写“暂无关键缺口”。",
            "6. 未来 3/5/10 个交易日观察点：分别给出短线、中线观察指标，包含价格/均线/成交/事件验证条件。",
            "7. 仓位建议：给出轻仓/标准/加仓/降仓建议，必须是条件式，不得承诺收益；如数据置信度低，应降低仓位上限。",
            "8. 事件验证结论：说明近期事件、公告、新闻、热榜、资金流在历史验证里是有效、偏弱、衰减还是样本不足。",
            "9. 因子有效性结论：说明估值、动量、换手等因子近期 RankIC / Top-Bottom 结论，并说明哪些因子应加权或降权。",
            "约束：不得编造输入中没有的数据；未知项写 N/A；控制在 1200 字以内；必须显式说明分红送转/除权除息对现价、均线、涨跌幅、回撤判断的影响。",
        ]
    )


def finalize_stock_prompt(lines: list[str], state: dict[str, Any], *, token_budget: int) -> str:
    prompt, budget_meta = budget_markdown_prompt(
        "\n".join(lines),
        token_budget=token_budget,
        fixed_prompt=STOCK_ANALYSIS_SYSTEM_PROMPT,
        section_priority=_SECTION_PRIORITY,
    )
    state["prompt_budget"] = budget_meta
    return prompt


def _bounded_full_fetched_items(items: Any) -> str:
    rendered: list[str] = []
    for item in list(items or [])[:FULL_FETCHED_ITEM_LIMIT]:
        try:
            text = json.dumps(item, ensure_ascii=False, default=str)
        except Exception:
            text = str(item)
        if len(text) > FULL_FETCHED_ITEM_CHAR_LIMIT:
            text = text[: FULL_FETCHED_ITEM_CHAR_LIMIT - 1] + "…"
        rendered.append(text)
    return "[" + ", ".join(rendered) + "]"


__all__ = [
    "FULL_FETCHED_ITEM_CHAR_LIMIT",
    "FULL_FETCHED_ITEM_LIMIT",
    "STOCK_ANALYSIS_PROMPT_TOKEN_BUDGET",
    "STOCK_ANALYSIS_SYSTEM_PROMPT",
    "append_announcement_fetch",
    "append_output_requirements",
    "finalize_stock_prompt",
]
