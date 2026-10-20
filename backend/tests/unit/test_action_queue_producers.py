"""B-3 · 三生产者幂等/扇出/白名单/REVIEW 多触发 + K-3 五组映射/VERIFY 伪 item/flat 保持。无真库。"""
from __future__ import annotations

import pytest

import src.services.action_queue_producers as prod
import src.services.alert_rule.queue as queue
import src.api.alert_rule_routes as routes
from fastapi import HTTPException
from src.services.ops.auth_service import CurrentUser

pytestmark = pytest.mark.unit

_USER = CurrentUser(id=7, username="u", display_name=None, email=None, role="USER", status="ACTIVE")


# ─────────────── 幂等键(三生产者共用 enqueue) ───────────────
def test_enqueue_idempotent_key_is_user_scoped(monkeypatch):
    cap: list = []
    monkeypatch.setattr(prod, "fetch_one_returning", lambda sql, params: cap.append((sql, params)) or {"id": 1})
    prod.enqueue_action(user_id=7, source_type="EVENT_HIT", source_id=99, ts_code="600519.SH", action="待重估")
    sql, params = cap[0]
    assert "ON CONFLICT (user_id, source_type, source_id) DO NOTHING" in sql  # 迁移 083 键·EVENT_HIT 扇出前提
    assert params["user_id"] == 7 and params["source_id"] == 99


def test_alert_producer_conflict_target_updated():
    # B-3-FIX 命门·修复车D ST-3 收口后口径:alert 域两写点已并入 enqueue_action——
    # alert 模块零内联 INSERT(写点回潮即红);唯一 SQL 真相在 producers 且 target 必 user-scoped
    import inspect

    src = inspect.getsource(queue)
    assert "INSERT INTO action_queue" not in src  # ST-3:alert 域不再自带写点
    assert src.count("_enqueue_alert_action(") >= 3  # def + 非事务/事务两调用点
    assert "ON CONFLICT (user_id, source_type, source_id) DO NOTHING" in prod._ENQUEUE_ACTION_SQL
    assert "ON CONFLICT (source_type, source_id)" not in prod._ENQUEUE_ACTION_SQL  # bare target 不回潮


# ─────────────── REPORT_DONE 白名单(③) ───────────────
def test_report_done_whitelist(monkeypatch):
    cap: list = []
    monkeypatch.setattr(prod, "enqueue_action", lambda **kw: cap.append(kw) or {"id": 1})
    # 例行报告(盘前简报)→ 不产
    out = prod.produce_report_done({"id": 5, "report_type": "premarket", "user_id": 7, "subject_ts_code": "600519.SH"})
    assert out["skipped"] is True and out["reason"] == "report_kind_not_allowed" and not cap
    # 个股研判 → 产 REVIEW_REPORT
    out2 = prod.produce_report_done({"id": 6, "report_type": "stock_analysis", "user_id": 7, "subject_ts_code": "600519.SH"})
    assert out2["created"] is True
    assert cap[0]["source_type"] == "REPORT_DONE" and cap[0]["action"] == "REVIEW_REPORT" and cap[0]["payload"] == {"report_id": 6}
    # user/subject 缺 → 诚实 skip
    out3 = prod.produce_report_done({"id": 7, "report_type": "stock_analysis", "user_id": None, "subject_ts_code": None})
    assert out3["skipped"] is True


# ─────────────── EVENT_HIT 扇出(⑤ holding∪watching 去重 + ⑥ priority) ───────────────
def test_event_hit_fanout_union_dedup(monkeypatch):
    cap_sql: list = []
    cap_enq: list = []
    monkeypatch.setattr(prod, "fetch_all", lambda sql, params: cap_sql.append(sql) or [{"user_id": 7}, {"user_id": 8}])
    monkeypatch.setattr(prod, "enqueue_action", lambda **kw: cap_enq.append(kw) or ({"id": 1} if kw["user_id"] == 7 else None))
    out = prod.produce_event_hits(event_impact_id=42, event_id="EV1", ts_code="600519.SH", impact_level="direct")
    sql = cap_sql[0]
    assert "account_positions" in sql and "watchlist" in sql and "UNION" in sql  # holding ∪ watching 去重
    assert "stage != 'ARCHIVED'" in sql  # ⑤ 唯归档不扰(DECIDED/HOLDING 都收)
    assert out["fanout_users"] == 2 and out["created"] == 1  # user 8 已存在(DO NOTHING)不重复计
    assert all(kw["source_type"] == "EVENT_HIT" and kw["source_id"] == 42 for kw in cap_enq)
    assert cap_enq[0]["priority"] == 50  # direct→50


