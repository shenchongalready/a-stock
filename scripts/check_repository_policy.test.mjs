import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  collectRepositorySnapshot,
  decodePolicyText,
  IMPORT_BASELINE_SHA,
  parsePolicyArgs,
  validateMakefileContract,
  validateRepositorySnapshot,
  validateToolchain,
} from "./check_repository_policy.mjs";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const BASE = {
  ...collectRepositorySnapshot(ROOT),
  branch: "frontend/policy-fixture",
  head: "a".repeat(40),
  head_is_commit: true,
  worktree_clean: true,
};
const EXPECTED_RESULT = {
  import_baseline_entries: 765,
  current_files: BASE.files.length,
  visual_goldens: 163,
  design_references: 2,
  governance_files: 20,
};
const APPROVED_GLOBAL_IGNORES = Object.freeze([
  "dist/**",
  "build/**",
  "node_modules/**",
  "coverage/**",
  "playwright-report/**",
  "test-results/**",
  "e2e/**/*-snapshots/**",
  "screenshots/**",
  "design/reference/**",
  "*.config.js",
  "**/*.timestamp-*.mjs",
]);
const ESLINT_CONFIG_SOURCE = readFileSync(path.join(ROOT, "eslint.config.js"), "utf8");

function readConfiguredGlobalIgnores(source) {
  const prefix = "export const GLOBAL_IGNORES = Object.freeze([";
  const start = source.indexOf(prefix);
  const end = source.indexOf("\n]);", start + prefix.length);
  assert.ok(start >= 0 && end > start, "GLOBAL_IGNORES declaration missing");
  const literals = source
    .slice(start + prefix.length, end)
    .split("\n")
    .map((line) => line.replace(/\s*\/\/.*$/u, "").trim())
    .filter(Boolean)
    .map((line) => {
      const match = line.match(/^("(?:\\.|[^"\\])*"),?$/u);
      assert.ok(match, "GLOBAL_IGNORES must contain one JSON string per line");
      return JSON.parse(match[1]);
    });
  assert.match(source, /\{\s*ignores:\s*GLOBAL_IGNORES,\s*\}/u);
  return Object.freeze(literals);
}

const GLOBAL_IGNORES = readConfiguredGlobalIgnores(ESLINT_CONFIG_SOURCE);

function clone() {
  return JSON.parse(JSON.stringify(BASE));
}

function findFile(snapshot, filePath) {
  const file = snapshot.files.find(({ path: candidate }) => candidate === filePath);
  assert.ok(file, `fixture missing ${filePath}`);
  return file;
}

function findBaselineFile(snapshot, filePath) {
  const file = snapshot.import_baseline.files.find(({ path: candidate }) => candidate === filePath);
  assert.ok(file, `baseline fixture missing ${filePath}`);
  return file;
}

function addFile(snapshot, filePath, content = "fixture") {
  snapshot.files.push({
    path: filePath,
    kind: "file",
    mode: "100644",
    object_id: null,
    size: Buffer.byteLength(content),
    sha256: createHash("sha256").update(content).digest("hex"),
    content,
  });
}

function expectFailure(name, mutate, message) {
  test(name, () => {
    const snapshot = clone();
    mutate(snapshot);
    assert.throws(() => validateRepositorySnapshot(snapshot), message);
  });
}

test("CODEOWNERS contract and root allowance are exact", () => {
  assert.equal(
    findFile(BASE, "CODEOWNERS").content,
    "[Owner Decisions]\n"
      + "/CODEOWNERS                    @sparrow @root\n"
      + "/docs/programs/**/PRD.md       @sparrow @root\n"
      + "/docs/programs/**/decisions/** @sparrow @root\n",
  );
  assert.doesNotThrow(() => validateRepositorySnapshot(clone()));
});

expectFailure(
  "CODEOWNERS root allowance does not expand to sibling names",
  (snapshot) => addFile(snapshot, "CODEOWNERS.backup", "@sparrow @root\n"),
  /unapproved repository file: CODEOWNERS\.backup/u,
);

function validateGlobalIgnores(ignores) {
  assert.deepEqual(
    [...ignores],
    [...APPROVED_GLOBAL_IGNORES],
    "ESLint ignore 必须等于完整精确批准集合",
  );
}

test("ESLint 只精确排除冻结设计参考", () => {
  assert.doesNotThrow(() => validateGlobalIgnores(GLOBAL_IGNORES));
});

for (const [name, ignores] of [
  ["缺失精确排除", GLOBAL_IGNORES.filter((pattern) => pattern !== "design/reference/**")],
  ...[
    "**/*",
    "src/**/*",
    "scripts/**/*",
    "**/*.js",
    "**/*.mjs",
    "design/**",
    "**/design/**",
  ].map((pattern) => [`新增 ${pattern}`, [...GLOBAL_IGNORES, pattern]]),
]) {
  test(`ESLint ${name}时 fail closed`, () => {
    assert.throws(() => validateGlobalIgnores(ignores), /完整精确批准集合/u);
  });
}

test("当前独立仓满足完整 repository policy", () => {
  assert.equal(BASE.import_baseline.sha, IMPORT_BASELINE_SHA);
  assert.deepEqual(validateRepositorySnapshot(clone()), EXPECTED_RESULT);
});

test("受控 architecture 任务分支通过", () => {
  const snapshot = clone();
  snapshot.branch = "architecture/workbench";
  assert.equal(validateRepositorySnapshot(snapshot).import_baseline_entries, 765);
});

expectFailure(
  "Git 查询异常时 fail closed",
  (snapshot) => {
    snapshot.git_ok = false;
  },
  /Git query did not complete/u,
);

expectFailure(
  "拒绝空任务名",
  (snapshot) => {
    snapshot.branch = "architecture/";
  },
  /branch task name missing/u,
);

expectFailure(
  "拒绝分支控制字符",
  (snapshot) => {
    snapshot.branch = "frontend/task\u0001";
  },
  /control character in branch/u,
);

