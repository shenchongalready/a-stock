import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { StageNav } from "./StageNav";

describe("StageNav single-line anchors", () => {
  it("keeps text anchors, separators and scroll ownership without card tiles", () => {
    const target = document.createElement("section");
    target.id = "sec-a";
    target.scrollIntoView = vi.fn();
    document.body.append(target);
    const { container } = render(
      <StageNav stages={[
        { id: "sec-a", no: "①", main: "决策卡", sub: "立计划" },
        { id: "sec-b", no: "②", main: "决策日志", sub: "复盘" },
      ]} />,
    );

    const nav = screen.getByRole("navigation", { name: "页面区块" });
    expect(nav).toHaveClass("border-b");
    expect(container.querySelector("section")).toBeNull();
    expect(screen.getAllByText("·")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "① 决策卡 立计划" }));
    expect(target.scrollIntoView).toHaveBeenCalledOnce();
    target.remove();
  });
});
