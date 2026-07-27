from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import tempfile
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore, RLock
from typing import Any, Callable, Iterator
from xml.etree import ElementTree

from sqlalchemy import text

from src.config.settings import project_relative_path, resolve_project_path, settings
from src.infrastructure.http_client import (
    HttpClientError,
    HttpTimeoutProfile,
    get_shared_http_client,
)
from src.infrastructure.postgres import execute, fetch_all, fetch_one, session_scope
from src.utils.bounded_io import (
    FileSnapshot,
    ObjectIntegrityError,
    STREAM_CHUNK_BYTES,
    publish_snapshot_no_clobber,
    publish_bytes_no_clobber,
    stable_file_snapshot,
)


PUBLIC_OBJECT_TYPES = {"announcement_pdf", "research_pdf", "web_snapshot_html"}
USER_OWNED_OBJECT_TYPES = {"report_markdown", "report_html"}
DEV_OBJECT_STORAGE_SECRET_VALUES = {"a_stock_minio", "a_stock_minio_dev_password", "minioadmin"}
PUBLIC_NEWS_REF_TYPES = {"announcement_pdf", "research_pdf", "web_snapshot"}
STREAM_INTERRUPTED_AUDIT_REASON = "object content stream interrupted"
S3_MULTIPART_CHUNK_BYTES = 8 * 1024 * 1024
S3_CONTENT_SHA256_METADATA_KEY = "content-sha256"
S3_CONTENT_SIZE_METADATA_KEY = "content-size"
_S3_OPERATION_SLOTS = BoundedSemaphore(max(1, int(settings.s3_max_active_operations)))


class ObjectStorageOverloaded(RuntimeError):
    pass


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_name(value: str) -> str:
    cleaned = "".join(ch for ch in str(value) if ch.isalnum() or ch in "-_.")
    return cleaned.strip("._") or "object"


def _object_key(*, object_type: str, content_hash: str, suffix: str) -> str:
    suffix = suffix if suffix.startswith(".") else f".{suffix}" if suffix else ""
    return f"{_safe_name(object_type)}/{content_hash[:2]}/{content_hash}{suffix}"


def _content_type(path: Path | None, fallback: str | None = None) -> str | None:
    if fallback:
        return fallback
    if path is None:
        return None
    return mimetypes.guess_type(path.name)[0]


def object_storage_runtime_status() -> dict[str, Any]:
    backend = settings.object_storage_backend.lower() or "local"
    warnings: list[str] = []
    errors: list[str] = []
    if backend not in {"local", "s3", "minio"}:
        errors.append(f"unsupported object storage backend: {settings.object_storage_backend}")
    if backend in {"s3", "minio"}:
        if not settings.object_storage_bucket:
            errors.append("OBJECT_STORAGE_BUCKET is required for s3/minio backend")
        if not settings.object_storage_endpoint_url and backend == "minio":
            errors.append("OBJECT_STORAGE_ENDPOINT_URL is required for minio backend")
        if not settings.object_storage_access_key:
            errors.append("OBJECT_STORAGE_ACCESS_KEY is required for s3/minio backend")
        if not settings.object_storage_secret_key:
            errors.append("OBJECT_STORAGE_SECRET_KEY is required for s3/minio backend")
        if settings.app_env.lower() == "production":
            if settings.object_storage_access_key in DEV_OBJECT_STORAGE_SECRET_VALUES:
                warnings.append("OBJECT_STORAGE_ACCESS_KEY appears to use a development value")
            if settings.object_storage_secret_key in DEV_OBJECT_STORAGE_SECRET_VALUES:
                warnings.append("OBJECT_STORAGE_SECRET_KEY appears to use a development value")
    return {
        "backend": backend,
        "bucket": settings.object_storage_bucket if backend in {"s3", "minio"} else None,
        "endpoint_url": settings.object_storage_endpoint_url if backend in {"s3", "minio"} else None,
        "region": settings.object_storage_region if backend in {"s3", "minio"} else None,
        "local_root": project_relative_path(settings.object_storage_local_root) if backend == "local" else None,
        "access_key_configured": bool(settings.object_storage_access_key),
        "secret_key_configured": bool(settings.object_storage_secret_key),
        "credentials_redacted": True,
        "status": "error" if errors else "ready_with_warnings" if warnings else "ready",
        "warnings": warnings,
        "errors": errors,
    }


def _store_local(data: bytes, object_key: str) -> str:
    target = settings.object_storage_local_root / object_key
    publish_bytes_no_clobber(data, target)
    return project_relative_path(target)


def _store_s3(
    data: bytes,
    object_key: str,
    content_type: str | None,
    *,
    content_hash: str,
) -> str:
    release = _acquire_s3_operation_slot(streaming=True)
    try:
        common = {
            "endpoint_url": settings.object_storage_endpoint_url or None,
            "region_name": settings.object_storage_region,
            "access_key": settings.object_storage_access_key or None,
            "secret_key": settings.object_storage_secret_key or None,
        }
        control_client = _s3_client(
            **common,
            streaming=False,
        )
        stream_client = _s3_client(
            **common,
            streaming=True,
        )
        return _store_s3_stream(
            control_client,
            stream_client,
            io.BytesIO(data),
            object_key,
            content_type,
            expected_hash=content_hash,
            expected_size=len(data),
        )
    finally:
        release()


def _store_local_snapshot(snapshot: FileSnapshot, object_key: str) -> str:
    target = settings.object_storage_local_root / object_key
    publish_snapshot_no_clobber(snapshot, target)
    return project_relative_path(target)


