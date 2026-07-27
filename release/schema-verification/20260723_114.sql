-- rollback_code_safe: true
\set ON_ERROR_STOP on
BEGIN READ ONLY;

DO $verify$
DECLARE
    index_definition text;
BEGIN
    IF (SELECT version_num FROM alembic_version) <> '20260723_114' THEN
        RAISE EXCEPTION 'alembic head mismatch';
    END IF;

    IF to_regclass('public.provider_health_history') IS NULL THEN
        RAISE EXCEPTION 'provider health history table missing';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM timescaledb_information.hypertables
        WHERE hypertable_schema = 'public'
          AND hypertable_name = 'provider_health_history'
    ) THEN
        RAISE EXCEPTION 'provider health history is not a hypertable';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM timescaledb_information.jobs
        WHERE hypertable_schema = 'public'
          AND hypertable_name = 'provider_health_history'
          AND proc_name = 'policy_compression'
          AND scheduled
    ) THEN
        RAISE EXCEPTION 'provider health compression policy missing';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM timescaledb_information.jobs
        WHERE hypertable_schema = 'public'
          AND hypertable_name = 'provider_health_history'
          AND proc_name = 'policy_retention'
          AND scheduled
    ) THEN
        RAISE EXCEPTION 'provider health retention policy missing';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM pg_class AS relation
        JOIN pg_index AS index_state ON index_state.indexrelid = relation.oid
        WHERE relation.oid = to_regclass(
            'public.idx_provider_health_history_source_time'
        )
          AND index_state.indisvalid
          AND index_state.indisready
    ) THEN
        RAISE EXCEPTION 'provider health source/time index invalid';
    END IF;

    SELECT pg_get_indexdef(relation.oid)
    INTO index_definition
    FROM pg_class AS relation
    JOIN pg_index AS index_state ON index_state.indexrelid = relation.oid
    WHERE relation.oid = to_regclass(
        'public.idx_data_sync_units_terminal_retention'
    )
      AND index_state.indisvalid
      AND index_state.indisready;
    IF index_definition IS NULL
       OR index_definition NOT LIKE '%(updated_at, id)%'
       OR index_definition NOT LIKE '%status%'
       OR index_definition NOT LIKE '%OK%'
       OR index_definition NOT LIKE '%SKIPPED%'
       OR index_definition NOT LIKE '%FAILED%' THEN
        RAISE EXCEPTION 'terminal retention index definition invalid';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_index
        WHERE NOT indisvalid OR NOT indisready
    ) THEN
        RAISE EXCEPTION 'invalid or unready index present';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM pg_stat_all_tables
        WHERE schemaname = 'public'
          AND relname = 'provider_health_history'
          AND last_analyze IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'provider health ANALYZE evidence missing';
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM pg_stat_all_tables
        WHERE schemaname = 'public'
          AND relname = 'data_sync_units'
          AND last_analyze IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'data sync units ANALYZE evidence missing';
    END IF;
END
$verify$;

COMMIT;
\echo schema_verification=PASS
