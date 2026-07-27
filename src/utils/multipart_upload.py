"""Minimal bounded multipart parser for the trade-journal upload route.

Starlette's form parser is optional and unavailable in the base runtime.  This
parser consumes ``Request.stream()`` incrementally and spools file parts into
``UploadFile`` objects without constructing a request-body or file-bytes copy.
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass
from email.message import Message
from typing import Any

from starlette.datastructures import Headers, UploadFile

from src.utils.upload_limits import UploadTooLargeError


_CRLF = b"\r\n"
_HEADER_END = b"\r\n\r\n"
_MAX_HEADER_BYTES = 64 * 1024
_MAX_FIELD_BYTES = 64 * 1024
_MAX_PARTS = 20
_SPOOL_MEMORY_BYTES = 1024 * 1024


@dataclass
class ParsedMultipart:
    items: list[tuple[str, str | UploadFile]]

    async def close(self) -> None:
        for _name, value in self.items:
            if isinstance(value, UploadFile):
                await value.close()


async def close_multipart_upload(parsed: ParsedMultipart) -> None:
    """Close every spooled part even if the caller is cancelled."""

    task = asyncio.create_task(parsed.close())
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await task
        except asyncio.CancelledError:
            pass
        raise


async def parse_multipart_upload(request: Any, *, file_limit: int) -> ParsedMultipart:
    boundary = _multipart_boundary(str(request.headers.get("content-type") or ""))
    reader = _MultipartReader(request.stream())
    items: list[tuple[str, str | UploadFile]] = []
    uploads: list[UploadFile] = []
    try:
        opening = await reader.read_until(_CRLF, limit=_MAX_HEADER_BYTES)
        if opening != b"--" + boundary:
            raise ValueError("invalid multipart form")
        finished = False
        while not finished:
            if len(items) >= _MAX_PARTS:
                raise ValueError("invalid multipart form")
            header_block = await reader.read_until(_HEADER_END, limit=_MAX_HEADER_BYTES)
            raw_headers = _parse_headers(header_block)
            name, filename = _content_disposition(raw_headers)
            delimiter = _CRLF + b"--" + boundary
            if filename is None:
                field = bytearray()
                await reader.write_until(
                    delimiter,
                    field.extend,
                    limit=_MAX_FIELD_BYTES,
                )
                try:
                    value: str | UploadFile = bytes(field).decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise ValueError("invalid multipart form") from exc
            else:
                spool = tempfile.SpooledTemporaryFile(max_size=_SPOOL_MEMORY_BYTES, mode="w+b")
                upload = UploadFile(
                    file=spool,
                    filename=filename,
                    headers=Headers(raw=raw_headers),
                )
                uploads.append(upload)
                await reader.write_until(
                    delimiter,
                    spool.write,
                    upload_limit=int(file_limit),
                )
                spool.seek(0)
                value = upload
            items.append((name, value))
            trailer = await reader.read_exactly(2)
            if trailer == b"--":
                finished = True
            elif trailer != _CRLF:
                raise ValueError("invalid multipart form")
        await reader.finish()
        return ParsedMultipart(items=items)
    except BaseException:
        for upload in uploads:
            await upload.close()
        raise


def _multipart_boundary(content_type: str) -> bytes:
    message = Message()
    message["content-type"] = content_type
    if message.get_content_type().lower() != "multipart/form-data":
        raise ValueError("invalid multipart form")
    boundary = message.get_param("boundary", header="content-type")
    if not isinstance(boundary, str) or not boundary or len(boundary) > 200:
        raise ValueError("invalid multipart form")
    try:
        encoded = boundary.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("invalid multipart form") from exc
    if _CRLF in encoded:
        raise ValueError("invalid multipart form")
    return encoded


def _parse_headers(block: bytes) -> list[tuple[bytes, bytes]]:
    headers: list[tuple[bytes, bytes]] = []
    for line in block.split(_CRLF):
        name, separator, value = line.partition(b":")
        normalized = name.strip().lower()
        if not separator or not normalized or any(byte > 127 for byte in normalized):
            raise ValueError("invalid multipart form")
        headers.append((normalized, value.strip()))
    return headers


def _content_disposition(headers: list[tuple[bytes, bytes]]) -> tuple[str, str | None]:
    values = [value for key, value in headers if key == b"content-disposition"]
    if len(values) != 1:
        raise ValueError("invalid multipart form")
    try:
        raw = values[0].decode("latin-1")
    except UnicodeDecodeError as exc:
        raise ValueError("invalid multipart form") from exc
    message = Message()
    message["content-disposition"] = raw
    if message.get_content_disposition() != "form-data":
        raise ValueError("invalid multipart form")
    name = message.get_param("name", header="content-disposition")
    filename = message.get_param("filename", header="content-disposition")
    if not isinstance(name, str) or not name:
        raise ValueError("invalid multipart form")
    if filename is not None and not isinstance(filename, str):
        raise ValueError("invalid multipart form")
    return name, filename


class _MultipartReader:
    def __init__(self, stream: Any) -> None:
        self._stream = stream.__aiter__()
        self._buffer = bytearray()
        self._ended = False

    async def read_until(self, marker: bytes, *, limit: int | None = None) -> bytes:
        output = bytearray()
        await self.write_until(marker, output.extend, limit=limit)
        return bytes(output)

    async def write_until(
        self,
        marker: bytes,
        writer,
        *,
        limit: int | None = None,
        upload_limit: int | None = None,
    ) -> None:
        if not marker:
            raise ValueError("invalid multipart marker")
        failure = _marker_failure_table(marker)
        marker_start = marker[:1]
        pending = bytearray()
        matched = 0
        confirmed = bytearray()
        logical_size = 0

        def flush_confirmed() -> None:
            if not confirmed:
                return
            writer(bytes(confirmed))
            confirmed.clear()

        flush_threshold = max(1, len(marker) * 64)

        def emit(chunk: bytes | bytearray | memoryview) -> None:
            nonlocal logical_size
            if not chunk:
                return
            logical_size = _checked_logical_size(
                logical_size,
                len(chunk),
                limit=limit,
                upload_limit=upload_limit,
            )
            if len(chunk) >= flush_threshold:
                flush_confirmed()
                writer(chunk)
                return
            confirmed.extend(chunk)
            if len(confirmed) >= flush_threshold:
                flush_confirmed()

        while True:
            if not self._buffer:
                if self._ended:
                    # Without a complete delimiter every pending prefix byte is
                    # body data. Count it before reporting malformed multipart,
                    # so a limit violation still wins immediately at EOF.
                    emit(pending)
                    flush_confirmed()
                    raise ValueError("invalid multipart form")
                await self._read_more()
                continue

            data = self._buffer
            self._buffer = bytearray()
            index = 0
            while index < len(data):
                if matched == 0:
                    candidate = data.find(marker_start, index)
                    if candidate < 0:
                        emit(memoryview(data)[index:])
                        break
                    if candidate > index:
                        emit(memoryview(data)[index:candidate])
                    pending.append(data[candidate])
                    matched = 1
                    index = candidate + 1
                else:
                    current = data[index]
                    while matched and current != marker[matched]:
                        fallback = failure[matched - 1]
                        emit(pending[: matched - fallback])
                        del pending[: matched - fallback]
                        matched = fallback
                    if current == marker[matched]:
                        pending.append(current)
                        matched += 1
                    else:
                        emit(bytes((current,)))
                    index += 1

                if matched == len(marker):
                    flush_confirmed()
                    self._buffer.extend(data[index:])
                    return

    async def read_exactly(self, size: int) -> bytes:
        while len(self._buffer) < size and not self._ended:
            await self._read_more()
        if len(self._buffer) < size:
            raise ValueError("invalid multipart form")
        value = bytes(self._buffer[:size])
        del self._buffer[:size]
        return value

    async def finish(self) -> None:
        """Consume the final CRLF so chunked transport accounting cannot be bypassed."""

        trailing = bytearray(self._buffer)
        self._buffer.clear()
        while not self._ended:
            try:
                chunk = await self._stream.__anext__()
            except StopAsyncIteration:
                self._ended = True
                break
            if not isinstance(chunk, bytes):
                raise ValueError("invalid multipart form")
            trailing.extend(chunk)
            if len(trailing) > 2:
                raise ValueError("invalid multipart form")
        if bytes(trailing) not in {b"", _CRLF}:
            raise ValueError("invalid multipart form")

    async def _read_more(self) -> None:
        try:
            chunk = await self._stream.__anext__()
        except StopAsyncIteration:
            self._ended = True
            return
        if not isinstance(chunk, bytes):
            raise ValueError("invalid multipart form")
        if chunk:
            self._buffer.extend(chunk)


def _marker_failure_table(marker: bytes) -> list[int]:
    """KMP prefix table used to release false delimiter prefixes in O(n)."""

    failure = [0] * len(marker)
    matched = 0
    for index in range(1, len(marker)):
        while matched and marker[index] != marker[matched]:
            matched = failure[matched - 1]
        if marker[index] == marker[matched]:
            matched += 1
            failure[index] = matched
    return failure


def _checked_logical_size(
    current: int,
    increment: int,
    *,
    limit: int | None,
    upload_limit: int | None,
) -> int:
    next_size = int(current) + int(increment)
    if upload_limit is not None and next_size > int(upload_limit):
        raise UploadTooLargeError(
            actual_size=int(upload_limit) + 1,
            limit=int(upload_limit),
        )
    if limit is not None and next_size > limit:
        raise ValueError("invalid multipart form")
    return next_size
