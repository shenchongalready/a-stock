import { describe, it, expect } from "vitest";
import { cutoffTimePresentation, digestCiteToCitation, digestStatusMeta, fmtCutoffTime, reportDatePresentation, sectorLabel } from "./premarketDigest";

describe("digestCiteToCitation · 赛道要点 cites → CitationChip 投影(FE-7 P2 · K-5)", () => {
  it("数字 news_id 直投;标题为引用标注「新闻 #id」(溯源非造内容)", () => {
    // 用 4 位 id:3/6 位会撞 no-raw-hex-color 的 #xxx 形误判(lint 串扫)。
    const c = digestCiteToCitation(9123);
    expect(c.news_id).toBe(9123);
    expect(c.title).toBe("新闻 #9123");
    expect(c.kind).toBe("news");
  });

  it("字符串数字 id → news_id 数值化;非数字字符串 news_id=null 仍可渲(id 保留)", () => {
    expect(digestCiteToCitation("456").news_id).toBe(456);
    const odd = digestCiteToCitation("n-789");
    expect(odd.news_id).toBeNull();
    expect(odd.id).toBe("n-789");
    expect(odd.title).toBe("新闻 #n-789");
  });
});

describe("digestStatusMeta · FE-047 五态分渲词表(★非 ready 不隐藏)", () => {
  it("ready → null(正常渲 points);灰态两种可区分文案", () => {
    expect(digestStatusMeta("ready", true)).toBeNull();
    expect(digestStatusMeta("no_actionable_signal", false)).toEqual({ label: "暂无可执行信号", tone: "muted" });
    expect(digestStatusMeta("insufficient_news", false)).toEqual({ label: "证据不足(新闻未达门槛)", tone: "muted" });
  });

  it("llm_omitted → warn 警报徽标(我方质量漏·更醒目);invalid_citations → warn 文字", () => {
    expect(digestStatusMeta("llm_omitted", false)).toEqual({ label: "模型漏答 · 质量警报", tone: "warn", badge: true });
    expect(digestStatusMeta("invalid_citations", false)).toEqual({ label: "引用校验未过", tone: "warn" });
  });

  it("status 缺省(047 后端未合旧契约)按 points 回退:有观点=ready、空=灰态弃权;未知新态原样显示不猜", () => {
    expect(digestStatusMeta(null, true)).toBeNull();
    expect(digestStatusMeta(undefined, false)).toEqual({ label: "暂无可执行信号", tone: "muted" });
    expect(digestStatusMeta("some_future_status", false)).toEqual({ label: "some_future_status", tone: "muted" });
  });
});

describe("sectorLabel · 结构赛道 key → 中文名(镜像 rss_track 12 keys)", () => {
  it("已知 key 映射中文;未知 key 原样返回不猜", () => {
    expect(sectorLabel("ai")).toBe("AI / 大模型");
    expect(sectorLabel("semi")).toBe("半导体 / 芯片");
    expect(sectorLabel("science")).toBe("科学 / 前沿");
    expect(sectorLabel("new_sector_x")).toBe("new_sector_x");
  });
});

describe("fmtCutoffTime · FE-049 新闻截至时刻格式化", () => {
  it.each([
    ["无 offset 按上海墙钟", "2026-06-26T07:30:00", "2026-06-26 07:30"],
    ["Z 转上海", "2026-06-25T23:30:00Z", "2026-06-26 07:30"],
    ["+08:00", "2026-06-26T07:30:00+08:00", "2026-06-26 07:30"],
    ["负 offset 跨日", "2026-06-25T19:30:00-04:00", "2026-06-26 07:30"],
    ["其他正 offset", "2026-06-26T08:30:00+09:00", "2026-06-26 07:30"],
    ["合法闰日", "2024-02-29T00:00:00", "2024-02-29 00:00"],
  ])("%s → 固定上海 yyyy-MM-dd HH:mm", (_label, input, expected) => {
    expect(fmtCutoffTime(input)).toBe(expected);
    expect(cutoffTimePresentation(input)).toEqual({ kind: "valid", text: expected });
  });

  it.each([
    "",
    "123",
    "not-a-date",
    "2025-02-29T07:30:00",
    "2026-13-01T07:30:00",
    "2026-06-26T24:00:00",
    "2026-06-26T07:60:00",
    "2026-06-26T07:30:60",
    "2026-06-26T07:30:00+14:01",
  ])("坏 ISO %s → invalid 且不回 raw", (input) => {
    expect(cutoffTimePresentation(input)).toEqual({ kind: "invalid" });
    expect(fmtCutoffTime(input)).toBeNull();
  });

  it.each([42, true, false, {}, []])("非法类型 %j → invalid", (input) => {
    expect(cutoffTimePresentation(input)).toEqual({ kind: "invalid" });
    expect(fmtCutoffTime(input)).toBeNull();
  });

  it("null/missing → missing，不渲不造", () => {
    expect(cutoffTimePresentation(null)).toEqual({ kind: "missing" });
    expect(cutoffTimePresentation(undefined)).toEqual({ kind: "missing" });
    expect(fmtCutoffTime(null)).toBeNull();
  });
});

describe("reportDatePresentation · 真实 YYYY-MM-DD", () => {
  it.each(["2024-02-29", "2026-06-26"])("合法日期 %s 保留", (input) => {
    expect(reportDatePresentation(input)).toEqual({ kind: "valid", text: input });
  });

  it.each(["", "123", "2025-02-29", "2026-00-01", "2026-04-31", 42, true, false])("坏日期/类型 %j → invalid", (input) => {
    expect(reportDatePresentation(input)).toEqual({ kind: "invalid" });
  });

  it("null/missing → missing", () => {
    expect(reportDatePresentation(null)).toEqual({ kind: "missing" });
    expect(reportDatePresentation(undefined)).toEqual({ kind: "missing" });
  });
});
