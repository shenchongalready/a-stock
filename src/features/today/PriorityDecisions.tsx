import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Badge } from "@/components/ui/Badge";
import { Num } from "@/components/ui/Num";
import { useTradePlans } from "@/api/hooks/decision";
import { labelOf, TRADE_SIDE_LABELS } from "@/lib/enumLabels";
import { isBuy } from "@/lib/semantics";

/**
 * 待执行决策(PAGESPEC §1 `.dc 290/350` 合并为一处)。摘要 + 跳转决策中心。
 * FE-F3 P1-07:「待执行」=DRAFT+ACTIVE(后端 TRADE_PLAN_STATUSES 无 PENDING,原 status:"pending"
 * 精确过滤恒空);route status 为单值 Query → 并发两查合并,id desc 对齐服务端序。
 * 单侧失败=partial 弱条照显另一侧,双双失败才整块 error。
 */
export function PriorityDecisions() {
  const navigate = useNavigate();
  const draft = useTradePlans({ status: "DRAFT", limit: 5, offset: 0 });
  const active = useTradePlans({ status: "ACTIVE", limit: 5, offset: 0 });
  const merged = {
    data:
      draft.data != null || active.data != null
        ? [...(active.data?.rows ?? []), ...(draft.data?.rows ?? [])].sort((a, b) => (Number(b.id) || 0) - (Number(a.id) || 0))
        : undefined,
    isPending: draft.isPending || active.isPending,
    isError: draft.isError && active.isError,
    error: active.error ?? draft.error,
  };
  const oneSideFailed = (draft.isError || active.isError) && !(draft.isError && active.isError);
  return (
    <Card>
      <SectionHeader
        title="待执行决策"
        meta={<SourceBadge label="决策卡" endpoint="/trade-plans" />}
        action={
          <button type="button" onClick={() => navigate("/decision")} className="text-xs text-brand hover:text-brand-hover">
            决策中心 ›
          </button>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock query={merged} skeletonHeight={175} isEmpty={(d) => d.length === 0} empty={<EmptyState kind="action" title="暂无待执行决策" />} partial={oneSideFailed} partialNote="部分状态读取失败（草稿/生效中其一）">
          {(plans) => (
            <ul className="divide-y divide-hairline">
              {plans.slice(0, 5).map((p) => (
                <li key={String(p.id)}>
                  <button
                    type="button"
                    onClick={() => navigate("/decision")}
                    className="flex w-full items-center gap-sp-3 py-sp-2 text-left transition-colors hover:bg-sunken"
                  >
                    {p.direction ? (
                      <Badge tone={isBuy(p.direction) ? "bull" : "bear"}>{labelOf(TRADE_SIDE_LABELS, p.direction)}</Badge>
                    ) : null}
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium text-primary">{p.stock_name ?? p.ts_code ?? "—"}</div>
                      {p.rationale ? <div className="mt-0.5 truncate text-xs text-meta">{p.rationale}</div> : null}
                    </div>
                    <div className="text-right">
                      <Num value={p.take_profit_price ?? null} kind="price" className="text-sm" />
                      <div className="text-[10px] text-meta">止盈价</div>
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
