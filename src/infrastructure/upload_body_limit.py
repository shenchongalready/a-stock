"""Route-scoped ASGI request-body guard for user file upload endpoints."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from starlette.responses import JSONResponse

from src.config.settings import get_settings


UPLOAD_BODY_PATHS = frozenset({"/trade-journal/analyze", "/shadow-account/analyze"})
_JSON_CONTENT_TYPES = frozenset({"application/json"})
_MULTIPART_CONTENT_TYPE = "multipart/form-data"
_BASE64_NUMERATOR = 4
_BASE64_DENOMINATOR = 3
_JSON_FRAMING_ALLOWANCE_BYTES = 64 * 1024

Receive = Callable[[], Awaitable[dict[str, Any]]]
Send = Callable[[dict[str, Any]], Awaitable[None]]
ASGIApp = Callable[[dict[str, Any], Receive, Send], Awaitable[None]]
LimitResolver = Callable[[], int]


class _RequestBodyTooLarge(RuntimeError):
    def __init__(self, *, received_bytes: int, limit: int) -> None:
        self.received_bytes = int(received_bytes)
        self.limit = int(limit)
        super().__init__(f"request body exceeded {self.limit} bytes")


class UploadBodyLimitMiddleware:
    """Reject oversized upload transport bodies before FastAPI buffers them."""

    def __init__(self, app: ASGIApp, *, limit_resolver: LimitResolver | None = None) -> None:
        self.app = app
        self._limit_resolver = limit_resolver or upload_transport_max_bytes

    async def __call__(self, scope: dict[str, Any], receive, send) -> None:
        if not _is_guarded_request(scope):
            await self.app(scope, receive, send)
            return

        content_type = _content_type(scope)
        if content_type and not _is_allowed_content_type(str(scope.get("path") or ""), content_type):
            await _json_only_response()(scope, receive, send)
            return

        limit = int(self._limit_resolver())
        content_length = _content_length(scope)
        if content_length is not None and content_length > limit:
            await _too_large_response(received_bytes=content_length, limit=limit)(scope, receive, send)
            return

        received_bytes = 0
        response_started = False
        responded = False

        async def limited_receive() -> dict[str, Any]:
            nonlocal received_bytes, responded
            if responded:
                raise _RequestBodyTooLarge(received_bytes=received_bytes, limit=limit)
            message = await receive()
            if message.get("type") == "http.request":
                received_bytes += len(message.get("body") or b"")
                if received_bytes > limit:
                    exc = _RequestBodyTooLarge(received_bytes=received_bytes, limit=limit)
                    if not response_started:
                        responded = True
                        await _too_large_response(
                            received_bytes=exc.received_bytes,
                            limit=exc.limit,
                        )(scope, receive, send)
                    raise exc
            return message

        async def tracked_send(message: dict[str, Any]) -> None:
            nonlocal response_started
            if responded:
                return
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except _RequestBodyTooLarge as exc:
            if responded:
                return
            if response_started:
                # ASGI has no portable application-side close frame. Re-raising
                # after response start makes the server terminate the connection
                # instead of emitting an invalid second response.
                raise
            responded = True
            await _too_large_response(received_bytes=exc.received_bytes, limit=exc.limit)(scope, receive, send)


def upload_transport_max_bytes() -> int:
    """Resolve an override or derive the narrow base64/JSON transport window."""

    settings = get_settings()
    if settings.upload_transport_limit is not None:
        return int(settings.upload_transport_limit)
    decoded_limit = int(settings.upload_max_bytes)
    encoded_limit = (
        decoded_limit * _BASE64_NUMERATOR + _BASE64_DENOMINATOR - 1
    ) // _BASE64_DENOMINATOR
    # The allowance covers the JSON field name and ordinary metadata. Its
    # base64-equivalent decoded overshoot is at most 48 KiB; the exact decoded
    # UPLOAD_MAX_BYTES check remains authoritative inside the route.
    return encoded_limit + _JSON_FRAMING_ALLOWANCE_BYTES


def _is_guarded_request(scope: dict[str, Any]) -> bool:
    return (
        scope.get("type") == "http"
        and str(scope.get("method") or "").upper() == "POST"
        and str(scope.get("path") or "") in UPLOAD_BODY_PATHS
    )


def _header(scope: dict[str, Any], name: bytes) -> str | None:
    for key, value in scope.get("headers") or []:
        if bytes(key).lower() == name:
            return bytes(value).decode("latin-1").strip()
    return None


def _content_type(scope: dict[str, Any]) -> str:
    raw = _header(scope, b"content-type") or ""
    return raw.partition(";")[0].strip().lower()


def _is_json_content_type(content_type: str) -> bool:
    return content_type in _JSON_CONTENT_TYPES or content_type.endswith("+json")


def _is_allowed_content_type(path: str, content_type: str) -> bool:
    return _is_json_content_type(content_type) or (
        path == "/trade-journal/analyze" and content_type == _MULTIPART_CONTENT_TYPE
    )


def _content_length(scope: dict[str, Any]) -> int | None:
    raw = _header(scope, b"content-length")
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value >= 0 else None


def _json_only_response() -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={
            "detail": (
                "multipart/form-data is not supported for this endpoint; "
                "use application/json with file_content_base64 or a sandboxed file_path"
            )
        },
    )


def _too_large_response(*, received_bytes: int, limit: int) -> JSONResponse:
    return JSONResponse(
        status_code=413,
        content={
            "detail": (
                "upload request body is too large: "
                f"received_bytes={int(received_bytes)} bytes, transport_limit={int(limit)} bytes"
            )
        },
    )
