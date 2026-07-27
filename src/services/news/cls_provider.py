"""CLS (财联社) rolling-news backup provider.

The public request signing algorithm and response shape follow
``simonlin1212/a-stock-data`` v3.4.0 (Apache-2.0): sort the unsigned query
parameters, SHA1 the query string, then MD5 the SHA1 hex digest.  The provider
is intentionally an opt-in backup source; it is not part of ``DEFAULT_SOURCES``.
"""
from __future__ import annotations

import hashlib
import threading
import time
from typing import Any, Mapping

from src.config.runtime_env import env_interval_seconds
from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.services.news.enrich import _guess_impact_level, _guess_sentiment
from src.services.news.models import NewsItem, SOURCE_CREDIBILITY, _parse_timestamp, _strip_html


CLS_ROLL_URL = "https://www.cls.cn/v1/roll/get_roll_list"
CLS_REFERER = "https://www.cls.cn/"
CLS_DEFAULT_MIN_INTERVAL_SECONDS = 60.0
_CLS_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
_cls_throttle_lock = threading.Lock()
_cls_last_call = [0.0]


class ClsNewsError(RuntimeError):
    """Typed CLS fetch/response failure, isolated by the news sync loop."""


def _cls_min_interval() -> float:
    return env_interval_seconds("CLS_MIN_INTERVAL_SECONDS", CLS_DEFAULT_MIN_INTERVAL_SECONDS)


def _cls_throttle() -> None:
    """Serialize calls in this process and keep their start times separated."""
    with _cls_throttle_lock:
        now = time.monotonic()
        wait_seconds = _cls_min_interval() - (now - _cls_last_call[0])
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        _cls_last_call[0] = time.monotonic()


def build_cls_sign(params: Mapping[str, Any]) -> str:
    """Return the v3.4.0-compatible SHA1→MD5 signature."""
    query = "&".join(f"{key}={params[key]}" for key in sorted(params))
    sha1_hex = hashlib.sha1(query.encode("utf-8")).hexdigest()
    return hashlib.md5(sha1_hex.encode("utf-8")).hexdigest()  # noqa: S324 - provider protocol


def _request_params(limit: int) -> dict[str, str]:
    return {
        "appName": "CailianpressWeb",
        "os": "web",
        "sv": "7.7.5",
        "last_time": "",
        "refresh_type": "1",
        "rn": str(max(1, min(int(limit), 100))),
    }


def _signed_url(params: Mapping[str, Any]) -> str:
    query = "&".join(f"{key}={params[key]}" for key in sorted(params))
    return f"{CLS_ROLL_URL}?{query}&sign={build_cls_sign(params)}"


def parse_cls_roll_payload(payload: Any, *, limit: int) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ClsNewsError("CLS returned a non-object JSON payload")
    errno = payload.get("errno", 0)
    if str(errno) != "0":
        message = payload.get("msg") or payload.get("message") or "unknown error"
        raise ClsNewsError(f"CLS API error errno={errno}: {message}")
    data = payload.get("data")
    rows = data.get("roll_data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ClsNewsError("CLS response missing data.roll_data")

    parsed: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        brief = row.get("brief")
        content = row.get("content") or brief
        title = row.get("title") or brief or content
        if not str(title or "").strip():
            continue
        article_id = row.get("id")
        url = row.get("shareurl") or row.get("share_url") or row.get("url")
        if not url and article_id not in (None, ""):
            url = f"https://www.cls.cn/detail/{article_id}"
        parsed.append(
            {
                "title": title,
                "content": content,
                "published_at": row.get("ctime"),
                "url": url,
            }
        )
        if len(parsed) >= max(1, int(limit)):
            break
    return parsed


def fetch_cls_roll_news(*, limit: int = 30) -> list[dict[str, Any]]:
    params = _request_params(limit)
    _cls_throttle()
    try:
        response = get_shared_http_client().request(
            "GET",
            _signed_url(params),
            headers={
                "User-Agent": _CLS_USER_AGENT,
                "Referer": CLS_REFERER,
                "Accept": "application/json,text/plain,*/*",
            },
            timeout=15,
            retries=0,
        )
        payload = response.json()
    except (HttpClientError, ValueError, TypeError) as exc:
        raise ClsNewsError(f"CLS request failed: {exc}") from exc
    return parse_cls_roll_payload(payload, limit=limit)


class ClsNewsProvider:
    """Adapter from CLS rows to the canonical ``NewsItem`` ingestion shape."""

    name = "cls"

    def fetch(self, limit: int = 30, **_: Any) -> list[NewsItem]:
        items: list[NewsItem] = []
        for row in fetch_cls_roll_news(limit=limit):
            title = _strip_html(str(row.get("title") or ""))
            if not title:
                continue
            content = _strip_html(str(row.get("content") or ""))
            text = " ".join(filter(None, [title, content or ""]))
            confidence = SOURCE_CREDIBILITY.get(self.name, 0.78)
            items.append(
                NewsItem(
                    title=title[:200],
                    summary=content[:300] if content else None,
                    content=content,
                    source=self.name,
                    url=row.get("url"),
                    published_at=_parse_timestamp(row.get("published_at")),
                    sentiment=_guess_sentiment(text),
                    impact_level=_guess_impact_level(text),
                    credibility_score=confidence,
                    news_type="telegraph",
                    source_type="global_telegraph",
                    language="zh",
                    country="CN",
                    source_confidence=confidence,
                )
            )
        return items


__all__ = [
    "CLS_DEFAULT_MIN_INTERVAL_SECONDS",
    "ClsNewsError",
    "ClsNewsProvider",
    "build_cls_sign",
    "fetch_cls_roll_news",
    "parse_cls_roll_payload",
]
