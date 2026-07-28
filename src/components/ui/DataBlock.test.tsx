import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { TimeoutError } from "@/api/client";
import { parseListEnvelope, parseOr } from "@/api/schemas/common";
import { DataBlock } from "./DataBlock";

const itemSchema = z.object({ id: z.number(), name: z.string() });

function DiagnosticList({ payload, cacheKey, partial = false }: { payload: unknown; cacheKey: string; partial?: boolean }) {
  const query = useQuery({
    queryKey: ["data-block-diagnostics", cacheKey],
    queryFn: () => Promise.resolve(parseListEnvelope(payload, itemSchema)),
    retry: false,
  });
  return (
    <DataBlock
      query={query}
      isEmpty={(rows) => rows.length === 0}
      empty={<div>诚实空态</div>}
      partial={partial}
      partialNote="手工部分可用"
    >
      {(rows) => <div>{rows.map((row) => row.name).join("、")}</div>}
    </DataBlock>
  );
}

function renderWithClient(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
  return { client, ...view };
}

describe("DataBlock TimeoutError 文案", () => {
  it("超时错误优先显示“请求超时”并保留重试动作", () => {
    const refetch = vi.fn();
    render(
      <DataBlock
        query={{
          data: undefined,
          error: new TimeoutError(20_000),
          isPending: false,
          isError: true,
          refetch,
        }}
        errorMessage="行情读取失败"
      >
        {() => null}
      </DataBlock>,
    );

    expect(screen.getByText("请求超时")).toBeInTheDocument();
    expect(screen.queryByText("行情读取失败")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("有缓存时超时降级条明确说明请求超时", () => {
    render(
      <DataBlock
        query={{ data: ["cached"], error: new TimeoutError(20_000), isPending: false, isError: true }}
      >
        {(data) => <div>{data[0]}</div>}
      </DataBlock>,
    );

    expect(screen.getByText("可能滞后 · 请求超时,显示上次数据")).toBeInTheDocument();
    expect(screen.getByText("cached")).toBeInTheDocument();
  });
});

describe("DataBlock parse diagnostics", () => {
  it.each([
    ["null", null, null],
    ["unknown-key", { foo: 1 }, null],
    ["wrong-type", { rows: "RAW_INVALID_ENVELOPE" }, "RAW_INVALID_ENVELOPE"],
  ])("坏列表信封 %s 同时显示格式异常与空态且不泄漏", async (cacheKey, payload, rawMarker) => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const view = renderWithClient(<DiagnosticList cacheKey={cacheKey} payload={payload} />);

    expect(await screen.findByText("诚实空态")).toBeInTheDocument();
    expect(screen.getByText("响应格式异常，已显示安全空态")).toBeInTheDocument();
    const cached = view.client.getQueryData(["data-block-diagnostics", cacheKey]);
    expect(JSON.stringify(cached)).toBe("[]");
    if (rawMarker) {
      expect(view.container.textContent).not.toContain(rawMarker);
      expect(warn.mock.calls.flat().join(" ")).not.toContain(rawMarker);
    }
  });

  it.each([
    ["empty-array", []],
    ["empty-rows", { rows: [] }],
    ["null-items", { items: null }],
  ])("真实空列表 %s 只显示空态、不显示格式异常", async (cacheKey, payload) => {
    renderWithClient(<DiagnosticList cacheKey={cacheKey} payload={payload} />);
    expect(await screen.findByText("诚实空态")).toBeInTheDocument();
    expect(screen.queryByText(/响应格式异常/)).not.toBeInTheDocument();
  });

  it("部分坏项与 manual partial 合并为一个安全横幅，Query cache 不枚举原始响应", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const rawMarker = "RAW_SQL_TOKEN_PATH";
    const view = renderWithClient(
      <DiagnosticList
        cacheKey="partial"
        payload={[{ id: 1, name: "保留项" }, { id: rawMarker, name: rawMarker }]}
        partial
      />,
    );

    expect(await screen.findByText("保留项")).toBeInTheDocument();
    expect(screen.getByText("手工部分可用；1 项解析失败，已隐藏")).toBeInTheDocument();
    expect(screen.getAllByText(/解析失败/)).toHaveLength(1);
    expect(view.container.textContent).not.toContain(rawMarker);
    const cached = view.client.getQueryData(["data-block-diagnostics", "partial"]);
    expect(JSON.stringify(cached)).toBe('[{"id":1,"name":"保留项"}]');
    expect(warn.mock.calls.flat().join(" ")).not.toContain(rawMarker);

    view.rerender(
      <QueryClientProvider client={view.client}>
        <DiagnosticList cacheKey="partial" payload={[{ id: 2, name: "后续成功" }]} />
      </QueryClientProvider>,
    );
    await view.client.refetchQueries({ queryKey: ["data-block-diagnostics", "partial"] });
    expect(await screen.findByText("后续成功")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/解析失败/)).not.toBeInTheDocument());
    view.unmount();
    view.client.clear();
    expect(view.client.getQueryCache().getAll()).toHaveLength(0);
  });

  it("全部坏项同时显示格式异常与诚实空态", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    renderWithClient(<DiagnosticList cacheKey="all-dropped" payload={[{ id: "bad" }, { id: false }]} />);

    expect(await screen.findByText("诚实空态")).toBeInTheDocument();
    expect(screen.getByText("响应格式异常；2 项解析失败，已隐藏")).toBeInTheDocument();
  });

  it("parseOr 整对象回退在 empty 前显示安全格式异常提示", () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const schema = z.object({ rows: z.array(itemSchema) });
    const data = parseOr(schema, { rows: "RAW_SECRET" }, { rows: [] });
    render(
      <DataBlock
        query={{ data, isPending: false, isError: false }}
        isEmpty={(value) => value.rows.length === 0}
        empty={<div>整对象诚实空态</div>}
      >
        {() => null}
      </DataBlock>,
    );

    expect(screen.getByText("响应格式异常，已显示安全空态")).toBeInTheDocument();
    expect(screen.getByText("整对象诚实空态")).toBeInTheDocument();
    expect(screen.queryByText("RAW_SECRET")).not.toBeInTheDocument();
  });

  it("没有自动诊断时保留既有 manual partial 行为", () => {
    render(
      <DataBlock
        query={{ data: [{ id: 1 }], isPending: false, isError: false }}
        partial
        partialNote="既有手工提示"
      >
        {() => <div>正常数据</div>}
      </DataBlock>,
    );
    expect(screen.getByText("既有手工提示")).toBeInTheDocument();
    expect(screen.getAllByText("既有手工提示")).toHaveLength(1);
  });
});
