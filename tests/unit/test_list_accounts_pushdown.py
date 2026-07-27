"""PERF-AUDIT ③ · list_accounts 3 聚合子查询下推 user_id。

护栏:断 下推 present(CTE + 3×WHERE account_id IN user_accounts)+ 账户现金按原始类型聚合供共享
classifier 统一符号 + 外层过滤不变。
"""
from __future__ import annotations

import pytest

import src.services.account.account_workspace_service as aws

pytestmark = pytest.mark.unit


def test_list_accounts_pushes_user_id_into_subqueries(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(aws, "fetch_all", lambda sql, params: captured.update(sql=str(sql), params=params) or [])

    aws.list_accounts(42)
    sql = captured["sql"]

    # 下推:CTE + 3 子查询各 WHERE account_id IN user_accounts
    assert "WITH user_accounts AS" in sql
    assert sql.count("WHERE account_id IN (SELECT id FROM user_accounts)") == 3
    # 持仓/成交聚合保持原口径；现金按 flow_type 聚合后交共享 classifier 判方向。
    assert "COUNT(*) FILTER (WHERE status = 'ACTIVE' AND quantity > 0) AS position_count" in sql
    assert "SUM(market_value) FILTER (WHERE status = 'ACTIVE') AS market_value" in sql
    assert "SUM(amount) FILTER (WHERE status = 'ACTIVE') AS amount" in sql
    assert "jsonb_object_agg(flow_type, amount)" in sql
    assert "FILTER (WHERE status = 'ACTIVE') AS trade_cash_delta" in sql
    # 外层过滤口径不变
    assert "WHERE a.user_id = :user_id AND a.status <> 'DELETED'" in sql
    assert captured["params"] == {"user_id": 42}
