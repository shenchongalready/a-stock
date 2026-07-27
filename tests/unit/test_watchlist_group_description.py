"""㉓ watchlist_groups description · create/update 接受 + 白名单。无真库(mock DB 层)。"""
from __future__ import annotations

import pytest

from src.infrastructure.sql_identifiers import require_column
from src.services.ops import theme_service as svc

pytestmark = pytest.mark.unit


def test_whitelist_allows_description_column():
    assert require_column("watchlist_groups", "description") == "description"  # update 走 require_column 不再拒


def test_create_group_persists_description(monkeypatch):
    cap: dict = {}

    def fake_insert(sql, params):
        cap["sql"] = sql
        cap["params"] = params
        return {"id": 1, "name": params["name"], "description": params["description"]}

    monkeypatch.setattr(svc, "fetch_one_returning", fake_insert)
    out = svc.create_watchlist_group(1, {"name": "科技龙头", "description": "AI+半导体主线"})
    assert "description" in cap["sql"] and ":description" in cap["sql"]  # INSERT 列 + 绑定
    assert cap["params"]["description"] == "AI+半导体主线"
    assert out["description"] == "AI+半导体主线"


def test_create_group_description_none_when_absent_or_blank(monkeypatch):
    cap: dict = {}
    monkeypatch.setattr(svc, "fetch_one_returning", lambda sql, params: cap.update(params=params) or {"id": 1})
    svc.create_watchlist_group(1, {"name": "无描述组"})
    assert cap["params"]["description"] is None  # 缺省 → None
    svc.create_watchlist_group(1, {"name": "空描述组", "description": "   "})
    assert cap["params"]["description"] is None  # 空白 → None(不存空串)


def test_update_group_accepts_description(monkeypatch):
    cap: dict = {}
    monkeypatch.setattr(svc, "_owned_watchlist_group", lambda user_id, group_id: {"id": group_id, "name": "旧"})
    monkeypatch.setattr(svc, "fetch_one_returning", lambda sql, params: cap.update(sql=sql, params=params) or {"id": group_id_val, "description": params.get("description")})
    group_id_val = 7
    out = svc.update_watchlist_group(1, group_id_val, {"description": "改后的说明"})
    assert "description = :description" in cap["sql"]  # description 进 UPDATE SET
    assert cap["params"]["description"] == "改后的说明" and out["description"] == "改后的说明"


def test_update_group_ignores_unknown_patch_key(monkeypatch):
    # 非白名单键被 PATCH_COLUMNS 过滤 → 无更新、返当前(证 description 是被显式加白的、非放行任意列)。
    monkeypatch.setattr(svc, "_owned_watchlist_group", lambda user_id, group_id: {"id": group_id, "name": "旧"})
    called: list = []
    monkeypatch.setattr(svc, "fetch_one_returning", lambda sql, params: called.append(1) or {"id": group_id})
    out = svc.update_watchlist_group(1, 7, {"evil_col": "x"})
    assert called == [] and out["name"] == "旧"  # 未打 UPDATE
