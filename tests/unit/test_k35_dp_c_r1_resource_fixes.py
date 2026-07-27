from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from src.services.ops import announcement_parser_service as announcement
from src.services.providers import cninfo_client_service as cninfo
from src.services.providers import eastmoney_research_service as research
from src.services.providers.pdf_processing_service import PdfParserUnavailable, PdfProcessingError


def _parsed(text: str = "parsed") -> dict[str, Any]:
    return {
        "parser": "pypdf",
        "parser_available": True,
        "text": text,
        "page_count": 1,
        "parsed_pages": 1,
        "warnings": [],
    }


def _research_candidate(
    monkeypatch: pytest.MonkeyPatch,
    path: Path,
    order: list[str],
    *,
    created: bool,
) -> None:
    path.write_bytes(b"%PDF candidate")

    def download(_info_code: str, **kwargs: Any) -> str:
        order.append("download")
        state = kwargs["_candidate_state"]
        state.update(
            {
                "created": created,
                "cached": not created,
                "path": str(path),
                "resource_identity": "research-resource",
                "pdf_url": "https://example.test/research.pdf",
            }
        )
        return str(path)

    monkeypatch.setattr(research, "_download_research_pdf_candidate", download)
    monkeypatch.setattr(research, "invalidate_pdf_resource_cache", lambda *_args: order.append("invalidate"))


def _announcement_candidate(
    monkeypatch: pytest.MonkeyPatch,
    path: Path,
    order: list[str],
    *,
    created: bool,
) -> None:
    path.write_bytes(b"%PDF candidate")

    def download(_url: str, **kwargs: Any) -> str:
        order.append("download")
        state = kwargs["_candidate_state"]
        state.update(
            {
                "created": created,
                "cached": not created,
                "path": str(path),
                "resource_identity": "announcement-resource",
                "pdf_url": "https://example.test/A1.pdf",
            }
        )
        return str(path)

    monkeypatch.setattr(announcement, "download_cninfo_pdf", download)
    monkeypatch.setattr(announcement, "invalidate_pdf_resource_cache", lambda *_args: order.append("invalidate"))


def test_eastmoney_parses_before_archive_and_keeps_success_shape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    candidate = tmp_path / "research.pdf"
    _research_candidate(monkeypatch, candidate, order, created=True)
    monkeypatch.setattr(
        research,
        "parse_pdf_isolated",
        lambda *_args, **_kwargs: order.append("parse") or _parsed("research"),
    )

    def singleflight(_provider: str, _identity: str, stage: str, producer: Any) -> Any:
        order.append(stage)
        return producer()

    monkeypatch.setattr(research, "load_pdf_resource_singleflight", singleflight)
    monkeypatch.setattr(
        research,
        "store_file",
        lambda *_args, **_kwargs: order.append("store") or {"id": 1},
    )

    result = research.extract_research_pdf_text("R1", require_archive=True)

    assert order == ["download", "parse", "archive", "store"]
    assert result == {"info_code": "R1", "path": str(candidate), **_parsed("research")}
    assert candidate.exists()


@pytest.mark.parametrize(
    ("error", "returns_status"),
    [
        (PdfParserUnavailable("unavailable"), True),
        (PdfProcessingError("truncated"), False),
        (KeyboardInterrupt(), False),
    ],
    ids=["parser-unavailable", "bad-pdf", "cancelled"],
)
def test_eastmoney_parse_failures_publish_nothing_and_clean_only_owned_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: BaseException,
    returns_status: bool,
) -> None:
    for created in (True, False):
        order: list[str] = []
        candidate = tmp_path / f"research-{created}.pdf"
        _research_candidate(monkeypatch, candidate, order, created=created)
        monkeypatch.setattr(
            research,
            "parse_pdf_isolated",
            lambda *_args, _error=error, **_kwargs: (_ for _ in ()).throw(_error),
        )
        monkeypatch.setattr(
            research,
            "store_file",
            lambda *_args, **_kwargs: pytest.fail("parse failure must precede object publication"),
        )
        if returns_status:
            result = research.extract_research_pdf_text("R1")
            assert result["parser_available"] is False
        else:
            with pytest.raises(type(error)):
                research.extract_research_pdf_text("R1")
        assert candidate.exists() is (not created)
        assert ("invalidate" in order) is created


