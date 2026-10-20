from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

class DailyQuotesSyncRequest(BaseModel):
    ts_code: str = Field(min_length=1)
    start_date: date | None = None
    end_date: date | None = None

class DailyBasicSyncRequest(BaseModel):
    ts_code: str = Field(min_length=1)
    start_date: date | None = None
    end_date: date | None = None

class AdjFactorSyncRequest(BaseModel):
    ts_code: str = Field(min_length=1)
    start_date: date | None = None
    end_date: date | None = None

class FinancialIndicatorSyncRequest(BaseModel):
    ts_code: str = Field(min_length=1)
    start_date: date | None = None
    end_date: date | None = None

class HoldingMarketDataSyncRequest(BaseModel):
    portfolio_id: int | None = None
    account_id: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    idempotency_key: str | None = None

class NewsSyncRequest(BaseModel):
    sources: list[str] | None = None
    limit_per_source: int = Field(default=20, ge=1, le=100)
    family_id: int | None = None
    user_id: int | None = None
    portfolio_id: int | None = None
    account_id: int | None = None
    ts_codes: list[str] | None = None
    days: int = Field(default=7, ge=1, le=365)
    idempotency_key: str | None = None

class NewsPostprocessBackfillRequest(BaseModel):
    sources: list[str] | None = None
    start_date: date | None = None
    end_date: date | None = None
    limit: int = Field(default=20000, ge=1, le=50000)
    object_limit: int | None = Field(default=5000, ge=1, le=10000)
    object_workers: int = Field(default=32, ge=1, le=32)
    run_until_empty: bool = True
    max_rounds: int = Field(default=200, ge=1, le=1000)
    include_search_vectors: bool = True
    include_versions: bool = True
    include_object_refs: bool = True
    include_raw_json: bool = True
    include_web_snapshot: bool = True
    idempotency_key: str | None = None

class WatchlistUpsertRequest(BaseModel):
    ts_code: str = Field(min_length=1)
    stock_name: str | None = None
    family_id: int | None = None
    user_id: int | None = None
    account_id: int | None = None
    portfolio_id: int | None = None
    group_id: int | None = None
    note: str | None = None
    source: str = "MANUAL"

class WatchlistBatchItem(BaseModel):
    # K-1 批量入池条目:source 必填(SCREENER/EVENT/THEME/TARGETED/MANUAL…·doc 记允许值)
    ts_code: str = Field(min_length=1)
    source: str = Field(min_length=1)
    source_ref_id: str | None = None
    note: str | None = None

class WatchlistBatchAddRequest(BaseModel):
    items: list[WatchlistBatchItem] = Field(min_length=1)

class WatchlistPatchRequest(BaseModel):
    # K-1:前端仅允许 stage='ARCHIVED'(其余流转服务端专有·K-2);note 可单改
    stage: str | None = None
    note: str | None = None

class EventDrivenWorkflowRequest(BaseModel):
    account_id: int | None = None
    sources: list[str] | None = None
    limit_per_source: int = Field(default=20, ge=1, le=100)
    news_limit: int = Field(default=80, ge=1, le=500)
    write_report: bool = True
    family_id: int | None = None
    user_id: int | None = None
    portfolio_id: int | None = None
    include_market_signals: bool = True
    validate_market: bool = True
    idempotency_key: str | None = None

class LLMChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"] = "user"
    content: str = Field(min_length=1)

class LLMChatRequest(BaseModel):
    task_type: str | None = "general_chat"
    system: str | None = None
    prompt: str | None = None
    messages: list[LLMChatMessage] | None = None
    model: str | None = None
    temperature: float = Field(default=0.3, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=8192)
    family_id: int | None = None
    user_id: int | None = None
    llm_profile_id: int | None = None

class PreMarketWorkflowRequest(BaseModel):
    account_id: int | None = None
    portfolio_id: int | None = None
    family_id: int | None = None
    user_id: int | None = None
    llm_profile_id: int | None = None
    model: str | None = None
    skip_llm: bool = False
    skip_notify: bool = False
    notify_channels: list[str] | None = None
    trade_date: str | None = None
    idempotency_key: str | None = None

