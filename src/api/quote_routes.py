from fastapi import APIRouter, HTTPException, Query

from src.api.response_models import (
    ApiEnvelope,
    FundFlowResult,
    HotConceptsResponse,
    HotStocksResponse,
    IntradayQuoteResponse,
    RealtimeQuote,
)
from src.infrastructure.responses import success_response
from src.services.market.fund_flow_unified_service import fetch_realtime_fund_flow
from src.services.market.intraday_quote_service import fetch_intraday_quote
from src.services.market.level2_orderbook_service import fetch_orderbook
from src.services.providers.tencent_quote_service import (
    fetch_realtime_quote,
    fetch_realtime_quotes,
)
from src.services.providers.ths_hot_service import (
    attach_industry,
    attribute_strong_stocks,
    fetch_hot_stocks,
    fetched_at as ths_hot_fetched_at,
    hot_concepts_summary,
)

router = APIRouter()

@router.get("/quote/realtime", tags=["quote"], responses={200: {"model": ApiEnvelope[list[RealtimeQuote]]}})
def realtime_quote_batch_api(
    ts_codes: str = Query(..., description="逗号分隔的 ts_code，如 600000.SH,000001.SZ"),
):
    codes = [code.strip().upper() for code in ts_codes.split(",") if code.strip()]
    if not codes:
        raise HTTPException(status_code=400, detail="ts_codes is empty")
    return success_response(data=fetch_realtime_quotes(codes))

@router.get("/quote/realtime/{ts_code}", tags=["quote"])
def realtime_quote_single_api(ts_code: str):
    data = fetch_realtime_quote(ts_code.upper())
    if data is None:
        raise HTTPException(status_code=404, detail="quote not found")
    return success_response(data=data)

@router.get("/quote/intraday/{ts_code}", tags=["quote"], responses={200: {"model": ApiEnvelope[IntradayQuoteResponse]}})
def intraday_quote_api(ts_code: str):
    try:
        data = fetch_intraday_quote(ts_code.upper())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not data.get("today_points") and not data.get("previous_points"):
        raise HTTPException(status_code=502, detail="intraday quote upstream returned no points")
    return success_response(data=data)

@router.get("/quote/orderbook/{ts_code}", tags=["quote"])
def orderbook_api(ts_code: str):
    # 透传 level2_orderbook_service 的 L1 五档快照;诚实标口径 level=L1_five_tier(是 L1 五档、非 L2 逐笔)。
    # source/fetched_at 由 service 提供;取不到 → service 返 {error, fetched_at} 空态,原样透传(不造假)。
    data = fetch_orderbook(ts_code)
    return success_response(data={**data, "level": "L1_five_tier"})

@router.get("/hot/stocks", tags=["hot"], responses={200: {"model": ApiEnvelope[HotStocksResponse]}})
def hot_stocks_api(
    hot_type: str = Query(default="hour", description="hour=实时榜 / day=当日榜"),
    list_type: str = Query(default="normal", description="normal=股票 / concept=概念 / industry=行业"),
    limit: int = Query(default=50, ge=1, le=100),
):
    try:
        data = fetch_hot_stocks(hot_type=hot_type, list_type=list_type, limit=limit)  # type: ignore[arg-type]
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    data = attach_industry(data)  # ⑰ 批量 join stock_metadata.industry 补 industry(单查、防 N+1)
    return success_response(
        data={"items": data, "fetched_at": ths_hot_fetched_at(hot_type=hot_type, list_type=list_type)}
    )

@router.get("/hot/strong", tags=["hot"], responses={200: {"model": ApiEnvelope[HotStocksResponse]}})
def hot_strong_api(
    min_pct_chg: float = Query(default=7.0, ge=0, le=20, description="最小涨幅（百分点），默认 7"),
    top_n: int = Query(default=20, ge=1, le=50),
):
    try:
        data = attribute_strong_stocks(min_pct_chg=min_pct_chg, top_n=top_n)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return success_response(data={"items": data, "fetched_at": ths_hot_fetched_at()})

@router.get("/hot/concepts", tags=["hot"], responses={200: {"model": ApiEnvelope[HotConceptsResponse]}})
def hot_concepts_api():
    try:
        data = hot_concepts_summary()
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return success_response(data={"items": data, "fetched_at": ths_hot_fetched_at()})

@router.get("/quote/fund-flow/{ts_code}", tags=["quote"], responses={200: {"model": ApiEnvelope[FundFlowResult]}})
def fund_flow_single_api(
    ts_code: str,
    klt: int = Query(default=1, description="1=1分钟 / 5=5分钟 / 15 / 30 / 60 / 101=日线"),
    limit: int = Query(default=0, ge=0, le=2000, description="返回点数；0=全部"),
):
    try:
        data = fetch_realtime_fund_flow(ts_code.upper(), klt=klt, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return success_response(data=data)
