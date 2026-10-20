"""Governed defaults for factor return attribution reports."""

from __future__ import annotations

from src.config.domain_env import env_choice, env_float


# Current default: Cariño-style linking so additive one-period
# contributions reconcile to compounded active return without changing inputs.
ATTRIBUTION_LINKING_METHOD = env_choice("ATTRIBUTION_LINKING_METHOD", "carino", allowed=("carino",))

# Numeric reconciliation tolerance for linked contribution checks.
ATTRIBUTION_LINKING_TOLERANCE = env_float("ATTRIBUTION_LINKING_TOLERANCE", 1e-9)

if ATTRIBUTION_LINKING_TOLERANCE <= 0:
    raise ValueError("ATTRIBUTION_LINKING_TOLERANCE must be > 0")
