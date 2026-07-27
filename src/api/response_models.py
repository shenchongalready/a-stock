"""Pydantic response models for DM-3 (contract-as-code over the JSON envelope).

Handlers return ``success_response(data=...)`` → ``{"success", "message",
"data"}``; the frontend unwraps ``.data`` and zod-validates it (FE-HANDOFF-026
Part B). So a model targets the *envelope* with ``data`` = the Part B payload.

Architect ruling (2026-06-23, hybrid): adding the contract must NOT change the
runtime JSON. Empirically, FastAPI's ``response_model`` (Pydantic v2
``model_dump(mode='json')``) is NOT byte-identical to the existing
``jsonable_encoder`` path:
  * tz datetime → Pydantic emits ``...Z``, jsonable_encoder emits ``...+00:00``;
  * an *undeclared* / passthrough ``Decimal`` → Pydantic emits a string,
    jsonable_encoder emits a number.

Therefore:
  * **Bucket A (flat, fully-enumerable rows)** → real ``response_model=``. Models
    declare EVERY column (so no extra ``Decimal`` leaks), type ``numeric`` as
    ``float``, and serialize datetimes via :data:`IsoDt` (``.isoformat()`` → the
    ``+00:00`` form). Neutrality is gated in tests against real DB rows.
  * **Bucket B (passthrough / arbitrary-key payloads)** → ``responses={200:
    {"model": ...}}`` (OpenAPI docs only, runtime JSON untouched), because their
    arbitrary extra keys can carry Decimal/datetime that cannot be enumerated.

``.catch(default)`` fields are required (non-Optional): the handler must emit
them; the gate confirms presence.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

T = TypeVar("T")

_ALLOW = ConfigDict(extra="allow")

# datetime serialized exactly like fastapi.jsonable_encoder (isoformat, +00:00),
# so a typed datetime field stays byte-neutral vs the no-response_model path.
IsoDt = Annotated[
    datetime,
    PlainSerializer(lambda v: v.isoformat(), return_type=str, when_used="json"),
]


class ApiEnvelope(BaseModel, Generic[T]):
    """``success_response`` envelope; ``data`` carries the Part B payload。

    观测性维(2026-07-14):个别审计端点在 envelope 顶层附可选 ``meta``(如 coverage_note),
    经 ``_ALLOW`` 透传——**不在此显式声明字段**:声明会让 response_model= 端点序列化多出
    ``meta: None`` 破 DM-3 JSON 中性等式(有 meta 的端点走 responses= 文档形·不经 model 序列化)。
    """

    model_config = _ALLOW
    success: bool
    message: str
    data: T


# 观测性维(2026-07-14):两审计读端点(/llm/calls·/config/external-call-audits)片面覆盖诚实标——
# 表数据只来自 llm_service 编排路径,直连 LLMClient 的调用不落这两张表(计量另有全量面)。
AUDIT_COVERAGE_NOTE = "仅覆盖 llm_service 编排路径;直连 LLMClient 调用(如新闻实体消歧)计量在 llm_usage_records、不在本表"


# === Bucket A — real response_model (full-column neutral models) ===========

class RecommendationRow(BaseModel):
    """Full ``system_recommendations`` row (all columns; numeric→float)."""

    model_config = _ALLOW
    id: int
    family_id: int | None = None
    user_id: int | None = None
    account_id: int | None = None
    portfolio_id: int | None = None
    report_id: int | None = None
    ts_code: str
    action: str
    rationale: str | None = None
    recommended_at: IsoDt
    horizon_days: int | None = None
    reference_price: float | None = None
    target_price: float | None = None
    stop_loss_price: float | None = None
    status: str
    actual_return: float | None = None
    evaluated_at: IsoDt | None = None
    notes: str | None = None


class RecommendationStats(BaseModel):
    model_config = _ALLOW
    total_evaluated: int  # .catch(0) — must be present
    success: int
    failed: int
    evaluated: int
    win_rate: float | None = None
    avg_return: float | None = None
    direction_adjusted_return: float | None = None


class RecommendationEvaluateDetail(BaseModel):
    model_config = _ALLOW
    id: int | None = None
    skipped: bool | None = None
    actual_return: float | None = None
    due_return: float | None = None
    floating_return: float | None = None
    return_kind: str | None = None
    due_date: str | None = None
    due_trade_date: str | None = None
    latest_trade_date: str | None = None
    status: str | None = None
    row: RecommendationRow | None = None


class RecommendationEvaluateResult(BaseModel):
    model_config = _ALLOW
    evaluated_count: int  # .catch(0) — must be present
    details: list[RecommendationEvaluateDetail]


class SendReportChannelResult(BaseModel):
    model_config = _ALLOW
    channel: str
    ok: bool  # .catch(false)
    target: str | None = None
    error: str | None = None
    log_id: int | None = None
    attempt_count: int | None = None


class SendReportResult(BaseModel):
    model_config = _ALLOW
    report_id: int
    any_ok: bool  # .catch(false)
    results: list[SendReportChannelResult]


# === Bucket B — responses= (OpenAPI docs only; runtime JSON untouched) =====
#
# These payloads carry arbitrary passthrough keys / heterogeneous row shapes
# (e.g. valuation's exception-fallback detail has 3 keys vs 13), so a runtime
# response_model could not stay byte-neutral. They are attached via
# ``responses={200: {"model": ApiEnvelope[...]}}`` for the OpenAPI contract only;
# FastAPI does NOT re-serialize the handler return, so the JSON is unchanged.
# Models are intentionally loose (extra=allow, Optional) — documentation, not
# enforcement.

_IntId = int
_StrOrIntId = str | int


class Citation(BaseModel):
    model_config = _ALLOW
    id: _StrOrIntId | None = None
    object_asset_id: _StrOrIntId | None = None
    audit_id: _StrOrIntId | None = None
    news_id: float | None = None
    raw_news_id: float | None = None
    confidence: float | None = None
    similarity_score: float | None = None
    kind: str | None = None
    type: str | None = None
    source: str | None = None
    source_type: str | None = None
    provider: str | None = None
    title: str | None = None
    name: str | None = None
    source_role: str | None = None
    url: str | None = None
    time: str | None = None
    timestamp: str | None = None
    created_at: str | None = None
    published_at: str | None = None
    date: str | None = None
    detail: str | None = None
    summary: str | None = None
    section: str | None = None


class ReportSection(BaseModel):
    model_config = _ALLOW
    key: str
    title: str
    content: str | None = None
    status: str
    missing_reason: str | None = None
    citations: list[Citation] | None = None


class ReportRow(BaseModel):
    model_config = _ALLOW
    id: int
    legacy_report_id: int | None = None
    family_id: int | None = None
    user_id: int | None = None
    account_id: int | None = None
    portfolio_id: int | None = None
    report_type: str
    title: str
    file_path: str | None = None
    status: str
    generated_at: str
    created_at: str
    subject_ts_code: str | None = None


class SectorDigestsMeta(BaseModel):
    # H3-1(观测性维·2026-07-14):sector_digests 降级面契约——degraded/degrade_reasons
    # 写侧随存·读侧投影;premarket 响应恒有(存量报告端点层 setdefault 非降级默认)。
    model_config = _ALLOW
    degraded: bool = False
    degrade_reasons: list[Any] = []


class PremarketReportFreshness(BaseModel):
    """Closed public freshness projection for the premarket latest endpoint."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["fresh", "stale", "unknown"]
    report_date: str | None = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    stale_days: int | None = Field(ge=0)


class ReportDetail(ReportRow):
    model_config = _ALLOW
    content_markdown: str | None
    updated_at: str | None = None
    sections: list[ReportSection] | None = None
    citations: list[Any] | None = None
    confidence: float | None = None
    model: str | None = None
    audit_id: _StrOrIntId | None = None
    external_audit_id: _StrOrIntId | None = None
    missing_sections: list[str] | None = None
    sector_digests: list[dict[str, Any]] | None = None  # K-5 premarket 投影(_ALLOW 曾隐式过·显式化)
    sector_digests_meta: SectorDigestsMeta | None = None
    # PREMARKET-DATE-SEMANTICS(2026-07-16·additive):三时间口径投影 + 作用域投递
    report_dates: dict[str, Any] | None = None  # {report_date, market_data_as_of, news_cutoff_at}
    scope: str | None = None  # "user"|"system"(latest 端点·前端徽标:系统公共市场 vs 个人账户)
    freshness: PremarketReportFreshness | None = None
    retracted_at: str | None = None
    retracted_reason: str | None = None


class ReportRowWithInitialDetail(ReportRow):
    """Opt-in first row for ``GET /reports?include_first_detail=true``."""

    model_config = _ALLOW
    initial_detail: ReportDetail


class ValuationGrowthProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok", "insufficient", "not_comparable"]
    period_basis: Literal["ttm_yoy"]
    current_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    base_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    reason_code: Literal[
        "ok",
        "missing_current_ttm",
        "missing_previous_ttm",
        "non_positive_previous_ttm",
        "invalid_period",
    ]


