from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from src.api.auth_dependencies import admin_user, current_user
from src.api.response_models import (
    ApiEnvelope,
    EventConclusions,
    EventFactorStats,
    FactorConclusions,
    FactorSnapshot,
    IndustryComparison,
    Attribution,
    Backtest,
    MarketBreadth,
    Rebalance,
    MarketRegime,
    PortfolioOverview,
    PortfolioRiskExposure,
    PortfolioRiskSnapshot,
    PositionSuggestionResponse,
    ReportReadinessResult,
    StockChainMappings,
    StockDataQuality,
    StockRiskScore,
    ValuationPercentile,
    ValuationResult,
    ValuationVerdict,
)
from src.infrastructure.responses import success_response
from src.services.account import account_workspace_service
from src.services.account.account_attribution_service import account_attribution_report
from src.services.account.account_backtest_service import account_backtest_report
from src.services.account.account_rebalance_service import account_rebalance_report
from src.services.stock.analytics_service import (
    analyze_financial_trends,
    analyze_industry_comparison,
    analyze_valuation_percentile,
    calculate_stock_risk_score,
    portfolio_valuation_percentile,
)
from src.services.ops.ashare_mapper_service import list_stock_chain_mappings
from src.services.ops.auth_service import CurrentUser
from src.services.event.event_factor_service import event_factor_stats
from src.services.factor.factor_service import compute_factor_snapshot
from src.services.factor.factor_snapshot_document_service import factor_snapshot_read
from src.services.factor.factor_history_summary_service import get_factor_history_summary
from src.services.factor.factor_direction_monitor_service import get_latest_factor_direction_monitor_snapshot
from src.services.market.market_regime_service import compute_market_regime
from src.services.market.market_breadth_service import compute_market_breadth
from src.services.portfolio.portfolio_risk_service import analyze_portfolio_risk_exposure
from src.services.portfolio.portfolio_risk_snapshot_service import get_portfolio_risk_snapshot
from src.services.portfolio.position_sizing_service import generate_position_suggestions
from src.services.report.report_readiness_service import (
    cached_report_readiness_scan,
    repair_report_inputs,
    report_readiness_from_snapshot,
    scan_report_readiness_targets,
)
from src.services.stock.research_conclusion_service import (
    event_research_conclusions,
    factor_research_conclusions,
)
from src.services.stock.stock_data_quality_service import stock_data_quality
from src.services.report.report_input_snapshot_service import get_report_input_snapshot
from src.services.account.valuation_service import (
    analyze_holdings_valuation,
    analyze_valuation,
)

router = APIRouter()

def _reject_legacy_portfolio(portfolio_id: int | None = None, family_id: int | None = None) -> None:
    if portfolio_id is not None or family_id is not None:
        raise HTTPException(
            status_code=410,
            detail="legacy Family/Portfolio analytics scope is retired; use account_id",
        )

def _account_scoped_overview(
    *,
    user: CurrentUser,
    account_id: int | None,
    portfolio_id: int | None,
    realtime: bool,
) -> dict[str, Any]:
    _reject_legacy_portfolio(portfolio_id=portfolio_id)
    return account_workspace_service.account_analysis_overview(
        user.id,
        account_id,
        realtime=realtime,
    )

@router.get("/analytics/market/regime", tags=["analytics"], responses={200: {"model": ApiEnvelope[MarketRegime]}})
def analytics_market_regime_api():
    return success_response(data=compute_market_regime())

@router.get("/analytics/market/breadth", tags=["analytics"], responses={200: {"model": ApiEnvelope[MarketBreadth]}})
def analytics_market_breadth_api(
    date: str | None = Query(default=None, description="交易日 YYYY-MM-DD，默认最新交易日"),
):
    return success_response(data=compute_market_breadth(date=date))

@router.get("/analytics/portfolio/attribution", tags=["analytics"], responses={200: {"model": ApiEnvelope[Attribution]}})
def analytics_portfolio_attribution_api(
    account_id: int = Query(..., description="账户 id（归因按账户）"),
    start_date: str | None = Query(default=None, description="窗起 YYYY-MM-DD；默认 end−12 月"),
    end_date: str | None = Query(default=None, description="窗止 YYYY-MM-DD；默认今日"),
    user: CurrentUser = Depends(current_user),
):
    account_workspace_service.assert_account_owned(user.id, account_id)
    return success_response(
        data=account_attribution_report(
            user_id=user.id, account_id=account_id, start_date=start_date, end_date=end_date,
        )
    )

