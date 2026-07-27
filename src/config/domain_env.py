"""Lightweight guards for governed domain config environment overrides."""

from __future__ import annotations

import importlib
import os
from collections.abc import Iterable


DOMAIN_CONFIG_MODULES = (
    "src.config.scoring_constants",
    "src.config.decision_thresholds",
    "src.config.factor_anchors",
    "src.config.signal_thresholds",
    "src.config.risk_model_config",
    "src.config.portfolio_optimizer_config",
    "src.config.data_quality_gate_config",
    "src.config.system_health_config",
    "src.config.llm_cost_config",
    "src.config.attribution_config",
    "src.config.tca_config",
    "src.config.fund_score_config",
    "src.config.live_cache_config",
)


def env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numeric") from exc
    return float(validate_domain_number(name, value, default))


def env_int(name: str, default: int) -> int:
    value = env_float(name, float(default))
    if int(value) != value:
        raise ValueError(f"{name} must be an integer")
    return int(value)


def env_number(name: str, default: int | float) -> int | float:
    value = env_float(name, float(default))
    return int(value) if isinstance(default, int) else value


def env_csv(name: str, default: tuple[str, ...], *, allowed: tuple[str, ...] | set[str] | None = None) -> tuple[str, ...]:
    raw = os.getenv(name)
    values = default if raw in (None, "") else tuple(item.strip() for item in str(raw).split(",") if item.strip())
    if allowed is not None:
        allowed_set = set(allowed)
        invalid = [item for item in values if item not in allowed_set]
        if invalid:
            raise ValueError(f"{name} contains unsupported values: {', '.join(invalid)}")
    return tuple(dict.fromkeys(values))


def env_choice(name: str, default: str, *, allowed: tuple[str, ...] | set[str]) -> str:
    raw = os.getenv(name)
    value = str(default if raw in (None, "") else raw).strip().lower()
    allowed_set = set(allowed)
    if value not in allowed_set:
        raise ValueError(f"{name} must be one of {sorted(allowed_set)}")
    return value


def validate_domain_number(name: str, value: float, default: int | float) -> float:
    upper = name.upper()
    if _is_window_like(upper) and value <= 0:
        raise ValueError(f"{name} must be > 0")
    if _is_score_like(upper) and not 0 <= value <= 100:
        raise ValueError(f"{name} must be between 0 and 100")
    if _is_unit_interval_like(upper, default) and not 0 <= value <= 1:
        raise ValueError(f"{name} must be between 0 and 1")
    if _is_non_negative_like(upper, default) and value < 0:
        raise ValueError(f"{name} must be >= 0")
    return value


def validate_domain_config_environment(*, reload_modules: bool = False, modules: Iterable[str] = DOMAIN_CONFIG_MODULES) -> None:
    for module_name in modules:
        module = importlib.import_module(module_name)
        if reload_modules:
            importlib.reload(module)


def _is_score_like(name: str) -> bool:
    return any(token in name for token in ("SCORE", "GRADE"))


def _is_unit_interval_like(name: str, default: int | float) -> bool:
    if float(default) > 1:
        return False
    return any(token in name for token in ("CONFIDENCE", "PERCENTILE", "RATIO"))


def _is_window_like(name: str) -> bool:
    return any(token in name for token in ("DAYS", "WINDOW", "LOOKBACK", "PERIOD", "SAMPLES", "COUNT", "MIN_DATES"))


def _is_non_negative_like(name: str, default: int | float) -> bool:
    if float(default) < 0:
        return False
    return any(
        token in name
        for token in (
            "WEIGHT",
            "RATIO",
            "RATE",
            "PCT",
            "PERCENTILE",
            "MULTIPLIER",
            "PENALTY",
            "CAP",
            "AMOUNT",
            "THRESHOLD",
            "HIGH",
            "MEDIUM",
            "LOW",
            "MIN",
            "MAX",
            "BASE",
            "STEP",
        )
    )
