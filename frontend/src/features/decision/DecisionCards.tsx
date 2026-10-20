import { useEffect } from "react";
import { useSearchParams } from "react-router-dom";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Input";
import { useTradePlans } from "@/api/hooks/decision";
import { labelOf, TRADE_PLAN_STATUS_LABELS } from "@/lib/enumLabels";
import { DecisionCard } from "./DecisionCard";

const PAGE_SIZE = 50;
const PLAN_STATUSES = ["DRAFT", "ACTIVE", "QUEUED", "FILLED", "EXPIRED", "ABANDONED"] as const;

/** decCards:真分页信封；筛选/页码进 URL，当前页最多常驻 50 张卡。 */
export function DecisionCards() {
  const [searchParams, setSearchParams] = useSearchParams();
  const rawStatus = searchParams.get("plan_status");
  const normalizedStatus = rawStatus?.toUpperCase() ?? "";
  const status = PLAN_STATUSES.includes(normalizedStatus as (typeof PLAN_STATUSES)[number]) ? normalizedStatus : "";
  const rawPage = searchParams.get("plan_page");
  const parsedPage = Number(rawPage);
  const page = rawPage != null && Number.isInteger(parsedPage) && parsedPage > 0 ? parsedPage : 1;
  const q = useTradePlans({ ...(status ? { status } : {}), limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE });
  const total = q.data?.total ?? null;
  const pageCount = total == null ? null : Math.max(1, Math.ceil(total / PAGE_SIZE));

  const updateUrl = (nextStatus: string, nextPage: number) => {
    const next = new URLSearchParams(searchParams);
    if (nextStatus) next.set("plan_status", nextStatus);
    else next.delete("plan_status");
    if (nextPage > 1) next.set("plan_page", String(nextPage));
    else next.delete("plan_page");
    setSearchParams(next);
  };

  useEffect(() => {
    const invalidStatus = rawStatus != null && status !== normalizedStatus;
    const nonCanonicalStatus = rawStatus != null && status !== "" && rawStatus !== status;
    const invalidPage = rawPage != null && page === 1 && rawPage !== "1";
    const overflowPage = pageCount != null && page > pageCount;
    if (!invalidStatus && !nonCanonicalStatus && !invalidPage && !overflowPage) return;
    const next = new URLSearchParams(searchParams);
    if (invalidStatus) next.delete("plan_status");
    else if (nonCanonicalStatus) next.set("plan_status", status);
    if (invalidPage || (overflowPage && pageCount === 1)) next.delete("plan_page");
    else if (overflowPage && pageCount != null) next.set("plan_page", String(pageCount));
    setSearchParams(next, { replace: true });
  }, [normalizedStatus, page, pageCount, rawPage, rawStatus, searchParams, setSearchParams, status]);

  const first = total != null && total > 0 ? (page - 1) * PAGE_SIZE + 1 : 0;
  const last = q.data ? (page - 1) * PAGE_SIZE + q.data.rows.length : 0;
  return (
    <div className="flex flex-col gap-sp-3">
      <div className="flex flex-wrap items-center justify-between gap-sp-2">
        <SourceBadge label="决策卡" endpoint="/trade-plans" />
        <label className="flex items-center gap-sp-2 text-xs text-secondary">
          状态
          <Select aria-label="决策卡状态筛选" value={status} onChange={(event) => updateUrl(event.target.value, 1)} className="w-32">
            <option value="">全部</option>
            {PLAN_STATUSES.map((item) => <option key={item} value={item} title={item}>{labelOf(TRADE_PLAN_STATUS_LABELS, item)}</option>)}
          </Select>
        </label>
      </div>
      {total != null ? (
        <div className="flex flex-wrap items-center justify-between gap-sp-2 text-xs text-meta" aria-live="polite">
          <span>{total === 0 ? "0 条" : `${first}–${last} / 共 ${total} 条`}</span>
          <div className="flex items-center gap-sp-2">
            <Button size="sm" disabled={page <= 1 || q.isFetching} onClick={() => updateUrl(status, page - 1)}>上一页</Button>
            <span className="num tabular-nums">第 {page} / {pageCount} 页</span>
            <Button size="sm" disabled={pageCount == null || page >= pageCount || q.isFetching} onClick={() => updateUrl(status, page + 1)}>下一页</Button>
          </div>
        </div>
      ) : null}
      <DataBlock
        query={q}
        skeletonHeight={340}
        isEmpty={(d) => d.rows.length === 0}
        empty={<EmptyState kind="action" title={status ? "当前筛选暂无决策卡" : "暂无决策卡"} description={status ? `没有 ${labelOf(TRADE_PLAN_STATUS_LABELS, status)}状态的计划` : "到个股页采纳研判生成决策卡"} />}
        errorMessage="决策卡读取失败"
      >
        {(pageData) => (
          <div className="grid grid-cols-1 gap-sp-3 md:grid-cols-2 xl:grid-cols-3">
            {pageData.rows.map((plan) => <DecisionCard key={String(plan.id)} plan={plan} />)}
          </div>
        )}
      </DataBlock>
    </div>
  );
}
