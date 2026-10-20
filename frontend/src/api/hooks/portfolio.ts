import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, unwrapList } from "../client";
import { parseStrict, parseOr } from "../schemas/common";
import {
  portfolioValuationSchema,
  investmentAccountSchema,
  positionRowSchema,
  ledgerRowSchema,
  cashFlowRowSchema,
  portfolioReviewPageSchema,
  industryExposureSchema,
  backtestSchema,
  riskSnapshotSchema,
  attributionSchema,
  rebalanceSchema,
  portfolioValuationPercentileSchema,
} from "../schemas/portfolio";
import { STALE } from "./staleTimes";
import { toTradeSide } from "@/lib/semantics";
import { PublicHttpError, toPublicError } from "@/lib/publicError";

/** GET /analytics/portfolio/valuation。 */
export function usePortfolioValuation(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["portfolio", "valuation", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/analytics/portfolio/valuation", params, { signal }).then((d) => parseStrict(portfolioValuationSchema, d)),
    staleTime: STALE.analysis,
  });
}

/**
 * FE-CONSUME-001 c:GET /analytics/portfolio/valuation-percentile(组合估值分位·FE-HANDOFF-036 #3)。
 * 批1-fix2:**无 account_id 不发请求**(端点要 account_id·初始无账户会 422)→ enabled 守卫。
 */
export function usePortfolioValuationPercentile(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["portfolio", "valuation-percentile", params ?? null],
    enabled: params?.account_id != null,
    queryFn: ({ signal }) =>
      api
        .get<unknown>("/analytics/portfolio/valuation-percentile", params, { signal })
        .then((d) => parseStrict(portfolioValuationPercentileSchema, d)),
    staleTime: STALE.analysis,
  });
}

/** GET /investment-accounts(账户列表,切换器;待 v2 CONTRACT-SYNC)。 */
export function useInvestmentAccounts() {
  return useQuery({
    queryKey: ["investment-accounts"],
    queryFn: ({ signal }) => api.get<unknown>("/investment-accounts", undefined, { signal }).then((d) => unwrapList(d, investmentAccountSchema)),
    staleTime: STALE.analysis,
  });
}

/** GET /investment-accounts/positions(持仓;account 维度)。opts.enabled:条件消费方(如今日定向档持仓交集)按需拉。 */
export function usePositions(params?: Record<string, unknown>, opts?: { enabled?: boolean }) {
  return useQuery({
    queryKey: ["investment-accounts", "positions", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/investment-accounts/positions", params, { signal }).then((d) => unwrapList(d, positionRowSchema)),
    staleTime: STALE.intraday,
    enabled: opts?.enabled ?? true,
  });
}

/** GET 成交流水(交易流水)。 */
export function useLedger(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["investment-accounts", "trades", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/investment-accounts/trades", params, { signal }).then((d) => unwrapList(d, ledgerRowSchema)),
    staleTime: STALE.analysis,
  });
}

/** GET /investment-accounts/cash-flows(资金流水)。 */
export function useCashFlows(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["investment-accounts", "cash-flows", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/investment-accounts/cash-flows", params, { signal }).then((d) => unwrapList(d, cashFlowRowSchema)),
    staleTime: STALE.analysis,
  });
}

export const PORTFOLIO_REVIEW_PAGE_SIZE = 50;

export function portfolioReviewsQueryKey(accountId: string | undefined, cursor: string | null) {
  return ["portfolio", "reviews", accountId ?? null, PORTFOLIO_REVIEW_PAGE_SIZE, cursor] as const;
}

export function parsePortfolioReviewPage(payload: unknown) {
  const page = parseStrict(portfolioReviewPageSchema, payload);
  if (page.limit !== PORTFOLIO_REVIEW_PAGE_SIZE || page.items.length > PORTFOLIO_REVIEW_PAGE_SIZE) {
    throw new Error("复盘分页响应超出请求边界");
  }
  return page;
}

