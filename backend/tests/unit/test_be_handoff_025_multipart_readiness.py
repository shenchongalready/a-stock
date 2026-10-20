from __future__ import annotations

import asyncio
import copy
import hashlib
import io
import inspect
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile

from src.api import analytics_routes, trade_journal_routes
from src.api.auth_dependencies import current_user
from src.infrastructure import success_singleflight_cache as singleflight
from src.infrastructure.cache import CacheRead
from src.infrastructure.exceptions import register_exception_handlers
from src.infrastructure.task_errors import TaskConcurrencyConflict
from src.services.report import report_readiness_service as readiness
from src.utils import multipart_upload, upload_limits


pytestmark = pytest.mark.unit
_LIMIT = 20 * 1024 * 1024


class _RawMultipartRequest:
    def __init__(
        self,
        *,
        boundary: bytes,
        chunks: list[bytes],
        content_length: int | None = None,
        forbid_epilogue_read: bool = False,
    ) -> None:
        content_type = f"multipart/form-data; boundary={boundary.decode('ascii')}"
        self.headers = {"content-type": content_type}
        if content_length is not None:
            self.headers["content-length"] = str(content_length)
        self._chunks = chunks
        self._forbid_epilogue_read = forbid_epilogue_read
        self.epilogue_requested = False

    def stream(self):
        async def iterate():
            for chunk in self._chunks:
                yield chunk
            if self._forbid_epilogue_read:
                self.epilogue_requested = True
                raise AssertionError("multipart parser requested closing delimiter/epilogue")

        return iterate()


def _multipart_file_prefix(boundary: bytes) -> bytes:
    return (
        b"--"
        + boundary
        + b'\r\nContent-Disposition: form-data; name="file"; filename="journal.csv"'
        + b"\r\nContent-Type: text/csv\r\n\r\n"
    )


def _parse_multipart_file(request: _RawMultipartRequest, *, file_limit: int) -> bytes:
    async def run() -> bytes:
        parsed = await multipart_upload.parse_multipart_upload(request, file_limit=file_limit)
        try:
            upload = dict(parsed.items)["file"]
            assert isinstance(upload, UploadFile)
            return await upload.read()
        finally:
            await parsed.close()

    return asyncio.run(run())


@pytest.mark.parametrize("with_content_length", [True, False], ids=("content-length", "chunked"))
def test_multipart_limit_plus_one_rejects_before_requesting_closing_epilogue(
    with_content_length: bool,
) -> None:
    boundary = b"early-limit-boundary"
    prefix = _multipart_file_prefix(boundary)
    body = b"x" * (_LIMIT + 1)
    request = _RawMultipartRequest(
        boundary=boundary,
        chunks=[prefix, body],
        content_length=len(prefix) + len(body) if with_content_length else None,
        forbid_epilogue_read=True,
    )

    with pytest.raises(upload_limits.UploadTooLargeError) as captured:
        _parse_multipart_file(request, file_limit=_LIMIT)

    assert captured.value.actual_size == _LIMIT + 1
    assert request.epilogue_requested is False


def test_multipart_one_byte_chunks_exceed_small_limit_without_epilogue_read() -> None:
    boundary = b"small-limit-boundary"
    prefix = _multipart_file_prefix(boundary)
    request = _RawMultipartRequest(
        boundary=boundary,
        chunks=[prefix, *[b"x" for _ in range(9)]],
        forbid_epilogue_read=True,
    )

    with pytest.raises(upload_limits.UploadTooLargeError) as captured:
        _parse_multipart_file(request, file_limit=8)

    assert captured.value.actual_size == 9
    assert captured.value.limit == 8
    assert request.epilogue_requested is False


def test_multipart_false_marker_prefix_is_counted_when_next_byte_disproves_it() -> None:
    boundary = b"false-prefix-limit"
    delimiter = b"\r\n--" + boundary
    prefix = _multipart_file_prefix(boundary)
    request = _RawMultipartRequest(
        boundary=boundary,
        chunks=[prefix, *[b"x" for _ in range(8)], delimiter[:5], b"!"],
        forbid_epilogue_read=True,
    )

    with pytest.raises(upload_limits.UploadTooLargeError) as captured:
        _parse_multipart_file(request, file_limit=8)

    assert captured.value.actual_size == 9
    assert captured.value.limit == 8
    assert request.epilogue_requested is False