class _BoundedUploadReader:
    """Preserve file semantics while bounding every source read to 256 KiB."""

    def __init__(self, source: Any) -> None:
        self._source = source
        self.max_source_read = 0

    def read(self, size: int = -1) -> bytes:
        requested = int(size) if size is not None else -1
        if requested == 0:
            return b""
        if requested < 0:
            requested = S3_MULTIPART_CHUNK_BYTES
        else:
            requested = min(requested, S3_MULTIPART_CHUNK_BYTES)
        remaining = requested
        chunks: list[bytes] = []
        while remaining != 0:
            read_size = STREAM_CHUNK_BYTES if remaining < 0 else min(STREAM_CHUNK_BYTES, remaining)
            self.max_source_read = max(self.max_source_read, read_size)
            chunk = self._source.read(read_size)
            if not chunk:
                break
            chunks.append(chunk)
            if remaining > 0:
                remaining -= len(chunk)
        return b"".join(chunks)

    def seek(self, offset: int, whence: int = 0) -> int:
        return int(self._source.seek(offset, whence))

    def tell(self) -> int:
        return int(self._source.tell())

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def close(self) -> None:
        self._source.close()


def _store_s3_file(
    path: Path,
    object_key: str,
    content_type: str | None,
    *,
    expected_hash: str,
    expected_size: int,
) -> str:
    release = _acquire_s3_operation_slot(streaming=True)
    try:
        common = {
            "endpoint_url": settings.object_storage_endpoint_url or None,
            "region_name": settings.object_storage_region,
            "access_key": settings.object_storage_access_key or None,
            "secret_key": settings.object_storage_secret_key or None,
        }
        control_client = _s3_client(
            **common,
            streaming=False,
        )
        stream_client = _s3_client(
            **common,
            streaming=True,
        )
        with path.open("rb") as source:
            return _store_s3_stream(
                control_client,
                stream_client,
                source,
                object_key,
                content_type,
                expected_hash=expected_hash,
                expected_size=expected_size,
            )
    finally:
        release()


def _store_s3_stream(
    control_client: Any,
    stream_client: Any,
    source: Any,
    object_key: str,
    content_type: str | None,
    *,
    expected_hash: str,
    expected_size: int,
) -> str:
    """Publish one immutable key with conditional multipart completion."""
    bucket = settings.object_storage_bucket
    if _reuse_s3_winner_if_present(
        control_client,
        stream_client,
        bucket=bucket,
        object_key=object_key,
        expected_hash=expected_hash,
        expected_size=expected_size,
    ):
        return f"s3://{bucket}/{object_key}"

    create_args: dict[str, Any] = {
        "Bucket": bucket,
        "Key": object_key,
        "Metadata": {
            S3_CONTENT_SHA256_METADATA_KEY: expected_hash,
            S3_CONTENT_SIZE_METADATA_KEY: str(int(expected_size)),
        },
    }
    if content_type:
        create_args["ContentType"] = content_type
    upload_id: str | None = None
    completed = False
    try:
        created = control_client.create_multipart_upload(**create_args)
        upload_id = str((created or {}).get("UploadId") or "")
        if not upload_id:
            raise RuntimeError("S3 multipart upload did not return an upload id")
        bounded_source = _BoundedUploadReader(source)
        parts: list[dict[str, Any]] = []
        part_number = 1
        while True:
            part = bounded_source.read(S3_MULTIPART_CHUNK_BYTES)
            if not part:
                break
            uploaded = stream_client.upload_part(
                Bucket=bucket,
                Key=object_key,
                UploadId=upload_id,
                PartNumber=part_number,
                Body=part,
                ContentLength=len(part),
            )
            etag = str((uploaded or {}).get("ETag") or "")
            if not etag:
                raise RuntimeError("S3 multipart part did not return an ETag")
            parts.append({"ETag": etag, "PartNumber": part_number})
            part_number += 1
        if not parts:
            raise ValueError("object data is empty")
        try:
            control_client.complete_multipart_upload(
                Bucket=bucket,
                Key=object_key,
                UploadId=upload_id,
                MultipartUpload={"Parts": parts},
                IfNoneMatch="*",
            )
            completed = True
        except BaseException as exc:
            _abort_s3_multipart(
                control_client,
                bucket=bucket,
                object_key=object_key,
                upload_id=upload_id,
            )
            upload_id = None
            if not _is_s3_precondition_failure(exc):
                raise
            _validate_s3_winner(
                control_client,
                stream_client,
                bucket=bucket,
                object_key=object_key,
                expected_hash=expected_hash,
                expected_size=expected_size,
            )
            return f"s3://{bucket}/{object_key}"
    except BaseException:
        if upload_id is not None and not completed:
            _abort_s3_multipart(
                control_client,
                bucket=bucket,
                object_key=object_key,
                upload_id=upload_id,
            )
        raise

    _validate_s3_winner(
        control_client,
        stream_client,
        bucket=bucket,
        object_key=object_key,
        expected_hash=expected_hash,
        expected_size=expected_size,
    )
    return f"s3://{bucket}/{object_key}"


def _reuse_s3_winner_if_present(
    control_client: Any,
    stream_client: Any,
    *,
    bucket: str,
    object_key: str,
    expected_hash: str,
    expected_size: int,
) -> bool:
    try:
        head = control_client.head_object(Bucket=bucket, Key=object_key)
    except BaseException as exc:
        if _is_s3_missing(exc):
            return False
        raise
    _validate_s3_winner_head(
        stream_client,
        head,
        bucket=bucket,
        object_key=object_key,
        expected_hash=expected_hash,
        expected_size=expected_size,
    )
    return True


def _validate_s3_winner(
    control_client: Any,
    stream_client: Any,
    *,
    bucket: str,
    object_key: str,
    expected_hash: str,
    expected_size: int,
) -> None:
    head = control_client.head_object(Bucket=bucket, Key=object_key)
    _validate_s3_winner_head(
        stream_client,
        head,
        bucket=bucket,
        object_key=object_key,
        expected_hash=expected_hash,
        expected_size=expected_size,
    )


