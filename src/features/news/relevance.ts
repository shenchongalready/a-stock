import type { MatchedStock } from "@/api/schemas/news";
import type { BadgeTone } from "@/components/ui/Badge";

/**
 * FE-7 行级关联强度档(FE-HANDOFF-037 · CONTRACT-FINAL K-5):
 * 档位 `confidence ≥0.9` 确定关联 / `≥0.85` 提及关联 / <0.85 **无档**(诚实不显,不伪造)。
 * 同一 (news, ts_code) 可有多 relation_type 链 → 取该 ts_code 下 **max confidence**。
 */

export interface RelevanceTier {
  tier: "确定关联" | "提及关联";
  tone: BadgeTone;
  confidence: number;
  ts_code: string;
  name: string | null;
}

/**
 * 行级档派生(纯函数,可测)。`scope` 定取值域:
 * - string(个股上下文)→ **只看该 ts_code 的条目**(缺口路径 show-all,别取别家链);
 * - Set(今日持仓块·复审口径更正)→ **持仓 ∩ matched_stocks 交集**取 max——全量 max 会被未持有
 *   标的的强链误导(DE-FAB 禁);徽标必带锚标的(name/ts_code),多标的块里「确定关联」必须有指代;
 * - 无 ≥0.85 条目 → null(无档不显)。
 */
export function stockRelevanceTier(matched: MatchedStock[], scope?: string | ReadonlySet<string> | null): RelevanceTier | null {
  const pool =
    typeof scope === "string" ? matched.filter((m) => m.ts_code === scope) : scope != null ? matched.filter((m) => scope.has(m.ts_code)) : matched;
  let best: MatchedStock | null = null;
  for (const m of pool) {
    if (m.confidence == null) continue;
    if (best == null || m.confidence > (best.confidence ?? -Infinity)) best = m;
  }
  const conf = best?.confidence;
  if (best == null || conf == null || conf < 0.85) return null;
  return {
    tier: conf >= 0.9 ? "确定关联" : "提及关联",
    tone: conf >= 0.9 ? "brand" : "info",
    confidence: conf,
    ts_code: best.ts_code,
    name: best.name ?? null,
  };
}
