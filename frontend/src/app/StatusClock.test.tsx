import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StatusClock } from "./AppShell";

interface MutableMedia extends MediaQueryList {
  setMatches(value: boolean): void;
  listenerCount(): number;
}

function installMedia(initial: boolean): MutableMedia {
  let matches = initial;
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const media = {
    media: "(min-width: 768px)",
    onchange: null,
    get matches() { return matches; },
    addEventListener: (_type: string, listener: EventListenerOrEventListenerObject) => listeners.add(listener as (event: MediaQueryListEvent) => void),
    removeEventListener: (_type: string, listener: EventListenerOrEventListenerObject) => listeners.delete(listener as (event: MediaQueryListEvent) => void),
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => true,
    setMatches(value: boolean) {
      matches = value;
      listeners.forEach((listener) => listener({ matches, media: this.media } as MediaQueryListEvent));
    },
    listenerCount: () => listeners.size,
  } as MutableMedia;
  vi.stubGlobal("matchMedia", vi.fn(() => media));
  return media;
}

function setVisibility(state: DocumentVisibilityState) {
  Object.defineProperty(document, "visibilityState", { configurable: true, value: state });
  document.dispatchEvent(new Event("visibilitychange"));
}

describe("StatusClock 响应式生命周期", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-07-20T14:59:58+08:00"));
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("可见桌面只有一个 1Hz interval，隐藏后为 0，恢复立即校时", () => {
    installMedia(true);
    const { unmount } = render(<StatusClock />);
    expect(vi.getTimerCount()).toBe(1);
    expect(screen.getByText("交易中")).toBeInTheDocument();

    act(() => setVisibility("hidden"));
    expect(vi.getTimerCount()).toBe(0);
    expect(screen.queryByText("交易中")).toBeNull();
    vi.setSystemTime(new Date("2026-07-20T15:05:00+08:00"));
    act(() => setVisibility("visible"));
    expect(vi.getTimerCount()).toBe(1);
    expect(screen.getByText("已收盘")).toBeInTheDocument();
    expect(screen.getByText("15:05:00")).toBeInTheDocument();
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("390px 全程不挂 interval；切到桌面才启动，切回立即清理", () => {
    const media = installMedia(false);
    render(<StatusClock />);
    expect(vi.getTimerCount()).toBe(0);
    expect(screen.queryByText("交易中")).toBeNull();
    act(() => vi.advanceTimersByTime(60 * 60_000));
    expect(screen.queryByText("交易中")).toBeNull();
    act(() => media.setMatches(true));
    expect(vi.getTimerCount()).toBe(1);
    act(() => media.setMatches(false));
    expect(vi.getTimerCount()).toBe(0);
  });

  it("50 次挂卸后 interval 回到 0", () => {
    const media = installMedia(true);
    for (let index = 0; index < 50; index += 1) {
      const view = render(<StatusClock />);
      expect(vi.getTimerCount()).toBe(1);
      view.unmount();
      expect(vi.getTimerCount()).toBe(0);
      expect(media.listenerCount()).toBe(0);
    }
  });
});
