"""Shared Eastmoney HTTP helpers.

The project uses several Eastmoney surfaces:
- datacenter-web: table-like reports with reportName/filter/sort params.
- reportapi: research list and PDF metadata.
- push2/push2his: quote-like JSON payloads.

This module keeps JSON/JSONP/gzip/retry handling in one place so data services
can focus on normalization and scoring.
"""
from __future__ import annotations

import gzip
import json
import random
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from src.services.shared.ts_code import code_to_ts_code
from src.config.runtime_env import env_interval_seconds
from src.infrastructure.http_client import HttpClientError, get_shared_http_client
from src.infrastructure.provider_guard import escalate_cooldown_ttl, raise_if_provider_cooling, set_provider_cooldown
from src.utils.bounded_io import (
    DEFAULT_DOWNLOAD_MAX_BYTES,
    DownloadedFile,
    DownloadTooLargeError,
    InvalidDownloadContentError,
    download_to_file,
)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 EastmoneyClient/1.0"
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EASTMONEY_TRANSIENT_COOLDOWN_SECONDS = 45
# EM-COOLDOWN-CLASSIFY(2026-07-15):风控 cooldown 走连击升级 45→90→180 封顶(风控恢复慢·
# 可比瞬态长);瞬态(timeout/5xx/连接重置)保留定值 45 + 0.4×n 退避 retry。
EASTMONEY_RISK_COOLDOWN_BASE_SECONDS = 45
EASTMONEY_RISK_COOLDOWN_MAX_SECONDS = 180
_RISK_MARKER = "passportWeb"
_RISK_SNIFF_BYTES = 4096  # 风控页是小 HTML·只嗅前段(bytes 面可能是 PDF 等大二进制)
# 回炉裁定(2026-07-15):断连/空响应归**瞬态-retry 桶**(曾按诊断归风控·回炉改回——断连可能
# 是负载/网络非风控):走现有 retry 链,耗尽仍失败才 cooldown(reason="connection_dropped"·
# 定值 45·不走 escalate);真风控=403/passportWeb 保持非-retry+escalate。
_DISCONNECT_MARKERS = (
    "server disconnected",  # httpx: "Server disconnected without sending a response."
    "remote end closed connection",  # urllib: http.client.RemoteDisconnected
    "empty reply from server",  # curl 52 同义形(防漏)
    "empty response from server",  # 本模块对 200 空 body 的自抛形(进 retry 链)
)


def _risk_control_reason(exc: Exception | None = None, *, body_text: str | None = None) -> str | None:
    """真风控信号(非-retry+escalate·v3.2.5 口径):HTTP 403 / passportWeb(错误体或 200
    风控重定向页)。命中返回 reason=立即 cooldown 不 retry;None=交回 retry 链。"""
    if isinstance(exc, HttpClientError):
        if exc.status_code == 403:
            return "risk_control: HTTP 403"
        if exc.body and _RISK_MARKER in str(exc.body):
            return "risk_control: passportWeb in error body"
    if body_text is not None and _RISK_MARKER in body_text[:_RISK_SNIFF_BYTES]:
        return "risk_control: passportWeb redirect"
    return None


def _connection_dropped(exc: Exception | None) -> bool:
    """断连/空响应判(瞬态桶内的 reason 分流):耗尽后 cooldown reason=connection_dropped。"""
    if exc is None:
        return False
    message = str(exc).lower()
    return any(marker in message for marker in _DISCONNECT_MARKERS)


def _transient_cooldown_reason(last_error: Exception | None, fallback: str) -> str:
    if _connection_dropped(last_error):
        return "connection_dropped"
    return str(last_error) if last_error else fallback


def _set_risk_cooldown(scope: str, reason: str) -> None:
    """风控封禁:立即冷却·不 retry(重试加载 prolong 封禁)。ttl 经 provider 级连击升级。"""
    ttl = escalate_cooldown_ttl(
        "eastmoney",
        base_ttl_seconds=EASTMONEY_RISK_COOLDOWN_BASE_SECONDS,
        max_ttl_seconds=EASTMONEY_RISK_COOLDOWN_MAX_SECONDS,
    )
    set_provider_cooldown("eastmoney", scope, ttl_seconds=ttl, reason=reason)


def _em_min_interval() -> float:
    # ST-5 settings 收口:经 runtime_env 统一读点(调用时读·语义保真)
    return env_interval_seconds("EASTMONEY_MIN_INTERVAL_SECONDS", 1.0)


