"""A-4 · RSS provider(redline 丢弃/兜底标 parser/URL 去重/全局熔断/hint 随文/GDELT 降级/对照表只就位)。无真库无网。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import src.services.news.rss_track_provider as rss
from src.services.news.rss_track_provider import RssTrackProvider

pytestmark = pytest.mark.unit


def _rfc822(hours_ago: int) -> str:
    # 时间炸弹修(2026-07-14):pubDate 相对 now 动态生成·恒落 recent_days=7 窗内。
    # 原硬编码 06 Jul 2026 超窗后被 _entry_to_item stale 过滤 = 6 测全红(provider 行为正确·不动)。
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%a, %d %b %Y %H:%M:%S GMT")


_RSS_XML = f"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>t</title>
<item><title>OpenAI releases new model</title><link>https://x.com/a1</link>
<description>desc</description><pubDate>{_rfc822(1)}</pubDate></item>
<item><title>Casino gambling crypto jackpot</title><link>https://x.com/a2</link>
<description>online casino</description><pubDate>{_rfc822(2)}</pubDate></item>
</channel></rss>""".encode()


def _config(sources, redline=("赌博", "casino", "crypto")):
    return {
        "fetch": {"per_source": 6, "timeout": 15, "recent_days": 7},
        "industries": [{"key": k, "name": k} for k in ("ai", "semi", "robot", "auto", "energy", "bio", "space", "security", "tech", "consumer", "macro", "science")],
        "sources": sources,
        "redline_keywords": list(redline),
    }


def _quiet_health(monkeypatch):
    calls: list = []
    monkeypatch.setattr(RssTrackProvider, "_report_source_health", lambda self, source, **kw: calls.append({"name": source.get("name"), **kw}))
    monkeypatch.setattr(RssTrackProvider, "_report_coverage", lambda self, counts, **kw: calls.append({"coverage": dict(counts), **kw}))
    return calls


# ─────────────── redline 合规过滤:命中丢弃不入库 ───────────────
def test_redline_hit_dropped(monkeypatch):
    provider = RssTrackProvider(config=_config([{"name": "OpenAI", "hint": "ai", "type": "rss", "url": "https://x.com/feed"}]))
    _quiet_health(monkeypatch)
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: _RSS_XML)
    items = provider.fetch()
    assert len(items) == 1 and items[0].title == "OpenAI releases new model"  # casino/crypto 条被丢弃
    assert items[0].sector_hint == "ai" and items[0].source == "rss_track"  # hint 随文
    assert items[0].published_at is not None  # RFC822 pubDate 解析成功(recent_days 窗口可用)


# ─────────────── 解析:feedparser 缺 → stdlib 兜底 + 标 parser='fallback' ───────────────
def test_stdlib_fallback_parses_and_flags():
    entries, parser = rss.parse_feed_entries(_RSS_XML)
    if not rss._HAS_FEEDPARSER:  # 当前 venv 未装 → 真实主路径
        assert parser == "fallback"
    assert len(entries) == 2 and entries[0]["title"] == "OpenAI releases new model"
    assert entries[0]["link"] == "https://x.com/a1"


