"""观测性维(2026-07-14):两审计读端点片面覆盖诚实标——coverage_note 走 envelope 顶层
meta(additive·data 仍为 list 不破形)。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import src.api.config_routes as config_routes
import src.api.llm_routes as llm_routes

pytestmark = pytest.mark.unit

_USER = SimpleNamespace(id=1)


def test_llm_calls_carries_coverage_note_without_reshaping(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_routes, "list_llm_calls", lambda **kw: [{"id": 1}])
    out = llm_routes.list_llm_calls_api(limit=50, task_type=None, status=None, user=_USER)
    assert out["data"] == [{"id": 1}]  # 不破形:data 仍是 list(未包成 {items, note})
    assert "llm_usage_records" in out["meta"]["coverage_note"]
    assert "llm_service" in out["meta"]["coverage_note"]


def test_external_call_audits_carries_coverage_note_without_reshaping(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config_routes.config_service, "list_external_call_audits", lambda **kw: [{"id": 2}])
    out = config_routes.list_external_call_audits_api(limit=50, task_type=None, status=None, user=_USER)
    assert out["data"] == [{"id": 2}]
    assert "llm_usage_records" in out["meta"]["coverage_note"]
