from __future__ import annotations

from typing import Any

from sqlalchemy import text

from src.infrastructure.postgres import fetch_all, session_scope


def _dict(row: Any) -> dict[str, Any]:
    return dict(row._mapping if hasattr(row, "_mapping") else row)


# NEWS-LINK-CONFIDENCE-PROJECT-001:matched_stocks 聚合子查询片段(形状单一真相·
# 与本文件主路径 jsonb_agg 同构·三条缺口路径[match_method/theme/空表 fallback]共用)。
# - 恒数组:COALESCE '[]'::jsonb——无链 news 返 [] 非 null(FE zod .array() 非 optional·钉一);
# - show all links:子查询不按 match_method 裁剪(过滤只 gate 哪些 news 出现·溯源列全链);
# - 禁 N+1:单 SQL 内聚合(钉二·禁应用层 per-row 循环查 links)。
# - name 非空(K45 收尾·P-15 裁定):link.stock_name 优先 → stock_metadata 名 → ETF 等无
#   元数据行回退 ts_code(不臆造·五键值全非空)。
# 依赖外层 news_articles 别名为 a。
MATCHED_STOCKS_SUBQUERY = """
            COALESCE(
                (
                    SELECT jsonb_agg(
                        DISTINCT jsonb_build_object(
                            'ts_code', l.ts_code,
                            'name', COALESCE(l.stock_name, sm.name, l.ts_code),
                            'relation_type', l.relation_type,
                            'match_method', l.match_method,
                            'confidence', l.confidence
                        )
                    )
                    FROM news_stock_links l
                    LEFT JOIN stock_metadata sm ON sm.ts_code = l.ts_code
                    WHERE l.news_id = a.id
                ),
                '[]'::jsonb
            ) AS matched_stocks
"""


_NEWS_STOCK_LINKS_READY = False  # 进程级缓存:一旦 true 永久(链接表只增、不会回退空)→ 后续请求零查询


def news_stock_links_ready() -> bool:
    # PERF-AUDIT ⑤c:COUNT(*)>0(每请求全表聚合)→ EXISTS(判存在逐字等价、index/sub-ms)+ 进程缓存。
    global _NEWS_STOCK_LINKS_READY
    if _NEWS_STOCK_LINKS_READY:
        return True
    try:
        with session_scope() as session:
            exists = session.execute(text("SELECT to_regclass('public.news_stock_links')")).scalar_one_or_none()
            if not exists:
                return False
            ready = bool(session.execute(text("SELECT EXISTS(SELECT 1 FROM news_stock_links LIMIT 1)")).scalar_one())
            if ready:
                _NEWS_STOCK_LINKS_READY = True
            return ready
    except Exception:
        return False


def list_news_by_stock_links(
    ts_codes: list[str],
    *,
    limit: int = 50,
    source: str | None = None,
    sentiment: str | None = None,
    impact_level: str | None = None,
    news_type: str | None = None,
) -> list[dict[str, Any]]:
    normalized_codes = sorted({str(code).strip().upper() for code in ts_codes if str(code).strip()})
    if not normalized_codes:
        return []

    where = [
        "l.ts_code = ANY(:ts_codes)",
        "COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'",
    ]
    params: dict[str, Any] = {"ts_codes": normalized_codes, "limit": limit}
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

    # K45-F3(修复车):JOIN l 只做「哪些 news 出现」的门 + 排序权重(MAX 按查询码的链);
    # matched_ts_codes/matched_stocks 改相关子查询列**全部**链(原按 JOIN 过滤行聚合=只投当前股
    # 丢其余链接·P-15/17 坐实 34/100)——契约覆盖不变式:过滤只 gate news、不裁剪 matched_stocks
    rows = fetch_all(
        f"""
        WITH ranked AS (
            SELECT
                a.id,
                a.legacy_news_id,
                a.title,
                a.summary,
                a.content,
                a.source,
                a.url,
                a.published_at,
                a.sentiment,
                a.impact_level,
                a.credibility_score,
                a.news_type,
                a.source_type,
                a.language,
                a.country,
                a.source_confidence,
                a.source_status,
                a.created_at,
                a.updated_at,
                MAX(l.confidence) AS max_link_confidence,
                (
                    SELECT array_agg(DISTINCT l2.ts_code ORDER BY l2.ts_code)
                    FROM news_stock_links l2
                    WHERE l2.news_id = a.id
                ) AS matched_ts_codes,
                {MATCHED_STOCKS_SUBQUERY}
            FROM news_articles a
            JOIN news_stock_links l ON l.news_id = a.id
            WHERE {" AND ".join(where)}
            GROUP BY a.id
        )
        SELECT *
        FROM ranked
        ORDER BY COALESCE(published_at, created_at) DESC,
                 max_link_confidence DESC,
                 id DESC
        LIMIT :limit
        """,
        params,
    )

    output: list[dict[str, Any]] = []
    for row in rows:
        item = _dict(row)
        matched_codes = [str(code) for code in (item.pop("matched_ts_codes", []) or [])]
        item["id"] = item.get("legacy_news_id") or item["id"]
        item["postgres_news_id"] = row["id"]
        item["matched_ts_codes"] = matched_codes
        item["related_ts_codes"] = ",".join(matched_codes)
        item["matched_stocks"] = item.get("matched_stocks") or []
        output.append(item)
    return output


