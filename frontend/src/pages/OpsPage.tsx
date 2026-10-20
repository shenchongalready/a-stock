import { ShieldAlert } from "lucide-react";
import { Card, CardBody } from "@/components/data/Card";
import { useAuth } from "@/app/auth";
import { OpsStageNav } from "@/features/ops/OpsStageNav";
import { OpsHealth } from "@/features/ops/OpsHealth";
import { OpsDataSources } from "@/features/ops/OpsDataSources";
import { OpsSync } from "@/features/ops/OpsSync";
import { OpsScheduler } from "@/features/ops/OpsScheduler";
import { OpsNotifications } from "@/features/ops/OpsNotifications";
import { OpsInstruments } from "@/features/ops/OpsInstruments";
import { OpsAudit } from "@/features/ops/OpsAudit";
import { OpsShowcase } from "@/features/ops/OpsShowcase";
import { OpsSettings } from "@/features/ops/OpsSettings";
import { LazyMount } from "@/components/data/LazyMount";

/**
 * 运维 `/ops`(PAGESPEC §8 `.dc 1761–2184`,批9 IA):设计单页纵向堆叠 8 section——
 * 健康(+数据源+成本)→ 数据同步 → 调度 → 通知 → 标的 → 审计(+LLM) → 五态示范 → 设置(非 Tab 切视图)。
 * **admin-only**:非 admin 显权限说明、不挂载视图(减 403 噪声)。写动作(触发同步/启停/推送/新建)一律二次确认。
 */
export default function OpsPage() {
  const { role } = useAuth();
  // 真后端 role 大写 "ADMIN"(2026-07-01 真数据核)→ case-insensitive,别锁真管理员。
  if ((role ?? "").toLowerCase() !== "admin") {
    return (
      <div className="flex min-h-[60vh] items-center justify-center">
        <Card className="max-w-md">
          <CardBody className="flex flex-col items-center gap-sp-3 text-center">
            <ShieldAlert size={32} className="text-meta" aria-hidden />
            <h1 className="text-lg font-semibold text-primary">运维控制台 · 仅管理员</h1>
            <p className="text-sm text-secondary">本页含数据源/调度/审计等运维能力,仅 admin 角色可见。当前账户无权限。</p>
          </CardBody>
        </Card>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-sp-3">
      <OpsStageNav />
      {/* F2(批3):首屏 section 固定 min-height 占位(≈稳定态高),配合 DataBlock skeletonHeight 消首帧→数据落地的大位移。 */}
      <section id="sec-health" className="flex min-h-[900px] flex-col gap-sp-3 scroll-mt-[72px]">
        <OpsHealth />
        <OpsDataSources />
      </section>
      {/* FE-050:section 壳与稳定高度始终在 DOM,StageNav 锚点不坍塌;真实 children 入视口后才 mount/发请求。 */}
      <section id="sec-sync" className="min-h-[680px] scroll-mt-[72px]">
        <LazyMount label="数据同步" rootMargin="0px"><OpsSync /></LazyMount>
      </section>
      <section id="sec-scheduler" className="min-h-[620px] scroll-mt-[72px]">
        <LazyMount label="调度" rootMargin="0px"><OpsScheduler /></LazyMount>
      </section>
      <section id="sec-notifications" className="min-h-[620px] scroll-mt-[72px]">
        <LazyMount label="通知" rootMargin="0px"><OpsNotifications /></LazyMount>
      </section>
      <section id="sec-instruments" className="min-h-[660px] scroll-mt-[72px]">
        <LazyMount label="标的" rootMargin="0px"><OpsInstruments /></LazyMount>
      </section>
      <section id="sec-audit" className="min-h-[760px] scroll-mt-[72px]">
        <LazyMount label="审计" rootMargin="0px"><OpsAudit /></LazyMount>
      </section>
      <section id="sec-showcase" className="min-h-[520px] scroll-mt-[72px]">
        <LazyMount label="五态示范" rootMargin="0px"><OpsShowcase /></LazyMount>
      </section>
      <section id="sec-settings" className="min-h-[720px] scroll-mt-[72px]">
        <LazyMount label="设置" rootMargin="0px"><OpsSettings /></LazyMount>
      </section>
    </div>
  );
}
