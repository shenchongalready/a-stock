from __future__ import annotations

import asyncio
import gzip
import hashlib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import pytest
import httpx
from starlette.requests import ClientDisconnect

from src.api import system_routes
from src.infrastructure.http_client import HttpClient, HttpStreamResponse
from src.services.ops import backup_service
from src.services.providers import object_storage_service
from src.utils import bounded_io
from src.utils.bounded_io import (
    DEFAULT_DOWNLOAD_MAX_BYTES,
    DownloadTooLargeError,
    InvalidDownloadContentError,
    ObjectIntegrityError,
    STREAM_CHUNK_BYTES,
    copy_file_no_clobber,
    download_to_file,
    publish_bytes_no_clobber,
)


class _StreamResponse:
    def __init__(self, chunks: Iterator[bytes], *, content_length: int | None = None) -> None:
        self.headers = {} if content_length is None else {"Content-Length": str(content_length)}
        self._chunks = chunks
        self.body_requested = False

    def iter_bytes(self, chunk_size: int) -> Iterator[bytes]:
        assert chunk_size == STREAM_CHUNK_BYTES
        self.body_requested = True
        yield from self._chunks

    def iter_decoded_transport_bytes(self) -> Iterator[bytes]:
        self.body_requested = True
        yield from self._chunks


class _StreamClient:
    def __init__(self, response: _StreamResponse) -> None:
        self.response = response

    @contextmanager
    def stream(self, method: str, url: str, **kwargs: Any) -> Iterator[_StreamResponse]:
        assert method == "GET"
        yield self.response


@pytest.mark.parametrize(
    "content_length",
    [DEFAULT_DOWNLOAD_MAX_BYTES, None],
    ids=["content-length", "chunked"],
)
def test_bounded_download_accepts_exact_20_mib(
    tmp_path: Path,
    content_length: int | None,
) -> None:
    chunk = b"x" * STREAM_CHUNK_BYTES
    body = iter([b"%PDF", chunk[4:]] + [chunk] * 79)
    response = _StreamResponse(body, content_length=content_length)
    target = tmp_path / "exact.pdf"

    saved = download_to_file(
        _StreamClient(response),
        "https://example.test/exact.pdf",
        target,
        expected_magic=b"%PDF",
    )

    assert saved.byte_size == DEFAULT_DOWNLOAD_MAX_BYTES
    assert saved.content_hash == hashlib.sha256(target.read_bytes()).hexdigest()
    assert not list(tmp_path.glob("*.tmp"))


def test_content_length_rejects_before_reading_body(tmp_path: Path) -> None:
    response = _StreamResponse(iter([b"must-not-be-read"]), content_length=64 * 1024 * 1024)

    with pytest.raises(DownloadTooLargeError) as caught:
        download_to_file(_StreamClient(response), "https://example.test/large.pdf", tmp_path / "large.pdf")

    assert caught.value.actual_size == 64 * 1024 * 1024
    assert response.body_requested is False
    assert list(tmp_path.iterdir()) == []


def test_chunked_limit_plus_one_rejects_without_requesting_epilogue(tmp_path: Path) -> None:
    epilogue_requested = False

    def chunks() -> Iterator[bytes]:
        nonlocal epilogue_requested
        yield b"%PDF"
        yield b"x" * (DEFAULT_DOWNLOAD_MAX_BYTES - 4)
        yield b"!"
        epilogue_requested = True
        yield b"epilogue"

    response = HttpStreamResponse(
        status_code=200,
        headers={},
        _chunks=lambda _chunk_size: pytest.fail("fixed-size wrapper iterator must not be used"),
        _decoded_transport_chunks=chunks,
    )
    with pytest.raises(DownloadTooLargeError) as caught:
        download_to_file(
            _StreamClient(response),
            "https://example.test/chunked.pdf",
            tmp_path / "chunked.pdf",
            expected_magic=b"%PDF",
        )

    assert caught.value.actual_size == DEFAULT_DOWNLOAD_MAX_BYTES + 1
    assert epilogue_requested is False
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("transport_chunk_size", [1, 3, 97, STREAM_CHUNK_BYTES + 13])
def test_decoded_transport_chunks_are_counted_immediately_and_disk_writes_stay_bounded(
    tmp_path: Path,
    transport_chunk_size: int,
) -> None:
    body = b"%PDF" + b"x" * 1021

    class Response(_StreamResponse):
        def iter_decoded_transport_bytes(self) -> Iterator[bytes]:
            for offset in range(0, len(body), transport_chunk_size):
                yield body[offset : offset + transport_chunk_size]

        def iter_bytes(self, chunk_size: int) -> Iterator[bytes]:
            pytest.fail("the fixed-size response chunker must not delay logical byte accounting")

    saved = download_to_file(
        _StreamClient(Response(iter(()))),
        "https://example.test/arbitrary-chunks.pdf",
        tmp_path / "arbitrary.pdf",
        max_bytes=len(body),
        expected_magic=b"%PDF",
    )

    assert saved.byte_size == len(body)
    assert saved.path.read_bytes() == body

    class Output:
        def __init__(self) -> None:
            self.write_sizes: list[int] = []

        def write(self, chunk: Any) -> None:
            self.write_sizes.append(len(chunk))

    output = Output()
    bounded_io._write_bounded(output, b"x" * (STREAM_CHUNK_BYTES * 2 + 1))
    assert output.write_sizes == [STREAM_CHUNK_BYTES, STREAM_CHUNK_BYTES, 1]


