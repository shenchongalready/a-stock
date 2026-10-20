"""Shared upload-size guards used before decoding or parsing user files."""

from __future__ import annotations

import asyncio
import base64
import binascii
import fcntl
import hashlib
import os
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.config.settings import get_settings


class UploadTooLargeError(ValueError):
    """Raised when a user-supplied file exceeds the configured byte limit."""

    def __init__(self, *, actual_size: int, limit: int) -> None:
        self.actual_size = int(actual_size)
        self.limit = int(limit)
        super().__init__(
            f"uploaded file is too large: actual_size={self.actual_size} bytes, "
            f"limit={self.limit} bytes"
        )


@dataclass
class UploadClaim:
    """Cross-process user-directory claim held through TaskRun hand-off."""

    path: Path
    handle: int | None
    local_lock: threading.Lock

    def release(self) -> bool:
        handle = self.handle
        if handle is None:
            return False
        self.handle = None
        try:
            fcntl.flock(handle, fcntl.LOCK_UN)
        finally:
            os.close(handle)
            _release_local_claim(self.path, self.local_lock)
        return True


@dataclass(frozen=True)
class StreamedUpload:
    """One content-addressed upload produced without retaining file bytes."""

    path: Path
    sha256: str
    size: int
    created: bool
    claim: UploadClaim


UPLOAD_STREAM_CHUNK_BYTES = 1024 * 1024
_SUPPORTED_TRADE_JOURNAL_SUFFIXES = frozenset({".csv", ".xlsx", ".xls"})
_LOCAL_CLAIMS_GUARD = threading.Lock()
_LOCAL_CLAIMS: dict[Path, tuple[threading.Lock, int]] = {}


def upload_max_bytes() -> int:
    return int(get_settings().upload_max_bytes)


def ensure_upload_size(actual_size: int, *, limit: int | None = None) -> int:
    resolved_limit = upload_max_bytes() if limit is None else int(limit)
    resolved_size = int(actual_size)
    if resolved_size > resolved_limit:
        raise UploadTooLargeError(actual_size=resolved_size, limit=resolved_limit)
    return resolved_size


def decode_base64_upload(encoded: str, *, limit: int | None = None) -> bytes:
    """Reject oversized base64 before decoding, then return the complete bytes."""

    resolved_limit = upload_max_bytes() if limit is None else int(limit)
    estimated_size = _base64_decoded_size(encoded)
    ensure_upload_size(estimated_size, limit=resolved_limit)
    try:
        content = base64.b64decode(encoded)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise ValueError("invalid base64 upload") from exc
    # Keep a post-decode assertion for permissive base64 inputs; never truncate.
    ensure_upload_size(len(content), limit=resolved_limit)
    return content


def ensure_upload_path_size(path: str | Path, *, limit: int | None = None) -> int:
    return ensure_upload_size(Path(path).stat().st_size, limit=limit)


async def save_upload_file_stream(
    upload_file: Any,
    *,
    target_dir: str | Path,
    limit: int | None = None,
    chunk_bytes: int = UPLOAD_STREAM_CHUNK_BYTES,
) -> StreamedUpload:
    """Stream an UploadFile to a same-directory temp and atomically publish it.

    The client filename contributes only the validated extension.  Content bytes
    determine the final name, and every read is explicitly bounded.
    """

    filename = str(getattr(upload_file, "filename", "") or "")
    suffix = Path(filename).suffix.lower()
    if suffix not in _SUPPORTED_TRADE_JOURNAL_SUFFIXES:
        raise ValueError("unsupported file extension: expected .csv/.xlsx/.xls")
    resolved_limit = upload_max_bytes() if limit is None else int(limit)
    resolved_chunk = max(1, int(chunk_bytes))
    directory = Path(target_dir)
    await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
    fd, raw_temp_path = await _mkstemp_cancel_safe(directory)
    temp_path = Path(raw_temp_path)
    digest = hashlib.sha256()
    total = 0
    claim: UploadClaim | None = None
    target: Path | None = None
    created = False
    handle = os.fdopen(fd, "wb")
    try:
        while True:
            chunk = await upload_file.read(resolved_chunk)
            if not chunk:
                break
            if not isinstance(chunk, bytes):
                raise ValueError("invalid multipart upload")
            total += len(chunk)
            ensure_upload_size(total, limit=resolved_limit)
            digest.update(chunk)
            await asyncio.to_thread(handle.write, chunk)
        if total == 0:
            raise ValueError("uploaded file is empty")
        await asyncio.to_thread(_flush_and_fsync, handle)
        handle.close()
        sha256 = digest.hexdigest()
        target = directory / f"{sha256}{suffix}"
        claim = await _acquire_upload_claim_cancel_safe(directory, sha256)
        publish_task = asyncio.create_task(
            asyncio.to_thread(_publish_no_clobber, temp_path, target)
        )
        try:
            created = await asyncio.shield(publish_task)
        except asyncio.CancelledError:
            # The hard link may already exist even though this await never
            # returned. Resolve the side effect while still holding the claim,
            # then let the common failure cleanup remove only our publication.
            created = await publish_task
            raise
        return StreamedUpload(
            path=target,
            sha256=sha256,
            size=total,
            created=created,
            claim=claim,
        )
    except BaseException:
        try:
            handle.close()
        finally:
            temp_path.unlink(missing_ok=True)
            if created and target is not None:
                target.unlink(missing_ok=True)
            if claim is not None:
                claim.release()
        raise


