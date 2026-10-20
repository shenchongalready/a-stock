from __future__ import annotations

import sys
import types
import uuid

import pytest
from sqlalchemy import text

from src.config.settings import settings
from src.infrastructure.postgres import postgres_health, session_scope
from src.services.ops.auth_service import _password_hash
from src.services.ops.backup_service import backup_database, export_table_csv
from src.services.providers.object_storage_service import (
    _s3_client,
    can_read_object_asset,
    list_object_access_audits,
    object_storage_runtime_status,
    read_object_asset_content,
    store_bytes,
)
from src.services.report.report_service import save_report


pytestmark = pytest.mark.slow


@pytest.fixture()
def object_workspace(tmp_path, monkeypatch):
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")
    marker = f"db002e_obj_{uuid.uuid4().hex[:10]}"
    monkeypatch.setattr(settings, "object_storage_backend", "local")
    monkeypatch.setattr(settings, "object_storage_local_root", tmp_path / "objects")
    with session_scope() as session:
        user_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO app_users (username, display_name, email, role, status, password_hash, password_changed_at)
                    VALUES (:username, :username, :email, 'USER', 'ACTIVE', :password_hash, now())
                    RETURNING id
                    """
                ),
                {
                    "username": marker,
                    "email": f"{marker}@example.test",
                    "password_hash": _password_hash("Test003Pass1"),
                },
            ).scalar_one()
        )
        other_user_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO app_users (username, display_name, email, role, status, password_hash, password_changed_at)
                    VALUES (:username, :username, :email, 'USER', 'ACTIVE', :password_hash, now())
                    RETURNING id
                    """
                ),
                {
                    "username": f"{marker}_other",
                    "email": f"{marker}_other@example.test",
                    "password_hash": _password_hash("Test003Pass1"),
                },
            ).scalar_one()
        )
    try:
        yield {"marker": marker, "user_id": user_id, "other_user_id": other_user_id, "root": tmp_path / "objects"}
    finally:
        with session_scope() as session:
            session.execute(
                text(
                    """
                    DELETE FROM object_access_audits
                    WHERE actor_user_id IN (:user_id, :other_user_id)
                       OR asset_id IN (
                           SELECT id FROM object_assets
                           WHERE metadata->>'test_marker' = :marker
                              OR metadata->>'label' = :marker
                              OR metadata->>'report_type' LIKE 'db002e_obj_%'
                       )
                    """
                ),
                {"user_id": user_id, "other_user_id": other_user_id, "marker": marker},
            )
            session.execute(text("DELETE FROM reports WHERE report_type = :marker"), {"marker": marker})
            session.execute(text("DELETE FROM report_documents WHERE user_id = :user_id"), {"user_id": user_id})
            session.execute(text("DELETE FROM object_assets WHERE metadata->>'test_marker' = :marker"), {"marker": marker})
            session.execute(text("DELETE FROM object_assets WHERE metadata->>'label' = :marker"), {"marker": marker})
            session.execute(text("DELETE FROM object_assets WHERE metadata->>'report_type' LIKE 'db002e_obj_%'"))
            session.execute(
                text("DELETE FROM object_assets WHERE object_type = 'postgres_table_csv' AND metadata->>'table' = 'app_users'")
            )
            session.execute(
                text(
                    """
                    DELETE FROM auth_audit_logs
                    WHERE actor_user_id IN (:user_id, :other_user_id)
                       OR target_user_id IN (:user_id, :other_user_id)
                    """
                ),
                {"user_id": user_id, "other_user_id": other_user_id},
            )
            session.execute(text("DELETE FROM app_users WHERE id IN (:user_id, :other_user_id)"), {"user_id": user_id, "other_user_id": other_user_id})