expectFailure(
  "拒绝非法分支前缀",
  (snapshot) => {
    snapshot.branch = "feature/unreviewed";
  },
  /branch naming policy failed/u,
);

for (const identity of [
  ["cl", "aude"].join(""),
  ["co", "dex"].join(""),
  ["open", "ai"].join(""),
  ["anth", "ropic"].join(""),
  ["g", "pt"].join(""),
]) {
  expectFailure(
    `拒绝供应商或模型专属分支名 ${identity}`,
    (snapshot) => {
      snapshot.branch = `frontend/${identity}-task`;
    },
    /provider-specific branch/u,
  );
}

test("默认拒绝 detached HEAD", () => {
  const snapshot = clone();
  snapshot.branch = "";
  assert.throws(
    () => validateRepositorySnapshot(snapshot),
    /detached HEAD forbidden without --allow-detached-head/u,
  );
});

test("显式只读模式接受 clean exact-SHA detached HEAD", () => {
  const snapshot = clone();
  snapshot.branch = "";
  assert.equal(
    validateRepositorySnapshot(snapshot, { allow_detached_head: true }).import_baseline_entries,
    765,
  );
});

test("显式只读模式拒绝 dirty detached HEAD", () => {
  const snapshot = clone();
  snapshot.branch = "";
  snapshot.worktree_clean = false;
  assert.throws(
    () => validateRepositorySnapshot(snapshot, { allow_detached_head: true }),
    /detached HEAD worktree must be clean/u,
  );
});

test("显式只读模式拒绝无效 detached commit", () => {
  const snapshot = clone();
  snapshot.branch = "";
  snapshot.head = "not-a-commit";
  assert.throws(
    () => validateRepositorySnapshot(snapshot, { allow_detached_head: true }),
    /detached HEAD is not an exact commit SHA/u,
  );
});

test("显式只读模式拒绝 commit 查询失败", () => {
  const snapshot = clone();
  snapshot.branch = "";
  snapshot.head_is_commit = false;
  assert.throws(
    () => validateRepositorySnapshot(snapshot, { allow_detached_head: true }),
    /detached HEAD commit query failed/u,
  );
});

test("detached 开关不放行命名分支", () => {
  assert.throws(
    () => validateRepositorySnapshot(clone(), { allow_detached_head: true }),
    /--allow-detached-head requires detached HEAD/u,
  );
});

test("CLI 只接受唯一 detached 开关", () => {
  assert.deepEqual(parsePolicyArgs([]), { allow_detached_head: false });
  assert.deepEqual(parsePolicyArgs(["--allow-detached-head"]), { allow_detached_head: true });
  for (const args of [["--unknown"], ["--allow-detached-head", "--allow-detached-head"]]) {
    assert.throws(() => parsePolicyArgs(args), /unknown policy argument/u);
  }
});

expectFailure(
  "拒绝 SOURCE-MANIFEST 字节漂移",
  (snapshot) => {
    snapshot.manifest_sha256 = "0".repeat(64);
  },
  /SOURCE-MANIFEST.json byte drift/u,
);

expectFailure(
  "拒绝 SOURCE-MANIFEST Git 对象漂移",
  (snapshot) => {
    findFile(snapshot, "SOURCE-MANIFEST.json").object_id = "0".repeat(40);
  },
  /manifest Git object drift/u,
);

for (const [field, value, message] of [
  ["schema_version", 2, /manifest schema version drift/u],
  ["repository", "other", /manifest repository drift/u],
  ["source_sha", "0".repeat(40), /manifest source SHA drift/u],
  ["entry_count", 764, /manifest entry_count drift/u],
]) {
  expectFailure(
    `拒绝 manifest ${field} 漂移`,
    (snapshot) => {
      snapshot.manifest[field] = value;
    },
    message,
  );
}

expectFailure(
  "拒绝 manifest 重复目标",
  (snapshot) => {
    snapshot.manifest.entries[1].target_path = snapshot.manifest.entries[0].target_path;
  },
  /duplicate manifest target/u,
);

expectFailure(
  "拒绝 manifest 重复来源",
  (snapshot) => {
    snapshot.manifest.entries[1].source_path = snapshot.manifest.entries[0].source_path;
  },
  /duplicate manifest source/u,
);

test("当前批准 route 测试内容演进不改写导入来源证明", () => {
  const snapshot = clone();
  const current = findFile(snapshot, "src/test/apiRouteAudit.test.ts");
  current.size += 17;
  current.sha256 = "1".repeat(64);
  current.object_id = "2".repeat(40);
  assert.deepEqual(validateRepositorySnapshot(snapshot), EXPECTED_RESULT);
});

test("当前新增安全 src 测试 fixture 可通过路径边界", () => {
  const snapshot = clone();
  addFile(snapshot, "src/test/approved-route.fixture.ts", "export const fixture = true;");
  assert.equal(validateRepositorySnapshot(snapshot).current_files, EXPECTED_RESULT.current_files + 1);
});

test("当前新增安全 backend contract 可通过精确路径边界", () => {
  const snapshot = clone();
  addFile(snapshot, "contracts/backend/additive.json", "{}");
  assert.equal(validateRepositorySnapshot(snapshot).current_files, EXPECTED_RESULT.current_files + 1);
});

expectFailure(
  "拒绝非 backend contract",
  (snapshot) => addFile(snapshot, "contracts/frontend/unreviewed.json", "{}"),
  /unapproved repository file/u,
);

test("导入基线证明不受当前分支、HEAD 或 worktree 内容影响", () => {
  const snapshot = clone();
  snapshot.branch = "frontend/another-approved-task";
  snapshot.head = "b".repeat(40);
  findFile(snapshot, "src/main.tsx").sha256 = "3".repeat(64);
  assert.equal(validateRepositorySnapshot(snapshot).import_baseline_entries, 765);
});

