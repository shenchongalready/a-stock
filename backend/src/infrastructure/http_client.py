from __future__ import annotations

import json
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, Iterator
from urllib import error, request

try:  # httpx is available in the current dev/test environment, but not a hard runtime dependency yet.
    import httpcore
    import httpx
except ImportError:  # pragma: no cover - exercised only in minimal installs.
    httpcore = None  # type: ignore[assignment]
    httpx = None  # type: ignore[assignment]


DEFAULT_TIMEOUT_SECONDS = 12.0
DEFAULT_USER_AGENT = "AStockAssistant/1.0"
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_HTTP_TOTAL_DEADLINE: ContextVar[float | None] = ContextVar(
    "http_total_deadline",
    default=None,
)


class HttpClientError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, body: str | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    headers: dict[str, str]
    content: bytes

    def text(self, encoding: str = "utf-8", errors: str = "replace") -> str:
        return self.content.decode(encoding, errors=errors)

    def json(self) -> Any:
        return json.loads(self.text())


@dataclass(frozen=True)
class HttpTimeoutProfile:
    connect_seconds: float
    read_seconds: float
    pool_seconds: float
    total_seconds: float

    def for_attempt(self, remaining_seconds: float | None = None) -> Any:
        remaining = float(self.total_seconds if remaining_seconds is None else remaining_seconds)
        cap = max(0.001, remaining)
        if httpx is None:
            return cap
        return httpx.Timeout(
            timeout=cap,
            connect=min(float(self.connect_seconds), cap),
            read=min(float(self.read_seconds), cap),
            pool=min(float(self.pool_seconds), cap),
            write=min(float(self.read_seconds), cap),
        )


class _DeadlineNetworkStream:
    """Apply one request-wide monotonic deadline to every socket operation."""

    def __init__(self, delegate: Any) -> None:
        self._delegate = delegate

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._delegate.read(
            max_bytes,
            timeout=_deadline_capped_timeout(timeout, phase="read"),
        )

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._delegate.write(
            buffer,
            timeout=_deadline_capped_timeout(timeout, phase="write"),
        )

    def close(self) -> None:
        self._delegate.close()

    def start_tls(
        self,
        ssl_context: Any,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> "_DeadlineNetworkStream":
        return _DeadlineNetworkStream(
            self._delegate.start_tls(
                ssl_context,
                server_hostname=server_hostname,
                timeout=_deadline_capped_timeout(timeout, phase="connect"),
            )
        )

    def get_extra_info(self, info: str) -> Any:
        return self._delegate.get_extra_info(info)


class _DeadlineNetworkBackend:
    """Wrap httpcore's backend without creating request threads or futures."""

    def __init__(self, delegate: Any) -> None:
        self._delegate = delegate

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> _DeadlineNetworkStream:
        return _DeadlineNetworkStream(
            self._delegate.connect_tcp(
                host,
                port,
                timeout=_deadline_capped_timeout(timeout, phase="connect"),
                local_address=local_address,
                socket_options=socket_options,
            )
        )

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Any = None,
    ) -> _DeadlineNetworkStream:
        return _DeadlineNetworkStream(
            self._delegate.connect_unix_socket(
                path,
                timeout=_deadline_capped_timeout(timeout, phase="connect"),
                socket_options=socket_options,
            )
        )


@dataclass
class HttpStreamResponse:
    """A response whose body is consumed incrementally inside its context."""

    status_code: int
    headers: dict[str, str]
    _chunks: Any
    _decoded_transport_chunks: Any

    def iter_bytes(self, chunk_size: int) -> Iterator[bytes]:
        yield from self._chunks(max(1, int(chunk_size)))

    def iter_decoded_transport_bytes(self) -> Iterator[bytes]:
        """Yield decoded bytes as the transport makes them available."""
        yield from self._decoded_transport_chunks()


