import { describe, expect, it } from "vitest";
import {
  PublicHttpError,
  isAbortError,
  projectPublicAnnouncementMetrics,
  publicDegradeReason,
  publicHttpError,
  publicProviderError,
  publicTaskErrorSummary,
  publicTaskReference,
  toPublicError,
} from "./publicError";

const REFERENCE = `TASK-ERR-${"A".repeat(32)}`;

describe("publicError · default-deny public projection", () => {
  it.each([
    [404, "请求的资源不存在或已失效"],
    [409, "请求冲突，请刷新后重试"],
    [413, "文件过大，超过上传限制"],
    [422, "请求参数不完整，请检查后重试"],
    [503, "服务暂时不可用，请稍后重试"],
    [418, "请求失败，请稍后重试"],
  ])("HTTP %i 只给固定摘要", (status, expected) => {
    expect(publicHttpError(status, "RAW /srv/app.py SQL DSN token secret")).toBe(expected);
  });

  it("HTTP 错误进入 mutation 前只保留公开摘要，前端本地 Error 保持原对象", () => {
    const projected = toPublicError({ status: 500, detail: "RAW /srv SQL token provider" }, "fallback");
    expect(projected).toBeInstanceOf(PublicHttpError);
    expect(projected.message).toBe("服务暂时不可用，请稍后重试");
    expect(projected.message).not.toContain("RAW");
    const local = new Error("当前状态不允许此操作");
    expect(toPublicError(local, "fallback")).toBe(local);
  });

  it("Abort 分类覆盖原生与安全结构，不误判 timeout 或普通错误", () => {
    expect(isAbortError(new DOMException("cancelled", "AbortError"))).toBe(true);
    expect(isAbortError({ name: "AbortError" })).toBe(true);
    expect(isAbortError({ name: "TimeoutError" })).toBe(false);
    expect(isAbortError(new Error("AbortError"))).toBe(false);
  });

  it("只接受严格 task reference；伪造、大小写和过长 token 全拒绝", () => {
    expect(publicTaskReference(`failure ${REFERENCE}`)).toBe(REFERENCE);
    for (const value of [
      `TASK-ERR-${"A".repeat(31)}`,
      `TASK-ERR-${"a".repeat(32)}`,
      `${REFERENCE}F`,
      `XTASK-ERR-${"A".repeat(32)}`,
      `xTASK-ERR-${"A".repeat(32)}`,
    ]) expect(publicTaskReference(value)).toBeNull();
    expect(publicHttpError(503, `traceback ${REFERENCE}`)).toContain(REFERENCE);
  });

  it("failed/cancelled 只保留固定语义与合法 reference", () => {
    expect(publicTaskErrorSummary("failed", `traceback ${REFERENCE}`)).toBe(`任务执行失败，请重试（参考编号 ${REFERENCE}）`);
    expect(publicTaskErrorSummary("cancelled", "RAW secret")).toBe("任务已取消");
    expect(publicTaskErrorSummary("succeeded", "RAW secret")).toBeNull();
  });

  it.each([
    ["provider timeout after 60s RAW-TIMEOUT", "上游响应超时"],
    ["rate limit 429 RAW-RATE", "上游限流,稍后自动恢复"],
    ["503 service unavailable RAW-UNAVAILABLE", "数据源暂不可用"],
    ["404 no data RAW-NODATA", "数据源无本标的数据"],
    ["401 unauthorized token RAW-AUTH", "数据源鉴权失败"],
    ["403 forbidden RAW-FORBIDDEN", "数据源鉴权失败"],
    ["schema parse failed RAW-PARSE", "上游数据解析失败"],
    ["network connection refused RAW-NETWORK", "网络连接失败"],
    ["unexpected provider failure RAW-UNKNOWN", "数据源暂时不可用"],
  ])("provider error 复用既有安全分类：%s", (raw, expected) => {
    const projected = publicProviderError(raw);
    expect(projected).toBe(expected);
    expect(projected).not.toContain(raw);
    expect(projected).not.toContain("RAW-");
  });

  it("provider 空值返回 null，非字符串安全降为通用文案", () => {
    expect(publicProviderError(null)).toBeNull();
    expect(publicProviderError(undefined)).toBeNull();
    expect(publicProviderError("")).toBeNull();
    expect(publicProviderError("   ")).toBeNull();
    expect(publicProviderError({ error: "RAW secret" })).toBe("数据源暂时不可用");
  });

  it("degrade stage 仅给固定分类，不返回输入原文", () => {
    expect(publicDegradeReason({ stage: "sector_digest_llm", reason: "RAW secret" })).toEqual({
      stage: "sector_digest_llm",
      label: "赛道摘要生成暂不可用",
    });
    expect(publicDegradeReason({ stage: "RAW-/srv", reason: "RAW secret" })).toEqual({ stage: "unknown", label: "上游服务暂不可用" });
  });

  it("公告 metrics 只留下有限业务数、已知状态和非负整数页数", () => {
    expect(projectPublicAnnouncementMetrics({
      dividend_ratio: 75,
      revenue_yoy: "9.6",
      parse_status: "parsed",
      page_count: 8,
      parsed_pages: 2,
      pdf_path: "/srv/RAW",
      pdf_url: "https://user:secret@example.test/a.pdf",
      parse_error: "traceback RAW",
      parser: "RAW-parser",
      warnings: ["RAW"],
      score_reasons: ["RAW"],
      evidence_snippets: ["RAW"],
      unknown_scalar: "RAW",
    })).toEqual({ dividend_ratio: 75, parse_status: "解析完成", page_count: 8, parsed_pages: 2 });
  });
});