class ValuationDetail(BaseModel):
    model_config = _ALLOW
    ts_code: str
    latest_trade_date: str | None = None
    pe_ttm: float | None = None
    pb: float | None = None
    pb_lf: float | None = None
    growth_pct: float | None = None
    growth_provenance: ValuationGrowthProvenance | None = None
    peg: float | None = None
    pe_anchor: float | None = None
    anchor_deviation_pct: float | None = None
    years_to_anchor: float | None = None
    verdict: str | None = None
    reason: list[str] | None = None
    samples: int | None = None
    fetched_at: str | None = None
    valuation_percentile: float | None = None
    pe_percentile: float | None = None
    pb_percentile: float | None = None


class ValuationSummary(BaseModel):
    model_config = _ALLOW
    verdict_counts: dict[str, int] | None = None
    cheapest: list[ValuationDetail] | None = None
    most_expensive: list[ValuationDetail] | None = None


class ValuationResult(BaseModel):
    model_config = _ALLOW
    details: list[ValuationDetail]
    summary: ValuationSummary
    fetched_at: str | None = None


class ConclusionRow(BaseModel):
    model_config = _ALLOW
    factor: str | None = None
    key: str | None = None
    label: str | None = None
    effectiveness: str | None = None
    conclusion: str | None = None
    warning: str | None = None
    samples: float | None = None
    win_rate: float | None = None
    mean_rank_ic: float | None = None
    research_weight: float | None = None
    confidence: float | None = None
    audit_id: _StrOrIntId | None = None
    citations: list[Citation] | None = None


class FactorConclusions(BaseModel):
    model_config = _ALLOW
    horizon_days: float | None = None
    window_days: float | None = None
    items: list[ConclusionRow] | None = None
    strong_factors: list[ConclusionRow] | None = None
    weak_factors: list[ConclusionRow] | None = None
    errors: list[dict[str, Any]] | None = None


class EventConclusions(BaseModel):
    model_config = _ALLOW
    ts_code: str | None = None
    days: float | None = None
    samples: float | None = None
    source_conclusions: list[ConclusionRow] | None = None
    event_type_conclusions: list[ConclusionRow] | None = None
    highlights: dict[str, Any] | None = None


class ReadinessIssue(BaseModel):
    model_config = _ALLOW
    kind: str | None = None
    key: str | None = None
    label: str | None = None
    status: str | None = None
    reason: str | None = None
    items: list[str] | None = None
    samples: float | None = None


class ReadinessAction(BaseModel):
    model_config = _ALLOW
    action: str | None = None
    key: str | None = None
    label: str | None = None
    reason: str | None = None


class ReadinessRow(BaseModel):
    model_config = _ALLOW
    ts_code: str
    generated_at: str | None = None
    score: float | None = None
    grade: str | None = None
    can_generate: bool | None = None
    blocking: list[ReadinessIssue] | None = None
    warnings: list[ReadinessIssue] | None = None
    recommended_actions: list[ReadinessAction] | None = None
    summary: dict[str, Any] | None = None
    data_quality: Any = None


class RepairRow(BaseModel):
    model_config = _ALLOW
    ts_code: str
    actions: list[dict[str, Any]] | None = None
    improved_score: float | None = None


class ReportReadinessResult(BaseModel):
    model_config = _ALLOW
    target_count: int | None = None
    targets: list[str] | None = None
    repair: bool | None = None
    summary: dict[str, Any] | None = None
    items: list[ReadinessRow] | None = None
    repaired: list[RepairRow] | None = None


class QuantFactorDefinition(BaseModel):
    model_config = _ALLOW
    id: str
    nickname: str | None = None
    zoo: str | None = None
    formula: str | None = None
    theme: list[str] | None = None
    columns_required: list[str] | None = None
    extras_required: list[str] | None = None
    requires_sector: bool | None = None
    universe: list[str] | None = None
    frequency: list[str] | None = None
    decay_horizon: float | None = None
    min_warmup_bars: float | None = None
    guard_status: str | None = None
    license: str | None = None
    citation: str | None = None


class QuantFactorCatalog(BaseModel):
    model_config = _ALLOW
    rows: list[QuantFactorDefinition] | None = None
    total: int | None = None
    limit: int | None = None
    offset: int | None = None
    counts: dict[str, int] | None = None
    query_version: str | None = None


class QuantFactorValidationHistory(BaseModel):
    model_config = _ALLOW
    factor: str
    available: bool
    points: list[dict[str, Any]]
    stats: dict[str, Any]
    query_version: str | None = None
    data_latest_date: str | None = None
    horizon_days: int
    window_days: int
    quantiles: int
    min_samples_per_date: int


class QuantBacktestRun(BaseModel):
    model_config = _ALLOW
    ok: bool | None = None
    run_id: str | None = None
    backtest_run_id: str | None = None
    strategy: str | None = None
    params: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    sharpe: float | None = None
    max_drawdown: float | None = None
    monte_carlo: dict[str, Any] | None = None
    bootstrap_sharpe_ci: dict[str, Any] | None = None
    walk_forward: dict[str, Any] | None = None
    equity_curve: list[dict[str, Any]] | None = None
    run_card: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None


class QuantBacktestRunLookup(BaseModel):
    model_config = _ALLOW
    kind: str | None = None
    run: QuantBacktestRun | None = None
    task: Any = None


class QuantBacktestRunSummary(BaseModel):
    model_config = _ALLOW
    run_id: str | None = None
    run_at: str | None = None
    ts_code: str | None = None
    strategy: str | None = None
    params: dict[str, Any] | None = None
    start_date: str | None = None
    end_date: str | None = None
    samples: int | None = None
    trades: int | None = None
    win_rate: float | None = None
    total_return: float | None = None
    annual_return: float | None = None
    max_drawdown: float | None = None
    sharpe: float | None = None
    final_equity: float | None = None


class QuantBacktestRunPage(BaseModel):
    model_config = _ALLOW
    rows: list[QuantBacktestRunSummary] = []
    total: int = 0
    limit: int = 20
    offset: int = 0


class FinancialIndicatorRow(BaseModel):
    model_config = _ALLOW
    ts_code: str
    end_date: str
    ann_date: str | None = None
    report_type: str | None = None
    roe: float | None = None
    grossprofit_margin: float | None = None
    netprofit_margin: float | None = None
    debt_to_assets: float | None = None
    current_ratio: float | None = None
    quick_ratio: float | None = None
    eps: float | None = None
    bps: float | None = None
    ocfps: float | None = None
    created_at: str | None = None
    updated_at: str | None = None


# ===========================================================================
# DM-3 Phase 3 · Bucket B doc models (OpenAPI-only; ``response_model`` stays
# ``None`` so the runtime JSON is untouched — verified by a guard test).
#
# Per architect ruling (2026-06-23): the ~110 Part A endpoints are consumed by
# the frontend via ``as T`` casts (no zod safeParse net), so a real
# ``response_model`` (which re-serializes) risks silent drift. Default to
# Bucket B; these models mirror ``web/src/api/types/*.ts`` for the OpenAPI
# contract only. ISO timestamps are typed ``str`` (matching the TS ``string``);
# ``Record<string, unknown>`` → ``dict[str, Any]``.
# ===========================================================================

# --- auth_routes (/auth, /admin) · web/src/api/types/admin.ts --------------


class AuthStatus(BaseModel):
    enabled: bool
    required: bool
    bootstrap_required: bool
    users: int
    active_users: int
    admins: int


class AuthUser(BaseModel):
    id: int
    username: str
    display_name: str | None
    email: str | None
    role: str
    status: str
    created_at: str | None = None
    last_login_at: str | None = None


class AuthSessionRow(BaseModel):
    id: int
    created_at: str
    last_seen_at: str
    idle_expires_at: str
    absolute_expires_at: str
    revoked_at: str | None
    revoked_reason: str | None
    ip_address: str | None
    user_agent: str | None
    device_label: str | None


class ApiTokenRow(BaseModel):
    id: int
    user_id: int
    token: str | None = None  # plaintext only on create
    name: str
    scopes: list[str]
    expires_at: str | None
    revoked_at: str | None
    last_used_at: str | None
    created_at: str


class InviteRow(BaseModel):
    id: int
    code: str | None = None  # plaintext only on create
    label: str | None
    role: str
    max_uses: int
    used_count: int
    expires_at: str | None
    revoked_at: str | None
    created_by_user_id: int | None
    created_at: str


class PasswordResetCodeRow(BaseModel):
    id: int
    user_id: int
    code: str | None = None  # plaintext only on create
    expires_at: str
    used_at: str | None
    revoked_at: str | None
    created_at: str


class AuditLogRow(BaseModel):
    id: int
    actor_user_id: int | None
    target_user_id: int | None
    action: str
    result: str
    ip_address: str | None
    user_agent: str | None
    details: dict[str, Any]
    created_at: str


