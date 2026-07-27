"""News service internals split from src.services.news_service.

Pure move for NEWS-SPLIT-001; keep function bodies behavior-compatible.
"""
from __future__ import annotations

import gzip
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.services.shared.confidence_engine import (
    source_confidence as default_source_confidence,
    source_type as default_source_type,
)

# ============================================================================
# 默认配置（被 Settings 覆盖时优先用 Settings）
# ============================================================================

DEFAULT_SOURCES = ["sina_roll", "eastmoney_global"]
"""默认同步的来源（不含 stock，因 stock 需要 ts_code 列表）。"""

SOURCE_CREDIBILITY: dict[str, float] = {
    "sina_roll": default_source_confidence("sina_roll"),
    "eastmoney_stock": default_source_confidence("eastmoney_stock"),
    "eastmoney_global": default_source_confidence("eastmoney_global"),
    "gdelt": default_source_confidence("gdelt"),
    "cninfo": default_source_confidence("cninfo"),
    "ths_hot": default_source_confidence("ths_hot"),
    "dragon_tiger": default_source_confidence("dragon_tiger"),
    "eastmoney_fund_flow": default_source_confidence("eastmoney_fund_flow"),
    "eastmoney_capital_layer": default_source_confidence("eastmoney_capital_layer"),
    "industry_fund_flow": default_source_confidence("industry_fund_flow"),
    "tushare": default_source_confidence("tushare"),
    "cls": default_source_confidence("cls"),
    "manual": 0.5,
}

NEWS_TYPE_BY_SOURCE: dict[str, str] = {
    "sina_roll": "telegraph",
    "eastmoney_stock": "stock",
    "eastmoney_global": "global",
    "gdelt": "global",
    "ths_hot": "stock",
    "dragon_tiger": "stock",
    "eastmoney_fund_flow": "stock",
    "eastmoney_capital_layer": "stock",
    "industry_fund_flow": "stock",
    "cninfo": "stock",
    "tushare": "other",
    "cls": "telegraph",
    "manual": "other",
}


UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


# ============================================================================
# 数据模型
# ============================================================================


@dataclass(frozen=True)
class NewsItem:
    title: str
    summary: str | None
    content: str | None
    source: str
    url: str | None
    published_at: datetime | None
    related_ts_codes: str | None = None
    related_industries: str | None = None
    sentiment: str | None = "NEUTRAL"
    impact_level: str | None = "LOW"
    credibility_score: float | None = 0.6
    news_type: str | None = "other"
    source_type: str | None = None
    language: str | None = None
    country: str | None = None
    source_confidence: float | None = None
    inference_method: str | None = None
    inference_evidence: str | None = None
    sentiment_inference_method: str | None = None
    impact_level_inference_method: str | None = None
    sector_hint: str | None = None  # A-4:RSS 赛道 hint key(单值·URL 去重取首次 hint;多值走 news_theme_tags)

    def __post_init__(self) -> None:
        if self.inference_method is None and (self.sentiment or self.impact_level):
            object.__setattr__(self, "inference_method", "keyword_rule")
        if self.inference_evidence is None and self.inference_method == "keyword_rule":
            object.__setattr__(self, "inference_evidence", "启发式关键词规则，非模型判断")
        if self.sentiment_inference_method is None and self.sentiment:
            object.__setattr__(self, "sentiment_inference_method", self.inference_method)
        if self.impact_level_inference_method is None and self.impact_level:
            object.__setattr__(self, "impact_level_inference_method", self.inference_method)


# ============================================================================
# HTTP 工具
# ============================================================================


def _http_get(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: int = 15,
) -> bytes:
    """GET 请求（自动 gzip）。出错时抛 RuntimeError。"""
    request_headers = {
        "User-Agent": UA,
        "Accept-Encoding": "gzip",
        **(headers or {}),
    }
    try:
        response = get_shared_http_client().request(
            "GET",
            url,
            headers=request_headers,
            timeout=timeout,
        )
        raw = response.content
        if response.headers.get("Content-Encoding", "").lower() == "gzip" and raw.startswith(b"\x1f\x8b"):
            raw = gzip.decompress(raw)
        return raw
    except (HttpClientError, TimeoutError) as exc:
        raise RuntimeError(f"HTTP 请求失败: {exc}") from exc


def _strip_html(value: str | None) -> str | None:
    if value is None:
        return None
    text = re.sub(r"<[^>]+>", " ", value)
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&lt;", "<", text)
    text = re.sub(r"&gt;", ">", text)
    text = re.sub(r"&quot;", '"', text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _parse_timestamp(value: Any) -> datetime | None:
    """Parse common news timestamps without discarding an existing timezone.

    Offset-free legacy strings retain their naive wall-clock representation;
    Unix timestamps and offset-bearing ISO values represent aware instants.
    """
    if value in (None, "", 0):
        return None
    if isinstance(value, datetime):
        return value
    try:
        number = float(value)
        if number > 10_000_000_000:  # 毫秒
            number = number / 1000
        return datetime.fromtimestamp(number, tz=timezone.utc)
    except (TypeError, ValueError):
        pass
    s = str(value).strip()
    try:
        return datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s)
    except ValueError:
        return None


__all__ = [
    "DEFAULT_SOURCES",
    "SOURCE_CREDIBILITY",
    "NEWS_TYPE_BY_SOURCE",
    "UA",
    "NewsItem",
    "_http_get",
    "_strip_html",
    "_parse_timestamp",
    "default_source_confidence",
    "default_source_type",
]
