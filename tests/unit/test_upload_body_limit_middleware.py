from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest

from src.infrastructure.upload_body_limit import (
    UploadBodyLimitMiddleware,
    _RequestBodyTooLarge,
    upload_transport_max_bytes,
)


pytestmark = pytest.mark.unit


def _scope(*, path: str, headers: list[tuple[bytes, bytes]] | None = None) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }


def _run_request(
    *,
    path: str,
    chunks: list[bytes],
    limit: int,
    headers: list[tuple[bytes, bytes]] | None = None,
    receive_error_status: int | None = None,
) -> dict[str, Any]:
    receive_calls = 0
    downstream_calls = 0
    downstream_body = bytearray()
    sent: list[dict[str, Any]] = []
    queue = [
        {
            "type": "http.request",
            "body": chunk,
            "more_body": index < len(chunks) - 1,
        }
        for index, chunk in enumerate(chunks)
    ]

    async def receive() -> dict[str, Any]:
        nonlocal receive_calls
        receive_calls += 1
        if not queue:
            return {"type": "http.disconnect"}
        return queue.pop(0)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    async def downstream(_scope, guarded_receive, guarded_send) -> None:
        nonlocal downstream_calls
        downstream_calls += 1
        try:
            while True:
                message = await guarded_receive()
                if message.get("type") != "http.request":
                    break
                downstream_body.extend(message.get("body") or b"")
                if not message.get("more_body", False):
                    break
        except _RequestBodyTooLarge:
            if receive_error_status is None:
                raise
            await guarded_send(
                {
                    "type": "http.response.start",
                    "status": receive_error_status,
                    "headers": [],
                }
            )
            await guarded_send(
                {
                    "type": "http.response.body",
                    "body": b'{"detail":"downstream parse error"}',
                }
            )
            return
        await guarded_send({"type": "http.response.start", "status": 200, "headers": []})
        await guarded_send({"type": "http.response.body", "body": bytes(downstream_body)})

    middleware = UploadBodyLimitMiddleware(downstream, limit_resolver=lambda: limit)
    asyncio.run(middleware(_scope(path=path, headers=headers), receive, send))
    status = next(message["status"] for message in sent if message["type"] == "http.response.start")
    response_body = b"".join(message.get("body") or b"" for message in sent if message["type"] == "http.response.body")
    return {
        "status": status,
        "response_body": response_body,
        "response_start_count": sum(message["type"] == "http.response.start" for message in sent),
        "receive_calls": receive_calls,
        "downstream_calls": downstream_calls,
        "downstream_body": bytes(downstream_body),
        "remaining_chunks": list(queue),
    }


@pytest.mark.parametrize("path", ["/trade-journal/analyze", "/shadow-account/analyze"])
def test_content_length_oversize_returns_413_without_reading_body(path: str) -> None:
    result = _run_request(
        path=path,
        chunks=[b"must-not-be-read"],
        limit=5,
        headers=[
            (b"content-type", b"application/json"),
            (b"content-length", b"6"),
        ],
    )

    assert result["status"] == 413
    assert result["receive_calls"] == 0
    assert result["downstream_calls"] == 0
    assert b"received_bytes=6" in result["response_body"]


@pytest.mark.parametrize("path", ["/trade-journal/analyze", "/shadow-account/analyze"])
def test_chunked_oversize_interrupts_at_first_exceeding_chunk(path: str) -> None:
    result = _run_request(
        path=path,
        chunks=[b"1234", b"5678", b"must-not-be-read"],
        limit=6,
        headers=[(b"content-type", b"application/json")],
    )

    assert result["status"] == 413
    assert result["receive_calls"] == 2
    assert len(result["remaining_chunks"]) == 1
    assert result["response_start_count"] == 1
    assert b"received_bytes=8" in result["response_body"]


def test_shadow_parse_layer_cannot_replace_chunked_413_with_400() -> None:
    result = _run_request(
        path="/shadow-account/analyze",
        chunks=[b"1234", b"5678", b"must-not-be-read"],
        limit=6,
        headers=[(b"content-type", b"application/json")],
        receive_error_status=400,
    )

    assert result["status"] == 413
    assert result["response_start_count"] == 1
    assert result["receive_calls"] == 2
    assert len(result["remaining_chunks"]) == 1
    assert b"received_bytes=8" in result["response_body"]
    assert b"downstream parse error" not in result["response_body"]


def test_chunked_oversize_after_response_start_closes_connection() -> None:
    sent: list[dict[str, Any]] = []
    chunks = iter(
        [
            {"type": "http.request", "body": b"1234", "more_body": True},
            {"type": "http.request", "body": b"5678", "more_body": False},
        ]
    )

    async def receive() -> dict[str, Any]:
        return next(chunks)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    async def downstream(_scope, guarded_receive, guarded_send) -> None:
        await guarded_send({"type": "http.response.start", "status": 200, "headers": []})
        await guarded_receive()
        await guarded_receive()
        raise AssertionError("oversized receive must terminate the downstream app")

    middleware = UploadBodyLimitMiddleware(downstream, limit_resolver=lambda: 6)
    with pytest.raises(_RequestBodyTooLarge, match="request body exceeded 6 bytes"):
        asyncio.run(
            middleware(
                _scope(
                    path="/trade-journal/analyze",
                    headers=[(b"content-type", b"application/json")],
                ),
                receive,
                send,
            )
        )

    assert sent == [{"type": "http.response.start", "status": 200, "headers": []}]


