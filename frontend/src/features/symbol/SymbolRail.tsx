import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { StatCell } from "@/components/data/StatCell";
import { Num, priceTone } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Button } from "@/components/ui/Button";
import { useWatchlist } from "@/api/hooks/watchlist";
import { useLlmChat } from "@/api/hooks/symbol";
import { useQuote, useQuotes } from "@/api/quote-center";
import { Textarea } from "@/components/ui/Input";

/** 右栏(PAGESPEC §2 `.dc 2507-2551`):自选切股(上)+ 关键指标(下)+ 研判副驾(/llm/chat)。 */
export function SymbolRail({ code }: { code: string }) {
  const navigate = useNavigate();
  const wl = useWatchlist();
  const q = useQuote(code);
  const wlCodes = (wl.data ?? []).map((w) => w.ts_code);
  const wlQuotes = useQuotes(wlCodes);

  return (
    <div className="flex flex-col gap-sp-3">
      {/* A6①:自选在上 */}
      <Card>
        <SectionHeader title="自选" meta={<SourceBadge label="自选 + 实时行情" endpoint="/watchlist · /quote/realtime" />} />
        <CardBody className="py-sp-1">
          <DataBlock query={wl} skeletonHeight={230} isEmpty={(d) => d.length === 0} empty={<EmptyState title="自选为空" />}>
            {(rows) => (
              <ul className="divide-y divide-hairline">
                {rows.slice(0, 10).map((w) => {
                  const wq = wlQuotes[w.ts_code];
                  return (
                    <li key={w.ts_code}>
                      <button
                        type="button"
                        onClick={() => navigate(`/s/${w.ts_code}`)}
                        className="flex w-full items-center gap-sp-2 rounded-btn px-sp-1 py-sp-2 text-left text-sm transition-colors hover:bg-sunken active:bg-sunken"
                      >
                        <span className="flex min-w-0 flex-1 flex-col">
                          <span className="truncate text-primary">{w.stock_name ?? w.ts_code}</span>
                          <Num value={w.ts_code} kind="code" className="text-[10px] text-meta" />
                        </span>
                        {/* A6②:自选行价格/涨跌幅变色 */}
                        <Num value={wq?.price ?? null} kind="price" tone={priceTone(wq?.pct_chg)} className="text-xs" />
                        <Num value={wq?.pct_chg ?? null} kind="pct" pctMode="percent" tone="auto" className="w-14 text-right text-xs" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </DataBlock>
        </CardBody>
      </Card>

      {/* A6①:关键指标在下;A6④:补至 6 项(换手/振幅为 C 缺口,有源即渲、无则 —) */}
      <Card>
        <SectionHeader title="关键指标" meta={<SourceBadge label="实时行情" endpoint="/quote/realtime" />} />
        <CardBody className="grid grid-cols-2 gap-sp-4">
          <StatCell label="现价" value={<Num value={q?.price ?? null} kind="price" tone={priceTone(q?.pct_chg)} sig />} />
          <StatCell label="涨跌幅" value={<Num value={q?.pct_chg ?? null} kind="pct" pctMode="percent" tone="auto" sig />} />
          <StatCell label="成交量" value={<Num value={q?.volume ?? null} kind="large" />} />
          <StatCell label="成交额" value={<Num value={q?.amount ?? null} kind="large" />} />
          <StatCell label="换手率" value={<Num value={q?.turnover ?? null} kind="pct" pctMode="percent" />} />
          <StatCell label="振幅" value={<Num value={q?.amplitude ?? null} kind="pct" pctMode="percent" />} />
        </CardBody>
      </Card>

      <Copilot key={code} code={code} />
    </div>
  );
}

/** 研判副驾(/llm/chat):答案带 provenance(模型/审计);不伪造、无内容不渲染断言。 */
function Copilot({ code }: { code: string }) {
  const [prompt, setPrompt] = useState("");
  const chat = useLlmChat(code);
  const ans = chat.data;
  return (
    <Card>
      <CardBody className="flex flex-col gap-sp-2">
        <span className="text-xs font-semibold text-primary">研判副驾</span>
        {/* A6③:引导文案 */}
        <p className="text-[11px] text-meta">问我 {code} 的基本面 / 估值 / 资金 / 风险——答案只在有可信引用时渲染,不伪造。</p>
        <Textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          aria-label="研判副驾提问"
          placeholder={`问问 ${code} 的基本面/估值/资金…`}
          rows={2}
          className="resize-none bg-sunken text-xs text-primary placeholder:text-meta"
        />
        <Button
          variant="primary"
          size="sm"
          disabled={chat.isPending || !prompt.trim()}
          onClick={() => chat.mutate({ prompt: `关于 ${code}:${prompt}`, task_type: "symbol_qa" })}
        >
          {chat.isPending ? "思考中…" : "发送"}
        </Button>
        {ans && ans.content ? (
          <div className="rounded-btn bg-sunken p-sp-3">
            <p className="whitespace-pre-wrap text-xs leading-relaxed text-secondary">{ans.content}</p>
            {ans.model ? (
              <p className="mt-sp-2 text-[10px] text-meta">
                模型 {ans.model}
                {ans.provider ? ` · ${ans.provider}` : ""}
                {ans.audit_id != null ? ` · audit ${ans.audit_id}` : ""}
              </p>
            ) : null}
          </div>
        ) : (
          <p className="text-[11px] text-meta">答案按 provenance 显来源、消耗 LLM;不伪造。</p>
        )}
      </CardBody>
    </Card>
  );
}
