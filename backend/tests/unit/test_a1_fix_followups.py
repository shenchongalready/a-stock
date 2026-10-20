"""A-1-FIX 三 follow-up · ①平台名 gate(准确率命门) ②fullname 入 aliases ③消歧 cron 挂接。无真库。"""
from __future__ import annotations

import inspect
import json

import pytest

import src.services.news.news_entity_linking_service as el
import src.services.stock.stock_metadata_service as meta
import src.schedulers.jobs as jobs

pytestmark = pytest.mark.unit


# ─────────────── ① 平台名 gate ───────────────
@pytest.fixture()
def platform_dict():
    return el.build_name_dictionary(
        [
            {"ts_code": "300033.SZ", "name": "同花顺", "aliases": []},
            {"ts_code": "300059.SZ", "name": "东方财富", "aliases": []},
            {"ts_code": "600519.SH", "name": "贵州茅台", "aliases": []},
        ]
    )


@pytest.fixture()
def platform_matcher(platform_dict):
    return el.NameMatcher(list(platform_dict.keys()))


def test_platform_hot_list_context_suppressed(platform_matcher, platform_dict):
    # (a)+(c):「进入同花顺热榜」→ 平台语境、不链 300033(真库 gate 抓到的 1176 行误链根)
    row = {"title": "贵州茅台进入同花顺热榜前十", "source": "eastmoney_news"}
    links = el.extract_name_links(row, platform_matcher, platform_dict)
    codes = {l["ts_code"] for l in links}
    assert "300033.SZ" not in codes and "600519.SH" in codes  # 平台抑制、真标的正常


def test_platform_earnings_context_still_links(platform_matcher, platform_dict):
    # 非平台语境:「同花顺发布 Q3 财报」→ 仍链(300033 是新闻主体)
    row = {"title": "同花顺发布三季度财报,净利大增", "source": "sina_finance"}
    links = el.extract_name_links(row, platform_matcher, platform_dict)
    assert {l["ts_code"] for l in links} == {"300033.SZ"}
    assert links[0]["confidence"] == 0.85


def test_platform_source_feed_suppressed(platform_matcher, platform_dict):
    # (b):文章 source 是该平台 feed(ths_hot)→ 平台名=渠道署名、抑制
    row = {"title": "龙虎榜复盘:资金抢筹,同花顺数据显示北向净流入", "source": "ths_hot"}
    links = el.extract_name_links(row, platform_matcher, platform_dict)
    assert "300033.SZ" not in {l["ts_code"] for l in links}


def test_platform_suffix_web_suppressed(platform_matcher, platform_dict):
    # (a):「东方财富网」后缀 → 抑制 300059
    row = {"title": "据东方财富网报道,芯片板块走强", "source": "wallst"}
    links = el.extract_name_links(row, platform_matcher, platform_dict)
    assert "300059.SZ" not in {l["ts_code"] for l in links}


# ─────────────── ② fullname 入 aliases ───────────────
def test_upsert_stock_basic_writes_fullname_alias(monkeypatch):
    cap: list = []
    monkeypatch.setattr(meta, "execute", lambda sql, params: cap.append((sql, params)))
    n = meta.upsert_stock_basic_metadata(
        [
            {"ts_code": "300033.SZ", "symbol": "300033", "name": "同花顺", "fullname": "浙江核新同花顺网络信息股份有限公司"},
            {"ts_code": "600519.SH", "symbol": "600519", "name": "贵州茅台", "fullname": "贵州茅台"},  # fullname==name → 不冗余
            {"ts_code": "000001.SZ", "symbol": "000001", "name": "平安银行"},  # 无 fullname → 空 aliases
        ]
    )
    assert n == 3
    sql, params = cap[0]
    assert "CAST(:aliases AS jsonb)" in sql
    assert "jsonb_array_elements(stock_metadata.aliases || EXCLUDED.aliases)" in sql  # 并集去重、不清人工值
    by_code = {p["ts_code"]: p for p in params}
    assert json.loads(by_code["300033.SZ"]["aliases"]) == ["浙江核新同花顺网络信息股份有限公司"]
    assert json.loads(by_code["600519.SH"]["aliases"]) == []  # 同 name 不塞
    assert json.loads(by_code["000001.SZ"]["aliases"]) == []


def test_stock_basic_fields_include_fullname():
    from src.infrastructure.tushare_client import TushareClient

    assert "fullname" in inspect.getsource(TushareClient.stock_basic)  # 字段拉到(词典代码已吃 aliases[])


# ─────────────── ③ 消歧 cron 挂接 ───────────────
def test_disambiguation_job_enqueues(monkeypatch):
    cap: dict = {}

    def fake_enqueue(**kwargs):
        cap.update(kwargs)
        return {"queued": True, "task_id": 1}

    monkeypatch.setattr(jobs, "_enqueue_scheduler_task", fake_enqueue)
    out = jobs.job_news_entity_disambiguation({"daily_budget": 300})
    assert out["queued"] is True
    assert cap["task_type"] == "news.entity_disambiguation"
    assert cap["payload"] == {"daily_budget": 300}
    assert "news_entity_disambiguation" in cap["idempotency_key"]  # 每日幂等


def test_disambiguation_job_registered_daily():
    source = inspect.getsource(jobs.register_default_jobs)
    assert 'name="news_entity_disambiguation"' in source  # JobDefinition 已挂
    block = source[source.index('name="news_entity_disambiguation"') : source.index('name="postmarket_risk_model"')]
    assert "cron_weekdays=(0, 1, 2, 3, 4, 5, 6)" in block and "skip_holidays=False" in block  # 新闻无休每天跑
