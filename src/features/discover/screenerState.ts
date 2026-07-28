import type { z } from "zod";
import type { screenerResponseSchema } from "@/api/schemas/discover";

type ScreenerResponse = z.infer<typeof screenerResponseSchema>;

export interface ScreenerState {
  kind: "not_configured" | "no_result" | "ok";
  message?: string;
}

/**
 * FE-FIX-005:选股响应三态(纯函数,可测)。根因=旧 `notConfigured` 把 `status=FAIL` 也归「未配置」——
 * 已配置但问财无匹配(no data)误显「服务未配置」。
 * - `x_claw_configured===false` → not_configured(仅真未配);
 * - 否则 status 命中 fail/error **或 items 空** → no_result(诚实 message);
 * - 否则 → ok。
 */
export function screenerState(resp: ScreenerResponse): ScreenerState {
  // MSW-MIRROR ⑨:真失败态 status=NEED_CONFIG + x_claw_configured=true(token 过期/失效)——
  // 旧逻辑落 no_result 误显「无匹配结果」;归 not_configured 态(EmptyState 会渲 resp.error 真话)。
  if (resp.x_claw_configured === false || /need_config/i.test(resp.status ?? "")) return { kind: "not_configured" };
  if (/fail|error/i.test(resp.status ?? "") || resp.items.length === 0) {
    return { kind: "no_result", message: resp.error ?? "未匹配到标的" };
  }
  return { kind: "ok" };
}
