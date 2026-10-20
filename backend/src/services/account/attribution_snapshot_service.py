"""Owned, fenced Phase-A attribution snapshot worker and admin preparation."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from typing import Any, Mapping

from src.infrastructure.task_execution_context import (
    TaskCancellationRequested,
    TaskDeadlineExceeded,
    TaskExecutionHalt,
    TaskLeaseLost,
    task_checkpoint,
)
from src.repositories.attribution_snapshot_repository import (
    claim_snapshot_attempt,
    ensure_snapshot_identity,
    finish_snapshot_attempt,
    publish_snapshot_version,
    renew_snapshot_claim,
)
from src.services.account.account_attribution_service import (
    compute_account_attribution_canonical,
)
from src.services.account.account_workspace_service import assert_account_owned
from src.services.account.attribution_input_version_service import (
    require_attribution_input_version,
)
from src.services.data_sync.task_error_service import capture_task_exception


logger = logging.getLogger(__name__)

TASK_TYPE = "portfolio.attribution_snapshot"
TASK_TIMEOUT_SECONDS = 120
TASK_MAX_RETRIES = 1
SNAPSHOT_LEASE_SECONDS = 180
_REFERENCE_RE = re.compile(r"TASK-ERR-[A-F0-9]{32}")


class AttributionSnapshotAlreadyRunning(RuntimeError):
    pass


def prepare_attribution_snapshot_refresh(
    *,
    user_id: int,
    account_id: int,
    start_date: Any,
    end_date: Any,
    benchmark_index_code: str,
    methodology_version: str,
) -> dict[str, Any]:
    """Validate ownership and bind the TaskRun to one complete input version."""

    assert_account_owned(int(user_id), int(account_id))
    resolved = require_attribution_input_version(
        {
            "user_id": int(user_id),
            "account_id": int(account_id),
            "start_date": start_date,
            "end_date": end_date,
            "benchmark_index_code": benchmark_index_code,
            "methodology_version": methodology_version,
            "is_default": False,
        }
    )
    identity = resolved["identity"]
    task_payload = {
        "user_id": identity["user_id"],
        "account_id": identity["account_id"],
        "canonical_start_date": identity["canonical_start_date"],
        "canonical_end_date": identity["canonical_end_date"],
        "benchmark_index_code": identity["benchmark_index_code"],
        "methodology_version": identity["methodology_version"],
        "is_default": identity["is_default"],
        "input_version": resolved["input_version"],
    }
    return {
        "identity": identity,
        "input": resolved,
        "task_payload": task_payload,
        "canonical_idempotency_key": (
            f"attribution-snapshot:{_sha256(task_payload)}"
        ),
    }


def run_attribution_snapshot_task(
    task_id: int,
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute and publish one version only while the same owner fence is live."""

    expected_input_version = str(payload.get("input_version") or "")
    before = require_attribution_input_version(payload)
    if not expected_input_version or before["input_version"] != expected_input_version:
        raise RuntimeError("attribution snapshot input version changed before execution")
    identity = ensure_snapshot_identity(before["identity"])
    identity_id = int(identity["id"])
    owner_token = secrets.token_hex(32)
    claim = claim_snapshot_attempt(
        identity_id=identity_id,
        input_version=expected_input_version,
        task_run_id=int(task_id),
        owner_token=owner_token,
        lease_seconds=SNAPSHOT_LEASE_SECONDS,
    )
    if claim.get("version") is not None:
        return _task_result(identity_id, claim["version"])
    if not claim.get("claimed"):
        raise AttributionSnapshotAlreadyRunning(
            f"attribution snapshot identity {identity_id} is already running"
        )
    generation = int(claim["generation"])
    attempt_id = int(claim["attempt"]["id"])
    try:
        task_checkpoint("attribution_snapshot.before_compute")
        if not renew_snapshot_claim(
            identity_id=identity_id,
            attempt_id=attempt_id,
            generation=generation,
            owner_token=owner_token,
            lease_seconds=SNAPSHOT_LEASE_SECONDS,
        ):
            raise TaskLeaseLost(task_id=int(task_id), stage="attribution_snapshot.before_compute")
        computed = compute_account_attribution_canonical(
            user_id=int(before["identity"]["user_id"]),
            account_id=int(before["identity"]["account_id"]),
            start_date=before["identity"]["canonical_start_date"],
            end_date=before["identity"]["canonical_end_date"],
            benchmark_index_code=str(before["identity"]["benchmark_index_code"]),
            raise_unexpected=True,
        )
        task_checkpoint("attribution_snapshot.after_compute")
        after = require_attribution_input_version(before["identity"])
        if after["input_version"] != expected_input_version:
            raise RuntimeError("attribution snapshot inputs changed during computation")
        if not renew_snapshot_claim(
            identity_id=identity_id,
            attempt_id=attempt_id,
            generation=generation,
            owner_token=owner_token,
            lease_seconds=SNAPSHOT_LEASE_SECONDS,
        ):
            raise TaskLeaseLost(task_id=int(task_id), stage="attribution_snapshot.before_publish")
        coverage = dict(computed["coverage"])
        availability = _availability(computed["public"], coverage)
        internal_checksum = _sha256(computed["internal"])
        public_checksum = _sha256(computed["public"])
        task_checkpoint("attribution_snapshot.before_publish")
        version = publish_snapshot_version(
            identity_id=identity_id,
            attempt_id=attempt_id,
            generation=generation,
            owner_token=owner_token,
            input_version=expected_input_version,
            availability=availability,
            data_as_of=after.get("data_as_of"),
            internal_result=computed["internal"],
            public_result=computed["public"],
            internal_checksum=internal_checksum,
            public_checksum=public_checksum,
            coverage=coverage,
        )
        if version is None:
            raise TaskLeaseLost(task_id=int(task_id), stage="attribution_snapshot.publish")
        return _task_result(identity_id, version)
    except TaskExecutionHalt as exc:
        _finish_control_halt(
            exc,
            identity_id=identity_id,
            attempt_id=attempt_id,
            generation=generation,
            owner_token=owner_token,
        )
        raise
    except Exception as exc:
        public_error = capture_task_exception(
            logger,
            exc,
            task_id=int(task_id),
            task_type=TASK_TYPE,
            phase="snapshot",
            error_code="ATTRIBUTION_SNAPSHOT_FAILED",
        )
        reference = _REFERENCE_RE.search(public_error)
        finish_snapshot_attempt(
            identity_id=identity_id,
            attempt_id=attempt_id,
            generation=generation,
            owner_token=owner_token,
            status="failed",
            error_code="ATTRIBUTION_SNAPSHOT_FAILED",
            error_reference=reference.group(0) if reference else None,
        )
        raise


