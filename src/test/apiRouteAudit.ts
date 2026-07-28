import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, posix, relative, resolve, sep } from "node:path";
import * as ts from "typescript";
import { createTransportDetector, type DirectTransportKind } from "./apiRouteAuditTransport";
export { readRouteManifest } from "./apiRouteManifestReader";

export type ApiMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export interface ManifestRoute {
  method: ApiMethod;
  path: string;
}

export interface DynamicRouteAllowance {
  method: ApiMethod;
  path: string;
  sourceOwner: string;
  expression: string;
  reason: string;
}

export interface TransportAllowance {
  kind: DirectTransportKind;
  sourceOwner: string;
  expression: string;
  reason: string;
}

export interface AuditSource {
  path: string;
  text: string;
}

export interface RouteAuditFinding {
  source: string;
  line: number;
  method: string;
  expression: string;
  nearestRoute: string;
  message: string;
}

export interface RouteAuditResult {
  apiCallCount: number;
  manifestRouteCount: number;
  findings: RouteAuditFinding[];
  usedDynamicAllowances: DynamicRouteAllowance[];
}

const API_METHODS: Record<string, ApiMethod | undefined> = {
  get: "GET",
  post: "POST",
  put: "PUT",
  patch: "PATCH",
  del: "DELETE",
};
const DIRECT_TRANSPORT_OWNER = "web/src/api/client.ts";

export function normalizeRoutePath(rawPath: string): string {
  const queryless = rawPath.split("?", 1)[0] || "/";
  const withoutApi = queryless === "/api" ? "/" : queryless.startsWith("/api/") ? queryless.slice(4) : queryless;
  const leading = withoutApi.startsWith("/") ? withoutApi : `/${withoutApi}`;
  return leading.split("/").map((segment) =>
    segment === "{}" || /^:[^/]+$/.test(segment) || /^\{[^/{}]+\}$/.test(segment) ? "{}" : segment,
  ).join("/");
}

function isProductionSourcePath(sourcePath: string): boolean {
  const normalized = sourcePath.replaceAll("\\", "/");
  return /\.tsx?$/.test(normalized)
    && !/\.(test|spec|story|stories)\.[^.]+$/.test(normalized)
    && !normalized.endsWith(".d.ts")
    && !normalized.includes("/api/msw/")
    && !normalized.includes("/src/test/")
    && !normalized.includes("/generated/");
}

function collectProductionFiles(root: string): string[] {
  const files: string[] = [];
  const visit = (directory: string) => {
    for (const entry of readdirSync(directory, { withFileTypes: true }).sort((a, b) => a.name.localeCompare(b.name))) {
      const file = join(directory, entry.name);
      if (entry.isDirectory()) visit(file);
      else if (isProductionSourcePath(file)) files.push(file);
    }
  };
  visit(root);
  return files;
}

export function readProductionSources(repoRoot: string): AuditSource[] {
  const sourceRoot = resolve(repoRoot, "web/src");
  return collectProductionFiles(sourceRoot).map((file) => ({
    path: relative(repoRoot, file).split(sep).join("/"),
    text: readFileSync(file, "utf8"),
  }));
}

function routeArgument(argument: ts.Expression): string | undefined {
  if (ts.isStringLiteral(argument) || ts.isNoSubstitutionTemplateLiteral(argument)) return argument.text;
  if (!ts.isTemplateExpression(argument)) return undefined;
  return argument.templateSpans.reduce((path, span) => `${path}{}${span.literal.text}`, argument.head.text);
}

function namedOwner(node: ts.Node, sourcePath: string): string {
  for (let cursor: ts.Node | undefined = node; cursor; cursor = cursor.parent) {
    if (ts.isFunctionDeclaration(cursor) && cursor.name) return `${sourcePath}#${cursor.name.text}`;
    if ((ts.isArrowFunction(cursor) || ts.isFunctionExpression(cursor))
      && ts.isVariableDeclaration(cursor.parent) && ts.isIdentifier(cursor.parent.name))
      return `${sourcePath}#${cursor.parent.name.text}`;
    if (ts.isMethodDeclaration(cursor) && cursor.name) return `${sourcePath}#${cursor.name.getText()}`;
  }
  return `${sourcePath}#module`;
}

