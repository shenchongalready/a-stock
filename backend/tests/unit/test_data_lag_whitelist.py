"""task#17 backlog② fix · data_lag 追踪的每张表必须在 sql_identifiers 白名单内(系统性漂移守卫)。

根因(integration gate 抓到):DATASET_TABLE(data_lag 数据集源)与 ALLOWED_TABLE_COLUMNS(动态表名白名单)
漂移 —— ts_daily_limits(stk_limit)在前者、不在后者 → _data_lag_summary 的 _latest_table_date 触
require_table 抛 'unsupported SQL table' → _section 吞 → data_lag 段静默降级。

此单测守这对的同步:DATASET_TABLE 每张表(data_lag 用 trade_date 遍历)都得过白名单 require_table/require_column。
再加表却漏白名单 → 此处单测立即红(不必等真库 integration gate)。
"""
from __future__ import annotations

import pytest

from src.infrastructure.sql_identifiers import ALLOWED_TABLE_COLUMNS, require_column, require_table
from src.services.market.market_backfill_parts.common import DATASET_TABLE

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("dataset, table", sorted(DATASET_TABLE.items()))
def test_data_lag_dataset_tables_are_whitelisted(dataset, table):
    # _data_lag_summary 遍历 DATASET_TABLE、对每表 _latest_table_date(table, "trade_date") → require_table/column
    assert table in ALLOWED_TABLE_COLUMNS, f"{dataset}→{table} 不在 sql_identifiers 白名单 → data_lag 段会降级"
    assert require_table(table) == table  # 不抛
    assert require_column(table, "trade_date") == "trade_date"  # data_lag 用 trade_date 遍历


def test_ts_daily_limits_specifically_whitelisted():
    # backlog② 根因表:回归守卫
    assert "ts_daily_limits" in ALLOWED_TABLE_COLUMNS
    assert require_table("ts_daily_limits") == "ts_daily_limits"