# 东财统一节流:所有 eastmoney_get_* 前串行 + ≥EM_MIN_INTERVAL 间隔 + jitter,线程安全。
# 参考实测封禁阈值:>5/s、≥10 并发、≥200/min、≥300/5min→封 IP。锁在 sleep 期间持有 → 天然并发=1(串行),
# 即使批量池并行调用也被序列化,无需另设 pool workers=1。
EM_MIN_INTERVAL = _em_min_interval()
_EM_JITTER = (0.1, 0.5)
_em_lock = threading.Lock()
_em_last_call = [0.0]


def _em_throttle() -> None:
    with _em_lock:
        wait = EM_MIN_INTERVAL - (time.time() - _em_last_call[0])
        if wait > 0:
            time.sleep(wait + random.uniform(*_EM_JITTER))
        _em_last_call[0] = time.time()


def normalize_ts_code(ts_code: str) -> str:
    # ST-2 案 B:委托 shared 唯一乙实现(修旧版盲 9→SH 误吞 920 北交所段)
    return code_to_ts_code(ts_code)


def ts_code_to_symbol(ts_code: str) -> str:
    return normalize_ts_code(ts_code).split(".")[0]


def ts_code_to_secid(ts_code: str) -> str:
    code = normalize_ts_code(ts_code)
    symbol, market = code.split(".", 1) if "." in code else (code, "")
    market_id = "1" if market == "SH" else "0"
    if market == "BJ":
        market_id = "0"
    return f"{market_id}.{symbol}"


def symbol_to_ts_code(symbol: str | None, secucode: str | None = None) -> str | None:
    if secucode and "." in str(secucode):
        parts = str(secucode).upper().split(".")
        if len(parts) == 2 and len(parts[0]) == 6:
            return f"{parts[0]}.{parts[1]}"
    if not symbol:
        return None
    code = str(symbol).strip().upper()
    if "." in code:
        return normalize_ts_code(code)
    return code_to_ts_code(code)  # ST-2:裸码分支走 shared(修盲 9→SH·补 5 基金段)


def eastmoney_get_json(
    url: str,
    *,
    referer: str = "https://data.eastmoney.com/",
    timeout: int = 12,
    retries: int = 2,
) -> dict[str, Any]:
    raise_if_provider_cooling("eastmoney", "json")
    _em_throttle()
    last_error: Exception | None = None
    for attempt in range(max(1, retries + 1)):
        try:
            raw = get_shared_http_client().get_bytes(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept-Encoding": "gzip",
                    "Referer": referer,
                },
                timeout=timeout,
                retries=0,
            )
            if raw.startswith(b"\x1f\x8b"):
                raw = gzip.decompress(raw)
            text = raw.decode("utf-8", errors="replace")
            if not text.strip():  # 200 空响应:瞬态桶(回炉裁定)——抛可重试形进 retry 链
                raise HttpClientError("empty response from server")
            risk = _risk_control_reason(body_text=text)
            if risk:  # 200 风控页:不进 retry(RuntimeError 穿透下方 except 集)
                _set_risk_cooldown("json", risk)
                raise RuntimeError(f"eastmoney {risk}")
            match = re.match(r"^\s*[\w$]+\((.+)\)\s*;?\s*$", text)
            if match:
                text = match.group(1)
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                cleaned = text.replace("\\'", "'")
                cleaned = "".join(ch for ch in cleaned if ord(ch) >= 0x20 or ch in "\n\r\t")
                return json.loads(cleaned, strict=False)
        except (HttpClientError, json.JSONDecodeError, UnicodeError, OSError) as exc:
            risk = _risk_control_reason(exc)
            if risk:  # ★风控不 retry:立即冷却快失败(重试加载 prolong 封禁)
                _set_risk_cooldown("json", risk)
                raise RuntimeError(f"eastmoney {risk}") from exc
            last_error = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    set_provider_cooldown(
        "eastmoney",
        "json",
        ttl_seconds=EASTMONEY_TRANSIENT_COOLDOWN_SECONDS,
        reason=_transient_cooldown_reason(last_error, "eastmoney request failed"),
    )
    raise RuntimeError(str(last_error) if last_error else "eastmoney request failed")