def test_gzip_decoded_limit_plus_one_rejects_before_next_transport_chunk(tmp_path: Path) -> None:
    limit = 1024
    decoded = b"%PDF" + b"x" * (limit - 3)
    sentinel_requested = False

    class GzipStream(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            nonlocal sentinel_requested
            yield gzip.compress(decoded)
            sentinel_requested = True
            raise AssertionError("epilogue transport chunk must not be requested")

    transport = httpx.MockTransport(
        lambda _request: httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            stream=GzipStream(),
        )
    )
    client = HttpClient(transport=transport)
    try:
        with pytest.raises(DownloadTooLargeError) as caught:
            download_to_file(
                client,
                "https://example.test/gzip.pdf",
                tmp_path / "gzip.pdf",
                max_bytes=limit,
                expected_magic=b"%PDF",
            )
    finally:
        client.close()

    assert caught.value.actual_size == limit + 1
    assert sentinel_requested is False
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("error", [ConnectionError("disconnected"), KeyboardInterrupt()])
def test_http_stream_response_wrapper_error_and_cancel_clean_temp(
    tmp_path: Path,
    error: BaseException,
) -> None:
    def decoded_chunks() -> Iterator[bytes]:
        yield b"%PDFpartial"
        raise error

    response = HttpStreamResponse(
        status_code=200,
        headers={},
        _chunks=lambda _chunk_size: pytest.fail("fixed-size wrapper iterator must not be used"),
        _decoded_transport_chunks=decoded_chunks,
    )

    with pytest.raises(type(error)):
        download_to_file(
            _StreamClient(response),
            "https://example.test/interrupted.pdf",
            tmp_path / "interrupted.pdf",
            expected_magic=b"%PDF",
        )

    assert list(tmp_path.iterdir()) == []


def test_pdf_magic_mismatch_and_disconnect_leave_no_files(tmp_path: Path) -> None:
    tail_requested = False

    def non_pdf() -> Iterator[bytes]:
        nonlocal tail_requested
        yield b"<html>"
        tail_requested = True
        yield b"error page"

    with pytest.raises(InvalidDownloadContentError):
        download_to_file(
            _StreamClient(_StreamResponse(non_pdf())),
            "https://example.test/not-pdf",
            tmp_path / "bad.pdf",
            expected_magic=b"%PDF",
        )
    assert tail_requested is False

    with pytest.raises(InvalidDownloadContentError, match="truncated"):
        download_to_file(
            _StreamClient(_StreamResponse(iter([b"%PD"]))),
            "https://example.test/truncated-signature",
            tmp_path / "truncated.pdf",
            expected_magic=b"%PDF",
        )

    def disconnected() -> Iterator[bytes]:
        yield b"%PDFpartial"
        raise ConnectionError("disconnected")

    with pytest.raises(ConnectionError):
        download_to_file(
            _StreamClient(_StreamResponse(disconnected())),
            "https://example.test/disconnected",
            tmp_path / "partial.pdf",
            expected_magic=b"%PDF",
        )

    def cancelled() -> Iterator[bytes]:
        yield b"%PDFpartial"
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        download_to_file(
            _StreamClient(_StreamResponse(cancelled())),
            "https://example.test/cancelled",
            tmp_path / "cancelled.pdf",
            expected_magic=b"%PDF",
        )
    assert list(tmp_path.iterdir()) == []


