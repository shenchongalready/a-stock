from __future__ import annotations

import json
import re
import uuid
from typing import Any

from src.config.llm_protocol_config import thinking_disabled_extra
from src.infrastructure.llm_client import LLMClient, LLMClientError
from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_val
from src.infrastructure.task_queue import enqueue_task_run
from src.repositories import news_event_repository
from src.services.ops import config_service
from src.services.data_sync.task_run_service import create_task_run, get_task_run, mark_task_failed


THEME_TAG_TASK_TYPE = "news.theme_tagging"
RULE_CONFIDENCE = 0.86
MEMBER_CONFIDENCE = 0.92
LLM_CONFIDENCE_FLOOR = 0.55
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def enqueue_news_theme_tagging(
    *,
    user_id: int | None,
    limit: int = 200,
    llm_profile_id: int | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    task = create_task_run(
        task_type=THEME_TAG_TASK_TYPE,
        payload={
            "user_id": user_id,
            "limit": int(limit),
            "llm_profile_id": llm_profile_id,
        },
        idempotency_key=(f"user:{user_id}:{idempotency_key}" if user_id and idempotency_key else idempotency_key),
        created_by_user_id=user_id,
        max_retries=1,
        retry_delay_seconds=60,
        timeout_seconds=1800,
    )
    dispatch_result = None
    if task.get("status") == "queued":
        try:
            dispatch_result = enqueue_task_run(int(task["id"]))
        except Exception as exc:  # noqa: BLE001
            mark_task_failed(int(task["id"]), error_code="DISPATCH_FAILED", error_summary=str(exc))
            raise
    return {"task": get_task_run(int(task["id"])) or task, "dispatch": dispatch_result}


def list_news_by_theme(
    *,
    theme_slug: str,
    limit: int = 50,
    source: str | None = None,
    sentiment: str | None = None,
    impact_level: str | None = None,
    news_type: str | None = None,
    ts_code: str | None = None,
) -> list[dict[str, Any]]:
    slug = _normalize_slug(theme_slug)
    theme = fetch_one(
        # tenant-ok: public news theme filter resolves globally visible theme slug, not user theme data.
        """
        SELECT id
        FROM themes
        WHERE slug = :slug
          AND status = 'ACTIVE'
        LIMIT 1
        """,
        {"slug": slug},
    )
    if theme is None:
        return []

    where = [
        "COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'",
        "nt.theme_id = :theme_id",
    ]
    params: dict[str, Any] = {"theme_id": int(theme["id"]), "limit": int(limit)}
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

    # NEWS-LINK-PROJECT:theme 路径对齐 matched_stocks 投影(聚合子查询·恒数组·禁 per-row N+1)
    from src.services.news.news_relation_service import MATCHED_STOCKS_SUBQUERY

    rows = fetch_all(
        f"""
        SELECT a.*, {MATCHED_STOCKS_SUBQUERY}
        FROM news_articles a
        JOIN news_theme_tags nt ON nt.news_id = a.id
        WHERE {" AND ".join(where)}
        ORDER BY COALESCE(a.published_at, a.created_at) DESC, a.id DESC
        LIMIT :limit
        """,
        params,
    )
    normalized = []
    for row in rows:
        item = _compatible_news_article_row(row)
        item["matched_stocks"] = item.get("matched_stocks") or []  # 钉一:恒数组
        normalized.append(item)
    return enrich_news_theme_fields(normalized)


def enrich_news_theme_fields(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return rows
    if not _table_exists("news_theme_tags") or not _table_exists("themes"):
        return [_with_theme_defaults(row) for row in rows]
    news_ids = _news_ids(rows)
    if not news_ids:
        return [_with_theme_defaults(row) for row in rows]

    try:
        tag_rows = fetch_all(
            # tenant-ok: /news enrichment exposes only system/public news theme tags.
            """
            SELECT
                a.id AS news_id,
                a.title_cn,
                a.title_translated_by,
                t.id AS theme_id,
                t.slug,
                t.name,
                t.name_en,
                t.category,
                nt.confidence,
                nt.tagged_by,
                nt.evidence,
                nt.audit_id
            FROM news_articles a
            LEFT JOIN news_theme_tags nt ON nt.news_id = a.id
            LEFT JOIN themes t ON t.id = nt.theme_id AND t.status = 'ACTIVE'
            WHERE a.id = ANY(:news_ids)
            ORDER BY t.sort_order ASC NULLS LAST, t.id ASC NULLS LAST
            """,
            {"news_ids": news_ids},
        )
    except Exception:  # noqa: BLE001 - theme tags are an optional enrichment layer.
        return [_with_theme_defaults(row) for row in rows]
    meta: dict[int, dict[str, Any]] = {}
    for row in tag_rows:
        news_id = int(row["news_id"])
        bucket = meta.setdefault(
            news_id,
            {
                "title_cn": row.get("title_cn"),
                "title_translated_by": row.get("title_translated_by"),
                "themes": [],
            },
        )
        if row.get("theme_id") is None:
            continue
        bucket["themes"].append(
            {
                "id": row.get("theme_id"),
                "slug": row.get("slug"),
                "name": row.get("name"),
                "name_en": row.get("name_en"),
                "category": row.get("category"),
                "confidence": row.get("confidence"),
                "tagged_by": row.get("tagged_by"),
                "evidence": row.get("evidence"),
                "audit_id": row.get("audit_id"),
            }
        )

    output: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        news_id = _row_news_id(item)
        row_meta = meta.get(news_id or -1, {})
        item["title_cn"] = row_meta.get("title_cn", item.get("title_cn"))
        item["title_translated_by"] = row_meta.get("title_translated_by", item.get("title_translated_by"))
        item["themes"] = row_meta.get("themes", [])
        output.append(item)
    return output


def run_news_theme_tagging(
    *,
    limit: int = 200,
    user_id: int | None = None,
    llm_profile_id: int | None = None,
    llm_fallback: bool = True,
    translate_titles: bool = True,
) -> dict[str, Any]:
    themes = _active_themes()
    if not themes:
        return {"processed": 0, "tagged": 0, "translated": 0, "llm_used": False, "reason": "no active themes"}

    rows = _recent_news_candidates(limit)
    theme_members = _theme_members_by_code()
    runtime_profile = _runtime_profile(user_id, llm_profile_id) if (llm_fallback or translate_titles) else None

    tagged = 0
    translated = 0
    llm_used = False
    for news in rows:
        rule_tags = _rule_tags_for_news(news, themes, theme_members)
        if rule_tags:
            tagged += _persist_tags(int(news["id"]), rule_tags)
            continue
        if llm_fallback and runtime_profile is not None:
            llm_tags = _llm_tags_for_news(news, themes, runtime_profile, user_id=user_id, profile_id=llm_profile_id)
            llm_used = llm_used or bool(llm_tags)
            tagged += _persist_tags(int(news["id"]), llm_tags)

    if translate_titles and runtime_profile is not None:
        for news in rows:
            if _needs_translation(news):
                translated_text = _translate_title(news, runtime_profile, user_id=user_id, profile_id=llm_profile_id)
                if translated_text:
                    execute(
                        """
                                                -- 写口意图[news_articles:title-cn-翻译回写]·title_cn+translated_by·时钟:bump updated_at
                        UPDATE news_articles
                        SET title_cn = :title_cn,
                            title_translated_by = 'LLM',
                            updated_at = now()
                        WHERE id = :news_id
                        """,
                        {"news_id": int(news["id"]), "title_cn": translated_text[:240]},
                    )
                    translated += 1
                    llm_used = True

    return {
        "processed": len(rows),
        "tagged": tagged,
        "translated": translated,
        "llm_used": llm_used,
    }


def _active_themes() -> list[dict[str, Any]]:
    return fetch_all(
        # tenant-ok: shared news auto-tagging intentionally uses SYSTEM themes only.
        """
        SELECT id, slug, name, name_en, category
        FROM themes
        WHERE status = 'ACTIVE'
          AND kind = 'SYSTEM'
        ORDER BY sort_order ASC, id ASC
        """
    )


def _table_exists(table_name: str) -> bool:
    try:
        return bool(fetch_val("SELECT to_regclass(:table_name)", {"table_name": f"public.{table_name}"}))
    except Exception:  # noqa: BLE001 - optional enrichment must not break /news.
        return False


def _recent_news_candidates(limit: int) -> list[dict[str, Any]]:
    # DM news/event: typed base read via repo; facade dicts == legacy SELECT * rows.
    return news_event_repository.recent_active_news_as_dicts(limit)


def _theme_members_by_code() -> dict[str, list[dict[str, Any]]]:
    rows = fetch_all(
        # tenant-ok: shared news auto-tagging intentionally joins SYSTEM themes only.
        """
        SELECT tm.theme_id, tm.ts_code, t.slug, t.name
        FROM theme_members tm
        JOIN themes t ON t.id = tm.theme_id
        WHERE t.status = 'ACTIVE'
          AND t.kind = 'SYSTEM'
        """
    )
    out: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        out.setdefault(str(row["ts_code"]).strip().upper(), []).append(row)
    return out


def _rule_tags_for_news(
    news: dict[str, Any],
    themes: list[dict[str, Any]],
    members_by_code: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    text = " ".join(str(news.get(key) or "") for key in ("title", "summary", "content")).lower()
    related_codes = _related_codes(news)
    tags: dict[int, dict[str, Any]] = {}

    for code in related_codes:
        for member in members_by_code.get(code, []):
            theme_id = int(member["theme_id"])
            tags[theme_id] = {
                "theme_id": theme_id,
                "confidence": MEMBER_CONFIDENCE,
                "tagged_by": "RULE",
                "evidence": f"theme member matched {code}",
                "audit_id": _rule_audit_id(),
            }

    for theme in themes:
        theme_id = int(theme["id"])
        if theme_id in tags:
            continue
        for keyword in _theme_keywords(theme):
            if keyword and keyword.lower() in text:
                tags[theme_id] = {
                    "theme_id": theme_id,
                    "confidence": RULE_CONFIDENCE,
                    "tagged_by": "RULE",
                    "evidence": f"keyword matched: {keyword[:80]}",
                    "audit_id": _rule_audit_id(),
                }
                break
    return list(tags.values())


def _persist_tags(news_id: int, tags: list[dict[str, Any]]) -> int:
    count = 0
    for tag in tags:
        execute(
            """
            INSERT INTO news_theme_tags (
                news_id, theme_id, confidence, tagged_by, evidence, audit_id
            ) VALUES (
                :news_id, :theme_id, :confidence, :tagged_by, :evidence, :audit_id
            )
            ON CONFLICT (news_id, theme_id) DO UPDATE SET
                confidence = GREATEST(news_theme_tags.confidence, EXCLUDED.confidence),
                tagged_by = CASE
                    WHEN EXCLUDED.confidence >= news_theme_tags.confidence THEN EXCLUDED.tagged_by
                    ELSE news_theme_tags.tagged_by
                END,
                evidence = CASE
                    WHEN EXCLUDED.confidence >= news_theme_tags.confidence THEN EXCLUDED.evidence
                    ELSE news_theme_tags.evidence
                END,
                audit_id = CASE
                    WHEN EXCLUDED.confidence >= news_theme_tags.confidence THEN EXCLUDED.audit_id
                    ELSE news_theme_tags.audit_id
                END
            """,
            {"news_id": news_id, **tag},
        )
        count += 1
    return count


def _runtime_profile(user_id: int | None, llm_profile_id: int | None) -> dict[str, Any] | None:
    return config_service.get_llm_runtime_profile(user_id, llm_profile_id)


def _llm_client(runtime_profile: dict[str, Any]) -> LLMClient:
    return LLMClient(
        base_url=runtime_profile["base_url"],
        api_key=runtime_profile["api_key"],
        model=runtime_profile["model"],
        timeout=int(runtime_profile["timeout_seconds"]),
        max_retries=int(runtime_profile["max_retries"]),
    )


def _llm_tags_for_news(
    news: dict[str, Any],
    themes: list[dict[str, Any]],
    runtime_profile: dict[str, Any],
    *,
    user_id: int | None,
    profile_id: int | None,
) -> list[dict[str, Any]]:
    prompt = {
        "news": {
            "title": news.get("title"),
            "summary": news.get("summary"),
            "source": news.get("source"),
        },
        "themes": [
            {"id": row["id"], "slug": row["slug"], "name": row["name"], "category": row.get("category")}
            for row in themes[:80]
        ],
        "instruction": "Return JSON only: {\"tags\":[{\"theme_id\":1,\"confidence\":0.7,\"evidence\":\"...\"}]}",
    }
    try:
        response = _llm_client(runtime_profile).chat(
            [
                {"role": "system", "content": "You classify A-share news into the provided theme ids. Return JSON only."},
                {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
            ],
            temperature=0.0,
            max_tokens=500,
            extra=thinking_disabled_extra(runtime_profile.get("model")),
            metering_context={
                "feature": "news_theme_tagging",
                "task_type": THEME_TAG_TASK_TYPE,
                "user_id": user_id,
                "metadata": {"news_id": news.get("id"), "purpose": "theme_tagging"},
            },
        )
    except LLMClientError as exc:
        config_service.record_external_call_audit(
            user_id=user_id,
            provider=runtime_profile.get("provider"),
            profile_id=profile_id or runtime_profile.get("id"),
            task_type=THEME_TAG_TASK_TYPE,
            model=runtime_profile.get("model"),
            status="ERROR",
            error_class=type(exc).__name__,
            error_message=str(exc),
            metadata={"news_id": news.get("id"), "purpose": "theme_tagging"},
        )
        return []

    audit = config_service.record_external_call_audit(
        user_id=user_id,
        provider=runtime_profile.get("provider"),
        profile_id=profile_id or runtime_profile.get("id"),
        task_type=THEME_TAG_TASK_TYPE,
        model=response.model,
        status="OK",
        latency_ms=response.latency_ms,
        prompt_tokens=response.usage.get("prompt_tokens"),
        completion_tokens=response.usage.get("completion_tokens"),
        total_tokens=response.usage.get("total_tokens"),
        metadata={"news_id": news.get("id"), "purpose": "theme_tagging"},
    )
    audit_id = f"external_call_audits:{audit['id']}" if audit else f"LLM:{uuid.uuid4().hex}"
    allowed_theme_ids = {int(row["id"]) for row in themes}
    tags: list[dict[str, Any]] = []
    payload = _parse_json_object(response.content)
    for item in payload.get("tags") or []:
        try:
            theme_id = int(item.get("theme_id"))
            confidence = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            continue
        if theme_id not in allowed_theme_ids or confidence < LLM_CONFIDENCE_FLOOR:
            continue
        tags.append(
            {
                "theme_id": theme_id,
                "confidence": min(max(confidence, LLM_CONFIDENCE_FLOOR), 0.99),
                "tagged_by": "LLM",
                "evidence": str(item.get("evidence") or "llm theme classification")[:500],
                "audit_id": audit_id,
            }
        )
    return tags


def _translate_title(
    news: dict[str, Any],
    runtime_profile: dict[str, Any],
    *,
    user_id: int | None,
    profile_id: int | None,
) -> str | None:
    try:
        response = _llm_client(runtime_profile).chat(
            [
                {"role": "system", "content": "Translate the news title into concise Simplified Chinese. Return only the title."},
                {"role": "user", "content": str(news.get("title") or "")[:500]},
            ],
            temperature=0.0,
            max_tokens=120,
            extra=thinking_disabled_extra(runtime_profile.get("model")),
            metering_context={
                "feature": "news_title_translation",
                "task_type": THEME_TAG_TASK_TYPE,
                "user_id": user_id,
                "metadata": {"news_id": news.get("id"), "purpose": "title_translation"},
            },
        )
    except LLMClientError as exc:
        config_service.record_external_call_audit(
            user_id=user_id,
            provider=runtime_profile.get("provider"),
            profile_id=profile_id or runtime_profile.get("id"),
            task_type=THEME_TAG_TASK_TYPE,
            model=runtime_profile.get("model"),
            status="ERROR",
            error_class=type(exc).__name__,
            error_message=str(exc),
            metadata={"news_id": news.get("id"), "purpose": "title_translation"},
        )
        return None
    config_service.record_external_call_audit(
        user_id=user_id,
        provider=runtime_profile.get("provider"),
        profile_id=profile_id or runtime_profile.get("id"),
        task_type=THEME_TAG_TASK_TYPE,
        model=response.model,
        status="OK",
        latency_ms=response.latency_ms,
        prompt_tokens=response.usage.get("prompt_tokens"),
        completion_tokens=response.usage.get("completion_tokens"),
        total_tokens=response.usage.get("total_tokens"),
        metadata={"news_id": news.get("id"), "purpose": "title_translation"},
    )
    title_cn = response.content.strip().strip('"').strip()
    return title_cn if title_cn else None


def _compatible_news_article_row(row: dict[str, Any]) -> dict[str, Any]:
    # 治理②(2026-07-09):copy-paste 消除——委托 store 的同名逻辑(item=None 时逐字等价:
    # postgres_news_id←id / id←legacy_news_id or id)·legacy-id 重映射单一真相在 store
    from src.services.news.store import _compatible_postgres_news_row

    return _compatible_postgres_news_row(row)


def _with_theme_defaults(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item.setdefault("title_cn", None)
    item.setdefault("title_translated_by", None)
    item.setdefault("themes", [])
    return item


def _news_ids(rows: list[dict[str, Any]]) -> list[int]:
    ids: list[int] = []
    for row in rows:
        news_id = _row_news_id(row)
        if news_id is not None:
            ids.append(news_id)
    return sorted(set(ids))


def _row_news_id(row: dict[str, Any]) -> int | None:
    value = row.get("postgres_news_id") or row.get("pg_news_id") or row.get("id")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _normalize_slug(value: str) -> str:
    slug = str(value or "").strip().lower()
    if not slug:
        raise ValueError("theme is required")
    return slug


def _theme_keywords(theme: dict[str, Any]) -> list[str]:
    values = [theme.get("name"), theme.get("name_en"), theme.get("category"), str(theme.get("slug") or "").replace("-", " ")]
    keywords: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if len(text) >= 2 and text not in keywords:
            keywords.append(text)
    return keywords


def _related_codes(news: dict[str, Any]) -> set[str]:
    raw_values = [news.get("related_ts_codes"), news.get("matched_ts_codes")]
    codes: set[str] = set()
    for raw in raw_values:
        if isinstance(raw, list):
            parts = raw
        else:
            parts = str(raw or "").replace(";", ",").split(",")
        for part in parts:
            code = str(part or "").strip().upper()
            if code:
                codes.add(code)
    return codes


def _needs_translation(news: dict[str, Any]) -> bool:
    if news.get("title_cn"):
        return False
    title = str(news.get("title") or "")
    if not title or _CJK_RE.search(title):
        return False
    language = str(news.get("language") or "").lower()
    return language not in {"zh", "zh-cn", "cn", "chinese"}


def _parse_json_object(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = _JSON_OBJECT_RE.search(text)
        if not match:
            return {}
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return {}
    return data if isinstance(data, dict) else {}


def _rule_audit_id() -> str:
    return f"RULE:{uuid.uuid4().hex}"
