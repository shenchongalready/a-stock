import { create } from "zustand";
import {
  persistThemePreference,
  readThemePreference,
  resolveTheme,
  systemPrefersDark,
  type ResolvedTheme,
  type ThemePreference,
} from "@/app/themeModel";

export type Theme = ThemePreference;

/**
 * 客户端 UI 态单一真相(Zustand)。
 * P0:主题 + ⌘K 命令面板开合。P1 再加选中账户/组合/标的上下文(并与 URL 同步)。
 * 用 selector 订阅(useUIStore(s => s.x)),避免全树重渲。
 */
interface UIState {
  theme: Theme;
  resolvedTheme: ResolvedTheme;
  setTheme: (theme: Theme) => void;
  syncTheme: (value: unknown) => void;
  syncSystemTheme: (dark: boolean) => void;

  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;
  toggleCommand: () => void;
}

const initialTheme = readThemePreference();

export const useUIStore = create<UIState>((set) => ({
  theme: initialTheme,
  resolvedTheme: resolveTheme(initialTheme, systemPrefersDark()),
  setTheme: (value) => {
    const theme = persistThemePreference(value);
    set({ theme, resolvedTheme: resolveTheme(theme, systemPrefersDark()) });
  },
  syncTheme: (value) => {
    const theme = readThemePreference({ getItem: () => typeof value === "string" ? value : null });
    set({ theme, resolvedTheme: resolveTheme(theme, systemPrefersDark()) });
  },
  syncSystemTheme: (dark) => set((state) => state.theme === "system"
    ? { resolvedTheme: resolveTheme("system", dark) }
    : state),

  commandOpen: false,
  setCommandOpen: (commandOpen) => set({ commandOpen }),
  toggleCommand: () => set((state) => ({ commandOpen: !state.commandOpen })),
}));