def test_normal_boundary_body_reaches_downstream_unchanged() -> None:
    result = _run_request(
        path="/shadow-account/analyze",
        chunks=[b"123", b"456"],
        limit=6,
        headers=[
            (b"content-type", b"application/json"),
            (b"content-length", b"6"),
        ],
    )

    assert result["status"] == 200
    assert result["receive_calls"] == 2
    assert result["downstream_calls"] == 1
    assert result["downstream_body"] == b"123456"
    assert result["response_body"] == b"123456"


def test_large_request_to_other_route_is_not_limited() -> None:
    result = _run_request(
        path="/llm/chat",
        chunks=[b"large-other-body"],
        limit=1,
        headers=[
            (b"content-type", b"application/json"),
            (b"content-length", b"999999"),
        ],
    )

    assert result["status"] == 200
    assert result["receive_calls"] == 1
    assert result["downstream_body"] == b"large-other-body"


def test_shadow_multipart_remains_json_only_400_without_reading_body() -> None:
    result = _run_request(
        path="/shadow-account/analyze",
        chunks=[b"must-not-be-read"],
        limit=1,
        headers=[(b"content-type", b"multipart/form-data; boundary=test")],
    )

    assert result["status"] == 400
    assert result["receive_calls"] == 0
    assert result["downstream_calls"] == 0
    detail = json.loads(result["response_body"])["detail"]
    assert "application/json" in detail


def test_trade_journal_multipart_reaches_downstream_under_transport_limit() -> None:
    result = _run_request(
        path="/trade-journal/analyze",
        chunks=[b"multipart-body"],
        limit=32,
        headers=[(b"content-type", b"multipart/form-data; boundary=test")],
    )

    assert result["status"] == 200
    assert result["receive_calls"] == 1
    assert result["downstream_calls"] == 1
    assert result["downstream_body"] == b"multipart-body"


def test_trade_journal_multipart_content_length_oversize_is_early_413() -> None:
    result = _run_request(
        path="/trade-journal/analyze",
        chunks=[b"must-not-be-read"],
        limit=10,
        headers=[
            (b"content-type", b"multipart/form-data; boundary=test"),
            (b"content-length", b"11"),
        ],
    )

    assert result["status"] == 413
    assert result["receive_calls"] == 0
    assert result["downstream_calls"] == 0


def test_trade_journal_multipart_chunked_oversize_stops_on_exceeding_chunk() -> None:
    result = _run_request(
        path="/trade-journal/analyze",
        chunks=[b"1234", b"5678", b"must-not-be-read"],
        limit=6,
        headers=[(b"content-type", b"multipart/form-data; boundary=test")],
    )

    assert result["status"] == 413
    assert result["receive_calls"] == 2
    assert len(result["remaining_chunks"]) == 1


def test_transport_limit_derives_from_decoded_limit_and_rejects_21_mib_wire(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    decoded_limit = 20 * 1024 * 1024
    monkeypatch.setattr(
        "src.infrastructure.upload_body_limit.get_settings",
        lambda: SimpleNamespace(
            upload_max_bytes=decoded_limit,
            upload_transport_limit=None,
        ),
    )

    encoded_size = 4 * ((decoded_limit + 2) // 3)
    encoded_21_mib = 4 * (((21 * 1024 * 1024) + 2) // 3)
    assert upload_transport_max_bytes() == 28_027_563
    assert encoded_size < upload_transport_max_bytes()
    assert encoded_21_mib > upload_transport_max_bytes()

    rejected = _run_request(
        path="/shadow-account/analyze",
        chunks=[b"must-not-be-read-or-parsed"],
        limit=upload_transport_max_bytes(),
        headers=[
            (b"content-type", b"application/json"),
            (b"content-length", str(encoded_21_mib).encode("ascii")),
        ],
    )
    assert rejected["status"] == 413
    assert rejected["receive_calls"] == 0
    assert rejected["downstream_calls"] == 0


def test_transport_limit_explicit_override_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.infrastructure.upload_body_limit.get_settings",
        lambda: SimpleNamespace(
            upload_max_bytes=20 * 1024 * 1024,
            upload_transport_limit=12_345,
        ),
    )

    assert upload_transport_max_bytes() == 12_345


def test_main_registers_guard_immediately_before_route_parsing() -> None:
    from src.main import app

    assert app.user_middleware[-1].cls is UploadBodyLimitMiddleware
