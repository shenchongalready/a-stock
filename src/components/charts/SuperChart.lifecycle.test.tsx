import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useUIStore } from "@/state/uiStore";
import { SuperChart } from "./SuperChart";

const fitContent = vi.fn();
const setData = vi.fn();
const createPriceLine = vi.fn();
const addSeries = vi.fn(() => ({ setData, createPriceLine }));
const chartInstances: Array<{ remove: ReturnType<typeof vi.fn>; canvas: HTMLCanvasElement }> = [];
const mutationObserverCreated = vi.fn();
let activeResizeObservers = 0;

class ResizeObserverStub {
  private active = true;
  constructor(_callback: ResizeObserverCallback) { activeResizeObservers += 1; }
  observe() {}
  unobserve() {}
  disconnect() {
    if (!this.active) return;
    this.active = false;
    activeResizeObservers -= 1;
  }
}

class MutationObserverStub {
  constructor(_callback: MutationCallback) { mutationObserverCreated(); }
  observe() {}
  disconnect() {}
  takeRecords(): MutationRecord[] { return []; }
}

const createChart = vi.fn((container: HTMLElement, _options: unknown) => {
  const canvas = document.createElement("canvas");
  const observer = new ResizeObserver(() => undefined);
  observer.observe(container);
  container.append(canvas);
  const remove = vi.fn(() => {
    observer.disconnect();
    canvas.remove();
  });
  chartInstances.push({ remove, canvas });
  return {
    addSeries,
    priceScale: () => ({ applyOptions: vi.fn() }),
    timeScale: () => ({ fitContent }),
    remove,
  };
});

vi.mock("lightweight-charts", () => ({
  createChart: (container: HTMLElement, options: unknown) => createChart(container, options),
  ColorType: { Solid: "solid" },
  LineSeries: "line",
  CandlestickSeries: "candlestick",
  HistogramSeries: "histogram",
  LineStyle: { Dashed: "dashed" },
}));

describe("SuperChart lifecycle", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    chartInstances.length = 0;
    activeResizeObservers = 0;
    vi.stubGlobal("ResizeObserver", ResizeObserverStub);
    vi.stubGlobal("MutationObserver", MutationObserverStub);
    useUIStore.setState({ theme: "light", resolvedTheme: "light" });
    const root = document.documentElement;
    root.style.setProperty("--bull", "rgb(220, 30, 30)");
    root.style.setProperty("--bear", "rgb(20, 150, 90)");
    root.style.setProperty("--text-primary", "rgb(20, 20, 20)");
    root.style.setProperty("--text-meta", "rgb(90, 90, 90)");
    root.style.setProperty("--info", "rgb(30, 120, 220)");
    root.style.setProperty("--chart-grid", "rgba(0, 0, 0, 0.08)");
    root.style.setProperty("--chart-axis", "rgba(0, 0, 0, 0.12)");
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("数据变化和卸载时逐个清理图表实例", () => {
    const first = [{ time: "2026-07-18" as const, value: 10 }];
    const second = [{ time: "2026-07-19" as const, value: 11 }];
    const view = render(<SuperChart kind="line" line={first} />);

    expect(createChart).toHaveBeenCalledTimes(1);
    expect(chartInstances[0].remove).not.toHaveBeenCalled();

    view.rerender(<SuperChart kind="line" line={second} />);
    expect(chartInstances[0].remove).toHaveBeenCalledTimes(1);
    expect(createChart).toHaveBeenCalledTimes(2);

    view.unmount();
    expect(chartInstances[1].remove).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll("canvas")).toHaveLength(0);
    expect(activeResizeObservers).toBe(0);
  });

  it("system preference 不变而 resolved theme 改变时精确重建一次且保留原数据", () => {
    const points = [{ time: "2026-07-18" as const, value: 10 }];
    useUIStore.setState({ theme: "system", resolvedTheme: "light" });
    const view = render(<SuperChart kind="line" line={points} />);

    document.documentElement.style.setProperty("--chart-grid", "rgba(255, 255, 255, 0.16)");
    document.documentElement.style.setProperty("--chart-axis", "rgba(255, 255, 255, 0.24)");
    act(() => useUIStore.getState().syncSystemTheme(true));

    expect(useUIStore.getState().theme).toBe("system");
    expect(useUIStore.getState().resolvedTheme).toBe("dark");
    expect(createChart).toHaveBeenCalledTimes(2);
    expect(chartInstances[0].remove).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll("canvas")).toHaveLength(1);
    expect(activeResizeObservers).toBe(1);
    expect(setData).toHaveBeenNthCalledWith(1, points);
    expect(setData).toHaveBeenNthCalledWith(2, points);
    expect(createChart.mock.calls[1][1]).toMatchObject({
      grid: {
        vertLines: { color: "rgba(255, 255, 255, 0.16)" },
        horzLines: { color: "rgba(255, 255, 255, 0.16)" },
      },
      rightPriceScale: { borderColor: "rgba(255, 255, 255, 0.24)" },
      timeScale: { borderColor: "rgba(255, 255, 255, 0.24)" },
    });

    view.unmount();
    expect(chartInstances[1].remove).toHaveBeenCalledTimes(1);
    expect(document.querySelectorAll("canvas")).toHaveLength(0);
    expect(activeResizeObservers).toBe(0);
    expect(mutationObserverCreated).not.toHaveBeenCalled();
  });

  it("空态不创建图表实例", () => {
    render(<SuperChart kind="line" line={[]} />);
    expect(createChart).not.toHaveBeenCalled();
  });
});