def _finish_control_halt(
    exc: TaskExecutionHalt,
    *,
    identity_id: int,
    attempt_id: int,
    generation: int,
    owner_token: str,
) -> None:
    if isinstance(exc, TaskCancellationRequested):
        status = "cancelled"
        code = "TASK_CANCELLED"
    elif isinstance(exc, TaskLeaseLost):
        status = "lease_lost"
        code = "TASK_LEASE_LOST"
    elif isinstance(exc, TaskDeadlineExceeded):
        status = "failed"
        code = "TASK_DEADLINE_EXCEEDED"
    else:
        status = "failed"
        code = type(exc).__name__
    try:
        finish_snapshot_attempt(
            identity_id=identity_id,
            attempt_id=attempt_id,
            generation=generation,
            owner_token=owner_token,
            status=status,
            error_code=code,
        )
    except TaskExecutionHalt:
        # The TaskRun runner owns terminal cleanup after the cooperative cutoff.
        # Keeping this attempt running until its short lease expires is safer
        # than bypassing the common deadline/transaction boundary.
        logger.info(
            "snapshot attempt cleanup deferred to lease expiry identity_id=%s attempt_id=%s",
            identity_id,
            attempt_id,
        )


def _availability(public_result: Mapping[str, Any], coverage: Mapping[str, Any]) -> str:
    if not bool(public_result.get("available")):
        return "unavailable"
    return "partial" if int(coverage.get("missing_periods") or 0) > 0 else "complete"


def _task_result(identity_id: int, version: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "identity_id": int(identity_id),
        "version_id": int(version["id"]),
        "input_version": str(version["input_version"]),
        "internal_checksum": str(version["internal_checksum"]),
        "public_checksum": str(version["public_checksum"]),
        "availability": str(version["availability"]),
    }


def _sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


__all__ = [
    "AttributionSnapshotAlreadyRunning",
    "SNAPSHOT_LEASE_SECONDS",
    "TASK_MAX_RETRIES",
    "TASK_TIMEOUT_SECONDS",
    "TASK_TYPE",
    "prepare_attribution_snapshot_refresh",
    "run_attribution_snapshot_task",
]
