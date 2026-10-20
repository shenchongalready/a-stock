"""读码维修复车B:静默失败摄取链(SF-1~SF-5·2026-07-10)。
同型:失败被吞/假绿——修法=失败上抛或计数上报,「失败」与「本就没数据」必须可分。"""
from __future__ import annotations

import inspect
import logging
from typing import Any

import pytest

pytestmark = pytest.mark.unit


def _news_item(**kw):
    from src.services.news.models import NewsItem

    defaults = dict(title="标题T", summary=None, content="正文", source="cls", url="https://x/1", published_at=None)
    defaults.update(kw)
    return NewsItem(**defaults)


# ─────────────── SF-1:新闻入库失败不再假绿 ───────────────


def test_sf1_upsert_failure_returns_error_not_inserted(monkeypatch):
    import src.services.news.store as store

    monkeypatch.setattr(store, "_postgres_news_ready", lambda: True)
    monkeypatch.setattr(store, "_postgres_news_by_url_hash", lambda _h: None)
    monkeypatch.setattr(store, "_is_recent_exact_title_duplicate", lambda _t: False)
    monkeypatch.setattr(store, "_is_similar_to_existing_postgres", lambda _t: False)
    monkeypatch.setattr(store, "enrich_news_entities", lambda item: item)
    monkeypatch.setattr(store, "_apply_source_defaults", lambda item: item)
    monkeypatch.setattr(store, "_upsert_postgres_news_item", lambda *a, **k: None)  # 写库炸(吞异常返 None)
    out = store.save_news_item(_news_item(), process_downstream=True)
    # 不再 {"inserted": True, "news": None} 假绿;error 标记供 sync 计 failed
    assert out == {"inserted": False, "updated": False, "news": None, "error": "pg_upsert_failed"}


