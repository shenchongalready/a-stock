import { z } from "zod";

/**
 * 实时行情(报价中心单源 GET /quote/realtime → RealtimeQuote[])。
 * 字段对齐真后端(FE-HANDOFF-029):`chg`/`pct_chg`/`quote_time`(非 change/change_pct/trade_time)。
 */
const num = z.coerce.number().finite().nullable().optional();

export const realtimeQuoteSchema = z
  .object({
    ts_code: z.string(),
    name: z.string().nullish(),
    price: num,
    pre_close: num,
    open: num,
    high: num,
    low: num,
    chg: num,
    pct_chg: num,
    volume: num,
    amount: num,
    // FE-FIDELITY 批2 复审:Codex 真库核 /quote/realtime 真有字段——估值 pe_ttm/pb/total_mv/circ_mv、换手 turnover、振幅 amplitude(量比 volume_ratio 真无 → 不收)。
    pe_ttm: num,
    pb: num,
    total_mv: num,
    circ_mv: num,
    turnover: num,
    amplitude: num,
    limit_up: num,
    limit_down: num,
    quote_time: z.string().nullish(),
    status: z.string(),
  })
  .passthrough();
export type RealtimeQuote = z.infer<typeof realtimeQuoteSchema>;
