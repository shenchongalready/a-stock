"""阶段12：本地数据备份与导出。

DB-002H 后运行库以 PostgreSQL/Timescale 为准。这里提供轻量逻辑导出：
- backup_database()：导出 PostgreSQL 表清单与行数 manifest。
- export_table_csv(table)：把指定 PostgreSQL 表导出为 CSV，方便迁移/审计。
- list_backups()：查看现有备份文件和目录。
"""
from __future__ import annotations

import csv
import json
import os
import tempfile
from datetime import datetime
from typing import Any

from sqlalchemy import inspect, text

from src.config.settings import project_relative_path, resolve_project_path
from src.infrastructure.postgres import session_scope
from src.infrastructure.sql_identifiers import quote_identifier, require_discovered_table
from src.services.providers.object_storage_service import store_file


BACKUP_ROOT = resolve_project_path("data/backups")
CSV_FETCH_BATCH_SIZE = 2_000


def list_backups() -> list[dict[str, Any]]:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    for path in sorted(BACKUP_ROOT.iterdir(), reverse=True):
        if path.is_file():
            stat = path.stat()
            rows.append(
                {
                    "name": path.name,
                    "path": project_relative_path(path),
                    "size_bytes": stat.st_size,
                    "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                }
            )
    return rows


def backup_database(label: str | None = None) -> dict[str, Any]:
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_label = (label or "auto").replace(" ", "_")
    dst = BACKUP_ROOT / f"postgres_manifest_{timestamp}_{safe_label}.json"
    # Keep Result access inline: CSV export depends on result.keys() preserving column order.
    with session_scope() as session:
        tables = _list_postgres_tables(session)
        manifest_rows = []
        for table in tables:
            table_sql = quote_identifier(require_discovered_table(table, tables))
            try:
                count = int(session.execute(text(f"SELECT COUNT(*) FROM {table_sql}")).scalar_one() or 0)
            except Exception as exc:  # noqa: BLE001
                manifest_rows.append({"table": table, "error": str(exc)[:200]})
                continue
            manifest_rows.append({"table": table, "rows": count})
    payload = {
        "kind": "postgres_logical_manifest",
        "label": label,
        "created_at": datetime.now().isoformat(),
        "tables": manifest_rows,
    }
    dst.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    object_asset = _register_backup_object(
        dst,
        object_type="postgres_backup_manifest",
        metadata={"source": "backup_service", "label": label, "kind": payload["kind"]},
    )
    return {
        "dst": project_relative_path(dst),
        "size_bytes": dst.stat().st_size,
        "label": label,
        "created_at": datetime.now().isoformat(),
        "object_asset": object_asset,
    }


def export_table_csv(table: str) -> dict[str, Any]:
    with session_scope() as session:
        tables = _list_postgres_tables(session)
    if table not in tables:
        raise ValueError(f"unknown table: {table}")
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = BACKUP_ROOT / f"{table}_{timestamp}.csv"
    descriptor, raw_temp = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=BACKUP_ROOT)
    temp_path = resolve_project_path(raw_temp)
    row_count = 0
    columns: list[str] = []
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as fp, session_scope() as session:
            table_sql = quote_identifier(require_discovered_table(table, tables))
            statement = text(f"SELECT * FROM {table_sql}").execution_options(
                stream_results=True,
                max_row_buffer=CSV_FETCH_BATCH_SIZE,
            )
            result = session.execute(statement)
            columns = list(result.keys())
            writer = csv.writer(fp)
            writer.writerow(columns)
            while True:
                rows = result.fetchmany(CSV_FETCH_BATCH_SIZE)
                if not rows:
                    break
                writer.writerows(rows)
                row_count += len(rows)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(temp_path, dst)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    object_asset = _register_backup_object(
        dst,
        object_type="postgres_table_csv",
        metadata={"source": "backup_service", "table": table, "rows": row_count},
    )
    return {
        "table": table,
        "rows": row_count,
        "columns": len(columns),
        "path": project_relative_path(dst),
        "created_at": datetime.now().isoformat(),
        "object_asset": object_asset,
    }


def _list_postgres_tables(session: Any) -> list[str]:
    inspector = inspect(session.bind)
    return sorted(table for table in inspector.get_table_names(schema="public") if not table.startswith("alembic_"))


def _register_backup_object(path: Any, *, object_type: str, metadata: dict[str, Any]) -> dict[str, Any]:
    try:
        return store_file(path, object_type=object_type, retention_days=3650, metadata=metadata)
    except Exception as exc:  # noqa: BLE001
        return {
            "object_type": object_type,
            "original_path": project_relative_path(resolve_project_path(path)),
            "error": str(exc),
        }