def list_news_articles(
    *,
    limit: int = 50,
    source: str | None = None,
    sentiment: str | None = None,
    impact_level: str | None = None,
    news_type: str | None = None,
) -> list[dict[str, Any]]:
    where = ["COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'"]
    params: dict[str, Any] = {"limit": limit}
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

    # B-P1-1(2026-07-16):原形先对全表 LEFT JOIN×3 + GROUP BY 聚合 ~68.8 万 news 再排序取
    # LIMIT(首页 1.2-3.4s·72 调用累计 227s)→ 先按同过滤+同排序键选出 LIMIT 条 id(page·
    # MATERIALIZED 钉住先选页),再仅对这页做 LATERAL/相关子查询聚合(隔离库证 1-3ms)。
    # 等价锁:①过滤全在 page 内·排序键逐字同(id DESC 全序兜底)→ 页集合与顺序严格等价;
    # ②无链条目 array_remove/COALESCE 后仍空数组(非 null·钉一恒数组);③matched_stocks 改
    # 复用 MATCHED_STOCKS_SUBQUERY(形状单一真相·name 三级兜底同口径;两链接表键列 NOT NULL
    # → 旧 FILTER 只挡 LEFT JOIN 无匹配的 NULL 行·子查询形无此产物·语义等价)。
    rows = fetch_all(
        f"""
        WITH page AS MATERIALIZED (
            SELECT a.id
            FROM news_articles a
            WHERE {" AND ".join(where)}
            ORDER BY COALESCE(a.published_at, a.created_at) DESC, a.id DESC
            LIMIT :limit
        )
        SELECT
            a.id,
            a.legacy_news_id,
            a.title,
            a.summary,
            a.content,
            a.source,
            a.url,
            a.published_at,
            a.sentiment,
            a.impact_level,
            a.credibility_score,
            a.news_type,
            a.source_type,
            a.language,
            a.country,
            a.source_confidence,
            a.source_status,
            a.created_at,
            a.updated_at,
            COALESCE(codes.matched_ts_codes, '{{}}') AS matched_ts_codes,
            COALESCE(inds.matched_industries, '{{}}') AS matched_industries,
            {MATCHED_STOCKS_SUBQUERY}
        FROM news_articles a
        JOIN page p ON p.id = a.id
        LEFT JOIN LATERAL (
            SELECT array_remove(array_agg(DISTINCT sl.ts_code ORDER BY sl.ts_code), NULL) AS matched_ts_codes
            FROM news_stock_links sl
            WHERE sl.news_id = a.id
        ) codes ON TRUE
        LEFT JOIN LATERAL (
            SELECT array_remove(array_agg(DISTINCT il.industry_name ORDER BY il.industry_name), NULL) AS matched_industries
            FROM news_industry_links il
            WHERE il.news_id = a.id
        ) inds ON TRUE
        ORDER BY COALESCE(a.published_at, a.created_at) DESC, a.id DESC
        """,
        params,
    )

    output: list[dict[str, Any]] = []
    for row in rows:
        item = _dict(row)
        matched_codes = [str(code) for code in (item.pop("matched_ts_codes", []) or [])]
        matched_industries = [str(name) for name in (item.pop("matched_industries", []) or [])]
        item["id"] = item.get("legacy_news_id") or item["id"]
        item["postgres_news_id"] = row["id"]
        item["matched_ts_codes"] = matched_codes
        item["related_ts_codes"] = ",".join(matched_codes)
        item["related_industries"] = ",".join(matched_industries)
        item["matched_stocks"] = item.get("matched_stocks") or []
        output.append(item)
    return output
