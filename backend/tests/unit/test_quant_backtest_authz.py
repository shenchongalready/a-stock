"""CA3 BE-P0-01(2026-07-17·安全级):GET /quant/backtest/runs/{run_id} 无 user 依赖=
未授权跨用户读。修:detail 归属校验(run 属主经产出 task 反查·非属主 404 不泄存在性·
对齐 /tasks/{id} 口径)+list per-user 白名单(run_ids=用户产出集·admin 全见)。
②扫描清单:factors catalog/validation=全局研究数据(非用户隔离·登录即可)留;
未登录 401=main.py 全局 deny-by-default 承保(源断言 Depends 在场)。无真库无网。"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

import src.api.quant_routes as routes

pytestmark = pytest.mark.unit


class _User:
    def __init__(self, uid: int, admin: bool = False):
        self.id = uid
        self.is_admin = admin


_TASK_RESULT = {"kind": "backtest_run", "run": {"run_id": "r-abc"}, "task": {"created_by_user_id": 7}}


# ─────────────── detail:归属校验(task 形) ───────────────
def test_other_user_reads_owner_run_gets_404(monkeypatch):
    monkeypatch.setattr(routes, "get_backtest_run_or_task", lambda rid: dict(_TASK_RESULT))
    with pytest.raises(HTTPException) as exc:
        routes.get_quant_backtest_run_api("r-abc", user=_User(8))
    assert exc.value.status_code == 404  # ★非属主 404(不泄存在性·非 403)


def test_owner_reads_own_run_ok(monkeypatch):
    monkeypatch.setattr(routes, "get_backtest_run_or_task", lambda rid: dict(_TASK_RESULT))
    out = routes.get_quant_backtest_run_api("r-abc", user=_User(7))
    assert out["data"]["run"]["run_id"] == "r-abc"


def test_admin_reads_any_run_ok(monkeypatch):
    monkeypatch.setattr(routes, "get_backtest_run_or_task", lambda rid: dict(_TASK_RESULT))
    out = routes.get_quant_backtest_run_api("r-abc", user=_User(1, admin=True))
    assert out["data"]["run"]["run_id"] == "r-abc"


# ─────────────── detail:纯 run 形(无 task)经反查 ───────────────
def test_pure_run_form_resolves_creator_via_task_lookup(monkeypatch):
    monkeypatch.setattr(routes, "get_backtest_run_or_task", lambda rid: {"kind": "backtest_run", "run": {"run_id": "r-x"}})
    monkeypatch.setattr(routes, "get_backtest_run_creator", lambda rid: 7)
    assert routes.get_quant_backtest_run_api("r-x", user=_User(7))["data"]["run"]["run_id"] == "r-x"
    with pytest.raises(HTTPException) as exc:
        routes.get_quant_backtest_run_api("r-x", user=_User(8))
    assert exc.value.status_code == 404


def test_ownerless_run_hidden_from_non_admin_visible_to_admin(monkeypatch):
    # system/无主(反查 None·历史直跑形)=对齐 /tasks/{id} 口径:int(None or 0)!=uid → 非 admin 404·admin 可见
    monkeypatch.setattr(routes, "get_backtest_run_or_task", lambda rid: {"kind": "backtest_run", "run": {"run_id": "r-sys"}})
    monkeypatch.setattr(routes, "get_backtest_run_creator", lambda rid: None)
    with pytest.raises(HTTPException):
        routes.get_quant_backtest_run_api("r-sys", user=_User(8))
    assert routes.get_quant_backtest_run_api("r-sys", user=_User(1, admin=True))["data"]["run"]["run_id"] == "r-sys"


def test_missing_run_still_404(monkeypatch):
    monkeypatch.setattr(routes, "get_backtest_run_or_task", lambda rid: None)
    with pytest.raises(HTTPException) as exc:
        routes.get_quant_backtest_run_api("nope", user=_User(7))
    assert exc.value.status_code == 404  # 不存在与非属主同响应=不可区分(不泄存在性)


# ─────────────── list:per-user 白名单 ───────────────
def test_list_filters_to_user_run_ids(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(routes, "list_user_backtest_run_ids", lambda uid: ["r-1", "r-2"])
    monkeypatch.setattr(routes, "list_backtest_runs_page", lambda **kw: captured.update(kw) or {"rows": [], "total": 0})
    routes.list_quant_backtest_runs_api(user=_User(7))
    assert captured["run_ids"] == ["r-1", "r-2"]  # ★非 admin=白名单过滤(空集=零行·枚举不可行)

    routes.list_quant_backtest_runs_api(user=_User(1, admin=True))
    assert captured["run_ids"] is None  # admin=不过滤


def test_service_whitelist_pushes_any_filter(monkeypatch):
    import src.services.stock.quant_backtest_service as svc

    captured: dict = {}

    class FakeStore:
        def list_backtest_runs(self, **kw):
            captured["list"] = kw
            return []

        def count_backtest_runs(self, **kw):
            captured["count"] = kw
            return 0

    monkeypatch.setattr(svc, "_ANALYTICS_STORE", FakeStore())
    svc.list_backtest_runs_page(run_ids=["r-1"])
    assert captured["list"]["run_ids"] == ["r-1"] and captured["count"]["run_ids"] == ["r-1"]


# ─────────────── 未登录 401=全局 deny-by-default 承保(源断言) ───────────────
def test_endpoints_carry_current_user_dependency():
    import inspect

    for fn in (routes.get_quant_backtest_run_api, routes.list_quant_backtest_runs_api):
        assert "Depends(current_user)" in inspect.getsource(fn)  # 非 PUBLIC 路径+依赖注入=未登录 401
