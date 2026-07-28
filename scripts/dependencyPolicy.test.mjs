import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  EXPECTED_NODE_VERSION,
  EXPECTED_NPM_VERSION,
  EXPECTED_GATE_SCRIPT,
  INSTALL_SCRIPT_ALLOWLIST,
  EXPECTED_ROUTE_AUDIT_BUDGET_SCRIPT,
  EXPECTED_SENSITIVE_AUDIT_BUDGET_SCRIPT,
  validateDependencyPolicy,
  validateRouteAuditContract,
  validateSensitiveAuditContract,
} from "./dependencyPolicy.mjs";
import { dependencyTreeHash } from "./dependencyPolicyTreeHash.mjs";

const webRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

async function loadRealInputs() {
  const read = (filename) => readFile(path.join(webRoot, filename), "utf8");
  const [
    packageText,
    lockText,
    npmrc,
    nodeVersionFile,
    dockerfile,
    routeAuditTest,
    sensitiveAuditTest,
  ] = await Promise.all([
    read("package.json"),
    read("package-lock.json"),
    read(".npmrc"),
    read(".node-version"),
    read("Dockerfile"),
    read("src/test/apiRouteAudit.test.ts"),
    read("src/test/sensitiveStateAudit.test.ts"),
  ]);
  return {
    packageJson: JSON.parse(packageText),
    lock: JSON.parse(lockText),
    npmrc,
    nodeVersionFile,
    dockerfile,
    routeAuditTest,
    sensitiveAuditTest,
    nodeVersion: EXPECTED_NODE_VERSION,
    npmVersion: EXPECTED_NPM_VERSION,
  };
}

const baselineInputs = loadRealInputs();

async function realInputs() {
  return clone(await baselineInputs);
}

function clone(inputs) {
  return JSON.parse(JSON.stringify(inputs));
}

test("accepts the checked-in exact dependency policy", async () => {
  const inputs = await realInputs();
  assert.doesNotThrow(() => validateDependencyPolicy(inputs));
  assert.doesNotThrow(() => validateRouteAuditContract(inputs.routeAuditTest));
  assert.doesNotThrow(() => validateSensitiveAuditContract(inputs.sensitiveAuditTest));
});

test("rejects Node and npm version drift", async () => {
  const inputs = await realInputs();
  assert.throws(
    () => validateDependencyPolicy({ ...inputs, nodeVersion: "22.16.0" }),
    /Node must be 22\.17\.0/,
  );
  assert.throws(
    () => validateDependencyPolicy({ ...inputs, npmVersion: "11.15.0" }),
    /npm must be 11\.16\.0/,
  );
});

test("rejects package manager metadata drift", async () => {
  const inputs = clone(await realInputs());
  inputs.packageJson.packageManager = "npm@^11.16.0";
  assert.throws(() => validateDependencyPolicy(inputs), /packageManager drift/);

  const runtime = clone(await realInputs());
  runtime.packageJson.devEngines.runtime.onFail = "warn";
  assert.throws(() => validateDependencyPolicy(runtime), /runtime must be exact/);
});

test("rejects non-public or credentialed npm configuration", async () => {
  const inputs = await realInputs();
  assert.throws(
    () =>
      validateDependencyPolicy({
        ...inputs,
        npmrc: "registry=https://registry.npmmirror.com/\nreplace-registry-host=always\n",
      }),
    /approved public registry/,
  );
  assert.throws(
    () =>
      validateDependencyPolicy({
        ...inputs,
        npmrc:
          "registry=https://registry.npmjs.org/\nreplace-registry-host=always\nstrict-allow-scripts=true\n//registry.npmjs.org/:_authToken=secret\n",
      }),
    /approved public registry/,
  );
});

test("rejects lockfile format and package-lock drift", async () => {
  for (const lockfileVersion of [2, 4]) {
    const inputs = clone(await realInputs());
    inputs.lock.lockfileVersion = lockfileVersion;
    assert.throws(() => validateDependencyPolicy(inputs), /package-lock must remain v3/);
  }

  const drift = clone(await realInputs());
  drift.packageJson.dependencies.clsx = "9.9.9";
  assert.throws(() => validateDependencyPolicy(drift), /runtime dependency package\/lock drift/);
});

