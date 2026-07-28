import type { DynamicRouteAllowance, TransportAllowance } from "./apiRouteAudit";

export const ROUTE_AUDIT_DYNAMIC_ALLOWLIST: DynamicRouteAllowance[] = [
  {
    method: "POST",
    path: "/admin/themes/{}/adopt",
    sourceOwner: "web/src/api/hooks/discover.ts#useAutoThemeCandidateAction",
    expression: "`/admin/themes/${id}/${intent}`",
    reason: "intent 是 adopt|reject 有限联合，此项只放行 adopt 真路由",
  },
  {
    method: "POST",
    path: "/admin/themes/{}/reject",
    sourceOwner: "web/src/api/hooks/discover.ts#useAutoThemeCandidateAction",
    expression: "`/admin/themes/${id}/${intent}`",
    reason: "intent 是 adopt|reject 有限联合，此项只放行 reject 真路由",
  },
  {
    method: "POST",
    path: "/reports/premarket/generate/async",
    sourceOwner: "web/src/api/hooks/research.ts#useReportTask",
    expression: "endpoint",
    reason: "endpoint 仅由盘前简报具名调用传入",
  },
  {
    method: "POST",
    path: "/workflows/event-driven-report/async",
    sourceOwner: "web/src/api/hooks/research.ts#useReportTask",
    expression: "endpoint",
    reason: "endpoint 仅由事件研报具名调用传入",
  },
];

export const ROUTE_AUDIT_TRANSPORT_ALLOWLIST: TransportAllowance[] = [];