@router.get("/analytics/portfolio/rebalance", tags=["analytics"], responses={200: {"model": ApiEnvelope[Rebalance]}})
def analytics_portfolio_rebalance_api(
    account_id: int = Query(..., description="账户 id（调仓按账户）"),
    benchmark: str = Query(default="000300.SH", description="基准指数"),
    use_alpha: bool = Query(default=False, description="True=composite_score alpha 倾斜（未验、低置信）；默认纯风险"),
    turnover_max: float | None = Query(default=None, ge=0.0, le=2.0, description="单期换手上限（L1，默认 0.20）；集中账户可调高一步到位"),
    user: CurrentUser = Depends(current_user),
):
    account_workspace_service.assert_account_owned(user.id, account_id)
    return success_response(
        data=account_rebalance_report(
            user_id=user.id, account_id=account_id, benchmark_index_code=benchmark, use_alpha=use_alpha,
            turnover_max=turnover_max,
        )
    )

@router.get("/analytics/portfolio/backtest", tags=["analytics"], responses={200: {"model": ApiEnvelope[Backtest]}})
def analytics_portfolio_backtest_api(
    account_id: int = Query(..., description="账户 id（回测按账户固定权重）"),
    start_date: str | None = Query(default=None, description="窗起 YYYY-MM-DD；默认 end−~250 交易日"),
    end_date: str | None = Query(default=None, description="窗止 YYYY-MM-DD；默认最新交易日"),
    benchmark: str = Query(default="000300.SH", description="基准指数"),
    as_of: str | None = Query(default=None, description="持仓快照日 YYYY-MM-DD；默认最新交易日"),
    user: CurrentUser = Depends(current_user),
):
    account_workspace_service.assert_account_owned(user.id, account_id)
    return success_response(
        data=account_backtest_report(
            user_id=user.id, account_id=account_id, start_date=start_date, end_date=end_date,
            benchmark=benchmark, as_of=as_of,
        )
    )

@router.get("/analytics/portfolio/valuation-percentile", tags=["analytics"])
def analytics_portfolio_valuation_percentile_api(
    account_id: int = Query(..., description="账户 id（组合估值分位按账户）"),
    user: CurrentUser = Depends(current_user),
):
    # 单开端点(不进 overview):避免每次 overview 都跑近3年批量;组合估值分位 = Σ权重×个股分位 + 诚实 coverage。
    account_workspace_service.assert_account_owned(user.id, account_id)
    return success_response(data=portfolio_valuation_percentile(user_id=user.id, account_id=account_id))

@router.get("/analytics/events/factor-stats", tags=["analytics"], responses={200: {"model": ApiEnvelope[EventFactorStats]}})
def analytics_event_factor_stats_api(
    ts_code: str | None = Query(default=None),
    days: int = Query(default=365, ge=30, le=1095),
    limit: int = Query(default=5000, ge=100, le=20000),
):
    return success_response(
        data=event_factor_stats(ts_code=ts_code, days=days, limit=limit)
    )

@router.get("/analytics/research/factor-conclusions", tags=["analytics"], responses={200: {"model": ApiEnvelope[FactorConclusions]}})
def analytics_factor_research_conclusions_api(
    factors: str | None = Query(
        default=None,
        description="comma separated factors",
    ),
    horizon_days: int = Query(default=20, ge=1, le=120),
    window_days: int = Query(default=365, ge=60, le=3650),
    sample_limit: int = Query(default=80000, ge=5000, le=300000),
):
    factor_list = [
        item.strip()
        for item in (factors or "").split(",")
        if item.strip()
    ] or None
    return success_response(
        data=factor_research_conclusions(
            factors=factor_list,
            horizon_days=horizon_days,
            window_days=window_days,
            sample_limit=sample_limit,
        )
    )