def _validate_s3_winner_head(
    client: Any,
    head: dict[str, Any],
    *,
    bucket: str,
    object_key: str,
    expected_hash: str,
    expected_size: int,
) -> None:
    try:
        actual_size = int(head.get("ContentLength"))
    except (TypeError, ValueError):
        actual_size = -1
    if actual_size != int(expected_size):
        raise ObjectIntegrityError(
            expected_hash=expected_hash,
            expected_size=expected_size,
            actual_hash=None,
            actual_size=actual_size,
        )
    metadata = {
        str(key).strip().lower(): str(value).strip()
        for key, value in dict(head.get("Metadata") or {}).items()
    }
    stored_hash = metadata.get(S3_CONTENT_SHA256_METADATA_KEY)
    stored_size = metadata.get(S3_CONTENT_SIZE_METADATA_KEY)
    if stored_hash is not None and stored_size is not None:
        try:
            metadata_size = int(stored_size)
        except ValueError:
            metadata_size = -1
        if stored_hash != expected_hash or metadata_size != int(expected_size):
            raise ObjectIntegrityError(
                expected_hash=expected_hash,
                expected_size=expected_size,
                actual_hash=stored_hash or None,
                actual_size=actual_size,
            )
        return
    actual_hash, streamed_size = _stream_s3_object_hash(
        client,
        bucket=bucket,
        object_key=object_key,
    )
    if streamed_size != int(expected_size) or actual_hash != expected_hash:
        raise ObjectIntegrityError(
            expected_hash=expected_hash,
            expected_size=expected_size,
            actual_hash=actual_hash,
            actual_size=streamed_size,
        )


def _stream_s3_object_hash(client: Any, *, bucket: str, object_key: str) -> tuple[str, int]:
    response = client.get_object(Bucket=bucket, Key=object_key)
    body = response.get("Body")
    if body is None:
        raise RuntimeError("S3 object response did not include a body")
    digest = hashlib.sha256()
    byte_size = 0
    try:
        for chunk in body.iter_chunks(chunk_size=STREAM_CHUNK_BYTES):
            if not chunk:
                continue
            digest.update(chunk)
            byte_size += len(chunk)
    finally:
        body.close()
    return digest.hexdigest(), byte_size


def _abort_s3_multipart(client: Any, *, bucket: str, object_key: str, upload_id: str) -> None:
    try:
        client.abort_multipart_upload(Bucket=bucket, Key=object_key, UploadId=upload_id)
    except Exception:  # noqa: BLE001 - Preserve the original upload/cancellation failure.
        return


def _s3_error_fields(exc: BaseException) -> tuple[str, int | None]:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return "", None
    error = response.get("Error") if isinstance(response.get("Error"), dict) else {}
    metadata = response.get("ResponseMetadata") if isinstance(response.get("ResponseMetadata"), dict) else {}
    code = str(error.get("Code") or "")
    try:
        status = int(metadata.get("HTTPStatusCode"))
    except (TypeError, ValueError):
        status = None
    return code, status


def _is_s3_missing(exc: BaseException) -> bool:
    code, status = _s3_error_fields(exc)
    return status == 404 or code in {"404", "NoSuchKey", "NotFound"}


def _is_s3_precondition_failure(exc: BaseException) -> bool:
    code, status = _s3_error_fields(exc)
    return status in {409, 412} or code in {
        "409",
        "412",
        "ConditionalRequestConflict",
        "PreconditionFailed",
    }


class _S3ControlError(RuntimeError):
    def __init__(self, *, code: str, status_code: int | None) -> None:
        super().__init__("S3 control request failed")
        self.response = {
            "Error": {"Code": code},
            "ResponseMetadata": {"HTTPStatusCode": status_code},
        }


class _S3ControlClient:
    """Use botocore for canonical signing, but the bounded HTTP base for I/O."""

    def __init__(self, signing_client: Any) -> None:
        self._signing_client = signing_client

    def head_object(self, **params: Any) -> dict[str, Any]:
        response = self._call("HeadObject", params)
        normalized = {
            str(key).strip().lower(): str(value).strip()
            for key, value in response.headers.items()
        }
        metadata = {
            key.removeprefix("x-amz-meta-"): value
            for key, value in normalized.items()
            if key.startswith("x-amz-meta-")
        }
        return {
            "ContentLength": normalized.get("content-length"),
            "ContentType": normalized.get("content-type"),
            "ETag": normalized.get("etag"),
            "LastModified": normalized.get("last-modified"),
            "Metadata": metadata,
        }

    def create_multipart_upload(self, **params: Any) -> dict[str, str]:
        response = self._call("CreateMultipartUpload", params)
        upload_id = _s3_xml_value(response.content, "UploadId")
        return {"UploadId": upload_id or ""}

    def complete_multipart_upload(self, **params: Any) -> dict[str, str]:
        response = self._call("CompleteMultipartUpload", params)
        error_code = _s3_xml_error_code(response.content)
        if error_code:
            raise _S3ControlError(code=error_code, status_code=response.status_code)
        return {
            "ETag": _s3_xml_value(response.content, "ETag") or "",
        }

    def abort_multipart_upload(self, **params: Any) -> None:
        self._call("AbortMultipartUpload", params)

    def _call(self, operation_name: str, params: dict[str, Any]) -> Any:
        operation_model = self._signing_client.meta.service_model.operation_model(operation_name)
        request_dict = self._signing_client._convert_to_request_dict(
            params,
            operation_model,
            endpoint_url=self._signing_client.meta.endpoint_url,
            context={
                "client_region": self._signing_client.meta.region_name,
                "client_config": self._signing_client.meta.config,
                "has_streaming_input": operation_model.has_streaming_input,
                "auth_type": operation_model.auth_type,
                "unsigned_payload": False,
            },
        )
        prepared = self._signing_client._endpoint.create_request(
            request_dict,
            operation_model,
        )
        headers = {
            str(key): (
                value.decode("latin-1")
                if isinstance(value, bytes)
                else str(value)
            )
            for key, value in prepared.headers.items()
        }
        profile = HttpTimeoutProfile(
            connect_seconds=settings.s3_control_connect_timeout_seconds,
            read_seconds=settings.s3_control_read_timeout_seconds,
            pool_seconds=settings.s3_control_pool_wait_timeout_seconds,
            total_seconds=settings.s3_control_total_timeout_seconds,
        )
        try:
            return get_shared_http_client().request(
                prepared.method,
                prepared.url,
                headers=headers,
                data=prepared.body,
                retries=settings.s3_control_max_retries,
                timeout_profile=profile,
            )
        except HttpClientError as exc:
            raise _S3ControlError(
                code=_s3_xml_error_code((exc.body or "").encode("utf-8"))
                or ("RequestTimeout" if exc.status_code is None else str(exc.status_code)),
                status_code=exc.status_code,
            ) from exc


