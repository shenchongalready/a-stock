import { Fragment } from "react";
import { scrollToSection } from "@/lib/semantics";

export interface StageItem {
  id: string;
  no: string;
  main: string;
  sub: string;
}

/**
 * 区块阶段导航(T1 参数化:原 Decision/Lab/Ops 三份除数据数组外逐字节同)。
 * 序号 + 主标签 + 子标签 + 文字分隔;点击锚点滚动到对应区块(非切视图),hash/滚动行为不变。
 */
export function StageNav({ stages }: { stages: readonly StageItem[] }) {
  return (
    <nav aria-label="页面区块" className="overflow-x-auto border-b border-hairline">
      <div className="flex min-w-max items-center gap-sp-2 px-sp-1 py-sp-2">
        {stages.map((s, i) => (
          <Fragment key={s.id}>
            <button
              type="button"
              onClick={() => scrollToSection(s.id)}
              className="flex items-baseline gap-sp-2 rounded-btn px-sp-2 py-sp-1 text-left transition-colors hover:bg-sunken active:bg-sunken"
            >
              <span className="num text-xs font-semibold text-brand">{s.no}</span>
              <span className="text-sm font-medium text-primary">{s.main}</span>
              <span className="text-[10px] text-meta">{s.sub}</span>
            </button>
            {i < stages.length - 1 ? <span className="text-hairline" aria-hidden>·</span> : null}
          </Fragment>
        ))}
      </div>
    </nav>
  );
}
