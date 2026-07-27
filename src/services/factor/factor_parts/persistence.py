"""快照行构造 + Timescale 落库（GFS-R3 拆分，逐字搬自 factor_service）。"""
from __future__ import annotations

from src.services.factor.factor_parts.common import *  # noqa: F401,F403
from src.services.factor.factor_parts.primitives import *  # noqa: F401,F403

def build_factor_snapshot_rows(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    ts_code = str(snapshot.get("ts_code") or "").upper()
    if not ts_code:
        return []
    factor_date_value = str(snapshot.get("factor_date") or snapshot.get("generated_at") or "")
    try:
        factor_date = date.fromisoformat(factor_date_value[:10])
    except ValueError:
        # GFS-R3 date-seam 注:此处 date 是本 part 的 date（非 facade 的 patched
        # factor_service.date）。仅当 snapshot.factor_date 畸形时兜底用 today()，且
        # 当前无测试 patch factor_service.date 后调 build_factor_snapshot_rows 断言此值。
        # 若未来加这类测试（像 _days_old 那样 today() feed 进 golden 断言），需把
        # build_factor_snapshot_rows 随 compute 移回 facade 才能吃到 patch。
        factor_date = date.today()
    rows: list[dict[str, Any]] = []
    for factor in snapshot.get("factors") or []:
        rows.append(
            {
                "ts_code": ts_code,
                "factor_date": factor_date,
                "factor_name": factor.get("key"),
                "factor_value": factor.get("score"),
                "source": "factor_service",
                "metadata": {
                    "label": factor.get("label"),
                    "category": factor.get("category"),
                    "direction": factor.get("direction"),
                    "confidence": factor.get("confidence"),
                    "evidence": factor.get("evidence"),
                    "missing_reason": factor.get("missing_reason"),
                    "note": factor.get("note"),
                    "generated_at": snapshot.get("generated_at"),
                },
            }
        )
    rows.append(
        {
            "ts_code": ts_code,
            "factor_date": factor_date,
            "factor_name": "composite_score",
            "factor_value": snapshot.get("composite_score"),
            "source": "factor_service",
            "metadata": {
                "direction": snapshot.get("composite_direction"),
                "coverage": snapshot.get("composite_coverage"),
                "weights": snapshot.get("weights"),
                "base_weights": snapshot.get("base_weights"),
                "market_regime": snapshot.get("market_regime"),
                "summary": snapshot.get("summary"),
                "generated_at": snapshot.get("generated_at"),
            },
        }
    )
    return rows


def persist_factor_snapshot_rows(rows: list[dict[str, Any]], *, ingest_batch_id: str | None = None) -> int:
    # 修复车 SF-1:写库失败必须上抛——旧版吞 (RuntimeError, SQLAlchemyError, ValueError) 返 0,
    # 调用方把 0 当「写入行数」→ 整轮 universe 重算报 failed_count=0 实际零落库(假成功);
    # 与 factor_parts/validation.py 读路径的 DE-FAB 纪律(错误必须 surface)对齐。
    return _TIMESCALE_ANALYTICS.upsert_factor_snapshots(
        rows,
        ingest_batch_id=ingest_batch_id,
    )


def _persist_factor_snapshot(snapshot: dict[str, Any]) -> int:
    ts_code = str(snapshot.get("ts_code") or "").upper()
    rows = build_factor_snapshot_rows(snapshot)
    return persist_factor_snapshot_rows(
        rows,
        ingest_batch_id=f"factor_snapshot:{ts_code}:{datetime.now().isoformat(timespec='seconds')}",
    )



__all__ = ["build_factor_snapshot_rows", "persist_factor_snapshot_rows", "_persist_factor_snapshot"]
