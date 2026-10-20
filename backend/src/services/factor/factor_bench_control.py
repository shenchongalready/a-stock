from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import date
from typing import Any

from src.infrastructure.cache import _redis_client, cache_key
from src.services.data_sync.data_freshness import latest_ok_dataset_dates


logger = logging.getLogger(__name__)
BENCH_DATASETS = ("daily", "daily_basic", "adj_factors")


class FactorBenchInFlight(RuntimeError):
    """Raised when an overlapping factor/window bench already owns the flight."""


def normalize_codes(values: Any) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        code = str(value or "").strip().upper()
        if code and code not in seen:
            seen.add(code)
            out.append(code)
    return out


@dataclass(frozen=True)
class FactorBenchFlight:
    acquired: bool
    owner: str
    keys: tuple[str, ...] = ()
    existing_owner: str | None = None
    degraded: bool = False
    error: str | None = None

    def task_payload(self) -> dict[str, Any]:
        if not self.keys:
            return {}
        return {"owner": self.owner, "keys": list(self.keys)}


def latest_bench_data_version() -> str:
    """Return the common complete registry date without scanning hypertables."""
    try:
        dates = latest_ok_dataset_dates(BENCH_DATASETS)
    except Exception:  # noqa: BLE001 - idempotency metadata must not break dispatch
        logger.warning("factor bench data-version registry read failed", exc_info=True)
        return "registry-unavailable"
    values = [dates.get(dataset) for dataset in BENCH_DATASETS]
    if not all(isinstance(value, date) for value in values):
        return "registry-incomplete"
    return min(value for value in values if isinstance(value, date)).isoformat()


def build_factor_bench_idempotency_key(
    request: dict[str, Any],
    *,
    query_version: str,
    data_version: str,
    created_by_user_id: int | None,
    account_id: int | None,
) -> str:
    """Canonical factor/window/parameter identity, scoped to the requesting tenant."""
    canonical = {
        "factor_ids": sorted({str(value) for value in request.get("factor_ids") or []}),
        "ts_codes": sorted(str(value) for value in request.get("ts_codes") or []),
        "start_date": _json_value(request.get("start_date")),
        "end_date": _json_value(request.get("end_date")),
        "horizon_days": request.get("horizon_days"),
        "window_days": request.get("window_days"),
        "quantiles": request.get("quantiles"),
        "min_samples_per_date": request.get("min_samples_per_date"),
        "max_symbols": request.get("max_symbols"),
        "validation_only": request.get("validation_only"),
        "query_version": query_version,
        "data_version": data_version,
    }
    digest = hashlib.sha256(
        json.dumps(canonical, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    user_scope = str(created_by_user_id) if created_by_user_id is not None else "system"
    account_scope = str(account_id) if account_id is not None else "all"
    return f"quant-factor-bench:user={user_scope}:account={account_scope}:{digest}"


def acquire_factor_bench_flight(
    request: dict[str, Any],
    *,
    owner: str,
    ttl_seconds: int,
) -> FactorBenchFlight:
    keys = _flight_keys(request)
    client = _redis_client()
    if not client:
        return FactorBenchFlight(acquired=True, owner=owner, degraded=True, error="redis unavailable")
    acquired: list[str] = []
    try:
        for key in keys:
            if client.set(key, owner, nx=True, ex=max(1, int(ttl_seconds))):
                acquired.append(key)
                continue
            existing_owner = _text(client.get(key))
            _release_owned(client, acquired, owner)
            return FactorBenchFlight(
                acquired=False,
                owner=owner,
                keys=keys,
                existing_owner=existing_owner,
            )
        return FactorBenchFlight(acquired=True, owner=owner, keys=keys)
    except Exception as exc:  # noqa: BLE001 - Redis control plane fails open; DB idempotency remains
        _release_owned(client, acquired, owner)
        logger.warning("factor bench single-flight degraded", exc_info=True)
        return FactorBenchFlight(acquired=True, owner=owner, degraded=True, error=str(exc)[:200])


def release_factor_bench_flight(payload: dict[str, Any]) -> None:
    metadata = payload.get("_bench_flight")
    if not isinstance(metadata, dict):
        return
    owner = str(metadata.get("owner") or "")
    keys = [str(key) for key in metadata.get("keys") or [] if key]
    if owner and keys:
        _release(keys, owner)


def release_acquired_factor_bench_flight(flight: FactorBenchFlight) -> None:
    if flight.acquired and flight.keys:
        _release(list(flight.keys), flight.owner)


def _flight_keys(request: dict[str, Any]) -> tuple[str, ...]:
    start = _json_value(request.get("start_date"))
    end = _json_value(request.get("end_date"))
    horizon = int(request.get("horizon_days") or 0)
    window = int(request.get("window_days") or 0)
    return tuple(
        cache_key("factor_bench_inflight", factor_id, start, end, f"h{horizon}", f"w{window}")
        for factor_id in sorted({str(value) for value in request.get("factor_ids") or []})
    )


def _release(keys: list[str], owner: str) -> None:
    client = _redis_client()
    if client:
        _release_owned(client, keys, owner)


def _release_owned(client: Any, keys: list[str], owner: str) -> None:
    script = """
    if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
    end
    return 0
    """
    for key in keys:
        try:
            client.eval(script, 1, key, owner)
        except Exception:  # noqa: BLE001 - TTL remains the crash-safe release path
            logger.warning("factor bench single-flight release failed", exc_info=True)


def _json_value(value: Any) -> Any:
    return value.isoformat() if hasattr(value, "isoformat") else value


def _text(value: Any) -> str | None:
    if value is None:
        return None
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)
