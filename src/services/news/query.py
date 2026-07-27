"""News service internals split from src.services.news_service.

Pure move for NEWS-SPLIT-001; keep function bodies behavior-compatible.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from src.domain.news_event import NewsArticle
from src.infrastructure.postgres import fetch_all
from src.services.news.enrich import KEYWORD_RULE_INFERENCE_EVIDENCE, KEYWORD_RULE_INFERENCE_METHOD
from src.services.news.store import _compatible_postgres_news_row

logger = logging.getLogger(__name__)

# ============================================================================
# 查询接口（保留 + 增加 news_type 过滤）
# ============================================================================


def attach_visible_evidence_refs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    news_ids: list[int] = []
    for row in rows:
        news_id = row.get("postgres_news_id") or row.get("pg_news_id") or row.get("id")
        if news_id is not None:
            news_ids.append(int(news_id))
    if not news_ids:
        return rows
    try:
        from src.services.providers.object_storage_service import list_visible_news_object_refs_for_news_ids

        refs_by_news = list_visible_news_object_refs_for_news_ids(news_ids)
    except Exception:
        logger.warning("failed to attach visible evidence refs news_ids=%s", news_ids, exc_info=True)
        refs_by_news = {}
    output: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        news_id = item.get("postgres_news_id") or item.get("pg_news_id") or item.get("id")
        item["evidence_refs"] = refs_by_news.get(int(news_id), []) if news_id is not None else []
        output.append(item)
    return output


def _attach_keyword_rule_inference(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        has_keyword_fields = bool(item.get("sentiment") or item.get("impact_level"))
        if has_keyword_fields and not item.get("inference_method"):
            item["inference_method"] = KEYWORD_RULE_INFERENCE_METHOD
            item["inference_evidence"] = KEYWORD_RULE_INFERENCE_EVIDENCE
        if item.get("sentiment") and not item.get("sentiment_inference_method"):
            item["sentiment_inference_method"] = item.get("inference_method") or KEYWORD_RULE_INFERENCE_METHOD
        if item.get("impact_level") and not item.get("impact_level_inference_method"):
            item["impact_level_inference_method"] = item.get("inference_method") or KEYWORD_RULE_INFERENCE_METHOD
        output.append(item)
    return output


def list_news(
    limit: int = 50,
    source: str | None = None,
    sentiment: str | None = None,
    impact_level: str | None = None,
    news_type: str | None = None,
    ts_code: str | None = None,
    theme: str | None = None,
    match_method: str | None = None,
) -> list[dict[str, Any]]:
    from src.services.news.news_theme_service import enrich_news_theme_fields, list_news_by_theme

    if match_method and theme:
        # K45-F2(修复车·裁定=组合 400):theme 专用路径不收 match_method——原条件静默吞参,
        # 把「定向流子集」查询伪装成 theme 全集返回;显式拒绝(路由转 400),组合支持留裁
        raise ValueError("theme 与 match_method 暂不支持组合过滤,请去掉其一")
    # K-5(A-3·加法):match_method 过滤走专用路径(news_stock_links.match_method·如 targeted_fetch 定向流);
    # 不传 → 下方全部旧路径原样(守现有 list_news 语义零破)。
    if match_method and not theme:
        from src.services.news.news_relation_service import MATCHED_STOCKS_SUBQUERY

        where = ["COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'"]
        params: dict[str, Any] = {"limit": int(limit), "match_method": str(match_method).strip()}
        link_conds = ["sl.news_id = a.id", "sl.match_method = :match_method"]
        if ts_code:
            link_conds.append("sl.ts_code = :ts_code")
            params["ts_code"] = ts_code.strip().upper()
        where.append(f"EXISTS (SELECT 1 FROM news_stock_links sl WHERE {' AND '.join(link_conds)})")
        if source:
            where.append("a.source = :source")
            params["source"] = source
        if sentiment:
            where.append("a.sentiment = :sentiment")
            params["sentiment"] = sentiment
        if impact_level:
            where.append("a.impact_level = :impact_level")
            params["impact_level"] = impact_level
        if news_type:
            where.append("a.news_type = :news_type")
            params["news_type"] = news_type
        # NEWS-LINK-PROJECT:match_method 只 gate 哪些 news 出现(上方 EXISTS 门);
        # matched_stocks 列该 news **全部**链(show all links·不按 match_method 裁剪·FE-7 溯源全档)
        rows = fetch_all(
            f"""
            SELECT a.*, {MATCHED_STOCKS_SUBQUERY}
            FROM news_articles a
            WHERE {" AND ".join(where)}
            ORDER BY COALESCE(a.published_at, a.created_at) DESC
            LIMIT :limit
            """,
            params,
        )
        items = [dict(r) for r in rows]
        for item in items:
            item["matched_stocks"] = item.get("matched_stocks") or []  # 钉一:恒数组
        return attach_visible_evidence_refs(_attach_keyword_rule_inference(items))

    if theme:
        return attach_visible_evidence_refs(
            _attach_keyword_rule_inference(
                list_news_by_theme(
                    theme_slug=theme,
                    limit=limit,
                    source=source,
                    sentiment=sentiment,
                    impact_level=impact_level,
                    news_type=news_type,
                    ts_code=ts_code,
                )
            )
        )
    if ts_code:
        try:
            from src.services.news.news_relation_service import list_news_by_stock_links, news_stock_links_ready

            if news_stock_links_ready():
                rows = [
                    _normalize_market_signal_display(row)
                    for row in list_news_by_stock_links(
                        [ts_code],
                        limit=limit,
                        source=source,
                        sentiment=sentiment,
                        impact_level=impact_level,
                        news_type=news_type,
                    )
                ]
                return attach_visible_evidence_refs(_attach_keyword_rule_inference(enrich_news_theme_fields(rows)))
        except Exception:
            logger.warning(
                "failed to list news by stock links ts_code=%s source=%s sentiment=%s impact_level=%s news_type=%s",
                ts_code,
                source,
                sentiment,
                impact_level,
                news_type,
                exc_info=True,
            )
            pass
    else:
        try:
            from src.services.news.news_relation_service import list_news_articles, news_stock_links_ready

            if news_stock_links_ready():
                rows = [
                    _normalize_market_signal_display(row)
                    for row in list_news_articles(
                        limit=limit,
                        source=source,
                        sentiment=sentiment,
                        impact_level=impact_level,
                        news_type=news_type,
                    )
                ]
                return attach_visible_evidence_refs(_attach_keyword_rule_inference(enrich_news_theme_fields(rows)))
        except Exception:
            logger.warning(
                "failed to list normalized news articles source=%s sentiment=%s impact_level=%s news_type=%s",
                source,
                sentiment,
                impact_level,
                news_type,
                exc_info=True,
            )
            pass

    where: list[str] = ["COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'"]
    params: dict[str, Any] = {"limit": int(limit)}
    if source:
        where.append("a.source = :source")
        params["source"] = source
    if sentiment:
        where.append("a.sentiment = :sentiment")
        params["sentiment"] = sentiment
    if impact_level:
        where.append("a.impact_level = :impact_level")
        params["impact_level"] = impact_level
    if news_type:
        where.append("a.news_type = :news_type")
        params["news_type"] = news_type
    if ts_code:
        where.append("EXISTS (SELECT 1 FROM news_stock_links sl WHERE sl.news_id = a.id AND sl.ts_code = :ts_code)")
        params["ts_code"] = ts_code.strip().upper()
    from src.services.news.news_relation_service import MATCHED_STOCKS_SUBQUERY

    rows = fetch_all(
        f"""
        SELECT a.*, {MATCHED_STOCKS_SUBQUERY}
        FROM news_articles a
        WHERE {" AND ".join(where)}
        ORDER BY COALESCE(a.published_at, a.created_at) DESC
        LIMIT :limit
        """,
        params,
    )
    # DM news/event: a.* base row via typed NewsArticle (dynamic WHERE stays here, so
    # the entity is parsed inline rather than via a fixed repo method); to_dict() == dict(row).
    # NEWS-LINK-PROJECT:typed 实体只保固定字段·matched_stocks 列会被 to_dict() 吞 → 从原 row 补回(钉一恒数组)
    normalized = []
    for row in rows:
        item = _normalize_market_signal_display(_compatible_postgres_news_row(NewsArticle.from_row(row).to_dict()))
        item["matched_stocks"] = row.get("matched_stocks") or []
        normalized.append(item)
    return attach_visible_evidence_refs(_attach_keyword_rule_inference(enrich_news_theme_fields(normalized)))


def _normalize_market_signal_display(row: dict[str, Any]) -> dict[str, Any]:
    source = row.get("source")
    if source not in {"industry_fund_flow", "ths_hot", "dragon_tiger", "eastmoney_fund_flow"}:
        return row
    raw_title = str(row.get("title") or "")
    raw_summary = str(row.get("summary") or "")
    legacy_markers = (
        "industry fund flow",
        "entered THS hot list",
        "dragon tiger net buy",
        "stock fund flow",
        "main_net_amt=",
        "main_net_pct=",
        "rank=",
    )
    if not any(marker in raw_title or marker in raw_summary for marker in legacy_markers):
        return row
    out = dict(row)
    # 修复车C DF-3:两时间戳全缺不盖 now(新鲜度造假)——跳过重写、保留原行原文
    published = str(out.get("published_at") or out.get("created_at") or "")[:10]
    if not published:
        return row
    summary_map = _parse_signal_summary(out.get("summary"))
    if source == "industry_fund_flow":
        industry = summary_map.get("industry") or out.get("related_industries") or "行业"
        main_net = _to_float_safe(summary_map.get("main_net_amt"))
        main_pct = _to_float_safe(summary_map.get("main_net_pct"))
        # DF-3:金额缺失不造「净流入」(同 signal_event 口径:净额缺时取净占比符号·全缺标缺失)
        signed_flow = main_net if main_net is not None else main_pct
        if signed_flow is None:
            out["title"] = f"{published} {industry}主力资金数据缺失"
        else:
            direction = "净流入" if signed_flow >= 0 else "净流出"
            if main_pct is not None:
                out["title"] = f"{published} {industry}主力资金{direction}，净占比 {_format_pct_display(main_pct)}"
            else:
                out["title"] = f"{published} {industry}主力资金{direction} {_format_amount_abs_display(main_net)}"
        parts = [f"行业：{industry}", f"主力净额：{_format_amount_display(main_net)}"]
        if main_pct is not None:
            parts.append(f"主力净占比：{_format_pct_display(main_pct)}")
        super_big = _to_float_safe(summary_map.get("super_big_net"))
        if super_big is not None:
            parts.append(f"超大单净额：{_format_amount_display(super_big)}")
        leader = summary_map.get("leader")
        if leader and leader != "None":
            parts.append(f"领涨股：{leader}")
        out["summary"] = "；".join(parts)
    elif source == "ths_hot":
        title = str(out.get("title") or "")
        name_match = re.match(r"\d{4}-\d{2}-\d{2}\s+(.+?)\s+entered THS hot list", title)
        name = name_match.group(1) if name_match else (out.get("related_ts_codes") or "个股")
        rank = summary_map.get("rank") or "-"
        pct = _to_float_safe(summary_map.get("pct_chg"))
        out["title"] = f"{published} {name}进入同花顺热榜，排名第 {rank}"
        parts = [f"热榜排名：{rank}", f"涨跌幅：{_format_pct_display(pct)}"]
        concepts = summary_map.get("concepts")
        if concepts and concepts != "None":
            parts.append(f"相关概念：{concepts.replace(',', '、')}")
        reason = summary_map.get("reason")
        if reason and reason != "None":
            parts.append(f"原因：{reason}")
        out["summary"] = "；".join(parts)
    elif source == "dragon_tiger" and "dragon tiger net buy" in str(out.get("title") or ""):
        title = str(out.get("title") or "")
        name_match = re.match(r"(\d{4}-\d{2}-\d{2})\s+(.+?)\s+dragon tiger", title)
        name = name_match.group(2) if name_match else (out.get("related_ts_codes") or "个股")
        net_buy = _to_float_safe(summary_map.get("net_buy_amt"))
        # DF-3:净额缺失不造「净买入」
        if net_buy is None:
            out["title"] = f"{published} {name}龙虎榜上榜(净额缺失)"
        else:
            direction = "净买入" if net_buy >= 0 else "净卖出"
            out["title"] = f"{published} {name}龙虎榜资金{direction} {_format_amount_abs_display(net_buy)}"
        out["summary"] = "；".join(
            [
                f"上榜原因：{summary_map.get('reason') or '-'}",
                f"龙虎榜净额：{_format_amount_display(net_buy)}",
                f"买入额：{_format_amount_display(_to_float_safe(summary_map.get('buy_amt')))}",
                f"卖出额：{_format_amount_display(_to_float_safe(summary_map.get('sell_amt')))}",
            ]
        )
    elif source == "eastmoney_fund_flow" and "stock fund flow" in str(out.get("title") or ""):
        title = str(out.get("title") or "")
        name_match = re.match(r"\d{4}-\d{2}-\d{2}\s+(.+?)\s+stock fund flow", title)
        name = name_match.group(1) if name_match else (out.get("related_ts_codes") or "个股")
        main_net = _to_float_safe(summary_map.get("main_net"))
        # DF-3:金额缺失不造「净流入」
        if main_net is None:
            out["title"] = f"{published} {name}主力资金数据缺失"
        else:
            direction = "净流入" if main_net >= 0 else "净流出"
            out["title"] = f"{published} {name}主力资金{direction} {_format_amount_abs_display(main_net)}"
        out["summary"] = "；".join(
            [
                f"主力净额：{_format_amount_display(main_net)}",
                f"大单净额：{_format_amount_display(_to_float_safe(summary_map.get('big_net')))}",
                f"超大单净额：{_format_amount_display(_to_float_safe(summary_map.get('super_big_net')))}",
            ]
        )
    return out


def _parse_signal_summary(summary: object) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in str(summary or "").split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def _to_float_safe(value: object) -> float | None:
    if value in (None, "", "None", "-", "null"):
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _format_amount_display(value: float | None) -> str:
    """Format a canonical CNY amount."""
    if value is None:
        return "-"
    sign = "-" if value < 0 else ""
    abs_value = abs(value)
    if abs_value >= 100_000_000:
        return f"{sign}{abs_value / 100_000_000:.2f}亿元"
    if abs_value >= 10_000:
        return f"{sign}{abs_value / 10_000:.2f}万元"
    return f"{value:.2f}元"


def _format_amount_abs_display(value: float | None) -> str:
    if value is None:
        return "-"
    return _format_amount_display(abs(value))


def _format_pct_display(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:+.2f}%"


def list_holding_related_news(
    portfolio_id: int | None = None,
    limit: int = 50,
    *,
    ts_codes: list[str] | None = None,
    account_id: int | None = None,
) -> dict[str, Any]:
    target_codes = sorted({str(code).strip().upper() for code in (ts_codes or []) if str(code).strip()})
    if not target_codes and portfolio_id is not None:
        raise ValueError("legacy portfolio_id news scope is retired; use account_id")
    if not target_codes:
        return {"portfolio_id": portfolio_id, "account_id": account_id, "ts_codes": [], "news": []}

    from src.services.news.news_relation_service import list_news_by_stock_links

    related = list_news_by_stock_links(target_codes, limit=limit)
    # K45-F3(修复车):SQL 已投好 matched_ts_codes 与 matched_stocks(K-5 五键·全链)——原覆盖逻辑
    # 按聚合输出里不存在的 item["ts_code"](恒 None)重建,把关联覆盖成恒空、shape 还是三键非契约;
    # 删覆盖直用投影(契约:{ts_code,name,relation_type,match_method,confidence} 恒数组)
    for item in related:
        item["matched_ts_codes"] = [str(code) for code in (item.get("matched_ts_codes") or [])]
        item["matched_stocks"] = item.get("matched_stocks") or []
    return {
        "portfolio_id": portfolio_id,
        "account_id": account_id,
        "ts_codes": target_codes,
        "news": [_normalize_market_signal_display(row) for row in related],
        "source": "postgres_news_stock_links",
    }


__all__ = [
    "attach_visible_evidence_refs",
    "list_news",
    "_normalize_market_signal_display",
    "_parse_signal_summary",
    "_to_float_safe",
    "_format_amount_display",
    "_format_amount_abs_display",
    "_format_pct_display",
    "list_holding_related_news",
]
