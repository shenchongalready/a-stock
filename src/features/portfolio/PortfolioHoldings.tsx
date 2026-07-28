import { useNavigate } from "react-router-dom";
import { Card, SectionHeader, CardBody } from "@/components/data/Card";
import { DataBlock, EmptyState } from "@/components/ui/DataBlock";
import { DataTable, type Column } from "@/components/data/DataTable";
import { Num, priceTone } from "@/components/ui/Num";
import { SourceBadge } from "@/components/data/SourceBadge";
import { Badge } from "@/components/ui/Badge";
import { usePositions } from "@/api/hooks/portfolio";
import { useStageByCode } from "@/api/hooks/watchlist";
import { LifecycleBadge } from "@/components/data/LifecycleBadge";
import type { PositionRow } from "@/api/schemas/portfolio";
import type { PortfolioMode } from "./usePortfolioParams";

/**
 * FE-F4-PRICE-SOURCE(FUNC-004 P1-2):价格来源汇总(纯函数,Vitest 直测)。
 * 后端单行粒度回退——整批行情失败=全 stored,个别缺 quote=该行 stored;
 * allStored 才换列头(混合时列头保持「现价」·stored 行靠行级徽标),anyStored 出提示条。
 * quoteTime 取首个 realtime 行的时点(stored 恒 null,不造)。
 */
export function priceSourceSummary(rows: Pick<PositionRow, "price_source" | "quote_time">[]) {
  const stored = rows.filter((r) => r.price_source === "stored").length;
  return {
    anyStored: stored > 0,
    allStored: rows.length > 0 && stored === rows.length,
    quoteTime: rows.find((r) => r.quote_time != null)?.quote_time ?? null,
  };
}

/**
 * FE-FIX-QUOTE-GUARD:realtime 却拿到无效价(null/0/负)= 上游行情异常——按无效价算出的
 * 市值 0/浮亏 -100% 是假象,价格/市值/浮盈全遮「—」+「行情异常」行提示。
 * BE-024 ① 根修在后端(异常价不该标 realtime 下发),此为纵深防御。stored 行不判(存量价合法)。
 */
export function quoteInvalid(r: Pick<PositionRow, "price_source" | "latest_price" | "current_price">) {
  if (r.price_source !== "realtime") return false;
  const p = r.latest_price ?? r.current_price;
  return p == null || p <= 0;
}

function PortfolioTargetHoldingsEmpty() {
  return (
    <Card>
      <SectionHeader title="目标持仓" />
      <CardBody>
        <EmptyState
          title="尚无独立目标组合数据源"
          description="调仓建议仅为计算建议，不代表已保存目标持仓。"
        />
      </CardBody>
    </Card>
  );
}

/** pfHoldings(PAGESPEC §4 `.dc 1118`):实盘持仓表(行→个股)。现价按盈亏方向染色。FE-4:行挂生命周期徽标(watchlist 源·K-2 只读)。 */
export function PortfolioHoldings({ accountId, mode }: { accountId?: string; mode: PortfolioMode }) {
  if (mode === "target") return <PortfolioTargetHoldingsEmpty />;
  return <LivePortfolioHoldings accountId={accountId} />;
}

