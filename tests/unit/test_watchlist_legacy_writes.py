"""读码维修复车A:watchlist 遗留写路径对齐(BZ-1/2/3/7/8 + BZ-4 并车·2026-07-10)。
同根:遗留 POST/DELETE /watchlist 未按 B-1(归档原子·uq 释放)/B-4(stage 服务端专有)不变式改造。
BZ-4:Codex P-1 探针坐实(NULL account_id 绕过 uq·无 23505)→ 裁定并入本车:迁移 094 重建
NULLS NOT DISTINCT + batch INSERT 补 ON CONFLICT DO NOTHING(apply 归 Codex·复跑 P-1 应转 23505)。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]
_MIGRATION_094 = _REPO_ROOT / "alembic/versions/20260710_094_watchlist_uq_nulls_not_distinct.py"


def _upsert_calls(monkeypatch, stored_row: dict | None, **kwargs):
    """DB 仿真:fetch_one 按 status='ACTIVE' 过滤存量行(存量非 ACTIVE → 查不到 → 走新插)。"""
    import src.services.ops.watchlist_service as ws

    calls: list[tuple[str, dict]] = []
    fetch_sqls: list[str] = []

    def fake_fetch_one(sql, params):
        fetch_sqls.append(sql)
        if stored_row and str(stored_row.get("status") or "").upper() == "ACTIVE":
            return dict(stored_row)
        return None

    def fake_execute(sql, params):
        calls.append((sql, params))
        return 1

    monkeypatch.setattr(ws, "fetch_one", fake_fetch_one)
    monkeypatch.setattr(ws, "execute", fake_execute)
    out = ws.upsert_watchlist_item(ts_code="000001.SZ", stock_name="平安银行", user_id=1, **kwargs)
    return calls, fetch_sqls, out


# ─────────────── BZ-1:复活走新行(existing 限 ACTIVE + 钉序) ───────────────


def test_bz1_lookups_filter_active_and_pin_order(monkeypatch):
    _, fetch_sqls, _ = _upsert_calls(monkeypatch, None)
    assert len(fetch_sqls) == 2  # existing 查找 + 回读
    for sql in fetch_sqls:
        assert "status = 'ACTIVE'" in sql  # 非 ACTIVE 旧行不进 upsert 视野
        assert "ORDER BY id DESC" in sql  # LIMIT 1 钉序:同码历史多行时不选旧行


def test_bz1_archived_row_revives_as_new_candidate_insert(monkeypatch):
    # K-2:复活=再入池新 CANDIDATE 行、旧行保留——不原地复活(原地复活出 ACTIVE+ARCHIVED
    # 状态机死行:advance 永 no-op、不进 VERIFY 组、不参与 EVENT_HIT 扇出)
    calls, _, _ = _upsert_calls(monkeypatch, {"id": 7, "status": "ARCHIVED", "stage": "ARCHIVED"})
    assert len(calls) == 1
    insert_sql, params = calls[0]
    assert "INSERT INTO watchlist" in insert_sql and "UPDATE" not in insert_sql
    assert "stage" not in insert_sql  # 与 batch 同口径:不显式写 stage → server_default 'CANDIDATE'
    assert params["ts_code"] == "000001.SZ"


def test_bz1_active_row_updates_in_place(monkeypatch):
    calls, _, _ = _upsert_calls(monkeypatch, {"id": 7, "status": "ACTIVE", "stage": "VERIFYING"})
    assert len(calls) == 1 and "UPDATE watchlist" in calls[0][0]


# ─────────────── BZ-2:source 终身不改写 ───────────────


def test_bz2_update_never_touches_source(monkeypatch):
    calls, _, _ = _upsert_calls(
        monkeypatch, {"id": 7, "status": "ACTIVE", "stage": "CANDIDATE"}, source="SCREENER"
    )
    update_sql, params = calls[0]
    # POSITION_SYNC/TARGETED 行的越池/定向语义不因用户 upsert 被抹掉(CONTRACT-FINAL K-1)
    assert "source" not in update_sql and "source" not in params


def test_bz2_insert_carries_payload_source(monkeypatch):
    calls, _, _ = _upsert_calls(monkeypatch, None, source="SCREENER")
    insert_sql, params = calls[0]
    assert ":source" in insert_sql and params["source"] == "SCREENER"  # payload.source 仅 INSERT 生效


# ─────────────── BZ-3:advance CAS 补钉 status='ACTIVE' ───────────────


def test_bz3_advance_cas_pins_active_status(monkeypatch):
    import src.services.watchlist_stage_service as wss

    captured: dict[str, Any] = {}
    monkeypatch.setattr(wss, "fetch_one", lambda *_a, **_k: {"id": 7, "stage": "CANDIDATE"})

    def fake_execute(sql, params):
        captured["sql"] = sql
        return 0  # 读-判-写窗口内并发 remove(status 已离 ACTIVE)→ 命中 0 行

    monkeypatch.setattr(wss, "execute", fake_execute)
    before = dict(wss.STAGE_METRICS)
    out = wss.advance_watchlist_stage(1, "000001.SZ", "VERIFYING")
    assert "status = 'ACTIVE'" in captured["sql"]  # BZ-3:离池行不被写 stage
    assert "COALESCE(stage, 'CANDIDATE') = :expected" in captured["sql"]  # 第一批 stage CAS 保留
    assert out["noop"] is True and out["reason"] == "concurrent_stage_change"  # rowcount=0 放弃
    assert wss.STAGE_METRICS["cas_conflict"] == before["cas_conflict"] + 1


# ─────────────── BZ-7:DELETE 只软删 ACTIVE 行 ───────────────


def test_bz7_remove_only_soft_deletes_active_rows(monkeypatch):
    import src.services.ops.watchlist_service as ws

    cap: list = []
    monkeypatch.setattr(ws, "execute", lambda sql, params: cap.append((sql, params)) or 1)
    out = ws.remove_watchlist_item("000001.SZ", user_id=1)
    sql, _ = cap[0]
    assert "SET status = 'REMOVED'" in sql
    assert "status = 'ACTIVE'" in sql  # 历史 ARCHIVED 行不被一并刷成 REMOVED(归档≠删除)
    assert out == {"ts_code": "000001.SZ", "removed": True}


# ─────────────── BZ-8:source 用户入口白名单(系统专属值拒) ───────────────


@pytest.mark.parametrize("bad", ["POSITION_SYNC", "TARGETED", "position_sync", "HACK"])
def test_bz8_upsert_rejects_non_whitelist_source(monkeypatch, bad):
    import src.services.ops.watchlist_service as ws

    cap: list = []
    monkeypatch.setattr(ws, "execute", lambda *a, **k: cap.append(a))
    monkeypatch.setattr(ws, "fetch_one", lambda *a, **k: None)
    with pytest.raises(ValueError):  # 路由 ValueError → 400
        ws.upsert_watchlist_item(ts_code="000001.SZ", stock_name="x", user_id=1, source=bad)
    assert not cap  # 校验前置于两分支,零写库


def test_bz8_batch_skips_system_source_and_normalizes_whitelist(monkeypatch):
    import src.services.news.targeted_news_service as tns
    import src.services.ops.watchlist_service as ws

    inserts: list[dict] = []
    monkeypatch.setattr(ws, "_pool_active_ts_codes", lambda **k: set())
    monkeypatch.setattr(ws, "_held_ts_codes", lambda uid: set())
    monkeypatch.setattr(ws, "_stock_name", lambda code: None)
    monkeypatch.setattr(ws, "execute", lambda sql, params: inserts.append(params) or 1)
    monkeypatch.setattr(tns, "sync_targeted_news", lambda **kw: {})
    out = ws.batch_add_watchlist_items(
        user_id=1,
        items=[
            {"ts_code": "600519.SH", "source": "POSITION_SYNC"},  # 伪造越池语义 → 拒
            {"ts_code": "000001.SZ", "source": "TARGETED"},  # 伪造定向语义 → 拒
            {"ts_code": "300750.SZ", "source": "screener"},  # 白名单内 → normalize 放行
            {"ts_code": "000333.SZ"},  # 缺省 → MANUAL(契约默认)
        ],
    )
    assert {(s["ts_code"], s["reason"]) for s in out["skipped"]} == {
        ("600519.SH", "invalid_source"),
        ("000001.SZ", "invalid_source"),
    }
    assert out["created"] == 2
    assert [p["source"] for p in inserts] == ["SCREENER", "MANUAL"]


# ─────────────── BZ-4(P-1 坐实并车):迁移094 uq 重建 + batch DB 兜底幂等 ───────────────


def test_bz4_migration_094_rebuilds_uq_nulls_not_distinct():
    text = _MIGRATION_094.read_text(encoding="utf-8")
    upgrade_body = text.split("def upgrade")[1].split("def downgrade")[0]
    downgrade_body = text.split("def downgrade")[1]
    assert "DROP INDEX IF EXISTS uq_watchlist_owner_code" in upgrade_body
    assert "NULLS NOT DISTINCT" in upgrade_body  # P-1:NULL account_id 不再绕过唯一约束
    assert "WHERE status = 'ACTIVE'" in upgrade_body  # 偏唯一谓词原样保留(B-1 归档释放 uq)
    assert "(user_id, account_id, ts_code)" in upgrade_body  # 键形不变
    assert "NULLS NOT DISTINCT" not in downgrade_body  # downgrade 还原旧形
    assert "WHERE status = 'ACTIVE'" in downgrade_body
    assert 'down_revision = "20260710_093"' in text  # 链上 093


def test_bz4_batch_insert_conflict_counts_skip_not_created(monkeypatch):
    import src.services.news.targeted_news_service as tns
    import src.services.ops.watchlist_service as ws

    sqls: list[str] = []
    monkeypatch.setattr(ws, "_pool_active_ts_codes", lambda **k: set())
    monkeypatch.setattr(ws, "_held_ts_codes", lambda uid: set())
    monkeypatch.setattr(ws, "_stock_name", lambda code: None)
    monkeypatch.setattr(ws, "execute", lambda sql, params: sqls.append(sql) or 0)  # 冲突:rowcount=0
    hook: list = []
    monkeypatch.setattr(tns, "sync_targeted_news", lambda **kw: hook.append(kw))
    out = ws.batch_add_watchlist_items(user_id=1, items=[{"ts_code": "600519.SH", "source": "MANUAL"}])
    assert "ON CONFLICT DO NOTHING" in sqls[0]  # 并发双插的 DB 兜底(迁移094 后真生效)
    assert out["created"] == 0 and out["created_codes"] == []
    assert out["skipped"] == [{"ts_code": "600519.SH", "reason": "already_in_pool"}]
    assert not hook  # 未真入池不触发定向拉
