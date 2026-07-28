import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { useIndustryComparison } from "@/api/hooks/symbol";
import type { IndustryComparison } from "@/api/schemas/symbol";
import { Pane } from "./util";

type Peer = IndustryComparison["peers"][number];

const COMP_ROWS: { key: "pe_ttm" | "pb" | "ps_ttm" | "dv_ttm"; label: string; pct?: boolean }[] = [
  { key: "pe_ttm", label: "PE-TTM" },
  { key: "pb", label: "PB" },
  { key: "ps_ttm", label: "PS-TTM" },
  { key: "dv_ttm", label: "股息率", pct: true },
];

/**
 * B7 行业对标 tab(`.dc 2405-2430`,补接单 · Codex 核真 shape):comparison 嵌套(指标/自身 target/行业均/排名 rank_pct)+ peers 可比公司(PE/PB,无 ROE 不伪造)。
 */
export function PeerTab({ code }: { code: string }) {
  const q = useIndustryComparison(code);
  const peerCols: Column<Peer>[] = [
    { key: "name", header: "可比公司", width: "1.6fr", render: (r) => (
      <span className="flex min-w-0 flex-col">
        <span className="truncate text-primary">{r.name ?? r.ts_code ?? "—"}</span>
        <Num value={r.ts_code ?? null} kind="code" className="text-[10px] text-meta" />
      </span>
    ) },
    { key: "pe", header: "PE", width: "0.9fr", align: "right", render: (r) => <Num value={r.pe_ttm ?? null} kind="plain" /> },
    { key: "pb", header: "PB", width: "0.9fr", align: "right", render: (r) => <Num value={r.pb ?? null} kind="plain" /> },
  ];
  return (
    <DataBlock query={q} skeletonHeight={180} isEmpty={(d) => !d.comparison && d.peers.length === 0} empty={<EmptyState title="暂无行业对标" />} errorMessage="行业对标读取失败">
      {(d) => (
        <div className="grid grid-cols-1 gap-sp-4 lg:grid-cols-2">
          <Pane title="同业对标" note={d.industry ?? undefined}>
            {d.comparison ? (
              <ul className="flex flex-col">
                {COMP_ROWS.map((row) => {
                  // CT-02:去 as-cast——comparison 子形由 industryCompNodeSchema(zod)钉住,类型全走 z.infer,不再影子声明。
                  const c = d.comparison?.[row.key];
                  return (
                    <li key={row.key} className="flex items-center gap-sp-2 border-b border-hairline py-sp-2 text-xs last:border-0">
                      <span className="w-16 shrink-0 text-meta">{row.label}</span>
                      <Num value={c?.target ?? null} kind={row.pct ? "pct" : "plain"} pctMode={row.pct ? "percent" : undefined} className="w-14 text-right text-primary" />
                      <span className="flex-1 text-right text-[11px] text-meta">行业均 <Num value={c?.industry_avg ?? null} kind={row.pct ? "pct" : "plain"} pctMode={row.pct ? "percent" : undefined} className="text-secondary" /></span>
                      {c?.rank_pct != null ? <span className="w-16 shrink-0 text-right text-[11px] text-meta">排名 <Num value={c.rank_pct * 100} kind="pct" pctMode="percent" signed={false} digits={0} className="text-[11px]" /></span> : null}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="text-xs text-meta">同业指标暂无(industry-comparison 无 comparison)。</p>
            )}
          </Pane>
          <Pane title="可比公司">
            {d.peers.length > 0 ? (
              <DataTable columns={peerCols} rows={d.peers} rowKey={(r, i) => `${r.ts_code ?? i}`} maxHeight={280} />
            ) : (
              <p className="text-xs text-meta">可比公司暂无。</p>
            )}
          </Pane>
        </div>
      )}
    </DataBlock>
  );
}
