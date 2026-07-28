import { CancelledError, QueryClient } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { ApiError, TimeoutError } from "@/api/client";
import { shouldRetryQuery } from "./providers";

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: { queries: { retry: shouldRetryQuery, retryDelay: 0 } },
  });
}

describe("全局 query retry 策略", () => {
  it("TimeoutError 首次失败即结束，不再发第二次请求", async () => {
    const queryFn = vi.fn().mockRejectedValue(new TimeoutError(20_000));
    const queryClient = makeQueryClient();

    await expect(queryClient.fetchQuery({ queryKey: ["timeout-no-retry"], queryFn })).rejects.toBeInstanceOf(TimeoutError);
    expect(queryFn).toHaveBeenCalledTimes(1);
    queryClient.clear();
  });

  it("主动取消不 retry；其余瞬时网络错误仍保留一次 retry", async () => {
    expect(shouldRetryQuery(0, new CancelledError())).toBe(false);
    expect(shouldRetryQuery(0, new DOMException("aborted", "AbortError"))).toBe(false);
    expect(shouldRetryQuery(0, { name: "AbortError" })).toBe(false);
    expect(shouldRetryQuery(0, { name: "TimeoutError" })).toBe(true);
    expect(shouldRetryQuery(0, new Error("AbortError"))).toBe(true);

    const queryFn = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));
    const queryClient = makeQueryClient();
    await expect(queryClient.fetchQuery({ queryKey: ["network-retry-once"], queryFn })).rejects.toThrow("Failed to fetch");
    expect(queryFn).toHaveBeenCalledTimes(2);
    queryClient.clear();
  });

  it("409/其余 4xx 不 retry；5xx 仍保留一次 retry", async () => {
    expect(shouldRetryQuery(0, new ApiError("HTTP 409", 409, "single-flight"))).toBe(false);
    expect(shouldRetryQuery(0, new ApiError("HTTP 422", 422, "invalid"))).toBe(false);
    expect(shouldRetryQuery(0, new ApiError("HTTP 503", 503, "busy"))).toBe(true);

    const queryFn = vi.fn().mockRejectedValue(new ApiError("HTTP 409", 409, "single-flight"));
    const queryClient = makeQueryClient();
    await expect(queryClient.fetchQuery({ queryKey: ["conflict-no-retry"], queryFn })).rejects.toMatchObject({ status: 409 });
    expect(queryFn).toHaveBeenCalledTimes(1);
    queryClient.clear();
  });
});
