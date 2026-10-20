from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timezone
from typing import Any
from urllib.parse import urlencode

from src.config.settings import settings
from src.infrastructure.http_client import HttpClientError, HttpTimeoutProfile, get_shared_http_client
from src.infrastructure.provider_guard import (
    ProviderCircuitOpen,
    acquire_provider_circuit,
    close_provider_circuit,
    open_provider_circuit,
)


URL = "https://api.gdeltproject.org/api/v2/doc/doc"
logger = logging.getLogger(__name__)


DEFAULT_QUERY = (
    '("NVIDIA" OR "AMD" OR "TSMC" OR "ASML" OR "Microsoft" OR "OpenAI" OR '
    '"HBM" OR "AI chip" OR "semiconductor" OR "battery" OR "copper" OR "oil")'
)


def _parse_seen_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def fetch_gdelt_news(
    *,
    query: str | None = None,
    limit: int = 20,
    timespan: str = "24h",
    start_date: object | None = None,
    end_date: object | None = None,
) -> list[dict[str, Any]]:
    """Fetch GDELT DOC 2.0 articles and normalize them for news_events."""
    params = {
        "query": query or DEFAULT_QUERY,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": str(max(1, min(limit, 250))),
        "sort": "HybridRel",
    }
    start_dt = _coerce_datetime(start_date)
    end_dt = _coerce_datetime(end_date, end_of_day=True)
    if start_dt and end_dt:
        params["startdatetime"] = start_dt.strftime("%Y%m%d%H%M%S")
        params["enddatetime"] = end_dt.strftime("%Y%m%d%H%M%S")
    else:
        params["timespan"] = timespan
    raw = _http_get(f"{URL}?{urlencode(params)}", timeout=settings.gdelt_total_timeout_seconds)
    payload = json.loads(raw.decode("utf-8", errors="replace"))
    rows = payload.get("articles") or []
    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None]] = set()
    for row in rows:
        url = row.get("url")
        key = (url or row.get("title") or "", row.get("seendate"))
        if not key[0] or key in seen:
            continue
        seen.add(key)
        items.append(
            {
                "title": row.get("title"),
                "summary": row.get("title"),
                "url": url,
                "published_at": _parse_seen_date(row.get("seendate")),
                "language": row.get("language"),
                "country": row.get("sourcecountry"),
                "related_industries": row.get("domain"),
            }
        )
        if len(items) >= limit:
            break
    return items


def fetch_gdelt_health_sample() -> dict[str, Any]:
    url = f"{URL}?query=NVIDIA&mode=ArtList&format=json&maxrecords=3&timespan=24h"
    return _gdelt_get_json(url, scope="health")


def _http_get(url: str, *, timeout: float) -> bytes:
    """Compatibility seam for existing provider tests; the profile is authoritative."""
    del timeout
    return _gdelt_get_bytes(url, scope="business")


def _gdelt_get_json(url: str, *, scope: str) -> dict[str, Any]:
    return json.loads(_gdelt_get_bytes(url, scope=scope).decode("utf-8", errors="replace"))


def _gdelt_get_bytes(url: str, *, scope: str) -> bytes:
    permit = acquire_provider_circuit(
        "gdelt",
        scope,
        half_open_lock_seconds=settings.gdelt_half_open_lock_seconds,
    )
    if not permit.allowed:
        raise ProviderCircuitOpen("gdelt", scope, retry_after=permit.retry_after)
    profile = HttpTimeoutProfile(
        connect_seconds=settings.gdelt_connect_timeout_seconds,
        read_seconds=settings.gdelt_read_timeout_seconds,
        pool_seconds=settings.gdelt_pool_wait_timeout_seconds,
        total_seconds=settings.gdelt_total_timeout_seconds,
    )
    try:
        payload = get_shared_http_client().get_bytes(
            url,
            retries=settings.gdelt_max_retries,
            timeout_profile=profile,
        )
    except HttpClientError as exc:
        logger.exception("GDELT %s transport failed", scope)
        if exc.status_code is None:
            open_provider_circuit(
                permit,
                cooldown_seconds=settings.gdelt_circuit_open_seconds,
                reason="transport_failure",
            )
        raise HttpClientError("GDELT unavailable", status_code=exc.status_code) from exc
    close_provider_circuit(permit)
    return payload


def _coerce_datetime(value: object | None, *, end_of_day: bool = False) -> datetime | None:
    """Normalize a GDELT historical boundary to an aware UTC instant.

    Date-only values span the UTC calendar day. Naive datetime values retain the
    legacy GDELT UTC wall-clock interpretation instead of depending on host tz.
    """
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        boundary_time = time(23, 59, 59) if end_of_day else time.min
        return datetime.combine(value, boundary_time, tzinfo=timezone.utc)
    else:
        raw = str(value).strip()
        parsed_date = None
        for fmt in ("%Y-%m-%d", "%Y%m%d"):
            try:
                parsed_date = datetime.strptime(raw, fmt).date()
                break
            except ValueError:
                continue
        if parsed_date is not None:
            boundary_time = time(23, 59, 59) if end_of_day else time.min
            return datetime.combine(parsed_date, boundary_time, tzinfo=timezone.utc)
        try:
            parsed = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw)
        except ValueError:
            return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
