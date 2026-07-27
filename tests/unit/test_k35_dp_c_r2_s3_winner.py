from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from src.services.providers import object_storage_service as objects
from src.utils.bounded_io import ObjectIntegrityError, STREAM_CHUNK_BYTES


class _S3Error(RuntimeError):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.response = {
            "Error": {"Code": code},
            "ResponseMetadata": {"HTTPStatusCode": status},
        }


class _Body:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.close_count = 0
        self.max_chunk_size = 0

    def read(self, *_args: Any, **_kwargs: Any) -> bytes:
        pytest.fail("winner validation must not call Body.read")

    def iter_chunks(self, *, chunk_size: int):  # noqa: ANN201
        assert chunk_size == STREAM_CHUNK_BYTES
        for offset in range(0, len(self.data), chunk_size):
            chunk = self.data[offset : offset + chunk_size]
            self.max_chunk_size = max(self.max_chunk_size, len(chunk))
            yield chunk

    def close(self) -> None:
        self.close_count += 1


@dataclass
class _Stored:
    body: bytes
    metadata: dict[str, str]
    etag: str
    last_modified: int


class _Backend:
    def __init__(self, *, initial_head_parties: int = 0) -> None:
        self.lock = threading.Lock()
        self.objects: dict[tuple[str, str], _Stored] = {}
        self.uploads: dict[str, dict[str, Any]] = {}
        self.bodies: list[_Body] = []
        self.create_count = 0
        self.upload_part_count = 0
        self.complete_count = 0
        self.publish_count = 0
        self.abort_count = 0
        self.get_count = 0
        self.clock = 100
        self.upload_error: BaseException | None = None
        self._initial_head_snapshot_count = 0
        self._initial_head_barrier = (
            threading.Barrier(initial_head_parties) if initial_head_parties > 0 else None
        )

    def preseed(
        self,
        *,
        bucket: str,
        key: str,
        body: bytes,
        metadata: dict[str, str] | None = None,
    ) -> _Stored:
        stored = _Stored(
            body=body,
            metadata=dict(metadata or {}),
            etag=f'"seed-{hashlib.sha256(body).hexdigest()}"',
            last_modified=self.clock,
        )
        self.objects[(bucket, key)] = stored
        return stored

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        snapshot_missing = False
        barrier = self._initial_head_barrier
        with self.lock:
            if barrier is not None and self._initial_head_snapshot_count < barrier.parties:
                self._initial_head_snapshot_count += 1
                snapshot_missing = (Bucket, Key) not in self.objects
            else:
                stored = self.objects.get((Bucket, Key))
                if stored is None:
                    raise _S3Error("NoSuchKey", 404)
                return {
                    "ContentLength": len(stored.body),
                    "Metadata": dict(stored.metadata),
                    "ETag": stored.etag,
                    "LastModified": stored.last_modified,
                }
        assert barrier is not None
        barrier.wait(timeout=5)
        if snapshot_missing:
            raise _S3Error("NoSuchKey", 404)
        return self.head_object(Bucket=Bucket, Key=Key)

    def create_multipart_upload(self, **kwargs: Any) -> dict[str, str]:
        with self.lock:
            self.create_count += 1
            upload_id = f"upload-{self.create_count}"
            self.uploads[upload_id] = {
                "bucket": kwargs["Bucket"],
                "key": kwargs["Key"],
                "metadata": dict(kwargs["Metadata"]),
                "parts": {},
            }
        return {"UploadId": upload_id}

    def upload_part(self, **kwargs: Any) -> dict[str, str]:
        if self.upload_error is not None:
            raise self.upload_error
        body = bytes(kwargs["Body"])
        assert kwargs["ContentLength"] == len(body)
        assert len(body) <= objects.S3_MULTIPART_CHUNK_BYTES
        with self.lock:
            self.upload_part_count += 1
            self.uploads[kwargs["UploadId"]]["parts"][int(kwargs["PartNumber"])] = body
        return {"ETag": f'"part-{kwargs["PartNumber"]}"'}

    def complete_multipart_upload(self, **kwargs: Any) -> dict[str, str]:
        assert kwargs["IfNoneMatch"] == "*"
        with self.lock:
            self.complete_count += 1
            upload = self.uploads[kwargs["UploadId"]]
            object_identity = (upload["bucket"], upload["key"])
            if object_identity in self.objects:
                raise _S3Error("PreconditionFailed", 412)
            body = b"".join(upload["parts"][number] for number in sorted(upload["parts"]))
            self.clock += 1
            stored = _Stored(
                body=body,
                metadata=dict(upload["metadata"]),
                etag=f'"winner-{self.clock}"',
                last_modified=self.clock,
            )
            self.objects[object_identity] = stored
            self.uploads.pop(kwargs["UploadId"])
            self.publish_count += 1
            return {"ETag": stored.etag}

    def abort_multipart_upload(self, **kwargs: Any) -> None:
        with self.lock:
            self.abort_count += 1
            self.uploads.pop(kwargs["UploadId"], None)

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        with self.lock:
            stored = self.objects[(Bucket, Key)]
            self.get_count += 1
        body = _Body(stored.body)
        self.bodies.append(body)
        return {"Body": body, "ContentLength": len(stored.body)}


