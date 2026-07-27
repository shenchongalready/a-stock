"""Bounded streaming primitives for downloaded and content-addressed files."""

from __future__ import annotations

import hashlib
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator


STREAM_CHUNK_BYTES = 256 * 1024
DEFAULT_DOWNLOAD_MAX_BYTES = 20 * 1024 * 1024


class DownloadTooLargeError(RuntimeError):
    def __init__(self, *, actual_size: int, limit: int) -> None:
        super().__init__(f"download exceeds byte limit: actual_size={actual_size} limit={limit}")
        self.actual_size = int(actual_size)
        self.limit = int(limit)


class InvalidDownloadContentError(RuntimeError):
    def __init__(self, message: str, *, prefix: bytes = b"") -> None:
        super().__init__(message)
        self.prefix = bytes(prefix)


class ObjectIntegrityError(RuntimeError):
    """Raised when a content-addressed winner does not match its address."""

    def __init__(
        self,
        *,
        expected_hash: str,
        expected_size: int,
        actual_hash: str | None,
        actual_size: int,
    ) -> None:
        super().__init__("content-addressed object integrity mismatch")
        self.expected_hash = str(expected_hash)
        self.expected_size = int(expected_size)
        self.actual_hash = actual_hash
        self.actual_size = int(actual_size)


@dataclass(frozen=True)
class DownloadedFile:
    path: Path
    content_hash: str
    byte_size: int


@dataclass(frozen=True)
class FileSnapshot:
    """Immutable-on-disk bytes whose hash and size were computed while writing."""

    path: Path
    content_hash: str
    byte_size: int


