import { describe, it, expect, vi } from "vitest";
import { z } from "zod";
import { getParseDiagnostic, parseListEnvelope, parseOr, parseStrict } from "./common";

const item = z.object({ id: z.number() });

describe("parseListEnvelope", () => {
  it("数组直返", () => {
    const result = parseListEnvelope([{ id: 1 }, { id: 2 }], item);
    expect(result).toEqual([{ id: 1 }, { id: 2 }]);
    expect(getParseDiagnostic(result)).toEqual({ kind: "list", inputCount: 2, retainedCount: 2, droppedCount: 0 });
  });
  it("rows / items / data 信封", () => {
    expect(parseListEnvelope({ rows: [{ id: 1 }] }, item)).toEqual([{ id: 1 }]);
    expect(parseListEnvelope({ items: [{ id: 2 }] }, item)).toEqual([{ id: 2 }]);
    expect(parseListEnvelope({ data: [{ id: 3 }] }, item)).toEqual([{ id: 3 }]);
  });
  it.each([
    [],
    { rows: [] },
    { items: [] },
    { data: [] },
    { rows: null },
    { items: null },
    { data: null },
  ])("真实空列表不标格式异常 %#", (payload) => {
    const result = parseListEnvelope(payload, item);
    expect(result).toEqual([]);
    expect(getParseDiagnostic(result)).toEqual({ kind: "list", inputCount: 0, retainedCount: 0, droppedCount: 0 });
  });
  it("逐项容错:跳过坏项", () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const result = parseListEnvelope([{ id: 1 }, { id: "RAW_SQL_TOKEN" }, { id: 2 }], item);
    expect(result).toEqual([{ id: 1 }, { id: 2 }]);
    expect(getParseDiagnostic(result)).toEqual({ kind: "list", inputCount: 3, retainedCount: 2, droppedCount: 1 });
    expect(Object.keys(result)).toEqual(["0", "1"]);
    expect(JSON.stringify(result)).toBe('[{"id":1},{"id":2}]');
    expect(JSON.stringify(result)).not.toContain("RAW_SQL_TOKEN");
  });
  it("零项与全部坏项保留真实计数", () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const empty = parseListEnvelope([], item);
    const dropped = parseListEnvelope([{ id: "bad-1" }, { id: false }], item);
    expect(getParseDiagnostic(empty)).toEqual({ kind: "list", inputCount: 0, retainedCount: 0, droppedCount: 0 });
    expect(getParseDiagnostic(dropped)).toEqual({ kind: "list", inputCount: 2, retainedCount: 0, droppedCount: 2 });
  });
  it.each([null, 17, "bad", { foo: 1 }, { rows: "RAW_INVALID_ENVELOPE" }])(
    "坏列表信封绑定安全回退诊断 %p",
    (payload) => {
      const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
      const result = parseListEnvelope(payload, item);
      expect(result).toEqual([]);
      expect(result).not.toBe(payload);
      expect(getParseDiagnostic(result)).toEqual({ kind: "fallback" });
      expect(Object.keys(result)).toEqual([]);
      expect(JSON.stringify(result)).toBe("[]");
      expect(warn.mock.calls.flat().join(" ")).not.toContain("RAW_INVALID_ENVELOPE");
    },
  );
});

describe("parseOr diagnostics", () => {
  const schema = z.object({ items: z.array(item) });

  it("回退绑定本次结果且不污染共享 fallback 或后续成功响应", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const fallback = { items: [] };
    const failed = parseOr(schema, { items: [{ id: "RAW_PATH_TOKEN" }] }, fallback);
    const succeeded = parseOr(schema, { items: [{ id: 7 }] }, fallback);

    expect(failed).not.toBe(fallback);
    expect(failed).toEqual(fallback);
    expect(getParseDiagnostic(failed)).toEqual({ kind: "fallback" });
    expect(getParseDiagnostic(fallback)).toBeUndefined();
    expect(getParseDiagnostic(succeeded)).toBeUndefined();
    expect(Object.keys(failed)).toEqual(["items"]);
    expect(JSON.stringify(failed)).toBe('{"items":[]}');
    expect(warn.mock.calls.flat().join(" ")).not.toContain("RAW_PATH_TOKEN");
  });
});

describe("parseStrict", () => {
  it("成功返回数据", () => {
    expect(parseStrict(item, { id: 5 })).toEqual({ id: 5 });
  });
  it("失败抛错(→ 错误态)", () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    expect(() => parseStrict(item, { id: "x" })).toThrow();
  });
});