class HttpClient:
    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = 2,
        backoff_seconds: float = 0.4,
        headers: dict[str, str] | None = None,
        transport: Any = None,
        trust_env: bool = True,
        proxy_url: str | None = None,
    ) -> None:
        self.timeout = float(timeout)
        self.max_retries = int(max_retries)
        self.backoff_seconds = float(backoff_seconds)
        self.headers = {"User-Agent": DEFAULT_USER_AGENT, **(headers or {})}
        self.trust_env = bool(trust_env)
        self.proxy_url = proxy_url
        self._client = None
        if httpx is not None:
            kwargs: dict[str, Any] = {
                "headers": self.headers,
                "follow_redirects": True,
                "trust_env": self.trust_env,
            }
            if transport is not None:
                kwargs["transport"] = transport
            elif proxy_url is not None:
                kwargs["proxy"] = proxy_url
            self._client = httpx.Client(**kwargs)
            if transport is None:
                _install_deadline_network_backends(self._client)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        data: bytes | str | None = None,
        json_body: Any = None,
        timeout: float | None = None,
        retries: int | None = None,
        timeout_profile: HttpTimeoutProfile | None = None,
    ) -> HttpResponse:
        if timeout_profile is not None and httpx is None:
            raise HttpClientError("bounded HTTP transport unavailable")
        attempts = max(1, int(self.max_retries if retries is None else retries) + 1)
        last_error: Exception | None = None
        deadline = time.monotonic() + float(timeout_profile.total_seconds) if timeout_profile else None
        deadline_token: Token[float | None] | None = None
        if deadline is not None:
            deadline_token = _HTTP_TOTAL_DEADLINE.set(deadline)
        try:
            for attempt in range(attempts):
                remaining = _remaining_deadline_seconds(deadline)
                if remaining is not None and remaining <= 0:
                    raise HttpClientError("HTTP total deadline exceeded")
                effective_timeout = (
                    timeout_profile.for_attempt(remaining)
                    if timeout_profile is not None
                    else float(timeout or self.timeout)
                )
                try:
                    response = self._request_once(
                        method,
                        url,
                        headers=headers,
                        params=params,
                        data=data,
                        json_body=json_body,
                        timeout=effective_timeout,
                    )
                    if _deadline_expired(deadline):
                        raise HttpClientError("HTTP total deadline exceeded")
                    if response.status_code in RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
                        self._sleep(attempt, deadline=deadline)
                        continue
                    if response.status_code < 200 or response.status_code >= 300:
                        raise HttpClientError(
                            f"HTTP {response.status_code}",
                            status_code=response.status_code,
                            body=response.text()[:500],
                        )
                    return response
                except HttpClientError as exc:
                    last_error = exc
                    if _deadline_expired(deadline):
                        raise HttpClientError("HTTP total deadline exceeded") from exc
                    if (
                        (exc.status_code is not None and exc.status_code not in RETRYABLE_STATUS_CODES)
                        or attempt + 1 >= attempts
                    ):
                        raise
                except (TimeoutError, OSError) as exc:
                    last_error = exc
                    if _deadline_expired(deadline):
                        raise HttpClientError("HTTP total deadline exceeded") from exc
                    if attempt + 1 >= attempts:
                        raise HttpClientError(str(exc)) from exc
                self._sleep(attempt, deadline=deadline)
            raise HttpClientError(str(last_error) if last_error else "HTTP request failed")
        finally:
            if deadline_token is not None:
                _HTTP_TOTAL_DEADLINE.reset(deadline_token)

    def get_bytes(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        retries: int | None = None,
        timeout_profile: HttpTimeoutProfile | None = None,
    ) -> bytes:
        return self.request(
            "GET",
            url,
            headers=headers,
            timeout=timeout,
            retries=retries,
            timeout_profile=timeout_profile,
        ).content

    def get_text(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        retries: int | None = None,
        timeout_profile: HttpTimeoutProfile | None = None,
        encoding: str = "utf-8",
        errors: str = "replace",
    ) -> str:
        return self.request(
            "GET",
            url,
            headers=headers,
            timeout=timeout,
            retries=retries,
            timeout_profile=timeout_profile,
        ).text(
            encoding=encoding,
            errors=errors,
        )

    def get_json(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        retries: int | None = None,
        timeout_profile: HttpTimeoutProfile | None = None,
    ) -> Any:
        return json.loads(
            self.get_text(
                url,
                headers=headers,
                timeout=timeout,
                retries=retries,
                timeout_profile=timeout_profile,
            )
        )

    @contextmanager
    def stream(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        data: bytes | str | None = None,
        json_body: Any = None,
        timeout: float | None = None,
        timeout_profile: HttpTimeoutProfile | None = None,
    ) -> Iterator[HttpStreamResponse]:
        """Open one streaming response without materializing its body."""
        from urllib.parse import urlsplit

        if timeout_profile is not None and httpx is None:
            raise HttpClientError("bounded HTTP transport unavailable")
        started = time.perf_counter()
        outcome = "ok"
        deadline_token: Token[float | None] | None = None
        if timeout_profile is not None:
            deadline_token = _HTTP_TOTAL_DEADLINE.set(
                time.monotonic() + float(timeout_profile.total_seconds)
            )
        try:
            with self._stream_dispatch_once(
                method,
                url,
                headers=headers,
                params=params,
                data=data,
                json_body=json_body,
                timeout=(
                    timeout_profile.for_attempt()
                    if timeout_profile is not None
                    else float(timeout or self.timeout)
                ),
            ) as response:
                if response.status_code < 200 or response.status_code >= 300:
                    outcome = f"http_{response.status_code // 100}xx"
                    body = b""
                    for chunk in response.iter_bytes(512):
                        body += chunk[: 500 - len(body)]
                        if len(body) >= 500:
                            break
                    raise HttpClientError(
                        f"HTTP {response.status_code}",
                        status_code=response.status_code,
                        body=body.decode("utf-8", errors="replace"),
                    )
                yield response
        except Exception:
            if outcome == "ok":
                outcome = "error"
            raise
        finally:
            if deadline_token is not None:
                _HTTP_TOTAL_DEADLINE.reset(deadline_token)
            try:
                from src.infrastructure.metrics import get_registry

                host = urlsplit(url).netloc or "__unknown__"
                registry = get_registry()
                registry.histogram_observe(
                    "provider_request_duration_ms",
                    (host,),
                    (time.perf_counter() - started) * 1000,
                )
                registry.counter_inc("provider_requests", (host, outcome))
            except Exception:  # noqa: BLE001
                pass

    @contextmanager
    def _stream_dispatch_once(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None,
        params: dict[str, Any] | None,
        data: bytes | str | None,
        json_body: Any,
        timeout: Any,
    ) -> Iterator[HttpStreamResponse]:
        if self._client is not None and httpx is not None:
            try:
                with self._client.stream(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    content=data,
                    json=json_body,
                    timeout=timeout,
                ) as response:
                    yield HttpStreamResponse(
                        status_code=response.status_code,
                        headers={str(k): str(v) for k, v in response.headers.items()},
                        _chunks=response.iter_bytes,
                        _decoded_transport_chunks=lambda: response.iter_bytes(chunk_size=None),
                    )
                return
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise HttpClientError(self._redact_proxy_secret(str(exc))) from exc

        if params:
            from urllib import parse

            separator = "&" if "?" in url else "?"
            url = url + separator + parse.urlencode(params)
        body = data
        merged_headers = {**self.headers, **(headers or {})}
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            merged_headers.setdefault("Content-Type", "application/json")
        if isinstance(body, str):
            body = body.encode("utf-8")
        req = request.Request(url, data=body, headers=merged_headers, method=method.upper())
        try:
            response = self._urllib_opener().open(req, timeout=_urllib_timeout(timeout))  # noqa: S310
        except error.HTTPError as exc:
            body_text = exc.read(500).decode("utf-8", errors="replace")
            raise HttpClientError(f"HTTP {exc.code}", status_code=exc.code, body=body_text) from exc
        except error.URLError as exc:
            raise HttpClientError(self._redact_proxy_secret(str(exc.reason))) from exc

        def chunks(chunk_size: int) -> Iterator[bytes]:
            while True:
                chunk = response.read(chunk_size)
                if not chunk:
                    return
                yield chunk

        def decoded_transport_chunks() -> Iterator[bytes]:
            read_available = getattr(response, "read1", response.read)
            while True:
                chunk = read_available(64 * 1024)
                if not chunk:
                    return
                yield chunk

        try:
            yield HttpStreamResponse(
                status_code=int(getattr(response, "status", 200)),
                headers={str(k): str(v) for k, v in response.headers.items()},
                _chunks=chunks,
                _decoded_transport_chunks=decoded_transport_chunks,
            )
        finally:
            response.close()

    def _request_once(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None,
        params: dict[str, Any] | None,
        data: bytes | str | None,
        json_body: Any,
        timeout: Any,
    ) -> HttpResponse:
        # B-P1-8 ①c:provider 外呼 per-host 时长直方图(attempt 级=单次网络往返·重试各计一次)。
        # ★DNS/TTFB 分段如实标不可得:同步 httpx 无 event hook 暴露连接分段·response 返回时
        # content 已读完 → 只记总时长(派工 best-effort 授权)。host 基数由注册表上限+溢出桶
        # 兜底(真 host 集合 ~十几个·等效白名单·免维护硬清单)。观测层异常绝不影响外呼。
        from urllib.parse import urlsplit

        started = time.perf_counter()
        outcome = "ok"
        try:
            response = self._dispatch_once(
                method, url, headers=headers, params=params, data=data, json_body=json_body, timeout=timeout
            )
            if response.status_code >= 400:
                outcome = f"http_{response.status_code // 100}xx"
            return response
        except Exception:
            outcome = "error"
            raise
        finally:
            try:
                from src.infrastructure.metrics import get_registry

                host = urlsplit(url).netloc or "__unknown__"
                registry = get_registry()
                registry.histogram_observe("provider_request_duration_ms", (host,), (time.perf_counter() - started) * 1000)
                registry.counter_inc("provider_requests", (host, outcome))
            except Exception:  # noqa: BLE001
                pass

    def _dispatch_once(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None,
        params: dict[str, Any] | None,
        data: bytes | str | None,
        json_body: Any,
        timeout: Any,
    ) -> HttpResponse:
        if self._client is not None and httpx is not None:
            try:
                resp = self._client.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    content=data,
                    json=json_body,
                    timeout=timeout,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                raise HttpClientError(self._redact_proxy_secret(str(exc))) from exc
            return HttpResponse(
                status_code=resp.status_code,
                headers={str(k): str(v) for k, v in resp.headers.items()},
                content=resp.content,
            )
        return self._urllib_request_once(
            method,
            url,
            headers=headers,
            params=params,
            data=data,
            json_body=json_body,
            timeout=timeout,
        )

    def _urllib_request_once(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None,
        params: dict[str, Any] | None,
        data: bytes | str | None,
        json_body: Any,
        timeout: Any,
    ) -> HttpResponse:
        if params:
            from urllib import parse

            separator = "&" if "?" in url else "?"
            url = url + separator + parse.urlencode(params)
        body = data
        merged_headers = {**self.headers, **(headers or {})}
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            merged_headers.setdefault("Content-Type", "application/json")
        if isinstance(body, str):
            body = body.encode("utf-8")
        req = request.Request(url, data=body, headers=merged_headers, method=method.upper())
        try:
            with self._urllib_opener().open(req, timeout=_urllib_timeout(timeout)) as resp:  # noqa: S310
                return HttpResponse(
                    status_code=int(getattr(resp, "status", 200)),
                    headers={str(k): str(v) for k, v in resp.headers.items()},
                    content=resp.read(),
                )
        except error.HTTPError as exc:
            body_text = exc.read().decode("utf-8", errors="replace")[:500]
            raise HttpClientError(f"HTTP {exc.code}", status_code=exc.code, body=body_text) from exc
        except error.URLError as exc:
            raise HttpClientError(self._redact_proxy_secret(str(exc.reason))) from exc

    def _urllib_opener(self) -> Any:
        if self.proxy_url is not None:
            return request.build_opener(
                request.ProxyHandler({"http": self.proxy_url, "https": self.proxy_url})
            )
        if not self.trust_env:
            return request.build_opener(request.ProxyHandler({}))
        return request.build_opener()

    def _redact_proxy_secret(self, message: str) -> str:
        if not self.proxy_url:
            return message
        redacted = message.replace(self.proxy_url, "<provider-proxy>")
        return re.sub(r"(?i)(https?://)[^/@\s]+@", r"\1<redacted>@", redacted)

    def _sleep(self, attempt: int, *, deadline: float | None = None) -> None:
        wait_seconds = self.backoff_seconds * (attempt + 1)
        if wait_seconds <= 0:
            return
        remaining = _remaining_deadline_seconds(deadline)
        if remaining is not None and remaining <= 0:
            raise HttpClientError("HTTP total deadline exceeded")
        if remaining is not None and wait_seconds >= remaining:
            time.sleep(max(0.0, remaining))
            raise HttpClientError("HTTP total deadline exceeded")
        time.sleep(wait_seconds)


