import { useRef, useState, type ChangeEvent } from "react";
import { FileUp, Loader2, RefreshCw } from "lucide-react";
import type { AsyncTaskConflict } from "@/api/async-task-conflict";
import type { ShadowAnalysisUpload } from "@/api/hooks/decision";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";
import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/DataBlock";
import { readFileAsBase64, validateTradeJournalFile } from "./tradeJournalUpload";

export type ShadowUploadState = "idle" | "reading" | "uploading" | "running" | "failed" | "timedOut";

type ViewProps = {
  state: ShadowUploadState;
  fileName?: string | null;
  errorSummary?: string | null;
  conflict?: AsyncTaskConflict | null;
  onChoose: () => void;
  onContinueTask?: () => void;
};

const COPY: Record<ShadowUploadState, { title: string; description: string }> = {
  idle: {
    title: "影子账户 · 上传流水反推策略",
    description: "上传券商成交流水(.csv/.xlsx/.xls)，系统将异步反推隐含策略并回测影子组合。",
  },
  reading: { title: "正在读取并编码流水", description: "文件仅用于本次影子账户分析，请保持页面开启。" },
  uploading: { title: "正在上传流水", description: "文件已读取，正在等待服务端接收并创建分析任务。" },
  running: { title: "影子账户 · 反推分析进行中", description: "任务已排队或运行，完成后将自动展示反推结果。" },
  failed: { title: "影子账户 · 分析失败", description: "本次分析未生成结果，可修正流水后重新上传。" },
  timedOut: { title: "影子账户 · 分析超时", description: "原任务可能仍在运行，可继续查询原任务或另选流水重新分析。" },
};

/** 可视状态独立导出给 Ladle；真实入口只负责文件读取与动作接线。 */
export function ShadowUploadEntryView({ state, fileName, errorSummary, conflict, onChoose, onContinueTask }: ViewProps) {
  const busy = state === "reading" || state === "uploading" || state === "running";
  const copy = COPY[state];
  const detail = state === "failed" && errorSummary ? `${copy.description} 原因：${errorSummary}` : copy.description;
  return (
    <div className="flex min-h-[250px] flex-col justify-center gap-sp-2" role={state === "failed" ? "alert" : busy ? "status" : undefined}>
      <AsyncTaskConflictNotice conflict={conflict} />
      <EmptyState
        kind="action"
        title={copy.title}
        description={
          <>
            {detail}
            {fileName ? <span className="mt-sp-1 block text-secondary">文件：{fileName}</span> : null}
          </>
        }
        action={
          state === "timedOut" ? (
            <div className="flex flex-wrap justify-center gap-sp-2">
              <Button variant="primary" size="sm" onClick={onContinueTask}>
                <RefreshCw size={14} aria-hidden /> 继续查询原任务
              </Button>
              <Button size="sm" onClick={onChoose}>
                <FileUp size={14} aria-hidden /> 重新上传流水
              </Button>
            </div>
          ) : busy ? (
            <Button variant="primary" size="sm" disabled>
              <Loader2 size={14} className="animate-spin" aria-hidden />
              {state === "reading" ? "读取编码中…" : state === "uploading" ? "上传中…" : "分析中…"}
            </Button>
          ) : (
            <Button variant="primary" size="sm" onClick={onChoose}>
              <FileUp size={14} aria-hidden /> {state === "failed" ? "重新上传流水" : "选择流水并分析"}
            </Button>
          )
        }
      />
    </div>
  );
}

export function ShadowUploadEntry({
  running,
  failed,
  timedOut,
  errorSummary,
  conflict,
  onUpload,
  onContinueTask,
}: {
  running: boolean;
  failed: boolean;
  timedOut: boolean;
  errorSummary?: string | null;
  conflict?: AsyncTaskConflict | null;
  onUpload: (body: ShadowAnalysisUpload) => Promise<unknown> | unknown;
  onContinueTask: () => Promise<unknown> | unknown;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const fileProcessingRef = useRef(false);
  const [localState, setLocalState] = useState<"reading" | "uploading" | null>(null);
  const [fileName, setFileName] = useState<string | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);

  const chooseFile = () => inputRef.current?.click();
  const busy = localState != null || running;
  const handleFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = ""; // 同名文件在失败后仍能再次触发 change。
    if (!file || busy || fileProcessingRef.current) return;
    setFileName(file.name);
    setFileError(null);
    const validationError = validateTradeJournalFile(file);
    if (validationError) {
      setFileError(validationError);
      return;
    }
    // React busy 状态要等重渲染；ref 在首个 change 调用栈内同步占位，避免同 tick 重复 FileReader/base64。
    fileProcessingRef.current = true;
    setLocalState("reading");
    try {
      const fileContentBase64 = await readFileAsBase64(file);
      setLocalState("uploading");
      await onUpload({ file_content_base64: fileContentBase64, file_name: file.name });
    } catch (error) {
      setFileError(error instanceof Error ? error.message : "读取文件失败");
    } finally {
      fileProcessingRef.current = false;
      setLocalState(null);
    }
  };

  const state: ShadowUploadState = localState ?? (timedOut ? "timedOut" : running ? "running" : failed || fileError ? "failed" : "idle");
  return (
    <>
      <input
        ref={inputRef}
        type="file"
        accept=".csv,.xlsx,.xls"
        className="sr-only"
        disabled={busy}
        hidden={busy}
        aria-label="影子账户成交流水文件"
        onChange={(event) => void handleFile(event)}
      />
      <ShadowUploadEntryView
        state={state}
        fileName={fileName}
        errorSummary={fileError ?? errorSummary}
        conflict={conflict}
        onChoose={chooseFile}
        onContinueTask={() => void onContinueTask()}
      />
    </>
  );
}
