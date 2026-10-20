import { useEffect, useState } from "react";
import { useBiasAnalysisFlow } from "@/api/hooks/decision";
import { useInvestmentAccounts } from "@/api/hooks/portfolio";
import { useResearchTasks } from "@/api/hooks/research";
import { validateTradeJournalFile } from "./tradeJournalUpload";
import { DecisionBiasResults, DecisionBiasUploadPanel } from "./DecisionBiasView";
import { useSingleFlight } from "@/lib/useSingleFlight";
const isBiasTask = (t: { task_type?: string | null; name?: string | null; current_stage?: string | null }) =>
  /bias|journal|偏差|画像/i.test(`${t.task_type ?? ""} ${t.name ?? ""} ${t.current_stage ?? ""}`);

/**
 * decBias(PAGESPEC §3 `.dc 564` · FE-HANDOFF-032):行为分析改**异步**——
 * 发起 enqueue(POST /trade-journal/analyze)→ 只轮询响应 task.id;完成该 task 后才消费 result。
 */
export function DecisionBias({ pollMs = 2000 }: { pollMs?: number } = {}) {
  const analysisFlow = useBiasAnalysisFlow(pollMs);
  const accountsQuery = useInvestmentAccounts();
  const tasks = useResearchTasks({ task_type: "trade_journal.analyze", limit: 20 });
  const accounts = accountsQuery.data ?? [];
  const [accountId, setAccountId] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const { run: runSingleFlight } = useSingleFlight();
  useEffect(() => {
    if (accountId || accounts.length === 0) return;
    const preferred = accounts.find((account) => account.is_default) ?? accounts[0];
    setAccountId(String(preferred.id));
  }, [accountId, accounts]);
  const biasTasks = (tasks.data ?? []).filter(isBiasTask);
  const numericAccountId = Number(accountId);
  const accountValid = accountId !== "" && Number.isInteger(numericAccountId) && numericAccountId > 0;
  const submit = () => {
    return runSingleFlight("decision-bias-upload", () => {
      if (!file || !accountValid || analysisFlow.running) return Promise.resolve();
      analysisFlow.reset();
      setFileError(null);
      return analysisFlow.start({ file, account_id: numericAccountId, persist_reviews: true }).then(() => undefined);
    });
  };
  const pending = analysisFlow.running;
  const pendingMessage = analysisFlow.running
    ? analysisFlow.taskId == null
      ? "正在上传并等待服务端接收…"
      : `分析任务 #${analysisFlow.taskId} 执行中…`
    : null;

  return (
    <div className="flex flex-col gap-sp-3">
      <DecisionBiasUploadPanel
        accountsQuery={accountsQuery} tasks={tasks} biasTasks={biasTasks} accountId={accountId}
        fileName={file?.name} pending={pending} fileError={fileError}
        accountRequiredError={analysisFlow.accountRequiredError} errorSummary={analysisFlow.errorSummary}
        pendingMessage={pendingMessage} onSubmit={() => void submit()}
        onAccountChange={(next) => { setAccountId(next); analysisFlow.reset(); }}
        onFileChange={(next) => {
          const error = next ? validateTradeJournalFile(next) : null;
          if (error) { setFile(null); setFileError(error); analysisFlow.reset(); return false; }
          setFile(next); setFileError(null); analysisFlow.reset(); return true;
        }}
      />
      <DecisionBiasResults analysis={analysisFlow.analysis} />
    </div>
  );
}
