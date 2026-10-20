import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

const probes = vi.hoisted(() => ({ quotes: {} as Record<string, unknown> }));

vi.mock("@/api/quote-center", () => ({ useQuotes: () => probes.quotes }));
vi.mock("@/api/hooks/accounts", () => ({ useAccountOverview: () => ({ data: undefined }) }));

import { CommandStrip } from "./CommandStrip";

function renderStrip() {
  return render(
    <MemoryRouter>
      <CommandStrip />
    </MemoryRouter>,
  );
}

describe("CommandStrip 报价真态", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-07-20T14:59:30+08:00"));
    probes.quotes = {};
  });

  afterEach(() => vi.useRealTimers());

  it("收到全错误对象立即进入非 live 不可用态，并显示真实来源/刷新频率", async () => {
    probes.quotes = {
      "000001.SH": { ts_code: "000001.SH", status: "ERROR:UPSTREAM", price: 3287.41 },
      "399001.SZ": { ts_code: "399001.SZ", status: "NOT_FOUND", price: null },
    };
    const { container } = renderStrip();

    expect(screen.getByText("实时指数行情异常")).toBeInTheDocument();
    expect(screen.getByText("大盘行情")).toBeInTheDocument();
    expect(screen.getByText(/腾讯行情 · 约 5 秒刷新/)).toBeInTheDocument();
    expect(container.querySelector(".animate-pulse")).toBeNull();
  });

  it("混合状态仅 OK+有价驱动 live，非 OK 单卡显原因", () => {
    probes.quotes = {
      "000001.SH": { ts_code: "000001.SH", status: "OK", price: 3287.41, chg: 18.62, pct_chg: 0.57, quote_time: "2026-07-20T14:59:00" },
      "399001.SZ": { ts_code: "399001.SZ", status: "SUSPENDED", price: 10142.8, chg: 0, pct_chg: 0 },
      "399006.SZ": { ts_code: "399006.SZ", status: "ERROR:TIMEOUT", price: 2061.55 },
    };
    const { container } = renderStrip();

    expect(screen.getByText("实时大盘")).toBeInTheDocument();
    expect(screen.getByText("停牌")).toBeInTheDocument();
    expect(screen.getByText("行情异常")).toBeInTheDocument();
    expect(container.querySelector(".animate-pulse")).not.toBeNull();
  });

  it("OK 的 0/负价格不脉冲、不展示原值或派生值", async () => {
    probes.quotes = {
      "000001.SH": { ts_code: "000001.SH", status: "OK", price: 0, chg: 0, pct_chg: 0 },
      "399001.SZ": { ts_code: "399001.SZ", status: "OK", price: -3, chg: -1, pct_chg: -25 },
    };
    const { container } = renderStrip();

    expect(screen.getByText("实时指数行情异常")).toBeInTheDocument();
    expect(screen.getByText("大盘行情")).toBeInTheDocument();
    expect(container.querySelector(".animate-pulse")).toBeNull();
    expect(screen.queryByText("0.00")).toBeNull();
    expect(screen.queryByText("-3.00")).toBeNull();
    expect(screen.queryByText("-25.00%")).toBeNull();
  });

  it("14:59 合法报价跨 15:00 自动转收盘价，冻结价格仍保留", async () => {
    vi.setSystemTime(new Date("2026-07-20T14:59:59+08:00"));
    probes.quotes = {
      "000001.SH": { ts_code: "000001.SH", status: "OK", price: 3287.41, chg: 18.62, pct_chg: 0.57, quote_time: "2026-07-20T14:59:59" },
    };
    const { container } = renderStrip();
    expect(screen.getByText("实时大盘")).toBeInTheDocument();
    expect(container.querySelector(".animate-pulse")).not.toBeNull();

    await act(async () => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.getByText("大盘行情")).toBeInTheDocument();
    expect(screen.getByText("收盘价")).toBeInTheDocument();
    expect(screen.getByText("3,287.41")).toBeInTheDocument();
    expect(container.querySelector(".animate-pulse")).toBeNull();
  });
});
