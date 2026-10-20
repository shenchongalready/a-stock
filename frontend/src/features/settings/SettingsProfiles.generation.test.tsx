import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { llmProfileConfiguredFixture, llmProviderRegistryFixture } from "@/api/msw/ops-fixtures";
import { assertNoSensitiveState } from "@/test/sensitiveStateAudit";
import { SettingsProfiles } from "./SettingsProfiles";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((yes) => { resolve = yes; });
  return { promise, resolve };
}

function renderWithClient(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return { client, ...render(<QueryClientProvider client={client}>{children}</QueryClientProvider>) };
}

const profileA = { ...llmProfileConfiguredFixture, id: 7, name: "Profile A", is_default: false };
const profileB = { ...llmProfileConfiguredFixture, id: 8, name: "Profile B", is_default: false, timeout_seconds: 5 };

function card(name: string) {
  return screen.getByText(name).closest("article") as HTMLElement;
}

function assertProfileStateClean(queryClient: QueryClient, secrets: string[], domRoot?: (ParentNode & Node) | null) {
  assertNoSensitiveState({
    sensitive: secrets.map((value, index) => ({ id: `profile-secret-${index + 1}`, value })),
    queryClient,
    domRoot,
    extras: {
      toastSuccess: vi.mocked(toast.success).mock.calls,
      toastError: vi.mocked(toast.error).mock.calls,
      fixtures: [profileA, profileB, llmProviderRegistryFixture],
    },
  });
}

