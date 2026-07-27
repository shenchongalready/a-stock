"""B1 根治·测试隔离总闸(2026-07-10·QUALITY 维)。

真库测试(@integration/@slow)必须跑在 **disposable test DB** 上,机制=显式 `TEST_DATABASE_URL`:
- 未设置 → **raise 拒跑**(不静默 skip——「DB 缺时报错而非静默绿」);
- 与生产 DSN 同库(host+port+dbname 一致·用户名/密码差异不算换库)→ **raise 拒跑**(B1 现场:
  真库写测用生产 DSN 污染生产库);
- 合法 → 测试期间 `settings.postgres_dsn` 重指 test DSN + 清引擎缓存(引擎按角色键缓存、
  DSN 在建引擎时才解析——不清缓存重指无效),测试后再清一次、monkeypatch 自动还原生产 DSN。

tests/unit/ 由其 conftest 哨兵管(unit 触真库即 raise·不经本闸)。
未标 integration/slow 的非 unit 测试:装同款触库哨兵——真库测试必须**显式标记**后经本闸跑,
不许无标记静默走真库(fake-green 逼显形)。
"""
from __future__ import annotations

import os

import pytest


def _same_database(dsn_a: str, dsn_b: str) -> bool:
    """同库判定 = host+port+dbname 三元组一致(换用户/密码仍是同一个库·不算隔离)。"""
    from sqlalchemy.engine import make_url

    a, b = make_url(dsn_a), make_url(dsn_b)
    return (a.host or "", a.port or 5432, a.database or "") == (b.host or "", b.port or 5432, b.database or "")


def _resolve_test_dsn(production_dsn: str) -> str:
    test_dsn = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not test_dsn:
        raise RuntimeError(
            "B1 总闸:真库测试(integration/slow)需要 TEST_DATABASE_URL 指向 disposable test DB。"
            "未设置即拒跑——真库写测永不落生产库、DB 缺时报错而非静默绿。"
        )
    if _same_database(test_dsn, production_dsn):
        raise RuntimeError(
            "B1 总闸:TEST_DATABASE_URL 与生产 DSN 同库(host/port/dbname 一致)——拒跑。"
            "请建独立 test DB(如同实例下 astock_test)再运行。"
        )
    return test_dsn


@pytest.fixture(autouse=True)
def _db_isolation_guard(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch):
    node_path = str(getattr(request.node, "fspath", "")).replace("\\", "/")
    if "/tests/unit/" in node_path:
        # unit 层由 tests/unit/conftest.py 哨兵管(触真库即 raise),本闸不重复
        yield
        return
    markers = {marker.name for marker in request.node.iter_markers()}
    if markers & {"integration", "slow"}:
        from src.config.settings import settings
        from src.infrastructure import postgres as pg

        test_dsn = _resolve_test_dsn(settings.postgres_dsn)
        pg.dispose_engine()  # 清掉可能已建的生产引擎(引擎按角色键缓存·不清则重指无效)
        monkeypatch.setattr(settings, "postgres_dsn", test_dsn)
        yield
        pg.dispose_engine()  # 清 test 引擎;monkeypatch 随后还原生产 DSN
        return

    # 未标记的非 unit 测试:触真库即 raise(逼显式标记·经总闸跑)
    def _raise(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError(
            "B1 总闸:未标 integration/slow 的测试触达真库 engine——请补 @pytest.mark.integration "
            "后经 TEST_DATABASE_URL(disposable test DB)运行。"
        )

    monkeypatch.setattr("src.infrastructure.postgres.get_engine", _raise)
    monkeypatch.setattr("src.infrastructure.postgres.get_session_factory", _raise)
    yield
