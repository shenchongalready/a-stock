import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "../client";
import { invalidateDecisionPlanTruth } from "../queryInvalidationPolicies";
import { parseOr, parseStrict } from "../schemas/common";
import {
  confirmSimulateSchema,
} from "../schemas/decisionAnalysis";
import {
  decisionJournalSchema,
  getTradePlanCapabilities,
  linkTradePlanSchema,
  tradePlanPageSchema,
} from "../schemas/decisionTradePlans";
import { PublicHttpError, toPublicError } from "@/lib/publicError";
import { STALE } from "./staleTimes";

type TradePlanAction = "canAdjust" | "canConfirm" | "canFinalize" | "canLinkTrade";

class TradePlanActionError extends Error {
  constructor(message = "当前计划状态不允许此操作，请刷新后重试") {
    super(message);
    this.name = "TradePlanActionError";
  }
}

function requireTradePlanAction(currentStatus: unknown, action: TradePlanAction) {
  if (!getTradePlanCapabilities(currentStatus)[action]) throw new TradePlanActionError();
}

function requireAdjustmentFieldsOnly(patch: object) {
  if (Object.prototype.hasOwnProperty.call(patch, "status")) {
    throw new TradePlanActionError("计划调整不允许修改状态");
  }
}

function tradePlanErrorMessage(error: unknown, fallback: string): string {
  return error instanceof TradePlanActionError || error instanceof PublicHttpError
    ? error.message
    : fallback;
}

export function useTradePlans(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["trade-plans", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/trade-plans", params, { signal }).then((data) => parseStrict(tradePlanPageSchema, data)),
    staleTime: STALE.analysis,
  });
}

const JOURNAL_FALLBACK = { by_symbol: [], recent: [] };

export function useDecisionJournal(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["decision-journal", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/decision-journal", params, { signal }).then((data) => parseOr(decisionJournalSchema, data, JOURNAL_FALLBACK)),
    staleTime: STALE.analysis,
  });
}

/** Confirm 永远只做模拟校验，不产生持久化写入或失效。 */
export function useConfirmTradePlan() {
  const fallback = "模拟校验失败";
  return useMutation({
    mutationFn: async (vars: { id: string | number; currentStatus: unknown; price?: number | null; stop_loss?: number | null; take_profit?: number | null }) => {
      try {
        requireTradePlanAction(vars.currentStatus, "canConfirm");
        const data = await api.post<unknown>(`/trade-plans/${vars.id}/confirm`, {
          simulate: true,
          execute: false,
          price: vars.price ?? null,
          stop_loss_price: vars.stop_loss ?? null,
          take_profit_price: vars.take_profit ?? null,
        });
        return parseStrict(confirmSimulateSchema, data);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => toast.success("模拟校验完成(仅模拟·不真实下单)"),
    onError: (error) => toast.error(tradePlanErrorMessage(error, fallback)),
  });
}

/** Finalize 是唯一 DRAFT→ACTIVE 状态流转，并刷新后端联动的关注状态。 */
export function useSaveTradePlan() {
  const queryClient = useQueryClient();
  const fallback = "写入决策日志失败";
  return useMutation({
    mutationFn: async (vars: { id: string | number; currentStatus: unknown; price?: number | null; stop_loss?: number | null; take_profit?: number | null }) => {
      try {
        requireTradePlanAction(vars.currentStatus, "canFinalize");
        return await api.patch<unknown>(`/trade-plans/${vars.id}`, {
          status: "ACTIVE",
          plan_price: vars.price ?? null,
          stop_loss_price: vars.stop_loss ?? null,
          take_profit_price: vars.take_profit ?? null,
        });
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => {
      invalidateDecisionPlanTruth(queryClient);
      queryClient.invalidateQueries({ queryKey: ["watchlist"] });
      toast.success("已写入决策日志");
    },
    onError: (error) => toast.error(tradePlanErrorMessage(error, fallback)),
  });
}

export function useCreateTradePlan() {
  const queryClient = useQueryClient();
  const fallback = "建卡失败";
  return useMutation({
    mutationFn: async (body: {
      ts_code: string;
      direction: "BUY" | "SELL" | "ADD" | "REDUCE";
      source_report_id: number;
      plan_price?: number | null;
      position_pct?: number | null;
      stop_loss_price?: number | null;
      take_profit_price?: number | null;
      rationale?: string | null;
    }) => {
      try {
        return await api.post<unknown>("/trade-plans", body);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => {
      invalidateDecisionPlanTruth(queryClient);
      toast.success("决策卡已建(模拟计划·引用与置信自研判继承)");
    },
    onError: (error) => toast.error(tradePlanErrorMessage(error, fallback)),
  });
}

export function useUpdateTradePlan() {
  const queryClient = useQueryClient();
  const fallback = "计划更新失败";
  return useMutation({
    mutationFn: async (vars: {
      id: string | number;
      currentStatus: unknown;
      patch: Partial<{
        plan_price: number | null;
        position_pct: number | null;
        stop_loss_price: number | null;
        take_profit_price: number | null;
        valid_until: string | null;
        rationale: string | null;
      }>;
    }) => {
      try {
        requireTradePlanAction(vars.currentStatus, "canAdjust");
        requireAdjustmentFieldsOnly(vars.patch);
        return await api.patch<unknown>(`/trade-plans/${vars.id}`, vars.patch);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: () => {
      invalidateDecisionPlanTruth(queryClient);
      toast.success("计划已更新");
    },
    onError: (error) => toast.error(tradePlanErrorMessage(error, fallback)),
  });
}

/** 累计成交状态完全由服务端返回，客户端不推算。 */
export function useLinkTrade() {
  const queryClient = useQueryClient();
  const fallback = "成交回填失败";
  return useMutation({
    mutationFn: async (vars: { id: string | number; currentStatus: unknown; trade_id: number }) => {
      try {
        requireTradePlanAction(vars.currentStatus, "canLinkTrade");
        const data = await api.post<unknown>(`/trade-plans/${vars.id}/link-trade`, { trade_id: vars.trade_id });
        return parseStrict(linkTradePlanSchema, data);
      } catch (error) {
        throw toPublicError(error, fallback);
      }
    },
    onSuccess: (plan) => {
      invalidateDecisionPlanTruth(queryClient);
      toast.success(plan.status === "QUEUED" ? "已回填部分成交，计划仍待成交" : "累计成交完成");
    },
    onError: (error) => toast.error(tradePlanErrorMessage(error, fallback)),
  });
}
