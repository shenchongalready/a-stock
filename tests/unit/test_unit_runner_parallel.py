"""task#17 第3批·并行 worker — 共享原语 run_parallel_pool 的**行为** test。

替 test_task_infra 的 `"ThreadPoolExecutor"/"max_workers=worker_count" in runner_source` 源串 golden,
并强化:从"源码含线程池字样"→真证"按 worker_count 开池 + 每项处理一次 + 串行回退 + on_error 接住不炸整批"。

设计(见调研):run_parallel_pool 纯函数式 (items, run_one, worker_count)→results、无 service IO。
池路径用**子类真池**捕获 max_workers(不改同步)→ 并发/as_completed/future.result() 异常传播语义全保。

注:5 个叶子直接池(market_data/fundamental/coverage/news_postprocess/event_extractor)未并入本原语
(CONSOLIDATE-001 遗留、ARCH backlog),其 test_task_infra 源串 golden 暂留;并池后本 test 覆盖全部。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor as _RealTPE

import pytest

import src.services.data_sync.unit_runner as ur

pytestmark = pytest.mark.unit


def test_run_parallel_pool_serial_path_runs_all_in_input_order():
    # worker_count <= 1 → 串行、输入序、run_one 直调(不开池)
    seen: list = []
    out = ur.run_parallel_pool([1, 2, 3], lambda x: seen.append(x) or {"v": x * 10}, worker_count=1)
    assert seen == [1, 2, 3]
    assert out == [{"v": 10}, {"v": 20}, {"v": 30}]


def test_run_parallel_pool_pool_path_honors_worker_count(monkeypatch):
    cap: dict = {}

    class _CapTPE(_RealTPE):  # 子类真池:捕获 max_workers,不改同步 → 并发/as_completed/异常语义全保
        def __init__(self, max_workers=None, **kw):
            cap["max_workers"] = max_workers
            super().__init__(max_workers=max_workers, **kw)

    monkeypatch.setattr(ur, "ThreadPoolExecutor", _CapTPE)

    out = ur.run_parallel_pool(list(range(5)), lambda x: {"v": x}, worker_count=4, result_order="completion")

    assert cap["max_workers"] == 4  # 池按传入 worker_count 开(非硬编码)
    assert sorted(r["v"] for r in out) == list(range(5))  # 每项恰处理一次


def test_run_parallel_pool_on_error_builds_result_and_does_not_propagate():
    # 池路径异常传播语义:某项炸 → on_error(item, exc) 接住建结果、整批不炸;result_order=preserve 输入序
    def boom(x):
        if x == 2:
            raise ValueError("x2")
        return {"v": x}

    out = ur.run_parallel_pool([1, 2, 3], boom, worker_count=2, on_error=lambda it, e: {"err": str(e)})

    assert out == [{"v": 1}, {"err": "x2"}, {"v": 3}]
