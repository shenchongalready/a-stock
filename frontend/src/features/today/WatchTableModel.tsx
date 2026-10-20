import type { RealtimeQuote } from "@/api/quote-center";
import type { WatchlistRow } from "@/api/schemas/watchlist";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Sparkline } from "@/components/data/Sparkline";
import { Num, priceTone } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";

function signalTone(direction?: string | null): "bull" | "bear" | "neutral" {
  if (!direction) return "neutral";
  if (/多|涨|正|买|强|up|positive|bull/i.test(direction)) return "bull";
  if (/空|跌|负|卖|弱|down|negative|bear/i.test(direction)) return "bear";
  return "neutral";
}

interface WatchColumnData {
  quotes: Record<string, RealtimeQuote | undefined>;
  sparks: Record<string, number[]>;
  signals: Record<string, { direction?: string | null; type?: string | null }>;
}

const nameColumn: Column<WatchlistRow> = {
  key: "name",
  header: "名称 / 代码",
  width: "minmax(0,1.4fr)",
  render: (row) => (
    <div className="min-w-0">
      <div className="truncate text-[13px] font-medium text-primary">
        {row.stock_name ?? row.ts_code}
      </div>
      <Num value={row.ts_code} kind="code" className="text-[10px] text-meta" />
    </div>
  ),
};

function quoteColumns(
  quotes: WatchColumnData["quotes"],
): Column<WatchlistRow>[] {
  return [
    {
      key: "price",
      header: "现价",
      width: "0.9fr",
      align: "right",
      render: (row) => (
        <Num
          value={quotes[row.ts_code]?.price ?? null}
          kind="price"
          tone={priceTone(quotes[row.ts_code]?.pct_chg)}
        />
      ),
    },
    {
      key: "pct",
      header: "涨跌幅",
      width: "0.9fr",
      align: "right",
      render: (row) => (
        <Num
          value={quotes[row.ts_code]?.pct_chg ?? null}
          kind="pct"
          pctMode="percent"
          tone="auto"
        />
      ),
    },
  ];
}

function sparkColumn(sparks: WatchColumnData["sparks"]): Column<WatchlistRow> {
  return {
    key: "spark",
    header: "近24日",
    width: "0.9fr",
    align: "right",
    render: (row) => (
      <div className="flex justify-end">
        {sparks[row.ts_code] ? (
          <Sparkline data={sparks[row.ts_code]} />
        ) : (
          <span className="text-[10px] text-meta">—</span>
        )}
      </div>
    ),
  };
}

function activityColumns({
  quotes,
  signals,
}: WatchColumnData): Column<WatchlistRow>[] {
  return [
    {
      key: "amount",
      header: "成交",
      width: "0.9fr",
      align: "right",
      render: (row) => (
        <Num
          value={quotes[row.ts_code]?.amount ?? null}
          kind="large"
          className="text-secondary"
        />
      ),
    },
    {
      key: "turnover",
      header: "换手",
      width: "0.8fr",
      align: "right",
      render: (row) => (
        <Num
          value={quotes[row.ts_code]?.turnover ?? null}
          kind="pct"
          pctMode="percent"
          className="text-secondary"
        />
      ),
    },
    {
      key: "signal",
      header: "信号",
      width: "0.9fr",
      align: "right",
      render: (row) => {
        const signal = signals[row.ts_code];
        return signal?.type ? (
          <Badge tone={signalTone(signal.direction)}>{signal.type}</Badge>
        ) : (
          <span className="text-[10px] text-meta">—</span>
        );
      },
    },
  ];
}

export function buildWatchColumns(
  data: WatchColumnData,
): Column<WatchlistRow>[] {
  return [
    nameColumn,
    ...quoteColumns(data.quotes),
    sparkColumn(data.sparks),
    ...activityColumns(data),
  ];
}

export function WatchRows({
  columns,
  rows,
  onRowClick,
}: {
  columns: Column<WatchlistRow>[];
  rows: WatchlistRow[];
  onRowClick: (row: WatchlistRow) => void;
}) {
  return (
    <DataTable
      columns={columns}
      rows={rows}
      rowKey={(row) => row.ts_code}
      onRowClick={onRowClick}
      maxHeight={420}
    />
  );
}
