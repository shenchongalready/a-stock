import { useCallback, useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient, type MutateOptions } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, ApiError, unwrapList } from "../client";
import { parseOr, parseStrict } from "../schemas/common";
import {
  screenerResponseSchema,
  themeSchema,
  ordinaryThemeSchema,
  autoThemeCandidatePageSchema,
  themeMemberSchema,
  themeCreateSchema,
  themeUpdateSchema,
  themeMemberCreateSchema,
  watchlistGroupSchema,
  watchlistGroupCreateSchema,
  watchlistGroupUpdateSchema,
  type ThemeCreateInput,
  type ThemeUpdateInput,
  type ThemeMemberCreateInput,
  type WatchlistGroup,
  type WatchlistGroupCreateInput,
  type WatchlistGroupUpdateInput,
} from "../schemas/discover";
import { STALE } from "./staleTimes";
import { useSingleFlight } from "@/lib/useSingleFlight";
import { invalidateThemeMemberTruth } from "../queryInvalidationPolicies";
import { isAbortError } from "@/lib/publicError";

const SCREENER_FALLBACK = { conditions: [], items: [], columns: [] };

/** GET /iwencai/query?q=&perpage=&page=(FE-HANDOFF-032:**GET 非 POST**;按钮触发,401→status:FAIL 五态降级)。 */
export function useScreenerQuery() {
  const controllerRef = useRef<AbortController | null>(null);
  useEffect(() => () => controllerRef.current?.abort(), []);
  return useMutation({
    mutationFn: async (query: string) => {
      controllerRef.current?.abort();
      const controller = new AbortController();
      controllerRef.current = controller;
      try {
        return await api
          .get<unknown>("/iwencai/query", { q: query, perpage: 20, page: 1 }, { signal: controller.signal })
          .then((d) => parseOr(screenerResponseSchema, d, SCREENER_FALLBACK));
      } finally {
        if (controllerRef.current === controller) controllerRef.current = null;
      }
    },
    onError: (error) => {
      if (!isAbortError(error)) toast.error("选股解析失败");
    },
  });
}

/** GET /themes(主题赛道)。 */
export function useThemes(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["themes", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/themes", params, { signal }).then((d) => unwrapList(d, ordinaryThemeSchema)),
    staleTime: STALE.analysis,
  });
}

export const AUTO_THEME_CANDIDATES_KEY = [
  "admin-themes",
  "auto-candidates",
] as const;
export const AUTO_THEME_CANDIDATE_LIMIT = 50;

export function autoThemeCandidatesQueryKey(offset: number) {
  return [...AUTO_THEME_CANDIDATES_KEY, "ACTIVE", AUTO_THEME_CANDIDATE_LIMIT, offset] as const;
}

export function useAutoThemeCandidates(enabled: boolean, offset: number) {
  return useQuery({
    queryKey: autoThemeCandidatesQueryKey(offset),
    enabled,
    queryFn: ({ signal }) => api.get<unknown>(
      "/admin/themes/auto-candidates",
      { status: "ACTIVE", limit: AUTO_THEME_CANDIDATE_LIMIT, offset },
      { signal },
    ).then((data) => parseStrict(autoThemeCandidatePageSchema, data)),
    staleTime: STALE.analysis,
  });
}

export function useCreateTheme() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: ThemeCreateInput) => api.post<unknown>("/themes", themeCreateSchema.parse(input)).then((data) => parseStrict(themeSchema, data)),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["themes"] }); toast.success("主题已创建"); },
    onError: () => toast.error("创建主题失败"),
  });
}

export function useUpdateTheme() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: string | number; patch: ThemeUpdateInput }) => api.patch<unknown>(`/themes/${id}`, themeUpdateSchema.parse(patch)).then((data) => parseStrict(themeSchema, data)),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["themes"] }); toast.success("主题已更新"); },
    onError: () => toast.error("更新主题失败"),
  });
}

export function useDeleteTheme() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string | number) => api.del<unknown>(`/themes/${id}`).then((data) => parseStrict(themeSchema, data)),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["themes"] }); toast.success("主题已删除"); },
    onError: () => toast.error("删除主题失败"),
  });
}

export type AutoThemeCandidateIntent = "adopt" | "reject";
export type AutoThemeCandidateAction = {
  id: string | number;
  intent: AutoThemeCandidateIntent;
};

