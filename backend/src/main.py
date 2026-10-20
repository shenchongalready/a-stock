from contextlib import asynccontextmanager

import hmac
import json
import threading
import time
import secrets
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool


class UTF8JSONResponse(JSONResponse):
    """默认响应类：JSON 中文不转义为 \\uXXXX，保留原字符。"""

    media_type = "application/json; charset=utf-8"

    def render(self, content: Any) -> bytes:
        return json.dumps(
            content,
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
            default=str,  # 兜底：date/datetime/Decimal 直接转字符串
        ).encode("utf-8")

import logging

from src.api.router import router
from src.config.settings import settings, settings_sanitized_summary, validate_startup_settings
from src.config.runtime_env import env_flag
from src.infrastructure.exceptions import register_exception_handlers
from src.infrastructure.logging import setup_logging
from src.infrastructure.json_gzip_middleware import JsonGZipMiddleware
from src.infrastructure.request_query_cancellation import DisconnectQueryCancelMiddleware
from src.infrastructure.startup_observability import record_startup_step
from src.infrastructure.tenant_context import reset_current_user_id, set_current_user_id
from src.infrastructure.upload_body_limit import UploadBodyLimitMiddleware
from src.schedulers.jobs import register_default_jobs
from src.services.ops import config_service
from src.services.market.market_backfill_service import reconcile_stale_runs
from src.services.data_sync.task_run_service import reclaim_stale_task_runs
from src.services.market.market_data_service import sync_stock_basic
from src.services.data_sync.scheduler_service import start_scheduler, stop_scheduler
from src.services.ops.auth_service import (
    AUTH_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    api_token_allows_request,
    auth_status,
    get_user_by_api_token,
    get_user_by_session_token,
)
from src.services.ops.auth_startup_guard import enforce_multiuser_auth_fail_closed
from src.services.stock.stock_metadata_service import count_stock_metadata

setup_logging()
_log = logging.getLogger(__name__)


def _configure_thread_pool() -> None:
    try:
        import anyio.to_thread

        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = settings.thread_pool_tokens
        _log.info("anyio thread pool tokens configured: %d", settings.thread_pool_tokens)
    except Exception as exc:  # noqa: BLE001
        _log.warning("configure anyio thread pool failed: %s", exc)


def _startup_step(name: str, fn) -> None:
    started_at = _utc_now()
    started = time.perf_counter()
    record_startup_step(name, status="running", started_at=started_at)
    _log.info("startup step started: %s", name)
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001
        duration_ms = int((time.perf_counter() - started) * 1000)
        record_startup_step(
            name,
            status="failed",
            started_at=started_at,
            finished_at=_utc_now(),
            duration_ms=duration_ms,
            error=str(exc),
        )
        _log.warning("startup step failed: %s duration_ms=%s error=%s", name, duration_ms, exc)
        return
    duration_ms = int((time.perf_counter() - started) * 1000)
    record_startup_step(
        name,
        status="completed",
        started_at=started_at,
        finished_at=_utc_now(),
        duration_ms=duration_ms,
        result=_summarize_startup_result(result),
    )
    _log.info("startup step completed: %s duration_ms=%s result=%s", name, duration_ms, result)


def _start_background_startup_task(name: str, fn) -> threading.Thread:
    record_startup_step(name, status="queued")
    thread = threading.Thread(
        target=_startup_step,
        args=(name, fn),
        name=f"startup-{name}",
        daemon=True,
    )
    thread.start()
    _log.info("startup step scheduled in background: %s", name)
    return thread


