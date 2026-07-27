"""Add durable trade-plan fills and separate simulated evaluation values.

Revision ID: 20260719_108
Revises: 20260719_107
Create Date: 2026-07-19

Before any schema or data write, legacy ``linked_trade_id`` rows are checked
against the K-23 ownership, account, symbol, direction, status, quantity and
business-date invariants.  A row carrying both ``linked_trade_id`` and
``evaluated_at`` is also rejected as ambiguous: old link and T+N paths both
wrote ``evaluated_at``, so the migration cannot safely classify realized values
as actual or simulated.  The upgrade never guesses or silently drops them.

★ downgrade LOSSY: dropping the fill ledger and cumulative/simulated columns
destroys multi-fill identity and separated evaluation history.  Explicit
operator confirmation via ``ALLOW_LOSSY_DOWNGRADE_108=1`` is required.
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op


revision: str = "20260719_108"
down_revision: str | None = "20260719_107"
branch_labels: str | None = None
depends_on: str | None = None


_LEGACY_LINK_PREFLIGHT_SQL = """
WITH linked AS (
    SELECT p.*,
           COUNT(*) OVER (PARTITION BY p.linked_trade_id) AS linked_trade_use_count
    FROM trade_plans AS p
    WHERE p.linked_trade_id IS NOT NULL
), invalid AS (
    SELECT
        p.id AS plan_id,
        p.linked_trade_id AS trade_id,
        CASE
            WHEN p.evaluated_at IS NOT NULL THEN 'ambiguous_actual_simulated_origin'
            WHEN t.id IS NULL THEN 'dangling_trade'
            WHEN p.linked_trade_use_count > 1 THEN 'trade_reused_across_plans'
            WHEN t.user_id IS DISTINCT FROM p.user_id THEN 'cross_owner'
            WHEN t.account_id IS NULL THEN 'missing_trade_account'
            WHEN p.account_id IS NOT NULL AND t.account_id IS DISTINCT FROM p.account_id THEN 'cross_account'
            WHEN UPPER(BTRIM(t.ts_code)) IS DISTINCT FROM UPPER(BTRIM(p.ts_code)) THEN 'cross_symbol'
            WHEN NOT (
                (UPPER(COALESCE(p.direction, '')) IN ('BUY', 'ADD') AND UPPER(COALESCE(t.side, '')) = 'BUY')
                OR (UPPER(COALESCE(p.direction, '')) IN ('SELL', 'REDUCE') AND UPPER(COALESCE(t.side, '')) = 'SELL')
            ) THEN 'direction_mismatch'
            WHEN UPPER(COALESCE(t.status, '')) <> 'ACTIVE' THEN 'trade_not_active'
            WHEN t.quantity IS NULL OR t.quantity = 'NaN'::numeric OR t.quantity <= 0 THEN 'non_positive_quantity'
            WHEN t.trade_date IS NULL OR p.created_at IS NULL THEN 'invalid_trade_date'
            WHEN t.trade_date < p.created_at::date THEN 'trade_before_plan'
            WHEN p.valid_until IS NOT NULL AND t.trade_date > p.valid_until THEN 'trade_after_valid_until'
            ELSE NULL
        END AS reason
    FROM linked AS p
    LEFT JOIN account_trades AS t ON t.id = p.linked_trade_id
)
SELECT plan_id, trade_id, reason
FROM invalid
WHERE reason IS NOT NULL
ORDER BY plan_id
LIMIT 1
"""

_BACKFILL_FILLS_SQL = """
INSERT INTO trade_plan_fills (plan_id, trade_id)
SELECT id, linked_trade_id
FROM trade_plans
WHERE linked_trade_id IS NOT NULL
ON CONFLICT (plan_id, trade_id) DO NOTHING
"""

_BACKFILL_CUMULATIVE_SQL = """
WITH fill_stats AS (
    SELECT f.plan_id,
           SUM(t.quantity) AS filled_shares,
           COUNT(*)::integer AS fill_count,
           SUM(t.price * t.quantity) / NULLIF(SUM(t.quantity), 0) AS filled_price
    FROM trade_plan_fills AS f
    JOIN account_trades AS t ON t.id = f.trade_id
    GROUP BY f.plan_id
), latest_fill AS (
    SELECT DISTINCT ON (f.plan_id)
           f.plan_id,
           t.id AS trade_id,
           t.account_id,
           t.trade_date::timestamp + COALESCE(t.trade_time, TIME '00:00') AS filled_at
    FROM trade_plan_fills AS f
    JOIN account_trades AS t ON t.id = f.trade_id
    ORDER BY f.plan_id,
             t.trade_date DESC,
             COALESCE(t.trade_time, TIME '00:00') DESC,
             t.id DESC
)
UPDATE trade_plans AS p
SET account_id = COALESCE(p.account_id, latest_fill.account_id),
    filled_shares = fill_stats.filled_shares,
    fill_count = fill_stats.fill_count,
    filled_price = fill_stats.filled_price,
    linked_trade_id = latest_fill.trade_id,
    filled_at = latest_fill.filled_at,
    updated_at = now()