@pytest.mark.parametrize("level, expected", [("direct", 50), ("high", 50), ("高", 50), ("secondary", 100), ("中", 100), ("weak", 150), ("low", 150), ("低", 150), (None, 100), ("unknown", 100)])
def test_event_priority_mapping(level, expected):
    assert prod.event_priority(level) == expected  # ⑥ 静态映射·缺省中档 100


# ─────────────── REVIEW 多触发不吞(①) ───────────────
def test_review_multi_trigger_separate_rows(monkeypatch):
    cap: list = []
    monkeypatch.setattr(prod, "enqueue_action", lambda **kw: cap.append(kw) or {"id": len(cap)})
    prod.produce_review_due(user_id=7, trade_plan_id=11, ts_code="600519.SH", trigger_kind="expired", reason="过期")
    prod.produce_review_due(user_id=7, trade_plan_id=11, ts_code="600519.SH", trigger_kind="t5", reason="T+5")
    assert [kw["source_type"] for kw in cap] == ["REVIEW_EXPIRED", "REVIEW_T5"]  # 同 plan 两触发 → 不同 source_type 各一行
    assert all(kw["source_id"] == 11 for kw in cap)  # source_id=plan_id 保 BIGINT 不变


def test_review_same_trigger_rerun_do_nothing(monkeypatch):
    monkeypatch.setattr(prod, "enqueue_action", lambda **kw: None)  # 冲突 → DO NOTHING
    out = prod.produce_review_due(user_id=7, trade_plan_id=11, ts_code="600519.SH", trigger_kind="expired", reason="r")
    assert out["created"] is False  # 同 trigger 重跑不重复


def test_review_unknown_trigger_rejected():
    with pytest.raises(ValueError, match="trigger_kind"):
        prod.produce_review_due(user_id=7, trade_plan_id=1, ts_code="X", trigger_kind="t99", reason="r")


def test_scan_expired_plans_cas_and_compensates_missing_review(monkeypatch):
    cap_sql: list = []

    def fake_fetch_all(sql, params):
        cap_sql.append(sql)
        if "RETURNING plan.id" in sql:
            return [{"id": 11}]
        return [{"id": 11, "user_id": 7, "ts_code": "600519.SH", "stock_name": "贵州茅台", "valid_until": "2026-06-30"}]

    monkeypatch.setattr(prod, "fetch_all", fake_fetch_all)
    calls: list = []
    monkeypatch.setattr(prod, "produce_review_due", lambda **kw: calls.append(kw) or {"created": True, "source_type": "REVIEW_EXPIRED"})
    out = prod.scan_expired_trade_plans()
    transition_sql, compensation_sql = cap_sql
    assert "status IN ('ACTIVE', 'QUEUED')" in transition_sql
    assert "FOR UPDATE SKIP LOCKED" in transition_sql and "SET status = 'EXPIRED'" in transition_sql
    assert "status IN ('EXPIRED', 'FILLED')" in compensation_sql
    assert "source_type = 'REVIEW_EXPIRED'" in compensation_sql and "NOT EXISTS" in compensation_sql
    assert "evaluated_at" not in transition_sql + compensation_sql
    assert out == {"scanned": 1, "created": 1} and calls[0]["trigger_kind"] == "expired"


