import { loadavg } from "node:os";
import { performance } from "node:perf_hooks";
import { QueryClient, type MutationState } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import { assertNoSensitiveState, auditSensitiveState } from "./sensitiveStateAudit";

const SENSITIVE_AUDIT_FIXTURE_SIZE = 100;
const SENSITIVE_AUDIT_WARMUP_RUNS = 1;
const SENSITIVE_AUDIT_MEASURED_RUNS = 5;
const SENSITIVE_AUDIT_CPU_BUDGET_MS = 20;

function client() {
  return new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: Infinity }, mutations: { retry: false, gcTime: Infinity } },
  });
}

function storage(): Storage {
  const values = new Map<string, string>();
  return {
    get length() { return values.size; },
    clear: () => values.clear(),
    getItem: (key) => values.get(key) ?? null,
    key: (index) => [...values.keys()][index] ?? null,
    removeItem: (key) => { values.delete(key); },
    setItem: (key, value) => { values.set(key, String(value)); },
  };
}

function options(queryClient: QueryClient, sensitive: Array<{ id: string; value: unknown }>) {
  return {
    sensitive,
    queryClient,
    domRoot: document.createElement("div"),
    localStorage: storage(),
    sessionStorage: storage(),
    url: "https://safe.example.test/settings",
    historyState: null,
  };
}

function mutationState(overrides: Partial<MutationState> = {}): MutationState {
  return {
    context: undefined,
    data: undefined,
    error: null,
    failureCount: 0,
    failureReason: null,
    isPaused: false,
    status: "idle",
    variables: undefined,
    submittedAt: 0,
    ...overrides,
  };
}

function addMutation(queryClient: QueryClient, key: readonly unknown[], state: Partial<MutationState>) {
  queryClient.getMutationCache().build(queryClient, {
    mutationKey: key,
    mutationFn: async () => null,
    gcTime: Infinity,
  }, mutationState(state));
}

function assertSafeTestOutput(label: string, value: unknown, markers: readonly string[]): void {
  if (!/^[a-z][a-z.-]+$/.test(label)) throw new Error("敏感审计测试输出标签非法");
  let output: string | undefined;
  try {
    output = typeof value === "string" ? value : JSON.stringify(value);
  } catch {
    throw new Error(`敏感审计测试输出不安全:${label}`);
  }
  if (output === undefined || markers.some((marker) => output.includes(marker)))
    throw new Error(`敏感审计测试输出不安全:${label}`);
}

function expectSafeEqual<T>(label: string, received: T, expected: unknown, markers: readonly string[]): void {
  assertSafeTestOutput(label, received, markers);
  expect(received).toEqual(expected);
}

function captureGuardFailure(action: () => void): string {
  try {
    action();
  } catch (error) {
    return error instanceof Error ? error.message : "敏感审计测试输出不安全:non-error";
  }
  throw new Error("敏感审计测试输出守卫未触发");
}

function measureSensitiveAudit() {
  const queryClient = client();
  const root = document.createElement("main");
  try {
    for (let index = 0; index < SENSITIVE_AUDIT_FIXTURE_SIZE; index += 1) {
      queryClient.setQueryData(["query", index], { value: `safe-${index}` });
      addMutation(queryClient, ["mutation", index], { variables: { value: `safe-${index}` } });
      root.append(document.createElement("span"));
    }
    const cpuStarted = process.cpuUsage();
    const wallStarted = performance.now();
    const findings = auditSensitiveState({
      ...options(queryClient, [{ id: "perf-secret", value: "vault-performance-marker" }]),
      domRoot: root,
    });
    const wallMs = performance.now() - wallStarted;
    const cpu = process.cpuUsage(cpuStarted);
    expectSafeEqual("performance-findings", findings, [], ["vault-performance-marker"]);
    return { cpuMs: (cpu.user + cpu.system) / 1000, wallMs };
  } finally {
    root.replaceChildren();
    queryClient.clear();
  }
}

