"""删码车β(DC-5/DC-6):drop 两成对空死表(P-2 探针证 0 行·唯一读写方=已删服务·2026-07-10 裁定)。

- attribution_report_snapshots(原迁移 058):唯一读写方 attribution_report_service.py 本车已删;
- portfolio_advisory_snapshots(原迁移 056):唯一读写方 portfolio_advisory_service.py 本车已删
  (同目录 portfolio_advisory_tca.py 是活的·不连坐);
- 两表 0 行 → downgrade 按原 DDL 重建=完全还原(空表);序列/偏唯一索引随建随删。
- apply 归 Codex;验收=两表不存在 + worker 重启 + smoke。

Revision ID: 20260710_096
Revises: 20260710_095
Create Date: 2026-07-10
"""

from __future__ import annotations

from alembic import op


revision = "20260710_096"
down_revision = "20260710_095"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS attribution_report_snapshots")
    op.execute("DROP SEQUENCE IF EXISTS attribution_report_snapshots_id_seq")
    op.execute("DROP TABLE IF EXISTS portfolio_advisory_snapshots")
    op.execute("DROP SEQUENCE IF EXISTS portfolio_advisory_snapshots_id_seq")


def downgrade() -> None:
    # 原 DDL 逐字取自迁移 056/058(表删时 0 行 → 重建即完全还原)
    op.execute("CREATE SEQUENCE IF NOT EXISTS portfolio_advisory_snapshots_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS portfolio_advisory_snapshots (
            id BIGINT PRIMARY KEY DEFAULT nextval('portfolio_advisory_snapshots_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT,
            portfolio_id BIGINT,
            as_of DATE NOT NULL,
            benchmark_index_code VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            feasibility_status VARCHAR NOT NULL,
            target_weights JSONB NOT NULL DEFAULT '[]'::jsonb,
            rebalance_plan JSONB NOT NULL DEFAULT '[]'::jsonb,
            risk_decomposition JSONB NOT NULL DEFAULT '{}'::jsonb,
            active_exposure JSONB NOT NULL DEFAULT '{}'::jsonb,
            result_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            settings_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            missing JSONB NOT NULL DEFAULT '{}'::jsonb,
            provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
            execution_guard JSONB NOT NULL DEFAULT '{"advisory_only": true}'::jsonb,
            audit_id VARCHAR,
            advisory_only BOOLEAN NOT NULL DEFAULT TRUE,
            execution_status VARCHAR NOT NULL DEFAULT 'NOT_EXECUTABLE',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_portfolio_advisory_snapshot_audit
        ON portfolio_advisory_snapshots(audit_id)
        WHERE audit_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_portfolio_advisory_snapshots_user_date
        ON portfolio_advisory_snapshots(user_id, as_of DESC, created_at DESC)
        """
    )
    op.execute("CREATE SEQUENCE IF NOT EXISTS attribution_report_snapshots_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS attribution_report_snapshots (
            id BIGINT PRIMARY KEY DEFAULT nextval('attribution_report_snapshots_id_seq'),
            family_id BIGINT NOT NULL,
            user_id BIGINT NOT NULL,
            account_id BIGINT,
            portfolio_id BIGINT,
            start_date DATE NOT NULL,
            end_date DATE NOT NULL,
            benchmark_index_code VARCHAR NOT NULL,
            status VARCHAR NOT NULL,
            period_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
            periods JSONB NOT NULL DEFAULT '[]'::jsonb,
            linked_attribution JSONB NOT NULL DEFAULT '{}'::jsonb,
            risk_decomposition JSONB NOT NULL DEFAULT '[]'::jsonb,
            reconciliation JSONB NOT NULL DEFAULT '{}'::jsonb,
            report_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
            missing JSONB NOT NULL DEFAULT '{}'::jsonb,
            provenance JSONB NOT NULL DEFAULT '{}'::jsonb,
            execution_guard JSONB NOT NULL DEFAULT '{"read_only": true}'::jsonb,
            audit_id VARCHAR,
            read_only BOOLEAN NOT NULL DEFAULT TRUE,
            execution_status VARCHAR NOT NULL DEFAULT 'READ_ONLY_NOT_EXECUTABLE',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_attribution_report_snapshot_audit
        ON attribution_report_snapshots(audit_id)
        WHERE audit_id IS NOT NULL
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_attribution_report_snapshots_user_date
        ON attribution_report_snapshots(user_id, start_date DESC, end_date DESC, created_at DESC)
        """
    )
