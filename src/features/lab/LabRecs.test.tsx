import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { recsListFixture, recommendationStatsFixture } from "@/api/msw/lab-fixtures";
import {
  useEvaluateRecommendations,
  useRecommendations,
  useRecommendationStats,
} from "@/api/hooks/research";
import { useStageByCode } from "@/api/hooks/watchlist";
import { LabRecs, recommendationActionTone } from "./LabRecs";
import { useAuth } from "@/app/auth";

vi.mock("@/api/hooks/research", () => ({
  useRecommendations: vi.fn(),
  useRecommendationStats: vi.fn(),
  useEvaluateRecommendations: vi.fn(),
  isAdminRole: (role?: string | null) => (role ?? "").trim().toLowerCase() === "admin",
}));

vi.mock("@/api/hooks/watchlist", () => ({ useStageByCode: vi.fn() }));
vi.mock("@/app/auth", () => ({ useAuth: vi.fn() }));

vi.mock("@tanstack/react-virtual", () => ({
  useVirtualizer: (opts: { count: number; estimateSize: () => number }) => ({
    getTotalSize: () => opts.count * opts.estimateSize(),
    getVirtualItems: () =>
      Array.from({ length: opts.count }, (_, index) => ({
        index,
        key: index,
        size: opts.estimateSize(),
        start: index * opts.estimateSize(),
      })),
    measureElement: () => {},
  }),
}));

const readyQuery = <T,>(data: T) => ({
  data,
  error: null,
  isPending: false,
  isError: false,
  isFetching: false,
  refetch: vi.fn(),
});

describe("LabRecs · 推荐真值语义", () => {
  beforeEach(() => {
    vi.mocked(useAuth).mockReturnValue({ status: "authed", user: null, role: "ADMIN" });
    vi.mocked(useRecommendations).mockReturnValue(readyQuery(recsListFixture) as never);
    vi.mocked(useRecommendationStats).mockReturnValue(readyQuery(recommendationStatsFixture) as never);
    vi.mocked(useEvaluateRecommendations).mockReturnValue({ isPending: false, mutate: vi.fn() } as never);
    vi.mocked(useStageByCode).mockReturnValue(new Map());
  });

  it("标明 avg_return 未按方向调整，WATCH/HOLD 中性，OPEN 大写命中 info", () => {
    render(<LabRecs />);

    expect(screen.getByText("原始收益(未按方向调整)")).toBeInTheDocument();
    expect(screen.getAllByText("BUY")[0]).toHaveClass("text-bull-text");
    expect(screen.getByText("SELL")).toHaveClass("text-bear-text");
    const watch = screen.getByText("WATCH");
    expect(watch).toHaveClass("bg-sunken", "text-secondary");
    expect(recommendationActionTone("HOLD")).toBe("neutral");
    for (const open of screen.getAllByText("OPEN")) expect(open).toHaveClass("text-info");
  });

  it("ADMIN 大小写不敏感保留评估回填动作", () => {
    vi.mocked(useAuth).mockReturnValue({ status: "authed", user: null, role: "aDmIn" });
    render(<LabRecs />);

    expect(screen.getByRole("button", { name: "评估回填" })).toBeEnabled();
    expect(useEvaluateRecommendations).toHaveBeenCalledWith("aDmIn");
  });

  it("普通 USER 仍可读建议和统计，但不显示评估回填", () => {
    vi.mocked(useAuth).mockReturnValue({ status: "authed", user: null, role: "USER" });
    render(<LabRecs />);

    expect(screen.getByText("AI 建议追踪")).toBeInTheDocument();
    expect(screen.getByText("建议表现")).toBeInTheDocument();
    expect(screen.getByText("原始收益(未按方向调整)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "评估回填" })).not.toBeInTheDocument();
    expect(useEvaluateRecommendations).toHaveBeenCalledWith("USER");
  });
});
