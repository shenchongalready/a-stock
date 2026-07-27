"""Shadow account strategy inference snapshots."""

from __future__ import annotations

from alembic import op


revision = "20260616_046"
down_revision = "20260616_045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS shadow_accounts_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS shadow_accounts (
            id BIGINT PRIMARY KEY DEFAULT nextval('shadow_accounts_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT,
            import_batch_id BIGINT,
            inferred_strategy JSON NOT NULL DEFAULT '{}'::json,
            confidence DECIMAL(4,3),
            backtest_run_id VARCHAR,
            actual_summary JSON NOT NULL DEFAULT '{}'::json,
            audit_id VARCHAR,
            status VARCHAR NOT NULL DEFAULT 'SUCCEEDED',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_shadow_accounts_user ON shadow_accounts(user_id, created_at DESC)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_shadow_accounts_batch ON shadow_accounts(import_batch_id)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_shadow_accounts_backtest ON shadow_accounts(backtest_run_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_shadow_accounts_backtest")
    op.execute("DROP INDEX IF EXISTS idx_shadow_accounts_batch")
    op.execute("DROP INDEX IF EXISTS idx_shadow_accounts_user")
    op.execute("DROP TABLE IF EXISTS shadow_accounts")
    op.execute("DROP SEQUENCE IF EXISTS shadow_accounts_id_seq")