def test_store_file_hashes_and_copies_without_read_bytes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"bounded object")
    object_root = tmp_path / "objects"
    monkeypatch.setattr(object_storage_service.settings, "object_storage_backend", "local")
    monkeypatch.setattr(object_storage_service.settings, "object_storage_local_root", object_root)
    monkeypatch.setattr(
        Path,
        "read_bytes",
        lambda _self: pytest.fail("store_file must not use Path.read_bytes"),
    )
    registered: dict[str, Any] = {}
    monkeypatch.setattr(
        object_storage_service,
        "register_object_asset",
        lambda **kwargs: registered.update(kwargs) or dict(kwargs),
    )

    result = object_storage_service.store_file(source, object_type="bounded_fixture")

    assert result["content_hash"] == hashlib.sha256(b"bounded object").hexdigest()
    assert result["byte_size"] == len(b"bounded object")
    stored = object_storage_service.resolve_project_path(result["object_path"])
    with stored.open("rb") as handle:
        assert handle.read() == b"bounded object"
    assert not list(object_root.rglob("*.tmp"))


def test_store_file_publishes_the_snapshot_it_hashed_when_source_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_bytes = b"stable source snapshot"
    source = tmp_path / "source.bin"
    source.write_bytes(original_bytes)
    object_root = tmp_path / "objects"
    monkeypatch.setattr(object_storage_service.settings, "object_storage_backend", "local")
    monkeypatch.setattr(object_storage_service.settings, "object_storage_local_root", object_root)
    registered: list[dict[str, Any]] = []
    monkeypatch.setattr(
        object_storage_service,
        "register_object_asset",
        lambda **kwargs: registered.append(dict(kwargs)) or dict(kwargs),
    )
    real_publish = object_storage_service._store_local_snapshot

    def mutate_source_after_snapshot(snapshot: Any, object_key: str) -> str:
        source.write_bytes(b"mutated after hash")
        return real_publish(snapshot, object_key)

    monkeypatch.setattr(object_storage_service, "_store_local_snapshot", mutate_source_after_snapshot)

    result = object_storage_service.store_file(source, object_type="bounded_fixture")

    stored = object_storage_service.resolve_project_path(result["object_path"])
    assert stored.read_bytes() == original_bytes
    assert result["content_hash"] == hashlib.sha256(original_bytes).hexdigest()
    assert result["byte_size"] == len(original_bytes)
    assert registered[0]["content_hash"] == hashlib.sha256(stored.read_bytes()).hexdigest()


@pytest.mark.parametrize("winner", [b"winner bytes", b"corrupt"], ids=["matching", "corrupt"])
def test_store_file_validates_a_file_exists_winner_before_registration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    winner: bytes,
) -> None:
    source_bytes = b"winner bytes"
    source = tmp_path / "source.bin"
    source.write_bytes(source_bytes)
    object_root = tmp_path / "objects"
    monkeypatch.setattr(object_storage_service.settings, "object_storage_backend", "local")
    monkeypatch.setattr(object_storage_service.settings, "object_storage_local_root", object_root)
    registrations: list[dict[str, Any]] = []
    monkeypatch.setattr(
        object_storage_service,
        "register_object_asset",
        lambda **kwargs: registrations.append(dict(kwargs)) or dict(kwargs),
    )

    def concurrent_link(_source: Any, target: Any) -> None:
        Path(target).write_bytes(winner)
        raise FileExistsError

    monkeypatch.setattr(bounded_io.os, "link", concurrent_link)

    if winner == source_bytes:
        result = object_storage_service.store_file(source, object_type="bounded_fixture")
        assert result["byte_size"] == len(source_bytes)
        assert len(registrations) == 1
    else:
        with pytest.raises(ObjectIntegrityError, match="integrity mismatch"):
            object_storage_service.store_file(source, object_type="bounded_fixture")
        assert registrations == []
    final_files = [path for path in object_root.rglob("*") if path.is_file() and not path.name.endswith(".tmp")]
    assert len(final_files) == 1
    assert final_files[0].read_bytes() == winner
    assert not list(object_root.rglob("*.tmp"))