class _Client:
    def __init__(self, backend: _Backend) -> None:
        self.backend = backend

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        return self.backend.head_object(**kwargs)

    def create_multipart_upload(self, **kwargs: Any) -> dict[str, str]:
        return self.backend.create_multipart_upload(**kwargs)

    def upload_part(self, **kwargs: Any) -> dict[str, str]:
        return self.backend.upload_part(**kwargs)

    def complete_multipart_upload(self, **kwargs: Any) -> dict[str, str]:
        return self.backend.complete_multipart_upload(**kwargs)

    def abort_multipart_upload(self, **kwargs: Any) -> None:
        self.backend.abort_multipart_upload(**kwargs)

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        return self.backend.get_object(**kwargs)


def _configure(
    monkeypatch: pytest.MonkeyPatch,
    backend: _Backend,
    registrations: list[dict[str, Any]],
) -> None:
    monkeypatch.setattr(objects.settings, "object_storage_backend", "minio")
    monkeypatch.setattr(objects.settings, "object_storage_bucket", "fixture")
    monkeypatch.setattr(objects, "_s3_client", lambda **_kwargs: _Client(backend))

    def register(**kwargs: Any) -> dict[str, Any]:
        registrations.append(dict(kwargs))
        return {"id": 1, **kwargs}

    monkeypatch.setattr(objects, "register_object_asset", register)


def _object_key(data: bytes, *, suffix: str = ".bin") -> str:
    return objects._object_key(
        object_type="winner_fixture",
        content_hash=hashlib.sha256(data).hexdigest(),
        suffix=suffix,
    )


def test_sequential_retry_reuses_new_metadata_winner_without_touching_identity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = b"stable winner"
    source = tmp_path / "source.bin"
    source.write_bytes(data)
    backend = _Backend()
    registrations: list[dict[str, Any]] = []
    _configure(monkeypatch, backend, registrations)

    first = objects.store_file(source, object_type="winner_fixture")
    stored = backend.objects[("fixture", first["object_key"])]
    identity = (stored.etag, stored.last_modified)
    counters = (backend.create_count, backend.upload_part_count, backend.complete_count)
    second = objects.store_file(source, object_type="winner_fixture")

    assert first["content_hash"] == second["content_hash"]
    assert (stored.etag, stored.last_modified) == identity
    assert (backend.create_count, backend.upload_part_count, backend.complete_count) == counters
    assert stored.metadata == {
        objects.S3_CONTENT_SHA256_METADATA_KEY: hashlib.sha256(data).hexdigest(),
        objects.S3_CONTENT_SIZE_METADATA_KEY: str(len(data)),
    }
    assert backend.get_count == 0
    assert len(registrations) == 2


