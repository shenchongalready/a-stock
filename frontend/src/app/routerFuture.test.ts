import { UNSAFE_logV6DeprecationWarnings } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { appRouter, DATA_ROUTER_FUTURE, ROUTER_PROVIDER_FUTURE } from "./router";

afterEach(() => vi.restoreAllMocks());

describe("router v7 future flags", () => {
  it("按当前 React Router API 分层启用，且不再产生 v7 future warning", () => {
    expect(DATA_ROUTER_FUTURE).toEqual({ v7_relativeSplatPath: true });
    expect(ROUTER_PROVIDER_FUTURE).toEqual({ v7_startTransition: true });
    expect(appRouter.future.v7_relativeSplatPath).toBe(true);

    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    UNSAFE_logV6DeprecationWarnings(ROUTER_PROVIDER_FUTURE, appRouter.future);
    expect(warn).not.toHaveBeenCalled();
  });
});
