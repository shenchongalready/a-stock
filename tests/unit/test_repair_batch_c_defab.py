"""读码维修复车C:DE-FAB 计算层(DF-1~DF-5·2026-07-10)。
同型:缺值被 or 0.0/or 0.5/fillna(0) 变成假数据进指标、回测、标签、落库——修法=剔行/置 None/有出处常量。"""
from __future__ import annotations

import inspect

import pytest

pytestmark = pytest.mark.unit


def _strip_comments(source: str) -> str:
    return "\n".join(line.split("#")[0] for line in source.splitlines())


# ─────────────── DF-1:NULL 收盘不再变 0 元价 ───────────────


def test_df1_close_series_drops_null_rows(monkeypatch):
    import src.services.stock.technical_service as ts

    monkeypatch.setattr(
        ts,
        "load_adjusted_quotes",
        lambda code, limit=250, mode="qfq": {
            "rows": [
                {"trade_date": "2026-07-01", "close_adj": 10.0, "adj_factor": 1.0},
                {"trade_date": "2026-07-02", "close_adj": None, "adj_factor": 1.0},
                {"trade_date": "2026-07-03", "close_adj": 11.0, "adj_factor": 1.0},
            ],
            "mode": "qfq",
            "adjusted": True,
        },
    )
    dates, closes, _ = ts._load_close_series("000001.SZ")
    assert dates == ["2026-07-01", "2026-07-03"] and closes == [10.0, 11.0]  # 剔行·平行数组对齐


def test_df1_read_sql_filters_null_close():
    import src.repositories.timescale_historical_market_mixin as mixin

    src = inspect.getsource(mixin.TimescaleHistoricalMarketMixin.list_daily_quotes)
    assert "close IS NOT NULL" in src  # 读口过滤(不动表数据)


def test_df1_no_or_zero_close_pattern():
    import src.services.stock.backtest_service as bs
    import src.services.stock.technical_service as ts

    for module in (bs, ts):
        code = _strip_comments(inspect.getsource(module))
        assert "or 0.0 for r in rows" not in code, f"{module.__name__} NULL 收盘 or 0.0 回潮"
    # backtest 两策略剔行防御在位
    code = _strip_comments(inspect.getsource(bs))
    assert code.count('if _to_float(r.get("close")) is not None') == 2


# ─────────────── DF-2:基准 vol/sharpe 不再恒 0 冒充 ───────────────


def test_df2_benchmark_summary_derives_returns_from_equity():
    from src.services.research_portfolio.backtest import _equity_summary

    curve = [  # 基准曲线形状:只有 date/equity 两键(无 daily_return)
        {"date": "2026-07-01", "equity": 1.0},
        {"date": "2026-07-02", "equity": 1.1},
        {"date": "2026-07-03", "equity": 1.045},
    ]
    out = _equity_summary(curve)
    assert out["volatility"] > 0 and out["sharpe"] != 0.0  # 不再恒 0
    assert abs(out["total_return"] - 0.045) < 1e-9


def test_df2_portfolio_curve_with_daily_return_unchanged():
    from src.services.research_portfolio.backtest import _equity_summary

    curve = [
        {"date": "2026-07-01", "equity": 1.0, "daily_return": 0.0},
        {"date": "2026-07-02", "equity": 1.1, "daily_return": 0.1},
        {"date": "2026-07-03", "equity": 1.045, "daily_return": -0.05},
    ]
    out = _equity_summary(curve)
    assert out["volatility"] > 0  # 组合曲线自带 daily_return 走原路径


# ─────────────── DF-3:方向/情绪/影响标签不造假 ───────────────


def test_df3_sentiment_impact_none_on_missing():
    from src.services.event.signal_event_service import _impact_from_abs, _impact_from_pct, _sentiment_from_number

    assert _sentiment_from_number(None) is None  # 缺值≠NEUTRAL
    assert _impact_from_abs(None, high_threshold=1, medium_threshold=0.5) is None  # 缺值≠LOW
    assert _impact_from_pct(None, high_threshold=1, medium_threshold=0.5) is None
    assert _sentiment_from_number(-1.0) == "NEGATIVE" and _sentiment_from_number(0.0) == "NEUTRAL"  # 真 0=中性保留


