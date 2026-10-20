import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it } from "vitest";

const scriptPath = path.resolve(process.cwd(), "scripts/patch-sonner-2.0.7.mjs");
const brokenSource = `before
document.addEventListener('visibilitychange', callback);
        return ()=>window.removeEventListener('visibilitychange', callback);
after
`;
const fixedSource = brokenSource.replace(
  "window.removeEventListener('visibilitychange', callback)",
  "document.removeEventListener('visibilitychange', callback)",
);
const roots: string[] = [];

async function makePackage(version = "2.0.7", esmSource = brokenSource) {
  const root = await mkdtemp(path.join(tmpdir(), "sonner-patch-"));
  roots.push(root);
  const packageRoot = path.join(root, "node_modules", "sonner");
  await mkdir(path.join(packageRoot, "dist"), { recursive: true });
  await writeFile(path.join(packageRoot, "package.json"), JSON.stringify({ version }), "utf8");
  await writeFile(path.join(packageRoot, "dist/index.js"), brokenSource, "utf8");
  await writeFile(path.join(packageRoot, "dist/index.mjs"), esmSource, "utf8");
  return root;
}

function runPatch(root: string) {
  return spawnSync(process.execPath, [scriptPath, "--root", root], { encoding: "utf8" });
}

afterEach(async () => {
  await Promise.all(roots.splice(0).map((root) => rm(root, { recursive: true, force: true })));
});

describe("Sonner 2.0.7 deterministic patch", () => {
  it("patches CJS and ESM once, then remains idempotent", async () => {
    const root = await makePackage();
    const first = runPatch(root);
    expect(first.status, first.stderr).toBe(0);

    const packageRoot = path.join(root, "node_modules", "sonner", "dist");
    expect(await readFile(path.join(packageRoot, "index.js"), "utf8")).toBe(fixedSource);
    expect(await readFile(path.join(packageRoot, "index.mjs"), "utf8")).toBe(fixedSource);

    const second = runPatch(root);
    expect(second.status, second.stderr).toBe(0);
    expect(second.stdout).toContain("already patched");
    expect(await readFile(path.join(packageRoot, "index.js"), "utf8")).toBe(fixedSource);
    expect(await readFile(path.join(packageRoot, "index.mjs"), "utf8")).toBe(fixedSource);
  });

  it("fails closed when the installed version drifts", async () => {
    const root = await makePackage("2.0.8");
    const result = runPatch(root);
    expect(result.status).toBe(1);
    expect(result.stderr).toContain("expected sonner 2.0.7, found 2.0.8");
  });

  it("validates every target before writing when source shape drifts", async () => {
    const root = await makePackage("2.0.7", "upstream changed");
    const result = runPatch(root);
    expect(result.status).toBe(1);
    expect(result.stderr).toContain("dist/index.mjs: Sonner visibility source shape drifted");
    expect(await readFile(path.join(root, "node_modules/sonner/dist/index.js"), "utf8")).toBe(brokenSource);
  });
});
