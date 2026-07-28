import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { cn } from "@/lib/cn";
import { useWatchlist } from "@/api/hooks/watchlist";
import { usePositions } from "@/api/hooks/portfolio";
import { useWatchlistSparks, useWatchlistSignals } from "@/api/hooks/watchExtras";
import { useQuotes } from "@/api/quote-center";
import { buildWatchColumns, WatchRows } from "./WatchTableModel";

type Tab = "all" | "holdings" | "movers";
const TABS: { key: Tab; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "holdings", label: "持仓" },
  { key: "movers", label: "异动" },
];
const SPARK_LIMIT = 12; // 性能:spark/信号只取可见前 12 行 + 缓存,禁全量 N+1。

/** 自选盯盘密表(PAGESPEC §1 `.dc 196`,批3 A):7 列(名称代码/现价/涨跌幅/近24日 spark/成交/换手/信号)+ 全部·持仓·异动 tab。 */
export function WatchTable() {
  const navigate = useNavigate();
  const [tab, setTab] = useState<Tab>("all");
  const q = useWatchlist();
  const positions = usePositions();
  const allRows = q.data ?? [];
  const allCodes = allRows.map((w) => w.ts_code);
  const quotes = useQuotes(allCodes);

  const posCodes = useMemo(() => new Set((positions.data ?? []).map((p) => p.ts_code).filter(Boolean)), [positions.data]);
  const rows = useMemo(() => {
    if (tab === "holdings") return allRows.filter((w) => posCodes.has(w.ts_code));
    if (tab === "movers") return [...allRows].sort((a, b) => Math.abs(quotes[b.ts_code]?.pct_chg ?? 0) - Math.abs(quotes[a.ts_code]?.pct_chg ?? 0));
    return allRows;
  }, [tab, allRows, posCodes, quotes]);

  const first12 = rows.slice(0, SPARK_LIMIT).map((w) => w.ts_code);
  const sparks = useWatchlistSparks(first12);
  const signals = useWatchlistSignals(first12);

  const columns = buildWatchColumns({ quotes, sparks, signals });

  return (
    <Card>
      <SectionHeader
        title={
          <span className="flex items-center gap-sp-2">
            自选盯盘 <span className="text-xs text-meta">{allCodes.length} 只</span>
          </span>
        }
        meta={<SourceBadge label="自选 + 实时行情" endpoint="/watchlist · /quote/realtime" />}
        action={
          <div className="flex items-center gap-sp-1">
            {TABS.map((t) => (
              <button
                key={t.key}
                type="button"
                onClick={() => setTab(t.key)}
                className={cn(
                  "rounded-btn px-sp-2 py-sp-1 text-xs transition-colors",
                  tab === t.key ? "bg-sunken font-medium text-primary" : "text-secondary hover:bg-sunken",
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
        }
      />
      <CardBody className="p-sp-2">
        <DataBlock query={q} skeletonHeight={230} isEmpty={() => rows.length === 0} empty={<EmptyState title={tab === "holdings" ? "无持仓自选" : "自选为空"} description="到个股页加自选" />}>
          {() => <WatchRows columns={columns} rows={rows} onRowClick={(row) => navigate(`/s/${row.ts_code}`)} />}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
