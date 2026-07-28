import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { normalizeRelatedIndustries, RelatedIndustryChips } from "./RelatedIndustryChips";

describe("RelatedIndustryChips", () => {
  it("trim、去空并按首次出现稳定去重", () => {
    expect(normalizeRelatedIndustries([" 半导体 ", "", "新能源", "半导体", "  ", "医药"])).toEqual([
      "半导体",
      "新能源",
      "医药",
    ]);
  });

  it.each([undefined, null, [], ["", "  "]])("缺失/null/空值不渲染: %s", (industries) => {
    const { container } = render(<RelatedIndustryChips industries={industries} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("最多显示前三个，+N 的 title 与可访问名称保留完整剩余标签", () => {
    const { container } = render(
      <RelatedIndustryChips industries={[" 半导体 ", "新能源", "半导体", "医药", "银行", "光伏"]} />,
    );

    expect(screen.getByRole("list", { name: "相关行业：半导体、新能源、医药、银行、光伏" })).toBeInTheDocument();
    expect(screen.getByText("半导体")).toBeInTheDocument();
    expect(screen.getByText("新能源")).toBeInTheDocument();
    expect(screen.getByText("医药")).toBeInTheDocument();
    expect(screen.queryByText("银行")).toBeNull();
    expect(screen.queryByText("光伏")).toBeNull();
    const overflow = screen.getByRole("listitem", { name: "另外 2 个相关行业：银行、光伏" });
    expect(overflow).toHaveAttribute("title", "银行、光伏");
    expect(overflow).toHaveTextContent("+2");
    expect(overflow.querySelector(".text-info")).not.toBeNull();
    expect(container.querySelector(".text-bull-text, .text-bear-text")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("超长与危险文本保持静态转义，并以 title 保留全值", () => {
    const longIndustry = `超长行业-${"甲".repeat(80)}`;
    const dangerous = '<img src=x onerror="alert(1)">';
    const { container } = render(<RelatedIndustryChips industries={[longIndustry, dangerous]} />);

    expect(screen.getByText(longIndustry)).toHaveClass("truncate");
    expect(screen.getByText(longIndustry).closest("li")).toHaveAttribute("title", longIndustry);
    expect(screen.getByText(dangerous)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[onerror]")).toBeNull();
  });
});
