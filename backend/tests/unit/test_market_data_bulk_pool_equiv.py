"""梯队二 market_data bulk_backfill 叶子并池 · 差分台(A 型纯等价、CONSOLIDATE-001 P3g)。

bulk_backfill **仅并行分支**折入 run_parallel_pool;serial(worker_count<=1)含 time.sleep 限速、原样保留
(范式 A 只共享 pool)。三处与 fundamental 不同的坑(架构师裁定)在此守:
  ① on_error = str(exc) **不截断**(无 [:300]);
  ② serial 保 time.sleep 限速(并行路不 sleep);
  ③ progress 回调降级为 count 心跳 done/total(丢 per-code ok=,属 INFO 观测、ok 仍在 results/failed)。

差分台只测**并行分支**(只折它):内嵌改前原并行池体 verbatim 与新薄壳同 seed 并跑,逐项 byte ==
(input 序 / on_error 形 str(exc) 无截断 / 每 code 有结果无遗漏 / max_workers 上限)。
serial 不变(不入差分台);ruling ①②③ 另有专项守卫 + 真函数测。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import ThreadPoolExecutor as _RealTPE

import pytest

import src.services.data_sync.unit_runner as ur
from src.services.data_sync.unit_runner import run_parallel_pool

pytestmark = pytest.mark.unit


# ─────────── 改前 bulk_backfill **并行分支** verbatim 基准(注:on_error 无 [:300]) ───────────
def _original_parallel(codes, run_one, worker_count):
    results_by_code: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="tushare-bulk-backfill") as executor:
        futures = {executor.submit(run_one, code): code for code in codes}
        for _idx, future in enumerate(as_completed(futures), start=1):
            code = futures[future]
            try:
                entry = future.result()
            except Exception as exc:  # noqa: BLE001
                entry = {"ts_code": code, "ok": False, "error": str(exc)}  # 无 [:300]
            results_by_code[code] = entry
    return [results_by_code.get(code, {"ts_code": code, "ok": False, "error": "missing result"}) for code in codes]


# ─────────── 新薄壳:与 market_data_service.py 生产并行折入逐字一致 ───────────
def _new_parallel(codes, run_one, worker_count):
    return run_parallel_pool(
        codes,
        run_one,
        worker_count=worker_count,
        on_error=lambda code, exc: {"ts_code": code, "ok": False, "error": str(exc)},  # 无 [:300]
        result_order="preserve",
    )


def _make_run_one(*, raise_for=frozenset(), error_len=20):
    def run_one(code):
        if code in raise_for:
            raise ValueError("E" * error_len)
        return {"ts_code": code, "ok": True, "val": code.lower()}

    return run_one


_CODES = ["000001.SZ", "600000.SH", "000002.SZ", "300750.SZ"]


@pytest.mark.parametrize("raise_for", [frozenset(), frozenset({"000002.SZ"}), frozenset({"600000.SH", "300750.SZ"})])
def test_parallel_branch_equivalence_byte_for_byte(raise_for):
    run_one = _make_run_one(raise_for=raise_for)
    original = _original_parallel(_CODES, run_one, 4)
    new = _new_parallel(_CODES, run_one, 4)

    assert new == original  # 逐项 byte ==(input 序 / on_error 形 / ok 形)
    assert [r["ts_code"] for r in new] == _CODES  # input 序保
    assert len(new) == len(_CODES)  # 每 code 一结果、无遗漏
    assert all(r.get("error") != "missing result" for r in new)  # 原 "missing result" fallback 两路均不可达


def test_on_error_is_not_truncated():
    # ruling ①:market_data on_error = str(exc) **无 [:300]** → 长 error 全保留(与 fundamental [:300] 不同)
    run_one = _make_run_one(raise_for=frozenset({"600000.SH"}), error_len=500)
    original = _original_parallel(_CODES, run_one, 4)
    new = _new_parallel(_CODES, run_one, 4)

    assert new == original
    err = next(r["error"] for r in new if not r.get("ok"))
    assert len(err) == 500  # 全 500 保留、非截断到 300(ruling ① 命门)


def test_dup_codes_last_write_wins_matches_original():
    dup = ["000001.SZ", "000001.SZ", "600000.SH"]
    run_one = _make_run_one()
    assert _new_parallel(dup, run_one, 4) == _original_parallel(dup, run_one, 4)


def test_empty_codes_early_return():
    run_one = _make_run_one()
    assert _new_parallel([], run_one, 4) == []
    assert _original_parallel([], run_one, 4) == []


def test_pool_opens_with_configured_max_workers(monkeypatch):
    cap: dict = {}

    class _CapTPE(_RealTPE):  # 子类真池:捕获 max_workers、不改同步保语义
        def __init__(self, max_workers=None, **kw):
            cap["max_workers"] = max_workers
            super().__init__(max_workers=max_workers, **kw)

    monkeypatch.setattr(ur, "ThreadPoolExecutor", _CapTPE)
    _new_parallel(_CODES, _make_run_one(), 3)
    assert cap["max_workers"] == 3  # 按 worker_count 开池(与原 max_workers=worker_count 一致)


# ─────────── 真函数测:serial 保 sleep 限速(ruling ②)/ 并行折入不 sleep + summary/序 ───────────
def _patch_function(monkeypatch, *, worker_count):
    import src.services.market.market_data_service as mds

    monkeypatch.setattr(mds, "_parallel_workers", lambda v: worker_count)
    monkeypatch.setattr(mds, "_sync_market_data_for_code", lambda code, **k: {"ts_code": code, "ok": True})
    sleeps: list = []
    monkeypatch.setattr(mds.time, "sleep", lambda s: sleeps.append(s))
    return mds, sleeps


def test_serial_keeps_sleep_limiter(monkeypatch):
    # ruling ②:serial(worker_count<=1)原样保留 time.sleep 限速(N-1 次,idx < len)
    mds, sleeps = _patch_function(monkeypatch, worker_count=1)
    out = mds.bulk_backfill(["000001.SZ", "600000.SH", "000002.SZ"], sleep_seconds=0.1)
    assert sleeps == [0.1, 0.1]  # 3 股 → 股间 sleep 2 次
    assert out["ok_count"] == 3
    assert [r["ts_code"] for r in out["details"]] == ["000001.SZ", "600000.SH", "000002.SZ"]


def test_parallel_fold_does_not_sleep(monkeypatch):
    # 并行折入 run_parallel_pool 无限速 → 不 sleep(范式 A;限速只在 serial)
    mds, sleeps = _patch_function(monkeypatch, worker_count=4)
    out = mds.bulk_backfill(["000001.SZ", "600000.SH", "000002.SZ"], sleep_seconds=0.1)
    assert sleeps == []  # 并行路不 sleep
    assert out["ok_count"] == 3
    assert out["parallel_workers"] == 4
    assert [r["ts_code"] for r in out["details"]] == ["000001.SZ", "600000.SH", "000002.SZ"]  # input 序保
