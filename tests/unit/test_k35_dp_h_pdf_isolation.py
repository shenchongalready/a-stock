from __future__ import annotations

import copy
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfWriter

from src.infrastructure import success_singleflight_cache as singleflight
from src.infrastructure.cache import CacheRead
from src.services.ops import announcement_parser_service as announcement
from src.services.providers import eastmoney_research_service as research
from src.services.providers import pdf_processing_service as pdf
from src.config.settings import Settings


@dataclass
class _Lock:
    backend: "_CacheBackend"
    key: str
    owner: str
    acquired: bool
    ttl_seconds: int
    degraded: bool = False

    def release(self) -> bool:
        with self.backend.mutex:
            if self.backend.lock_owner(self.key) != self.owner:
                return False
            self.backend.locks.pop(self.key, None)
            return True


class _CacheBackend:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}
        self.locks: dict[str, tuple[str, float]] = {}
        self.sequence = 0
        self.mutex = threading.RLock()

    def get_json(self, key: str) -> CacheRead:
        with self.mutex:
            if key not in self.values:
                return CacheRead(hit=False)
            return CacheRead(hit=True, value=copy.deepcopy(self.values[key]))

    def set_json(self, key: str, value: Any, *, ttl_seconds: int) -> bool:
        assert ttl_seconds > 0
        with self.mutex:
            self.values[key] = copy.deepcopy(value)
        return True

    def acquire(self, _provider: str, scope: str, *, ttl_seconds: int) -> _Lock:
        key = f"lock:{scope}"
        with self.mutex:
            self.sequence += 1
            owner = f"owner-{self.sequence}"
            if self.lock_owner(key) is not None:
                return _Lock(self, key, owner, acquired=False, ttl_seconds=ttl_seconds)
            self.locks[key] = (owner, time.monotonic() + ttl_seconds)
            return _Lock(self, key, owner, acquired=True, ttl_seconds=ttl_seconds)

    def get(self, key: str) -> str | None:
        with self.mutex:
            return self.lock_owner(key)

    def eval(self, _script: str, key_count: int, *args: Any) -> int:
        with self.mutex:
            if key_count == 1:
                lock_key, owner, ttl_seconds = args
                if self.lock_owner(lock_key) != owner:
                    return 0
                self.locks[lock_key] = (owner, time.monotonic() + int(ttl_seconds))
                return 1
            if key_count == 2:
                lock_key, cache_key, owner, _ttl_seconds, payload = args
                if self.lock_owner(lock_key) != owner:
                    return 0
                self.values[cache_key] = json.loads(payload)
                return 1
            raise AssertionError(f"unexpected eval key_count={key_count}")

    def delete(self, key: str) -> int:
        with self.mutex:
            return int(self.values.pop(key, None) is not None)

    def lock_owner(self, key: str) -> str | None:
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
        monkeypatch.setattr(pdf, "get_json", self.get_json)
        monkeypatch.setattr(pdf, "set_json", self.set_json)
        monkeypatch.setattr(pdf, "_redis_client", lambda: self)


@pytest.fixture
def cache_backend(monkeypatch: pytest.MonkeyPatch) -> _CacheBackend:
    backend = _CacheBackend()
    backend.install(monkeypatch)
    return backend


def _blank_pdf(path: Path, *, pages: int = 1) -> None:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=72, height=72)
    with path.open("wb") as output:
        writer.write(output)


