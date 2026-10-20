import type { Story } from "@ladle/react";
import { MemoryRouter } from "react-router-dom";
import type { PortfolioReviewPage, ReviewRow } from "@/api/schemas/portfolio";
import { PortfolioReviewView } from "./PortfolioReviewView";

function row(id: number): ReviewRow {
  return {
    id,
    ts_code: `${String(id).padStart(6, "0")}.SH`,
    stock_name: `快照复盘 ${id}`,
    side: id % 2 ? "买入" : "卖出",
    score: 80 - (id % 20),
    reason: "按服务端快照顺序展示",
    lesson: "复盘只保留当前页富卡。",
  };
}

function staticQuery(data: PortfolioReviewPage) {
  return { data, error: null, isPending: false, isError: false, isFetching: false, refetch: () => undefined };
}

const first: PortfolioReviewPage = {
  items: Array.from({ length: 50 }, (_, index) => row(101 - index)),
  total: 101,
  limit: 50,
  has_more: true,
  next_cursor: "opaque-page-2",
};

const last: PortfolioReviewPage = {
  items: [row(1)], total: 101, limit: 50, has_more: false, next_cursor: null,
};

/** K-30:首屏 50 张与末页 1 张的范围、方向色和分页控制双视口基线。 */
export const SnapshotPagination: Story = () => (
  <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <div className="mx-auto flex max-w-6xl flex-col gap-sp-6 bg-page p-sp-3">
      <section className="flex flex-col gap-sp-2">
        <h2 className="text-sm font-semibold text-primary">快照首屏 · 50 条</h2>
        <PortfolioReviewView query={staticQuery(first)} pageIndex={0} onPrevious={() => undefined} onNext={() => undefined} onFirst={() => undefined} />
      </section>
      <section className="flex flex-col gap-sp-2">
        <h2 className="text-sm font-semibold text-primary">快照末页 · 1 条</h2>
        <PortfolioReviewView query={staticQuery(last)} pageIndex={2} onPrevious={() => undefined} onNext={() => undefined} onFirst={() => undefined} />
      </section>
    </div>
  </MemoryRouter>
);
