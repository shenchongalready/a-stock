import { useEffect, useLayoutEffect, type ReactNode } from "react";
import { useUIStore } from "@/state/uiStore";
import { applyResolvedTheme, themeMediaQuery, THEME_STORAGE_KEY } from "./themeModel";

/** 三态主题协调器：DOM 投影、跨标签收敛，以及 system 模式唯一 media listener。 */
export function ThemeProvider({ children }: { children: ReactNode }) {
  const preference = useUIStore((state) => state.theme);
  const resolved = useUIStore((state) => state.resolvedTheme);
  const syncTheme = useUIStore((state) => state.syncTheme);
  const syncSystemTheme = useUIStore((state) => state.syncSystemTheme);

  useLayoutEffect(() => applyResolvedTheme(resolved), [resolved]);

  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key === THEME_STORAGE_KEY || event.key === null) syncTheme(event.newValue);
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [syncTheme]);

  useEffect(() => {
    if (preference !== "system") return;
    const media = themeMediaQuery();
    if (!media) {
      syncSystemTheme(false);
      return;
    }
    const onChange = (event: MediaQueryListEvent) => syncSystemTheme(event.matches);
    syncSystemTheme(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, [preference, syncSystemTheme]);

  return <>{children}</>;
}