class LoginResult(BaseModel):
    """``/auth/login`` → ``{user}`` (handler also returns ``session``)."""

    model_config = _ALLOW
    user: AuthUser


class OkResult(BaseModel):
    ok: bool


class PasswordResetConsumeResult(BaseModel):
    user_id: int


# --- analytics_routes (/analytics) · analytics.ts / events.ts / factor.ts /
#     research.ts / portfolio.ts. Flat shapes are faithful; deep-nested types
#     carrying ``Record<string, unknown>`` / ``unknown[]`` (passthrough) use a
#     shallow model (top-level scalars typed, deep objects ``dict[str, Any]``,
#     ``extra="allow"``) — that IS the faithful shape of a dynamic record. ----


class MarketRegime(BaseModel):
    model_config = _ALLOW  # TS: index signature ``[key: string]: unknown``
    market_phase: str | None = None
    label: str | None = None
    style_tilts: list[str] | None = None
    dynamic_weights: dict[str, float] | None = None


class MarketBreadth(BaseModel):
    model_config = _ALLOW  # TS: index signature ``[key: string]: unknown``
    trade_date: str | None = None
    advancing: int = 0
    declining: int = 0
    unchanged: int = 0
    limit_up: int = 0
    limit_down: int = 0
    total: int = 0
    adv_dec_ratio: float | None = None
    limit_rows: int = 0
    # DE-FAB coverage: ok = all participants have authoritative limit data; partial / missing otherwise
    limit_data_status: str | None = None


class AttributionFactor(BaseModel):
    model_config = _ALLOW  # TS: index signature ``[key: string]: unknown``
    name: str | None = None
    contribution: float | None = None  # already in percent (engine decimal × 100)
    t_stat: float | None = None  # null — the linking does not produce it (DE-FAB, not invented)


class Attribution(BaseModel):
    model_config = _ALLOW  # TS: index signature ``[key: string]: unknown`` — matches FE attributionSchema
    available: bool = False  # false → honest empty-state (missing holdings / risk-model / specific returns)
    window: str | None = None
    factors: list[AttributionFactor] = []
    specific_return: float | None = None
    total_excess: float | None = None
    residual: float | None = None
    note: str | None = None


class RebalanceRow(BaseModel):
    model_config = _ALLOW
    ts_code: str | None = None
    stock_name: str | None = None
    current_weight: float | None = None  # percent
    target_weight: float | None = None  # percent
    diff: float | None = None  # percent
    action: str | None = None  # 加仓 / 减持 / 清仓 / 维持
    note: str | None = None  # 行级标注，例如 off-benchmark 清仓="universe 约束、非看空"


class TcaRow(BaseModel):
    model_config = _ALLOW
    label: str | None = None
    value: float | None = None
    unit: str | None = None


class RebalanceCapacity(BaseModel):
    model_config = _ALLOW
    capacity_mv: float | None = None
    days_to_build: float | None = None
    note: str | None = None


class ActiveExposureRow(BaseModel):
    model_config = _ALLOW
    industry: str | None = None
    weight: float | None = None
    benchmark_weight: float | None = None
    active: float | None = None


class Rebalance(BaseModel):
    model_config = _ALLOW  # matches FE rebalanceSchema (advisory-only, not an execution order)
    available: bool = False  # false → honest empty-state (missing risk-model / optimizer infeasible)
    degraded: bool = False
    degrade_reasons: list[str] = []
    rows: list[RebalanceRow] = []
    tca: list[TcaRow] = []  # low-confidence estimate (非执行); label/value/unit display rows
    capacity: RebalanceCapacity | None = None  # 缺口③ deferred → null (FE renders placeholder)
    active_exposure: list[ActiveExposureRow] = []
    note: str | None = None
    as_of: str | None = None  # 决策日（最新已同步交易日）
    risk_model_date: str | None = None  # 风险模型数据日期（可能晚于决策日 → provenance 诚实披露）


class BacktestMetric(BaseModel):
    model_config = _ALLOW
    key: str | None = None
    label: str | None = None
    value: float | None = None
    unit: str | None = None


class EquityPoint(BaseModel):
    model_config = _ALLOW
    date: str | None = None
    value: float | None = None


class Backtest(BaseModel):
    model_config = _ALLOW  # matches FE backtestSchema (passthrough: benchmark/coverage/positions/provenance/params)
    available: bool = False  # false → 诚实空洞（空持仓/窗内无价）
    metrics: list[BacktestMetric] = []  # 总/超额/年化收益、最大回撤、年化波动、夏普
    equity: list[EquityPoint] = []  # 净值点 {date, value}
    note: str | None = None


class EventFactorBucket(BaseModel):
    key: str
    label: str
    samples: int
    validated: int
    pending: int | None = None
    insufficient_data: int | None = None
    confirmed: int
    contradicted: int
    win_rate: float | None = None
    avg_score: float | None = None
    avg_t1_return_pct: float | None = None
    avg_t3_return_pct: float | None = None
    avg_t5_return_pct: float | None = None
    decay_t5_minus_t1_pct: float | None = None
    t1_positive_rate: float | None = None
    t3_positive_rate: float | None = None
    t5_positive_rate: float | None = None
    decay_direction: str | None = None
    effectiveness: str | None = None
    conclusion: str | None = None


class EventFactorStats(BaseModel):
    generated_at: str
    ts_code: str | None = None
    days: int
    samples: int
    event_type_stats: list[EventFactorBucket]
    source_stats: dict[str, EventFactorBucket]
    highlights: dict[str, float | None] | None = None


class RiskScoreBreakdown(BaseModel):
    factor: str
    delta: float


class StockRiskScore(BaseModel):
    ts_code: str
    score: float
    grade: str
    breakdown: list[RiskScoreBreakdown]


class ValuationMetric(BaseModel):
    current: float | None = None
    percentile: float | None = None
    min: float | None = None
    max: float | None = None
    median: float | None = None
    samples: int


class ValuationPercentilePercentiles(BaseModel):
    pe_ttm: ValuationMetric | None = None
    pb: ValuationMetric | None = None
    ps_ttm: ValuationMetric | None = None
    dv_ttm: ValuationMetric | None = None


class ValuationPercentile(BaseModel):
    ts_code: str
    window_days: int
    samples: int
    latest_trade_date: str | None = None
    percentiles: ValuationPercentilePercentiles


class IndustryPeer(BaseModel):
    ts_code: str
    name: str
    pe_ttm: float | None = None
    pb: float | None = None
    total_mv: float | None = None
    ps_ttm: float | None = None
    dv_ttm: float | None = None


class IndustryComparison(BaseModel):
    ts_code: str
    name: str | None = None
    industry: str | None = None
    peers: list[IndustryPeer]


class ValuationVerdict(BaseModel):
    ts_code: str
    latest_trade_date: str | None = None
    pe_ttm: float | None = None
    growth_pct: float | None = None
    growth_provenance: ValuationGrowthProvenance | None = None
    peg: float | None = None
    pe_anchor: float
    anchor_deviation_pct: float | None = None
    years_to_anchor: float | None = None
    verdict: str
    reason: list[str]
    samples: int
    fetched_at: str


class AcademicFundamentalSourcePeriods(BaseModel):
    model_config = _ALLOW

    anchor: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    previous_fy: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    previous_same_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class AcademicFundamentalTtmFlow(BaseModel):
    model_config = _ALLOW

    field: str
    value: float | None = None
    status: Literal["ok", "insufficient"]
    missing: list[str]
    source_periods: AcademicFundamentalSourcePeriods


class AcademicFundamentalTtmEvidence(BaseModel):
    model_config = _ALLOW

    anchor_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    period_basis: Literal["ttm"]
    status: Literal["ok", "partial", "insufficient"]
    formula: str | None = None
    fiscal_year_anchor: bool | None = None
    source_periods: AcademicFundamentalSourcePeriods | None = None
    flows: dict[str, AcademicFundamentalTtmFlow]
    missing: list[str]


