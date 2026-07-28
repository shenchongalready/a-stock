import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import {
  authSessionsFixture,
  llmProfileConfiguredFixture,
  llmProviderRegistryFixture,
  tushareConfigFixture,
} from "@/api/msw/ops-fixtures";
import SettingsPage from "@/pages/SettingsPage";
import { OpsSettings } from "@/features/ops/OpsSettings";
import { assertNoSensitiveState } from "@/test/sensitiveStateAudit";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }));

type ProviderState = "ready" | "loading" | "error" | "empty";
type HarnessOptions = { profiles?: unknown[]; failWrite?: boolean; providerState?: ProviderState };

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function makeHarness({ profiles = [llmProfileConfiguredFixture], failWrite = false, providerState = "ready" }: HarnessOptions = {}) {
  const calls: Array<{ method: string; url: string; body?: Record<string, unknown> }> = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : undefined;
    calls.push({ method, url, body });
    if (url.includes("/config/llm/providers")) {
      if (providerState === "loading") return new Promise<Response>(() => {});
      if (providerState === "error") return response({ detail: "provider registry unavailable" }, 500);
      return response(providerState === "empty" ? {} : llmProviderRegistryFixture);
    }
    if (url.includes("/auth/sessions")) return response(authSessionsFixture);
    if (url.includes("/config/system/tushare")) return response(tushareConfigFixture);
    if (url.includes("/config/llm/profiles") && method === "GET") return response(profiles);
    if (failWrite && method !== "GET") return response({ detail: "invalid profile" }, 400);
    if (url.endsWith("/default")) return response({ ...llmProfileConfiguredFixture, is_default: true });
    if (url.endsWith("/test")) return response({ profile: llmProfileConfiguredFixture, ok: true, provider: "OPENAI", model: "gpt-5.4-mini", latency_ms: 120 });
    if (method === "DELETE") return response({ ok: true });
    const next = {
      ...llmProfileConfiguredFixture,
      id: profiles.length ? llmProfileConfiguredFixture.id : 8,
      name: body?.name,
      provider: body?.provider,
      provider_kind: body?.provider_kind,
      model: body?.model,
      is_default: body?.is_default ?? false,
    };
    return response(next);
  });
  return { calls, fetchMock };
}

function renderWithClient(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return { client, ...render(<QueryClientProvider client={client}><MemoryRouter>{children}</MemoryRouter></QueryClientProvider>) };
}

function assertProfileStateClean(queryClient: QueryClient, value: string) {
  assertNoSensitiveState({
    sensitive: [{ id: "profile-secret", value }],
    queryClient,
  });
}