def test_eastmoney_archive_failure_cleans_new_candidate_but_preserves_preexisting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for created in (True, False):
        order: list[str] = []
        candidate = tmp_path / f"archive-{created}.pdf"
        _research_candidate(monkeypatch, candidate, order, created=created)
        monkeypatch.setattr(research, "parse_pdf_isolated", lambda *_args, **_kwargs: _parsed())
        monkeypatch.setattr(
            research,
            "load_pdf_resource_singleflight",
            lambda _provider, _identity, _stage, producer: producer(),
        )
        monkeypatch.setattr(
            research,
            "store_file",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("archive failed")),
        )
        with pytest.raises(RuntimeError, match="archive failed"):
            research.extract_research_pdf_text("R1", require_archive=True)
        assert candidate.exists() is (not created)


def test_cninfo_download_reports_exact_candidate_ownership(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    downloads = 0

    def fake_download(_client: Any, _url: str, target: str | Path, **_kwargs: Any) -> None:
        nonlocal downloads
        downloads += 1
        Path(target).write_bytes(b"%PDF" + b"x" * 2048)

    monkeypatch.setattr(cninfo, "download_to_file", fake_download)
    monkeypatch.setattr(
        cninfo,
        "load_pdf_resource_singleflight",
        lambda _provider, _identity, _stage, producer: producer(),
    )

    first_state: dict[str, Any] = {}
    path = cninfo.download_cninfo_pdf(
        "https://example.test/A1.pdf",
        announcement_id="A1",
        dest_dir=tmp_path,
        _candidate_state=first_state,
    )
    second_state: dict[str, Any] = {}
    reused = cninfo.download_cninfo_pdf(
        "https://example.test/A1.pdf",
        announcement_id="A1",
        dest_dir=tmp_path,
        _candidate_state=second_state,
    )

    assert path == reused
    assert downloads == 1
    assert first_state["created"] is True
    assert second_state["created"] is False


def test_cninfo_parses_before_object_and_ref_publication(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    candidate = tmp_path / "announcement.pdf"
    _announcement_candidate(monkeypatch, candidate, order, created=True)
    monkeypatch.setattr(
        announcement,
        "parse_pdf_isolated",
        lambda *_args, **_kwargs: order.append("parse") or _parsed("announcement"),
    )

    def singleflight(_provider: str, _identity: str, stage: str, producer: Any) -> Any:
        order.append(stage)
        return producer()

    monkeypatch.setattr(announcement, "load_pdf_resource_singleflight", singleflight)
    monkeypatch.setattr(
        announcement,
        "store_file",
        lambda *_args, **_kwargs: order.append("store")
        or {
            "id": 5,
            "object_path": "objects/A1.pdf",
            "storage_backend": "local",
            "content_hash": "abc",
            "byte_size": 12,
        },
    )
    monkeypatch.setattr(
        announcement,
        "register_news_object_ref",
        lambda **_kwargs: order.append("ref") or {"id": 6},
    )

    result = announcement._extract_pdf_body(
        {"id": 7, "announcement_id": "A1", "url": "https://example.test/A1.pdf"}
    )

    assert order == ["download", "parse", "archive", "store", "news_ref", "ref"]
    assert result["status"] == "parsed"
    assert result["text"] == "announcement"
    assert candidate.exists()


@pytest.mark.parametrize("created", [True, False], ids=["owned", "preexisting"])
def test_cninfo_parse_and_archive_failures_leave_no_new_half_products(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    created: bool,
) -> None:
    order: list[str] = []
    candidate = tmp_path / f"announcement-{created}.pdf"
    _announcement_candidate(monkeypatch, candidate, order, created=created)
    published: list[str] = []
    monkeypatch.setattr(
        announcement,
        "parse_pdf_isolated",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PdfProcessingError("bad-xref")),
    )
    monkeypatch.setattr(
        announcement,
        "store_file",
        lambda *_args, **_kwargs: published.append("asset") or {"id": 5},
    )
    monkeypatch.setattr(
        announcement,
        "register_news_object_ref",
        lambda **_kwargs: published.append("ref") or {"id": 6},
    )

    result = announcement._extract_pdf_body(
        {"id": 7, "announcement_id": "A1", "url": "https://example.test/A1.pdf"}
    )

    assert result["status"] == "parse_failed"
    assert published == []
    assert candidate.exists() is (not created)

    candidate.write_bytes(b"%PDF candidate")
    monkeypatch.setattr(announcement, "parse_pdf_isolated", lambda *_args, **_kwargs: _parsed())
    monkeypatch.setattr(
        announcement,
        "load_pdf_resource_singleflight",
        lambda _provider, _identity, _stage, producer: producer(),
    )
    monkeypatch.setattr(
        announcement,
        "store_file",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("archive failed")),
    )
    archived = announcement._extract_pdf_body(
        {"id": 7, "announcement_id": "A1", "url": "https://example.test/A1.pdf"}
    )
    assert archived["status"] == "parsed"
    assert published == []
    assert candidate.exists() is (not created)
