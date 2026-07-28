import type { ReactNode } from "react";
import { EmptyState } from "@/components/ui/DataBlock";

/** unknown record 取某字段 → number|null。 */
export function pickNum(rec: Record<string, unknown> | null | undefined, key: string): number | null {
  const v = rec?.[key];
  return typeof v === "number" ? v : v == null ? null : Number(v) || null;
}

/** 双栏子面板(标题 + 可选 note + 内容)。证据区双栏复栏统一用,禁复制。 */
export function Pane({ title, note, children }: { title: ReactNode; note?: ReactNode; children: ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-sp-2">
      <div className="flex items-center justify-between gap-sp-2">
        <span className="text-xs font-medium text-secondary">{title}</span>
        {note ? <span className="text-[11px] text-meta">{note}</span> : null}
      </div>
      {children}
    </div>
  );
}

/** 无源诚实占位(右栏数据源待后端,绝不伪造)。 */
export function SourcePending({ title, detail }: { title: string; detail: string }) {
  return <EmptyState title={title} description={detail} />;
}
