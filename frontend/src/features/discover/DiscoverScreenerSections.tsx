import type { Dispatch, SetStateAction } from "react";
import type { NavigateFunction } from "react-router-dom";
import { Search } from "lucide-react";
import { EmptyState } from "@/components/ui/DataBlock";
import { Num } from "@/components/ui/Num";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { AddToPoolButton } from "@/features/pool/AddToPoolButton";
import type { ScreenerResponse, ScreenerResult } from "@/api/schemas/discover";
import type { Column } from "@/components/data/DataTable";
import type { ScreenerState } from "./screenerState";
import { ScreenerDataTable } from "./DiscoverScreenerModel";

export function ScreenerSearchBar({
  query,
  setQuery,
  pending,
  run,
}: {
  query: string;
  setQuery: Dispatch<SetStateAction<string>>;
  pending: boolean;
  run: (query: string) => void;
}) {
  return (
    <div className="flex gap-sp-2">
      <Input
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) =>
          event.key === "Enter" && query.trim() && run(query.trim())
        }
        placeholder="如:PE<30 且 ROE>15% 的白酒龙头"
        className="flex-1"
      />
      <Button
        variant="primary"
        size="sm"
        disabled={pending || !query.trim()}
        onClick={() => run(query.trim())}
      >
        <Search size={14} aria-hidden /> {pending ? "解析中…" : "解析选股"}
      </Button>
    </div>
  );
}

export function ScreenerResultContent({
  response,
  state,
  selected,
  note,
  setNote,
  selectedItems,
  ranQuery,
  columns,
  navigate,
}: {
  response?: ScreenerResponse;
  state: ScreenerState | null;
  selected: Set<string>;
  note: string;
  setNote: Dispatch<SetStateAction<string>>;
  selectedItems: { ts_code: string; stock_name?: string | null }[];
  ranQuery: string;
  columns: Column<ScreenerResult>[];
  navigate: NavigateFunction;
}) {
  if (!response || !state) return null;
  if (state.kind === "not_configured") {
    return (
      <EmptyState
        title="选股服务未配置"
        description={
          response.error ??
          "自然语言选股(问财)服务当前未配置或不可用,配置后可用。"
        }
      />
    );
  }
  if (state.kind === "no_result") {
    return (
      <EmptyState
        title="无匹配结果"
        description={
          /no data/i.test(state.message ?? "")
            ? "问财未匹配到标的,换个条件再试"
            : (state.message ?? "换个条件再试")
        }
      />
    );
  }
  return (
    <div className="flex flex-col gap-sp-3">
      <div className="flex flex-wrap items-center gap-sp-2 rounded-card border border-line bg-sunken px-sp-3 py-sp-2 shadow-elev-focus">
        <span className="text-xs text-meta">
          已选 <Num value={selected.size} kind="int" className="text-xs" /> 只
        </span>
        <Input
          uiSize="sm"
          value={note}
          onChange={(event) => setNote(event.target.value)}
          placeholder="入池理由(可选,随本批提交)"
          className="min-w-0 flex-1"
        />
        <AddToPoolButton
          items={selectedItems}
          source="SCREENER"
          sourceRefId={ranQuery}
          note={note}
        />
      </div>
      <ScreenerDataTable
        columns={columns}
        rows={response.items}
        navigate={navigate}
      />
    </div>
  );
}

export function ScreenerExamples({
  examples,
  run,
  setQuery,
}: {
  examples: string[];
  run: (query: string) => void;
  setQuery: Dispatch<SetStateAction<string>>;
}) {
  return (
    <EmptyState
      title="输入条件解析选股"
      description="自然语言 → 候选结果(列随后端返回动态渲)"
      action={
        <div className="flex flex-wrap justify-center gap-sp-2">
          {examples.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => {
                setQuery(example);
                run(example);
              }}
              className="rounded-chip border border-line px-sp-3 py-sp-1 text-xs text-secondary transition-colors hover:border-brand hover:text-brand"
            >
              {example}
            </button>
          ))}
        </div>
      }
    />
  );
}
