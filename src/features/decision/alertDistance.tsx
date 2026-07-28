import { Num } from "@/components/ui/Num";
import type { AlertRule } from "@/api/schemas/decision";

type DistanceUnit = AlertRule["last_distance_unit"];

export type AlertDistanceModel = Readonly<{
  value: number | null;
  scale: number;
  suffix: string;
  ratio: boolean;
  unknown: boolean;
}>;

/** K-32 距离量纲单一投影；不读取 legacy last_distance_pct，也不按 rule_type 猜单位。 */
export function getAlertDistanceModel(value: number | null, unit: DistanceUnit): AlertDistanceModel {
  if (unit === "relative_ratio") return { value, scale: 1, suffix: "", ratio: true, unknown: false };
  if (unit === "ratio_delta") return { value, scale: 100, suffix: "个百分点", ratio: false, unknown: false };
  if (unit === "percentile_delta") return { value, scale: 1, suffix: "分位点", ratio: false, unknown: false };
  if (unit === "score_delta") return { value, scale: 1, suffix: "分", ratio: false, unknown: false };
  return { value: null, scale: 1, suffix: "单位未知", ratio: false, unknown: true };
}

export function AlertDistance({ rule }: { rule: AlertRule }) {
  const model = getAlertDistanceModel(rule.last_distance, rule.last_distance_unit);
  if (model.unknown) return <span className="inline-flex items-baseline gap-sp-1 text-meta"><Num value={null} /> / {model.suffix}</span>;
  if (model.ratio) return <Num value={model.value} kind="pct" pctMode="ratio" tone="auto" />;
  const value = model.value == null ? null : model.value * model.scale;
  return <span className="inline-flex items-baseline gap-sp-1"><Num value={value} digits={2} tone="auto" /> <span className="text-meta">{model.suffix}</span></span>;
}
