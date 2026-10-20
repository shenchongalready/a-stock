"""B1 根治·测试隔离总闸 logic 单测(2026-07-10)。

钉:①生产 DSN → raise 拒跑(缺 TEST_DATABASE_URL / 同库均拒·不静默 skip);
②disposable → 放行;③同库判定=host+port+dbname(换用户名密码不算换库);
④总闸 fixture 机制真相(标记路由/引擎缓存清理/未标记哨兵)。
"""
from __future__ import annotations

import inspect

import pytest

from tests.conftest import _db_isolation_guard, _resolve_test_dsn, _same_database

pytestmark = pytest.mark.unit

_PROD = "postgresql+psycopg2://astock:secret@localhost:5432/astock"


# ─────────────── 同库判定 ───────────────

def test_same_database_triplet_semantics():
    # 换用户/密码仍同库(不算隔离)
    assert _same_database(_PROD, "postgresql://other_user:x@localhost:5432/astock") is True
    # 缺省端口 5432 与显式 5432 同
    assert _same_database(_PROD, "postgresql://u:p@localhost/astock") is True
    # 换库名/端口/主机 = 不同库
    assert _same_database(_PROD, "postgresql://u:p@localhost:5432/astock_test") is False
    assert _same_database(_PROD, "postgresql://u:p@localhost:5433/astock") is False
    assert _same_database(_PROD, "postgresql://u:p@testhost:5432/astock") is False


# ─────────────── 总闸:拒生产 / 放 disposable ───────────────

def test_missing_test_dsn_raises_not_skips(monkeypatch):
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="TEST_DATABASE_URL"):
        _resolve_test_dsn(_PROD)  # 缺失=报错·非静默 skip(fake-green 禁)


def test_production_dsn_rejected(monkeypatch):
    # TEST_DATABASE_URL 指回生产库(即使换了用户名)→ 拒跑
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://test_user:x@localhost:5432/astock")
    with pytest.raises(RuntimeError, match="同库"):
        _resolve_test_dsn(_PROD)


def test_disposable_dsn_allowed(monkeypatch):
    disposable = "postgresql://astock:secret@localhost:5432/astock_test"
    monkeypatch.setenv("TEST_DATABASE_URL", disposable)
    assert _resolve_test_dsn(_PROD) == disposable


# ─────────────── fixture 机制真相 ───────────────

def test_guard_fixture_wiring():
    src = inspect.getsource(_db_isolation_guard.__wrapped__ if hasattr(_db_isolation_guard, "__wrapped__") else _db_isolation_guard)
    assert '"integration", "slow"' in src  # 真库测试类经总闸
    assert src.count("dispose_engine()") == 2  # 重指前清生产引擎缓存 + 测后清 test 引擎(不清则重指无效)
    assert 'monkeypatch.setattr(settings, "postgres_dsn"' in src  # 重指 test DSN·测后自动还原
    assert "get_engine" in src and "get_session_factory" in src  # 未标记非 unit 测试:触库哨兵逼显式标记


def test_qa1_five_db_tests_marked_integration():
    # QA-1:database_init 1 测 + fund_flow 4 真库测已标(默认不再收集=不再 DB 缺静默 skip)
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    dbinit = (root / "test_database_init.py").read_text(encoding="utf-8")
    assert "pytestmark = pytest.mark.integration" in dbinit
    fund = (root / "test_fund_flow_unified.py").read_text(encoding="utf-8")
    assert fund.count("@pytest.mark.integration") == 4
    # 两纯 normalize 测刻意不标(无 DB·留默认跑)
    assert "def test_normalize_tushare_moneyflow_row_keeps_daily_buy_sell_fields():" in fund


def test_teardowns_cover_ts_event_returns():
    # B1-③:两文件 teardown 补 ts_event_returns + 反查 UNION marker 直删句柄(中止安全)
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    news002 = (root / "test_news002_event_pg.py").read_text(encoding="utf-8")
    assert news002.count("DELETE FROM ts_event_returns") == 8  # 原1+合成码4+skip1+ANY2
    assert news002.count("event_title LIKE :marker_pat") == 2
    gov = (root / "test_test003_news_governance.py").read_text(encoding="utf-8")
    assert "DELETE FROM ts_event_returns" in gov and "event_title LIKE :marker_pat" in gov
