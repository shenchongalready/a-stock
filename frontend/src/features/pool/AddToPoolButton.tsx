import { Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useAddWatchlistBatch, buildBatchItems, type PoolCandidate, type PoolSource } from "@/api/hooks/watchlist";

/**
 * 「加入候选池」共用动作件(FE-1,三入口同源:选股 SCREENER / 事件 EVENT / 主题 THEME):
 * 单只与批量同一形态——items 集合 + source + 引用 id + 可选 note,POST /watchlist/batch。
 * 轻提示/计数刷新在 useAddWatchlistBatch 内统一;skipped 幂等不报错。
 */
export function AddToPoolButton({
  items,
  source,
  sourceRefId,
  note,
  label = "加入候选池",
  compact = false,
  className,
}: {
  items: PoolCandidate[];
  source: PoolSource;
  sourceRefId?: string | number | null;
  note?: string | null;
  label?: string;
  /** compact:行内小号(事件 target chip 旁等密集处)。 */
  compact?: boolean;
  className?: string;
}) {
  const add = useAddWatchlistBatch();
  const body = buildBatchItems(items, source, sourceRefId, note);
  const disabled = add.isPending || body.items.length === 0;

  if (compact) {
    return (
      <button
        type="button"
        disabled={disabled}
        title={label}
        aria-label={label}
        onClick={(e) => {
          e.stopPropagation();
          add.mutate(body);
        }}
        className={`inline-flex shrink-0 items-center rounded-chip border border-line px-sp-1 py-sp-1 text-meta transition-colors hover:bg-sunken hover:text-brand disabled:cursor-default disabled:opacity-40 ${className ?? ""}`}
      >
        <Plus size={12} aria-hidden />
      </button>
    );
  }

  return (
    <Button
      variant="secondary"
      size="sm"
      disabled={disabled}
      className={className}
      onClick={(e) => {
        e.stopPropagation();
        add.mutate(body);
      }}
    >
      <Plus size={13} aria-hidden /> {add.isPending ? "入池中…" : `${label}${body.items.length > 1 ? `(${body.items.length})` : ""}`}
    </Button>
  );
}
