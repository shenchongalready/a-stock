import { StrictMode, type ReactNode } from "react";
import { act, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { useUIStore } from "@/state/uiStore";
import { ThemeToaster } from "./providers";
import { ThemeProvider } from "./theme";
import { THEME_MEDIA_QUERY, THEME_STORAGE_KEY } from "./themeModel";

function memoryStorage(): Storage {
  const values = new Map<string, string>();
  return {
    get length() { return values.size; },
    clear: () => values.clear(),
    getItem: (key) => values.get(key) ?? null,
    key: (index) => [...values.keys()][index] ?? null,
    removeItem: (key) => { values.delete(key); },
    setItem: (key, value) => { values.set(key, value); },
  };
}

function installMedia(initial = false) {
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const media = {
    matches: initial, media: THEME_MEDIA_QUERY, onchange: null,
    addEventListener: vi.fn((_type: string, listener: (event: MediaQueryListEvent) => void) => listeners.add(listener)),
    removeEventListener: vi.fn((_type: string, listener: (event: MediaQueryListEvent) => void) => listeners.delete(listener)),
    addListener: vi.fn(), removeListener: vi.fn(), dispatchEvent: vi.fn(),
  } as unknown as MediaQueryList;
  vi.stubGlobal("matchMedia", vi.fn(() => media));
  return {
    active: () => listeners.size,
    emit(matches: boolean) {
      Object.defineProperty(media, "matches", { configurable: true, value: matches });
      listeners.forEach((listener) => listener({ matches, media: THEME_MEDIA_QUERY } as MediaQueryListEvent));
    },
  };
}

function installStorageProbe() {
  const active = new Set<EventListenerOrEventListenerObject>();
  const add = window.addEventListener.bind(window);
  const remove = window.removeEventListener.bind(window);
  vi.spyOn(window, "addEventListener").mockImplementation((type, listener, options) => {
    if (type === "storage") active.add(listener);
    add(type, listener, options);
  });
  vi.spyOn(window, "removeEventListener").mockImplementation((type, listener, options) => {
    if (type === "storage") active.delete(listener);
    remove(type, listener, options);
  });
  return () => active.size;
}

function Shell({ children }: { children?: ReactNode }) {
  return <ThemeProvider>{children ?? <span>theme</span>}</ThemeProvider>;
}

describe("ThemeProvider lifecycle", () => {
  beforeEach(() => {
    vi.stubGlobal("localStorage", memoryStorage());
    useUIStore.setState({ theme: "light", resolvedTheme: "light" });
  });
  afterEach(() => {
    toast.dismiss();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("StrictMode、切换和卸载保持单一 listener；非 system media=0、无轮询", () => {
    const media = installMedia(false);
    const storageActive = installStorageProbe();
    const interval = vi.spyOn(window, "setInterval");
    act(() => useUIStore.getState().setTheme("system"));
    const view = render(<StrictMode><Shell /></StrictMode>);
    expect(storageActive()).toBe(1);
    expect(media.active()).toBe(1);
    expect(interval).not.toHaveBeenCalled();

    act(() => media.emit(true));
    expect(document.documentElement.dataset.theme).toBe("dark");
    act(() => useUIStore.getState().setTheme("dark"));
    expect(media.active()).toBe(0);
    expect(storageActive()).toBe(1);
    act(() => useUIStore.getState().setTheme("light"));
    expect(media.active()).toBe(0);
    view.unmount();
    expect(storageActive()).toBe(0);
    expect(media.active()).toBe(0);
  });

  it("跨标签偏好、坏值与 system 变化即时收敛", () => {
    const media = installMedia(false);
    const view = render(<Shell />);
    act(() => window.dispatchEvent(new StorageEvent("storage", { key: THEME_STORAGE_KEY, newValue: "dark" })));
    expect(useUIStore.getState()).toMatchObject({ theme: "dark", resolvedTheme: "dark" });
    act(() => window.dispatchEvent(new StorageEvent("storage", { key: THEME_STORAGE_KEY, newValue: "system" })));
    expect(media.active()).toBe(1);
    act(() => media.emit(true));
    expect(useUIStore.getState().resolvedTheme).toBe("dark");
    act(() => window.dispatchEvent(new StorageEvent("storage", { key: THEME_STORAGE_KEY, newValue: "sepia" })));
    expect(useUIStore.getState()).toMatchObject({ theme: "light", resolvedTheme: "light" });
    expect(media.active()).toBe(0);
    view.unmount();
  });

  it("真实 Toaster 跟随 resolved theme 且卸载回收 portal", async () => {
    installMedia(false);
    act(() => useUIStore.getState().setTheme("dark"));
    const before = document.querySelectorAll("[data-sonner-toaster]").length;
    const view = render(<Shell><ThemeToaster /></Shell>);
    let toastId: string | number = "";
    act(() => { toastId = toast.info("theme-test", { duration: Infinity }); });
    await waitFor(() => expect(document.querySelector("[data-sonner-toaster]")).toHaveAttribute("data-sonner-theme", "dark"));
    act(() => useUIStore.getState().setTheme("light"));
    await waitFor(() => expect(document.querySelector("[data-sonner-toaster]")).toHaveAttribute("data-sonner-theme", "light"));
    view.unmount();
    expect(document.querySelectorAll("[data-sonner-toaster]")).toHaveLength(before);
    toast.dismiss(toastId);
  });
});
