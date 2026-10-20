import type { QueryClient } from "@tanstack/react-query";

export function invalidateDecisionPlanTruth(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: ["trade-plans"] });
  void queryClient.invalidateQueries({ queryKey: ["decision-journal"] });
}

export function invalidateWatchlistLifecycleTruth(queryClient: QueryClient): Promise<void> {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: ["watchlist"] }),
    queryClient.invalidateQueries({ queryKey: ["action-queue"] }),
  ]).then(() => undefined);
}

export function invalidateThemeMemberTruth(
  queryClient: QueryClient,
  themeId: string | number | undefined,
): void {
  void queryClient.invalidateQueries({ queryKey: ["themes", themeId, "members"] });
  void queryClient.invalidateQueries({ queryKey: ["themes"] });
}
