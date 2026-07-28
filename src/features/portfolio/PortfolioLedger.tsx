import { Plus } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useLedger } from "@/api/hooks/portfolio";
import type { LedgerRow } from "@/api/schemas/portfolio";
import { isBuy } from "@/lib/semantics";


/** pfLedger(PAGESPEC §4 `.dc 1141`):交易流水表 + 补录成交。 */
export function PortfolioLedger({ accountId, onAddTrade }: { accountId?: string; onAddTrade: () => void }) {
  const q = useLedger(accountId ? { account_id: accountId } : undefined);
  const columns: Column<LedgerRow>[] = [
    { key: "date", header: "日期", width: "1.2fr", render: (r) => <span className="text-secondary">{r.trade_date ?? "—"}</span> },
    { key: "dir", header: "方向", width: "0.8fr", render: (r) => { const d = r.side ?? r.direction; return d ? <Badge tone={isBuy(d) ? "bull" : "bear"}>{d}</Badge> : <span>—</span>; } },
    { key: "name", header: "标的", width: "1.4fr", render: (r) => <span className="truncate text-primary">{r.stock_name ?? r.ts_code ?? "—"}</span> },
    { key: "qty", header: "数量", width: "1fr", align: "right", render: (r) => <Num value={r.quantity ?? null} kind="int" /> },
    { key: "price", header: "价格", width: "1fr", align: "right", render: (r) => <Num value={r.price ?? null} kind="price" /> },
    { key: "amt", header: "金额", width: "1.1fr", align: "right", render: (r) => <Num value={r.amount ?? null} kind="price" /> },
  ];
  return (
    <Card>
      <SectionHeader
        title="交易流水"
        meta={<SourceBadge label="成交流水" endpoint="/investment-accounts/trades" />}
        action={
          <Button variant="secondary" size="sm" onClick={onAddTrade}>
            <Plus size={14} aria-hidden /> 补录成交
          </Button>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock query={q} isEmpty={(d) => d.length === 0} empty={<EmptyState kind="action" title="暂无成交流水" description="补录成交以汇总持仓" />} errorMessage="成交流水读取失败">
          {(rows) => <DataTable columns={columns} rows={rows} rowKey={(r, i) => `${r.id ?? i}`} maxHeight={460} />}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
