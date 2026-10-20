import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

type Rgba = [number, number, number, number];
const tokensCss = readFileSync(resolve(process.cwd(), "src/styles/tokens.css"), "utf8");

function declarations(selector: string) {
  const start = tokensCss.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`${selector} token block 未找到`);
  const bodyStart = tokensCss.indexOf("{", start) + 1;
  const body = tokensCss.slice(bodyStart, tokensCss.indexOf("}", bodyStart));
  return new Map(Array.from(body.matchAll(/(--[a-z0-9-]+):\s*([^;]+);/g), (match) => [match[1], match[2].trim()]));
}

const light = declarations(":root");
const dark = declarations('[data-theme="dark"]');

function color(value: string, values = dark): Rgba {
  const variable = value.match(/^var\((--[a-z0-9-]+)\)$/)?.[1];
  if (variable) return color(values.get(variable) ?? "", values);
  const hex = value.match(/^#([0-9a-f]{6})$/i)?.[1];
  if (hex) return [0, 2, 4].map((index) => Number.parseInt(hex.slice(index, index + 2), 16)).concat(1) as Rgba;
  const rgba = value.match(/^rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)$/);
  if (rgba) return [Number(rgba[1]), Number(rgba[2]), Number(rgba[3]), Number(rgba[4])];
  throw new Error(`无法解析颜色 ${value}`);
}

function composite(foreground: Rgba, background: Rgba): Rgba {
  const alpha = foreground[3];
  return [0, 1, 2].map((index) => foreground[index] * alpha + background[index] * (1 - alpha)).concat(1) as Rgba;
}

function luminance(input: Rgba) {
  const channels = input.slice(0, 3).map((value) => {
    const channel = value / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

function contrast(foregroundToken: string, backgroundToken: string, baseToken?: string) {
  const base = color(dark.get(baseToken ?? backgroundToken) ?? "");
  const background = composite(color(dark.get(backgroundToken) ?? ""), base);
  const foreground = composite(color(dark.get(foregroundToken) ?? ""), background);
  const [high, low] = [luminance(foreground), luminance(background)].sort((a, b) => b - a);
  return (high + 0.05) / (low + 0.05);
}

describe("dark semantic token contrast", () => {
  it.each([
    ["light", light],
    ["dark", dark],
  ] as const)("%s focus elevation 只使用中性色阴影", (_, values) => {
    const focus = values.get("--elev-focus") ?? "";
    const colors = Array.from(focus.matchAll(/rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,/g));
    expect(colors.length).toBeGreaterThan(0);
    expect(focus).not.toMatch(/#[0-9a-f]{3,8}|var\(--brand/i);
    expect(colors.every((match) => match[1] === match[2] && match[2] === match[3])).toBe(true);
  });

  it("所有浅色颜色 token 都有显式暗色映射", () => {
    const colorTokens = Array.from(light).filter(([, value]) => /^(#|rgb|var\()/.test(value)).map(([name]) => name);
    expect(colorTokens.filter((name) => !dark.has(name))).toEqual([]);
  });

  const textCases: Array<[string, string, string?]> = [
    ["--text-primary", "--bg-page"], ["--text-primary", "--bg-card"],
    ["--text-secondary", "--bg-page"], ["--text-secondary", "--bg-card"],
    ["--text-meta", "--bg-page"], ["--text-meta", "--bg-sunken"],
    ["--brand", "--bg-page"], ["--brand", "--bg-card"],
    ["--bull-text", "--surface-bull", "--bg-card"],
    ["--bear-text", "--surface-bear", "--bg-card"],
    ["--info", "--bg-sunken"], ["--warn", "--surface-warn", "--bg-card"],
  ];

  it.each(textCases)("%s on %s 小字对比度 ≥4.5", (foreground, background, base) => {
    expect(contrast(foreground, background, base)).toBeGreaterThanOrEqual(4.5);
  });

  const lifecycleTokens = [
    "--badge-lifecycle-candidate", "--badge-lifecycle-verifying", "--badge-lifecycle-verified",
    "--badge-lifecycle-decided", "--badge-lifecycle-holding", "--badge-lifecycle-archived",
  ];

  it.each(lifecycleTokens.flatMap((token) => [[token, "--bg-sunken"], [token, "--bg-dark-hover"]]))(
    "%s on %s 生命周期小字对比度 ≥4.5",
    (foreground, background) => expect(contrast(foreground, background)).toBeGreaterThanOrEqual(4.5),
  );

  it.each(["--bg-sunken", "--bg-card", "--bg-dark-hover"])(
    "archived 在 %s 上保持弱于 candidate",
    (background) => expect(contrast("--badge-lifecycle-archived", background))
      .toBeLessThan(contrast("--badge-lifecycle-candidate", background)),
  );

  it.each([
    ["--border-card", "--bg-card"], ["--border-hairline", "--bg-sunken"],
    ["--chart-grid", "--bg-card"], ["--chart-axis", "--bg-card"],
    ["--bull", "--bg-card"], ["--bear", "--bg-card"], ["--skeleton", "--bg-page"],
  ])("%s on %s 图形/边界对比度 ≥3", (foreground, background) => {
    expect(contrast(foreground, background)).toBeGreaterThanOrEqual(3);
  });
});