def _s3_xml_value(payload: bytes, name: str) -> str | None:
    if not payload:
        return None
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError:
        return None
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == name:
            value = str(element.text or "").strip()
            return value or None
    return None


def _s3_xml_error_code(payload: bytes) -> str | None:
    if not payload:
        return None
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError:
        return None
    if root.tag.rsplit("}", 1)[-1] != "Error":
        return None
    return _s3_xml_value(payload, "Code") or "S3ControlError"


@lru_cache(maxsize=8)
def _s3_client(
    *,
    endpoint_url: str | None,
    region_name: str | None,
    access_key: str | None,
    secret_key: str | None,
    streaming: bool = False,
) -> Any:
    try:
        import boto3  # type: ignore
        from botocore.config import Config  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("S3/MinIO backend requires boto3; install dependency or use OBJECT_STORAGE_BACKEND=local") from exc
    connect_timeout = (
        settings.s3_stream_connect_timeout_seconds
        if streaming
        else settings.s3_control_connect_timeout_seconds
    )
    read_timeout = (
        settings.s3_stream_read_idle_timeout_seconds
        if streaming
        else settings.s3_control_read_timeout_seconds
    )
    max_retries = settings.s3_stream_max_retries if streaming else settings.s3_control_max_retries
    client = boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=region_name,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        config=Config(
            connect_timeout=float(connect_timeout),
            read_timeout=float(read_timeout),
            max_pool_connections=int(settings.s3_max_active_operations),
            retries={"total_max_attempts": int(max_retries) + 1, "mode": "standard"},
        ),
    )
    return client if streaming else _S3ControlClient(client)


def _acquire_s3_operation_slot(*, streaming: bool) -> Callable[[], None]:
    wait_seconds = (
        settings.s3_stream_pool_wait_timeout_seconds
        if streaming
        else settings.s3_control_pool_wait_timeout_seconds
    )
    if not _S3_OPERATION_SLOTS.acquire(timeout=float(wait_seconds)):
        raise ObjectStorageOverloaded("object storage is busy")
    released = False

    def release() -> None:
        nonlocal released
        if not released:
            released = True
            _S3_OPERATION_SLOTS.release()

    return release


def register_object_asset(
    *,
    object_key: str,
    object_type: str,
    object_path: str,
    original_path: str | None,
    content_hash: str,
    byte_size: int,
    content_type: str | None,
    storage_backend: str,
    retention_days: int | None = None,
    metadata: dict[str, Any] | None = None,
    owner_user_id: int | None = None,
) -> dict[str, Any]:
    retention_until = (
        datetime.now(timezone.utc) + timedelta(days=retention_days)
        if retention_days and retention_days > 0
        else None
    )
    with session_scope() as session:
        row = session.execute(
            text(
                """
                INSERT INTO object_assets (
                    object_key, object_type, storage_backend, bucket, object_path,
                    original_path, content_hash, byte_size, content_type,
                    retention_until, metadata
                )
                VALUES (
                    :object_key, :object_type, :storage_backend, :bucket, :object_path,
                    :original_path, :content_hash, :byte_size, :content_type,
                    :retention_until, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (object_key) DO UPDATE SET
                    object_type = EXCLUDED.object_type,
                    storage_backend = EXCLUDED.storage_backend,
                    bucket = EXCLUDED.bucket,
                    object_path = EXCLUDED.object_path,
                    original_path = COALESCE(object_assets.original_path, EXCLUDED.original_path),
                    content_hash = EXCLUDED.content_hash,
                    byte_size = EXCLUDED.byte_size,
                    content_type = EXCLUDED.content_type,
                    status = 'active',
                    retention_until = COALESCE(EXCLUDED.retention_until, object_assets.retention_until),
                    -- metadata.user_id is historical provenance only.  Keep the
                    -- first value; object_asset_owners is the authorization truth.
                    metadata = object_assets.metadata || (EXCLUDED.metadata - 'user_id'),
                    updated_at = now()
                RETURNING *
                """
            ),
            {
                "object_key": object_key,
                "object_type": object_type,
                "storage_backend": storage_backend,
                "bucket": settings.object_storage_bucket if storage_backend != "local" else None,
                "object_path": object_path,
                "original_path": original_path,
                "content_hash": content_hash,
                "byte_size": byte_size,
                "content_type": content_type,
                "retention_until": retention_until,
                "metadata": _json_dumps(metadata or {}),
            },
        ).mappings().one()
        if owner_user_id is not None:
            session.execute(
                text(
                    """
                    INSERT INTO object_asset_owners (asset_id, user_id)
                    VALUES (:asset_id, :user_id)
                    ON CONFLICT (asset_id, user_id) DO NOTHING
                    """
                ),
                {"asset_id": int(row["id"]), "user_id": int(owner_user_id)},
            )
    return dict(row or {})


def store_bytes(
    data: bytes,
    *,
    object_type: str,
    filename: str,
    content_type: str | None = None,
    original_path: str | None = None,
    retention_days: int | None = None,
    metadata: dict[str, Any] | None = None,
    owner_user_id: int | None = None,
) -> dict[str, Any]:
    stored = store_bytes_unregistered(
        data,
        object_type=object_type,
        filename=filename,
        content_type=content_type,
        original_path=original_path,
        retention_days=retention_days,
        metadata=metadata,
    )
    return register_object_asset(**stored, owner_user_id=owner_user_id)


