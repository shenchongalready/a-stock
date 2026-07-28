import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { AdoptPlanDialog, type AdoptFrom } from "@/features/decision/AdoptPlanDialog";
import { DecisionSummary } from "@/features/decision/DecisionSummary";
import { DecisionStageNav } from "@/features/decision/DecisionStageNav";
import { DecisionCards } from "@/features/decision/DecisionCards";
import { DecisionJournal } from "@/features/decision/DecisionJournal";
import { DecisionAlerts } from "@/features/decision/DecisionAlerts";
import { DecisionBias } from "@/features/decision/DecisionBias";
import { DecisionShadow } from "@/features/decision/DecisionShadow";
import { LazyMount } from "@/components/data/LazyMount";

/**
 * 决策中心 `/decision`(PAGESPEC §3 `.dc 422–669`,批7 IA):设计单页纵向堆叠——
 * 摘要 → 闭环阶段导航(锚点滚动)→ 决策卡 → 日志 → 埋伏 → 偏差 → 影子(非 Tab 切视图)。
 * 动作层红线:确认执行仅模拟、绝不真实下单(见 ConfirmExecuteDialog)。
 */
export default function DecisionPage() {
  // FE-F101 ①采纳闭环:SymbolVerdict「采纳为决策卡」经 location.state.adoptFrom 落地此处
  // → 弹建卡表单(预填 ts_code/source_report_id/置信);关闭即清 state(replace·防刷新/返回重复弹)。
  const location = useLocation();
  const navigate = useNavigate();
  const [adopt, setAdopt] = useState<AdoptFrom | null>(() => {
    const a = (location.state as { adoptFrom?: AdoptFrom } | null)?.adoptFrom;
    return a && a.ts_code && a.source_report_id != null ? a : null;
  });
  const closeAdopt = () => {
    setAdopt(null);
    navigate(location.pathname, { replace: true, state: null });
  };
  useEffect(() => {
    if (!location.hash) return;
    document.getElementById(location.hash.slice(1))?.scrollIntoView({ block: "start" });
  }, [location.hash]);
  return (
    <div className="flex flex-col gap-sp-3">
      {adopt ? <AdoptPlanDialog adopt={adopt} open onClose={closeAdopt} /> : null}
      <DecisionSummary />
      <DecisionStageNav />
      <section id="sec-cards" className="scroll-mt-[72px]"><DecisionCards /></section>
      <section id="sec-journal" className="scroll-mt-[72px]"><DecisionJournal /></section>
      <section id="sec-alerts" className="scroll-mt-[72px]"><DecisionAlerts /></section>
      <section id="sec-bias" className="min-h-[360px] scroll-mt-[72px]">
        <LazyMount rootMargin="0px" label="行为偏差"><DecisionBias /></LazyMount>
      </section>
      <section id="sec-shadow" className="scroll-mt-[72px]"><DecisionShadow /></section>
    </div>
  );
}