@router.get("/analytics/research/event-conclusions", tags=["analytics"], responses={200: {"model": ApiEnvelope[EventConclusions]}})
def analytics_event_research_conclusions_api(
    ts_code: str | None = Query(default=None),
    days: int = Query(default=365, ge=30, le=1095),
    limit: int = Query(default=5000, ge=100, le=20000),
):
    return success_response(
        data=event_research_conclusions(
            ts_code=ts_code,
            days=days,
            limit=limit,
        )
    )

@router.get("/analytics/risk-model/factor-direction-monitor/latest", tags=["analytics"])
def analytics_factor_direction_monitor_latest_api():
    snapshot = get_latest_factor_direction_monitor_snapshot()
    if snapshot is None:
        raise HTTPException(status_code=404, detail="factor direction monitor snapshot not found")
    return success_response(data=snapshot)

@router.get("/analytics/stocks/{ts_code}/data-quality", tags=["analytics"], responses={200: {"model": ApiEnvelope[StockDataQuality]}})
def analytics_stock_data_quality_api(ts_code: str):
    return success_response(data=stock_data_quality(ts_code=ts_code))

@router.get("/analytics/stocks/{ts_code}/chain-mappings", tags=["analytics"], responses={200: {"model": ApiEnvelope[StockChainMappings]}})
def analytics_stock_chain_mappings_api(ts_code: str):
    # K-4 映射可见性:仅 status='ACTIVE'(service 层硬过滤·C-0f 泄露红线);契约 CONTRACT-FINAL K-4
    return success_response(data={"items": list_stock_chain_mappings(ts_code)})

@router.get("/analytics/stocks/{ts_code}/report-input-snapshot", tags=["analytics"])
def analytics_stock_report_input_snapshot_api(
    ts_code: str,
    account_id: int | None = Query(default=None),
    include_research: bool = Query(default=True),
    include_live_flows: bool = Query(default=False),
    force_refresh: bool = Query(default=False),
    user: CurrentUser = Depends(current_user),
):
    if account_id is not None:
        account_workspace_service.assert_account_owned(user.id, account_id)
    return success_response(
        data=get_report_input_snapshot(
            ts_code=ts_code,
            account_id=account_id,
            include_research=include_research,
            include_live_flows=include_live_flows,
            force_refresh=force_refresh,
        )
    )

@router.get(
    "/analytics/stocks/{ts_code}/report-readiness",
    tags=["analytics"],
)
def analytics_stock_report_readiness_api(
    ts_code: str,
    include_research: bool = Query(default=True),
):
    return success_response(
        data=report_readiness_from_snapshot(
            ts_code=ts_code,
            include_research=include_research,
        )
    )

@router.post(
    "/analytics/stocks/{ts_code}/report-inputs/repair",
    tags=["analytics"],
)
def analytics_repair_report_inputs_api(
    ts_code: str,
    years: int = Query(default=4, ge=1, le=10),
    include_announcements: bool = Query(default=True),
    _: CurrentUser = Depends(admin_user),
):
    return success_response(
        data=repair_report_inputs(
            ts_code=ts_code,
            years=years,
            include_announcements=include_announcements,
        ),
        message="report inputs repaired",
    )

@router.get("/analytics/report-readiness/scan", tags=["analytics"], responses={200: {"model": ApiEnvelope[ReportReadinessResult]}})
def analytics_report_readiness_scan_api(
    family_id: int | None = Query(default=None),
    user_id: int | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    ts_codes: str | None = Query(
        default=None,
        description="comma separated ts_codes",
    ),
    limit: int = Query(default=30, ge=1, le=200),
    user: CurrentUser = Depends(current_user),
):
    _reject_legacy_portfolio(portfolio_id=portfolio_id, family_id=family_id)
    explicit = [
        item.strip().upper()
        for item in (ts_codes or "").split(",")
        if item.strip()
    ] or None
    return success_response(
        data=cached_report_readiness_scan(
            user_id=user.id,
            account_id=account_id,
            ts_codes=explicit,
            limit=limit,
        )
    )

