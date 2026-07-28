import { useQuery } from "@tanstack/react-query";
import { api } from "../client";
import { parseOr } from "../schemas/common";
import { accountOverviewSchema, type AccountOverview } from "../schemas/accounts";
import { STALE } from "./staleTimes";

const OVERVIEW_FALLBACK: AccountOverview = {};

/** GET /investment-accounts/overview(容错,非 Part B)。 */
export function useAccountOverview(params?: Record<string, unknown>) {
  return useQuery({
    queryKey: ["account", "overview", params ?? null],
    queryFn: ({ signal }) =>
      api.get<unknown>("/investment-accounts/overview", params, { signal }).then((d) => parseOr(accountOverviewSchema, d, OVERVIEW_FALLBACK)),
    staleTime: STALE.intraday,
  });
}