describe("SettingsPage · K-17 个人设置闭环", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("严格展示 mask；编辑留空 key 完全省略 api_key，原始密钥不进入页面文本", async () => {
    const harness = makeHarness();
    vi.stubGlobal("fetch", harness.fetchMock);
    const view = renderWithClient(<SettingsPage />);
    expect(await screen.findByText("主研判模型")).toBeInTheDocument();
    const initialGets = harness.calls.filter((call) => call.method === "GET").map((call) => new URL(call.url).pathname);
    expect(initialGets).toHaveLength(3);
    expect(new Set(initialGets)).toEqual(new Set(["/api/config/llm/providers", "/api/config/llm/profiles", "/api/auth/sessions"]));
    expect(screen.getByText(llmProfileConfiguredFixture.api_key_mask)).toBeInTheDocument();
    assertProfileStateClean(view.client, "unexpected-secret");
    const cached = view.client.getQueryData(["settings", "llm-profiles"]);
    expect(cached).not.toHaveProperty("0.secret_version");
    expect(cached).not.toHaveProperty("0.metadata");

    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "更新后的模型" } });
    expect(screen.getByLabelText(/API Key/)).toHaveValue("");
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(harness.calls.some((call) => call.method === "PUT")).toBe(true));
    const put = harness.calls.find((call) => call.method === "PUT");
    expect(put?.body).toMatchObject({ name: "更新后的模型", confirm: true });
    expect(put?.body).not.toHaveProperty("api_key");
  });

  it("编辑目录外官方模型只改名称/超时时保持原 model", async () => {
    const legacy = { ...llmProfileConfiguredFixture, model: "gpt-legacy-retired" };
    const harness = makeHarness({ profiles: [legacy] });
    vi.stubGlobal("fetch", harness.fetchMock);
    renderWithClient(<SettingsPage />);
    expect(await screen.findByText(/gpt-legacy-retired/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    expect(screen.getByRole("option", { name: "gpt-legacy-retired（现有目录外模型）" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "旧模型改名" } });
    fireEvent.change(screen.getByLabelText("超时（秒）"), { target: { value: "90" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(harness.calls.some((call) => call.method === "PUT")).toBe(true));
    expect(harness.calls.find((call) => call.method === "PUT")?.body).toMatchObject({ name: "旧模型改名", timeout_seconds: 90, model: "gpt-legacy-retired" });
  });

  it.each(["loading", "error", "empty"] as const)("Provider %s 时只禁新建/编辑，其余动作保持可用", async (providerState) => {
    const harness = makeHarness({ profiles: [{ ...llmProfileConfiguredFixture, is_default: false }], providerState });
    vi.stubGlobal("fetch", harness.fetchMock);
    renderWithClient(<SettingsPage />);
    await screen.findByText("主研判模型");
    expect(screen.getByRole("button", { name: "新建 Profile" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "编辑" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "设默认" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "测试" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "删除" })).toBeEnabled();
  });

  it("400 保留非密钥表单并清空密码 input，CUSTOM 创建发送完整真形", async () => {
    const failing = makeHarness({ profiles: [], failWrite: true });
    vi.stubGlobal("fetch", failing.fetchMock);
    const view = renderWithClient(<SettingsPage />);
    const createButton = await screen.findByRole("button", { name: "新建 Profile" });
    await waitFor(() => expect(createButton).toBeEnabled());
    fireEvent.click(createButton);
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "私有网关" } });
    fireEvent.change(screen.getByLabelText("Provider 类型"), { target: { value: "CUSTOM" } });
    fireEvent.change(screen.getByLabelText("Provider 标识"), { target: { value: "INTERNAL" } });
    fireEvent.change(screen.getByLabelText("模型"), { target: { value: "model-a" } });
    fireEvent.change(screen.getByLabelText("Base URL"), { target: { value: "https://llm.example.test/v1" } });
    const secretInput = screen.getByLabelText(/API Key/);
    fireEvent.change(secretInput, { target: { value: "temporary-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("保存失败");
    expect(screen.getByLabelText("名称")).toHaveValue("私有网关");
    expect(secretInput).toHaveValue("");
    assertProfileStateClean(view.client, "temporary-secret");
    const failedPost = failing.calls.find((call) => call.method === "POST");
    expect(failedPost?.body).toMatchObject({ provider_kind: "CUSTOM", base_url: "https://llm.example.test/v1", model: "model-a", confirm: true });
    view.unmount();

    const ok = makeHarness({ profiles: [] });
    vi.stubGlobal("fetch", ok.fetchMock);
    const okView = renderWithClient(<SettingsPage />);
    const retryCreate = await screen.findByRole("button", { name: "新建 Profile" });
    await waitFor(() => expect(retryCreate).toBeEnabled());
    fireEvent.click(retryCreate);
    fireEvent.change(screen.getByLabelText("名称"), { target: { value: "官方模型" } });
    fireEvent.change(screen.getByLabelText(/API Key/), { target: { value: "temporary-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "确认保存" }));
    await waitFor(() => expect(ok.calls.some((call) => call.method === "POST")).toBe(true));
    expect(ok.calls.find((call) => call.method === "POST")?.body).toMatchObject({ provider_kind: "OFFICIAL", model: "gpt-5.4-mini", confirm: true });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "新建 LLM Profile" })).not.toBeInTheDocument());
    assertProfileStateClean(okView.client, "temporary-secret");
  });

  it("设默认、连通测试和名称确认删除均命中精确端点", async () => {
    const harness = makeHarness({ profiles: [{ ...llmProfileConfiguredFixture, is_default: false }] });
    vi.stubGlobal("fetch", harness.fetchMock);
    renderWithClient(<SettingsPage />);
    await screen.findByText("主研判模型");
    fireEvent.click(screen.getByRole("button", { name: "设默认" }));
    await waitFor(() => expect(harness.calls.some((call) => call.url.endsWith("/7/default"))).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: "测试" }));
    fireEvent.click(screen.getByRole("button", { name: "确认测试" }));
    await waitFor(() => expect(harness.calls.some((call) => call.url.endsWith("/7/test"))).toBe(true));

    fireEvent.click(screen.getByRole("button", { name: "删除" }));
    const confirm = screen.getByLabelText(/请输入 Profile 名称/);
    fireEvent.change(confirm, { target: { value: "主研判模型" } });
    fireEvent.click(screen.getByRole("button", { name: "确认删除" }));
    await waitFor(() => expect(harness.calls.some((call) => call.method === "DELETE")).toBe(true));
    const deletion = harness.calls.find((call) => call.method === "DELETE");
    expect(deletion?.url).toContain("confirm=true");
    expect(deletion?.url).toContain("confirm_text=%E4%B8%BB%E7%A0%94%E5%88%A4%E6%A8%A1%E5%9E%8B");
  });

  it("Ops 系统设置只读取 Tushare，个人 profile/provider/session 请求为零", async () => {
    const harness = makeHarness();
    vi.stubGlobal("fetch", harness.fetchMock);
    renderWithClient(<OpsSettings />);
    expect(await screen.findByText("Tushare Pro")).toBeInTheDocument();
    expect(harness.calls.map((call) => call.url)).toHaveLength(1);
    expect(harness.calls[0]?.url).toContain("/config/system/tushare");
  });
});
