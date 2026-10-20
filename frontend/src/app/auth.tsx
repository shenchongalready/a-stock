import {
  createContext,
  useContext,
  useEffect,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { Navigate, useLocation } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import {
  areAuthWritesFrozen,
  getAuthRuntimeSnapshot,
  shouldMaskAuthIdentity,
  subscribeAuthRuntime,
} from "@/api/authCoordinator";
import { useAuthMe } from "@/api/hooks/auth";
import type { AuthUser } from "@/api/schemas/auth";
import { Skeleton } from "@/components/ui/DataBlock";
import { preloadRouteChunk } from "./routeChunks";
import { useAuthCachedUser, useAuthReconciliation, useUnauthorizedAuthReset } from "./authProviderHooks";

export type AuthState = "loading" | "authed" | "guest";
interface AuthContextValue { status: AuthState; user: AuthUser | null; role: string | null; }

const AuthContext = createContext<AuthContextValue>({ status: "loading", user: null, role: null });

/** 有可读 CSRF cookie 代表浏览器曾建立登录会话；只据此预热 JS，不据此判定鉴权。 */
export function hasAuthPreloadHint(cookieHeader?: string): boolean {
  const cookies = cookieHeader ?? (typeof document === "undefined" ? "" : document.cookie);
  return cookies.split(";").some((part) => {
    const [name, ...value] = part.trim().split("=");
    return name === "a_stock_csrf" && value.join("=").length > 0;
  });
}

/** 鉴权上下文：所有 cache/epoch/解冻副作用均由同一个不可变 operation owner 守卫。 */
export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  useSyncExternalStore(subscribeAuthRuntime, getAuthRuntimeSnapshot, getAuthRuntimeSnapshot);
  const { data, isPending, isError } = useAuthMe(!areAuthWritesFrozen());
  const cachedUser = useAuthCachedUser(qc);
  useAuthReconciliation(qc);
  useUnauthorizedAuthReset(qc);

  const user = cachedUser === undefined ? data ?? null : cachedUser;
  const status: AuthState = shouldMaskAuthIdentity()
    ? "loading"
    : isPending && !isError && cachedUser === undefined
      ? "loading"
      : user
        ? "authed"
        : "guest";

  return <AuthContext.Provider value={{ status, user, role: user?.role ?? null }}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue { return useContext(AuthContext); }

function AuthSplash() {
  return <div className="flex h-screen items-center justify-center bg-page"><Skeleton className="h-2 w-32" /></div>;
}

export function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  useEffect(() => {
    if (status === "loading" && hasAuthPreloadHint()) void preloadRouteChunk(location.pathname).catch(() => undefined);
  }, [location.pathname, status]);
  if (status === "loading") return <AuthSplash />;
  if (status === "guest") return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  return <>{children}</>;
}

export function GuestOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  useEffect(() => {
    if (status === "loading" && hasAuthPreloadHint()) void preloadRouteChunk(location.pathname).catch(() => undefined);
  }, [location.pathname, status]);
  if (status === "loading") return <AuthSplash />;
  if (status === "authed") {
    const from = (location.state as { from?: string } | null)?.from;
    return <Navigate to={from && from !== "/login" ? from : "/"} replace />;
  }
  return <>{children}</>;
}
