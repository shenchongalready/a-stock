from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy import text

from src.services.news.search_vector_sql import search_vector_expr
from src.infrastructure.postgres import session_scope

logger = logging.getLogger(__name__)


CODE_RE = re.compile(r"\b(\d{6})\.(SZ|SH|BJ)\b", re.IGNORECASE)
BARE_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _split_tokens(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw = [str(item) for item in value]
    else:
        text_value = str(value).strip()
        if not text_value:
            return []
        if text_value.startswith("["):
            try:
                parsed = json.loads(text_value)
                raw = [str(item) for item in parsed] if isinstance(parsed, list) else [text_value]
            except Exception:
                raw = re.split(r"[,，;；、\s]+", text_value)
        else:
            raw = re.split(r"[,，;；、\s]+", text_value)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        token = str(item or "").strip()
        if not token or token in {"None", "null", "-"}:
            continue
        if token not in seen:
            seen.add(token)
            out.append(token)
    return out


def _normalize_code(token: str, symbol_to_code: dict[str, str]) -> str | None:
    value = token.strip().upper()
    if not value:
        return None
    match = CODE_RE.search(value)
    if match:
        return f"{match.group(1)}.{match.group(2).upper()}"
    bare = BARE_CODE_RE.search(value)
    if bare:
        return symbol_to_code.get(bare.group(1))
    return None


def _extract_stock_codes(
    row: dict[str, Any],
    symbol_to_code: dict[str, str],
    name_matcher: Any = None,
    name_dictionary: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """三通道(related/text_code/text_symbol)+ A-1 名称通道(name_matcher 传入才开·None=旧行为)。

    合并规则:code 通道优先占位(setdefault·名称通道不覆盖已有更高信命中);
    合并后单文标的数 > K(=8) → 全部链接降一档 + metadata.roundup=true(⑤ 综述降噪)。
    """
    candidates: dict[str, dict[str, Any]] = {}
    for token in _split_tokens(row.get("related_ts_codes")):
        code = _normalize_code(token, symbol_to_code)
        if code:
            candidates[code] = {
                "ts_code": code,
                "match_method": "related_ts_codes",
                "confidence": 0.95,
                "matched_text": token,
            }

    text_value = " ".join(str(row.get(key) or "") for key in ("title", "summary", "content"))
    for match in CODE_RE.finditer(text_value):
        code = f"{match.group(1)}.{match.group(2).upper()}"
        candidates.setdefault(
            code,
            {
                "ts_code": code,
                "match_method": "text_code",
                "confidence": 0.82,
                "matched_text": match.group(0),
            },
        )
    for match in BARE_CODE_RE.finditer(text_value):
        code = symbol_to_code.get(match.group(1))
        if code:
            candidates.setdefault(
                code,
                {
                    "ts_code": code,
                    "match_method": "text_symbol",
                    "confidence": 0.72,
                    "matched_text": match.group(1),
                },
            )

    if name_matcher is not None and name_dictionary:
        from src.services.news.news_entity_linking_service import extract_name_links

        for link in extract_name_links(row, name_matcher, name_dictionary):
            candidates.setdefault(link["ts_code"], link)  # ③ code 通道已有(更高信)→ 名称通道不覆盖

    merged = sorted(candidates.values(), key=lambda item: item["ts_code"])
    from src.services.news.news_entity_linking_service import apply_roundup

    return apply_roundup(merged)


def stock_maps(session: Any) -> tuple[dict[str, str], dict[str, str]]:
    rows = session.execute(
        text(
            """
            SELECT ts_code, symbol, name
            FROM stock_metadata
            WHERE ts_code IS NOT NULL
            """
        )
    ).mappings().all()
    symbol_to_code: dict[str, str] = {}
    code_to_name: dict[str, str] = {}
    for row in rows:
        ts_code = str(row["ts_code"]).upper()
        symbol = str(row.get("symbol") or ts_code.split(".", 1)[0])
        symbol_to_code.setdefault(symbol, ts_code)
        if row.get("name"):
            code_to_name[ts_code] = str(row["name"])
    return symbol_to_code, code_to_name


def refresh_article_search_vector(session: Any, news_id: int) -> None:
    try:
        # 写口意图[news_articles:search-vector-单条刷新]·写入事务内重建 tsvector·时钟:不 bump updated_at(insert 刚设)
        session.execute(
            text(
                f"""
                UPDATE news_articles
                SET search_vector =
                    {search_vector_expr()}
                WHERE id = :news_id
                """
            ),
            {"news_id": news_id},
        )
    except Exception:
        logger.warning("failed to refresh article search vector news_id=%s", news_id, exc_info=True)
        return


def replace_links(
    session: Any,
    *,
    news_id: int,
    row: dict[str, Any],
    symbol_to_code: dict[str, str],
    code_to_name: dict[str, str],
    name_matcher: Any = None,
    name_dictionary: dict[str, dict[str, Any]] | None = None,
) -> tuple[int, int]:
    # K45-F4:channels 恒记不变式跨写口——DELETE 重建会把 revision 重存连行带 channels 全灭;
    # 先读旧 channels(无键行以旧 match_method bootstrap·同 targeted 并集语义),重建行并集回填
    prior_channels: dict[str, list[str]] = {}
    for old in session.execute(
        text("SELECT ts_code, match_method, metadata FROM news_stock_links WHERE news_id = :news_id"),
        {"news_id": news_id},
    ).mappings():
        old_meta = old["metadata"] if isinstance(old["metadata"], dict) else {}
        channels = old_meta.get("channels") or ([old["match_method"]] if old["match_method"] else [])
        prior_channels[str(old["ts_code"]).upper()] = [str(c) for c in channels if c]
    session.execute(text("DELETE FROM news_stock_links WHERE news_id = :news_id"), {"news_id": news_id})
    session.execute(text("DELETE FROM news_industry_links WHERE news_id = :news_id"), {"news_id": news_id})
    stock_links = _extract_stock_codes(row, symbol_to_code, name_matcher, name_dictionary)
    for link in stock_links:
        link_meta = link.pop("metadata", None) or {}  # ⑥ hit_field/hit_count/roundup 随链接进库
        merged_channels = list(
            dict.fromkeys(
                [
                    *prior_channels.get(str(link["ts_code"]).upper(), []),
                    *(link_meta.get("channels") or []),
                    *([link["match_method"]] if link.get("match_method") else []),
                ]
            )
        )
        if merged_channels:
            link_meta["channels"] = merged_channels  # K45-F4:并集回填(顺带新行 bootstrap 本通道)
        session.execute(
            text(
                """
                INSERT INTO news_stock_links (
                    news_id, ts_code, stock_name, relation_type, match_method,
                    confidence, matched_text, source, metadata
                )
                VALUES (
                    :news_id, :ts_code, :stock_name, 'mentioned', :match_method,
                    :confidence, :matched_text, :source, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (news_id, ts_code, relation_type) DO UPDATE SET
                    stock_name = EXCLUDED.stock_name,
                    match_method = EXCLUDED.match_method,
                    confidence = EXCLUDED.confidence,
                    matched_text = EXCLUDED.matched_text,
                    source = EXCLUDED.source,
                    metadata = EXCLUDED.metadata
                """
            ),
            {
                **link,
                "news_id": news_id,
                "stock_name": code_to_name.get(link["ts_code"]),
                "source": row.get("source"),
                "metadata": _json_dumps(
                    {"source": "postgres_news_writer", "legacy_news_id": row.get("id"), **link_meta}
                ),
            },
        )

    industry_links = _split_tokens(row.get("related_industries"))
    for industry in industry_links:
        session.execute(
            text(
                """
                INSERT INTO news_industry_links (
                    news_id, industry_name, link_type, match_method,
                    confidence, matched_text, metadata
                )
                VALUES (
                    :news_id, :industry_name, 'mentioned', 'related_industries',
                    0.9000, :matched_text, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (news_id, industry_name, link_type) DO UPDATE SET
                    match_method = EXCLUDED.match_method,
                    confidence = EXCLUDED.confidence,
                    matched_text = EXCLUDED.matched_text,
                    metadata = EXCLUDED.metadata
                """
            ),
            {
                "news_id": news_id,
                "industry_name": industry,
                "matched_text": industry,
                "metadata": _json_dumps({"source": "postgres_news_writer", "legacy_news_id": row.get("id")}),
            },
        )
    return len(stock_links), len(industry_links)


def _explicit_stock_codes(row: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}
    for token in _split_tokens(row.get("related_ts_codes")):
        value = token.strip().upper()
        match = CODE_RE.search(value)
        if match:
            code = f"{match.group(1)}.{match.group(2).upper()}"
            candidates[code] = {
                "ts_code": code,
                "match_method": "provider_ts_code",
                "confidence": 0.98,
                "matched_text": token,
            }
    return sorted(candidates.values(), key=lambda item: item["ts_code"])


def _stock_names_for_codes(session: Any, codes: list[str]) -> dict[str, str]:
    if not codes:
        return {}
    rows = session.execute(
        text(
            """
            SELECT ts_code, name
            FROM stock_metadata
            WHERE ts_code = ANY(:codes)
            """
        ),
        {"codes": codes},
    ).mappings().all()
    return {str(row["ts_code"]).upper(): str(row["name"]) for row in rows if row.get("name")}


def replace_explicit_provider_links(session: Any, *, news_id: int, row: dict[str, Any]) -> tuple[int, int]:
    """Write only provider-supplied relationships for high-volume historical backfills."""
    session.execute(text("DELETE FROM news_stock_links WHERE news_id = :news_id"), {"news_id": news_id})
    session.execute(text("DELETE FROM news_industry_links WHERE news_id = :news_id"), {"news_id": news_id})
    stock_links = _explicit_stock_codes(row)
    code_to_name = _stock_names_for_codes(session, [link["ts_code"] for link in stock_links])
    for link in stock_links:
        session.execute(
            text(
                """
                INSERT INTO news_stock_links (
                    news_id, ts_code, stock_name, relation_type, match_method,
                    confidence, matched_text, source, metadata
                )
                VALUES (
                    :news_id, :ts_code, :stock_name, 'mentioned', :match_method,
                    :confidence, :matched_text, :source, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (news_id, ts_code, relation_type) DO UPDATE SET
                    stock_name = EXCLUDED.stock_name,
                    match_method = EXCLUDED.match_method,
                    confidence = EXCLUDED.confidence,
                    matched_text = EXCLUDED.matched_text,
                    source = EXCLUDED.source,
                    metadata = EXCLUDED.metadata
                """
            ),
            {
                **link,
                "news_id": news_id,
                "stock_name": code_to_name.get(link["ts_code"]),
                "source": row.get("source"),
                "metadata": _json_dumps(
                    {"source": "postgres_news_writer_light", "legacy_news_id": row.get("id")}
                ),
            },
        )

    industry_links = _split_tokens(row.get("related_industries"))
    for industry in industry_links:
        session.execute(
            text(
                """
                INSERT INTO news_industry_links (
                    news_id, industry_name, link_type, match_method,
                    confidence, matched_text, metadata
                )
                VALUES (
                    :news_id, :industry_name, 'mentioned', 'provider_industry',
                    0.9500, :matched_text, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (news_id, industry_name, link_type) DO UPDATE SET
                    match_method = EXCLUDED.match_method,
                    confidence = EXCLUDED.confidence,
                    matched_text = EXCLUDED.matched_text,
                    metadata = EXCLUDED.metadata
                """
            ),
            {
                "news_id": news_id,
                "industry_name": industry,
                "matched_text": industry,
                "metadata": _json_dumps(
                    {"source": "postgres_news_writer_light", "legacy_news_id": row.get("id")}
                ),
            },
        )
    return len(stock_links), len(industry_links)


def upsert_source_link_only(session: Any, *, news_id: int, row: dict[str, Any]) -> None:
    session.execute(
        text(
            """
            INSERT INTO news_source_links (
                news_id, source, url, url_hash, source_status, published_at,
                unavailable_at, retracted_at, metadata
            )
            VALUES (
                :news_id, :source, :url, :url_hash, :source_status, :published_at,
                :unavailable_at, :retracted_at, CAST(:metadata AS jsonb)
            )
            ON CONFLICT (news_id, source, url_hash) DO UPDATE SET
                url = EXCLUDED.url,
                source_status = EXCLUDED.source_status,
                published_at = EXCLUDED.published_at,
                unavailable_at = EXCLUDED.unavailable_at,
                retracted_at = EXCLUDED.retracted_at,
                metadata = EXCLUDED.metadata
            """
        ),
        {
            "news_id": news_id,
            "source": row.get("source") or "unknown",
            "url": row.get("url"),
            "url_hash": row.get("url_hash"),
            "source_status": row.get("source_status") or "ACTIVE",
            "published_at": row.get("published_at"),
            "unavailable_at": row.get("unavailable_at"),
            "retracted_at": row.get("retracted_at"),
            "metadata": _json_dumps(
                {"source": "postgres_news_writer_light", "legacy_news_id": row.get("id")}
            ),
        },
    )


def upsert_version_and_source(session: Any, *, news_id: int, row: dict[str, Any]) -> None:
    session.execute(
        text(
            """
            INSERT INTO news_article_versions (
                news_id, version_no, title, summary, content, content_hash,
                source_status, captured_at, metadata
            )
            VALUES (
                :news_id, :version_no, :title, :summary, :content, :content_hash,
                :source_status, COALESCE(:captured_at, now()), CAST(:metadata AS jsonb)
            )
            ON CONFLICT (news_id, version_no) DO UPDATE SET
                title = EXCLUDED.title,
                summary = EXCLUDED.summary,
                content = EXCLUDED.content,
                content_hash = EXCLUDED.content_hash,
                source_status = EXCLUDED.source_status,
                metadata = EXCLUDED.metadata
            """
        ),
        {
            "news_id": news_id,
            "version_no": int(row.get("revision") or 1),
            "title": row.get("title") or "(无标题)",
            "summary": row.get("summary"),
            "content": row.get("content"),
            "content_hash": row.get("content_hash"),
            "source_status": row.get("source_status") or "ACTIVE",
            "captured_at": row.get("last_changed_at") or row.get("updated_at") or row.get("created_at"),
            "metadata": _json_dumps({"source": "postgres_news_writer", "legacy_news_id": row.get("id")}),
        },
    )
    session.execute(
        text(
            """
            INSERT INTO news_source_links (
                news_id, source, url, url_hash, source_status, published_at,
                unavailable_at, retracted_at, metadata
            )
            VALUES (
                :news_id, :source, :url, :url_hash, :source_status, :published_at,
                :unavailable_at, :retracted_at, CAST(:metadata AS jsonb)
            )
            ON CONFLICT (news_id, source, url_hash) DO UPDATE SET
                url = EXCLUDED.url,
                source_status = EXCLUDED.source_status,
                published_at = EXCLUDED.published_at,
                unavailable_at = EXCLUDED.unavailable_at,
                retracted_at = EXCLUDED.retracted_at,
                metadata = EXCLUDED.metadata
            """
        ),
        {
            "news_id": news_id,
            "source": row.get("source") or "unknown",
            "url": row.get("url"),
            "url_hash": row.get("url_hash"),
            "source_status": row.get("source_status") or "ACTIVE",
            "published_at": row.get("published_at"),
            "unavailable_at": row.get("unavailable_at"),
            "retracted_at": row.get("retracted_at"),
            "metadata": _json_dumps({"source": "postgres_news_writer", "legacy_news_id": row.get("id")}),
        },
    )


def sync_postgres_news_row(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("id") is None:
        return {"status": "missing", "reason": "news id missing"}
    news_id = int(row.get("postgres_news_id") or row["id"])
    from src.services.news.news_entity_linking_service import get_name_matcher

    with session_scope() as session:
        symbol_to_code, code_to_name = stock_maps(session)
        name_matcher, name_dictionary = get_name_matcher(session)  # A-1 名称通道(进程级缓存)
        stock_links, industry_links = replace_links(
            session,
            news_id=news_id,
            row=row,
            symbol_to_code=symbol_to_code,
            code_to_name=code_to_name,
            name_matcher=name_matcher,
            name_dictionary=name_dictionary,
        )
        upsert_version_and_source(session, news_id=news_id, row=row)
        refresh_article_search_vector(session, news_id)
    return {
        "status": "complete",
        "news_id": news_id,
        "stock_links": stock_links,
        "industry_links": industry_links,
    }
