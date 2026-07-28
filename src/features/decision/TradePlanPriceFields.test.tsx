import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TradePlanFieldErrors } from "./TradePlanPriceFields";

describe("TradePlanFieldErrors", () => {
  it("以错误态语义色呈现可访问字段文案，不借用下跌色", () => {
    render(<TradePlanFieldErrors errors={{ price: "计划价不能小于 0" }} />);

    const alert = screen.getByRole("alert", { name: "价格字段校验错误" });
    expect(alert).toHaveTextContent("计划价不能小于 0");
    expect(alert).toHaveClass("bg-error-surface", "text-bull-text");
    expect(alert).not.toHaveClass("bg-bear-surface", "text-bear-text");
  });
});