def test_five_backends_share_download_archive_and_hash_parse(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cache_backend: _CacheBackend,
) -> None:
    del cache_backend
    pdf_path = tmp_path / "shared.pdf"
    pdf_path.write_bytes(b"%PDF shared fixture")
    counts = {"download": 0, "archive": 0, "parse": 0}
    counts_lock = threading.Lock()

    def stage(name: str, value: dict[str, Any]) -> dict[str, Any]:
        with counts_lock:
            counts[name] += 1
        time.sleep(0.04)
        return value

    def fake_parse(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return stage(
            "parse",
            {
                "parser": "pypdf",
                "parser_available": True,
                "text": "shared",
                "page_count": 1,
                "parsed_pages": 1,
                "warnings": [],
            },
        )

    monkeypatch.setattr(pdf, "_run_pdf_subprocess", fake_parse)

    def pipeline() -> tuple[Any, Any, Any]:
        downloaded = pdf.load_pdf_resource_singleflight(
            "cninfo",
            "announcement-7",
            "download",
            lambda: stage("download", {"path": str(pdf_path)}),
        )
        archived = pdf.load_pdf_resource_singleflight(
            "cninfo",
            "announcement-7",
            "archive",
            lambda: stage("archive", {"asset_id": 9}),
        )
        parsed = pdf.parse_pdf_isolated(pdf_path, max_pages=8, max_chars=25_000)
        return downloaded, archived, parsed

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = [future.result() for future in [pool.submit(pipeline) for _ in range(5)]]

    assert counts == {"download": 1, "archive": 1, "parse": 1}
    assert all(result == results[0] for result in results)


def test_parse_success_reuses_content_hash_across_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cache_backend: _CacheBackend,
) -> None:
    del cache_backend
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    first.write_bytes(b"%PDF same content")
    second.write_bytes(b"%PDF same content")
    calls = 0

    def parse(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {
            "parser": "pypdf",
            "parser_available": True,
            "text": "fixture",
            "page_count": 1,
            "parsed_pages": 1,
            "warnings": [],
        }

    monkeypatch.setattr(pdf, "_run_pdf_subprocess", parse)

    assert pdf.parse_pdf_isolated(first, max_pages=8, max_chars=1000) == pdf.parse_pdf_isolated(
        second,
        max_pages=8,
        max_chars=1000,
    )
    assert calls == 1


def test_bad_hash_negative_cache_is_exact_fast_and_does_not_leak_raw_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cache_backend: _CacheBackend,
    caplog: pytest.LogCaptureFixture,
) -> None:
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF broken")
    digest = pdf.stream_file_hash(bad)[0]
    raw = "Traceback /Users/private/report.pdf SELECT token='secret'"
    calls = 0

    def fail(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        raise pdf._ChildParseFailure("parse_failed", raw)

    monkeypatch.setattr(pdf, "_run_pdf_subprocess", fail)
    with pytest.raises(pdf.PdfProcessingError) as first:
        pdf.parse_pdf_isolated(bad, max_pages=8, max_chars=1000)
    started = time.perf_counter()
    with pytest.raises(pdf.PdfParseFailureCached) as second:
        pdf.parse_pdf_isolated(bad, max_pages=8, max_chars=1000)
    elapsed = time.perf_counter() - started

    assert str(first.value) == "PDF parsing failed"
    assert raw not in str(first.value)
    assert raw not in str(second.value)
    assert raw in caplog.text
    assert calls == 1
    assert elapsed < 0.1
    assert pdf.pdf_parse_failure_key(digest) == f"pdf-parse-failure:v1:{digest}"
    assert pdf.pdf_parse_failure_key(digest) in cache_backend.values


def test_redis_unavailable_fails_open_without_caching_or_faking_success(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = tmp_path / "fixture.pdf"
    fixture.write_bytes(b"%PDF fail-open")
    monkeypatch.setattr(pdf, "get_json", lambda _key: CacheRead(hit=False, error="redis unavailable"))
    monkeypatch.setattr(pdf, "set_json", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(singleflight, "cache_get_json", lambda _key: CacheRead(hit=False))
    monkeypatch.setattr(singleflight, "_redis_client", lambda: None)
    calls = 0

    def parse(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        return {"text": "fresh", "page_count": 1, "parsed_pages": 1, "warnings": []}

    monkeypatch.setattr(pdf, "_run_pdf_subprocess", parse)

    assert pdf.parse_pdf_isolated(fixture, max_pages=1, max_chars=10)["text"] == "fresh"
    assert pdf.parse_pdf_isolated(fixture, max_pages=1, max_chars=10)["text"] == "fresh"
    assert calls == 2


def test_actual_parser_process_returns_and_enforces_document_page_cap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = tmp_path / "two-pages.pdf"
    _blank_pdf(fixture, pages=2)
    monkeypatch.setattr(pdf, "get_json", lambda _key: CacheRead(hit=False))
    monkeypatch.setattr(pdf, "set_json", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(pdf, "load_success_singleflight", lambda _key, producer, **_kwargs: producer())

    parsed = pdf.parse_pdf_isolated(fixture, max_pages=1, max_chars=1000)
    assert parsed["page_count"] == 2
    assert parsed["parsed_pages"] == 1
    assert parsed["text"] == ""

    monkeypatch.setattr(pdf.settings, "pdf_parse_max_document_pages", 1)
    with pytest.raises(pdf.PdfProcessingError, match="PDF parsing failed"):
        pdf.parse_pdf_isolated(fixture, max_pages=1, max_chars=1000)


@pytest.mark.parametrize("mode", ["timeout", "cancel", "memory"])
def test_timeout_and_cancellation_reap_parser_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    fixture = tmp_path / "fixture.pdf"
    fixture.write_bytes(b"%PDF fixture")
    state = {"started": 0, "terminated": 0, "killed": 0, "joins": 0, "closed": 0}

    class Connection:
        def poll(self, _timeout: float) -> bool:
            if mode == "cancel":
                raise KeyboardInterrupt
            return False

        def close(self) -> None:
            state["closed"] += 1

    class Send(Connection):
        pass

    class Process:
        def __init__(self, **_kwargs: Any) -> None:
            self.alive = False
            self.pid = 123
            self.exitcode = None

        def start(self) -> None:
            self.alive = True
            state["started"] += 1

        def is_alive(self) -> bool:
            return self.alive

        def terminate(self) -> None:
            state["terminated"] += 1
            self.alive = False

        def kill(self) -> None:
            state["killed"] += 1
            self.alive = False

        def join(self, *, timeout: float) -> None:
            assert timeout == 2.0
            state["joins"] += 1

        def close(self) -> None:
            state["closed"] += 1

    class Context:
        def Pipe(self, *, duplex: bool) -> tuple[Connection, Send]:
            assert duplex is False
            return Connection(), Send()

        def Process(self, **kwargs: Any) -> Process:
            return Process(**kwargs)

    monkeypatch.setattr(pdf.multiprocessing, "get_context", lambda _name: Context())
    monkeypatch.setattr(pdf.settings, "pdf_parse_timeout_seconds", 0.01)
    monkeypatch.setattr(
        pdf,
        "_process_rss_bytes",
        lambda _pid: int(pdf.settings.pdf_parse_memory_limit_bytes) + 1 if mode == "memory" else None,
    )

    expected = (
        KeyboardInterrupt
        if mode == "cancel"
        else pdf._ChildParseFailure
        if mode == "memory"
        else pdf.PdfParseTimeout
    )
    with pytest.raises(expected):
        pdf._run_pdf_subprocess(fixture, max_pages=1, max_chars=10)

    assert state["started"] == 1
    assert state["terminated"] == 1
    assert state["killed"] == 0
    assert state["joins"] == 1
    assert state["closed"] == 3


def test_research_and_announcement_adapters_keep_existing_shapes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = tmp_path / "fixture.pdf"
    fixture.write_bytes(b"%PDF fixture")
    monkeypatch.setattr(research, "_download_research_pdf_candidate", lambda *_args, **_kwargs: str(fixture))
    monkeypatch.setattr(
        research,
        "parse_pdf_isolated",
        lambda *_args, **_kwargs: {
            "parser": "pypdf",
            "parser_available": True,
            "text": "research",
            "page_count": 2,
            "parsed_pages": 2,
            "warnings": [],
        },
    )
    extracted = research.extract_research_pdf_text("INFO")
    assert extracted == {
        "info_code": "INFO",
        "path": str(fixture),
        "parser": "pypdf",
        "parser_available": True,
        "text": "research",
        "page_count": 2,
        "parsed_pages": 2,
        "warnings": [],
    }

    monkeypatch.setattr(announcement, "download_cninfo_pdf", lambda *_args, **_kwargs: str(fixture))
    monkeypatch.setattr(
        announcement,
        "load_pdf_resource_singleflight",
        lambda _provider, _identity, _stage, producer: producer(),
    )
    monkeypatch.setattr(
        announcement,
        "store_file",
        lambda *_args, **_kwargs: {
            "id": 5,
            "object_path": "objects/fixture.pdf",
            "storage_backend": "local",
            "content_hash": "abc",
            "byte_size": 12,
        },
    )
    monkeypatch.setattr(announcement, "register_news_object_ref", lambda **_kwargs: {"id": 6})
    monkeypatch.setattr(
        announcement,
        "parse_pdf_isolated",
        lambda *_args, **_kwargs: {
            "parser": "pypdf",
            "parser_available": True,
            "text": "announcement",
            "page_count": 3,
            "parsed_pages": 3,
            "warnings": [],
        },
    )
    result = announcement._extract_pdf_body(
        {"id": 7, "announcement_id": "A7", "url": "https://example.test/A7.pdf"}
    )
    assert result == {
        "status": "parsed",
        "pdf_url": "https://example.test/A7.pdf",
        "path": str(fixture),
        "parser": "pypdf",
        "parser_available": True,
        "text": "announcement",
        "page_count": 3,
        "parsed_pages": 3,
        "warnings": [],
    }


def test_parse_failure_adapter_is_safe_and_raw_diagnostics_stay_internal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = tmp_path / "fixture.pdf"
    fixture.write_bytes(b"%PDF fixture")
    monkeypatch.setattr(announcement, "download_cninfo_pdf", lambda *_args, **_kwargs: str(fixture))
    monkeypatch.setattr(
        announcement,
        "load_pdf_resource_singleflight",
        lambda _provider, _identity, _stage, producer: producer(),
    )
    monkeypatch.setattr(announcement, "store_file", lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("archive")))
    monkeypatch.setattr(
        announcement,
        "parse_pdf_isolated",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(pdf.PdfProcessingError("PDF parsing failed")),
    )

    result = announcement._extract_pdf_body(
        {"id": 7, "announcement_id": "A7", "url": "https://example.test/A7.pdf"}
    )

    assert result["status"] == "parse_failed"
    assert result["error"] == "PDF parsing failed"
    assert "archive" not in json.dumps(result)


def test_pdf_isolation_source_and_resource_defaults_are_hard_bounded() -> None:
    helper_source = Path("src/services/providers/pdf_processing_service.py").read_text(encoding="utf-8")
    research_source = Path("src/services/providers/eastmoney_research_service.py").read_text(encoding="utf-8")
    announcement_source = Path("src/services/ops/announcement_parser_service.py").read_text(encoding="utf-8")
    defaults = Settings()

    assert "PdfReader" not in research_source
    assert "PdfReader" not in announcement_source
    assert "multiprocessing.get_context(\"spawn\")" in helper_source
    assert "resource.RLIMIT_AS" in helper_source
    assert 'Path(f"/proc/{pid}/statm")' in helper_source
    assert 'ctypes.CDLL("/usr/lib/libproc.dylib"' in helper_source
    assert '"peak_rss_bytes": _peak_rss_bytes()' in helper_source
    assert "process.terminate()" in helper_source
    assert "process.kill()" in helper_source
    assert "process.join" in helper_source
    assert 'return f"pdf-parse-failure:v1:{content_hash}"' in helper_source
    assert pdf.PDF_PARSE_FAILURE_TTL_SECONDS == 24 * 60 * 60
    assert defaults.pdf_download_max_bytes == 20 * 1024 * 1024
    assert defaults.pdf_parse_timeout_seconds == 30
    assert defaults.pdf_parse_max_document_pages == 200
    assert defaults.pdf_parse_max_chars == 100_000
    assert defaults.pdf_parse_memory_limit_bytes == 512 * 1024 * 1024
    assert defaults.pdf_parse_max_concurrency == 2
