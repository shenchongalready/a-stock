import { describe, expect, it } from "vitest";
import { pctileTone, valuationBadgeTone, valuationTone } from "./valuationTone";

const FORBIDDEN = ["bull", "bear", "auto"];

describe("valuationTone", () => {
  it.each([
    ["偏贵", "warn"], ["高估", "warn"], ["overvalued", "warn"],
    ["低估", "info"], ["便宜", "info"], ["undervalued", "info"],
    ["合理", "none"], ["unknown", "none"], [null, "none"], [undefined, "none"],
  ] as const)("%s → %s", (value, tone) => {
    expect(valuationTone(value)).toBe(tone);
    expect(FORBIDDEN).not.toContain(valuationTone(value));
    expect(FORBIDDEN).not.toContain(valuationBadgeTone(value));
  });
});

describe("pctileTone", () => {
  it.each([
    [0, "info"], [40, "info"], [41, "none"], [59, "none"],
    [60, "warn"], [100, "warn"], [null, "none"], [undefined, "none"],
  ] as const)("%s → %s", (value, tone) => {
    expect(pctileTone(value)).toBe(tone);
    expect(FORBIDDEN).not.toContain(pctileTone(value));
  });
});
