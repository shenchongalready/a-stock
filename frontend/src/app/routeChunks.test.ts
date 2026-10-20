import { describe, expect, it, vi } from "vitest";
import {
  createRouteChunkPreloader,
  resolveRouteChunkKey,
  routeChunkLoaders,
  type RouteChunkKey,
} from "./routeChunks";

describe("route chunk path 映射", () => {
  it.each<[string, RouteChunkKey]>([
    ["/", "today"],
    ["/login", "login"],
    ["/s", "symbol"],
    ["/s/600519.SH", "symbol"],
    ["/decision", "decision"],
    ["/portfolio/", "portfolio"],
    ["/discover?tab=pool", "discover"],
    ["/market", "market"],
    ["/lab", "lab"],
    ["/settings", "settings"],
    ["/ops", "ops"],
    ["/s/600519.SH/extra", "notFound"],
    ["/unknown", "notFound"],
  ])("%s → %s", (pathname, expected) => {
    expect(resolveRouteChunkKey(pathname)).toBe(expected);
  });
});

describe("route chunk 预取", () => {
  it("同一 chunk 多路径/多次预取只调用一次 loader，且不渲染页面 default", async () => {
    const renderPage = vi.fn();
    const symbolLoader = vi.fn(async () => ({
      default: function SymbolPageForTest() {
        renderPage();
        return null;
      },
    }));
    const preload = createRouteChunkPreloader({ ...routeChunkLoaders, symbol: symbolLoader });

    const first = preload("/s");
    const second = preload("/s/600519.SH");

    expect(second).toBe(first);
    await Promise.all([first, second]);
    expect(symbolLoader).toHaveBeenCalledTimes(1);
    expect(renderPage).not.toHaveBeenCalled();
  });
});