@router.post("/analytics/report-readiness/repair", tags=["analytics"], responses={200: {"model": ApiEnvelope[ReportReadinessResult]}})
def analytics_report_readiness_repair_api(
    family_id: int | None = Query(default=None),
    user_id: int | None = Query(default=None),
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    ts_codes: str | None = Query(
        default=None,
        description="comma separated ts_codes",
    ),
    limit: int = Query(default=30, ge=1, le=100),
    user: CurrentUser = Depends(current_user),
):
    _reject_legacy_portfolio(portfolio_id=portfolio_id, family_id=family_id)
    explicit = [
        item.strip().upper()
        for item in (ts_codes or "").split(",")
        if item.strip()
    ] or None
    return success_response(
        data=scan_report_readiness_targets(
            user_id=user.id,
            account_id=account_id,
            ts_codes=explicit,
            limit=limit,
            repair=True,
        ),
        message="report readiness repair finished",
    )

@router.get(
    "/analytics/stocks/{ts_code}/financial-trends",
    tags=["analytics"],
)
def analytics_financial_trends_api(
    ts_code: str,
    periods: int = Query(default=8, ge=2, le=40),
):
    return success_response(
        data=analyze_financial_trends(ts_code=ts_code, periods=periods)
    )

@router.get(
    "/analytics/stocks/{ts_code}/valuation-percentile",
    tags=["analytics"],
    responses={200: {"model": ApiEnvelope[ValuationPercentile]}},
)
def analytics_valuation_percentile_api(
    ts_code: str,
    window_days: int = Query(default=365 * 3, ge=30, le=365 * 10),
):
    return success_response(
        data=analyze_valuation_percentile(
            ts_code=ts_code,
            window_days=window_days,
        )
    )

@router.get(
    "/analytics/stocks/{ts_code}/industry-comparison",
    tags=["analytics"],
    responses={200: {"model": ApiEnvelope[IndustryComparison]}},
)
def analytics_industry_comparison_api(
    ts_code: str,
    top: int = Query(default=10, ge=2, le=50),
):
    return success_response(
        data=analyze_industry_comparison(ts_code=ts_code, top=top)
    )

@router.get("/analytics/stocks/{ts_code}/risk-score", tags=["analytics"], responses={200: {"model": ApiEnvelope[StockRiskScore]}})
def analytics_stock_risk_score_api(ts_code: str):
    return success_response(data=calculate_stock_risk_score(ts_code=ts_code))

@router.get("/analytics/stocks/{ts_code}/factors", tags=["analytics"], responses={200: {"model": ApiEnvelope[FactorSnapshot]}})
def analytics_stock_factors_api(
    ts_code: str,
    include_external: bool = Query(default=False),
):
    # PM-3b 子项1：默认读物化快照（factor_snapshot_documents）+ 新鲜度五态,纯读、无写副作用;
    # include_external=True（显式外呼东财分红）→ live 算 persist=False(同样去掉 GET 写副作用)。
    if include_external:
        return success_response(
            data=compute_factor_snapshot(ts_code=ts_code, include_external=True, persist=False)
        )
    return success_response(data=factor_snapshot_read(ts_code))

@router.get("/analytics/stocks/{ts_code}/factor-history-summary", tags=["analytics"])
def analytics_stock_factor_history_summary_api(
    ts_code: str,
    as_of: date | None = Query(default=None),
    factors: str | None = Query(default=None, description="comma separated factor names"),
    windows: str | None = Query(default=None, description="comma separated window days, e.g. 365,1095"),
    horizon_days: int = Query(default=20, ge=1, le=120),
    quantiles: int = Query(default=5, ge=2, le=10),
    min_samples_per_date: int = Query(default=50, ge=2, le=1000),
    force_refresh: bool = Query(default=False),
    compute_effectiveness_on_miss: bool = Query(default=True),
):
    factor_list = [
        item.strip()
        for item in (factors or "").split(",")
        if item.strip()
    ] or None
    window_values = tuple(
        int(item.strip())
        for item in (windows or "").split(",")
        if item.strip().isdigit()
    ) or (365, 1095)
    return success_response(
        data=get_factor_history_summary(
            ts_code=ts_code,
            as_of=as_of,
            factors=factor_list,
            windows=window_values,
            horizon_days=horizon_days,
            quantiles=quantiles,
            min_samples_per_date=min_samples_per_date,
            force_refresh=force_refresh,
            compute_effectiveness_on_miss=compute_effectiveness_on_miss,
        )
    )