def eastmoney_get_bytes(
    url: str,
    *,
    referer: str = "https://data.eastmoney.com/",
    timeout: int = 30,
    retries: int = 2,
    accept: str = "*/*",
) -> bytes:
    raise_if_provider_cooling("eastmoney", "bytes")
    _em_throttle()
    last_error: Exception | None = None
    for attempt in range(max(1, retries + 1)):
        try:
            raw = get_shared_http_client().get_bytes(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept": accept,
                    "Accept-Encoding": "gzip",
                    "Referer": referer,
                },
                timeout=timeout,
                retries=0,
            )
            if raw.startswith(b"\x1f\x8b"):
                raw = gzip.decompress(raw)
            if not raw:  # 空响应:瞬态桶(回炉裁定)——抛可重试形进 retry 链
                raise HttpClientError("empty response from server")
            risk = _risk_control_reason(body_text=raw[:_RISK_SNIFF_BYTES].decode("utf-8", errors="replace"))
            if risk:  # 风控页(二进制面只嗅前段·PDF 等大件不全量 decode)
                _set_risk_cooldown("bytes", risk)
                raise RuntimeError(f"eastmoney {risk}")
            return raw
        except (HttpClientError, TimeoutError, OSError) as exc:
            risk = _risk_control_reason(exc)
            if risk:  # ★风控不 retry:立即冷却快失败
                _set_risk_cooldown("bytes", risk)
                raise RuntimeError(f"eastmoney {risk}") from exc
            last_error = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    set_provider_cooldown(
        "eastmoney",
        "bytes",
        ttl_seconds=EASTMONEY_TRANSIENT_COOLDOWN_SECONDS,
        reason=_transient_cooldown_reason(last_error, "eastmoney binary request failed"),
    )
    raise RuntimeError(str(last_error) if last_error else "eastmoney binary request failed")


def eastmoney_download_file(
    url: str,
    destination: str | Path,
    *,
    referer: str = "https://data.eastmoney.com/",
    timeout: int = 30,
    retries: int = 2,
    accept: str = "*/*",
    max_bytes: int = DEFAULT_DOWNLOAD_MAX_BYTES,
    expected_magic: bytes | None = None,
) -> DownloadedFile:
    """Download one bounded binary response without materializing its body."""
    raise_if_provider_cooling("eastmoney", "bytes")
    _em_throttle()
    last_error: Exception | None = None
    for attempt in range(max(1, retries + 1)):
        try:
            return download_to_file(
                get_shared_http_client(),
                url,
                destination,
                headers={
                    "User-Agent": UA,
                    "Accept": accept,
                    # A compressed transfer cannot be signature-checked or byte
                    # limited against the published file while it is streamed.
                    "Accept-Encoding": "identity",
                    "Referer": referer,
                },
                timeout=timeout,
                max_bytes=max_bytes,
                expected_magic=expected_magic,
            )
        except DownloadTooLargeError:
            raise
        except InvalidDownloadContentError as exc:
            risk = _risk_control_reason(body_text=exc.prefix.decode("utf-8", errors="replace"))
            if risk:
                _set_risk_cooldown("bytes", risk)
                raise RuntimeError(f"eastmoney {risk}") from exc
            raise RuntimeError(str(exc)) from exc
        except (HttpClientError, TimeoutError, OSError) as exc:
            risk = _risk_control_reason(exc)
            if risk:
                _set_risk_cooldown("bytes", risk)
                raise RuntimeError(f"eastmoney {risk}") from exc
            last_error = exc
            if attempt < retries:
                time.sleep(0.4 * (attempt + 1))
    set_provider_cooldown(
        "eastmoney",
        "bytes",
        ttl_seconds=EASTMONEY_TRANSIENT_COOLDOWN_SECONDS,
        reason=_transient_cooldown_reason(last_error, "eastmoney binary download failed"),
    )
    raise RuntimeError(str(last_error) if last_error else "eastmoney binary download failed")


def eastmoney_datacenter(
    report_name: str,
    *,
    columns: str = "ALL",
    filter: str = "",
    sort_columns: str = "",
    sort_types: str = "",
    page_size: int = 50,
    page_number: int = 1,
    extra: dict[str, str] | None = None,
    referer: str = "https://data.eastmoney.com/",
) -> dict[str, Any]:
    params: dict[str, str] = {
        "sortColumns": sort_columns,
        "sortTypes": sort_types,
        "pageSize": str(page_size),
        "pageNumber": str(page_number),
        "columns": columns,
        "reportName": report_name,
    }
    if filter:
        params["filter"] = filter
    if extra:
        params.update({k: str(v) for k, v in extra.items() if v is not None})
    url = DATACENTER_URL + "?" + urllib.parse.urlencode(params, safe="(),.")
    return eastmoney_get_json(url, referer=referer)


def extract_datacenter_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    result = payload.get("result") or {}
    rows = result.get("data") or payload.get("data") or []
    if isinstance(rows, list):
        return [r for r in rows if isinstance(r, dict)]
    if isinstance(rows, dict):
        return [v for v in rows.values() if isinstance(v, dict)]
    return []
