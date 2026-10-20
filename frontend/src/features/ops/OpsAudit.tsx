import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num } from "@/components/ui/Num";
import { Badge } from "@/components/ui/Badge";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useAuditLogs, useLlmCalls } from "@/api/hooks/ops";
import type { AuditLog, LlmCall } from "@/api/schemas/ops";
import { StatusLight } from "./opsStatus";

/** details(object) → 紧凑字符串(不臆测键)。 */
function fmtDetails(d: unknown): string {
  if (d == null) return "—";
  if (typeof d === "string") return d;
  if (typeof d === "object") {
    const parts = Object.entries(d as Record<string, unknown>)
      .filter(([, v]) => v != null && (typeof v === "string" || typeof v === "number" || typeof v === "boolean"))
      .slice(0, 3)
      .map(([k, v]) => `${k}=${v}`);
    return parts.length ? parts.join(" · ") : "—";
  }
  return String(d);
}

/** 审计(PAGESPEC §8 · 批9):审计日志(actor/action/detail←details/IP/result)+ LLM 调用审计(llm/calls tokens/latency,无成本)。 */
export function OpsAudit() {
  const q = useAuditLogs({ limit: 200 });
  const llm = useLlmCalls({ limit: 100 });

  const auditCols: Column<AuditLog>[] = [
    { key: "time", header: "时间", width: "1.4fr", render: (r) => <span className="text-secondary">{r.created_at ?? "—"}</span> },
    { key: "actor", header: "操作者", width: "1fr", render: (r) => <span className="truncate text-primary">{r.actor_user_id != null ? `用户 #${r.actor_user_id}` : "—"}</span> },
    { key: "action", header: "动作", width: "1.3fr", render: (r) => <span className="truncate text-secondary">{r.action ?? "—"}</span> },
    { key: "detail", header: "详情", width: "1.6fr", render: (r) => <span className="truncate text-secondary" title={fmtDetails(r.details)}>{fmtDetails(r.details)}</span> },
    { key: "ip", header: "IP", width: "1fr", render: (r) => <span className="num text-meta">{r.ip_address ?? "—"}</span> },
    { key: "result", header: "结果", width: "0.9fr", render: (r) => <StatusLight status={r.result} /> },
  ];

  const llmCols: Column<LlmCall>[] = [
    { key: "time", header: "时间", width: "1.4fr", render: (r) => <span className="text-secondary">{r.created_at ?? "—"}</span> },
    { key: "task", header: "任务", width: "1.3fr", render: (r) => <span className="truncate text-secondary">{r.task_type ?? "—"}</span> },
    { key: "model", header: "模型", width: "1.4fr", render: (r) => (
      <span className="flex min-w-0 flex-col">
        <span className="truncate text-primary">{r.model ?? "—"}</span>
        {r.provider ? <span className="truncate text-[11px] text-meta">{r.provider}</span> : null}
      </span>
    ) },
    // MSW-MIRROR ⑤:真形无聚合 tokens(分列 prompt/completion/total)——旧 r.tokens 真环境恒 undefined。
    { key: "tok", header: "tokens", width: "0.9fr", align: "right", render: (r) => <Num value={r.total_tokens ?? null} kind="int" title={r.prompt_tokens != null || r.completion_tokens != null ? `prompt ${r.prompt_tokens ?? "—"} / completion ${r.completion_tokens ?? "—"}` : undefined} /> },
    { key: "lat", header: "延迟(ms)", width: "0.9fr", align: "right", render: (r) => <Num value={r.latency_ms ?? null} kind="int" /> },
    { key: "status", header: "状态", width: "0.9fr", render: (r) => (r.status ? <Badge tone="neutral">{r.status}</Badge> : <span>—</span>) },
  ];

  return (
    <div className="flex flex-col gap-sp-3">
      <Card>
        <SectionHeader title="审计日志" meta={<SourceBadge label="审计" endpoint="/admin/audit-logs" />} />
        <CardBody className="py-sp-1">
          <DataBlock query={q} skeletonHeight={320} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无审计日志" />} errorMessage="审计读取失败">
            {(rows) => <DataTable columns={auditCols} rows={rows} rowKey={(r, i) => `${r.id ?? i}`} maxHeight={440} />}
          </DataBlock>
        </CardBody>
      </Card>
      <Card>
        <SectionHeader title="LLM 调用审计" meta={<SourceBadge label="LLM 调用" endpoint="/llm/calls" />} />
        <CardBody className="py-sp-1">
          <p className="mb-sp-2 text-[11px] text-meta">tokens / 延迟(成本口径见「健康 · LLM 成本」,/llm/calls 本身不返成本)。</p>
          <DataBlock query={llm} skeletonHeight={320} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无 LLM 调用" />} errorMessage="LLM 调用读取失败">
            {(rows) => <DataTable columns={llmCols} rows={rows} rowKey={(r, i) => `${r.id ?? i}`} maxHeight={360} />}
          </DataBlock>
        </CardBody>
      </Card>
    </div>
  );
}
