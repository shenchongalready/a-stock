import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { Num, priceTone } from "./Num";

describe("Num", () => {
  it("null → 破折号", () => {
    render(<Num value={null} kind="price" />);
    expect(screen.getByText("—")).toBeInTheDocument();
  });

  it("正涨幅走红(bull)+ 带正号;默认小字号 AA 文本色(F3)", () => {
    render(<Num value={1.23} kind="pct" pctMode="percent" tone="auto" />);
    const el = screen.getByText("+1.23%");
    expect(el).toHaveClass("text-bull-text");
  });

  it("负涨幅走绿(bear);默认小字号 AA 文本色(F3)", () => {
    render(<Num value={-1.23} kind="pct" pctMode="percent" tone="auto" />);
    expect(screen.getByText("-1.23%")).toHaveClass("text-bear-text");
  });

  it("sig 大字号/深底豁免 → 鲜签名色 text-bull/text-bear(F3)", () => {
    const { rerender } = render(<Num value={1.23} kind="pct" pctMode="percent" tone="auto" sig />);
    expect(screen.getByText("+1.23%")).toHaveClass("text-bull");
    rerender(<Num value={-1.23} kind="pct" pctMode="percent" tone="auto" sig />);
    expect(screen.getByText("-1.23%")).toHaveClass("text-bear");
  });

  it("0 中性不上色", () => {
    render(<Num value={0} kind="pct" pctMode="percent" tone="auto" />);
    const el = screen.getByText("0.00%");
    expect(el).not.toHaveClass("text-bull");
    expect(el).not.toHaveClass("text-bear");
  });

  it("价格千分位 + tabular-nums 不截断", () => {
    render(<Num value={1234.5} kind="price" />);
    const el = screen.getByText("1,234.50");
    expect(el).toHaveClass("tabular-nums");
    expect(el).not.toHaveClass("truncate");
  });

  it("ratio 模式换算百分比", () => {
    render(<Num value={0.0512} kind="pct" pctMode="ratio" />);
    expect(screen.getByText("+5.12%")).toBeInTheDocument();
  });

  it("现价 tone=auto 误用 → 恒红(回归:正价格被当涨)", () => {
    // 复现 bug:现价绝对正值用 auto → 恒 bull(红),即便当日下跌。priceTone 是正解。
    render(<Num value={191.2} kind="price" tone="auto" />);
    expect(screen.getByText("191.20")).toHaveClass("text-bull-text");
  });
});

describe("priceTone(现价按涨跌方向上色)", () => {
  it("涨 → bull(红)", () => expect(priceTone(2.45)).toBe("bull"));
  it("跌 → bear(绿),即便现价为正", () => expect(priceTone(-3.43)).toBe("bear"));
  it("平 → none(中性)", () => expect(priceTone(0)).toBe("none"));
  it("null/undefined/NaN → none(无方向不臆造)", () => {
    expect(priceTone(null)).toBe("none");
    expect(priceTone(undefined)).toBe("none");
    expect(priceTone(NaN)).toBe("none");
  });

  it("现价配 priceTone:下跌股现价显绿(修复验证)", () => {
    render(<Num value={191.2} kind="price" tone={priceTone(-3.43)} />);
    expect(screen.getByText("191.20")).toHaveClass("text-bear-text");
  });
});
