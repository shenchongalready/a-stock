"""梯队一 fundamental 叶子并池 · 差分台(A 型纯等价、CONSOLIDATE-001 P3g)。

sync_fundamentals_for_codes 的并行/串行收集分支折入共享原语 run_parallel_pool。本差分台内嵌**改前原并行
池体 verbatim**(_original_parallel)与**新薄壳**(run_parallel_pool 同参)同 seed 并跑,逐项 byte == 证等价:
- input 序 / last-write-wins(dedup 后无重、加 dup 用例守原语语义)/ error 形 str(exc)[:300] / 每 code 有结果无遗漏;
- worker_count 并发上限(子类真池捕获 max_workers);空 codes 早返。

注:真 run_one 的 per-fn try/except 自吞 fn 错、几乎不 raise → on_error 是防御路径;差分台用**合成会 raise 的
run_one** 覆盖之,并证原 "missing result" fallback 在两路均不可达(as_completed/原语都填满每个 code)。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import ThreadPoolExecutor as _RealTPE

import pytest

import src.services.data_sync.unit_runner as ur
from src.services.data_sync.unit_runner import run_parallel_pool

pytestmark = pytest.mark.unit


# ─────────────── 改前 sync_fundamentals_for_codes 并行/串行分支 verbatim 基准 ───────────────
def _original_parallel(codes, run_one, worker_count):
    if worker_count <= 1:
        results = [run_one(code) for code in codes]
    else:
        results_by_code: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="tushare-fundamental-sync") as executor:
            futures = {executor.submit(run_one, code): code for code in codes}
            for future in as_completed(futures):
                code = futures[future]
                try:
                    results_by_code[code] = future.result()
                except Exception as exc:  # noqa: BLE001
                    results_by_code[code] = {"ts_code": code, "ok": False, "error": str(exc)[:300]}
        results = [results_by_code.get(code, {"ts_code": code, "ok": False, "error": "missing result"}) for code in codes]
    return results


# ─────────────── 新薄壳:与 fundamental_service.py 生产调用逐字一致 ───────────────
def _new_parallel(codes, run_one, worker_count):
    return run_parallel_pool(
        codes,
        run_one,
        worker_count=worker_count,
        on_error=lambda code, exc: {"ts_code": code, "ok": False, "error": str(exc)[:300]},
        result_order="preserve",
    )


def _make_run_one(*, raise_for=frozenset(), long_error=False):
    def run_one(code):
        if code in raise_for:
            raise ValueError(("X" * 500) if long_error else f"boom-{code}")
        return {"ts_code": code, "ok": True, "val": code.lower()}

    return run_one


_CODES = ["000001.SZ", "600000.SH", "000002.SZ", "300750.SZ"]


@pytest.mark.parametrize("worker_count", [1, 4])
def test_pool_equivalence_normal_path(worker_count):
    # 全 ok:serial(worker_count=1)+ parallel(4)都 return-equal(input 序 / ok 形 / 每 code 有结果)
    run_one = _make_run_one()
    original = _original_parallel(_CODES, run_one, worker_count)
    new = _new_parallel(_CODES, run_one, worker_count)

    assert new == original  # 逐项 byte ==
    assert [r["ts_code"] for r in new] == _CODES  # input 序保
    assert len(new) == len(_CODES)  # 每 code 一结果、无遗漏
    assert all(r.get("error") != "missing result" for r in new)  # 原 "missing result" fallback 两路均不可达


@pytest.mark.parametrize(
    "raise_for, long_error",
    [
        (frozenset({"000002.SZ"}), False),              # 部分 raise
        (frozenset({"600000.SH", "300750.SZ"}), True),  # 多 raise + 长 error([:300] 截断)
    ],
)
def test_parallel_on_error_equivalence(raise_for, long_error):
    # 并行路:run_one raise → on_error 接住,原 except 同形 {"ts_code","ok":False,"error":str(exc)[:300]}
    run_one = _make_run_one(raise_for=raise_for, long_error=long_error)
    original = _original_parallel(_CODES, run_one, 4)
    new = _new_parallel(_CODES, run_one, 4)

    assert new == original  # 逐项 byte ==(error 形 / input 序 / ok 形)
    assert [r["ts_code"] for r in new] == _CODES
    assert all(r.get("error") != "missing result" for r in new)  # "missing result" fallback 两路均不可达
    if long_error:
        for r in new:
            if not r.get("ok"):
                assert len(r["error"]) == 300  # str(exc)[:300] 截断等价


def test_serial_raise_propagates_equivalently():
    # 串行路:原体 [run_one(c) ...] 无 try/except、原语 serial 亦无 → run_one raise 两路都传播(等价)。
    # 真 run_one per-fn 自吞、几乎不 raise;此处证若真 raise,新旧一致=都抛(非一个吞一个抛)。
    run_one = _make_run_one(raise_for=frozenset({"000002.SZ"}))
    with pytest.raises(ValueError, match="boom-000002.SZ"):
        _original_parallel(_CODES, run_one, 1)
    with pytest.raises(ValueError, match="boom-000002.SZ"):
        _new_parallel(_CODES, run_one, 1)


def test_dup_codes_last_write_wins_matches_original():
    # 生产已 dedup;此处直喂 dup codes 守原语 last-write-wins 与原体一致(确定性 run_one → 同值)
    dup = ["000001.SZ", "000001.SZ", "600000.SH"]
    run_one = _make_run_one()
    assert _new_parallel(dup, run_one, 4) == _original_parallel(dup, run_one, 4)
    assert _new_parallel(dup, run_one, 1) == _original_parallel(dup, run_one, 1)


@pytest.mark.parametrize("worker_count", [1, 4])
def test_empty_codes_early_return(worker_count):
    run_one = _make_run_one()
    assert _new_parallel([], run_one, worker_count) == []
    assert _original_parallel([], run_one, worker_count) == []


def test_pool_opens_with_configured_max_workers(monkeypatch):
    cap: dict = {}

    class _CapTPE(_RealTPE):  # 子类真池:捕获 max_workers、不改同步保语义
        def __init__(self, max_workers=None, **kw):
            cap["max_workers"] = max_workers
            super().__init__(max_workers=max_workers, **kw)

    monkeypatch.setattr(ur, "ThreadPoolExecutor", _CapTPE)
    _new_parallel(_CODES, _make_run_one(), 3)
    assert cap["max_workers"] == 3  # 按 worker_count 开池(与原 max_workers=worker_count 一致)


def test_real_function_integrates_pool_summary_order_dedup(monkeypatch):
    # 证生产 sync_fundamentals_for_codes 真把薄壳接对(run_one 闭包/summary/dedup/input 序 不动)
    import src.services.fundamental.fundamental_service as fs

    monkeypatch.setattr(fs, "_parallel_workers", lambda v: 4)
    monkeypatch.setattr(fs, "sync_income", lambda *, ts_code, start_date, end_date: {"synced": 3})
    monkeypatch.setattr(fs, "sync_balance_sheet", lambda *, ts_code, start_date, end_date: {"synced": 2})

    def cashflow(*, ts_code, start_date, end_date):
        if ts_code == "000002.SZ":
            raise ValueError("cf-fail")
        return {"synced": 1}

    monkeypatch.setattr(fs, "sync_cashflow", cashflow)

    out = fs.sync_fundamentals_for_codes(["000001.sz", "000002.SZ", "000001.SZ"])  # 末位重复 + 小写

    assert out["ts_code_count"] == 2  # dedup
    assert out["parallel_workers"] == 4
    assert [r["ts_code"] for r in out["results"]] == ["000001.SZ", "000002.SZ"]  # dedup + upper + input 序
    assert out["ok_count"] == 1 and out["failed_count"] == 1
    r0, r1 = out["results"]
    assert r0 == {"ts_code": "000001.SZ", "ok": True, "income_synced": 3, "balance_sheet_synced": 2, "cashflow_synced": 1}
    assert r1["ok"] is False and r1["cashflow_error"] == "cf-fail"
