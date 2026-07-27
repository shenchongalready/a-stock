"""Expand fundamental statements to version-level vintage keys.

★downgrade LOSSY(三眼回炉标注 2026-07-11·upgrade 不动):downgrade 会把四张财报表按
(ts_code, end_date) 去重回单版本 PK——每组只留最新 vintage(update_flag/ann_date/report_type
排序首行),其余 PIT 多版本行 DELETE **永久丢弃、不可找回**(068 之后写入的历史披露版本无处回迁)。
故 downgrade 首行加显式确认闸:环境变量 ALLOW_LOSSY_DOWNGRADE_068=1 才放行,误触即 raise。

Revision ID: 20260622_068
Revises: 20260621_067
Create Date: 2026-06-22
"""

from __future__ import annotations

import os

from alembic import op


revision = "20260622_068"
down_revision = "20260621_067"
branch_labels = None
depends_on = None


FUNDAMENTAL_TABLES = (
    "financial_indicators",
    "income_statements",
    "balance_sheets",
    "cashflow_statements",
)


def _table_sql(table_name: str) -> str:
    if table_name not in FUNDAMENTAL_TABLES:
        raise ValueError(f"unexpected table: {table_name!r}")
    return f'"{table_name}"'


def _pk_name(table_name: str) -> str:
    if table_name not in FUNDAMENTAL_TABLES:
        raise ValueError(f"unexpected table: {table_name!r}")
    return f"{table_name}_pkey"


def upgrade() -> None:
    for table_name in FUNDAMENTAL_TABLES:
        table = _table_sql(table_name)
        pk_name = _pk_name(table_name)
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS update_flag VARCHAR")
        # Existing pre-vintage rows are a single current version. The migration
        # needs non-null key columns; new PIT-correct writes keep true ann_date.
        op.execute(f"UPDATE {table} SET ann_date = end_date WHERE ann_date IS NULL")
        op.execute(f"UPDATE {table} SET report_type = '' WHERE report_type IS NULL")
        op.execute(f"ALTER TABLE {table} ALTER COLUMN ann_date SET NOT NULL")
        op.execute(f"ALTER TABLE {table} ALTER COLUMN report_type SET NOT NULL")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pk_name}")
        op.execute(
            f"""
            ALTER TABLE {table}
            ADD CONSTRAINT {pk_name}
            PRIMARY KEY (ts_code, end_date, ann_date, report_type)
            """
        )
        op.execute(
            f"""
            CREATE INDEX IF NOT EXISTS idx_{table_name}_ts_end_ann
            ON {table} (ts_code, end_date DESC, ann_date DESC, update_flag DESC, report_type DESC)
            """
        )


def downgrade() -> None:
    # LOSSY 确认闸(见模块 docstring):去重 DELETE 永久丢弃 PIT 多版本行
    if os.environ.get("ALLOW_LOSSY_DOWNGRADE_068") != "1":
        raise RuntimeError(
            "20260622_068 downgrade is LOSSY - it deduplicates fundamental tables back to "
            "(ts_code, end_date) and permanently deletes PIT vintage rows. "
            "Set ALLOW_LOSSY_DOWNGRADE_068=1 to proceed."
        )
    for table_name in FUNDAMENTAL_TABLES:
        table = _table_sql(table_name)
        pk_name = _pk_name(table_name)
        op.execute(
            f"""
            WITH ranked AS (
                SELECT ctid,
                       ROW_NUMBER() OVER (
                           PARTITION BY ts_code, end_date
                           ORDER BY COALESCE(update_flag, '') DESC, ann_date DESC, report_type DESC
                       ) AS rn
                FROM {table}
            )
            DELETE FROM {table} t
            USING ranked r
            WHERE t.ctid = r.ctid
              AND r.rn > 1
            """
        )
        op.execute(f"DROP INDEX IF EXISTS idx_{table_name}_ts_end_ann")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {pk_name}")
        op.execute(f"ALTER TABLE {table} ALTER COLUMN ann_date DROP NOT NULL")
        op.execute(f"ALTER TABLE {table} ALTER COLUMN report_type DROP NOT NULL")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {pk_name} PRIMARY KEY (ts_code, end_date)")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS update_flag")