def test_fallback_parses_atom():
    atom = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
    <entry><title>Atom entry</title><link href="https://x.com/b1"/><summary>s</summary>
    <published>2026-07-06T08:00:00Z</published></entry></feed>"""
    entries = rss._parse_feed_stdlib(atom)
    assert entries[0]["title"] == "Atom entry" and entries[0]["link"] == "https://x.com/b1"


def test_fallback_health_carries_parser_flag(monkeypatch):
    provider = RssTrackProvider(config=_config([{"name": "S1", "hint": "ai", "type": "rss", "url": "https://x.com/feed"}]))
    calls = _quiet_health(monkeypatch)
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: _RSS_XML)
    monkeypatch.setattr(rss, "_HAS_FEEDPARSER", False)
    provider.fetch()
    ok = next(c for c in calls if c.get("name") == "S1")
    assert ok["status"] == "OK" and ok["parser"] == "fallback"  # 兜底不静默


# ─────────────── URL 去重跨赛道:拉一次·sector_hint=首次 hint ───────────────
def test_url_dedup_first_hint_wins(monkeypatch):
    sources = [
        {"name": "Engadget", "hint": "tech", "type": "rss", "url": "https://x.com/same"},
        {"name": "Engadget消费", "hint": "consumer", "type": "rss", "url": "https://x.com/same"},  # 重复 URL
        {"name": "IEEE", "hint": "semi", "type": "rss", "url": "https://x.com/ieee"},
    ]
    deduped = rss.dedup_sources_by_url(sources)
    assert [s["hint"] for s in deduped] == ["tech", "semi"]  # 首次 hint 保留、重复 URL 只拉一次

    provider = RssTrackProvider(config=_config(sources, redline=()))
    _quiet_health(monkeypatch)
    fetched_urls: list = []
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: fetched_urls.append(url) or _RSS_XML)
    items = provider.fetch()
    assert set(fetched_urls) == {"https://x.com/same", "https://x.com/ieee"} and len(fetched_urls) == 2  # 2 次非 3 次(并行乱序·set 断)
    assert {i.sector_hint for i in items} == {"tech", "semi"}  # 重复 URL 用首次 hint


# ─────────────── 失败隔离 + 全局熔断(>30%) ───────────────
def test_single_source_failure_isolated(monkeypatch):
    sources = [{"name": f"S{i}", "hint": "ai", "type": "rss", "url": f"https://x.com/{i}"} for i in range(4)]
    provider = RssTrackProvider(config=_config(sources, redline=()))
    calls = _quiet_health(monkeypatch)

    def flaky(url, **kw):
        if url.endswith("/0"):
            raise RuntimeError("dns fail")
        return _RSS_XML

    monkeypatch.setattr(rss, "_http_get", flaky)
    items = provider.fetch()  # 1/4=25% ≤ 30% → 不熔断
    assert len(items) == 3 * 2  # 其余 3 源正常(每源 2 条)
    assert any(c.get("status") == "FAIL" and c.get("name") == "S0" for c in calls)  # per-源 FAIL 上报


def test_global_circuit_break_over_30_percent(monkeypatch):
    sources = [{"name": f"S{i}", "hint": "ai", "type": "rss", "url": f"https://x.com/{i}"} for i in range(10)]
    provider = RssTrackProvider(config=_config(sources, redline=()))
    _quiet_health(monkeypatch)
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: (_ for _ in ()).throw(RuntimeError("proxy down")))
    with pytest.raises(RuntimeError, match="circuit break"):
        provider.fetch()  # 连续失败 → 4/10 > 30% 即中断本轮、不逐源硬耗


def test_fetch_sends_full_browser_headers(monkeypatch):
    # ① 全套浏览器头(非仅 UA·Semiconductor Today 单 UA 救不回):UA+Accept+Accept-Language 防退化
    provider = RssTrackProvider(config=_config([{"name": "S1", "hint": "ai", "type": "rss", "url": "https://x.com/feed"}], redline=()))
    _quiet_health(monkeypatch)
    cap: list = []

    def capture(url, *, headers=None, timeout=15):
        cap.append(headers or {})
        return _RSS_XML

    monkeypatch.setattr(rss, "_http_get", capture)
    provider.fetch()
    h = cap[0]
    assert (h.get("User-Agent") or "").startswith("Mozilla/5.0") and "Chrome" in h["User-Agent"]
    assert h.get("Accept") == "application/rss+xml,application/atom+xml,application/xml,text/xml,*/*"
    assert h.get("Accept-Language") == "en-US,en;q=0.9"


def test_retired_source_skipped(monkeypatch):
    # ③ config-drive:retired_sources 顶层清单(源文件)+ 条目内 retired 键都跳过、不拉不告警
    config = _config(
        [
            {"name": "Dead", "hint": "ai", "type": "rss", "url": "https://x.com/dead", "retired": True},
            {"name": "DeadListed", "hint": "robot", "type": "rss", "url": "https://x.com/dead2"},
            {"name": "Live", "hint": "ai", "type": "rss", "url": "https://x.com/live"},
        ]
    )
    config["retired_sources"] = [{"name": "DeadListed", "hint": "robot", "url": "https://x.com/dead2", "reason": "WAF"}]
    provider = RssTrackProvider(config=config)
    _quiet_health(monkeypatch)
    fetched: list = []
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: fetched.append(url) or _RSS_XML)
    provider.fetch()
    assert fetched == ["https://x.com/live"]  # 两种 retired 都不拉


# ─────────────── ② Google News 降级(仅 blocked 清单·native 失败才降) ───────────────
_GN_XML = f"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Blocked source article</title>
<link>https://news.google.com/rss/articles/abc123</link>
<description>&lt;a href="https://www.marktechpost.com/real-article"&gt;full&lt;/a&gt; snippet</description>
<pubDate>{_rfc822(1)}</pubDate></item></channel></rss>""".encode()


