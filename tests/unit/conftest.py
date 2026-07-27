"""tests/unit autouse 哨兵 —— 任何 unit 测试触达真 Postgres engine/session 立即 raise(治本、防漏 mock)。

链路:fetch_one/all/val/execute → session_scope → get_session_factory → get_engine(均在 postgres.py 内按
模块名 call-time 解析)。patch get_engine + get_session_factory → 漏 mock 的真库访问立即红;已正确 mock 了
fetch_*/session_scope/repository 的测试不触达这两个 chokepoint、不受影响(哨兵不误伤)。

防的就是 governance_002 复发(test 没 mock 真库读 → 静默走真库、随数据漂移而红/绿)。真要碰库的测试应
标 @pytest.mark.integration(本哨兵只在 tests/unit/ 生效)。
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _forbid_real_db(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError(
            "unit test reached the real Postgres engine/session — mock the DB layer "
            "(monkeypatch fetch_*/session_scope/the repository) or mark the test @pytest.mark.integration."
        )

    monkeypatch.setattr("src.infrastructure.postgres.get_engine", _raise)
    monkeypatch.setattr("src.infrastructure.postgres.get_session_factory", _raise)
