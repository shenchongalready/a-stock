from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from src.config import system_health_config as cfg
from src.infrastructure.postgres import fetch_one, fetch_one_returning
from src.services.ops.notification_service import notify
from src.services.ops.ops_monitoring_service import build_ops_dashboard

logger = logging.getLogger(__name__)

STATUS_OK = "OK"
STATUS_WARN = "WARN"
STATUS_CRITICAL = "CRITICAL"
STATUS_UNKNOWN = "UNKNOWN"
_SEVERITY = {STATUS_OK: 0, STATUS_UNKNOWN: 1, STATUS_WARN: 1, STATUS_CRITICAL: 2}
# 系统级 CRITICAL 告警标题（notify 写 notification_logs.title；cooldown 去重按此 title 查最近一条）
_CRITICAL_ALERT_TITLE = "System health CRITICAL"


def assess_system_health(*, hours: int = 24, ops_dashboard: dict[str, Any] | None = None) -> dict[str, Any]:
    dashboard = ops_dashboard if ops_dashboard is not None else build_ops_dashboard(hours=hours, use_cache=False)
    return classify_system_health(dashboard)


def record_system_health_snapshot(
    *,
    hours: int = 24,
    as_of: datetime | None = None,
    health: dict[str, Any] | None = None,
    emit_critical_event: bool = True,
) -> dict[str, Any]:
    snapshot = health if health is not None else assess_system_health(hours=hours)
    as_of_value = as_of or datetime.now(timezone.utc)
    status = str(snapshot.get("status") or STATUS_UNKNOWN)
    previous_status = _previous_snapshot_status(as_of_value) if status == STATUS_CRITICAL else None
    row = fetch_one_returning(
        """
        INSERT INTO system_health_snapshots (as_of, status, reasons, signals)
        VALUES (:as_of, :status, CAST(:reasons AS jsonb), CAST(:signals AS jsonb))
        RETURNING id, as_of, status, reasons, signals, created_at
        """,
        {
            "as_of": as_of_value,
            "status": status,
            "reasons": _jsonb(snapshot.get("reasons") or []),
            "signals": _jsonb(snapshot.get("signals") or {}),
        },
    )
    critical_event = None
    if emit_critical_event and status == STATUS_CRITICAL:
        trigger = _critical_alert_trigger(previous_status, as_of_value)
        if trigger is not None:
            critical_event = emit_system_health_critical_event(
                health=snapshot,
                snapshot=row or {},
                previous_status=previous_status,
                trigger=trigger,
            )
    return {
        "snapshot": row or {},
        "status": status,
        "reasons": snapshot.get("reasons") or [],
        "signals": snapshot.get("signals") or {},
        "previous_status": previous_status,
        "critical_event": critical_event,
    }


def emit_system_health_critical_event(
    *,
    health: dict[str, Any],
    snapshot: dict[str, Any],
    previous_status: str | None,
    trigger: str = "transition",
) -> dict[str, Any]:
    payload = {
        "event_type": "system_health.critical",
        "status": STATUS_CRITICAL,
        "previous_status": previous_status,
        "trigger": trigger,  # transition=刚进 CRITICAL；sustained=持续 CRITICAL 的 cooldown 补发
        "snapshot_id": snapshot.get("id"),
        "as_of": _iso_value(snapshot.get("as_of") or snapshot.get("created_at")),
        "reasons": health.get("reasons") or [],
        "signals": health.get("signals") or {},
        "source": "ops_dashboard+data_quality_gate",
    }
    logger.critical(
        "system_health critical trigger=%s previous_status=%s reasons=%s",
        trigger,
        previous_status or "NONE",
        payload["reasons"],
        extra={"system_health_event": payload},
    )
    results = notify(
        title=_CRITICAL_ALERT_TITLE,
        content=json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        channels=None,  # 点5：走 env 配的真实运维渠道(settings.notify_default_channels)，不再硬编码 local_log
        payload=payload,
    )
    return {"event_type": payload["event_type"], "payload": payload, "notification_results": results}


