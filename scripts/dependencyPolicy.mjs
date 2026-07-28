import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

export const EXPECTED_NODE_VERSION = "22.17.0";
export const EXPECTED_NPM_VERSION = "11.16.0";
export const EXPECTED_POSTINSTALL = "node scripts/patch-sonner-2.0.7.mjs";
export const EXPECTED_ROUTE_AUDIT_BUDGET_SCRIPT =
  "ASTOCK_ROUTE_AUDIT_BUDGET=1 vitest run src/test/apiRouteAudit.test.ts --no-file-parallelism -t route-audit-budget";
export const EXPECTED_SENSITIVE_AUDIT_BUDGET_SCRIPT =
  "ASTOCK_SENSITIVE_AUDIT_BUDGET=1 vitest run src/test/sensitiveStateAudit.test.ts --no-file-parallelism -t sensitive-audit-budget";
export const EXPECTED_GATE_SCRIPT =
  "npm run lint && npm run deps:policy:test && npm run deps:policy && npm run test:route-audit-budget && npm run test:sensitive-audit-budget && npm run test && npm run build && npm run ladle:build";
const ROUTE_AUDIT_CONTRACT = Object.freeze([
  "const ROUTE_AUDIT_WARMUP_RUNS = 1;",
  "const ROUTE_AUDIT_MEASURED_RUNS = 5;",
  "const ROUTE_AUDIT_CPU_BUDGET_MS = 1_000;",
  "const medianCpuMs = sortedCpuMs[2];",
  "expect(medianCpuMs).toBeLessThan(ROUTE_AUDIT_CPU_BUDGET_MS);",
]);
const SENSITIVE_AUDIT_CONTRACT = Object.freeze([
  "const SENSITIVE_AUDIT_FIXTURE_SIZE = 100;",
  "const SENSITIVE_AUDIT_WARMUP_RUNS = 1;",
  "const SENSITIVE_AUDIT_MEASURED_RUNS = 5;",
  "const SENSITIVE_AUDIT_CPU_BUDGET_MS = 20;",
  'it("[sensitive-audit-budget] 100 query + 100 mutation + 100 DOM 节点扫描", () => {',
  'if (process.env.ASTOCK_SENSITIVE_AUDIT_BUDGET !== "1") {',
  "const samples = Array.from({ length: SENSITIVE_AUDIT_MEASURED_RUNS }, measureSensitiveAudit);",
  "const medianCpuMs = sortedCpuMs[2];",
  "process.stdout.write(`[sensitive-audit-budget] ${telemetry}\\n`);",
  "expect(medianCpuMs).toBeLessThan(SENSITIVE_AUDIT_CPU_BUDGET_MS);",
]);

export const INSTALL_SCRIPT_ALLOWLIST = Object.freeze({
  "node_modules/esbuild": { version: "0.21.5", optional: false, dev: true },
  "node_modules/@ladle/react/node_modules/esbuild": {
    version: "0.25.12",
    optional: false,
    dev: true,
  },
  "node_modules/@swc/core": { version: "1.15.41", optional: false, dev: true },
  "node_modules/msw": { version: "2.14.6", optional: false, dev: true },
  "node_modules/fsevents": { version: "2.3.3", optional: true, dev: false },
  "node_modules/playwright/node_modules/fsevents": {
    version: "2.3.2",
    optional: true,
    dev: true,
  },
});

const EXPECTED_NPM_ALLOW_SCRIPTS = Object.freeze({
  "esbuild@0.21.5": true,
  "esbuild@0.25.12": true,
  "@swc/core@1.15.41": true,
  "msw@2.14.6": true,
  "fsevents@2.3.3": true,
  "fsevents@2.3.2": true,
});

function invariant(condition, message) {
  if (!condition) throw new Error(`dependency policy: ${message}`);
}

function sameJson(left, right) {
  return JSON.stringify(left ?? {}) === JSON.stringify(right ?? {});
}

function validateToolchain(packageJson, nodeVersion, npmVersion) {
  invariant(nodeVersion === EXPECTED_NODE_VERSION, `Node must be ${EXPECTED_NODE_VERSION}`);
  invariant(npmVersion === EXPECTED_NPM_VERSION, `npm must be ${EXPECTED_NPM_VERSION}`);
  invariant(packageJson.packageManager === `npm@${EXPECTED_NPM_VERSION}`, "packageManager drift");
  invariant(
    sameJson(packageJson.devEngines?.runtime, {
      name: "node",
      version: EXPECTED_NODE_VERSION,
      onFail: "error",
    }),
    "devEngines.runtime must be exact and fail closed",
  );
  invariant(
    sameJson(packageJson.devEngines?.packageManager, {
      name: "npm",
      version: EXPECTED_NPM_VERSION,
      onFail: "error",
    }),
    "devEngines.packageManager must be exact and fail closed",
  );
}

function validateNpmrc(npmrc) {
  const lines = npmrc.trim().split(/\r?\n/);
  invariant(
    sameJson(lines, [
      "registry=https://registry.npmjs.org/",
      "replace-registry-host=always",
      "strict-allow-scripts=true",
    ]),
    ".npmrc must contain only the approved public registry settings",
  );
  invariant(!/(?:_auth|token|password|credential)/i.test(npmrc), ".npmrc contains credentials");
}

