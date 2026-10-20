"""O-C RAWCAP(观测性维·2026-07-14):承重 LLM 原文取证——门控/入队/失败可见/health 数据态/保留。"""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest

import src.services.llm.llm_raw_capture_service as svc

pytestmark = pytest.mark.unit


def _install_fake_queue(monkeypatch: pytest.MonkeyPatch, sent: list, *, send_error: Exception | None = None) -> None:
    def _send(payload: dict) -> None:
        if send_error is not None:
            raise send_error
        sent.append(payload)

    fake_tasks = types.ModuleType("src.workers.tasks")
    fake_tasks.capture_llm_raw = SimpleNamespace(send=_send)
    monkeypatch.setitem(sys.modules, "src.workers.tasks", fake_tasks)
    fake_tq = types.ModuleType("src.infrastructure.task_queue")
    fake_tq.configure_dramatiq_broker = lambda: None
    monkeypatch.setitem(sys.modules, "src.infrastructure.task_queue", fake_tq)


def _capture(**over):
    kwargs = {
        "llm_call_id": 7,
        "task_type": "sector_digest",
        "model": "m1",
        "feature": "sector_digest",
        "user_id": 1,
        "prompt_hash": "ph",
        "response_hash": "rh",
        "raw_request": {"model": "m1", "messages": [{"role": "user", "content": "x"}]},
        "raw_response": {"choices": []},
        **over,
    }
    return svc.maybe_capture_llm_raw(**kwargs)


def test_whitelist_hit_enqueues_actor(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list = []
    _install_fake_queue(monkeypatch, sent)
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_ENABLED", True)
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_TASK_TYPES", frozenset({"sector_digest"}))
    assert _capture() is True
    assert len(sent) == 1
    payload = sent[0]
    assert payload["llm_call_id"] == 7 and payload["prompt_hash"] == "ph"
    assert payload["raw_request"]["messages"]  # 原文请求随件
    assert isinstance(payload["raw_response"], str)  # 非 str 响应 json 化后入队


def test_whitelist_miss_and_master_switch_do_not_enqueue(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list = []
    _install_fake_queue(monkeypatch, sent)
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_ENABLED", True)
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_TASK_TYPES", frozenset({"sector_digest"}))
    assert _capture(task_type="stock_analysis") is False  # 白名单未命中
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_ENABLED", False)
    assert _capture() is False  # 总闸关
    assert sent == []


def test_enqueue_failure_is_swallowed_and_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list = []
    _install_fake_queue(monkeypatch, sent, send_error=RuntimeError("broker down"))
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_ENABLED", True)
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_TASK_TYPES", frozenset({"sector_digest"}))
    before = svc.enqueue_failure_count()
    assert _capture() is False  # 钉①:不上抛(LLM 主链路照常返回)
    assert svc.enqueue_failure_count() == before + 1
    assert sent == []


def test_worker_insert_writes_capture_table(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_sql: list[str] = []
    monkeypatch.setattr(svc, "execute", lambda sql, params: captured_sql.append(sql))
    svc.insert_llm_raw_capture({"task_type": "sector_digest", "prompt_hash": "ph", "raw_request": {}, "raw_response": "{}"})
    assert "INSERT INTO llm_raw_captures" in captured_sql[0]


def test_health_signal_warn_when_enabled_but_zero_captures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_ENABLED", True)
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_TASK_TYPES", frozenset({"sector_digest"}))
    monkeypatch.setattr(svc, "fetch_one", lambda sql, params: {"weighted_calls": 5, "captures": 0})
    warn = svc.raw_capture_health_signal()
    assert warn["status"] == "WARN" and warn["state"] == "ENABLED_NOT_CAPTURING"

    monkeypatch.setattr(svc, "fetch_one", lambda sql, params: {"weighted_calls": 5, "captures": 4})
    ok = svc.raw_capture_health_signal()
    assert ok["status"] == "OK" and ok["captures_24h"] == 4

    monkeypatch.setattr(svc, "fetch_one", lambda sql, params: {"weighted_calls": 0, "captures": 0})
    idle = svc.raw_capture_health_signal()
    assert idle["status"] == "OK"  # 无承重调用=无捕获预期·不误报


def test_health_signal_disabled_is_honest_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc.cfg, "LLM_RAW_CAPTURE_ENABLED", False)
    monkeypatch.setattr(svc, "fetch_one", lambda *a, **k: pytest.fail("disabled must not query"))
    out = svc.raw_capture_health_signal()
    assert out["status"] == "OK" and out["state"] == "DISABLED"


def test_retention_purge_deletes_by_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}
    monkeypatch.setattr(svc, "fetch_one", lambda sql, params: seen.update({"sql": sql, "params": params}) or {"deleted_count": 5})
    assert svc.purge_expired_captures(retention_days=90) == 5
    assert "DELETE FROM llm_raw_captures" in seen["sql"] and "make_interval" in seen["sql"]
    assert seen["params"] == {"days": 90}
