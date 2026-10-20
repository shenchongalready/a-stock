import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useUIStore } from "@/state/uiStore";
import { CommandPalette } from "./CommandPalette";

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const scrollIntoViewDescriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "scrollIntoView");

beforeEach(() => {
  useUIStore.setState({ commandOpen: false });
  vi.stubGlobal("ResizeObserver", ResizeObserverStub);
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, value: vi.fn() });
});

afterEach(() => {
  useUIStore.setState({ commandOpen: false });
  if (scrollIntoViewDescriptor) Object.defineProperty(HTMLElement.prototype, "scrollIntoView", scrollIntoViewDescriptor);
  else Reflect.deleteProperty(HTMLElement.prototype, "scrollIntoView");
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("CommandPalette accessible dialog semantics", () => {
  it("通过真实 Radix 标题与描述关联，关闭并重开保持零诊断", async () => {
    const consoleWarn = vi.spyOn(console, "warn");
    const consoleError = vi.spyOn(console, "error");
    render(
      <MemoryRouter future={{ v7_relativeSplatPath: true, v7_startTransition: true }}>
        <CommandPalette />
      </MemoryRouter>,
    );

    fireEvent.keyDown(document, { key: "k", ctrlKey: true });
    const dialog = await screen.findByRole("dialog", { name: "命令面板" });
    expect(dialog).toHaveClass("shadow-elev-2");
    const titleId = dialog.getAttribute("aria-labelledby");
    const descriptionId = dialog.getAttribute("aria-describedby");
    const title = titleId ? document.getElementById(titleId) : null;
    const description = descriptionId ? document.getElementById(descriptionId) : null;

    expect(title).toHaveTextContent("命令面板");
    expect(title).toHaveClass("sr-only");
    expect(description).toHaveTextContent("输入页面名称或股票代码以跳转");
    expect(description).toHaveClass("sr-only");
    expect(dialog).toHaveAttribute("aria-labelledby", titleId);
    expect(dialog).toHaveAttribute("aria-describedby", descriptionId);
    expect(dialog).toHaveAccessibleDescription("输入页面名称或股票代码以跳转");

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "命令面板" })).not.toBeInTheDocument());

    fireEvent.keyDown(document, { key: "k", ctrlKey: true });
    const reopenedDialog = await screen.findByRole("dialog", { name: "命令面板" });
    expect(reopenedDialog).toHaveAccessibleDescription("输入页面名称或股票代码以跳转");

    expect(consoleWarn).not.toHaveBeenCalled();
    expect(consoleError).not.toHaveBeenCalled();
  });
});