def classify_system_health(
    dashboard: dict[str, Any],
    *,
    prefetched_source_health: dict[str, Any] | None = None,
    prefetched_rawcap_counts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """⑥收尾(a):两 prefetched 参数=dashboard 已随打包带出的现成值(source_health=
    list_health 形 dict/rawcap_counts=weighted_calls+captures)→ 本函数零查;
    None(独立调用/注入缺)→ 原直读径(判定逻辑不分叉)。"""
    reasons: list[str] = []
    signals = {
        "data_quality": _data_quality_signal(dashboard.get("data_quality_gate"), reasons),
        "worker": _worker_signal(dashboard.get("worker"), reasons),
        "tasks": _task_signal(dashboard.get("tasks"), reasons),
        "scheduler": _scheduler_signal(dashboard.get("scheduler"), reasons),
        "llm_cost": _llm_cost_signal(dashboard.get("llm_cost"), reasons),
        # DATA-SOURCE-STRATEGY-001 P0：抓取源级 health(data_source_health 现成输出)接进系统级告警分类。
        # 读失败降级 WARN(不拖垮分类)。CRITICAL 走既有 emit 去重/cooldown。
        "source_health": _source_health_signal(
            prefetched_source_health if prefetched_source_health is not None else _read_source_health(),
            reasons,
        ),
        # O-C RAWCAP 钉①(2026-07-14):取证层数据态——启用且近 24h 承重调用 >0 但零捕获 → WARN
        # (防「表建了没人写」假能力);失败降级 WARN 不拖垮分类(source_health 同模式)。
        "llm_raw_capture": _llm_raw_capture_signal(reasons, counts=prefetched_rawcap_counts),
    }
    status = STATUS_OK
    for signal in signals.values():
        status = _max_status(status, str(signal.get("status") or STATUS_UNKNOWN))
    return {
        "status": status,
        "reasons": reasons,
        "signals": signals,
        "thresholds": {
            "queue_warn_depth": cfg.SYSTEM_HEALTH_QUEUE_WARN_DEPTH,
            "queue_critical_depth": cfg.SYSTEM_HEALTH_QUEUE_CRITICAL_DEPTH,
            "stale_queued_critical": cfg.SYSTEM_HEALTH_STALE_QUEUED_CRITICAL,
            "running_heartbeat_stale_minutes": cfg.SYSTEM_HEALTH_RUNNING_HEARTBEAT_STALE_MINUTES,
            "failure_rate_warn": cfg.SYSTEM_HEALTH_FAILURE_RATE_WARN,
            "failure_rate_critical": cfg.SYSTEM_HEALTH_FAILURE_RATE_CRITICAL,
            "failure_rate_min_tasks": cfg.SYSTEM_HEALTH_FAILURE_RATE_MIN_TASKS,
        },
        "generated_at": dashboard.get("generated_at"),
    }


def _data_quality_signal(section: Any, reasons: list[str]) -> dict[str, Any]:
    if not isinstance(section, dict):
        reasons.append("data_quality:unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN}
    status = str(section.get("status") or "").lower()
    missing = int(section.get("missing_count") or 0)
    stale = int(section.get("stale_count") or 0)
    anomaly = int(section.get("anomaly_count") or 0)
    if status == "missing" or missing > 0:
        freshness = STATUS_CRITICAL
        reasons.append(f"data_quality:missing_count={missing}")
    elif status == "stale" or stale > 0:
        freshness = STATUS_WARN
        reasons.append(f"data_quality:stale_count={stale}")
    elif status == "fresh":
        freshness = STATUS_OK
    else:
        freshness = STATUS_WARN
        reasons.append("data_quality:unknown")
    # P1-a：物理 anomaly(flag-only)仅升 WARN、不改 freshness 口径(不降 CRITICAL)、正交 grade。anomaly=0 时行为同前。
    if anomaly > 0:
        reasons.append(f"data_quality:anomaly_count={anomaly}")
    signal_status = _max_status(freshness, STATUS_WARN) if anomaly > 0 else freshness
    return {
        "status": signal_status,
        "source_status": status or STATUS_UNKNOWN,
        "missing_count": missing,
        "stale_count": stale,
        "anomaly_count": anomaly,
    }


def _read_source_health() -> dict[str, Any] | None:
    """读 data_source_health 的现成输出(list_health,日 ping 落库);读失败不拖垮系统级分类。"""
    try:
        from src.services.data_sync.data_source_health_service import list_health

        return list_health()
    except Exception as exc:  # noqa: BLE001 - 源健康读失败 → 降级 UNKNOWN/WARN、不静默绿
        logger.warning("source_health read failed err=%s", exc)
        return None


def _source_down_hours(checked_at: Any, last_success_at: Any) -> float | None:
    """源 down 持续时长(小时)= checked_at − last_success_at;任一缺失/不可解析 → None(无法判定时长)。"""
    if not checked_at or not last_success_at:
        return None
    try:
        checked = datetime.fromisoformat(str(checked_at))
        success = datetime.fromisoformat(str(last_success_at))
    except ValueError:
        return None
    return max(0.0, (checked - success).total_seconds() / 3600.0)


def _llm_raw_capture_signal(reasons: list[str], counts: dict[str, Any] | None = None) -> dict[str, Any]:
    """O-C RAWCAP 钉①:取证层数据态信号——判定在 llm_raw_capture_service(启用且近 24h
    承重 OK 调用 >0 但零捕获 → WARN);读失败降级 WARN(不静默绿·表未 apply 窗口同此径)。
    counts 注入(⑥收尾)→ 零查;None → 原径自查。"""
    try:
        from src.services.llm.llm_raw_capture_service import raw_capture_health_signal

        signal = raw_capture_health_signal(counts=counts)
    except Exception:  # noqa: BLE001 - 信号读失败不拖垮整体分类
        reasons.append("llm_raw_capture:unknown")
        return {"status": STATUS_WARN, "state": STATUS_UNKNOWN}
    if str(signal.get("status") or "").upper() == STATUS_WARN:
        reasons.append("llm_raw_capture:enabled_not_capturing")
    return signal


def _source_health_signal(health: Any, reasons: list[str]) -> dict[str, Any]:
    """源级 health → 系统级 severity(防刷屏映射,源天生易瞬断):
    - FAIL 且 down 持续 ≥ SYSTEM_HEALTH_SOURCE_SUSTAINED_DOWN_HOURS → sustained down → CRITICAL;
    - FAIL 短时/last_success_at 未知(首次失败)或 SLOW(高延迟仍可达)→ degraded → WARN;
    - OK / DISABLED / PLANNED → 不计。
    读失败(health 非 dict)→ 降级 WARN(不静默绿)。CRITICAL 的刷屏由既有 emit transition/sustained 去重处理。
    """
    if not isinstance(health, dict):
        reasons.append("source_health:unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN}
    threshold_hours = cfg.SYSTEM_HEALTH_SOURCE_SUSTAINED_DOWN_HOURS
    sustained_down: list[str] = []
    degraded: list[str] = []
    for row in health.get("results") or []:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").upper()
        key = str(row.get("source_key") or row.get("label") or "?")
        if status == "FAIL":
            down_hours = _source_down_hours(row.get("checked_at"), row.get("last_success_at"))
            if down_hours is not None and down_hours >= threshold_hours:
                sustained_down.append(key)
            else:
                degraded.append(key)  # 首次/短时失败或时长未知 → 保守 WARN、不直升 CRITICAL
        elif status == "SLOW":
            degraded.append(key)
    if sustained_down:
        reasons.append(f"source_health:sustained_down={sorted(sustained_down)}")
        return {"status": STATUS_CRITICAL, "sustained_down": sorted(sustained_down), "degraded": sorted(degraded)}
    if degraded:
        reasons.append(f"source_health:degraded={sorted(degraded)}")
        return {"status": STATUS_WARN, "sustained_down": [], "degraded": sorted(degraded)}
    return {"status": STATUS_OK, "sustained_down": [], "degraded": []}


def _worker_signal(section: Any, reasons: list[str]) -> dict[str, Any]:
    if not isinstance(section, dict):
        reasons.append("worker:unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN}
    heartbeats = section.get("heartbeats")
    queue = section.get("task_queue")
    heartbeat_status = _worker_heartbeat_status(heartbeats, reasons)
    queue_status = _queue_status(queue, reasons)
    return {
        "status": _max_status(heartbeat_status["status"], queue_status["status"]),
        "heartbeats": heartbeat_status,
        "task_queue": queue_status,
    }


def _worker_heartbeat_status(heartbeats: Any, reasons: list[str]) -> dict[str, Any]:
    if not isinstance(heartbeats, dict):
        reasons.append("worker:heartbeat_unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN}
    if heartbeats.get("redis_available") is False:
        reasons.append("worker:heartbeat_unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN, "redis_available": False}
    active = int(heartbeats.get("active_count") or 0)
    missing_queues = sorted(str(value) for value in (heartbeats.get("missing_queues") or []) if value)
    if missing_queues:
        reasons.append(f"worker:missing_queues={missing_queues}")
        return {
            "status": STATUS_CRITICAL,
            "active_count": active,
            "active_by_queue": heartbeats.get("active_by_queue") or {},
            "missing_queues": missing_queues,
            "redis_available": heartbeats.get("redis_available"),
        }
    if active <= 0:
        reasons.append("worker:no_active_worker")
        return {"status": STATUS_CRITICAL, "active_count": active, "redis_available": heartbeats.get("redis_available")}
    return {
        "status": STATUS_OK,
        "active_count": active,
        "active_by_queue": heartbeats.get("active_by_queue") or {},
        "missing_queues": [],
        "redis_available": heartbeats.get("redis_available"),
    }


def _queue_status(queue: Any, reasons: list[str]) -> dict[str, Any]:
    if not isinstance(queue, dict):
        reasons.append("worker:queue_unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN}
    queued = int(queue.get("queued_total") or 0)
    running = int(queue.get("running_total") or 0)
    stale = int(queue.get("stale_queued_total") or 0)
    if stale >= cfg.SYSTEM_HEALTH_STALE_QUEUED_CRITICAL:
        reasons.append(f"worker:stale_queued_total={stale}")
        return {"status": STATUS_CRITICAL, "queued_total": queued, "running_total": running, "stale_queued_total": stale}
    if queued >= cfg.SYSTEM_HEALTH_QUEUE_CRITICAL_DEPTH:
        reasons.append(f"worker:queued_total={queued}")
        return {"status": STATUS_CRITICAL, "queued_total": queued, "running_total": running, "stale_queued_total": stale}
    if queued >= cfg.SYSTEM_HEALTH_QUEUE_WARN_DEPTH:
        reasons.append(f"worker:queued_total={queued}")
        return {"status": STATUS_WARN, "queued_total": queued, "running_total": running, "stale_queued_total": stale}
    return {"status": STATUS_OK, "queued_total": queued, "running_total": running, "stale_queued_total": stale}


def _task_signal(section: Any, reasons: list[str]) -> dict[str, Any]:
    if not isinstance(section, dict):
        reasons.append("tasks:unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN}
    heartbeat = _task_heartbeat_status(section.get("active") or [], reasons)
    failures = _task_failure_status(section.get("status_counts") or [], section.get("recent_errors") or [], reasons)
    return {"status": _max_status(heartbeat["status"], failures["status"]), "heartbeat": heartbeat, "failures": failures}


def _task_heartbeat_status(active: list[Any], reasons: list[str]) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    stale: list[int] = []
    unknown = 0
    for row in active:
        if not isinstance(row, dict) or str(row.get("status") or "").lower() != "running":
            continue
        last = _parse_datetime(row.get("last_heartbeat_at") or row.get("updated_at"))
        if last is None:
            unknown += 1
            continue
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        lag_minutes = (now - last.astimezone(timezone.utc)).total_seconds() / 60
        if lag_minutes > cfg.SYSTEM_HEALTH_RUNNING_HEARTBEAT_STALE_MINUTES:
            stale.append(int(row.get("id") or 0))
    if stale:
        reasons.append(f"tasks:stale_heartbeat={stale[:5]}")
        return {"status": STATUS_CRITICAL, "stale_task_ids": stale[:20], "unknown_heartbeat_count": unknown}
    if unknown:
        reasons.append(f"tasks:heartbeat_unknown={unknown}")
        return {"status": STATUS_WARN, "stale_task_ids": [], "unknown_heartbeat_count": unknown}
    return {"status": STATUS_OK, "stale_task_ids": [], "unknown_heartbeat_count": 0}
def _task_failure_status(status_counts: list[Any], recent_errors: list[Any], reasons: list[str]) -> dict[str, Any]:
    counts = {str(row.get("status") or ""): int(row.get("count") or 0) for row in status_counts if isinstance(row, dict)}
    total = sum(counts.values())
    failed = counts.get("failed", 0)
    rate = (failed / total) if total else 0.0
    if total >= cfg.SYSTEM_HEALTH_FAILURE_RATE_MIN_TASKS and rate >= cfg.SYSTEM_HEALTH_FAILURE_RATE_CRITICAL:
        reasons.append(f"tasks:failure_rate={rate:.3f}")
        return {"status": STATUS_CRITICAL, "total": total, "failed": failed, "failure_rate": round(rate, 6)}
    if recent_errors or (total >= cfg.SYSTEM_HEALTH_FAILURE_RATE_MIN_TASKS and rate >= cfg.SYSTEM_HEALTH_FAILURE_RATE_WARN):
        reasons.append(f"tasks:recent_failures={len(recent_errors)}")
        return {"status": STATUS_WARN, "total": total, "failed": failed, "failure_rate": round(rate, 6), "recent_error_count": len(recent_errors)}
    return {"status": STATUS_OK, "total": total, "failed": failed, "failure_rate": round(rate, 6), "recent_error_count": len(recent_errors)}
def _scheduler_signal(section: Any, reasons: list[str]) -> dict[str, Any]:
    if not isinstance(section, dict):
        reasons.append("scheduler:unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN}
    recent_errors = section.get("recent_errors") or []
    if recent_errors:
        reasons.append(f"scheduler:recent_errors={len(recent_errors)}")
        return {"status": STATUS_WARN, "recent_error_count": len(recent_errors)}
    return {"status": STATUS_OK, "recent_error_count": 0}
def _llm_cost_signal(section: Any, reasons: list[str]) -> dict[str, Any]:
    if not isinstance(section, dict):
        reasons.append("llm_cost:unknown")
        return {"status": STATUS_WARN, "source_status": STATUS_UNKNOWN}
    today = section.get("today") or {}
    exceeded = int(today.get("budget_exceeded_count") or 0)
    touched = bool(section.get("budget_touched"))
    if exceeded > 0 or touched:
        reasons.append(f"llm_cost:budget_exceeded={exceeded}")
    return {"status": STATUS_WARN if exceeded > 0 or touched else STATUS_OK, "budget_exceeded_count": exceeded, "budget_touched": touched}


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if value in (None, ""):
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _max_status(left: str, right: str) -> str:
    return left if _SEVERITY.get(left, 1) >= _SEVERITY.get(right, 1) else right


def _jsonb(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _critical_alert_trigger(previous_status: str | None, as_of: datetime) -> str | None:
    """是否发 CRITICAL 告警 + 触发类型。

    - transition（previous != CRITICAL）：刚进 CRITICAL → 立即响（状态变化）。
    - sustained（持续 CRITICAL）：距上次告警 >= cooldown 才补发（防 transition 那次漏报/没人在，
      但不每个快照都发 = 防刷屏）；无既往告警记录也补发（兜底）。
    """
    if previous_status != STATUS_CRITICAL:
        return "transition"
    last_at = _recent_critical_alert_at(as_of)
    if last_at is None:
        return "sustained"
    cooldown = timedelta(minutes=max(int(cfg.SYSTEM_HEALTH_CRITICAL_ALERT_COOLDOWN_MINUTES), 1))
    if (as_of - last_at) >= cooldown:
        return "sustained"
    return None


def _recent_critical_alert_at(as_of: datetime) -> datetime | None:
    """notification_logs 里最近一条 CRITICAL 告警时间（按 title 去重；fail-open=查不到→None→补发）。"""
    try:
        # tenant-ok: ops-level system-health alert dedup scans all notification_logs by alert title; not a user-scoped row read.
        row = fetch_one(
            """
            SELECT MAX(created_at) AS last_at
            FROM notification_logs
            WHERE title = :title AND created_at <= :as_of
            """,
            {"title": _CRITICAL_ALERT_TITLE, "as_of": as_of},
        )
    except Exception:  # noqa: BLE001 - 告警路径 fail-open：查询失败按"无记录"处理(宁可补发不漏报)
        return None
    last = row.get("last_at") if row else None
    if isinstance(last, datetime):
        return last if last.tzinfo else last.replace(tzinfo=timezone.utc)
    return _parse_datetime(last)


def _previous_snapshot_status(as_of: datetime) -> str | None:
    row = fetch_one(
        """
        SELECT status
        FROM system_health_snapshots
        WHERE as_of < :as_of
        ORDER BY as_of DESC, id DESC
        LIMIT 1
        """,
        {"as_of": as_of},
    )
    return str(row.get("status")) if row and row.get("status") else None


def _iso_value(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    return str(value) if value is not None else None
