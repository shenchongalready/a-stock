"""Cross-process PDF resource coordination and isolated bounded parsing."""

from __future__ import annotations

import hashlib
import logging
import multiprocessing
import os
import re
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from src.config.settings import settings
from src.infrastructure.cache import _redis_client, cache_key, get_json, set_json
from src.infrastructure.success_singleflight_cache import load_success_singleflight
from src.utils.bounded_io import stream_file_hash


logger = logging.getLogger(__name__)
PDF_PARSE_FAILURE_TTL_SECONDS = 24 * 60 * 60
_PDF_PARSE_SEMAPHORE = threading.BoundedSemaphore(max(1, int(settings.pdf_parse_max_concurrency)))


class PdfProcessingError(RuntimeError):
    """Safe public boundary for an isolated PDF processing failure."""


class PdfParserUnavailable(PdfProcessingError):
    pass


class PdfParseFailureCached(PdfProcessingError):
    pass


class PdfParseTimeout(PdfProcessingError):
    pass


class _ChildParseFailure(RuntimeError):
    def __init__(self, kind: str, diagnostic: str) -> None:
        super().__init__(kind)
        self.kind = kind
        self.diagnostic = diagnostic


def load_pdf_resource_singleflight(
    provider: str,
    resource_identity: str,
    stage: str,
    producer: Callable[[], Any],
) -> Any:
    """Run one successful download/archive stage per provider resource."""
    return load_success_singleflight(
        pdf_resource_cache_key(provider, resource_identity, stage),
        producer,
        ttl_seconds=max(1, int(settings.pdf_resource_success_ttl_seconds)),
        lock_ttl_seconds=max(1, int(settings.pdf_singleflight_lock_ttl_seconds)),
    )


def pdf_resource_cache_key(provider: str, resource_identity: str, stage: str) -> str:
    identity_hash = hashlib.sha256(str(resource_identity).encode("utf-8")).hexdigest()
    return cache_key("pdf_resource_success_v1", provider, stage, identity_hash)


def invalidate_pdf_resource_cache(provider: str, resource_identity: str, stage: str) -> None:
    client = _redis_client()
    if client is None:
        return
    try:
        client.delete(pdf_resource_cache_key(provider, resource_identity, stage))
    except Exception:  # noqa: BLE001 - Redis remains an optional coordination plane.
        return


def parse_pdf_isolated(
    path: str | Path,
    *,
    max_pages: int,
    max_chars: int,
    content_hash: str | None = None,
) -> dict[str, Any]:
    """Parse a PDF in a short-lived process, caching only complete results."""
    pdf_path = Path(path).resolve()
    digest = content_hash or stream_file_hash(pdf_path)[0]
    failure_key = pdf_parse_failure_key(digest)
    if get_json(failure_key).hit:
        raise PdfParseFailureCached("PDF parsing is temporarily unavailable")

    bounded_pages = max(1, min(int(max_pages), int(settings.pdf_parse_max_document_pages)))
    requested_chars = int(max_chars)
    bounded_chars = min(
        requested_chars if requested_chars > 0 else int(settings.pdf_parse_max_chars),
        int(settings.pdf_parse_max_chars),
    )
    success_key = cache_key(
        "pdf_parse_success_v1",
        digest,
        bounded_pages,
        bounded_chars,
        int(settings.pdf_parse_max_document_pages),
    )

    def producer() -> dict[str, Any]:
        # A contender may have entered before the previous owner published its
        # negative result; recheck under the single-flight lease.
        if get_json(failure_key).hit:
            raise PdfParseFailureCached("PDF parsing is temporarily unavailable")
        try:
            result = _run_pdf_subprocess(
                pdf_path,
                max_pages=bounded_pages,
                max_chars=bounded_chars,
            )
        except _ChildParseFailure as exc:
            logger.error(
                "isolated PDF parse failed content_hash=%s kind=%s diagnostic=%s",
                digest,
                exc.kind,
                exc.diagnostic,
            )
            _cache_parse_failure(failure_key, reason=exc.kind)
            if exc.kind == "parser_unavailable":
                raise PdfParserUnavailable("PDF parser is unavailable") from None
            raise PdfProcessingError("PDF parsing failed") from None
        except PdfParseTimeout:
            logger.error("isolated PDF parse timed out content_hash=%s", digest)
            _cache_parse_failure(failure_key, reason="timeout")
            raise
        for diagnostic in result.pop("_diagnostics", []):
            logger.warning(
                "isolated PDF page extraction warning content_hash=%s diagnostic=%s",
                digest,
                diagnostic,
            )
        return result

    return load_success_singleflight(
        success_key,
        producer,
        ttl_seconds=max(1, int(settings.pdf_parse_success_ttl_seconds)),
        lock_ttl_seconds=max(1, int(settings.pdf_singleflight_lock_ttl_seconds)),
    )


