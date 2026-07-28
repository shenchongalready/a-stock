import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Badge } from "@/components/ui/Badge";
import { useActionQueue } from "@/api/hooks/decision";
import { SourceText } from "@/components/data/SourceText";

/** action 方向色:买入/加仓=红,卖出/减仓=绿,其余中性。 */
function actionTone(a?: string | null): "bull" | "bear" | "neutral" {
  if (!a) return "neutral";
  if (/买|加|建仓|增持|buy|long/i.test(a)) return "bull";
  if (/卖|减|清仓|止损|sell|short/i.test(a)) return "bear";
  return "neutral";
}

/**
 * 今日优先级(PAGESPEC §1 `.dc 290`,批3 B):action-queue 按 priority ASC top5
 * (FE-F3 P1-04:小值=高优先,对齐服务端 `ORDER BY priority ASC` 与 workbench.ts byPriorityAsc;
 * 原 desc 系派工笔误,把最低优先排最前)。null 沉底。
 * 与「今日待办」(同 action-queue 全部 pending)分视图:此处按优先级排序取前 5。
 */
export function TodayPriority() {
  const navigate = useNavigate();
  const q = useActionQueue({ status: "pending" });
  return (
    <Card>
      <SectionHeader
        title="今日优先级"
        meta={<SourceBadge label="行动队列 · 按优先级" endpoint="/action-queue" />}
        action={
          <button type="button" onClick={() => navigate("/decision")} className="text-xs text-brand hover:text-brand-hover">
            决策中心 ›
          </button>
        }
      />
      <CardBody className="py-sp-1">
        <DataBlock query={q} skeletonHeight={290} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无优先事项" />} errorMessage="行动队列读取失败">
          {(rows) => {
            const top = [...rows].sort((a, b) => (a.priority ?? Infinity) - (b.priority ?? Infinity)).slice(0, 5);
            return (
              <ol className="flex flex-col divide-y divide-hairline">
                {top.map((r, i) => {
                  const action = r.action_type ?? r.kind;
                  const ruleType = r.payload && typeof r.payload === "object" ? (r.payload as Record<string, unknown>).rule_type : undefined;
                  // A2:来源/规则枚举过词表(已知→中文,未知代码形→灰码),禁裸枚举直渲。
                  const subParts = [r.source_type, typeof ruleType === "string" ? ruleType : undefined].filter((v): v is string => !!v);
                  return (
                    <li key={String(r.id)}>
                      <button
                        type="button"
                        onClick={() => navigate("/decision")}
                        className="flex w-full items-center gap-sp-3 py-sp-2 text-left hover:opacity-75"
                      >
                        <span className="w-5 shrink-0 text-center text-xs font-semibold text-meta">{i + 1}</span>
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-sm font-medium text-primary">
                            {r.stock_name ?? r.name ?? r.title ?? r.ts_code ?? "—"}
                            {/* P2-C:补 ts_code(mono 小字),与展示名不同才显。 */}
                            {r.ts_code && r.ts_code !== (r.stock_name ?? r.name) ? <span className="num ml-sp-1 text-[11px] text-meta">{r.ts_code}</span> : null}
                            {action ? <span className="ml-sp-1 text-xs text-meta">{action}</span> : null}
                          </div>
                          {subParts.length > 0 ? (
                            <div className="mt-0.5 truncate text-[11px] text-meta">
                              {subParts.map((v, j) => (
                                <span key={j}>
                                  {j > 0 ? " · " : ""}
                                  <SourceText value={v} className="text-[11px]" />
                                </span>
                              ))}
                            </div>
                          ) : null}
                        </div>
                        {action ? <Badge tone={actionTone(action)}>{action}</Badge> : null}
                      </button>
                    </li>
                  );
                })}
              </ol>
            );
          }}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
