"""CA5-P0-01: report paths and content-addressed object ownership are tenant-safe."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from src.services.providers import object_storage_service as object_service
from src.services.report import report_service


pytestmark = pytest.mark.unit


class _OneResult:
    def __init__(self, row: dict[str, Any]):
        self._row = row

    def mappings(self) -> _OneResult:
        return self

    def one(self) -> dict[str, Any]:
        return self._row


class _ReportSession:
    def __init__(self, *, fail_update: bool = False):
        self.fail_update = fail_update
        self.next_report_id = 1
        self.next_document_id = 100
        self.reports: dict[int, dict[str, Any]] = {}
        self.insert_sql = ""
        self.insert_params: dict[str, Any] = {}
        self.update_sql = ""

    def execute(self, statement: Any, params: dict[str, Any]) -> _OneResult:
        sql = str(statement)
        if "INSERT INTO reports" in sql:
            self.insert_sql = sql
            self.insert_params = dict(params)
            report_id = self.next_report_id
            self.next_report_id += 1
            row = dict(params)
            row.update({"id": report_id, "generated_at": "2026-07-18T10:00:00+08:00"})
            self.reports[report_id] = row
            return _OneResult(dict(row))
        if "UPDATE reports" in sql:
            self.update_sql = sql
            if self.fail_update:
                raise RuntimeError("simulated database update failure")
            row = self.reports[int(params["report_id"])]
            row["file_path"] = params["file_path"]
            return _OneResult(dict(row))
        if "INSERT INTO report_documents" in sql:
            document_id = self.next_document_id
            self.next_document_id += 1
            return _OneResult({"id": document_id})
        raise AssertionError(f"unexpected SQL: {sql}")


def _install_report_session(monkeypatch: pytest.MonkeyPatch, session: _ReportSession) -> None:
    @contextmanager
    def fake_session_scope():
        yield session

    monkeypatch.setattr(report_service, "session_scope", fake_session_scope)
    monkeypatch.setattr(report_service, "_register_report_objects", lambda **_kwargs: [])

    from src.services import action_queue_producers

    monkeypatch.setattr(action_queue_producers, "produce_report_done", lambda _record: None)


def test_same_filename_two_users_get_isolated_atomic_report_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _ReportSession()
    _install_report_session(monkeypatch, session)
    monkeypatch.setattr(report_service, "REPORTS_ROOT", tmp_path / "reports")

    first = report_service.save_report(
        report_type="weekly",
        title="same title",
        content_markdown="# user one",
        user_id=101,
        directory="same-second",
        filename_hint="20260718_100000_same",
        write_html=True,
    )
    second = report_service.save_report(
        report_type="weekly",
        title="same title",
        content_markdown="# user two",
        user_id=202,
        directory="same-second",
        filename_hint="20260718_100000_same",
        write_html=True,
    )
    system = report_service.save_report(
        report_type="weekly",
        title="same title",
        content_markdown="# system",
        user_id=None,
        directory="same-second",
        filename_hint="20260718_100000_same",
        write_html=True,
    )

    first_path = Path(str(first["file_path"]))
    second_path = Path(str(second["file_path"]))
    system_path = Path(str(system["file_path"]))
    assert first_path != second_path
    assert "/u101/r1/" in first_path.as_posix()
    assert "/u202/r2/" in second_path.as_posix()
    assert "/system/r3/" in system_path.as_posix()
    assert first_path.read_text(encoding="utf-8") == "# user one"
    assert second_path.read_text(encoding="utf-8") == "# user two"
    first_html = first_path.with_suffix(".html").read_text(encoding="utf-8")
    second_html = second_path.with_suffix(".html").read_text(encoding="utf-8")
    assert "# user one" in first_html
    assert "# user two" not in first_html
    assert "# user two" in second_html
    assert "# user one" not in second_html
    assert not list((tmp_path / "reports").rglob("*.tmp"))
    assert session.reports[1]["file_path"] == first["file_path"]
    assert session.reports[2]["file_path"] == second["file_path"]
    assert session.reports[3]["file_path"] == system["file_path"]
    assert session.insert_params["file_path"] is None
    assert "user_id IS NOT DISTINCT FROM :user_id" in session.update_sql


def test_report_write_failure_cleans_only_new_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _ReportSession(fail_update=True)
    _install_report_session(monkeypatch, session)
    monkeypatch.setattr(report_service, "REPORTS_ROOT", tmp_path / "reports")
    unrelated = tmp_path / "reports" / "keep.md"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("keep", encoding="utf-8")

    with pytest.raises(RuntimeError, match="simulated database update failure"):
        report_service.save_report(
            report_type="weekly",
            title="will fail",
            content_markdown="# transient",
            user_id=101,
            filename_hint="will-fail",
            write_html=True,
        )

    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not list((tmp_path / "reports").rglob("will-fail.*"))
    assert not list((tmp_path / "reports").rglob("*.tmp"))


def test_report_commit_failure_after_yield_cleans_only_this_call_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _ReportSession()
    monkeypatch.setattr(report_service, "REPORTS_ROOT", tmp_path / "reports")
    unrelated = tmp_path / "reports" / "weekly" / "unrelated.md"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text("keep", encoding="utf-8")

    @contextmanager
    def commit_failing_session_scope():
        yield session
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(report_service, "session_scope", commit_failing_session_scope)
    monkeypatch.setattr(report_service, "_register_report_objects", lambda **_kwargs: [])

    with pytest.raises(RuntimeError, match="simulated commit failure"):
        report_service.save_report(
            report_type="weekly",
            title="commit failure",
            content_markdown="# transient",
            user_id=101,
            filename_hint="commit-failure",
            write_html=True,
        )

    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not list((tmp_path / "reports").rglob("commit-failure.*"))
    assert not list((tmp_path / "reports").rglob("*.tmp"))


def test_report_file_fsync_failure_leaves_no_temp_or_final_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _ReportSession()
    _install_report_session(monkeypatch, session)
    monkeypatch.setattr(report_service, "REPORTS_ROOT", tmp_path / "reports")

    def fail_fsync(_fd: int) -> None:
        raise OSError("simulated fsync failure")

    monkeypatch.setattr(report_service.os, "fsync", fail_fsync)

    with pytest.raises(OSError, match="simulated fsync failure"):
        report_service.save_report(
            report_type="weekly",
            title="fsync failure",
            content_markdown="# transient",
            user_id=101,
            filename_hint="fsync-failure",
            write_html=True,
        )

    assert not list((tmp_path / "reports").rglob("fsync-failure.*"))
    assert not list((tmp_path / "reports").rglob("*.tmp"))


def test_report_write_refuses_to_overwrite_unexpected_existing_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = _ReportSession()
    _install_report_session(monkeypatch, session)
    monkeypatch.setattr(report_service, "REPORTS_ROOT", tmp_path / "reports")
    target = tmp_path / "reports" / "weekly" / "u101" / "r1" / "existing.md"
    target.parent.mkdir(parents=True)
    target.write_text("preexisting", encoding="utf-8")

    with pytest.raises(FileExistsError, match="already exists"):
        report_service.save_report(
            report_type="weekly",
            title="existing",
            content_markdown="# must not overwrite",
            user_id=101,
            filename_hint="existing",
            write_html=False,
        )

    assert target.read_text(encoding="utf-8") == "preexisting"


def test_report_object_registration_passes_owner_in_same_registration_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    md_path = tmp_path / "r.md"
    html_path = tmp_path / "r.html"
    md_path.write_text("markdown", encoding="utf-8")
    html_path.write_text("html", encoding="utf-8")
    calls: list[dict[str, Any]] = []

    def fake_store_file(path: Path, **kwargs: Any) -> dict[str, Any]:
        calls.append({"path": path, **kwargs})
        return {"id": len(calls), "object_type": kwargs["object_type"]}

    monkeypatch.setattr(report_service, "store_file", fake_store_file)
    assets = report_service._register_report_objects(
        record={"id": 88},
        md_path=md_path,
        html_path=html_path,
        report_type="weekly",
        user_id=77,
        account_id=None,
    )

    assert len(assets) == 2
    assert {call["owner_user_id"] for call in calls} == {77}


class _ObjectSession:
    def __init__(self):
        self.asset: dict[str, Any] | None = None
        self.owners: set[tuple[int, int]] = set()
        self.object_upsert_sql = ""

    def execute(self, statement: Any, params: dict[str, Any]) -> _OneResult:
        sql = str(statement)
        if "INSERT INTO object_assets" in sql:
            self.object_upsert_sql = sql
            if self.asset is None:
                self.asset = {
                    "id": 501,
                    "object_key": params["object_key"],
                    "object_type": params["object_type"],
                    "metadata": json.loads(params["metadata"]),
                }
            return _OneResult(dict(self.asset))
        if "INSERT INTO object_asset_owners" in sql:
            self.owners.add((int(params["asset_id"]), int(params["user_id"])))
            return _OneResult({})
        raise AssertionError(f"unexpected SQL: {sql}")


def _register_private_asset(owner_user_id: int, metadata_user_id: int) -> dict[str, Any]:
    return object_service.register_object_asset(
        object_key="report_markdown/ab/abc.md",
        object_type="report_markdown",
        object_path="objects/report_markdown/ab/abc.md",
        original_path=f"reports/u{owner_user_id}/report.md",
        content_hash="abc",
        byte_size=12,
        content_type="text/markdown",
        storage_backend="local",
        metadata={"user_id": metadata_user_id},
        owner_user_id=owner_user_id,
    )


def test_same_content_asset_has_two_idempotent_owners_and_owner_lookup_is_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _ObjectSession()

    @contextmanager
    def fake_session_scope():
        yield session

    monkeypatch.setattr(object_service, "session_scope", fake_session_scope)
    first = _register_private_asset(7, 7)
    second = _register_private_asset(8, 8)
    _register_private_asset(7, 7)

    assert first["id"] == second["id"] == 501
    assert session.owners == {(501, 7), (501, 8)}
    assert "EXCLUDED.metadata - 'user_id'" in session.object_upsert_sql
    assert session.asset is not None
    assert session.asset["metadata"]["user_id"] == 7

    owner_queries: list[str] = []

    def fake_fetch_one(sql: str, params: dict[str, Any]) -> dict[str, int] | None:
        owner_queries.append(sql)
        return {"owned": 1} if (int(params["asset_id"]), int(params["user_id"])) in session.owners else None

    monkeypatch.setattr(object_service, "fetch_one", fake_fetch_one)
    asset = {"id": 501, "object_type": "report_markdown", "metadata": {"user_id": 999}}
    assert object_service.can_read_object_asset(asset, actor_user_id=7)
    assert object_service.can_read_object_asset(asset, actor_user_id=8)
    assert not object_service.can_read_object_asset(asset, actor_user_id=9)
    assert not object_service.can_read_object_asset(asset, actor_user_id=None)
    assert not object_service.can_read_object_asset({"id": 502, "object_type": "report_markdown"}, actor_user_id=7)
    assert object_service.can_read_object_asset({"id": 999, "object_type": "announcement_pdf"}, actor_user_id=9)
    assert object_service.can_read_object_asset(
        {"id": 999, "object_type": "raw_news_json"}, actor_user_id=9, is_admin=True
    )

    object_path = tmp_path / "shared-report.md"
    object_path.write_bytes(b"shared report")
    readable_asset = {
        **asset,
        "object_key": "report_markdown/ab/abc.md",
        "status": "active",
        "storage_backend": "local",
        "object_path": str(object_path),
    }
    monkeypatch.setattr(object_service.settings, "object_storage_local_root", tmp_path)
    monkeypatch.setattr(object_service, "get_object_asset", lambda _asset_id: readable_asset)
    monkeypatch.setattr(object_service, "_record_object_access_audit", lambda **_kwargs: None)
    assert b"".join(object_service.read_object_asset_content(501, actor_user_id=7)["data"]) == b"shared report"
    assert b"".join(object_service.read_object_asset_content(501, actor_user_id=8)["data"]) == b"shared report"
    with pytest.raises(PermissionError, match="not visible"):
        object_service.read_object_asset_content(501, actor_user_id=9)

    assert owner_queries
    assert all("FROM object_asset_owners" in sql for sql in owner_queries)
    assert all("metadata" not in sql for sql in owner_queries)


def test_private_content_without_owner_is_denied_before_storage_read(monkeypatch: pytest.MonkeyPatch) -> None:
    asset = {
        "id": 701,
        "object_type": "report_html",
        "status": "active",
        "storage_backend": "local",
        "object_path": "must-not-be-read.html",
    }
    monkeypatch.setattr(object_service, "get_object_asset", lambda _asset_id: asset)
    monkeypatch.setattr(object_service, "_is_object_asset_owner", lambda _asset_id, _user_id: False)
    monkeypatch.setattr(object_service, "_record_object_access_audit", lambda **_kwargs: None)

    with pytest.raises(PermissionError, match="not visible"):
        object_service.read_object_asset_content(701, actor_user_id=7)


def test_public_and_admin_content_reads_keep_existing_visibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    object_path = tmp_path / "shared.bin"
    object_path.write_bytes(b"shared")
    monkeypatch.setattr(object_service.settings, "object_storage_local_root", tmp_path)
    monkeypatch.setattr(object_service, "_record_object_access_audit", lambda **_kwargs: None)
    monkeypatch.setattr(
        object_service,
        "_is_object_asset_owner",
        lambda *_args: pytest.fail("public/admin reads must not query private ownership"),
    )

    public_asset = {
        "id": 801,
        "object_key": "web_snapshot_html/shared.bin",
        "object_type": "web_snapshot_html",
        "status": "active",
        "storage_backend": "local",
        "object_path": str(object_path),
    }
    monkeypatch.setattr(object_service, "get_object_asset", lambda _asset_id: public_asset)
    assert b"".join(object_service.read_object_asset_content(801, actor_user_id=None)["data"]) == b"shared"

    internal_asset = {**public_asset, "id": 802, "object_type": "raw_news_json"}
    monkeypatch.setattr(object_service, "get_object_asset", lambda _asset_id: internal_asset)
    assert b"".join(object_service.read_object_asset_content(802, actor_user_id=7, is_admin=True)["data"]) == b"shared"


def test_migration_103_multi_owner_shape_backfill_and_lossy_guard() -> None:
    source = Path("alembic/versions/20260718_103_object_asset_owners.py").read_text(encoding="utf-8")

    assert 'revision: str = "20260718_103"' in source
    assert 'down_revision: str | None = "20260716_102"' in source
    assert '"object_asset_owners"' in source
    assert 'sa.PrimaryKeyConstraint("asset_id", "user_id"' in source
    assert source.count('ondelete="CASCADE"') == 2
    assert '["object_assets.id"]' in source
    assert '["app_users.id"]' in source
    assert '"idx_object_asset_owners_user_id"' in source
    assert '["user_id"]' in source
    assert "JOIN app_users AS u" in source
    assert "metadata->>'user_id'" in source
    assert "'^[0-9]+$'" in source
    assert "ON CONFLICT (asset_id, user_id) DO NOTHING" in source
    assert "ANALYZE object_asset_owners" in source
    assert "downgrade LOSSY" in source
    assert '"""LOSSY: a multi-owner set cannot be restored to one metadata.user_id."""' in source
    assert 'os.environ.get("ALLOW_LOSSY_DOWNGRADE_103") != "1"' in source