class QuantFactorBenchRequest(BaseModel):
    factor_ids: list[str] = Field(min_length=1)
    ts_codes: list[str] | None = None
    start_date: date | None = None
    end_date: date | None = None
    horizon_days: int = Field(default=20, ge=1, le=120)
    window_days: int = Field(default=365, ge=60, le=3650)
    quantiles: int = Field(default=5, ge=2, le=10)
    min_samples_per_date: int = Field(default=20, ge=2, le=1000)
    max_symbols: int = Field(default=500, ge=2, le=5000)
    validation_only: bool = True
    account_id: int | None = None
    idempotency_key: str | None = None
    dispatch: bool = True
    timeout_seconds: int = Field(default=1800, ge=60, le=86400)

class QuantBacktestRunRequest(BaseModel):
    strategy: Literal["ma_cross_long_only"] = "ma_cross_long_only"
    ts_codes: list[str] = Field(min_length=1, max_length=200)
    start_date: date | None = None
    end_date: date | None = None
    params: dict[str, Any] | None = None
    initial_capital: float = Field(default=1_000_000.0, ge=1000)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    validation: dict[str, Any] | None = None
    max_symbols: int = Field(default=50, ge=1, le=200)
    account_id: int | None = None
    idempotency_key: str | None = None
    dispatch: bool = True
    timeout_seconds: int = Field(default=1800, ge=60, le=86400)

class StockAnalysisWorkflowRequest(BaseModel):
    ts_code: str = Field(min_length=1)
    family_id: int | None = None
    user_id: int | None = None
    account_id: int | None = None
    llm_profile_id: int | None = None
    model: str | None = None
    skip_llm: bool = False
    idempotency_key: str | None = None

class NotificationTestRequest(BaseModel):
    title: str = Field(default="A股智能投研系统-测试通知")
    content: str = Field(default="这是一条测试通知，可用于验证 email/pushplus/serverchan/wecom 渠道。")
    channels: list[str] | None = None
    family_id: int | None = None
    user_id: int | None = None
    account_id: int | None = None

class NotificationSendReportRequest(BaseModel):
    report_id: int
    channels: list[str] | None = None

class ReportStatusUpdate(BaseModel):
    status: Literal["DRAFT", "READY", "SENT", "ARCHIVED", "FAILED"]

class JobToggleRequest(BaseModel):
    enabled: bool

class InstrumentUpsert(BaseModel):
    ts_code: str = Field(min_length=1)
    instrument_type: Literal["STOCK_A", "ETF", "CONVERTIBLE_BOND", "STOCK_HK", "STOCK_US"]
    name: str = Field(min_length=1)
    exchange: str | None = None
    currency: str = "CNY"
    list_date: date | None = None
    delist_date: date | None = None
    extra: str | None = None

class BackupRequest(BaseModel):
    label: str | None = None

class TableExportRequest(BaseModel):
    table: str = Field(min_length=1)

class BacktestMaCrossRequest(BaseModel):
    ts_code: str = Field(min_length=1)
    fast: int = Field(default=5, ge=2, le=200)
    slow: int = Field(default=20, ge=3, le=400)
    start: date | None = None
    end: date | None = None
    limit: int = Field(default=500, ge=30, le=5000)

class BacktestRsiRequest(BaseModel):
    ts_code: str = Field(min_length=1)
    period: int = Field(default=14, ge=2, le=100)
    oversold: float = Field(default=30.0, ge=1, le=99)
    overbought: float = Field(default=70.0, ge=1, le=99)
    start: date | None = None
    end: date | None = None
    limit: int = Field(default=500, ge=30, le=5000)

class FundamentalIncrementalSyncRequest(BaseModel):
    sync_mode: Literal["vip_ann_date", "legacy_per_ts_code"] = "vip_ann_date"
    ann_date: date | None = None
    start_ann_date: date | None = None
    end_ann_date: date | None = None
    ts_codes: list[str] | None = None
    account_id: int | None = None
    user_id: int | None = None
    max_symbols: int = Field(default=300, ge=1, le=3000)
    stale_days: int = Field(default=220, ge=30, le=1460)
    lookback_days: int = Field(default=460, ge=30, le=1825)
    force: bool = False
    include_financial_indicator: bool = True
    include_income: bool = True
    include_balance: bool = True
    include_cashflow: bool = True
    workers: int | None = Field(default=None, ge=1, le=64)
    idempotency_key: str | None = None

class MarketBackfillRequest(BaseModel):
    """全市场（A股 daily + daily_basic + ETF fund_daily）历史回填。"""

    years: int | None = Field(default=None, ge=1, le=10)  # ȱʡȡ settings.market_backfill_years
    end_date: date | None = None
    datasets: list[Literal["daily", "daily_basic", "fund_daily"]] | None = None
    idempotency_key: str | None = None

