import type { QueryClient } from "@tanstack/react-query";

interface SensitiveFinding {
  id: string;
  surface: string;
}

interface SensitiveDescriptor {
  id: string;
  value: unknown;
}

interface SensitiveAuditOptions {
  sensitive: readonly SensitiveDescriptor[];
  queryClient: QueryClient;
  domRoot?: (ParentNode & Node) | null;
  localStorage?: Storage | null;
  sessionStorage?: Storage | null;
  url?: string | null;
  historyState?: unknown;
  extras?: Readonly<Record<string, unknown>>;
}

interface SensitiveToken {
  id: string;
  value: string;
}

const SAFE_NAME = /^[A-Za-z][A-Za-z0-9._:-]{0,63}$/;

function descriptors(value: object): PropertyDescriptorMap {
  try {
    return Object.getOwnPropertyDescriptors(value);
  } catch {
    throw new Error("敏感状态审计无法安全遍历状态");
  }
}

function validateSensitive(values: readonly SensitiveDescriptor[]): SensitiveToken[] {
  if (values.length === 0) throw new Error("敏感状态审计需要至少一个安全标识");
  const ids = new Set<string>();
  const secrets = new Set<string>();
  return values.map(({ id, value }) => {
    if (!SAFE_NAME.test(id)) throw new Error("敏感状态审计收到非法安全标识");
    if (typeof value !== "string" || value.length === 0) throw new Error(`敏感状态审计值非法:${id}`);
    if (id.includes(value)) throw new Error("敏感状态审计标识不得包含原始值");
    if (ids.has(id) || secrets.has(value)) throw new Error("敏感状态审计标识或值重复");
    ids.add(id);
    secrets.add(value);
    return { id, value };
  });
}

function scanValue(value: unknown, tokens: readonly SensitiveToken[], hit: (id: string) => void): void {
  const seen = new WeakSet<object>();
  const visit = (current: unknown) => {
    if (typeof current === "string") {
      for (const token of tokens) if (current.includes(token.value)) hit(token.id);
      return;
    }
    if (typeof current !== "object" || current === null || seen.has(current)) return;
    seen.add(current);
    if (current instanceof Map) {
      for (const [key, item] of Map.prototype.entries.call(current) as MapIterator<[unknown, unknown]>) {
        visit(key);
        visit(item);
      }
      return;
    }
    if (current instanceof Set) {
      for (const item of Set.prototype.values.call(current) as SetIterator<unknown>) visit(item);
      return;
    }
    const properties = descriptors(current);
    for (const propertyName of Reflect.ownKeys(properties)) {
      if (typeof propertyName === "string") visit(propertyName);
      const property = Object.getOwnPropertyDescriptor(properties, propertyName);
      const descriptor = property && "value" in property ? property.value as PropertyDescriptor : undefined;
      if (descriptor && "value" in descriptor) visit(descriptor.value);
    }
  };
  visit(value);
}

function scanDom(root: (ParentNode & Node) | null, scan: (surface: string, value: unknown) => void): void {
  if (!root) return;
  const documentRef = root.nodeType === 9 ? root as Document : root.ownerDocument;
  const walker = documentRef?.createTreeWalker(root, 4);
  for (let node = walker?.nextNode(); node; node = walker?.nextNode()) scan("dom.text", node.nodeValue);
  const elements: Element[] = [];
  if (root.nodeType === 1) elements.push(root as Element);
  elements.push(...root.querySelectorAll("*"));
  for (const element of elements) {
    for (const attribute of element.attributes) {
      scan("dom.attribute", attribute.name);
      scan("dom.attribute", attribute.value);
    }
    if (["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(element.tagName))
      scan("dom.value", (element as HTMLInputElement).value);
  }
}

function scanStorage(name: "localStorage" | "sessionStorage", storage: Storage | null, scan: (surface: string, value: unknown) => void): void {
  if (!storage) return;
  try {
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index);
      scan(`${name}.key`, key);
      if (key !== null) scan(`${name}.value`, storage.getItem(key));
    }
  } catch {
    throw new Error(`敏感状态审计无法读取 ${name}`);
  }
}

function browserStorage(name: "localStorage" | "sessionStorage"): Storage | null {
  if (typeof window === "undefined") return null;
  try {
    return window[name];
  } catch {
    throw new Error(`敏感状态审计无法读取 ${name}`);
  }
}

function optionOrBrowser<T>(options: SensitiveAuditOptions, key: "url" | "historyState", browserValue: () => T): T {
  return Object.prototype.hasOwnProperty.call(options, key)
    ? options[key] as T
    : browserValue();
}

export function auditSensitiveState(options: SensitiveAuditOptions): SensitiveFinding[] {
  const tokens = validateSensitive(options.sensitive);
  const findings = new Map<string, SensitiveFinding>();
  const scan = (surface: string, value: unknown) => scanValue(value, tokens, (id) => {
    findings.set(`${id}\u0000${surface}`, { id, surface });
  });
  for (const query of options.queryClient.getQueryCache().getAll()) {
    scan("query.key", query.queryKey);
    scan("query.data", query.state.data);
    scan("query.error", query.state.error);
  }
  for (const mutation of options.queryClient.getMutationCache().getAll()) {
    scan("mutation.key", mutation.options.mutationKey);
    scan("mutation.variables", mutation.state.variables);
    scan("mutation.data", mutation.state.data);
    scan("mutation.error", mutation.state.error);
  }
  const root = options.domRoot === undefined
    ? (typeof document === "undefined" ? null : document.body)
    : options.domRoot;
  try {
    scanDom(root, scan);
  } catch {
    throw new Error("敏感状态审计无法读取 DOM");
  }
  scanStorage("localStorage", options.localStorage === undefined ? browserStorage("localStorage") : options.localStorage, scan);
  scanStorage("sessionStorage", options.sessionStorage === undefined ? browserStorage("sessionStorage") : options.sessionStorage, scan);
  scan("url", optionOrBrowser(options, "url", () => typeof location === "undefined" ? null : location.href));
  scan("history.state", optionOrBrowser(options, "historyState", () => typeof history === "undefined" ? null : history.state));
  for (const [name, descriptor] of Object.entries(descriptors(options.extras ?? {}))) {
    if (!SAFE_NAME.test(name) || tokens.some((token) => name.includes(token.value)))
      throw new Error("敏感状态审计收到非法 extra 名称");
    if ("value" in descriptor) scan(`extra:${name}`, descriptor.value);
  }
  return [...findings.values()].sort((left, right) => left.id.localeCompare(right.id) || left.surface.localeCompare(right.surface));
}

export function assertNoSensitiveState(options: SensitiveAuditOptions): void {
  const findings = auditSensitiveState(options);
  if (findings.length === 0) return;
  throw new Error(`敏感状态驻留:${findings.map(({ id, surface }) => `${id}@${surface}`).join(",")}`);
}