function validateResolved(packagePath, entry) {
  invariant(typeof entry.resolved === "string", `missing resolved URL at ${packagePath}`);
  let resolved;
  try {
    resolved = new URL(entry.resolved);
  } catch {
    throw new Error(`dependency policy: invalid resolved URL at ${packagePath}`);
  }
  invariant(resolved.protocol === "https:", `non-HTTPS resolved URL at ${packagePath}`);
  invariant(resolved.host === "registry.npmjs.org", `non-public registry at ${packagePath}`);
  invariant(!resolved.username && !resolved.password, `credentials in resolved URL at ${packagePath}`);
  invariant(!resolved.search && !resolved.hash, `resolved URL metadata at ${packagePath}`);
  invariant(
    entry.resolved.startsWith("https://registry.npmjs.org/") && resolved.href === entry.resolved,
    `resolved URL shape drift at ${packagePath}`,
  );
  invariant(typeof entry.integrity === "string" && entry.integrity.length > 0, `missing integrity at ${packagePath}`);
}

function validateInstallScripts(packages) {
  const actual = Object.entries(packages)
    .filter(([packagePath, entry]) => packagePath && entry.hasInstallScript === true)
    .map(([packagePath]) => packagePath)
    .sort();
  const expected = Object.keys(INSTALL_SCRIPT_ALLOWLIST).sort();
  invariant(sameJson(actual, expected), `install-script allowlist mismatch: ${actual.join(", ")}`);

  for (const [packagePath, approved] of Object.entries(INSTALL_SCRIPT_ALLOWLIST)) {
    const entry = packages[packagePath];
    invariant(entry?.version === approved.version, `${packagePath} version drift`);
    invariant(Boolean(entry?.optional) === approved.optional, `${packagePath} optional drift`);
    invariant(Boolean(entry?.dev) === approved.dev, `${packagePath} dev drift`);
  }
}

function validateLock(packageJson, lock) {
  invariant(lock.lockfileVersion === 3, "package-lock must remain v3");
  invariant(lock.packages && typeof lock.packages === "object", "package-lock packages missing");
  const root = lock.packages[""];
  invariant(root && typeof root === "object", "package-lock root missing");
  invariant(root.hasInstallScript === true, "root postinstall metadata missing");
  invariant(sameJson(root.dependencies, packageJson.dependencies), "runtime dependency package/lock drift");
  invariant(sameJson(root.devDependencies, packageJson.devDependencies), "dev dependency package/lock drift");

  for (const [packagePath, entry] of Object.entries(lock.packages)) {
    if (packagePath) validateResolved(packagePath, entry);
  }
  validateInstallScripts(lock.packages);
}

function validateRootScripts(packageJson, lock) {
  invariant(packageJson.scripts?.postinstall === EXPECTED_POSTINSTALL, "root postinstall drift");
  invariant(
    packageJson.scripts?.["test:route-audit-budget"] === EXPECTED_ROUTE_AUDIT_BUDGET_SCRIPT,
    "route audit budget script drift",
  );
  invariant(
    packageJson.scripts?.["test:sensitive-audit-budget"] === EXPECTED_SENSITIVE_AUDIT_BUDGET_SCRIPT,
    "sensitive audit budget script drift",
  );
  invariant(packageJson.scripts?.gate === EXPECTED_GATE_SCRIPT, "gate script drift");
  invariant(
    sameJson(packageJson.allowScripts, EXPECTED_NPM_ALLOW_SCRIPTS),
    "npm allowScripts must exactly match the reviewed lock entries",
  );
  invariant(packageJson.dependencies?.sonner === "2.0.7", "Sonner must remain pinned to 2.0.7");
  invariant(lock.packages?.["node_modules/sonner"]?.version === "2.0.7", "Sonner lock version drift");
}

function occurrences(source, value) {
  return source.split(value).length - 1;
}

export function validateRouteAuditContract(routeAuditTest) {
  invariant(typeof routeAuditTest === "string", "route audit test source missing");
  for (const anchor of ROUTE_AUDIT_CONTRACT) {
    invariant(occurrences(routeAuditTest, anchor) === 1, `route audit contract drift: ${anchor}`);
  }
  invariant(
    occurrences(routeAuditTest, "ROUTE_AUDIT_WARMUP_RUNS") === 2,
    "route audit warmup execution drift",
  );
  invariant(
    occurrences(routeAuditTest, "ROUTE_AUDIT_MEASURED_RUNS") === 2,
    "route audit measured execution drift",
  );
}

