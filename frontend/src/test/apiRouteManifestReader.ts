import { readFileSync } from "node:fs";
import type { ApiMethod, ManifestRoute } from "./apiRouteAudit";

const METHODS = new Set<ApiMethod>(["GET", "POST", "PUT", "PATCH", "DELETE"]);

export function readRouteManifest(file: string): ManifestRoute[] {
  const parsed = JSON.parse(readFileSync(file, "utf8")) as unknown;
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
    throw new Error("route manifest 顶层必须为对象");
  const manifest = parsed as Record<string, unknown>;
  if (manifest.schema_version !== 1) throw new Error("route manifest schema_version 必须为 1");
  if (!Array.isArray(manifest.routes)) throw new Error("route manifest 缺少 routes 数组");
  return manifest.routes.map((route) => {
    if (!route || typeof route !== "object" || Array.isArray(route))
      throw new Error("route manifest 含非法 route");
    const { method, path } = route as Record<string, unknown>;
    if (!METHODS.has(method as ApiMethod) || typeof path !== "string" || !path.startsWith("/"))
      throw new Error("route manifest 含非法 method/path");
    return { method: method as ApiMethod, path };
  });
}
