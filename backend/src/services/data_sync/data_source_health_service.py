"""数据源健康检查服务（13 源每日 06:00 ping → Settings 页红绿灯）。

目标
====
- 在不下载完整数据的前提下，最小化打扰每个数据源的端点，验证：
  1. 是否能 TCP/HTTP 连通
  2. HTTP 状态码是否 2xx
  3. 响应中是否包含可解析的关键字段（粗粒度）
- 把每次 ping 写入 `data_source_health` 表，每个 source_key 只保留最新一行（UPSERT）
- 支持手动触发 + 调度器每天 06:00 自动跑

源清单（13 个）
==============
已接入（实跑）：
- tushare         : 需要 token；调一个轻量 query.tushare_health() 检查
- sina_roll       : zhibo.sina.com.cn JSON
- eastmoney_global: np-anotice/getFastNewsList
- eastmoney_stock : search-api JSONP
- tencent_quote   : qt.gtimg.cn 单只
- ths_hot         : 10jqka 热榜 JSON
- eastmoney_fund_flow : push2.eastmoney.com fflow

已接入（通过已有服务做轻量小样本）：
- eastmoney_research
- ths_eps_forecast
- baidu_concept
- dragon_tiger_market

已接入（TCP）：
- mootdx           : 通达信 TCP 行情，显式 socket timeout

未启用：
- mootdx_l2        : 需要额外通达信/L2 环境，默认 DISABLED
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Any, Callable

from sqlalchemy import text

from src.config.settings import settings
from src.infrastructure.http_client import get_shared_http_client
from src.services.ops import config_service
from src.infrastructure.postgres import session_scope
from src.services.data_sync.unit_runner import run_parallel_pool

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 单个 source 的 ping 实现
# ---------------------------------------------------------------------------

OK = "OK"
SLOW = "SLOW"
FAIL = "FAIL"
PLANNED = "PLANNED"
DISABLED = "DISABLED"  # token 缺失等

SLOW_THRESHOLD_MS = 2_000
PROVIDER_HEALTH_HISTORY_QUERY_VERSION = "provider_health_history_v1"
HEALTH_SUCCESS_STATUSES = ("ok", "slow", "ready")


def _ping_tushare() -> dict[str, Any]:
    if not config_service.is_system_tushare_configured():
        return {"status": DISABLED, "error_message": "Tushare 未配置，请在管理员设置页配置"}
    try:

        t0 = time.time()
        client = config_service.make_system_tushare_client()
        # 用 trade_cal 跑一行，1 row 即可证明 token + 网络都通
        df = client.trade_cal(start_date="20260101", end_date="20260102", exchange="SSE")
        elapsed = int((time.time() - t0) * 1000)
        rows = len(df) if hasattr(df, "__len__") else 0
        if rows < 1:
            return {"status": FAIL, "latency_ms": elapsed, "error_message": "返回 0 行，token 可能受限"}
        return {"status": OK, "latency_ms": elapsed, "sample_size": rows}
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _ping_sina_roll() -> dict[str, Any]:
    url = "https://zhibo.sina.com.cn/api/zhibo/feed?page=1&page_size=5&zhibo_id=152&type=0"
    return _ping_http_json(
        url, key_check=lambda payload: bool(payload.get("result", {}).get("data", {}).get("feed", {}).get("list"))
    )


def _ping_eastmoney_global() -> dict[str, Any]:
    import uuid

    trace = uuid.uuid4().hex[:32]
    url = (
        "https://np-weblist.eastmoney.com/comm/web/getFastNewsList"
        f"?client=web&biz=web_724&fastColumn=102&sortEnd=&pageSize=5&req_trace={trace}"
        f"&_={int(time.time() * 1000)}"
    )
    return _ping_http_json(
        url,
        key_check=lambda payload: bool(payload.get("data", {}).get("fastNewsList") or payload.get("data")),
        referer="https://kuaixun.eastmoney.com/",
    )


def _ping_gdelt() -> dict[str, Any]:
    from src.infrastructure.provider_egress import provider_policy

    if not provider_policy("gdelt").enabled:
        return {"status": DISABLED, "error_message": "provider disabled: gdelt"}
    from src.infrastructure.provider_guard import ProviderCircuitOpen
    from src.services.providers.gdelt_client_service import fetch_gdelt_health_sample

    t0 = time.monotonic()
    try:
        payload = fetch_gdelt_health_sample()
        elapsed_seconds = time.monotonic() - t0
        elapsed = int(elapsed_seconds * 1000)
        if elapsed_seconds > settings.gdelt_health_total_timeout_seconds:
            return {"status": FAIL, "latency_ms": elapsed, "error_message": "GDELT health deadline exceeded"}
        if not isinstance(payload.get("articles"), list):
            return {"status": FAIL, "latency_ms": elapsed, "error_message": "GDELT response missing articles"}
        return _grade(elapsed, sample_size=len(payload.get("articles") or []))
    except ProviderCircuitOpen as exc:
        return {
            "status": FAIL,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "error_message": f"GDELT unavailable; retry_after={exc.retry_after:.3f}s",
        }
    except Exception:  # noqa: BLE001 - raw transport details remain internal
        logger.exception("GDELT health probe failed")
        return {
            "status": FAIL,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "error_message": "GDELT unavailable",
        }


def _ping_cninfo() -> dict[str, Any]:
    from datetime import date, timedelta
    from urllib.parse import urlencode
    import json

    end = date.today()
    begin = end - timedelta(days=3)
    body = urlencode(
        {
            "pageNum": "1",
            "pageSize": "3",
            "column": "",
            "tabName": "fulltext",
            "plate": "",
            "stock": "",
            "searchkey": "",
            "secid": "",
            "category": "",
            "trade": "",
            "seDate": f"{begin.isoformat()}~{end.isoformat()}",
            "sortName": "",
            "sortType": "",
            "isHLtitle": "true",
        }
    ).encode("utf-8")
    t0 = time.time()
    try:
        response = get_shared_http_client().request(
            "POST",
            "http://www.cninfo.com.cn/new/hisAnnouncement/query",
            data=body,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "http://www.cninfo.com.cn/new/disclosure",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            },
            timeout=8,
            retries=0,
        )
        status = response.status_code
        payload = json.loads(response.content.decode("utf-8", errors="replace"))
        elapsed = int((time.time() - t0) * 1000)
        if status >= 400:
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": f"HTTP {status}"}
        if "announcements" not in payload:
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": "响应缺少 announcements"}
        return _grade(elapsed, http_status=status, sample_size=len(payload.get("announcements") or []))
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _ping_eastmoney_stock() -> dict[str, Any]:
    # search-api JSONP，验证返回 jsonp 包裹
    cb = f"jQuery_{int(time.time() * 1000)}"
    url = (
        "https://search-api-web.eastmoney.com/search/jsonp"
        f"?cb={cb}&param=%7B%22uid%22%3A%22%22%2C%22keyword%22%3A%22600000%22%2C%22type%22%3A%5B%22cmsArticleWebOld%22%5D%2C%22pageIndex%22%3A1%2C%22pageSize%22%3A5%7D"
    )
    try:
        t0 = time.time()
        text, status = _http_get_safe(url, referer="https://so.eastmoney.com/")
        elapsed = int((time.time() - t0) * 1000)
        if status >= 400:
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": f"HTTP {status}"}
        if cb not in text or "result" not in text:
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": "JSONP 包装异常"}
        return _grade(elapsed, http_status=status, sample_size=1)
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _ping_tencent_quote() -> dict[str, Any]:
    url = "https://qt.gtimg.cn/q=sh600000"
    try:
        t0 = time.time()
        text, status = _http_get_safe(url, referer="https://stockapp.finance.qq.com/", encoding="gbk")
        elapsed = int((time.time() - t0) * 1000)
        if status >= 400:
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": f"HTTP {status}"}
        if "v_sh600000" not in text or "~" not in text:
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": "返回格式异常"}
        return _grade(elapsed, http_status=status, sample_size=1)
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _ping_ths_hot() -> dict[str, Any]:
    url = (
        "https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/stock"
        "?stock_type=a&type=hour&list_type=normal"
    )
    return _ping_http_json(
        url,
        key_check=lambda payload: bool(payload.get("data", {}).get("stock_list")),
        referer="https://q.10jqka.com.cn/",
    )


def _ping_eastmoney_fund_flow() -> dict[str, Any]:
    """资金流：上游偶发 RemoteDisconnected，重试 2 次再判定。"""
    url = (
        "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get"
        "?lmt=20&klt=1&fields1=f1,f2,f3,f7&fields2=f51,f52,f53,f54,f55,f56"
        "&secid=1.600000&ut=b2884a393a59ad64002292a3e90d46a5"
    )
    last: dict[str, Any] | None = None
    for attempt in range(3):
        last = _ping_http_json(
            url,
            key_check=lambda payload: bool(payload.get("data", {}).get("klines")),
            referer="https://quote.eastmoney.com/",
        )
        if last.get("status") in (OK, SLOW):
            return last
        time.sleep(0.4 * (attempt + 1))
    return last or {"status": FAIL, "error_message": "fund_flow ping retry exhausted"}


def _ping_tencent_index_kline() -> dict[str, Any]:
    """T5 补登:⑳ 指数日线主源(web.ifzq fqkline·index_daily_service 消费)——单指数 1 bar 小样本。"""
    url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh000001,day,,,1,qfq"
    return _ping_http_json(
        url,
        key_check=lambda payload: bool((payload.get("data") or {}).get("sh000001")),
        referer="https://gu.qq.com/",
    )


def _ping_eastmoney_slist() -> dict[str, Any]:
    """T5 补登:C-0b 概念板块主源(push2 slist·concept_ingest 消费·baidu_concept 是 fallback)——
    单股 5 行小样本;健康探针直连 HTTP(豁免业务侧 slist ≥1.5s/股节流·测真实 RTT)。"""
    url = (
        "https://push2.eastmoney.com/api/qt/slist/get"
        "?secid=1.600519&spt=3&pi=0&pz=5&po=1&fields=f12,f14,f3,f128"
    )
    return _ping_http_json(
        url,
        key_check=lambda payload: bool((payload.get("data") or {}).get("diff")),
        referer="https://quote.eastmoney.com/",
    )


def _ping_eastmoney_research() -> dict[str, Any]:
    try:
        t0 = time.time()
        from src.services.providers.eastmoney_research_service import fetch_research_list

        rows = fetch_research_list(ts_code="600000.SH", days=30, page_size=3)
        elapsed = int((time.time() - t0) * 1000)
        return _grade(elapsed, sample_size=len(rows), provider="eastmoney_research")
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _ping_ths_eps_forecast() -> dict[str, Any]:
    try:
        t0 = time.time()
        from src.services.providers.ths_eps_forecast_service import fetch_eps_forecast

        result = fetch_eps_forecast("600519.SH")
        forecasts = result.get("forecasts") or []
        elapsed = int((time.time() - t0) * 1000)
        return _grade(elapsed, sample_size=len(forecasts), provider=result.get("source") or "eastmoney")
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _ping_baidu_concept() -> dict[str, Any]:
    try:
        t0 = time.time()
        from src.services.providers.baidu_concept_service import fetch_concept_attribution

        result = fetch_concept_attribution("600519.SH")
        concepts = result.get("concepts") or []
        elapsed = int((time.time() - t0) * 1000)
        return _grade(elapsed, sample_size=len(concepts), provider=result.get("source") or "ths_f10")
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _ping_dragon_tiger_market() -> dict[str, Any]:
    try:
        t0 = time.time()
        from src.services.market.dragon_tiger_market_service import fetch_dragon_tiger

        result = fetch_dragon_tiger(days_back=10, page_size=3, prefer_cache=True)
        items = result.get("items") or []
        elapsed = int((time.time() - t0) * 1000)
        return _grade(elapsed, sample_size=len(items), provider=result.get("provider") or "eastmoney")
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _ping_mootdx_l2() -> dict[str, Any]:
    return {
        "status": DISABLED,
        "error_message": "mootdx L2 未启用；需要独立通达信/L2 环境后再接入",
    }


def _ping_mootdx() -> dict[str, Any]:
    try:
        t0 = time.time()
        from src.repositories.mootdx_provider import MootdxProvider

        rows = MootdxProvider(timeout_seconds=5).fetch_bars("000001.SZ", frequency="1m", limit=2)
        elapsed = int((time.time() - t0) * 1000)
        return _grade(elapsed, sample_size=len(rows), provider="mootdx")
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------


def _http_get_safe(url: str, *, referer: str | None = None, encoding: str | None = None) -> tuple[str, int]:
    """简化版 HTTP GET：返回 (text, http_status)。失败抛异常。

    健康探测要测真实端点延迟/可达性，刻意不走 http_client 基座的重试/退避；
    但仍经 Provider 出口表选择直出/代理，且这里固定 retries=0。
    """
    import gzip

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
        "Accept-Encoding": "gzip",
    }
    if referer:
        headers["Referer"] = referer
    response = get_shared_http_client().request(
        "GET",
        url,
        headers=headers,
        timeout=8,
        retries=0,
    )
    raw = response.content
    if response.headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    text = raw.decode(encoding or "utf-8", errors="replace")
    return text, response.status_code


def _ping_http_json(
    url: str,
    *,
    key_check: Callable[[dict[str, Any]], bool] | None = None,
    referer: str | None = None,
) -> dict[str, Any]:
    """HTTP GET → JSON → key_check。"""
    import json

    try:
        t0 = time.time()
        text, status = _http_get_safe(url, referer=referer)
        elapsed = int((time.time() - t0) * 1000)
        if status >= 400:
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": f"HTTP {status}"}
        try:
            payload = json.loads(text)
        except Exception:
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": "响应非 JSON"}
        if key_check and not key_check(payload):
            return {"status": FAIL, "latency_ms": elapsed, "http_status": status, "error_message": "响应缺少关键字段"}
        return _grade(elapsed, http_status=status, sample_size=1)
    except Exception as exc:  # noqa: BLE001
        return {"status": FAIL, "error_message": str(exc)[:200]}


def _grade(latency_ms: int, **extra: Any) -> dict[str, Any]:
    status = OK if latency_ms < SLOW_THRESHOLD_MS else SLOW
    return {"status": status, "latency_ms": latency_ms, **extra}


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------


SOURCES: list[dict[str, Any]] = [
    # ---- 已接入 ----
    {"key": "tushare", "label": "Tushare Pro", "category": "fundamentals", "endpoint": "api.tushare.pro", "ping": _ping_tushare},
    {"key": "sina_roll", "label": "新浪 7×24 滚动", "category": "news", "endpoint": "zhibo.sina.com.cn", "ping": _ping_sina_roll},
    {"key": "eastmoney_global", "label": "东财全球资讯", "category": "news", "endpoint": "np-weblist.eastmoney.com", "ping": _ping_eastmoney_global},
    {"key": "gdelt", "label": "GDELT 全球事件雷达", "category": "news", "endpoint": "api.gdeltproject.org", "ping": _ping_gdelt},
    {"key": "cninfo", "label": "巨潮资讯公告", "category": "news", "endpoint": "cninfo.com.cn", "ping": _ping_cninfo},
    {"key": "eastmoney_stock", "label": "东财个股新闻", "category": "news", "endpoint": "search-api-web.eastmoney.com", "ping": _ping_eastmoney_stock},
    {"key": "tencent_quote", "label": "腾讯实时行情", "category": "quote", "endpoint": "qt.gtimg.cn", "ping": _ping_tencent_quote},
    {"key": "tencent_index_kline", "label": "腾讯指数日线 fqkline", "category": "index", "endpoint": "web.ifzq.gtimg.cn", "ping": _ping_tencent_index_kline},
    {"key": "mootdx", "label": "mootdx 通达信 TCP", "category": "quote", "endpoint": "tdx_tcp:7709", "ping": _ping_mootdx},
    {"key": "ths_hot", "label": "同花顺热榜", "category": "hot", "endpoint": "dq.10jqka.com.cn", "ping": _ping_ths_hot},
    {"key": "eastmoney_fund_flow", "label": "东财分钟资金流", "category": "fund_flow", "endpoint": "push2.eastmoney.com", "ping": _ping_eastmoney_fund_flow},
    # ---- 通过已有服务做小样本检查 ----
    {"key": "eastmoney_research", "label": "东财研报", "category": "research", "endpoint": "reportapi.eastmoney.com", "ping": _ping_eastmoney_research},
    {"key": "ths_eps_forecast", "label": "一致预期 EPS", "category": "valuation", "endpoint": "datacenter-web.eastmoney.com", "ping": _ping_ths_eps_forecast},
    {"key": "eastmoney_slist", "label": "东财板块归属 slist", "category": "concept", "endpoint": "push2.eastmoney.com", "ping": _ping_eastmoney_slist},
    {"key": "baidu_concept", "label": "概念板块归属(F10 fallback)", "category": "concept", "endpoint": "basic.10jqka.com.cn", "ping": _ping_baidu_concept},
    {"key": "dragon_tiger_market", "label": "东财全市场龙虎榜", "category": "dragon_tiger", "endpoint": "datacenter-web.eastmoney.com", "ping": _ping_dragon_tiger_market},
    {"key": "mootdx_l2", "label": "mootdx 五档盘口", "category": "level2", "endpoint": "mootdx", "ping": _ping_mootdx_l2},
]


# ---------------------------------------------------------------------------
# 公共 API
# ---------------------------------------------------------------------------


# perf 修车 F13:16 源 ping 有界并发数——原串行慢源拖累整轮(P-FUNC-1);
# 8 = 半数源并发·外呼友好;东财族 provider 内部自带节流锁(并发下自动串行化)=并发安全
_HEALTH_PING_WORKERS = 8


def run_health_check(*, only_keys: list[str] | None = None) -> dict[str, Any]:
    """对所有源跑一次 ping 并 UPSERT 入库。返回汇总(F13:有界并发·走共享池非裸池)。"""
    targets = [s for s in SOURCES if not only_keys or s["key"] in only_keys]
    by_key = {s["key"]: s for s in targets}  # 池 item 用 key 字符串(preserve 序按 item 哈希收集)

    def _ping_one(key: str) -> dict[str, Any]:
        src = by_key[key]
        logger.info("ping data source: %s", key)
        try:
            outcome = src["ping"]() or {}
        except Exception as exc:  # noqa: BLE001
            logger.exception("ping %s crashed", key)
            outcome = {"status": FAIL, "error_message": f"crashed: {exc}"[:200]}
        status = outcome.get("status", FAIL)
        record = {
            "source_key": key,
            "label": src["label"],
            "category": src["category"],
            "endpoint": src.get("endpoint"),
            "status": status,
            "latency_ms": outcome.get("latency_ms"),
            "http_status": outcome.get("http_status"),
            "sample_size": outcome.get("sample_size"),
            "error_message": outcome.get("error_message"),
            "checked_at": datetime.now(),
        }
        _upsert(record, status_ok=(status in (OK, SLOW)))
        return record

    results = run_parallel_pool(
        list(by_key),
        _ping_one,
        worker_count=min(_HEALTH_PING_WORKERS, max(1, len(targets))),
        progress_stage="data-source-health",
        result_order="preserve",  # 结果序=注册表序(与原串行 append 同)
    )
    counter = {OK: 0, SLOW: 0, FAIL: 0, PLANNED: 0, DISABLED: 0}
    for record in results:
        status = record.get("status", FAIL)
        counter[status] = counter.get(status, 0) + 1

    return {
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "summary": {
            "total": len(results),
            "ok": counter.get(OK, 0),
            "slow": counter.get(SLOW, 0),
            "fail": counter.get(FAIL, 0),
            "planned": counter.get(PLANNED, 0),
            "disabled": counter.get(DISABLED, 0),
        },
        "results": [_serialize(r) for r in results],
    }


def _upsert(record: dict[str, Any], *, status_ok: bool) -> None:
    with session_scope() as session:
        last_success = session.execute(
            text("SELECT last_success_at FROM data_source_health WHERE source_key = :source_key"),
            {"source_key": record["source_key"]},
        ).scalar_one_or_none()
        if status_ok:
            last_success = record["checked_at"]
        session.execute(
            text(
                """
            INSERT INTO data_source_health
              (source_key, label, category, status, latency_ms, http_status,
               sample_size, error_message, endpoint, last_success_at, checked_at)
            VALUES (
                :source_key, :label, :category, :status, :latency_ms, :http_status,
                :sample_size, :error_message, :endpoint, :last_success_at, :checked_at
            )
            ON CONFLICT (source_key) DO UPDATE SET
                label = EXCLUDED.label,
                category = EXCLUDED.category,
                status = EXCLUDED.status,
                latency_ms = EXCLUDED.latency_ms,
                http_status = EXCLUDED.http_status,
                sample_size = EXCLUDED.sample_size,
                error_message = EXCLUDED.error_message,
                endpoint = EXCLUDED.endpoint,
                last_success_at = EXCLUDED.last_success_at,
                checked_at = EXCLUDED.checked_at
            """,
            ),
            {
                "source_key": record["source_key"],
                "label": record["label"],
                "category": record["category"],
                "status": record["status"],
                "latency_ms": record.get("latency_ms"),
                "http_status": record.get("http_status"),
                "sample_size": record.get("sample_size"),
                "error_message": record.get("error_message"),
                "endpoint": record.get("endpoint"),
                "last_success_at": last_success,
                "checked_at": record["checked_at"],
            },
        )
        session.execute(
            text(
                """
                INSERT INTO provider_health_history (
                    observed_at, source_kind, source_key, dataset, status,
                    latency_ms, sample_size, query_version, details
                )
                VALUES (
                    :observed_at, 'data_source', :source_key, :dataset, :status,
                    :latency_ms, :sample_size, :query_version,
                    CAST(:details AS jsonb)
                )
                """
            ),
            {
                "observed_at": record["checked_at"],
                "source_key": record["source_key"],
                "dataset": record.get("category"),
                "status": record["status"],
                "latency_ms": record.get("latency_ms"),
                "sample_size": record.get("sample_size"),
                "query_version": PROVIDER_HEALTH_HISTORY_QUERY_VERSION,
                "details": json.dumps(
                    {
                        "http_status": record.get("http_status"),
                    },
                    ensure_ascii=False,
                    default=str,
                ),
            },
        )


def record_source_health(
    *,
    source_key: str,
    label: str,
    category: str,
    status: str,
    endpoint: str | None = None,
    latency_ms: int | None = None,
    http_status: int | None = None,
    sample_size: int | None = None,
    error_message: str | None = None,
) -> None:
    record = {
        "source_key": source_key,
        "label": label,
        "category": category,
        "endpoint": endpoint,
        "status": status,
        "latency_ms": latency_ms,
        "http_status": http_status,
        "sample_size": sample_size,
        "error_message": error_message,
        "checked_at": datetime.now(),
    }
    try:
        _upsert(record, status_ok=(status in (OK, SLOW)))
    except Exception as exc:  # noqa: BLE001
        logger.warning("record data source health failed source=%s error=%s", source_key, exc)


def _serialize(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r)
    for f in ("checked_at", "last_success_at"):
        v = out.get(f)
        if isinstance(v, datetime):
            out[f] = v.isoformat(timespec="seconds")
    return out


# 修复车 F-003 回炉(2026-07-10):退役源黑名单——exclude 口径而非 include 静态注册表,
# 因 data_source_health 表除 15 静态 SOURCES 外还有 ~106 动态 RSS 源 row(合法·须保留);
# include 静态会整批误杀。源退役时在此登记 key。
RETIRED_SOURCE_KEYS: set[str] = {"north_minute"}


def list_health(
    prefetched_rows: list[dict[str, Any]] | None = None,
    *,
    history_days: int = 0,
) -> dict[str, Any]:
    """读取最近一次健康检查结果（按 category/key 排序）。

    修复车 F-003:排除 RETIRED_SOURCE_KEYS 退役源(如 north_minute)的历史 DB row
    回流显 OK;其余(静态注册 + 动态 RSS)全保留;排除数进 summary.retired_excluded 留观测。
    ⑥收尾(a1):prefetched_rows 注入(ops dashboard 随 meta 批带出全行·须为
    category/source_key 排序后的全列 dict)→ 零查;None(独立调用)→ 原径自查;
    过滤/计数/序列化逻辑单一份·两径同门。
    """
    if prefetched_rows is not None:
        all_rows = [dict(row) for row in prefetched_rows]
    else:
        with session_scope() as session:
            all_rows = [
                dict(row)
                for row in session.execute(text("SELECT * FROM data_source_health ORDER BY category, source_key"))
                .mappings()
                .all()
            ]
    rows = [r for r in all_rows if r.get("source_key") not in RETIRED_SOURCE_KEYS]
    retired_excluded = len(all_rows) - len(rows)
    counter = {OK: 0, SLOW: 0, FAIL: 0, PLANNED: 0, DISABLED: 0}
    for r in rows:
        counter[r.get("status") or FAIL] = counter.get(r.get("status") or FAIL, 0) + 1
    serialized = [_serialize(r) for r in rows]
    last_checked = max(
        (datetime.fromisoformat(r["checked_at"]) for r in serialized if r.get("checked_at")),
        default=None,
    )
    result = {
        "results": serialized,
        "summary": {
            "total": len(rows),
            "ok": counter.get(OK, 0),
            "slow": counter.get(SLOW, 0),
            "fail": counter.get(FAIL, 0),
            "planned": counter.get(PLANNED, 0),
            "disabled": counter.get(DISABLED, 0),
            "retired_excluded": retired_excluded,
        },
        "last_checked_at": last_checked.isoformat(timespec="seconds") if last_checked else None,
    }
    if history_days:
        result["history"] = summarize_health_history(days=history_days)
    return result


def summarize_health_history(*, days: int) -> dict[str, Any]:
    """Return a bounded 7/30-day provider/source health rollup."""
    bounded_days = int(days)
    if bounded_days not in (7, 30):
        raise ValueError("history_days must be 7 or 30")
    with session_scope() as session:
        rows = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    WITH bounded AS MATERIALIZED (
                        SELECT
                            id, source_kind, source_key, dataset, status,
                            latency_ms, observed_at,
                            row_number() OVER (
                                PARTITION BY source_kind, source_key, dataset
                                ORDER BY observed_at DESC, id DESC
                            ) AS recency_rank
                        FROM provider_health_history
                        WHERE observed_at >= (
                            now() - (
                                CAST(:history_days AS integer) * INTERVAL '1 day'
                            )
                        )
                          AND observed_at <= now()
                    )
                    SELECT
                        source_kind,
                        source_key,
                        dataset,
                        COUNT(*) AS sample_count,
                        AVG(
                            CASE
                                WHEN lower(status) = ANY(:success_statuses)
                                THEN 1.0
                                ELSE 0.0
                            END
                        ) AS success_rate,
                        percentile_cont(0.95) WITHIN GROUP (
                            ORDER BY latency_ms
                        ) FILTER (WHERE latency_ms IS NOT NULL) AS p95_latency_ms,
                        CASE
                            WHEN MIN(recency_rank) FILTER (
                                WHERE lower(status) = ANY(:success_statuses)
                            ) IS NULL
                            THEN COUNT(*)
                            ELSE MIN(recency_rank) FILTER (
                                WHERE lower(status) = ANY(:success_statuses)
                            ) - 1
                        END AS consecutive_failures,
                        MAX(observed_at) AS last_observed_at
                    FROM bounded
                    GROUP BY source_kind, source_key, dataset
                    ORDER BY source_kind, source_key, dataset NULLS FIRST
                    """
                ),
                {
                    "history_days": bounded_days,
                    "success_statuses": list(HEALTH_SUCCESS_STATUSES),
                },
            )
            .mappings()
            .all()
        ]
    sources: list[dict[str, Any]] = []
    for row in rows:
        sources.append(
            {
                "source_kind": row.get("source_kind"),
                "source_key": row.get("source_key"),
                "dataset": row.get("dataset"),
                "sample_count": int(row.get("sample_count") or 0),
                "success_rate": (
                    float(row["success_rate"])
                    if row.get("success_rate") is not None
                    else None
                ),
                "p95_latency_ms": (
                    float(row["p95_latency_ms"])
                    if row.get("p95_latency_ms") is not None
                    else None
                ),
                "consecutive_failures": int(
                    row.get("consecutive_failures") or 0
                ),
                "last_observed_at": (
                    row["last_observed_at"].isoformat()
                    if hasattr(row.get("last_observed_at"), "isoformat")
                    else row.get("last_observed_at")
                ),
            }
        )
    return {
        "days": bounded_days,
        "query_version": PROVIDER_HEALTH_HISTORY_QUERY_VERSION,
        "sources": sources,
    }
