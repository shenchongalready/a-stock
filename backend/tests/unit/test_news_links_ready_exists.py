"""PERF-AUDIT ⑤c · news_stock_links_ready COUNT(*)→EXISTS + 进程缓存。

护栏:EXISTS(SELECT 1) True ⟺ COUNT(*)>0(判存在逐字等价、SQL 语义保证);函数正确映射存在性→bool +
一旦 true 进程缓存短路。
"""
from __future__ import annotations

import contextlib

import pytest

import src.services.news.news_relation_service as nr

pytestmark = pytest.mark.unit


class _FakeResult:
    def __init__(self, val):
        self._val = val

    def scalar_one_or_none(self):
        return self._val

    def scalar_one(self):
        return self._val


class _FakeSession:
    def __init__(self, responses):
        self._responses = responses
        self.calls: list[str] = []

    def execute(self, stmt, *a, **k):
        sql = str(stmt)
        self.calls.append(sql)
        for key, val in self._responses.items():
            if key in sql:
                return _FakeResult(val)
        return _FakeResult(None)


def _scope(session):
    @contextlib.contextmanager
    def _cm():
        yield session

    return _cm


@pytest.fixture(autouse=True)
def _reset_cache():
    nr._NEWS_STOCK_LINKS_READY = False
    yield
    nr._NEWS_STOCK_LINKS_READY = False


def test_ready_true_when_exists_uses_exists_not_count(monkeypatch):
    sess = _FakeSession({"to_regclass": "public.news_stock_links", "EXISTS": True})
    monkeypatch.setattr(nr, "session_scope", _scope(sess))
    assert nr.news_stock_links_ready() is True
    # 用 EXISTS、非 COUNT(*)(⑤c 核心)
    assert any("EXISTS" in c for c in sess.calls)
    assert not any("COUNT(*)" in c for c in sess.calls)


def test_ready_false_when_no_rows(monkeypatch):
    sess = _FakeSession({"to_regclass": "public.news_stock_links", "EXISTS": False})
    monkeypatch.setattr(nr, "session_scope", _scope(sess))
    assert nr.news_stock_links_ready() is False  # EXISTS False ⟺ COUNT==0


def test_false_when_table_missing(monkeypatch):
    sess = _FakeSession({"to_regclass": None})  # to_regclass NULL → 表不存在
    monkeypatch.setattr(nr, "session_scope", _scope(sess))
    assert nr.news_stock_links_ready() is False


def test_cache_short_circuits_second_call(monkeypatch):
    sess = _FakeSession({"to_regclass": "x", "EXISTS": True})
    monkeypatch.setattr(nr, "session_scope", _scope(sess))
    assert nr.news_stock_links_ready() is True
    n = len(sess.calls)
    assert nr.news_stock_links_ready() is True  # 第二次
    assert len(sess.calls) == n  # 缓存命中、零新增查询


def test_failure_returns_false(monkeypatch):
    def _boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(nr, "session_scope", _boom)
    assert nr.news_stock_links_ready() is False  # 异常吞 → False(原语义保留)
