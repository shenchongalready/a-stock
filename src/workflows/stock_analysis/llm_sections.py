from __future__ import annotations

from src.workflows.stock_analysis.common import *  # noqa: F403

def _validate_stock_llm_sections(content: str | None) -> dict[str, Any]:
    text = content or ""
    present: list[str] = []
    missing: list[str] = []
    invalid: list[str] = []
    section_bodies = _extract_stock_llm_section_bodies(text)
    for section in STOCK_LLM_REQUIRED_SECTIONS:
        if section in section_bodies:
            present.append(section)
            if not _section_content_is_substantive(section_bodies.get(section) or ""):
                missing.append(section)
                invalid.append(section)
        else:
            missing.append(section)
    is_refusal = _looks_like_llm_refusal(text)
    if is_refusal:
        for section in present:
            if section not in invalid:
                invalid.append(section)
        missing = list(STOCK_LLM_REQUIRED_SECTIONS)
    return {
        "ok": not missing and bool(text.strip()) and not is_refusal,
        "present": present,
        "missing": missing,
        "invalid": invalid,
        "refusal": is_refusal,
    }

def _extract_stock_llm_section_bodies(text: str) -> dict[str, str]:
    matches: list[tuple[int, int, str]] = []
    for section in STOCK_LLM_REQUIRED_SECTIONS:
        pattern = rf"^\s*#{{1,6}}\s*(?:\d+[.、]\s*)?{re.escape(section)}(?:\s*[：:].*)?\s*$"
        for match in re.finditer(pattern, text, flags=re.M):
            matches.append((match.start(), match.end(), section))
    matches.sort(key=lambda item: item[0])
    bodies: dict[str, str] = {}
    for index, (_start, end, section) in enumerate(matches):
        next_start = matches[index + 1][0] if index + 1 < len(matches) else len(text)
        bodies.setdefault(section, text[end:next_start].strip())
    return bodies

def _section_content_is_substantive(body: str) -> bool:
    stripped = re.sub(r"<!--.*?-->", "", body, flags=re.S).strip()
    stripped = re.sub(r"^[\s\-*、。:：`~_]+|[\s\-*、。:：`~_]+$", "", stripped)
    normalized = re.sub(r"\s+", "", stripped).upper()
    if normalized in _PLACEHOLDER_VALUES:
        return False
    if not normalized:
        return False
    meaningful = re.sub(r"[#>*`\s\-\d.、，,。:：；;（）()\[\]【】]+", "", stripped)
    return len(meaningful) >= STOCK_LLM_MIN_SECTION_CHARS

def _looks_like_llm_refusal(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped:
        return False
    lowered = stripped.lower()
    return any(marker in lowered for marker in _REFUSAL_MARKERS) and len(stripped) < 300

def _ensure_stock_llm_sections(content: str | None) -> tuple[str, dict[str, Any]]:
    text = (content or "").strip()
    validation = _validate_stock_llm_sections(text)
    if not text:
        return text, validation
    if not validation["missing"]:
        return text, validation
    additions = [
        "",
        "",
        "<!-- 自动补齐：LLM 输出缺少固定段落，系统按 N/A 兜底，避免报告结构不完整。 -->",
    ]
    for section in validation["missing"]:
        additions.extend([f"## {section}", "N/A"])
    patched = text + "\n".join(additions)
    patched_validation = _validate_stock_llm_sections(patched)
    patched_validation["missing"] = validation["missing"]
    patched_validation["invalid"] = validation.get("invalid") or []
    patched_validation["ok"] = False
    patched_validation["auto_filled"] = validation["missing"]
    return patched, patched_validation

__all__ = ['_validate_stock_llm_sections', '_extract_stock_llm_section_bodies', '_section_content_is_substantive', '_looks_like_llm_refusal', '_ensure_stock_llm_sections']
