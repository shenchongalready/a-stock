import { useNavigate } from "react-router-dom";
import { Card } from "@/components/data/Card";
import { DataBlock } from "@/components/ui/DataBlock";
import { Dot } from "@/components/ui/Badge";
import { useNews } from "@/api/hooks/news";

/** 市场快报带(PAGESPEC §1 `.dc 402`,深色 TAPE,/news Top-N → 市场)。 */
export function MarketTape() {
  const navigate = useNavigate();
  const q = useNews({ limit: 12 });
  return (
    <Card elev={0}>
      <DataBlock query={q} skeletonHeight={40} isEmpty={(d) => d.length === 0} empty={<div className="px-sp-4 py-sp-3 text-xs text-meta">暂无快报</div>}>
        {(rows) => (
          <div className="flex items-center gap-sp-3 overflow-x-auto px-sp-4 py-sp-3">
            <span className="flex shrink-0 items-center gap-sp-1 text-xs font-semibold text-primary">
              <Dot tone="live" pulse /> 快报
            </span>
            {rows.slice(0, 12).map((n, i) => (
              <button
                key={n.id != null ? String(n.id) : i}
                type="button"
                onClick={() => navigate("/market")}
                className="shrink-0 whitespace-nowrap text-xs text-secondary hover:text-primary"
              >
                {n.title}
                <span className="mx-sp-2 text-meta">·</span>
              </button>
            ))}
          </div>
        )}
      </DataBlock>
    </Card>
  );
}
