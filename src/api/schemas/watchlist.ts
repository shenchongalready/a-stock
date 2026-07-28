import { z } from "zod";

/**
 * 自选/候选池(K-1·B-1 迁移 082 后):`GET /watchlist` data 仍为 `list[WatchlistRow]`(AO-3 裁定,无 {items,total} 包裹)。
 * stage 六值与生命周期徽标一致(服务端事件驱动流转,前端只读;K-2)。
 */
export const WATCHLIST_STAGES = ["CANDIDATE", "VERIFYING", "VERIFIED", "DECIDED", "HOLDING", "ARCHIVED"] as const;

/** 行 schema(FE-1 升级:+id/stage/source/source_ref_id/note/stage_changed_at;passthrough 容超集;stage nullish 容旧行)。 */
export const watchlistRowSchema = z
  .object({
    id: z.union([z.number(), z.string()]).nullish(),
    ts_code: z.string(),
    stock_name: z.string().nullish(),
    stage: z.enum(WATCHLIST_STAGES).nullish(),
    source: z.string().nullish(),
    source_ref_id: z.union([z.string(), z.number()]).nullish(),
    note: z.string().nullish(),
    stage_changed_at: z.string().nullish(),
    group_id: z.union([z.number(), z.string()]).nullish(),
    created_at: z.string().nullish(),
  })
  .passthrough();
export type WatchlistRow = z.infer<typeof watchlistRowSchema>;

/** `POST /watchlist/batch` 结果(K-1:已在池/已持仓即 skip,幂等)。 */
export const watchlistBatchResultSchema = z
  .object({
    created: z.coerce.number(),
    skipped: z.array(z.object({ ts_code: z.string(), reason: z.string().nullish() }).passthrough()).default([]),
  })
  .passthrough();
export type WatchlistBatchResult = z.infer<typeof watchlistBatchResultSchema>;
