import type { ReactNode } from "react";
import { isCancelledError, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Toaster } from "sonner";
import { ErrorBoundary } from "./ErrorBoundary";
import { ThemeProvider } from "./theme";
import { AuthProvider } from "./auth";
import { QuoteProvider } from "@/api/quote-center";
import { ApiError, TimeoutError } from "@/api/client";
import { MarketBoundaryRefresh } from "@/pages/marketBoundaryRefresh";
import { useUIStore } from "@/state/uiStore";
import { isAbortError } from "@/lib/publicError";

/** 超时/主动取消/客户端 4xx 已无重试价值；网络与服务端瞬时错误保留原有一次 retry。 */
export function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (error instanceof TimeoutError || isCancelledError(error) || isAbortError(error)) return false;
  if (error instanceof ApiError && error.status >= 400 && error.status < 500) return false;
  return failureCount < 1;
}

/** 全局 React Query 客户端:盘后不轮询、标签隐藏不后台刷、staleTime 分档由各 hook 覆盖。 */
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      refetchIntervalInBackground: false,
      retry: shouldRetryQuery,
      staleTime: 30_000,
    },
  },
});

export function ThemeToaster() {
  const theme = useUIStore((state) => state.resolvedTheme);
  return <Toaster theme={theme} position="top-right" richColors closeButton />;
}

/** Providers 装配:ErrorBoundary → Query → Theme → Auth → Quote(+ Toaster)。 */
export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <ErrorBoundary>
      <QueryClientProvider client={queryClient}>
        <ThemeProvider>
          <AuthProvider>
            <MarketBoundaryRefresh />
            <QuoteProvider>
              {children}
              <ThemeToaster />
            </QuoteProvider>
          </AuthProvider>
        </ThemeProvider>
      </QueryClientProvider>
    </ErrorBoundary>
  );
}
