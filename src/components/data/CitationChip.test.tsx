import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CitationChip } from "./CitationChip";

describe("CitationChip · 定位/安全外链/静态三态", () => {
  it("onLocate 优先渲 button，并回传精确 citation", () => {
    const citation = { id: 7, title: "定位证据", url: "https://source.example/7" };
    const onLocate = vi.fn();
    render(<CitationChip citation={citation} onLocate={onLocate} />);

    expect(screen.queryByRole("link")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "定位证据" }));
    expect(onLocate).toHaveBeenCalledOnce();
    expect(onLocate).toHaveBeenCalledWith(citation);
  });

  it("无 locator 且 URL 安全时渲精确新窗口 anchor", () => {
    render(<CitationChip citation={{ title: "来源原文", url: "https://source.example/report/9" }} />);
    const link = screen.getByRole("link", { name: "来源原文" });

    expect(link).toHaveAttribute("href", "https://source.example/report/9");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it.each([undefined, "javascript:alert(1)"])("无 URL 或坏 URL 时为静态 chip: %s", (url) => {
    render(<CitationChip citation={{ title: "静态证据", url }} />);
    const text = screen.getByText("静态证据");

    expect(text.closest("a")).toBeNull();
    expect(text.closest("button")).toBeNull();
  });
});