def test_df3_dragon_tiger_missing_date_skipped_missing_amount_labeled(monkeypatch):
    import src.services.event.signal_event_service as ses

    rows = [
        {"ts_code": "000001.SZ", "name": "平安银行", "net_buy_amt": 1_000_000, "trade_date": None},  # 缺日期→跳行
        {"ts_code": "600519.SH", "name": "贵州茅台", "net_buy_amt": None, "trade_date": "2026-07-09"},  # 缺净额→标注
        {"ts_code": "300750.SZ", "name": "宁德时代", "net_buy_amt": -2_000_000, "trade_date": "2026-07-09"},
    ]
    monkeypatch.setattr(ses, "fetch_dragon_tiger", lambda **kw: {"items": rows})
    items = ses._dragon_tiger_signal_items(limit=10)
    assert len(items) == 2  # 缺 trade_date 行不盖 now 冒充今日信号
    assert "净额缺失" in items[0].title and items[0].sentiment is None and items[0].impact_level is None
    assert "净卖出" in items[1].title and items[1].sentiment == "NEGATIVE"


def test_df3_query_rewrite_no_now_fallback_and_no_direction_fabrication():
    import src.services.news.query as q

    code = _strip_comments(inspect.getsource(q._normalize_market_signal_display))
    assert "datetime.now" not in code  # 两时间戳全缺→保原行,不盖 now
    assert "or 0) >= 0" not in code  # (x or 0) >= 0 方向造假模式清零
    # 行为:全缺时间戳→原样返回
    row = {"source": "dragon_tiger", "title": "2026-07-01 X dragon tiger net buy 1e6",
           "summary": "net_buy_amt=100", "published_at": None, "created_at": None}
    assert q._normalize_market_signal_display(dict(row)) == row


def test_df3_historical_dragon_tiger_same_treatment(monkeypatch):
    import src.services.ops.historical_research_service as hrs

    rows = [
        {"ts_code": "000001.SZ", "name": "平安银行", "net_buy_amt": None, "trade_date": "2026-06-01"},
        {"ts_code": "600519.SH", "name": "贵州茅台", "net_buy_amt": 5e6, "trade_date": None},  # 跳行
    ]
    monkeypatch.setattr(hrs, "fetch_dragon_tiger", lambda **kw: {"items": rows})
    items = hrs._historical_dragon_tiger_items(days=30, limit=10)
    assert len(items) == 1 and "净额缺失" in items[0].title


# ─────────────── DF-4:relation_strength 缺失走有出处常量 ───────────────


def test_df4_mapping_strength_constant_not_inline():
    import src.workflows.event_driven_news_workflow as wf
    from src.config import scoring_constants as scoring

    code = _strip_comments(inspect.getsource(wf))
    assert "or 0.5" not in code  # 内联无出处默认清零(且 or 吞真 0 的病灶一并除)
    assert "EVENT_TOPIC_MAPPING_DEFAULT_STRENGTH" in code
    assert scoring.EVENT_TOPIC_MAPPING_DEFAULT_STRENGTH == 0.5  # 默认值不变(仅提为有出处配置)


# ─────────────── DF-5:导入数值解析失败剔行+报出 ───────────────


def test_df5_numeric_parse_failure_drops_row_and_reports(monkeypatch):
    import src.services.account.shadow_account_service as sas

    db_rows = [
        {"row_number": 1, "status": "SUCCEEDED", "raw_payload": None, "parsed_payload":
            {"datetime": "2026-07-01 10:00", "symbol": "000001", "side": "BUY",
             "quantity": 100, "price": 10.0, "amount": 1000.0, "fee": 1.0}},
        {"row_number": 2, "status": "SUCCEEDED", "raw_payload": None, "parsed_payload":
            {"datetime": "2026-07-02 10:00", "symbol": "000001", "side": "SELL",
             "quantity": "abc", "price": 11.0, "amount": 1100.0, "fee": 1.0}},  # quantity 解析失败
        {"row_number": 3, "status": "SUCCEEDED", "raw_payload": None, "parsed_payload":
            {"datetime": "2026-07-03 10:00", "symbol": "000001", "side": "SELL",
             "quantity": 100, "price": 11.0, "amount": None, "fee": 1.0}},  # amount 缺
    ]
    monkeypatch.setattr(sas, "fetch_all", lambda sql, params=None: db_rows)
    frame, skipped = sas._load_import_dataframe(7)
    assert len(frame) == 1 and float(frame.iloc[0]["quantity"]) == 100.0
    assert {s["row_number"] for s in skipped} == {2, 3}  # 整行剔除+行号报出
    assert all(s["reason"] == "numeric_parse_failed" for s in skipped)
    # 0 值不再被造出来
    assert not (frame[["quantity", "price", "amount", "fee"]] == 0).any().any()


def test_df5_no_fillna_zero_pattern():
    import src.services.account.shadow_account_service as sas

    code = _strip_comments(inspect.getsource(sas._load_import_dataframe))
    assert "fillna(0.0)" not in code  # 数值列清零回潮哨兵(source_row_number 的 fillna(0) 是簿记·不在此列)
