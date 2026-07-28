import type { ComponentType } from "react";

export type RouteChunkKey =
  | "login"
  | "today"
  | "symbol"
  | "decision"
  | "portfolio"
  | "discover"
  | "market"
  | "lab"
  | "settings"
  | "ops"
  | "notFound";

type RouteChunkModule = { default: ComponentType };
type RouteChunkLoader = () => Promise<RouteChunkModule>;

/** router lazy 与 auth loading 预热共享同一组 import 工厂。 */
export const routeChunkLoaders = {
  login: () => import("@/pages/LoginPage"),
  today: () => import("@/pages/TodayPage"),
  symbol: () => import("@/pages/SymbolPage"),
  decision: () => import("@/pages/DecisionPage"),
  portfolio: () => import("@/pages/PortfolioPage"),
  discover: () => import("@/pages/DiscoverPage"),
  market: () => import("@/pages/MarketPage"),
  lab: () => import("@/pages/LabPage"),
  settings: () => import("@/pages/SettingsPage"),
  ops: () => import("@/pages/OpsPage"),
  notFound: () => import("@/pages/NotFoundPage"),
} satisfies Record<RouteChunkKey, RouteChunkLoader>;

const EXACT_ROUTE_CHUNKS: Readonly<Record<string, RouteChunkKey>> = {
  "/": "today",
  "/login": "login",
  "/decision": "decision",
  "/portfolio": "portfolio",
  "/discover": "discover",
  "/market": "market",
  "/lab": "lab",
  "/settings": "settings",
  "/ops": "ops",
};

/** 与 router 的 path 规则同口径；未知路径预热 NotFound。 */
export function resolveRouteChunkKey(pathname: string): RouteChunkKey {
  const path = pathname.split(/[?#]/, 1)[0]?.replace(/\/+$/, "") || "/";
  const exact = EXACT_ROUTE_CHUNKS[path];
  if (exact) return exact;
  if (/^\/s(?:\/[^/]+)?$/.test(path)) return "symbol";
  return "notFound";
}

/**
 * 每个 route chunk 只调用一次 loader；失败会清缓存，让真正挂载 lazy 时可重试。
 * 这里只执行 import，不渲染模块 default，因此不会触发页面 query/data 请求。
 */
export function createRouteChunkPreloader(loaders: Record<RouteChunkKey, RouteChunkLoader>) {
  const cache = new Map<RouteChunkKey, Promise<RouteChunkModule>>();
  return (pathname: string): Promise<RouteChunkModule> => {
    const key = resolveRouteChunkKey(pathname);
    const cached = cache.get(key);
    if (cached) return cached;
    const pending = loaders[key]().catch((error: unknown) => {
      cache.delete(key);
      throw error;
    });
    cache.set(key, pending);
    return pending;
  };
}

export const preloadRouteChunk = createRouteChunkPreloader(routeChunkLoaders);