test("rejects missing and non-string resolved values", async () => {
  for (const resolved of [undefined, null, 42, ""]) {
    const inputs = clone(await realInputs());
    if (resolved === undefined) delete inputs.lock.packages["node_modules/clsx"].resolved;
    else inputs.lock.packages["node_modules/clsx"].resolved = resolved;
    assert.throws(() => validateDependencyPolicy(inputs), /missing resolved|invalid resolved/);
  }
});

test("rejects non-public resolved URL shapes and missing integrity", async () => {
  const rejected = [
    ["file:../clsx.tgz", /non-HTTPS/],
    ["git+https://github.com/lukeed/clsx.git", /non-HTTPS/],
    ["data:text/plain,clsx", /non-HTTPS/],
    ["http://registry.npmjs.org/clsx/-/clsx-2.1.1.tgz", /non-HTTPS/],
    ["https://registry.npmmirror.com/clsx/-/clsx-2.1.1.tgz", /non-public registry/],
    ["https://user@registry.npmjs.org/clsx/-/clsx-2.1.1.tgz", /credentials/],
    ["https://user:secret@registry.npmjs.org/clsx/-/clsx-2.1.1.tgz", /credentials/],
    ["https://registry.npmjs.org/clsx/-/clsx-2.1.1.tgz?download=1", /metadata/],
    ["https://registry.npmjs.org/clsx/-/clsx-2.1.1.tgz#sha", /metadata/],
    ["https://REGISTRY.NPMJS.ORG/clsx/-/clsx-2.1.1.tgz", /shape drift/],
  ];
  for (const [resolved, expected] of rejected) {
    const inputs = clone(await realInputs());
    inputs.lock.packages["node_modules/clsx"].resolved = resolved;
    assert.throws(() => validateDependencyPolicy(inputs), expected);
  }
  const missingIntegrity = clone(await realInputs());
  delete missingIntegrity.lock.packages["node_modules/clsx"].integrity;
  assert.throws(() => validateDependencyPolicy(missingIntegrity), /missing integrity/);
});

test("rejects unknown and stale install scripts", async () => {
  const unknown = clone(await realInputs());
  unknown.lock.packages["node_modules/clsx"].hasInstallScript = true;
  assert.throws(() => validateDependencyPolicy(unknown), /install-script allowlist mismatch/);

  const stale = clone(await realInputs());
  delete stale.lock.packages["node_modules/msw"].hasInstallScript;
  assert.throws(() => validateDependencyPolicy(stale), /install-script allowlist mismatch/);
});

test("rejects install-script version and property drift", async () => {
  const packagePath = "node_modules/esbuild";
  assert.deepEqual(INSTALL_SCRIPT_ALLOWLIST[packagePath], {
    version: "0.21.5",
    optional: false,
    dev: true,
  });
  for (const [field, value, expected] of [
    ["version", "0.21.6", /version drift/],
    ["optional", true, /optional drift/],
    ["dev", false, /dev drift/],
  ]) {
    const inputs = clone(await realInputs());
    inputs.lock.packages[packagePath][field] = value;
    assert.throws(() => validateDependencyPolicy(inputs), expected);
  }
});

test("rejects root postinstall and Sonner drift", async () => {
  const postinstall = clone(await realInputs());
  postinstall.packageJson.scripts.postinstall = "node unknown.mjs";
  assert.throws(() => validateDependencyPolicy(postinstall), /root postinstall drift/);

  const allowScripts = clone(await realInputs());
  allowScripts.packageJson.allowScripts["unknown@1.0.0"] = true;
  assert.throws(() => validateDependencyPolicy(allowScripts), /npm allowScripts/);

  const sonner = clone(await realInputs());
  sonner.packageJson.dependencies.sonner = "^2.0.7";
  sonner.lock.packages[""].dependencies.sonner = "^2.0.7";
  assert.throws(() => validateDependencyPolicy(sonner), /Sonner must remain pinned/);
});

