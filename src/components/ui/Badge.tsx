import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

export type BadgeTone = "neutral" | "bull" | "bear" | "info" | "brand" | "live" | "warn";

const TONE: Record<BadgeTone, string> = {
  neutral: "bg-sunken text-secondary",
  bull: "bg-error-surface text-bull-text",
  bear: "text-bear-text",
  info: "text-info",
  brand: "text-brand",
  live: "text-live",
  // 状态语义(§2.3 估值色红线):警示/偏贵走琥珀,不占涨跌色系。
  warn: "bg-warn-surface text-warn",
};

/** 小徽标/标签(chip)。涨跌走语义 token。 */
export function Badge({ children, tone = "neutral", className }: { children: ReactNode; tone?: BadgeTone; className?: string }) {
  return (
    <span className={cn("inline-flex items-center gap-sp-1 rounded-chip px-sp-2 py-sp-1 text-xs font-medium", TONE[tone], className)}>
      {children}
    </span>
  );
}

/** 状态点。 */
export function Dot({ tone = "neutral", pulse = false, className }: { tone?: BadgeTone; pulse?: boolean; className?: string }) {
  const color =
    tone === "bull" ? "bg-bull" : tone === "bear" ? "bg-bear" : tone === "live" ? "bg-live" : tone === "brand" ? "bg-brand" : tone === "info" ? "bg-info" : "bg-meta";
  return <span className={cn("inline-block h-2 w-2 rounded-full", color, pulse && "animate-pulse", className)} aria-hidden />;
}