describe("SettingsProfiles · editor/test generation ownership", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it.each([
    ["success", 200],
    ["error", 400],
  ])("create A %s 先结算不污染新 generation B，A/B 各自 POST 且 B 只由自身结算", async (_case, aStatus) => {
    const delayedA = deferred<Response>();
    const delayedB = deferred<Response>();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input instanceof Request ? input.url : input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/config/llm/providers")) return json(llmProviderRegistryFixture);
      if (url.endsWith("/config/llm/profiles") && method === "GET") return json([]);
      if (url.endsWith("/config/llm/profiles") && method === "POST") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        return body.name === "Create A" ? delayedA.promise : delayedB.promise;
      }
      throw new Error(`unexpected request: ${method} ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const view = renderWithClient(<SettingsProfiles />);
    const openCreate = await screen.findByRole("button", { name: "新建 Profile" });
    await waitFor(() => expect(openCreate).toBeEnabled());

    fireEvent.click(openCreate);
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "Create A" } });
    fireEvent.change(screen.getByLabelText(/API Key/), { target: { value: "sk-create-A" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "取消" }));

    fireEvent.click(screen.getByRole("button", { name: "新建 Profile" }));
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "Create B" } });
    const bKey = screen.getByLabelText(/API Key/);
    fireEvent.change(bKey, { target: { value: "sk-create-B" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(2));

    const postBodies = fetchMock.mock.calls
      .filter(([, init]) => init?.method === "POST")
      .map(([, init]) => JSON.parse(String(init?.body)) as Record<string, unknown>);
    expect(postBodies).toEqual([
      expect.objectContaining({ name: "Create A", api_key: "sk-create-A" }),
      expect.objectContaining({ name: "Create B", api_key: "sk-create-B" }),
    ]);
    expect(view.client.getMutationCache().getAll().map((row) => row.state.variables)).toEqual([
      expect.objectContaining({ scope: 1, secretId: 1 }),
      expect.objectContaining({ scope: 2, secretId: 2 }),
    ]);
    assertProfileStateClean(view.client, ["sk-create-A", "sk-create-B"], null);

    delayedA.resolve(aStatus === 200
      ? json({ ...profileA, id: 11, name: "Create A" })
      : json({ detail: "A create failed" }, 400));
    await waitFor(() => {
      const calls = aStatus === 200 ? vi.mocked(toast.success).mock.calls : vi.mocked(toast.error).mock.calls;
      expect(calls.length).toBeGreaterThan(0);
    });
    expect(screen.getByRole("dialog", { name: "新建 LLM Profile" })).toBeInTheDocument();
    expect(screen.getByLabelText("名称")).toHaveValue("Create B");
    expect(bKey).toHaveValue("sk-create-B");
    expect(screen.getByRole("button", { name: "保存中…" })).toBeDisabled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    delayedB.resolve(json({ ...profileB, id: 12, name: "Create B" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "新建 LLM Profile" })).not.toBeInTheDocument());
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(2);
    assertProfileStateClean(view.client, ["sk-create-A", "sk-create-B"]);
  });

  it("A 更新失败迟到不得清 B key/草稿、关闭 B 或设置 B 错误，B 仍可提交", async () => {
    const delayedA = deferred<Response>();
    const delayedB = deferred<Response>();
    const calls: Array<{ url: string; method: string }> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      const method = init?.method ?? "GET";
      calls.push({ url, method });
      if (url.endsWith("/config/llm/providers")) return json(llmProviderRegistryFixture);
      if (url.endsWith("/config/llm/profiles") && method === "GET") return json([profileA, profileB]);
      if (url.endsWith("/profiles/7") && method === "PUT") return delayedA.promise;
      if (url.endsWith("/profiles/8") && method === "PUT") return delayedB.promise;
      throw new Error(`unexpected request: ${method} ${url}`);
    }));
    const view = renderWithClient(<SettingsProfiles />);
    await screen.findByText("Profile A");

    fireEvent.click(within(card("Profile A")).getByRole("button", { name: "编辑" }));
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "A 修改" } });
    fireEvent.change(screen.getByLabelText(/API Key/), { target: { value: "sk-A-transient" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(calls.filter((call) => call.method === "PUT")).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "取消" }));

    fireEvent.click(within(card("Profile B")).getByRole("button", { name: "编辑" }));
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "B 保留草稿" } });
    const bKey = screen.getByLabelText(/API Key/);
    fireEvent.change(bKey, { target: { value: "sk-B-must-stay" } });
    expect(screen.getByRole("button", { name: "确认保存" })).toBeEnabled();

    delayedA.resolve(json({ detail: "A 写入失败" }, 400));
    await act(async () => { await delayedA.promise; });
    expect(screen.getByRole("dialog", { name: /编辑 Profile · Profile B/ })).toBeInTheDocument();
    expect(screen.getByLabelText("名称")).toHaveValue("B 保留草稿");
    expect(bKey).toHaveValue("sk-B-must-stay");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(calls.filter((call) => call.method === "PUT")).toHaveLength(2));
    assertProfileStateClean(view.client, ["sk-A-transient", "sk-B-must-stay"], null);
    delayedB.resolve(json({ ...profileB, name: "B 保留草稿" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /Profile B/ })).not.toBeInTheDocument());
    assertProfileStateClean(view.client, ["sk-A-transient", "sk-B-must-stay"]);
  });

  it.each(["success", "error"] as const)("A 连通测试迟到 %s 不关闭或覆盖 B；同 Profile 重触发仍只有一个 POST", async (outcome) => {
    const delayedA = deferred<Response>();
    const delayedB = deferred<Response>();
    const testCalls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/config/llm/providers")) return json(llmProviderRegistryFixture);
      if (url.endsWith("/config/llm/profiles") && method === "GET") return json([profileA, profileB]);
      if (url.endsWith("/profiles/7/test")) { testCalls.push(url); return delayedA.promise; }
      if (url.endsWith("/profiles/8/test")) { testCalls.push(url); return delayedB.promise; }
      throw new Error(`unexpected request: ${method} ${url}`);
    }));
    renderWithClient(<SettingsProfiles />);
    await screen.findByText("Profile A");

    fireEvent.click(within(card("Profile A")).getByRole("button", { name: "测试" }));
    fireEvent.click(screen.getByRole("button", { name: "确认测试" }));
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    fireEvent.click(within(card("Profile B")).getByRole("button", { name: "测试" }));
    fireEvent.click(screen.getByRole("button", { name: "确认测试" }));
    fireEvent.click(screen.getByRole("button", { name: "测试中…" }));
    await waitFor(() => expect(testCalls).toHaveLength(2));

    delayedA.resolve(outcome === "success" ? json({ ok: true, profile: profileA }) : json({ detail: "A test failed" }, 500));
    await act(async () => { await delayedA.promise; });
    expect(screen.getByRole("dialog", { name: /连通测试 · Profile B/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "测试中…" })).toBeDisabled();
    expect(testCalls.filter((url) => url.endsWith("/8/test"))).toHaveLength(1);

    delayedB.resolve(json({ ok: true, profile: profileB }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /Profile B/ })).not.toBeInTheDocument());
  });

  it.each(["success", "error"] as const)("关闭连通测试后请求 %s 才精确释放本行 busy，且可人工重试", async (outcome) => {
    const first = deferred<Response>();
    const retry = deferred<Response>();
    let testCalls = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/config/llm/providers")) return json(llmProviderRegistryFixture);
      if (url.endsWith("/config/llm/profiles") && method === "GET") return json([profileA]);
      if (url.endsWith("/profiles/7/test")) return ++testCalls === 1 ? first.promise : retry.promise;
      throw new Error(`unexpected request: ${method} ${url}`);
    }));
    renderWithClient(<SettingsProfiles />);
    await screen.findByText("Profile A");

    fireEvent.click(within(card("Profile A")).getByRole("button", { name: "测试" }));
    fireEvent.click(screen.getByRole("button", { name: "确认测试" }));
    fireEvent.click(screen.getByRole("button", { name: "取消" }));
    expect(screen.queryByRole("dialog", { name: /连通测试/ })).not.toBeInTheDocument();
    for (const name of ["编辑", "设默认", "测试", "删除"])
      expect(within(card("Profile A")).getByRole("button", { name })).toBeDisabled();

    first.resolve(outcome === "success" ? json({ ok: true, profile: profileA }) : json({ detail: "test failed" }, 500));
    await act(async () => { await first.promise; });
    await waitFor(() => {
      for (const name of ["编辑", "设默认", "测试", "删除"])
        expect(within(card("Profile A")).getByRole("button", { name })).toBeEnabled();
    });
    expect(screen.queryByRole("dialog", { name: /连通测试/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    fireEvent.click(within(card("Profile A")).getByRole("button", { name: "测试" }));
    fireEvent.click(screen.getByRole("button", { name: "确认测试" }));
    await waitFor(() => expect(testCalls).toBe(2));
    retry.resolve(json({ ok: true, profile: profileA }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /连通测试/ })).not.toBeInTheDocument());
    expect(testCalls).toBe(2);
  });

  it.each(["success", "error"] as const)("同 Profile 关闭重开时旧 update %s 不结算新 generation", async (outcome) => {
    const delayedA = deferred<Response>();
    const delayedB = deferred<Response>();
    const putBodies: Array<Record<string, unknown>> = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/config/llm/providers")) return json(llmProviderRegistryFixture);
      if (url.endsWith("/config/llm/profiles") && method === "GET") return json([profileA]);
      if (url.endsWith("/profiles/7") && method === "PUT") {
        putBodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>);
        return putBodies.length === 1 ? delayedA.promise : delayedB.promise;
      }
      throw new Error(`unexpected request: ${method} ${url}`);
    }));
    const view = renderWithClient(<SettingsProfiles />);
    await screen.findByText("Profile A");

    fireEvent.click(within(card("Profile A")).getByRole("button", { name: "编辑" }));
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "旧 generation" } });
    fireEvent.change(screen.getByLabelText(/API Key/), { target: { value: "sk-old-input" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "取消" }));

    fireEvent.click(within(card("Profile A")).getByRole("button", { name: "编辑" }));
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "新 generation" } });
    const newSecret = screen.getByLabelText(/API Key/);
    fireEvent.change(newSecret, { target: { value: "sk-new-input" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    expect(putBodies).toHaveLength(1);
    expect(screen.getByRole("button", { name: "确认保存" })).toBeEnabled();

    delayedA.resolve(outcome === "success" ? json({ ...profileA, name: "旧 generation" }) : json({ detail: "old failed" }, 400));
    await act(async () => { await delayedA.promise; });
    expect(screen.getByRole("dialog", { name: /编辑 Profile · Profile A/ })).toBeInTheDocument();
    expect(screen.getByLabelText("名称")).toHaveValue("新 generation");
    expect(newSecret).toHaveValue("sk-new-input");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(putBodies).toHaveLength(2));
    expect(putBodies).toEqual([
      expect.objectContaining({ name: "旧 generation", api_key: "sk-old-input" }),
      expect.objectContaining({ name: "新 generation", api_key: "sk-new-input" }),
    ]);
    delayedB.resolve(json({ ...profileA, name: "新 generation" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /Profile A/ })).not.toBeInTheDocument());
    assertProfileStateClean(view.client, ["sk-old-input", "sk-new-input"]);
  });
});
