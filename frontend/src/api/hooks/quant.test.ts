import { describe, it, expect } from "vitest";
import { isBenchTimedOut, MAX_POLLS } from "./quant";

/**
 * FE-FIX-004 回归:IC 轮询「读取失败」瞬时误报。
 * 根因=旧 timedOut 用 `fetchStatus==="idle"`,两次轮询 2s 间隙就 idle → running 期间误判超时 → isError 闪红。
 * 修=真超时用 `dataUpdateCount >= MAX_POLLS`。
 */
describe("isBenchTimedOut · FE-FIX-004 轮询超时判定", () => {
  it("running(非终态)+ 轮询间隙(polls < MAX_POLLS)→ 未超时(应显 loading·非 error)", () => {
    expect(isBenchTimedOut("running", 1)).toBe(false);
    expect(isBenchTimedOut("running", 44)).toBe(false);
    expect(isBenchTimedOut("queued", 0)).toBe(false);
  });

  it("非终态 + 轮询达上限(polls >= MAX_POLLS)→ 真超时", () => {
    expect(isBenchTimedOut("running", MAX_POLLS)).toBe(true);
    expect(isBenchTimedOut("running", MAX_POLLS + 3)).toBe(true);
  });

  it("终态(succeeded/failed/…)即便 polls 达上限也不算超时", () => {
    expect(isBenchTimedOut("succeeded", MAX_POLLS)).toBe(false);
    expect(isBenchTimedOut("success", MAX_POLLS + 10)).toBe(false);
    expect(isBenchTimedOut("failed", MAX_POLLS)).toBe(false);
    expect(isBenchTimedOut("cancelled", MAX_POLLS)).toBe(false);
  });

  it("大小写不敏感 + 空状态容错", () => {
    expect(isBenchTimedOut("SUCCEEDED", MAX_POLLS)).toBe(false);
    expect(isBenchTimedOut("", 1)).toBe(false); // 空状态 + 少轮询 → 未超时
    expect(isBenchTimedOut("", MAX_POLLS)).toBe(true); // 空状态非终态 + 达上限 → 超时
  });
});
