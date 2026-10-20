"""Add statement columns required by Altman/Beneish scoring.

Revision ID: 20260622_069
Revises: 20260622_068
Create Date: 2026-06-22
"""

from __future__ import annotations

from alembic import op


revision = "20260622_069"
down_revision = "20260622_068"
branch_labels = None
depends_on = None


STATEMENT_COLUMNS: dict[str, tuple[str, ...]] = {
    "income_statements": ("oper_cost", "sell_exp", "admin_exp"),
    "balance_sheets": ("total_cur_assets", "total_cur_liab", "undistr_porfit", "surplus_rese", "fix_assets"),
    "cashflow_statements": ("depr_fa_coga_dpba",),
}


def upgrade() -> None:
    for table, columns in STATEMENT_COLUMNS.items():
        for column in columns:
            op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} NUMERIC(28, 4)")


def downgrade() -> None:
    for table, columns in reversed(STATEMENT_COLUMNS.items()):
        for column in reversed(columns):
            op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}")