def test_multipart_mismatch_byte_after_fallback_to_zero_uses_logical_limit() -> None:
    boundary = b"fallback-zero-limit"
    prefix = _multipart_file_prefix(boundary)
    request = _RawMultipartRequest(
        boundary=boundary,
        chunks=[prefix, b"x", b"\r", b"!"],
        forbid_epilogue_read=True,
    )

    with pytest.raises(upload_limits.UploadTooLargeError) as captured:
        _parse_multipart_file(request, file_limit=2)

    assert captured.value.actual_size == 3
    assert captured.value.limit == 2
    assert request.epilogue_requested is False


def test_multipart_non_file_limit_keeps_value_error_semantics() -> None:
    async def stream():
        for _ in range(9):
            yield b"x"
        raise AssertionError("reader requested more data after form limit+1")

    async def run() -> None:
        reader = multipart_upload._MultipartReader(stream())
        with pytest.raises(ValueError) as captured:
            await reader.read_until(b"\r\n--form-boundary", limit=8)
        assert not isinstance(captured.value, upload_limits.UploadTooLargeError)

    asyncio.run(run())


def test_multipart_exact_limit_accepts_delimiter_split_at_every_position() -> None:
    boundary = b"all-split-positions"
    delimiter = b"\r\n--" + boundary
    body = b"v" * 257
    prefix = _multipart_file_prefix(boundary)

    for split in range(len(delimiter) + 1):
        request = _RawMultipartRequest(
            boundary=boundary,
            chunks=[prefix, body, delimiter[:split], delimiter[split:] + b"--\r\n"],
        )
        assert _parse_multipart_file(request, file_limit=len(body)) == body


def test_multipart_one_byte_chunks_preserve_exact_body_and_boundary() -> None:
    boundary = b"one-byte-boundary"
    body = b"one-byte-stream"
    raw = _multipart_file_prefix(boundary) + body + b"\r\n--" + boundary + b"--\r\n"
    request = _RawMultipartRequest(
        boundary=boundary,
        chunks=[raw[index : index + 1] for index in range(len(raw))],
    )

    assert _parse_multipart_file(request, file_limit=len(body)) == body


def test_multipart_randomized_delimiter_equivalence_5000_cases() -> None:
    async def run() -> None:
        rng = random.Random(20260721)
        alphabet = b"ab\r\n-xyz"
        for _case in range(5000):
            marker = bytes(rng.choice(alphabet) for _ in range(rng.randint(1, 12)))
            body = bytes(rng.choice(alphabet) for _ in range(rng.randint(0, 80)))
            raw = body + marker + b"--\r\n"
            cuts = sorted(
                set(
                    rng.randrange(len(raw) + 1)
                    for _ in range(rng.randint(0, 20))
                )
            )
            chunks: list[bytes] = []
            previous = 0
            for cut in cuts:
                chunks.append(raw[previous:cut])
                previous = cut
            chunks.append(raw[previous:])

            async def stream():
                for chunk in chunks:
                    yield chunk

            reader = multipart_upload._MultipartReader(stream())
            expected_at = raw.find(marker)
            assert await reader.read_until(marker) == raw[:expected_at]
            remainder = raw[expected_at + len(marker) :]
            assert await reader.read_exactly(len(remainder)) == remainder

    asyncio.run(run())


@pytest.mark.parametrize(
    "partial_tail",
    [
        b"\r",
        b"\r\n-",
        b"\r\n--partial-tail-boundar",
    ],
)
def test_multipart_false_delimiter_prefix_at_body_tail_is_counted_exactly(
    partial_tail: bytes,
) -> None:
    boundary = b"partial-tail-boundary"
    body = b"payload" + partial_tail
    delimiter = b"\r\n--" + boundary
    raw = _multipart_file_prefix(boundary) + body + delimiter + b"--\r\n"
    request = _RawMultipartRequest(
        boundary=boundary,
        chunks=[raw[index : index + 1] for index in range(len(raw))],
    )

    assert _parse_multipart_file(request, file_limit=len(body)) == body


def _task_result(*, dispatch: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "task": {
            "id": 91,
            "task_type": "trade_journal.analyze",
            "status": "queued" if dispatch else "running",
            "payload": {"file_path": "/private/journal.csv"},
        },
        "dispatch": dispatch,
    }