def _remaining_deadline_seconds(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    return float(deadline) - time.monotonic()


def _deadline_expired(deadline: float | None) -> bool:
    remaining = _remaining_deadline_seconds(deadline)
    return remaining is not None and remaining <= 0


def _deadline_capped_timeout(timeout: float | None, *, phase: str) -> float | None:
    deadline = _HTTP_TOTAL_DEADLINE.get()
    if deadline is None:
        return timeout
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        if httpcore is None:  # pragma: no cover - guarded before bounded requests.
            raise TimeoutError("HTTP total deadline exceeded")
        error_type = {
            "connect": httpcore.ConnectTimeout,
            "write": httpcore.WriteTimeout,
            "read": httpcore.ReadTimeout,
        }[phase]
        raise error_type("HTTP total deadline exceeded")
    if timeout is None:
        return remaining
    return min(float(timeout), remaining)


def _install_deadline_network_backends(client: Any) -> None:
    """Wrap every httpx transport (including environment proxy mounts) once."""

    transports = [getattr(client, "_transport", None)]
    transports.extend(value for value in getattr(client, "_mounts", {}).values() if value is not None)
    seen: set[int] = set()
    for transport in transports:
        if transport is None or id(transport) in seen:
            continue
        seen.add(id(transport))
        pool = getattr(transport, "_pool", None)
        backend = getattr(pool, "_network_backend", None)
        if backend is None or isinstance(backend, _DeadlineNetworkBackend):
            continue
        pool._network_backend = _DeadlineNetworkBackend(backend)


def _urllib_timeout(timeout: Any) -> float:
    if isinstance(timeout, (int, float)):
        return float(timeout)
    values = [
        getattr(timeout, "connect", None),
        getattr(timeout, "read", None),
        getattr(timeout, "pool", None),
        getattr(timeout, "write", None),
    ]
    finite = [float(value) for value in values if isinstance(value, (int, float)) and value > 0]
    return min(finite) if finite else DEFAULT_TIMEOUT_SECONDS


class ProviderHttpClient:
    """Route each URL through a direct or explicitly authenticated proxy client."""

    def __init__(self) -> None:
        self._direct = HttpClient(trust_env=False)
        self._proxies: dict[str, HttpClient] = {}

    def close(self) -> None:
        self._direct.close()
        for client in self._proxies.values():
            client.close()
        self._proxies.clear()

    def _client_for(self, url: str) -> HttpClient:
        from src.infrastructure.provider_egress import policy_for_url, proxy_url_for

        policy = policy_for_url(url)
        proxy_url = proxy_url_for(policy)
        if proxy_url is None:
            return self._direct
        client = self._proxies.get(proxy_url)
        if client is None:
            client = HttpClient(trust_env=False, proxy_url=proxy_url)
            self._proxies[proxy_url] = client
        return client

    def request(self, method: str, url: str, **kwargs: Any) -> HttpResponse:
        return self._client_for(url).request(method, url, **kwargs)

    def get_bytes(self, url: str, **kwargs: Any) -> bytes:
        return self._client_for(url).get_bytes(url, **kwargs)

    def get_text(self, url: str, **kwargs: Any) -> str:
        return self._client_for(url).get_text(url, **kwargs)

    def get_json(self, url: str, **kwargs: Any) -> Any:
        return self._client_for(url).get_json(url, **kwargs)

    @contextmanager
    def stream(self, method: str, url: str, **kwargs: Any) -> Iterator[HttpStreamResponse]:
        with self._client_for(url).stream(method, url, **kwargs) as response:
            yield response


_SHARED_HTTP_CLIENT: ProviderHttpClient | None = None


def get_shared_http_client() -> ProviderHttpClient:
    global _SHARED_HTTP_CLIENT
    if _SHARED_HTTP_CLIENT is None:
        _SHARED_HTTP_CLIENT = ProviderHttpClient()
    return _SHARED_HTTP_CLIENT