/** K-30:GET 交易复盘快照 keyset 页；只缓存当前活跃页，cursor 原样透传。 */
export function usePortfolioReviews(accountId?: string, cursor: string | null = null) {
  const params = accountId
    ? { paginated: true, limit: PORTFOLIO_REVIEW_PAGE_SIZE, account_id: accountId, cursor }
    : undefined;
  return useQuery({
    queryKey: portfolioReviewsQueryKey(accountId, cursor),
    enabled: accountId != null && accountId !== "",
    queryFn: ({ signal }) => api.get<unknown>("/investment-accounts/reviews", params, { signal }).then(parsePortfolioReviewPage),
    staleTime: STALE.analysis,
    gcTime: 0,
  });
}

/**
 * 补录成交(动作层):**未接券商 API、手动记一笔流水**——非真实下单。
 * POST /investment-accounts/{account_id}/trades → invalidate 持仓/流水/资金流水/概览。
 * FE-HANDOFF-041 ①:集合路径 `/investment-accounts/trades` 后端仅 GET,POST 打必 405——
 * account_id 走路径段(后端唯一写口);accountId 缺失时诚实拒绝,不打 `/undefined/` 假路径。
 */
/** 成交会改变账户、持仓与全部组合派生分析;按根 key 失效可覆盖后续新增子分析。 */
export function isTradeAffectedQuery(queryKey: readonly unknown[]): boolean {
  return queryKey[0] === "investment-accounts" || queryKey[0] === "account" || queryKey[0] === "portfolio";
}

export function useAddTrade(accountId?: string | number) {
  const qc = useQueryClient();
  return useMutation({
    // URLBUG-R2 ①:后端收 canonical `side:"BUY"|"SELL"`(真核 422 坐实,direction 中文不认)→ 替换键;
    // 读写不对称注意:ledger 读侧的 side 是展示中文("买入"),写侧是 canonical——不同方向,勿混。
    mutationFn: ({ direction, ...rest }: { direction: string; ts_code: string; stock_name?: string; quantity: number; price: number; trade_date: string; fee?: number; tax?: number }) =>
      accountId == null
        ? Promise.reject(new Error("缺少账户:请先选择账户再补录"))
        : api.post<unknown>(`/investment-accounts/${accountId}/trades`, { ...rest, side: toTradeSide(direction) }),
    onSuccess: () => {
      void qc.invalidateQueries({ predicate: (query) => isTradeAffectedQuery(query.queryKey) });
      toast.success("已补录成交(手动流水,非真实下单)");
    },
    onError: () => toast.error("补录失败"),
  });
}

/**
 * FE-F102 ①:POST /investment-accounts(AccountCreate:必填 account_name;broker_name/type/currency 有后端默认)。
 * 成功 invalidate 账户列表;onCreated 回调交新账户 id(调用方选中)。
 */
export function useCreateAccount() {
  const qc = useQueryClient();
  const fallback = "创建结果异常,请刷新确认";
  return useMutation({
    // FUNC-005 P2-03:响应 parseStrict(id 承重=schema 必填键)——原 safeParse 吞坏响应返 null,
    // 弹窗照关+onCreated 不达=假成功;现坏响应抛 → onError 提示、弹窗仅成功关、onCreated 必达。
    mutationFn: async (body: { account_name: string; broker_name?: string; account_no_masked?: string }) => {
      try {
        const data = await api.post<unknown>("/investment-accounts", body);
        return parseStrict(investmentAccountSchema, data);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["investment-accounts"] });
      toast.success("账户已创建");
    },
    onError: (error) => toast.error(error instanceof PublicHttpError ? error.message : fallback),
  });
}

/**
 * FE-F102 ②:POST /investment-accounts/{account_id}/cash-flows(CashFlowCreate:必填 flow_type/flow_date/amount)。
 * flow_type=中文真值域(入金/出金·镜像存量数据与后端 B-P1-01 口径);出金 amount 为负(镜像存量行形)。
 * 同 useAddTrade 纪律:account_id 走路径段,缺失诚实拒绝不打假路径。
 */
