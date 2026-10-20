import indexHtml from "../../index.html?raw";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { parseThemePreference, resolveTheme, THEME_MEDIA_QUERY, THEME_STORAGE_KEY } from "./themeModel";

const bootstrapSource = indexHtml.match(/<script id="theme-bootstrap">([\s\S]*?)<\/script>/)?.[1];
if (!bootstrapSource) throw new Error("theme bootstrap 未找到");
const runBootstrap = () => Function("document", "localStorage", "matchMedia", bootstrapSource)(
  document,
  globalThis.localStorage,
  window.matchMedia,
);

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

describe("pre-React theme bootstrap", () => {
  beforeEach(() => {
    vi.stubGlobal("localStorage", memoryStorage());
    document.head.innerHTML = '<meta name="color-scheme" content="light">';
    document.documentElement.dataset.theme = "light";
    document.documentElement.style.colorScheme = "light";
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it.each([
    [null, false],
    ["light", true],
    ["dark", false],
    ["system", false],
    ["system", true],
    ["sepia", true],
  ])("stored=%p/systemDark=%s 与运行态解析严格同义", (stored, systemDark) => {
    if (stored !== null) globalThis.localStorage.setItem(THEME_STORAGE_KEY, stored);
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: systemDark })));
    runBootstrap();
    const expected = resolveTheme(parseThemePreference(stored), systemDark);
    expect(document.documentElement.dataset.theme).toBe(expected);
    expect(document.documentElement.style.colorScheme).toBe(expected);
    expect(document.querySelector('meta[name="color-scheme"]')).toHaveAttribute("content", expected);
  });

  it("bootstrap 锚与运行态 key/query 相同，storage denied 安全回浅色", () => {
    expect(bootstrapSource).toContain(THEME_STORAGE_KEY);
    expect(bootstrapSource).toContain(THEME_MEDIA_QUERY);
    vi.spyOn(globalThis.localStorage, "getItem").mockImplementation(() => { throw new DOMException("denied"); });
    vi.stubGlobal("matchMedia", vi.fn(() => ({ matches: true })));
    runBootstrap();
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(document.documentElement.style.colorScheme).toBe("light");
  });
});
