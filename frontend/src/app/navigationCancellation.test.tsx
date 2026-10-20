import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { useCancelUnobservedQueriesOnNavigation } from "./navigationCancellation";

type PendingQueryFn = (context: { signal: AbortSignal }) => Promise<never>;

function pendingQuery(onAbort: () => void): PendingQueryFn {
  return ({ signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener("abort", () => {
      onAbort();
      reject(new DOMException("Aborted", "AbortError"));
    }, { once: true });
  });
}

function OldPage({ queryFn }: { queryFn: PendingQueryFn }) {
  const navigate = useNavigate();
  useQuery({ queryKey: ["old-page"], queryFn, retry: false });
  return <button type="button" onClick={() => navigate("/new")}>离开旧页面</button>;
}

function SharedObserver({ queryFn }: { queryFn: PendingQueryFn }) {
  useQuery({ queryKey: ["shared-query"], queryFn, retry: false });
  return null;
}

function RouteSwitcher() {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate("/new")}>切换页面</button>;
}

function NavigationHarness({ oldQuery, sharedQuery }: { oldQuery?: PendingQueryFn; sharedQuery?: PendingQueryFn }) {
  useCancelUnobservedQueriesOnNavigation();
  return (
    <>
      {sharedQuery ? <SharedObserver queryFn={sharedQuery} /> : null}
      <Routes>
        <Route path="/old" element={oldQuery ? <OldPage queryFn={oldQuery} /> : <RouteSwitcher />} />
        <Route path="/new" element={<div>新页面</div>} />
      </Routes>
    </>
  );
}

function renderNavigation(client: QueryClient, props: { oldQuery?: PendingQueryFn; sharedQuery?: PendingQueryFn }) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/old"]}>
        <NavigationHarness {...props} />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("FE-CANCEL-ON-NAV", () => {
  it("导航后取消旧页已无 observer 的在飞查询", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const onAbort = vi.fn();
    renderNavigation(client, { oldQuery: pendingQuery(onAbort) });
    await waitFor(() => expect(client.getQueryState(["old-page"])?.fetchStatus).toBe("fetching"));

    fireEvent.click(screen.getByRole("button", { name: "离开旧页面" }));

    expect(await screen.findByText("新页面")).toBeInTheDocument();
    await waitFor(() => expect(onAbort).toHaveBeenCalledOnce());
    expect(client.getQueryState(["old-page"])?.fetchStatus).toBe("idle");
    client.clear();
  });

  it("导航时保留仍有 observer 的共享在飞查询", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const onAbort = vi.fn();
    const cancelSpy = vi.spyOn(client, "cancelQueries");
    renderNavigation(client, { sharedQuery: pendingQuery(onAbort) });
    await waitFor(() => expect(client.getQueryState(["shared-query"])?.fetchStatus).toBe("fetching"));

    fireEvent.click(screen.getByRole("button", { name: "切换页面" }));

    expect(await screen.findByText("新页面")).toBeInTheDocument();
    await waitFor(() => expect(cancelSpy).toHaveBeenCalledOnce());
    expect(onAbort).not.toHaveBeenCalled();
    expect(client.getQueryCache().find({ queryKey: ["shared-query"] })?.getObserversCount()).toBe(1);
    expect(client.getQueryState(["shared-query"])?.fetchStatus).toBe("fetching");
    client.clear();
  });
});
