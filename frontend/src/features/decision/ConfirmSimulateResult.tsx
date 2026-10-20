import { ShieldCheck, ShieldAlert, ShieldX } from "lucide-react";
import { cn } from "@/lib/cn";
import { Num, priceTone } from "@/components/ui/Num";
import { Meter } from "@/components/ui/Meter";
import type { ConfirmSimulateResult as ConfirmResult, ConfirmCheck } from "@/api/schemas/decision";

/**
 * K-6 模拟校验面(纯 props 可 story):verdict 总判 + checks 三态 + 后端权威上下文 + preview 预估。
 * 色彩纪律:verdict/check 走**状态语义**——ok 中性 / warn 琥珀 / block·fail 走全站错误态家族
 * (bg-error-surface + text-bull-text,与 ErrorState 同脊),**非涨跌方向色**;唯 last_price/pct_chg/
 * 盈亏预估是真涨跌数据,合法走 <Num> tone。preview/context 逐字段 null → <Num> 渲「—」不伪造。
 */

const VERDICT_META = {
  ok: { label: "校验通过", icon: ShieldCheck, cls: "bg-sunken text-primary" },
  warn: { label: "校验有警告", icon: ShieldAlert, cls: "bg-warn-surface text-warn" },
  block: { label: "校验阻断", icon: ShieldX, cls: "bg-error-surface text-bull-text" },
} as const;

/**
 * 「写入决策日志」按钮 gate(纯函数·Dialog/Vitest/story 共享一份,防复制品漂移):
 * FE-HANDOFF-044 ③——confirm 是 advisory,verdict=block 由**前端 gate**(禁写入按钮、不发写请求)。
 */
export function journalWriteGate(result: ConfirmResult | undefined): { disabled: boolean; title?: string } {
  if (!result) return { disabled: true, title: "先跑模拟校验" };
  if (result.verdict === "block") return { disabled: true, title: "校验阻断:存在 fail 项,不可写入(K-6)" };
  return { disabled: false };
}

const CHECK_CLS: Record<NonNullable<ConfirmCheck["status"]>, string> = {
  pass: "border-line text-secondary",
  warn: "border-warn/40 bg-warn-surface text-warn",
  fail: "border-line bg-error-surface text-bull-text",
};

export function ConfirmSimulateResultView({ result }: { result: ConfirmResult }) {
  const meta = VERDICT_META[result.verdict];
  const Icon = meta.icon;
  const ctx = result.context;
  const pv = result.preview;
  const pi = pv?.position_impact;
  const rr = pv?.risk_reward;
  return (
    <div className="flex flex-col gap-sp-3">
      {/* A verdict 总判 */}
      <div className={cn("flex items-center gap-sp-2 rounded-card px-sp-3 py-sp-2 text-sm font-medium", meta.cls)}>
        <Icon size={16} aria-hidden />
        {meta.label}
        <span className="ml-auto text-[11px] font-normal opacity-80">{result.simulated ? "仅模拟 · 未下单" : "—"}</span>
      </div>

      {/* B checks 三态 chips + message */}
      {result.checks.length > 0 ? (
        <ul className="flex flex-col gap-sp-1">
          {result.checks.map((c, i) => (
            <li key={c.key ?? i} className={cn("flex items-baseline gap-sp-2 rounded-chip border px-sp-2 py-sp-1 text-xs", CHECK_CLS[c.status])} title={c.message ?? undefined}>
              <span className="shrink-0 font-medium">{c.status === "pass" ? "✓" : c.status === "warn" ? "!" : "✕"} {c.label ?? c.key ?? "校验项"}</span>
              {c.message ? <span className="min-w-0 truncate text-meta">{c.message}</span> : null}
            </li>
          ))}
        </ul>
      ) : null}

      {/* C 标的上下文(后端权威值;QuoteCenter 现价仅参考) */}
      {ctx ? (
        <div className="flex items-baseline gap-sp-3 text-xs">
          <span className="text-secondary">{ctx.name ?? ctx.ts_code ?? "—"}</span>
          <Num value={ctx.last_price} kind="price" tone={priceTone(ctx.pct_chg)} />
          <Num value={ctx.pct_chg} kind="pct" pctMode="percent" tone="auto" />
          <span className="ml-auto text-[10px] text-meta">后端权威快照</span>
        </div>
      ) : null}

      {/* D preview 预估(逐字段 null → 「—」) */}
      {pv ? (
        <div className="flex flex-col gap-sp-2 rounded-card bg-sunken p-sp-3">
          <div className="grid grid-cols-3 gap-sp-3 text-xs">
            <span className="flex flex-col gap-px"><span className="text-meta">预估数量</span><Num value={pv.est_qty} kind="int" /></span>
            <span className="flex flex-col gap-px"><span className="text-meta">预估成本</span><Num value={pv.est_cost} kind="price" /></span>
            <span className="flex flex-col gap-px"><span className="text-meta">预估费税</span><Num value={pv.est_fees} kind="price" /></span>
          </div>
          {pi ? (
            <div className="flex flex-col gap-sp-1 text-xs">
              <span className="flex items-baseline gap-sp-2">
                <span className="text-meta">持仓权重</span>
                <Num value={pi.before_weight} kind="pct" pctMode="ratio" signed={false} />
                <span className="text-meta">→</span>
                <Num value={pi.after_weight} kind="pct" pctMode="ratio" signed={false} />
                <span className="ml-auto text-meta">现金占用 <Num value={pi.cash_used} kind="price" /></span>
              </span>
              <Meter value={pi.after_weight != null ? pi.after_weight * 100 : null} tone="brand" className="h-1.5" aria-label="执行后权重" />
            </div>
          ) : null}
          {rr ? (
            <div className="flex items-baseline gap-sp-3 text-xs">
              <span className="text-meta">盈亏预估</span>
              {/* gain/loss 为固定方向语义(loss 正值=亏损量)——tone 固定 bull/bear,不走 auto 按符号误判 */}
              <span>赢 <Num value={rr.potential_gain} kind="price" tone="bull" signed={false} /></span>
              <span>亏 <Num value={rr.potential_loss} kind="price" tone="bear" signed={false} /></span>
              <span className="ml-auto">盈亏比 <Num value={rr.rr_ratio} kind="plain" digits={2} /></span>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
