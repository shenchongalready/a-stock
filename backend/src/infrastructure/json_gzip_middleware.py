"""ASGI gzip negotiation limited to sufficiently large JSON responses."""
from __future__ import annotations

import gzip
from typing import Any, Awaitable, Callable

import anyio.to_thread
from starlette.datastructures import Headers, MutableHeaders


JSON_GZIP_MIN_BYTES = 1024
_NO_BODY_STATUSES = {204, 304}


class JsonGZipMiddleware:
    def __init__(self, app: Callable[..., Awaitable[None]], *, minimum_size: int = JSON_GZIP_MIN_BYTES) -> None:
        self.app = app
        self.minimum_size = max(0, int(minimum_size))

    async def __call__(self, scope: dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        if scope.get("type") != "http" or str(scope.get("method") or "").upper() == "HEAD" or _object_content_path(scope):
            await self.app(scope, receive, send)
            return

        start_message: dict[str, Any] | None = None
        buffered: list[bytes] = []
        passthrough = False

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal start_message, passthrough
            message_type = message.get("type")
            if message_type == "http.response.start":
                start_message = dict(message)
                if not _json_response_candidate(start_message):
                    passthrough = True
                    await send(message)
                return
            if message_type != "http.response.body" or passthrough:
                await send(message)
                return
            if start_message is None:
                await send(message)
                return
            buffered.append(bytes(message.get("body") or b""))
            if message.get("more_body", False):
                return

            body = b"".join(buffered)
            headers = MutableHeaders(scope=start_message)
            if len(body) > self.minimum_size:
                _merge_vary_accept_encoding(headers)
                request_headers = Headers(scope=scope)
                if _accepts_gzip(request_headers.get("accept-encoding")):
                    body = await anyio.to_thread.run_sync(_compress_gzip, body)
                    headers["Content-Encoding"] = "gzip"
                    headers["Content-Length"] = str(len(body))
            await send(start_message)
            await send({"type": "http.response.body", "body": body, "more_body": False})

        await self.app(scope, receive, send_wrapper)


def _json_response_candidate(message: dict[str, Any]) -> bool:
    status = int(message.get("status") or 0)
    if status in _NO_BODY_STATUSES:
        return False
    headers = Headers(raw=message.get("headers") or [])
    content_type = str(headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    return content_type == "application/json" and not headers.get("content-encoding")


def _object_content_path(scope: dict[str, Any]) -> bool:
    path = str(scope.get("path") or "")
    return "/object-assets/" in path and path.endswith("/content")


def _accepts_gzip(header: str | None) -> bool:
    if not header:
        return False
    qualities: dict[str, float] = {}
    for part in header.split(","):
        token, *params = part.strip().lower().split(";")
        if not token:
            continue
        quality = 1.0
        for param in params:
            key, separator, raw_value = param.strip().partition("=")
            if key == "q" and separator:
                try:
                    quality = max(0.0, min(float(raw_value), 1.0))
                except ValueError:
                    quality = 0.0
        qualities[token] = quality
    return qualities.get("gzip", qualities.get("*", 0.0)) > 0


def _merge_vary_accept_encoding(headers: MutableHeaders) -> None:
    current = headers.get("vary")
    values = [item.strip() for item in str(current or "").split(",") if item.strip()]
    if "*" in values:
        return
    if not any(value.lower() == "accept-encoding" for value in values):
        values.append("Accept-Encoding")
    headers["Vary"] = ", ".join(values)


def _compress_gzip(body: bytes) -> bytes:
    return gzip.compress(body, compresslevel=6, mtime=0)