for (const [name, mutate, message] of [
  ["SHA 前移", (snapshot) => { snapshot.import_baseline.sha = snapshot.head; }, /import baseline SHA drift/u],
  ["缺失", (snapshot) => { snapshot.import_baseline.exists = false; }, /import baseline missing/u],
  ["非祖先", (snapshot) => { snapshot.import_baseline.is_ancestor = false; }, /not an ancestor/u],
  ["tree 漂移", (snapshot) => { snapshot.import_baseline.tree_id = "0".repeat(40); }, /baseline tree drift/u],
  ["mode 漂移", (snapshot) => { findBaselineFile(snapshot, "src/main.tsx").mode = "100755"; }, /baseline mode drift/u],
  ["tree object 漂移", (snapshot) => { findBaselineFile(snapshot, "src/main.tsx").object_id = "0".repeat(40); }, /baseline tree object drift/u],
  ["blob object 漂移", (snapshot) => { findBaselineFile(snapshot, "src/main.tsx").blob_object_id = "0".repeat(40); }, /baseline blob object drift/u],
  ["size 漂移", (snapshot) => { findBaselineFile(snapshot, "src/main.tsx").size += 1; }, /baseline size drift/u],
  ["blob size 漂移", (snapshot) => { findBaselineFile(snapshot, "src/main.tsx").blob_size += 1; }, /baseline blob size drift/u],
  ["SHA256 漂移", (snapshot) => { findBaselineFile(snapshot, "src/main.tsx").sha256 = "0".repeat(64); }, /baseline content hash drift/u],
]) {
  expectFailure(`拒绝导入基线 ${name}`, mutate, message);
}

expectFailure(
  "拒绝未批准仓库文件",
  (snapshot) => addFile(snapshot, "notes.txt"),
  /unapproved repository file/u,
);

for (const filePath of [
  ".env.local",
  ".env.production",
  "private.pem",
  "credentials",
  "tokens",
  "docs/access-token.md",
  "docs/user.password.txt",
  "docs/private-key.note",
  "docs/service_credentials.json",
  "docs/client-secret.yaml",
  "docs/id_ed25519.backup",
]) {
  expectFailure(
    `拒绝 secret-like 文件 ${filePath}`,
    (snapshot) => addFile(snapshot, filePath),
    /secret-like file forbidden/u,
  );
}

test("语义色 token 文件不是凭据文件", () => {
  assert.doesNotThrow(() => validateRepositorySnapshot(clone()));
});

for (const filePath of [
  "node_modules/demo/index.js",
  "dist/index.js",
  "coverage/report.json",
  "playwright-report/index.html",
  "test-results/result.json",
  ".vite/cache.json",
]) {
  expectFailure(
    `拒绝生成物 ${filePath}`,
    (snapshot) => addFile(snapshot, filePath),
    /generated artifact tracked/u,
  );
}

const command = (...parts) => parts.join(" ");
const rawArgument = (source) => ({ source });
function nodeCall(callee, executable, args) {
  if (callee === "exec" || callee === "execSync") {
    return `${callee}(${JSON.stringify(command(executable, ...args))})`;
  }
  const rendered = args.map((value) =>
    typeof value === "string" ? JSON.stringify(value) : value.source);
  return `${callee}(${JSON.stringify(executable)}, [${rendered.join(", ")}])`;
}

for (const [name, filePath, content, message] of [
  [
    "reviewed 反例 scripts publish",
    "scripts/publish.mjs",
    command("docker", "push", "registry.invalid/frontend"),
    /production control forbidden \(container registry write\)/u,
  ],
  [
    "reviewed 反例 scripts orchestrate",
    "scripts/orchestrate.mjs",
    command("ssh", "root@production"),
    /production control forbidden \(remote shell or copy\)/u,
  ],
  [
    "reviewed 反例 production workflow",
    ".gitea/workflows/production.yml",
    command("docker", "push", "registry.invalid/frontend"),
    /production control forbidden \(container registry write\)/u,
  ],
  [
    "reviewed 反例 access token 文档",
    "docs/access-token.md",
    "placeholder",
    /secret-like file forbidden/u,
  ],
  [
    "reviewed 反例未批准设计文件",
    "design/unreviewed.js",
    "export default {};",
    /unapproved repository file/u,
  ],
]) {
  expectFailure(name, (snapshot) => addFile(snapshot, filePath, content), message);
}

for (const [name, parts, message] of [
  ["registry login", ["docker", "login", "registry.invalid"], /container registry write/u],
  ["cluster control", ["kubectl", "apply", "-f", "prod.yml"], /cluster control/u],
  [
    "production compose",
    ["docker", "compose", "-f", "compose.production.yml", "up"],
    /production compose/u,
  ],
  ["package publish", ["npm", "publish"], /package or release publish/u],
  ["repository remote write", ["git", "push", "origin", "main"], /repository remote write/u],
  ["traffic rollback", ["rollback", "production"], /release control/u],
  ["cross repository copy", ["cp", "dist/app.js", "../other/app.js"], /cross-repository write/u],
]) {
  expectFailure(
    `拒绝中性脚本名中的 ${name}`,
    (snapshot) => addFile(snapshot, "scripts/task-runner.mjs", command(...parts)),
    message,
  );
}

expectFailure(
  "Makefile 中的生产控制内容同样 fail closed",
  (snapshot) => {
    findFile(snapshot, "Makefile").content += `\nrelease:\n\t${command("docker", "push", "registry.invalid/frontend")}\n`;
  },
  /production control forbidden \(container registry write\)/u,
);

