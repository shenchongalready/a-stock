from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Mapping

from src.infrastructure.cache import _redis_client, cache_key


logger = logging.getLogger(__name__)
TASK_FLIGHT_PAYLOAD_KEY = "_task_flight"
_UNORDERED_LIST_FIELDS = {"datasets", "factor_ids", "sources", "ts_codes"}


@dataclass(frozen=True)
class TaskFlight:
    acquired: bool
    owner: str
    lock_key: str
    concurrency_key: str
    degraded: bool = False
    error: str | None = None

    def metadata(self, *, canonical_fingerprint: str) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "lock_key": self.lock_key,
            "concurrency_key": self.concurrency_key,
            "canonical_fingerprint": canonical_fingerprint,
            "degraded": self.degraded,
        }


def canonical_task_fingerprint(
    *,
    task_type: str,
    payload: Mapping[str, Any] | None,
    created_by_user_id: int | None,
    account_id: int | None,
) -> str:
    canonical = {
        "task_type": str(task_type),
        "created_by_user_id": created_by_user_id,
        "account_id": account_id,
        "payload": _canonicalize(dict(payload or {})),
    }
    encoded = json.dumps(canonical, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=_json_default)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def existing_task_matches_fingerprint(existing: Mapping[str, Any], fingerprint: str) -> bool:
    payload = existing.get("payload")
    if not isinstance(payload, Mapping):
        payload = {}
    stored_meta = payload.get(TASK_FLIGHT_PAYLOAD_KEY)
    if isinstance(stored_meta, Mapping) and stored_meta.get("canonical_fingerprint"):
        return str(stored_meta.get("canonical_fingerprint")) == fingerprint
    return canonical_task_fingerprint(
        task_type=str(existing.get("task_type") or ""),
        payload=payload,
        created_by_user_id=_optional_int(existing.get("created_by_user_id")),
        account_id=_optional_int(existing.get("account_id")),
    ) == fingerprint


def acquire_task_flight(concurrency_key: str, *, ttl_seconds: int) -> TaskFlight:
    digest = hashlib.sha256(concurrency_key.encode("utf-8")).hexdigest()[:32]
    lock_key = cache_key("task_run_inflight", digest)
    owner = uuid.uuid4().hex
    client = _redis_client()
    if client is None:
        return TaskFlight(True, owner, lock_key, concurrency_key, degraded=True, error="redis unavailable")
    try:
        acquired = bool(client.set(lock_key, owner, nx=True, ex=max(int(ttl_seconds), 1)))
        return TaskFlight(acquired, owner, lock_key, concurrency_key)
    except Exception as exc:  # noqa: BLE001 - DB partial unique index is the correctness gate
        logger.warning("task single-flight Redis gate degraded", exc_info=True)
        return TaskFlight(True, owner, lock_key, concurrency_key, degraded=True, error=str(exc)[:200])


def release_task_flight(flight: TaskFlight) -> None:
    if flight.acquired and not flight.degraded:
        _release_owned(flight.lock_key, flight.owner)


def release_task_flight_from_payload(payload: Any) -> None:
    if not isinstance(payload, Mapping):
        return
    metadata = payload.get(TASK_FLIGHT_PAYLOAD_KEY)
    if not isinstance(metadata, Mapping):
        return
    lock_key = str(metadata.get("lock_key") or "")
    owner = str(metadata.get("owner") or "")
    if lock_key and owner:
        _release_owned(lock_key, owner)


def _release_owned(lock_key: str, owner: str) -> None:
    client = _redis_client()
    if client is None:
        return
    script = """
    if redis.call("get", KEYS[1]) == ARGV[1] then
        return redis.call("del", KEYS[1])
    end
    return 0
    """
    try:
        client.eval(script, 1, lock_key, owner)
    except Exception:  # noqa: BLE001 - TTL remains the crash-safe release path
        logger.warning("task single-flight release failed", exc_info=True)


def _canonicalize(value: Any, *, field_name: str | None = None) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _canonicalize(item, field_name=str(key))
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key) != TASK_FLIGHT_PAYLOAD_KEY
        }
    if isinstance(value, (list, tuple, set)):
        items = [_canonicalize(item) for item in value]
        if field_name in _UNORDERED_LIST_FIELDS:
            return sorted(items, key=lambda item: json.dumps(item, ensure_ascii=True, sort_keys=True, default=_json_default))
        return items
    if isinstance(value, str):
        normalized = value.strip()
        return normalized.upper() if field_name == "ts_code" else normalized
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _json_default(value: Any) -> str:
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    return str(value)


def _optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
