import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { chainMappingsFixture } from "@/api/msw/symbol-fixtures";
import type { ChainMappingItem } from "@/api/schemas/mapping";
import { MappingRow } from "./ChainMappingBlock";

describe("MappingRow · 验证可信度诚实呈现", () => {
  it("n<5 标样本不足低置信且不渲 t 值", () => {
    render(<ul><MappingRow m={chainMappingsFixture.items[2] as ChainMappingItem} /></ul>);
    expect(screen.getByText("样本不足 · 低置信")).toHaveClass("text-warn");
    expect(screen.queryByText("t 值")).not.toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
  });

  it("n>=5 保留后端投影 t，未投影 verdict 时不自算结论", () => {
    render(<ul><MappingRow m={chainMappingsFixture.items[0] as ChainMappingItem} /></ul>);
    expect(screen.getByText("t 值")).toBeInTheDocument();
    expect(screen.queryByText(/显著|已验证|降级/)).not.toBeInTheDocument();
  });

  it("安全引用由 CitationChip 直接渲 anchor，缺 URL 静态且不再手写 window.open", () => {
    const open = vi.spyOn(window, "open");
    render(<ul><MappingRow m={chainMappingsFixture.items[0] as ChainMappingItem} /></ul>);

    const link = screen.getByRole("link", { name: "互动易确认" });
    expect(link).toHaveAttribute("href", "https://irm.example/q/9001");
    expect(screen.getByText("公告提及").closest("a")).toBeNull();
    fireEvent.click(link);
    expect(open).not.toHaveBeenCalled();
    open.mockRestore();
  });
});
