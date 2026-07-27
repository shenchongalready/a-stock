# Initialization snapshot only. 快照仅供初始化·Alembic 为准(2026-07-09 清理注)。
#
# Alembic migrations under alembic/versions are the single authority for
# schema evolution. Keep this file as a bootstrapping/full-snapshot aid for
# local initialization tests; any new table, column, index, constraint, or
# policy must be introduced through an Alembic revision first.
CORE_SCHEMA_SQL = """

CREATE SEQUENCE IF NOT EXISTS positions_id_seq START 1;
CREATE TABLE IF NOT EXISTS positions (
    id BIGINT PRIMARY KEY DEFAULT nextval('positions_id_seq'),
    family_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    account_id BIGINT NOT NULL,
    portfolio_id BIGINT NOT NULL,
    ts_code VARCHAR NOT NULL,
    stock_name VARCHAR,
    quantity DECIMAL(20, 4) NOT NULL DEFAULT 0,
    available_quantity DECIMAL(20, 4) NOT NULL DEFAULT 0,
    avg_cost DECIMAL(20, 4) NOT NULL DEFAULT 0,
    latest_price DECIMAL(20, 4),
    market_value DECIMAL(20, 4),
    floating_pnl DECIMAL(20, 4),
    floating_pnl_ratio DECIMAL(20, 8),
    target_price DECIMAL(20, 4),
    stop_loss_price DECIMAL(20, 4),
    strategy_tags VARCHAR,
    watch_conditions VARCHAR,
    status VARCHAR NOT NULL DEFAULT 'ACTIVE',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(portfolio_id, ts_code)
);

CREATE SEQUENCE IF NOT EXISTS watchlist_id_seq START 1;
CREATE TABLE IF NOT EXISTS watchlist (
    id BIGINT PRIMARY KEY DEFAULT nextval('watchlist_id_seq'),
    family_id BIGINT,
    user_id BIGINT NOT NULL,
    account_id BIGINT,
    portfolio_id BIGINT,
    ts_code VARCHAR NOT NULL,
    stock_name VARCHAR,
    group_id BIGINT,
    source VARCHAR NOT NULL DEFAULT 'MANUAL',
    note VARCHAR,
    status VARCHAR NOT NULL DEFAULT 'ACTIVE',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(portfolio_id, ts_code)
);

CREATE SEQUENCE IF NOT EXISTS themes_id_seq START 1;
CREATE TABLE IF NOT EXISTS themes (
    id BIGINT PRIMARY KEY DEFAULT nextval('themes_id_seq'),
    family_id BIGINT,
    user_id BIGINT,
    slug VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    name_en VARCHAR,
    category VARCHAR,
    parent_id BIGINT,
    kind VARCHAR NOT NULL DEFAULT 'USER',
    description VARCHAR,
    sort_order INTEGER NOT NULL DEFAULT 100,
    status VARCHAR NOT NULL DEFAULT 'ACTIVE',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(slug)
);

CREATE SEQUENCE IF NOT EXISTS theme_members_id_seq START 1;
CREATE TABLE IF NOT EXISTS theme_members (
    id BIGINT PRIMARY KEY DEFAULT nextval('theme_members_id_seq'),
    theme_id BIGINT NOT NULL,
    ts_code VARCHAR NOT NULL,
    stock_name VARCHAR,
    weight DECIMAL(20,8),
    source VARCHAR,
    note VARCHAR,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(theme_id, ts_code)
);

CREATE SEQUENCE IF NOT EXISTS watchlist_groups_id_seq START 1;
CREATE TABLE IF NOT EXISTS watchlist_groups (
    id BIGINT PRIMARY KEY DEFAULT nextval('watchlist_groups_id_seq'),
    family_id BIGINT,
    user_id BIGINT NOT NULL,
    account_id BIGINT,
    portfolio_id BIGINT,
    name VARCHAR NOT NULL,
    kind VARCHAR NOT NULL DEFAULT 'CUSTOM',
    theme_id BIGINT,
    sort_order INTEGER NOT NULL DEFAULT 100,
    status VARCHAR NOT NULL DEFAULT 'ACTIVE',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS trade_plans_id_seq START 1;
CREATE TABLE IF NOT EXISTS trade_plans (
    id BIGINT PRIMARY KEY DEFAULT nextval('trade_plans_id_seq'),
    family_id BIGINT,
    user_id BIGINT NOT NULL,
    account_id BIGINT,
    portfolio_id BIGINT,
    ts_code VARCHAR NOT NULL,
    stock_name VARCHAR,
    direction VARCHAR NOT NULL,
    source_report_id BIGINT,
    source_recommendation_id BIGINT,
    audit_id VARCHAR,
    external_audit_id VARCHAR,
    citations JSON,
    confidence DECIMAL(4,3),
    plan_price DECIMAL(20,4),
    position_pct DECIMAL(20,8), -- 计划仓位占比(0–1 小数)
    position_shares DECIMAL(20,4),
    stop_loss_price DECIMAL(20,4),
    take_profit_price DECIMAL(20,4),
    valid_until DATE,
    rationale VARCHAR,
    status VARCHAR NOT NULL DEFAULT 'DRAFT',
    linked_trade_id BIGINT,
    filled_at TIMESTAMP,
    filled_price DECIMAL(20,4),
    filled_shares DECIMAL(20,4) NOT NULL DEFAULT 0,
    fill_count INTEGER NOT NULL DEFAULT 0,
    realized_pnl DECIMAL(20,4),
    realized_pnl_ratio DECIMAL(20,8),
    simulated_pnl DECIMAL(20,4),
    simulated_return_ratio DECIMAL(20,8),
    evaluated_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_trade_plans_portfolio_status ON trade_plans(portfolio_id, status);
CREATE INDEX IF NOT EXISTS idx_trade_plans_ts_code ON trade_plans(ts_code, status);
CREATE INDEX IF NOT EXISTS idx_trade_plans_report ON trade_plans(source_report_id);

CREATE TABLE IF NOT EXISTS trade_plan_fills (
    plan_id BIGINT NOT NULL REFERENCES trade_plans(id) ON DELETE CASCADE,
    trade_id BIGINT NOT NULL REFERENCES account_trades(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT pk_trade_plan_fills PRIMARY KEY (plan_id, trade_id),
    CONSTRAINT uq_trade_plan_fills_trade_id UNIQUE (trade_id)
);

CREATE TABLE IF NOT EXISTS account_trade_reviews (
    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    legacy_review_id BIGINT,
    user_id BIGINT NOT NULL,
    account_id BIGINT NOT NULL,
    trade_id BIGINT NOT NULL,
    ts_code VARCHAR(24) NOT NULL,
    review_date DATE NOT NULL,
    mistake_tags TEXT,
    lesson TEXT,
    next_action TEXT,
    score INTEGER,
    llm_summary TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_account_trade_reviews_legacy
ON account_trade_reviews(legacy_review_id)
WHERE legacy_review_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_account_trade_reviews_account
ON account_trade_reviews(account_id, review_date);
CREATE INDEX IF NOT EXISTS idx_account_trade_reviews_user_date_id
ON account_trade_reviews(user_id, review_date DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_account_trade_reviews_user_account_date_id
ON account_trade_reviews(user_id, account_id, review_date DESC, id DESC);

CREATE SEQUENCE IF NOT EXISTS alert_rules_id_seq START 1;
CREATE TABLE IF NOT EXISTS alert_rules (
    id BIGINT PRIMARY KEY DEFAULT nextval('alert_rules_id_seq'),
    family_id BIGINT,
    user_id BIGINT NOT NULL,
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
);
CREATE INDEX IF NOT EXISTS idx_alert_rules_active ON alert_rules(status, ts_code);
CREATE INDEX IF NOT EXISTS idx_alert_rules_user ON alert_rules(user_id, status);

CREATE SEQUENCE IF NOT EXISTS alert_triggers_id_seq START 1;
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
);
CREATE INDEX IF NOT EXISTS idx_alert_triggers_rule ON alert_triggers(rule_id, triggered_at);

CREATE SEQUENCE IF NOT EXISTS action_queue_id_seq START 1;
CREATE TABLE IF NOT EXISTS action_queue (
    id BIGINT PRIMARY KEY DEFAULT nextval('action_queue_id_seq'),
    family_id BIGINT,
    user_id BIGINT NOT NULL,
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
);
CREATE INDEX IF NOT EXISTS idx_action_queue_user_status ON action_queue(user_id, status, priority);
CREATE UNIQUE INDEX IF NOT EXISTS uq_action_queue_source ON action_queue(source_type, source_id);

CREATE TABLE IF NOT EXISTS financial_indicators (
    ts_code VARCHAR NOT NULL,
    end_date DATE NOT NULL,
    ann_date DATE NOT NULL,
    report_type VARCHAR NOT NULL DEFAULT '',
    update_flag VARCHAR,
    roe DECIMAL(20, 8),
    grossprofit_margin DECIMAL(20, 8),
    netprofit_margin DECIMAL(20, 8),
    debt_to_assets DECIMAL(20, 8),
    current_ratio DECIMAL(20, 8),
    quick_ratio DECIMAL(20, 8),
    eps DECIMAL(20, 8),
    bps DECIMAL(20, 8),
    ocfps DECIMAL(20, 8),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(ts_code, end_date, ann_date, report_type)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_news_articles_url_hash ON news_articles(url_hash) WHERE url_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_news_active_norm_title_time
ON news_articles (
    regexp_replace(normalize(COALESCE(title, ''), NFKC), '[[:space:]]+', '', 'g'),
    COALESCE(published_at, created_at) DESC
)
WHERE COALESCE(source_status, 'ACTIVE') <> 'RETRACTED';

CREATE SEQUENCE IF NOT EXISTS news_theme_tags_id_seq START 1;
CREATE TABLE IF NOT EXISTS news_theme_tags (
    id BIGINT PRIMARY KEY DEFAULT nextval('news_theme_tags_id_seq'),
    news_id BIGINT,
    theme_id BIGINT NOT NULL,
    confidence DECIMAL(4,3),
    tagged_by VARCHAR NOT NULL,
    evidence VARCHAR,
    audit_id VARCHAR,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(news_id, theme_id)
);

CREATE SEQUENCE IF NOT EXISTS macro_event_probabilities_id_seq START 1;
CREATE TABLE IF NOT EXISTS macro_event_probabilities (
    id BIGINT PRIMARY KEY DEFAULT nextval('macro_event_probabilities_id_seq'),
    source VARCHAR NOT NULL DEFAULT 'polymarket',
    market_slug VARCHAR NOT NULL,
    question VARCHAR NOT NULL,
    category VARCHAR,
    outcome VARCHAR NOT NULL,
    probability DECIMAL(6,5),
    volume DECIMAL(28,4),
    end_date DATE,
    resolved BOOLEAN DEFAULT FALSE,
    raw JSON,
    fetched_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source, market_slug, outcome)
);

CREATE SEQUENCE IF NOT EXISTS announcement_insights_id_seq START 1;
CREATE TABLE IF NOT EXISTS announcement_insights (
    id BIGINT PRIMARY KEY DEFAULT nextval('announcement_insights_id_seq'),
    legacy_news_id BIGINT,
    news_id BIGINT,
    announcement_id VARCHAR,
    ts_code VARCHAR,
    stock_name VARCHAR,
    announcement_type VARCHAR,
    title VARCHAR,
    key_points JSON,
    metrics JSON,
    risk_level VARCHAR,
    parsed_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stock_concept_attributions (
    ts_code VARCHAR PRIMARY KEY,
    stock_name VARCHAR,
    industry VARCHAR,
    concepts JSON,
    leadership JSON,
    source VARCHAR,
    fetched_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS reports_id_seq START 1;
CREATE TABLE IF NOT EXISTS reports (
    id BIGINT PRIMARY KEY DEFAULT nextval('reports_id_seq'),
    family_id BIGINT,
    user_id BIGINT,
    account_id BIGINT,
    portfolio_id BIGINT,
    report_type VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    content_markdown VARCHAR NOT NULL,
    file_path VARCHAR,
    subject_ts_code VARCHAR(24),
    sections JSON,
    citations JSON,
    confidence DECIMAL(20,8),
    model VARCHAR,
    audit_id VARCHAR,
    external_audit_id VARCHAR,
    missing_sections JSON,
    status VARCHAR NOT NULL DEFAULT 'DRAFT',
    generated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS llm_calls_id_seq START 1;
CREATE TABLE IF NOT EXISTS llm_calls (
    id BIGINT PRIMARY KEY DEFAULT nextval('llm_calls_id_seq'),
    family_id BIGINT,
    user_id BIGINT,
    provider VARCHAR,
    model VARCHAR,
    task_type VARCHAR NOT NULL,
    prompt_hash VARCHAR,
    response_hash VARCHAR,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    latency_ms INTEGER,
    status VARCHAR NOT NULL,
    error_message VARCHAR,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS llm_raw_captures_id_seq START 1;
CREATE TABLE IF NOT EXISTS llm_raw_captures (
    id BIGINT PRIMARY KEY DEFAULT nextval('llm_raw_captures_id_seq'),
    llm_call_id BIGINT,
    task_type VARCHAR NOT NULL,
    model VARCHAR,
    feature VARCHAR,
    user_id BIGINT,
    prompt_hash VARCHAR NOT NULL,
    response_hash VARCHAR,
    raw_request JSONB NOT NULL,
    raw_response TEXT,
    captured_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE SEQUENCE IF NOT EXISTS llm_usage_records_id_seq START 1;
CREATE TABLE IF NOT EXISTS llm_usage_records (
    id BIGINT NOT NULL DEFAULT nextval('llm_usage_records_id_seq'),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    feature VARCHAR(128) NOT NULL,
    provider VARCHAR(128),
    model VARCHAR(128),
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    token_status VARCHAR(16) NOT NULL,
    cost_est DECIMAL(20, 8),
    cost_currency VARCHAR(8) NOT NULL DEFAULT 'USD',
    cost_status VARCHAR(16) NOT NULL,
    ts_code VARCHAR(24),
    user_id BIGINT,
    task_type VARCHAR(128),
    task_id VARCHAR(128),
    status VARCHAR(32) NOT NULL,
    latency_ms INTEGER,
    error_class VARCHAR(128),
    error_message VARCHAR,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (occurred_at, id)
);

CREATE SEQUENCE IF NOT EXISTS import_batches_id_seq START 1;
CREATE TABLE IF NOT EXISTS import_batches (
    id BIGINT PRIMARY KEY DEFAULT nextval('import_batches_id_seq'),
    family_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    account_id BIGINT,
    source_type VARCHAR NOT NULL,
    file_path VARCHAR,
    status VARCHAR NOT NULL DEFAULT 'PENDING',
    total_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS raw_import_records_id_seq START 1;
CREATE TABLE IF NOT EXISTS raw_import_records (
    id BIGINT PRIMARY KEY DEFAULT nextval('raw_import_records_id_seq'),
    batch_id BIGINT NOT NULL,
    row_number INTEGER,
    raw_payload VARCHAR NOT NULL,
    parsed_payload VARCHAR,
    status VARCHAR NOT NULL DEFAULT 'PENDING',
    error_message VARCHAR,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS shadow_accounts_id_seq START 1;
CREATE TABLE IF NOT EXISTS shadow_accounts (
    id BIGINT PRIMARY KEY DEFAULT nextval('shadow_accounts_id_seq'),
    family_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    account_id BIGINT,
    import_batch_id BIGINT,
    inferred_strategy JSON NOT NULL DEFAULT '{}',
    confidence DECIMAL(4,3),
    backtest_run_id VARCHAR,
    actual_summary JSON NOT NULL DEFAULT '{}',
    audit_id VARCHAR,
    status VARCHAR NOT NULL DEFAULT 'SUCCEEDED',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS factor_direction_monitor_snapshots_id_seq START 1;
CREATE TABLE IF NOT EXISTS factor_direction_monitor_snapshots (
    id BIGINT PRIMARY KEY DEFAULT nextval('factor_direction_monitor_snapshots_id_seq'),
    as_of DATE NOT NULL,
    status VARCHAR NOT NULL,
    direction_report JSON NOT NULL DEFAULT '{}',
    economic_explanation JSON NOT NULL DEFAULT '{}',
    orthogonality_verdict JSON NOT NULL DEFAULT '{}',
    report_snapshot JSON NOT NULL DEFAULT '{}',
    missing JSON NOT NULL DEFAULT '{}',
    provenance JSON NOT NULL DEFAULT '{}',
    execution_guard JSON NOT NULL DEFAULT '{"read_only": true}',
    audit_id VARCHAR,
    read_only BOOLEAN NOT NULL DEFAULT TRUE,
    execution_status VARCHAR NOT NULL DEFAULT 'READ_ONLY_NOT_EXECUTABLE',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS system_health_snapshots_id_seq START 1;
CREATE TABLE IF NOT EXISTS system_health_snapshots (
    id BIGINT NOT NULL DEFAULT nextval('system_health_snapshots_id_seq'),
    as_of TIMESTAMPTZ NOT NULL,
    status VARCHAR(16) NOT NULL,
    reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
    signals JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (as_of, id)
);

CREATE SEQUENCE IF NOT EXISTS notification_logs_id_seq START 1;
CREATE TABLE IF NOT EXISTS notification_logs (
    id BIGINT PRIMARY KEY DEFAULT nextval('notification_logs_id_seq'),
    family_id BIGINT,
    user_id BIGINT,
    account_id BIGINT,
    report_id BIGINT,
    channel VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    target VARCHAR,
    status VARCHAR NOT NULL,
    error_message VARCHAR,
    response_payload VARCHAR,
    attempt_count INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE SEQUENCE IF NOT EXISTS trade_evidence_id_seq START 1;
CREATE TABLE IF NOT EXISTS trade_evidence (
    id BIGINT PRIMARY KEY DEFAULT nextval('trade_evidence_id_seq'),
    family_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    trade_id BIGINT,
    batch_id BIGINT,
    evidence_type VARCHAR NOT NULL,
    file_path VARCHAR,
    ocr_text VARCHAR,
    confidence_score DECIMAL(10, 4),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_positions_portfolio ON positions(portfolio_id);
CREATE INDEX IF NOT EXISTS idx_positions_ts_code ON positions(ts_code);
CREATE INDEX IF NOT EXISTS idx_theme_members_theme ON theme_members(theme_id);
CREATE INDEX IF NOT EXISTS idx_financial_indicators_ts_end ON financial_indicators(ts_code, end_date);
CREATE INDEX IF NOT EXISTS idx_financial_indicators_ts_end_ann ON financial_indicators(ts_code, end_date DESC, ann_date DESC, update_flag DESC, report_type DESC);
CREATE INDEX IF NOT EXISTS idx_income_statements_ts_end_ann ON income_statements(ts_code, end_date DESC, ann_date DESC, update_flag DESC, report_type DESC);
CREATE INDEX IF NOT EXISTS idx_balance_sheets_ts_end_ann ON balance_sheets(ts_code, end_date DESC, ann_date DESC, update_flag DESC, report_type DESC);
CREATE INDEX IF NOT EXISTS idx_cashflow_statements_ts_end_ann ON cashflow_statements(ts_code, end_date DESC, ann_date DESC, update_flag DESC, report_type DESC);
CREATE INDEX IF NOT EXISTS idx_news_theme_tags_theme ON news_theme_tags(theme_id);
-- idx_news_events_news_type 在 db_init.py 的迁移里建（依赖 news_type 列，旧库需先 ALTER）
CREATE INDEX IF NOT EXISTS idx_reports_portfolio_type ON reports(portfolio_id, report_type);
CREATE INDEX IF NOT EXISTS idx_llm_calls_task_created ON llm_calls(task_type, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_raw_captures_captured_at ON llm_raw_captures(captured_at DESC);
CREATE INDEX IF NOT EXISTS idx_llm_raw_captures_llm_call ON llm_raw_captures(llm_call_id);
CREATE INDEX IF NOT EXISTS idx_llm_raw_captures_prompt_hash ON llm_raw_captures(prompt_hash);
CREATE INDEX IF NOT EXISTS idx_llm_usage_records_feature_time ON llm_usage_records(feature, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_llm_usage_records_user_time ON llm_usage_records(user_id, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_llm_usage_records_model_time ON llm_usage_records(model, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_import_batches_user ON import_batches(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_raw_import_records_batch ON raw_import_records(batch_id);
CREATE INDEX IF NOT EXISTS idx_shadow_accounts_user ON shadow_accounts(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_shadow_accounts_batch ON shadow_accounts(import_batch_id);
CREATE INDEX IF NOT EXISTS idx_shadow_accounts_backtest ON shadow_accounts(backtest_run_id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_factor_direction_monitor_snapshot_audit ON factor_direction_monitor_snapshots(audit_id) WHERE audit_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_factor_direction_monitor_snapshots_as_of ON factor_direction_monitor_snapshots(as_of DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_system_health_snapshots_status_asof ON system_health_snapshots(status, as_of DESC);
CREATE INDEX IF NOT EXISTS idx_trade_evidence_trade ON trade_evidence(trade_id);
CREATE INDEX IF NOT EXISTS idx_notification_logs_report ON notification_logs(report_id, channel);
CREATE INDEX IF NOT EXISTS idx_notification_logs_status ON notification_logs(status, created_at);

CREATE TABLE IF NOT EXISTS instruments (
    ts_code VARCHAR PRIMARY KEY,
    instrument_type VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    exchange VARCHAR,
    currency VARCHAR NOT NULL DEFAULT 'CNY',
    list_date DATE,
    delist_date DATE,
    extra VARCHAR,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_instruments_type ON instruments(instrument_type);

CREATE TABLE IF NOT EXISTS income_statements (
    ts_code VARCHAR NOT NULL,
    end_date DATE NOT NULL,
    ann_date DATE NOT NULL,
    report_type VARCHAR NOT NULL DEFAULT '',
    update_flag VARCHAR,
    total_revenue DECIMAL(28, 4),
    revenue DECIMAL(28, 4),
    oper_cost DECIMAL(28, 4),
    operate_profit DECIMAL(28, 4),
    total_profit DECIMAL(28, 4),
    n_income DECIMAL(28, 4),
    n_income_attr_p DECIMAL(28, 4),
    sell_exp DECIMAL(28, 4),
    admin_exp DECIMAL(28, 4),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(ts_code, end_date, ann_date, report_type)
);
CREATE TABLE IF NOT EXISTS balance_sheets (
    ts_code VARCHAR NOT NULL,
    end_date DATE NOT NULL,
    ann_date DATE NOT NULL,
    report_type VARCHAR NOT NULL DEFAULT '',
    update_flag VARCHAR,
    total_assets DECIMAL(28, 4),
    total_liab DECIMAL(28, 4),
    total_hldr_eqy_inc_min_int DECIMAL(28, 4),
    money_cap DECIMAL(28, 4),
    accounts_receiv DECIMAL(28, 4),
    inventories DECIMAL(28, 4),
    total_cur_assets DECIMAL(28, 4),
    total_cur_liab DECIMAL(28, 4),
    undistr_porfit DECIMAL(28, 4),
    surplus_rese DECIMAL(28, 4),
    fix_assets DECIMAL(28, 4),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(ts_code, end_date, ann_date, report_type)
);
CREATE TABLE IF NOT EXISTS cashflow_statements (
    ts_code VARCHAR NOT NULL,
    end_date DATE NOT NULL,
    ann_date DATE NOT NULL,
    report_type VARCHAR NOT NULL DEFAULT '',
    update_flag VARCHAR,
    n_cashflow_act DECIMAL(28, 4),
    n_cashflow_inv_act DECIMAL(28, 4),
    n_cash_flows_fnc_act DECIMAL(28, 4),
    c_fr_sale_sg DECIMAL(28, 4),
    free_cashflow DECIMAL(28, 4),
    depr_fa_coga_dpba DECIMAL(28, 4),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(ts_code, end_date, ann_date, report_type)
);

CREATE SEQUENCE IF NOT EXISTS system_recommendations_id_seq START 1;
CREATE TABLE IF NOT EXISTS system_recommendations (
    id BIGINT PRIMARY KEY DEFAULT nextval('system_recommendations_id_seq'),
    family_id BIGINT,
    user_id BIGINT,
    account_id BIGINT,
    portfolio_id BIGINT,
    report_id BIGINT,
    ts_code VARCHAR NOT NULL,
    action VARCHAR NOT NULL,
    rationale VARCHAR,
    recommended_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    horizon_days INTEGER NOT NULL DEFAULT 30,
    reference_price DECIMAL(20, 4),
    target_price DECIMAL(20, 4),
    stop_loss_price DECIMAL(20, 4),
    status VARCHAR NOT NULL DEFAULT 'OPEN',
    actual_return DECIMAL(20, 8),
    evaluated_at TIMESTAMP,
    notes VARCHAR
);
CREATE INDEX IF NOT EXISTS idx_system_recommendations_status ON system_recommendations(status, ts_code);

-- ETF 日线（与 A 股 daily_quotes 分表存储，避免混淆 ts_code 命名规则）
CREATE TABLE IF NOT EXISTS fund_daily (
    ts_code VARCHAR NOT NULL,
    trade_date DATE NOT NULL,
    open DECIMAL(20, 4),
    high DECIMAL(20, 4),
    low DECIMAL(20, 4),
    close DECIMAL(20, 4),
    pre_close DECIMAL(20, 4),
    change DECIMAL(20, 4),
    pct_chg DECIMAL(20, 8),
    vol DECIMAL(20, 4),
    amount DECIMAL(20, 4),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(ts_code, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_fund_daily_ts_date ON fund_daily(ts_code, trade_date);
CREATE INDEX IF NOT EXISTS idx_fund_daily_date ON fund_daily(trade_date);

-- 交易日历（用于驱动按日同步循环）
CREATE TABLE IF NOT EXISTS trade_calendar (
    cal_date DATE PRIMARY KEY,
    is_open INTEGER NOT NULL,
    pretrade_date DATE,
    exchange VARCHAR DEFAULT 'SSE',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_trade_calendar_open ON trade_calendar(is_open, cal_date);

-- 数据同步进度（按交易日 × 数据集追踪），用于断点续传 + 前端进度展示
CREATE TABLE IF NOT EXISTS data_sync_progress (
    dataset VARCHAR NOT NULL,        -- daily / daily_basic / fund_daily
    trade_date DATE NOT NULL,
    status VARCHAR NOT NULL,         -- PENDING / RUNNING / OK / FAIL / SKIPPED
    rows_synced INTEGER NOT NULL DEFAULT 0,
    error_message VARCHAR,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(dataset, trade_date)
);

-- 同步任务（一次 backfill / incremental 的总体快照）
CREATE SEQUENCE IF NOT EXISTS sync_jobs_id_seq START 1;
CREATE TABLE IF NOT EXISTS sync_jobs (
    id BIGINT PRIMARY KEY DEFAULT nextval('sync_jobs_id_seq'),
    job_type VARCHAR NOT NULL,       -- backfill / incremental / calendar / instruments
    datasets VARCHAR,                -- 逗号分隔
    start_date DATE,
    end_date DATE,
    status VARCHAR NOT NULL DEFAULT 'RUNNING',  -- RUNNING / DONE / FAILED / CANCELLED
    total_days INTEGER NOT NULL DEFAULT 0,
    done_days INTEGER NOT NULL DEFAULT 0,
    fail_days INTEGER NOT NULL DEFAULT 0,
    total_rows INTEGER NOT NULL DEFAULT 0,
    started_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP,
    error_message VARCHAR
);

-- 外部数据源最近一次健康检查
CREATE TABLE IF NOT EXISTS data_source_health (
    source_key VARCHAR PRIMARY KEY,
    label VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    latency_ms INTEGER,
    http_status INTEGER,
    sample_size INTEGER,
    error_message VARCHAR,
    endpoint VARCHAR,
    last_success_at TIMESTAMP,
    checked_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 数据源健康历史（Timescale lifecycle policy 由 Alembic 114 管理）
CREATE TABLE IF NOT EXISTS provider_health_history (
    id BIGINT GENERATED BY DEFAULT AS IDENTITY,
    observed_at TIMESTAMPTZ NOT NULL,
    source_kind VARCHAR(40) NOT NULL,
    source_key VARCHAR(160) NOT NULL,
    dataset VARCHAR(160),
    status VARCHAR(40) NOT NULL,
    latency_ms INTEGER,
    sample_size INTEGER,
    query_version VARCHAR(64) NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (observed_at, id)
);
CREATE INDEX IF NOT EXISTS idx_provider_health_history_source_time
ON provider_health_history(source_kind, source_key, observed_at DESC);

-- 调度任务执行审计
CREATE SEQUENCE IF NOT EXISTS job_runs_id_seq START 1;
CREATE TABLE IF NOT EXISTS job_runs (
    id BIGINT PRIMARY KEY DEFAULT nextval('job_runs_id_seq'),
    job_name VARCHAR NOT NULL,
    triggered_by VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    started_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP,
    latency_ms INTEGER,
    attempt_count INTEGER NOT NULL DEFAULT 1,
    result_payload VARCHAR,
    error_message VARCHAR,
    scheduled_slot TIMESTAMPTZ,
    owner_id VARCHAR(160),
    claim_token VARCHAR(64)
);
CREATE INDEX IF NOT EXISTS idx_job_runs_job_started ON job_runs(job_name, started_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_job_runs_cron_slot
ON job_runs(job_name, scheduled_slot)
WHERE triggered_by = 'cron' AND scheduled_slot IS NOT NULL;
"""

