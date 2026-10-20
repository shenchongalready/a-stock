import type { NavigateFunction } from "react-router-dom";
import { StatCell } from "@/components/data/StatCell";
import { Num } from "@/components/ui/Num";
import type { AccountOverview } from "@/api/schemas/accounts";

function PortfolioHeader({
  overview,
  navigate,
}: {
  overview?: AccountOverview;
  navigate: NavigateFunction;
}) {
  return (
    <div className="flex items-center justify-between px-sp-4 pt-sp-3">
      <span className="text-xs font-semibold tracking-wider text-on-dark-3">
        我的组合
      </span>
      <button
        type="button"
        onClick={() => navigate("/portfolio")}
        className="num text-[11px] text-on-dark-3 hover:text-on-dark-2"
      >
        {overview?.position_count != null
          ? `${overview.position_count} 只持仓`
          : "组合"}{" "}
        · 实时同步 ›
      </button>
    </div>
  );
}

function PortfolioValueStats({ overview }: { overview?: AccountOverview }) {
  return (
    <>
      <StatCell
        onDark
        label="总资产"
        value={
          <Num
            value={overview?.total_assets ?? null}
            kind="price"
            className="text-on-dark"
          />
        }
      />
      <StatCell
        onDark
        label="持仓市值"
        value={
          <Num
            value={overview?.market_value ?? null}
            kind="price"
            className="text-on-dark"
          />
        }
      />
      <StatCell
        onDark
        label="可用现金"
        value={
          <Num
            value={overview?.cash_balance ?? null}
            kind="price"
            className="text-on-dark"
          />
        }
      />
      <StatCell
        onDark
        label="浮动盈亏"
        value={
          <Num
            value={overview?.floating_pnl ?? null}
            kind="price"
            tone="auto"
            sig
          />
        }
        sub={
          <Num
            value={overview?.floating_pnl_ratio ?? null}
            kind="pct"
            pctMode="ratio"
            tone="auto"
            sig
          />
        }
      />
    </>
  );
}

function TodayPnlStat({ overview }: { overview?: AccountOverview }) {
  const partial =
    overview?.today_pnl_coverage?.covered != null &&
    overview.today_pnl_coverage.total != null &&
    overview.today_pnl_coverage.covered < overview.today_pnl_coverage.total;
  const coverage = partial ? (
    <span className="text-[11px] text-on-dark-3">
      覆盖{" "}
      <Num
        value={overview.today_pnl_coverage!.covered}
        kind="int"
        className="text-[11px]"
      />
      /
      <Num
        value={overview.today_pnl_coverage!.total}
        kind="int"
        className="text-[11px]"
      />
    </span>
  ) : undefined;
  return (
    <StatCell
      onDark
      label="今日盈亏"
      value={
        overview?.today_pnl != null ? (
          <Num value={overview.today_pnl} kind="price" tone="auto" sig />
        ) : (
          <span className="text-base text-on-dark-3">缺行情</span>
        )
      }
      sub={coverage}
    />
  );
}

export function PortfolioKpis({
  overview,
  navigate,
}: {
  overview?: AccountOverview;
  navigate: NavigateFunction;
}) {
  return (
    <div className="rounded-card bg-dark-hover">
      <PortfolioHeader overview={overview} navigate={navigate} />
      <div className="grid grid-cols-1 gap-sp-4 p-sp-4 sm:grid-cols-2 md:grid-cols-5">
        <PortfolioValueStats overview={overview} />
        <TodayPnlStat overview={overview} />
      </div>
    </div>
  );
}
