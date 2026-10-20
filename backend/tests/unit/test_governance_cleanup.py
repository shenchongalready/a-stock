"""治理清理六项(最后清理车 2026-07-09·机会性)——逐项回归。"""
from __future__ import annotations

import inspect

import pytest

pytestmark = pytest.mark.unit


def test_g1_composite_pit4_rename_b_path_only():
    # ① B 路径(factor_history_asof·4 维)改名 composite_score_pit4;A 路径(factor_service·5 维)不动
    import src.services.factor.factor_history_service as fh
    import src.services.factor.factor_history_summary_service as fhs

    fh_src = inspect.getsource(fh)
    assert "'composite_score_pit4'" in fh_src and "'composite_score'," not in fh_src
    assert "composite_score_pit4" in fhs.FACTOR_HISTORY_SUMMARY_FACTORS
    assert "composite_score" not in [f for f in fhs.FACTOR_HISTORY_SUMMARY_FACTORS if f != "composite_score_pit4"]
    import src.services.account.account_rebalance_service as reb

    assert "factor_service" in inspect.getsource(reb._composite_alpha)  # A 路径消费未动


def test_g2_legacy_id_remap_single_source():
    # ② copy-paste 消除:theme 版委托 store 版(单一真相)·行为逐字等价
    import src.services.news.news_theme_service as nts
    from src.services.news.store import _compatible_postgres_news_row

    assert "_compatible_postgres_news_row" in inspect.getsource(nts._compatible_news_article_row)
    row = {"id": 11, "legacy_news_id": 7, "title": "t"}
    assert nts._compatible_news_article_row(row) == _compatible_postgres_news_row(row)
    out = nts._compatible_news_article_row(row)
    assert out["postgres_news_id"] == 11 and out["id"] == 7
    assert nts._compatible_news_article_row({"id": 3})["id"] == 3  # 无 legacy → 保 id


def test_g3_facade_reexports_context_batch():
    # ③ 文档宣传的 factor_service.load_stock_contexts_batch 原会 AttributeError → re-export 补上
    import src.services.factor.factor_service as fs
    from src.services.factor.factor_parts.context_batch import load_stock_contexts_batch

    assert fs.load_stock_contexts_batch is load_stock_contexts_batch


def test_g4_batch_upsert_dedupes_conflict_key(monkeypatch):
    # ④ 同批 conflict-key 重复 → last-wins 去重(原样送 jsonb_to_recordset 单语句 ON CONFLICT 会炸)
    from src.repositories.timescale_analytics_store import TimescaleAnalyticsStore

    captured: dict = {}

    class _S:
        def execute(self, sql, params=None):
            import json as _json

            captured["payload"] = _json.loads(params["payload"])

    from contextlib import contextmanager

    import src.repositories.timescale_analytics_store as mod

    @contextmanager
    def _scope():
        yield _S()

    monkeypatch.setattr(mod, "session_scope", _scope)
    rows = [
        {"ts_code": "000001.SZ", "factor_date": "2026-07-09", "factor_name": "valuation", "factor_value": float(i)}
        for i in range(21)
    ]  # 21 行同键 → 去重后 1 行·last-wins 取最后值
    n = TimescaleAnalyticsStore().upsert_factor_snapshots(rows)
    assert n == 21  # 返回值口径不变(输入行数)
    assert len(captured["payload"]) == 1 and captured["payload"][0]["factor_value"] == 20.0


def test_g5_event_probability_batch_single_transaction(monkeypatch):
    # ⑤ N+1 消除:sync 走单事务批量·SQL/参数与单行版逐字同源(共享 _UPSERT_EVENT_PROBABILITY_SQL)
    import src.services.event.macro_event_probability_service as mep

    assert "upsert_event_probabilities(rows)" in inspect.getsource(mep.run_polymarket_sync)
    assert "_UPSERT_EVENT_PROBABILITY_SQL" in inspect.getsource(mep.upsert_event_probability)
    assert "_UPSERT_EVENT_PROBABILITY_SQL" in inspect.getsource(mep.upsert_event_probabilities)
    calls: list = []

    class _S:
        def execute(self, sql, params=None):
            calls.append(params)

    from contextlib import contextmanager

    import src.infrastructure.postgres as pg

    @contextmanager
    def _scope():
        yield _S()

    monkeypatch.setattr(pg, "session_scope", _scope)
    rows = [{"source": "polymarket", "market_slug": f"s{i}", "question": "q", "category": "macro",
             "outcome": "Yes", "probability": 0.5, "volume": 1, "end_date": None, "resolved": False, "raw": {}}
            for i in range(3)]
    assert mep.upsert_event_probabilities(rows) == 3 and len(calls) == 3  # 一个 session·三条语句
    assert mep.upsert_event_probabilities([]) == 0