def test_historical_winner_without_metadata_is_stream_verified_and_reused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = b"legacy winner" * (STREAM_CHUNK_BYTES // len(b"legacy winner") + 2)
    source = tmp_path / "legacy.bin"
    source.write_bytes(data)
    backend = _Backend()
    key = _object_key(data)
    stored = backend.preseed(bucket="fixture", key=key, body=data)
    identity = (stored.etag, stored.last_modified)
    registrations: list[dict[str, Any]] = []
    _configure(monkeypatch, backend, registrations)

    result = objects.store_file(source, object_type="winner_fixture")

    assert result["object_key"] == key
    assert backend.create_count == backend.upload_part_count == backend.complete_count == 0
    assert backend.get_count == 1
    assert backend.bodies[0].close_count == 1
    assert backend.bodies[0].max_chunk_size <= STREAM_CHUNK_BYTES
    assert (stored.etag, stored.last_modified) == identity
    assert len(registrations) == 1


@pytest.mark.parametrize("wrong_kind", ["wrong-size", "same-size-wrong-hash"])
def test_existing_corrupt_winner_fails_loud_without_overwrite_or_registration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    wrong_kind: str,
) -> None:
    data = b"expected winner bytes"
    corrupt = b"short" if wrong_kind == "wrong-size" else b"x" * len(data)
    source = tmp_path / "expected.bin"
    source.write_bytes(data)
    backend = _Backend()
    key = _object_key(data)
    stored = backend.preseed(bucket="fixture", key=key, body=corrupt)
    before = (stored.body, stored.etag, stored.last_modified)
    registrations: list[dict[str, Any]] = []
    _configure(monkeypatch, backend, registrations)

    with pytest.raises(ObjectIntegrityError):
        objects.store_file(source, object_type="winner_fixture")

    after = backend.objects[("fixture", key)]
    assert (after.body, after.etag, after.last_modified) == before
    assert backend.create_count == backend.upload_part_count == backend.complete_count == 0
    assert backend.get_count == (1 if wrong_kind == "same-size-wrong-hash" else 0)
    assert registrations == []


def test_five_independent_clients_publish_exactly_one_absent_key_winner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = b"concurrent winner"
    source = tmp_path / "concurrent.bin"
    source.write_bytes(data)
    backend = _Backend(initial_head_parties=5)
    registrations: list[dict[str, Any]] = []
    registration_lock = threading.Lock()
    _configure(monkeypatch, backend, registrations)
    original_register = objects.register_object_asset

    def register(**kwargs: Any) -> dict[str, Any]:
        with registration_lock:
            return original_register(**kwargs)

    monkeypatch.setattr(objects, "register_object_asset", register)
    results: list[dict[str, Any]] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            results.append(objects.store_file(source, object_type="winner_fixture"))
        except BaseException as exc:  # pragma: no cover - surfaced below.
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert all(not thread.is_alive() for thread in threads)
    assert errors == []
    assert len(results) == 5
    assert {result["content_hash"] for result in results} == {hashlib.sha256(data).hexdigest()}
    assert backend.create_count == 5
    assert backend.complete_count == 5
    assert backend.publish_count == 1
    assert backend.abort_count == 4
    assert backend.uploads == {}
    assert len(backend.objects) == 1
    assert len(registrations) == 5


def test_base_exception_aborts_multipart_and_never_registers_asset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "cancelled.bin"
    source.write_bytes(b"cancelled upload")
    backend = _Backend()
    backend.upload_error = KeyboardInterrupt()
    registrations: list[dict[str, Any]] = []
    _configure(monkeypatch, backend, registrations)

    with pytest.raises(KeyboardInterrupt):
        objects.store_file(source, object_type="winner_fixture")

    assert backend.create_count == 1
    assert backend.abort_count == 1
    assert backend.uploads == {}
    assert backend.objects == {}
    assert registrations == []


def test_store_bytes_uses_the_same_conditional_winner_protocol(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = b"bytes winner"
    backend = _Backend()
    registrations: list[dict[str, Any]] = []
    _configure(monkeypatch, backend, registrations)

    first = objects.store_bytes(data, object_type="winner_fixture", filename="winner.bin")
    second = objects.store_bytes(data, object_type="winner_fixture", filename="winner.bin")

    assert first["object_key"] == second["object_key"]
    assert backend.publish_count == 1
    assert backend.create_count == 1
    assert len(registrations) == 2