def _trade_client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    enqueue,
) -> tuple[TestClient, Path]:
    root = tmp_path / "trade-journal"
    monkeypatch.setattr(trade_journal_routes, "TRADE_JOURNAL_UPLOAD_ROOT", root)
    monkeypatch.setattr(trade_journal_routes, "upload_max_bytes", lambda: _LIMIT)
    monkeypatch.setattr(trade_journal_routes, "enqueue_trade_journal_analysis", enqueue)
    monkeypatch.setattr(trade_journal_routes, "_task_run_references_upload", lambda *_args, **_kwargs: False)
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(trade_journal_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    return TestClient(app, raise_server_exceptions=False), root / "7"


@pytest.mark.parametrize("size", [1, _LIMIT])
def test_multipart_streams_one_byte_and_twenty_mib_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    size: int,
) -> None:
    calls: list[dict[str, Any]] = []

    def enqueue(**kwargs):
        calls.append(kwargs)
        stored = Path(kwargs["payload"]["file_path"])
        assert stored.stat().st_size == size
        return _task_result(dispatch={"message_id": "message-1"})

    client, user_dir = _trade_client(monkeypatch, tmp_path, enqueue)
    content = b"x" * size

    response = client.post(
        "/trade-journal/analyze",
        files={"file": ("broker.csv", content, "text/csv")},
        data={"persist_reviews": "false", "dispatch": "true"},
    )

    assert response.status_code == 200
    assert len(calls) == 1
    assert response.json()["data"]["task"]["payload"] is None
    assert response.json()["data"]["dispatch"] == {"message_id": "message-1"}
    stored = list(user_dir.glob("*.csv"))
    assert len(stored) == 1
    assert stored[0].name == f"{hashlib.sha256(content).hexdigest()}.csv"
    assert not list(user_dir.glob("*.tmp"))


