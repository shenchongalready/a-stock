import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Play } from "lucide-react";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { Button } from "@/components/ui/Button";
import { SourceBadge } from "@/components/data/SourceBadge";
import { useScreenerQuery } from "@/api/hooks/discover";
import { useStartResearchTask } from "@/api/hooks/research";
import { screenerState } from "./screenerState";
import { Input } from "@/components/ui/Input";
import { AsyncTaskConflictNotice } from "@/components/data/AsyncTaskConflictNotice";
import { buildScreenerColumns } from "./DiscoverScreenerModel";
import { ScreenerExamples, ScreenerResultContent, ScreenerSearchBar } from "./DiscoverScreenerSections";

/**
 * 智能选股(PAGESPEC §5 `.dc 1659`,批6):NL screener(x_claw 未配诚实占位,列动态)+ 快速调研(去 Timeline)。
 * FE-1:结果表行级「加入候选池」+ 表头批量圈选入池(source=SCREENER、source_ref_id=当前查询快照、note 可填)——
 * 选股产出有落地,不再阅后即焚(F-1)。
 */
/** A3:一键示例(点击即填入并解析)。 */
const SCREENER_EXAMPLES = ["PE<30 且 ROE>15% 的白酒龙头", "近一月涨幅前 20 的半导体", "股息率>4% 的银行股"];

export function DiscoverScreener() {
  const nav = useNavigate();
  const [query, setQuery] = useState("");
  // FE-1:最近一次已解析的查询快照(source_ref_id 用它,不随输入框编辑漂移)。
  const [ranQuery, setRanQuery] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [note, setNote] = useState("");
  const screener = useScreenerQuery();
  const resp = screener.data;

  const run = (q: string) => {
    setRanQuery(q);
    setSelected(new Set());
    screener.mutate(q);
  };
  const columns = buildScreenerColumns({ resp, selected, setSelected, ranQuery, note });
  const selectedItems = (resp?.items ?? [])
    .filter((r) => r.ts_code && selected.has(r.ts_code))
    .map((r) => ({ ts_code: r.ts_code!, stock_name: r.name }));

  // FE-FIX-005:三态分流(旧 notConfigured 把 status=FAIL 也归「未配置」——已配置 no data 误显未配置)。
  const state = resp ? screenerState(resp) : null;

  return (
    <div className="grid grid-cols-1 gap-sp-3 lg:grid-cols-[1.8fr_1fr]">
      <Card>
        <SectionHeader title="智能选股" meta={<SourceBadge label="自然语言选股" endpoint="/iwencai/query" />} />
        <CardBody className="flex flex-col gap-sp-3">
          <ScreenerSearchBar query={query} setQuery={setQuery} pending={screener.isPending} run={run} />
          {resp && state
            ? <ScreenerResultContent response={resp} state={state} selected={selected} note={note} setNote={setNote} selectedItems={selectedItems} ranQuery={ranQuery} columns={columns} navigate={nav} />
            : <ScreenerExamples examples={SCREENER_EXAMPLES} run={run} setQuery={setQuery} />}
        </CardBody>
      </Card>

      <QuickResearch />
    </div>
  );
}

/** 快速调研(PAGESPEC §5 `.dc 1694`,批6):设计只输入 + 发起 + 说明行(建议追踪已并入研究),去 AgentRunTimeline。 */
function QuickResearch() {
  const [code, setCode] = useState("");
  const start = useStartResearchTask();
  return (
    <Card>
      <SectionHeader title="快速调研" meta={<SourceBadge label="九段研判" endpoint="/stocks/{code}/analyze/async" />} />
      <CardBody className="flex flex-col gap-sp-3">
        <div className="flex gap-sp-2">
          <Input
            value={code}
            onChange={(e) => setCode(e.target.value)}
            placeholder="600519 / 茅台"
            className="num flex-1 px-sp-2"
          />
          <Button variant="primary" size="sm" disabled={start.isPending || !code.trim()} onClick={() => start.mutate({ task_type: "stock_analysis", ts_code: code.trim() })}>
            <Play size={13} aria-hidden /> 发起
          </Button>
        </div>
        <AsyncTaskConflictNotice conflict={start.conflict} />
        <p className="text-xs text-meta">发起后 9 段研判异步生成;建议追踪已并入研究中心。</p>
      </CardBody>
    </Card>
  );
}