def _fallback_config():
    config = _config([{"name": "MarkTechPost", "hint": "ai", "type": "rss", "url": "https://www.marktechpost.com/feed/"}], redline=())
    config["google_news_fallback"] = [
        {"name": "MarkTechPost", "hint": "ai", "url": "https://www.marktechpost.com/feed/", "proxy": "google_news", "proxy_query": "site:marktechpost.com"}
    ]
    return config


def test_google_news_fallback_on_native_block(monkeypatch):
    provider = RssTrackProvider(config=_fallback_config())
    calls = _quiet_health(monkeypatch)
    fetched: list = []

    def gated(url, *, headers=None, timeout=15):
        fetched.append(url)
        if url.startswith("https://www.marktechpost.com"):
            raise RuntimeError("403 WAF")  # native 被硬拦(降级 URL 是 news.google.com、不误伤)
        return _GN_XML

    monkeypatch.setattr(rss, "_http_get", gated)
    items = provider.fetch()
    assert "news.google.com/rss/search?q=site%3Amarktechpost.com&hl=en-US&gl=US&ceid=US:en" in fetched[1]  # ③ locale=en-US/US:en(zh-CN 只救 4·US:en 救全 8)
    assert items[0].url == "https://www.marktechpost.com/real-article"  # 解跳转取直连(A-1/dedup 用)
    assert items[0].sector_hint == "ai"  # hint 保留原源
    health = next(c for c in calls if c.get("name") == "MarkTechPost")
    assert health["status"] == "DEGRADED" and health["parser"] == "google_news"  # 降级诚实标


def test_non_fallback_source_never_degrades(monkeypatch):
    # 禁全量走 Google News:三清单外源失败 → FAIL(新增死源告警)、不降级(加 3 正常源稀释免触熔断)
    sources = [{"name": "Plain", "hint": "ai", "type": "rss", "url": "https://x.com/plain"}] + [
        {"name": f"OK{i}", "hint": "ai", "type": "rss", "url": f"https://x.com/ok{i}"} for i in range(3)
    ]
    provider = RssTrackProvider(config=_config(sources, redline=()))
    calls = _quiet_health(monkeypatch)
    fetched: list = []

    def gated(url, *, headers=None, timeout=15):
        fetched.append(url)
        if url.endswith("/plain"):
            raise RuntimeError("403")
        return _RSS_XML

    monkeypatch.setattr(rss, "_http_get", gated)
    provider.fetch()
    assert not any("news.google.com" in u for u in fetched)  # 无 google 降级请求
    assert any(c.get("status") == "FAIL" and c.get("name") == "Plain" for c in calls)


def test_fallback_double_failure_is_fail(monkeypatch):
    config = _fallback_config()
    config["sources"] += [{"name": f"OK{i}", "hint": "ai", "type": "rss", "url": f"https://x.com/ok{i}"} for i in range(3)]  # 稀释免熔断
    provider = RssTrackProvider(config=config)
    calls = _quiet_health(monkeypatch)

    def gated(url, *, headers=None, timeout=15):
        if url.startswith("https://x.com/ok"):
            return _RSS_XML
        raise RuntimeError("both down")  # native + google_news 双挂

    monkeypatch.setattr(rss, "_http_get", gated)
    provider.fetch()
    fail = next(c for c in calls if c.get("name") == "MarkTechPost")
    assert fail["status"] == "FAIL" and "google_news" in (fail.get("error") or "")  # 双挂才算死·error 带两段