FROM fill_stats
JOIN latest_fill ON latest_fill.plan_id = fill_stats.plan_id
WHERE p.id = fill_stats.plan_id
"""

_SEPARATE_SIMULATED_VALUES_SQL = """
UPDATE trade_plans
SET simulated_pnl = realized_pnl,
    simulated_return_ratio = realized_pnl_ratio,
    realized_pnl = NULL,
    realized_pnl_ratio = NULL,
    updated_at = now()
WHERE evaluated_at IS NOT NULL
  AND linked_trade_id IS NULL
"""


def _preflight_legacy_links() -> None:
    invalid = op.get_bind().execute(sa.text(_LEGACY_LINK_PREFLIGHT_SQL)).mappings().first()
    if invalid is not None:
        raise RuntimeError(
            "20260719_108 legacy linked_trade_id preflight failed: "
            f"plan_id={invalid['plan_id']} trade_id={invalid['trade_id']} reason={invalid['reason']}"
        )


def upgrade() -> None:
    _preflight_legacy_links()

    op.add_column(
        "trade_plans",
        sa.Column("filled_shares", sa.Numeric(20, 4), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "trade_plans",
        sa.Column("fill_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("trade_plans", sa.Column("simulated_pnl", sa.Numeric(20, 4), nullable=True))
    op.add_column(
        "trade_plans",
        sa.Column("simulated_return_ratio", sa.Numeric(20, 8), nullable=True),
    )
    op.create_table(
        "trade_plan_fills",
        sa.Column(
            "plan_id",
            sa.BigInteger(),
            sa.ForeignKey("trade_plans.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "trade_id",
            sa.BigInteger(),
            sa.ForeignKey("account_trades.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("plan_id", "trade_id", name="pk_trade_plan_fills"),
        sa.UniqueConstraint("trade_id", name="uq_trade_plan_fills_trade_id"),
    )

    op.execute(_BACKFILL_FILLS_SQL)
    op.execute(_BACKFILL_CUMULATIVE_SQL)
    op.execute(_SEPARATE_SIMULATED_VALUES_SQL)
    op.execute("ANALYZE trade_plan_fills")
    op.execute("ANALYZE trade_plans")


def downgrade() -> None:
    """LOSSY: multi-fill identity and separated simulated values will be destroyed."""
    if os.environ.get("ALLOW_LOSSY_DOWNGRADE_108") != "1":
        raise RuntimeError(
            "20260719_108 downgrade is LOSSY: trade-plan fill identity and simulated evaluation "
            "history cannot be reconstructed. Set ALLOW_LOSSY_DOWNGRADE_108=1 to continue."
        )
    op.drop_table("trade_plan_fills")
    op.drop_column("trade_plans", "simulated_return_ratio")
    op.drop_column("trade_plans", "simulated_pnl")
    op.drop_column("trade_plans", "fill_count")
    op.drop_column("trade_plans", "filled_shares")
