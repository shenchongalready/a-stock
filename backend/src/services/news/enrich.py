"""News service internals split from src.services.news_service.

Pure move for NEWS-SPLIT-001; keep function bodies behavior-compatible.
"""
from __future__ import annotations

import logging
import re
from dataclasses import replace

from src.infrastructure.postgres import fetch_all
from src.services.news.models import NewsItem

logger = logging.getLogger(__name__)

KEYWORD_RULE_INFERENCE_METHOD = "keyword_rule"
KEYWORD_RULE_INFERENCE_EVIDENCE = "启发式关键词规则，非模型判断"

# ============================================================================
# 情绪 / 影响等级（保留旧逻辑）
# ============================================================================


def _guess_sentiment(text: str) -> str:
    negative = ["利空", "下跌", "暴跌", "风险", "处罚", "亏损", "衰退", "制裁", "违约", "退市"]
    positive = ["利好", "上涨", "大涨", "增长", "突破", "回购", "中标", "增持", "盈利", "复苏"]
    n = sum(w in text for w in negative)
    p = sum(w in text for w in positive)
    if p and n:
        return "MIXED"
    if p:
        return "POSITIVE"
    if n:
        return "NEGATIVE"
    return "NEUTRAL"


def _guess_impact_level(text: str) -> str:
    critical = ["突发", "重大", "制裁", "战争", "退市", "违约", "监管立案"]
    high = ["央行", "美联储", "降息", "加息", "财报", "业绩", "重组", "并购", "减持"]
    if any(w in text for w in critical):
        return "CRITICAL"
    if any(w in text for w in high):
        return "HIGH"
    return "LOW"


def keyword_rule_inference_fields() -> dict[str, str]:
    return {
        "inference_method": KEYWORD_RULE_INFERENCE_METHOD,
        "inference_evidence": KEYWORD_RULE_INFERENCE_EVIDENCE,
        "sentiment_inference_method": KEYWORD_RULE_INFERENCE_METHOD,
        "impact_level_inference_method": KEYWORD_RULE_INFERENCE_METHOD,
    }


# ============================================================================
# 实体识别（持仓 / 行业关键词扫描）—— 保留旧逻辑
# ============================================================================


_TS_CODE_PATTERN = re.compile(r"\b(\d{6})(?:\.(SH|SZ|BJ))?\b", re.IGNORECASE)


def enrich_news_entities(item: NewsItem) -> NewsItem:
    """从 title/summary/content 识别 ts_code 与行业关键词。"""
    text = " ".join(filter(None, [item.title, item.summary or "", item.content or ""]))
    if not text:
        return item

    detected_codes: set[str] = set()
    for symbol, suffix in _TS_CODE_PATTERN.findall(text):
        suffix = (suffix or "").upper()
        if not suffix:
            if symbol.startswith(("60", "68", "5")):
                suffix = "SH"
            elif symbol.startswith(("83", "87")):
                suffix = "BJ"
            else:
                suffix = "SZ"
        detected_codes.add(f"{symbol}.{suffix}")

    industries: set[str] = set()
    matched_codes: set[str] = set()
    if detected_codes:
        try:
            rows = fetch_all(
                """
                SELECT ts_code, industry
                FROM stock_metadata
                WHERE ts_code = ANY(:ts_codes)
                """,
                {"ts_codes": sorted(detected_codes)},
            )
            for r in rows:
                if r.get("ts_code"):
                    matched_codes.add(str(r["ts_code"]).upper())
                if r.get("industry"):
                    industries.add(r["industry"])
        except Exception:  # noqa: BLE001
            logger.warning(
                "failed to enrich news entities from detected stock codes title=%s detected_codes=%s",
                item.title,
                sorted(detected_codes),
                exc_info=True,
            )

    try:
        industry_rows = fetch_all("SELECT DISTINCT industry FROM stock_metadata WHERE industry IS NOT NULL")
        for r in industry_rows:
            ind = (r.get("industry") or "").strip()
            if ind and ind in text and len(ind) >= 2:
                industries.add(ind)
    except Exception:  # noqa: BLE001
        logger.warning("failed to enrich news entities from stock industries title=%s", item.title, exc_info=True)

    existing_codes = {
        code.strip().upper()
        for code in (item.related_ts_codes or "").split(",")
        if code.strip()
    }
    related_code_set = existing_codes | matched_codes
    related_codes = ",".join(sorted(related_code_set)) if related_code_set else item.related_ts_codes
    related_industries = (
        ",".join(sorted(industries)) if industries else item.related_industries
    )
    if (
        related_codes == item.related_ts_codes
        and related_industries == item.related_industries
    ):
        return item
    return replace(
        item,
        related_ts_codes=related_codes,
        related_industries=related_industries,
    )



__all__ = [
    "KEYWORD_RULE_INFERENCE_METHOD",
    "KEYWORD_RULE_INFERENCE_EVIDENCE",
    "_guess_sentiment",
    "_guess_impact_level",
    "keyword_rule_inference_fields",
    "_TS_CODE_PATTERN",
    "enrich_news_entities",
]
