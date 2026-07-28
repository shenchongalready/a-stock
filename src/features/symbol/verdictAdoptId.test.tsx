import { describe, it, expect, vi, afterEach } from "vitest";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { SymbolVerdict } from "./SymbolVerdict";

/**
 * FE-F101-FIX2(BE-018 契约定稿):采纳携带 source_report_id 恒=report_documents.id(=detail
 * 顶层 r.id·恒在);旧 ID 走后端可选 source_legacy_report_id、前端不传(二选一必填·都传=422)。
 * d49e740 的 legacy 传值 + null 禁用已撤——legacy 为 null 的纯新报告照样可采纳。
 */
const navigateSpy = vi.fn();
vi.mock("react-router-dom", async (orig) => {
  const mod = (await orig()) as Record<string, unknown>;
  return { ...mod, useNavigate: () => navigateSpy };
});

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <MemoryRouter>
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    </MemoryRouter>
  );
}

function stubFetch(detail: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const u = String(input instanceof Request ? input.url : input);
      let body: unknown = {};
      if (/\/reports\/\d+/.test(u)) {
        body = detail;
      } else if (u.includes("/reports")) {
        body = [{ id: 306, report_type: "stock_analysis", title: "研判", file_path: null, status: "done", generated_at: "2026-07-01T00:00:00Z", created_at: "2026-07-01T00:00:00Z", user_id: 1, family_id: null, portfolio_id: null }];
      }
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }),
  );
}

const detailBase = {
  id: 306, // report_documents.id——BE-018 后即 source_report_id 本体(恒在)
  legacy_report_id: 141,
  family_id: null,
  user_id: 1,
  portfolio_id: null,
  report_type: "stock_analysis",
  title: "贵州茅台 · 九段研判",
  file_path: null,
  status: "done",
  generated_at: "2026-07-01T00:00:00Z",
  created_at: "2026-07-01T00:00:00Z",
  content_markdown: "## 结论",
  confidence: 0.81,
  sections: [],
};

describe("SymbolVerdict · 采纳 source_report_id = documents.id(BE-018 终形)", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    navigateSpy.mockReset();
  });

  it("点采纳:state 携带 r.id=306(documents.id·非 legacy 141);无 source_legacy_report_id 键(防都传 422)", async () => {
    stubFetch(detailBase);
    render(<SymbolVerdict code="600519.SH" />, { wrapper });
    const btn = await screen.findByText("采纳为决策卡", {}, { timeout: 3000 });
    fireEvent.click(btn);
    await waitFor(() => expect(navigateSpy).toHaveBeenCalled());
    const [, opts] = navigateSpy.mock.calls[0];
    expect(opts.state.adoptFrom.source_report_id).toBe(306);
    expect(opts.state.adoptFrom.source_report_id).not.toBe(141);
    expect("source_legacy_report_id" in opts.state.adoptFrom).toBe(false);
  });

  it("legacy_report_id=null(纯新报告)→ 采纳照常可用(d49e740 禁用已撤·documents.id 恒在)", async () => {
    stubFetch({ ...detailBase, legacy_report_id: null });
    render(<SymbolVerdict code="600519.SH" />, { wrapper });
    const btn = (await screen.findByText("采纳为决策卡", {}, { timeout: 3000 })).closest("button")!;
    expect(btn).not.toBeDisabled();
    expect(btn).not.toHaveAttribute("title");
    fireEvent.click(btn);
    await waitFor(() => expect(navigateSpy).toHaveBeenCalled());
    expect(navigateSpy.mock.calls[0][1].state.adoptFrom.source_report_id).toBe(306);
  });

  it("详情竞态撤回后不显示段数或采纳 CTA，且不泄露正文", async () => {
    stubFetch({
      ...detailBase,
      status: "retracted",
      content_markdown: "LEAK_MARKDOWN",
      sections: [{ key: "leak", title: "LEAK_SECTION", content: "LEAK_CONTENT", status: "ok", missing_reason: null, citations: [] }],
      retracted_at: "2026-07-18T10:00:00+08:00",
      retracted_reason: "治理复核撤回",
    });
    render(<SymbolVerdict code="600519.SH" />, { wrapper });
    expect(await screen.findByText("报告已撤回", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.queryByText("采纳为决策卡")).not.toBeInTheDocument();
    expect(screen.queryByText("1 段")).not.toBeInTheDocument();
    expect(screen.queryByText("LEAK_MARKDOWN")).not.toBeInTheDocument();
    expect(screen.queryByText("LEAK_SECTION")).not.toBeInTheDocument();
  });
});