function LivePortfolioHoldings({ accountId }: { accountId?: string }) {
  const nav = useNavigate();
  const q = usePositions(accountId ? { account_id: accountId } : undefined);
  const stages = useStageByCode();
  const src = priceSourceSummary(q.data ?? []);
  const columns: Column<PositionRow>[] = [
    {
      key: "name",
      header: "标的",
      width: "1.5fr",
      render: (r) => (
        <span className="flex min-w-0 flex-col">
          <span className="flex items-center gap-sp-1 truncate text-primary">
            {r.stock_name ?? r.ts_code ?? "—"}
            {r.ts_code ? <LifecycleBadge stage={stages.get(r.ts_code)} /> : null}
          </span>
          <Num value={r.ts_code ?? null} kind="code" className="text-[11px] text-meta" />
        </span>
      ),
    },
    { key: "qty", header: "数量", width: "1fr", align: "right", render: (r) => <Num value={r.quantity ?? null} kind="int" /> },
    { key: "cost", header: "成本", width: "1fr", align: "right", render: (r) => <Num value={r.avg_cost ?? r.cost_price ?? null} kind="price" /> },
    // P1-2:全 stored 时列头诚实改「存量价」;stored 行加「历史价」徽标(warn=数据新鲜度警示,非涨跌色)。
    // QUOTE-GUARD:realtime 无效价行 → 价格/市值/浮盈全「—」+「行情异常」(不显 0.00/-100% 假象)。
    { key: "price", header: src.allStored ? "存量价" : "现价", width: "1fr", align: "right", render: (r) => (
      <span className="flex flex-col items-end gap-px">
        {quoteInvalid(r) ? (
          <>
            <Num value={null} kind="price" />
            <Badge tone="warn">行情异常</Badge>
          </>
        ) : (
          <>
            <Num value={r.latest_price ?? r.current_price ?? null} kind="price" tone={priceTone(r.floating_pnl_ratio)} />
            {r.price_source === "stored" ? <Badge tone="warn">历史价</Badge> : null}
          </>
        )}
      </span>
    ) },
    { key: "mv", header: "市值", width: "1.1fr", align: "right", render: (r) => <Num value={quoteInvalid(r) ? null : r.market_value ?? null} kind="price" /> },
    { key: "pnl", header: "浮动盈亏", width: "1.2fr", align: "right", render: (r) => (
      <span className="flex flex-col items-end">
        <Num value={quoteInvalid(r) ? null : r.floating_pnl ?? null} kind="price" tone="auto" />
        <Num value={quoteInvalid(r) ? null : r.floating_pnl_ratio ?? null} kind="pct" pctMode="ratio" tone="auto" className="text-[11px]" />
      </span>
    ) },
    { key: "weight", header: "权重", width: "0.9fr", align: "right", render: (r) => <Num value={r.weight ?? null} kind="pct" pctMode="percent" signed={false} /> },
  ];
  return (
    <Card>
      <SectionHeader title="持仓" meta={<SourceBadge label="持仓" endpoint="/investment-accounts/positions" />} />
      <CardBody className="py-sp-1">
        <DataBlock query={q} isEmpty={(d) => d.length === 0} empty={<EmptyState title="暂无持仓" description="补录成交后由流水汇总" />} errorMessage="持仓读取失败">
          {(rows) => {
            // P2 真数据核:AccountPosition 无 weight 字段 → 权重从 market_value 本地算(占比%),真返 weight 则用真值。
            const totalMv = rows.reduce((s, r) => s + (r.market_value ?? 0), 0);
            const withWeight = rows.map((r) => ({
              ...r,
              weight: r.weight ?? (r.market_value != null && totalMv > 0 ? (r.market_value / totalMv) * 100 : null),
            }));
            return (
              <>
                {/* P1-2:行情中断提示条(anyStored 即出;全/部分文案分开,不把 realtime 行说成存量) */}
                {src.anyStored ? (
                  <div className="mb-sp-2 rounded-card bg-warn-surface px-sp-3 py-sp-2 text-xs text-warn">
                    {src.allStored ? "行情中断 · 显示最近存量价(市值/浮盈按存量价计算)" : "部分标的行情缺失 · 缺失行以存量价计算(见「历史价」标记)"}
                  </div>
                ) : null}
                {src.quoteTime != null ? <div className="mb-sp-1 text-right text-[11px] text-meta">行情时点 {src.quoteTime}</div> : null}
                <DataTable columns={columns} rows={withWeight} rowKey={(r, i) => `${r.ts_code ?? i}`} onRowClick={(r) => r.ts_code && nav(`/s/${r.ts_code}`)} maxHeight={460} />
              </>
            );
          }}
        </DataBlock>
      </CardBody>
    </Card>
  );
}