# ─────────────── K-3 五组映射 + VERIFY 伪 item(④) + flat 保持 ───────────────
def _fake_queue_rows():
    return [
        {"id": 1, "ts_code": "600519.SH", "stock_name": "贵州茅台", "source_type": "REPORT_DONE", "source_id": 6, "action": "REVIEW_REPORT", "priority": 100, "status": "PENDING", "payload": {"report_id": 6}, "due_at": None, "created_at": "2026-07-05"},
        {"id": 2, "ts_code": "000001.SZ", "stock_name": None, "source_type": "EVENT_HIT", "source_id": 42, "action": "待重估", "priority": 50, "status": "PENDING", "payload": {}, "due_at": None, "created_at": "2026-07-05"},
        {"id": 3, "ts_code": "600519.SH", "stock_name": None, "source_type": "REVIEW_T5", "source_id": 11, "action": "待复盘", "priority": 100, "status": "ACKED", "payload": {}, "due_at": None, "created_at": "2026-07-05"},
        {"id": 4, "ts_code": "300750.SZ", "stock_name": None, "source_type": "ALERT", "source_id": 9, "action": "BUY", "priority": 10, "status": "PENDING", "payload": {}, "due_at": None, "created_at": "2026-07-05"},
    ]


def test_grouped_five_groups_and_verify_pseudo_item(monkeypatch):
    def fake_fetch_all(sql, params):
        if "action_queue" in sql:
            return _fake_queue_rows()
        return [{"id": 21, "ts_code": "920367.BJ", "stock_name": "某北交", "updated_at": "2026-07-05"}] * 4  # CANDIDATE×4

    monkeypatch.setattr(queue, "fetch_all", fake_fetch_all)
    out = queue.list_action_queue_grouped(7)
    by_key = {g["key"]: g for g in out["groups"]}
    assert list(by_key) == ["VERIFY", "REPORT", "EVENT", "REVIEW", "ALERT"]  # 五组固定序
    assert by_key["REPORT"]["count"] == 1 and by_key["EVENT"]["count"] == 1 and by_key["ALERT"]["count"] == 1
    assert by_key["REVIEW"]["count"] == 1  # REVIEW_T5 落 REVIEW 组(LIKE 'REVIEW\_%')
    v = by_key["VERIFY"]
    assert v["count"] == 4 and len(v["top"]) == 3  # 计数全量、top 截 3
    pseudo = v["top"][0]
    assert pseudo["id"] is None and pseudo["actionable"] is False and pseudo["action"] == "GO_VERIFY"  # ④ 伪 item 防 404
    assert pseudo["payload"] == {"ts_code": "920367.BJ"}
    real = by_key["REPORT"]["top"][0]
    assert real["actionable"] is True and real["stock_name"] == "贵州茅台" and real["payload"] == {"report_id": 6}  # 新字段


def test_group_key_mapping():
    assert queue._group_key_for("REPORT_DONE") == "REPORT" and queue._group_key_for("EVENT_HIT") == "EVENT"
    assert queue._group_key_for("REVIEW_EXPIRED") == "REVIEW" and queue._group_key_for("REVIEW_STOP") == "REVIEW"
    assert queue._group_key_for("ALERT") == "ALERT" and queue._group_key_for("OTHER") is None


def test_route_no_group_by_keeps_flat(monkeypatch):
    monkeypatch.setattr(routes.service, "list_action_queue", lambda uid, **kw: {"items": [], "total": 0})
    monkeypatch.setattr(routes.service, "list_action_queue_grouped", lambda uid: (_ for _ in ()).throw(AssertionError("无 group_by 不该走分组")))
    resp = routes.list_action_queue_api(status=None, limit=50, offset=0, group_by=None, user=_USER)
    assert "items" in resp["data"]  # flat 契约不破


def test_route_group_by_lifecycle_and_invalid(monkeypatch):
    monkeypatch.setattr(routes.service, "list_action_queue_grouped", lambda uid: {"groups": []})
    resp = routes.list_action_queue_api(status=None, limit=50, offset=0, group_by="lifecycle", user=_USER)
    assert resp["data"] == {"groups": []}
    with pytest.raises(HTTPException) as exc:
        routes.list_action_queue_api(status=None, limit=50, offset=0, group_by="bogus", user=_USER)
    assert exc.value.status_code == 400
