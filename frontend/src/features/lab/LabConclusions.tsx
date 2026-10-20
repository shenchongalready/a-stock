import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num, priceTone } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { ConfidenceMeter } from "@/components/data/ConfidenceMeter";
import { CitationChip } from "@/components/data/CitationChip";
import { toRatio } from "@/lib/semantics";
import { useFactorConclusions, useEventConclusions } from "@/api/hooks/research";
import type { ConclusionRow } from "@/api/schemas/research";

const effTone = (e?: string | null) => (/有效|显著|strong/i.test(e ?? "") ? "bull" : /无效|弱|weak/i.test(e ?? "") ? "neutral" : "info");

/** R1-04:schema 已带 confidence/citations,视图层曾丢失 → 补渲(空显 —,不伪造)。 */
const confCol: Column<ConclusionRow> = {
  key: "conf",
  header: "置信 · 引用",
  width: "1.5fr",
  render: (r) => (
    <span className="flex flex-wrap items-center gap-sp-2">
      {r.confidence != null ? <ConfidenceMeter value={toRatio(r.confidence)} /> : <span className="text-xs text-meta">—</span>}
      {(r.citations ?? []).slice(0, 2).map((c, i) => (
        <CitationChip key={i} citation={c} />
      ))}
    </span>
  ),
};

/** labConclusions(PAGESPEC §7 `.dc 832`):左 因子总体结论 | 右 事件类型结论。结论为统计度量,无引用不渲断言。 */
export function LabConclusions() {
  const factors = useFactorConclusions();
  const events = useEventConclusions();

  const factorCols: Column<ConclusionRow>[] = [
    { key: "factor", header: "因子", width: "1.4fr", render: (r) => <span className="truncate text-primary">{r.label ?? r.factor ?? "—"}</span> },
    { key: "eff", header: "有效性", width: "1fr", render: (r) => (r.effectiveness ? <Badge tone={effTone(r.effectiveness)}>{r.effectiveness}</Badge> : <span>—</span>) },
    { key: "ic", header: "RankIC", width: "0.9fr", align: "right", render: (r) => <Num value={r.mean_rank_ic ?? null} kind="plain" digits={3} tone={priceTone(r.mean_rank_ic)} /> },
    // 因子层无胜率 → 真字段是 positive_rank_ic_ratio(正 IC 期占比)。event 表另有真 win_rate。
    { key: "posic", header: "正IC率", width: "0.9fr", align: "right", render: (r) => <Num value={r.positive_rank_ic_ratio ?? null} kind="pct" pctMode="ratio" signed={false} /> },
    { key: "n", header: "样本", width: "0.7fr", align: "right", render: (r) => <Num value={r.samples ?? null} kind="int" className="text-meta" /> },
    confCol,
  ];

  const eventCols: Column<ConclusionRow>[] = [
    { key: "type", header: "事件类型", width: "1.6fr", render: (r) => <span className="truncate text-primary">{r.label ?? r.key ?? "—"}</span> },
    { key: "win", header: "胜率", width: "0.9fr", align: "right", render: (r) => <Num value={r.win_rate ?? null} kind="pct" pctMode="ratio" signed={false} /> },
    { key: "n", header: "样本", width: "0.7fr", align: "right", render: (r) => <Num value={r.samples ?? null} kind="int" className="text-meta" /> },
    { key: "avg", header: "平均(T5)", width: "1fr", align: "right", render: (r) => <Num value={r.avg_t5_return_pct ?? null} kind="pct" pctMode="percent" tone="auto" /> },
    confCol,
  ];

  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-2">
      <Card>
        <SectionHeader title="因子总体结论" meta={<SourceBadge label="因子结论" endpoint="/analytics/research/factor-conclusions" />} />
        <CardBody className="py-sp-1">
          <DataBlock query={factors} isEmpty={(d) => d.items.length === 0} empty={<EmptyState title="暂无因子结论" />} errorMessage="因子结论读取失败">
            {(d) => <DataTable columns={factorCols} rows={d.items} rowKey={(r, i) => `${r.factor ?? r.key ?? i}`} maxHeight={420} />}
          </DataBlock>
        </CardBody>
      </Card>
      <Card>
        <SectionHeader title="事件类型结论" meta={<SourceBadge label="事件结论" endpoint="/analytics/research/event-conclusions" />} />
        <CardBody className="py-sp-1">
          <DataBlock query={events} isEmpty={(d) => d.event_type_conclusions.length === 0} empty={<EmptyState title="暂无事件结论" />} errorMessage="事件结论读取失败">
            {(d) => <DataTable columns={eventCols} rows={d.event_type_conclusions} rowKey={(r, i) => `${r.key ?? r.label ?? i}`} maxHeight={420} />}
          </DataBlock>
        </CardBody>
      </Card>
    </div>
  );
}
