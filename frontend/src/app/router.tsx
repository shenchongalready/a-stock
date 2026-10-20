import { lazy, Suspense, type ReactNode } from "react";
import { createBrowserRouter, RouterProvider } from "react-router-dom";
import { AppShell } from "./AppShell";
import { RequireAuth, GuestOnly } from "./auth";
import { RouteFallback } from "./RouteFallback";
import { routeChunkLoaders } from "./routeChunks";

export { routeChunkLoaders, preloadRouteChunk } from "./routeChunks";

// 8 页 + login lazy code-split。受保护路由套 RequireAuth;login 套 GuestOnly。
const LoginPage = lazy(routeChunkLoaders.login);
const TodayPage = lazy(routeChunkLoaders.today);
const SymbolPage = lazy(routeChunkLoaders.symbol);
const DecisionPage = lazy(routeChunkLoaders.decision);
const PortfolioPage = lazy(routeChunkLoaders.portfolio);
const DiscoverPage = lazy(routeChunkLoaders.discover);
const MarketPage = lazy(routeChunkLoaders.market);
const LabPage = lazy(routeChunkLoaders.lab);
const SettingsPage = lazy(routeChunkLoaders.settings);
const OpsPage = lazy(routeChunkLoaders.ops);
const NotFoundPage = lazy(routeChunkLoaders.notFound);

const lazyEl = (el: ReactNode) => <Suspense fallback={<RouteFallback />}>{el}</Suspense>;

export const DATA_ROUTER_FUTURE = { v7_relativeSplatPath: true } as const;
export const ROUTER_PROVIDER_FUTURE = { v7_startTransition: true } as const;

export const appRouter = createBrowserRouter(
  [
    {
      path: "/login",
      element: <GuestOnly>{lazyEl(<LoginPage />)}</GuestOnly>,
    },
    {
      path: "/",
      element: (
        <RequireAuth>
          <AppShell />
        </RequireAuth>
      ),
      children: [
        { index: true, element: <TodayPage /> },
        { path: "s", element: <SymbolPage /> },
        { path: "s/:code", element: <SymbolPage /> },
        { path: "decision", element: <DecisionPage /> },
        { path: "portfolio", element: <PortfolioPage /> },
        { path: "discover", element: <DiscoverPage /> },
        { path: "market", element: <MarketPage /> },
        { path: "lab", element: <LabPage /> },
        { path: "settings", element: <SettingsPage /> },
        { path: "ops", element: <OpsPage /> },
        { path: "*", element: <NotFoundPage /> },
      ],
    },
  ],
  { future: DATA_ROUTER_FUTURE },
);

export function AppRouter() {
  return <RouterProvider router={appRouter} future={ROUTER_PROVIDER_FUTURE} />;
}
