import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { EvidenceTabs } from "./EvidenceTabs";

const requests = vi.hoisted(() => [] as string[]);

vi.mock("./evidence/FundTab", () => ({ FundTab: () => { requests.push("fund"); return <div>fund data</div>; } }));
vi.mock("./evidence/ValuationTab", () => ({ ValuationTab: () => { requests.push("valuation"); return <div>valuation data</div>; } }));
vi.mock("./evidence/FundamentalTab", () => ({ FundamentalTab: () => { requests.push("fundamental"); return <div>fundamental data</div>; } }));
vi.mock("./evidence/FactorTab", () => ({ FactorTab: () => { requests.push("factor"); return <div>factor data</div>; } }));
vi.mock("./evidence/PeerTab", () => ({ PeerTab: () => { requests.push("peer"); return <div>peer data</div>; } }));
vi.mock("./evidence/EventTab", () => ({ EventTab: () => { requests.push("event"); return <div>event data</div>; } }));
vi.mock("./evidence/NewsTab", () => ({ NewsTab: () => { requests.push("news"); return <div>news data</div>; } }));

describe("EvidenceTabs 激活挂载", () => {
  beforeEach(() => {
    requests.length = 0;
  });

  it("默认只挂载资金 tab；切换后才挂载对应数据 tab，其他 tab 保持零请求", async () => {
    render(<EvidenceTabs code="600519.SH" />);
    expect(new Set(requests)).toEqual(new Set(["fund"]));
    expect(screen.queryByText("valuation data")).not.toBeInTheDocument();

    fireEvent.mouseDown(screen.getByRole("tab", { name: "估值" }), { button: 0, ctrlKey: false });
    await waitFor(() => expect(screen.getByText("valuation data")).toBeInTheDocument());
    expect(new Set(requests)).toEqual(new Set(["fund", "valuation"]));
    expect(requests).not.toContain("fundamental");
    expect(requests).not.toContain("news");

    fireEvent.mouseDown(screen.getByRole("tab", { name: "新闻研报" }), { button: 0, ctrlKey: false });
    await waitFor(() => expect(screen.getByText("news data")).toBeInTheDocument());
    expect(new Set(requests)).toEqual(new Set(["fund", "valuation", "news"]));
  });
});
