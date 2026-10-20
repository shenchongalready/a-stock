import { describe, it, expect } from "vitest";
import { intradayResponseSchema } from "./symbol";

/** 09:30 起每点 +1 分钟的 HH:MM:SS(镜像真后端 _normalize_time 输出)。 */
function hms(i: number) {
  const total = 9 * 60 + 30 + i;
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}:00`;
}
const point = (i: number) => ({ time: hms(i), price: 1182 + i * 0.3, avg_price: 1182 + i * 0.2, volume: 100 + i, amount: null });

/** 镜像真后端 fetch_intraday_quote 返回形(审计证据 symbol-600519-chart.json:58/238 点)。 */
const realResp = (over: Record<string, unknown> = {}) => ({
  ts_code: "600519.SH",
  trade_date: "2026-07-10",
  prev_trade_date: "2026-07-09",
  prev_close: 1182.19,
  today_points: Array.from({ length: 58 }, (_, i) => point(i)),
  previous_points: [],
  source: { primary: "sina_minline+sina_1m_kline", fallback: "tencent_minute", notes: ["today_points_from_sina_minline"] },
  fetched_at: "2026-07-10T10:30:00",
  ...over,
});

describe("intradayResponseSchema · QA-N2 分时误判空态(真形响应不退空)", () => {
  it("真形响应(source.notes = list[str])parse 成功,58 点全存活——旧 notes:z.string() 恒炸整包的根因固化", () => {
    const r = intradayResponseSchema.parse(realResp());
    expect(r.today_points).toHaveLength(58);
    expect(r.prev_close).toBe(1182.19);
    expect(r.today_points[0].time).toBe("09:30:00");
  });

  it("含 time 缺失的坏点 → 仅丢该点,其余存活,不整体退空", () => {
    const bad = { price: 1190, avg_price: 1190, volume: 1, amount: null }; // 无 time
    const r = intradayResponseSchema.parse(realResp({ today_points: [point(0), bad, point(2)] }));
    expect(r.today_points).toHaveLength(2);
    expect(r.today_points.map((p) => p.time)).toEqual([hms(0), hms(2)]);
  });

  it("source 为纯字符串 / null(后端模型 dict|str|null)→ 不炸,点数组完整", () => {
    expect(intradayResponseSchema.parse(realResp({ source: "sina" })).today_points).toHaveLength(58);
    expect(intradayResponseSchema.parse(realResp({ source: null })).today_points).toHaveLength(58);
  });

  it("source 未来漂移成诡异形(数字)→ 装饰性字段降级 null,承重点数组不受累", () => {
    const r = intradayResponseSchema.parse(realResp({ source: 42 }));
    expect(r.source).toBeNull();
    expect(r.today_points).toHaveLength(58);
  });

  it("notes 兼容旧字符串形(FE-HANDOFF-030 期 fixture 曾用)", () => {
    const r = intradayResponseSchema.parse(realResp({ source: { primary: "tushare", fallback: null, notes: "盘中实时" } }));
    expect(r.today_points).toHaveLength(58);
  });
});
