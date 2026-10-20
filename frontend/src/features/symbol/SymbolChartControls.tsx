import { cn } from "@/lib/cn";
import { DAILY_RANGES } from "./symbolChartModel";

export type SymbolChartMode = "intraday" | "daily";

export function SymbolChartControls({
  mode,
  rangeN,
  showMa,
  onModeChange,
  onRangeChange,
  onToggleMa,
}: {
  mode: SymbolChartMode;
  rangeN: number;
  showMa: boolean;
  onModeChange: (mode: SymbolChartMode) => void;
  onRangeChange: (range: number) => void;
  onToggleMa: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-sp-2">
      <div className="flex items-center gap-sp-1">
        {(["intraday", "daily"] as SymbolChartMode[]).map((item) => (
          <button
            key={item}
            type="button"
            onClick={() => onModeChange(item)}
            className={cn(
              "rounded-btn px-sp-3 py-sp-1 text-xs transition-colors",
              mode === item ? "bg-sunken font-medium text-primary" : "text-secondary hover:bg-sunken",
            )}
          >
            {item === "intraday" ? "分时" : "日 K"}
          </button>
        ))}
      </div>
      {mode === "daily" ? (
        <div className="flex flex-wrap items-center gap-sp-1">
          {DAILY_RANGES.map((range) => (
            <button
              key={range.label}
              type="button"
              onClick={() => onRangeChange(range.n)}
              className={cn(
                "rounded-btn px-sp-2 py-sp-1 text-[11px] transition-colors",
                rangeN === range.n ? "bg-sunken font-medium text-primary" : "text-secondary hover:bg-sunken",
              )}
            >
              {range.label}
            </button>
          ))}
          <button
            type="button"
            onClick={onToggleMa}
            aria-pressed={showMa}
            className={cn(
              "ml-sp-1 rounded-btn px-sp-2 py-sp-1 text-[11px] transition-colors",
              showMa ? "bg-sunken font-medium text-info" : "text-secondary hover:bg-sunken",
            )}
          >
            MA20
          </button>
        </div>
      ) : null}
    </div>
  );
}