EVENT_DRIVEN_SCHEMA_SQL = """
-- 全局实体归一（OpenFIGI 主导）
CREATE TABLE IF NOT EXISTS global_entities (
    entity_id        VARCHAR PRIMARY KEY,
    figi             VARCHAR,
    composite_figi   VARCHAR,
    name             VARCHAR NOT NULL,
    entity_type      VARCHAR,
    country          VARCHAR,
    ticker           VARCHAR,
    exchange         VARCHAR,
    aliases          JSON,
    figi_resolved    BOOLEAN DEFAULT FALSE,
    last_resolved_at TIMESTAMP,
    created_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_ge_name   ON global_entities(name);
CREATE INDEX IF NOT EXISTS idx_ge_ticker ON global_entities(ticker);
CREATE INDEX IF NOT EXISTS idx_ge_figi   ON global_entities(figi);

-- 结构化事件（核心表）

-- 事件叙事链快照（规则聚合产出）
CREATE SEQUENCE IF NOT EXISTS event_narratives_id_seq START 1;
CREATE TABLE IF NOT EXISTS event_narratives (
    id                BIGINT PRIMARY KEY DEFAULT nextval('event_narratives_id_seq'),
    slug              VARCHAR(160) UNIQUE NOT NULL,
    name              VARCHAR(240) NOT NULL,
    summary           VARCHAR,
    category          VARCHAR(80),
    time_start        TIMESTAMP,
    time_end          TIMESTAMP,
    impact_level      VARCHAR(40),
    confidence        DECIMAL(4,3),
    member_event_ids  JSON NOT NULL DEFAULT '[]',
    tagged_by         VARCHAR(40) NOT NULL DEFAULT 'RULE',
    audit_id          VARCHAR(160),
    status            VARCHAR(40) NOT NULL DEFAULT 'ACTIVE',
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_event_narratives_status_time ON event_narratives(status, time_end);
CREATE INDEX IF NOT EXISTS idx_event_narratives_confidence ON event_narratives(confidence);

-- 事件 ↔ 全球实体（多对多）
CREATE SEQUENCE IF NOT EXISTS event_entities_id_seq START 1;
CREATE TABLE IF NOT EXISTS event_entities (
    id           BIGINT PRIMARY KEY DEFAULT nextval('event_entities_id_seq'),
    event_id     VARCHAR NOT NULL,
    entity_id    VARCHAR NOT NULL,
    role         VARCHAR,
    confidence   DECIMAL(4,3),
    metadata     JSON NOT NULL DEFAULT '{}',
    created_at   TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_ee_event  ON event_entities(event_id);
CREATE INDEX IF NOT EXISTS idx_ee_entity ON event_entities(entity_id);

-- 事件 ↔ 原始新闻（来源链）
CREATE SEQUENCE IF NOT EXISTS event_source_links_id_seq START 1;
CREATE TABLE IF NOT EXISTS event_source_links (
    id                BIGINT PRIMARY KEY DEFAULT nextval('event_source_links_id_seq'),
    event_id          VARCHAR NOT NULL,
    news_id           BIGINT,
    legacy_news_id    BIGINT,
    source_role       VARCHAR,
    similarity_score  DECIMAL(4,3),
    source            VARCHAR,
    source_type       VARCHAR,
    metadata          JSON NOT NULL DEFAULT '{}',
    created_at        TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_esl_event ON event_source_links(event_id);

-- A 股映射（迁移后由 PostgreSQL/Timescale 运行态查询）
CREATE TABLE IF NOT EXISTS a_share_mappings (
    id                  VARCHAR PRIMARY KEY,
    topic               VARCHAR NOT NULL,
    industry_chain_node VARCHAR,
    ts_code             VARCHAR NOT NULL,
    stock_name          VARCHAR,
    relation_type       VARCHAR,
    relation_strength   DECIMAL(4,3),
    evidence            VARCHAR,
    evidence_source     VARCHAR,
    validation_stats    JSONB,
    last_validated_at   TIMESTAMPTZ,
    generated_by        VARCHAR(40),
    evidence_refs       JSONB,
    status              VARCHAR(20),
    updated_at          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

"""

