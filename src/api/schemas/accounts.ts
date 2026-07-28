import { z } from "zod";

/**
 * 投资账户概览(/investment-accounts/overview)。字段对齐真后端(FE-HANDOFF-029)。
 * 注:overview **无** today_pnl / concentration_pct(C 缺口)→ 今日页 KPI 占位/降级,不伪造。
 */
const num = z.coerce.number().finite().nullable().optional();

export const accountOverviewSchema = z
  .object({
    scope: z.string().nullish(),
    account_id: z.union([z.number(), z.string()]).nullish(),
    account_count: z.number().nullish(),
    position_count: z.number().nullish(),
    cash_balance: num,
    market_value: num,
    total_assets: num,
    floating_pnl: num,
    floating_pnl_ratio: num,
    // 批4 Codex 核:overview 真有集中度 top1_weight/top3_weight/hhi(个股聚合口径·同股跨账户合并·BE-013 集中度下沉)。
    top1_weight: num,
    top3_weight: num,
    hhi: num,
    // FE-CONSUME-001 d(BE-013 ③):当日盈亏 today_pnl(金额·元)。
    today_pnl: num,
    // 批1-fix(Codex 真核):today_pnl_coverage 真值=**对象** {covered,total}(非 ratio 数字)。批1 用 num→coerce NaN→整 overview parse 崩回退,**必须对象**、否则真后端下 KPI 全崩。
    today_pnl_coverage: z.object({ covered: num, total: num }).passthrough().nullable().optional(),
  })
  .passthrough();
export type AccountOverview = z.infer<typeof accountOverviewSchema>;
