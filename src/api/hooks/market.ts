import { useQuery } from "@tanstack/react-query";
import { api } from "../client";
import { parseOr } from "../schemas/common";
import {
  industryFundFlowSchema,
  marketBreadthSchema,
  hotStocksResponseSchema,
  hotConceptsResponseSchema,
  eventChainsResponseSchema,
  macroEventProbabilitiesSchema,
} from "../schemas/market";
import type {
  EventChainsResponse,
  HotConceptsResponse,
  HotStocksResponse,
  IndustryFundFlow,
} from "../schemas/market";
import { STALE } from "./staleTimes";

const FUNDFLOW_FALLBACK: IndustryFundFlow = {
  items: [],
  source: "none",
  source_quality: "unavailable",
  error: null,
  fetched_at: null,
};

const HOT_STOCKS_FALLBACK: HotStocksResponse = { items: [], fetched_at: null };
const HOT_CONCEPTS_FALLBACK: HotConceptsResponse = { items: [], fetched_at: null };
const EVENT_CHAINS_FALLBACK: EventChainsResponse = {
  rows: [],
  total: 0,
  limit: 20,
  offset: 0,
  generated_at: null,
};
const MARKET_BREADTH_FALLBACK = { limit_rows: 0, limit_data_status: "missing" as const };

/** GET /analytics/market/breadth(市场宽度:涨跌家数 + 涨停跌停;批3 C)。 */
export function useMarketBreadth() {
  return useQuery({
    queryKey: ["analytics", "market", "breadth"],
    queryFn: ({ signal }) =>
      api.get<unknown>("/analytics/market/breadth", undefined, { signal }).then((d) => parseOr(marketBreadthSchema, d, MARKET_BREADTH_FALLBACK)),
    staleTime: STALE.intraday,
  });
}

/** GET /market/industry-fund-flow(行业资金流列表;FE-HANDOFF-048 四级来源链)。 */
export function useIndustryFundFlow(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["market", "industry-fund-flow", params ?? null],
    queryFn: ({ signal }) =>
      api
        .get<unknown>("/market/industry-fund-flow", params, { signal })
        .then((d) => parseOr(industryFundFlowSchema, d, FUNDFLOW_FALLBACK)),
    staleTime: STALE.intraday,
  });
}

/** GET /hot/stocks(热度榜;保留 items + fetched_at envelope)。 */
export function useHotStocks(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["hot", "stocks", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/hot/stocks", params, { signal }).then((d) => parseOr(hotStocksResponseSchema, d, HOT_STOCKS_FALLBACK)),
    staleTime: STALE.intraday,
  });
}

/** GET /hot/concepts(概念扩散;保留 items + fetched_at envelope)。 */
export function useHotConcepts(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["hot", "concepts", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/hot/concepts", params, { signal }).then((d) => parseOr(hotConceptsResponseSchema, d, HOT_CONCEPTS_FALLBACK)),
    staleTime: STALE.intraday,
  });
}

/** GET /events/chains(事件链;保留 rows/total/limit/offset/generated_at envelope)。 */
export function useEventChains(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["events", "chains", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/events/chains", params, { signal }).then((d) => parseOr(eventChainsResponseSchema, d, EVENT_CHAINS_FALLBACK)),
    staleTime: STALE.analysis,
  });
}

/** GET /macro/event-probabilities(批5:Polymarket 概率温度计接真)。 */
export function useMacroEventProbabilities() {
  return useQuery({
    queryKey: ["macro", "event-probabilities"],
    queryFn: ({ signal }) => api.get<unknown>("/macro/event-probabilities", undefined, { signal }).then((d) => parseOr(macroEventProbabilitiesSchema, d, { rows: [] })),
    staleTime: STALE.analysis,
  });
}