def test_multipart_twenty_mib_plus_one_is_413_and_cleans_temp(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    enqueue = Mock(side_effect=AssertionError("oversized files must not create a task"))
    client, user_dir = _trade_client(monkeypatch, tmp_path, enqueue)

    response = client.post(
        "/trade-journal/analyze",
        files={"file": ("broker.csv", b"x" * (_LIMIT + 1), "text/csv")},
        data={"persist_reviews": "false"},
    )

    assert response.status_code == 413
    assert "actual_size=" in response.json()["detail"]
    enqueue.assert_not_called()
    assert not list(user_dir.glob("*.tmp"))
    assert not list(user_dir.glob("*.csv"))


@pytest.mark.parametrize(
    ("files", "data"),
    [
        ([("persist_reviews", (None, "false"))], {}),
        ({"file": ("empty.csv", b"", "text/csv")}, {"persist_reviews": "false"}),
        ({"file": ("journal.txt", b"x", "text/plain")}, {"persist_reviews": "false"}),
        ({"file": ("journal.csv", b"x", "text/csv")}, {"persist_reviews": "not-bool"}),
        ({"file": ("journal.csv", b"x", "text/csv")}, {"unknown": "value", "persist_reviews": "false"}),
        ({"file": ("journal.csv", b"x", "text/csv")}, {"file_path": "/tmp/x.csv", "persist_reviews": "false"}),
        ({"file": ("journal.csv", b"x", "text/csv")}, {"file_content_base64": "eA==", "persist_reviews": "false"}),
    ],
)
def test_multipart_invalid_inputs_are_fixed_400_without_task(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    files,
    data,
) -> None:
    enqueue = Mock(side_effect=AssertionError("invalid multipart must not create a task"))
    client, user_dir = _trade_client(monkeypatch, tmp_path, enqueue)

    response = client.post("/trade-journal/analyze", files=files, data=data)

    assert response.status_code == 400
    assert response.json()["detail"] in {
        "交易日志请求参数无效。",
        "上传文件为空。",
        "仅支持 CSV 或 Excel 文件。",
        "请上传交易日志文件。",
    }
    enqueue.assert_not_called()
    assert not list(user_dir.glob("*.tmp"))


def test_multipart_duplicate_file_is_400(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    enqueue = Mock(side_effect=AssertionError("duplicate file must not create a task"))
    client, user_dir = _trade_client(monkeypatch, tmp_path, enqueue)

    response = client.post(
        "/trade-journal/analyze",
        files=[
            ("file", ("one.csv", b"one", "text/csv")),
            ("file", ("two.csv", b"two", "text/csv")),
        ],
        data={"persist_reviews": "false"},
    )

    assert response.status_code == 400
    enqueue.assert_not_called()
    assert not list(user_dir.glob("*.tmp"))
    assert not list(user_dir.glob("*.csv"))


def test_multipart_persist_reviews_missing_account_remains_422_before_file_save(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    enqueue = Mock(side_effect=AssertionError("422 must precede task creation"))
    client, user_dir = _trade_client(monkeypatch, tmp_path, enqueue)

    response = client.post(
        "/trade-journal/analyze",
        files={"file": ("journal.csv", b"one", "text/csv")},
        data={"persist_reviews": "true"},
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "account_id is required when persist_reviews is true"}
    enqueue.assert_not_called()
    assert not user_dir.exists()


def test_multipart_form_fields_are_typed_and_forwarded_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[dict[str, Any]] = []

    def enqueue(**kwargs):
        calls.append(kwargs)
        return _task_result(dispatch=None)

    client, _user_dir = _trade_client(monkeypatch, tmp_path, enqueue)
    response = client.post(
        "/trade-journal/analyze",
        files={"file": ("journal.xlsx", b"xlsx", "application/octet-stream")},
        data={
            "account_id": "23",
            "persist_reviews": "true",
            "source_type": "broker",
            "analysis_type": "profile",
            "filter_expr": "date >= 2026-01-01",
            "idempotency_key": "same-request",
            "dispatch": "false",
            "timeout_seconds": "600",
        },
    )

    assert response.status_code == 200
    assert len(calls) == 1
    call = calls[0]
    assert call["created_by_user_id"] == 7
    assert call["account_id"] == 23
    assert call["idempotency_key"] == "user:7:same-request"
    assert call["dispatch"] is False
    assert call["payload"] | {"file_path": None} == {
        "user_id": 7,
        "account_id": 23,
        "persist_reviews": True,
        "source_type": "broker",
        "analysis_type": "profile",
        "filter_expr": "date >= 2026-01-01",
        "idempotency_key": "same-request",
        "dispatch": False,
        "timeout_seconds": 600,
        "file_path": None,
    }


@pytest.mark.parametrize(
    ("referenced", "expected_status", "file_remains"),
    [(False, 400, False), (True, 503, True)],
)
def test_preownership_failure_cleans_only_new_file_but_task_reference_is_preserved(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    referenced: bool,
    expected_status: int,
    file_remains: bool,
) -> None:
    error: Exception = ValueError("unexpected input") if not referenced else RuntimeError("dispatch failed")
    client, user_dir = _trade_client(
        monkeypatch,
        tmp_path,
        lambda **_kwargs: (_ for _ in ()).throw(error),
    )
    monkeypatch.setattr(
        trade_journal_routes,
        "_task_run_references_upload",
        lambda *_args, **_kwargs: referenced,
    )

    response = client.post(
        "/trade-journal/analyze",
        files={"file": ("journal.csv", b"new-content", "text/csv")},
        data={"persist_reviews": "false"},
    )

    assert response.status_code == expected_status
    assert bool(list(user_dir.glob("*.csv"))) is file_remains
    assert not list(user_dir.glob("*.tmp"))


def test_concurrency_conflict_cleans_new_file_and_keeps_409(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    conflict = TaskConcurrencyConflict(task_type="trade_journal.analyze", existing_task_id=8)
    client, user_dir = _trade_client(
        monkeypatch,
        tmp_path,
        lambda **_kwargs: (_ for _ in ()).throw(conflict),
    )

    response = client.post(
        "/trade-journal/analyze",
        files={"file": ("journal.csv", b"conflict", "text/csv")},
        data={"persist_reviews": "false"},
    )

    assert response.status_code == 409
    assert response.json()["detail"].endswith("existing_task_id=8")
    assert not list(user_dir.glob("*.csv"))


class _ChunkUpload:
    def __init__(self, chunks: list[bytes | BaseException], *, filename: str = "journal.csv") -> None:
        self.filename = filename
        self._chunks = iter(chunks)
        self.read_sizes: list[int] = []

    async def read(self, size: int) -> bytes:
        self.read_sizes.append(size)
        value = next(self._chunks, b"")
        if isinstance(value, BaseException):
            raise value
        return value


@pytest.mark.parametrize("error", [ConnectionError("disconnect"), asyncio.CancelledError()])
def test_stream_disconnect_and_cancel_clean_exact_temp(tmp_path: Path, error: BaseException) -> None:
    upload = _ChunkUpload([b"partial", error])
    target = tmp_path / "uploads"

    with pytest.raises(type(error)):
        asyncio.run(
            upload_limits.save_upload_file_stream(
                upload,
                target_dir=target,
                limit=100,
                chunk_bytes=4,
            )
        )

    assert not list(target.glob("*.tmp"))
    assert not list(target.glob("*.csv"))
    assert upload.read_sizes and set(upload.read_sizes) == {4}


def test_existing_content_hash_is_reused_and_never_removed_or_replaced(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    content = b"same-content"
    target_dir = tmp_path / "uploads"
    target_dir.mkdir()
    target = target_dir / f"{hashlib.sha256(content).hexdigest()}.csv"
    target.write_bytes(content)
    monkeypatch.setattr(
        upload_limits.os,
        "replace",
        Mock(side_effect=AssertionError("existing hash must not be overwritten")),
    )

    artifact = asyncio.run(
        upload_limits.save_upload_file_stream(
            _ChunkUpload([content]),
            target_dir=target_dir,
            limit=100,
        )
    )
    trade_journal_routes._cleanup_unowned_upload(artifact, user_id=7)

    assert artifact.created is False
    assert target.read_bytes() == content
    assert not list(target_dir.glob("*.tmp"))


def test_cancel_after_atomic_publish_removes_unclaimed_final(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    published = threading.Event()
    finish_publish = threading.Event()
    original_publish = upload_limits._publish_no_clobber

    def delayed_publish(temp_path: Path, target: Path) -> bool:
        created = original_publish(temp_path, target)
        published.set()
        assert finish_publish.wait(timeout=2)
        return created

    monkeypatch.setattr(upload_limits, "_publish_no_clobber", delayed_publish)
    target_dir = tmp_path / "uploads"

    async def scenario() -> None:
        task = asyncio.create_task(
            upload_limits.save_upload_file_stream(
                _ChunkUpload([b"published-before-cancel"]),
                target_dir=target_dir,
                limit=100,
            )
        )
        assert await asyncio.to_thread(published.wait, 2)
        task.cancel()
        finish_publish.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    assert not list(target_dir.glob("*.csv"))
    assert not list(target_dir.glob("*.tmp"))


def test_cancel_during_parsed_close_removes_published_unclaimed_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    close_started = threading.Event()
    finish_close = threading.Event()
    upload = UploadFile(filename="journal.csv", file=io.BytesIO(b"close-cancel"))

    class Parsed:
        items = [("file", upload), ("persist_reviews", "false")]

        async def close(self) -> None:
            close_started.set()
            await asyncio.to_thread(finish_close.wait)
            await upload.close()

    async def parse(*_args, **_kwargs):
        return Parsed()

    target_dir = tmp_path / "trade-journal"
    monkeypatch.setattr(trade_journal_routes, "TRADE_JOURNAL_UPLOAD_ROOT", target_dir)
    monkeypatch.setattr(trade_journal_routes, "upload_max_bytes", lambda: 100)
    monkeypatch.setattr(trade_journal_routes, "parse_multipart_upload", parse)
    monkeypatch.setattr(
        trade_journal_routes,
        "_task_run_references_upload",
        lambda *_args, **_kwargs: False,
    )

    async def scenario() -> None:
        task = asyncio.create_task(
            trade_journal_routes._multipart_request_payload(
                SimpleNamespace(),
                SimpleNamespace(id=7),
            )
        )
        assert await asyncio.to_thread(close_started.wait, 2)
        task.cancel()
        finish_close.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    user_dir = target_dir / "7"
    assert not list(user_dir.glob("*.csv"))
    assert not list(user_dir.glob("*.tmp"))


@pytest.mark.parametrize(
    ("outcomes", "file_expected"),
    [
        ((True, False), True),
        ((False, False), False),
        ((True, True), True),
    ],
    ids=("one-success-one-failure", "both-fail", "both-succeed"),
)
def test_same_hash_concurrent_claim_lifecycle_is_atomic(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    outcomes: tuple[bool, bool],
    file_expected: bool,
) -> None:
    monkeypatch.setattr(
        trade_journal_routes,
        "_task_run_references_upload",
        lambda *_args, **_kwargs: False,
    )
    content = b"concurrent-same-hash"
    target_dir = tmp_path / "uploads"
    start = threading.Barrier(2)

    def request(succeeds: bool) -> bool:
        start.wait(timeout=2)
        artifact = asyncio.run(
            upload_limits.save_upload_file_stream(
                _ChunkUpload([content]),
                target_dir=target_dir,
                limit=100,
            )
        )
        trade_journal_routes._finalize_upload_claim(
            artifact,
            user_id=7,
            ownership_transferred=succeeds,
        )
        return artifact.created

    with ThreadPoolExecutor(max_workers=2) as pool:
        created = list(pool.map(request, outcomes))

    final_files = list(target_dir.glob("*.csv"))
    assert len(final_files) == int(file_expected)
    if final_files:
        assert final_files[0].read_bytes() == content
        assert hashlib.sha256(final_files[0].read_bytes()).hexdigest() == final_files[0].stem
    else:
        assert not [path for path in target_dir.iterdir() if path.is_file()]
    assert not list(target_dir.glob("*.tmp"))
    if outcomes == (False, False):
        assert sum(created) == 2
    elif outcomes == (True, True):
        assert sum(created) == 1
    else:
        assert sum(created) in {1, 2}


def test_existing_hash_survives_request_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    content = b"same-request-content"
    client, user_dir = _trade_client(
        monkeypatch,
        tmp_path,
        lambda **_kwargs: (_ for _ in ()).throw(ValueError("invalid request")),
    )
    user_dir.mkdir(parents=True)
    target = user_dir / f"{hashlib.sha256(content).hexdigest()}.csv"
    target.write_bytes(content)

    response = client.post(
        "/trade-journal/analyze",
        files={"file": ("journal.csv", content, "text/csv")},
        data={"persist_reviews": "false"},
    )

    assert response.status_code == 400
    assert target.read_bytes() == content
    assert not list(user_dir.glob("*.tmp"))


def test_legacy_json_success_response_bytes_are_unchanged(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    client, _user_dir = _trade_client(
        monkeypatch,
        tmp_path,
        lambda **_kwargs: _task_result(dispatch={"message_id": "message-1"}),
    )

    response = client.post(
        "/trade-journal/analyze",
        json={"file_path": "sandboxed.csv", "persist_reviews": False},
    )

    assert response.status_code == 200
    assert response.content == (
        b'{"success":true,"message":"trade journal analysis queued","data":'
        b'{"task":{"id":91,"task_type":"trade_journal.analyze","status":"queued",'
        b'"payload":null},"dispatch":{"message_id":"message-1"}}}'
    )


@dataclass
class _FakeLock:
    backend: "_CacheBackend"
    key: str
    owner: str
    acquired: bool
    ttl_seconds: int
    degraded: bool = False

    def release(self) -> bool:
        with self.backend.mutex:
            if self.backend._lock_owner(self.key) != self.owner:
                return False
            self.backend.locks.pop(self.key, None)
            self.backend.releases += 1
            return True


class _CacheBackend:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.ttls: dict[str, int] = {}
        self.locks: dict[str, tuple[str, float]] = {}
        self.sequence = 0
        self.renewals = 0
        self.releases = 0
        self.mutex = threading.RLock()

    def get_json(self, key: str) -> CacheRead:
        with self.mutex:
            if key not in self.values:
                return CacheRead(hit=False)
            return CacheRead(hit=True, value=copy.deepcopy(self.values[key]))

    def acquire(self, _provider: str, scope: str, *, ttl_seconds: int) -> _FakeLock:
        key = f"lock:{scope}"
        with self.mutex:
            self.sequence += 1
            owner = f"owner-{self.sequence}"
            if self._lock_owner(key) is not None:
                return _FakeLock(self, key, owner, acquired=False, ttl_seconds=ttl_seconds)
            self.locks[key] = (owner, time.monotonic() + ttl_seconds)
            return _FakeLock(self, key, owner, acquired=True, ttl_seconds=ttl_seconds)

    def get(self, key: str) -> str | None:
        with self.mutex:
            return self._lock_owner(key)

    def eval(self, _script: str, key_count: int, *args) -> int:
        with self.mutex:
            if key_count == 1:
                lock_key, owner, ttl_seconds = args
                if self._lock_owner(lock_key) != owner:
                    return 0
                self.locks[lock_key] = (owner, time.monotonic() + int(ttl_seconds))
                self.renewals += 1
                return 1
            if key_count == 2:
                lock_key, cache_key, owner, ttl_seconds, payload = args
                if self._lock_owner(lock_key) != owner:
                    return 0
                self.values[cache_key] = json.loads(payload)
                self.ttls[cache_key] = int(ttl_seconds)
                return 1
            raise AssertionError(f"unexpected eval key_count={key_count}")

    def _lock_owner(self, key: str) -> str | None:
        entry = self.locks.get(key)
        if entry is None:
            return None
        owner, expires_at = entry
        if time.monotonic() >= expires_at:
            self.locks.pop(key, None)
            return None
        return owner

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(singleflight, "cache_get_json", self.get_json)
        monkeypatch.setattr(singleflight, "acquire_provider_lock", self.acquire)
        monkeypatch.setattr(singleflight, "_redis_client", lambda: self)


@pytest.fixture
def cache_backend(monkeypatch: pytest.MonkeyPatch) -> _CacheBackend:
    backend = _CacheBackend()
    backend.install(monkeypatch)
    return backend


def test_readiness_miss_hit_ttl_and_public_bytes_are_identical(
    monkeypatch: pytest.MonkeyPatch,
    cache_backend: _CacheBackend,
) -> None:
    calls = 0

    def scan(**kwargs):
        nonlocal calls
        calls += 1
        assert kwargs["repair"] is False
        return {
            "target_count": 1,
            "targets": ["000001.SZ"],
            "generated": datetime(2026, 7, 21, tzinfo=timezone.utc),
            "score": Decimal("1.25"),
        }

    monkeypatch.setattr(readiness, "scan_report_readiness_targets", scan)
    first = readiness.cached_report_readiness_scan(
        user_id=7,
        account_id=3,
        ts_codes=[" 000001.sz ", "000001.SZ"],
        limit=30,
    )
    second = readiness.cached_report_readiness_scan(
        user_id=7,
        account_id=3,
        ts_codes=["000001.SZ"],
        limit=30,
    )

    assert calls == 1
    assert first == second
    assert json.dumps(first, ensure_ascii=False, separators=(",", ":")) == json.dumps(
        second,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    assert first["generated"] == "2026-07-21T00:00:00+00:00"
    assert first["score"] == 1.25
    assert set(cache_backend.ttls.values()) == {30}


def test_readiness_ten_same_key_concurrent_calls_scan_once(
    monkeypatch: pytest.MonkeyPatch,
    cache_backend: _CacheBackend,
) -> None:
    del cache_backend
    calls = 0
    lock = threading.Lock()

    def scan(**_kwargs):
        nonlocal calls
        with lock:
            calls += 1
        time.sleep(0.06)
        return {"target_count": 1, "targets": ["000001.SZ"]}

    monkeypatch.setattr(readiness, "scan_report_readiness_targets", scan)

    def run():
        return readiness.cached_report_readiness_scan(
            user_id=7,
            account_id=3,
            ts_codes=["000001.SZ"],
            limit=30,
        )

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = [future.result() for future in [pool.submit(run) for _ in range(10)]]

    assert calls == 1
    assert all(result == results[0] for result in results)


def test_readiness_slow_producer_renews_short_lease_and_ten_contenders_scan_once(
    cache_backend: _CacheBackend,
) -> None:
    calls = 0
    calls_lock = threading.Lock()

    def producer():
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(1.25)
        return {"complete": True}

    def run():
        return singleflight.load_success_singleflight(
            "readiness:slow",
            producer,
            ttl_seconds=30,
            lock_ttl_seconds=1,
        )

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = [future.result() for future in [pool.submit(run) for _ in range(10)]]

    assert calls == 1
    assert all(result == {"complete": True} for result in results)
    assert cache_backend.renewals >= 2
    assert cache_backend.releases == 1
    assert cache_backend.locks == {}


def test_readiness_stale_owner_cannot_publish_or_release_new_owner_lease(
    cache_backend: _CacheBackend,
) -> None:
    produced = 0
    intruder = "new-owner-token"
    cache_key = "readiness:lease-lost"
    new_owner_value = {"owner": "new"}

    def stale_producer():
        nonlocal produced
        produced += 1
        with cache_backend.mutex:
            lock_key = next(iter(cache_backend.locks))
            cache_backend.locks[lock_key] = (intruder, time.monotonic() + 60)
            cache_backend.values[cache_key] = copy.deepcopy(new_owner_value)
        return {"owner": "stale"}

    stale = singleflight.load_success_singleflight(
        cache_key,
        stale_producer,
        ttl_seconds=30,
    )

    assert stale == {"owner": "stale"}
    assert cache_backend.values == {cache_key: new_owner_value}
    assert cache_backend.releases == 0
    assert {owner for owner, _expires in cache_backend.locks.values()} == {intruder}

    fresh = singleflight.load_success_singleflight(
        cache_key,
        lambda: (_ for _ in ()).throw(AssertionError("new owner cache must win")),
        ttl_seconds=30,
    )
    assert fresh == new_owner_value
    assert produced == 1


def test_readiness_renewal_and_release_are_owner_token_fenced(
    cache_backend: _CacheBackend,
) -> None:
    lock = cache_backend.acquire("singleflight", "token-fence", ttl_seconds=5)
    assert lock.acquired is True
    with cache_backend.mutex:
        cache_backend.locks[lock.key] = ("replacement-owner", time.monotonic() + 5)

    assert singleflight._renew_if_owner(cache_backend, lock) is False
    assert lock.release() is False
    assert cache_backend.get(lock.key) == "replacement-owner"


def test_readiness_different_keys_run_in_parallel(
    monkeypatch: pytest.MonkeyPatch,
    cache_backend: _CacheBackend,
) -> None:
    del cache_backend
    barrier = threading.Barrier(2)
    calls: list[int] = []

    def scan(**kwargs):
        calls.append(kwargs["user_id"])
        barrier.wait(timeout=1)
        return {"user_id": kwargs["user_id"]}

    monkeypatch.setattr(readiness, "scan_report_readiness_targets", scan)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(
                readiness.cached_report_readiness_scan,
                user_id=user_id,
                account_id=3,
                ts_codes=["000001.SZ"],
                limit=30,
            )
            for user_id in (7, 8)
        ]
        results = [future.result() for future in futures]

    assert sorted(calls) == [7, 8]
    assert sorted(result["user_id"] for result in results) == [7, 8]


def test_readiness_key_isolated_by_user_account_codes_and_limit(
    monkeypatch: pytest.MonkeyPatch,
    cache_backend: _CacheBackend,
) -> None:
    del cache_backend
    calls = 0

    def scan(**kwargs):
        nonlocal calls
        calls += 1
        return {"call": calls, "args": kwargs}

    monkeypatch.setattr(readiness, "scan_report_readiness_targets", scan)
    variants = [
        (7, 3, ["000001.SZ"], 30),
        (8, 3, ["000001.SZ"], 30),
        (7, 4, ["000001.SZ"], 30),
        (7, 3, ["600000.SH"], 30),
        (7, 3, ["000001.SZ"], 31),
    ]
    for user_id, account_id, codes, limit in variants:
        readiness.cached_report_readiness_scan(
            user_id=user_id,
            account_id=account_id,
            ts_codes=codes,
            limit=limit,
        )

    assert calls == len(variants)


def test_readiness_exception_not_cached_and_redis_unavailable_fails_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(singleflight, "cache_get_json", lambda _key: CacheRead(hit=False))
    monkeypatch.setattr(singleflight, "_redis_client", lambda: None)
    calls = 0

    def producer():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("scan failed")
        return {"ok": True}

    with pytest.raises(RuntimeError, match="scan failed"):
        singleflight.load_success_singleflight("readiness:test", producer, ttl_seconds=30)
    assert singleflight.load_success_singleflight("readiness:test", producer, ttl_seconds=30) == {
        "ok": True
    }
    assert calls == 2


def test_readiness_http_hit_and_miss_bytes_match_and_repair_is_not_cached(
    monkeypatch: pytest.MonkeyPatch,
    cache_backend: _CacheBackend,
) -> None:
    del cache_backend
    scans = 0
    repairs = 0

    def scan(**kwargs):
        nonlocal scans
        scans += 1
        return {"target_count": 0, "targets": [], "repair": kwargs["repair"], "items": []}

    def repair_scan(**kwargs):
        nonlocal repairs
        repairs += 1
        return {"target_count": 0, "targets": [], "repair": kwargs["repair"], "items": []}

    monkeypatch.setattr(readiness, "scan_report_readiness_targets", scan)
    monkeypatch.setattr(analytics_routes, "scan_report_readiness_targets", repair_scan)
    app = FastAPI()
    app.include_router(analytics_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    client = TestClient(app)

    first = client.get("/analytics/report-readiness/scan", params={"ts_codes": "000001.sz"})
    second = client.get("/analytics/report-readiness/scan", params={"ts_codes": "000001.SZ"})
    repair_one = client.post("/analytics/report-readiness/repair", params={"ts_codes": "000001.SZ"})
    repair_two = client.post("/analytics/report-readiness/repair", params={"ts_codes": "000001.SZ"})

    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert scans == 1
    assert repair_one.status_code == repair_two.status_code == 200
    assert repairs == 2


def test_source_guards_multipart_never_uses_body_or_unbounded_read() -> None:
    multipart_source = inspect.getsource(trade_journal_routes._multipart_request_payload)
    reader_source = inspect.getsource(multipart_upload._MultipartReader.write_until)
    stream_source = inspect.getsource(upload_limits.save_upload_file_stream)

    assert "request.body" not in multipart_source
    assert ".read()" not in multipart_source
    assert ".read()" not in stream_source
    assert "upload_file.read(resolved_chunk)" in stream_source
    assert "flush" in stream_source and "fsync" in stream_source
    assert "target.exists" not in stream_source and "os.replace" not in stream_source
    assert "_publish_no_clobber" in stream_source
    assert "len(marker) - 1" not in reader_source
    assert "_marker_failure_table" in reader_source
    assert "confirmed.append" not in reader_source
    assert reader_source.count("confirmed.extend(") == 1
    assert reader_source.count("_checked_logical_size(") == 1
    assert reader_source.count("writer(") == 2
