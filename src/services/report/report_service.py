from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from src.config.settings import project_relative_path, resolve_project_path
from src.infrastructure.postgres import fetch_one, session_scope
from src.services.providers.object_storage_service import store_file
from sqlalchemy import text

logger = logging.getLogger(__name__)


REPORTS_ROOT = resolve_project_path("reports")
REPORT_DIRS = ["premarket", "intraday", "postmarket", "weekly", "stock", "review", "notifications"]
# RETRACTED(2026-07-10·B1 传播报告处置前置):退役报告——全读面排除(surfacing 硬门·钉子1)
REPORT_STATUSES = {"DRAFT", "READY", "SENT", "ARCHIVED", "FAILED", "RETRACTED"}


def ensure_report_dirs() -> list[str]:
    """初始化所有报告子目录，返回路径列表。"""
    REPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    for sub in REPORT_DIRS:
        path = REPORTS_ROOT / sub
        path.mkdir(parents=True, exist_ok=True)
        created.append(project_relative_path(path))
    return created


def _safe_filename(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-.]+", "_", text)
    return cleaned.strip("_") or "report"


def _report_output_paths(
    *,
    folder: Path,
    report_id: int,
    user_id: int | None,
    safe_filename: str,
    write_html: bool,
) -> tuple[Path, Path | None]:
    """Build collision-free paths scoped by report owner and durable report id."""
    owner_scope = f"u{int(user_id)}" if user_id is not None else "system"
    report_folder = folder / owner_scope / f"r{int(report_id)}"
    md_path = report_folder / f"{safe_filename}.md"
    html_path = report_folder / f"{safe_filename}.html" if write_html else None
    return md_path, html_path