def _summarize_startup_result(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        return {str(key): value for key, value in result.items() if isinstance(value, (str, int, float, bool, type(None)))}
    return {"value": str(result)[:300]}


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def _startup_reconcile_stale_runs() -> dict[str, Any]:
    rec = reconcile_stale_runs()
    task_rec = reclaim_stale_task_runs()
    rec = {**rec, "task_runs_requeued": task_rec["requeued"], "task_runs_failed": task_rec["failed"]}
    if rec.get("progress_reclaimed") or rec.get("jobs_reclaimed") or rec.get("task_runs_requeued") or rec.get("task_runs_failed"):
        _log.warning("startup reclaimed stale records: %s", rec)
    return rec


def _startup_stock_metadata_check() -> dict[str, Any]:
    basic_count = count_stock_metadata()
    if basic_count > 0:
        _log.info("stock_metadata 已有 %d 条记录", basic_count)
        return {"stock_metadata_count": basic_count, "synced": False}

    if not config_service.is_system_tushare_configured():
        message = (
            "stock_metadata 为空但未配置系统 Tushare，股票搜索/选择器将不可用。"
            "请在管理员设置页配置 Tushare，或调用 POST /market/stock-basic/sync。"
        )
        _log.warning(message)
        return {"stock_metadata_count": 0, "synced": False, "reason": "system_tushare_not_configured"}

    _log.warning("stock_metadata 为空，后台启动自动同步...")
    result = sync_stock_basic(list_status="L")
    _log.warning("stock_metadata 后台启动自动同步完成: %s", result)
    return {"stock_metadata_count": 0, "synced": True, **_summarize_startup_result(result)}


def _validate_startup_configuration() -> None:
    try:
        current = validate_startup_settings()
        auth_guard = enforce_multiuser_auth_fail_closed(logger=_log)
    except ValueError as exc:
        _log.critical("startup configuration validation failed: %s", exc)
        raise
    except RuntimeError as exc:
        _log.critical("startup authentication safety validation failed: %s", exc)
        raise
    _log.info("startup configuration summary: %s", settings_sanitized_summary(current))
    _log.info("startup authentication safety summary: %s", auth_guard)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _validate_startup_configuration()
    _configure_thread_pool()

    # B-P1-8:进程内指标注册表(role=api)+周期 flush Redis 快照(daemon·测试环境不进 lifespan=零后台线程)
    from src.infrastructure.metrics import init_metrics

    init_metrics("api")

    # 启动后异步自愈：不阻塞 FastAPI 就绪，状态写入 ops dashboard。
    _start_background_startup_task("reconcile_stale_runs", _startup_reconcile_stale_runs)
    _start_background_startup_task("stock_metadata_startup_check", _startup_stock_metadata_check)

    scheduler_embedded = env_flag("ASTOCK_SCHEDULER_EMBEDDED", "false")
    register_default_jobs()
    if scheduler_embedded:
        start_scheduler()
    try:
        yield
    finally:
        if scheduler_embedded:
            stop_scheduler()


OPENAPI_TAGS = [
    {"name": "health", "description": "健康检查与系统元数据。"},
    {"name": "admin", "description": "管理类接口：任务、核对、迁移审计和系统维护。"},
    {"name": "accounts", "description": "认证用户与投资账户。"},
    {"name": "positions", "description": "持仓管理。"},
    {"name": "trades", "description": "账户交易流水、CSV/XLSX 导入和复盘统计。"},
    {"name": "market", "description": "Tushare 市场数据同步与本地查询。"},
    {"name": "stocks", "description": "个股查询与分析接口。"},
    {"name": "news", "description": "新闻采集、查询、持仓相关匹配。"},
    {"name": "llm", "description": "第三方 LLM 中转站调用与审计。"},
    {"name": "workflows", "description": "盘前与事件驱动等后台工作流。"},
    {"name": "reports", "description": "报告生成、查询、状态流转。"},
    {"name": "notifications", "description": "邮件 / PushPlus / ServerChan / 企业微信通知。"},
    {"name": "scheduler", "description": "调度器与定时任务。"},
    {"name": "tasks", "description": "PostgreSQL task_runs + Dramatiq 后台任务。"},
    {"name": "analytics", "description": "数据增强、风险评分、组合分析与归因。"},
    {"name": "technical", "description": "技术指标体系（MA/EMA/MACD/RSI/布林带）与量化信号。"},
    {"name": "backtest", "description": "策略回测：MA cross / RSI 等。"},
    {"name": "instruments", "description": "资产元数据：股票、ETF、可转债、港股、美股。"},
    {"name": "cash-flows", "description": "资金流水：转入/转出/分红/融资融券。"},
    {"name": "backup", "description": "本地数据库备份与表 CSV 导出。"},
    {"name": "fundamentals", "description": "三大财报：利润表 / 资产负债表 / 现金流量表 同步与查询，缓存过期判断。"},
    {"name": "recommendations", "description": "系统建议追踪：记录建议、定时评估真实表现、统计胜率。"},
    {"name": "auth", "description": "网页登录、邀请码、Session、API Token 和管理员用户治理。"},
]


app = FastAPI(
    title=settings.app_name,
    debug=settings.app_debug,
    lifespan=lifespan,
    openapi_tags=OPENAPI_TAGS,
    default_response_class=UTF8JSONResponse,
    description=(
        "A 股智能投研系统后端 API。\n\n"
        "- 数据：PostgreSQL + TimescaleDB，本地 DuckDB 已退出生产运行态。\n"
        "- 行情：Tushare 中转站。\n"
        "- 智能体：OpenAI 兼容中转站 + LangGraph 风格工作流。\n"
        "- 自动化：内置调度器（盘前/盘中/盘后/周末）。\n"
        "- 通知：邮件/PushPlus/ServerChan/企业微信。"
    ),
)
register_exception_handlers(app)
# Added before the outer auth/CORS/metrics middleware: those layers do not read
# request bodies, while this guard remains immediately ahead of route parsing.
app.add_middleware(UploadBodyLimitMiddleware)
# DP-P0-2: selected full-scan GETs cancel their checked-out PostgreSQL
# connections when ASGI reports that the client has disconnected.
app.add_middleware(DisconnectQueryCancelMiddleware)
# JSON-only compression stays outside route code and deliberately excludes object
# content; the middleware negotiates gzip after the response bytes are finalized.
app.add_middleware(JsonGZipMiddleware)

SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


def _allowed_origins() -> list[str]:
    origins = [
        item.strip().rstrip("/")
        for item in settings.cors_allowed_origins.split(",")
        if item.strip()
    ]
    return origins or ["http://127.0.0.1:5173", "http://localhost:5173"]


def _same_origin(origin: str | None, host: str | None, scheme: str) -> bool:
    if not origin or not host:
        return False
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    return parsed.scheme == scheme and parsed.netloc == host


def _origin_allowed(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True
    normalized = origin.rstrip("/")
    if normalized in _allowed_origins():
        return True
    forwarded_proto = request.headers.get("x-forwarded-proto")
    scheme = (forwarded_proto.split(",", 1)[0].strip() if forwarded_proto else request.url.scheme) or "http"
    return _same_origin(normalized, request.headers.get("host"), scheme)


def _csrf_token() -> str:
    return secrets.token_urlsafe(32)


def _set_csrf_cookie(response: Response, token: str | None = None) -> None:
    value = token or _csrf_token()
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=value,
        max_age=14 * 24 * 60 * 60,
        httponly=False,
        secure=settings.app_env.lower() == "production",
        samesite="lax",
        path="/",
    )
    response.headers[CSRF_HEADER_NAME] = value


def _attach_csrf_token(response: Response, request: Request) -> None:
    token = request.cookies.get(CSRF_COOKIE_NAME)
    if token:
        response.headers[CSRF_HEADER_NAME] = token
    else:
        _set_csrf_cookie(response)


def _csrf_valid(request: Request) -> bool:
    cookie_token = request.cookies.get(CSRF_COOKIE_NAME)
    header_token = request.headers.get(CSRF_HEADER_NAME)
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token, header_token)


