import { Copy, Pencil, Plus, RefreshCw, Trash2 } from "lucide-react";
import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { DataTable, type Column } from "@/components/data/DataTable";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import type { useAlertRules } from "@/api/hooks/decision";
import type { AlertRule } from "@/api/schemas/decision";
import { isAlertTriggered, isWired } from "@/lib/semantics";
import {
  ALERT_EVALUATION_STATUS_LABELS,
  ALERT_RULE_STATUS_LABELS,
  ALERT_RULE_TYPE_LABELS,
  labelOf,
} from "@/lib/enumLabels";
import { AlertRuleDialog, DeleteAlertRuleDialog } from "./AlertRuleDialog";
import { AlertDistance } from "./alertDistance";

type AlertRulesQuery = ReturnType<typeof useAlertRules>;

function alertColumns(onEdit: (rule: AlertRule) => void, onDelete: (rule: AlertRule) => void): Column<AlertRule>[] {
  return [
    { key: "name", header: "标的", width: "1.3fr", render: (rule) => <span className="truncate text-primary">{rule.stock_name ?? rule.ts_code ?? "—"}</span> },
    { key: "type", header: "类型", width: "1fr", render: (rule) => rule.rule_type ? <Badge tone="info"><span title={rule.rule_type}>{labelOf(ALERT_RULE_TYPE_LABELS, rule.rule_type)}</span></Badge> : <span>—</span> },
    { key: "rule", header: "规则", width: "1.6fr", render: (rule) => <span className="truncate text-secondary">{[rule.comparator, rule.threshold_value].filter((value) => value != null).join(" ") || "—"}</span> },
    { key: "cur", header: "当前", width: "0.9fr", align: "right", render: (rule) => <Num value={rule.last_eval_price ?? null} kind="price" /> },
    { key: "dist", header: "规则距离", width: "0.9fr", align: "right", render: (rule) => <AlertDistance rule={rule} /> },
    { key: "status", header: "状态", width: "1.2fr", render: (rule) => <span className="flex items-center gap-sp-1">
      {rule.status ? <Badge tone={isAlertTriggered(rule.status) ? "warn" : "neutral"}><span title={rule.status}>{labelOf(ALERT_RULE_STATUS_LABELS, rule.status)}</span></Badge> : null}
      {rule.evaluation_status ? <Badge tone={isWired(rule.evaluation_status) ? "brand" : "neutral"}><span title={rule.evaluation_status}>{labelOf(ALERT_EVALUATION_STATUS_LABELS, rule.evaluation_status)}</span></Badge> : null}
    </span> },
    { key: "actions", header: "操作", width: "1fr", align: "right", render: (rule) => <span className="flex justify-end gap-sp-1">
      <Button variant="secondary" size="sm" onClick={() => onEdit(rule)} aria-label={`编辑 ${rule.stock_name ?? rule.ts_code ?? "预警"}`}><Pencil size={13} aria-hidden /> 编辑</Button>
      <Button variant="secondary" size="sm" onClick={() => onDelete(rule)} aria-label={`删除 ${rule.stock_name ?? rule.ts_code ?? "预警"}`}><Trash2 size={13} aria-hidden /> 删除</Button>
    </span> },
  ];
}

interface DecisionAlertsViewProps {
  query: AlertRulesQuery;
  page: number;
  pageCount: number | null;
  total: number | null;
  first: number;
  last: number;
  wired: number;
  triggered: number;
  editing?: AlertRule;
  deleting?: AlertRule;
  formOpen: boolean;
  onNew: () => void;
  onEdit: (rule: AlertRule) => void;
  onDelete: (rule: AlertRule) => void;
  onFormOpenChange: (open: boolean) => void;
  onDeleteOpenChange: (open: boolean) => void;
  onPage: (page: number) => void;
  onCopyUrl: () => void;
}

export function DecisionAlertsView(props: DecisionAlertsViewProps) {
  const rows = props.query.data?.rows ?? [];
  const columns = alertColumns(props.onEdit, props.onDelete);
  return <Card>
    <SectionHeader title="埋伏 / 预警" meta={<SourceBadge label="预警规则" endpoint="/alert-rules" />} action={<Button variant="secondary" size="sm" onClick={props.onNew}><Plus size={14} aria-hidden /> 新建埋伏</Button>} />
    <CardBody className="py-sp-1">
      <div className="mb-sp-2 flex flex-wrap items-center justify-between gap-sp-2 text-xs text-meta">
        <p>{props.total == null ? "正在读取规则总量" : `全局共 ${props.total} 条；本页 ${rows.length} 条、本页触发 ${props.triggered} 条`}{props.wired > 0 ? `，${props.wired} 条已接入评估` : ""}{props.query.data?.price_basis ? `；价格基准 ${props.query.data.price_basis}` : ""}。</p>
        <div className="flex items-center gap-sp-2">
          <Button size="sm" disabled={props.query.isFetching} onClick={() => void props.query.refetch()}><RefreshCw size={13} aria-hidden /> {props.query.isFetching ? "刷新中…" : "刷新"}</Button>
          <Button size="sm" onClick={props.onCopyUrl}><Copy size={13} aria-hidden /> 复制 URL</Button>
        </div>
      </div>
      <AlertPagination {...props} />
      <p className="mb-sp-1 text-xs text-meta sm:hidden">横向滑动查看完整规则</p>
      <div className="flex flex-col" style={{ minHeight: 250 }}>
        <DataBlock query={props.query} skeletonHeight={250} isEmpty={(data) => data.rows.length === 0} empty={<div className="flex flex-1 items-center justify-center"><EmptyState kind="action" title="暂无预警规则" description="新建埋伏以监控触发条件" /></div>} errorMessage="预警规则读取失败">
          {(data) => <div className="overflow-x-auto"><DataTable className="min-w-[920px]" columns={columns} rows={data.rows} rowKey={(rule, index) => `${rule.id ?? index}`} maxHeight={420} /></div>}
        </DataBlock>
      </div>
    </CardBody>
    <AlertRuleDialog rule={props.editing} open={props.formOpen} onOpenChange={props.onFormOpenChange} />
    <DeleteAlertRuleDialog rule={props.deleting} open={props.deleting != null} onOpenChange={props.onDeleteOpenChange} />
  </Card>;
}

function AlertPagination(props: DecisionAlertsViewProps) {
  if (props.total == null) return null;
  return <div className="mb-sp-2 flex flex-wrap items-center justify-between gap-sp-2 text-xs text-meta" aria-live="polite">
    <span>{props.total === 0 ? "0 条" : `${props.first}–${props.last} / 共 ${props.total} 条`}</span>
    <div className="flex items-center gap-sp-2">
      <Button size="sm" disabled={props.page <= 1 || props.query.isFetching} onClick={() => props.onPage(props.page - 1)}>上一页</Button>
      <span className="num tabular-nums">第 {props.page} / {props.pageCount} 页</span>
      <Button size="sm" disabled={props.pageCount == null || props.page >= props.pageCount || props.query.isFetching} onClick={() => props.onPage(props.page + 1)}>下一页</Button>
    </div>
  </div>;
}
