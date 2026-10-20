"""BE-HANDOFF-024 三件打包(2026-07-17·前端真核抓):①存量价判定洞(惊吓级:坏 price 的
quote 被当 realtime → 用户面现价 0.00/浮亏 -100%)——price 有效(正数)才 realtime·坏价
走 stored 回退 latest_price;②回测默认日期 clamp(回炉终态:end=min(日历已收盘日,
行情实际最新入库日)——日历日≠行情已入库日·单取日历日在行情未入库时仍 no tradable;
缺一取另一·全缺回退 today;首版单取日历日=回炉补 min);③alert facade delete 丢实体
(违 ApiEnvelope[AlertRule] 契约)——实况:仅 DELETE facade 真丢·POST/PATCH 静态已
return(三动词全钉=真核安全网)。无真库无网。"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

import src.services.account.account_workspace_service as aws

pytestmark = pytest.mark.unit


def _wire_positions(monkeypatch, quotes: list[dict]):
    from contextlib import contextmanager

    rows = [
        {"ts_code": "600519.SH", "latest_price": Decimal("1500"), "quantity": Decimal("100"), "avg_cost": Decimal("1400")},
        {"ts_code": "000001.SZ", "latest_price": Decimal("10"), "quantity": Decimal("200"), "avg_cost": Decimal("8")},
    ]

    class FakeResult:
        def mappings(self):
            return self

        def all(self):
            return [dict(r) for r in rows]

    class FakeSession:
        def execute(self, *a, **k):
            return FakeResult()

    @contextmanager
    def fake_scope():
        yield FakeSession()

    monkeypatch.setattr(aws, "session_scope", fake_scope)
    monkeypatch.setattr(aws, "fetch_realtime_quotes", lambda codes: quotes)


# ─────────────── ① 存量价判定洞 ───────────────
def test_invalid_price_quote_falls_back_to_stored(monkeypatch):
    _wire_positions(monkeypatch, [
        {"ts_code": "600519.SH", "price": 0, "quote_time": "09:30"},      # 坏 price(0)
        {"ts_code": "000001.SZ", "price": 11.5, "quote_time": "09:30"},   # 好 price
    ])
    rows = aws.list_positions(1, None, realtime=True)
    bad = next(r for r in rows if r["ts_code"] == "600519.SH")
    good = next(r for r in rows if r["ts_code"] == "000001.SZ")
    # ★坏 price → stored 回退 latest_price(不再现价 0.00/浮亏 -100%)
    assert bad["price_source"] == "stored" and bad["latest_price"] == Decimal("1500")
    assert bad["floating_pnl"] == Decimal("100") * (Decimal("1500") - Decimal("1400"))
    assert bad["quote_time"] is None  # stored 行不冒充有实时时刻
    # 好 price → realtime 照常
    assert good["price_source"] == "realtime" and good["latest_price"] == Decimal("11.5")


def test_none_and_negative_price_also_stored(monkeypatch):
    _wire_positions(monkeypatch, [
        {"ts_code": "600519.SH", "price": None, "quote_time": "09:30"},
        {"ts_code": "000001.SZ", "price": -1, "quote_time": "09:30"},
    ])
    rows = aws.list_positions(1, None, realtime=True)
    assert all(r["price_source"] == "stored" for r in rows)  # None/负价同判无效


def test_all_quotes_failed_all_stored(monkeypatch):
    _wire_positions(monkeypatch, [])
    rows = aws.list_positions(1, None, realtime=True)
    assert all(r["price_source"] == "stored" for r in rows)  # 全故障=全 stored(原行为不回退)


# ─────────────── ② 回测默认日期 clamp(回炉:min(日历日, 行情入库日)) ───────────────
def _wire_default_dates(monkeypatch, *, calendar, quote):
    monkeypatch.setattr(
        "src.services.data_sync.data_freshness.latest_closed_trade_date",
        lambda now=None: calendar,
    )
    monkeypatch.setattr(
        "src.services.data_sync.data_freshness.latest_table_date",
        lambda table, col: quote if (table, col) == ("ts_daily_quotes", "trade_date") else pytest.fail(f"意外表: {table}.{col}"),
    )


def test_backtest_default_end_min_of_calendar_and_quote_day(monkeypatch):
    import src.services.stock.quant_backtest_service as qb

    # ★回炉核心门:日历说 07-17 是交易日,但行情只入库到 07-16 → end 取 min=行情日
    _wire_default_dates(monkeypatch, calendar=date(2026, 7, 17), quote=date(2026, 7, 16))
    req = qb._backtest_payload({"ts_codes": ["600519.SH"]})
    assert req["end_date"] == date(2026, 7, 16)  # 日历日 ≠ 行情已入库日=取行情日(不再 no tradable)
    assert req["start_date"] == date(2025, 7, 16)  # start 同源 end-365


def test_backtest_default_end_two_sources_agree(monkeypatch):
    import src.services.stock.quant_backtest_service as qb

    _wire_default_dates(monkeypatch, calendar=date(2026, 7, 16), quote=date(2026, 7, 16))
    req = qb._backtest_payload({"ts_codes": ["600519.SH"]})
    assert req["end_date"] == date(2026, 7, 16)  # 两源一致=原 BE-024② 行为不回退


def test_backtest_quote_day_missing_falls_back_calendar(monkeypatch):
    import src.services.stock.quant_backtest_service as qb

    _wire_default_dates(monkeypatch, calendar=date(2026, 7, 16), quote=None)
    req = qb._backtest_payload({"ts_codes": ["600519.SH"]})
    assert req["end_date"] == date(2026, 7, 16)  # 行情表缺/空=取日历日(诚实降级·缺一取另一)


def test_backtest_explicit_dates_untouched(monkeypatch):
    import src.services.stock.quant_backtest_service as qb

    monkeypatch.setattr(
        "src.services.data_sync.data_freshness.latest_closed_trade_date",
        lambda now=None: pytest.fail("显式传日期不许 clamp"),
    )
    monkeypatch.setattr(
        "src.services.data_sync.data_freshness.latest_table_date",
        lambda table, col: pytest.fail("显式传日期不许查行情日"),
    )
    req = qb._backtest_payload({"ts_codes": ["600519.SH"], "start_date": "2025-01-01", "end_date": "2025-12-31"})
    assert req["end_date"] == date(2025, 12, 31) and req["start_date"] == date(2025, 1, 1)


def test_backtest_both_sources_missing_falls_back_today(monkeypatch):
    import src.services.stock.quant_backtest_service as qb

    _wire_default_dates(monkeypatch, calendar=None, quote=None)
    req = qb._backtest_payload({"ts_codes": ["600519.SH"]})
    assert req["end_date"] == date.today()  # 双源全缺=回退原行为(诚实降级)


# ─────────────── ③ alert 三动词返实体 ───────────────
def test_alert_facade_three_verbs_return_entity(monkeypatch):
    import src.services.alert_rule_service as facade

    entity = {"id": 9, "ts_code": "600519.SH", "status": "ACTIVE"}
    monkeypatch.setattr(facade, "_sync_facade_overrides", lambda: None)
    monkeypatch.setattr(facade._crud, "create_alert_rule", lambda uid, p: dict(entity))
    monkeypatch.setattr(facade._crud, "update_alert_rule", lambda uid, rid, p: dict(entity))
    monkeypatch.setattr(facade._crud, "delete_alert_rule", lambda uid, rid: dict(entity))
    assert facade.create_alert_rule(1, {}) == entity   # POST(静态已 return·钉死防回归)
    assert facade.update_alert_rule(1, 9, {}) == entity  # PATCH(同)
    assert facade.delete_alert_rule(1, 9) == entity    # ★DELETE(原 -> None 丢弃=data:null 违契约)
