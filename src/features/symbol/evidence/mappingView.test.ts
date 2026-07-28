import { describe, it, expect } from "vitest";
import { evidenceRefToCitation, strengthLevel, EVIDENCE_KIND_LABEL } from "./mappingView";

describe("evidenceRefToCitation · K-4 evidence_refs → CitationChip 投影(FE-5)", () => {
  it("五 kind 枚举中文化(CONTRACT-FINAL:55 实现真相·040 补 corporate_action_successor);title 缺省退 kind 中文", () => {
    expect(Object.keys(EVIDENCE_KIND_LABEL)).toEqual(["investor_qa", "ir_record", "announcement_mention", "news_cooccur", "corporate_action_successor"]);
    const c = evidenceRefToCitation({ kind: "investor_qa", ref_id: 12, url: "https://irm.example/q/12", snippet: "公司确认供货", confidence_tier: 0.8, observed_at: "2026-07-01" });
    expect(c.title).toBe("互动易确认");
    expect(c.source).toBe("互动易确认");
    expect(c.url).toBe("https://irm.example/q/12");
    expect(c.summary).toBe("公司确认供货");
    expect(c.confidence).toBe(0.8);
  });

  it("corporate_action_successor → 并购继承(040 新值渲中文非裸串)", () => {
    const c = evidenceRefToCitation({ kind: "corporate_action_successor", ref_id: 3, snippet: "并购后继承主机厂标的" });
    expect(c.title).toBe("并购继承");
    expect(c.source).toBe("并购继承");
  });

  it("有 title 用 title;未知 kind 显原文不造语义;空 ref 容错", () => {
    expect(evidenceRefToCitation({ kind: "news_cooccur", title: "北向共现 5 次" }).title).toBe("北向共现 5 次");
    expect(evidenceRefToCitation({ kind: "x_future" }).title).toBe("x_future");
    expect(evidenceRefToCitation({}).title).toBeNull();
  });
});

describe("strengthLevel · relation_strength 消费档(≥0.8 direct / ≥0.6 secondary)", () => {
  it("三档 + null 不渲", () => {
    expect(strengthLevel(0.85)).toEqual({ label: "直接", tone: "brand" });
    expect(strengthLevel(0.8)).toEqual({ label: "直接", tone: "brand" });
    expect(strengthLevel(0.65)).toEqual({ label: "间接", tone: "info" });
    expect(strengthLevel(0.4)).toEqual({ label: "弱关联", tone: "neutral" });
    expect(strengthLevel(null)).toBeNull();
  });
});
