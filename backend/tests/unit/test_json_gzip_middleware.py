from __future__ import annotations

import asyncio
import gzip
from pathlib import Path
from typing import Any

import pytest

from src.infrastructure import json_gzip_middleware as middleware


pytestmark = pytest.mark.unit


def _call(
    *,
    body: bytes,
    accept_encoding: str | None = "gzip",
    method: str = "GET",
    status: int = 200,
    content_type: str = "application/json; charset=utf-8",
    response_headers: list[tuple[bytes, bytes]] | None = None,
    path: str = "/tasks",
    chunks: int = 1,
) -> list[dict[str, Any]]:
    async def downstream(scope, receive, send):
        headers = [(b"content-type", content_type.encode("latin1")), *(response_headers or [])]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        chunk_size = max(1, len(body) // chunks)
        pieces = [body[index : index + chunk_size] for index in range(0, len(body), chunk_size)] or [b""]
        for index, piece in enumerate(pieces):
            await send(
                {
                    "type": "http.response.body",
                    "body": piece,
                    "more_body": index < len(pieces) - 1,
                }
            )

    async def run() -> list[dict[str, Any]]:
        request_headers = []
        if accept_encoding is not None:
            request_headers.append((b"accept-encoding", accept_encoding.encode("latin1")))
        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "headers": request_headers,
        }
        messages: list[dict[str, Any]] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(dict(message))

        await middleware.JsonGZipMiddleware(downstream)(scope, receive, send)
        return messages

    return asyncio.run(run())


def _headers(messages: list[dict[str, Any]]) -> dict[str, str]:
    return {
        key.decode("latin1").lower(): value.decode("latin1")
        for key, value in messages[0]["headers"]
    }


def test_large_json_gzip_is_byte_exact_and_merges_vary() -> None:
    body = b'{"items":[' + b'"aaaaaaaaaaaaaaaa",' * 400 + b'null]}'
    messages = _call(
        body=body,
        response_headers=[(b"vary", b"Origin"), (b"content-length", str(len(body)).encode())],
        chunks=3,
    )
    headers = _headers(messages)
    encoded = messages[1]["body"]
    assert headers["content-encoding"] == "gzip"
    assert headers["vary"] == "Origin, Accept-Encoding"
    assert int(headers["content-length"]) == len(encoded)
    assert gzip.decompress(encoded) == body
    assert len(encoded) < len(body) * 0.2


@pytest.mark.parametrize("accept_encoding", [None, "br", "gzip;q=0, br", "identity"])
def test_large_json_without_gzip_support_stays_identity(accept_encoding: str | None) -> None:
    body = b'{"value":"' + b"x" * 2000 + b'"}'
    messages = _call(body=body, accept_encoding=accept_encoding)
    assert messages[1]["body"] == body
    headers = _headers(messages)
    assert "content-encoding" not in headers
    assert headers["vary"] == "Accept-Encoding"


def test_gzip_br_selects_gzip_and_explicit_zero_beats_wildcard() -> None:
    body = b'{"value":"' + b"x" * 2000 + b'"}'
    assert _headers(_call(body=body, accept_encoding="gzip, br"))["content-encoding"] == "gzip"
    identity = _call(body=body, accept_encoding="gzip;q=0, *;q=1")
    assert "content-encoding" not in _headers(identity)
    assert identity[1]["body"] == body


def test_small_json_is_not_compressed_or_given_new_vary() -> None:
    body = b'{"ok":true}'
    messages = _call(body=body, response_headers=[(b"vary", b"Origin")])
    assert messages[1]["body"] == body
    assert _headers(messages)["vary"] == "Origin"


@pytest.mark.parametrize(
    ("method", "status", "content_type", "headers", "path"),
    [
        ("HEAD", 200, "application/json", [], "/tasks"),
        ("GET", 204, "application/json", [], "/tasks"),
        ("GET", 304, "application/json", [], "/tasks"),
        ("GET", 200, "text/event-stream", [], "/events"),
        ("GET", 200, "application/pdf", [], "/report.pdf"),
        ("GET", 200, "text/csv", [], "/export.csv"),
        ("GET", 200, "application/json", [(b"content-encoding", b"custom")], "/tasks"),
        ("GET", 200, "application/json", [], "/admin/object-assets/1/content"),
    ],
)
def test_excluded_responses_are_untouched(method, status, content_type, headers, path) -> None:
    body = b"x" * 2048
    messages = _call(
        body=body,
        method=method,
        status=status,
        content_type=content_type,
        response_headers=headers,
        path=path,
    )
    assert messages[1]["body"] == body
    result_headers = _headers(messages)
    assert result_headers.get("content-encoding") != "gzip"
    assert "accept-encoding" not in result_headers.get("vary", "").lower()


def test_compression_runs_through_thread_offload(monkeypatch) -> None:
    called: list[bytes] = []

    async def fake_run_sync(fn, body):
        called.append(body)
        return fn(body)

    monkeypatch.setattr(middleware.anyio.to_thread, "run_sync", fake_run_sync)
    body = b'{"value":"' + b"x" * 2000 + b'"}'
    messages = _call(body=body)
    assert called == [body]
    assert gzip.decompress(messages[1]["body"]) == body


def test_main_registers_json_gzip_without_route_changes() -> None:
    source = Path("src/main.py").read_text(encoding="utf-8")
    assert "app.add_middleware(JsonGZipMiddleware)" in source
