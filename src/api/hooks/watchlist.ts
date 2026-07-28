import { useMemo } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, unwrapList } from "../client";
import { parseStrict } from "../schemas/common";
import { watchlistRowSchema, watchlistBatchResultSchema, type WatchlistBatchResult, type WatchlistRow } from "../schemas/watchlist";
import { themeMemberSchema } from "../schemas/discover";
import { STALE } from "./staleTimes";
import { invalidateWatchlistLifecycleTruth } from "../queryInvalidationPolicies";

/** GET /watchlist(自选/候选池;K-1:data 仍为 list,stage/source 作 filter)。 */
export function useWatchlist(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["watchlist", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/watchlist", params, { signal }).then((d) => unwrapList(d, watchlistRowSchema)),
    staleTime: STALE.analysis,
  });
}

/* ── FE-4 三页接入:stage 数据源(唯一源=GET /watchlist,无 per-stock 端点;K-2 只读)。 ── */

/**
 * ts_code → stage 映射(纯函数,可测):stage 缺省(旧行)归 CANDIDATE(B-1 回填口径,与候选池一致);
 * 同 code 多行取首行(服务端 user+code 偏唯一,防御重复)。不在 watchlist 的标的不入 Map——未进生命周期,不渲徽标(诚实)。
 */
export function stageByCode(rows: WatchlistRow[]): Map<string, string> {
  const map = new Map<string, string>();
  for (const r of rows) {
    if (!r.ts_code || map.has(r.ts_code)) continue;
    map.set(r.ts_code, r.stage ?? "CANDIDATE");
  }
  return map;
}

/** 三页共用 stage 查询(复用 useWatchlist 同 queryKey 缓存,零新增请求/轮询)。 */
export function useStageByCode(): Map<string, string> {
  const q = useWatchlist();
  return useMemo(() => stageByCode(q.data ?? []), [q.data]);
}

/* ── FE-2:候选池行编辑(K-1 `PATCH /watchlist/{id}`——前端仅允许归档与改 note;stage 流转服务端专有·K-2)。 ── */

/** PATCH body 组装(纯函数,可测):仅带有值字段;stage 仅允许 ARCHIVED(K-1 契约,其余流转服务端驱动)。 */
export function buildWatchlistPatch(patch: { archive?: boolean; note?: string | null }): { stage?: "ARCHIVED"; note?: string } {
  return {
    ...(patch.archive ? { stage: "ARCHIVED" as const } : {}),
    ...(patch.note != null ? { note: patch.note.trim() } : {}),
  };
}

/** PATCH /watchlist/{id}(归档/改 note;成功 invalidate → 候选池区块 + FE-3 VERIFY 组同步刷新)。 */
export function useUpdateWatchlistEntry() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (vars: { id: string | number; archive?: boolean; note?: string | null }) =>
      api.patch<unknown>(`/watchlist/${vars.id}`, buildWatchlistPatch(vars)),
    onSuccess: (_d, vars) => {
      void invalidateWatchlistLifecycleTruth(qc);
      toast.success(vars.archive ? "已归档(可再入池)" : "备注已更新");
    },
    onError: () => toast.error("更新失败"),
  });
}

/* ── FE-1:入池(K-1 `POST /watchlist/batch`)。 ── */

/** 入池来源(K-1 D-1 扩枚举;source_ref_id 携引用:SCREENER=查询快照 / EVENT=event_id / THEME=theme_id)。 */
export type PoolSource = "SCREENER" | "EVENT" | "THEME" | "MANUAL" | "TARGETED";

export interface PoolCandidate {
  ts_code?: string | null;
  stock_name?: string | null;
}

/**
 * 入池 payload 组装(纯函数,可测):过滤空 ts_code、按 ts_code 去重(保首个);
 * source_ref_id/note 仅在有值时带(可选字段,契约向后兼容)。
 */
export function buildBatchItems(
  candidates: PoolCandidate[],
  source: PoolSource,
  sourceRefId?: string | number | null,
  note?: string | null,
): { items: Array<{ ts_code: string; source: PoolSource; source_ref_id?: string; note?: string }> } {
  const seen = new Set<string>();
  const items: Array<{ ts_code: string; source: PoolSource; source_ref_id?: string; note?: string }> = [];
  for (const c of candidates) {
    const code = (c.ts_code ?? "").trim();
    if (!code || seen.has(code)) continue;
    seen.add(code);
    items.push({
      ts_code: code,
      source,
      ...(sourceRefId != null && String(sourceRefId).trim() !== "" ? { source_ref_id: String(sourceRefId) } : {}),
      ...(note != null && note.trim() !== "" ? { note: note.trim() } : {}),
    });
  }
  return { items };
}

/** 批量结果 → 轻提示文案(纯函数,可测):skipped 原因聚合;全 skip 不算失败(幂等语义诚实提示)。 */
export function batchResultMessage(r: WatchlistBatchResult): string {
  const parts: string[] = [];
  if (r.created > 0) parts.push(`已入池 ${r.created} 只`);
  if (r.skipped.length > 0) {
    const reasons = [...new Set(r.skipped.map((s) => s.reason).filter(Boolean))];
    parts.push(`跳过 ${r.skipped.length} 只${reasons.length > 0 ? `(${reasons.join(" / ")})` : ""}`);
  }
  return parts.length > 0 ? parts.join(" · ") : "无可入池标的";
}

/** POST /watchlist/batch(三入口共用;成功后刷新候选池计数 + 轻提示 created/skipped 聚合)。 */
export function useAddWatchlistBatch() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ReturnType<typeof buildBatchItems>) =>
      api.post<unknown>("/watchlist/batch", body).then((d) => parseStrict(watchlistBatchResultSchema, d)),
    onSuccess: (r) => {
      void invalidateWatchlistLifecycleTruth(qc);
      toast.success(batchResultMessage(r));
    },
    onError: () => toast.error("入池失败"),
  });
}

/**
 * 主题全部成分入池(FE-1 最简形态·第五章:现 UI 无成分列表,整题一键入池):
 * GET /themes/{id}/members → buildBatchItems(source=THEME, ref=theme_id) → POST /watchlist/batch。
 */
export function useAddThemeMembersToPool() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ themeId }: { themeId: string | number }) => {
      const members = await api.get<unknown>(`/themes/${themeId}/members`).then((d) => unwrapList(d, themeMemberSchema));
      const body = buildBatchItems(members, "THEME", themeId);
      if (body.items.length === 0) return null;
      return api.post<unknown>("/watchlist/batch", body).then((d) => parseStrict(watchlistBatchResultSchema, d));
    },
    onSuccess: (r) => {
      if (r == null) {
        toast.info("该主题暂无成分");
        return;
      }
      void invalidateWatchlistLifecycleTruth(qc);
      toast.success(batchResultMessage(r));
    },
    onError: () => toast.error("成分入池失败"),
  });
}
