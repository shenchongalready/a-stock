import { DataTable, type Column } from "./DataTable";
import { Num } from "@/components/ui/Num";

interface Pos {
  ts_code: string;
  name: string;
  qty: number;
  cost: number;
  price: number;
  pnlPct: number;
}

const rows: Pos[] = [
  { ts_code: "600519.SH", name: "贵州茅台", qty: 600, cost: 1680, price: 1724.5, pnlPct: 2.65 },
  { ts_code: "300750.SZ", name: "宁德时代", qty: 1200, cost: 198, price: 191.2, pnlPct: -3.43 },
  { ts_code: "601012.SH", name: "隆基绿能", qty: 1200, cost: 19.6, price: 18.42, pnlPct: -6.02 },
];

const columns: Column<Pos>[] = [
  { key: "name", header: "名称", width: "1.5fr", render: (r) => <span className="text-primary">{r.name}</span> },
  { key: "code", header: "代码", width: "1fr", render: (r) => <Num value={r.ts_code} kind="code" /> },
  { key: "qty", header: "数量", width: "1fr", align: "right", render: (r) => <Num value={r.qty} kind="int" /> },
  { key: "price", header: "现价", width: "1fr", align: "right", render: (r) => <Num value={r.price} kind="price" /> },
  {
    key: "pnl",
    header: "盈亏",
    width: "1fr",
    align: "right",
    render: (r) => <Num value={r.pnlPct} kind="pct" pctMode="percent" tone="auto" />,
  },
];

export const Positions = () => (
  <div className="w-[44rem]">
    <DataTable columns={columns} rows={rows} rowKey={(r) => r.ts_code} onRowClick={() => {}} />
  </div>
);

export const EmptyTable = () => (
  <div className="w-[44rem]">
    <DataTable columns={columns} rows={[]} rowKey={(r) => r.ts_code} emptyText="暂无持仓" />
  </div>
);
