"""B-2 候选池 API(契约 K-1)· batch 幂等 skip + GET filter/limit/offset + PATCH 归档复用/拒非 ARCHIVED + list 不包裹。无真库。"""
from __future__ import annotations

import pytest

import src.services.ops.watchlist_service as wl
import src.api.stock_routes as routes
from src.services.ops.auth_service import CurrentUser

pytestmark = pytest.mark.unit

_USER = CurrentUser(id=7, username="u", display_name=None, email=None, role="USER", status="ACTIVE")


# ─────────────── batch:组装 + 幂等 skip ───────────────
def test_batch_add_idempotent_and_assembly(monkeypatch):
    cap: list = []
    monkeypatch.setattr(wl, "_pool_active_ts_codes", lambda **k: {"600519.SH"})  # 已在池
    monkeypatch.setattr(wl, "_held_ts_codes", lambda uid: {"000001.SZ"})  # 已持仓
    monkeypatch.setattr(wl, "_stock_name", lambda code: "宁德时代")
    monkeypatch.setattr(wl, "execute", lambda sql, params: cap.append((sql, params)) or 1)  # 桩返 rowcount(BZ-4 后 0=冲突 skip)
    import src.services.news.targeted_news_service as tn

    monkeypatch.setattr(tn, "sync_targeted_news", lambda **kw: {})  # A-3 钩子静音(unit 无网)

    out = wl.batch_add_watchlist_items(
        user_id=7,
        account_id=None,
        family_id=7,
        items=[
            {"ts_code": "600519.SH", "source": "SCREENER"},  # 已在池 → skip
            {"ts_code": "000001.SZ", "source": "EVENT"},  # 已持仓 → skip
            {"ts_code": "300750.sz", "source": "theme", "source_ref_id": "theme:9", "note": "n"},  # 新
            {"ts_code": "300750.SZ", "source": "THEME"},  # batch 内重复 → 第二次 already_in_pool
            {"ts_code": "", "source": "MANUAL"},  # 非法码
        ],
    )
    assert out["created"] == 1 and len(cap) == 1
    reasons = {(s["ts_code"], s["reason"]) for s in out["skipped"]}
    assert ("600519.SH", "already_in_pool") in reasons and ("000001.SZ", "already_holding") in reasons
    assert ("300750.SZ", "already_in_pool") in reasons and ("", "invalid_ts_code") in reasons
    sql, params = cap[0]
    assert "stage" not in sql  # INSERT 不显式写 stage → server_default 'CANDIDATE'(单一回填口径·遵 B-1)
    assert params["ts_code"] == "300750.SZ" and params["source"] == "THEME"  # normalize + upper
    assert params["source_ref_id"] == "theme:9" and params["stock_name"] == "宁德时代"


# ─────────────── GET:stage/source 过滤 + limit/offset 仅裁剪 ───────────────
def test_list_watchlist_filters_and_slicing(monkeypatch):
    cap: list = []
    monkeypatch.setattr(wl, "fetch_all", lambda sql, params: cap.append((sql, params)) or [])
    wl.list_watchlist(user_id=7, stage="candidate", source="screener", limit=20, offset=40)
    sql, params = cap[0]
    assert "stage = :stage" in sql and params["stage"] == "CANDIDATE"  # 大小写不敏感
    assert "source = :source" in sql and params["source"] == "SCREENER"
    assert "LIMIT :limit" in sql and params["limit"] == 20 and "OFFSET :offset" in sql and params["offset"] == 40

    cap.clear()
    wl.list_watchlist(user_id=7)  # 不传 → 行为不变(无过滤/裁剪)
    sql2, params2 = cap[0]
    assert "stage" not in sql2 and "LIMIT" not in sql2 and "OFFSET" not in sql2


# ─────────────── PATCH:归档复用 archive_watchlist_item + 拒非 ARCHIVED ───────────────
def test_patch_archive_reuses_atomic_helper(monkeypatch):
    row = {"id": 5, "ts_code": "600519.SH", "account_id": 3, "user_id": 7, "status": "ACTIVE", "stage": "CANDIDATE"}
    called: dict = {}

    def fake_archive(ts_code, *, user_id=None, account_id=None, row_id=None):
        called.update(ts_code=ts_code, user_id=user_id, account_id=account_id, row_id=row_id)
        return {"ts_code": ts_code, "archived": True}

    monkeypatch.setattr(wl, "fetch_one", lambda sql, params: dict(row))
    monkeypatch.setattr(wl, "archive_watchlist_item", fake_archive)
    monkeypatch.setattr(wl, "execute", lambda *a, **k: (_ for _ in ()).throw(AssertionError("归档不该走独立 UPDATE")))
    wl.patch_watchlist_item(5, user_id=7, stage="ARCHIVED")
    assert called == {"ts_code": "600519.SH", "user_id": 7, "account_id": 3, "row_id": 5}  # 锁单行·防跨 account 误归档


def test_patch_rejects_non_archived_stage(monkeypatch):
    monkeypatch.setattr(wl, "fetch_one", lambda sql, params: {"id": 5, "ts_code": "600519.SH", "account_id": None})
    with pytest.raises(ValueError, match="ARCHIVED"):
        wl.patch_watchlist_item(5, user_id=7, stage="VERIFIED")  # 流转服务端专有(K-2)→ 400


def test_patch_missing_row_raises_lookup(monkeypatch):
    monkeypatch.setattr(wl, "fetch_one", lambda sql, params: None)
    with pytest.raises(LookupError):
        wl.patch_watchlist_item(999, user_id=7, stage="ARCHIVED")  # 非本人/不存在 → 404


def test_patch_note_only_updates_note(monkeypatch):
    cap: list = []
    monkeypatch.setattr(wl, "fetch_one", lambda sql, params: {"id": 5, "ts_code": "600519.SH", "account_id": None})
    monkeypatch.setattr(wl, "execute", lambda sql, params: cap.append(sql))
    monkeypatch.setattr(wl, "archive_watchlist_item", lambda *a, **k: (_ for _ in ()).throw(AssertionError("note-only 不该归档")))
    wl.patch_watchlist_item(5, user_id=7, note="加仓观察")
    assert len(cap) == 1 and "note = :note" in cap[0]


# ─────────────── 路由:GET 响应仍 list 不包裹(AO-3) ───────────────
def test_get_watchlist_api_returns_bare_list(monkeypatch):
    monkeypatch.setattr(routes, "list_watchlist", lambda **k: [{"id": 1, "ts_code": "600519.SH", "stage": "CANDIDATE"}])
    resp = routes.list_watchlist_api(account_id=None, group_id=None, stage="CANDIDATE", source=None, limit=None, offset=None, user=_USER)
    assert isinstance(resp["data"], list)  # ApiEnvelope[list[...]]·不包 {items,total}
    assert resp["data"][0]["stage"] == "CANDIDATE"


def test_batch_api_passes_items_and_scope(monkeypatch):
    from src.domain.schemas import WatchlistBatchAddRequest

    cap: dict = {}

    def fake_batch(**kwargs):
        cap.update(kwargs)
        return {"created": 1, "skipped": []}

    monkeypatch.setattr(routes, "batch_add_watchlist_items", fake_batch)
    payload = WatchlistBatchAddRequest.model_validate({"items": [{"ts_code": "600519.SH", "source": "SCREENER", "source_ref_id": "snap:1"}]})
    resp = routes.batch_add_watchlist_api(payload, account_id=None, user=_USER)
    assert resp["data"]["created"] == 1
    assert cap["user_id"] == 7 and cap["family_id"] == 7
    assert cap["items"][0]["source_ref_id"] == "snap:1"  # payload 组装透传
