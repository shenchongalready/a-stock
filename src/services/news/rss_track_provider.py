"""A-4 全球赛道 RSS provider(spec §二 A-4 定稿+复核补丁·C 线前置)。

源=data/rss_track_sources.json(移植自 simonlin1212/investment-news·MIT·108 源/12 赛道·hint 平铺):
- 走 http_client 基座拉 feed;feedparser 解析、装不上 stdlib xml.etree 兜底(只求不崩·质量降级 →
  健康上报标 parser='fallback',别让兜底源静默产脏数据)。
- URL 去重拉一次(几个源跨赛道重复)·sector_hint=首次 hint(D-4 单值·多值走 news_theme_tags)。
- redline 合规过滤(必做):标题/正文命中 redline_keywords(赌博/博彩/crypto/色情…)→ 丢弃不入库
  (EXECUTION-BOUNDARY 延伸);清单读文件、可扩。
- 失败隔离:逐源独立超时·一源挂/parse 失败不拖死其余 → per-源健康 FAIL(source_key='rss:<name>');
  **全局熔断**:单轮失败源占比 > 30%(网络性故障:代理挂/DNS 劫持)→ 中断本轮 + 整体告警(raise·
  丢弃残缺批·URL 去重幂等下轮重拉)。
- 死源:源条目带 "retired": true → 跳过不拉不告警(Codex 存活抽查后回填基线)。
- 12 赛道 coverage 聚合:fetch 后 per-hint 计数上报(缺赛道列 error_message)。
hint↔topic 对照表(data/ 下静态 yaml)只就位不消费——消费是 C-3 的活(本模块零引用·测试钉)。
"""
from __future__ import annotations

import json
import logging
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from email.utils import parsedate_to_datetime

from src.services.news.models import UA, NewsItem, _http_get, _parse_timestamp, _strip_html
from src.services.news.providers import NewsProvider

logger = logging.getLogger(__name__)

try:  # feedparser 首选(纯 Python);缺则 stdlib 兜底(标 parser='fallback')
    import feedparser  # type: ignore

    _HAS_FEEDPARSER = True
except ImportError:  # pragma: no cover - 环境相关
    feedparser = None  # type: ignore
    _HAS_FEEDPARSER = False

SOURCES_PATH = Path("data/rss_track_sources.json")
CIRCUIT_BREAK_RATIO = 0.30  # 补一:单轮失败源占比阈值 → 全局熔断
_CACHE: dict[str, Any] = {"config": None}

