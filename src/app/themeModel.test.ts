import { describe, expect, it, vi } from "vitest";
import {
  applyResolvedTheme,
  parseThemePreference,
  persistThemePreference,
  readThemePreference,
  resolveTheme,
  systemPrefersDark,
  THEME_STORAGE_KEY,
} from "./themeModel";

describe("theme model", () => {
  it.each([
    ["light", "light"],
    ["dark", "dark"],
    ["system", "system"],
    [null, "light"],
    ["", "light"],
    ["sepia", "light"],
    [true, "light"],
  ])("allowlist 解析 %p → %s", (value, expected) => {
    expect(parseThemePreference(value)).toBe(expected);
  });

  it("storage 读取、写入异常与非法写入都 fail closed 到浅色", () => {
    const deniedRead = { getItem: vi.fn(() => { throw new DOMException("denied"); }) };
    const deniedWrite = { setItem: vi.fn(() => { throw new DOMException("denied"); }) };
    expect(readThemePreference(deniedRead)).toBe("light");
    expect(persistThemePreference("dark", deniedWrite)).toBe("light");

    const storage = { setItem: vi.fn() };
    expect(persistThemePreference("sepia", storage)).toBe("light");
    expect(storage.setItem).toHaveBeenCalledWith(THEME_STORAGE_KEY, "light");
  });

  it("system 只按媒体状态解析，DOM 同步 data-theme/color-scheme", () => {
    expect(resolveTheme("system", false)).toBe("light");
    expect(resolveTheme("system", true)).toBe("dark");
    document.head.innerHTML = '<meta name="color-scheme" content="light">';
    applyResolvedTheme("dark");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(document.documentElement.style.colorScheme).toBe("dark");
    expect(document.querySelector('meta[name="color-scheme"]')).toHaveAttribute("content", "dark");
  });

  it("matchMedia 缺失或异常时 system 安全解析为浅色", () => {
    vi.stubGlobal("matchMedia", undefined);
    expect(systemPrefersDark()).toBe(false);
    vi.stubGlobal("matchMedia", vi.fn(() => { throw new DOMException("blocked"); }));
    expect(systemPrefersDark()).toBe(false);
    vi.unstubAllGlobals();
  });
});