def test_resolve_google_link():
    entry = {"summary": '<a href="https://real.site/article">t</a>', "link": "https://news.google.com/x"}
    assert rss._resolve_google_link(entry) == "https://real.site/article"
    assert rss._resolve_google_link({"summary": '<a href="https://news.google.com/y">t</a>'}) is None  # 只剩 google → 保留跳转(诚实)


# ─────────────── A-4-FIX ①:空/纯标签 title/summary 不崩(_strip_html 返 None 的洞) ───────────────
_EMPTY_FIELDS_XML = b"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title></title><link>https://x.com/e1</link><description>d</description></item>
<item><title>&lt;b&gt;&lt;/b&gt;</title><link>https://x.com/e2</link></item>
<item><title>Valid title</title><link>https://x.com/e3</link></item>
<item><title>No summary item</title><link>https://x.com/e4</link><description>  </description></item>
</channel></rss>"""


def test_empty_title_summary_do_not_crash(monkeypatch):
    # blocker(DB gate ④):models._strip_html 空/纯标签输入返 None → 裸 .strip() 首源崩;修后不崩
    provider = RssTrackProvider(config=_config([{"name": "S1", "hint": "ai", "type": "rss", "url": "https://x.com/feed"}], redline=()))
    _quiet_health(monkeypatch)
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: _EMPTY_FIELDS_XML)
    items = provider.fetch()  # 修前:AttributeError 'NoneType' .strip()
    assert [i.title for i in items] == ["Valid title", "No summary item"]  # 空/纯标签 title 跳过
    assert items[1].summary is None  # 纯空白 summary → None 入库(不造假空串)


# ─────────────── A-4-FIX ②:202-html 假绿 → 视 native 失败 ───────────────
_HTML_PAGE = b"<html><head><title>Access denied</title></head><body>WAF page</body></html>"
_EMPTY_FEED = b'<?xml version="1.0"?><rss version="2.0"><channel><title>empty</title></channel></rss>'


def test_html_response_triggers_fallback(monkeypatch):
    # 202-html(MarkTechPost 类):非-feed 响应 → 当 native 失败 → 走 google_news 降级(修前当 OK-空假绿)
    provider = RssTrackProvider(config=_fallback_config())
    calls = _quiet_health(monkeypatch)
    fetched: list = []

    def gated(url, *, headers=None, timeout=15):
        fetched.append(url)
        if url.startswith("https://www.marktechpost.com"):
            return _HTML_PAGE  # 202+HTML·非 403
        return _GN_XML

    monkeypatch.setattr(rss, "_http_get", gated)
    items = provider.fetch()
    assert "news.google.com" in fetched[1] and items  # 降级发生、出数
    health = next(c for c in calls if c.get("name") == "MarkTechPost")
    assert health["status"] == "DEGRADED"  # 非 OK-空假绿


def test_html_response_non_fallback_is_fail(monkeypatch):
    sources = [{"name": "Plain", "hint": "ai", "type": "rss", "url": "https://x.com/plain"}] + [
        {"name": f"OK{i}", "hint": "ai", "type": "rss", "url": f"https://x.com/ok{i}"} for i in range(3)
    ]
    provider = RssTrackProvider(config=_config(sources, redline=()))
    calls = _quiet_health(monkeypatch)
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: _HTML_PAGE if url.endswith("/plain") else _RSS_XML)
    provider.fetch()
    assert any(c.get("status") == "FAIL" and "non-feed" in (c.get("error") or "") for c in calls)


def test_legit_empty_feed_still_ok_no_degrade(monkeypatch):
    # 合法「真 feed 0 item」(date-filter 前就空)→ native OK、不降级
    provider = RssTrackProvider(config=_fallback_config())
    calls = _quiet_health(monkeypatch)
    fetched: list = []
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: fetched.append(url) or _EMPTY_FEED)
    provider.fetch()
    assert len(fetched) == 1  # 无降级请求
    health = next(c for c in calls if c.get("name") == "MarkTechPost")
    assert health["status"] == "OK" and health["sample_size"] == 0


def test_is_feed_document():
    assert rss._is_feed_document(_EMPTY_FEED) is True and rss._is_feed_document(_RSS_XML) is True
    assert rss._is_feed_document(_HTML_PAGE) is False  # 非 well-formed HTML
    assert rss._is_feed_document(b"<html><body>x</body></html>") is False  # well-formed XHTML 也非 feed
    assert rss._is_feed_document(b"plain text") is False


# ─────────────── A-4-FIX ④:并行结构(native 并发·GN 串行·熔断汇总) ───────────────
def test_parallel_native_serial_google_news():
    import inspect

    src = inspect.getsource(RssTrackProvider.fetch)
    assert "ThreadPoolExecutor" in src and "as_completed" in src  # native 并行
    gn_segment = src[src.index("for source, fallback, native_exc in degrade_queue") :]  # GN 降级循环段
    assert "ThreadPoolExecutor" not in gn_segment  # GN 串行(全打一个 host·并行必限流)
    assert src.index("circuit break") > src.index("for source, fallback, native_exc in degrade_queue")  # 熔断在汇总后重算


def test_parallel_all_sources_fetched_and_break_after_join(monkeypatch):
    sources = [{"name": f"S{i}", "hint": "ai", "type": "rss", "url": f"https://x.com/{i}"} for i in range(8)]
    provider = RssTrackProvider(config=_config(sources, redline=()))
    _quiet_health(monkeypatch)
    fetched: list = []
    monkeypatch.setattr(rss, "_http_get", lambda url, **kw: fetched.append(url) or _RSS_XML)
    items = provider.fetch()
    assert len(set(fetched)) == 8 and len(items) == 8 * 2  # 并行下全源覆盖、条目全收


# ─────────────── sector_hint 随文到 store 参数 + GDELT 降级 + 对照表只就位 ───────────────
def test_news_item_sector_hint_flows_to_store_params():
    from src.services.news.models import NewsItem
    import inspect
    import src.services.news.store as store

    item = NewsItem(title="t", summary=None, content=None, source="rss_track", url="https://x.com/a", published_at=None, sector_hint="ai")
    assert item.sector_hint == "ai"
    src_text = inspect.getsource(store._upsert_postgres_news_item)
    assert '"sector_hint": item.sector_hint' in src_text  # 入库参数带 hint
    assert "COALESCE(news_articles.sector_hint, EXCLUDED.sector_hint)" in src_text  # 首次 hint 不被无 hint 源刷掉


def test_gdelt_demoted_below_rss_track():
    from src.config.scoring_constants import CONFIDENCE_SOURCE_PROFILES as P

    assert P["gdelt"]["priority"] == 20  # 35→20 降为补充源
    assert P["rss_track"]["priority"] == 38 and P["rss_track"]["priority"] > P["gdelt"]["priority"]
    assert P["rss_track"]["priority"] < P["cninfo"]["priority"]  # 低于官方公告


def test_real_source_file_and_topic_map_in_place():
    config = rss.load_rss_config(Path("data/rss_track_sources.json"))
    assert len(config["sources"]) == 108 and len(config["industries"]) == 12
    assert config["redline_keywords"]  # 合规清单在
    # ③ 三清单 config-drive(零硬编码):8 降级源(带 proxy_query)+1 retired(带 reason)
    fallback = config["google_news_fallback"]
    assert len(fallback) == 8 and all(s.get("proxy_query") for s in fallback)
    retired = config["retired_sources"]
    assert len(retired) == 1 and retired[0]["name"] == "Robotics Business Review"
    topic_map = Path("data/rss_hint_topic_map.yaml").read_text(encoding="utf-8")
    for key in [i["key"] for i in config["industries"]]:
        assert f"{key}:" in topic_map  # 12 hint 全对照
    # 边界演进(A-4 补二「只就位不消费」→ C-3 子任务二落地):消费只经唯一入口
    # hint_topic_map.py(校准表读点收口·其余 src/ 不许直读 yaml——防散点消费漂移)
    src_root = Path(__file__).resolve().parents[2] / "src"
    hits = sorted(
        str(p.relative_to(src_root.parent))
        for p in src_root.rglob("*.py")
        if "rss_hint_topic_map" in p.read_text(encoding="utf-8")
    )
    assert hits == ["src/services/event/hint_topic_map.py"]  # 唯一消费入口