# 默认允许本地 Web 前端访问，生产环境可通过 .env 覆盖。
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[CSRF_HEADER_NAME],
)


PUBLIC_AUTH_PATHS = {
    "/auth/status",
    "/auth/login",
    "/auth/register",
    "/auth/bootstrap-admin",
    "/auth/password-reset/consume",
    "/health",
    "/health/db",
    "/health/postgres",
    "/meta",
    "/docs",
    "/redoc",
    "/openapi.json",
}


def _auth_public_path(path: str) -> bool:
    return path in PUBLIC_AUTH_PATHS or path.startswith("/docs/") or path.startswith("/static/")


def _bearer_token(header: str | None) -> str | None:
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    return token.strip()


@app.middleware("http")
async def enforce_authentication(request: Request, call_next):
    if request.method != "OPTIONS" and request.method not in SAFE_METHODS and not _origin_allowed(request):
        return JSONResponse(status_code=403, content={"detail": "origin not allowed"})

    if request.method == "OPTIONS" or _auth_public_path(request.url.path):
        response = await call_next(request)
        _attach_csrf_token(response, request)
        return response
    status = await run_in_threadpool(auth_status)
    if not status.get("required"):
        response = await call_next(request)
        _attach_csrf_token(response, request)
        return response

    token = _bearer_token(request.headers.get("authorization"))
    user = await run_in_threadpool(get_user_by_api_token, token) if token else None
    using_bearer = user is not None
    if using_bearer and not api_token_allows_request(user.api_token_scopes, method=request.method, path=request.url.path):
        return JSONResponse(status_code=403, content={"detail": "api token scope not permitted"})
    if user is None:
        user = await run_in_threadpool(get_user_by_session_token, request.cookies.get(AUTH_COOKIE_NAME))
    if user is None:
        return JSONResponse(status_code=401, content={"detail": "authentication required"})
    if not using_bearer and request.method not in SAFE_METHODS and not _csrf_valid(request):
        return JSONResponse(status_code=403, content={"detail": "csrf token missing or invalid"})
    request.state.current_user = user
    tenant_token = set_current_user_id(user.id)
    try:
        response = await call_next(request)
    finally:
        reset_current_user_id(tenant_token)
    _attach_csrf_token(response, request)
    return response