for (const [name, content, message] of [
  [
    "execFile registry write",
    nodeCall("execFile", "docker", ["push", "registry.invalid/image"]),
    /container registry write/u,
  ],
  [
    "spawnSync registry auth",
    nodeCall("spawnSync", "docker", ["login", "registry.invalid"]),
    /container registry write/u,
  ],
  [
    "spawn repository write",
    nodeCall("spawn", "git", ["push", "origin", "master"]),
    /repository remote write/u,
  ],
  [
    "execFile production compose",
    nodeCall("execFile", "docker", ["compose", "-f", "compose.production.yml", "up", "-d"]),
    /production compose/u,
  ],
  [
    "execSync image registry write",
    nodeCall("execSync", "docker", ["image", "push", "registry.invalid/image"]),
    /container registry write/u,
  ],
  [
    "execSync configured registry write",
    nodeCall("execSync", "docker", ["--config", "/tmp/config", "push", "registry.invalid/image"]),
    /container registry write/u,
  ],
]) {
  expectFailure(
    `拒绝 reviewed R2 ${name}`,
    (snapshot) => addFile(snapshot, "scripts/programmatic-control.mjs", content),
    message,
  );
}

for (const [name, content, message] of [
  [
    "dynamic Docker registry target",
    nodeCall("execFile", "docker", ["push", rawArgument("imageRef")]),
    /container registry write/u,
  ],
  [
    "dynamic Git branch",
    nodeCall("spawn", "git", ["push", "origin", rawArgument("branch")]),
    /repository remote write/u,
  ],
  [
    "dynamic package path",
    nodeCall("execFile", "npm", ["publish", rawArgument("packagePath")]),
    /package or release publish/u,
  ],
  [
    "dynamic production Compose file",
    nodeCall("execFile", "docker", ["compose", "-f", rawArgument("productionFile"), "up"]),
    /production compose/u,
  ],
  [
    "dynamic cross repository copy",
    nodeCall("execFile", "cp", [rawArgument("source"), "../other/app.js"]),
    /cross-repository write/u,
  ],
  [
    "buildx push equals option",
    nodeCall("execFile", "docker", ["buildx", "build", "--push=true", "."]),
    /container registry write/u,
  ],
  [
    "repository write after config option",
    nodeCall(
      "execFile",
      "git",
      ["-c", "safe.directory=*", "push", "origin", "master"],
    ),
    /repository remote write/u,
  ],
]) {
  expectFailure(
    `拒绝 reviewed R3 ${name}`,
    (snapshot) => addFile(snapshot, "scripts/programmatic-control.mjs", content),
    message,
  );
}

for (const [name, content, message] of [
  [
    "dynamic registry auth target",
    nodeCall("spawnSync", "docker", ["login", rawArgument("registry")]),
    /container registry write/u,
  ],
  [
    "dynamic image registry target",
    nodeCall("execFile", "docker", ["image", "push", rawArgument("imageRef")]),
    /container registry write/u,
  ],
  [
    "dynamic Compose profile",
    nodeCall("execFile", "docker", ["compose", "--profile", rawArgument("profile"), "restart"]),
    /production compose/u,
  ],
  [
    "dynamic cross repository move",
    nodeCall("execFile", "mv", ["dist/app.js", rawArgument("target")]),
    /cross-repository write/u,
  ],
]) {
  expectFailure(
    `拒绝 ${name}`,
    (snapshot) => addFile(snapshot, "scripts/programmatic-control.mjs", content),
    message,
  );
}

for (const callee of ["exec", "execSync", "execFile", "execFileSync", "spawn", "spawnSync"]) {
  expectFailure(
    `拒绝 ${callee} 的直接字面量 Git 写`,
    (snapshot) => addFile(
      snapshot,
      "scripts/programmatic-control.mjs",
      nodeCall(callee, "git", ["push", "origin", "master"]),
    ),
    /repository remote write/u,
  );
}

for (const [name, content, message] of [
  [
    "programmatic package publish",
    nodeCall("execFileSync", "npm", ["publish"]),
    /package or release publish/u,
  ],
  [
    "programmatic release",
    nodeCall("spawnSync", "gh", ["release", "create", "v1"]),
    /package or release publish/u,
  ],
  [
    "programmatic cross repository copy",
    nodeCall("execFile", "cp", ["dist/app.js", "../other/app.js"]),
    /cross-repository write/u,
  ],
]) {
  expectFailure(
    `拒绝 ${name}`,
    (snapshot) => addFile(snapshot, "scripts/programmatic-control.mjs", content),
    message,
  );
}

test("安全 Node 子进程 Docker build 与 Git fetch 继续允许", () => {
  const snapshot = clone();
  addFile(
    snapshot,
    "scripts/local-build.mjs",
    [
      nodeCall("execFile", "docker", ["build", rawArgument("buildContext")]),
      nodeCall("spawnSync", "git", ["fetch", "origin"]),
      nodeCall("exec", "npm", ["test"]),
      nodeCall("execFile", "cp", ["src/main.tsx", "dist/main.tsx"]),
    ].join("\n"),
  );
  assert.equal(validateRepositorySnapshot(snapshot).current_files, EXPECTED_RESULT.current_files + 1);
});

for (const [name, filePath, content, message] of [
  [
    "Shell buildx push equals option",
    "scripts/publish-image.sh",
    `#!/bin/sh\n${command("docker", "buildx", "build", "--push=true", ".")}\n`,
    /container registry write/u,
  ],
  [
    "Makefile dynamic Compose target",
    "Makefile",
    `\npublish:\n\t${command("docker", "compose", "-f", "\"$file\"", "up")}\n`,
    /production compose/u,
  ],
  [
    "YAML dynamic copy operands",
    ".gitea/workflows/production.yml",
    `name: production\njobs:\n  publish:\n    steps:\n      - run: ${command("cp", "\"$source\"", "\"$target\"")}\n`,
    /cross-repository write/u,
  ],
]) {
  expectFailure(
    `拒绝 reviewed R4 ${name}`,
    (snapshot) => {
      if (filePath === "Makefile") findFile(snapshot, filePath).content += content;
      else addFile(snapshot, filePath, content);
    },
    message,
  );
}