# 派工补条①:**全套浏览器头**(非仅 UA)——Semiconductor Today 单 UA 救不回、全套头才活;
# 参考项目 fetch.py 同为 UA+Accept。不依赖 _http_get 默认头(测试钉)。
_BROWSER_HEADERS = {
    "User-Agent": UA,  # Chrome(models.UA)
    "Accept": "application/rss+xml,application/atom+xml,application/xml,text/xml,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}
# ③ locale=en-US/US:en(Codex 复测证):8 个降级源全英文站——zh-CN 版返空 feed(只救回 4)、US:en 救全 8
GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
# ④ 并行:native 各异域安全并发;Google News 降级串行(全打 news.google.com 一个 host·并行必被限流)
NATIVE_MAX_WORKERS = 24


def load_rss_config(path: Path | None = None) -> dict[str, Any]:
    if _CACHE["config"] is None or path is not None:
        config = json.loads((path or SOURCES_PATH).read_text(encoding="utf-8"))
        if path is None:
            _CACHE["config"] = config
        else:
            return config
    return _CACHE["config"]


def reset_rss_config_cache() -> None:
    _CACHE["config"] = None


def dedup_sources_by_url(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """跨赛道重复源(Engadget/少数派/IEEE Spectrum…)按 URL 去重拉一次·sector_hint=首次 hint。"""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for source in sources or []:
        url = str(source.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        out.append(source)
    return out


def hits_redline(text_value: str, redline_keywords: list[str]) -> bool:
    lowered = str(text_value or "").lower()
    return any(str(kw).lower() in lowered for kw in redline_keywords or [] if kw)


_GOOGLE_LINK_RE = None  # 惰性编译


def _resolve_google_link(entry: dict[str, Any]) -> str | None:
    """Google News entry 的 <link> 是 news.google.com 跳转;直连一般在 description 的 <a href>。
    解不到 → None(保留 google URL·诚实降级)。"""
    global _GOOGLE_LINK_RE
    if _GOOGLE_LINK_RE is None:
        import re

        _GOOGLE_LINK_RE = re.compile(r'href="(https?://(?!news\.google\.com)[^"]+)"')
    match = _GOOGLE_LINK_RE.search(str(entry.get("summary") or ""))
    return match.group(1) if match else None


# 修复车追加(2026-07-10)·36氪 RSS 时间格式「YYYY-MM-DD HH:MM:SS  +0800」(空格分隔+偏移·
# 空白数量不定)——RFC822 与通用解析都不认,漏它=持续新增 NULL published_at(DI-5 同源)
_KR36_TS_RE = None  # 惰性编译


def _rss_timestamp(value: Any) -> datetime | None:
    """RSS 时间:RFC822(pubDate 标准·models._parse_timestamp 不支持)优先 → 36氪式
    空格分隔+偏移 → 通用解析。取墙钟、舍偏移(与 RFC822 分支 replace(tzinfo=None) 同口径)。"""
    if not value:
        return None
    text = str(value).strip()
    try:
        parsed = parsedate_to_datetime(text)
        return parsed.replace(tzinfo=None) if parsed else None
    except (TypeError, ValueError):
        pass
    global _KR36_TS_RE
    if _KR36_TS_RE is None:
        import re

        _KR36_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})(?:\s*[+-]\d{4})?$")
    m = _KR36_TS_RE.match(text)
    if m:
        try:
            return datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            pass
    return _parse_timestamp(text)


def parse_feed_entries(raw: bytes) -> tuple[list[dict[str, Any]], str]:
    """feed bytes → (entries[{title,link,summary,published}], parser 标记)。"""
    if _HAS_FEEDPARSER:
        parsed = feedparser.parse(raw)
        entries = [
            {
                "title": getattr(e, "title", None) or (e.get("title") if isinstance(e, dict) else None),
                "link": getattr(e, "link", None) or (e.get("link") if isinstance(e, dict) else None),
                "summary": getattr(e, "summary", None) or (e.get("summary") if isinstance(e, dict) else None),
                "published": getattr(e, "published", None) or (e.get("published") if isinstance(e, dict) else None),
            }
            for e in parsed.entries
        ]
        return entries, "feedparser"
    return _parse_feed_stdlib(raw), "fallback"


def _is_feed_document(raw: bytes) -> bool:
    """② 假绿判据:根元素是 rss/feed/RDF 才算真 feed;HTML/错误页(多为非 well-formed XML)→ False。"""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return False
    tag = root.tag.lower()
    return tag.endswith("rss") or tag.endswith("feed") or tag.endswith("rdf")


def _parse_feed_stdlib(raw: bytes) -> list[dict[str, Any]]:
    """stdlib 兜底:RSS 2.0 <item> + Atom <entry>。只求不崩;质量降级由 parser='fallback' 标记。"""
    entries: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return entries
    ns_atom = "{http://www.w3.org/2005/Atom}"
    for item in root.iter("item"):  # RSS 2.0
        link = item.findtext("link")
        entries.append(
            {
                "title": item.findtext("title"),
                "link": link.strip() if link else None,
                "summary": item.findtext("description"),
                "published": item.findtext("pubDate"),
            }
        )
    if not entries:
        for entry in root.iter(f"{ns_atom}entry"):  # Atom
            link_el = entry.find(f"{ns_atom}link")
            entries.append(
                {
                    "title": entry.findtext(f"{ns_atom}title"),
                    "link": link_el.get("href") if link_el is not None else None,
                    "summary": entry.findtext(f"{ns_atom}summary") or entry.findtext(f"{ns_atom}content"),
                    "published": entry.findtext(f"{ns_atom}published") or entry.findtext(f"{ns_atom}updated"),
                }
            )
    return entries


class RssTrackProvider(NewsProvider):
    """全球赛道 RSS(108 源/12 赛道·统一 source='rss_track'·url 溯源;健康 per-源上报)。"""

    name = "rss_track"

    def __init__(self, *, config: dict[str, Any] | None = None):
        self._config = config or load_rss_config()

    def fetch(self, limit: int = 6, **_: Any) -> list[NewsItem]:
        """③ 基线全 config-drive:sources(原生·全套头直抓)/ google_news_fallback(native 失败降级)/
        retired_sources(跳过不告警)——都读源文件、零硬编码;告警只对「三清单外新增死源」+ 全局熔断。"""
        config = self._config
        fetch_cfg = config.get("fetch") or {}
        per_source = int(fetch_cfg.get("per_source") or limit or 6)
        timeout = int(fetch_cfg.get("timeout") or 15)
        recent_days = int(fetch_cfg.get("recent_days") or 7)
        redline = config.get("redline_keywords") or []
        cutoff = datetime.now() - timedelta(days=recent_days)
        fallback_by_url = {str(s.get("url")): s for s in config.get("google_news_fallback") or []}
        retired_urls = {str(s.get("url")) for s in config.get("retired_sources") or []}

        sources = [
            s
            for s in dedup_sources_by_url(config.get("sources") or [])
            if not s.get("retired") and str(s.get("url")) not in retired_urls
        ]
        items: list[NewsItem] = []
        failed = 0
        redline_dropped = 0
        hint_counts: dict[str, int] = {}
        degrade_queue: list[tuple[dict[str, Any], dict[str, Any], Exception]] = []

        def _collect(source: dict[str, Any], entries: list[dict[str, Any]], parser: str, *, degraded: bool) -> None:
            nonlocal redline_dropped
            for entry in entries[:per_source]:
                item = self._entry_to_item(entry, source=source, cutoff=cutoff)
                if item is None:
                    continue
                if hits_redline(f"{item.title} {item.summary or ''} {item.content or ''}", redline):
                    redline_dropped += 1  # 合规:命中红线丢弃不入库
                    continue
                items.append(item)
                hint_counts[item.sector_hint or "?"] = hint_counts.get(item.sector_hint or "?", 0) + 1
            # 降级源:健康 degraded + parser='google_news' 标记(内容瘦身·非 FAIL 非 OK 假象)
            self._report_source_health(
                source, status="DEGRADED" if degraded else "OK", parser=parser, sample_size=len(entries)
            )

        # ④ native 并行(各异域安全);条目处理/健康上报回主线程串行(免锁)
        # legit 独立并发(最后清理车重盘 2026-07-09·留):失败三路分流(成功收集/blocked 源入降级
        # 队列/清单外 FAIL 告警)+ 池后 Google News 降级串行段——run_parallel_pool 的 run_one 返回
        # dict 模式装不下该分流语义,硬并损失失败隔离的直读性
        with ThreadPoolExecutor(max_workers=min(NATIVE_MAX_WORKERS, max(4, len(sources)))) as pool:
            futures = {pool.submit(self._fetch_source, s, timeout=timeout): s for s in sources}
            for future in as_completed(futures):
                source = futures[future]
                try:
                    entries, parser = future.result()
                    _collect(source, entries, parser, degraded=False)
                except Exception as native_exc:  # noqa: BLE001 - 失败隔离:一源挂不拖死其余
                    fallback = fallback_by_url.get(str(source.get("url")))
                    if fallback:  # 仅 blocked 清单内源降级(禁全量走 Google News)
                        degrade_queue.append((source, fallback, native_exc))
                    else:
                        failed += 1  # 三清单外新增死源 → FAIL 告警
                        self._report_source_health(source, status="FAIL", error=str(native_exc)[:300])
                        logger.warning("rss source failed name=%s: %s", source.get("name"), native_exc)

        # ④ Google News 降级串行(全打 news.google.com 一个 host·并行必被限流)
        for source, fallback, native_exc in degrade_queue:
            try:
                entries, parser = self._fetch_google_news(fallback, timeout=timeout)
                _collect(source, entries, parser, degraded=True)
            except Exception as fb_exc:  # noqa: BLE001 - native+降级双挂 → 才算死
                failed += 1
                self._report_source_health(
                    source, status="FAIL", error=f"native: {str(native_exc)[:150]}; google_news: {str(fb_exc)[:150]}"
                )
                logger.warning("rss source failed(native+fallback) name=%s", source.get("name"))

        # 补一:全局熔断——并行汇总后重算失败占比(降级成功不算失败);>30% 丢弃本轮 + 整体告警
        if sources and failed / len(sources) > CIRCUIT_BREAK_RATIO:
            self._report_coverage(hint_counts, circuit_broken=True)
            raise RuntimeError(
                f"rss_track circuit break: {failed}/{len(sources)} sources failed (> {CIRCUIT_BREAK_RATIO:.0%})"
            )
        if redline_dropped:
            logger.info("rss_track redline dropped %d items", redline_dropped)
        self._report_coverage(hint_counts, circuit_broken=False)
        return items

    def _fetch_source(self, source: dict[str, Any], *, timeout: int) -> tuple[list[dict[str, Any]], str]:
        # ① 全套浏览器头(UA+Accept+Accept-Language)——单 UA 不够(Semiconductor Today 实证)
        raw = _http_get(str(source["url"]), headers=_BROWSER_HEADERS, timeout=timeout)
        entries, parser = parse_feed_entries(raw)
        # ② 假绿修:202-html/错误页会解析出 0 entries——非-feed 文档要当 native 失败(触发降级/FAIL),
        # 不是当 OK-空;合法「真 feed 0 item(date-filter 前就空)」仍算 OK 不降级。
        if not entries and not _is_feed_document(raw):
            raise RuntimeError("non-feed response (html/error page)")
        return entries, parser

    def _fetch_google_news(self, fallback: dict[str, Any], *, timeout: int) -> tuple[list[dict[str, Any]], str]:
        """② Google News 降级(仅 blocked 清单源):rss/search?q=<proxy_query>&hl=en-US&gl=US&ceid=US:en
        (8 源全英文站·zh-CN 返空);entry link 是 google 跳转 → 尽量解直连(A-1/dedup 用);瘦身可接受。"""
        from urllib.parse import quote

        url = GOOGLE_NEWS_RSS.format(query=quote(str(fallback.get("proxy_query") or "")))
        raw = _http_get(url, headers=_BROWSER_HEADERS, timeout=timeout)
        entries, _ = parse_feed_entries(raw)
        for entry in entries:
            direct = _resolve_google_link(entry)
            if direct:
                entry["link"] = direct
        return entries, "google_news"

    def _entry_to_item(self, entry: dict[str, Any], *, source: dict[str, Any], cutoff: datetime) -> NewsItem | None:
        # ① blocker 修:models._strip_html 对空/纯空白/纯标签输入返 **None**(尾部 `text or None`)
        # → 裸 .strip() 首源即崩;调用点 `or ""` 兜底(不动共享函数语义)。
        title = (_strip_html(str(entry.get("title") or "")) or "").strip()
        link = str(entry.get("link") or "").strip() or None
        if not title:
            return None
        published = _rss_timestamp(entry.get("published"))
        if published is not None and published < cutoff:
            return None  # recent_days 窗口外;无日期保留(诚实:不猜时间)
        summary = (_strip_html(str(entry.get("summary") or "")) or "").strip() or None
        return NewsItem(
            title=title,
            summary=summary[:2000] if summary else None,
            content=None,
            source=self.name,  # 统一 profile;原源经 url 溯源、健康按 rss:<name> 上报
            url=link,
            published_at=published,
            news_type="global_track",
            language=None,
            country=None,
            sector_hint=str(source.get("hint") or "") or None,
        )

    def _report_source_health(
        self,
        source: dict[str, Any],
        *,
        status: str,
        parser: str | None = None,
        sample_size: int | None = None,
        error: str | None = None,
    ) -> None:
        try:
            from src.services.data_sync.data_source_health_service import record_source_health

            note = f"parser={parser}" if parser == "fallback" else None  # 兜底解析显式标记
            record_source_health(
                source_key=f"rss:{source.get('name')}",
                label=f"RSS·{source.get('name')}({source.get('hint')})",
                category="news_rss",
                status=status,
                endpoint=str(source.get("url") or "")[:500],
                sample_size=sample_size,
                error_message=error or note,
            )
        except Exception:  # noqa: BLE001 - 健康上报失败不影响抓取
            logger.debug("rss health report failed name=%s", source.get("name"), exc_info=True)

    def _report_coverage(self, hint_counts: dict[str, int], *, circuit_broken: bool) -> None:
        """12 赛道 coverage 聚合:缺失赛道列进 error_message(诚实·不显 OK 假象)。"""
        try:
            from src.services.data_sync.data_source_health_service import record_source_health

            all_hints = [str(i.get("key")) for i in (self._config.get("industries") or [])]
            missing = [h for h in all_hints if not hint_counts.get(h)]
            status = "FAIL" if circuit_broken else ("DEGRADED" if missing else "OK")
            record_source_health(
                source_key="rss_track:coverage",
                label="RSS 赛道覆盖(12)",
                category="news_rss",
                status=status,
                sample_size=len(all_hints) - len(missing),
                error_message=(f"missing hints: {','.join(missing)}" if missing else None),
            )
        except Exception:  # noqa: BLE001
            logger.debug("rss coverage report failed", exc_info=True)
