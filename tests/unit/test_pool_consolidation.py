"""最后清理车 · 5 叶子池重盘(2026-07-09):copy-paste 池遗留并入 run_parallel_pool。

共享测试(1 个文件覆盖三处并入)+ 分类闭集(src 内允许裸 ThreadPoolExecutor 的文件清单——
新裸池必须先过「legit 理由注释」再入册)。
"""
from __future__ import annotations

import inspect
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]


# ─────────────── 并入三处:走 run_parallel_pool·裸池退役 ───────────────

def test_merged_sites_use_shared_pool():
    import src.services.data_sync.data_history_service as dh
    import src.services.fundamental.fundamental_incremental_service as fi

    dh_src = inspect.getsource(dh)
    fi_src = inspect.getsource(fi)
    assert "run_parallel_pool(" in dh_src and "ThreadPoolExecutor" not in dh_src
    # 删码车β(DC-10):run_fundamental_vip_period_vintage_backfill(双零死函数)删除·其池点随亡 2→1
    assert fi_src.count("run_parallel_pool(") == 1 and "ThreadPoolExecutor" not in fi_src
    # 等价关键参:completion 序(原 as_completed append 语义);run_one 自吞异常(unit 路径)
    assert dh_src.count('result_order="completion"') == 1
    assert fi_src.count('result_order="completion"') == 1


def test_merged_behavior_equivalence_serial_and_pool(monkeypatch):
    # run_parallel_pool 复刻原「≤1 串行 else 池收集」:两档结果集合一致(completion 序不保证顺序)
    from src.services.data_sync.unit_runner import run_parallel_pool

    items = [1, 2, 3, 4]
    serial = run_parallel_pool(items, lambda x: {"v": x * 2}, worker_count=1, result_order="completion")
    pooled = run_parallel_pool(items, lambda x: {"v": x * 2}, worker_count=3, result_order="completion")
    assert sorted(r["v"] for r in serial) == sorted(r["v"] for r in pooled) == [2, 4, 6, 8]
    assert run_parallel_pool([], lambda x: {"v": x}, worker_count=3) == []  # 空 claimed 等价原短路


def test_dead_imports_cleared_in_risk_model_trio():
    # SERVICES-PACKAGING 拆分复制遗留:三文件 import 了 concurrent.futures 但零使用 → 已清
    for rel in ("src/services/factor/risk_model_service.py",
                "src/services/factor/risk_model_service_parts/bulk.py",
                "src/services/factor/risk_model_service_parts/compute.py"):
        src = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "concurrent.futures" not in src, rel


# ─────────────── 分类闭集:src 内裸 ThreadPoolExecutor 使用文件清单 ───────────────

def test_bare_thread_pool_closed_list():
    # 按实调(ThreadPoolExecutor( 调用·非 import)枚举——新裸池必须先过「legit 理由注释」再入册
    hits = sorted(
        str(p.relative_to(_REPO_ROOT))
        for p in (_REPO_ROOT / "src").rglob("*.py")
        if "ThreadPoolExecutor(" in p.read_text(encoding="utf-8", errors="replace")
        and p.read_text(encoding="utf-8", errors="replace").count("ThreadPoolExecutor(") > 0
    )
    assert hits == [
        # ── 本车重盘分类(2026-07-09)──
        "src/services/data_sync/unit_runner.py",  # run_parallel_pool 宿主本体(legit)
        "src/services/event/event_extractor_service.py",  # unit 批处理宿主(P3f-2 壳·mark_unit 语义·legit)
        "src/services/factor/risk_model_service_parts/persist.py",  # legit:PPE 主 + TPE fallback 双池兜底
        "src/services/market/market_backfill_parts/runner.py",  # P3h 可取消池(defer 裁定有效·不进本车)
        "src/services/market/market_data_service.py",  # 未点名(本车范围外·已部分采用 run_parallel_pool)
        "src/services/market/market_signal_coverage_service.py",  # P3h 可取消池(同上)
        "src/services/news/news_postprocess_service.py",  # legit:cancel mid-stream flush 语义
        "src/services/news/rss_track_provider.py",  # legit:失败三路分流 + 池后降级串行段
        "src/services/news/theme_auto_propose_service.py",  # legit:C-4 簇间并发(架构师已确认)
        "src/services/ops/announcement_parser_service.py",  # 未点名(本车范围外·下轮重盘候选)
        "src/services/ops/ops_monitoring_service.py",  # legit:B-P0-4 dashboard 冷重算集合查询有界并发(max_workers=4·with 自闭·P2 连接预算内)
    ]