def test_existing_truncated_objects_fail_loud_for_bytes_and_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = b"complete object"
    object_root = tmp_path / "objects"
    monkeypatch.setattr(object_storage_service.settings, "object_storage_backend", "local")
    monkeypatch.setattr(object_storage_service.settings, "object_storage_local_root", object_root)
    object_key = object_storage_service._object_key(
        object_type="bounded_fixture",
        content_hash=hashlib.sha256(data).hexdigest(),
        suffix=".bin",
    )
    target = object_root / object_key
    target.parent.mkdir(parents=True)
    target.write_bytes(data[:-1])
    monkeypatch.setattr(
        object_storage_service,
        "register_object_asset",
        lambda **_kwargs: pytest.fail("corrupt content must not be registered"),
    )

    with pytest.raises(ObjectIntegrityError):
        object_storage_service.store_bytes(data, object_type="bounded_fixture", filename="fixture.bin")
    source = tmp_path / "fixture.bin"
    source.write_bytes(data)
    with pytest.raises(ObjectIntegrityError):
        object_storage_service.store_file(source, object_type="bounded_fixture")

    assert target.read_bytes() == data[:-1]
    assert not list(object_root.rglob("*.tmp"))


def test_store_bytes_reuses_only_a_matching_existing_object(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = b"matching existing object"
    object_root = tmp_path / "objects"
    monkeypatch.setattr(object_storage_service.settings, "object_storage_backend", "local")
    monkeypatch.setattr(object_storage_service.settings, "object_storage_local_root", object_root)
    object_key = object_storage_service._object_key(
        object_type="bounded_fixture",
        content_hash=hashlib.sha256(data).hexdigest(),
        suffix=".bin",
    )
    target = object_root / object_key
    target.parent.mkdir(parents=True)
    target.write_bytes(data)
    registrations: list[dict[str, Any]] = []
    monkeypatch.setattr(
        object_storage_service,
        "register_object_asset",
        lambda **kwargs: registrations.append(dict(kwargs)) or dict(kwargs),
    )

    result = object_storage_service.store_bytes(data, object_type="bounded_fixture", filename="fixture.bin")

    assert result["content_hash"] == hashlib.sha256(data).hexdigest()
    assert registrations[0]["byte_size"] == len(data)
    assert target.read_bytes() == data
    assert not list(object_root.rglob("*.tmp"))


@pytest.mark.parametrize("publisher", ["bytes", "file"])
def test_no_clobber_publish_cleans_temporary_files_on_base_exception(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    publisher: str,
) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"fixture")
    target = tmp_path / "objects" / "target.bin"
    monkeypatch.setattr(bounded_io.os, "link", lambda *_args: (_ for _ in ()).throw(KeyboardInterrupt()))

    with pytest.raises(KeyboardInterrupt):
        if publisher == "bytes":
            publish_bytes_no_clobber(b"fixture", target)
        else:
            copy_file_no_clobber(source, target)

    assert target.exists() is False
    assert not list(tmp_path.rglob("*.tmp"))


