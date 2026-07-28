import { useCallback, useMemo } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "../client";
import { useWatchlist } from "./watchlist";
import { useSingleFlight } from "@/lib/useSingleFlight";
import { invalidateWatchlistLifecycleTruth } from "../queryInvalidationPolicies";

type FollowAction = "follow" | "unfollow";

/** 复用 GET /watchlist 的 active 列表；不新增 per-symbol 查询。 */
export function useSymbolFollow(tsCode: string, stockName?: string | null) {
  const qc = useQueryClient();
  const { run: runSingleFlight } = useSingleFlight();
  const watchlist = useWatchlist();
  const normalizedCode = tsCode.trim().toUpperCase();
  const isFollowed = useMemo(
    () => (watchlist.data ?? []).some((row) => row.ts_code.trim().toUpperCase() === normalizedCode),
    [normalizedCode, watchlist.data],
  );

  const mutation = useMutation({
    mutationFn: (action: FollowAction) => {
      if (action === "unfollow") return api.del<unknown>(`/watchlist/${encodeURIComponent(normalizedCode)}`);
      const cleanName = stockName?.trim();
      return api.post<unknown>("/watchlist", {
        ts_code: normalizedCode,
        ...(cleanName ? { stock_name: cleanName } : {}),
        source: "MANUAL",
      });
    },
    onSuccess: async (_data, action) => {
      await invalidateWatchlistLifecycleTruth(qc);
      toast.success(action === "follow" ? "已加入关注" : "已取消关注");
    },
    onError: (_error, action) => {
      toast.error(action === "follow" ? "关注失败,原状态已保留" : "取消关注失败,原状态已保留");
    },
  });

  // mutation.isPending 需等 React 渲染；同步 ref 在同 tick 首次调用即占位，堵住双击双写。
  const commit = useCallback(
    (action: FollowAction): Promise<void> => {
      return runSingleFlight("symbol-follow", () => mutation.mutateAsync(action).then(() => undefined));
    },
    [mutation, runSingleFlight],
  );

  return {
    isFollowed,
    isLoading: watchlist.isPending,
    isUnavailable: watchlist.isError && watchlist.data == null,
    isPending: mutation.isPending,
    follow: () => commit("follow"),
    unfollow: () => commit("unfollow"),
  };
}
