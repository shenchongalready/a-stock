import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

export type CardTone = "default" | "dark" | "sunken";
export type CardElevation = 0 | 1 | 2;
const ELEVATION_CLASS: Record<CardElevation, string> = {
  0: "shadow-elev-0",
  1: "shadow-elev-1",
  2: "shadow-elev-2",
};

/** 卡壳(109 处共用):标准白卡 / 深色焦点卡(指数条·市场带·CTA)/ 下沉卡。 */
export function Card({
  children,
  tone = "default",
  elev = 1,
  className,
}: {
  children: ReactNode;
  tone?: CardTone;
  elev?: CardElevation;
  className?: string;
}) {
  const toneClass =
    tone === "dark"
      ? "bg-dark text-on-dark"
      : tone === "sunken"
        ? "bg-sunken border border-line"
        : "bg-card border border-line";
  const elevationClass = tone === "sunken" ? "shadow-elev-0" : ELEVATION_CLASS[elev];
  return <section className={cn("overflow-hidden rounded-card", toneClass, elevationClass, className)}>{children}</section>;
}

/** 区块头(37 处共用):标题 + 可选 meta(来源/新鲜度)+ 可选右侧动作。 */
export function SectionHeader({
  title,
  meta,
  action,
  className,
}: {
  title: ReactNode;
  meta?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex items-center justify-between gap-sp-3 border-b border-hairline px-sp-4 py-sp-3", className)}>
      <div className="flex min-w-0 items-center gap-sp-3">
        <h3 className="truncate text-[15px] font-semibold tracking-tight">{title}</h3>
        {meta ? <div className="flex shrink-0 items-center gap-sp-2">{meta}</div> : null}
      </div>
      {action ? <div className="flex shrink-0 items-center gap-sp-2">{action}</div> : null}
    </div>
  );
}

export function CardBody({ children, className }: { children: ReactNode; className?: string }) {
  return <div className={cn("p-sp-4", className)}>{children}</div>;
}
