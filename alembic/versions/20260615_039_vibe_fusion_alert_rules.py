"""VIBE-FUSION B2 alert rules and action queue."""

from __future__ import annotations

from alembic import op


revision = "20260615_039"
down_revision = "20260615_038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS alert_rules_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_rules (
            id BIGINT PRIMARY KEY DEFAULT nextval('alert_rules_id_seq'),
            family_id BIGINT,
            user_id BIGINT,
            account_id BIGINT,
            portfolio_id BIGINT,
            ts_code VARCHAR NOT NULL,
            stock_name VARCHAR,
            rule_type VARCHAR NOT NULL,
            comparator VARCHAR,
            threshold_value DECIMAL(20,4),
            params JSON,
            trade_plan_id BIGINT,
            cooldown_seconds INTEGER NOT NULL DEFAULT 3600,
            notify_channels VARCHAR,
            valid_until DATE,
            status VARCHAR NOT NULL DEFAULT 'ACTIVE',
            last_evaluated_at TIMESTAMP,
            last_eval_price DECIMAL(20,4),
            last_distance_pct DECIMAL(20,8),
            last_triggered_at TIMESTAMP,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_alert_rules_active ON alert_rules(status, ts_code)")
    op.execute("CREATE INDEX IF NOT EXISTS idx_alert_rules_user ON alert_rules(user_id, status)")

    op.execute("CREATE SEQUENCE IF NOT EXISTS alert_triggers_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS alert_triggers (
            id BIGINT PRIMARY KEY DEFAULT nextval('alert_triggers_id_seq'),
            rule_id BIGINT NOT NULL,
            ts_code VARCHAR NOT NULL,
            triggered_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            trigger_price DECIMAL(20,4),
            distance_pct DECIMAL(20,8),
            snapshot JSON,
            action_queue_id BIGINT,
            notify_status VARCHAR,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_alert_triggers_rule ON alert_triggers(rule_id, triggered_at)")

    op.execute("CREATE SEQUENCE IF NOT EXISTS action_queue_id_seq START 1")
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS action_queue (
            id BIGINT PRIMARY KEY DEFAULT nextval('action_queue_id_seq'),
            family_id BIGINT,
            user_id BIGINT,
            account_id BIGINT,
            portfolio_id BIGINT,
            ts_code VARCHAR NOT NULL,
            stock_name VARCHAR,
            source_type VARCHAR NOT NULL,
            source_id BIGINT NOT NULL,
            action VARCHAR NOT NULL,
            priority INTEGER NOT NULL DEFAULT 100,
            payload JSON,
            status VARCHAR NOT NULL DEFAULT 'PENDING',
            due_at TIMESTAMP,
            acked_at TIMESTAMP,
            resolved_at TIMESTAMP,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_action_queue_user_status ON action_queue(user_id, status, priority)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_action_queue_user_status")
    op.execute("DROP TABLE IF EXISTS action_queue")
    op.execute("DROP SEQUENCE IF EXISTS action_queue_id_seq")
    op.execute("DROP INDEX IF EXISTS idx_alert_triggers_rule")
    op.execute("DROP TABLE IF EXISTS alert_triggers")
    op.execute("DROP SEQUENCE IF EXISTS alert_triggers_id_seq")
    op.execute("DROP INDEX IF EXISTS idx_alert_rules_user")
    op.execute("DROP INDEX IF EXISTS idx_alert_rules_active")
    op.execute("DROP TABLE IF EXISTS alert_rules")
    op.execute("DROP SEQUENCE IF EXISTS alert_rules_id_seq")
