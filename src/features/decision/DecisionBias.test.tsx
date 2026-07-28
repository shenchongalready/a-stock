import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "@/api/client";
import { TRADE_JOURNAL_UPLOAD_TIMEOUT_MS } from "@/api/hooks/decision";
import { tradeJournalAnalyzeRequestSchema } from "@/api/schemas/decision";
import { MAX_TRADE_JOURNAL_FILE_BYTES } from "./tradeJournalUpload";
import { DecisionBias } from "./DecisionBias";

const nativeBlobArrayBuffer = Object.getOwnPropertyDescriptor(Blob.prototype, "arrayBuffer");

const currentAnalysis = {
  profile: { win_rate: 88 },
  biases: [{ type: "当前任务偏差", severity: "中", score: 55, evidence: "精确 task result" }],
  cards: [],
};
const historicalTask = {
  id: 3,
  task_type: "trade_journal.analyze",
  name: "旧流水分析",
  status: "succeeded",
  result: { profile: { win_rate: 1 }, biases: [{ type: "旧任务偏差", score: 99 }], cards: [] },
};
type FetchOptions = {
  accounts?: unknown[];
  postStatuses?: number[];
  taskStates?: Array<Record<string, unknown>>;
  taskId?: string | number;
};

function stubApi({
  accounts = [{ id: 1, account_name: "主账户", is_default: true }],
  postStatuses = [200],
  taskStates = [{ id: 4, status: "succeeded", error_summary: null, result: currentAnalysis }],
  taskId = 4,
}: FetchOptions = {}) {
  const posts: FormData[] = [];
  const taskUrls: string[] = [];
  const taskListUrls: string[] = [];
  let postIndex = 0;
  let taskIndex = 0;
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input instanceof Request ? input.url : input);
    if (url.includes("/investment-accounts")) {
      return new Response(JSON.stringify(accounts), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.includes("/trade-journal/analyze")) {
      if (!(init?.body instanceof FormData)) throw new Error("trade journal body must be FormData");
      posts.push(init.body);
      const postStatus = postStatuses[Math.min(postIndex, postStatuses.length - 1)] ?? 200;
      postIndex += 1;
      if (postStatus === 413 || postStatus === 422) {
        const detail = postStatus === 413 ? "upload too large" : "account_id is required when persist_reviews is true";
        return new Response(JSON.stringify({ detail }), { status: postStatus, headers: { "Content-Type": "application/json" } });
      }
      if (postStatus === 409) {
        return new Response(JSON.stringify({ detail: `same request running existing_task_id=${taskId}` }), { status: 409, headers: { "Content-Type": "application/json" } });
      }
      return new Response(JSON.stringify({ task: { id: taskId, status: "queued" }, dispatch: null }), { status: postStatus, headers: { "Content-Type": "application/json" } });
    }
    if (url.includes(`/tasks/${taskId}`)) {
      taskUrls.push(url);
      const state = taskStates[Math.min(taskIndex, taskStates.length - 1)];
      taskIndex += 1;
      return new Response(JSON.stringify(state), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    if (url.includes("/tasks")) {
      taskListUrls.push(url);
      return new Response(JSON.stringify([historicalTask]), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    throw new Error(`unexpected request: ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { posts, taskUrls, taskListUrls, fetchMock };
}

function renderBias(pollMs = 5) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const rendered = render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <DecisionBias pollMs={pollMs} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return { ...rendered, client };
}

function chooseFile(name = "journal.csv") {
  const file = new File(["code,side\n600519.SH,buy\n"], name, { type: "text/csv" });
  fireEvent.change(screen.getByLabelText("券商流水文件"), { target: { files: [file] } });
  return file;
}

describe("FE-HANDOFF-055 · trade journal request", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    if (nativeBlobArrayBuffer) Object.defineProperty(Blob.prototype, "arrayBuffer", nativeBlobArrayBuffer);
    else Reflect.deleteProperty(Blob.prototype, "arrayBuffer");
  });

  it("zod 只接受绑定账户的原始 File，拒绝旧 JSON 字段与超限文件", () => {
    const file = new File(["a"], "a.csv", { type: "text/csv" });
    expect(tradeJournalAnalyzeRequestSchema.safeParse({ file, persist_reviews: true }).success).toBe(false);
    expect(tradeJournalAnalyzeRequestSchema.safeParse({ file, persist_reviews: true, account_id: 1 }).success).toBe(true);
    expect(tradeJournalAnalyzeRequestSchema.safeParse({ file, persist_reviews: false, account_id: 1 }).success).toBe(false);
    expect(tradeJournalAnalyzeRequestSchema.safeParse({ file, persist_reviews: true, account_id: 1, file_path: "/tmp/a" }).success).toBe(false);
    const oversized = new File(["a"], "large.csv");
    Object.defineProperty(oversized, "size", { value: MAX_TRADE_JOURNAL_FILE_BYTES + 1 });
    expect(tradeJournalAnalyzeRequestSchema.safeParse({ file: oversized, persist_reviews: true, account_id: 1 }).success).toBe(false);
  });

  it("无账户时即使已选文件也禁用保存并给创建账户入口", async () => {
    stubApi({ accounts: [] });
    renderBias();
    chooseFile();

    await screen.findByText(/暂无可用账户/);
    expect(screen.getByRole("button", { name: "上传并保存复盘" })).toBeDisabled();
    expect(screen.getByRole("link", { name: "组合页新建账户" })).toHaveAttribute("href", "/portfolio");
  });

  it("保存复盘只提交原始 file、account_id 与 persist_reviews 三个 multipart part", async () => {
    const { posts } = stubApi();
    renderBias();
    const file = chooseFile();

    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));
    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].get("file")).toBe(file);
    expect(posts[0].get("account_id")).toBe("1");
    expect(posts[0].get("persist_reviews")).toBe("true");
    expect(Array.from(posts[0].keys()).sort()).toEqual(["account_id", "file", "persist_reviews"]);
  });

  it("exact 20MiB 可作为原始 File 提交", async () => {
    const { posts } = stubApi();
    renderBias();
    const exact = new File(["exact"], "exact.csv", { type: "text/csv" });
    Object.defineProperty(exact, "size", { value: MAX_TRADE_JOURNAL_FILE_BYTES });
    fireEvent.change(screen.getByLabelText("券商流水文件"), { target: { files: [exact] } });
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));
    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].get("file")).toBe(exact);
  });

  it("20MiB+1 选中即拒绝且零 POST", async () => {
    const { posts } = stubApi();
    renderBias();
    const file = new File(["oversize"], "too-large.csv", { type: "text/csv" });
    Object.defineProperty(file, "size", { value: MAX_TRADE_JOURNAL_FILE_BYTES + 1 });

    fireEvent.change(screen.getByLabelText("券商流水文件"), { target: { files: [file] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("文件过大(上限 20MB)");
    expect(screen.queryByText(/已选择:too-large\.csv/)).not.toBeInTheDocument();
    expect(posts).toHaveLength(0);
  });

  it("上传 mutation 显式透传 120s timeout opts", async () => {
    stubApi();
    const post = vi.spyOn(api, "post").mockResolvedValue({ task: { id: 4, status: "queued" }, dispatch: null });
    renderBias();
    chooseFile();
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));

    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));

    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    const formData = post.mock.calls[0]?.[1];
    expect(formData).toBeInstanceOf(FormData);
    expect((formData as FormData).get("file")).toBeInstanceOf(File);
    expect(post).toHaveBeenCalledWith(
      "/trade-journal/analyze",
      formData,
      undefined,
      { timeoutMs: TRADE_JOURNAL_UPLOAD_TIMEOUT_MS },
    );
    expect(TRADE_JOURNAL_UPLOAD_TIMEOUT_MS).toBe(120_000);
  });

  it("pending 只描述上传，不再声称读取或编码", async () => {
    stubApi();
    vi.spyOn(api, "post").mockImplementation(() => new Promise(() => undefined));
    renderBias();
    chooseFile();
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));

    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));

    expect(await screen.findByRole("status")).toHaveTextContent("正在上传并等待服务端接收…");
    expect(screen.queryByText(/读取|编码/)).not.toBeInTheDocument();
  });

  it.each([413, 422, 500])("%i 不自动重试，保留文件/账户；失败释放锁后可人工重提", async (status) => {
    const { posts } = stubApi({ postStatuses: [status, 200] });
    renderBias();
    chooseFile("kept.csv");
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));

    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));
    await screen.findByRole("alert");
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(posts).toHaveLength(1);
    expect(screen.getByText(/已选择:kept.csv/)).toBeInTheDocument();
    expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1");
    expect(screen.getByRole("button", { name: "上传并保存复盘" })).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(await screen.findByText("当前任务偏差")).toBeInTheDocument();
  });

  it("queued→running→succeeded 只查响应 task.id，忽略历史 completed 结果并精准刷新", async () => {
    const { taskUrls, taskListUrls } = stubApi({
      taskStates: [
        { id: 4, status: "running", result: null },
        { id: 4, status: "succeeded", result: currentAnalysis },
      ],
    });
    const { client } = renderBias(5);
    const invalidate = vi.spyOn(client, "invalidateQueries");
    chooseFile();
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));

    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));

    expect(await screen.findByText("当前任务偏差")).toBeInTheDocument();
    expect(screen.queryByText("旧任务偏差")).not.toBeInTheDocument();
    expect(taskUrls.length).toBeGreaterThanOrEqual(2);
    expect(taskUrls.every((url) => url.includes("/tasks/4"))).toBe(true);
    expect(invalidate).toHaveBeenCalledWith(expect.objectContaining({ queryKey: ["tasks"] }));
    expect(invalidate).toHaveBeenCalledWith(expect.objectContaining({ queryKey: ["portfolio", "reviews"] }));
    const invalidatedKeys = invalidate.mock.calls.map(([filters]) => JSON.stringify(filters?.queryKey));
    expect(new Set(invalidatedKeys)).toEqual(new Set(['["tasks"]', '["portfolio","reviews"]']));
    expect(taskListUrls.every((url) => url.includes("task_type=trade_journal.analyze") && url.includes("limit=20"))).toBe(true);
  });

  it("同 tick 双触发只造一个 FormData、一个 POST，且零文件读取/Base64", async () => {
    const { posts } = stubApi({ taskStates: [{ id: 4, status: "running", result: null }] });
    const readDataUrl = vi.spyOn(FileReader.prototype, "readAsDataURL");
    const readArrayBuffer = vi.spyOn(FileReader.prototype, "readAsArrayBuffer");
    const blobArrayBuffer = vi.fn();
    Object.defineProperty(Blob.prototype, "arrayBuffer", { configurable: true, value: blobArrayBuffer });
    const base64 = vi.spyOn(window, "btoa");
    const NativeFormData = FormData;
    const forms: FormData[] = [];
    class TrackingFormData extends NativeFormData {
      constructor() { super(); forms.push(this); }
    }
    vi.stubGlobal("FormData", TrackingFormData);
    renderBias(1000);
    chooseFile();
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));
    const button = screen.getByRole("button", { name: "上传并保存复盘" });

    act(() => {
      button.click();
      button.click();
    });

    await waitFor(() => expect(posts).toHaveLength(1));
    expect(forms).toHaveLength(1);
    expect(readDataUrl).not.toHaveBeenCalled();
    expect(readArrayBuffer).not.toHaveBeenCalled();
    expect(blobArrayBuffer).not.toHaveBeenCalled();
    expect(base64).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "上传中…" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "上传中…" }));
    expect(posts).toHaveLength(1);
  });

  it("409 提取 existing_task_id 并续查该任务，不补发第二次 POST", async () => {
    const { posts, taskUrls } = stubApi({ postStatuses: [409], taskId: "journal-existing-8" });
    renderBias(5);
    chooseFile();
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));

    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));

    expect(await screen.findByText("当前任务偏差")).toBeInTheDocument();
    expect(posts).toHaveLength(1);
    expect(taskUrls).toHaveLength(1);
    expect(taskUrls[0]).toContain("/tasks/journal-existing-8");
  });

  it("精确 task 失败时展示固定公开摘要并解除上传锁", async () => {
    const { posts } = stubApi({ taskStates: [{ id: 4, status: "failed", error_summary: "流水解析失败", result: null }] });
    renderBias(5);
    chooseFile();
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));

    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));

    expect(await screen.findByText("任务执行失败，请重试")).toBeInTheDocument();
    expect(screen.queryByText("流水解析失败")).toBeNull();
    expect(posts).toHaveLength(1);
    expect(screen.getByRole("button", { name: "上传并保存复盘" })).toBeEnabled();
  });

  it("同形 running 第 45 拍后诚实超时并解除锁，不自动重发 POST", async () => {
    const { posts, taskUrls } = stubApi({ taskStates: [{ id: 4, status: "running", error_summary: null, result: null }] });
    renderBias(1);
    chooseFile();
    await waitFor(() => expect(screen.getByLabelText("保存到复盘账户")).toHaveValue("1"));

    fireEvent.click(screen.getByRole("button", { name: "上传并保存复盘" }));

    expect(await screen.findByText("任务等待超时", {}, { timeout: 5000 })).toBeInTheDocument();
    expect(taskUrls).toHaveLength(45);
    expect(posts).toHaveLength(1);
    expect(screen.getByRole("button", { name: "上传并保存复盘" })).toBeEnabled();
  });
});