def download_to_file(
    client: Any,
    url: str,
    target: str | Path,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_bytes: int = DEFAULT_DOWNLOAD_MAX_BYTES,
    expected_magic: bytes | None = None,
) -> DownloadedFile:
    """Stream one HTTP response to a same-directory temporary file."""
    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    limit = max(1, int(max_bytes))
    temp_path: Path | None = None
    byte_size = 0
    digest = hashlib.sha256()
    magic_probe = b""
    sniff_prefix = b""
    try:
        with client.stream("GET", url, headers=headers, timeout=timeout) as response:
            content_length = _content_length(response.headers)
            if content_length is not None and content_length > limit:
                raise DownloadTooLargeError(actual_size=content_length, limit=limit)

            descriptor, raw_temp = tempfile.mkstemp(
                prefix=f".{destination.name}.",
                suffix=".tmp",
                dir=destination.parent,
            )
            temp_path = Path(raw_temp)
            with os.fdopen(descriptor, "wb") as output:
                for chunk in response.iter_decoded_transport_bytes():
                    if not chunk:
                        continue
                    observed_size = byte_size + len(chunk)
                    if observed_size > limit:
                        raise DownloadTooLargeError(actual_size=limit + 1, limit=limit)
                    if len(sniff_prefix) < 4096:
                        sniff_prefix = (sniff_prefix + chunk)[:4096]
                    if expected_magic and len(magic_probe) < len(expected_magic):
                        magic_probe = (magic_probe + chunk)[: len(expected_magic)]
                        if not expected_magic.startswith(magic_probe):
                            raise InvalidDownloadContentError(
                                "downloaded content does not match required file signature",
                                prefix=sniff_prefix,
                            )
                    _write_bounded(output, chunk)
                    digest.update(chunk)
                    byte_size = observed_size
                if expected_magic and magic_probe != expected_magic:
                    raise InvalidDownloadContentError(
                        "downloaded content is truncated before required file signature",
                        prefix=magic_probe,
                    )
                if byte_size <= 0:
                    raise InvalidDownloadContentError("downloaded content is empty")
                output.flush()
                os.fsync(output.fileno())
        os.replace(temp_path, destination)
        temp_path = None
        return DownloadedFile(path=destination, content_hash=digest.hexdigest(), byte_size=byte_size)
    except BaseException:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def stream_file_hash(path: str | Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(STREAM_CHUNK_BYTES), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def iter_file_chunks(path: str | Path) -> Iterator[bytes]:
    with Path(path).open("rb") as source:
        while True:
            chunk = source.read(STREAM_CHUNK_BYTES)
            if not chunk:
                return
            yield chunk


@contextmanager
def stable_file_snapshot(
    source: str | Path,
    *,
    directory: str | Path,
) -> Iterator[FileSnapshot]:
    """Copy and hash one open source stream, then expose that exact snapshot."""
    source_path = Path(source)
    snapshot_directory = Path(directory)
    snapshot_directory.mkdir(parents=True, exist_ok=True)
    descriptor, raw_temp = tempfile.mkstemp(
        prefix=".object-snapshot.",
        suffix=".tmp",
        dir=snapshot_directory,
    )
    temp_path = Path(raw_temp)
    digest = hashlib.sha256()
    byte_size = 0
    try:
        with os.fdopen(descriptor, "wb") as output_file, source_path.open("rb") as input_file:
            while True:
                chunk = input_file.read(STREAM_CHUNK_BYTES)
                if not chunk:
                    break
                output_file.write(chunk)
                digest.update(chunk)
                byte_size += len(chunk)
            output_file.flush()
            os.fsync(output_file.fileno())
        yield FileSnapshot(
            path=temp_path,
            content_hash=digest.hexdigest(),
            byte_size=byte_size,
        )
    finally:
        _safe_unlink(temp_path)


def verify_file_integrity(
    path: str | Path,
    *,
    expected_hash: str,
    expected_size: int,
) -> None:
    """Stream-verify one opened target against the expected content identity."""
    target = Path(path)
    digest = hashlib.sha256()
    actual_size = 0
    actual_hash: str | None = None
    with target.open("rb") as source:
        stat_size = int(os.fstat(source.fileno()).st_size)
        if stat_size != int(expected_size):
            raise ObjectIntegrityError(
                expected_hash=expected_hash,
                expected_size=expected_size,
                actual_hash=None,
                actual_size=stat_size,
            )
        while True:
            chunk = source.read(STREAM_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
            actual_size += len(chunk)
    actual_hash = digest.hexdigest()
    if actual_size != int(expected_size) or actual_hash != str(expected_hash):
        raise ObjectIntegrityError(
            expected_hash=expected_hash,
            expected_size=expected_size,
            actual_hash=actual_hash,
            actual_size=actual_size,
        )


def publish_snapshot_no_clobber(snapshot: FileSnapshot, target: str | Path) -> None:
    """Publish a stable snapshot and verify either it or the concurrent winner."""
    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(snapshot.path, destination)
    except FileExistsError:
        pass
    verify_file_integrity(
        destination,
        expected_hash=snapshot.content_hash,
        expected_size=snapshot.byte_size,
    )


def copy_file_no_clobber(source: str | Path, target: str | Path) -> None:
    """Snapshot and publish one file without overwriting a concurrent winner."""
    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with stable_file_snapshot(source, directory=destination.parent) as snapshot:
        publish_snapshot_no_clobber(snapshot, destination)


def publish_bytes_no_clobber(data: bytes, target: str | Path) -> None:
    """Atomically publish in-memory data without replacing an existing object."""
    destination = Path(target)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        descriptor, raw_temp = tempfile.mkstemp(
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=destination.parent,
        )
        temp_path = Path(raw_temp)
        with os.fdopen(descriptor, "wb") as output_file:
            output_file.write(data)
            output_file.flush()
            os.fsync(output_file.fileno())
        publish_snapshot_no_clobber(
            FileSnapshot(
                path=temp_path,
                content_hash=hashlib.sha256(data).hexdigest(),
                byte_size=len(data),
            ),
            destination,
        )
    finally:
        if temp_path is not None:
            _safe_unlink(temp_path)


def is_pdf_file(path: str | Path) -> bool:
    try:
        with Path(path).open("rb") as source:
            return source.read(4) == b"%PDF"
    except OSError:
        return False


def _content_length(headers: dict[str, str]) -> int | None:
    value = next((item for key, item in headers.items() if key.lower() == "content-length"), None)
    if value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _write_bounded(output: Any, data: bytes) -> None:
    view = memoryview(data)
    for offset in range(0, len(view), STREAM_CHUNK_BYTES):
        output.write(view[offset : offset + STREAM_CHUNK_BYTES])


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
