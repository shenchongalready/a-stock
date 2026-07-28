import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { asyncTaskConflictFixture } from "@/api/msw/async-task-fixtures";
import { shadowAccountFixture } from "@/api/msw/decision-fixtures";
import { backtestRunFixture } from "@/api/msw/lab-fixtures";
import { MAX_TRADE_JOURNAL_FILE_BYTES } from "./tradeJournalUpload";
import { DecisionShadow } from "./DecisionShadow";
import { ShadowUploadEntry } from "./ShadowUploadEntry";

vi.mock("@/components/charts/SuperChartLazy", () => ({
  SuperChart: () => <div aria-label="影子回测净值图" />,
}));

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

function createWrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  const Wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return { client, Wrapper };
}

function renderShadow() {
  const { client, Wrapper } = createWrapper();
  return { client, ...render(<DecisionShadow />, { wrapper: Wrapper }) };
}

function chooseShadowFile(name = "trades.csv", content = "code,side\n600519.SH,buy\n") {
  const file = new File([content], name, { type: "text/csv" });
  fireEvent.change(screen.getByLabelText("影子账户成交流水文件"), { target: { files: [file] } });
  return file;
}

describe("FE-SHADOW-ANALYSIS-ENTRY-V2 · upload entry", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("有效文件复用公共 base64 读取并提交文件名", async () => {
    const onUpload = vi.fn().mockResolvedValue(undefined);
    render(
      <ShadowUploadEntry
        running={false}
        failed={false}
        timedOut={false}
        onUpload={onUpload}
        onContinueTask={() => {}}
      />,
    );

    chooseShadowFile("orders.xlsx", "xlsx-binary");

    await waitFor(() => expect(onUpload).toHaveBeenCalledTimes(1));
    expect(onUpload).toHaveBeenCalledWith({
      file_name: "orders.xlsx",
      file_content_base64: "eGxzeC1iaW5hcnk=",
    });
  });

  it("同 tick 两次 change 由同步 ref 锁拦截，FileReader 与上传各只启动一次", async () => {
    const onUpload = vi.fn().mockResolvedValue(undefined);
    const read = vi.spyOn(FileReader.prototype, "readAsDataURL");
    render(
      <ShadowUploadEntry
        running={false}
        failed={false}
        timedOut={false}
        onUpload={onUpload}
        onContinueTask={() => {}}
      />,
    );
    const input = screen.getByLabelText("影子账户成交流水文件");
    const file = new File(["same"], "double.csv", { type: "text/csv" });

    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => expect(onUpload).toHaveBeenCalledTimes(1));
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("task running 时真实 file input 隐藏且禁用，强制 change 也不读取、不 POST", () => {
    const onUpload = vi.fn();
    const read = vi.spyOn(FileReader.prototype, "readAsDataURL");
    render(
      <ShadowUploadEntry
        running
        failed={false}
        timedOut={false}
        onUpload={onUpload}
        onContinueTask={() => {}}
      />,
    );
    const input = screen.getByLabelText("影子账户成交流水文件");

    expect(input).toBeDisabled();
    expect(input).toHaveAttribute("hidden");
    fireEvent.change(input, { target: { files: [new File(["late"], "late.csv")] } });

    expect(read).not.toHaveBeenCalled();
    expect(onUpload).not.toHaveBeenCalled();
  });

  it("超过 20MB 选中即拒绝，FileReader 不启动且零 POST", async () => {
    const onUpload = vi.fn();
    const read = vi.spyOn(FileReader.prototype, "readAsDataURL");
    render(
      <ShadowUploadEntry
        running={false}
        failed={false}
        timedOut={false}
        onUpload={onUpload}
        onContinueTask={() => {}}
      />,
    );
    const file = new File(["oversize"], "too-large.xls");
    Object.defineProperty(file, "size", { value: MAX_TRADE_JOURNAL_FILE_BYTES + 1 });

    fireEvent.change(screen.getByLabelText("影子账户成交流水文件"), { target: { files: [file] } });

    expect(await screen.findByRole("alert")).toHaveTextContent("文件过大(上限 20MB)");
    expect(read).not.toHaveBeenCalled();
    expect(onUpload).not.toHaveBeenCalled();
  });

  it("本地读取失败显示真实原因且不发 POST", async () => {
    const onUpload = vi.fn();
    vi.spyOn(FileReader.prototype, "readAsDataURL").mockImplementation(function readFailure(this: FileReader) {
      Object.defineProperty(this, "error", { configurable: true, value: new DOMException("读取文件失败", "NotReadableError") });
      this.onerror?.(new ProgressEvent("error") as ProgressEvent<FileReader>);
    });
    render(
      <ShadowUploadEntry
        running={false}
        failed={false}
        timedOut={false}
        onUpload={onUpload}
        onContinueTask={() => {}}
      />,
    );

    chooseShadowFile("broken.csv");

    expect(await screen.findByRole("alert")).toHaveTextContent("读取文件失败");
    expect(onUpload).not.toHaveBeenCalled();
  });

  it.each([
    [400, "流水缺少成交日期字段", "请求失败，请稍后重试"],
    [413, "上传文件超过服务端 20MB 限制", "文件过大，超过上传限制"],
  ])("HTTP %i detail 不进入失败面且不伪造结果", async (status, detail, publicMessage) => {
    let posts = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/shadow-account/analyze") && init?.method === "POST") {
        posts += 1;
        return json({ detail }, status);
      }
      throw new Error(`unexpected request: ${url}`);
    }));
    renderShadow();

    chooseShadowFile("same.csv");

    expect(await screen.findByRole("alert")).toHaveTextContent(publicMessage);
    expect(screen.queryByText(detail)).toBeNull();
    expect(screen.queryByText(/反推隐含策略 ·/)).not.toBeInTheDocument();
    expect(posts).toBe(1);

    if (status === 413) {
      chooseShadowFile("same.csv");
      await waitFor(() => expect(posts).toBe(2));
    }
  });

  it("task failed 展示 error_summary，不渲结果，并允许同名文件重传", async () => {
    let posts = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/shadow-account/analyze") && init?.method === "POST") {
        posts += 1;
        return json({ task: { id: 6100 + posts }, dispatch: null });
      }
      if (url.includes("/tasks/")) return json({ id: 6100 + posts, status: "failed", error_summary: "未识别到有效成交行" });
      throw new Error(`unexpected request: ${url}`);
    }));
    renderShadow();

    chooseShadowFile("retry.csv");
    expect(await screen.findByRole("alert")).toHaveTextContent("任务执行失败，请重试");
    expect(screen.queryByText(/实际 vs 影子/)).not.toBeInTheDocument();

    chooseShadowFile("retry.csv");
    await waitFor(() => expect(posts).toBe(2));
  });

  it("上传/运行期禁用动作，同 tick 重复选择只有一次 POST", async () => {
    let resolveDispatch!: (response: Response) => void;
    const dispatchPending = new Promise<Response>((resolve) => { resolveDispatch = resolve; });
    let posts = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/shadow-account/analyze") && init?.method === "POST") {
        posts += 1;
        return dispatchPending;
      }
      if (url.includes("/tasks/6201")) return json({ id: 6201, status: "failed", error_summary: "stop" });
      throw new Error(`unexpected request: ${url}`);
    }));
    const { client } = renderShadow();
    const input = screen.getByLabelText("影子账户成交流水文件");
    const file = new File(["same"], "double.csv", { type: "text/csv" });

    fireEvent.change(input, { target: { files: [file] } });
    fireEvent.change(input, { target: { files: [file] } });

    await waitFor(() => expect(posts).toBe(1));
    expect(screen.getByRole("button", { name: /上传中|分析中/ })).toBeDisabled();
    resolveDispatch(json({ task: { id: 6201 }, dispatch: null }));
    await screen.findByRole("alert");
    client.clear();
  });

  it("409 显示进行中任务并接续 existing_task_id，零额外 POST", async () => {
    let posts = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      if (url.includes("/shadow-account/analyze") && init?.method === "POST") {
        posts += 1;
        return json(asyncTaskConflictFixture, 409);
      }
      if (url.includes("/tasks/5101")) return json({ id: 5101, status: "running", result: null });
      throw new Error(`unexpected request: ${url}`);
    }));
    const { client } = renderShadow();

    chooseShadowFile();

    expect(await screen.findByText(/查看进行中任务/)).toBeInTheDocument();
    expect(screen.getByText(/#5101/)).toBeInTheDocument();
    expect(posts).toBe(1);
    client.clear();
  });

  it("成功链 POST→tasks→shadow id→结果，保留 ratio/plain 指标与 lazy 图", async () => {
    const requests: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input instanceof Request ? input.url : input);
      requests.push(`${init?.method ?? "GET"} ${url}`);
      if (url.includes("/shadow-account/analyze")) return json({ task: { id: 6301 }, dispatch: null });
      if (url.includes("/tasks/6301")) return json({ id: 6301, status: "succeeded", result: { shadow_account_id: 5 } });
      if (url.includes("/shadow-account/5")) return json(shadowAccountFixture);
      if (url.includes("/quant/backtest/runs/run-2026q2")) return json(backtestRunFixture);
      throw new Error(`unexpected request: ${url}`);
    }));
    renderShadow();

    chooseShadowFile("complete.csv");

    expect(await screen.findByText("反推隐含策略 · 双均线顺势")).toBeInTheDocument();
    expect(screen.getAllByText("3.40%").length).toBeGreaterThan(0);
    expect(screen.getAllByText("1.12").length).toBeGreaterThan(0);
    expect(await screen.findByLabelText("影子回测净值图")).toBeInTheDocument();
    expect(requests.some((request) => request.includes("POST") && request.includes("/shadow-account/analyze"))).toBe(true);
    expect(requests.some((request) => request.includes("/tasks/6301"))).toBe(true);
    expect(requests.some((request) => request.includes("/shadow-account/5"))).toBe(true);
  });
});