def store_bytes_unregistered(
    data: bytes,
    *,
    object_type: str,
    filename: str,
    content_type: str | None = None,
    original_path: str | None = None,
    retention_days: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not data:
        raise ValueError("object data is empty")
    content_hash = sha256_bytes(data)
    suffix = Path(filename).suffix
    object_key = _object_key(object_type=object_type, content_hash=content_hash, suffix=suffix)
    resolved_content_type = content_type or mimetypes.guess_type(filename)[0]
    backend = settings.object_storage_backend.lower()
    if backend in {"", "local"}:
        object_path = _store_local(data, object_key)
        storage_backend = "local"
    elif backend in {"s3", "minio"}:
        object_path = _store_s3(
            data,
            object_key,
            resolved_content_type,
            content_hash=content_hash,
        )
        storage_backend = backend
    else:
        raise ValueError(f"unsupported object storage backend: {settings.object_storage_backend}")
    return {
        "object_key": object_key,
        "object_type": object_type,
        "object_path": object_path,
        "original_path": original_path,
        "content_hash": content_hash,
        "byte_size": len(data),
        "content_type": resolved_content_type,
        "storage_backend": storage_backend,
        "retention_days": retention_days,
        "metadata": metadata or {},
    }


def register_object_assets_bulk(objects: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    if not objects:
        return {}
    unique: dict[str, dict[str, Any]] = {}
    now = datetime.now(timezone.utc)
    for item in objects:
        object_key = str(item["object_key"])
        retention_days = item.get("retention_days")
        retention_until = (
            now + timedelta(days=int(retention_days))
            if retention_days and int(retention_days) > 0
            else None
        )
        storage_backend = str(item["storage_backend"])
        unique[object_key] = {
            "object_key": object_key,
            "object_type": str(item["object_type"]),
            "storage_backend": storage_backend,
            "bucket": settings.object_storage_bucket if storage_backend != "local" else None,
            "object_path": str(item["object_path"]),
            "original_path": item.get("original_path"),
            "content_hash": item.get("content_hash"),
            "byte_size": int(item.get("byte_size") or 0),
            "content_type": item.get("content_type"),
            "retention_until": retention_until,
            "metadata": _json_dumps(item.get("metadata") or {}),
        }
    with session_scope() as session:
        session.execute(
            text(
                """
                INSERT INTO object_assets (
                    object_key, object_type, storage_backend, bucket, object_path,
                    original_path, content_hash, byte_size, content_type,
                    retention_until, metadata
                )
                VALUES (
                    :object_key, :object_type, :storage_backend, :bucket, :object_path,
                    :original_path, :content_hash, :byte_size, :content_type,
                    :retention_until, CAST(:metadata AS jsonb)
                )
                ON CONFLICT (object_key) DO UPDATE SET
                    object_type = EXCLUDED.object_type,
                    storage_backend = EXCLUDED.storage_backend,
                    bucket = EXCLUDED.bucket,
                    object_path = EXCLUDED.object_path,
                    original_path = COALESCE(object_assets.original_path, EXCLUDED.original_path),
                    content_hash = EXCLUDED.content_hash,
                    byte_size = EXCLUDED.byte_size,
                    content_type = EXCLUDED.content_type,
                    status = 'active',
                    retention_until = COALESCE(EXCLUDED.retention_until, object_assets.retention_until),
                    metadata = object_assets.metadata || EXCLUDED.metadata,
                    updated_at = now()
                """
            ),
            list(unique.values()),
        )
        rows = session.execute(
            text(
                """
                SELECT *
                FROM object_assets
                WHERE object_key = ANY(:object_keys)
                """
            ),
            {"object_keys": list(unique)},
        ).mappings().all()
    return {str(row["object_key"]): dict(row) for row in rows}


def store_file(
    path: str | Path,
    *,
    object_type: str,
    retention_days: int | None = None,
    metadata: dict[str, Any] | None = None,
    owner_user_id: int | None = None,
) -> dict[str, Any]:
    resolved = resolve_project_path(path)
    original = project_relative_path(resolved)
    content_type = _content_type(resolved)
    backend = settings.object_storage_backend.lower()
    if backend not in {"", "local", "s3", "minio"}:
        raise ValueError(f"unsupported object storage backend: {settings.object_storage_backend}")
    snapshot_directory = (
        settings.object_storage_local_root
        if backend in {"", "local"}
        else Path(tempfile.gettempdir())
    )
    with stable_file_snapshot(resolved, directory=snapshot_directory) as snapshot:
        if snapshot.byte_size <= 0:
            raise ValueError("object data is empty")
        object_key = _object_key(
            object_type=object_type,
            content_hash=snapshot.content_hash,
            suffix=resolved.suffix,
        )
        if backend in {"", "local"}:
            object_path = _store_local_snapshot(snapshot, object_key)
            storage_backend = "local"
        else:
            object_path = _store_s3_file(
                snapshot.path,
                object_key,
                content_type,
                expected_hash=snapshot.content_hash,
                expected_size=snapshot.byte_size,
            )
            storage_backend = backend
        return register_object_asset(
            object_key=object_key,
            object_type=object_type,
            object_path=object_path,
            original_path=original,
            content_hash=snapshot.content_hash,
            byte_size=snapshot.byte_size,
            content_type=content_type,
            storage_backend=storage_backend,
            retention_days=retention_days,
            metadata=metadata,
            owner_user_id=owner_user_id,
        )


def delete_local_object(asset: dict[str, Any]) -> bool:
    if str(asset.get("storage_backend") or "") != "local":
        return False
    object_path = asset.get("object_path")
    if not object_path:
        return False
    path = resolve_project_path(str(object_path))
    try:
        if path.exists() and path.is_file():
            path.unlink()
            try:
                # Best-effort cleanup of empty hash directories.
                path.parent.rmdir()
            except OSError:
                pass
            return True
    except OSError:
        return False
    return False


def get_object_asset(asset_id: int) -> dict[str, Any]:
    row = fetch_one(
        """
        SELECT id, object_key, object_type, storage_backend, bucket, object_path,
               original_path, content_hash, byte_size, content_type,
               retention_until, status, metadata, created_at, updated_at
        FROM object_assets
        WHERE id = :asset_id
        """,
        {"asset_id": int(asset_id)},
    )
    if row is None:
        raise LookupError(f"object asset not found: {asset_id}")
    return dict(row)


def _is_object_asset_owner(asset_id: int, user_id: int) -> bool:
    """Check one owner edge through the composite primary key (fail closed)."""
    return (
        fetch_one(
            """
            SELECT 1 AS owned
            FROM object_asset_owners
            WHERE asset_id = :asset_id
              AND user_id = :user_id
            """,
            {"asset_id": int(asset_id), "user_id": int(user_id)},
        )
        is not None
    )


def can_read_object_asset(asset: dict[str, Any], *, actor_user_id: int | None, is_admin: bool = False) -> bool:
    if is_admin:
        return True
    object_type = str(asset.get("object_type") or "")
    if object_type in PUBLIC_OBJECT_TYPES:
        return True
    if actor_user_id is not None and object_type in USER_OWNED_OBJECT_TYPES:
        try:
            asset_id = int(asset["id"])
        except (KeyError, TypeError, ValueError):
            return False
        return _is_object_asset_owner(asset_id, int(actor_user_id))
    return False


def _record_object_access_audit(
    *,
    asset: dict[str, Any] | None,
    asset_id: int,
    actor_user_id: int | None,
    action: str,
    result: str,
    error: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    try:
        execute(
            """
            INSERT INTO object_access_audits (
                asset_id, actor_user_id, action, result, object_type,
                storage_backend, byte_size, error, metadata
            )
            VALUES (
                :asset_id, :actor_user_id, :action, :result, :object_type,
                :storage_backend, :byte_size, :error, CAST(:metadata AS jsonb)
            )
            """,
            {
                "asset_id": asset_id if asset else None,
                "actor_user_id": actor_user_id,
                "action": action,
                "result": result,
                "object_type": asset.get("object_type") if asset else None,
                "storage_backend": asset.get("storage_backend") if asset else None,
                "byte_size": asset.get("byte_size") if asset else None,
                "error": error,
                "metadata": _json_dumps(metadata or {}),
            },
        )
    except Exception:
        return


def _nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _close_stream(stream: Any) -> None:
    close = getattr(stream, "close", None)
    if callable(close):
        try:
            close()
        except BaseException:
            pass


class ManagedObjectStream(Iterator[bytes]):
    """Idempotently close and audit one object-content stream lifecycle."""

    def __init__(
        self,
        source: Iterator[bytes],
        *,
        on_finalize: Callable[[str, str | None], None],
        close_resource: Callable[[], None] | None = None,
    ) -> None:
        self._source = iter(source)
        self._on_finalize = on_finalize
        self._close_resource = close_resource
        self._lock = RLock()
        self._response_managed = False
        self._exhausted = False
        self._finalized = False
        self._source_closed = False
        self._resource_closed = False

    def __iter__(self) -> ManagedObjectStream:
        return self

    def __next__(self) -> bytes:
        with self._lock:
            if self._finalized:
                raise StopIteration
            while True:
                try:
                    chunk = next(self._source)
                except StopIteration:
                    self._exhausted = True
                    if not self._response_managed:
                        self._finalize_locked(completed=True)
                    raise
                except BaseException:
                    self._finalize_locked(completed=False)
                    raise
                if chunk:
                    return chunk

    @property
    def exhausted(self) -> bool:
        with self._lock:
            return self._exhausted

    def manage_by_response(self) -> ManagedObjectStream:
        """Transfer the success decision to the ASGI response lifecycle."""
        with self._lock:
            self._response_managed = True
        return self

    def finalize(self, *, completed: bool | None = None) -> None:
        """Close resources and emit exactly one terminal audit result."""
        with self._lock:
            successful = self._exhausted if completed is None else bool(completed) and self._exhausted
            self._finalize_locked(completed=successful)

    def close(self) -> None:
        self.finalize()

    def _finalize_locked(self, *, completed: bool) -> None:
        if self._finalized:
            return
        self._finalized = True
        if not self._source_closed:
            self._source_closed = True
            _close_stream(self._source)
        if self._close_resource is not None and not self._resource_closed:
            self._resource_closed = True
            try:
                self._close_resource()
            except BaseException:
                pass
        result = "OK" if completed else "ERROR"
        self._on_finalize(
            result,
            None if result == "OK" else STREAM_INTERRUPTED_AUDIT_REASON,
        )


def read_object_asset_content(
    asset_id: int,
    *,
    actor_user_id: int | None = None,
    is_admin: bool = False,
    action: str = "read",
) -> dict[str, Any]:
    asset: dict[str, Any] | None = None
    asset = get_object_asset(asset_id)
    try:
        if str(asset.get("status") or "") != "active":
            raise PermissionError(f"object asset is not active: {asset_id}")
        if not can_read_object_asset(asset, actor_user_id=actor_user_id, is_admin=is_admin):
            raise PermissionError(f"object asset is not visible to current user: {asset_id}")
        backend = str(asset.get("storage_backend") or "").lower()
        expected_size = _nonnegative_int(asset.get("byte_size"))
        content_length: int | None = None
        if backend in {"", "local"}:
            object_path = str(asset.get("object_path") or "")
            path = resolve_project_path(object_path).resolve()
            root = settings.object_storage_local_root.resolve()
            try:
                path.relative_to(root)
            except ValueError as exc:
                raise PermissionError(f"local object path is outside object store: {object_path}") from exc
            if not path.exists() or not path.is_file():
                raise FileNotFoundError(f"local object file not found: {object_path}")
            content_length = int(path.stat().st_size)
            if expected_size is not None and content_length != expected_size:
                raise ObjectIntegrityError(
                    expected_hash=str(asset.get("content_hash") or ""),
                    expected_size=expected_size,
                    actual_hash=None,
                    actual_size=content_length,
                )

            def local_chunks() -> Iterator[bytes]:
                with path.open("rb") as source:
                    while True:
                        chunk = source.read(STREAM_CHUNK_BYTES)
                        if not chunk:
                            return
                        yield chunk

            chunks: Iterator[bytes] = local_chunks()
            close_resource: Callable[[], None] | None = None
        elif backend in {"s3", "minio"}:
            release_slot = _acquire_s3_operation_slot(streaming=True)
            try:
                client = _s3_client(
                    endpoint_url=settings.object_storage_endpoint_url or None,
                    region_name=settings.object_storage_region,
                    access_key=settings.object_storage_access_key or None,
                    secret_key=settings.object_storage_secret_key or None,
                    streaming=True,
                )
                response = client.get_object(
                    Bucket=asset.get("bucket") or settings.object_storage_bucket,
                    Key=asset["object_key"],
                )
                body = response["Body"]
            except BaseException:
                release_slot()
                raise
            content_length = _nonnegative_int(response.get("ContentLength"))
            if content_length is not None and expected_size is not None and content_length != expected_size:
                _close_stream(body)
                release_slot()
                raise ObjectIntegrityError(
                    expected_hash=str(asset.get("content_hash") or ""),
                    expected_size=expected_size,
                    actual_hash=None,
                    actual_size=content_length,
                )

            chunks = iter(body.iter_chunks(chunk_size=STREAM_CHUNK_BYTES))
            def close_remote() -> None:
                try:
                    _close_stream(body)
                finally:
                    release_slot()

            close_resource = close_remote
        else:
            raise ValueError(f"unsupported object storage backend: {backend}")

        def record_stream_result(result: str, error: str | None) -> None:
            _record_object_access_audit(
                asset=asset,
                asset_id=asset_id,
                actor_user_id=actor_user_id,
                action=action,
                result=result,
                error=error,
                metadata={"is_admin": is_admin},
            )

        managed_stream = ManagedObjectStream(
            chunks,
            on_finalize=record_stream_result,
            close_resource=close_resource,
        )

        return {
            "asset": asset,
            "data": managed_stream,
            "content_type": asset.get("content_type") or "application/octet-stream",
            "content_length": content_length,
            "filename": Path(str(asset.get("object_key") or f"object-{asset_id}")).name or f"object-{asset_id}",
        }
    except Exception as exc:
        _record_object_access_audit(
            asset=asset,
            asset_id=asset_id,
            actor_user_id=actor_user_id,
            action=action,
            result="DENIED" if isinstance(exc, PermissionError) else "ERROR",
            error=str(exc)[:500],
            metadata={"is_admin": is_admin},
        )
        raise


def list_object_assets(
    *,
    object_type: str | None = None,
    storage_backend: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    where: list[str] = []
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 500))}
    if object_type:
        where.append("object_type = :object_type")
        params["object_type"] = object_type
    if storage_backend:
        where.append("storage_backend = :storage_backend")
        params["storage_backend"] = storage_backend
    if status:
        where.append("status = :status")
        params["status"] = status
    if q:
        where.append(
            """
            (
                object_key ILIKE '%' || :q || '%'
                OR object_path ILIKE '%' || :q || '%'
                OR COALESCE(original_path, '') ILIKE '%' || :q || '%'
                OR COALESCE(metadata::text, '') ILIKE '%' || :q || '%'
            )
            """
        )
        params["q"] = q
    sql = """
        SELECT id, object_key, object_type, storage_backend, bucket, object_path,
               original_path, content_hash, byte_size, content_type,
               retention_until, status, metadata, created_at, updated_at
        FROM object_assets
    """
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY updated_at DESC, id DESC LIMIT :limit"
    with session_scope() as session:
        rows = [dict(row) for row in session.execute(text(sql), params).mappings().all()]
        summary_rows = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT object_type, storage_backend, status,
                           COUNT(*) AS count,
                           COALESCE(SUM(byte_size), 0) AS byte_size
                    FROM object_assets
                    GROUP BY object_type, storage_backend, status
                    ORDER BY object_type, storage_backend, status
                    """
                )
            ).mappings().all()
        ]
    return {
        "items": rows,
        "limit": params["limit"],
        "filters": {
            "object_type": object_type,
            "storage_backend": storage_backend,
            "status": status,
            "q": q,
        },
        "summary": summary_rows,
    }


def list_news_object_refs(
    *,
    news_id: int | None = None,
    object_type: str | None = None,
    status: str | None = None,
    q: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    where: list[str] = []
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 500))}
    if news_id is not None:
        where.append("(r.news_id = :news_id OR a.legacy_news_id = :news_id)")
        params["news_id"] = news_id
    if object_type:
        where.append("r.object_type = :object_type")
        params["object_type"] = object_type
    if status:
        where.append("r.status = :status")
        params["status"] = status
    if q:
        where.append(
            """
            (
                a.title ILIKE '%' || :q || '%'
                OR a.source ILIKE '%' || :q || '%'
                OR r.object_path ILIKE '%' || :q || '%'
                OR COALESCE(r.metadata::text, '') ILIKE '%' || :q || '%'
                OR COALESCE(oa.object_key, '') ILIKE '%' || :q || '%'
            )
            """
        )
        params["q"] = q
    sql = """
        SELECT
            r.id, r.news_id, a.legacy_news_id, a.title AS news_title,
            a.source AS news_source, r.asset_id, r.object_type,
            r.storage_backend, r.object_path, r.content_hash, r.byte_size,
            r.retention_until, r.status, r.metadata, r.created_at, r.updated_at,
            oa.object_key, oa.bucket, oa.content_type, oa.status AS asset_status
        FROM news_object_refs r
        JOIN news_articles a ON a.id = r.news_id
        LEFT JOIN object_assets oa ON oa.id = r.asset_id
    """
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY r.updated_at DESC, r.id DESC LIMIT :limit"
    rows = fetch_all(sql, params)
    return {
        "items": rows,
        "limit": params["limit"],
        "filters": {
            "news_id": news_id,
            "object_type": object_type,
            "status": status,
            "q": q,
        },
    }


def list_visible_news_object_refs(
    *,
    news_id: int,
    limit: int = 20,
) -> dict[str, Any]:
    items_by_news = list_visible_news_object_refs_for_news_ids([int(news_id)], per_news_limit=limit)
    items = items_by_news.get(int(news_id), [])
    return {
        "items": items,
        "limit": max(1, min(int(limit), 100)),
        "filters": {"news_id": news_id, "visible_only": True},
        "visible_object_types": sorted(PUBLIC_OBJECT_TYPES),
        "visible_ref_types": sorted(PUBLIC_NEWS_REF_TYPES),
    }


def list_visible_news_object_refs_for_news_ids(
    news_ids: list[int],
    *,
    per_news_limit: int = 6,
) -> dict[int, list[dict[str, Any]]]:
    normalized_ids = sorted({int(news_id) for news_id in news_ids if news_id is not None})
    if not normalized_ids:
        return {}
    params = {
        "news_ids": normalized_ids,
        "ref_types": sorted(PUBLIC_NEWS_REF_TYPES),
        "asset_types": sorted(PUBLIC_OBJECT_TYPES),
    }
    # EVIDENCE-REFS-UNION(2026-07-16):原形 (r.news_id=ANY(…) OR a.legacy_news_id=ANY(…))
    # 跨两表列的 OR 杀索引 → 双 ~69 万行 Parallel Seq Scan+temp 51k 块(/news 热态 359ms 主罪)。
    # 拆两条索引路径 UNION ALL:径A r.news_id(uq_news_object_refs_news_type_path·news_id 打头)
    # /径B a.legacy_news_id(uq_news_articles_legacy·=ANY 严格算子蕴含 IS NOT NULL 可证)——
    # 两径索引建表时已在·无需补迁移。等价:OR ⟺ 径A∪径B(其余过滤两径同带);双命中行
    # UNION ALL 出两份 → DISTINCT ON (id)(主键·同行必同)留一份=旧单份;外层排序与旧逐字同
    # (id DESC 唯一兜底=全序·逐行同序)。
    sql = """
        SELECT * FROM (
            SELECT DISTINCT ON (u.id) u.*
            FROM (
                SELECT
                    r.id, r.news_id, a.legacy_news_id, a.title AS news_title,
                    a.source AS news_source, r.asset_id, r.object_type,
                    r.storage_backend, r.object_path, r.content_hash, r.byte_size,
                    r.retention_until, r.status, r.metadata, r.created_at, r.updated_at,
                    oa.object_key, oa.bucket, oa.content_type, oa.status AS asset_status,
                    oa.object_type AS asset_object_type
                FROM news_object_refs r
                JOIN news_articles a ON a.id = r.news_id
                JOIN object_assets oa ON oa.id = r.asset_id
                WHERE r.news_id = ANY(:news_ids)
                  AND r.object_type = ANY(:ref_types)
                  AND oa.object_type = ANY(:asset_types)
                  AND r.status = 'active'
                  AND oa.status = 'active'
                UNION ALL
                SELECT
                    r.id, r.news_id, a.legacy_news_id, a.title AS news_title,
                    a.source AS news_source, r.asset_id, r.object_type,
                    r.storage_backend, r.object_path, r.content_hash, r.byte_size,
                    r.retention_until, r.status, r.metadata, r.created_at, r.updated_at,
                    oa.object_key, oa.bucket, oa.content_type, oa.status AS asset_status,
                    oa.object_type AS asset_object_type
                FROM news_object_refs r
                JOIN news_articles a ON a.id = r.news_id
                JOIN object_assets oa ON oa.id = r.asset_id
                WHERE a.legacy_news_id = ANY(:news_ids)
                  AND r.object_type = ANY(:ref_types)
                  AND oa.object_type = ANY(:asset_types)
                  AND r.status = 'active'
                  AND oa.status = 'active'
            ) u
            ORDER BY u.id
        ) dedup
        ORDER BY news_id, updated_at DESC, id DESC
    """
    by_news: dict[int, list[dict[str, Any]]] = {news_id: [] for news_id in normalized_ids}
    limit = max(1, min(int(per_news_limit), 20))
    rows = fetch_all(sql, params)
    for row in rows:
        keys = [int(row["news_id"])]
        if row.get("legacy_news_id") is not None:
            keys.append(int(row["legacy_news_id"]))
        for key in keys:
            if key in by_news and len(by_news[key]) < limit:
                by_news[key].append(row)
    return by_news


def list_object_access_audits(
    *,
    asset_id: int | None = None,
    actor_user_id: int | None = None,
    result: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    where: list[str] = []
    params: dict[str, Any] = {"limit": max(1, min(int(limit), 500))}
    if asset_id is not None:
        where.append("asset_id = :asset_id")
        params["asset_id"] = int(asset_id)
    if actor_user_id is not None:
        where.append("actor_user_id = :actor_user_id")
        params["actor_user_id"] = int(actor_user_id)
    if result:
        where.append("result = :result")
        params["result"] = result
    sql = """
        SELECT id, asset_id, actor_user_id, action, result, object_type,
               storage_backend, byte_size, error, metadata, created_at
        FROM object_access_audits
    """
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT :limit"
    rows = fetch_all(sql, params)
    return {
        "items": rows,
        "limit": params["limit"],
        "filters": {
            "asset_id": asset_id,
            "actor_user_id": actor_user_id,
            "result": result,
        },
    }