/** 同一候选的 adopt/reject 共享同步 Promise 锁；不同候选可独立结算。 */
export function useAutoThemeCandidateAction() {
  const qc = useQueryClient();
  const { run: runSingleFlight } = useSingleFlight();
  const [pendingIds, setPendingIds] = useState<ReadonlySet<string>>(new Set());
  const mutation = useMutation({
    mutationFn: ({ id, intent }: AutoThemeCandidateAction) =>
      api.post<unknown>(`/admin/themes/${id}/${intent}`, {}).then((data) =>
        parseStrict(themeSchema, data)),
    onSuccess: (_theme, action) => {
      void qc.invalidateQueries({ queryKey: AUTO_THEME_CANDIDATES_KEY });
      if (action.intent === "adopt") {
        void qc.invalidateQueries({ queryKey: ["themes"] });
        toast.success("候选主题已收养");
      } else toast.success("候选主题已拒绝");
    },
    onError: (error, action) => {
      if (error instanceof ApiError && (error.status === 400 || error.status === 404)) {
        void qc.invalidateQueries({ queryKey: AUTO_THEME_CANDIDATES_KEY });
        toast.error("候选状态已变化，已刷新");
      } else toast.error(action.intent === "adopt" ? "收养候选失败，请重试" : "拒绝候选失败，请重试");
    },
  });
  const mutateAsync = useCallback((action: AutoThemeCandidateAction) => {
    const key = String(action.id);
    return runSingleFlight(key, () => {
      setPendingIds((ids) => new Set(ids).add(key));
      const request = mutation.mutateAsync(action);
      void request.finally(() => {
        setPendingIds((ids) => {
          const next = new Set(ids);
          next.delete(key);
          return next;
        });
      }).catch(() => undefined);
      return request;
    });
  }, [mutation, runSingleFlight]);
  const mutate = useCallback((action: AutoThemeCandidateAction) => {
    void mutateAsync(action).catch(() => undefined);
  }, [mutateAsync]);
  return { ...mutation, mutate, mutateAsync, pendingIds };
}

export function useThemeMembers(themeId: string | number | undefined) {
  return useQuery({
    queryKey: ["themes", themeId, "members"],
    enabled: themeId != null,
    queryFn: ({ signal }) => api.get<unknown>(`/themes/${themeId}/members`, undefined, { signal }).then((data) => unwrapList(data, themeMemberSchema)),
    staleTime: STALE.analysis,
  });
}

export function useAddThemeMember(themeId: string | number | undefined) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (input: ThemeMemberCreateInput) => api.post<unknown>(`/themes/${themeId}/members`, themeMemberCreateSchema.parse(input)).then((data) => parseStrict(themeMemberSchema, data)),
    onSuccess: () => { invalidateThemeMemberTruth(qc, themeId); toast.success("主题成员已添加"); },
    onError: () => toast.error("添加主题成员失败"),
  });
}

export function useRemoveThemeMember(themeId: string | number | undefined) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (tsCode: string) => api.del<unknown>(`/themes/${themeId}/members/${encodeURIComponent(tsCode)}`),
    onSuccess: () => { invalidateThemeMemberTruth(qc, themeId); toast.success("主题成员已移除"); },
    onError: () => toast.error("移除主题成员失败"),
  });
}

/** GET /watchlist-groups(自选分组)。 */
export function useWatchlistGroups(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["watchlist-groups", params ?? null],
    queryFn: ({ signal }) => api.get<unknown>("/watchlist-groups", params, { signal }).then((d) => unwrapList(d, watchlistGroupSchema)),
    staleTime: STALE.analysis,
  });
}

export function useCreateWatchlistGroup() {
  const qc = useQueryClient();
  const { run: runSingleFlight } = useSingleFlight();
  const mutation = useMutation({
    mutationFn: (input: WatchlistGroupCreateInput) => api.post<unknown>("/watchlist-groups", watchlistGroupCreateSchema.parse(input)).then((data) => parseStrict(watchlistGroupSchema, data)),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["watchlist-groups"] }); toast.success("自选分组已创建"); },
    onError: () => toast.error("创建自选分组失败"),
  });
  const mutateAsync = useCallback((input: WatchlistGroupCreateInput, options?: MutateOptions<WatchlistGroup, Error, WatchlistGroupCreateInput>) => {
    return runSingleFlight("watchlist-group-create", () => mutation.mutateAsync(input, options));
  }, [mutation, runSingleFlight]);
  const mutate = useCallback((input: WatchlistGroupCreateInput, options?: MutateOptions<WatchlistGroup, Error, WatchlistGroupCreateInput>) => {
    void mutateAsync(input, options).catch(() => undefined);
  }, [mutateAsync]);
  return { ...mutation, mutate, mutateAsync };
}

export function useUpdateWatchlistGroup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, patch }: { id: string | number; patch: WatchlistGroupUpdateInput }) => api.patch<unknown>(`/watchlist-groups/${id}`, watchlistGroupUpdateSchema.parse(patch)).then((data) => parseStrict(watchlistGroupSchema, data)),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["watchlist-groups"] }); toast.success("自选分组已更新"); },
    onError: () => toast.error("更新自选分组失败"),
  });
}

export function useDeleteWatchlistGroup() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string | number) => api.del<unknown>(`/watchlist-groups/${id}`).then((data) => parseStrict(watchlistGroupSchema, data)),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["watchlist-groups"] }); toast.success("自选分组已删除"); },
    onError: () => toast.error("删除自选分组失败"),
  });
}
