from __future__ import annotations

import re
from typing import Any


STOCK_REPORT_SECTION_TEMPLATES: tuple[dict[str, str], ...] = (
    {"key": "current_conclusion", "title": "当前结论"},
    {"key": "confidence", "title": "置信度"},
    {"key": "key_drivers", "title": "关键驱动"},
    {"key": "downside_risks", "title": "反向风险"},
    {"key": "data_gaps", "title": "数据缺口"},
    {"key": "watch_points", "title": "未来 3/5/10 个交易日观察点"},
    {"key": "position_advice", "title": "仓位建议"},
    {"key": "event_validation", "title": "事件验证结论"},
    {"key": "factor_effectiveness", "title": "因子有效性结论"},
)


def stock_report_required_titles() -> list[str]:
    return [item["title"] for item in STOCK_REPORT_SECTION_TEMPLATES]


def normalize_stock_report_sections(
    sections: Any,
    *,
    missing_sections: Any = None,
    unavailable_reason: str = "structured report sections unavailable",
) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    if isinstance(sections, list):
        for item in sections:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "").strip()
            title = str(item.get("title") or "").strip()
            if key:
                by_key[key] = item
            if title:
                by_title[title] = item

    missing = {str(item) for item in missing_sections or []}
    normalized: list[dict[str, Any]] = []
    for template in STOCK_REPORT_SECTION_TEMPLATES:
        row = by_key.get(template["key"]) or by_title.get(template["title"]) or {}
        explicit_missing = template["title"] in missing or template["key"] in missing
        status = str(row.get("status") or "").strip().lower()
        content = row.get("content")
        missing_reason = row.get("missing_reason")
        if not row:
            status = "missing"
            content = None
            missing_reason = unavailable_reason
        elif explicit_missing:
            status = "missing"
            missing_reason = missing_reason or "LLM output missing required section; system auto-filled N/A"
        elif not status:
            status = "ok" if content not in (None, "") else "missing"
        if status == "missing" and not missing_reason:
            missing_reason = unavailable_reason
        normalized.append(
            {
                "key": template["key"],
                "title": template["title"],
                "content": content,
                "status": status,
                "missing_reason": missing_reason if status == "missing" else None,
            }
        )
    return normalized


def build_stock_report_sections_from_llm(
    content: str | None,
    *,
    section_validation: dict[str, Any] | None = None,
    skipped: bool = False,
    error: str | None = None,
) -> list[dict[str, Any]]:
    text = (content or "").strip()
    validation = section_validation or {}
    original_missing = set(validation.get("auto_filled") or validation.get("missing") or [])
    if skipped:
        return normalize_stock_report_sections(
            [],
            missing_sections=stock_report_required_titles(),
            unavailable_reason="LLM generation skipped",
        )
    if error:
        return normalize_stock_report_sections(
            [],
            missing_sections=stock_report_required_titles(),
            unavailable_reason=f"LLM generation failed: {error}",
        )
    extracted = _extract_required_sections(text)
    sections: list[dict[str, Any]] = []
    for template in STOCK_REPORT_SECTION_TEMPLATES:
        title = template["title"]
        missing = title in original_missing
        section_content = extracted.get(title)
        sections.append(
            {
                "key": template["key"],
                "title": title,
                "content": section_content,
                "status": "missing" if missing or not section_content else "ok",
                "missing_reason": (
                    "LLM output missing required section; system auto-filled N/A"
                    if missing
                    else ("section content unavailable" if not section_content else None)
                ),
            }
        )
    return normalize_stock_report_sections(sections, missing_sections=original_missing)


def _extract_required_sections(text: str) -> dict[str, str]:
    if not text:
        return {}
    headings: list[tuple[str, int, int]] = []
    titles = stock_report_required_titles()
    for match in re.finditer(r"(?m)^\s*#{1,6}\s*(?:\d+[.、]\s*)?(?P<title>.+?)\s*$", text):
        raw_title = match.group("title").strip()
        clean_title = re.sub(r"\s*[：:].*$", "", raw_title).strip()
        if clean_title in titles:
            headings.append((clean_title, match.start(), match.end()))
    sections: dict[str, str] = {}
    for index, (title, _start, content_start) in enumerate(headings):
        content_end = headings[index + 1][1] if index + 1 < len(headings) else len(text)
        body = text[content_start:content_end].strip()
        sections[title] = body
    return sections
