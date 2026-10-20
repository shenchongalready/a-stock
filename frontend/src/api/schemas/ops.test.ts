import { describe, it, expect } from "vitest";
import { dataSyncStrategySchema, schedulerStatusSchema } from "./ops";

/** 镜像真后端 SchedulerJob(response_models:cron_weekdays list[int]|None)。 */
const job = (over: Record<string, unknown> = {}) => ({
  name: "premarket_brief",
  description: "盘前简报生成",
  enabled: true,
  cron_hour: 8,
  cron_minute: 0,
  cron_weekdays: [0, 1, 2, 3, 4],
  interval_seconds: null,
  skip_holidays: true,
  max_retries: 3,
  last_run_at: "2026-07-10 08:30",
  next_run_at: "2026-07-11 08:00",
  schedule_summary: "每工作日 08:00",
  args: {},
  ...over,
});

describe("schedulerStatusSchema · FE-BUG-CRON(cron_weekdays 真形=int 数组不整体回退)", () => {
  it("真形响应(cron_weekdays=[0..4])parse 成功,jobs 全存活——旧 z.string() 炸整包致「0 项·0 启用」的根因固化", () => {
    const r = schedulerStatusSchema.parse({ running: true, jobs: [job(), job({ name: "dragon_tiger_fetch", enabled: false })] });
    expect(r.jobs).toHaveLength(2);
    expect(r.jobs[0].cron_weekdays).toEqual([0, 1, 2, 3, 4]);
    expect(r.jobs.filter((j) => j.enabled).length).toBe(1);
  });

  it("兼容旧串形('1-5')与 null", () => {
    const r = schedulerStatusSchema.parse({ running: true, jobs: [job({ cron_weekdays: "1-5" }), job({ cron_weekdays: null })] });
    expect(r.jobs).toHaveLength(2);
  });
});

describe("dataSyncStrategySchema · FE-CONSUME-050 coverage snapshot", () => {
  const audit = {
    generated_at: "2026-07-16T09:30:00+08:00",
    source_latest_date: "2026-07-15",
    status: "WARN",
    datasets: [{ key: "daily" }],
    status_counts: { OK: 1 },
    coverage_issues: [{ key: "moneyflow" }],
  };

  it("显式解析 snapshot 与四个 strategy audit 元字段", () => {
    const parsed = dataSyncStrategySchema.parse({
      policies: [{ key: "daily" }],
      audit,
      audit_available: true,
      audit_source: "coverage_snapshot",
      audit_generated_at: audit.generated_at,
      refresh_hint: "POST /admin/data-sync/coverage-snapshot/async",
    });
    expect(parsed.audit?.source_latest_date).toBe("2026-07-15");
    expect(parsed.audit?.coverage_issues).toHaveLength(1);
    expect(parsed.audit_source).toBe("coverage_snapshot");
  });

  it("audit=null 可解析;装饰字段漂移只退 null,不放倒 policies", () => {
    const parsed = dataSyncStrategySchema.parse({ policies: [{ key: "daily" }], audit: null, audit_available: "unknown", audit_source: "legacy" });
    expect(parsed.policies).toHaveLength(1);
    expect(parsed.audit).toBeNull();
    expect(parsed.audit_available).toBeNull();
    expect(parsed.audit_source).toBeNull();
  });
});
