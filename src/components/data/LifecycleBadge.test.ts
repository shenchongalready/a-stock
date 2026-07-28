import { describe, it, expect } from "vitest";
import { stageBadgeProps, LIFECYCLE_STAGES } from "./LifecycleBadge";

describe("stageBadgeProps · 生命周期 stage → token 映射(FE-4 D-8)", () => {
  it("6 态各映射对应 lifecycle token 类与中文标签", () => {
    expect(stageBadgeProps("CANDIDATE")).toEqual({ label: "候选", dot: "bg-lifecycle-candidate", text: "text-lifecycle-candidate" });
    expect(stageBadgeProps("VERIFYING")).toEqual({ label: "验证中", dot: "bg-lifecycle-verifying", text: "text-lifecycle-verifying" });
    expect(stageBadgeProps("VERIFIED")).toEqual({ label: "已验证", dot: "bg-lifecycle-verified", text: "text-lifecycle-verified" });
    expect(stageBadgeProps("DECIDED")).toEqual({ label: "已决策", dot: "bg-lifecycle-decided", text: "text-lifecycle-decided" });
    expect(stageBadgeProps("HOLDING")).toEqual({ label: "持仓", dot: "bg-lifecycle-holding", text: "text-lifecycle-holding" });
    expect(stageBadgeProps("ARCHIVED")).toEqual({ label: "已归档", dot: "bg-lifecycle-archived", text: "text-lifecycle-archived" });
  });

  it("大小写/首尾空白容错(服务端 stage 大写为准,防御小写)", () => {
    expect(stageBadgeProps("candidate")?.label).toBe("候选");
    expect(stageBadgeProps(" Verified ")?.label).toBe("已验证");
  });

  it("未知/空 stage → null(调用方不渲,不给未知状态编颜色)", () => {
    expect(stageBadgeProps("UNKNOWN_STAGE")).toBeNull();
    expect(stageBadgeProps("")).toBeNull();
    expect(stageBadgeProps(null)).toBeNull();
    expect(stageBadgeProps(undefined)).toBeNull();
  });

  it("LIFECYCLE_STAGES 全集 6 态且每个都有映射(防新增枚举漏配)", () => {
    expect(LIFECYCLE_STAGES).toHaveLength(6);
    for (const s of LIFECYCLE_STAGES) expect(stageBadgeProps(s)).not.toBeNull();
  });
});
