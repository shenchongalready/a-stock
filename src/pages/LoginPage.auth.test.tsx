import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

const toastMocks = vi.hoisted(() => {
  const toast = Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() });
  return { toast };
});
vi.mock("sonner", () => ({ toast: toastMocks.toast }));

import { UNAUTHORIZED_EVENT } from "@/api/client";
import { loginSecretCountForTests, resetAuthCoordinatorForTests } from "@/api/authCoordinator";
import LoginPage from "./LoginPage";

class MemoryStorage implements Storage {
  private readonly values = new Map<string, string>();
  get length() { return this.values.size; }
  clear() { this.values.clear(); }
  getItem(key: string) { return this.values.get(key) ?? null; }
  key(index: number) { return [...this.values.keys()][index] ?? null; }
  removeItem(key: string) { this.values.delete(key); }
  setItem(key: string, value: string) { this.values.set(key, value); }
}

function renderLogin(client: QueryClient) {
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/login"]}><LoginPage /></MemoryRouter>
    </QueryClientProvider>,
  );
}

function storageValues(storage: Storage): string[] {
  return Array.from({ length: storage.length }, (_, index) => storage.getItem(storage.key(index) ?? "") ?? "");
}

afterEach(() => {
  resetAuthCoordinatorForTests();
  toastMocks.toast.mockClear();
  toastMocks.toast.success.mockClear();
  toastMocks.toast.error.mockClear();
  globalThis.localStorage?.clear();
  globalThis.sessionStorage?.clear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("LoginPage credential residence", () => {
  it.each([401, 403])("失败登录 %i 清空 input，原始 password 不驻留任何客户端证据面", async (status) => {
    const marker = ["FE014B", "marker", String(status), String(Date.now())].join("-");
    vi.stubGlobal("localStorage", new MemoryStorage());
    vi.stubGlobal("sessionStorage", new MemoryStorage());
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const unauthorized = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, unauthorized);
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const consoleWarn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    let requestBody = "";
    vi.stubGlobal("fetch", vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      requestBody = String(init?.body ?? "");
      return Promise.resolve(new Response(JSON.stringify({ detail: "invalid credentials" }), {
        status,
        headers: { "Content-Type": "application/json" },
      }));
    }));
    renderLogin(client);

    fireEvent.change(screen.getByLabelText("邮箱 / 用户名"), { target: { value: "unknown-user" } });
    const passwordInput = screen.getByLabelText("密码") as HTMLInputElement;
    fireEvent.change(passwordInput, { target: { value: marker } });
    fireEvent.click(screen.getByRole("button", { name: "登录" }));

    await waitFor(() => expect(requestBody).toContain(marker));
    expect(passwordInput.value).toBe("");
    await waitFor(() => expect(toastMocks.toast.error).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByRole("button", { name: "登录" })).toBeEnabled());

    expect(unauthorized).not.toHaveBeenCalled();
    expect(loginSecretCountForTests()).toBe(0);
    expect(JSON.stringify(client.getMutationCache().getAll())).not.toContain(marker);
    expect(JSON.stringify(client.getQueryCache().getAll())).not.toContain(marker);
    expect(document.documentElement.textContent).not.toContain(marker);
    expect(storageValues(localStorage).join("|")).not.toContain(marker);
    expect(storageValues(sessionStorage).join("|")).not.toContain(marker);
    expect(JSON.stringify(window.history.state)).not.toContain(marker);
    expect(JSON.stringify(toastMocks.toast.mock.calls)).not.toContain(marker);
    expect(JSON.stringify(toastMocks.toast.error.mock.calls)).not.toContain(marker);
    expect(JSON.stringify(consoleError.mock.calls)).not.toContain(marker);
    expect(JSON.stringify(consoleWarn.mock.calls)).not.toContain(marker);

    window.removeEventListener(UNAUTHORIZED_EVENT, unauthorized);
    client.clear();
  });
});
