import { DataBlock, EmptyState } from "./DataBlock";
import { TimeoutError } from "@/api/client";
import { parseListEnvelope, parseOr } from "@/api/schemas/common";
import { z } from "zod";

interface Item {
  id: number;
  name: string;
}
const sample: Item[] = [
  { id: 1, name: "贵州茅台" },
  { id: 2, name: "宁德时代" },
];

const List = (data: Item[]) => (
  <ul className="flex flex-col gap-sp-1">
    {data.map((d) => (
      <li key={d.id} className="text-sm text-secondary">
        {d.name}
      </li>
    ))}
  </ul>
);

const Frame = ({ children }: { children: React.ReactNode }) => (
  <div className="w-96 rounded-card border border-line bg-card p-sp-4">{children}</div>
);

const DiagnosticFrame = ({ children }: { children: React.ReactNode }) => (
  <div className="w-full rounded-card border border-line bg-card p-sp-4">{children}</div>
);

// 五态 variant(SPECS ①)
export const Loading = () => (
  <Frame>
    <DataBlock query={{ data: undefined, isPending: true, isError: false }}>{List}</DataBlock>
  </Frame>
);

export const Errored = () => (
  <Frame>
    <DataBlock query={{ data: undefined, isPending: false, isError: true, refetch: () => {} }}>{List}</DataBlock>
  </Frame>
);

export const TimedOut = () => (
  <Frame>
    <DataBlock
      query={{ data: undefined, error: new TimeoutError(20_000), isPending: false, isError: true, refetch: () => {} }}
    >
      {List}
    </DataBlock>
  </Frame>
);

export const Empty = () => (
  <Frame>
    <DataBlock query={{ data: [], isPending: false, isError: false }} isEmpty={(d) => d.length === 0}>
      {List}
    </DataBlock>
  </Frame>
);

export const Ok = () => (
  <Frame>
    <DataBlock query={{ data: sample, isPending: false, isError: false }}>{List}</DataBlock>
  </Frame>
);

export const Partial = () => (
  <Frame>
    <DataBlock query={{ data: sample, isPending: false, isError: false }} partial partialNote="部分可用 · 2/5 数据源就绪">
      {List}
    </DataBlock>
  </Frame>
);

export const Stale = () => (
  <Frame>
    <DataBlock query={{ data: sample, isPending: false, isError: true, refetch: () => {} }}>{List}</DataBlock>
  </Frame>
);

/** Ladle 铺底:EmptyState 三 kind 全覆盖(nodata 暂无数据 / action 待生成 / onboarding 尚未开始)。 */
export const EmptyKinds = () => (
  <Frame>
    <div className="flex flex-col gap-sp-3">
      <EmptyState kind="nodata" />
      <EmptyState kind="action" description="点击右上角「生成今日简报」发起" />
      <EmptyState kind="onboarding" description="从发现页圈选标的开始" />
    </div>
  </Frame>
);

const diagnosticItemSchema = z.object({ id: z.number(), name: z.string() });
const partialRows = parseListEnvelope(
  [{ id: 1, name: "保留的有效条目" }, { id: "bad", name: "不会展示" }],
  diagnosticItemSchema,
);
const droppedRows = parseListEnvelope([{ id: "bad-a" }, { id: false }], diagnosticItemSchema);
const objectFallback = parseOr(
  z.object({ rows: z.array(diagnosticItemSchema) }),
  { rows: "bad" },
  { rows: [] },
);

/** FE-BACKLOG-021A:自动掉项、manual 合并、全掉项与整对象回退的单横幅/诚实空态。 */
export const ParseDiagnostics = () => (
  <div className="mx-auto flex w-full max-w-2xl flex-col gap-sp-4 bg-page p-sp-3">
    <DiagnosticFrame>
      <DataBlock query={{ data: partialRows, isPending: false, isError: false }} partial partialNote="上游部分可用">
        {List}
      </DataBlock>
    </DiagnosticFrame>
    <DiagnosticFrame>
      <DataBlock query={{ data: droppedRows, isPending: false, isError: false }} isEmpty={(rows) => rows.length === 0} empty={<EmptyState title="列表无可展示条目" />}>
        {List}
      </DataBlock>
    </DiagnosticFrame>
    <DiagnosticFrame>
      <DataBlock query={{ data: objectFallback, isPending: false, isError: false }} isEmpty={(data) => data.rows.length === 0} empty={<EmptyState title="响应已安全降级" />}>
        {(data) => List(data.rows)}
      </DataBlock>
    </DiagnosticFrame>
  </div>
);