function routeMatches(frontendPath: string, manifestPath: string): boolean {
  const front = normalizeRoutePath(frontendPath).split("/");
  const backend = normalizeRoutePath(manifestPath).split("/");
  return front.length === backend.length && front.every((segment, index) =>
    backend[index] === "{}" || segment === backend[index],
  );
}

function allowanceMatches(callPath: string | undefined, allowancePath: string): boolean {
  if (callPath === undefined) return true;
  const call = normalizeRoutePath(callPath).split("/");
  const allowed = normalizeRoutePath(allowancePath).split("/");
  return call.length === allowed.length && call.every((segment, index) =>
    segment === "{}" || allowed[index] === "{}" || segment === allowed[index],
  );
}

function validDynamicAllowance(item: DynamicRouteAllowance): boolean {
  return item.reason.trim().length > 0
    && item.sourceOwner.startsWith("web/src/")
    && item.sourceOwner.includes("#")
    && typeof item.expression === "string"
    && item.expression.trim().length > 0
    && item.path === normalizeRoutePath(item.path);
}

function validTransportAllowance(item: TransportAllowance): boolean {
  return item.reason.trim().length > 0
    && item.sourceOwner.startsWith("web/src/")
    && item.sourceOwner.includes("#")
    && item.expression.trim().length > 0;
}

function distance(left: string, right: string): number {
  const row = Array.from({ length: right.length + 1 }, (_, index) => index);
  for (let i = 1; i <= left.length; i += 1) {
    let diagonal = row[0];
    row[0] = i;
    for (let j = 1; j <= right.length; j += 1) {
      const previous = row[j];
      row[j] = Math.min(row[j] + 1, row[j - 1] + 1, diagonal + (left[i - 1] === right[j - 1] ? 0 : 1));
      diagonal = previous;
    }
  }
  return row[right.length];
}

function nearestRoute(method: string, routePath: string | undefined, routes: ManifestRoute[]): string {
  if (routes.length === 0) return "无候选 route";
  const target = `${method} ${routePath ? normalizeRoutePath(routePath) : ""}`;
  const ranked = routes.map((route) => ({
    route,
    score: distance(target, `${route.method} ${normalizeRoutePath(route.path)}`),
  })).sort((left, right) => left.score - right.score || left.route.path.localeCompare(right.route.path));
  return `${ranked[0].route.method} ${ranked[0].route.path}`;
}

function importsTestSupport(node: ts.Node, sourcePath: string): boolean {
  if (!ts.isImportDeclaration(node) || !ts.isStringLiteral(node.moduleSpecifier)) return false;
  const specifier = node.moduleSpecifier.text;
  if (specifier === "@/test" || specifier.startsWith("@/test/")) return true;
  if (!specifier.startsWith(".")) return false;
  const target = posix.normalize(posix.join(dirname(sourcePath).replaceAll("\\", "/"), specifier));
  return target.includes("/src/test/") || target.endsWith("/src/test");
}

function finding(source: AuditSource, sourceFile: ts.SourceFile, node: ts.Node, method: string, expression: string, routePath: string | undefined, routes: ManifestRoute[], message: string): RouteAuditFinding {
  return {
    source: source.path,
    line: sourceFile.getLineAndCharacterOfPosition(node.getStart(sourceFile)).line + 1,
    method,
    expression,
    nearestRoute: nearestRoute(method, routePath, routes),
    message,
  };
}

