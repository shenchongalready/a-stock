"""Tushare 中转站客户端（小蛋发 https://tt.xiaodefa.cn）。

关键差异 vs 官方 api.tushare.pro
================================
- **端点是根路径 `/`，不是 `/api`**：POST `https://tt.xiaodefa.cn` 而不是 `https://api.tushare.pro/api`。
- **支持 gzip**：必须带 `Accept-Encoding: gzip`，文档强调响应更快。
- **两种鉴权**：token in body 或 `x-api-key` header；这里用 body 方式，和官方完全兼容。
- **限速 + 冷却防御**：
    - 滑动窗口：默认 180 次/分钟。
    - 最小间隔：`min_interval_seconds=0` 时自动按 `60/rate_per_minute` 平滑请求启动。
    - 错误返回里包含「超速 / 频率 / 冷却」关键字时立即抛 typed cooldown；
      调度/任务层按 `retry_after` 重排，调用线程不 sleep。
- **realtime_quote 系列**：另有 `verify_token_url`，本客户端只读 daily/daily_basic/fund_daily 等积分接口，
  实时类暂不在此实现（如需，看 settings.tushare_verify_token_url）。
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from datetime import date, datetime, timezone
from typing import Any

from src.config.settings import settings
from src.infrastructure.http_client import HttpClientError, HttpTimeoutProfile, get_shared_http_client
from src.infrastructure.provider_guard import (
    ProviderCircuitPermit,
    acquire_provider_circuit,
    close_provider_circuit,
    get_provider_cooldown,
    open_provider_circuit,
    provider_guard_redis_available,
    set_provider_cooldown,
)

logger = logging.getLogger(__name__)


class TushareClientError(RuntimeError):
    pass


class MarketSyncPreconditionError(TushareClientError):
    """Local market-sync precondition failed before any provider call.

    It remains compatible with existing ``TushareClientError`` consumers while
    giving task telemetry a distinct exception type for configuration and
    concurrency conflicts.
    """


class TushareCooldownError(TushareClientError):
    """Provider cooldown is active; callers reschedule instead of sleeping."""

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        self.retry_after = retry_after
        super().__init__(message)


class _RateLimiter:
    """滑动窗口 + 最小间隔。"""

    def __init__(self, max_calls: int, window_seconds: float, min_interval_seconds: float) -> None:
        self.max_calls = max(1, int(max_calls))
        self.window = float(window_seconds)
        self.min_interval = float(min_interval_seconds)
        self._lock = threading.Lock()
        self._timestamps: deque[float] = deque()
        self._last_ts = 0.0

    def acquire(self) -> float:
        waited = 0.0
        while True:
            with self._lock:
                now = time.monotonic()
                # 最小间隔
                interval_wait = self.min_interval - (now - self._last_ts)
                # 滑动窗口
                while self._timestamps and now - self._timestamps[0] > self.window:
                    self._timestamps.popleft()
                window_wait = 0.0
                if len(self._timestamps) >= self.max_calls:
                    window_wait = self.window - (now - self._timestamps[0]) + 0.01
                wait = max(interval_wait, window_wait, 0.0)
                if wait <= 0.0:
                    self._timestamps.append(now)
                    self._last_ts = now
                    return waited
            sleep_for = min(wait, 5.0)
            waited += sleep_for
            time.sleep(sleep_for)


def _effective_min_interval(max_calls: int, configured_min_interval: float) -> float:
    if configured_min_interval > 0:
        return float(configured_min_interval)
    return 60.0 / max(1, int(max_calls))


def _coalesce(*values: Any) -> Any:
    for value in values:
        if value is not None and value != "":
            return value
    return None


_DEFAULT_LIMITER = _RateLimiter(
    max_calls=int(getattr(settings, "tushare_rate_per_minute", 180)),
    window_seconds=60.0,
    min_interval_seconds=_effective_min_interval(
        int(getattr(settings, "tushare_rate_per_minute", 180)),
        float(getattr(settings, "tushare_min_interval_seconds", 0)),
    ),
)
_RUNTIME_LIMITER_LOCK = threading.Lock()
_RUNTIME_LIMITER_KEY: tuple[int, float] | None = None
_RUNTIME_LIMITER: _RateLimiter | None = None


def _shared_runtime_limiter(max_calls: int, min_interval_seconds: float) -> _RateLimiter:
    global _RUNTIME_LIMITER, _RUNTIME_LIMITER_KEY
    key = (max(1, int(max_calls)), _effective_min_interval(max_calls, float(min_interval_seconds)))
    with _RUNTIME_LIMITER_LOCK:
        if _RUNTIME_LIMITER is None or _RUNTIME_LIMITER_KEY != key:
            _RUNTIME_LIMITER = _RateLimiter(
                max_calls=key[0],
                window_seconds=60.0,
                min_interval_seconds=key[1],
            )
            _RUNTIME_LIMITER_KEY = key
        return _RUNTIME_LIMITER


_COOLDOWN_KEYWORDS = ("冷却", "频率", "超速", "请稍后", "rate limit", "too many", "too fast")
_PROVIDER_COOLDOWN_TTL_SECONDS = 180
_TELEMETRY_KEY = "a_stock:tushare:telemetry"
_TELEMETRY_RECENT_KEY = "a_stock:tushare:telemetry:recent"
_TELEMETRY_LOCK = threading.Lock()
_TELEMETRY_REDIS: Any | None = None
_TELEMETRY_RECENT_LIMIT = 240
_LOCAL_GUARD_LOCK = threading.Lock()
_LOCAL_COOLDOWN_UNTIL = 0.0
_LOCAL_HALF_OPEN_OWNER: str | None = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cooldown_retry_after_seconds(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if seconds <= 0:
        return None
    return seconds


def _remember_local_cooldown(retry_after: float) -> None:
    global _LOCAL_COOLDOWN_UNTIL
    with _LOCAL_GUARD_LOCK:
        _LOCAL_COOLDOWN_UNTIL = max(
            _LOCAL_COOLDOWN_UNTIL,
            time.monotonic() + max(0.001, float(retry_after)),
        )


def _local_cooldown_retry_after() -> float:
    global _LOCAL_COOLDOWN_UNTIL
    with _LOCAL_GUARD_LOCK:
        remaining = _LOCAL_COOLDOWN_UNTIL - time.monotonic()
        if remaining <= 0:
            _LOCAL_COOLDOWN_UNTIL = 0.0
            return 0.0
        return remaining


def _acquire_local_half_open() -> tuple[str | None, float]:
    global _LOCAL_HALF_OPEN_OWNER
    with _LOCAL_GUARD_LOCK:
        remaining = _LOCAL_COOLDOWN_UNTIL - time.monotonic()
        if remaining > 0:
            return None, remaining
        if _LOCAL_HALF_OPEN_OWNER is not None:
            return None, 1.0
        owner = uuid.uuid4().hex
        _LOCAL_HALF_OPEN_OWNER = owner
        return owner, 0.0


def _finish_local_half_open(owner: str | None, *, success: bool) -> None:
    global _LOCAL_COOLDOWN_UNTIL, _LOCAL_HALF_OPEN_OWNER
    if owner is None:
        return
    with _LOCAL_GUARD_LOCK:
        if _LOCAL_HALF_OPEN_OWNER != owner:
            return
        _LOCAL_HALF_OPEN_OWNER = None
        if success:
            _LOCAL_COOLDOWN_UNTIL = 0.0
        else:
            _LOCAL_COOLDOWN_UNTIL = max(
                _LOCAL_COOLDOWN_UNTIL,
                time.monotonic() + float(settings.tushare_local_failure_cooldown_seconds),
            )


def _cooldown_error(retry_after: float, reason: str = "provider cooldown active") -> TushareCooldownError:
    retry = max(0.001, float(retry_after))
    return TushareCooldownError(
        f"tushare provider cooldown active: {reason}; retry_after={retry:.3f}s",
        retry_after=retry,
    )


def _telemetry_redis() -> Any | None:
    global _TELEMETRY_REDIS
    with _TELEMETRY_LOCK:
        if _TELEMETRY_REDIS is not None:
            return _TELEMETRY_REDIS
        try:
            from src.infrastructure.cache import _redis_client

            _TELEMETRY_REDIS = _redis_client()
            if _TELEMETRY_REDIS is None:
                return None
            return _TELEMETRY_REDIS
        except Exception:  # noqa: BLE001 - telemetry must never break data sync
            _TELEMETRY_REDIS = False
            return None


def _record_tushare_call(
    *,
    api_name: str,
    status: str,
    latency_ms: int | None,
    wait_seconds: float,
    rows: int | None = None,
    error_message: str | None = None,
) -> None:
    client = _telemetry_redis()
    if not client:
        return
    now = _utc_now_iso()
    event = {
        "ts": now,
        "api_name": api_name,
        "status": status,
        "latency_ms": latency_ms,
        "wait_seconds": round(float(wait_seconds), 3),
        "rows": rows,
        "error_message": (error_message or "")[:300],
    }
    try:
        pipe = client.pipeline()
        pipe.hincrby(_TELEMETRY_KEY, "total_calls", 1)
        pipe.hincrby(_TELEMETRY_KEY, f"{status}_calls", 1)
        if status == "cooldown":
            pipe.hincrby(_TELEMETRY_KEY, "cooldown_count", 1)
        if latency_ms is not None:
            pipe.hincrbyfloat(_TELEMETRY_KEY, "latency_ms_total", float(latency_ms))
        if wait_seconds > 0:
            pipe.hincrbyfloat(_TELEMETRY_KEY, "rate_wait_seconds_total", float(wait_seconds))
            pipe.hincrby(_TELEMETRY_KEY, "rate_wait_count", 1)
        pipe.hset(_TELEMETRY_KEY, mapping={"last_call_at": now, "last_api_name": api_name, "last_status": status})
        if error_message:
            pipe.hset(_TELEMETRY_KEY, mapping={"last_error_at": now, "last_error": str(error_message)[:300]})
        pipe.lpush(_TELEMETRY_RECENT_KEY, json.dumps(event, ensure_ascii=False, default=str))
        pipe.ltrim(_TELEMETRY_RECENT_KEY, 0, _TELEMETRY_RECENT_LIMIT - 1)
        pipe.execute()
    except Exception:  # noqa: BLE001 - telemetry must never break data sync
        return


def get_tushare_runtime_telemetry() -> dict[str, Any]:
    client = _telemetry_redis()
    if not client:
        return {
            "available": False,
            "reason": "redis telemetry unavailable",
            "totals": {},
            "recent_calls": [],
            "last_60s": {"calls": 0, "success": 0, "fail": 0, "cooldown": 0, "estimated_rpm": 0.0},
        }
    try:
        raw_totals = client.hgetall(_TELEMETRY_KEY) or {}
        raw_recent = client.lrange(_TELEMETRY_RECENT_KEY, 0, _TELEMETRY_RECENT_LIMIT - 1) or []
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "reason": str(exc)[:200],
            "totals": {},
            "recent_calls": [],
            "last_60s": {"calls": 0, "success": 0, "fail": 0, "cooldown": 0, "estimated_rpm": 0.0},
        }

    recent: list[dict[str, Any]] = []
    now_ts = datetime.now(timezone.utc).timestamp()
    last_60 = {"calls": 0, "success": 0, "fail": 0, "cooldown": 0}
    for item in raw_recent:
        try:
            event = json.loads(item)
        except json.JSONDecodeError:
            continue
        recent.append(event)
        try:
            event_ts = datetime.fromisoformat(str(event.get("ts"))).timestamp()
        except ValueError:
            continue
        if now_ts - event_ts <= 60:
            last_60["calls"] += 1
            status = str(event.get("status") or "")
            if status in last_60:
                last_60[status] += 1
    total_calls = int(float(raw_totals.get("total_calls") or 0))
    success_calls = int(float(raw_totals.get("success_calls") or 0))
    fail_calls = int(float(raw_totals.get("fail_calls") or 0))
    cooldown_calls = int(float(raw_totals.get("cooldown_calls") or 0))
    latency_total = float(raw_totals.get("latency_ms_total") or 0.0)
    wait_total = float(raw_totals.get("rate_wait_seconds_total") or 0.0)
    return {
        "available": True,
        "totals": {
            "total_calls": total_calls,
            "success_calls": success_calls,
            "fail_calls": fail_calls,
            "cooldown_calls": cooldown_calls,
            "rate_wait_count": int(float(raw_totals.get("rate_wait_count") or 0)),
            "rate_wait_seconds_total": round(wait_total, 3),
            "avg_latency_ms": round(latency_total / success_calls, 1) if success_calls else None,
            "last_call_at": raw_totals.get("last_call_at"),
            "last_api_name": raw_totals.get("last_api_name"),
            "last_status": raw_totals.get("last_status"),
            "last_error_at": raw_totals.get("last_error_at"),
            "last_error": raw_totals.get("last_error"),
        },
        "recent_calls": recent[:40],
        "last_60s": {
            **last_60,
            "estimated_rpm": float(last_60["calls"]),
        },
    }


class TushareClient:
    """统一的 Tushare/中转站 HTTP 客户端。"""

    def __init__(
        self,
        token: str | None = None,
        api_url: str | None = None,
        timeout: int = 60,
        rate_limiter: _RateLimiter | None = None,
        rate_per_minute: int | None = None,
        min_interval_seconds: float | None = None,
    ) -> None:
        # Infra layer reads only the typed Settings (config layer). Dynamic admin
        # config stored in DB (system_provider_settings) is resolved by the
        # service-layer factory ``config_service.make_system_tushare_client`` and
        # injected here — infra must not import the service layer (CONSOLIDATE-001 P1).
        self.token = token if token is not None else str(settings.tushare_token)
        if not self.token:
            raise TushareClientError("缺少 Tushare Token，请在管理员设置页配置")
        self.api_url = (api_url if api_url is not None else str(settings.tushare_api_url)).rstrip("/")
        if not self.api_url:
            raise TushareClientError("缺少 Tushare API URL，请在管理员设置页配置")
        self.timeout = timeout
        if rate_limiter is not None:
            self._limiter = rate_limiter
        else:
            self._limiter = _shared_runtime_limiter(
                max_calls=int(_coalesce(rate_per_minute, settings.tushare_rate_per_minute)),
                min_interval_seconds=float(_coalesce(min_interval_seconds, settings.tushare_min_interval_seconds)),
            )

    # ----- low level ---------------------------------------------------------

    @staticmethod
    def _fmt(value: date | None) -> str | None:
        return value.strftime("%Y%m%d") if value else None

    @staticmethod
    def _serialize(value: Any) -> Any:
        if isinstance(value, date):
            return value.strftime("%Y%m%d")
        return value

    def _call_api(
        self,
        api_name: str,
        fields: str | None = None,
        max_retries: int = 5,
        **params: Any,
    ) -> list[dict[str, Any]]:
        """Call Tushare with bounded transport attempts and no caller-side backoff."""
        payload: dict[str, Any] = {
            "api_name": api_name,
            "token": self.token,
            "params": {k: self._serialize(v) for k, v in params.items() if v is not None},
        }
        if fields:
            payload["fields"] = fields
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        local_remaining = _local_cooldown_retry_after()
        if local_remaining > 0:
            exc = _cooldown_error(local_remaining, "last-known cooldown")
            _record_tushare_call(
                api_name=api_name,
                status="cooldown",
                latency_ms=0,
                wait_seconds=0,
                error_message=str(exc),
            )
            raise exc

        provider_cooldown = get_provider_cooldown("tushare", "api_calls")
        if provider_cooldown:
            retry_after = _cooldown_retry_after_seconds(provider_cooldown.get("remaining_ttl_seconds")) or 1.0
            _remember_local_cooldown(retry_after)
            exc = _cooldown_error(retry_after, "rate limited")
            _record_tushare_call(
                api_name=api_name,
                status="cooldown",
                latency_ms=0,
                wait_seconds=0,
                error_message=str(exc),
            )
            raise exc

        redis_available = provider_guard_redis_available()
        local_owner: str | None = None
        permit = ProviderCircuitPermit("tushare", "api_calls", allowed=True)
        if redis_available:
            permit = acquire_provider_circuit(
                "tushare",
                "api_calls",
                half_open_lock_seconds=settings.tushare_half_open_lock_seconds,
            )
            if not permit.allowed:
                raise _cooldown_error(permit.retry_after, "half-open probe in progress")
        else:
            local_owner, retry_after = _acquire_local_half_open()
            if local_owner is None:
                raise _cooldown_error(retry_after, "local half-open probe in progress")

        attempts = max(1, min(int(max_retries), int(settings.tushare_transport_max_attempts)))
        deadline = time.monotonic() + float(settings.tushare_transport_total_timeout_seconds)
        last_err: TushareClientError | None = None
        succeeded = False
        try:
            for attempt in range(attempts):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    last_err = TushareClientError("tushare total deadline exceeded")
                    break
                wait_seconds = self._limiter.acquire()
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    last_err = TushareClientError("tushare total deadline exceeded")
                    break
                started = time.monotonic()
                profile = HttpTimeoutProfile(
                    connect_seconds=settings.tushare_transport_connect_timeout_seconds,
                    read_seconds=settings.tushare_transport_read_timeout_seconds,
                    pool_seconds=settings.tushare_transport_pool_wait_timeout_seconds,
                    total_seconds=min(remaining, settings.tushare_transport_total_timeout_seconds),
                )
                text = ""
                try:
                    response = get_shared_http_client().request(
                        "POST",
                        self.api_url,
                        data=body,
                        headers={
                            "Content-Type": "application/json; charset=utf-8",
                            "Accept": "application/json",
                            "Accept-Encoding": "gzip",
                            "User-Agent": "AStockAssistant/0.3 (+tushare-xiaodefa)",
                        },
                        retries=0,
                        timeout_profile=profile,
                    )
                    text = response.content.decode("utf-8", errors="replace")
                    data = json.loads(text)
                    code = data.get("code", 0)
                    msg = data.get("msg") or data.get("message") or ""
                    msg_l = str(msg).lower()
                    if code not in (0, None):
                        if any(keyword in str(msg) or keyword in msg_l for keyword in _COOLDOWN_KEYWORDS):
                            logger.warning("tushare provider cooldown api=%s message=%s", api_name, msg)
                            set_provider_cooldown(
                                "tushare",
                                "api_calls",
                                ttl_seconds=_PROVIDER_COOLDOWN_TTL_SECONDS,
                                reason=str(msg),
                                metadata={"api_name": api_name, "attempt": attempt + 1},
                            )
                            open_provider_circuit(
                                permit,
                                cooldown_seconds=_PROVIDER_COOLDOWN_TTL_SECONDS,
                                reason="provider_cooldown",
                            )
                            _remember_local_cooldown(_PROVIDER_COOLDOWN_TTL_SECONDS)
                            exc = _cooldown_error(_PROVIDER_COOLDOWN_TTL_SECONDS, "rate limited")
                            _record_tushare_call(
                                api_name=api_name,
                                status="cooldown",
                                latency_ms=int((time.monotonic() - started) * 1000),
                                wait_seconds=wait_seconds,
                                error_message=str(exc),
                            )
                            raise exc
                        logger.warning("tushare provider rejected api=%s code=%s message=%s", api_name, code, msg)
                        raise TushareClientError(f"[{code}] provider rejected request")
                    payload_data = data.get("data") or {}
                    items = payload_data.get("items") or []
                    fields_list = payload_data.get("fields") or []
                    if fields_list:
                        rows = [dict(zip(fields_list, item)) for item in items]
                    else:
                        rows = [
                            item if isinstance(item, dict) else {str(i): value for i, value in enumerate(item)}
                            for item in items
                        ]
                    _record_tushare_call(
                        api_name=api_name,
                        status="success",
                        latency_ms=int((time.monotonic() - started) * 1000),
                        wait_seconds=wait_seconds,
                        rows=len(rows),
                    )
                    succeeded = True
                    close_provider_circuit(permit)
                    return rows
                except TushareCooldownError:
                    raise
                except HttpClientError as exc:
                    last_err = TushareClientError(
                        f"HTTP {exc.status_code}" if exc.status_code is not None else "tushare transport unavailable"
                    )
                except json.JSONDecodeError:
                    preview = text[:200].replace("\n", " ") if text else "<empty>"
                    logger.warning("tushare invalid JSON api=%s preview=%s", api_name, preview)
                    last_err = TushareClientError("invalid JSON response")
                except TushareClientError as exc:
                    last_err = exc
                    _record_tushare_call(
                        api_name=api_name,
                        status="fail",
                        latency_ms=int((time.monotonic() - started) * 1000),
                        wait_seconds=wait_seconds,
                        error_message=str(exc),
                    )
                    break
                _record_tushare_call(
                    api_name=api_name,
                    status="fail",
                    latency_ms=int((time.monotonic() - started) * 1000),
                    wait_seconds=wait_seconds,
                    error_message=str(last_err),
                )
                logger.warning(
                    "tushare attempt failed api=%s attempt=%d/%d",
                    api_name,
                    attempt + 1,
                    attempts,
                )
            if permit.half_open:
                open_provider_circuit(
                    permit,
                    cooldown_seconds=_PROVIDER_COOLDOWN_TTL_SECONDS,
                    reason="half_open_probe_failed",
                )
            raise last_err or TushareClientError("tushare call failed")
        finally:
            _finish_local_half_open(local_owner, success=succeeded)

    # ----- by trade_date (whole market in one call) --------------------------

    def daily_by_date(self, trade_date: date) -> list[dict[str, Any]]:
        """一次性获取某交易日全市场 A 股日线（接口 `daily`）。"""
        return self._call_api("daily", trade_date=trade_date)

    def daily_basic_by_date(self, trade_date: date) -> list[dict[str, Any]]:
        """一次性获取某交易日全市场每日指标（接口 `daily_basic`）。"""
        return self._call_api("daily_basic", trade_date=trade_date)

    def fund_daily_by_date(self, trade_date: date) -> list[dict[str, Any]]:
        """一次性获取某交易日全市场场内基金日线（接口 `fund_daily`）。"""
        return self._call_api("fund_daily", trade_date=trade_date)

    def adj_factor_by_date(self, trade_date: date) -> list[dict[str, Any]]:
        """一次性获取某交易日全市场复权因子（接口 `adj_factor`）。"""
        return self._call_api(
            "adj_factor",
            trade_date=trade_date,
            fields="ts_code,trade_date,adj_factor",
        )

    def stk_limit_by_date(self, trade_date: date) -> list[dict[str, Any]]:
        """一次性获取某交易日全市场涨跌停价（接口 `stk_limit`，权威覆盖板块/ST/取整/新股豁免）。"""
        return self._call_api(
            "stk_limit",
            trade_date=trade_date,
            fields="ts_code,trade_date,pre_close,up_limit,down_limit",
        )

    def moneyflow_by_date(self, trade_date: date) -> list[dict[str, Any]]:
        """一次性获取某交易日全市场日级资金流（接口 `moneyflow`）。"""
        return self._call_api(
            "moneyflow",
            trade_date=trade_date,
            fields=(
                "ts_code,trade_date,buy_sm_amount,sell_sm_amount,buy_md_amount,sell_md_amount,"
                "buy_lg_amount,sell_lg_amount,buy_elg_amount,sell_elg_amount,net_mf_amount"
            ),
        )

    # ----- meta --------------------------------------------------------------

    def trade_cal(self, start_date: date, end_date: date, exchange: str = "SSE") -> list[dict[str, Any]]:
        return self._call_api(
            "trade_cal",
            exchange=exchange,
            start_date=start_date,
            end_date=end_date,
            fields="exchange,cal_date,is_open,pretrade_date",
        )

    def stock_basic(self, list_status: str = "L") -> list[dict[str, Any]]:
        # fullname(公司全称)供 A-1 实体词典 aliases 入典(全称召回);cnspell 拼音缩写误匹配风险高、不拉
        return self._call_api(
            "stock_basic",
            fields="ts_code,symbol,name,area,industry,market,list_date,fullname",
            exchange="",
            list_status=list_status,
        )

    # ----- by ts_code (legacy, 用于单股回填或测试) ---------------------------

    def get_stock_basic(self, list_status: str = "L") -> list[dict[str, Any]]:
        return self.stock_basic(list_status=list_status)

    def get_daily_quotes(self, ts_code: str, start_date: date | None = None, end_date: date | None = None) -> list[dict[str, Any]]:
        return self._call_api("daily", ts_code=ts_code, start_date=self._fmt(start_date), end_date=self._fmt(end_date))

    def get_daily_basic(self, ts_code: str, start_date: date | None = None, end_date: date | None = None) -> list[dict[str, Any]]:
        return self._call_api("daily_basic", ts_code=ts_code, start_date=self._fmt(start_date), end_date=self._fmt(end_date))

    def get_moneyflow(self, ts_code: str, start_date: date | None = None, end_date: date | None = None) -> list[dict[str, Any]]:
        return self._call_api(
            "moneyflow",
            ts_code=ts_code,
            start_date=self._fmt(start_date),
            end_date=self._fmt(end_date),
            fields=(
                "ts_code,trade_date,buy_sm_amount,sell_sm_amount,buy_md_amount,sell_md_amount,"
                "buy_lg_amount,sell_lg_amount,buy_elg_amount,sell_elg_amount,net_mf_amount"
            ),
        )

    def get_adj_factor(self, ts_code: str, start_date: date | None = None, end_date: date | None = None) -> list[dict[str, Any]]:
        return self._call_api(
            "adj_factor",
            ts_code=ts_code,
            start_date=self._fmt(start_date),
            end_date=self._fmt(end_date),
            fields="ts_code,trade_date,adj_factor",
        )

    def get_financial_indicator(self, ts_code: str, start_date: date | None = None, end_date: date | None = None) -> list[dict[str, Any]]:
        return self._call_api("fina_indicator", ts_code=ts_code, start_date=self._fmt(start_date), end_date=self._fmt(end_date))

    def get_income(self, ts_code: str, start_date: date | None = None, end_date: date | None = None) -> list[dict[str, Any]]:
        return self._call_api("income", ts_code=ts_code, start_date=self._fmt(start_date), end_date=self._fmt(end_date))

    def get_balance_sheet(self, ts_code: str, start_date: date | None = None, end_date: date | None = None) -> list[dict[str, Any]]:
        return self._call_api("balancesheet", ts_code=ts_code, start_date=self._fmt(start_date), end_date=self._fmt(end_date))

    def get_cashflow(self, ts_code: str, start_date: date | None = None, end_date: date | None = None) -> list[dict[str, Any]]:
        return self._call_api("cashflow", ts_code=ts_code, start_date=self._fmt(start_date), end_date=self._fmt(end_date))

    # ----- financial statements VIP bulk endpoints ---------------------------

    def income_vip_by_ann_date(self, ann_date: date) -> list[dict[str, Any]]:
        return self._call_api(
            "income_vip",
            ann_date=self._fmt(ann_date),
            fields=(
                "ts_code,ann_date,end_date,report_type,update_flag,total_revenue,revenue,oper_cost,"
                "operate_profit,total_profit,n_income,n_income_attr_p,sell_exp,admin_exp"
            ),
        )

    def income_vip_by_period(self, period: date) -> list[dict[str, Any]]:
        return self._call_api(
            "income_vip",
            period=self._fmt(period),
            fields=(
                "ts_code,ann_date,end_date,report_type,update_flag,total_revenue,revenue,oper_cost,"
                "operate_profit,total_profit,n_income,n_income_attr_p,sell_exp,admin_exp"
            ),
        )

    def balance_sheet_vip_by_ann_date(self, ann_date: date) -> list[dict[str, Any]]:
        return self._call_api(
            "balancesheet_vip",
            ann_date=self._fmt(ann_date),
            fields=(
                "ts_code,ann_date,end_date,report_type,update_flag,total_assets,total_liab,"
                "total_hldr_eqy_inc_min_int,money_cap,accounts_receiv,inventories,total_cur_assets,"
                "total_cur_liab,undistr_porfit,surplus_rese,fix_assets"
            ),
        )

    def balance_sheet_vip_by_period(self, period: date) -> list[dict[str, Any]]:
        return self._call_api(
            "balancesheet_vip",
            period=self._fmt(period),
            fields=(
                "ts_code,ann_date,end_date,report_type,update_flag,total_assets,total_liab,"
                "total_hldr_eqy_inc_min_int,money_cap,accounts_receiv,inventories,total_cur_assets,"
                "total_cur_liab,undistr_porfit,surplus_rese,fix_assets"
            ),
        )

    def cashflow_vip_by_ann_date(self, ann_date: date) -> list[dict[str, Any]]:
        return self._call_api(
            "cashflow_vip",
            ann_date=self._fmt(ann_date),
            fields=(
                "ts_code,ann_date,end_date,report_type,update_flag,n_cashflow_act,"
                "n_cashflow_inv_act,n_cash_flows_fnc_act,c_fr_sale_sg,free_cashflow,depr_fa_coga_dpba"
            ),
        )

    def cashflow_vip_by_period(self, period: date) -> list[dict[str, Any]]:
        return self._call_api(
            "cashflow_vip",
            period=self._fmt(period),
            fields=(
                "ts_code,ann_date,end_date,report_type,update_flag,n_cashflow_act,"
                "n_cashflow_inv_act,n_cash_flows_fnc_act,c_fr_sale_sg,free_cashflow,depr_fa_coga_dpba"
            ),
        )

    def financial_indicator_vip_by_ann_date(self, ann_date: date) -> list[dict[str, Any]]:
        return self._call_api(
            "fina_indicator_vip",
            ann_date=self._fmt(ann_date),
            fields=(
                "ts_code,ann_date,end_date,update_flag,roe,grossprofit_margin,netprofit_margin,"
                "debt_to_assets,current_ratio,quick_ratio,eps,bps,ocfps"
            ),
        )

    def financial_indicator_vip_by_period(self, period: date) -> list[dict[str, Any]]:
        return self._call_api(
            "fina_indicator_vip",
            period=self._fmt(period),
            fields=(
                "ts_code,ann_date,end_date,update_flag,roe,grossprofit_margin,netprofit_margin,"
                "debt_to_assets,current_ratio,quick_ratio,eps,bps,ocfps"
            ),
        )

    def disclosure_date_by_period(self, end_date: date) -> list[dict[str, Any]]:
        return self._call_api(
            "disclosure_date",
            end_date=self._fmt(end_date),
            fields="ts_code,ann_date,end_date,pre_date,actual_date,modify_date",
        )
