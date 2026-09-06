"""News service internals split from src.services.news_service.

Pure move for NEWS-SPLIT-001; keep function bodies behavior-compatible.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any

from src.services.news.enrich import _guess_impact_level, _guess_sentiment
from src.services.news.models import NewsItem, SOURCE_CREDIBILITY, _http_get, _parse_timestamp, _strip_html

logger = logging.getLogger(__name__)

# ============================================================================
# Provider 基类
# ============================================================================


class NewsProvider:
    name: str = "base"

    def fetch(self, limit: int = 20, **kwargs: Any) -> list[NewsItem]:
        raise NotImplementedError


class DisabledNewsProvider(NewsProvider):
    def __init__(self, name: str) -> None:
        self.name = name

    def fetch(self, limit: int = 20, **kwargs: Any) -> list[NewsItem]:
        del limit, kwargs
        from src.infrastructure.provider_egress import ProviderDisabledError

        raise ProviderDisabledError(self.name)


# ============================================================================
# Provider: 新浪财经 7×24 滚动（电报式）
# ============================================================================


class SinaRollProvider(NewsProvider):
    """新浪财经全球财经直播 / 7×24 滚动（zhibo.sina.com.cn）。

    替代财联社电报（cls 端点 2026-05 下线）。
    zhibo_id=152 是"全球财经新闻"频道，1 分钟左右更新一次。

    实测样例：
      title: "【英特尔扩产EMIB封装产能 推进大规模材料、零部件、设备采购订单】..."
      create_time: "2026-05-29 10:22:10"
      docurl: "https://finance.sina.cn/7x24/2026-05-29/detail-...html"
      tag: [{id, name}]
    """

    name = "sina_roll"
    URL = "https://zhibo.sina.com.cn/api/zhibo/feed"
    ZHIBO_ID = 152  # 7×24 全球财经

    def fetch(self, limit: int = 30, **_: Any) -> list[NewsItem]:
        url = (
            f"{self.URL}?page=1&page_size={limit}"
            f"&zhibo_id={self.ZHIBO_ID}&tag_id=0&dire=f&type=0"
        )
        try:
            raw = _http_get(
                url,
                headers={
                    "Referer": "https://finance.sina.com.cn/7x24/",
                    "Accept": "application/json,text/plain,*/*",
                },
            )
        except RuntimeError as exc:
            raise RuntimeError(f"sina_roll 拉取失败: {exc}") from exc

        try:
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"sina_roll 返回非 JSON: {exc}") from exc

        result = payload.get("result") or {}
        status = (result.get("status") or {}).get("code", -1)
        if status != 0:
            raise RuntimeError(f"sina_roll 错误码: {status}")

        feed = (result.get("data") or {}).get("feed") or {}
        rows = feed.get("list") or []
        items: list[NewsItem] = []
        for row in rows[:limit]:
            rich = row.get("rich_text") or row.get("content") or row.get("title")
            text = _strip_html(rich)
            if not text:
                continue
            # 标题：从 rich_text 切前 80 字（电报常以【...】开头作标题）
            title_match = re.match(r"\s*【([^】]+)】", text)
            if title_match:
                title = title_match.group(1)[:200]
                summary = text[: title_match.end() + 300].strip()
            else:
                title = text[:80]
                summary = text[:300]
            published = _parse_timestamp(row.get("create_time"))
            news_url = row.get("docurl") or row.get("url")
            tag = row.get("tag") or []
            tag_name = (tag[0].get("name") if tag and isinstance(tag[0], dict) else "") or ""
            items.append(
                NewsItem(
                    title=title,
                    summary=summary,
                    content=text,
                    source=self.name,
                    url=news_url,
                    published_at=published,
                    related_industries=tag_name or None,
                    sentiment=_guess_sentiment(text),
                    impact_level=_guess_impact_level(text),
                    credibility_score=SOURCE_CREDIBILITY.get(self.name, 0.7),
                    news_type="telegraph",
                )
            )
        return items


# ============================================================================
# Provider: 东财全球资讯（7x24）
# ============================================================================


class EastmoneyGlobalProvider(NewsProvider):
    """东财全球财经资讯 7x24（np-weblist）。

    参考 Skill 5.3，必须带 req_trace=uuid4()，否则 403。
    """

    name = "eastmoney_global"
    URL = "https://np-weblist.eastmoney.com/comm/web/getFastNewsList"

    def fetch(self, limit: int = 20, **_: Any) -> list[NewsItem]:
        params = {
            "client": "web",
            "biz": "web_724",
            "fastColumn": "102",
            "sortEnd": "",
            "pageSize": str(limit),
            "req_trace": str(uuid.uuid4()),
        }
        query = "&".join(f"{k}={v}" for k, v in params.items())
        url = f"{self.URL}?{query}"
        try:
            raw = _http_get(
                url,
                headers={
                    "Referer": "https://kuaixun.eastmoney.com/",
                    "Accept": "application/json,text/plain,*/*",
                },
            )
        except RuntimeError as exc:
            raise RuntimeError(f"eastmoney_global 拉取失败: {exc}") from exc

        try:
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"eastmoney_global 返回非 JSON: {exc}") from exc

        data = payload.get("data") or {}
        rows = data.get("fastNewsList") or data.get("list") or []
        items: list[NewsItem] = []
        for row in rows[:limit]:
            title = _strip_html(row.get("title"))
            if not title:
                continue
            summary = _strip_html(row.get("summary") or row.get("content"))
            published = _parse_timestamp(
                row.get("showTime") or row.get("publishTime") or row.get("pubdate")
            )
            url = row.get("url") or row.get("shareUrl") or row.get("artUrl")
            items.append(
                NewsItem(
                    title=title[:200],
                    summary=(summary or "")[:300] if summary else None,
                    content=summary,
                    source=self.name,
                    url=url,
                    published_at=published,
                    sentiment=_guess_sentiment(title + " " + (summary or "")),
                    impact_level=_guess_impact_level(title + " " + (summary or "")),
                    credibility_score=SOURCE_CREDIBILITY.get(self.name, 0.7),
                    news_type="global",
                )
            )
        return items


# ============================================================================
# Provider: GDELT DOC 2.0（全球事件雷达）
# ============================================================================


class GdeltProvider(NewsProvider):
    name = "gdelt"

    def fetch(self, limit: int = 20, **kwargs: Any) -> list[NewsItem]:
        from src.services.providers.gdelt_client_service import fetch_gdelt_news

        rows = fetch_gdelt_news(
            query=kwargs.get("query"),
            limit=limit,
            timespan=kwargs.get("timespan", "24h"),
            start_date=kwargs.get("start_date"),
            end_date=kwargs.get("end_date"),
        )
        items: list[NewsItem] = []
        for row in rows:
            title = _strip_html(row.get("title"))
            if not title:
                continue
            summary = _strip_html(row.get("summary") or row.get("content"))
            text = " ".join(filter(None, [title, summary or ""]))
            items.append(
                NewsItem(
                    title=title[:200],
                    summary=(summary or "")[:500] if summary else None,
                    content=summary,
                    source=self.name,
                    url=row.get("url"),
                    published_at=_parse_timestamp(row.get("published_at")),
                    related_industries=row.get("related_industries"),
                    sentiment=_guess_sentiment(text),
                    impact_level=_guess_impact_level(text),
                    credibility_score=SOURCE_CREDIBILITY.get(self.name, 0.70),
                    news_type="global",
                    source_type="mainstream_media",
                    language=row.get("language") or "unknown",
                    country=row.get("country"),
                    source_confidence=SOURCE_CREDIBILITY.get(self.name, 0.70),
                )
            )
        return items


# ============================================================================
# Provider: 巨潮资讯公告
# ============================================================================


class CninfoProvider(NewsProvider):
    name = "cninfo"

    def fetch(self, limit: int = 20, **kwargs: Any) -> list[NewsItem]:
        from src.services.providers.cninfo_client_service import fetch_cninfo_announcements

        ts_codes = kwargs.get("ts_codes")
        if ts_codes:
            rows = []
            per_code_limit = max(1, min(limit, 50))
            for ts_code in ts_codes:
                rows.extend(
                    fetch_cninfo_announcements(
                        ts_code=ts_code,
                        limit=per_code_limit,
                        days=int(kwargs.get("days", 7)),
                        start_date=kwargs.get("start_date"),
                        end_date=kwargs.get("end_date"),
                    )
                )
                time.sleep(0.2)
        else:
            rows = fetch_cninfo_announcements(
                ts_code=kwargs.get("ts_code"),
                limit=limit,
                days=int(kwargs.get("days", 7)),
                start_date=kwargs.get("start_date"),
                end_date=kwargs.get("end_date"),
            )
        items: list[NewsItem] = []
        for row in rows:
            title = _strip_html(row.get("title"))
            if not title:
                continue
            ts_code = row.get("ts_code")
            stock_name = row.get("stock_name")
            metadata = []
            if row.get("category"):
                metadata.append(f"category={row.get('category')}")
            if row.get("org_id"):
                metadata.append(f"orgId={row.get('org_id')}")
            if row.get("announcement_id"):
                metadata.append(f"announcementId={row.get('announcement_id')}")
            summary = f"{stock_name or ''} {title}".strip()
            if metadata:
                summary = f"{summary} ({'; '.join(metadata)})"
            text = f"{title} {summary}"
            items.append(
                NewsItem(
                    title=title[:200],
                    summary=summary[:500],
                    content=summary,
                    source=self.name,
                    url=row.get("url"),
                    published_at=_parse_timestamp(row.get("published_at")),
                    related_ts_codes=ts_code,
                    related_industries=None,
                    sentiment=_guess_sentiment(text),
                    impact_level="HIGH" if any(w in text for w in ("重大", "重组", "收购", "业绩", "停牌")) else _guess_impact_level(text),
                    credibility_score=SOURCE_CREDIBILITY.get(self.name, 0.95),
                    news_type="stock",
                    source_type="official",
                    language="zh",
                    country="CN",
                    source_confidence=SOURCE_CREDIBILITY.get(self.name, 0.95),
                )
            )
        return items


# ============================================================================
# Provider: 东财个股新闻（按 ts_code 拉）
# ============================================================================


class EastmoneyStockNewsProvider(NewsProvider):
    """东财个股新闻流（search-api-web JSONP）。

    参考 Skill 5.1。fetch 时需要传入 ts_codes（list[str]）。
    每个 code 拉 page_size 条，间隔 0.3s 防限流。
    """

    name = "eastmoney_stock"
    URL = "https://search-api-web.eastmoney.com/search/jsonp"

    def fetch(  # type: ignore[override]
        self,
        limit: int = 20,
        *,
        ts_codes: list[str] | None = None,
        **_: Any,
    ) -> list[NewsItem]:
        if not ts_codes:
            return []

        items: list[NewsItem] = []
        for ts_code in ts_codes:
            code = ts_code.split(".")[0]  # 600000.SH -> 600000
            try:
                items.extend(self._fetch_one(code, ts_code, limit=limit))
            except Exception:  # noqa: BLE001
                logger.warning("failed to fetch eastmoney stock news ts_code=%s code=%s", ts_code, code, exc_info=True)
                continue
            # A-3 ③:限流由东财 Part B _em_throttle(≥1s·_fetch_one 内 eastmoney_get_bytes)承担,不再本地 sleep
        return items

    def _fetch_one(self, code: str, ts_code: str, *, limit: int) -> list[NewsItem]:
        cb = "jQuery_news"
        inner = json.dumps(
            {
                "uid": "",
                "keyword": code,
                "type": ["cmsArticleWebOld"],
                "client": "web",
                "clientType": "web",
                "clientVersion": "curr",
                "param": {
                    "cmsArticleWebOld": {
                        "searchScope": "default",
                        "sort": "default",
                        "pageIndex": 1,
                        "pageSize": limit,
                        "preTag": "",
                        "postTag": "",
                    }
                },
            },
            separators=(",", ":"),
            ensure_ascii=False,
        )
        from urllib.parse import quote

        url = f"{self.URL}?cb={cb}&param={quote(inner)}"
        # A-3 ③(生命线):走东财 Part B 节流入口(_em_throttle ≥1s+jitter·防封),替代裸 _http_get+0.3s sleep
        from src.services.providers.eastmoney_client_service import eastmoney_get_bytes

        raw = eastmoney_get_bytes(url, referer="https://so.eastmoney.com/", accept="*/*")
        text = raw.decode("utf-8", errors="replace")
        # 剥 JSONP
        try:
            json_str = text[text.index("(") + 1 : text.rindex(")")]
        except ValueError:
            json_str = text  # 兜底：可能就是纯 JSON
        try:
            payload = json.loads(json_str)
        except json.JSONDecodeError:
            return []

        article_payload = payload.get("result", {}).get("cmsArticleWebOld", [])
        if isinstance(article_payload, dict):
            articles = article_payload.get("list", []) or []
        elif isinstance(article_payload, list):
            articles = article_payload
        else:
            articles = []
        items: list[NewsItem] = []
        for a in articles[:limit]:
            title = _strip_html(a.get("title"))
            if not title:
                continue
            summary = _strip_html(a.get("content"))
            published = _parse_timestamp(a.get("date") or a.get("showTime"))
            items.append(
                NewsItem(
                    title=title[:200],
                    summary=(summary or "")[:300] if summary else None,
                    content=summary,
                    source=self.name,
                    url=a.get("url"),
                    published_at=published,
                    related_ts_codes=ts_code,
                    sentiment=_guess_sentiment(title + " " + (summary or "")),
                    impact_level=_guess_impact_level(title + " " + (summary or "")),
                    credibility_score=SOURCE_CREDIBILITY.get(self.name, 0.7),
                    news_type="stock",
                )
            )
        return items


# ============================================================================
# Provider: Tushare 兜底（保留）
# ============================================================================


class TushareNewsProvider(NewsProvider):
    name = "tushare"

    # 修复车B SF-5:源不可用一次性 log(每轮 sync 重复告警只留一条·进程级);_call_api 失败改上抛
    _unavailable_logged = False

    @classmethod
    def _log_unavailable_once(cls, reason: str) -> None:
        if not cls._unavailable_logged:
            logger.warning("tushare news provider unavailable (%s); returning empty honestly", reason)
            cls._unavailable_logged = True

    def fetch(self, limit: int = 20, **_: Any) -> list[NewsItem]:
        try:
            from src.infrastructure.tushare_client import TushareClientError
            from src.services.ops import config_service
        except Exception:  # noqa: BLE001
            # 环境缺依赖=不可用而非「没新闻」:诚实空 + 一次性 log(SF-5)
            self._log_unavailable_once("import_failed")
            return []
        try:
            client = config_service.make_system_tushare_client()
        except TushareClientError:
            # 未配 token=不可用:诚实空 + 一次性 log(SF-5·不该计成 sync 错误)
            self._log_unavailable_once("token_not_configured")
            return []
        # SF-5:_call_api 失败(网络/限频/接口变更)不再吞成 []——上抛归入 sync_errors,
        # source health 记 FAIL(源熄火不再伪装「没新闻」)
        rows = client._call_api("news", src="sina", start_date=None, end_date=None)  # noqa: SLF001
        items: list[NewsItem] = []
        for row in rows[:limit]:
            title = _strip_html(row.get("title"))
            if not title:
                continue
            content = _strip_html(row.get("content"))
            published = _parse_timestamp(row.get("datetime"))
            items.append(
                NewsItem(
                    title=title[:200],
                    summary=(content or "")[:300] if content else None,
                    content=content,
                    source=self.name,
                    url=row.get("url"),
                    published_at=published,
                    sentiment=_guess_sentiment(title + " " + (content or "")),
                    impact_level=_guess_impact_level(title + " " + (content or "")),
                    credibility_score=SOURCE_CREDIBILITY.get(self.name, 0.6),
                    news_type="other",
                )
            )
        return items


# ============================================================================
# 情绪 / 影响等级（保留旧逻辑）
# ============================================================================

# ============================================================================
# Provider 工厂 + 同步入口
# ============================================================================


def _build_provider(name: str) -> NewsProvider | None:
    if name == "sina_roll":
        return SinaRollProvider()
    if name == "rss_track":
        from src.services.news.rss_track_provider import RssTrackProvider  # A-4·延迟 import 防环

        return RssTrackProvider()
    if name == "eastmoney_global":
        return EastmoneyGlobalProvider()
    if name == "eastmoney_stock":
        return EastmoneyStockNewsProvider()
    if name == "gdelt":
        from src.infrastructure.provider_egress import provider_policy

        return GdeltProvider() if provider_policy("gdelt").enabled else DisabledNewsProvider("gdelt")
    if name == "cninfo":
        return CninfoProvider()
    if name == "tushare":
        return TushareNewsProvider()
    if name == "cls":
        from src.services.news.cls_provider import ClsNewsProvider

        return ClsNewsProvider()
    return None


__all__ = [
    "NewsProvider",
    "DisabledNewsProvider",
    "SinaRollProvider",
    "EastmoneyGlobalProvider",
    "GdeltProvider",
    "CninfoProvider",
    "EastmoneyStockNewsProvider",
    "TushareNewsProvider",
    "_build_provider",
]