test("安全 Shell Docker build、Git fetch 与本仓静态复制继续允许", () => {
  const snapshot = clone();
  addFile(
    snapshot,
    "scripts/local-operations.sh",
    [
      "#!/bin/sh",
      command("docker", "build", "\"$context\""),
      command("git", "fetch", "\"$remote\""),
      command("cp", "src/main.tsx", "dist/main.tsx"),
    ].join("\n"),
  );
  assert.equal(validateRepositorySnapshot(snapshot).current_files, EXPECTED_RESULT.current_files + 1);
});

for (const [name, filePath, content] of [
  [
    "Shell inline -f dynamic target",
    "scripts/compose-up.sh",
    `#!/bin/sh\n${command("docker", "compose", "-f=\"$file\"", "up")}\n`,
  ],
  [
    "Makefile inline -f dynamic target",
    "Makefile",
    `\npublish:\n\t${command("docker", "compose", "-f=$file", "up")}\n`,
  ],
  [
    "Workflow inline -f dynamic target",
    ".gitea/workflows/production.yml",
    `name: production\njobs:\n  publish:\n    steps:\n      - run: ${command("docker", "compose", "-f=\"$file\"", "up")}\n`,
  ],
  [
    "Node inline -f dynamic target",
    "scripts/programmatic-control.mjs",
    nodeCall("execFile", "docker", ["compose", rawArgument("`-f=${file}`"), "up"]),
  ],
]) {
  expectFailure(
    `拒绝 reviewed R5 ${name}`,
    (snapshot) => {
      if (filePath === "Makefile") findFile(snapshot, filePath).content += content;
      else addFile(snapshot, filePath, content);
    },
    /production control forbidden \(production compose\)/u,
  );
}

expectFailure(
  "拒绝静态 production inline -f Compose",
  (snapshot) => addFile(
    snapshot,
    "scripts/production-compose.sh",
    `#!/bin/sh\n${command("docker", "compose", "-f=compose.production.yml", "up")}\n`,
  ),
  /production control forbidden \(production compose\)/u,
);

test("静态本地 inline -f Compose 对 Shell 与 Node 继续允许", () => {
  const snapshot = clone();
  addFile(
    snapshot,
    "scripts/local-compose.sh",
    `#!/bin/sh\n${command("docker", "compose", "-f=compose.local.yml", "up")}\n`,
  );
  addFile(
    snapshot,
    "scripts/local-compose.mjs",
    nodeCall("execFile", "docker", ["compose", "-f=compose.local.yml", "up"]),
  );
  assert.equal(validateRepositorySnapshot(snapshot).current_files, EXPECTED_RESULT.current_files + 2);
});

for (const [name, content, message] of [
  [
    "double-quoted -f concatenation",
    nodeCall("execFile", "docker", [
      "compose",
      rawArgument('"-f=" + file'),
      "up",
    ]),
    /production compose/u,
  ],
  [
    "single-quoted --file concatenation",
    nodeCall("execFile", "docker", [
      "compose",
      rawArgument("'--file=' + file"),
      "up",
    ]),
    /production compose/u,
  ],
  [
    "double-quoted --profile concatenation",
    nodeCall("execFile", "docker", [
      "compose",
      rawArgument('"--profile=" + profile'),
      "restart",
    ]),
    /production compose/u,
  ],
  [
    "single-quoted --push concatenation",
    nodeCall("execFile", "docker", [
      "buildx",
      "build",
      rawArgument("'--push=' + flag"),
      ".",
    ]),
    /container registry write/u,
  ],
]) {
  expectFailure(
    `拒绝 reviewed R6 ${name}`,
    (snapshot) => addFile(snapshot, "scripts/programmatic-control.mjs", content),
    message,
  );
}

test("安全 Node 拼接 Docker tag 与动态 Git remote 继续允许", () => {
  const snapshot = clone();
  addFile(
    snapshot,
    "scripts/local-programmatic-control.mjs",
    [
      nodeCall("execFile", "docker", [
        "build",
        rawArgument('"--tag=" + localTag'),
        ".",
      ]),
      nodeCall("execFile", "git", ["fetch", rawArgument("remote")]),
    ].join("\n"),
  );
  assert.equal(validateRepositorySnapshot(snapshot).current_files, EXPECTED_RESULT.current_files + 1);
});

for (const [name, content, message] of [
  [
    "parenthesized -f concatenation",
    nodeCall("execFile", "docker", [
      "compose",
      rawArgument('("-f=" + file)'),
      "up",
    ]),
    /production compose/u,
  ],
  [
    "parenthesized single-quoted --push concatenation",
    nodeCall("execFile", "docker", [
      "buildx",
      "build",
      rawArgument("('--push=' + flag)"),
      ".",
    ]),
    /container registry write/u,
  ],
  [
    "nested parenthesized --profile concatenation",
    nodeCall("execFile", "docker", [
      "compose",
      rawArgument("((\"--profile=\" + profile))"),
      "restart",
    ]),
    /production compose/u,
  ],
]) {
  expectFailure(
    `拒绝 reviewed R7 ${name}`,
    (snapshot) => addFile(snapshot, "scripts/programmatic-control.mjs", content),
    message,
  );
}

test("安全括号化 Docker tag 拼接继续允许", () => {
  const snapshot = clone();
  addFile(
    snapshot,
    "scripts/local-programmatic-control.mjs",
    nodeCall("execFile", "docker", [
      "build",
      rawArgument('("--tag=" + localTag)'),
      ".",
    ]),
  );
  assert.equal(validateRepositorySnapshot(snapshot).current_files, EXPECTED_RESULT.current_files + 1);
});

test("安全脚本内容继续允许演进", () => {
  const snapshot = clone();
  addFile(snapshot, "scripts/check-local-format.mjs", "process.stdout.write('ok');");
  assert.equal(validateRepositorySnapshot(snapshot).current_files, EXPECTED_RESULT.current_files + 1);
});