def test_sf1_sync_counts_failed_separately(monkeypatch):
    import src.services.news.sync as sync

    class FakeProvider:
        def fetch(self, limit=20, **kw):
            return [_news_item(url="https://x/1"), _news_item(url="https://x/2")]

    monkeypatch.setattr(sync, "_build_provider", lambda name: FakeProvider())
    outs = iter(
        [
            {"inserted": False, "updated": False, "news": None, "error": "pg_upsert_failed"},
            {"inserted": True, "news": {"id": 1}},
        ]
    )
    monkeypatch.setattr(sync, "prepare_news_batch_dedup", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(sync, "save_news_item", lambda item, **kw: next(outs))
    out = sync.sync_news(sources=["cls"], track_batch=False)
    assert out["failed"] == 1 and out["inserted"] == 1  # failed 单列,不混 skipped
    assert out["skipped"] == 0
    src_result = out["results"][0]
    assert src_result["failed"] == 1 and src_result["ok"] is False  # 有入库失败的源不再报 ok


# ─────────────── SF-2:event_returns 持久化失败上抛(mark_unit_failed 接手) ───────────────

_SF2_ROW = {"event_id": 9, "ts_code": "000001.SZ", "event_time": "2026-07-01T10:00:00"}
_SF2_VALIDATION = {"horizons": {"T+1": {"available": True, "return_pct": 1.0}}, "verdict": "validated"}


def test_sf2_persist_event_returns_raises_on_db_failure(monkeypatch):
    import src.services.market.market_validator_service as mvs

    def boom(payload, ingest_batch_id=None):
        raise RuntimeError("db down")

    monkeypatch.setattr(mvs._TIMESCALE_ANALYTICS, "upsert_event_returns", boom)
    with pytest.raises(RuntimeError):  # 上抛给 run-one 既有 except → mark_unit_failed(不再假绿 mark_ok)
        mvs._persist_event_returns(dict(_SF2_ROW), dict(_SF2_VALIDATION))


def test_sf2_no_payload_still_returns_zero(monkeypatch):
    import src.services.market.market_validator_service as mvs

    called: list[int] = []
    monkeypatch.setattr(mvs._TIMESCALE_ANALYTICS, "upsert_event_returns", lambda *a, **k: called.append(1) or 1)
    assert mvs._persist_event_returns({"event_id": None}, {}) == 0  # 真无 payload 仍 0(非异常态·可分)
    assert not called


# ─────────────── SF-3:回测读失败上抛(不落假「样本不足」) ───────────────


def test_sf3_load_series_propagates_read_failure(monkeypatch):
    import src.services.stock.backtest_service as bs

    def boom(ts_code, limit=1500, mode="qfq"):
        raise RuntimeError("quotes read failed")

    monkeypatch.setattr(bs, "load_adjusted_quotes", boom)
    with pytest.raises(RuntimeError):  # 不再吞成 []→假「样本不足」结果落库;API 层走全局 {"detail"}
        bs._load_series("000001.SZ", None, None)


def test_sf3_genuine_empty_still_returns_empty(monkeypatch):
    import src.services.stock.backtest_service as bs

    monkeypatch.setattr(
        bs,
        "load_adjusted_quotes",
        lambda ts_code, limit=1500, mode="qfq": {"rows": [], "mode": "raw", "adjusted": False},
    )
    assert bs._load_series("000001.SZ", None, None) == []  # 真空数据仍走「样本不足」分支(既有语义)


def test_sf3_source_no_swallow():
    import src.services.stock.backtest_service as bs

    code = "\n".join(line.split("#")[0] for line in inspect.getsource(bs._load_series).splitlines())
    assert "except" not in code  # 剥注释源断言:吞异常分支不回潮


# ─────────────── SF-4:资金流持久化失败必有日志信号 ───────────────


def test_sf4_fund_flow_persist_failure_logged(monkeypatch, caplog):
    import src.services.market.fund_flow_unified_service as ff

    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(ff._TIMESCALE_STORE, "upsert_stock_fund_flows", boom)
    monkeypatch.setattr(ff._TIMESCALE_STORE, "upsert_stock_fund_flow_minutes", boom)
    points_d = [{"frequency": "daily", "trade_date": "2026-07-01", "net_mf_amount": 1.0}]
    points_m = [{"frequency": "realtime_minute", "trade_time": "2026-07-01 09:31", "net_mf_amount": 1.0}]
    with caplog.at_level(logging.WARNING):
        assert ff._persist_daily_points(points_d, ts_code="000001.SZ", provider="eastmoney") == 0
        assert ff._persist_minute_points(points_m, ts_code="000001.SZ", klt=1, provider="eastmoney") == 0
    msgs = [r.message for r in caplog.records]
    assert any("failed to persist daily fund flow" in m for m in msgs)
    assert any("failed to persist minute fund flow" in m for m in msgs)  # 缓存表停更不再零信号


# ─────────────── SF-5:tushare 源熄火不再伪装「没新闻」 ───────────────


def test_sf5_call_api_failure_raises(monkeypatch):
    import src.services.news.providers as providers
    import src.services.ops.config_service as config_service

    class FakeClient:
        def _call_api(self, *a: Any, **k: Any):
            raise RuntimeError("tushare down")

    monkeypatch.setattr(config_service, "make_system_tushare_client", lambda: FakeClient())
    with pytest.raises(RuntimeError):  # 上抛归入 sync_errors + source health FAIL
        providers.TushareNewsProvider().fetch(limit=5)


def test_sf5_missing_token_honest_empty_with_one_time_log(monkeypatch, caplog):
    import src.services.news.providers as providers
    import src.services.ops.config_service as config_service
    from src.infrastructure.tushare_client import TushareClientError

    def no_token():
        raise TushareClientError("token not configured")

    monkeypatch.setattr(config_service, "make_system_tushare_client", no_token)
    monkeypatch.setattr(providers.TushareNewsProvider, "_unavailable_logged", False)
    with caplog.at_level(logging.WARNING, logger="src.services.news.providers"):
        assert providers.TushareNewsProvider().fetch(limit=5) == []  # 未配 token=诚实空(非 sync 错误)
        assert providers.TushareNewsProvider().fetch(limit=5) == []
    hits = [r for r in caplog.records if "tushare news provider unavailable" in r.message]
    assert len(hits) == 1  # 一次性 log:每轮 sync 不重复刷