async def finalize_streamed_upload(
    upload: StreamedUpload,
    *,
    keep_file: bool,
) -> None:
    """Cancel-safe release of a streamed-upload claim.

    Only a file created by this request may be removed; a pre-existing
    content-addressed winner is always preserved.
    """

    task = asyncio.create_task(
        asyncio.to_thread(_finalize_streamed_upload, upload, keep_file=keep_file)
    )
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


def _finalize_streamed_upload(upload: StreamedUpload, *, keep_file: bool) -> None:
    try:
        if upload.created and not keep_file:
            upload.path.unlink(missing_ok=True)
    finally:
        upload.claim.release()


def _flush_and_fsync(handle: Any) -> None:
    handle.flush()
    os.fsync(handle.fileno())


async def _mkstemp_cancel_safe(directory: Path) -> tuple[int, str]:
    task = asyncio.create_task(
        asyncio.to_thread(
            tempfile.mkstemp,
            prefix=".trade-journal-",
            suffix=".tmp",
            dir=str(directory),
        )
    )
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        fd, raw_path = await task
        os.close(fd)
        Path(raw_path).unlink(missing_ok=True)
        raise


async def _acquire_upload_claim_cancel_safe(directory: Path, sha256: str) -> UploadClaim:
    task = asyncio.create_task(asyncio.to_thread(_acquire_upload_claim, directory, sha256))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        claim = await task
        claim.release()
        raise


def _acquire_upload_claim(directory: Path, sha256: str) -> UploadClaim:
    # The content hash is intentionally part of the protocol even though the
    # existing user directory is used as the lock inode. A per-user lock is a
    # conservative superset of the required user+hash exclusion and leaves no
    # claim sidecar behind when both requests fail.
    if not sha256:
        raise ValueError("upload claim requires a content hash")
    claim_path = directory
    local_lock = _reserve_local_claim(claim_path)
    local_lock.acquire()
    handle = None
    try:
        handle = os.open(claim_path, os.O_RDONLY)
        fcntl.flock(handle, fcntl.LOCK_EX)
    except BaseException:
        if handle is not None:
            os.close(handle)
        _release_local_claim(claim_path, local_lock)
        raise
    return UploadClaim(path=claim_path, handle=handle, local_lock=local_lock)


def _reserve_local_claim(path: Path) -> threading.Lock:
    with _LOCAL_CLAIMS_GUARD:
        entry = _LOCAL_CLAIMS.get(path)
        if entry is None:
            lock = threading.Lock()
            _LOCAL_CLAIMS[path] = (lock, 1)
            return lock
        lock, references = entry
        _LOCAL_CLAIMS[path] = (lock, references + 1)
        return lock


def _release_local_claim(path: Path, lock: threading.Lock) -> None:
    with _LOCAL_CLAIMS_GUARD:
        current_lock, references = _LOCAL_CLAIMS[path]
        if current_lock is not lock:
            raise RuntimeError("upload claim lock identity changed")
        lock.release()
        if references == 1:
            _LOCAL_CLAIMS.pop(path, None)
        else:
            _LOCAL_CLAIMS[path] = (lock, references - 1)


def _publish_no_clobber(temp_path: Path, target: Path) -> bool:
    """Atomically publish without replacing an existing content-addressed file."""

    created = False
    try:
        try:
            os.link(temp_path, target)
            created = True
        except FileExistsError:
            created = False
        temp_path.unlink()
        return created
    except BaseException:
        if created:
            target.unlink(missing_ok=True)
        temp_path.unlink(missing_ok=True)
        raise


def _base64_decoded_size(encoded: str) -> int:
    if not encoded.isascii():
        raise ValueError("invalid base64 upload")
    if any(char.isspace() for char in encoded):
        return _base64_decoded_size_with_whitespace(encoded)
    padding = int(encoded.endswith("=")) + int(encoded.endswith("=="))
    return max(0, (len(encoded) * 3) // 4 - padding)


def _base64_decoded_size_with_whitespace(encoded: str) -> int:
    """Match permissive base64 whitespace handling without copying the payload."""

    compact_length = 0
    trailing_padding = 0
    for char in encoded:
        if char.isspace():
            continue
        compact_length += 1
        trailing_padding = trailing_padding + 1 if char == "=" else 0
    padding = min(2, trailing_padding)
    return max(0, (compact_length * 3) // 4 - padding)
