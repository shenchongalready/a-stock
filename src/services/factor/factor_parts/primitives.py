"""coercion + 打分原语（GFS-R3 拆分，逐字搬自 factor_service）。热路径：compute 逐股调。

注:`_days_old` 因 date.today() seam（feed data_quality 分、须读 patched factor_service.date）
留 facade，不在本 part。
"""
from __future__ import annotations

from src.services.factor.factor_parts.common import *  # noqa: F401,F403

def _to_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isnan(numeric) or math.isinf(numeric):
        return None
    return numeric


def _date_value(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _round(value: Any, digits: int = 4) -> float | None:
    numeric = _to_float(value)
    return round(numeric, digits) if numeric is not None else None


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _score_lower_better(value: float | None, *, best: float, worst: float) -> float | None:
    if value is None or worst == best:
        return None
    # VAL-02(公式科学性维修复车G·2026-07-11)负值防御闸:负 PE/PB(亏损/负净资产)代入本式会
    # clamp 100 满分=亏损股得最优估值分。负值语义=「指标不适用」→ None(诚实缺失)。0 不拦
    # (debt_to_assets=0 无债=正确满分);库内亏损 PE 按 Tushare 约定为 NULL·本闸防约定失守。
    if value < 0:
        return None
    return _clamp((worst - value) / (worst - best) * 100)


def _score_higher_better(value: float | None, *, best: float, worst: float) -> float | None:
    if value is None or best == worst:
        return None
    return _clamp((value - worst) / (best - worst) * 100)


def _score_band(value: float | None, *, low: float, high: float, ideal_low: float, ideal_high: float) -> float | None:
    if value is None:
        return None
    if ideal_low <= value <= ideal_high:
        return 100.0
    if value < ideal_low:
        return _clamp((value - low) / (ideal_low - low) * 100)
    return _clamp((high - value) / (high - ideal_high) * 100)


def _direction(score: float | None) -> str:
    if score is None:
        return "UNKNOWN"
    if score >= anchors.DIRECTION_POSITIVE_CUTOFF:
        return "POSITIVE"
    if score <= anchors.DIRECTION_NEGATIVE_CUTOFF:
        return "NEGATIVE"
    return "NEUTRAL"


def _score_grade(score: float | None) -> str | None:
    """0-100 分 → 字母档(阈值 config 化,见 factor_anchors);score=None → None(诚实缺档,不臆造)。"""
    if score is None:
        return None
    if score >= anchors.FACTOR_GRADE_A_MIN:
        return "A"
    if score >= anchors.FACTOR_GRADE_B_MIN:
        return "B"
    if score >= anchors.FACTOR_GRADE_C_MIN:
        return "C"
    return "D"


def _factor(
    *,
    key: str,
    label: str,
    category: str,
    score: float | None,
    evidence: dict[str, Any],
    confidence: float = 0.7,
    missing_reason: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    rounded_score = round(score, 2) if score is not None else None
    return {
        "key": key,
        "label": label,
        "category": category,
        "score": rounded_score,
        "grade": _score_grade(rounded_score),
        "direction": _direction(rounded_score),
        "confidence": round(confidence if rounded_score is not None else min(confidence, 0.35), 2),
        "evidence": evidence,
        "missing_reason": missing_reason if rounded_score is None else None,
        "note": note,
    }


def _composite_from_factors(
    factors: list[dict[str, Any]],
    factor_weights: dict[str, float],
) -> dict[str, float | None]:
    """Compute composite score while keeping missing factors in denominator."""
    score_sum = 0.0
    weight_sum = 0.0
    covered_weight = 0.0
    missing_weight = 0.0
    neutral_score = anchors.MISSING_FACTOR_NEUTRAL_SCORE
    for factor in factors:
        weight = _to_float(factor_weights.get(str(factor.get("key")), 0.0)) or 0.0
        if weight <= 0:
            continue
        weight_sum += weight
        score = _to_float(factor.get("score"))
        if score is None:
            score_sum += neutral_score * weight
            missing_weight += weight
            continue
        score_sum += score * weight
        covered_weight += weight
    if weight_sum <= 0:
        return {"score": None, "coverage": None, "covered_weight": 0.0, "missing_weight": 0.0, "total_weight": 0.0}
    return {
        "score": score_sum / weight_sum,
        "coverage": covered_weight / weight_sum,
        "covered_weight": covered_weight,
        "missing_weight": missing_weight,
        "total_weight": weight_sum,
    }


def _mean_present(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return mean(present) if present else None


def _first_present(*values: Any) -> float | None:
    for value in values:
        numeric = _to_float(value)
        if numeric is not None:
            return numeric
    return None


def _pct_change(current: Any, previous: Any) -> float | None:
    cur = _to_float(current)
    prev = _to_float(previous)
    if cur is None or prev in (None, 0):
        return None
    return (cur - prev) / prev * 100


def _missing_actions(missing: list[str]) -> list[dict[str, Any]]:
    return [
        {"key": key, **MISSING_FACTOR_ACTIONS[key]}
        for key in missing
        if key in MISSING_FACTOR_ACTIONS
    ]



__all__ = [
    "_to_float", "_date_value", "_round", "_clamp", "_score_lower_better",
    "_score_higher_better", "_score_band", "_direction", "_factor",
    "_composite_from_factors", "_mean_present", "_first_present", "_pct_change",
    "_missing_actions",
]
