import { Search } from "lucide-react";
import { Card, CardBody } from "@/components/data/Card";
import { useUIStore } from "@/state/uiStore";
import { WatchTable } from "@/features/today/WatchTable";
import { HotStocksCard } from "@/features/market/HotStocksCard";

/**
 * 个股 `/s` 无 code 着陆页(FE-FIX-001):大搜索入口 + 自选 + 热门榜,行点击 → `/s/:code`。
 * 纯组合、全复用现有 hook/共享件、全走真端点;非"占位 · 待实现"态。
 */
export function SymbolLanding() {
  const setCommandOpen = useUIStore((s) => s.setCommandOpen);
  return (
    <div className="flex flex-col gap-sp-3">
      <Card>
        <CardBody>
          <button
            type="button"
            onClick={() => setCommandOpen(true)}
            className="flex w-full items-center gap-sp-3 rounded-btn bg-sunken px-sp-4 py-sp-3 text-left transition-colors hover:bg-page"
          >
            <Search size={18} className="text-meta" aria-hidden />
            <span className="flex min-w-0 flex-col">
              <span className="text-sm font-medium text-primary">搜代码 / 名称 进入个股</span>
              <span className="text-xs text-meta">从自选或榜单点选,亦可直接搜索任一标的</span>
            </span>
            <span className="num ml-auto rounded-chip border border-line px-sp-2 py-sp-1 text-xs text-meta">⌘K</span>
          </button>
        </CardBody>
      </Card>

      <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-2">
        <WatchTable />
        <HotStocksCard limit={20} maxHeight={420} />
      </div>
    </div>
  );
}
