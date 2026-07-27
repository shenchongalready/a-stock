from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest

from src.services.ops import system_health_service as service

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _ok_source_health(monkeypatch: pytest.MonkeyPatch) -> None:
    # P0:classify 现含 source_health 信号(直读 data_source_health)。本文件测其它 5 个信号 →
    # 默认 mock 源健康全 OK,使绿基线不被源信号干扰。源信号专测见 test_source_health_signal.py。
    monkeypatch.setattr(
        service,
        "_read_source_health",
        lambda: {"results": [{"source_key": "tushare", "status": "OK"}], "summary": {}},
    )


def _ok_raw_capture(monkeypatch: pytest.MonkeyPatch) -> None:
    # O-C RAWCAP(2026-07-14):classify 现含 llm_raw_capture 信号(直读 llm_calls/llm_raw_captures)。
    # 绿基线测试桩 OK(数据态专测见 test_obs_rawcap.py)。
    monkeypatch.setattr(service, "_llm_raw_capture_signal", lambda reasons, counts=None: {"status": "OK", "state": "ENABLED"})  # ⑥收尾:签名 additive 适配


def _healthy_dashboard() -> dict:
    return {
        "generated_at": "2026-06-19T00:00:00+00:00",
        "data_quality_gate": {"status": "fresh", "stale_count": 0, "missing_count": 0, "rows": []},
        "worker": {
            "heartbeats": {"redis_available": True, "active_count": 1, "workers": []},
            "task_queue": {"queued_total": 0, "running_total": 0, "stale_queued_total": 0},
        },
        "tasks": {"active": [], "status_counts": [{"status": "succeeded", "count": 8}], "recent_errors": []},
        "scheduler": {"recent_errors": [], "status_counts": []},
        "llm_cost": {"status": "OK", "today": {"budget_exceeded_count": 0}, "budget_touched": False},
    }


def test_system_health_ok_when_all_reused_signals_green(monkeypatch: pytest.MonkeyPatch) -> None:
    _ok_raw_capture(monkeypatch)
    result = service.classify_system_health(_healthy_dashboard())

    assert result["status"] == "OK"
    assert result["reasons"] == []
    assert result["signals"]["data_quality"]["status"] == "OK"
    assert result["signals"]["worker"]["status"] == "OK"


def test_system_health_warns_for_stale_data_and_recent_failures() -> None:
    dashboard = _healthy_dashboard()
    dashboard["data_quality_gate"] = {"status": "stale", "stale_count": 2, "missing_count": 0, "rows": []}
    dashboard["tasks"] = {
        "active": [],
        "status_counts": [{"status": "succeeded", "count": 8}, {"status": "failed", "count": 1}],
        "recent_errors": [{"id": 1}],
    }

    result = service.classify_system_health(dashboard)

    assert result["status"] == "WARN"
    assert "data_quality:stale_count=2" in result["reasons"]
    assert "tasks:recent_failures=1" in result["reasons"]


def test_system_health_critical_for_missing_data_or_no_worker() -> None:
    dashboard = _healthy_dashboard()
    dashboard["data_quality_gate"] = {"status": "missing", "stale_count": 0, "missing_count": 1, "rows": []}
    dashboard["worker"]["heartbeats"] = {"redis_available": True, "active_count": 0, "workers": []}

    result = service.classify_system_health(dashboard)

    assert result["status"] == "CRITICAL"
    assert "data_quality:missing_count=1" in result["reasons"]
    assert "worker:no_active_worker" in result["reasons"]


def test_system_health_critical_for_stale_running_task_heartbeat() -> None:
    dashboard = _healthy_dashboard()
    stale = datetime.now(timezone.utc) - timedelta(minutes=30)
    dashboard["tasks"]["active"] = [{"id": 99, "status": "running", "last_heartbeat_at": stale.isoformat()}]

    result = service.classify_system_health(dashboard)

    assert result["status"] == "CRITICAL"
    assert any(reason.startswith("tasks:stale_heartbeat=") for reason in result["reasons"])
    assert result["signals"]["tasks"]["heartbeat"]["stale_task_ids"] == [99]


def test_system_health_unknown_signal_warns_without_becoming_critical() -> None:
    dashboard = _healthy_dashboard()
    dashboard["worker"] = {"heartbeats": {"redis_available": False}, "task_queue": {"queued_total": 0}}

    result = service.classify_system_health(dashboard)

    assert result["status"] == "WARN"
    assert "worker:heartbeat_unknown" in result["reasons"]


def test_system_health_warns_for_llm_budget_without_becoming_critical() -> None:
    dashboard = _healthy_dashboard()
    dashboard["llm_cost"] = {"status": "WARN", "today": {"budget_exceeded_count": 2}, "budget_touched": True}

    result = service.classify_system_health(dashboard)

    assert result["status"] == "WARN"
    assert "llm_cost:budget_exceeded=2" in result["reasons"]
    assert result["signals"]["llm_cost"]["status"] == "WARN"


