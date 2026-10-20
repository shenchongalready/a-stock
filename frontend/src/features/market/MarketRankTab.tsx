import { useNavigate } from "react-router-dom";
import { useHotConcepts } from "@/api/hooks/market";
import { useDragonTiger } from "@/api/hooks/symbol";
import { HotStocksCard } from "./HotStocksCard";
import { ConceptSpreadCard, DragonTigerCard } from "./MarketRankSections";

/** mkRank(PAGESPEC §6 `.dc 1476`,批5 换形态回设计):热度榜 | 概念扩散两栏列表 + 龙虎榜两行卡片。 */
export function MarketRankTab() {
  const nav = useNavigate();
  const concepts = useHotConcepts({ limit: 30 });
  const dragon = useDragonTiger({ page_size: 30 });

  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-2">
      <HotStocksCard limit={50} maxHeight={520} />
      <div className="flex flex-col gap-sp-3">
        <ConceptSpreadCard query={concepts} />
        <DragonTigerCard query={dragon} navigate={nav} />
      </div>
    </div>
  );
}
