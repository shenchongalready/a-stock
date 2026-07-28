import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import path from "node:path";

function normalize(value) {
  if (Array.isArray(value)) return value.map(normalize);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.keys(value)
      .filter((key) => key !== "path")
      .sort()
      .map((key) => [key, normalize(value[key])]),
  );
}

export function dependencyTreeHash(tree) {
  const stableTree = JSON.stringify(normalize(tree));
  return createHash("sha256").update(stableTree).digest("hex");
}

async function readStdin() {
  let input = "";
  for await (const chunk of process.stdin) input += chunk.toString();
  return input;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const tree = JSON.parse(await readStdin());
  process.stdout.write(`${dependencyTreeHash(tree)}\n`);
}