def test_db002e_report_files_are_registered_as_object_assets(object_workspace) -> None:
    marker = object_workspace["marker"]
    report = save_report(
        report_type=marker,
        title=f"{marker} report",
        content_markdown=f"# {marker}\n\nobject test",
        user_id=object_workspace["user_id"],
        directory="pytest",
        filename_hint=marker,
        status="READY",
        write_html=True,
    )

    assert len(report["object_assets"]) == 2
    assert {asset["object_type"] for asset in report["object_assets"]} == {"report_markdown", "report_html"}
    assert all(asset["storage_backend"] == "local" for asset in report["object_assets"])

    with session_scope() as session:
        rows = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT object_type, original_path, object_path
                    FROM object_assets
                    WHERE metadata->>'legacy_report_id' = :report_id
                    ORDER BY object_type
                    """
                ),
                {"report_id": str(report["id"])},
            ).mappings().all()
        ]
    assert {row["object_type"] for row in rows} == {"report_html", "report_markdown"}
    assert all(str(row["original_path"]).startswith("reports/pytest/") for row in rows)


def test_db002e_backup_manifest_and_csv_are_registered_as_object_assets(object_workspace) -> None:
    marker = object_workspace["marker"]
    manifest = backup_database(label=marker)
    csv_export = export_table_csv("app_users")

    assert manifest["object_asset"]["object_type"] == "postgres_backup_manifest"
    assert manifest["object_asset"]["storage_backend"] == "local"
    assert csv_export["object_asset"]["object_type"] == "postgres_table_csv"
    assert csv_export["object_asset"]["storage_backend"] == "local"

    with session_scope() as session:
        manifest_count = int(
            session.execute(
                text("SELECT COUNT(*) FROM object_assets WHERE metadata->>'label' = :marker"),
                {"marker": marker},
            ).scalar_one()
        )
        csv_count = int(
            session.execute(
                text("SELECT COUNT(*) FROM object_assets WHERE metadata->>'source' = 'backup_service' AND object_type = 'postgres_table_csv'")
            ).scalar_one()
        )
    assert manifest_count >= 1
    assert csv_count >= 1


def test_db002e_minio_backend_puts_object_and_registers_asset(object_workspace, monkeypatch) -> None:
    _s3_client.cache_clear()
    calls: list[dict[str, object]] = []
    client_calls: list[dict[str, object]] = []

    class FakeClient:
        def put_object(self, **kwargs):
            calls.append(kwargs)

    def fake_client(*args, **kwargs):
        client_calls.append({"args": args, "kwargs": kwargs})
        return FakeClient()

    fake_boto3 = types.SimpleNamespace(client=fake_client)
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    monkeypatch.setattr(settings, "object_storage_backend", "minio")
    monkeypatch.setattr(settings, "object_storage_bucket", "pytest-bucket")
    monkeypatch.setattr(settings, "object_storage_endpoint_url", "http://127.0.0.1:9000")
    monkeypatch.setattr(settings, "object_storage_access_key", "pytest-access")
    monkeypatch.setattr(settings, "object_storage_secret_key", "pytest-secret")

    asset = store_bytes(
        b"hello minio",
        object_type="pytest_minio",
        filename="hello.txt",
        content_type="text/plain",
        metadata={"test_marker": object_workspace["marker"]},
    )

    assert calls
    assert calls[0]["Bucket"] == "pytest-bucket"
    assert calls[0]["Body"] == b"hello minio"
    assert client_calls
    assert client_calls[0]["kwargs"]["config"].max_pool_connections == 64
    assert asset["storage_backend"] == "minio"
    assert str(asset["object_path"]).startswith("s3://pytest-bucket/pytest_minio/")


def test_db002e_object_storage_status_redacts_credentials(object_workspace, monkeypatch) -> None:
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "object_storage_backend", "minio")
    monkeypatch.setattr(settings, "object_storage_bucket", "pytest-bucket")
    monkeypatch.setattr(settings, "object_storage_endpoint_url", "http://127.0.0.1:9000")
    monkeypatch.setattr(settings, "object_storage_access_key", "a_stock_minio")
    monkeypatch.setattr(settings, "object_storage_secret_key", "a_stock_minio_dev_password")

    status = object_storage_runtime_status()
    serialized = str(status)

    assert status["access_key_configured"] is True
    assert status["secret_key_configured"] is True
    assert status["credentials_redacted"] is True
    assert status["status"] == "ready_with_warnings"
    assert "a_stock_minio_dev_password" not in serialized
    assert "OBJECT_STORAGE_SECRET_KEY appears to use a development value" in status["warnings"]


def test_db002e_object_access_permissions_and_audits(object_workspace) -> None:
    marker = object_workspace["marker"]
    owned = store_bytes(
        b"# owned report",
        object_type="report_markdown",
        filename="owned.md",
        content_type="text/markdown",
        metadata={"test_marker": marker, "user_id": object_workspace["user_id"]},
        owner_user_id=object_workspace["user_id"],
    )
    other = store_bytes(
        b"# other report",
        object_type="report_markdown",
        filename="other.md",
        content_type="text/markdown",
        metadata={"test_marker": marker, "user_id": object_workspace["other_user_id"]},
        owner_user_id=object_workspace["other_user_id"],
    )
    public_snapshot = store_bytes(
        b"<html><body>snapshot</body></html>",
        object_type="web_snapshot_html",
        filename="snapshot.html",
        content_type="text/html; charset=utf-8",
        metadata={"test_marker": marker},
    )
    raw_json = store_bytes(
        b'{"raw": true}',
        object_type="raw_news_json",
        filename="raw.json",
        content_type="application/json",
        metadata={"test_marker": marker},
    )

    assert can_read_object_asset(owned, actor_user_id=object_workspace["user_id"])
    assert not can_read_object_asset(other, actor_user_id=object_workspace["user_id"])
    assert can_read_object_asset(public_snapshot, actor_user_id=object_workspace["user_id"])
    assert not can_read_object_asset(raw_json, actor_user_id=object_workspace["user_id"])
    assert can_read_object_asset(raw_json, actor_user_id=object_workspace["user_id"], is_admin=True)

    owned_content = read_object_asset_content(
        int(owned["id"]),
        actor_user_id=object_workspace["user_id"],
        is_admin=False,
        action="preview",
    )
    public_content = read_object_asset_content(
        int(public_snapshot["id"]),
        actor_user_id=object_workspace["user_id"],
        is_admin=False,
        action="preview",
    )
    assert b"".join(owned_content["data"]) == b"# owned report"
    assert public_content["content_type"].startswith("text/html")

    with pytest.raises(PermissionError):
        read_object_asset_content(
            int(other["id"]),
            actor_user_id=object_workspace["user_id"],
            is_admin=False,
            action="preview",
        )
    with pytest.raises(PermissionError):
        read_object_asset_content(
            int(raw_json["id"]),
            actor_user_id=object_workspace["user_id"],
            is_admin=False,
            action="preview",
        )

    admin_content = read_object_asset_content(
        int(raw_json["id"]),
        actor_user_id=object_workspace["user_id"],
        is_admin=True,
        action="download",
    )
    assert b"".join(admin_content["data"]) == b'{"raw": true}'

    audits = list_object_access_audits(actor_user_id=object_workspace["user_id"], limit=20)
    results = [row["result"] for row in audits["items"] if row["asset_id"] in {owned["id"], other["id"], public_snapshot["id"], raw_json["id"]}]
    assert "OK" in results
    assert "DENIED" in results
