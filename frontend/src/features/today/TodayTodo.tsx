import { ChevronRight } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Badge } from "@/components/ui/Badge";
import { useActionQueueGrouped, useAckAction, usePendingActionQueueIds, useResolveAction } from "@/api/hooks/decision";
import type { ActionItem } from "@/api/schemas/decision";
import { WORKBENCH_GROUPS, mapGroupsToSlots, groupedItemDest, type WorkbenchKey, type WorkbenchSlot } from "./workbench";
import { formatMinuteTime } from "@/lib/format";

/** action → 中文 tag(已知值映射,未知显原文诚实)。 */
const ACTION_LABEL: Record<string, string> = {
  GO_VERIFY: "去验证",
  REVIEW_REPORT: "读研判",
  READ_REPORT: "读研判",
  BUY: "买入",
  SELL: "卖出",
  REVIEW: "复盘",
};
const TAG_TONE: Record<string, "bull" | "bear" | "brand" | "neutral"> = {
  止盈: "bull",
  止损: "bear",
  加仓: "brand",
  预警: "bear",
};
/** tag → tone:先查表,再按买/卖方向 regex 兜底(红涨绿跌)。 */
function tagTone(tag: string): "bull" | "bear" | "brand" | "neutral" {
  if (TAG_TONE[tag]) return TAG_TONE[tag];
  if (/买|加|建仓|增持|buy|long/i.test(tag)) return "bull";
  if (/卖|减|清仓|止损|sell|short/i.test(tag)) return "bear";
  return "neutral";
}

/**
 * 今日工作台(FE-3 · **S2 已切 K-3 服务端分组** `?group_by=lifecycle`,PAGESPEC §1):
 * 四组槽=真 count+top1 预览+直达;actionable 分流——VERIFY 伪 item 点击直达个股、不渲 ack/resolve;
 * 真 item 渲「确认/完成」(POST ack/resolve,invalidate 闭环)。「全部动作 ›」守决策中心(D-9)。
 */
export function TodayTodo() {
  const navigate = useNavigate();
  const q = useActionQueueGrouped();
  const ack = useAckAction();
  const resolve = useResolveAction();
  const pendingIds = usePendingActionQueueIds();
  const slots = q.data ? mapGroupsToSlots(q.data.groups) : null;
  const urgent = slots ? slots.REPORT.count + slots.ALERT.count + slots.REVIEW.count : 0;

  return (
    <Card>
      <SectionHeader
        title={
          <span className="flex items-center gap-sp-2">
            今日工作台
            {/* 签名复评⑥·B3:计数 cap 99+(「238 待处理」原始计数压徽标;后端聚合根治归后端低优)。 */}
            {urgent > 0 ? <Badge tone="bull">{urgent > 99 ? "99+" : urgent} 待处理</Badge> : null}
          </span>
        }
        meta={<SourceBadge label="待办队列" endpoint="/action-queue?group_by=lifecycle" />}
        action={
          <button type="button" onClick={() => navigate("/decision")} className="text-xs text-brand hover:text-brand-hover">
            全部动作 ›
          </button>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock query={q} skeletonHeight={330} isEmpty={() => false}>
          {(data) => (
            <WorkbenchView
              slots={mapGroupsToSlots(data.groups)}
              onGo={navigate}
              onAck={(id) => ack.mutate(id)}
              onResolve={(id) => resolve.mutate({ id })}
              pendingIds={pendingIds}
            />
          )}
        </DataBlock>
      </CardBody>
    </Card>
  );
}

/** 展示层(纯 props,Ladle 可渲):四组槽 = 组头(标题/子标/真计数/直达)+ 最高优先项预览(+ack/resolve)。 */
export function WorkbenchView({
  slots,
  onGo,
  onAck,
  onResolve,
  pendingIds,
}: {
  slots: Record<WorkbenchKey, WorkbenchSlot>;
  onGo: (path: string) => void;
  onAck?: (id: string | number) => void;
  onResolve?: (id: string | number) => void;
  pendingIds?: ReadonlySet<string>;
}) {
  return (
    <ul className="divide-y divide-hairline">
      {WORKBENCH_GROUPS.map((def) => {
        const slot = slots[def.key];
        const top = slot.top[0];
        // REPORT 组头直达 = 最高优先项落点;其余组固定 dest(FE-6 边界)。
        const dest = def.dest ?? (top ? groupedItemDest(top) : null);
        return (
          <li key={def.key} className="py-sp-2">
            <div className="flex items-center gap-sp-2">
              <span className="text-xs font-semibold text-primary">{def.title}</span>
              <span className="text-[10px] text-meta">{def.sub}</span>
              <Badge tone={def.key === "ALERT" && slot.count > 0 ? "bull" : "neutral"}>{slot.count}</Badge>
              {dest ? (
                <button type="button" onClick={() => onGo(dest)} className="ml-auto text-xs text-brand hover:text-brand-hover">
                  直达 ›
                </button>
              ) : null}
            </div>
            {top ? (
              <TodoRow
                item={top}
                onClick={() => onGo(groupedItemDest(top))}
                onAck={onAck}
                onResolve={onResolve}
                busy={itemIsPending(top, pendingIds)}
              />
            ) : (
              <div className="py-sp-2 text-xs text-meta">今日无此类待办</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function itemIsPending(item: ActionItem, pendingIds?: ReadonlySet<string>) {
  return item.id != null && pendingIds?.has(String(item.id)) === true;
}

function TodoRow({
  item,
  onClick,
  onAck,
  onResolve,
  busy,
}: {
  item: ActionItem;
  onClick: () => void;
  onAck?: (id: string | number) => void;
  onResolve?: (id: string | number) => void;
  busy?: boolean;
}) {
  const tag = ACTION_LABEL[item.action] ?? item.action;
  const name = item.stock_name ?? item.ts_code ?? "—";
  const status = (item.status ?? "").toUpperCase();
  const acked = status === "ACKED";
  // actionable 语义(K-3):伪 item(VERIFY·id=null)不渲 ack/resolve,仅直达个股。
  const canAct = item.actionable !== false && item.id != null && (status === "PENDING" || acked);
  return (
    <div className="flex w-full items-center gap-sp-3 py-sp-2">
      <button type="button" onClick={onClick} className="flex min-w-0 flex-1 items-center gap-sp-3 text-left hover:opacity-75">
        <Badge tone={tagTone(tag)}>{tag}</Badge>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-sp-1 truncate text-sm font-medium text-primary">
            {name}
            {item.ts_code && item.ts_code !== item.stock_name ? <span className="num text-[11px] text-meta">{item.ts_code}</span> : null}
          </div>
          {item.due_at ? <div className="mt-0.5 truncate text-xs text-meta">截止 {formatMinuteTime(item.due_at)}</div> : null}
        </div>
        <ChevronRight size={15} className="shrink-0 text-meta" aria-hidden />
      </button>
      {canAct && onAck && onResolve ? (
        <span className="flex shrink-0 items-center gap-sp-1">
          <button
            type="button"
            disabled={busy || acked}
            onClick={() => onAck(item.id as string | number)}
            className="rounded-chip border border-line px-sp-2 py-sp-1 text-[11px] text-secondary transition-colors hover:bg-sunken disabled:opacity-40"
          >
            {acked ? "已确认" : "确认"}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => onResolve(item.id as string | number)}
            className="rounded-chip border border-line px-sp-2 py-sp-1 text-[11px] text-brand transition-colors hover:bg-sunken disabled:opacity-40"
          >
            完成
          </button>
        </span>
      ) : null}
    </div>
  );
}