export function useAddCashFlow(accountId?: string | number) {
  const qc = useQueryClient();
  const fallback = "记流水失败";
  return useMutation({
    mutationFn: async (body: { flow_type: string; flow_date: string; amount: number; note?: string }) => {
      try {
        if (accountId == null) throw new Error("缺少账户:请先选择账户再记流水");
        return await api.post<unknown>(`/investment-accounts/${accountId}/cash-flows`, body);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => {
      // FUNC-005 P2-01:入金/出金改变现金/总资产/全部组合派生分析——与 useAddTrade 同 predicate;
      // 原两键窄面漏 portfolio 根(估值/风险/归因吃旧现金)。
      void qc.invalidateQueries({ predicate: (query) => isTradeAffectedQuery(query.queryKey) });
      toast.success("已记一笔资金流水");
    },
    onError: (error) => toast.error(error instanceof PublicHttpError ? error.message : fallback),
  });
}

/* ── 批 B 分析视图 hooks(容错 parseOr,缺口端点缺则 available:false 降级)。 ── */

const BACKTEST_FALLBACK = { metrics: [], equity: [], available: false };
const RISK_FALLBACK = { items: [], exposures: [] };
const ATTR_FALLBACK = {
  factors: [],
  specific_return: null,
  total_excess: null,
  residual: null,
  window: null,
  available: false,
  note: "归因响应格式异常，未展示不可信数据。",
};
const REBAL_FALLBACK = { rows: [], tca: [], active_exposure: [], available: false };

/** 组合行业暴露(FE-HANDOFF-033:无独立端点 → 从 `risk-exposure.industry_exposure` 取)。 */
export function useIndustryExposure(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["portfolio", "industry-exposure", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/analytics/portfolio/risk-exposure", params, { signal }).then((d) => {
        const block = (d ?? {}) as Record<string, unknown>;
        return unwrapList(block.industry_exposure, industryExposureSchema);
      }),
    staleTime: STALE.analysis,
  });
}

/** GET 组合回测。 */
export function usePortfolioBacktest(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["portfolio", "backtest", params ?? null],
    enabled: params?.account_id != null,
    queryFn: ({ signal }) => api.get<unknown>("/analytics/portfolio/backtest", params, { signal }).then((d) => parseOr(backtestSchema, d, BACKTEST_FALLBACK)),
    staleTime: STALE.analysis,
  });
}

/** GET /analytics/portfolio/risk-snapshot(风险评分 + CNE5 暴露)。 */
export function useRiskSnapshot(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["portfolio", "risk-snapshot", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/analytics/portfolio/risk-snapshot", params, { signal }).then((d) => parseOr(riskSnapshotSchema, d, RISK_FALLBACK)),
    staleTime: STALE.analysis,
  });
}

/** FE-HANDOFF-029:默认 trailing 12 月 PIT 归因；percent 数值直用，t_stat 当前恒 null。 */
export function usePortfolioAttribution(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["portfolio", "attribution", params ?? null],
    enabled: params?.account_id != null,
    queryFn: ({ signal }) => api.get<unknown>("/analytics/portfolio/attribution", params, { signal }).then((d) => parseOr(attributionSchema, d, ATTR_FALLBACK)),
    staleTime: STALE.analysis,
  });
}

/** GET 调仓建议(优化器 + TCA + 容量[缺口③] + 主动暴露,缺则 available:false)。 */
export function useRebalance(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["portfolio", "rebalance", params ?? null],
    enabled: params?.account_id != null,
    queryFn: ({ signal }) => api.get<unknown>("/analytics/portfolio/rebalance", params, { signal }).then((d) => parseOr(rebalanceSchema, d, REBAL_FALLBACK)),
    staleTime: STALE.analysis,
  });
}
