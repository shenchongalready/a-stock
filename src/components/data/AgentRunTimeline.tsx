import { useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Num } from "@/components/ui/Num";
import type { ResearchTask } from "@/api/schemas/research";
import { Meter } from "@/components/ui/Meter";

/** 失败任务 error/traceback 折叠(真环境完整 traceback 会横向 dump 爆屏 → 单行截断 + 展开全文)。 */
function ErrorNote({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > 120 || text.includes("\n");
  if (!long) return <span className="text-[11px] text-bull-text">{text}</span>;
  return (
    <span className="flex flex-col gap-sp-1">
      {open ? (
        <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-btn bg-error-surface p-sp-2 text-[10px] leading-relaxed text-bull-text">{text}</pre>
      ) : (
        <span className="truncate text-[11px] text-bull-text" title={text}>{text.split("\n")[0]}</span>
      )}
      <button type="button" onClick={() => setOpen((v) => !v)} className="self-start text-[10px] font-medium text-brand hover:opacity-75">
        {open ? "收起" : "展开全文"}
      </button>
    </span>
  );
}

const statusTone = (s?: string | null) =>
  /(完成|done|success)/i.test(s ?? "") ? "brand" : /(失败|error|fail)/i.test(s ?? "") ? "bull" : /(运行|running|进行)/i.test(s ?? "") ? "info" : "neutral";

/** 进度 0–100:优先 progress_current/progress_total(FE-HANDOFF-032),回退旧 progress。 */
function taskProgress(t: ResearchTask): number | null {
  if (t.progress_total != null && t.progress_total > 0 && t.progress_current != null) {
    return (t.progress_current / t.progress_total) * 100;
  }
  return t.progress ?? null;
}

/** Agent 运行时间线(研究运行 / 快速调研复用):type/状态/进度条/阶段。字段对 FE-HANDOFF-032。 */
export function AgentRunTimeline({ tasks }: { tasks: ResearchTask[] }) {
  return (
    <ul className="flex flex-col divide-y divide-hairline">
      {tasks.map((t, i) => {
        const pct = taskProgress(t);
        const stage = t.current_stage ?? t.name ?? t.step ?? "任务";
        return (
          <li key={t.id != null ? String(t.id) : i} className="flex flex-col gap-sp-1 py-sp-2">
            <div className="flex items-center gap-sp-2">
              {t.task_type ? <Badge tone="neutral">{t.task_type}</Badge> : null}
              <span className="truncate text-sm text-primary">{stage}</span>
              {t.status ? (
                <Badge tone={statusTone(t.status)} className="ml-auto">
                  {t.status}
                </Badge>
              ) : null}
            </div>
            {pct != null ? (
              <div className="flex items-center gap-sp-2">
                <Meter value={pct} tone="brand" className="h-1.5 flex-1" aria-label="任务进度" />
                <Num value={pct} kind="pct" pctMode="percent" signed={false} className="w-10 text-right text-[11px]" />
              </div>
            ) : null}
            {t.error_summary ? <ErrorNote text={t.error_summary} /> : null}
          </li>
        );
      })}
    </ul>
  );
}