test("rejects gate or isolated audit budget drift", async () => {
  const inputs = await realInputs();
  assert.equal(inputs.packageJson.scripts.gate, EXPECTED_GATE_SCRIPT);
  assert.equal(
    inputs.packageJson.scripts["test:route-audit-budget"],
    EXPECTED_ROUTE_AUDIT_BUDGET_SCRIPT,
  );
  assert.equal(
    inputs.packageJson.scripts["test:sensitive-audit-budget"],
    EXPECTED_SENSITIVE_AUDIT_BUDGET_SCRIPT,
  );

  for (const requiredGate of [
    "npm run lint",
    "npm run deps:policy:test",
    "npm run deps:policy",
    "npm run test:route-audit-budget",
    "npm run test:sensitive-audit-budget",
    "npm run test",
    "npm run build",
    "npm run ladle:build",
  ]) {
    const drift = clone(inputs);
    drift.packageJson.scripts.gate = EXPECTED_GATE_SCRIPT
      .split(" && ")
      .filter((command) => command !== requiredGate)
      .join(" && ");
    assert.throws(() => validateDependencyPolicy(drift), /gate script drift/);
  }

  for (const requiredBudget of [
    "ASTOCK_ROUTE_AUDIT_BUDGET=1 ",
    "src/test/apiRouteAudit.test.ts",
    " --no-file-parallelism",
    " -t route-audit-budget",
  ]) {
    const drift = clone(inputs);
    drift.packageJson.scripts["test:route-audit-budget"] =
      EXPECTED_ROUTE_AUDIT_BUDGET_SCRIPT.replace(requiredBudget, "");
    assert.throws(() => validateDependencyPolicy(drift), /route audit budget script drift/);
  }

  for (const requiredBudget of [
    "ASTOCK_SENSITIVE_AUDIT_BUDGET=1 ",
    "src/test/sensitiveStateAudit.test.ts",
    " --no-file-parallelism",
    " -t sensitive-audit-budget",
  ]) {
    const drift = clone(inputs);
    drift.packageJson.scripts["test:sensitive-audit-budget"] =
      EXPECTED_SENSITIVE_AUDIT_BUDGET_SCRIPT.replace(requiredBudget, "");
    assert.throws(() => validateDependencyPolicy(drift), /sensitive audit budget script drift/);
  }

  const retry = clone(inputs);
  retry.packageJson.scripts["test:sensitive-audit-budget"] += " --retry=1";
  assert.throws(() => validateDependencyPolicy(retry), /sensitive audit budget script drift/);

  const reordered = clone(inputs);
  reordered.packageJson.scripts.gate = EXPECTED_GATE_SCRIPT.replace(
    "npm run lint && npm run deps:policy:test",
    "npm run deps:policy:test && npm run lint",
  );
  assert.throws(() => validateDependencyPolicy(reordered), /gate script drift/);

  const reorderedSensitiveAudit = clone(inputs);
  reorderedSensitiveAudit.packageJson.scripts.gate = EXPECTED_GATE_SCRIPT.replace(
    "npm run test:route-audit-budget && npm run test:sensitive-audit-budget",
    "npm run test:sensitive-audit-budget && npm run test:route-audit-budget",
  );
  assert.throws(() => validateDependencyPolicy(reorderedSensitiveAudit), /gate script drift/);
});

test("rejects route audit warmup, sample count, and median contract drift", async () => {
  const inputs = await realInputs();
  for (const [current, replacement, expected] of [
    ["const ROUTE_AUDIT_WARMUP_RUNS = 1;", "const ROUTE_AUDIT_WARMUP_RUNS = 0;", /WARMUP|warmup/],
    ["const ROUTE_AUDIT_MEASURED_RUNS = 5;", "const ROUTE_AUDIT_MEASURED_RUNS = 4;", /MEASURED/],
    ["const medianCpuMs = sortedCpuMs[2];", "const medianCpuMs = sortedCpuMs[0];", /median/],
  ]) {
    const drift = clone(inputs);
    drift.routeAuditTest = drift.routeAuditTest.replace(current, replacement);
    assert.throws(() => validateRouteAuditContract(drift.routeAuditTest), expected);
  }
});

