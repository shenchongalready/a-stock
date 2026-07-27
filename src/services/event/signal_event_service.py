from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable

from src.services.shared.ts_code import code_to_ts_code
from src.config import signal_thresholds as thresholds
from src.services.market.dragon_tiger_market_service import fetch_dragon_tiger, fetch_industry_fund_flow
from src.services.providers.eastmoney_capital_layer_service import fetch_capital_layer_snapshot
from src.services.market.fund_flow_unified_service import fetch_realtime_fund_flow
from src.services.news_service import NewsItem, save_news_item
from src.services.providers.ths_hot_service import fetch_hot_stocks
from src.services.ops.watchlist_service import list_watchlist_ts_codes
from src.services.account import account_workspace_service
from src.utils.coercion import to_float_loose_dash as _to_float


def sync_market_signal_events(
    *,
    include_hot: bool = True,
    include_dragon_tiger: bool = True,
    include_industry_fund_flow: bool = True,
    include_stock_fund_flow: bool = True,
    include_capital_layer: bool = True,
    ts_codes: list[str] | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    family_id: int | None = None,
    user_id: int | None = None,
    limit: int = 20,
    checkpoint: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    check = checkpoint or (lambda _stage: None)
    items: list[NewsItem] = []
    errors: list[dict[str, Any]] = []

    if include_hot:
        try:
            items.extend(_hot_signal_items(limit=limit))
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": "ths_hot", "error": str(exc)[:200]})

    if include_dragon_tiger:
        try:
            items.extend(_dragon_tiger_signal_items(limit=limit))
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": "dragon_tiger", "error": str(exc)[:200]})

    if include_industry_fund_flow:
        try:
            items.extend(_industry_fund_flow_signal_items(limit=limit))
        except Exception as exc:  # noqa: BLE001
            errors.append({"source": "industry_fund_flow", "error": str(exc)[:200]})

    targets = _target_ts_codes(
        ts_codes=ts_codes,
        account_id=account_id,
        portfolio_id=portfolio_id,
        family_id=family_id,
        user_id=user_id,
        limit=limit,
    )
    if include_stock_fund_flow:
        for code in targets:
            try:
                item = _stock_fund_flow_signal_item(code)
                if item:
                    items.append(item)
            except Exception as exc:  # noqa: BLE001
                errors.append({"source": "eastmoney_fund_flow", "ts_code": code, "error": str(exc)[:200]})

    if include_capital_layer:
        for code in targets:
            try:
                items.extend(_capital_layer_signal_items(code))
            except Exception as exc:  # noqa: BLE001
                errors.append({"source": "eastmoney_capital_layer", "ts_code": code, "error": str(exc)[:200]})

    inserted = 0
    skipped = 0
    created_events = 0
    created_impacts = 0
    for item in items:
        check("event_workflow.market_signals.before_item_persist")
        result = save_news_item(item)
        if result.get("inserted"):
            inserted += 1
            event_result = result.get("event_result") or {}
            events = event_result.get("events") or {}
            impacts = event_result.get("impacts") or {}
            created_events += int(events.get("created") or 0)
            created_impacts += int(impacts.get("created") or 0)
        else:
            skipped += 1
        check("event_workflow.market_signals.after_item_persist")

    return {
        "fetched": len(items),
        "inserted": inserted,
        "skipped": skipped,
        "events_created": created_events,
        "impacts_created": created_impacts,
        "errors": errors,
    }


def _hot_signal_items(*, limit: int) -> list[NewsItem]:
    rows = fetch_hot_stocks(hot_type="hour", list_type="normal", limit=max(limit, 30))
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
        summary_parts = [
            f"热榜排名：{order or '-'}",
            f"涨跌幅：{_format_pct(pct)}",
        ]
        if row.get("popularity_tag"):
            summary_parts.append(f"热度：{row.get('popularity_tag')}")
        if concepts:
            summary_parts.append(f"相关概念：{'、'.join(str(x) for x in concepts[:5])}")
        if row.get("analyse_title"):
            summary_parts.append(f"原因：{row.get('analyse_title')}")
        summary = "；".join(summary_parts)
        items.append(
            NewsItem(
                title=f"{today} {name}进入同花顺热榜，排名第 {order or '-'}",
                summary=summary,
                content=row.get("analyse") or summary,
                source="ths_hot",
                url=None,
                published_at=now,
                related_ts_codes=ts_code,
                related_industries=",".join(concepts) if concepts else None,
                sentiment=_sentiment_from_number(pct),
                impact_level=_impact_from_pct(
                    pct,
                    high_threshold=thresholds.HOT_PCT_CHANGE_HIGH,
                    medium_threshold=thresholds.HOT_PCT_CHANGE_MEDIUM,
                ),
                news_type="stock",
            )
        )
    return items


def _dragon_tiger_signal_items(*, limit: int) -> list[NewsItem]:
    result = fetch_dragon_tiger(days_back=5, page_size=max(limit, 30))
    items: list[NewsItem] = []
    for row in (result.get("items") or [])[:limit]:
        ts_code = _normalize_ts_code(row.get("ts_code"))
        if not ts_code:
            continue
        net_buy = _to_float(row.get("net_buy_amt"))
        # 修复车C DF-3:缺 trade_date 跳行(盖 now = 新鲜度造假·历史榜单冒充今日信号);
        # 净额缺失不造方向(缺失≠净买入),文案显式标缺失
        trade_dt = _parse_datetime(row.get("trade_date"))
        if trade_dt is None:
            continue
        trade_date = trade_dt.strftime("%Y-%m-%d")
        headline = (
            "龙虎榜上榜(净额缺失)"
            if net_buy is None
            else f"龙虎榜资金{'净买入' if net_buy >= 0 else '净卖出'} {_format_amount_abs(net_buy)}"
        )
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
                title=f"{trade_date} {row.get('name') or ts_code}{headline}",
                summary=summary,
                content=summary,
                source="dragon_tiger",
                url=None,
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


def _industry_fund_flow_signal_items(*, limit: int) -> list[NewsItem]:
    result = fetch_industry_fund_flow(page_size=max(limit, 30))
    source_quality = str(result.get("source_quality") or "").strip().lower()
    if source_quality not in {"live", "degraded_semantics"}:
        return []
    source_dt = _parse_source_datetime(result.get("fetched_at"))
    if source_dt is None:
        return []
    source_date = source_dt.strftime("%Y-%m-%d")
    items: list[NewsItem] = []
    for row in (result.get("items") or [])[:limit]:
        industry = row.get("name")
        if not industry:
            continue
        main_net = _to_float(row.get("main_net_amt"))
        main_pct = _to_float(row.get("main_net_pct"))
        # 修复车C DF-3:金额缺失不造「净流入」——方向取真实带符号值(净额缺时净占比符号=同一方向事实),
        # 两者全缺则文案显式标缺失
        signed_flow = main_net if main_net is not None else main_pct
        if signed_flow is None:
            metric_text = "主力资金数据缺失"
        else:
            direction = "净流入" if signed_flow >= 0 else "净流出"
            metric_text = f"主力资金{direction}，净占比 {_format_pct(main_pct)}" if main_pct is not None else f"主力资金{direction} {_format_amount_abs(main_net)}"
        summary_parts = [f"行业：{industry}", f"主力净额：{_format_amount(main_net)}"]
        if main_pct is not None:
            summary_parts.append(f"主力净占比：{_format_pct(main_pct)}")
        pct_chg = _to_float(row.get("pct_chg"))
        if pct_chg is not None:
            summary_parts.append(f"板块涨跌幅：{_format_pct(pct_chg)}")
        super_big = _to_float(row.get("super_big_net"))
        if super_big is not None:
            summary_parts.append(f"超大单净额：{_format_amount(super_big)}")
        if row.get("leader_name"):
            summary_parts.append(f"领涨股：{row.get('leader_name')}")
        summary = "；".join(summary_parts)
        items.append(
            NewsItem(
                title=f"{source_date} {industry}{metric_text}",
                summary=summary,
                content=summary,
                source="industry_fund_flow",
                url=None,
                published_at=source_dt,
                related_industries=str(industry),
                sentiment=_sentiment_from_number(main_net),
                impact_level=_impact_from_abs(
                    main_net,
                    high_threshold=thresholds.INDUSTRY_FUND_FLOW_MAIN_NET_HIGH,
                    medium_threshold=thresholds.INDUSTRY_FUND_FLOW_MAIN_NET_MEDIUM,
                ),
                news_type="stock",
            )
        )
    return items


def _stock_fund_flow_signal_item(ts_code: str) -> NewsItem | None:
    result = fetch_realtime_fund_flow(ts_code, klt=1, limit=0)
    latest = result.get("latest") or {}
    main_net = _to_float(latest.get("main_net"))
    if main_net is None:
        main_net = _to_float(result.get("main_net_sum"))
    if main_net is None:
        return None
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    name = result.get("name") or ts_code
    direction = "净流入" if main_net >= 0 else "净流出"
    summary_parts = [
        f"来源：{result.get('provider') or 'eastmoney'}",
        f"频率：{result.get('frequency') or 'realtime_minute'}",
        f"主力净额：{_format_amount(main_net)}",
        f"大单净额：{_format_amount(_to_float(latest.get('big_net')))}",
        f"超大单净额：{_format_amount(_to_float(latest.get('super_big_net')))}",
    ]
    if latest.get("time"):
        summary_parts.append(f"时间：{latest.get('time')}")
    summary = "；".join(summary_parts)
    return NewsItem(
        title=f"{today} {name}主力资金{direction} {_format_amount_abs(main_net)}",
        summary=summary,
        content=summary,
        source="eastmoney_fund_flow",
        url=None,
        published_at=now,
        related_ts_codes=ts_code,
        sentiment=_sentiment_from_number(main_net),
        impact_level=_impact_from_abs(
            main_net,
            high_threshold=thresholds.STOCK_FUND_FLOW_MAIN_NET_HIGH,
            medium_threshold=thresholds.STOCK_FUND_FLOW_MAIN_NET_MEDIUM,
        ),
        news_type="stock",
    )


def _capital_layer_signal_items(ts_code: str) -> list[NewsItem]:
    snapshot = fetch_capital_layer_snapshot(ts_code)
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    items: list[NewsItem] = []
    name = ts_code

    margin = (snapshot.get("margin_trading") or {}).get("latest") or {}
    margin_change = _to_float((snapshot.get("margin_trading") or {}).get("latest_balance_change_pct"))
    margin_balance = _to_float(margin.get("rzrqye"))
    margin_dt = _parse_source_datetime(margin.get("trade_date"))
    if (
        margin_dt is not None
        and margin_balance is not None
        and margin_change is not None
        and abs(margin_change) >= thresholds.MARGIN_BALANCE_CHANGE_EMIT_MIN
    ):
        margin_date = margin_dt.strftime("%Y-%m-%d")
        direction = "增加" if margin_change > 0 else "减少"
        summary = (
            f"信号=融资融券余额；交易日={margin.get('trade_date')}；余额={_format_amount(margin_balance)}；"
            f"变化={_format_pct(margin_change)}；融资买入额={_format_amount(_to_float(margin.get('rzmre')))}；融券余额={margin.get('rqye')}"
        )
        items.append(
            NewsItem(
                title=f"{margin_date} {name}融资融券余额{direction} {round(margin_change, 2)}%",
                summary=summary,
                content=summary,
                source="eastmoney_capital_layer",
                url=None,
                published_at=margin_dt,
                related_ts_codes=ts_code,
                sentiment=_sentiment_from_number(margin_change),
                impact_level=_impact_from_pct(
                    margin_change,
                    high_threshold=thresholds.MARGIN_BALANCE_CHANGE_HIGH,
                    medium_threshold=thresholds.MARGIN_BALANCE_CHANGE_MEDIUM,
                ),
                news_type="stock",
            )
        )

    holder = (snapshot.get("holder_num") or {}).get("latest") or {}
    holder_change = _to_float(holder.get("holder_num_change_pct"))
    holder_dt = _parse_source_datetime(holder.get("end_date"))
    if (
        holder_dt is not None
        and holder.get("holder_num") is not None
        and holder_change is not None
        and abs(holder_change) >= thresholds.HOLDER_COUNT_CHANGE_EMIT_MIN
    ):
        holder_date = holder_dt.strftime("%Y-%m-%d")
        direction = "增加" if holder_change > 0 else "减少"
        sentiment = "NEGATIVE" if holder_change > 0 else "POSITIVE"
        summary = (
            f"信号=股东户数；截止日={holder.get('end_date')}；户数={holder.get('holder_num')}；"
            f"变化={_format_pct(holder_change)}；户均持股={holder.get('avg_hold_num')}"
        )
        items.append(
            NewsItem(
                title=f"{holder_date} {name}股东户数{direction} {round(holder_change, 2)}%",
                summary=summary,
                content=summary,
                source="eastmoney_capital_layer",
                url=None,
                published_at=holder_dt,
                related_ts_codes=ts_code,
                sentiment=sentiment,
                impact_level=_impact_from_pct(
                    holder_change,
                    high_threshold=thresholds.HOLDER_COUNT_CHANGE_HIGH,
                    medium_threshold=thresholds.HOLDER_COUNT_CHANGE_MEDIUM,
                ),
                news_type="stock",
            )
        )

    unlock_summary = (snapshot.get("unlock_warnings") or {}).get("summary") or {}
    unlock_count = int(unlock_summary.get("upcoming_count") or 0)
    unlock_cap = _to_float(unlock_summary.get("upcoming_market_cap"))
    if unlock_count > 0:
        summary = f"信号=限售解禁压力；未来解禁次数={unlock_count}；下一解禁日={unlock_summary.get('next_free_date')}；解禁市值={_format_amount(unlock_cap)}"
        items.append(
            NewsItem(
                title=f"{today} {name}存在未来解禁压力，共 {unlock_count} 次",
                summary=summary,
                content=summary,
                source="eastmoney_capital_layer",
                url=None,
                published_at=now,
                related_ts_codes=ts_code,
                sentiment="NEGATIVE",
                impact_level="HIGH" if (unlock_cap or 0) >= thresholds.UNLOCK_MARKET_CAP_HIGH else "MEDIUM",
                news_type="stock",
            )
        )

    block_summary = (snapshot.get("block_trades") or {}).get("summary") or {}
    block_count = int(block_summary.get("count") or 0)
    block_amount = _to_float(block_summary.get("amount_total"))
    if block_count > 0:
        discount_count = int(block_summary.get("discount_count") or 0)
        summary = f"信号=大宗交易；笔数={block_count}；合计金额={_format_amount(block_amount)}；折价成交笔数={discount_count}"
        items.append(
            NewsItem(
                title=f"{today} {name}大宗交易 {block_count} 笔",
                summary=summary,
                content=summary,
                source="eastmoney_capital_layer",
                url=None,
                published_at=now,
                related_ts_codes=ts_code,
                sentiment="NEGATIVE" if discount_count > 0 else "NEUTRAL",
                impact_level=_impact_from_abs(
                    block_amount,
                    high_threshold=thresholds.BLOCK_TRADE_AMOUNT_HIGH,
                    medium_threshold=thresholds.BLOCK_TRADE_AMOUNT_MEDIUM,
                ),
                news_type="stock",
            )
        )

    dividend_history = snapshot.get("dividend_history") or {}
    dividend_summary = dividend_history.get("summary") or {}
    dividend_source = _first_cash_dividend_source(dividend_history.get("items"))
    if dividend_source is not None:
        latest_dividend, dividend_dt = dividend_source
        dividend_date = dividend_dt.strftime("%Y-%m-%d")
        summary = f"信号=分红历史；现金分红次数={dividend_summary.get('cash_dividend_count')}；最近现金分红={latest_dividend}"
        items.append(
            NewsItem(
                title=f"{dividend_date} {name}具备现金分红记录，最近分红 {round(latest_dividend, 4)}",
                summary=summary,
                content=summary,
                source="eastmoney_capital_layer",
                url=None,
                published_at=dividend_dt,
                related_ts_codes=ts_code,
                sentiment="POSITIVE",
                impact_level="LOW",
                news_type="stock",
            )
        )

    return items


def _target_ts_codes(
    *,
    ts_codes: list[str] | None,
    account_id: int | None,
    portfolio_id: int | None,
    family_id: int | None = None,
    user_id: int | None = None,
    limit: int,
) -> list[str]:
    raw = list(ts_codes or [])
    if not ts_codes:
        if user_id is not None:
            raw.extend(account_workspace_service.list_position_ts_codes(int(user_id), account_id))
            raw.extend(list_watchlist_ts_codes(user_id=int(user_id), account_id=account_id))
        elif portfolio_id is not None:
            raise ValueError("legacy portfolio_id market signal scope is retired; use account_id")
    seen: set[str] = set()
    out: list[str] = []
    for code in raw:
        normalized = _normalize_ts_code(code)
        if normalized and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
        if len(out) >= limit:
            break
    return out


def _normalize_ts_code(value: object) -> str | None:
    if not value:
        return None
    text = str(value).strip().upper()
    if not text:
        return None
    if "." in text:
        symbol, suffix = text.split(".", 1)
        if suffix in {"SH", "SZ", "BJ"} and len(symbol) == 6:
            return f"{symbol}.{suffix}"
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) != 6:
        return None
    return code_to_ts_code(digits)  # ST-2:委托 shared(修盲 9→SH 误吞 920·4/8 全段 BJ)


