export const THEME_STORAGE_KEY = "lingxi.theme.preference";
export const THEME_MEDIA_QUERY = "(prefers-color-scheme: dark)";

export const THEME_PREFERENCES = ["light", "dark", "system"] as const;
export type ThemePreference = (typeof THEME_PREFERENCES)[number];
export type ResolvedTheme = Exclude<ThemePreference, "system">;

type ReadableStorage = Pick<Storage, "getItem">;
type WritableStorage = Pick<Storage, "setItem">;

export function parseThemePreference(value: unknown): ThemePreference {
  return typeof value === "string" && THEME_PREFERENCES.some((item) => item === value)
    ? value as ThemePreference
    : "light";
}

export function browserThemeStorage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function readThemePreference(storage: ReadableStorage | null = browserThemeStorage()): ThemePreference {
  try {
    return parseThemePreference(storage?.getItem(THEME_STORAGE_KEY));
  } catch {
    return "light";
  }
}

export function persistThemePreference(
  value: unknown,
  storage: WritableStorage | null = browserThemeStorage(),
): ThemePreference {
  const preference = parseThemePreference(value);
  try {
    if (!storage) return "light";
    storage.setItem(THEME_STORAGE_KEY, preference);
    return preference;
  } catch {
    return "light";
  }
}

export function systemPrefersDark(): boolean {
  return themeMediaQuery()?.matches ?? false;
}

export function themeMediaQuery(): MediaQueryList | null {
  try {
    return typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia(THEME_MEDIA_QUERY)
      : null;
  } catch {
    return null;
  }
}

export function resolveTheme(preference: ThemePreference, systemDark: boolean): ResolvedTheme {
  return preference === "dark" || (preference === "system" && systemDark) ? "dark" : "light";
}

export function applyResolvedTheme(theme: ResolvedTheme, target: Document = document): void {
  target.documentElement.dataset.theme = theme;
  target.documentElement.style.colorScheme = theme;
  target.querySelector('meta[name="color-scheme"]')?.setAttribute("content", theme);
}