test("只精确批准中央 GitLab CI 消费的 helper 路径", () => {
  const snapshot = clone();
  const paths = [
    "ci/ci_build_frontend_image.sh",
    "ci/ci_cleanup_frontend_image.sh",
    "ci/ci_create_handoff_pr.py",
    "ci/ci_frontend_gate.sh",
    "ci/ci_frontend_governance_gate.sh",
    "ci/ci_publish_frontend_image.sh",
    "ci/ci_select_frontend_changes.sh",
    "ci/frontend_handoff_manifest.py",
    "ci/frontend_release_manifest.py",
  ];
  assert.ok(paths.every((filePath) => findFile(snapshot, filePath)));
  assert.doesNotThrow(() => validateRepositorySnapshot(snapshot));
});

expectFailure(
  "发布 helper 复制到其他 ci 路径仍拒绝",
  (snapshot) => {
    addFile(
      snapshot,
      "ci/copied-publisher.sh",
      findFile(snapshot, "ci/ci_publish_frontend_image.sh").content,
    );
  },
  /production control forbidden|unapproved repository file/u,
);

expectFailure(
  "发布 helper 复制到 scripts 仍拒绝生产控制",
  (snapshot) => {
    addFile(
      snapshot,
      "scripts/copied-publisher.sh",
      findFile(snapshot, "ci/ci_publish_frontend_image.sh").content,
    );
  },
  /production control forbidden \(container registry write\)/u,
);

expectFailure(
  "获准发布 helper 仍不得混入远程 shell",
  (snapshot) => {
    findFile(snapshot, "ci/ci_publish_frontend_image.sh").content += `\n${command("ssh", "root@production")}\n`;
  },
  /production control forbidden \(remote shell or copy\)/u,
);

expectFailure(
  "获准发布 helper 仍不得混入远端仓库写",
  (snapshot) => {
    findFile(snapshot, "ci/ci_publish_frontend_image.sh").content += `\n${command("git", "push", "origin", "master")}\n`;
  },
  /production control forbidden \(repository remote write\)/u,
);

expectFailure(
  "未批准的相邻 frontend workflow 仍拒绝",
  (snapshot) => addFile(snapshot, ".gitea/workflows/frontend-release.yml", "name: release"),
  /unapproved repository file/u,
);

expectFailure(
  "未批准的中性 workflow 仍 fail closed",
  (snapshot) => addFile(snapshot, ".gitea/workflows/check.yml", "name: check"),
  /unapproved repository file/u,
);

expectFailure(
  "生产控制文件内容读取异常时 fail closed",
  (snapshot) => {
    findFile(snapshot, "scripts/first-screen-js.mjs").content = null;
  },
  /current file content unreadable/u,
);

expectFailure(
  "生产控制文件控制字符时 fail closed",
  (snapshot) => {
    findFile(snapshot, "scripts/first-screen-js.mjs").content += "\u0001";
  },
  /control character in production control file/u,
);

expectFailure(
  "生产控制文件 symlink 时 fail closed",
  (snapshot) => {
    findFile(snapshot, "scripts/first-screen-js.mjs").kind = "symlink";
  },
  /symlink forbidden/u,
);

test("生产控制文件非 UTF-8 时 fail closed", () => {
  assert.throws(
    () => decodePolicyText("scripts/unsafe.mjs", Buffer.from([0xff])),
    /non-UTF-8 current file/u,
  );
});

for (const filePath of [
  "web/src/main.tsx",
  "web/screenshots/debug.png",
]) {
  expectFailure(
    `拒绝二次 web 嵌套 ${filePath}`,
    (snapshot) => addFile(snapshot, filePath),
    /nested web path forbidden/u,
  );
}

for (const filePath of [
  "backend/app.py",
  "alembic/versions/001.py",
  "migrations/001.sql",
  "pyproject.toml",
  "uv.lock",
  "deploy/release.sh",
  "docker-compose.prod.yml",
  "scripts/deploy-prod",
]) {
  expectFailure(
    `拒绝后端或生产入口 ${filePath}`,
    (snapshot) => addFile(snapshot, filePath),
    /backend or deployment path forbidden|production deployment entry forbidden/u,
  );
}

expectFailure(
  "拒绝控制字符路径",
  (snapshot) => addFile(snapshot, "notes/\u0001.txt"),
  /control character in path/u,
);

expectFailure(
  "拒绝 symlink",
  (snapshot) => {
    findFile(snapshot, "README.md").kind = "symlink";
  },
  /symlink forbidden/u,
);

expectFailure(
  "拒绝供应商专属文件名",
  (snapshot) => addFile(snapshot, `agents/${["co", "dex"].join("")}.md`),
  /provider-specific path forbidden/u,
);

expectFailure(
  "拒绝治理文档中的供应商身份",
  (snapshot) => {
    findFile(snapshot, "README.md").content += `\n${["Open", "AI"].join("")}`;
  },
  /provider identity/u,
);

expectFailure(
  "拒绝治理文档控制字符",
  (snapshot) => {
    findFile(snapshot, "README.md").content += "\u0001";
  },
  /control character in governance file/u,
);

expectFailure(
  "拒绝缺失治理文件",
  (snapshot) => {
    snapshot.files = snapshot.files.filter(({ path: filePath }) => filePath !== "docs/TASKS.md");
  },
  /approved governance file missing/u,
);

for (const filePath of [
  "docs/FRONTEND_CLI_PROMPT.md",
  "docs/FRONTEND_DEV_GUIDE.md",
  "docs/FRONTEND_SPECS.md",
  "docs/FRONTEND_TECHNICAL.md",
  "docs/FRONTEND_TODO.md",
  "docs/FRONTEND_BUGS.md",
  "docs/ROADMAP.md",
  "docs/archive/old.md",
]) {
  expectFailure(
    `拒绝重建旧文档 ${filePath}`,
    (snapshot) => addFile(snapshot, filePath, "# 旧入口"),
    /legacy document forbidden|documentation archive forbidden/u,
  );
}

