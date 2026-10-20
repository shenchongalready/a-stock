import { cn } from "@/lib/cn";

/**
 * 生命周期徽标(FE-4 D-8,契约 K-2):标的生命周期 stage 的**唯一**呈现件,一处定义三页复用
 * (个股 SymbolHeader / 组合持仓行 / 研究中心档案视图,接入随 stage 数据落地)。
 * 只读展示态、无数据依赖;颜色走 semantic token(tokens.css badge-lifecycle-*),页面禁自摆 stage 颜色。
 */

export const LIFECYCLE_STAGES = ["CANDIDATE", "VERIFYING", "VERIFIED", "DECIDED", "HOLDING", "ARCHIVED"] as const;
export type LifecycleStage = (typeof LIFECYCLE_STAGES)[number];

const STAGE_META: Record<LifecycleStage, { label: string; dot: string; text: string }> = {
  CANDIDATE: { label: "候选", dot: "bg-lifecycle-candidate", text: "text-lifecycle-candidate" },
  VERIFYING: { label: "验证中", dot: "bg-lifecycle-verifying", text: "text-lifecycle-verifying" },
  VERIFIED: { label: "已验证", dot: "bg-lifecycle-verified", text: "text-lifecycle-verified" },
  DECIDED: { label: "已决策", dot: "bg-lifecycle-decided", text: "text-lifecycle-decided" },
  HOLDING: { label: "持仓", dot: "bg-lifecycle-holding", text: "text-lifecycle-holding" },
  ARCHIVED: { label: "已归档", dot: "bg-lifecycle-archived", text: "text-lifecycle-archived" },
};

/**
 * stage → 徽标呈现(纯映射,可测):大小写/首尾空白容错;未知或空 stage 返 null——
 * 调用方不渲(诚实:不给未知状态编颜色/编文案)。
 */
export function stageBadgeProps(stage: string | null | undefined): { label: string; dot: string; text: string } | null {
  const key = (stage ?? "").trim().toUpperCase();
  return (STAGE_META as Record<string, { label: string; dot: string; text: string }>)[key] ?? null;
}

/** 生命周期徽标:弱中性底 + 彩点 + 彩字;stage 未知/缺失渲 null。 */
export function LifecycleBadge({ stage, className }: { stage?: string | null; className?: string }) {
  const p = stageBadgeProps(stage);
  if (!p) return null;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-sp-1 rounded-chip bg-sunken px-sp-2 py-sp-1 text-xs font-medium",
        className,
      )}
    >
      <span className={cn("h-1.5 w-1.5 rounded-full", p.dot)} aria-hidden />
      <span className={p.text}>{p.label}</span>
    </span>
  );
}
