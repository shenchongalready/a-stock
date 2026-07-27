"""DB-002H runtime tables formerly backed by DuckDB."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "20260609_021"
down_revision = "20260609_020"
branch_labels = None
depends_on = None

JSONB_EMPTY_ARRAY = sa.text("'[]'::jsonb")
JSONB_EMPTY_OBJECT = sa.text("'{}'::jsonb")


def upgrade() -> None:
    op.create_table(
        "stock_concept_attributions",
        sa.Column("ts_code", sa.String(length=24), primary_key=True),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("industry", sa.String(length=160), nullable=True),
        sa.Column("concepts", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_ARRAY),
        sa.Column("leadership", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("source", sa.String(length=160), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    op.create_table(
        "a_share_mappings",
        sa.Column("id", sa.String(length=220), primary_key=True),
        sa.Column("topic", sa.String(length=160), nullable=False),
        sa.Column("industry_chain_node", sa.String(length=160), nullable=True),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("stock_name", sa.String(length=160), nullable=True),
        sa.Column("relation_type", sa.String(length=120), nullable=True),
        sa.Column("relation_strength", sa.Numeric(6, 4), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column("evidence_source", sa.String(length=240), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_a_share_mappings_topic", "a_share_mappings", ["topic", "relation_strength"])
    op.create_index("idx_a_share_mappings_stock", "a_share_mappings", ["ts_code"])

    op.create_table(
        "global_entities",
        sa.Column("entity_id", sa.String(length=160), primary_key=True),
        sa.Column("figi", sa.String(length=80), nullable=True),
        sa.Column("composite_figi", sa.String(length=80), nullable=True),
        sa.Column("name", sa.String(length=240), nullable=False),
        sa.Column("name_cn", sa.String(length=240), nullable=True),
        sa.Column("entity_type", sa.String(length=80), nullable=True),
        sa.Column("country", sa.String(length=80), nullable=True),
        sa.Column("ticker", sa.String(length=80), nullable=True),
        sa.Column("exchange", sa.String(length=80), nullable=True),
        sa.Column("aliases", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_ARRAY),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("figi_resolved", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("last_resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_global_entities_name", "global_entities", ["name"])
    op.create_index("idx_global_entities_ticker", "global_entities", ["ticker", "exchange"])
    op.create_index("idx_global_entities_figi", "global_entities", ["figi"])

    op.create_table(
        "instruments",
        sa.Column("ts_code", sa.String(length=24), primary_key=True),
        sa.Column("instrument_type", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("exchange", sa.String(length=40), nullable=True),
        sa.Column("currency", sa.String(length=16), nullable=False, server_default="CNY"),
        sa.Column("list_date", sa.Date(), nullable=True),
        sa.Column("delist_date", sa.Date(), nullable=True),
        sa.Column("extra", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_instruments_type", "instruments", ["instrument_type"])

    op.create_table(
        "reports",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("family_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("account_id", sa.BigInteger(), nullable=True),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=True),
        sa.Column("report_type", sa.String(length=80), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("content_markdown", sa.Text(), nullable=False),
        sa.Column("file_path", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="DRAFT"),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_reports_account_type", "reports", ["account_id", "report_type"])

    op.create_table(
        "llm_calls",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("family_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("provider", sa.String(length=80), nullable=True),
        sa.Column("model", sa.String(length=160), nullable=True),
        sa.Column("task_type", sa.String(length=120), nullable=False),
        sa.Column("prompt_hash", sa.String(length=120), nullable=True),
        sa.Column("response_hash", sa.String(length=120), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_llm_calls_task_created", "llm_calls", ["task_type", "created_at"])

    op.create_table(
        "notification_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("family_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("account_id", sa.BigInteger(), nullable=True),
        sa.Column("report_id", sa.BigInteger(), nullable=True),
        sa.Column("channel", sa.String(length=80), nullable=False),
        sa.Column("title", sa.String(length=240), nullable=False),
        sa.Column("target", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("response_payload", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_notification_logs_report", "notification_logs", ["report_id", "channel"])
    op.create_index("idx_notification_logs_status", "notification_logs", ["status", "created_at"])
    op.create_index("idx_notification_logs_owner", "notification_logs", ["user_id", "account_id", "created_at"])

    op.create_table(
        "system_recommendations",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("family_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("account_id", sa.BigInteger(), nullable=True),
        sa.Column("portfolio_id", sa.BigInteger(), nullable=True),
        sa.Column("report_id", sa.BigInteger(), nullable=True),
        sa.Column("ts_code", sa.String(length=24), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("recommended_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("horizon_days", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("reference_price", sa.Numeric(20, 4), nullable=True),
        sa.Column("target_price", sa.Numeric(20, 4), nullable=True),
        sa.Column("stop_loss_price", sa.Numeric(20, 4), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="OPEN"),
        sa.Column("actual_return", sa.Numeric(20, 8), nullable=True),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
    )
    op.create_index("idx_system_recommendations_status", "system_recommendations", ["status", "ts_code"])
    op.create_index("idx_system_recommendations_owner", "system_recommendations", ["user_id", "account_id", "status"])

    op.create_table(
        "sync_jobs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("job_type", sa.String(length=80), nullable=False),
        sa.Column("datasets", sa.String(length=240), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="RUNNING"),
        sa.Column("total_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("done_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fail_days", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
    )
    op.create_index("idx_sync_jobs_type_status", "sync_jobs", ["job_type", "status", "started_at"])

    op.create_table(
        "data_sync_progress",
        sa.Column("dataset", sa.String(length=80), primary_key=True),
        sa.Column("trade_date", sa.Date(), primary_key=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("rows_synced", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("idx_data_sync_progress_status", "data_sync_progress", ["status", "trade_date"])

    op.create_table(
        "data_source_health",
        sa.Column("source_key", sa.String(length=120), primary_key=True),
        sa.Column("label", sa.String(length=160), nullable=False),
        sa.Column("category", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("sample_size", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("endpoint", sa.String(length=500), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    op.create_table(
        "job_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("job_name", sa.String(length=120), nullable=False),
        sa.Column("triggered_by", sa.String(length=80), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("result_payload", postgresql.JSONB(), nullable=False, server_default=JSONB_EMPTY_OBJECT),
        sa.Column("error_message", sa.Text(), nullable=True),
    )
    op.create_index("idx_job_runs_job_started", "job_runs", ["job_name", "started_at"])


def downgrade() -> None:
    op.drop_index("idx_job_runs_job_started", table_name="job_runs")
    op.drop_table("job_runs")
    op.drop_table("data_source_health")
    op.drop_index("idx_data_sync_progress_status", table_name="data_sync_progress")
    op.drop_table("data_sync_progress")
    op.drop_index("idx_sync_jobs_type_status", table_name="sync_jobs")
    op.drop_table("sync_jobs")
    op.drop_index("idx_system_recommendations_owner", table_name="system_recommendations")
    op.drop_index("idx_system_recommendations_status", table_name="system_recommendations")
    op.drop_table("system_recommendations")
    op.drop_index("idx_notification_logs_owner", table_name="notification_logs")
    op.drop_index("idx_notification_logs_status", table_name="notification_logs")
    op.drop_index("idx_notification_logs_report", table_name="notification_logs")
    op.drop_table("notification_logs")
    op.drop_index("idx_llm_calls_task_created", table_name="llm_calls")
    op.drop_table("llm_calls")
    op.drop_index("idx_reports_account_type", table_name="reports")
    op.drop_table("reports")
    op.drop_index("idx_instruments_type", table_name="instruments")
    op.drop_table("instruments")
    op.drop_index("idx_global_entities_figi", table_name="global_entities")
    op.drop_index("idx_global_entities_ticker", table_name="global_entities")
    op.drop_index("idx_global_entities_name", table_name="global_entities")
    op.drop_table("global_entities")
    op.drop_index("idx_a_share_mappings_stock", table_name="a_share_mappings")
    op.drop_index("idx_a_share_mappings_topic", table_name="a_share_mappings")
    op.drop_table("a_share_mappings")
    op.drop_table("stock_concept_attributions")
