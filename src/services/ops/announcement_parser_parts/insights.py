"""文本解析 + 价值评分 helpers（GFS-R2 拆分，逐字搬自 announcement_parser_service）。

PDF metadata-only 结果 / 价值打分 + 分级 / 文本规整 / 类型/风险/指标/要点抽取——
对单条公告文本做分析的纯函数，不触 parse 链（download_cninfo_pdf 仍在 facade）。
"""
from __future__ import annotations

from src.services.ops.announcement_parser_parts.common import *  # noqa: F401,F403

def _metadata_only_pdf_result(news: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "metadata_only",
        "pdf_url": normalize_cninfo_pdf_url(news.get("url")),
        "path": None,
        "parser": None,
        "parser_available": None,
        "page_count": None,
        "parsed_pages": 0,
        "text": "",
        "warnings": ["PDF deep parsing skipped by policy"],
    }


def _score_announcement_value(
    news: dict[str, Any],
    text: str,
    announcement_type: str,
    *,
    recent_days: int,
) -> dict[str, Any]:
    score = 0
    reasons: list[str] = []
    for label, points, keywords in HIGH_VALUE_RULES:
        matched = [word for word in keywords if word in text]
        if matched:
            score += points
            reasons.append(f"high:{label}:{matched[0]}:+{points}")
    for label, points, keywords in LOW_VALUE_RULES:
        matched = [word for word in keywords if word in text]
        if matched:
            score += points
            reasons.append(f"low:{label}:{matched[0]}:{points}")
    metrics = _extract_metrics(text)
    if any(metrics.get(key) for key in ("amounts", "percentages", "shares", "dates")):
        score += scoring.ANNOUNCEMENT_METRICS_PRESENT_SCORE
        reasons.append(f"metrics_present:+{scoring.ANNOUNCEMENT_METRICS_PRESENT_SCORE}")
    published = _date_value(news.get("published_at"))
    if published is not None:
        age_days = (date.today() - published).days
        if age_days <= 30:
            score += scoring.ANNOUNCEMENT_RECENT_30D_BONUS
            reasons.append(f"recent_30d:+{scoring.ANNOUNCEMENT_RECENT_30D_BONUS}")
        elif age_days <= recent_days:
            score += scoring.ANNOUNCEMENT_RECENT_WINDOW_BONUS
            reasons.append(f"recent_{recent_days}d:+{scoring.ANNOUNCEMENT_RECENT_WINDOW_BONUS}")
    if announcement_type in {"litigation", "restructuring"}:
        score += scoring.ANNOUNCEMENT_SPECIAL_TYPE_BONUS
        reasons.append(f"type:{announcement_type}:+{scoring.ANNOUNCEMENT_SPECIAL_TYPE_BONUS}")
    if score < scoring.ANNOUNCEMENT_VALUE_SCORE_FLOOR:
        score = scoring.ANNOUNCEMENT_VALUE_SCORE_FLOOR
    return {
        "value_score": int(score),
        "value_tier": _value_tier(score),
        "score_reasons": _unique(reasons)[:12],
    }


def _value_tier(score: int) -> str:
    if int(score) >= scoring.ANNOUNCEMENT_VALUE_TIER_HIGH_CUTOFF:
        return "high"
    if int(score) >= scoring.ANNOUNCEMENT_VALUE_TIER_MEDIUM_CUTOFF:
        return "medium"
    return "low"



def _normalize_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _guess_type(text: str) -> str:
    for item_type, keywords in TYPE_RULES:
        if any(word in text for word in keywords):
            return item_type
    return "other"


def _risk_level(text: str, announcement_type: str) -> str:
    high_words = ["处罚", "立案调查", "退市", "暂停上市", "重大诉讼", "违约", "无法表示意见"]
    medium_words = ["减持", "担保", "质押", "亏损", "下滑", "风险提示", "关联交易"]
    if any(word in text for word in high_words):
        return "HIGH"
    if announcement_type in {"litigation", "restructuring"} or any(word in text for word in medium_words):
        return "MEDIUM"
    return "LOW"


def _extract_metrics(text: str) -> dict[str, Any]:
    amounts = re.findall(r"[\d,.]+(?:万|亿)?元", text)
    percentages = re.findall(r"[-+]?\d+(?:\.\d+)?%", text)
    dates = re.findall(r"\d{4}年\d{1,2}月\d{1,2}日|\d{4}-\d{1,2}-\d{1,2}", text)
    shares = re.findall(r"[\d,.]+(?:万|亿)?股", text)
    return {
        "amounts": _unique(amounts)[:10],
        "percentages": _unique(percentages)[:10],
        "dates": _unique(dates)[:10],
        "shares": _unique(shares)[:10],
    }


def _evidence_snippets(text: str, metrics: dict[str, Any], *, limit: int = 4) -> list[str]:
    needles: list[str] = []
    for key in ("amounts", "percentages", "shares", "dates"):
        needles.extend(str(item) for item in (metrics.get(key) or [])[:3])
    needles.extend(["净利润", "营业收入", "分红", "减持", "回购", "担保", "中标", "诉讼", "处罚", "风险"])
    snippets: list[str] = []
    compact = _normalize_text(text)
    for needle in needles:
        if not needle:
            continue
        idx = compact.find(needle)
        if idx < 0:
            continue
        left = max(0, idx - 60)
        right = min(len(compact), idx + len(needle) + 90)
        snippets.append(compact[left:right].strip())
        if len(_unique(snippets)) >= limit:
            break
    return _unique(snippets)[:limit]


def _key_points(text: str, announcement_type: str, metrics: dict[str, Any]) -> list[str]:
    points = [f"type={announcement_type}"]
    if metrics.get("amounts"):
        points.append("amounts=" + ", ".join(metrics["amounts"][:3]))
    if metrics.get("percentages"):
        points.append("percentages=" + ", ".join(metrics["percentages"][:3]))
    if metrics.get("dates"):
        points.append("dates=" + ", ".join(metrics["dates"][:3]))
    for keyword in ["回购", "减持", "增持", "分红", "担保", "中标", "诉讼", "重组", "业绩"]:
        if keyword in text:
            points.append(f"keyword={keyword}")
    return _unique(points)[:8]


def _extract_announcement_id(text: str) -> str | None:
    match = re.search(r"announcementId=([^;)]+)", text)
    return match.group(1) if match else None


def _extract_stock_name(summary: str) -> str | None:
    value = summary.strip()
    if not value:
        return None
    if " " in value:
        first = value.split(" ", 1)[0].strip()
        return first or None
    return None


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        value = item.strip()
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out

__all__ = [
    "_metadata_only_pdf_result", "_score_announcement_value", "_value_tier",
    "_normalize_text", "_guess_type", "_risk_level", "_extract_metrics",
    "_evidence_snippets", "_key_points", "_extract_announcement_id",
    "_extract_stock_name", "_unique",
]
