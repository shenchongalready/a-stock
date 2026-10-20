import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { LazyMount } from "@/components/data/LazyMount";
import { LabStageNav } from "@/features/lab/LabStageNav";
import { LabLibrary } from "@/features/lab/LabLibrary";
import { LabRecs } from "@/features/lab/LabRecs";
import { LabRuns } from "@/features/lab/LabRuns";
import { LabConclusions } from "@/features/lab/LabConclusions";
import { LabReadiness } from "@/features/lab/LabReadiness";
import { LabFactors } from "@/features/lab/LabFactors";
import { LabBacktest } from "@/features/lab/LabBacktest";
import { LabRegime } from "@/features/lab/LabRegime";

/**
 * 研究中心 `/lab`(PAGESPEC §7 `.dc 671–1051`,批8 IA):设计单页纵向堆叠 8 区块——
 * 研报库 → 建议追踪 → 研究运行 → 研究结论 → 报告就绪 → 因子 Zoo → 回测三重验证 → 市场状态(非 Tab 切视图)。
 * 顶部 LabStageNav 锚点导航。AI 结论带置信+引用、无引用不渲断言(各区块内守)。
 * FE-6:支持 URL hash 锚点(`/lab#sec-*`)——⌘K 档案入口/今日「研报库 ›」跨页直达对应区块。
 */
export default function LabPage() {
  const { hash } = useLocation();
  useEffect(() => {
    if (!hash) return;
    document.getElementById(hash.slice(1))?.scrollIntoView({ block: "start" });
  }, [hash]);
  // FE-PERF-LAB-LAZY(车A):首屏=StageNav+研报库(IA 裁定:档案库主入口);其余 7 区视口懒挂载
  // (050 同法:占位 min-height 撑锚点落点·hash 跳转 scrollIntoView → 占位进视口 → observer 触发 mount)。
  // rootMargin="0px" 关 400px 预取(本页砍首屏预算优先:预取会把折下首区拉进首屏请求;
  // 真核门=真环境 /lab 首屏请求 ≤3)。Today/Ops 保默认 400px 滚动预取。
  return (
    <div className="flex flex-col gap-sp-3">
      <LabStageNav />
      <section id="sec-library" className="scroll-mt-[72px]"><LabLibrary /></section>
      <section id="sec-recs" className="scroll-mt-[72px]"><LazyMount rootMargin="0px" label="建议追踪"><LabRecs /></LazyMount></section>
      <section id="sec-runs" className="scroll-mt-[72px]"><LazyMount rootMargin="0px" label="研究运行"><LabRuns /></LazyMount></section>
      <section id="sec-conclusions" className="scroll-mt-[72px]"><LazyMount rootMargin="0px" label="研究结论"><LabConclusions /></LazyMount></section>
      <section id="sec-readiness" className="scroll-mt-[72px]"><LazyMount rootMargin="0px" label="报告就绪"><LabReadiness /></LazyMount></section>
      <section id="sec-factors" className="scroll-mt-[72px]"><LazyMount rootMargin="0px" label="因子 Zoo"><LabFactors /></LazyMount></section>
      <section id="sec-backtest" className="scroll-mt-[72px]"><LazyMount rootMargin="0px" label="回测验证"><LabBacktest /></LazyMount></section>
      <section id="sec-regime" className="scroll-mt-[72px]"><LazyMount rootMargin="0px" label="市场状态"><LabRegime /></LazyMount></section>
    </div>
  );
}