def test_local_and_minio_reads_are_lazy_bounded_iterators(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    local_path = tmp_path / "object.bin"
    local_path.write_bytes(b"a" * (STREAM_CHUNK_BYTES + 7))
    base_asset = {
        "id": 7,
        "object_key": "public/object.bin",
        "object_type": "announcement_pdf",
        "status": "active",
        "byte_size": STREAM_CHUNK_BYTES + 7,
        "content_type": "application/pdf",
    }
    audits: list[str] = []
    monkeypatch.setattr(object_storage_service.settings, "object_storage_local_root", tmp_path)
    monkeypatch.setattr(object_storage_service, "_record_object_access_audit", lambda **kwargs: audits.append(kwargs["result"]))
    monkeypatch.setattr(
        object_storage_service,
        "get_object_asset",
        lambda _asset_id: {**base_asset, "storage_backend": "local", "object_path": str(local_path)},
    )
    local = object_storage_service.read_object_asset_content(7)
    assert audits == []
    assert [len(chunk) for chunk in local["data"]] == [STREAM_CHUNK_BYTES, 7]
    assert audits == ["OK"]

    class Body:
        def __init__(self) -> None:
            self.closed = False

        def read(self, *_args: Any, **_kwargs: Any) -> bytes:
            pytest.fail("MinIO StreamingBody.read must not be used")

        def iter_chunks(self, *, chunk_size: int) -> Iterator[bytes]:
            assert chunk_size == STREAM_CHUNK_BYTES
            yield b"minio"

        def close(self) -> None:
            self.closed = True

    body = Body()
    monkeypatch.setattr(
        object_storage_service,
        "get_object_asset",
        lambda _asset_id: {**base_asset, "storage_backend": "minio", "bucket": "fixture"},
    )
    monkeypatch.setattr(
        object_storage_service,
        "_s3_client",
        lambda **_kwargs: type("Client", (), {"get_object": lambda _self, **_kwargs: {"Body": body}})(),
    )
    remote = object_storage_service.read_object_asset_content(7)
    assert b"".join(remote["data"]) == b"minio"
    assert body.closed is True


def test_stream_audit_records_exactly_one_error_on_close_after_first_chunk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    local_path = tmp_path / "object.bin"
    local_path.write_bytes(b"a" * (STREAM_CHUNK_BYTES + 1))
    asset = {
        "id": 7,
        "object_key": "public/object.bin",
        "object_type": "announcement_pdf",
        "status": "active",
        "storage_backend": "local",
        "object_path": str(local_path),
        "byte_size": STREAM_CHUNK_BYTES + 1,
    }
    audits: list[dict[str, Any]] = []
    monkeypatch.setattr(object_storage_service.settings, "object_storage_local_root", tmp_path)
    monkeypatch.setattr(object_storage_service, "get_object_asset", lambda _asset_id: asset)
    monkeypatch.setattr(
        object_storage_service,
        "_record_object_access_audit",
        lambda **kwargs: audits.append(dict(kwargs)),
    )

    payload = object_storage_service.read_object_asset_content(7)
    stream = payload["data"]
    assert len(next(stream)) == STREAM_CHUNK_BYTES
    stream.close()
    stream.close()

    assert [row["result"] for row in audits] == ["ERROR"]
    assert audits[0]["error"] == object_storage_service.STREAM_INTERRUPTED_AUDIT_REASON


@pytest.mark.parametrize(
    ("state", "expected_result"),
    [
        ("not_started", "ERROR"),
        ("reading", "ERROR"),
        ("read_error", "ERROR"),
        ("complete", "OK"),
    ],
)
def test_managed_stream_finalize_is_explicit_idempotent_and_closes_source_once(
    state: str,
    expected_result: str,
) -> None:
    class Source:
        def __init__(self) -> None:
            self.index = 0
            self.close_count = 0

        def __iter__(self) -> Source:
            return self

        def __next__(self) -> bytes:
            if state == "read_error" and self.index == 0:
                raise ConnectionError("unsafe raw exception")
            if self.index >= 2:
                raise StopIteration
            self.index += 1
            return f"chunk-{self.index}".encode()

        def close(self) -> None:
            self.close_count += 1

    source = Source()
    audits: list[tuple[str, str | None]] = []
    stream = object_storage_service.ManagedObjectStream(
        source,
        on_finalize=lambda result, error: audits.append((result, error)),
    )

    if state == "reading":
        assert next(stream) == b"chunk-1"
    elif state == "read_error":
        with pytest.raises(ConnectionError):
            next(stream)
    elif state == "complete":
        assert list(stream) == [b"chunk-1", b"chunk-2"]
    stream.finalize()
    stream.close()
    stream.finalize(completed=True)

    assert source.close_count == 1
    assert [result for result, _error in audits] == [expected_result]
    assert audits[0][1] == (
        None if expected_result == "OK" else object_storage_service.STREAM_INTERRUPTED_AUDIT_REASON
    )


def test_minio_read_error_and_iterator_close_each_audit_once_and_close_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asset = {
        "id": 7,
        "object_key": "public/object.bin",
        "object_type": "announcement_pdf",
        "status": "active",
        "storage_backend": "minio",
        "bucket": "fixture",
        "byte_size": 7,
    }
    audits: list[dict[str, Any]] = []
    monkeypatch.setattr(object_storage_service, "get_object_asset", lambda _asset_id: asset)
    monkeypatch.setattr(
        object_storage_service,
        "_record_object_access_audit",
        lambda **kwargs: audits.append(dict(kwargs)),
    )

    class Body:
        def __init__(self, *, fail: bool) -> None:
            self.fail = fail
            self.close_count = 0

        def iter_chunks(self, *, chunk_size: int) -> Iterator[bytes]:
            assert chunk_size == STREAM_CHUNK_BYTES
            yield b"partial"
            if self.fail:
                raise ConnectionError("raw storage path /tmp/secret must stay internal")

        def close(self) -> None:
            self.close_count += 1

    bodies = [Body(fail=True), Body(fail=False)]

    class Client:
        def get_object(self, **_kwargs: Any) -> dict[str, Any]:
            body = bodies.pop(0)
            return {"Body": body, "ContentLength": 7}

    monkeypatch.setattr(object_storage_service, "_s3_client", lambda **_kwargs: Client())

    failed_body = bodies[0]
    with pytest.raises(ConnectionError):
        b"".join(object_storage_service.read_object_asset_content(7)["data"])
    assert failed_body.close_count == 1
    assert len(audits) == 1
    assert audits[0]["result"] == "ERROR"
    assert audits[0]["error"] == object_storage_service.STREAM_INTERRUPTED_AUDIT_REASON

    closed_body = bodies[0]
    stream = object_storage_service.read_object_asset_content(7)["data"]
    assert next(stream) == b"partial"
    stream.close()
    assert closed_body.close_count == 1
    assert [row["result"] for row in audits] == ["ERROR", "ERROR"]


@pytest.mark.parametrize(
    ("scenario", "expected_sent_chunks"),
    [
        ("disconnect_before_first_body", 0),
        ("disconnect_after_first_chunk", 1),
        ("cancel_before_first_body", 0),
        ("read_exception", 1),
        ("complete", 2),
    ],
)
def test_managed_streaming_response_finalizes_every_asgi_exit_path(
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    expected_sent_chunks: int,
) -> None:
    class Chunks:
        def __init__(self) -> None:
            self.index = 0
            self.close_count = 0

        def __iter__(self) -> Chunks:
            return self

        def __next__(self) -> bytes:
            if scenario == "read_exception" and self.index == 1:
                raise ConnectionError("s3://bucket/path?token=raw must stay internal")
            if self.index >= 2:
                raise StopIteration
            self.index += 1
            return (b"first", b"second")[self.index - 1]

        def close(self) -> None:
            self.close_count += 1

    class Body:
        def __init__(self) -> None:
            self.chunks = Chunks()
            self.close_count = 0

        def iter_chunks(self, *, chunk_size: int) -> Chunks:
            assert chunk_size == STREAM_CHUNK_BYTES
            return self.chunks

        def close(self) -> None:
            self.close_count += 1

    body = Body()
    asset = {
        "id": 7,
        "object_key": "public/object.bin",
        "object_type": "announcement_pdf",
        "status": "active",
        "storage_backend": "minio",
        "bucket": "fixture",
        "byte_size": len(b"firstsecond"),
        "content_type": "application/pdf",
    }
    audits: list[dict[str, Any]] = []
    monkeypatch.setattr(object_storage_service, "get_object_asset", lambda _asset_id: asset)
    monkeypatch.setattr(
        object_storage_service,
        "_s3_client",
        lambda **_kwargs: type(
            "Client",
            (),
            {"get_object": lambda _self, **_kwargs: {"Body": body, "ContentLength": len(b"firstsecond")}},
        )(),
    )
    monkeypatch.setattr(
        object_storage_service,
        "_record_object_access_audit",
        lambda **kwargs: audits.append(dict(kwargs)),
    )
    payload = object_storage_service.read_object_asset_content(7)
    response = system_routes._object_asset_content_response(payload, download=True)
    sent: list[dict[str, Any]] = []
    body_attempts = 0

    async def receive() -> dict[str, str]:
        return {"type": "http.request"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal body_attempts
        if message["type"] == "http.response.body" and message.get("body"):
            body_attempts += 1
            if scenario == "disconnect_before_first_body" and body_attempts == 1:
                raise OSError("client disconnected")
            if scenario == "disconnect_after_first_chunk" and body_attempts == 2:
                raise OSError("client disconnected")
            if scenario == "cancel_before_first_body" and body_attempts == 1:
                raise asyncio.CancelledError
        sent.append(message)

    async def run_response() -> None:
        await response(
            {"type": "http", "asgi": {"spec_version": "2.4"}},
            receive,
            send,
        )

    if scenario in {"disconnect_before_first_body", "disconnect_after_first_chunk", "read_exception"}:
        with pytest.raises(ClientDisconnect):
            asyncio.run(run_response())
    elif scenario == "cancel_before_first_body":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(run_response())
    else:
        asyncio.run(run_response())

    payload["data"].finalize()
    payload["data"].close()
    sent_chunks = [message for message in sent if message["type"] == "http.response.body" and message.get("body")]
    assert len(sent_chunks) == expected_sent_chunks
    assert sent[0]["type"] == "http.response.start"
    assert body.chunks.close_count == 1
    assert body.close_count == 1
    assert len(audits) == 1
    expected_result = "OK" if scenario == "complete" else "ERROR"
    assert audits[0]["result"] == expected_result
    assert audits[0]["error"] == (
        None if expected_result == "OK" else object_storage_service.STREAM_INTERRUPTED_AUDIT_REASON
    )


def test_asgi_receive_disconnect_before_stream_start_finalizes_unstarted_minio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Chunks:
        def __init__(self) -> None:
            self.next_count = 0
            self.close_count = 0

        def __iter__(self) -> Chunks:
            return self

        def __next__(self) -> bytes:
            self.next_count += 1
            return b"must-not-be-read"

        def close(self) -> None:
            self.close_count += 1

    class Body:
        def __init__(self) -> None:
            self.chunks = Chunks()
            self.close_count = 0

        def iter_chunks(self, *, chunk_size: int) -> Chunks:
            assert chunk_size == STREAM_CHUNK_BYTES
            return self.chunks

        def close(self) -> None:
            self.close_count += 1

    body = Body()
    asset = {
        "id": 7,
        "object_key": "public/object.bin",
        "object_type": "announcement_pdf",
        "status": "active",
        "storage_backend": "minio",
        "bucket": "fixture",
        "byte_size": 16,
        "content_type": "application/pdf",
    }
    audits: list[dict[str, Any]] = []
    monkeypatch.setattr(object_storage_service, "get_object_asset", lambda _asset_id: asset)
    monkeypatch.setattr(
        object_storage_service,
        "_s3_client",
        lambda **_kwargs: type(
            "Client",
            (),
            {"get_object": lambda _self, **_kwargs: {"Body": body, "ContentLength": 16}},
        )(),
    )
    monkeypatch.setattr(
        object_storage_service,
        "_record_object_access_audit",
        lambda **kwargs: audits.append(dict(kwargs)),
    )
    payload = object_storage_service.read_object_asset_content(7)
    response = system_routes._object_asset_content_response(payload, download=True)
    response_started = asyncio.Event()
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, str]:
        await response_started.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)
        if message["type"] == "http.response.start":
            response_started.set()
            await asyncio.sleep(0.01)

    asyncio.run(
        response(
            {"type": "http", "asgi": {"spec_version": "2.3"}},
            receive,
            send,
        )
    )

    payload["data"].finalize()
    assert [message["type"] for message in sent] == ["http.response.start"]
    assert body.chunks.next_count == 0
    assert body.chunks.close_count == 1
    assert body.close_count == 1
    assert len(audits) == 1
    assert audits[0]["result"] == "ERROR"
    assert audits[0]["error"] == object_storage_service.STREAM_INTERRUPTED_AUDIT_REASON


