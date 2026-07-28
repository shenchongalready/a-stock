import { Card, CardBody, SectionHeader } from "@/components/data/Card";
import { AgentRunTimeline } from "@/components/data/AgentRunTimeline";
import { SourceBadge } from "@/components/data/SourceBadge";
import { StatCell } from "@/components/data/StatCell";
import { Badge } from "@/components/ui/Badge";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { Meter } from "@/components/ui/Meter";
import { Num } from "@/components/ui/Num";
import type { useInvestmentAccounts } from "@/api/hooks/portfolio";
import type { useResearchTasks } from "@/api/hooks/research";
import type { BiasAnalysis } from "@/api/schemas/decision";
import { riskBadgeTone } from "@/lib/riskTone";
import { DecisionBiasUpload } from "./DecisionBiasUpload";

type AccountsQuery = ReturnType<typeof useInvestmentAccounts>;
type TasksQuery = ReturnType<typeof useResearchTasks>;
type BiasTask = NonNullable<TasksQuery["data"]>[number];

interface UploadPanelProps {
  accountsQuery: AccountsQuery;
  tasks: TasksQuery;
  biasTasks: BiasTask[];
  accountId: string;
  fileName?: string;
  pending: boolean;
  fileError: string | null;
  accountRequiredError: boolean;
  errorSummary: string | null;
  pendingMessage: string | null;
  onAccountChange: (accountId: string) => void;
  onFileChange: (file: File | null) => boolean;
  onSubmit: () => void;
}

export function DecisionBiasUploadPanel(props: UploadPanelProps) {
  const accounts = props.accountsQuery.data ?? [];
  return <Card>
    <SectionHeader title="行为偏差分析" meta={<SourceBadge label="券商流水规则计算(异步)" endpoint="POST /trade-journal/analyze" />} />
    <CardBody className="flex flex-col gap-sp-2">
      <DecisionBiasUpload
        accounts={accounts.map((account) => ({ id: account.id, label: account.account_name ?? account.name ?? `账户 ${account.id}` }))}
        accountId={props.accountId} fileName={props.fileName} pending={props.pending}
        accountsPending={props.accountsQuery.isPending} accountsError={props.accountsQuery.isError}
        accountRequiredError={props.accountRequiredError}
        fileError={props.fileError ?? (props.accountRequiredError ? null : props.errorSummary)}
        pendingMessage={props.pendingMessage} onAccountChange={props.onAccountChange}
        onFileChange={props.onFileChange} onSubmit={props.onSubmit}
      />
      <p className="text-[11px] text-meta">上传券商流水后异步分析并保存到账户复盘(纯规则计算,非投资建议);完成后回填交易画像与偏差卡。</p>
      <DataBlock query={props.tasks} skeletonHeight={100} isEmpty={() => props.biasTasks.length === 0} empty={<EmptyState kind="action" title="暂无分析任务" description="选择流水文件与账户后上传分析" />} errorMessage="任务读取失败">
        {() => <AgentRunTimeline tasks={props.biasTasks} />}
      </DataBlock>
    </CardBody>
  </Card>;
}

const PROFILE_LABELS: Record<string, string> = { win_rate: "胜率", profit_loss_ratio: "盈亏比", avg_holding_days: "平均持有(天)", trade_frequency: "交易频率" };

export function DecisionBiasResults({ analysis }: { analysis?: BiasAnalysis | null }) {
  const profile = analysis?.profile;
  const entries: [string, number][] = Array.isArray(profile)
    ? profile.filter((metric) => typeof metric.value === "number").map((metric) => [metric.label ?? metric.key ?? "—", metric.value as number])
    : profile ? Object.entries(profile).filter(([, value]) => typeof value === "number").map(([key, value]) => [PROFILE_LABELS[key] ?? key, value as number]) : [];
  const cards = analysis?.biases?.length ? analysis.biases : analysis?.cards ?? [];
  if (entries.length === 0 && cards.length === 0) return null;
  return <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1fr_1.2fr]">
    <Card><SectionHeader title="交易画像" /><CardBody className="grid grid-cols-2 gap-sp-4 sm:grid-cols-3">
      {entries.map(([label, value], index) => <StatCell key={index} label={label} value={<Num value={value} kind="plain" />} />)}
    </CardBody></Card>
    <Card><SectionHeader title="行为偏差" /><CardBody className="flex flex-col gap-sp-3">
      {cards.map((card, index) => {
        const score = card.score != null ? Math.max(0, Math.min(100, card.score)) : null;
        const tone = riskBadgeTone(card.severity);
        return <div key={index} className="flex flex-col gap-sp-2 rounded-card bg-sunken p-sp-3">
          <div className="flex items-center gap-sp-2"><span className="text-sm font-medium text-primary">{card.type ?? "偏差"}</span>{card.severity ? <Badge tone={tone}>{card.severity}</Badge> : null}{card.score != null ? <span className="num ml-auto text-xs tabular-nums text-secondary">{Math.round(card.score)}</span> : null}</div>
          {score != null ? <Meter value={score} tone={tone === "warn" ? "warn" : tone === "info" ? "info" : "brand"} className="h-1.5 bg-page" aria-label="偏差分" /> : null}
          {card.evidence ? <p className="text-xs text-secondary">{card.evidence}</p> : null}
          {card.metric ? <p className="text-[11px] text-meta">{card.metric}</p> : null}
        </div>;
      })}
    </CardBody></Card>
  </div>;
}