test("rejects sensitive audit fixture, warmup, samples, median, budget, and marker drift", async () => {
  const inputs = await realInputs();
  for (const [current, replacement, expected] of [
    ["const SENSITIVE_AUDIT_FIXTURE_SIZE = 100;", "const SENSITIVE_AUDIT_FIXTURE_SIZE = 99;", /FIXTURE|fixture/],
    ["const SENSITIVE_AUDIT_WARMUP_RUNS = 1;", "const SENSITIVE_AUDIT_WARMUP_RUNS = 0;", /WARMUP|warmup/],
    ["const SENSITIVE_AUDIT_MEASURED_RUNS = 5;", "const SENSITIVE_AUDIT_MEASURED_RUNS = 4;", /MEASURED/],
    ["const medianCpuMs = sortedCpuMs[2];", "const medianCpuMs = sortedCpuMs[0];", /median/],
    ["const SENSITIVE_AUDIT_CPU_BUDGET_MS = 20;", "const SENSITIVE_AUDIT_CPU_BUDGET_MS = 21;", /BUDGET/],
    ["const SENSITIVE_AUDIT_CPU_BUDGET_MS = 20;", "const SENSITIVE_AUDIT_CPU_BUDGET_MS = 25;", /BUDGET/],
    ["[sensitive-audit-budget]", "[sensitive-audit-best]", /contract drift/],
  ]) {
    const drift = clone(inputs);
    drift.sensitiveAuditTest = drift.sensitiveAuditTest.replace(current, replacement);
    assert.throws(() => validateSensitiveAuditContract(drift.sensitiveAuditTest), expected);
  }
});

test("rejects unsafe npm bootstrap and Docker layer drift", async () => {
  for (const unsafeFlag of [
    " --registry=https://registry.npmjs.org/",
    " --ignore-scripts",
  ]) {
    const inputs = clone(await realInputs());
    inputs.dockerfile = inputs.dockerfile.replace(unsafeFlag, "");
    assert.throws(() => validateDependencyPolicy(inputs), /Dockerfile order|bootstrap drift/);
  }

  const missingSharing = clone(await realInputs());
  missingSharing.dockerfile = missingSharing.dockerfile.replaceAll(",sharing=locked", "");
  assert.throws(() => validateDependencyPolicy(missingSharing), /Dockerfile order/);

  const reordered = clone(await realInputs());
  reordered.dockerfile = reordered.dockerfile.replace("RUN npm run deps:policy", "RUN true");
  assert.throws(() => validateDependencyPolicy(reordered), /Dockerfile order or marker drift/);
});

test("rejects Docker comment pseudo-instructions and duplicates", async () => {
  for (const replacement of [
    "# RUN npm run deps:policy\nRUN true",
    "RUN true # RUN npm run deps:policy",
  ]) {
    const inputs = clone(await realInputs());
    inputs.dockerfile = inputs.dockerfile.replace("RUN npm run deps:policy", replacement);
    assert.throws(() => validateDependencyPolicy(inputs), /Dockerfile order or marker drift/);
  }

  const duplicatePolicy = clone(await realInputs());
  duplicatePolicy.dockerfile = duplicatePolicy.dockerfile.replace(
    "RUN npm run deps:policy",
    "RUN npm run deps:policy\nRUN npm run deps:policy",
  );
  assert.throws(() => validateDependencyPolicy(duplicatePolicy), /policy instruction count drift/);

  const duplicateCi = clone(await realInputs());
  duplicateCi.dockerfile = duplicateCi.dockerfile.replace("COPY . .", "RUN npm ci\n\nCOPY . .");
  assert.throws(() => validateDependencyPolicy(duplicateCi), /npm ci instruction count drift/);
});

test("dependency tree hash removes paths and sorts object keys", () => {
  const first = {
    version: "1.0.0",
    path: "/tmp/first",
    dependencies: {
      zed: { version: "2.0.0", path: "/tmp/zed" },
      alpha: { version: "1.0.0" },
    },
  };
  const second = {
    dependencies: {
      alpha: { version: "1.0.0" },
      zed: { path: "/different/zed", version: "2.0.0" },
    },
    path: "/different/root",
    version: "1.0.0",
  };
  assert.equal(dependencyTreeHash(first), dependencyTreeHash(second));
  assert.notEqual(
    dependencyTreeHash(first),
    dependencyTreeHash({
      ...second,
      dependencies: { ...second.dependencies, alpha: { version: "1.0.1" } },
    }),
  );
});