def test_content_length_comes_only_from_verified_object_length(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    local_path = tmp_path / "object.bin"
    local_path.write_bytes(b"actual")
    asset = {
        "id": 7,
        "object_key": "public/object.bin",
        "object_type": "announcement_pdf",
        "status": "active",
        "storage_backend": "local",
        "object_path": str(local_path),
        "byte_size": len(b"actual"),
    }
    monkeypatch.setattr(object_storage_service.settings, "object_storage_local_root", tmp_path)
    monkeypatch.setattr(object_storage_service, "get_object_asset", lambda _asset_id: asset)
    monkeypatch.setattr(object_storage_service, "_record_object_access_audit", lambda **_kwargs: None)

    payload = object_storage_service.read_object_asset_content(7)
    response = system_routes._object_asset_content_response(payload, download=True)
    assert payload["content_length"] == len(b"actual")
    assert response.headers["content-length"] == str(len(b"actual"))
    payload["data"].close()

    response_without_verified_length = system_routes._object_asset_content_response(
        {**payload, "content_length": None, "data": iter(())},
        download=True,
    )
    assert "content-length" not in response_without_verified_length.headers

    monkeypatch.setattr(object_storage_service, "get_object_asset", lambda _asset_id: {**asset, "byte_size": 99})
    with pytest.raises(ObjectIntegrityError):
        object_storage_service.read_object_asset_content(7)


def test_store_file_minio_uses_single_bounded_conditional_multipart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "large.bin"
    source.write_bytes(b"stream-to-minio")

    class Missing(RuntimeError):
        response = {
            "Error": {"Code": "NoSuchKey"},
            "ResponseMetadata": {"HTTPStatusCode": 404},
        }

    class Client:
        def __init__(self) -> None:
            self.parts: list[bytes] = []
            self.metadata: dict[str, str] = {}
            self.completed = 0

        def head_object(self, **_kwargs: Any) -> dict[str, Any]:
            if not self.completed:
                raise Missing
            return {
                "ContentLength": sum(len(part) for part in self.parts),
                "Metadata": self.metadata,
            }

        def create_multipart_upload(self, **kwargs: Any) -> dict[str, str]:
            self.metadata = dict(kwargs["Metadata"])
            assert kwargs["ContentType"] == "application/octet-stream"
            return {"UploadId": "upload-1"}

        def upload_part(self, **kwargs: Any) -> dict[str, str]:
            body = bytes(kwargs["Body"])
            assert len(body) <= object_storage_service.S3_MULTIPART_CHUNK_BYTES
            assert kwargs["ContentLength"] == len(body)
            self.parts.append(body)
            return {"ETag": f'"part-{len(self.parts)}"'}

        def complete_multipart_upload(self, **kwargs: Any) -> dict[str, str]:
            assert kwargs["IfNoneMatch"] == "*"
            self.completed += 1
            return {"ETag": '"winner"'}

        def abort_multipart_upload(self, **_kwargs: Any) -> None:
            pytest.fail("successful multipart must not be aborted")

    client = Client()

    monkeypatch.setattr(object_storage_service.settings, "object_storage_backend", "minio")
    monkeypatch.setattr(object_storage_service.settings, "object_storage_bucket", "fixture-bucket")
    monkeypatch.setattr(object_storage_service, "_s3_client", lambda **_kwargs: client)
    monkeypatch.setattr(object_storage_service, "register_object_asset", lambda **kwargs: dict(kwargs))

    with source.open("rb") as handle:
        bounded = object_storage_service._BoundedUploadReader(handle)
        assert bounded.read(object_storage_service.S3_MULTIPART_CHUNK_BYTES) == b"stream-to-minio"
        assert bounded.max_source_read <= STREAM_CHUNK_BYTES

    result = object_storage_service.store_file(source, object_type="bounded_fixture")

    assert b"".join(client.parts) == b"stream-to-minio"
    assert client.completed == 1
    assert client.metadata == {
        object_storage_service.S3_CONTENT_SHA256_METADATA_KEY: hashlib.sha256(b"stream-to-minio").hexdigest(),
        object_storage_service.S3_CONTENT_SIZE_METADATA_KEY: str(len(b"stream-to-minio")),
    }
    assert result["byte_size"] == len(b"stream-to-minio")


def test_csv_export_uses_stream_results_and_fetchmany(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Result:
        def __init__(self) -> None:
            self._batches = [[(1, "A"), (2, "B")], [(3, "C")], []]
            self.fetch_sizes: list[int] = []

        def keys(self) -> list[str]:
            return ["id", "value"]

        def fetchmany(self, size: int) -> list[tuple[int, str]]:
            self.fetch_sizes.append(size)
            return self._batches.pop(0)

        def fetchall(self) -> None:
            pytest.fail("CSV export must not call fetchall")

    result = Result()
    executed: list[Any] = []

    class Session:
        def execute(self, statement: Any) -> Result:
            executed.append(statement)
            return result

    @contextmanager
    def fake_scope() -> Iterator[Session]:
        yield Session()

    monkeypatch.setattr(backup_service, "BACKUP_ROOT", tmp_path)
    monkeypatch.setattr(backup_service, "session_scope", fake_scope)
    monkeypatch.setattr(backup_service, "_list_postgres_tables", lambda _session: ["fixture"])
    monkeypatch.setattr(backup_service, "_register_backup_object", lambda *_args, **_kwargs: {"id": 9})

    output = backup_service.export_table_csv("fixture")

    assert output["rows"] == 3
    assert output["columns"] == 2
    csv_path = backup_service.resolve_project_path(output["path"])
    assert csv_path.read_bytes() == b"id,value\r\n1,A\r\n2,B\r\n3,C\r\n"
    assert result.fetch_sizes == [backup_service.CSV_FETCH_BATCH_SIZE] * 3
    assert executed[0].get_execution_options()["stream_results"] is True
    assert not list(tmp_path.glob("*.tmp"))


def test_migration_112_is_concurrent_and_analyzes_object_assets() -> None:
    source = Path("alembic/versions/20260722_112_object_assets_updated_id_index.py").read_text(encoding="utf-8")

    assert 'revision: str = "20260722_112"' in source
    assert 'down_revision: str | None = "20260722_111"' in source
    assert "CREATE INDEX CONCURRENTLY IF NOT EXISTS" in source
    assert "ON object_assets (updated_at DESC, id DESC)" in source
    assert "ANALYZE object_assets" in source
    assert "DROP INDEX CONCURRENTLY IF EXISTS" in source
