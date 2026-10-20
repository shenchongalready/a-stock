"""Off-peak warm of factor_validation_daily_stats for the research-conclusions endpoint (task ①).

``research_conclusion_service.factor_research_conclusions`` used to call ``validate_factor``
(detail recompute: ~80k rows × risk-model-neutralized regression per factor, ~102s for the
default set) on the REQUEST path. ``validate_factor`` deliberately never reads the cache (it
needs the neutralization detail), so every endpoint call paid the full recompute.

This batch runs that same ``validate_factor`` ONCE off-peak per default factor; its existing
side-effect upserts the per-date daily stats into ``factor_validation_daily_stats`` under the
canonical risk-neutralized namespace (not the raw factor-zoo or report ``asof_<factor>`` keys).
The endpoint then reads that warm cache and aggregates (sub-second). Same shape as
``daily_returns``: the heavy compute moves off the request path into a post-market batch.

The ``(quantiles, min_samples_per_date)`` here MUST match the endpoint's cache read
(``quantiles=5`` = validate_factor's default, ``min_samples_per_date=20``), or the read misses.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Iterable

from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.services.factor.factor_service import validate_factor
from src.services.stock.research_conclusion_service import (
    DEFAULT_FACTORS,
    _CACHE_MIN_SAMPLES,
)

# Match the endpoint read: horizon/window are the endpoint defaults; sample_limit bounds the
# detail pull (same 80k the old request-path call used); min_samples_per_date keys the cache row.
_REFRESH_HORIZON_DAYS = 20
_REFRESH_WINDOW_DAYS = 365
_REFRESH_SAMPLE_LIMIT = 80000
# Off-peak batch bound (the request path keeps 20s). The daily_returns window rewrite made
# validation far faster than the old 3-LATERAL path (Codex real-DB: ~3s/factor), so 60s is an
# ample bound (re-tuned down from the provisional 300s after Codex measured the optimized latency).
_REFRESH_STATEMENT_TIMEOUT = "60s"


def refresh_factor_validation_cache(
    factors: Iterable[str] | None = None,
    *,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Recompute + cache validation daily stats for the research default factors (off-peak batch).

    One ``validate_factor`` per factor (its upsert writes the canonical neutralized cache identity). NOT a
    request-path call — this IS the ~102s recompute, run once off-peak so the endpoint reads warm.
    A per-factor failure is recorded and does not abort the rest (the endpoint degrades for that one).
    """
    targets = list(factors) if factors is not None else list(DEFAULT_FACTORS)
    refreshed: dict[str, int] = {}
    errors: list[dict[str, Any]] = []
    for factor in targets:
        if checkpoint is not None:
            checkpoint(f"research_snapshot.factor_validation.{factor}.before")
        try:
            validation_kwargs = dict(
                factor=factor,
                horizon_days=_REFRESH_HORIZON_DAYS,
                window_days=_REFRESH_WINDOW_DAYS,
                sample_limit=_REFRESH_SAMPLE_LIMIT,
                min_samples_per_date=_CACHE_MIN_SAMPLES,
                statement_timeout=_REFRESH_STATEMENT_TIMEOUT,
            )
            result = (
                validate_factor(**validation_kwargs, checkpoint=checkpoint)
                if checkpoint is not None
                else validate_factor(**validation_kwargs)
            )
            refreshed[factor] = int(result.get("dates") or 0)
        except TaskExecutionHalt:
            raise
        except Exception as exc:  # noqa: BLE001
            errors.append({"factor": factor, "error": str(exc)[:200]})
    return {
        "factors": targets,
        "refreshed": refreshed,
        "errors": errors,
        "refreshed_at": datetime.now().isoformat(timespec="seconds"),
    }
