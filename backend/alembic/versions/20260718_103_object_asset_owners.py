"""Add multi-owner authorization edges for content-addressed report assets.

Revision ID: 20260718_103
Revises: 20260716_102
Create Date: 2026-07-18

Historical report assets used ``object_assets.metadata.user_id`` as a single
owner.  That field is retained only as provenance and safely backfilled when it
contains a numeric id that still joins to ``app_users``.

★ downgrade LOSSY: dropping this table permanently loses every multi-owner
edge created after upgrade.  A single metadata user id cannot reconstruct that
set, so downgrade requires an explicit operator confirmation.
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op


revision: str = "20260718_103"
down_revision: str | None = "20260716_102"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "object_asset_owners",
        sa.Column("asset_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["asset_id"], ["object_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["app_users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("asset_id", "user_id", name="pk_object_asset_owners"),
    )
    op.create_index(
        "idx_object_asset_owners_user_id",
        "object_asset_owners",
        ["user_id"],
    )
    op.execute(
        """
        INSERT INTO object_asset_owners (asset_id, user_id)
        SELECT oa.id, u.id
        FROM object_assets AS oa
        JOIN app_users AS u
          ON u.id::text = oa.metadata->>'user_id'
        WHERE oa.object_type IN ('report_markdown', 'report_html')
          AND COALESCE(oa.metadata->>'user_id', '') ~ '^[0-9]+$'
        ON CONFLICT (asset_id, user_id) DO NOTHING
        """
    )
    op.execute("ANALYZE object_asset_owners")


def downgrade() -> None:
    """LOSSY: a multi-owner set cannot be restored to one metadata.user_id."""
    if os.environ.get("ALLOW_LOSSY_DOWNGRADE_103") != "1":
        raise RuntimeError(
            "20260718_103 downgrade is LOSSY - it drops multi-owner report asset authorization edges. "
            "Set ALLOW_LOSSY_DOWNGRADE_103=1 to proceed."
        )
    op.drop_index("idx_object_asset_owners_user_id", table_name="object_asset_owners")
    op.drop_table("object_asset_owners")