function auditSource(source: AuditSource, routes: ManifestRoute[], dynamicAllowlist: DynamicRouteAllowance[], transportAllowlist: TransportAllowance[], usedDynamic: Set<number>, usedTransport: Set<number>) {
  const findings: RouteAuditFinding[] = [];
  let apiCallCount = 0;
  const sourceFile = ts.createSourceFile(source.path, source.text, ts.ScriptTarget.Latest, true, source.path.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const detectTransport = createTransportDetector(sourceFile);
  const visit = (node: ts.Node) => {
    if (importsTestSupport(node, source.path))
      findings.push(finding(source, sourceFile, node, "IMPORT", node.getText(sourceFile), undefined, routes, "生产模块不得依赖 test-support"));
    const transport = detectTransport(node);
    if (transport && source.path !== DIRECT_TRANSPORT_OWNER) {
      const owner = namedOwner(node, source.path);
      const expression = node.getText(sourceFile);
      const allowanceIndex = transportAllowlist.findIndex((item) => validTransportAllowance(item)
        && item.kind === transport && item.sourceOwner === owner && item.expression === expression);
      if (allowanceIndex >= 0) usedTransport.add(allowanceIndex);
      else findings.push(finding(source, sourceFile, node, transport, expression, undefined, routes, "直接 transport owner 越界"));
    }
    if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)
      && ts.isIdentifier(node.expression.expression) && node.expression.expression.text === "api") {
      const method = API_METHODS[node.expression.name.text];
      if (method) {
        apiCallCount += 1;
        const argument = node.arguments[0];
        const callPath = argument ? routeArgument(argument) : undefined;
        const expression = argument?.getText(sourceFile) ?? "<missing>";
        const directMatch = callPath !== undefined && routes.some((route) => route.method === method && routeMatches(callPath, route.path));
        if (!directMatch) {
          const owner = namedOwner(node, source.path);
          const matches = dynamicAllowlist.map((item, index) => ({ item, index })).filter(({ item }) =>
            validDynamicAllowance(item) && item.method === method && item.sourceOwner === owner
              && item.expression === expression && allowanceMatches(callPath, item.path)
              && routes.some((route) => route.method === item.method && routeMatches(item.path, route.path)),
          );
          if (matches.length > 0) matches.forEach(({ index }) => usedDynamic.add(index));
          else findings.push(finding(source, sourceFile, node, method, expression, callPath, routes,
            callPath === undefined ? "静态无法求值且未登记有限 allowlist" : "生产 API route 不存在或 method 不匹配"));
        }
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sourceFile);
  return { findings, apiCallCount };
}

export function auditRouteSources(sources: AuditSource[], routes: ManifestRoute[], dynamicAllowlist: DynamicRouteAllowance[] = [], transportAllowlist: TransportAllowance[] = []): RouteAuditResult {
  const findings: RouteAuditFinding[] = [];
  const usedDynamic = new Set<number>();
  const usedTransport = new Set<number>();
  let apiCallCount = 0;
  for (const source of sources.filter((item) => isProductionSourcePath(item.path))) {
    const result = auditSource(source, routes, dynamicAllowlist, transportAllowlist, usedDynamic, usedTransport);
    findings.push(...result.findings);
    apiCallCount += result.apiCallCount;
  }
  dynamicAllowlist.forEach((item, index) => {
    if (!usedDynamic.has(index)) findings.push({
      source: item.sourceOwner.split("#", 1)[0], line: 1, method: item.method,
      expression: item.expression || `allowlist:${item.path}`, nearestRoute: nearestRoute(item.method, item.path, routes),
      message: validDynamicAllowance(item)
        ? "过期 allowlist：没有实际调用或目标 route 不存在"
        : "非法 allowlist：必须提供精确表达式、规范化 path、源码 owner 与理由",
    });
  });
  transportAllowlist.forEach((item, index) => {
    if (!usedTransport.has(index)) findings.push({
      source: item.sourceOwner.split("#", 1)[0], line: 1, method: item.kind,
      expression: item.expression, nearestRoute: "无候选 route",
      message: validTransportAllowance(item)
        ? "过期 transport allowlist：没有实际调用"
        : "非法 transport allowlist：必须提供精确表达式、源码 owner 与理由",
    });
  });
  return {
    apiCallCount,
    manifestRouteCount: routes.length,
    findings,
    usedDynamicAllowances: [...usedDynamic].sort((a, b) => a - b).map((index) => dynamicAllowlist[index]),
  };
}

export function formatRouteAuditFindings(findings: RouteAuditFinding[]): string {
  return findings.map((item) =>
    `${item.source}:${item.line} ${item.method} ${item.expression} — ${item.message}；最近候选 route：${item.nearestRoute}`,
  ).join("\n");
}