def test_assess_system_health_reuses_ops_dashboard(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, object] = {}

    def fake_build_ops_dashboard(*, hours: int, use_cache: bool):
        calls["hours"] = hours
        calls["use_cache"] = use_cache
        return _healthy_dashboard()

    monkeypatch.setattr(service, "build_ops_dashboard", fake_build_ops_dashboard)
    _ok_raw_capture(monkeypatch)

    result = service.assess_system_health(hours=6)

    assert result["status"] == "OK"
    assert calls == {"hours": 6, "use_cache": False}


def test_record_system_health_snapshot_persists_append_only_row(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_fetch_one_returning(sql: str, params: dict):
        captured["sql"] = sql
        captured["params"] = params
        return {
            "id": 7,
            "as_of": params["as_of"],
            "status": params["status"],
            "reasons": ["data_quality:stale_count=1"],
            "signals": {"data_quality": {"status": "WARN"}},
            "created_at": params["as_of"],
        }

    monkeypatch.setattr(service, "fetch_one_returning", fake_fetch_one_returning)
    as_of = datetime(2026, 6, 19, tzinfo=timezone.utc)

    result = service.record_system_health_snapshot(
        as_of=as_of,
        health={
            "status": "WARN",
            "reasons": ["data_quality:stale_count=1"],
            "signals": {"data_quality": {"status": "WARN"}},
        },
    )

    assert "INSERT INTO system_health_snapshots" in str(captured["sql"])
    params = captured["params"]
    assert params["as_of"] == as_of
    assert params["status"] == "WARN"
    assert '"data_quality:stale_count=1"' in params["reasons"]
    assert '"data_quality"' in params["signals"]
    assert result["snapshot"]["id"] == 7


def test_record_system_health_snapshot_emits_structured_event_when_entering_critical(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    emitted: list[dict] = []

    monkeypatch.setattr(service, "fetch_one", lambda sql, params: {"status": "WARN"})
    monkeypatch.setattr(
        service,
        "fetch_one_returning",
        lambda sql, params: {
            "id": 8,
            "as_of": params["as_of"],
            "status": params["status"],
            "reasons": ["worker:no_active_worker"],
            "signals": {"worker": {"status": "CRITICAL"}},
            "created_at": params["as_of"],
        },
    )
    monkeypatch.setattr(
        service,
        "notify",
        lambda **kwargs: emitted.append(kwargs) or [{"channel": "local_log", "ok": True, "log_id": 42}],
    )

    with caplog.at_level(logging.CRITICAL):
        result = service.record_system_health_snapshot(
            as_of=datetime(2026, 6, 19, tzinfo=timezone.utc),
            health={
                "status": "CRITICAL",
                "reasons": ["worker:no_active_worker"],
                "signals": {"worker": {"status": "CRITICAL"}},
            },
        )

    assert result["previous_status"] == "WARN"
    assert result["critical_event"]["notification_results"][0]["log_id"] == 42
    # 点5：不再硬编码 local_log，channels=None → notify 用 env 配的默认运维渠道
    assert emitted[0]["channels"] is None
    payload = emitted[0]["payload"]
    assert payload["event_type"] == "system_health.critical"
    assert payload["status"] == "CRITICAL"
    assert payload["previous_status"] == "WARN"
    assert payload["trigger"] == "transition"  # 刚进 CRITICAL = 即时响
    assert payload["snapshot_id"] == 8
    assert payload["reasons"] == ["worker:no_active_worker"]
    assert payload["signals"]["worker"]["status"] == "CRITICAL"
    assert any("system_health critical" in record.message for record in caplog.records)


def test_record_system_health_snapshot_does_not_repeat_continuous_critical_within_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    as_of = datetime(2026, 6, 19, tzinfo=timezone.utc)
    monkeypatch.setattr(service, "_previous_snapshot_status", lambda _as_of: "CRITICAL")
    # 上次告警 5min 前 < 30min cooldown → 持续 CRITICAL 不补发
    monkeypatch.setattr(service, "_recent_critical_alert_at", lambda _as_of: as_of - timedelta(minutes=5))
    monkeypatch.setattr(
        service,
        "fetch_one_returning",
        lambda sql, params: {"id": 9, "as_of": params["as_of"], "status": params["status"], "created_at": params["as_of"]},
    )
    monkeypatch.setattr(service, "notify", lambda **kwargs: pytest.fail("continuous CRITICAL within cooldown must not spam"))

    result = service.record_system_health_snapshot(
        as_of=as_of,
        health={"status": "CRITICAL", "reasons": ["worker:no_active_worker"], "signals": {}},
    )

    assert result["previous_status"] == "CRITICAL"
    assert result["critical_event"] is None


def test_record_system_health_snapshot_reemits_continuous_critical_after_cooldown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emitted: list[dict] = []
    as_of = datetime(2026, 6, 19, tzinfo=timezone.utc)
    monkeypatch.setattr(service, "_previous_snapshot_status", lambda _as_of: "CRITICAL")
    # 上次告警 31min 前 >= 30min cooldown → 持续 CRITICAL 补发一次(防 transition 漏报/没人在)
    monkeypatch.setattr(service, "_recent_critical_alert_at", lambda _as_of: as_of - timedelta(minutes=31))
    monkeypatch.setattr(
        service,
        "fetch_one_returning",
        lambda sql, params: {"id": 12, "as_of": params["as_of"], "status": params["status"], "created_at": params["as_of"]},
    )
    monkeypatch.setattr(service, "notify", lambda **kwargs: emitted.append(kwargs) or [{"channel": "wecom", "ok": True, "log_id": 7}])

    result = service.record_system_health_snapshot(
        as_of=as_of,
        health={"status": "CRITICAL", "reasons": ["worker:no_active_worker", "worker:stale_queued_total=372"], "signals": {}},
    )

    assert result["previous_status"] == "CRITICAL"
    assert result["critical_event"]["payload"]["trigger"] == "sustained"
    assert emitted[0]["channels"] is None  # 仍走 env 默认渠道
    assert emitted[0]["payload"]["trigger"] == "sustained"


def test_record_system_health_snapshot_reemits_when_no_prior_alert_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 持续 CRITICAL 但 notification_logs 查不到既往告警(transition 那次漏发/日志失败)→ 兜底补发
    emitted: list[dict] = []
    monkeypatch.setattr(service, "_previous_snapshot_status", lambda _as_of: "CRITICAL")
    monkeypatch.setattr(service, "_recent_critical_alert_at", lambda _as_of: None)
    monkeypatch.setattr(
        service,
        "fetch_one_returning",
        lambda sql, params: {"id": 13, "as_of": params["as_of"], "status": params["status"], "created_at": params["as_of"]},
    )
    monkeypatch.setattr(service, "notify", lambda **kwargs: emitted.append(kwargs) or [{"channel": "email", "ok": True}])

    result = service.record_system_health_snapshot(
        as_of=datetime(2026, 6, 19, tzinfo=timezone.utc),
        health={"status": "CRITICAL", "reasons": ["worker:no_active_worker"], "signals": {}},
    )

    assert result["critical_event"]["payload"]["trigger"] == "sustained"
    assert len(emitted) == 1


def test_stale_queued_threshold_raised_to_20() -> None:
    # 点3：旧默认 1 = 任何 1 个 stale 就 CRITICAL(bug);新默认 20 → 19 不升级、20 才 CRITICAL
    dashboard = _healthy_dashboard()
    dashboard["worker"]["task_queue"] = {"queued_total": 10, "running_total": 0, "stale_queued_total": 19}
    below = service.classify_system_health(dashboard)
    assert below["status"] != "CRITICAL"
    assert not any(r.startswith("worker:stale_queued_total") for r in below["reasons"])

    dashboard["worker"]["task_queue"]["stale_queued_total"] = 20
    at_threshold = service.classify_system_health(dashboard)
    assert at_threshold["status"] == "CRITICAL"
    assert "worker:stale_queued_total=20" in at_threshold["reasons"]


def test_recent_critical_alert_at_fail_open_on_query_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 告警路径 fail-open：notification_logs 查询炸了 → None(宁可补发不漏报)，不冒泡炸掉快照
    def boom(sql, params):
        raise RuntimeError("notification_logs unavailable")

    monkeypatch.setattr(service, "fetch_one", boom)
    assert service._recent_critical_alert_at(datetime(2026, 6, 19, tzinfo=timezone.utc)) is None


def test_record_system_health_snapshot_unknown_warn_does_not_emit_critical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        service,
        "fetch_one_returning",
        lambda sql, params: {"id": 10, "as_of": params["as_of"], "status": params["status"], "created_at": params["as_of"]},
    )
    monkeypatch.setattr(service, "notify", lambda **kwargs: pytest.fail("WARN/unknown must not emit CRITICAL"))

    result = service.record_system_health_snapshot(
        as_of=datetime(2026, 6, 19, tzinfo=timezone.utc),
        health={"status": "WARN", "reasons": ["worker:heartbeat_unknown"], "signals": {"worker": {"status": "WARN"}}},
    )

    assert result["status"] == "WARN"
    assert result["previous_status"] is None
    assert result["critical_event"] is None