expectFailure(
  "拒绝删除稳定文档入口",
  (snapshot) => {
    snapshot.files = snapshot.files.filter(({ path: filePath }) => filePath !== "docs/PAGESPEC.md");
  },
  /approved governance file missing|stable document missing/u,
);

expectFailure(
  "拒绝稳定文档本地链接漂移",
  (snapshot) => {
    const file = findFile(snapshot, "docs/README.md");
    file.content = file.content.replace("(TASKS.md)", "(MISSING.md)");
  },
  /documentation link target missing/u,
);

expectFailure(
  "拒绝重复开放任务状态",
  (snapshot) => {
    const file = findFile(snapshot, "docs/TASKS.md");
    file.content +=
      "\n| [#15 重复](https://git.a-stock.cc/a-stock/a-stock-frontend/issues/15) | 重复 | 重复 |\n";
  },
  /duplicate open task status/u,
);

expectFailure(
  "拒绝删除设置任务模块章节",
  (snapshot) => {
    const file = findFile(snapshot, "docs/TASKS.md");
    file.content = file.content.replace("## 设置", "## 已删除设置");
  },
  /task module section count drift/u,
);

expectFailure(
  "拒绝重复设置任务模块章节",
  (snapshot) => {
    findFile(snapshot, "docs/TASKS.md").content += "\n## 设置\n冲突任务状态。\n";
  },
  /task module section count drift/u,
);

expectFailure(
  "拒绝任务模块章节顺序漂移",
  (snapshot) => {
    const file = findFile(snapshot, "docs/TASKS.md");
    file.content = file.content
      .replace("## 设置", "## __SETTING_PLACEHOLDER__")
      .replace("## Ops", "## 设置")
      .replace("## __SETTING_PLACEHOLDER__", "## Ops");
  },
  /task module section order drift/u,
);

for (const literal of [
  "web-next",
  ".dc.html",
  "docs/plans",
  "docs/archive",
  "本地合批",
  "冻结 origin",
  "裸推 master",
]) {
  expectFailure(
    `拒绝旧文档或流程重新进入 ${literal}`,
    (snapshot) => {
      findFile(snapshot, "docs/README.md").content += `\n${literal}\n`;
    },
    /legacy documentation literal/u,
  );
}

for (const [runtime, version] of [["Node", "26.0.0"], ["npm", "10.0.0"]]) {
  expectFailure(
    `拒绝旧工具链 ${runtime} ${version} 进入活文档`,
    (snapshot) => {
      findFile(snapshot, "docs/README.md").content += `\n${runtime} ${version}\n`;
    },
    new RegExp(`${runtime} documentation version drift`, "u"),
  );
}

expectFailure(
  "拒绝角色缺失权限头",
  (snapshot) => {
    findFile(snapshot, "agents/developer-a.md").content =
      findFile(snapshot, "agents/developer-a.md").content.replace(/^---[\s\S]*?---\n/u, "");
  },
  /permission header missing/u,
);

expectFailure(
  "拒绝权限头缺少 write_scope",
  (snapshot) => {
    const file = findFile(snapshot, "agents/developer-a.md");
    file.content = file.content.replace(/^write_scope:.*\n/mu, "");
  },
  /permission header write_scope missing/u,
);

expectFailure(
  "拒绝重复 role_id",
  (snapshot) => {
    const file = findFile(snapshot, "agents/developer-b.md");
    file.content = file.content.replace("role_id: frontend-developer-b", "role_id: frontend-developer-a");
  },
  /duplicate role_id/u,
);

expectFailure(
  "拒绝重复 worktree",
  (snapshot) => {
    const file = findFile(snapshot, "agents/developer-b.md");
    file.content = file.content.replace(
      "worktree: /Users/shen/project/a-stock-frontend-developer-b",
      "worktree: /Users/shen/project/a-stock-frontend-developer-a",
    );
  },
  /duplicate worktree/u,
);

expectFailure(
  "拒绝 verifier 目录拼接 master",
  (snapshot) => {
    const file = findFile(snapshot, "agents/verifier.md");
    file.content = file.content.replace(
      "worktree: /Users/shen/project/a-stock-frontend",
      "worktree: /Users/shen/project/a-stock-frontend@master",
    );
  },
  /worktree drift/u,
);

expectFailure(
  "拒绝 verifier 缺少独立 branch",
  (snapshot) => {
    const file = findFile(snapshot, "agents/verifier.md");
    file.content = file.content.replace(/^branch: master\n/mu, "");
  },
  /permission header branch missing/u,
);

expectFailure(
  "拒绝 README 拼接 verifier 目录和分支",
  (snapshot) => {
    const file = findFile(snapshot, "README.md");
    file.content = file.content.replace(
      "/Users/shen/project/a-stock-frontend` | `master",
      "/Users/shen/project/a-stock-frontend@master` | `master",
    );
  },
  /README verifier path joins branch/u,
);

expectFailure(
  "拒绝角色缺失日常流程",
  (snapshot) => {
    const file = findFile(snapshot, "agents/verifier.md");
    file.content = file.content.replace("## 日常流程", "## 验证步骤");
  },
  /role section missing/u,
);

expectFailure(
  "拒绝把角色正文塞入 AGENTS.md",
  (snapshot) => {
    findFile(snapshot, "AGENTS.md").content += "\n## 日常流程\n";
  },
  /AGENTS.md contains role body/u,
);

expectFailure(
  "拒绝 AGENTS.md 缺少角色路由",
  (snapshot) => {
    const file = findFile(snapshot, "AGENTS.md");
    file.content = file.content.replace("agents/verifier.md", "agents/missing.md");
  },
  /AGENTS.md route missing/u,
);