# B-P1-8 ①a:HTTP 观测中间件——后定义=栈外层(覆盖含 auth 的全链时长)。
# route template 从 scope 取(routing 后才有=响应侧读·非原始路径防基数爆炸·未匹配归 __unmatched__);
# contextvar 累加器随请求带(postgres/cache 中央钩累加·并发请求 contextvars 天然隔离)。
# 开销:纯内存 bisect+自增(µs 级·基准测钉 <1ms);观测层异常绝不影响响应。
@app.middleware("http")
async def observe_http_requests(request: Request, call_next):
    from src.infrastructure.metrics import begin_observation, end_observation, get_registry

    started = time.perf_counter()
    token = begin_observation("http", f"{request.method} {request.url.path}")
    status_code = 500  # 未捕获异常=500(全局异常处理器同口径)
    try:
        response = await call_next(request)
        status_code = int(response.status_code)
        return response
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000
        ctx = end_observation(token)
        try:
            route = getattr(request.scope.get("route"), "path", None) or "__unmatched__"
            registry = get_registry()
            registry.histogram_observe("http_request_duration_ms", (route, request.method), elapsed_ms)
            registry.counter_inc("http_responses", (route, f"{status_code // 100}xx"))
            if ctx and ctx.get("db_queries"):
                registry.counter_inc("http_db_queries", (route,), by=int(ctx["db_queries"]))
                registry.histogram_observe("http_db_time_ms", (route,), float(ctx["db_time_ms"]))
        except Exception:  # noqa: BLE001 - 观测失败不影响响应
            _log.warning("http metrics observe failed", exc_info=True)


app.include_router(router)