def _sentiment_from_number(value: float | None) -> str | None:
    if value is None:
        return None  # 修复车C DF-3:缺值≠中性——置 None(NewsItem 字段可空),不造 NEUTRAL
    if value > 0:
        return "POSITIVE"
    if value < 0:
        return "NEGATIVE"
    return "NEUTRAL"


def _impact_from_pct(value: float | None, *, high_threshold: float, medium_threshold: float) -> str:
    if value is None:
        return None  # DF-3:缺值≠低影响——置 None,不造 LOW
    abs_value = abs(value)
    if abs_value >= high_threshold:
        return "HIGH"
    if abs_value >= medium_threshold:
        return "MEDIUM"
    return "LOW"


def _impact_from_abs(value: float | None, *, high_threshold: float, medium_threshold: float) -> str | None:
    if value is None:
        return None  # DF-3:缺值≠低影响——置 None,不造 LOW
    abs_value = abs(value)
    if abs_value >= high_threshold:
        return "HIGH"
    if abs_value >= medium_threshold:
        return "MEDIUM"
    return "LOW"


def _parse_datetime(value: object) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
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


def _parse_source_datetime(value: object) -> datetime | None:
    """Strictly parse a source-owned date/timestamp without execution-time fallback."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
    except ValueError:
        pass
    for fmt in ("%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _first_cash_dividend_source(items: object) -> tuple[float, datetime] | None:
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict):
            continue
        cash_dividend = _to_float(item.get("cash_dividend"))
        if cash_dividend is None or cash_dividend <= 0:
            continue
        ex_dividend_value = item.get("ex_dividend_date")
        if ex_dividend_value is not None and str(ex_dividend_value).strip():
            source_dt = _parse_source_datetime(ex_dividend_value)
        else:
            source_dt = _parse_source_datetime(item.get("report_date"))
        if source_dt is not None:
            return cash_dividend, source_dt
    return None


def _format_amount(value: float | None) -> str:
    """Format a canonical CNY amount (all fund-flow ingestion is normalized to yuan)."""
    if value is None:
        return "-"
    sign = "-" if value < 0 else ""
    abs_value = abs(value)
    if abs_value >= 100_000_000:
        return f"{sign}{abs_value / 100_000_000:.2f}亿元"
    if abs_value >= 10_000:
        return f"{sign}{abs_value / 10_000:.2f}万元"
    return f"{value:.2f}元"


def _format_amount_abs(value: float | None) -> str:
    if value is None:
        return "-"
    return _format_amount(abs(value))


def _format_pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:+.2f}%"
