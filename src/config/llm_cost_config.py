"""Governed LLM usage-metering price configuration.

Model prices are intentionally empty by default: deployments must provide
verified prices via ``LLM_COST_MODEL_PRICES_JSON`` before cost is estimated.
When prices or token usage are missing, metering records ``UNKNOWN`` and leaves
``cost_est`` null rather than inventing numbers.
"""

from __future__ import annotations

import json
import os
from typing import Any

from src.config.domain_env import env_float

LLM_COST_CURRENCY = os.getenv("LLM_COST_CURRENCY", "USD").strip().upper() or "USD"
LLM_COST_BUDGET_PER_DAY = env_float("LLM_COST_BUDGET_PER_DAY", 0.0)
LLM_COST_BUDGET_PER_USER_DAY = env_float("LLM_COST_BUDGET_PER_USER_DAY", 0.0)
LLM_COST_BUDGET_PER_FEATURE_DAY = env_float("LLM_COST_BUDGET_PER_FEATURE_DAY", 0.0)


def _load_model_prices() -> dict[str, dict[str, float]]:
    raw = os.getenv("LLM_COST_MODEL_PRICES_JSON")
    if raw in (None, ""):
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("LLM_COST_MODEL_PRICES_JSON must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("LLM_COST_MODEL_PRICES_JSON must be a JSON object")
    prices: dict[str, dict[str, float]] = {}
    for model, value in parsed.items():
        if not isinstance(value, dict):
            raise ValueError(f"LLM_COST_MODEL_PRICES_JSON[{model!r}] must be an object")
        prompt = _non_negative_price(model, value, "per_1k_prompt")
        completion = _non_negative_price(model, value, "per_1k_completion")
        prices[str(model).lower()] = {
            "per_1k_prompt": prompt,
            "per_1k_completion": completion,
        }
    return prices


def _non_negative_price(model: Any, value: dict[str, Any], key: str) -> float:
    try:
        price = float(value[key])
    except KeyError as exc:
        raise ValueError(f"LLM_COST_MODEL_PRICES_JSON[{model!r}] missing {key}") from exc
    except (TypeError, ValueError) as exc:
        raise ValueError(f"LLM_COST_MODEL_PRICES_JSON[{model!r}].{key} must be numeric") from exc
    if price < 0:
        raise ValueError(f"LLM_COST_MODEL_PRICES_JSON[{model!r}].{key} must be >= 0")
    return price


for _name, _value in {
    "LLM_COST_BUDGET_PER_DAY": LLM_COST_BUDGET_PER_DAY,
    "LLM_COST_BUDGET_PER_USER_DAY": LLM_COST_BUDGET_PER_USER_DAY,
    "LLM_COST_BUDGET_PER_FEATURE_DAY": LLM_COST_BUDGET_PER_FEATURE_DAY,
}.items():
    if _value < 0:
        raise ValueError(f"{_name} must be >= 0")


LLM_COST_MODEL_PRICES = _load_model_prices()