@router.get(
    "/analytics/stocks/{ts_code}/valuation-verdict",
    tags=["analytics"],
    responses={200: {"model": ApiEnvelope[ValuationVerdict]}},
)
def analytics_valuation_verdict_api(
    ts_code: str,
    pe_anchor: float = Query(
        default=30.0,
        ge=5,
        le=100,
        description="估值锚点 PE，默认 30x",
    ),
):
    return success_response(
        data=analyze_valuation(ts_code=ts_code, pe_anchor=pe_anchor)
    )

@router.get("/analytics/portfolio/valuation", tags=["analytics"], responses={200: {"model": ApiEnvelope[ValuationResult]}})
def analytics_portfolio_valuation_api(
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    user: CurrentUser = Depends(current_user),
):
    _reject_legacy_portfolio(portfolio_id=portfolio_id)
    positions = account_workspace_service.list_positions(user.id, account_id, realtime=False)
    ts_codes = sorted({str(row["ts_code"]) for row in positions})
    return success_response(data=analyze_holdings_valuation(ts_codes))

@router.get("/analytics/portfolio/overview", tags=["analytics"], responses={200: {"model": ApiEnvelope[PortfolioOverview]}})
def analytics_portfolio_overview_api(
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    user: CurrentUser = Depends(current_user),
):
    overview = _account_scoped_overview(
        user=user,
        account_id=account_id,
        portfolio_id=portfolio_id,
        realtime=realtime,
    )
    return success_response(data=overview)

@router.get("/analytics/portfolio/risk-exposure", tags=["analytics"], responses={200: {"model": ApiEnvelope[PortfolioRiskExposure]}})
def analytics_portfolio_risk_exposure_api(
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    user: CurrentUser = Depends(current_user),
):
    overview = _account_scoped_overview(
        user=user,
        account_id=account_id,
        portfolio_id=portfolio_id,
        realtime=realtime,
    )
    return success_response(
        data=analyze_portfolio_risk_exposure(
            portfolio_id=portfolio_id,
            realtime=realtime,
            overview=overview,
        )
    )

@router.get("/analytics/portfolio/risk-snapshot", tags=["analytics"], responses={200: {"model": ApiEnvelope[PortfolioRiskSnapshot]}})
def analytics_portfolio_risk_snapshot_api(
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    force_refresh: bool = Query(default=False),
    max_single_weight: float = Query(default=0.20, ge=0.05, le=1.0),
    max_industry_weight: float = Query(default=0.35, ge=0.10, le=1.0),
    max_drawdown_budget: float = Query(default=0.12, ge=0.02, le=0.50),
    user: CurrentUser = Depends(current_user),
):
    try:
        overview = _account_scoped_overview(
            user=user,
            account_id=account_id,
            portfolio_id=portfolio_id,
            realtime=realtime,
        )
        return success_response(
            data=get_portfolio_risk_snapshot(
                user_id=user.id,
                account_id=account_id,
                portfolio_id=portfolio_id,
                realtime=realtime,
                force_refresh=force_refresh,
                overview=overview,
                max_single_weight=max_single_weight,
                max_industry_weight=max_industry_weight,
                max_drawdown_budget=max_drawdown_budget,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.get(
    "/analytics/portfolio/position-suggestions",
    tags=["analytics"],
    responses={200: {"model": ApiEnvelope[PositionSuggestionResponse]}},
)
def analytics_portfolio_position_suggestions_api(
    portfolio_id: int | None = Query(default=None),
    account_id: int | None = Query(default=None),
    realtime: bool = Query(default=True),
    max_single_weight: float = Query(default=0.20, ge=0.05, le=1.0),
    max_industry_weight: float = Query(default=0.35, ge=0.10, le=1.0),
    max_drawdown_budget: float = Query(default=0.12, ge=0.02, le=0.50),
    user: CurrentUser = Depends(current_user),
):
    overview = _account_scoped_overview(
        user=user,
        account_id=account_id,
        portfolio_id=portfolio_id,
        realtime=realtime,
    )
    exposure = analyze_portfolio_risk_exposure(
        portfolio_id=portfolio_id,
        realtime=realtime,
        overview=overview,
    )
    return success_response(
        data=generate_position_suggestions(
            portfolio_id=portfolio_id,
            realtime=realtime,
            exposure=exposure,
            max_single_weight=max_single_weight,
            max_industry_weight=max_industry_weight,
            max_drawdown_budget=max_drawdown_budget,
        )
    )