def pdf_parse_failure_key(content_hash: str) -> str:
    return f"pdf-parse-failure:v1:{content_hash}"


def _cache_parse_failure(key: str, *, reason: str) -> None:
    set_json(
        key,
        {
            "failed": True,
            "reason": str(reason),
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
        ttl_seconds=PDF_PARSE_FAILURE_TTL_SECONDS,
    )


def _run_pdf_subprocess(path: Path, *, max_pages: int, max_chars: int) -> dict[str, Any]:
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(
        target=_pdf_parse_child,
        args=(
            send,
            str(path),
            int(max_pages),
            int(max_chars),
            int(settings.pdf_parse_max_document_pages),
            int(settings.pdf_parse_memory_limit_bytes),
        ),
        name="bounded-pdf-parser",
        daemon=False,
    )
    acquired = False
    started = False
    send_closed = False
    try:
        _PDF_PARSE_SEMAPHORE.acquire()
        acquired = True
        process.start()
        started = True
        send.close()
        send_closed = True
        payload = _wait_for_parser_result(
            receive,
            process,
            timeout_seconds=float(settings.pdf_parse_timeout_seconds),
            memory_limit_bytes=int(settings.pdf_parse_memory_limit_bytes),
        )
        if not isinstance(payload, dict) or not payload.get("ok"):
            failure = payload if isinstance(payload, dict) else {}
            raise _ChildParseFailure(
                str(failure.get("kind") or "parse_failed"),
                str(failure.get("diagnostic") or "parser process returned an invalid failure payload"),
            )
        peak_rss = int(payload.get("peak_rss_bytes") or 0)
        if peak_rss > int(settings.pdf_parse_memory_limit_bytes):
            raise _ChildParseFailure(
                "memory_limit",
                f"parser peak RSS {peak_rss} exceeded limit {int(settings.pdf_parse_memory_limit_bytes)}",
            )
        result = payload.get("result")
        if not isinstance(result, dict):
            raise _ChildParseFailure("invalid_result", "parser process returned a non-object result")
        diagnostics = payload.get("diagnostics")
        if isinstance(diagnostics, list):
            result["_diagnostics"] = [str(item) for item in diagnostics]
        return result
    finally:
        if not send_closed:
            try:
                send.close()
            except OSError:
                pass
        if started:
            if process.is_alive():
                process.terminate()
            process.join(timeout=2.0)
            if process.is_alive():
                process.kill()
                process.join(timeout=2.0)
            close_process = getattr(process, "close", None)
            if not process.is_alive() and callable(close_process):
                close_process()
        receive.close()
        if acquired:
            _PDF_PARSE_SEMAPHORE.release()


def _pdf_parse_child(
    connection: Any,
    raw_path: str,
    max_pages: int,
    max_chars: int,
    max_document_pages: int,
    memory_limit_bytes: int,
) -> None:
    try:
        _set_process_memory_limit(memory_limit_bytes)
        try:
            from pypdf import PdfReader  # type: ignore
        except Exception:
            connection.send(
                {
                    "ok": False,
                    "kind": "parser_unavailable",
                    "diagnostic": traceback.format_exc(),
                }
            )
            return

        reader = PdfReader(raw_path)
        page_count = len(reader.pages)
        if page_count > max_document_pages:
            raise ValueError(f"PDF page count {page_count} exceeds limit {max_document_pages}")
        chunks: list[str] = []
        diagnostics: list[str] = []
        warnings: list[str] = []
        parsed_pages = 0
        for idx, page in enumerate(reader.pages[:max_pages]):
            try:
                chunks.append(page.extract_text() or "")
            except Exception:
                diagnostics.append(f"page={idx + 1} traceback={traceback.format_exc()}")
                warnings.append(f"page {idx + 1} extract failed")
            parsed_pages += 1
        text = _normalize_pdf_text("\n".join(chunks))
        if len(text) > max_chars:
            text = text[:max_chars]
            warnings.append(f"text truncated to {max_chars} chars")
        connection.send(
            {
                "ok": True,
                "peak_rss_bytes": _peak_rss_bytes(),
                "result": {
                    "parser": "pypdf",
                    "parser_available": True,
                    "text": text,
                    "page_count": page_count,
                    "parsed_pages": parsed_pages,
                    "warnings": warnings,
                },
                "diagnostics": diagnostics,
            }
        )
    except BaseException:
        try:
            connection.send(
                {
                    "ok": False,
                    "kind": "parse_failed",
                    "diagnostic": traceback.format_exc(),
                }
            )
        except BaseException:
            pass
    finally:
        connection.close()


def _normalize_pdf_text(text: str) -> str:
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _set_process_memory_limit(memory_limit_bytes: int) -> None:
    import resource

    if sys.platform == "darwin":
        # macOS exposes RLIMIT_AS but rejects finite values; the parent libproc
        # watchdog and child-reported peak RSS enforce the same budget.
        return
    limit = max(64 * 1024 * 1024, int(memory_limit_bytes))
    _current_soft, current_hard = resource.getrlimit(resource.RLIMIT_AS)
    hard = limit if current_hard < 0 else min(limit, current_hard)
    soft = min(limit, hard)
    resource.setrlimit(resource.RLIMIT_AS, (soft, hard))


def _wait_for_parser_result(
    receive: Any,
    process: Any,
    *,
    timeout_seconds: float,
    memory_limit_bytes: int,
) -> Any:
    deadline = time.monotonic() + max(0.001, float(timeout_seconds))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise PdfParseTimeout("PDF parsing timed out")
        if receive.poll(min(0.05, remaining)):
            try:
                return receive.recv()
            except EOFError as exc:
                raise _ChildParseFailure(
                    "worker_exited",
                    f"parser process exited without result; exit_code={process.exitcode}",
                ) from exc
        rss_bytes = _process_rss_bytes(int(process.pid))
        if rss_bytes is not None and rss_bytes > int(memory_limit_bytes):
            raise _ChildParseFailure(
                "memory_limit",
                f"parser RSS {rss_bytes} exceeded limit {int(memory_limit_bytes)}",
            )
        if not process.is_alive():
            raise _ChildParseFailure(
                "worker_exited",
                f"parser process exited without result; exit_code={process.exitcode}",
            )


def _process_rss_bytes(pid: int) -> int | None:
    if pid <= 0:
        return None
    if sys.platform.startswith("linux"):
        try:
            fields = Path(f"/proc/{pid}/statm").read_text(encoding="ascii").split()
            return int(fields[1]) * int(os.sysconf("SC_PAGE_SIZE"))
        except (OSError, IndexError, ValueError):
            return None
    if sys.platform == "darwin":
        return _darwin_process_rss_bytes(pid)
    return None


def _darwin_process_rss_bytes(pid: int) -> int | None:
    try:
        import ctypes

        class ProcTaskInfo(ctypes.Structure):
            _fields_ = [
                ("pti_virtual_size", ctypes.c_uint64),
                ("pti_resident_size", ctypes.c_uint64),
                ("pti_total_user", ctypes.c_uint64),
                ("pti_total_system", ctypes.c_uint64),
                ("pti_threads_user", ctypes.c_uint64),
                ("pti_threads_system", ctypes.c_uint64),
                ("pti_policy", ctypes.c_int32),
                ("pti_faults", ctypes.c_int32),
                ("pti_pageins", ctypes.c_int32),
                ("pti_cow_faults", ctypes.c_int32),
                ("pti_messages_sent", ctypes.c_int32),
                ("pti_messages_received", ctypes.c_int32),
                ("pti_syscalls_mach", ctypes.c_int32),
                ("pti_syscalls_unix", ctypes.c_int32),
                ("pti_csw", ctypes.c_int32),
                ("pti_threadnum", ctypes.c_int32),
                ("pti_numrunning", ctypes.c_int32),
                ("pti_priority", ctypes.c_int32),
            ]

        libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        libproc.proc_pidinfo.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint64,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        libproc.proc_pidinfo.restype = ctypes.c_int
        info = ProcTaskInfo()
        written = libproc.proc_pidinfo(pid, 4, 0, ctypes.byref(info), ctypes.sizeof(info))
        return int(info.pti_resident_size) if written == ctypes.sizeof(info) else None
    except (OSError, ValueError):
        return None


def _peak_rss_bytes() -> int:
    import resource

    peak = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return peak if sys.platform == "darwin" else peak * 1024
