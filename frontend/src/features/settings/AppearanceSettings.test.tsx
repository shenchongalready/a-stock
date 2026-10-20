import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ThemeProvider } from "@/app/theme";
import { THEME_MEDIA_QUERY, THEME_STORAGE_KEY } from "@/app/themeModel";
import { useUIStore } from "@/state/uiStore";
import { AppearanceSettings } from "./AppearanceSettings";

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

function installMedia() {
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const media = {
    matches: false, media: THEME_MEDIA_QUERY, onchange: null,
    addEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => listeners.add(listener),
    removeEventListener: (_type: string, listener: (event: MediaQueryListEvent) => void) => listeners.delete(listener),
    addListener: vi.fn(), removeListener: vi.fn(), dispatchEvent: vi.fn(),
  } as unknown as MediaQueryList;
  vi.stubGlobal("matchMedia", vi.fn(() => media));
  return (matches: boolean) => {
    Object.defineProperty(media, "matches", { configurable: true, value: matches });
    listeners.forEach((listener) => listener({ matches, media: THEME_MEDIA_QUERY } as MediaQueryListEvent));
  };
}

describe("AppearanceSettings", () => {
  beforeEach(() => {
    vi.stubGlobal("localStorage", memoryStorage());
    useUIStore.setState({ theme: "light", resolvedTheme: "light" });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("三态 native radio 可达，立即生效且不产生业务请求", () => {
    const emitMedia = installMedia();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<ThemeProvider><AppearanceSettings /></ThemeProvider>);
    expect(screen.getByRole("group", { name: "外观主题" })).toBeInTheDocument();
    const light = screen.getByRole("radio", { name: "浅色" });
    const dark = screen.getByRole("radio", { name: "深色" });
    const system = screen.getByRole("radio", { name: "跟随系统" });
    expect(light).toBeChecked();
    expect([light, dark, system].map((radio) => radio.getAttribute("name"))).toEqual([
      "theme-preference", "theme-preference", "theme-preference",
    ]);

    fireEvent.click(dark);
    expect(dark).toBeChecked();
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(globalThis.localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
    fireEvent.click(system);
    expect(system).toBeChecked();
    act(() => emitMedia(true));
    expect(document.documentElement.dataset.theme).toBe("dark");
    act(() => emitMedia(false));
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("storage 写入被拒时安全保持浅色", () => {
    installMedia();
    vi.spyOn(globalThis.localStorage, "setItem").mockImplementation(() => { throw new DOMException("denied"); });
    render(<ThemeProvider><AppearanceSettings /></ThemeProvider>);
    fireEvent.click(screen.getByRole("radio", { name: "深色" }));
    expect(screen.getByRole("radio", { name: "浅色" })).toBeChecked();
    expect(document.documentElement.dataset.theme).toBe("light");
  });
});
