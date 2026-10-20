import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/**
 * 页面/区块占位空态(共享 atom)。P0 八页占位统一用它,杜绝每页复制空态结构。
 * 非伪造数据:只表达"此处待实现/暂无内容",不渲染任何假读数。
 */
export function Placeholder({
  title,
  description,
  icon,
  badge = "占位 · 待实现",
  className,
}: {
  title: string;
  description?: ReactNode;
  icon?: ReactNode;
  badge?: string | null;
  className?: string;
}) {
  return (
    <div
      className={cn(
        "flex min-h-[60vh] flex-col items-center justify-center gap-sp-3 px-sp-4 py-sp-8 text-center",
        className,
      )}
    >
      {icon ? <div className="text-meta">{icon}</div> : null}
      <h2 className="text-lg font-semibold text-primary">{title}</h2>
      {description ? <p className="max-w-md text-sm text-secondary">{description}</p> : null}
      {badge ? (
        <span className="rounded-chip bg-sunken px-sp-2 py-sp-1 text-xs text-meta">{badge}</span>
      ) : null}
    </div>
  );
}
