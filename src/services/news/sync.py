"""News service internals split from src.services.news_service.

Pure move for NEWS-SPLIT-001; keep function bodies behavior-compatible.
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from src.infrastructure.provider_egress import ProviderDisabledError
from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.services.account import account_workspace_service
from src.services.news.models import DEFAULT_SOURCES
from src.services.news.providers import _build_provider
from src.services.news.store import _url_hash, prepare_news_batch_dedup, save_news_item
from src.services.ops.watchlist_service import list_watchlist_ts_codes

logger = logging.getLogger(__name__)

def sync_news(
    sources: list[str] | None = None,
    limit_per_source: int = 20,
    *,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    ts_codes: list[str] | None = None,
    days: int = 7,
    start_date: Any | None = None,
    end_date: Any | None = None,
    dedup_similarity: bool = True,
    process_downstream: bool = True,
    track_batch: bool = True,
    write_mode: str = "full",
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """同步新闻。

    sources: None=用 DEFAULT_SOURCES（sina_roll + eastmoney_global）；cls 仅由独立备份任务显式选择。
        若包含 'eastmoney_stock' / 'cninfo'，会按 ts_codes 或当前持仓拉。
    account_id: 用于 eastmoney_stock/cninfo 时筛选当前用户的证券账户持仓和自选；None 表示全部账户。
    """
    selected = sources or list(DEFAULT_SOURCES)
    check = checkpoint or (lambda _stage: None)
    check("news.incremental.start")
    batch_id: int | None = None
    sync_errors = 0
    sync_error_messages: list[str] = []
    updated_total = 0
    skipped_total = 0
    failed_total = 0  # 修复车B SF-1:入库失败单列(不混 skipped)
    try:
        from src.services.news.news_search_service import start_news_ingest_batch

        if track_batch:
            check("news.incremental.before_batch_start")
            batch = start_news_ingest_batch(
                source=",".join(selected),
                provider="news_service.sync_news",
                requested_by_user_id=user_id,
                account_id=account_id,
                params={
                    "sources": selected,
                    "limit_per_source": limit_per_source,
                    "ts_codes": ts_codes,
                    "days": days,
                    "start_date": start_date,
                    "end_date": end_date,
                    "dedup_similarity": dedup_similarity,
                    "process_downstream": process_downstream,
                    "write_mode": write_mode,
                },
            )
            batch_id = int(batch["id"])
    except TaskExecutionHalt:
        raise
    except Exception:
        logger.warning(
            "failed to start news ingest batch sources=%s user_id=%s account_id=%s",
            selected,
            user_id,
            account_id,
            exc_info=True,
        )
        batch_id = None
    if portfolio_id is not None:
        raise ValueError("legacy portfolio_id news scope is retired; use account_id")
    results: list[dict[str, Any]] = []
    inserted = 0
    fetched_total = 0
    explicit_ts_codes = [
        code.strip().upper()
        for code in (ts_codes or [])
        if code and code.strip()
    ]

    def merge_ts_codes(*groups: list[str]) -> list[str]:
        seen: set[str] = set()
        merged: list[str] = []
        for group in groups:
            for code in group:
                normalized = code.strip().upper()
                if normalized and normalized not in seen:
                    seen.add(normalized)
                    merged.append(normalized)
        return merged

    for name in selected:
        check(f"news.incremental.provider.{name}.before")
        provider = _build_provider(name)
        if provider is None:
            results.append({"source": name, "ok": False, "error": "unknown source"})
            check(f"news.incremental.provider.{name}.after")
            continue

        kwargs: dict[str, Any] = {}
        if name == "eastmoney_stock":
            scoped_ts_codes: list[str] = []
            if user_id is not None:
                scoped_ts_codes = merge_ts_codes(
                    account_workspace_service.list_position_ts_codes(int(user_id), account_id),
                    list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id),
                )
            target_ts_codes = merge_ts_codes(
                scoped_ts_codes,
                explicit_ts_codes,
            )
            if not target_ts_codes:
                results.append({"source": name, "ok": True, "fetched": 0, "inserted": 0,
                                "skipped": 0, "note": "无持仓，已跳过"})
                continue
            # 限制并发个股数，避免一次 30 只票拖很久
            kwargs["ts_codes"] = target_ts_codes[:20]
        elif name == "cninfo":
            scoped_ts_codes = (
                account_workspace_service.list_position_ts_codes(int(user_id), account_id)
                if user_id is not None
                else []
            )
            target_ts_codes = merge_ts_codes(explicit_ts_codes, scoped_ts_codes)
            kwargs["days"] = days
            kwargs["start_date"] = start_date
            kwargs["end_date"] = end_date
            if target_ts_codes:
                kwargs["ts_codes"] = target_ts_codes[:50]
        elif name == "gdelt":
            kwargs["start_date"] = start_date
            kwargs["end_date"] = end_date

        try:
            items = list(provider.fetch(limit=limit_per_source, **kwargs))
            check(f"news.incremental.provider.{name}.fetched")
            check(f"news.incremental.provider.{name}.before_dedup_prepare")
            dedup_context = prepare_news_batch_dedup(items, dedup_similarity=dedup_similarity)
            src_inserted = 0
            skipped = 0
            src_failed = 0
            for item in items:
                check(f"news.incremental.provider.{name}.before_item_persist")
                r = save_news_item(
                    item,
                    dedup_similarity=dedup_similarity,
                    process_downstream=process_downstream,
                    write_mode=write_mode,
                    dedup_context=dedup_context,
                )
                if r.get("error"):
                    # 修复车B SF-1:入库失败不再混进 skipped——单列 failed + 汇入批次 error_summary
                    src_failed += 1
                    failed_total += 1
                    sync_errors += 1
                    sync_error_messages.append(f"{name}: {r['error']}: {str(item.url or item.title or '')[:120]}")
                    action = "failed"
                elif r["inserted"]:
                    src_inserted += 1
                    action = "inserted"
                elif r.get("updated"):
                    updated_total += 1
                    action = "updated"
                else:
                    skipped += 1
                    skipped_total += 1
                    action = "skipped"
                if batch_id is not None:
                    check(f"news.incremental.provider.{name}.before_batch_link")
                    try:
                        from src.services.news.news_dedup_service import link_batch_article

                        news_row = r.get("news") or {}
                        legacy_news_id = int(news_row["id"]) if news_row and news_row.get("id") is not None else None
                        link_batch_article(
                            batch_id=batch_id,
                            news_id=None,
                            legacy_news_id=legacy_news_id,
                            action=action,
                            source=item.source,
                            url_hash=_url_hash(item.url, item.title),
                            metadata={"reason": r.get("reason"), "error": r.get("error")},
                        )
                    except Exception:
                        logger.warning(
                            "failed to link news ingest batch article batch_id=%s source=%s legacy_news_id=%s",
                            batch_id,
                            item.source,
                            legacy_news_id,
                            exc_info=True,
                        )
                        pass
                check(f"news.incremental.provider.{name}.after_item_persist")
            inserted += src_inserted
            fetched_total += len(items)
            results.append({
                "source": name,
                "ok": src_failed == 0,  # SF-1:有入库失败的源不再报 ok(假绿)
                "fetched": len(items),
                "inserted": src_inserted,
                "skipped": skipped,
                "failed": src_failed,
            })
        except TaskExecutionHalt:
            raise
        except ProviderDisabledError as exc:
            skipped_total += 1
            results.append(
                {
                    "source": name,
                    "ok": False,
                    "status": "DISABLED",
                    "code": exc.code,
                    "skipped": 1,
                    "error": str(exc),
                }
            )
        except Exception as exc:  # noqa: BLE001
            sync_errors += 1
            sync_error_messages.append(f"{name}: {exc}")
            results.append({"source": name, "ok": False, "error": str(exc)})
        check(f"news.incremental.provider.{name}.after")

    response = {
        "sources": selected,
        "fetched": fetched_total,
        "inserted": inserted,
        "updated": updated_total,
        "skipped": skipped_total,
        "failed": failed_total,  # SF-1:入库失败单列上报
        "batch_id": batch_id,
        "saved": inserted,  # 兼容旧前端
        "results": results,
    }
    if batch_id is not None:
        check("news.incremental.before_batch_complete")
        try:
            from src.services.news.news_search_service import complete_news_ingest_batch

            complete_news_ingest_batch(
                batch_id,
                status="failed" if sync_errors and not fetched_total else "succeeded",
                fetched_count=fetched_total,
                inserted_count=inserted,
                updated_count=updated_total,
                skipped_count=skipped_total,
                error_count=sync_errors,
                error_summary="; ".join(sync_error_messages)[:1000] if sync_error_messages else None,
                metadata={"results": results},
            )
        except Exception:
            logger.warning("failed to complete news ingest batch batch_id=%s", batch_id, exc_info=True)
            pass
    check("news.incremental.finish")
    return response


__all__ = ["sync_news"]
