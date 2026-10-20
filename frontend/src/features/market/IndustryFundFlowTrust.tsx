import type { BadgeTone } from "@/components/ui/Badge";
import { Badge } from "@/components/ui/Badge";
import { Num } from "@/components/ui/Num";
import type { IndustryFundFlowSource, IndustryFundFlowSourceQuality } from "@/api/schemas/market";
import { formatRelativeTime } from "@/lib/format";

const SOURCE_LABEL: Record<IndustryFundFlowSource, string> = {
  eastmoney_push2: "东方财富",
  ths_hyzjl: "同花顺",
  stockstar_fallback: "证券之星",
  none: "暂无来源",
};

export type IndustryFundFlowTrustMeta = {
  label: string;
  tone: BadgeTone;
  unavailable: boolean;
};

/** FE-HANDOFF-048:来源质量只由后端枚举决定,前端不反推或混淆口径。 */
export function industryFundFlowTrustMeta(
  quality: IndustryFundFlowSourceQuality,
  fetchedAt?: string | null,
): IndustryFundFlowTrustMeta {
  if (quality === "live") return { label: "东财实时", tone: "live", unavailable: false };
  if (quality === "degraded_semantics") {
    return { label: "备用源·口径近似", tone: "warn", unavailable: false };
  }
  if (quality === "stale_cache") {
    const relative = formatRelativeTime(fetchedAt);
    return {
      label: `缓存数据 · ${relative === "—" ? "时间未知" : relative}`,
      tone: "neutral",
      unavailable: false,
    };
  }
  return { label: "行业资金流不可用", tone: "warn", unavailable: true };
}

export function IndustryFundFlowTrustBadge({
  source,
  quality,
  fetchedAt,
}: {
  source?: IndustryFundFlowSource;
  quality?: IndustryFundFlowSourceQuality;
  fetchedAt?: string | null;
}) {
  if (!quality) return null;
  const meta = industryFundFlowTrustMeta(quality, fetchedAt);
  if (meta.unavailable) return null;
  return (
    <span title={`数据源:${source ? SOURCE_LABEL[source] : "未知"}`}>
      <Badge tone={meta.tone}>{meta.label}</Badge>
    </span>
  );
}

/** 备胎径 main_net_pct 恒 null:统一交给 Num 渲「—」,严禁 0 兜底或本地推算。 */
export function IndustryFundFlowPct({ value, className }: { value: number | null | undefined; className?: string }) {
  return <Num value={value ?? null} kind="pct" pctMode="percent" tone="auto" className={className} />;
}
