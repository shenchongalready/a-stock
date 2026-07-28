import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { loadavg, tmpdir } from "node:os";
import { performance } from "node:perf_hooks";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";
import {
  auditRouteSources,
  formatRouteAuditFindings,
  readProductionSources,
  readRouteManifest,
  type AuditSource,
  type DynamicRouteAllowance,
  type ManifestRoute,
  type TransportAllowance,
} from "./apiRouteAudit";
import { ROUTE_AUDIT_DYNAMIC_ALLOWLIST, ROUTE_AUDIT_TRANSPORT_ALLOWLIST } from "./apiRouteAuditAllowlist";

const SOURCE = "src/api/hooks/example.ts";
const ROUTE_AUDIT_WARMUP_RUNS = 1;
const ROUTE_AUDIT_MEASURED_RUNS = 5;
const ROUTE_AUDIT_CPU_BUDGET_MS = 1_000;

type RouteAuditResult = ReturnType<typeof auditRouteSources>;

interface RouteAuditMeasurement {
  result: RouteAuditResult;
  cpuMs: number;
  wallMs: number;
}

function audit(text: string, routes: ManifestRoute[], allowlist: DynamicRouteAllowance[] = [], transport: TransportAllowance[] = []) {
  return auditRouteSources([{ path: SOURCE, text }], routes, allowlist, transport);
}

function measureRouteAudit(sources: AuditSource[], routes: ManifestRoute[]): RouteAuditMeasurement {
  const wallStarted = performance.now();
  const cpuStarted = process.cpuUsage();
  const result = auditRouteSources(
    sources,
    routes,
    ROUTE_AUDIT_DYNAMIC_ALLOWLIST,
    ROUTE_AUDIT_TRANSPORT_ALLOWLIST,
  );
  const cpuUsage = process.cpuUsage(cpuStarted);
  return {
    result,
    cpuMs: (cpuUsage.user + cpuUsage.system) / 1_000,
    wallMs: performance.now() - wallStarted,
  };
}

function expectRouteAuditCorrectness(
  result: RouteAuditResult,
  routes: ManifestRoute[],
  stable?: RouteAuditResult,
) {
  expect(result.findings, formatRouteAuditFindings(result.findings)).toEqual([]);
  expect(result.apiCallCount).toBeGreaterThan(0);
  expect(result.manifestRouteCount).toBe(routes.length);
  expect(result.manifestRouteCount).toBeGreaterThan(0);
  expect(result.usedDynamicAllowances).toEqual(ROUTE_AUDIT_DYNAMIC_ALLOWLIST);
  if (stable) {
    expect(result.apiCallCount).toBe(stable.apiCallCount);
    expect(result.manifestRouteCount).toBe(stable.manifestRouteCount);
    expect(result.usedDynamicAllowances).toEqual(stable.usedDynamicAllowances);
  }
}

function telemetry(values: number[]): string {
  return `[${values.map((value) => value.toFixed(1)).join(",")}]`;
}

function readManifest(value: unknown) {
  const directory = mkdtempSync(join(tmpdir(), "api-route-manifest-"));
  const file = join(directory, "manifest.json");
  try {
    writeFileSync(file, JSON.stringify(value));
    return readRouteManifest(file);
  } finally {
    rmSync(directory, { force: true, recursive: true });
  }
}

