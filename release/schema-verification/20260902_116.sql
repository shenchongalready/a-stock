-- rollback_code_safe: true
\set ON_ERROR_STOP on
BEGIN READ ONLY;

DO $verify$
BEGIN
    IF (SELECT COUNT(*) FROM alembic_version) <> 1
       OR (
           SELECT COUNT(*)
           FROM alembic_version
           WHERE version_num = '20260902_116'
       ) <> 1 THEN
        RAISE EXCEPTION 'alembic head mismatch';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'public.data_sync_units'::regclass
          AND conname = 'ck_data_sync_units_status'
          AND contype = 'c'
          AND convalidated
          AND pg_get_constraintdef(oid) LIKE '%PENDING%'
          AND pg_get_constraintdef(oid) LIKE '%RUNNING%'
          AND pg_get_constraintdef(oid) LIKE '%STALE%'
          AND pg_get_constraintdef(oid) LIKE '%OK%'
          AND pg_get_constraintdef(oid) LIKE '%FAILED%'
          AND pg_get_constraintdef(oid) LIKE '%SKIPPED%'
    ) THEN
        RAISE EXCEPTION 'data sync unit status constraint missing STALE contract';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            VALUES
                ('attribution_input_generations'),
                ('attribution_input_dirty_guards'),
                ('attribution_snapshot_identities'),
                ('attribution_snapshot_versions'),
                ('attribution_snapshot_attempts'),
                ('attribution_snapshot_states')
        ) AS expected(table_name)
        LEFT JOIN pg_class AS table_relation
          ON table_relation.oid = to_regclass(
              format('public.%I', expected.table_name)
          )
        WHERE table_relation.oid IS NULL
           OR table_relation.relnamespace <> 'public'::regnamespace
           OR table_relation.relkind NOT IN ('r', 'p')
    ) THEN
        RAISE EXCEPTION 'attribution snapshot table missing';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            VALUES
                ('investment_accounts', 'uq_investment_accounts_id_user', 'u'),
                ('attribution_input_generations', 'pk_attribution_input_generations', 'p'),
                ('attribution_input_generations', 'ck_attribution_input_generations_nonnegative', 'c'),
                ('attribution_input_dirty_guards', 'pk_attribution_input_dirty_guards', 'p'),
                ('attribution_input_dirty_guards', 'fk_attribution_input_dirty_generation', 'f'),
                ('attribution_snapshot_identities', 'pk_attribution_snapshot_identities', 'p'),
                ('attribution_snapshot_identities', 'fk_attribution_snapshot_identity_owner', 'f'),
                ('attribution_snapshot_identities', 'uq_attribution_snapshot_identity', 'u'),
                ('attribution_snapshot_identities', 'ck_attribution_snapshot_identity_window', 'c'),
                ('attribution_snapshot_versions', 'pk_attribution_snapshot_versions', 'p'),
                ('attribution_snapshot_versions', 'fk_attribution_snapshot_version_identity', 'f'),
                ('attribution_snapshot_versions', 'uq_attribution_snapshot_version_input', 'u'),
                ('attribution_snapshot_versions', 'uq_attribution_snapshot_version_identity', 'u'),
                ('attribution_snapshot_versions', 'ck_attribution_snapshot_version_availability', 'c'),
                ('attribution_snapshot_attempts', 'pk_attribution_snapshot_attempts', 'p'),
                ('attribution_snapshot_attempts', 'fk_attribution_snapshot_attempt_identity', 'f'),
                ('attribution_snapshot_attempts', 'fk_attribution_snapshot_attempt_task', 'f'),
                ('attribution_snapshot_attempts', 'fk_attribution_snapshot_attempt_version', 'f'),
                ('attribution_snapshot_attempts', 'ck_attribution_snapshot_attempt_status', 'c'),
                ('attribution_snapshot_states', 'pk_attribution_snapshot_states', 'p'),
                ('attribution_snapshot_states', 'fk_attribution_snapshot_state_identity', 'f'),
                ('attribution_snapshot_states', 'fk_attribution_snapshot_state_current_identity', 'f'),
                ('attribution_snapshot_states', 'fk_attribution_snapshot_state_previous_identity', 'f'),
                ('attribution_snapshot_states', 'ck_attribution_snapshot_state_generation', 'c')
        ) AS expected(table_name, constraint_name, constraint_type)
        LEFT JOIN pg_constraint AS constraint_state
          ON constraint_state.conrelid = to_regclass(
              format('public.%I', expected.table_name)
          )
         AND constraint_state.conname = expected.constraint_name
        WHERE constraint_state.oid IS NULL
           OR constraint_state.contype::text <> expected.constraint_type
           OR NOT constraint_state.convalidated
    ) THEN
        RAISE EXCEPTION 'attribution snapshot constraint missing or invalid';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            VALUES
                ('public.reject_attribution_snapshot_version_update()'),
                ('public.mark_attribution_input_dirty(text,text,text)'),
                ('public.mark_attribution_account_insert_dirty()'),
                ('public.mark_attribution_account_update_dirty()'),
                ('public.mark_attribution_account_delete_dirty()'),
                ('public.mark_attribution_input_batch_pending(text,text)'),
                ('public.mark_attribution_global_input_dirty()')
        ) AS expected(function_signature)
        WHERE to_regprocedure(expected.function_signature) IS NULL
    ) THEN
        RAISE EXCEPTION 'attribution snapshot function missing';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            VALUES
                (
                    'attribution_snapshot_versions',
                    'trg_attribution_snapshot_versions_immutable',
                    'public.reject_attribution_snapshot_version_update()',
                    19,
                    NULL,
                    NULL
                ),
                (
                    'account_trades',
                    'trg_account_trades_attribution_insert',
                    'public.mark_attribution_account_insert_dirty()',
                    4,
                    'account_trades',
                    NULL
                ),
                (
                    'account_trades',
                    'trg_account_trades_attribution_update',
                    'public.mark_attribution_account_update_dirty()',
                    16,
                    'account_trades',
                    NULL
                ),
                (
                    'account_trades',
                    'trg_account_trades_attribution_delete',
                    'public.mark_attribution_account_delete_dirty()',
                    8,
                    'account_trades',
                    NULL
                ),
                (
                    'account_cash_flows',
                    'trg_account_cash_flows_attribution_insert',
                    'public.mark_attribution_account_insert_dirty()',
                    4,
                    'account_cash_flows',
                    NULL
                ),
                (
                    'account_cash_flows',
                    'trg_account_cash_flows_attribution_update',
                    'public.mark_attribution_account_update_dirty()',
                    16,
                    'account_cash_flows',
                    NULL
                ),
                (
                    'account_cash_flows',
                    'trg_account_cash_flows_attribution_delete',
                    'public.mark_attribution_account_delete_dirty()',
                    8,
                    'account_cash_flows',
                    NULL
                ),
                (
                    'trade_calendar',
                    'trg_trade_calendar_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'trade_calendar',
                    'market_batch'
                ),
                (
                    'ts_daily_quotes',
                    'trg_ts_daily_quotes_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'ts_daily_quotes',
                    'market_batch'
                ),
                (
                    'ts_adj_factors',
                    'trg_ts_adj_factors_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'ts_adj_factors',
                    'market_batch'
                ),
                (
                    'index_constituents',
                    'trg_index_constituents_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'index_constituents',
                    'market_batch'
                ),
                (
                    'attribution_market_returns',
                    'trg_attribution_market_returns_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'attribution_market_returns',
                    'market_batch'
                ),
                (
                    'factor_exposures',
                    'trg_factor_exposures_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'factor_exposures',
                    'risk_batch'
                ),
                (
                    'factor_returns',
                    'trg_factor_returns_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'factor_returns',
                    'risk_batch'
                ),
                (
                    'specific_returns',
                    'trg_specific_returns_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'specific_returns',
                    'risk_batch'
                ),
                (
                    'factor_covariance',
                    'trg_factor_covariance_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'factor_covariance',
                    'risk_batch'
                ),
                (
                    'specific_risk',
                    'trg_specific_risk_attribution_dirty',
                    'public.mark_attribution_global_input_dirty()',
                    28,
                    'specific_risk',
                    'risk_batch'
                )
        ) AS expected(
            table_name,
            trigger_name,
            function_signature,
            trigger_type,
            first_argument,
            second_argument
        )
        LEFT JOIN pg_trigger AS trigger_state
          ON trigger_state.tgrelid = to_regclass(
              format('public.%I', expected.table_name)
          )
         AND trigger_state.tgname = expected.trigger_name
         AND NOT trigger_state.tgisinternal
        WHERE trigger_state.oid IS NULL
           OR trigger_state.tgenabled = 'D'
           OR trigger_state.tgfoid IS DISTINCT FROM
              to_regprocedure(expected.function_signature)
           OR trigger_state.tgtype <> expected.trigger_type
           OR encode(trigger_state.tgargs, 'escape') IS DISTINCT FROM
              CASE
                  WHEN expected.first_argument IS NULL THEN ''
                  ELSE
                      expected.first_argument || chr(92) || '000'
                      || CASE
                          WHEN expected.second_argument IS NULL THEN ''
                          ELSE
                              expected.second_argument || chr(92) || '000'
                      END
              END
    ) THEN
        RAISE EXCEPTION 'attribution snapshot trigger missing or invalid';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            VALUES
                ('attribution_input_dirty_guards', 'idx_attribution_input_dirty_due'),
                ('attribution_snapshot_identities', 'idx_attribution_snapshot_identities_owner'),
                ('attribution_snapshot_attempts', 'idx_attribution_snapshot_attempts_identity_time'),
                ('attribution_snapshot_attempts', 'idx_attribution_snapshot_attempts_running_lease'),
                ('attribution_snapshot_states', 'idx_attribution_snapshot_states_running_lease')
        ) AS expected(table_name, index_name)
        LEFT JOIN pg_class AS index_relation
          ON index_relation.oid = to_regclass(
              format('public.%I', expected.index_name)
          )
        LEFT JOIN pg_index AS index_state
          ON index_state.indexrelid = index_relation.oid
         AND index_state.indrelid = to_regclass(
             format('public.%I', expected.table_name)
         )
        WHERE index_state.indexrelid IS NULL
           OR NOT index_state.indisvalid
           OR NOT index_state.indisready
    ) THEN
        RAISE EXCEPTION 'attribution snapshot index missing or invalid';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            VALUES
                ('investment_accounts', 'uq_investment_accounts_id_user'),
                ('attribution_input_generations', 'pk_attribution_input_generations'),
                ('attribution_input_dirty_guards', 'pk_attribution_input_dirty_guards'),
                ('attribution_snapshot_identities', 'pk_attribution_snapshot_identities'),
                ('attribution_snapshot_identities', 'uq_attribution_snapshot_identity'),
                ('attribution_snapshot_versions', 'pk_attribution_snapshot_versions'),
                ('attribution_snapshot_versions', 'uq_attribution_snapshot_version_input'),
                ('attribution_snapshot_versions', 'uq_attribution_snapshot_version_identity'),
                ('attribution_snapshot_attempts', 'pk_attribution_snapshot_attempts'),
                ('attribution_snapshot_states', 'pk_attribution_snapshot_states')
        ) AS expected(table_name, constraint_name)
        LEFT JOIN pg_constraint AS constraint_state
          ON constraint_state.conrelid = to_regclass(
              format('public.%I', expected.table_name)
          )
         AND constraint_state.conname = expected.constraint_name
         AND constraint_state.contype IN ('p', 'u')
        LEFT JOIN pg_index AS index_state
          ON index_state.indexrelid = constraint_state.conindid
         AND index_state.indrelid = constraint_state.conrelid
        WHERE constraint_state.oid IS NULL
           OR constraint_state.conindid = 0
           OR index_state.indexrelid IS NULL
           OR NOT index_state.indisvalid
           OR NOT index_state.indisready
    ) THEN
        RAISE EXCEPTION 'attribution constraint backing index missing or invalid';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM (
            VALUES
                ('attribution_input_generations'),
                ('attribution_input_dirty_guards'),
                ('attribution_snapshot_identities'),
                ('attribution_snapshot_versions'),
                ('attribution_snapshot_attempts'),
                ('attribution_snapshot_states'),
                ('data_sync_units')
        ) AS expected(table_name)
        LEFT JOIN pg_stat_all_tables AS table_stats
          ON table_stats.schemaname = 'public'
         AND table_stats.relname = expected.table_name
        WHERE table_stats.relid IS NULL
           OR table_stats.last_analyze IS NULL
    ) THEN
        RAISE EXCEPTION 'required table ANALYZE evidence missing';
    END IF;
END
$verify$;

COMMIT;
\echo schema_verification=PASS