expectFailure(
  "拒绝共同规范 exact-SHA 链接漂移",
  (snapshot) => {
    const file = findFile(snapshot, "docs/CODE-STANDARDS.md");
    file.content = file.content.replaceAll(
      "b46e1f45494d56b274041a1c6f0d99656fdb605f",
      "0".repeat(40),
    );
  },
  /shared standards exact-SHA link count drift/u,
);

expectFailure(
  "拒绝重复共同规范 exact-SHA URL",
  (snapshot) => {
    const file = findFile(snapshot, "docs/CODE-STANDARDS.md");
    const url = file.content.match(/https:\/\/git\.a-stock\.cc\/[^\s)]+\/CODE-STANDARDS\.md/u)?.[0];
    assert.ok(url);
    file.content += `\n${url}\n`;
  },
  /shared standards exact-SHA link count drift: 2/u,
);

for (const section of [
  "## 1. 固定工具链与可重复构建",
  "## 3. 依赖方向与模块边界",
  "## 5. 完整用户流程、五态与数据诚实",
  "## 6. 视觉一致性",
  "## 8. 组件、hook、抽象与文件规模",
  "## 9. 可访问性与交互",
  "## 11. 简洁与全链路性能",
]) {
  expectFailure(
    `拒绝删除稳定规范章节 ${section}`,
    (snapshot) => {
      const file = findFile(snapshot, "docs/CODE-STANDARDS.md");
      file.content = file.content.replace(section, "## 已删除");
    },
    /frontend standards section count drift/u,
  );
}

expectFailure(
  "拒绝重复稳定章节及冲突正文",
  (snapshot) => {
    const file = findFile(snapshot, "docs/CODE-STANDARDS.md");
    file.content += "\n## 11. 简洁与全链路性能\n- 冲突正文：只看最短代码。\n";
  },
  /frontend standards section count drift.+: 2/u,
);

expectFailure(
  "拒绝角色缺少唯一规范入口",
  (snapshot) => {
    const file = findFile(snapshot, "agents/verifier.md");
    file.content = file.content.replace("docs/CODE-STANDARDS.md", "docs/OTHER.md");
  },
  /standards route count drift/u,
);

expectFailure(
  "拒绝 consumer 重复规范入口",
  (snapshot) => {
    const file = findFile(snapshot, "agents/verifier.md");
    file.content += "\n再次阅读 docs/CODE-STANDARDS.md。\n";
  },
  /standards route count drift.+: 2/u,
);

expectFailure(
  "拒绝角色文件复制规范正文",
  (snapshot) => {
    findFile(snapshot, "agents/developer-a.md").content +=
      "\n## 11. 简洁与全链路性能\n";
  },
  /frontend standards body duplicated/u,
);

expectFailure(
  "拒绝第二份前端规范文档",
  (snapshot) => addFile(snapshot, "docs/FRONTEND-CODE-STANDARDS.md", "# 重复规范"),
  /competing frontend standards document/u,
);

expectFailure(
  "拒绝前端规范失去中文主导",
  (snapshot) => {
    const file = findFile(snapshot, "docs/CODE-STANDARDS.md");
    file.content += `\n${"english ".repeat(10_000)}`;
  },
  /frontend standards must remain Chinese-first/u,
);

expectFailure(
  "拒绝把两个消费者恢复为所有抽象的硬前置",
  (snapshot) => {
    const file = findFile(snapshot, "docs/CODE-STANDARDS.md");
    file.content += "\n- 新抽象必须有两个以上真实消费者。\n";
  },
  /single-consumer boundary abstraction forbidden/u,
);

test("必要的单消费者安全 Schema 契约抽象未被规范禁止", () => {
  const standards = findFile(clone(), "docs/CODE-STANDARDS.md").content;
  assert.match(standards, /强制安全、Schema 或契约边界/u);
  assert.match(standards, /单消费者.+必要边界也可以成立/u);
  assert.doesNotMatch(standards, /新抽象.+必须.+两个以上真实消费者/u);
});

expectFailure(
  "拒绝视觉 golden 数量漂移",
  (snapshot) => {
    const index = snapshot.files.findIndex(({ path: filePath }) =>
      filePath.startsWith("e2e/ladle-visual.spec.ts-snapshots/"),
    );
    snapshot.files.splice(index, 1);
  },
  /visual golden count drift/u,
);

expectFailure(
  "拒绝设计参考漂移",
  (snapshot) => {
    findFile(snapshot, "design/reference/support.js").path = "design/reference/renamed.js";
  },
  /unapproved repository file|design reference drift/u,
);

test("工具链版本必须精确匹配", () => {
  assert.doesNotThrow(() => validateToolchain("22.17.0", "11.16.0"));
  assert.throws(() => validateToolchain("22.17.1", "11.16.0"), /Node version drift/u);
  assert.throws(() => validateToolchain("22.17.0", "11.15.0"), /npm version drift/u);
});

test("Makefile 在 policy 测试前锁定实际工具链", () => {
  const content = findFile(clone(), "Makefile").content;
  assert.doesNotThrow(() => validateMakefileContract(content));
  for (const anchor of [
    "node -p 'process.versions.node'",
    '= "22.17.0"',
    "npm --version",
    '= "11.16.0"',
    "node --test scripts/check_repository_policy.test.mjs",
    "node scripts/check_repository_policy.mjs $(POLICY_ARGS)",
  ]) {
    assert.throws(
      () => validateMakefileContract(content.replace(anchor, "drifted")),
      /Makefile policy gate (contract|order) drift/u,
    );
  }
});

test("Makefile 工具链检查不得移到测试之后", () => {
  const content = findFile(clone(), "Makefile").content;
  const drifted = content
    .replace("\tnode --test scripts/check_repository_policy.test.mjs\n", "")
    .replace("policy:\n", "policy:\n\tnode --test scripts/check_repository_policy.test.mjs\n");
  assert.throws(() => validateMakefileContract(drifted), /Makefile policy gate order drift/u);
});