describe("sensitiveStateAudit", () => {
  it("分别命中 Query/Mutation 的 key、data、variables 与 error", () => {
    const marker = ["vault", "cache", "marker"].join("-");
    const scenarios: Array<[string, (queryClient: QueryClient) => void]> = [
      ["query.key", (qc) => { qc.setQueryData(["query", marker], "safe"); }],
      ["query.data", (qc) => { qc.setQueryData(["query"], { nested: marker }); }],
      ["query.error", (qc) => {
        qc.getQueryCache().build(qc, { queryKey: ["query"], queryFn: async () => null })
          .setState({ error: new Error(marker), status: "error" });
      }],
      ["mutation.key", (qc) => addMutation(qc, ["mutation", marker], {})],
      ["mutation.variables", (qc) => addMutation(qc, ["mutation"], { variables: { nested: marker } })],
      ["mutation.data", (qc) => addMutation(qc, ["mutation"], { data: new Map([["value", marker]]) })],
      ["mutation.error", (qc) => addMutation(qc, ["mutation"], { error: new Error(marker), status: "error" })],
    ];
    for (const [surface, setup] of scenarios) {
      const qc = client();
      setup(qc);
      const findings = auditSensitiveState(options(qc, [{ id: "cache-secret", value: marker }]));
      expectSafeEqual("cache-findings", findings, [
        { id: "cache-secret", surface },
      ], [marker]);
      qc.clear();
    }
  });

  it("命中 Query/Mutation/history/extras 的嵌套 own-property key", () => {
    const markers = ["query", "mutation", "history", "extra"]
      .map((part) => ["vault", part, "property", "marker"].join("-"));
    const qc = client();
    qc.setQueryData(["query"], { [markers[0]]: "safe" });
    addMutation(qc, ["mutation"], { variables: { nested: { [markers[1]]: "safe" } } });
    const findings = auditSensitiveState({
      ...options(qc, markers.map((value, index) => ({ id: `property-${index}`, value }))),
      historyState: { nested: { [markers[2]]: "safe" } },
      extras: { calls: [{ nested: { [markers[3]]: "safe" } }] },
    });
    expectSafeEqual("property-findings", findings, [
      { id: "property-0", surface: "query.data" },
      { id: "property-1", surface: "mutation.variables" },
      { id: "property-2", surface: "history.state" },
      { id: "property-3", surface: "extra:calls" },
    ], markers);
  });

  it("分别命中 DOM text、attribute 与 form control 当前 value", () => {
    const [textValue, attributeValue, attributeName, inputValue] = ["text", "attribute", "data-vault-name-marker", "input"]
      .map((part) => ["vault", part, "marker"].join("-"));
    const root = document.createElement("section");
    const text = document.createElement("p");
    const attribute = document.createElement("div");
    const input = document.createElement("input");
    text.textContent = textValue;
    attribute.setAttribute("data-private", attributeValue);
    attribute.setAttribute(attributeName, "safe");
    input.value = inputValue;
    root.append(text, attribute, input);
    const findings = auditSensitiveState({
      ...options(client(), [
        { id: "dom-text", value: textValue },
        { id: "dom-attribute", value: attributeValue },
        { id: "dom-attribute-name", value: attributeName },
        { id: "dom-input", value: inputValue },
      ]),
      domRoot: root,
    });
    expectSafeEqual("dom-findings", findings, [
      { id: "dom-attribute", surface: "dom.attribute" },
      { id: "dom-attribute-name", surface: "dom.attribute" },
      { id: "dom-input", surface: "dom.value" },
      { id: "dom-text", surface: "dom.text" },
    ], [textValue, attributeValue, attributeName, inputValue]);
  });

  it("命中 storage key/value、URL、history 与命名 extras", () => {
    const values = ["local-key", "local-value", "session-key", "session-value", "url", "history", "extra"]
      .map((part) => ["vault", part, "marker"].join("-"));
    const local = storage();
    const session = storage();
    local.setItem(values[0], "safe");
    local.setItem("safe", values[1]);
    session.setItem(values[2], "safe");
    session.setItem("safe", values[3]);
    const result = auditSensitiveState({
      ...options(client(), values.map((value, index) => ({ id: `surface-${index}`, value }))),
      localStorage: local,
      sessionStorage: session,
      url: `https://safe.example.test/?value=${values[4]}`,
      historyState: { nested: values[5] },
      extras: { toastCalls: [["safe", values[6]]] },
    });
    assertSafeTestOutput("browser-findings", result, values);
    expect(result.map((finding) => finding.surface)).toEqual([
      "localStorage.key", "localStorage.value", "sessionStorage.key", "sessionStorage.value",
      "url", "history.state", "extra:toastCalls",
    ]);
  });

  it("cycle-safe 遍历 Error/Map/Set 且不调用未知 getter", () => {
    const marker = ["vault", "graph", "marker"].join("-");
    const getter = vi.fn(() => { throw new Error("getter must not run"); });
    const graph: Record<string, unknown> = {};
    graph.self = graph;
    graph.error = new Error(marker);
    graph.map = new Map([["safe", marker]]);
    graph.set = new Set([marker]);
    Object.defineProperty(graph, marker, { enumerable: true, get: getter });
    const result = auditSensitiveState({
      ...options(client(), [{ id: "graph-secret", value: marker }]),
      extras: { graph },
    });
    expectSafeEqual("graph-findings", result, [{ id: "graph-secret", surface: "extra:graph" }], [marker]);
    expect(getter).not.toHaveBeenCalled();
  });

  it("合法状态零命中，空值/重复值/非字符串值全部 fail closed", () => {
    const qc = client();
    const absent = "vault-absent-marker";
    const clean = auditSensitiveState(options(qc, [{ id: "clean-secret", value: absent }]));
    expectSafeEqual("clean-findings", clean, [], [absent]);
    expect(() => assertNoSensitiveState(options(qc, [{ id: "clean-secret", value: "vault-absent-marker" }]))).not.toThrow();
    expect(() => auditSensitiveState(options(qc, [{ id: "empty", value: "" }]))).toThrow("值非法:empty");
    expect(() => auditSensitiveState(options(qc, [{ id: "number", value: 42 }]))).toThrow("值非法:number");
    const duplicate = ["vault", "duplicate", "marker"].join("-");
    const duplicateError = captureGuardFailure(() => auditSensitiveState(options(qc, [
      { id: "duplicate-a", value: duplicate },
      { id: "duplicate-b", value: duplicate },
    ])));
    assertSafeTestOutput("duplicate-error", duplicateError, [duplicate]);
    expect(duplicateError).toContain("标识或值重复");
  });

  it("finding 与安全断言错误只含 id/surface，原始 marker 输出为零", () => {
    const marker = ["vault", "output", "marker"].join("-");
    const qc = client();
    qc.setQueryData(["query"], { value: marker });
    const auditOptions = options(qc, [{ id: "output-secret", value: marker }]);
    const findings = auditSensitiveState(auditOptions);
    let message = "";
    try {
      assertNoSensitiveState(auditOptions);
    } catch (error) {
      message = error instanceof Error ? error.message : String(error);
    }
    expectSafeEqual("output-findings", findings, [{ id: "output-secret", surface: "query.data" }], [marker]);
    assertSafeTestOutput("assertion-message", message, [marker]);
    expect(JSON.stringify(findings).match(new RegExp(marker, "g")) ?? []).toHaveLength(0);
    expect(message).toBe("敏感状态驻留:output-secret@query.data");
    expect(message.match(new RegExp(marker, "g")) ?? []).toHaveLength(0);
  });

  it("测试输出守卫以固定安全错误拦截 unsafe finding/message 且不写 console", () => {
    const marker = ["runtime", "unsafe", "output", "marker"].join("-");
    const consoles = (["error", "warn", "log"] as const).map((method) =>
      vi.spyOn(console, method).mockImplementation(() => undefined));
    const failures = [
      captureGuardFailure(() => assertSafeTestOutput("unsafe-finding", [
        { id: "safe-id", surface: `query.${marker}` },
      ], [marker])),
      captureGuardFailure(() => assertSafeTestOutput("unsafe-message", `failure:${marker}`, [marker])),
    ];
    for (const failure of failures) assertSafeTestOutput("guard-error", failure, [marker]);
    expect(failures).toEqual([
      "敏感审计测试输出不安全:unsafe-finding",
      "敏感审计测试输出不安全:unsafe-message",
    ]);
    for (const consoleMock of consoles) expect(consoleMock).not.toHaveBeenCalled();
  });

  it("[sensitive-audit-budget] 100 query + 100 mutation + 100 DOM 节点扫描", () => {
    if (process.env.ASTOCK_SENSITIVE_AUDIT_BUDGET !== "1") {
      const sample = measureSensitiveAudit();
      process.stdout.write(
        `[sensitive-audit] cpu=${sample.cpuMs.toFixed(3)}ms wall=${sample.wallMs.toFixed(3)}ms\n`,
      );
      return;
    }

    const loadStart = loadavg();
    for (let index = 0; index < SENSITIVE_AUDIT_WARMUP_RUNS; index += 1) measureSensitiveAudit();
    const samples = Array.from({ length: SENSITIVE_AUDIT_MEASURED_RUNS }, measureSensitiveAudit);
    const loadEnd = loadavg();
    const cpuSamples = samples.map((sample) => sample.cpuMs);
    const wallSamples = samples.map((sample) => sample.wallMs);
    const sortedCpuMs = [...cpuSamples].sort((left, right) => left - right);
    const medianCpuMs = sortedCpuMs[2];
    const maxCpuMs = sortedCpuMs.at(-1) ?? Number.POSITIVE_INFINITY;
    const wallTotalMs = wallSamples.reduce((total, value) => total + value, 0);
    const telemetry =
      `cpu=${JSON.stringify(cpuSamples)}ms median=${medianCpuMs.toFixed(3)}ms ` +
      `max=${maxCpuMs.toFixed(3)}ms wall=${JSON.stringify(wallSamples)}ms ` +
      `wallTotal=${wallTotalMs.toFixed(3)}ms loadStart=${JSON.stringify(loadStart)} ` +
      `loadEnd=${JSON.stringify(loadEnd)}`;
    process.stdout.write(`[sensitive-audit-budget] ${telemetry}\n`);
    expect(medianCpuMs).toBeLessThan(SENSITIVE_AUDIT_CPU_BUDGET_MS);
  });
});
