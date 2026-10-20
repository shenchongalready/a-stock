"""PA-5-7: daily_returns + market_returns — history-relative return materialization.

``_load_return_histories`` (one call per risk-model build) recomputed, over the FULL market
(~5000 codes × ~800d ≈ 2.87M-row panel), a per-stock daily log-return via a LAG window
(``LN(adj_close / LAG(adj_close) OVER (PARTITION BY ts_code ORDER BY trade_date))``) plus a
cap-weighted market return (``SUM(ret*total_mv)/SUM(total_mv) GROUP BY trade_date``). Codex
EXPLAIN: ~25s, dominated by the all-market panel + WindowAgg sort (planning ~6.8s of hypertable
chunk fan-out), driven by the market aggregate needing every stock.

These two plain tables materialize those values once (off-peak batch refresh), so the
risk-model build reads them by an indexed window scan instead of the 25s recompute.

Plain tables (NOT hypertables): keep the materialization off the chunk-planning path the
source query already suffered. ``daily_returns`` PK ``(ts_code, trade_date)`` is also the
read index (window + code filter); ``market_returns`` PK ``trade_date``.

Note (history-relative口径, architect blessed 2026-06-26 on Codex data): the materialized
``ret``/``market_ret`` are computed over full history, so a windowed read no longer drops each
stock's window-first-day return the way the old in-window LAG did (a boundary artifact). Codex
quantified the delta = the window-first-day + one Case-B resume row only (zero numerical drift
on co-present days), immaterial to the risk model.

Revision ID: 20260626_074
Revises: 20260625_073
Create Date: 2026-06-26
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260626_074"
down_revision = "20260625_073"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "daily_returns",
        sa.Column("ts_code", sa.Text(), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("ret", sa.Float(), nullable=True),  # NULL for a stock's first-ever history day
        sa.Column("turnover_rate", sa.Float(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("ts_code", "trade_date"),
    )
    op.create_table(
        "market_returns",
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("market_ret", sa.Float(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("trade_date"),
    )


def downgrade() -> None:
    op.drop_table("market_returns")
    op.drop_table("daily_returns")