def _atomic_write_text(path: Path, content: str) -> None:
    """Write one report artifact through a same-directory temp file + replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        # A fresh report id must never have an existing artifact.  Refuse to
        # overwrite an unexpected file so failure cleanup cannot delete it.
        raise FileExistsError(f"report artifact path already exists: {path}")
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                logger.warning("failed to clean report temp file path=%s", temp_path, exc_info=True)


def _markdown_to_html(markdown: str, title: str) -> str:
    """极简 Markdown 转 HTML 包装，方便邮件等渠道使用。

    不引入第三方库，仅做基础转换：保留段落、用 <pre> 包裹代码块。
    """
    from html import escape

    body = escape(markdown)
    body = body.replace("\n", "<br>\n")
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{escape(title)}</title>"
        "<style>body{font-family:Helvetica,Arial,sans-serif;max-width:880px;margin:24px auto;padding:0 16px;color:#222}"
        "pre{font-family:Consolas,Monaco,monospace;white-space:pre-wrap}"
        "</style></head><body>"
        f"<h1>{escape(title)}</h1>"
        f"<pre>{body}</pre>"
        "</body></html>"
    )


def find_existing_report_by_business_key(
    *,
    report_type: str,
    subject_ts_code: str | None,
    trade_date: str,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
) -> dict[str, Any] | None:
    """Return an existing same-day report before expensive generation work starts."""
    row = fetch_one(
        """
        SELECT r.*, d.id AS report_document_id
        FROM reports r
        LEFT JOIN report_documents d ON d.legacy_report_id = r.id
        WHERE r.report_type = :report_type
          AND r.subject_ts_code IS NOT DISTINCT FROM :subject_ts_code
          AND CAST(r.generated_at AS date) = CAST(:trade_date AS date)
          AND r.user_id IS NOT DISTINCT FROM :user_id
          AND r.account_id IS NOT DISTINCT FROM :account_id
          AND r.portfolio_id IS NOT DISTINCT FROM :portfolio_id
          AND r.status NOT IN ('FAILED', 'RETRACTED')  -- RETRACTED 不占业务键(退役后可重生成)
        ORDER BY r.id DESC
        LIMIT 1
        """,
        {
            "report_type": report_type,
            "subject_ts_code": subject_ts_code,
            "trade_date": trade_date,
            "user_id": user_id,
            "account_id": account_id,
            "portfolio_id": portfolio_id,
        },
    )
    return row


def save_report(
    *,
    report_type: str,
    title: str,
    content_markdown: str,
    family_id: int | None = None,
    user_id: int | None = None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    directory: str | None = None,
    filename_hint: str | None = None,
    status: str = "DRAFT",
    write_html: bool = True,
    subject_ts_code: str | None = None,
    sections: list[dict[str, Any]] | None = None,
    citations: list[dict[str, Any]] | None = None,
    confidence: float | None = None,
    model: str | None = None,
    audit_id: str | None = None,
    external_audit_id: str | None = None,
    missing_sections: list[str] | None = None,
) -> dict[str, Any]:
    """Atomically persist a report ledger, artifacts, and its user document."""
    folder = REPORTS_ROOT / (directory or report_type)
    safe = _safe_filename(filename_hint or title)
    md_path: Path
    html_path: Path | None = None
    report_document_id: int | None = None
    written_paths: list[Path] = []
    try:
        with session_scope() as session:
            record = session.execute(
                text(
                    """
                INSERT INTO reports (
                    family_id, user_id, account_id, portfolio_id,
                    report_type, title, content_markdown, file_path, status,
                    subject_ts_code, sections, citations, confidence, model,
                    audit_id, external_audit_id, missing_sections
                )
                VALUES (
                    :family_id, :user_id, :account_id, :portfolio_id,
                    :report_type, :title, :content_markdown, :file_path, :status,
                    :subject_ts_code, CAST(:sections AS json), CAST(:citations AS json),
                    :confidence, :model, :audit_id, :external_audit_id,
                    CAST(:missing_sections AS json)
                )
                RETURNING *
                """,
                ),
                {
                    "family_id": family_id,
                    "user_id": user_id,
                    "account_id": account_id,
                    "portfolio_id": portfolio_id,
                    "report_type": report_type,
                    "title": title,
                    "content_markdown": content_markdown,
                    # The durable id is needed before a collision-free path can be derived.
                    "file_path": None,
                    "status": status,
                    "subject_ts_code": subject_ts_code,
                    "sections": _json_param(sections),
                    "citations": _json_param(citations),
                    "confidence": confidence,
                    "model": model,
                    "audit_id": audit_id,
                    "external_audit_id": external_audit_id,
                    "missing_sections": _json_param(missing_sections),
                },
            ).mappings().one()
            md_path, html_path = _report_output_paths(
                folder=folder,
                report_id=int(record["id"]),
                user_id=user_id,
                safe_filename=safe,
                write_html=write_html,
            )
            _atomic_write_text(md_path, content_markdown)
            written_paths.append(md_path)
            if html_path is not None:
                _atomic_write_text(html_path, _markdown_to_html(content_markdown, title))
                written_paths.append(html_path)
            record = session.execute(
                text(
                    """
                    UPDATE reports
                    SET file_path = :file_path,
                        updated_at = now()
                    WHERE id = :report_id
                      AND user_id IS NOT DISTINCT FROM :user_id
                    RETURNING *
                    """
                ),
                {
                    "report_id": int(record["id"]),
                    "user_id": user_id,
                    "file_path": project_relative_path(md_path),
                },
            ).mappings().one()

            # K-21: user reports expose report_documents.id publicly, so the
            # document projection belongs to the same transaction as its
            # reports ledger row.  System reports intentionally remain
            # reports-only and never enter a tenant document list.
            if user_id is not None:
                target_account_id = None
                if account_id is not None:
                    target_account_id = session.execute(
                        text(
                            """
                            SELECT id FROM investment_accounts
                            WHERE user_id = :user_id
                              AND (id = :account_id OR legacy_account_id = :account_id)
                            ORDER BY CASE WHEN id = :account_id THEN 0 ELSE 1 END
                            LIMIT 1
                            """
                        ),
                        {"user_id": user_id, "account_id": account_id},
                    ).scalar_one_or_none()
                document_row = session.execute(
                    text(
                        """
                        INSERT INTO report_documents (
                            legacy_report_id, user_id, account_id, report_type, title,
                            content_markdown, object_path, status, generated_at,
                            subject_ts_code, sections, citations, confidence, model,
                            audit_id, external_audit_id, missing_sections
                        )
                        VALUES (
                            :legacy_report_id, :user_id, :account_id, :report_type, :title,
                            :content_markdown, :object_path, :status, :generated_at,
                            :subject_ts_code, CAST(:sections AS json), CAST(:citations AS json),
                            :confidence, :model, :audit_id, :external_audit_id,
                            CAST(:missing_sections AS json)
                        )
                        ON CONFLICT (legacy_report_id) WHERE legacy_report_id IS NOT NULL DO UPDATE SET
                            account_id = EXCLUDED.account_id,
                            report_type = EXCLUDED.report_type,
                            title = EXCLUDED.title,
                            content_markdown = EXCLUDED.content_markdown,
                            object_path = EXCLUDED.object_path,
                            status = EXCLUDED.status,
                            generated_at = EXCLUDED.generated_at,
                            subject_ts_code = EXCLUDED.subject_ts_code,
                            sections = EXCLUDED.sections,
                            citations = EXCLUDED.citations,
                            confidence = EXCLUDED.confidence,
                            model = EXCLUDED.model,
                            audit_id = EXCLUDED.audit_id,
                            external_audit_id = EXCLUDED.external_audit_id,
                            missing_sections = EXCLUDED.missing_sections,
                            updated_at = now()
                        WHERE report_documents.user_id = EXCLUDED.user_id
                        RETURNING id
                        """
                    ),
                    {
                        "legacy_report_id": record["id"],
                        "user_id": user_id,
                        "account_id": target_account_id,
                        "report_type": report_type,
                        "title": title,
                        "content_markdown": content_markdown,
                        "object_path": project_relative_path(md_path),
                        "status": status,
                        "generated_at": record.get("generated_at"),
                        "subject_ts_code": subject_ts_code,
                        "sections": _json_param(sections),
                        "citations": _json_param(citations),
                        "confidence": confidence,
                        "model": model,
                        "audit_id": audit_id,
                        "external_audit_id": external_audit_id,
                        "missing_sections": _json_param(missing_sections),
                    },
                ).mappings().one()
                report_document_id = int(document_row["id"])
    except Exception:
        # Paths include a fresh sequence id; only artifacts created by this call are removed.
        for path in reversed(written_paths):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("failed to clean report artifact path=%s", path, exc_info=True)
        raise
    record = dict(record)
    if report_document_id is not None:
        record["report_document_id"] = report_document_id

    # All best-effort side effects stay strictly after the dual-table commit.
    object_assets = _register_report_objects(
        record=record,
        md_path=md_path,
        html_path=html_path,
        report_type=report_type,
        user_id=user_id,
        account_id=account_id,
    )
    record["object_assets"] = object_assets
    # B-3 REPORT_DONE:研判报告落库成功 → 产待办(REPORT_KIND_ALLOW 白名单内·best-effort 不打挂报告保存)
    try:
        from src.services.action_queue_producers import produce_report_done

        produce_report_done(record)
    except Exception:  # noqa: BLE001
        logger.warning("REPORT_DONE produce failed report_id=%s", record.get("id"), exc_info=True)
    # B-4:研判完成 → VERIFIED(同白名单·best-effort·内部 log+计数)
    if report_type in ("stock_analysis",):
        from src.services.watchlist_stage_service import advance_stage_safely

        advance_stage_safely(user_id, subject_ts_code, "VERIFIED", hook="save_report")
    return record


def _json_param(value: Any) -> str:
    return json.dumps(value if value is not None else [], ensure_ascii=False, default=str)


def _register_report_objects(
    *,
    record: dict[str, Any],
    md_path: Path,
    html_path: Path | None,
    report_type: str,
    user_id: int | None,
    account_id: int | None,
) -> list[dict[str, Any]]:
    assets: list[dict[str, Any]] = []
    base_metadata = {
        "source": "report_service",
        "legacy_report_id": record.get("id"),
        "report_type": report_type,
        "user_id": user_id,
        "account_id": account_id,
    }
    for path, object_type in ((md_path, "report_markdown"), (html_path, "report_html")):
        if path is None:
            continue
        try:
            assets.append(
                store_file(
                    path,
                    object_type=object_type,
                    retention_days=3650,
                    metadata=base_metadata,
                    owner_user_id=user_id,
                )
            )
        except Exception as exc:  # noqa: BLE001
            assets.append(
                {
                    "object_type": object_type,
                    "original_path": project_relative_path(path),
                    "error": str(exc),
                }
            )
    return assets