export function validateSensitiveAuditContract(sensitiveAuditTest) {
  invariant(typeof sensitiveAuditTest === "string", "sensitive audit test source missing");
  for (const anchor of SENSITIVE_AUDIT_CONTRACT) {
    invariant(
      occurrences(sensitiveAuditTest, anchor) === 1,
      `sensitive audit contract drift: ${anchor}`,
    );
  }
  invariant(
    occurrences(sensitiveAuditTest, "SENSITIVE_AUDIT_FIXTURE_SIZE") === 2,
    "sensitive audit fixture size execution drift",
  );
  invariant(
    occurrences(sensitiveAuditTest, "SENSITIVE_AUDIT_WARMUP_RUNS") === 2,
    "sensitive audit warmup execution drift",
  );
  invariant(
    occurrences(sensitiveAuditTest, "SENSITIVE_AUDIT_MEASURED_RUNS") === 2,
    "sensitive audit measured execution drift",
  );
}

function dockerInstructions(dockerfile) {
  const instructions = [];
  let continued = "";
  for (const rawLine of dockerfile.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!continued && (!line || line.startsWith("#"))) continue;
    continued = `${continued}${continued ? " " : ""}${line}`;
    if (continued.endsWith("\\")) {
      continued = continued.slice(0, -1).trimEnd();
      continue;
    }
    const match = continued.match(/^([A-Za-z]+)\s+(.+)$/);
    invariant(match, `invalid Docker instruction: ${continued}`);
    instructions.push(`${match[1].toUpperCase()} ${match[2].replace(/\s+/g, " ").trim()}`);
    continued = "";
  }
  invariant(!continued, "unterminated Docker continuation");
  return instructions;
}

function validateDockerfile(dockerfile) {
  const instructions = dockerInstructions(dockerfile);
  const cacheMarker =
    "type=cache,id=astock-web-npm-node22-npm11-${TARGETARCH},target=/root/.npm,sharing=locked";
  const bootstrap =
    `RUN --mount=${cacheMarker} npm install --global npm@\${NPM_VERSION} ` +
    "--registry=https://registry.npmjs.org/ --ignore-scripts";
  const npmCi = `RUN --mount=${cacheMarker} npm ci`;
  const ordered = [
    "ARG NODE_IMAGE=node:22.17.0-bookworm-slim",
    "ARG NPM_VERSION=11.16.0",
    bootstrap,
    'RUN test "$(node --version)" = "v22.17.0" && test "$(npm --version)" = "11.16.0"',
    "COPY package.json package-lock.json .npmrc .node-version Dockerfile ./",
    "COPY scripts ./scripts",
    "RUN npm run deps:policy",
    npmCi,
    "COPY . .",
    "RUN npm run build",
  ];
  let previous = -1;
  for (const marker of ordered) {
    const current = instructions.indexOf(marker);
    invariant(current > previous, `Dockerfile order or marker drift: ${marker}`);
    previous = current;
  }
  const policyRuns = instructions.filter((value) => /^RUN npm run deps:policy(?:\s|$)/.test(value));
  const npmCiRuns = instructions.filter((value) => /^RUN(?: --mount=\S+)? npm ci(?:\s|$)/.test(value));
  invariant(instructions.filter((value) => value === bootstrap).length === 1, "Docker npm bootstrap drift");
  invariant(policyRuns.length === 1, "Docker policy instruction count drift");
  invariant(npmCiRuns.length === 1, "Docker npm ci instruction count drift");
  invariant(
    instructions.includes("COPY --from=build /app/dist /srv"),
    "final image must copy only build output",
  );
  invariant(
    !instructions.some((value) => value.startsWith("COPY ") && value.includes("/app/node_modules")),
    "node_modules copied to final image",
  );
}

export function validateDependencyPolicy(inputs) {
  validateToolchain(inputs.packageJson, inputs.nodeVersion, inputs.npmVersion);
  invariant(inputs.nodeVersionFile.trim() === EXPECTED_NODE_VERSION, ".node-version drift");
  validateNpmrc(inputs.npmrc);
  validateLock(inputs.packageJson, inputs.lock);
  validateRootScripts(inputs.packageJson, inputs.lock);
  validateDockerfile(inputs.dockerfile);
}

function npmVersionFromEnvironment() {
  const match = process.env.npm_config_user_agent?.match(/(?:^|\s)npm\/([^\s]+)/);
  invariant(match, "run through npm so the package-manager version is observable");
  return match[1];
}

async function readProject(webRoot) {
  const read = (filename) => readFile(path.join(webRoot, filename), "utf8");
  const [packageText, lockText, npmrc, nodeVersionFile, dockerfile] = await Promise.all([
    read("package.json"),
    read("package-lock.json"),
    read(".npmrc"),
    read(".node-version"),
    read("Dockerfile"),
  ]);
  return {
    packageJson: JSON.parse(packageText),
    lock: JSON.parse(lockText),
    npmrc,
    nodeVersionFile,
    dockerfile,
    nodeVersion: process.versions.node,
    npmVersion: npmVersionFromEnvironment(),
  };
}

async function main() {
  const scriptPath = fileURLToPath(import.meta.url);
  const webRoot = path.resolve(path.dirname(scriptPath), "..");
  validateDependencyPolicy(await readProject(webRoot));
  process.stdout.write(
    `dependency_policy=PASS node=${EXPECTED_NODE_VERSION} npm=${EXPECTED_NPM_VERSION} install_scripts=${Object.keys(INSTALL_SCRIPT_ALLOWLIST).length}\n`,
  );
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  await main();
}
