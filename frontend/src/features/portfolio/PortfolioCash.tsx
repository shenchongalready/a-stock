import { useState } from "react";
import { Plus } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { Button } from "@/components/ui/Button";
import { CashFlowDialog } from "./CashFlowDialog";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useCashFlows } from "@/api/hooks/portfolio";
import type { CashFlowRow } from "@/api/schemas/portfolio";

const typeTone = (t?: string | null) => (/入金|分红|转入/i.test(t ?? "") ? "bull" : /出金|手续费|税|转出/i.test(t ?? "") ? "bear" : "neutral");

/** pfCash(PAGESPEC §4 `.dc 1167`):资金流水表(入金/出金/分红/手续费)。 */
export function PortfolioCash({ accountId }: { accountId?: string }) {
  const q = useCashFlows(accountId ? { account_id: accountId } : undefined);
  const [recordOpen, setRecordOpen] = useState(false);
  const columns: Column<CashFlowRow>[] = [
    { key: "date", header: "日期", width: "1.2fr", render: (r) => <span className="text-secondary">{r.flow_date ?? "—"}</span> },
    { key: "type", header: "类型", width: "1fr", render: (r) => (r.flow_type ? <Badge tone={typeTone(r.flow_type)}>{r.flow_type}</Badge> : <span>—</span>) },
    { key: "desc", header: "说明", width: "2fr", render: (r) => <span className="truncate text-secondary">{r.note ?? r.description ?? "—"}</span> },
    { key: "amt", header: "金额", width: "1.1fr", align: "right", render: (r) => <Num value={r.amount ?? null} kind="price" tone="auto" /> },
    { key: "bal", header: "余额", width: "1.1fr", align: "right", render: (r) => <Num value={r.balance ?? null} kind="price" /> },
  ];
  return (
    <Card>
      <SectionHeader
        title="资金流水"
        meta={<SourceBadge label="资金流水" endpoint="/investment-accounts/cash-flows" />}
        action={
          <Button variant="secondary" size="sm" onClick={() => setRecordOpen(true)}>
            <Plus size={14} aria-hidden /> 记一笔
          </Button>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock query={q} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无资金流水" />} errorMessage="资金流水读取失败">
          {(rows) => <DataTable columns={columns} rows={rows} rowKey={(r, i) => `${r.id ?? i}`} maxHeight={460} />}
        </DataBlock>
      </CardBody>
      {/* FE-F102 ②:入金/出金手动记账入口(POST /{id}/cash-flows)。 */}
      <CashFlowDialog accountId={accountId} open={recordOpen} onOpenChange={setRecordOpen} />
    </Card>
  );
}
