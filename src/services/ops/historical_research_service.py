from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Callable

from sqlalchemy import text

from src.config import signal_thresholds as thresholds
from src.infrastructure.task_execution_context import TaskExecutionHalt
from src.services.account import account_workspace_service
from src.services.market.dragon_tiger_market_service import fetch_dragon_tiger
from src.services.market.fund_flow_unified_service import fetch_historical_daily_fund_flow
from src.services.event_query_service import load_candidate_event_impacts, stock_name_pg
from src.infrastructure.postgres import session_scope
from src.services.market.market_data_service import sync_adj_factor, sync_daily_quotes
from src.services.market.market_validator_service import validate_event_impacts
from src.services.news_service import NewsItem, save_news_item
from src.services.event.signal_event_service import _format_amount, _format_amount_abs, _impact_from_abs, _normalize_ts_code, _sentiment_from_number
from src.services.providers.ths_hot_service import fetch_hot_stocks
from src.services.ops.watchlist_service import list_watchlist_ts_codes
from src.utils.coercion import to_float_loose_dash as _to_float


def backfill_event_validation_history(
    *,
    days: int = 365,
    limit: int = 2000,
    max_symbols: int = 80,
    sync_quotes: bool = True,
    force: bool = False,
    workers: int | None = None,
    task_run_id: int | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Backfill local quote data needed by event market validation, then validate."""
    candidates = _candidate_impacts(days=days, limit=limit, force=force)
    symbols = _ordered_symbols(candidates)[: max(1, max_symbols)]
    quote_results: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    if progress_callback is not None:
        progress_callback(0, len(symbols), "syncing event validation quotes")
    if sync_quotes and symbols:
        today = date.today()
        for index, ts_code in enumerate(symbols, start=1):
            if cancel_check is not None and cancel_check():
                return {
                    "days": days,
                    "candidate_impacts": len(candidates),
                    "symbols_considered": len(symbols),
                    "sync_quotes": sync_quotes,
                    "quote_results": quote_results[:100],
                    "validation": None,
                    "errors": errors,
                    "cancelled": True,
                }
            dates = [_to_date(row.get("event_time") or row.get("created_at")) for row in candidates if row.get("ts_code") == ts_code]
            dates = [d for d in dates if d is not None]
            if not dates:
                if progress_callback is not None:
                    progress_callback(index, len(symbols), f"synced validation quotes {index}/{len(symbols)}")
                continue
            start = min(dates) - timedelta(days=30)
            end = max(today, max(dates) + timedelta(days=12))
            try:
                if checkpoint is not None:
                    checkpoint("event_postmarket.validation.before_quote_write")
                quotes = sync_daily_quotes(ts_code=ts_code, start_date=start, end_date=end)
                if checkpoint is not None:
                    checkpoint("event_postmarket.validation.before_adj_factor_write")
                adj = sync_adj_factor(ts_code=ts_code, start_date=start, end_date=end)
                quote_results.append({"ts_code": ts_code, "start_date": start.isoformat(), "end_date": end.isoformat(), "quotes": quotes, "adj_factors": adj})
            except TaskExecutionHalt:
                raise
            except Exception as exc:  # noqa: BLE001
                errors.append({"stage": "sync_quotes", "ts_code": ts_code, "error": str(exc)[:300]})
            if progress_callback is not None:
                progress_callback(index, len(symbols), f"synced validation quotes {index}/{len(symbols)}")
    if cancel_check is not None and cancel_check():
        return {
            "days": days,
            "candidate_impacts": len(candidates),
            "symbols_considered": len(symbols),
            "sync_quotes": sync_quotes,
            "quote_results": quote_results[:100],
            "validation": None,
            "errors": errors,
            "cancelled": True,
        }
    if checkpoint is not None:
        checkpoint("event_postmarket.validation.before_claims")
    validation = validate_event_impacts(
        limit=limit,
        force=force,
        days=days,
        workers=workers,
        task_run_id=task_run_id,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
        checkpoint=checkpoint,
    )
    return {
        "days": days,
        "candidate_impacts": len(candidates),
        "symbols_considered": len(symbols),
        "sync_quotes": sync_quotes,
        "quote_results": quote_results[:100],
        "validation": validation,
        "errors": errors,
        "cancelled": bool(validation.get("cancelled")),
    }


def backfill_historical_market_signals(
    *,
    days: int = 120,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    family_id: int | None = None,
    user_id: int | None = None,
    ts_codes: list[str] | None = None,
    include_hot: bool = True,
    include_dragon_tiger: bool = True,
    include_moneyflow: bool = True,
    limit: int = 200,
    max_symbols: int = 40,
    validate_market: bool = True,
    progress_callback: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Convert recoverable historical market signals into news/events."""
    start = date.today() - timedelta(days=max(1, days))
    end = date.today()
    items: list[NewsItem] = []
    errors: list[dict[str, Any]] = []
    recover_sources: list[str] = []
    if include_hot:
        recover_sources.append("ths_hot")
    if include_dragon_tiger:
        recover_sources.append("dragon_tiger")
    if include_moneyflow:
        recover_sources.append("eastmoney_fund_flow")
    recovered = _recover_existing_signal_events(
        sources=recover_sources,
        days=days,
        limit=max(limit, 200),
    )

    if include_hot:
        try:
            items.extend(_current_hot_items(limit=min(limit, 120)))
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": "ths_hot", "error": str(exc)[:300]})

    if include_dragon_tiger:
        try:
            items.extend(_historical_dragon_tiger_items(days=days, limit=limit))
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": "dragon_tiger", "error": str(exc)[:300]})

    symbols = _target_symbols(
        account_id=account_id,
        portfolio_id=portfolio_id,
        family_id=family_id,
        user_id=user_id,
        ts_codes=ts_codes,
        limit=max_symbols,
    )
    if include_moneyflow:
        if progress_callback is not None:
            progress_callback(0, len(symbols), "fetching historical fund flow")
        for index, ts_code in enumerate(symbols, start=1):
            if cancel_check is not None and cancel_check():
                return _historical_signal_result(
                    days=days,
                    start=start,
                    end=end,
                    symbols=symbols,
                    items=items,
                    inserted=0,
                    skipped=0,
                    recovered=recovered,
                    events_created=int(recovered.get("events_created") or 0),
                    impacts_created=int(recovered.get("impacts_created") or 0),
                    validation=None,
                    errors=errors,
                    cancelled=True,
                )
            try:
                per_symbol = max(1, limit // max(1, len(symbols)))
                result = fetch_historical_daily_fund_flow(ts_code, start_date=start, end_date=end, limit=per_symbol)
                for err in result.get("errors") or []:
                    errors.append({"source": "eastmoney_fund_flow", "ts_code": ts_code, **err})
                items.extend(_standard_daily_fund_flow_items(ts_code, result, limit_per_symbol=per_symbol))
            except Exception as exc:  # noqa: BLE001
                errors.append({"source": "eastmoney_fund_flow", "ts_code": ts_code, "error": str(exc)[:300]})
            if progress_callback is not None:
                progress_callback(index, len(symbols), f"fetched fund flow {index}/{len(symbols)}")

    inserted = 0
    skipped = 0
    events_created = int(recovered.get("events_created") or 0)
    impacts_created = int(recovered.get("impacts_created") or 0)
    selected_items = items[: max(1, limit * 3)]
    if progress_callback is not None:
        progress_callback(0, len(selected_items), "saving historical market signals")
    for index, item in enumerate(selected_items, start=1):
        if cancel_check is not None and cancel_check():
            return _historical_signal_result(
                days=days,
                start=start,
                end=end,
                symbols=symbols,
                items=items,
                inserted=inserted,
                skipped=skipped,
                recovered=recovered,
                events_created=events_created,
                impacts_created=impacts_created,
                validation=None,
                errors=errors,
                cancelled=True,
            )
        result = save_news_item(item)
        if result.get("inserted"):
            inserted += 1
            event_result = result.get("event_result") or {}
            events = event_result.get("events") or {}
            impacts = event_result.get("impacts") or {}
            events_created += int(events.get("created") or 0)
            impacts_created += int(impacts.get("created") or 0)
        else:
            skipped += 1
        if progress_callback is not None:
            progress_callback(index, len(selected_items), f"saved market signal {index}/{len(selected_items)}")

    validation = (
        validate_event_impacts(
            limit=min(5000, max(500, inserted * 5)),
            force=False,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
        )
        if validate_market
        else None
    )
    return _historical_signal_result(
        days=days,
        start=start,
        end=end,
        symbols=symbols,
        items=items,
        inserted=inserted,
        skipped=skipped,
        recovered=recovered,
        events_created=events_created,
        impacts_created=impacts_created,
        validation=validation,
        errors=errors,
        cancelled=bool((validation or {}).get("cancelled")),
    )


def _historical_signal_result(
    *,
    days: int,
    start: date,
    end: date,
    symbols: list[str],
    items: list[NewsItem],
    inserted: int,
    skipped: int,
    recovered: dict[str, Any],
    events_created: int,
    impacts_created: int,
    validation: dict[str, Any] | None,
    errors: list[dict[str, Any]],
    cancelled: bool,
) -> dict[str, Any]:
    return {
        "days": days,
        "date_range": {"start": start.isoformat(), "end": end.isoformat()},
        "symbols": symbols,
        "fetched": len(items),
        "inserted": inserted,
        "skipped": skipped,
        "recovered_existing": recovered,
        "events_created": events_created,
        "impacts_created": impacts_created,
        "validation": validation,
        "errors": errors,
        "cancelled": cancelled,
    }


def _recover_existing_signal_events(*, sources: list[str], days: int, limit: int) -> dict[str, Any]:
    if not sources:
        return {"news_considered": 0, "events_created": 0, "impacts_created": 0, "event_ids": []}
    with session_scope() as session:
        rows = session.execute(
            text(
                """
                SELECT COALESCE(legacy_news_id, id) AS id
                FROM news_articles
                WHERE source = ANY(:sources)
                  AND COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'
                  AND COALESCE(published_at, created_at) >= now() - (CAST(:days AS integer) * INTERVAL '1 day')
                ORDER BY COALESCE(published_at, created_at) DESC
                LIMIT :limit
                """
            ),
            {"sources": sources, "days": int(days), "limit": int(limit)},
        ).mappings().all()
    ids = [int(row["id"]) for row in rows if row.get("id") is not None]
    if not ids:
        return {"news_considered": 0, "events_created": 0, "impacts_created": 0, "event_ids": []}
    try:
        from src.services.event.event_extractor_service import extract_events_for_news_ids
        from src.workflows.event_driven_news_workflow import create_impacts_for_events

        extracted = extract_events_for_news_ids(ids)
        event_ids = extracted.get("event_ids") or []
        impacts = create_impacts_for_events(event_ids)
        return {
            "news_considered": len(ids),
            "events_created": int(extracted.get("created") or 0),
            "events_skipped": int(extracted.get("skipped") or 0),
            "impacts_created": int(impacts.get("created") or 0),
            "impacts_skipped": int(impacts.get("skipped") or 0),
            "event_ids": event_ids[:100],
        }
    except Exception as exc:  # noqa: BLE001
        return {"news_considered": len(ids), "events_created": 0, "impacts_created": 0, "event_ids": [], "error": str(exc)[:300]}


def _current_hot_items(*, limit: int) -> list[NewsItem]:
    rows = fetch_hot_stocks(hot_type="day", list_type="normal", limit=max(limit, 50), prefer_cache=True)
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    items: list[NewsItem] = []
    for row in rows[:limit]:
        ts_code = _normalize_ts_code(row.get("ts_code"))
        if not ts_code:
            continue
        pct = _to_float(row.get("pct_chg"))
        order = row.get("order")
        concepts = row.get("concept_tags") or []
        name = row.get("name") or ts_code
        parts = [f"热榜排名：{order or '-'}", f"涨跌幅：{_format_pct(pct)}"]
        if row.get("popularity_tag"):
            parts.append(f"热度：{row.get('popularity_tag')}")
        if concepts:
            parts.append(f"相关概念：{'、'.join(str(x) for x in concepts[:5])}")
        if row.get("analyse_title"):
            parts.append(f"原因：{row.get('analyse_title')}")
        summary = "；".join(parts)
        items.append(
            NewsItem(
                title=f"{today} {name}进入同花顺热榜，排名第 {order or '-'}",
                summary=summary,
                content=row.get("analyse") or summary,
                source="ths_hot",
                url=f"ths_hot:{ts_code}:{today}:{order or '-'}",
                published_at=now,
                related_ts_codes=ts_code,
                related_industries=",".join(concepts) if concepts else None,
                sentiment=_sentiment_from_number(pct),
                impact_level=_impact_from_abs(
                    abs(pct or 0),
                    high_threshold=thresholds.HOT_PCT_CHANGE_HIGH,
                    medium_threshold=thresholds.HOT_PCT_CHANGE_MEDIUM,
                ),
                news_type="stock",
            )
        )
    return items


def _candidate_impacts(*, days: int, limit: int, force: bool) -> list[dict[str, Any]]:
    return load_candidate_event_impacts(limit=limit, force=force, days=days)


def _ordered_symbols(rows: list[dict[str, Any]]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for row in rows:
        code = _normalize_ts_code(row.get("ts_code"))
        if code and code not in seen:
            seen.add(code)
            out.append(code)
    return out


def _target_symbols(
    *,
    portfolio_id: int | None,
    account_id: int | None,
    family_id: int | None,
    user_id: int | None,
    ts_codes: list[str] | None,
    limit: int,
) -> list[str]:
    raw = list(ts_codes or [])
    if not raw:
        if user_id is not None and portfolio_id is None:
            raw.extend(account_workspace_service.list_position_ts_codes(int(user_id), account_id))
            raw.extend(list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id))
        elif portfolio_id is not None:
            raise ValueError("legacy portfolio_id historical signal backfill is retired; use account_id")
    out: list[str] = []
    seen: set[str] = set()
    for value in raw:
        code = _normalize_ts_code(value)
        if code and code not in seen:
            seen.add(code)
            out.append(code)
        if len(out) >= limit:
            break
    return out


def _historical_dragon_tiger_items(*, days: int, limit: int) -> list[NewsItem]:
    result = fetch_dragon_tiger(days_back=days, page_size=max(limit, 50), prefer_cache=True)
    items: list[NewsItem] = []
    for row in (result.get("items") or [])[:limit]:
        ts_code = _normalize_ts_code(row.get("ts_code"))
        if not ts_code:
            continue
        net_buy = _to_float(row.get("net_buy_amt"))
        # 修复车C DF-3(同 signal_event 口径):缺 trade_date 跳行(盖 now=新鲜度造假·历史研究尤甚);
        # 净额缺失不造方向,文案显式标缺失
        trade_dt = _parse_datetime(row.get("trade_date"))
        if trade_dt is None:
            continue
        trade_date = trade_dt.strftime("%Y-%m-%d")
        headline = (
            "龙虎榜上榜(净额缺失)"
            if net_buy is None
            else f"龙虎榜资金{'净买入' if net_buy >= 0 else '净卖出'} {_format_amount_abs(net_buy)}"
        )
        name = row.get("name") or ts_code
        summary = "；".join(
            [
                f"上榜原因：{row.get('reason') or '-'}",
                f"涨跌幅：{_format_pct(_to_float(row.get('pct_chg')))}",
                f"龙虎榜净额：{_format_amount(net_buy)}",
                f"买入额：{_format_amount(_to_float(row.get('buy_amt')))}",
                f"卖出额：{_format_amount(_to_float(row.get('sell_amt')))}",
            ]
        )
        items.append(
            NewsItem(
                title=f"{trade_date} {name}{headline}",
                summary=summary,
                content=summary,
                source="dragon_tiger",
                url=f"dragon_tiger:{ts_code}:{trade_date}:{round(net_buy or 0, 2)}",
                published_at=trade_dt,
                related_ts_codes=ts_code,
                sentiment=_sentiment_from_number(net_buy),
                impact_level=_impact_from_abs(
                    net_buy,
                    high_threshold=thresholds.DRAGON_TIGER_NET_BUY_HIGH,
                    medium_threshold=thresholds.DRAGON_TIGER_NET_BUY_MEDIUM,
                ),
                news_type="stock",
            )
        )
    return items


def _moneyflow_items(ts_code: str, rows: list[dict[str, Any]], *, limit_per_symbol: int) -> list[NewsItem]:
    name = _stock_name(ts_code) or ts_code
    items: list[NewsItem] = []
    rows = sorted(rows, key=lambda r: str(r.get("trade_date") or ""), reverse=True)
    for row in rows[:limit_per_symbol]:
        trade_dt = _to_date(row.get("trade_date"))
        if trade_dt is None:
            continue
        net = _to_float(row.get("net_mf_amount"))
        if net is None:
            buy = sum(_to_float(row.get(k)) or 0 for k in ("buy_lg_amount", "buy_elg_amount"))
            sell = sum(_to_float(row.get(k)) or 0 for k in ("sell_lg_amount", "sell_elg_amount"))
            net = buy - sell
        if net is None:
            continue
        # ts_stock_fund_flows stores canonical CNY after ingestion normalization.
        direction = "净流入" if net >= 0 else "净流出"
        summary = "；".join(
            [
                f"日度资金流：主力资金{direction} {_format_amount_abs(net)}",
                f"大单买入：{_format_amount(_to_float(row.get('buy_lg_amount')))}",
                f"大单卖出：{_format_amount(_to_float(row.get('sell_lg_amount')))}",
                f"超大单买入：{_format_amount(_to_float(row.get('buy_elg_amount')))}",
                f"超大单卖出：{_format_amount(_to_float(row.get('sell_elg_amount')))}",
            ]
        )
        items.append(
            NewsItem(
                title=f"{trade_dt.isoformat()} {name}主力资金{direction} {_format_amount_abs(net)}",
                summary=summary,
                content=summary,
                source="eastmoney_fund_flow",
                url=f"moneyflow:{ts_code}:{trade_dt.isoformat()}:{round(net, 2)}",
                published_at=datetime.combine(trade_dt, datetime.min.time()),
                related_ts_codes=ts_code,
                sentiment=_sentiment_from_number(net),
                impact_level=_impact_from_abs(
                    net,
                    high_threshold=thresholds.STOCK_FUND_FLOW_MAIN_NET_HIGH,
                    medium_threshold=thresholds.STOCK_FUND_FLOW_MAIN_NET_MEDIUM,
                ),
                news_type="stock",
            )
        )
    return items


def _standard_daily_fund_flow_items(ts_code: str, result: dict[str, Any], *, limit_per_symbol: int) -> list[NewsItem]:
    name = _stock_name(ts_code) or ts_code
    items: list[NewsItem] = []
    provider = str(result.get("provider") or "unknown")
    frequency = str(result.get("frequency") or "daily")
    source_quality = str(result.get("source_quality") or "")
    points = sorted(result.get("points") or [], key=lambda r: str(r.get("trade_date") or r.get("time") or ""), reverse=True)
    for point in points[:limit_per_symbol]:
        trade_dt = _to_date(point.get("trade_date") or point.get("time"))
        if trade_dt is None:
            continue
        main_net = _to_float(point.get("main_net"))
        if main_net is None:
            continue
        direction = "净流入" if main_net >= 0 else "净流出"
        summary = "；".join(
            [
                f"来源：{provider}",
                f"频率：{frequency}",
                f"质量：{source_quality}",
                f"日级资金流：主力资金{direction} {_format_amount_abs(main_net)}",
                f"净额：{_format_amount(_to_float(point.get('net_mf_amount')))}",
                f"小单净额：{_format_amount(_to_float(point.get('small_net')))}",
                f"中单净额：{_format_amount(_to_float(point.get('medium_net')))}",
                f"大单净额：{_format_amount(_to_float(point.get('big_net')))}",
                f"超大单净额：{_format_amount(_to_float(point.get('super_big_net')))}",
                f"大单买入：{_format_amount(_to_float(point.get('buy_lg_amount')))}",
                f"大单卖出：{_format_amount(_to_float(point.get('sell_lg_amount')))}",
                f"超大单买入：{_format_amount(_to_float(point.get('buy_elg_amount')))}",
                f"超大单卖出：{_format_amount(_to_float(point.get('sell_elg_amount')))}",
            ]
        )
        items.append(
            NewsItem(
                title=f"{trade_dt.isoformat()} {name}主力资金{direction} {_format_amount_abs(main_net)}",
                summary=summary,
                content=summary,
                source="eastmoney_fund_flow",
                url=f"fund_flow:{provider}:{ts_code}:{trade_dt.isoformat()}:{round(main_net, 2)}",
                published_at=datetime.combine(trade_dt, datetime.min.time()),
                related_ts_codes=ts_code,
                sentiment=_sentiment_from_number(main_net),
                impact_level=_impact_from_abs(
                    main_net,
                    high_threshold=thresholds.STOCK_FUND_FLOW_MAIN_NET_HIGH,
                    medium_threshold=thresholds.STOCK_FUND_FLOW_MAIN_NET_MEDIUM,
                ),
                news_type="stock",
            )
        )
    return items


def _stock_name(ts_code: str) -> str | None:
    return stock_name_pg(ts_code)


def _parse_datetime(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        pass
    for candidate, fmt in ((text[:10], "%Y-%m-%d"), (text[:10], "%Y/%m/%d"), (text[:8], "%Y%m%d")):
        try:
            return datetime.strptime(candidate, fmt)
        except ValueError:
            continue
    return None


def _to_date(value: object) -> date | None:
    parsed = _parse_datetime(value)
    return parsed.date() if parsed else None


def _format_pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:+.2f}%"
