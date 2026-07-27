"""C-4 子二 · AUTO 主题收养闸(adopt/reject admin 端点 + AUTO 泄露封闭清单)。

覆盖 DoD:非 admin 403(admin_user 真拒 + 两端点依赖真挂)/ adopt AUTO→SYSTEM 且 evidence
留痕不清 / reject AUTO→ARCHIVED(kind 保持 AUTO=拒态·终态)/ 非 AUTO 拒 / ① AUTO 泄露
封闭清单(枚举全 themes 触点·AUTO 只在 admin 口出现·list_themes/_active_themes 不返 AUTO)。
"""
from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.params import Depends as DependsParam

import src.api.theme_routes as routes
import src.services.ops.theme_service as ts
from src.api.auth_dependencies import admin_user

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── 非 admin 403(gate 真拒 + 依赖真挂) ───────────────

def test_admin_user_rejects_non_admin_403():
    with pytest.raises(HTTPException) as exc:
        admin_user(user=SimpleNamespace(is_admin=False))
    assert exc.value.status_code == 403
    ok = SimpleNamespace(is_admin=True)
    assert admin_user(user=ok) is ok


@pytest.mark.parametrize("endpoint", [routes.admin_adopt_theme_api, routes.admin_reject_theme_api])
def test_both_endpoints_wired_to_admin_user_dependency(endpoint):
    # F-001 越权面机制真相:route 函数签名里真挂 Depends(admin_user)——挂错/漏挂即红
    deps = [
        param.default.dependency
        for param in inspect.signature(endpoint).parameters.values()
        if isinstance(param.default, DependsParam)
    ]
    assert admin_user in deps


# ─────────────── adopt / reject 状态流转(service 层) ───────────────

_AUTO_ROW = {"id": 7, "slug": "solid-state-battery", "name": "固态电池", "kind": "AUTO",
             "status": "ACTIVE", "category": "产业链", "evidence": {"cluster_key": "abc"}}


def _wire(monkeypatch, *, row=_AUTO_ROW):
    captured: dict = {}
    monkeypatch.setattr(ts, "fetch_one", lambda sql, params: dict(row) if row else None)

    def fake_returning(sql, params):
        captured["sql"] = sql
        captured["params"] = params
        return {**(row or {}), "kind": "SYSTEM"}

    monkeypatch.setattr(ts, "fetch_one_returning", fake_returning)
    return captured


def test_adopt_auto_to_system_evidence_untouched(monkeypatch):
    captured = _wire(monkeypatch)
    ts.adopt_auto_theme(7, name="固态电池产业", category=None)
    sql = captured["sql"]
    assert "SET kind = 'SYSTEM'" in sql and "status = 'ACTIVE'" in sql  # 收养即活(被拒行人工显式复活同口)
    assert "kind = 'AUTO'" in sql  # WHERE 守卫:并发下行已变则零行
    assert "evidence" not in sql  # ③裁定:evidence 留痕不清(收养决策依据·UPDATE 不碰该列)
    assert captured["params"]["name"] == "固态电池产业" and captured["params"]["category"] is None


def test_adopt_without_overrides_keeps_llm_values(monkeypatch):
    captured = _wire(monkeypatch)
    ts.adopt_auto_theme(7)
    assert captured["params"]["name"] is None and captured["params"]["category"] is None  # COALESCE 保原值


def test_reject_auto_to_archived_kind_stays_auto(monkeypatch):
    captured = _wire(monkeypatch)
    ts.reject_auto_theme(7)
    sql = captured["sql"]
    assert "SET status = 'ARCHIVED'" in sql and "kind = 'AUTO'" in sql
    assert "SET kind" not in sql  # kind 保持 AUTO=拒态(四态语义);slug/cluster_key 已在册·永不重提
    assert "evidence" not in sql


def test_adopt_reject_non_auto_refused(monkeypatch):
    _wire(monkeypatch, row={**_AUTO_ROW, "kind": "SYSTEM"})
    with pytest.raises(ValueError, match="only AUTO"):
        ts.adopt_auto_theme(7)
    with pytest.raises(ValueError, match="only AUTO"):
        ts.reject_auto_theme(7)
    _wire(monkeypatch, row=None)
    with pytest.raises(LookupError):
        ts.adopt_auto_theme(404)


def test_route_error_mapping(monkeypatch):
    monkeypatch.setattr(routes.service, "adopt_auto_theme", lambda *a, **kw: (_ for _ in ()).throw(ValueError("only AUTO themes can be adopted/rejected")))
    with pytest.raises(HTTPException) as exc:
        routes.admin_adopt_theme_api(7, None, SimpleNamespace(is_admin=True))
    assert exc.value.status_code == 400
    monkeypatch.setattr(routes.service, "reject_auto_theme", lambda *a, **kw: (_ for _ in ()).throw(LookupError("theme not found")))
    with pytest.raises(HTTPException) as exc:
        routes.admin_reject_theme_api(404, SimpleNamespace(is_admin=True))
    assert exc.value.status_code == 404


# ─────────────── ① AUTO 泄露封闭清单(枚举全 themes 触点·照 C-0f 惯例) ───────────────

def test_auto_leak_closed_list_all_themes_touchpoints():
    # 触点文件闭集:新触点必须先过「AUTO 可见性纪律」再入册,否则此断言失败
    hits = sorted(
        str(p.relative_to(_REPO_ROOT))
        for p in (_REPO_ROOT / "src").rglob("*.py")
        if any(marker in p.read_text(encoding="utf-8", errors="replace")
               for marker in ("FROM themes", "JOIN themes", "INTO themes", "UPDATE themes"))
    )
    assert hits == [
        "src/services/event/event_narrative_service.py",  # 事件链 theme 参数过滤:JOIN 经 news_theme_tags——AUTO 不打标·无 tag 行·数据面空
        "src/services/news/news_theme_service.py",  # _active_themes(打标)+ list_news_by_theme(slug 查·AUTO 无 tags 返空)
        "src/services/news/theme_auto_propose_service.py",  # C-4 子一写口(INSERT kind='AUTO'·非用户读点)
        "src/services/ops/theme_auto_candidate_service.py",  # K-31 admin_user 后独立 AUTO 候选读口
        "src/services/ops/theme_service.py",  # 用户 CRUD(kind='SYSTEM' OR user_id 过滤)+ 本次 admin 收养口(唯一 AUTO 出口·admin_user gate)
    ]


def test_user_read_points_never_return_auto():
    import src.services.news.news_theme_service as nts

    # 打标源:SYSTEM-only——AUTO 永不进 run_news_theme_tagging(收养后 kind=SYSTEM 才进=活主题)
    assert "kind = 'SYSTEM'" in inspect.getsource(nts._active_themes)
    assert "kind = 'SYSTEM'" in inspect.getsource(nts._theme_members_by_code)
    # 用户列表/详情:kind='SYSTEM' OR user_id=——AUTO(kind AUTO·user_id NULL)两口均不返
    assert "(kind = 'SYSTEM' OR user_id = :user_id)" in inspect.getsource(ts.list_themes)
    assert "(kind = 'SYSTEM' OR user_id = :user_id)" in inspect.getsource(ts._visible_theme)
    # narrative 事件链 theme 过滤:AUTO 无 tags·JOIN 数据面空(结构断言:经 news_theme_tags 走)
    import src.services.event.event_narrative_service as narrative

    assert "JOIN news_theme_tags nt ON nt.news_id" in inspect.getsource(narrative.list_event_chains)