CORE_SCHEMA_SQL += EVENT_DRIVEN_SCHEMA_SQL

RISK_MODEL_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS factor_exposures (
    trade_date DATE NOT NULL,
    ts_code VARCHAR(24) NOT NULL,
    factor VARCHAR(80) NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (trade_date, ts_code, factor)
);
CREATE INDEX IF NOT EXISTS idx_factor_exposures_ts_factor_date ON factor_exposures(ts_code, factor, trade_date);

CREATE TABLE IF NOT EXISTS factor_returns (
    trade_date DATE NOT NULL,
    factor VARCHAR(120) NOT NULL,
    ret DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (trade_date, factor)
);
CREATE INDEX IF NOT EXISTS idx_factor_returns_factor_date ON factor_returns(factor, trade_date);

CREATE TABLE IF NOT EXISTS factor_covariance (
    trade_date DATE NOT NULL,
    factor_i VARCHAR(120) NOT NULL,
    factor_j VARCHAR(120) NOT NULL,
    cov DOUBLE PRECISION NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (trade_date, factor_i, factor_j)
);
CREATE INDEX IF NOT EXISTS idx_factor_covariance_factor_date ON factor_covariance(factor_i, factor_j, trade_date);

CREATE TABLE IF NOT EXISTS specific_risk (
    trade_date DATE NOT NULL,
    ts_code VARCHAR(24) NOT NULL,
    var DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (trade_date, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_specific_risk_ts_date ON specific_risk(ts_code, trade_date);

CREATE TABLE IF NOT EXISTS specific_returns (
    trade_date DATE NOT NULL,
    ts_code VARCHAR(24) NOT NULL,
    specific_return DOUBLE PRECISION NOT NULL,
    predicted_return DOUBLE PRECISION,
    excess_return DOUBLE PRECISION,
    industry_code VARCHAR(32),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (trade_date, ts_code)
);
CREATE INDEX IF NOT EXISTS idx_specific_returns_ts_date ON specific_returns(ts_code, trade_date);
"""

CORE_SCHEMA_SQL += RISK_MODEL_SCHEMA_SQL

ATTRIBUTION_SNAPSHOT_SCHEMA_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_investment_accounts_id_user
ON investment_accounts(id, user_id);

CREATE TABLE IF NOT EXISTS attribution_input_generations (
    domain VARCHAR(80) NOT NULL,
    scope_key VARCHAR(200) NOT NULL,
    generation BIGINT NOT NULL DEFAULT 0 CHECK (generation >= 0),
    data_as_of DATE,
    writer_epoch VARCHAR(64),
    complete BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT pk_attribution_input_generations PRIMARY KEY (domain, scope_key)
);

CREATE TABLE IF NOT EXISTS attribution_input_dirty_guards (
    domain VARCHAR(80) NOT NULL,
    scope_key VARCHAR(200) NOT NULL,
    reason VARCHAR(120) NOT NULL,
    dirty_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    due_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    cleared_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT pk_attribution_input_dirty_guards PRIMARY KEY (domain, scope_key),
    CONSTRAINT fk_attribution_input_dirty_generation
        FOREIGN KEY (domain, scope_key)
        REFERENCES attribution_input_generations(domain, scope_key)
        ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_attribution_input_dirty_due
ON attribution_input_dirty_guards(due_at, domain, scope_key)
WHERE cleared_at IS NULL;

CREATE TABLE IF NOT EXISTS attribution_snapshot_identities (
    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    user_id BIGINT NOT NULL,
    account_id BIGINT NOT NULL,
    canonical_start_date DATE NOT NULL,
    canonical_end_date DATE NOT NULL,
    benchmark_index_code VARCHAR(24) NOT NULL,
    methodology_version VARCHAR(64) NOT NULL,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT fk_attribution_snapshot_identity_owner
        FOREIGN KEY (account_id, user_id)
        REFERENCES investment_accounts(id, user_id)
        ON DELETE CASCADE,
    CONSTRAINT uq_attribution_snapshot_identity UNIQUE (
        user_id, account_id, canonical_start_date, canonical_end_date,
        benchmark_index_code, methodology_version
    ),
    CONSTRAINT ck_attribution_snapshot_identity_window
        CHECK (canonical_start_date <= canonical_end_date)
);
CREATE INDEX IF NOT EXISTS idx_attribution_snapshot_identities_owner
ON attribution_snapshot_identities(user_id, account_id, updated_at);

CREATE TABLE IF NOT EXISTS attribution_snapshot_versions (
    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    identity_id BIGINT NOT NULL
        REFERENCES attribution_snapshot_identities(id) ON DELETE CASCADE,
    input_version VARCHAR(64) NOT NULL,
    availability VARCHAR(20) NOT NULL
        CHECK (availability IN ('complete', 'partial', 'unavailable')),
    data_as_of DATE,
    internal_result JSONB NOT NULL,
    public_result JSONB NOT NULL,
    internal_checksum VARCHAR(64) NOT NULL,
    public_checksum VARCHAR(64) NOT NULL,
    coverage JSONB NOT NULL DEFAULT '{}'::jsonb,
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_attribution_snapshot_version_input
        UNIQUE (identity_id, input_version),
    CONSTRAINT uq_attribution_snapshot_version_identity
        UNIQUE (id, identity_id)
);

CREATE TABLE IF NOT EXISTS attribution_snapshot_attempts (
    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    identity_id BIGINT NOT NULL
        REFERENCES attribution_snapshot_identities(id) ON DELETE CASCADE,
    task_run_id BIGINT REFERENCES task_runs(id) ON DELETE SET NULL,
    input_version VARCHAR(64) NOT NULL,
    run_generation BIGINT NOT NULL,
    owner_token VARCHAR(64) NOT NULL,
    status VARCHAR(24) NOT NULL
        CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled', 'lease_lost')),
    lease_expires_at TIMESTAMPTZ,
    version_id BIGINT REFERENCES attribution_snapshot_versions(id) ON DELETE SET NULL,
    error_code VARCHAR(80),
    error_reference VARCHAR(80),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_attribution_snapshot_attempts_identity_time
ON attribution_snapshot_attempts(identity_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_attribution_snapshot_attempts_running_lease
ON attribution_snapshot_attempts(lease_expires_at, id)
WHERE status = 'running';

CREATE TABLE IF NOT EXISTS attribution_snapshot_states (
    identity_id BIGINT PRIMARY KEY
        REFERENCES attribution_snapshot_identities(id) ON DELETE CASCADE,
    current_version_id BIGINT,
    previous_version_id BIGINT,
    claim_generation BIGINT NOT NULL DEFAULT 0 CHECK (claim_generation >= 0),
    owner_token VARCHAR(64),
    lease_expires_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT fk_attribution_snapshot_state_current_identity
        FOREIGN KEY (current_version_id, identity_id)
        REFERENCES attribution_snapshot_versions(id, identity_id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_attribution_snapshot_state_previous_identity
        FOREIGN KEY (previous_version_id, identity_id)
        REFERENCES attribution_snapshot_versions(id, identity_id)
        ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS idx_attribution_snapshot_states_running_lease
ON attribution_snapshot_states(lease_expires_at, identity_id)
WHERE owner_token IS NOT NULL;
"""

CORE_SCHEMA_SQL += ATTRIBUTION_SNAPSHOT_SCHEMA_SQL

CORE_TABLES = [
    "fund_daily",
    "trade_calendar",
    "data_sync_progress",
    "sync_jobs",
    "data_source_health",
    "provider_health_history",
    "attribution_snapshot_identities",
    "attribution_snapshot_versions",
    "attribution_snapshot_states",
    "attribution_snapshot_attempts",
    "attribution_input_generations",
    "attribution_input_dirty_guards",
    "job_runs",
    "positions",
    "watchlist",
    "themes",
    "theme_members",
    "watchlist_groups",
    "trade_plans",
    "trade_plan_fills",
    "account_trade_reviews",
    "alert_rules",
    "alert_triggers",
    "action_queue",
    "financial_indicators",
    "news_theme_tags",
    "macro_event_probabilities",
    "announcement_insights",
    "stock_concept_attributions",
    "reports",
    "llm_calls",
    "llm_raw_captures",
    "llm_usage_records",
    "import_batches",
    "raw_import_records",
    "shadow_accounts",
    "factor_direction_monitor_snapshots",
    "system_health_snapshots",
    "trade_evidence",
    "notification_logs",
    "instruments",
    "income_statements",
    "balance_sheets",
    "cashflow_statements",
    "system_recommendations",
    # 全球事件驱动新闻系统 V3
    "global_entities",
    "event_narratives",
    "event_entities",
    "event_source_links",
    "a_share_mappings",
    "factor_exposures",
    "factor_returns",
    "factor_covariance",
    "specific_risk",
    "specific_returns",
]
