"""DB-002E object access audits."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260609_024"
down_revision = "20260609_023"
branch_labels = None
depends_on = None

JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "object_access_audits",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("asset_id", sa.BigInteger(), nullable=True),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=True),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("result", sa.String(length=40), nullable=False),
        sa.Column("object_type", sa.String(length=80), nullable=True),
        sa.Column("storage_backend", sa.String(length=40), nullable=True),
        sa.Column("byte_size", sa.BigInteger(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["asset_id"], ["object_assets.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["app_users.id"], ondelete="SET NULL"),
    )
    op.create_index("idx_object_access_audits_asset", "object_access_audits", ["asset_id", "created_at"])
    op.create_index("idx_object_access_audits_actor", "object_access_audits", ["actor_user_id", "created_at"])
    op.create_index("idx_object_access_audits_result", "object_access_audits", ["result", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_object_access_audits_result", table_name="object_access_audits")
    op.drop_index("idx_object_access_audits_actor", table_name="object_access_audits")
    op.drop_index("idx_object_access_audits_asset", table_name="object_access_audits")
    op.drop_table("object_access_audits")