class AcademicFundamentalTtmPair(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current: AcademicFundamentalTtmEvidence | None = None
    previous: AcademicFundamentalTtmEvidence | None = None


class AcademicPiotroskiScore(BaseModel):
    model_config = _ALLOW

    score: int | None = None
    max_score: int
    available_components: int
    status: Literal["ok", "partial", "insufficient_data"]
    components: dict[str, Any]
    missing: list[str]
    source: str
    period_basis: Literal["ttm"]
    current_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    previous_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_periods: AcademicFundamentalTtmPair


class AcademicAltmanScore(BaseModel):
    model_config = _ALLOW

    z: float | None = None
    zone: Literal["safe", "grey", "distress"] | None = None
    status: Literal["ok", "insufficient_data"]
    available_components: int
    max_components: int
    components: dict[str, float | None]
    missing: list[str]
    source: str
    period_basis: Literal["ttm"]
    current_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    previous_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_periods: AcademicFundamentalTtmPair


class AcademicBeneishScore(BaseModel):
    model_config = _ALLOW

    m: float | None = None
    flag: bool | None = None
    status: Literal["ok", "insufficient_data"]
    available_components: int
    max_components: int
    components: dict[str, float | None]
    missing: list[str]
    source: str
    period_basis: Literal["ttm"]
    current_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    previous_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    source_periods: AcademicFundamentalTtmPair


class AcademicFundamentalScores(BaseModel):
    model_config = ConfigDict(extra="forbid")

    piotroski_f_score: AcademicPiotroskiScore
    altman_z_score: AcademicAltmanScore
    beneish_m_score: AcademicBeneishScore


class AcademicFundamentalRiskSignal(BaseModel):
    model_config = _ALLOW

    key: str
    active: bool | None = None
    severity: Literal["HIGH", "LOW"] | None = None
    source: str
    missing: list[str]
    evidence: dict[str, Any]


class AcademicFundamentalScoreProjection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ts_code: str | None = None
    as_of_date: str
    period_basis: Literal["ttm"]
    current_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    previous_period: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    periods_available: list[str]
    scores: AcademicFundamentalScores
    factor_score: float | None = None
    confidence: float
    risk_signals: list[AcademicFundamentalRiskSignal]
    sources: list[str]
    ttm_flows: AcademicFundamentalTtmPair


class FactorSnapshot(BaseModel):
    model_config = _ALLOW  # nested factor ``evidence`` / ``summary`` carry Record<unknown>
    ts_code: str
    name: str | None = None
    industry: str | None = None
    generated_at: str
    composite_score: float | None = None
    composite_direction: str
    weights: dict[str, float]
    factors: list[dict[str, Any]]
    summary: dict[str, Any]
    academic_fundamental_scores: AcademicFundamentalScoreProjection | None = None


class StockDataQualitySummary(BaseModel):
    ok: int
    warn: int
    fail: int
    missing_keys: list[str]
    stale_keys: list[str]


class StockDataQualityItem(BaseModel):
    key: str
    label: str
    table: str
    need: str
    row_count: int
    earliest: str | None = None
    latest: str | None = None
    age_days: int | None = None
    status: str
    reason: str


class StockDataQualityAction(BaseModel):
    key: str
    label: str
    action: str
    reason: str


class StockDataQuality(BaseModel):
    ts_code: str
    name: str | None = None
    industry: str | None = None
    generated_at: str
    score: float
    grade: str
    summary: StockDataQualitySummary
    items: list[StockDataQualityItem]
    recommended_actions: list[StockDataQualityAction]


class ChainMappingValidationStats(BaseModel):
    # K-4 投影(CONTRACT-FINAL):主 T+1·缺则 T+3 fallback;horizon 标实际窗口(防语义漂移)
    sample_n: int | None = None
    hit_ratio: float | None = None
    t_stat: float | None = None
    horizon: str | None = None


class ChainMappingItem(BaseModel):
    mapping_id: str
    topic: str
    node: str | None = None
    relation_type: str | None = None
    relation_strength: float | None = None
    status: str
    validation_stats: ChainMappingValidationStats | None = None
    # evidence_refs 元素 keys 见 CONTRACT-FINAL K-4(kind/ref_id/url/snippet/confidence_tier/
    # observed_at;C-0c 存量 concept_board 单 dict 原样),形状由 normalize_evidence_refs 保证
    evidence_refs: list[dict[str, Any]] = []


class StockChainMappings(BaseModel):
    items: list[ChainMappingItem]


# portfolio trio — deep nesting + ``Record<unknown>`` / ``unknown[]`` passthrough.
# Shallow doc model: top-level scalars typed, deep objects ``dict[str, Any]``.
class CashFlowSummary(BaseModel):
    count: int
    by_type: dict[str, float]
    inflow: float
    outflow: float
    net: float
    manual_cash_balance: float
    trade_cash_delta: float
    current_cash: float


class PortfolioOverview(BaseModel):
    model_config = _ALLOW
    portfolio_id: int | None = None
    position_count: int
    total_market_value: float
    total_floating_pnl: float
    total_floating_pnl_ratio: float | None = None
    top1_weight: float
    top3_weight: float
    hhi: float
    price_source: str | None = None
    quote_time: str | None = None
    cash_flow_summary: CashFlowSummary
    industry_exposure: list[dict[str, Any]]
    concentration: list[dict[str, Any]]
    positions: list[dict[str, Any]]


class PortfolioRiskExposure(BaseModel):
    model_config = _ALLOW
    portfolio_id: int | None = None
    account_id: int | None = None
    scope: str | None = None
    realtime: bool
    total_market_value: float
    position_count: int
    market_regime: MarketRegime
    industry_exposure: list[dict[str, Any]]
    concentration: dict[str, Any]
    factor_exposure: list[dict[str, Any]]
    style_exposure: list[dict[str, Any]]
    position_factor_details: list[dict[str, Any]]
    degraded: bool = False
    degrade_reasons: list[str] = Field(default_factory=list)
    risk_flags: list[dict[str, Any]]
    errors: list[dict[str, Any]]


class PositionSuggestionResponse(BaseModel):
    model_config = _ALLOW
    portfolio_id: int | None = None
    account_id: int | None = None
    scope: str | None = None
    realtime: bool
    max_single_weight: float
    max_industry_weight: float
    market_phase: str | None = None
    market_regime_label: str | None = None
    risk_off: bool
    gross_target_upper: float
    summary: dict[str, Any]
    suggestions: list[dict[str, Any]]
    source_exposure: dict[str, Any]


class PortfolioRiskSnapshot(BaseModel):
    model_config = _ALLOW
    generated_at: str
    realtime: bool
    account_id: int | None = None
    portfolio_id: int | None = None
    latest_trade_date: str | None = None
    input_version: str
    summary: dict[str, Any]
    risk_exposure: PortfolioRiskExposure
    position_suggestions: PositionSuggestionResponse
    snapshot: dict[str, Any] | None = None


# --- shared: task enqueue / run rows (reused by many async endpoints) · ops-task.ts ---


class TaskRunRow(BaseModel):
    model_config = _ALLOW  # payload/result carry Record<unknown>
    id: int
    task_type: str
    queue_name: str | None
    status: str
    priority: int | None = None
    idempotency_key: str | None = None
    payload: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    current_stage: str | None
    progress_current: int | None
    progress_total: int | None
    retry_count: int | None
    max_retries: int | None
    retry_delay_seconds: int | None = None
    timeout_seconds: int | None = None
    cancellation_requested: bool | None = None
    created_by_user_id: int | None
    account_id: int | None
    scheduled_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    deadline_at: str | None = None
    last_heartbeat_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    error_code: str | None = None
    error_summary: str | None = None


class TaskRunEnqueueResponse(BaseModel):
    task: TaskRunRow
    dispatch: dict[str, Any] | None = None


# --- research_data_routes (/research, /capital, /analytics stock-research) ·
#     research.ts / stock-research.ts / market.ts / events.ts ----------------


class ResearchItem(BaseModel):
    info_code: str
    title: str
    org_name: str | None
    author: str | None
    publish_date: str | None
    rating: str | None
    rating_change: str | None
    ts_code: str | None
    stock_name: str | None
    industry: str | None
    pages: int | None
    size_kb: float | None
    pdf_url: str
    abstract: str | None


class ResearchDownloadResult(BaseModel):
    path: str
    info_code: str


class ResearchSignalsResponse(BaseModel):
    model_config = _ALLOW  # summary carries nested Record<unknown> / optional deep blocks
    ts_code: str | None
    industry: str
    days: int
    source: str
    summary: dict[str, Any]
    items: list[ResearchItem]
    fetched_at: str


class CapitalLayerSnapshot(BaseModel):
    model_config = _ALLOW  # each block carries Record<unknown>[] items
    ts_code: str
    fetched_at: str
    margin_trading: dict[str, Any] | None = None
    block_trades: dict[str, Any] | None = None
    holder_num: dict[str, Any] | None = None
    dividend_history: dict[str, Any] | None = None
    unlock_warnings: dict[str, Any] | None = None
    structured_signal: dict[str, Any] | None = None


class EpsForecast(BaseModel):
    predict_year: int
    eps: float | None
    pe: float | None
    net_profit: float | None
    revenue: float | None
    growth_yoy: float | None


class EpsForecastResponse(BaseModel):
    ts_code: str
    source: str
    forecasts: list[EpsForecast]
    latest_year: int | None
    latest_eps: float | None
    latest_pe: float | None
    avg_growth_pct: float | None
    fetched_at: str


class ConceptItem(BaseModel):
    name: str
    reason: str | None
    start_date: str | None


class ConceptLeadership(BaseModel):
    popularity_tag: str | None
    is_leader: bool


class ConceptAttributionResponse(BaseModel):
    ts_code: str
    name: str | None
    industry: str | None
    concepts: list[ConceptItem]
    leadership: ConceptLeadership
    source: str
    fetched_at: str


class AnnouncementInsightMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amounts: list[str] | None = None
    percentages: list[str] | None = None
    shares: list[str] | None = None
    dates: list[str] | None = None
    dividend_ratio: int | float | None = None
    yield_pct: int | float | None = None
    revenue_yoy: int | float | None = None
    profit_yoy: int | float | None = None
    amount: int | float | None = None
    parse_status: Literal[
        "parsed",
        "metadata_only",
        "no_pdf_url",
        "empty_text",
        "download_failed",
        "parser_unavailable",
        "parse_failed",
    ] | None = None
    page_count: int | None = Field(default=None, ge=0)
    parsed_pages: int | None = Field(default=None, ge=0)


class AnnouncementInsightRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    news_id: int | None
    announcement_id: str | None
    ts_code: str | None
    stock_name: str | None
    announcement_type: str | None
    title: str | None
    key_points: list[str] | None
    metrics: AnnouncementInsightMetrics | None
    risk_level: str | None
    parsed_at: str | None


# --- stock_routes / technical_backtest_routes / management_routes(fundamentals)
#     · stock.ts / market.ts / fundamentals.ts -------------------------------


class StockSearchHit(BaseModel):
    ts_code: str
    symbol: str | None
    name: str
    industry: str | None
    area: str | None
    market: str | None


class DailyQuoteRow(BaseModel):
    ts_code: str
    trade_date: str
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    pre_close: float | None
    pct_chg: float | None
    vol: float | None
    amount: float | None


class AdjFactorRow(BaseModel):
    ts_code: str
    trade_date: str
    adj_factor: float | None


class IndustryPeerBrief(BaseModel):
    ts_code: str
    name: str
    pe_ttm: float | None
    pb: float | None
    total_mv: float | None


class StockAnalysisResult(BaseModel):
    model_config = _ALLOW  # indicators carries Record<unknown>
    ts_code: str
    report: ReportDetail
    indicators: dict[str, Any]
    fundamental_risks: list[str]
    industry_peers: list[IndustryPeerBrief]


class TechnicalSignalItem(BaseModel):
    date: str
    type: str
    direction: str
    detail: str


class TechnicalSignals(BaseModel):
    ts_code: str
    samples: int
    latest_date: str | None = None
    latest_close: float | None = None
    signals: list[TechnicalSignalItem]
    snapshot: dict[str, float | None] | None = None
    reason: str | None = None
    degraded: bool = False
    degrade_reasons: list[dict[str, Any]] = Field(default_factory=list)
    price_adjustment_meta: dict[str, Any] = Field(default_factory=dict)


class TechnicalMacd(BaseModel):
    dif: list[float | None]
    dea: list[float | None]
    histogram: list[float | None]


class TechnicalBollinger(BaseModel):
    upper: list[float | None]
    middle: list[float | None]
    lower: list[float | None]


class TechnicalIndicators(BaseModel):
    ts_code: str
    samples: int
    dates: list[str]
    close: list[float]
    ma5: list[float | None] | None = None
    ma10: list[float | None] | None = None
    ma20: list[float | None] | None = None
    ma60: list[float | None] | None = None
    ema12: list[float | None] | None = None
    ema26: list[float | None] | None = None
    rsi14: list[float | None] | None = None
    macd: TechnicalMacd | None = None
    bollinger: TechnicalBollinger | None = None
    price_adjust_mode: str = "qfq"
    price_adjusted: bool = False
    adj_factor_samples: int | None = None
    degraded: bool = False
    degrade_reasons: list[dict[str, Any]] = Field(default_factory=list)
    price_adjustment_meta: dict[str, Any] = Field(default_factory=dict)


class IncomeRow(BaseModel):
    ts_code: str
    end_date: str
    ann_date: str | None
    report_type: str | None
    total_revenue: float | None
    revenue: float | None
    operate_profit: float | None
    total_profit: float | None
    n_income: float | None
    n_income_attr_p: float | None


class BalanceRow(BaseModel):
    ts_code: str
    end_date: str
    total_assets: float | None
    total_liab: float | None
    total_hldr_eqy_inc_min_int: float | None
    total_cur_assets: float | None
    total_cur_liab: float | None


class CashflowRow(BaseModel):
    ts_code: str
    end_date: str
    n_cashflow_act: float | None
    n_cashflow_inv_act: float | None
    n_cash_flows_fnc_act: float | None
    c_cash_equ_end_period: float | None


# --- market_routes / quote_routes (/market, /quote, /hot) · quotes.ts / market.ts / ops-task.ts ---


class RealtimeQuote(BaseModel):
    ts_code: str
    name: str | None
    price: float | None
    pre_close: float | None
    open: float | None
    high: float | None
    low: float | None
    chg: float | None
    pct_chg: float | None
    volume: float | None
    amount: float | None
    turnover: float | None
    pe_ttm: float | None
    pb: float | None
    total_mv: float | None
    circ_mv: float | None
    limit_up: float | None
    limit_down: float | None
    amplitude: float | None
    quote_time: str | None
    status: str


class IntradayQuotePoint(BaseModel):
    time: str
    price: float | None
    avg_price: float | None
    volume: float | None
    amount: float | None


class IntradayQuoteResponse(BaseModel):
    ts_code: str
    trade_date: str | None
    prev_trade_date: str | None
    prev_close: float | None
    today_points: list[IntradayQuotePoint]
    previous_points: list[IntradayQuotePoint]
    source: dict[str, Any] | str | None = None
    fetched_at: str | None


class HotStock(BaseModel):
    order: int
    ts_code: str
    code: str
    name: str
    market_flag: int
    hot_score: float | None
    pct_chg: float | None
    hot_rank_chg: int | None
    popularity_tag: str | None
    concept_tags: list[str]
    analyse_title: str | None
    analyse: str | None
    is_strong: bool
    reason_tags: list[str]


class HotStocksResponse(BaseModel):
    items: list[HotStock]
    fetched_at: str


class HotConceptStock(BaseModel):
    ts_code: str
    name: str
    pct_chg: float | None
    popularity_tag: str | None


class HotConcept(BaseModel):
    concept: str
    count: int
    stocks: list[HotConceptStock]


class HotConceptsResponse(BaseModel):
    items: list[HotConcept]
    fetched_at: str


class FundFlowPoint(BaseModel):
    time: str
    trade_time: str | None = None
    trade_date: str | None = None
    provider: str | None = None
    frequency: str | None = None
    main_net: float | None
    small_net: float | None
    medium_net: float | None
    big_net: float | None
    super_big_net: float | None
    buy_lg_amount: float | None = None
    sell_lg_amount: float | None = None
    buy_elg_amount: float | None = None
    sell_elg_amount: float | None = None
    net_mf_amount: float | None = None
    source_quality: str | None = None


class FundFlowResult(BaseModel):
    model_config = _ALLOW  # summary carries Record<unknown>
    ts_code: str
    code: str | None
    name: str | None
    klt: int
    provider: str | None = None
    frequency: str | None = None
    source_quality: str | None = None
    fetched_at: str
    points: list[FundFlowPoint]
    latest: FundFlowPoint | None
    main_net_sum: float | None
    summary: dict[str, Any] | None = None


class StartJobResult(BaseModel):
    job_id: int
    datasets: list[str]
    start_date: str
    end_date: str
    trade_days: int
    estimated_calls: int | None = None
    rate_per_minute: int | None = None
    estimated_minutes: int | None = None
    note: str | None = None


class SyncJobRow(BaseModel):
    id: int
    job_type: str
    datasets: str
    start_date: str | None
    end_date: str | None
    status: str
    total_days: int
    done_days: int
    fail_days: int
    total_rows: int
    started_at: str
    finished_at: str | None
    error_message: str | None


class ReconcileStaleResult(BaseModel):
    progress_reclaimed: int
    jobs_reclaimed: int


class DragonTigerItem(BaseModel):
    ts_code: str | None
    name: str | None
    trade_date: str | None
    close: float | None
    pct_chg: float | None
    net_buy_amt: float | None
    buy_amt: float | None
    sell_amt: float | None
    turnover: float | None
    reason: str | None
    explanation: str | None


class DragonTigerResponse(BaseModel):
    items: list[DragonTigerItem]
    total: int | None = None
    limit: int | None = None
    offset: int | None = None
    ts_code: str | None = None
    trade_date: str | None
    fetched_at: str
    provider: str | None = None
    source: str | None = None


class DragonTigerSeatsResponse(BaseModel):
    model_config = _ALLOW
    ts_code: str | None = None
    trade_date: str | None = None
    buy: list[dict[str, Any]] = []
    sell: list[dict[str, Any]] = []
    available: bool | None = None
    amount_unit: str | None = None  # yuan(诚实标注)
    as_of_note: str | None = None
    source: str | None = None


class DragonTigerDeskResponse(BaseModel):
    model_config = _ALLOW
    seat_name: str | None = None
    appearances: list[dict[str, Any]] = []
    count: int = 0
    source: str | None = None


class LimitUpPoolRow(BaseModel):
    model_config = _ALLOW
    ts_code: str | None = None
    name: str | None = None
    price: float | None = None
    limit_up_price: float | None = None
    pct: float | None = None
    limit_days: int | None = None
    first_seal: str | None = None
    last_seal: str | None = None
    seal_fund: float | None = None  # 封单额(元)
    break_times: int | None = None
    turnover: float | None = None
    industry: str | None = None
    zt_stat: str | None = None  # "N天M板"
    float_mv: float | None = None
    source: str | None = None  # 池来源=eastmoney_push2ex
    # THS 题材(仅 reason 可达时有;逐字段标 reason_source)
    reason_type: str | None = None
    limit_up_type: str | None = None
    suc_rate: float | None = None
    first_limit_up_time: str | None = None
    reason_source: str | None = None


class LimitUpPoolResponse(BaseModel):
    model_config = _ALLOW
    date: str | None = None
    tier: str | None = None
    count: int | None = 0  # 源异(degraded)→ None(禁显 0、有 tc 却显 0 = 造假)
    tc: int | None = None  # 服务端声称总条数
    items: list[LimitUpPoolRow] = []
    available: bool | None = None
    degraded: bool | None = None
    fetched_at: str | None = None
    as_of_note: str | None = None
    sources: dict[str, Any] | None = None
    reason_available: bool | None = None
    source_quality: str | None = None


class IndustryFundFlowItem(BaseModel):
    code: str
    name: str
    pct_chg: float | None
    main_net_amt: float | None
    main_net_pct: float | None
    super_big_net: float | None
    leader_name: str | None
    # FUNDFLOW-CHAIN(additive):hyzjl 一备带领涨股涨跌幅;东财/stockstar 径 None
    leader_pct_chg: float | None = None


class IndustryFundFlowResponse(BaseModel):
    items: list[IndustryFundFlowItem]
    fetched_at: str | None = None  # stale_cache 径=原抓取时刻(诚实口径·极端 cache 缺值容 None)
    # FUNDFLOW-CHAIN(additive):source/error 修前 service 已返但 schema 未声明=response_model
    # 静默滤掉(脱节补齐);source_quality ∈ live/degraded_semantics/stale_cache/unavailable。
    source: str | None = None
    source_quality: str | None = None
    error: str | None = None


# --- news_event_routes / macro_event_routes (/news, /events, /macro) · news.ts / events.ts / data-source.ts ---


class NewsRow(BaseModel):
    model_config = _ALLOW  # themes/evidence_refs/matched_stocks/ranking_explanation nested
    id: int
    title: str
    title_cn: str | None = None
    title_translated_by: str | None = None
    themes: list[dict[str, Any]] | None = None
    summary: str | None
    source: str
    url: str | None
    published_at: str | None
    sentiment: str | None
    impact_level: str | None
    related_ts_codes: str | None
    matched_ts_codes: list[str] | None = None
    matched_stocks: list[dict[str, Any]] | None = None
    evidence_refs: list[dict[str, Any]] | None = None
    search_score: float | None = None
    ranking_score: float | None = None
    ranking_explanation: dict[str, Any] | None = None


class NewsSearchResponse(BaseModel):
    items: list[NewsRow]
    next_cursor: str | None
    has_more: bool
    limit: int
    query: str | None
    source: str


class NewsSyncResult(BaseModel):
    saved: int
    fetched: int
    sources: list[str] | None = None


class NewsHoldingsResult(BaseModel):
    model_config = _ALLOW
    ts_codes: list[str]
    news: list[NewsRow]


class EventImpactRow(BaseModel):
    model_config = _ALLOW  # market_validation carries nested Record
    id: str
    event_id: str
    ts_code: str
    impact_direction: str | None
    impact_level: str | None
    confidence_score: float | None
    rationale: str | None
    status: str | None
    created_at: str | None
    event_title: str | None = None
    event_summary: str | None = None
    event_type: str | None = None
    occurred_at: str | None = None
    source_priority: int | None = None
    source_tier: str | None = None
    sources: str | None = None
    market_validation: dict[str, Any] | None = None


class EventChainRow(BaseModel):
    model_config = _ALLOW  # narrative/catalysts/targets deeply nested
    id: str
    narrative: dict[str, Any]
    catalysts: list[dict[str, Any]]
    targets: list[dict[str, Any]]
    edges: list[dict[str, Any]] | None = None


class EventChainsResponse(BaseModel):
    rows: list[EventChainRow]
    total: int
    limit: int
    offset: int
    generated_at: str | None


class MacroEventProbabilityRow(BaseModel):
    question: str | None
    outcome: str | None
    probability: float | None
    end_date: str | None
    fetched_at: str | None


class MacroEventProbabilitiesResponse(BaseModel):
    disclaimer: str
    rows: list[MacroEventProbabilityRow]


class HistoricalBackfillResult(BaseModel):
    model_config = _ALLOW  # validation carries Record<unknown>
    days: int
    fetched: int | None = None
    inserted: int | None = None
    skipped: int | None = None
    events_created: int | None = None
    impacts_created: int | None = None
    candidate_impacts: int | None = None
    symbols_considered: int | None = None
    validation: dict[str, Any] | None = None
    errors: list[dict[str, Any]] | None = None


# --- account_workspace_routes (/investment-accounts) · accountWorkspaceHooks.ts ---


class AccountValuation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    market_value: float | None
    total_assets: float | None
    as_of: datetime | None
    freshness: Literal["fresh", "stale", "unknown"]
    coverage: float = Field(ge=0, le=1)
    status: Literal["complete", "partial", "unavailable"]
    basis: Literal["latest_bounded_quote"]


class InvestmentAccount(BaseModel):
    id: int
    legacy_account_id: int | None
    broker_name: str
    account_name: str
    account_no_masked: str | None
    account_type: str
    currency: str
    status: str
    position_count: int
    market_value: float
    cash_balance: float


class InvestmentAccountValuedRow(InvestmentAccount):
    model_config = ConfigDict(extra="forbid")
    user_id: int
    metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    manual_cash_balance: float
    trade_cash_delta: float
    valuation: AccountValuation


class AccountPosition(BaseModel):
    model_config = _ALLOW
    id: int | None = None
    account_id: int | None = None
    account_name: str | None = None
    ts_code: str
    stock_name: str | None
    quantity: float
    avg_cost: float
    latest_price: float | None
    market_value: float
    floating_pnl: float
    floating_pnl_ratio: float | None
    source_accounts: list[dict[str, Any]] | None = None
    price_source: str | None = None
    quote_time: str | None = None


class AccountOverview(BaseModel):
    scope: str
    account_id: int | None
    account_count: int
    position_count: int
    cash_balance: float
    market_value: float
    total_assets: float
    floating_pnl: float
    floating_pnl_ratio: float | None
    accounts: list[InvestmentAccount]
    positions: list[AccountPosition]


class AccountTrade(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    account_id: int
    account_name: str
    ts_code: str
    stock_name: str | None
    trade_date: str
    trade_time: str | None
    side: str
    price: float
    quantity: float
    amount: float
    fee: float
    tax: float
    reason: str | None
    source: str
    status: Literal["ACTIVE", "REVERTED"]
    updated_at: IsoDt


class AccountTradeRevertResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trade: AccountTrade
    reverted: bool
    recalculation: dict[str, int] | None


class AccountImportNormalizedTrade(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ts_code: str | None
    stock_name: str | None
    trade_date: str | None
    trade_time: str | None
    side: Literal["BUY", "SELL"] | None
    price: str | None
    quantity: str | None
    amount: str | None
    fee: str | None
    tax: str | None
    external_id: str | None
    reason: str | None


class AccountImportBatchRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    account_id: int
    broker_template: Literal["STANDARD", "CITIC", "GUOTAI_HAITONG", "HUATAI"]
    status: Literal["PREVIEW", "CONFIRMED", "PARTIAL_CONFIRMED", "REVERTED"]
    total_rows: int
    new_rows: int
    duplicate_rows: int
    conflict_rows: int
    invalid_rows: int
    reverted_at: IsoDt | None
    created_at: IsoDt
    updated_at: IsoDt


class AccountImportRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    batch_id: int
    row_number: int
    status: Literal["READY", "DUPLICATE", "CONFLICT", "INVALID", "CONFIRMED", "REVERTED"]
    normalized_data: AccountImportNormalizedTrade
    error_message: str | None
    trade_id: int | None
    created_at: IsoDt


class AccountImportError(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_id: int
    code: Literal["DUPLICATE", "CONFLICT", "INVALID"]
    message: str


class AccountImportPreviewResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch: AccountImportBatchRow
    rows: list[AccountImportRow]
    deduped: bool


class AccountImportConfirmResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch: AccountImportBatchRow
    rows: list[AccountImportRow]
    confirmed: int
    errors: list[AccountImportError]
    recalculation: dict[str, int] | None = None


class AccountImportRevertResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    batch: AccountImportBatchRow
    rows: list[AccountImportRow]
    reverted: int
    recalculation: dict[str, int] | None


class AccountReview(BaseModel):
    id: int
    account_id: int
    account_name: str
    ts_code: str
    review_date: str
    mistake_tags: str | None
    lesson: str | None
    next_action: str | None
    score: float | None
    llm_summary: str | None


class AccountReviewPage(BaseModel):
    items: list[AccountReview]
    total: int
    limit: int
    has_more: bool
    next_cursor: str | None


class AccountNewsResult(BaseModel):
    model_config = _ALLOW
    account_id: int | None
    ts_codes: list[str]
    news: list[NewsRow]


class AccountRecalcResult(BaseModel):
    model_config = _ALLOW  # exact recalc-stat keys vary by service version


# --- research_portfolio_routes (/research-portfolios) · researchPortfolioTypes.ts ---


class ResearchPortfolioPosition(BaseModel):
    id: int
    portfolio_id: int
    user_id: int
    ts_code: str
    stock_name: str | None
    target_weight: float
    quantity: float | None
    avg_cost: float | None
    snapshot_price: float | None
    market_value: float | None
    note: str | None
    source: str


class ResearchPortfolio(BaseModel):
    model_config = _ALLOW  # constraints carries Record<unknown>
    id: int
    user_id: int
    name: str
    portfolio_type: str
    source_account_id: int | None
    source_account_name: str | None = None
    benchmark: str | None
    currency: str
    description: str | None
    status: str
    position_count: int | None = None
    total_target_weight: float | None = None
    total_market_value: float | None = None
    created_at: str
    updated_at: str
    positions: list[ResearchPortfolioPosition] | None = None
    constraints: dict[str, Any] | None = None


class ResearchPortfolioShare(BaseModel):
    id: int
    portfolio_id: int
    owner_user_id: int
    shared_with_user_id: int
    permission: str
    status: str
    note: str | None
    shared_with_username: str | None = None
    shared_with_display_name: str | None = None
    shared_with_email: str | None = None
    created_at: str
    updated_at: str


class SharedResearchPortfolio(BaseModel):
    id: int
    portfolio_id: int
    owner_user_id: int
    shared_with_user_id: int
    permission: str
    status: str
    note: str | None
    portfolio_name: str
    portfolio_type: str
    benchmark: str | None
    currency: str
    description: str | None
    portfolio_updated_at: str
    owner_username: str
    owner_display_name: str | None = None
    position_count: int
    total_target_weight: float


# analytical portfolio views — deeply nested; shallow (portfolio typed, rest dict)
class ResearchPortfolioCompare(BaseModel):
    model_config = _ALLOW
    portfolio: ResearchPortfolio
    account_scope: str
    account_id: int | None
    total_assets: float
    rows: list[dict[str, Any]]
    summary: dict[str, Any]
    constraint_warnings: list[dict[str, Any]]


class ResearchPortfolioBacktest(BaseModel):
    model_config = _ALLOW
    portfolio: ResearchPortfolio
    params: dict[str, Any]
    summary: dict[str, Any]
    equity_curve: list[dict[str, Any]]
    benchmark: dict[str, Any]
    positions: list[dict[str, Any]]


class ResearchPortfolioRebalanceDraft(BaseModel):
    model_config = _ALLOW
    portfolio: ResearchPortfolio
    account_scope: str
    account_id: int | None
    generated_from: str
    summary: dict[str, Any]
    orders: list[dict[str, Any]]
    constraint_warnings: list[dict[str, Any]]
    disclaimer: str


class ResearchPortfolioRiskBudget(BaseModel):
    model_config = _ALLOW
    portfolio: ResearchPortfolio
    params: dict[str, Any]
    budget: dict[str, Any]
    metrics: dict[str, Any]
    violations: list[dict[str, Any]]
    summary: dict[str, Any]
    backtest_summary: dict[str, Any]


class DeletedResult(BaseModel):
    deleted: bool
    id: int


class RevokedResult(BaseModel):
    revoked: bool
    id: int


# --- operations_routes (/reports, /scheduler, /notifications, /tasks) · system.ts ---


class SchedulerJob(BaseModel):
    model_config = _ALLOW  # args Record<unknown>
    name: str
    description: str
    enabled: bool
    cron_hour: int | None
    cron_minute: int | None
    cron_weekdays: list[int] | None
    interval_seconds: int | None
    skip_holidays: bool
    max_retries: int
    last_run_at: str | None
    next_run_at: str | None = None
    schedule_summary: str | None = None
    args: dict[str, Any]


class SchedulerStatus(BaseModel):
    running: bool
    jobs: list[SchedulerJob]


class SchedulerRun(BaseModel):
    id: int
    job_name: str
    triggered_by: str
    status: str
    started_at: str
    finished_at: str | None
    latency_ms: int | None
    attempt_count: int
    error_message: str | None


class SchedulerToggleResult(BaseModel):
    model_config = _ALLOW
    running: bool | None = None


class NotificationChannel(BaseModel):
    channel: str
    enabled: bool
    target: str | None


class NotificationLog(BaseModel):
    id: int
    channel: str
    title: str
    target: str | None
    status: str
    attempt_count: int
    error_message: str | None
    created_at: str


class NotificationTestResult(BaseModel):
    model_config = _ALLOW
    results: dict[str, Any]


# --- system_routes (/health, /meta, /admin ops/object/data-sync) · system.ts /
#     ops-dashboard.ts / ops-task.ts / admin.ts / account.ts. Admin payloads are
#     deeply nested → shallow models (scalars typed, deep objects ``dict``/``Any``,
#     ``extra="allow"``). --------------------------------------------------------


class HealthStatus(BaseModel):
    model_config = _ALLOW
    status: str


class MetaPayload(BaseModel):
    model_config = _ALLOW
    app_name: str
    app_env: str
    debug: bool
    tushare_configured: bool
    llm_configured: bool
    llm_model: str | None = None
    notify_default_channels: list[str]
    report_root: str | None = None


class OpsDashboard(BaseModel):
    model_config = _ALLOW  # nested ops sections (tushare/tasks/sync/market/...)
    generated_at: str
    window_hours: int


class DataSyncStrategyResponse(BaseModel):
    model_config = _ALLOW
    policies: Any | None = None
    audit: dict[str, Any] | None = None


class DataSyncCoverageSnapshot(BaseModel):
    model_config = _ALLOW
    generated_at: str


class DataSyncCatchupPlan(BaseModel):
    model_config = _ALLOW
    idempotency_key: str | None = None
    actions: list[dict[str, Any]]
    summary: dict[str, Any]


class DataSyncCatchupResponse(BaseModel):
    model_config = _ALLOW
    task: dict[str, Any] | None = None
    dispatch: dict[str, Any] | None = None
    plan: dict[str, Any] | None = None


class NewsGovernanceAudit(BaseModel):
    model_config = _ALLOW  # deeply nested gate/audit blocks
    generated_at: str
    status: str


class NewsIngestReplayResult(BaseModel):
    model_config = _ALLOW
    batch_id: int
    batch_key: str
    dry_run: bool


class ObjectAssetsResponse(BaseModel):
    model_config = _ALLOW
    items: list[dict[str, Any]]
    limit: int
    filters: dict[str, Any]
    summary: list[dict[str, Any]]


class NewsObjectRefsResponse(BaseModel):
    model_config = _ALLOW
    items: list[dict[str, Any]]
    limit: int
    filters: dict[str, Any]


class ObjectAccessAuditsResponse(BaseModel):
    model_config = _ALLOW
    items: list[dict[str, Any]]
    limit: int
    filters: dict[str, Any]


# --- config_routes / llm_routes / management_routes(backup) / admin stragglers ·
#     system.ts / admin.ts / data-source.ts -----------------------------------


class LLMCall(BaseModel):
    id: int
    user_id: int | None = None
    provider: str | None
    profile_id: int | None = None
    model: str | None
    task_type: str
    status: str
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    latency_ms: int | None
    error_message: str | None
    created_at: str


class LLMChatResponse(BaseModel):
    model_config = _ALLOW
    content: str
    model: str | None
    provider: str | None
    usage: dict[str, Any] | None = None
    latency_ms: int | None
    task_type: str
    audit_id: int | None
    external_audit_id: int | None
    profile_id: int | None
    profile_name: str | None


class OfficialLLMProvider(BaseModel):
    label: str
    base_url: str
    models: list[str]
    default_model: str


class LLMProfile(BaseModel):
    id: int
    user_id: int
    name: str
    provider: str
    provider_kind: str
    base_url: str
    model: str
    enabled: bool
    is_default: bool
    timeout_seconds: int
    max_retries: int
    tested_at: str | None
    test_status: str | None
    test_error: str | None
    has_api_key: bool
    api_key_mask: str | None
    created_at: str
    updated_at: str


class LLMProfileTestResult(BaseModel):
    model_config = _ALLOW
    ok: bool
    error: str | None = None
    latency_ms: int | None = None


class TushareSystemConfig(BaseModel):
    provider_key: str
    provider_type: str
    display_name: str
    source: str
    base_url: str
    api_url: str
    rate_per_minute: int
    min_interval_seconds: float
    parallel_workers: int
    verify_token_url: str | None
    mcp_url: str | None
    enabled: bool
    has_token: bool
    token_mask: str | None
    tested_at: str | None
    test_status: str | None
    test_error: str | None


class TushareTestResult(BaseModel):
    model_config = _ALLOW
    ok: bool
    error: str | None = None
    sample_size: int | None = None


class ExternalCallAudit(BaseModel):
    id: int
    user_id: int | None
    provider: str | None
    profile_id: int | None
    task_type: str
    model: str | None
    status: str
    latency_ms: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    error_class: str | None
    error_message: str | None
    created_at: str


class BackupFile(BaseModel):
    name: str
    path: str
    size_bytes: int
    modified_at: str


class TableExportResult(BaseModel):
    table: str
    path: str
    rows: int


class DataSourceHealthHistoryRow(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_kind: str
    source_key: str
    dataset: str | None = None
    sample_count: int
    success_rate: float | None = None
    p95_latency_ms: float | None = None
    consecutive_failures: int
    last_observed_at: str | None = None


class DataSourceHealthHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: Literal[7, 30]
    query_version: str
    sources: list[DataSourceHealthHistoryRow]


class DataSourceHealthResponse(BaseModel):
    model_config = _ALLOW
    results: list[dict[str, Any]]
    summary: dict[str, Any]
    last_checked_at: str | None = None
    history: DataSourceHealthHistory | None = None


class RepairNamesResult(BaseModel):
    model_config = _ALLOW
    fixed_count: int
    fixed: list[dict[str, Any]]


# --- theme / alert / decision / trade-journal / quant / iwencai / instruments /
#     watchlist (misc) · theme.ts / alert.ts / decision.ts / market.ts /
#     account.ts. List-wrapper responses use a shallow ``{items: [...]}`` model. -


class Theme(BaseModel):
    model_config = _ALLOW
    id: int
    family_id: int | None = None
    user_id: int | None = None
    slug: str
    name: str
    name_en: str | None = None
    category: str | None = None
    parent_id: int | None = None
    kind: str
    description: str | None = None
    sort_order: int | None = None
    status: str
    created_at: str | None = None
    updated_at: str | None = None


class ThemeAutoCandidateRow(BaseModel):
    """Closed ADMIN projection for an AUTO theme awaiting disposition."""

    model_config = ConfigDict(extra="forbid")

    id: int
    family_id: int | None = None
    user_id: None = None
    slug: str
    name: str
    name_en: str | None = None
    category: str | None = None
    parent_id: int | None = None
    kind: Literal["AUTO"]
    description: str | None = None
    sort_order: int
    status: Literal["ACTIVE", "ARCHIVED", "REMOVED"]
    evidence: dict[str, Any] | None = None
    created_at: str | None = None
    updated_at: str | None = None
    member_count: int = Field(ge=0)
    avg_pct_chg: float | None = None


class ThemeAutoCandidatePage(BaseModel):
    """Closed offset page returned only by the ADMIN candidate endpoint."""

    model_config = ConfigDict(extra="forbid")

    rows: list[ThemeAutoCandidateRow]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=100)
    offset: int = Field(ge=0)


class ThemeMember(BaseModel):
    model_config = _ALLOW
    id: int
    theme_id: int
    ts_code: str
    stock_name: str | None = None
    weight: float | None = None
    source: str | None = None
    note: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class RemovedResult(BaseModel):
    model_config = _ALLOW
    removed: bool


class WatchlistGroup(BaseModel):
    model_config = _ALLOW
    id: int
    family_id: int | None = None
    user_id: int | None = None
    account_id: int | None = None
    portfolio_id: int | None = None
    name: str
    kind: str
    theme_id: int | None = None
    sort_order: int | None = None
    status: str
    created_at: str | None = None
    updated_at: str | None = None


class WatchlistRow(BaseModel):
    model_config = _ALLOW
    id: int
    family_id: int | None
    user_id: int | None
    account_id: int | None
    portfolio_id: int | None = None
    group_id: int | None = None
    ts_code: str
    stock_name: str | None
    source: str | None
    note: str | None
    status: str
    # B-1 候选池(迁移 082):stage 枚举 CANDIDATE/VERIFYING/VERIFIED/DECIDED/HOLDING/ARCHIVED;
    # 带默认值兼容迁移前 payload。响应仍 ApiEnvelope[list[WatchlistRow]](AO-3·不包 {items,total})。
    stage: str = "CANDIDATE"
    source_ref_id: str | None = None
    stage_changed_at: str | None = None
    created_at: str | None
    updated_at: str | None


class WatchlistBatchSkip(BaseModel):
    model_config = _ALLOW
    ts_code: str
    reason: str  # already_in_pool | already_holding | invalid_ts_code


class WatchlistBatchAddResult(BaseModel):
    model_config = _ALLOW  # K-1 POST /watchlist/batch
    created: int
    skipped: list[WatchlistBatchSkip]


class AlertRule(BaseModel):
    model_config = _ALLOW  # extends AlertRulePayload; params Record<unknown>
    id: int
    status: str
    last_distance_pct: float | None = None
    last_distance: float | None = None
    last_distance_unit: Literal[
        "relative_ratio",
        "ratio_delta",
        "percentile_delta",
        "score_delta",
    ] | None = None


class AlertRuleListResponse(BaseModel):
    model_config = _ALLOW
    rows: list[AlertRule]
    total: int
    limit: int
    offset: int
    price_basis: str


class AlertTrigger(BaseModel):
    model_config = _ALLOW  # snapshot Record<unknown>
    id: int
    rule_id: int
    ts_code: str


class AlertTriggerListResponse(BaseModel):
    model_config = _ALLOW
    items: list[AlertTrigger]


class ActionQueueItem(BaseModel):
    model_config = _ALLOW  # payload Record<unknown>
    id: int
    ts_code: str
    source_type: str
    source_id: int
    action: str
    priority: int
    status: str


class ActionQueueListResponse(BaseModel):
    model_config = _ALLOW
    items: list[ActionQueueItem]


class ActionItem(BaseModel):
    """K-3 分组条目:ActionQueueItem 加法扩展(stock_name/payload/due_at/created_at/actionable)。

    VERIFY 虚拟组=伪 item(id=null·actionable=false·action='GO_VERIFY'·payload={ts_code},
    来自 watchlist 非队列·前端不渲 ack/resolve、点击直达个股页);其余四组真 item actionable=true。
    """

    model_config = _ALLOW
    id: int | None = None
    ts_code: str
    stock_name: str | None = None
    source_type: str | None = None
    source_id: int | None = None
    action: str
    priority: int | None = None
    status: str | None = None
    payload: dict[str, Any] | None = None
    due_at: str | None = None
    created_at: str | None = None
    actionable: bool = True


class ActionQueueGroup(BaseModel):
    model_config = _ALLOW
    key: str  # VERIFY | REPORT | EVENT | REVIEW | ALERT
    count: int
    top: list[ActionItem]


class ActionQueueGroupedResponse(BaseModel):
    model_config = _ALLOW  # K-3 GET /action-queue?group_by=lifecycle
    groups: list[ActionQueueGroup]


class TradePlan(BaseModel):
    model_config = _ALLOW  # extends TradePlanCreatePayload; citations unknown[]
    id: int
    status: str
    source_report_id: int
    filled_shares: float | None = None
    fill_count: int | None = None
    simulated_pnl: float | None = None
    simulated_return_ratio: float | None = None


class TradePlanListResponse(BaseModel):
    model_config = _ALLOW
    rows: list[TradePlan]
    total: int
    limit: int
    offset: int


class DecisionJournalSummary(BaseModel):
    model_config = _ALLOW  # deeply nested optional aggregates
    total_count: int | None = None
    win_rate: float | None = None


class IwencaiResponse(BaseModel):
    model_config = _ALLOW  # items[].raw Record<unknown>
    query: str
    items: list[dict[str, Any]]
    total: int | None = None
    columns: list[str] | None = None
    status: str
    x_claw_configured: bool
    raw_msg: str | None = None
    fetched_at: str


class IwencaiStatus(BaseModel):
    x_claw_configured: bool


class InstrumentRow(BaseModel):
    ts_code: str
    instrument_type: str
    name: str
    exchange: str | None
    currency: str
    list_date: str | None
    delist_date: str | None
    extra: str | None
    created_at: str
    updated_at: str


# --- account_workspace_routes cash-flows (DM-3 tail; HOLD released) ·
#     faithful flat mirror of account_cash_flows output (14 cols). -----------


class CashFlowRow(BaseModel):
    id: int
    user_id: int
    account_id: int | None
    flow_type: str
    flow_date: date
    amount: float
    currency: str
    ts_code: str | None
    note: str | None
    created_at: IsoDt
    updated_at: IsoDt
    source: str
    status: str
    account_name: str
