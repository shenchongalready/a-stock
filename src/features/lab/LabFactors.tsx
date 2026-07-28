import { useState } from "react";
import type { Column } from "@/components/data/DataTable";
import { Num, priceTone } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { useQuantFactors, useFactorIcSeries } from "@/api/hooks/quant";
import { useFactorConclusions } from "@/api/hooks/research";
import { FactorCatalogCard, FactorIcCard, type FactorRow } from "./LabFactorsView";

// 护栏配色:blocked/fail=bull(红,拦截需注意)、warned=info(蓝)、admitted/pass=neutral(常态)。不用 bear(绿)避免「拦截」误读为安全。
const guardTone = (g?: string | null) => {
  const s = g ?? "";
  if (/block|fail|禁|reject|拒/i.test(s)) return "bull";
  if (/warn|警/i.test(s)) return "info";
  return "neutral";
};

/** labFactors(PAGESPEC §7 `.dc 893` · 批8):左 因子目录(来源/护栏 ← /quant/factors,RankIC/胜率 ← factor-conclusions 关联)| 右 暗色 IC 时序。 */
export function LabFactors() {
  // 后端目录默认窗口 500(当前总量 452)，单次取全；前端不再以 limit=100 静默截断 Zoo。
  const q = useQuantFactors();
  const conclusions = useFactorConclusions();
  const [selected, setSelected] = useState<string | undefined>(undefined);
  const firstId = q.data?.rows[0]?.id;
  const activeId = selected ?? firstId;
  // F-P0-1 止血:bench=后端重算+写快照,禁挂载/选中自动 POST——用户点「查看 IC」把当前因子
  // 记入 armedId 才触发;切因子回占位(armedId≠activeId),表格 RankIC/正IC率 走 catalog 内联只读。
  const [armedId, setArmedId] = useState<string | undefined>(undefined);
  const armed = armedId != null && armedId === activeId;
  const ic = useFactorIcSeries(activeId, armed);

  // FE-CONSUME-001 g:catalog 已内联 IC(BE-013 ⑮)→ 直接读 r.mean_rank_ic/positive_rank_ic_ratio;缺则回退 factor-conclusions 关联。
  const concByFactor = new Map((conclusions.data?.items ?? []).map((c) => [c.factor ?? c.key ?? "", c]));
  const rows: FactorRow[] = (q.data?.rows ?? []).map((r) => {
    const c = concByFactor.get(r.id);
    return { ...r, _rankIc: r.mean_rank_ic ?? c?.mean_rank_ic ?? r.rank_ic ?? null, _posIc: r.positive_rank_ic_ratio ?? c?.positive_rank_ic_ratio ?? null };
  });
  const activeRow = rows.find((r) => r.id === activeId);

  const columns: Column<FactorRow>[] = [
    {
      key: "factor",
      header: "因子 / 来源",
      width: "1.8fr",
      render: (r) => (
        <span className="flex min-w-0 flex-col">
          <span className="truncate text-primary">{r.nickname ?? r.id}</span>
          <span className="truncate text-[11px] text-meta">{r.id}</span>
        </span>
      ),
    },
    { key: "zoo", header: "来源", width: "1fr", render: (r) => <Badge tone="neutral">{r.zoo}</Badge> },
    { key: "ric", header: "RankIC", width: "0.9fr", align: "right", render: (r) => <Num value={r._rankIc ?? null} kind="plain" digits={3} tone={priceTone(r._rankIc)} /> },
    { key: "posic", header: "正IC率", width: "0.9fr", align: "right", render: (r) => <Num value={r._posIc ?? null} kind="pct" pctMode="ratio" signed={false} /> },
    { key: "guard", header: "护栏", width: "0.9fr", render: (r) => (r.guard_status ? <Badge tone={guardTone(r.guard_status)}>{r.guard_status}</Badge> : <span>—</span>) },
  ];

  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1.6fr_1fr]">
      <FactorCatalogCard query={q} rows={rows} columns={columns} onSelect={setSelected} />
      <FactorIcCard query={q} ic={ic} activeId={activeId} activeRow={activeRow} armed={armed} onArm={() => setArmedId(activeId)} />
    </div>
  );
}