class MarketIncrementalRequest(BaseModel):
    """全市场增量同步：从今天起回看 days_back 天，只补缺失的交易日。"""

    days_back: int = Field(default=7, ge=1, le=60)
    end_date: date | None = None
    datasets: list[Literal["daily", "daily_basic", "fund_daily"]] | None = None
    idempotency_key: str | None = None

class MarketRepairRequest(BaseModel):
    start_date: date | None = None
    end_date: date | None = None
    datasets: list[Literal["daily", "daily_basic", "fund_daily"]] | None = None
    idempotency_key: str | None = None

class AnnouncementInsightBackfillRequest(BaseModel):
    ts_code: str | None = None
    limit: int = Field(default=5000, ge=1, le=50000)
    workers: int = Field(default=8, ge=1, le=8)
    parse_mode: Literal["light_first", "light", "full"] = "light_first"
    full_pdf_policy: Literal["high_value_only", "all", "none"] = "high_value_only"
    min_full_score: int = Field(default=70, ge=0, le=200)
    recent_days: int = Field(default=90, ge=1, le=730)
    run_until_empty: bool = True
    max_rounds: int = Field(default=200, ge=1, le=1000)
    idempotency_key: str | None = None

class AnnouncementFullUpgradeRequest(BaseModel):
    limit: int = Field(default=200, ge=1, le=2000)
    workers: int = Field(default=4, ge=1, le=4)
    min_full_score: int = Field(default=90, ge=70, le=200)
    recent_days: int = Field(default=90, ge=1, le=730)
    idempotency_key: str | None = None

class ResearchPdfAnalysisRequest(BaseModel):
    max_pages: int = Field(default=12, ge=1, le=40)
    max_chars: int = Field(default=30000, ge=1000, le=120000)
    idempotency_key: str | None = None

class EventValidationBackfillRequest(BaseModel):
    days: int = Field(default=365, ge=30, le=1825)
    limit: int = Field(default=2000, ge=100, le=20000)
    max_symbols: int = Field(default=80, ge=1, le=500)
    sync_quotes: bool = True
    force: bool = False
    idempotency_key: str | None = None

class EventExtractionBackfillRequest(BaseModel):
    sources: list[str] | None = None
    start_date: date | None = None
    end_date: date | None = None
    limit: int = Field(default=5000, ge=100, le=50000)
    batch_size: int = Field(default=500, ge=50, le=5000)
    workers: int = Field(default=8, ge=1, le=16)
    run_until_empty: bool = True
    max_rounds: int = Field(default=200, ge=1, le=1000)
    idempotency_key: str | None = None

class EventMarketSignalBackfillRequest(BaseModel):
    days: int = Field(default=120, ge=5, le=1095)
    account_id: int | None = None
    family_id: int | None = None
    user_id: int | None = None
    portfolio_id: int | None = None
    ts_codes: list[str] | None = None
    include_hot: bool = True
    include_dragon_tiger: bool = True
    include_moneyflow: bool = True
    limit: int = Field(default=200, ge=20, le=3000)
    max_symbols: int = Field(default=40, ge=1, le=300)
    validate_market: bool = True
    idempotency_key: str | None = None

class EventMarketSignalSyncRequest(BaseModel):
    account_id: int | None = None
    family_id: int | None = None
    user_id: int | None = None
    portfolio_id: int | None = None
    ts_codes: list[str] | None = None
    include_hot: bool = True
    include_dragon_tiger: bool = False
    include_industry_fund_flow: bool = True
    include_stock_fund_flow: bool = False
    include_capital_layer: bool = False
    limit: int = Field(default=30, ge=1, le=100)
    idempotency_key: str | None = None

class RecommendationCreate(BaseModel):
    ts_code: str = Field(min_length=1)
    action: Literal["BUY", "SELL", "ADD", "WATCH", "HOLD", "REDUCE"]
    rationale: str | None = None
    family_id: int | None = None
    user_id: int | None = None
    account_id: int | None = None
    portfolio_id: int | None = None
    report_id: int | None = None
    horizon_days: int = Field(default=30, ge=1, le=365)
    reference_price: Decimal | None = None
    target_price: Decimal | None = None
    stop_loss_price: Decimal | None = None
    notes: str | None = None

Record = dict[str, Any]
