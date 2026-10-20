"""因子综合分快照「全文档」物化读路径(PM-3b 子项1)。

`/analytics/stocks/{ts_code}/factors` 由 per-request live 算(~11 SELECT + UPSERT 写副作用)
改为读 `factor_snapshot_documents.document`(完整 compute_factor_snapshot 输出,JSONB)。

**等价命门(DM-3)**:`/factors` 是 Bucket B(`responses={200: {"model": ...}}`,runtime JSON 走
`jsonable_encoder`、非 pydantic）。故 document 以 `jsonable_encoder(compute 输出)` 存(同 live 编码器,
Decimal→数字、datetime→isoformat+00:00），JSONB round-trip 无损 → 读回经 `jsonable_encoder` 幂等
== live。document 部分逐字节等价。

**新鲜度（数据版本制,DE-FAB)**:`data_as_of`(快照算时的同步交易日)vs `latest_data_date`
(三数据集 registry OK 日的共同完整日）→ 五态 fresh/stale/computing/missing/error。绝不把
`data_as_of < latest_data_date` 当 fresh。stale/miss 异步入队单股 refresh、不阻塞读。
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any

import logging

from fastapi.encoders import jsonable_encoder
from sqlalchemy.exc import SQLAlchemyError

from src.infrastructure.postgres import execute, fetch_all, fetch_one
from src.infrastructure.task_queue import enqueue_task_run
from src.services.data_sync.data_freshness import latest_ok_dataset_dates
from src.services.data_sync.data_incremental_schedule_service import latest_dataset_dates
from src.services.data_sync.task_run_service import create_task_run, task_run_should_dispatch

logger = logging.getLogger(__name__)

# 因子真正消费的行情数据集——新鲜度对比基准（adj_factors 进 qfq 调整、含入）。
FACTOR_DATA_DATASETS = ("daily", "daily_basic", "adj_factors")


class FactorSnapshotDocumentReadError(RuntimeError):
    """Batch document read failed; distinct from a successful read with missing codes."""


def upsert_factor_snapshot_document(
    *, ts_code: str, factor_date: date, data_as_of: date, document: dict[str, Any]
) -> None:
    """存完整 FactorSnapshot 文档。document 经 jsonable_encoder（同 /factors live 编码器）→ JSONB。"""
    encoded = jsonable_encoder(document)
    execute(
        """
        INSERT INTO factor_snapshot_documents (ts_code, factor_date, data_as_of, document, generated_at)
        VALUES (:ts_code, :factor_date, :data_as_of, CAST(:document AS jsonb), now())
        ON CONFLICT (ts_code, factor_date) DO UPDATE SET
            data_as_of = EXCLUDED.data_as_of,
            document = EXCLUDED.document,
            generated_at = now()
        """,
        {
            "ts_code": ts_code.upper(),
            "factor_date": factor_date,
            "data_as_of": data_as_of,
            "document": json.dumps(encoded, ensure_ascii=False),
        },
    )


def read_latest_factor_snapshot_document(ts_code: str) -> dict[str, Any] | None:
    """读某股最新（factor_date DESC）快照行；无则 None。"""
    try:
        row = fetch_one(
            """
            SELECT ts_code, factor_date, data_as_of, document, generated_at
            FROM factor_snapshot_documents
            WHERE ts_code = :ts_code
            ORDER BY factor_date DESC
            LIMIT 1
            """,
            {"ts_code": ts_code.upper()},
        )
    except SQLAlchemyError as exc:  # 表未建/瞬态 → 当 MISS 处理(读路径触发异步刷),不崩
        logger.warning("factor snapshot document read failed (treated as miss): %s", str(exc)[:200])
        return None
    return dict(row) if row else None


def read_latest_factor_snapshot_documents(
    ts_codes: list[str], *, strict: bool = False
) -> dict[str, dict[str, Any]]:
    """批读多股最新 doc（每股 factor_date DESC 取 1）→ {ts_code: {document, data_as_of, factor_date}}。

    PM-3b 子项2：portfolio risk 因子层批读替 per-position live(9N→1)。DISTINCT ON 复刻 per-key 最新;
    无行的 code 不入 map（调用方 fall-back 单股 live）。
    """
    codes = sorted({str(c).upper() for c in ts_codes if c})
    if not codes:
        return {}
    try:
        rows = fetch_all(
            """
            SELECT DISTINCT ON (ts_code) ts_code, factor_date, data_as_of, document
            FROM factor_snapshot_documents
            WHERE ts_code = ANY(:codes)
            ORDER BY ts_code, factor_date DESC
            """,
            {"codes": codes},
        )
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            doc = row.get("document") or {}
            if isinstance(doc, str):
                doc = json.loads(doc)
            out[str(row.get("ts_code"))] = {
                "document": doc,
                "data_as_of": row.get("data_as_of"),
                "factor_date": row.get("factor_date"),
            }
        return out
    except (SQLAlchemyError, json.JSONDecodeError, TypeError, ValueError) as exc:
        if strict:
            raise FactorSnapshotDocumentReadError(str(exc)[:300]) from exc
        # 既有 portfolio 风控消费方依赖默认 graceful fallback；strict 仅给 readiness
        # 区分「读失败」与「成功但 code 无行」，避免全体 miss 触发 refresh 风暴。
        logger.warning("factor snapshot document batch read failed (degrading to live): %s", str(exc)[:200])
        return {}


def latest_factor_data_date() -> date | None:
    """因子共同完整交易日；registry 全空时才回退三张 hypertable 的 MAX。"""
    dates = latest_ok_dataset_dates(FACTOR_DATA_DATASETS)
    if not any(isinstance(value, date) for value in dates.values()):
        dates = latest_dataset_dates(FACTOR_DATA_DATASETS)
    complete = [dates.get(dataset) for dataset in FACTOR_DATA_DATASETS]
    if not all(isinstance(value, date) for value in complete):
        return None
    return min(value for value in complete if isinstance(value, date))


def enqueue_factor_snapshot_refresh(ts_code: str, target_date: date | None) -> dict[str, Any] | None:
    """单股异步 refresh 入队;按 (ts_code, target_date) 幂等去重（在途/已算同键不重入）。"""
    code = ts_code.upper()
    key = f"factor.snapshot_refresh:{code}:{target_date.isoformat() if target_date else 'none'}"
    task = create_task_run(
        task_type="factor.snapshot_refresh",
        payload={"ts_code": code, "target_date": target_date.isoformat() if target_date else None},
        idempotency_key=key,
        max_retries=0,
        timeout_seconds=120,
    )
    if task_run_should_dispatch(task):
        try:
            enqueue_task_run(int(task["id"]))
        except Exception:  # noqa: BLE001 - 入队失败不阻塞读;下次读/批量刷会补
            return None
    return task


def _freshness_fields(
    *, document: dict[str, Any] | None, data_as_of: date | None, latest_data_date: date | None, freshness: str
) -> dict[str, Any]:
    return {
        "data_as_of": data_as_of.isoformat() if data_as_of else None,
        "latest_data_date": latest_data_date.isoformat() if latest_data_date else None,
        "generated_at": (document or {}).get("generated_at"),
        "freshness": freshness,
    }


def factor_snapshot_read(ts_code: str) -> dict[str, Any]:
    """读路径编排（纯读,不写库）：读 doc → 算新鲜度五态 → stale/miss 异步入队 refresh → 返 payload。

    - fresh：有 doc 且 data_as_of == latest_data_date → 返 document + freshness=fresh。
    - stale：有 doc 但 data_as_of < latest_data_date → 返**旧 document** + freshness=stale（DEGRADED）+ 异步刷。
    - computing/missing：无 doc → 返最小占位 + freshness（默认不在读路 sync 算）+ 异步刷。
    document 部分逐字节 == 原 live /factors（jsonable_encoder 对齐）。
    """
    code = ts_code.upper()
    latest = latest_factor_data_date()
    row = read_latest_factor_snapshot_document(code)

    if row is None:
        # 无快照 → 触发异步（Q1 默认不在读路 sync 算）。入队成功=computing(刷新在途);失败=missing。
        queued = enqueue_factor_snapshot_refresh(code, latest)
        return {
            "ts_code": code,
            "factors": [],
            "composite_score": None,
            "composite_direction": None,
            **_freshness_fields(
                document=None, data_as_of=None, latest_data_date=latest,
                freshness="computing" if queued else "missing",
            ),
        }

    document = row.get("document") or {}
    if isinstance(document, str):  # 兜底：某些驱动 JSONB 回字符串
        document = json.loads(document)
    data_as_of = row.get("data_as_of")

    if latest is not None and data_as_of is not None and data_as_of < latest:
        # STALE：返旧 doc + DEGRADED + 异步刷（不读路写回）
        enqueue_factor_snapshot_refresh(code, latest)
        freshness = "stale"
    else:
        freshness = "fresh"

    return {**document, **_freshness_fields(document=document, data_as_of=data_as_of, latest_data_date=latest, freshness=freshness)}
