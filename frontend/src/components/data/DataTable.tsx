import { useRef, type ReactNode } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { cn } from "@/lib/cn";
import { EmptyState } from "@/components/ui/DataBlock";

export interface Column<T> {
  key: string;
  header: ReactNode;
  /** 数字列右对齐;默认左对齐。 */
  align?: "left" | "right";
  /** CSS grid 轨道宽(如 "1fr" / "120px" / "minmax(0,1.5fr)")。 */
  width?: string;
  render: (row: T) => ReactNode;
}

interface DataTableProps<T> {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string;
  onRowClick?: (row: T) => void;
  rowHeight?: number;
  maxHeight?: number;
  emptyText?: string;
  className?: string;
}

/**
 * 虚拟化长表(SPECS ⑨ 60fps):表头下沉、数字右对齐、行级可点、五态一致(空态用 EmptyState)。
 * 列宽由 columns.width 驱动 gridTemplateColumns(数据驱动布局,非静态样式)。
 */
export function DataTable<T>({
  columns,
  rows,
  rowKey,
  onRowClick,
  rowHeight = 40,
  maxHeight = 480,
  emptyText,
  className,
}: DataTableProps<T>) {
  const parentRef = useRef<HTMLDivElement>(null);
  const virtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => rowHeight,
    overscan: 8,
  });
  const gridTemplateColumns = columns.map((c) => c.width ?? "1fr").join(" ");

  if (rows.length === 0) return <EmptyState title={emptyText} />;

  return (
    <div className={cn("overflow-hidden rounded-card border border-line bg-card", className)}>
      {/* 表头 */}
      <div
        className="grid items-center gap-sp-3 border-b border-hairline bg-sunken px-sp-4 py-sp-2 text-xs text-meta"
        style={{ gridTemplateColumns }}
      >
        {columns.map((c) => (
          <span key={c.key} className={cn("truncate", c.align === "right" && "text-right")}>
            {c.header}
          </span>
        ))}
      </div>
      {/* 虚拟化行区 */}
      <div ref={parentRef} className="overflow-y-auto" style={{ maxHeight }}>
        <div className="relative w-full" style={{ height: virtualizer.getTotalSize() }}>
          {virtualizer.getVirtualItems().map((vi) => {
            const row = rows[vi.index];
            return (
              <div
                key={rowKey(row, vi.index)}
                className={cn(
                  "absolute left-0 top-0 grid w-full items-center gap-sp-3 border-b border-hairline px-sp-4 text-sm",
                  onRowClick && "cursor-pointer hover:bg-sunken",
                )}
                style={{ height: vi.size, transform: `translateY(${vi.start}px)`, gridTemplateColumns }}
                role={onRowClick ? "button" : undefined}
                tabIndex={onRowClick ? 0 : undefined}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                onKeyDown={
                  onRowClick
                    ? (e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          onRowClick(row);
                        }
                      }
                    : undefined
                }
              >
                {columns.map((c) => (
                  <div
                    key={c.key}
                    className={cn(
                      "min-w-0",
                      c.align === "right" ? "whitespace-nowrap text-right" : "truncate",
                    )}
                  >
                    {c.render(row)}
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
