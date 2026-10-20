import type { WatchlistRow } from "@/api/schemas/watchlist";
import type { BadgeTone } from "@/components/ui/Badge";

/**
 * FE-2 候选池区块(发现页通栏密表)domain 纯函数:验证前生命周期三组呈现。
 * stage 只读(服务端事件驱动·K-2);DECIDED/HOLDING/ARCHIVED 不属此区(已入决策/持仓/归档)。
 */

export const POOL_STAGES = ["CANDIDATE", "VERIFYING", "VERIFIED"] as const;
export type PoolStage = (typeof POOL_STAGES)[number];

/** 入池时间口径:stage_changed_at 优先、退 created_at(K-1)。 */
export function poolRowTime(row: Pick<WatchlistRow, "stage_changed_at" | "created_at">): string | null {
  return row.stage_changed_at ?? row.created_at ?? null;
}

/**
 * 候选池三组分组(纯函数,可测):CANDIDATE/VERIFYING/VERIFIED;**stage 缺省(旧行)归 CANDIDATE**
 * (B-1 存量回填口径);其余 stage(DECIDED/HOLDING/ARCHIVED)过滤不显;组内按入池时间 desc(新在前)。
 */
export function groupPoolRows(rows: WatchlistRow[]): Record<PoolStage, WatchlistRow[]> {
  const groups: Record<PoolStage, WatchlistRow[]> = { CANDIDATE: [], VERIFYING: [], VERIFIED: [] };
  for (const r of rows) {
    const stage = r.stage ?? "CANDIDATE";
    if (stage === "CANDIDATE" || stage === "VERIFYING" || stage === "VERIFIED") groups[stage].push(r);
  }
  for (const key of POOL_STAGES) {
    groups[key].sort((a, b) => (poolRowTime(b) ?? "").localeCompare(poolRowTime(a) ?? ""));
  }
  return groups;
}

/** 来源徽标(SCREENER/EVENT/THEME/MANUAL/TARGETED;未知显原文 neutral,不造语义)。 */
export const POOL_SOURCE_META: Record<string, { label: string; tone: BadgeTone }> = {
  SCREENER: { label: "选股", tone: "brand" },
  EVENT: { label: "事件", tone: "info" },
  THEME: { label: "主题", tone: "live" },
  MANUAL: { label: "手动", tone: "neutral" },
  TARGETED: { label: "定向", tone: "neutral" },
};

export function poolSourceMeta(source: string | null | undefined): { label: string; tone: BadgeTone } {
  if (!source) return { label: "—", tone: "neutral" };
  return POOL_SOURCE_META[source.toUpperCase()] ?? { label: source, tone: "neutral" };
}