describe("生产 API route AST 守卫", () => {
  it("匹配 literal/template、异名动态段、query 与 del→DELETE", () => {
    const result = audit(`
      export function load(code: string, limit: number, id: number) {
        api.get("/api/news?limit=20");
        api.get(\`/stocks/\${code}\`);
        api.get(\`/stocks/\${code}/daily-quotes?limit=\${limit}\`);
        api.del(\`/themes/\${id}\`);
      }
    `, [
      { method: "GET", path: "/news" },
      { method: "GET", path: "/stocks/{ts_code}" },
      { method: "GET", path: "/stocks/{symbol}/daily-quotes" },
      { method: "DELETE", path: "/themes/{theme_id}" },
    ]);
    expect(result.apiCallCount).toBe(4);
    expect(result.findings).toEqual([]);
  });

  it.each([
    ["不存在 path", 'api.get("/missing")', [{ method: "GET", path: "/existing" }]],
    ["GET/POST 错位", 'api.get("/news")', [{ method: "POST", path: "/news" }]],
    ["后端 route 被删除", 'api.post("/reports/run")', [{ method: "POST", path: "/reports" }]],
    ["动态段位置错误", "api.get(`/stocks/daily/${code}`)", [{ method: "GET", path: "/stocks/{ts_code}/daily" }]],
  ] as Array<[string, string, ManifestRoute[]]>)("%s 时 fail closed 并给最近候选", (_name, call, routes) => {
    const result = audit(`export function load(code: string) { ${call}; }`, routes);
    expect(result.findings).toHaveLength(1);
    expect(result.findings[0]).toMatchObject({ source: SOURCE, line: 1 });
    expect(result.findings[0].nearestRoute).not.toBe("");
  });

  it("宽 MSW handler 不会掩盖错误生产 route", () => {
    const sources: AuditSource[] = [
      { path: SOURCE, text: 'export function load() { api.get("/ghost"); }' },
      { path: "src/api/msw/handlers.ts", text: 'http.all("*", () => HttpResponse.json({}));' },
    ];
    const result = auditRouteSources(sources, [{ method: "GET", path: "/news" }]);
    expect(result.apiCallCount).toBe(1);
    expect(result.findings).toHaveLength(1);
    expect(result.findings[0].expression).toBe('"/ghost"');
  });

  it("unresolved identifier 未登记失败，有限双路由 allowlist 通过", () => {
    const text = "export function load(endpoint: string) { return api.post(endpoint, {}); }";
    const routes: ManifestRoute[] = [
      { method: "POST", path: "/reports/premarket/generate/async" },
      { method: "POST", path: "/workflows/event-driven-report/async" },
    ];
    expect(audit(text, routes).findings[0].message).toContain("静态无法求值");
    const allowlist: DynamicRouteAllowance[] = routes.map((route) => ({
      ...route,
      sourceOwner: `${SOURCE}#load`,
      expression: "endpoint",
      reason: "调用方只传两个具名 endpoint",
    }));
    const allowed = audit(text, routes, allowlist);
    expect(allowed.findings).toEqual([]);
    expect(allowed.usedDynamicAllowances).toEqual(allowlist);
  });

  it("有限动态模板只按逐项 allowlist 放行固定尾段", () => {
    const text = "export function choose(id: number, intent: string) { return api.post(`/admin/themes/${id}/${intent}`, {}); }";
    const routes: ManifestRoute[] = [
      { method: "POST", path: "/admin/themes/{theme_id}/adopt" },
      { method: "POST", path: "/admin/themes/{theme_id}/reject" },
    ];
    const allowlist: DynamicRouteAllowance[] = routes.map((route) => ({
      method: route.method,
      path: route.path.replace("{theme_id}", "{}"),
      sourceOwner: `${SOURCE}#choose`,
      expression: "`/admin/themes/${id}/${intent}`",
      reason: "intent 是有限联合",
    }));
    expect(audit(text, routes).findings).toHaveLength(1);
    expect(audit(text, routes, allowlist).findings).toEqual([]);
  });

  it("没有实际调用的 allowlist 必须判过期", () => {
    const allowance: DynamicRouteAllowance = {
      method: "GET",
      path: "/news",
      sourceOwner: `${SOURCE}#load`,
      expression: '"/news"',
      reason: "过期样例",
    };
    const result = audit("export function load() { return null; }", [{ method: "GET", path: "/news" }], [allowance]);
    expect(result.findings).toEqual([expect.objectContaining({ message: expect.stringContaining("过期 allowlist") })]);
  });

  it("缺 expression 的 allowlist 不能放行", () => {
    const text = "export function load(endpoint: string) { return api.get(endpoint); }";
    const invalid: DynamicRouteAllowance[] = [{
      method: "GET", path: "/news", sourceOwner: `${SOURCE}#load`, reason: "缺表达式样例",
    } as unknown as DynamicRouteAllowance];
    const result = audit(text, [{ method: "GET", path: "/news" }], invalid);
    expect(result.findings.map((item) => item.message)).toEqual([
      expect.stringContaining("未登记有限 allowlist"),
      expect.stringContaining("非法 allowlist"),
    ]);
  });

  it("同一 owner 只放行登记的精确参数表达式", () => {
    const routes: ManifestRoute[] = [{ method: "POST", path: "/reports/premarket/generate/async" }];
    const allowance: DynamicRouteAllowance = {
      method: "POST",
      path: "/reports/premarket/generate/async",
      sourceOwner: `${SOURCE}#load`,
      expression: "endpoint",
      reason: "endpoint 是具名有限分发",
    };
    const result = audit(`
      export function load(endpoint: string, otherEndpoint: string) {
        api.post(endpoint, {});
        api.post(otherEndpoint, {});
      }
    `, routes, [allowance]);
    expect(result.usedDynamicAllowances).toEqual([allowance]);
    expect(result.findings).toEqual([expect.objectContaining({ expression: "otherEndpoint" })]);
  });

  it.each([
    ["增加包装", "(endpoint)"],
    ["更换变量", "otherEndpoint"],
    ["更换模板形态", "`/reports/${kind}`"],
  ])("参数表达式%s后旧 allowlist 必须失败", (_name, expression) => {
    const allowance: DynamicRouteAllowance = {
      method: "POST",
      path: "/reports/premarket/generate/async",
      sourceOwner: `${SOURCE}#load`,
      expression: "endpoint",
      reason: "只登记原始 endpoint 表达式",
    };
    const result = audit(`export function load(endpoint: string, otherEndpoint: string, kind: string) {
      return api.post(${expression}, {});
    }`, [{ method: "POST", path: "/reports/premarket/generate/async" }], [allowance]);
    expect(result.findings).toEqual([
      expect.objectContaining({ expression }),
      expect.objectContaining({ message: expect.stringContaining("过期 allowlist") }),
    ]);
  });

  it("client.ts 外的 fetch/XMLHttpRequest/axios 与生产反向 import 全部失败", () => {
    const sources: AuditSource[] = [
      { path: "src/api/client.ts", text: 'export function request() { return fetch("/api/news"); }' },
      {
        path: SOURCE,
        text: `
          import http from "axios";
          import { auditRouteSources } from "@/test/apiRouteAudit";
          export function rogue() {
            globalThis.fetch("/api/news");
            window["fetch"]("/api/news");
            new window.XMLHttpRequest();
            http.get("/api/news");
          }
        `,
      },
    ];
    const result = auditRouteSources(sources, [{ method: "GET", path: "/news" }]);
    expect(result.findings.map((item) => item.method).sort()).toEqual(["IMPORT", "XMLHttpRequest", "axios", "fetch", "fetch"].sort());
    expect(result.findings.every((item) => item.source === SOURCE)).toBe(true);
  });

  it("逐调用非后端 transport allowlist 可通过，删除调用后立即过期", () => {
    const text = 'export function status() { return fetch("https://status.example.test"); }';
    const allowance: TransportAllowance = {
      kind: "fetch",
      sourceOwner: `${SOURCE}#status`,
      expression: 'fetch("https://status.example.test")',
      reason: "有限只读状态页",
    };
    expect(audit(text, [], [], [allowance]).findings).toEqual([]);
    expect(audit("export function status() { return null; }", [], [], [allowance]).findings[0].message).toContain("过期 transport allowlist");
  });

  it("axios named imports、create 实例、namespace/default alias 均不能绕过", () => {
    const result = auditRouteSources([{ path: SOURCE, text: `
      import axios, { get as request, post } from "axios";
      import * as axiosNs from "axios";
      export function rogue() {
        request("/named-get");
        post("/named-post");
        const http = axios.create({ baseURL: "/api" });
        http.get("/instance");
        axiosNs.put("/namespace");
        axios.patch("/default");
      }
    ` }], []);
    expect(result.findings).toHaveLength(5);
    expect(result.findings.every((item) => item.method === "axios")).toBe(true);
    expect(result.findings.map((item) => item.expression)).toEqual([
      'request("/named-get")',
      'post("/named-post")',
      'http.get("/instance")',
      'axiosNs.put("/namespace")',
      'axios.patch("/default")',
    ]);
  });

  it("axios named import 只能由逐调用精确 allowlist 放行且删除后过期", () => {
    const text = 'import { get as request } from "axios"; export function load() { return request("/news"); }';
    const allowance: TransportAllowance = {
      kind: "axios",
      sourceOwner: `${SOURCE}#load`,
      expression: 'request("/news")',
      reason: "具名非后端读取",
    };
    expect(audit(text, [], [], [allowance]).findings).toEqual([]);
    const deleted = 'import { get as request } from "axios"; export function load() { return null; }';
    expect(audit(deleted, [], [], [allowance]).findings[0].message).toContain("过期 transport allowlist");
  });

  it.each([
    ["缺 schema_version", { routes: [] }],
    ["null schema_version", { schema_version: null, routes: [] }],
    ["字符串 schema_version", { schema_version: "1", routes: [] }],
    ["未知 schema_version", { schema_version: 2, routes: [] }],
  ])("manifest %s 时 fail closed", (_name, value) => {
    expect(() => readManifest(value)).toThrow("schema_version 必须为 1");
  });

  it("manifest routes、method 与 path 继续严格校验", () => {
    expect(() => readManifest({ schema_version: 1, routes: null })).toThrow("routes 数组");
    expect(() => readManifest({ schema_version: 1, routes: [{ method: "TRACE", path: "/news" }] })).toThrow("method/path");
    expect(() => readManifest({ schema_version: 1, routes: [{ method: "GET", path: 1 }] })).toThrow("method/path");
    expect(readManifest({ schema_version: 1, routes: [{ method: "GET", path: "/news" }] })).toEqual([
      { method: "GET", path: "/news" },
    ]);
  });

  it("失败报告含相对路径、行号、method、原表达式与最近 route，且无绝对路径", () => {
    const result = audit('\nexport function load() { api.get("/newz"); }', [{ method: "GET", path: "/news" }]);
    const report = formatRouteAuditFindings(result.findings);
    expect(report).toContain(`${SOURCE}:2 GET "/newz"`);
    expect(report).toContain("最近候选 route：GET /news");
    expect(report).not.toContain(process.cwd());
  });

  it("独立仓缺 manifest、错误 root 与旧 owner 全部 fail closed", () => {
    expect(() => readRouteManifest(resolve(process.cwd(), "contracts/backend/missing.json"))).toThrow();
    expect(() => readProductionSources(resolve(process.cwd(), "src"))).toThrow();
    const legacyAllowance: DynamicRouteAllowance = {
      method: "POST",
      path: "/reports/premarket/generate/async",
      sourceOwner: "web/src/api/hooks/example.ts#load",
      expression: "endpoint",
      reason: "旧单仓 owner 不得继续放行",
    };
    const result = audit(
      "export function load(endpoint: string) { return api.post(endpoint, {}); }",
      [{ method: "POST", path: "/reports/premarket/generate/async" }],
      [legacyAllowance],
    );
    expect(result.findings.map((item) => item.message)).toEqual([
      expect.stringContaining("未登记有限 allowlist"),
      expect.stringContaining("非法 allowlist"),
    ]);
  });

  it("[route-audit-budget] 扫描真实生产调用并只读对拍 manifest", () => {
    const repoRoot = resolve(process.cwd());
    const routes = readRouteManifest(resolve(repoRoot, "contracts/backend/api-route-manifest.json"));
    const sources = readProductionSources(repoRoot);
    if (process.env.ASTOCK_ROUTE_AUDIT_BUDGET !== "1") {
      const sample = measureRouteAudit(sources, routes);
      expectRouteAuditCorrectness(sample.result, routes);
      console.info(
        `[route-audit] calls=${sample.result.apiCallCount} manifest=${sample.result.manifestRouteCount} `
        + `allowlist=${sample.result.usedDynamicAllowances.length} cpu=${sample.cpuMs.toFixed(1)}ms `
        + `wall=${sample.wallMs.toFixed(1)}ms load=${telemetry(loadavg())}`,
      );
      return;
    }

    const warmups = Array.from(
      { length: ROUTE_AUDIT_WARMUP_RUNS },
      () => measureRouteAudit(sources, routes),
    );
    expect(warmups).toHaveLength(1);
    expectRouteAuditCorrectness(warmups[0].result, routes);

    const loadStarted = loadavg();
    const wallStarted = performance.now();
    const measurements = Array.from(
      { length: ROUTE_AUDIT_MEASURED_RUNS },
      () => measureRouteAudit(sources, routes),
    );
    const wallTotalMs = performance.now() - wallStarted;
    const loadEnded = loadavg();
    expect(measurements).toHaveLength(5);
    measurements.forEach((sample, index) => {
      expect(sample.result).not.toBe(index === 0 ? warmups[0].result : measurements[index - 1].result);
      expectRouteAuditCorrectness(sample.result, routes, warmups[0].result);
    });

    const cpuSamples = measurements.map((sample) => sample.cpuMs);
    const wallSamples = measurements.map((sample) => sample.wallMs);
    const sortedCpuMs = [...cpuSamples].sort((left, right) => left - right);
    const medianCpuMs = sortedCpuMs[2];
    const maxCpuMs = Math.max(...cpuSamples);
    console.info(
      `[route-audit-budget] calls=${warmups[0].result.apiCallCount} `
      + `manifest=${warmups[0].result.manifestRouteCount} warmupCpu=${warmups[0].cpuMs.toFixed(1)}ms `
      + `cpu=${telemetry(cpuSamples)}ms median=${medianCpuMs.toFixed(1)}ms max=${maxCpuMs.toFixed(1)}ms `
      + `wall=${telemetry(wallSamples)}ms wallTotal=${wallTotalMs.toFixed(1)}ms `
      + `loadStart=${telemetry(loadStarted)} loadEnd=${telemetry(loadEnded)}`,
    );
    expect(medianCpuMs).toBeLessThan(ROUTE_AUDIT_CPU_BUDGET_MS);
  });
});
