import { Dot } from "@/components/ui/Badge";
import type { BadgeTone } from "@/components/ui/Badge";

/**
 * 运维状态配色(避开红涨绿跌价格语义):正常=live(青,活跃)、警告=info(蓝)、异常=bull(红警示)、其余 neutral。
 * 不用 bull/bear 当「健康/不健康」绿灯(本应用绿=跌)。
 */
export function opsStatusTone(s?: string | null): BadgeTone {
  const v = s ?? "";
  if (/异常|失败|拒绝|拒|错误|error|down|fail|stopped|停机|停止|离线/i.test(v)) return "bull";
  if (/警告|降级|延迟|积压|warn|degraded|slow/i.test(v)) return "info";
  if (/正常|健康|成功|完成|通过|启用|运行|在线|ok|running|up|healthy|active/i.test(v)) return "live";
  return "neutral";
}

/** 健康灯 + 文案。 */
export function StatusLight({ status, onDark }: { status?: string | null; onDark?: boolean }) {
  const tone = opsStatusTone(status);
  return (
    <span className="inline-flex items-center gap-sp-1">
      <Dot tone={tone} pulse={tone === "live"} />
      <span className={onDark ? "text-on-dark-2" : "text-secondary"}>{status ?? "—"}</span>
    </span>
  );
}
