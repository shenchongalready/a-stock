import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";

const EXPECTED_VERSION = "2.0.7";
const TARGETS = ["dist/index.js", "dist/index.mjs"];
const ADD_ANCHOR = "document.addEventListener('visibilitychange', callback);";
const BROKEN_ANCHOR = `${ADD_ANCHOR}\n        return ()=>window.removeEventListener('visibilitychange', callback);`;
const FIXED_ANCHOR = `${ADD_ANCHOR}\n        return ()=>document.removeEventListener('visibilitychange', callback);`;

function count(source, anchor) {
  return source.split(anchor).length - 1;
}

function parseRoot(args) {
  if (args.length === 0) return process.cwd();
  if (args.length === 2 && args[0] === "--root" && args[1]) return path.resolve(args[1]);
  throw new Error("usage: patch-sonner-2.0.7.mjs [--root <web-root>]");
}

function validateSource(relativePath, source) {
  const addCount = count(source, ADD_ANCHOR);
  const brokenCount = count(source, BROKEN_ANCHOR);
  const fixedCount = count(source, FIXED_ANCHOR);
  if (addCount !== 1 || brokenCount + fixedCount !== 1) {
    throw new Error(
      `${relativePath}: Sonner visibility source shape drifted ` +
        `(add=${addCount}, broken=${brokenCount}, fixed=${fixedCount})`,
    );
  }

  if (fixedCount === 1) return { source, changed: false };
  const patched = source.replace(BROKEN_ANCHOR, FIXED_ANCHOR);
  if (count(patched, FIXED_ANCHOR) !== 1 || count(patched, BROKEN_ANCHOR) !== 0) {
    throw new Error(`${relativePath}: deterministic Sonner patch verification failed`);
  }
  return { source: patched, changed: true };
}

async function patchSonner(root) {
  const packageRoot = path.join(root, "node_modules", "sonner");
  const packagePath = path.join(packageRoot, "package.json");
  const packageJson = JSON.parse(await readFile(packagePath, "utf8"));
  if (packageJson.version !== EXPECTED_VERSION) {
    throw new Error(`expected sonner ${EXPECTED_VERSION}, found ${String(packageJson.version)}`);
  }

  const plans = await Promise.all(
    TARGETS.map(async (relativePath) => {
      const absolutePath = path.join(packageRoot, relativePath);
      const source = await readFile(absolutePath, "utf8");
      return { absolutePath, relativePath, ...validateSource(relativePath, source) };
    }),
  );

  await Promise.all(
    plans.filter((plan) => plan.changed).map((plan) => writeFile(plan.absolutePath, plan.source, "utf8")),
  );
  const patched = plans.filter((plan) => plan.changed).map((plan) => plan.relativePath);
  console.log(
    patched.length === 0
      ? `sonner ${EXPECTED_VERSION} visibility cleanup already patched`
      : `patched sonner ${EXPECTED_VERSION}: ${patched.join(", ")}`,
  );
}

try {
  await patchSonner(parseRoot(process.argv.slice(2)));
} catch (error) {
  console.error(`sonner patch failed: ${error instanceof Error ? error.message : String(error)}`);
  process.exitCode = 1;
}
