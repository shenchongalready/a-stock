"""Bounded-memory evidence and durable checkpoints for daily risk-model units."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from src.config import risk_model_config as cfg
from src.services.data_sync.data_sync_unit_service import checkpoint_running_unit


logger = logging.getLogger(__name__)

CHECKPOINT_VERSION = 1
DAILY_STAGES = ("exposures", "factor_returns", "factor_covariance", "specific_risk")
MAX_MEMORY_SNAPSHOTS = 40


class RiskModelMemoryLimitExceeded(RuntimeError):
    """Typed soft-limit stop raised before the cgroup hard limit is reached."""

    def __init__(self, snapshot: Mapping[str, Any]) -> None:
        self.snapshot = dict(snapshot)
        super().__init__(
            "risk model daily memory soft limit exceeded "
            f"at {self.snapshot.get('stage')}:{self.snapshot.get('event')}"
        )


def workload_fingerprint(trade_date: date) -> str:
    payload = f"risk-model:daily:v{CHECKPOINT_VERSION}:{trade_date.isoformat()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def process_memory_snapshot(*, stage: str, event: str) -> dict[str, Any]:
    status = _read_proc_status()
    cgroup_current = _read_int(Path("/sys/fs/cgroup/memory.current"))
    cgroup_max = _read_limit(Path("/sys/fs/cgroup/memory.max"))
    events = _read_key_values(Path("/sys/fs/cgroup/memory.events"))
    if cgroup_current is None:
        cgroup_current = _read_int(Path("/sys/fs/cgroup/memory/memory.usage_in_bytes"))
    if cgroup_max is None:
        cgroup_max = _read_limit(Path("/sys/fs/cgroup/memory/memory.limit_in_bytes"))
    if not events:
        failcnt = _read_int(Path("/sys/fs/cgroup/memory/memory.failcnt"))
        if failcnt is not None:
            events = {"failcnt": failcnt}

    configured_hard = int(cfg.RISK_MODEL_DAILY_MEMORY_HARD_LIMIT_MB) * 1024 * 1024
    effective_hard = min(
        [value for value in (configured_hard, cgroup_max) if value is not None and value > 0]
    )
    soft_limit = int(effective_hard * float(cfg.RISK_MODEL_DAILY_MEMORY_SOFT_LIMIT_RATIO))
    observed = max(
        [value for value in (status.get("vm_rss_bytes"), cgroup_current) if value is not None]
        or [0]
    )
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "stage": str(stage),
        "event": str(event),
        "vm_rss_bytes": status.get("vm_rss_bytes"),
        "vm_hwm_bytes": status.get("vm_hwm_bytes"),
        "cgroup_memory_current_bytes": cgroup_current,
        "cgroup_memory_max_bytes": cgroup_max,
        "cgroup_memory_events": events,
        "configured_hard_limit_bytes": configured_hard,
        "effective_hard_limit_bytes": effective_hard,
        "soft_limit_bytes": soft_limit,
        "memory_floor_bytes": int(cfg.RISK_MODEL_DAILY_MEMORY_FLOOR_MB) * 1024 * 1024,
        "observed_bytes": observed,
        "over_soft_limit": observed >= soft_limit,
    }


class RiskModelUnitCheckpoint:
    """Own one RUNNING unit checkpoint, fenced by task id and attempt."""

    def __init__(
        self,
        unit: Mapping[str, Any],
        trade_date: date,
        *,
        input_snapshot: Mapping[str, Any],
    ) -> None:
        self.unit_id = int(unit["id"])
        self.task_run_id = int(unit["task_run_id"]) if unit.get("task_run_id") is not None else None
        self.attempt_count = int(unit.get("attempt_count") or 0)
        self.trade_date = trade_date
        fingerprint = workload_fingerprint(trade_date)
        metadata = unit.get("metadata") if isinstance(unit.get("metadata"), Mapping) else {}
        saved = metadata.get("risk_model_checkpoint") if isinstance(metadata, Mapping) else None
        current_input = dict(input_snapshot)
        current_input_fingerprint = str(current_input.get("fingerprint") or "")
        saved_input_fingerprint = (
            str(saved.get("input_fingerprint") or "") if isinstance(saved, Mapping) else ""
        )
        if (
            isinstance(saved, Mapping)
            and saved.get("version") == CHECKPOINT_VERSION
            and saved.get("workload_fingerprint") == fingerprint
            and saved.get("trade_date") == trade_date.isoformat()
            and saved_input_fingerprint == current_input_fingerprint
            and bool(current_input_fingerprint)
        ):
            self.checkpoint = dict(saved)
            self.checkpoint["completed_stages"] = [
                stage for stage in saved.get("completed_stages") or [] if stage in DAILY_STAGES
            ]
            self.checkpoint["snapshots"] = list(saved.get("snapshots") or [])[-MAX_MEMORY_SNAPSHOTS:]
            self.checkpoint["artifacts"] = dict(saved.get("artifacts") or {})
        else:
            self.checkpoint = {
                "version": CHECKPOINT_VERSION,
                "workload_fingerprint": fingerprint,
                "trade_date": trade_date.isoformat(),
                "input_fingerprint": current_input_fingerprint,
                "input_snapshot": current_input,
                "completed_stages": [],
                "snapshots": [],
                "artifacts": {},
                "status": "running",
                "memory_floor_bytes": int(cfg.RISK_MODEL_DAILY_MEMORY_FLOOR_MB) * 1024 * 1024,
            }
            if isinstance(saved, Mapping):
                self.checkpoint["invalidation"] = {
                    "reason": "input_changed",
                    "previous_input_fingerprint": saved_input_fingerprint or None,
                    "current_input_fingerprint": current_input_fingerprint,
                    "invalidated_stages": list(DAILY_STAGES),
                }

    @property
    def completed_stages(self) -> set[str]:
        return set(self.checkpoint.get("completed_stages") or [])

    def stage_start(self, stage: str) -> dict[str, Any]:
        self.checkpoint["active_stage"] = stage
        self.checkpoint["status"] = "running"
        return self._snapshot(stage=stage, event="start")

    def stage_chunk(self, stage: str, *, completed: int, total: int) -> dict[str, Any]:
        self.checkpoint["chunk_progress"] = {
            "stage": stage,
            "completed": int(completed),
            "total": int(total),
        }
        return self._snapshot(stage=stage, event=f"chunk:{int(completed)}/{int(total)}")

    def stage_complete(self, stage: str, artifact: Mapping[str, Any]) -> dict[str, Any]:
        snapshot = self._snapshot(stage=stage, event="end")
        completed = [value for value in self.checkpoint.get("completed_stages") or [] if value in DAILY_STAGES]
        if stage not in completed:
            completed.append(stage)
        self.checkpoint["completed_stages"] = completed
        self.checkpoint["artifacts"][stage] = _bounded_artifact(artifact)
        self.checkpoint.pop("chunk_progress", None)
        self.checkpoint["active_stage"] = None
        self._persist()
        return snapshot

    def terminal_metadata(self, *, status: str, reason: str | None = None) -> dict[str, Any]:
        self.checkpoint["status"] = status
        self.checkpoint["active_stage"] = None
        if reason:
            self.checkpoint["terminal_reason"] = str(reason)[:500]
        else:
            self.checkpoint.pop("terminal_reason", None)
        return {"risk_model_checkpoint": self.checkpoint}

    def _snapshot(self, *, stage: str, event: str) -> dict[str, Any]:
        snapshot = process_memory_snapshot(stage=stage, event=event)
        snapshots = list(self.checkpoint.get("snapshots") or [])
        snapshots.append(snapshot)
        self.checkpoint["snapshots"] = snapshots[-MAX_MEMORY_SNAPSHOTS:]
        self.checkpoint["last_memory"] = snapshot
        self._persist()
        logger.info(
            "risk_model_daily_memory %s",
            json.dumps(
                {
                    "unit_id": self.unit_id,
                    "task_run_id": self.task_run_id,
                    **snapshot,
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
        if snapshot["over_soft_limit"]:
            raise RiskModelMemoryLimitExceeded(snapshot)
        return snapshot

    def _persist(self) -> None:
        if self.task_run_id is None:
            return
        checkpoint_running_unit(
            self.unit_id,
            task_run_id=self.task_run_id,
            attempt_count=self.attempt_count,
            metadata={"risk_model_checkpoint": self.checkpoint},
        )


def _bounded_artifact(value: Mapping[str, Any]) -> dict[str, Any]:
    allowed = (
        "as_of",
        "return_as_of",
        "exposure_as_of",
        "rows",
        "rows_written",
        "specific_returns_written",
        "covariance_written",
        "covariance_factor_count",
        "specific_written",
        "specific_history_rows",
        "chunks",
        "cached",
        "missing_styles",
    )
    return {key: value.get(key) for key in allowed if key in value}


def _read_proc_status() -> dict[str, int | None]:
    values: dict[str, int | None] = {"vm_rss_bytes": None, "vm_hwm_bytes": None}
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                values["vm_rss_bytes"] = int(line.split()[1]) * 1024
            elif line.startswith("VmHWM:"):
                values["vm_hwm_bytes"] = int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return values


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _read_limit(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if raw == "max":
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    # cgroup v1 may expose an effectively-unlimited sentinel near 2**63.
    return None if value >= 2**60 else value


def _read_key_values(path: Path) -> dict[str, int]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    result: dict[str, int] = {}
    for line in lines:
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            result[parts[0]] = int(parts[1])
        except ValueError:
            continue
    return result


__all__ = [
    "CHECKPOINT_VERSION",
    "DAILY_STAGES",
    "RiskModelMemoryLimitExceeded",
    "RiskModelUnitCheckpoint",
    "process_memory_snapshot",
    "workload_fingerprint",
]
