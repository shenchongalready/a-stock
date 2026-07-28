import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { lstatSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const EXPECTED_MANIFEST_SHA256 =
  "d337367bd68b735d042bb2a8d665a285095733a5a3c31d0e44e91301efaa7c0d";
const EXPECTED_MANIFEST_OBJECT_ID = "6962413c41fca3650570eb0284c514c612d379b7";
const EXPECTED_SOURCE_SHA = "58aaafca6c33b667b2fd2c4e2e187a33e7b634e6";
const EXPECTED_SOURCE_ENTRIES = 765;
const EXPECTED_VISUAL_GOLDENS = 163;
const EXPECTED_NODE_VERSION = "22.17.0";
const EXPECTED_NPM_VERSION = "11.16.0";
const EXPECTED_DESIGN_REFERENCES = Object.freeze(
  ["design/reference/support.js", "design/reference/投研终端-重构.dc.html"],
);
export const APPROVED_GOVERNANCE_PATHS = Object.freeze([
  ".gitea/issue_template/bug.md",
  ".gitea/issue_template/feature.md",
  ".gitea/issue_template/verification.md",
  ".gitea/pull_request_template.md",
  "AGENTS.md",
  "Makefile",
  "README.md",
  "agents/COMMON.md",
  "agents/architect.md",
  "agents/developer-a.md",
  "agents/developer-b.md",
  "agents/verifier.md",
  "docs/CODE-STANDARDS.md",
  "docs/ROADMAP.md",
  "scripts/check_repository_policy.mjs",
  "scripts/check_repository_policy.test.mjs",
]);

const ROLE_FILES = Object.freeze({
  "agents/architect.md": {
    role_id: "frontend-architect",
    worktree: "/Users/shen/project/a-stock-frontend-architect",
  },
  "agents/developer-a.md": {
    role_id: "frontend-developer-a",
    worktree: "/Users/shen/project/a-stock-frontend-developer-a",
  },
  "agents/developer-b.md": {
    role_id: "frontend-developer-b",
    worktree: "/Users/shen/project/a-stock-frontend-developer-b",
  },
  "agents/verifier.md": {
    role_id: "frontend-verifier",
    worktree: "/Users/shen/project/a-stock-frontend",
    branch: "master",
  },
});

const ROLE_SECTIONS = Object.freeze(
  ["职责与读写边界", "首次接入", "日常流程", "Review 与验收", "升级接口", "禁止事项"]
    .map((name) => `## ${name}`),
);
const PROHIBITED_IDENTITIES = Object.freeze([
  ["Clau", "de"].join(""),
  ["Co", "dex"].join(""),
  ["Open", "AI"].join(""),
  ["Anth", "ropic"].join(""),
  ["G", "PT"].join(""),
]);
function invariant(condition, message) {
  if (!condition) throw new Error(`repository policy: ${message}`);
}
function hasControl(value, allowTextWhitespace = false) {
  return [...value].some((character) => {
    const code = character.codePointAt(0);
    return code === 127 || (code < 32 && !(allowTextWhitespace && [9, 10, 13].includes(code)));
  });
}
function sha256(bytes) {
  return createHash("sha256").update(bytes).digest("hex");
}
function git(root, args, encoding = "utf8") {
  try {
    return execFileSync("git", args, { cwd: root, encoding });
  } catch (error) {
    const detail = error instanceof Error ? error.message.split("\n")[0] : "unknown";
    throw new Error(`repository policy: Git query failed (${args.join(" ")}): ${detail}`);
  }
}
function parseIndex(root) {
  const output = git(root, ["ls-files", "-z", "--stage"], "buffer").toString("utf8");
  const entries = new Map();
  for (const record of output.split("\0").filter(Boolean)) {
    const match = /^(\d{6}) ([0-9a-f]{40}) (\d)\t([\s\S]+)$/.exec(record);
    invariant(match, "unexpected git ls-files --stage output");
    invariant(match[3] === "0", `unmerged index entry: ${match[4]}`);
    entries.set(match[4], { mode: match[1], object_id: match[2] });
  }
  return entries;
}
function fileRecord(root, filePath, index) {
  const absolute = path.join(root, filePath);
  const stat = lstatSync(absolute);
  if (stat.isSymbolicLink()) return { path: filePath, kind: "symlink" };
  invariant(stat.isFile(), `unsupported filesystem entry: ${filePath}`);
  const bytes = readFileSync(absolute);
  const gitEntry = index.get(filePath);
  return {
    path: filePath,
    kind: "file",
    mode: gitEntry?.mode ?? (stat.mode & 0o111 ? "100755" : "100644"),
    object_id: gitEntry?.object_id ?? null,
    size: bytes.length,
    sha256: sha256(bytes),
    content: APPROVED_GOVERNANCE_PATHS.includes(filePath) ? bytes.toString("utf8") : null,
  };
}
export function collectRepositorySnapshot(root) {
  const index = parseIndex(root);
  const listed = git(root, ["ls-files", "-z", "--cached", "--others", "--exclude-standard"], "buffer")
    .toString("utf8")
    .split("\0")
    .filter(Boolean);
  const manifestBytes = readFileSync(path.join(root, "SOURCE-MANIFEST.json"));
  return {
    git_ok: true,
    branch: git(root, ["branch", "--show-current"]).trim(),
    head: git(root, ["rev-parse", "--verify", "HEAD^{commit}"]).trim(),
    head_is_commit: true,
    worktree_clean: git(root, ["status", "--porcelain=v1"]).trim() === "",
    manifest_sha256: sha256(manifestBytes),
    manifest: JSON.parse(manifestBytes.toString("utf8")),
    files: [...new Set(listed)].sort().map((filePath) => fileRecord(root, filePath, index)),
  };
}
function validatePath(filePath) {
  invariant(filePath && !path.posix.isAbsolute(filePath), `unsafe path: ${filePath}`);
  invariant(!filePath.includes("\\") && path.posix.normalize(filePath) === filePath, `unsafe path: ${filePath}`);
  invariant(!hasControl(filePath), `control character in path: ${filePath}`);
  const segments = filePath.split("/");
  invariant(!segments.includes("..") && !segments.includes("."), `unsafe path segment: ${filePath}`);

  const lower = filePath.toLowerCase();
  const base = segments.at(-1).toLowerCase();
  const artifact = /(^|\/)(node_modules|dist|coverage|playwright-report|test-results|\.vite|\.cache)(\/|$)/u;
  invariant(!artifact.test(lower), `generated artifact tracked: ${filePath}`);
  invariant(!lower.startsWith("web/"), `nested web path forbidden: ${filePath}`);
  invariant(
    !/^(backend|alembic|migrations|deploy)\//u.test(lower) &&
      !/(^|\/)(alembic|migrations)(\/|$)/u.test(lower) &&
      !["pyproject.toml", "uv.lock"].includes(base) &&
      !/^requirements.*\.txt$/u.test(base),
    `backend or deployment path forbidden: ${filePath}`,
  );
  invariant(
    !/^docker-compose(?:\..+)?\.ya?ml$/u.test(base) &&
      !/^compose(?:\..+)?\.ya?ml$/u.test(base) &&
      !/^scripts\/(deploy|release)[^/]*$/u.test(lower),
    `production deployment entry forbidden: ${filePath}`,
  );
  const secretLike =
    (base.startsWith(".env") && base !== ".env.example") ||
    /\.(pem|key|p12|pfx|jks|keystore)$/u.test(base) ||
    /^(id_rsa|id_ed25519|credentials?|secrets?|tokens?)$/u.test(base);
  invariant(!secretLike, `secret-like file forbidden: ${filePath}`);
  for (const identity of PROHIBITED_IDENTITIES) {
    invariant(!lower.includes(identity.toLowerCase()), `provider-specific path forbidden: ${filePath}`);
  }
}
function parsePermissionHeader(filePath, content) {
  const match = /^---\n([\s\S]*?)\n---\n/u.exec(content);
  invariant(match, `permission header missing: ${filePath}`);
  const header = Object.fromEntries(
    match[1].split("\n").map((line) => {
      const separator = line.indexOf(":");
      invariant(separator > 0, `invalid permission header: ${filePath}`);
      return [line.slice(0, separator).trim(), line.slice(separator + 1).trim()];
    }),
  );
  for (const key of ["role_id", "worktree", "read_scope", "write_scope"]) {
    invariant(header[key], `permission header ${key} missing: ${filePath}`);
  }
  return header;
}
function validateRoles(fileMap) {
  const roleIds = new Set();
  const worktrees = new Set();
  for (const [filePath, expected] of Object.entries(ROLE_FILES)) {
    const content = fileMap.get(filePath)?.content;
    invariant(typeof content === "string", `role file missing: ${filePath}`);
    const header = parsePermissionHeader(filePath, content);
    invariant(!roleIds.has(header.role_id), `duplicate role_id: ${header.role_id}`);
    invariant(!worktrees.has(header.worktree), `duplicate worktree: ${header.worktree}`);
    roleIds.add(header.role_id);
    worktrees.add(header.worktree);
    invariant(header.role_id === expected.role_id, `role_id drift: ${filePath}`);
    invariant(header.worktree === expected.worktree, `worktree drift: ${filePath}`);
    if (expected.branch) {
      invariant(header.branch, `permission header branch missing: ${filePath}`);
      invariant(header.branch === expected.branch, `branch drift: ${filePath}`);
    }
    for (const section of ROLE_SECTIONS) {
      invariant(content.includes(section), `role section missing (${section}): ${filePath}`);
    }
  }
}
function validateGovernance(fileMap) {
  for (const filePath of APPROVED_GOVERNANCE_PATHS) {
    const content = fileMap.get(filePath)?.content;
    invariant(typeof content === "string", `approved governance file missing: ${filePath}`);
    invariant(!hasControl(content, true), `control character in governance file: ${filePath}`);
    for (const identity of PROHIBITED_IDENTITIES) {
      invariant(!content.toLowerCase().includes(identity.toLowerCase()), `provider identity in ${filePath}`);
    }
  }
  const agents = fileMap.get("AGENTS.md").content;
  invariant(agents.split("\n").length <= 30, "AGENTS.md must remain navigation-only");
  invariant(!agents.includes("role_id:") && !ROLE_SECTIONS.some((section) => agents.includes(section)), "AGENTS.md contains role body");
  for (const required of ["agents/COMMON.md", ...Object.keys(ROLE_FILES), "docs/CODE-STANDARDS.md"]) {
    invariant(agents.includes(required), `AGENTS.md route missing: ${required}`);
  }
  const readme = fileMap.get("README.md").content;
  invariant(!readme.includes("/Users/shen/project/a-stock-frontend@master"), "README verifier path joins branch");
  invariant(
    readme.includes("| Frontend Verifier | `/Users/shen/project/a-stock-frontend` | `master` |"),
    "README verifier directory/branch drift",
  );
  validateRoles(fileMap);
}
export function validateToolchain(nodeVersion, npmVersion) {
  invariant(nodeVersion === EXPECTED_NODE_VERSION, `Node version drift: ${nodeVersion}`);
  invariant(npmVersion === EXPECTED_NPM_VERSION, `npm version drift: ${npmVersion}`);
}
export function validateMakefileContract(content) {
  const recipe = /^policy:\n((?:\t.*\n)+)/mu.exec(content)?.[1] ?? "";
  const anchors = [
    "node -p 'process.versions.node'",
    `= "${EXPECTED_NODE_VERSION}"`,
    "npm --version",
    `= "${EXPECTED_NPM_VERSION}"`,
    "node --test scripts/check_repository_policy.test.mjs",
    "node scripts/check_repository_policy.mjs $(POLICY_ARGS)",
  ];
  const positions = anchors.map((anchor) => recipe.indexOf(anchor));
  invariant(positions.every((position) => position >= 0), "Makefile policy gate contract drift");
  invariant(positions.every((position, index) => index === 0 || position > positions[index - 1]), "Makefile policy gate order drift");
}
export function parsePolicyArgs(args) {
  if (args.length === 0) return { allow_detached_head: false };
  invariant(
    args.length === 1 && args[0] === "--allow-detached-head",
    `unknown policy argument: ${args.join(" ")}`,
  );
  return { allow_detached_head: true };
}
function validateBranch(snapshot, options) {
  invariant(typeof snapshot.branch === "string", "branch query returned invalid value");
  invariant(!hasControl(snapshot.branch), "control character in branch");
  const lower = snapshot.branch.toLowerCase();
  for (const identity of PROHIBITED_IDENTITIES) {
    invariant(!lower.includes(identity.toLowerCase()), "provider-specific branch forbidden");
  }
  if (!snapshot.branch) {
    invariant(options.allow_detached_head, "detached HEAD forbidden without --allow-detached-head");
    invariant(snapshot.head_is_commit === true, "detached HEAD commit query failed");
    invariant(/^[0-9a-f]{40}$/u.test(snapshot.head), "detached HEAD is not an exact commit SHA");
    invariant(snapshot.worktree_clean === true, "detached HEAD worktree must be clean");
    return;
  }
  invariant(!options.allow_detached_head, "--allow-detached-head requires detached HEAD");
  invariant(!/^(frontend|architecture|docs|sre)\/$/u.test(snapshot.branch), "branch task name missing");
  invariant(
    snapshot.branch === "master" ||
      /^(frontend|architecture|docs|sre)\/[a-z0-9][a-z0-9._-]*$/u.test(snapshot.branch),
    `branch naming policy failed: ${snapshot.branch}`,
  );
}
function validateManifest(snapshot, fileMap) {
  const manifest = snapshot.manifest;
  invariant(snapshot.manifest_sha256 === EXPECTED_MANIFEST_SHA256, "SOURCE-MANIFEST.json byte drift");
  invariant(manifest.schema_version === 1, "manifest schema version drift");
  invariant(manifest.repository === "a-stock-frontend", "manifest repository drift");
  invariant(manifest.source_sha === EXPECTED_SOURCE_SHA, "manifest source SHA drift");
  invariant(manifest.entry_count === EXPECTED_SOURCE_ENTRIES, "manifest entry_count drift");
  invariant(manifest.entries?.length === EXPECTED_SOURCE_ENTRIES, "manifest entries length drift");
  invariant(manifest.business_freeze_sha === manifest.expected_business_freeze_sha, "business freeze identity drift");
  invariant(manifest.config_sha256 === manifest.expected_config_sha256, "split config identity drift");
  const manifestFile = fileMap.get("SOURCE-MANIFEST.json");
  invariant(manifestFile?.object_id === EXPECTED_MANIFEST_OBJECT_ID, "manifest Git object drift");

  const targets = new Set();
  const sources = new Set();
  for (const entry of manifest.entries) {
    validatePath(entry.target_path);
    invariant(!targets.has(entry.target_path), `duplicate manifest target: ${entry.target_path}`);
    invariant(!sources.has(entry.source_path), `duplicate manifest source: ${entry.source_path}`);
    targets.add(entry.target_path);
    sources.add(entry.source_path);
    const actual = fileMap.get(entry.target_path);
    invariant(actual?.kind === "file", `manifest source missing: ${entry.target_path}`);
    if (entry.target_path !== "AGENTS.md") {
      invariant(actual.mode === entry.mode, `source mode drift: ${entry.target_path}`);
      invariant(actual.size === entry.size, `source size drift: ${entry.target_path}`);
      invariant(actual.sha256 === entry.sha256, `source content drift: ${entry.target_path}`);
      invariant(actual.object_id === entry.object_id, `source Git object drift: ${entry.target_path}`);
    } else {
      invariant(actual.mode === "100644", "AGENTS.md mode drift");
    }
  }
  return targets;
}
export function validateRepositorySnapshot(snapshot, options = { allow_detached_head: false }) {
  invariant(snapshot.git_ok === true, "Git query did not complete");
  validateBranch(snapshot, options);

  const fileMap = new Map();
  for (const file of snapshot.files) {
    invariant(!fileMap.has(file.path), `duplicate repository path: ${file.path}`);
    validatePath(file.path);
    invariant(file.kind !== "symlink", `symlink forbidden: ${file.path}`);
    fileMap.set(file.path, file);
  }
  const targets = validateManifest(snapshot, fileMap);
  const allowed = new Set(["SOURCE-MANIFEST.json", ...targets, ...APPROVED_GOVERNANCE_PATHS]);
  for (const filePath of fileMap.keys()) invariant(allowed.has(filePath), `unapproved repository file: ${filePath}`);
  validateGovernance(fileMap);
  validateMakefileContract(fileMap.get("Makefile").content);

  const goldenCount = snapshot.files.filter(
    ({ path: filePath }) => filePath.startsWith("e2e/ladle-visual.spec.ts-snapshots/") && filePath.endsWith(".png"),
  ).length;
  invariant(goldenCount === EXPECTED_VISUAL_GOLDENS, `visual golden count drift: ${goldenCount}`);
  const references = snapshot.files
    .map(({ path: filePath }) => filePath)
    .filter((filePath) => filePath.startsWith("design/reference/"))
    .sort();
  invariant(JSON.stringify(references) === JSON.stringify(EXPECTED_DESIGN_REFERENCES), "design reference drift");
  for (const root of ["src/", "public/", "e2e/", "scripts/"]) {
    invariant(snapshot.files.some(({ path: filePath }) => filePath.startsWith(root)), `root layout missing: ${root}`);
  }
  return {
    source_entries: EXPECTED_SOURCE_ENTRIES,
    visual_goldens: goldenCount,
    design_references: references.length,
    governance_files: APPROVED_GOVERNANCE_PATHS.length,
  };
}
export function checkRepositoryPolicy(root, options) {
  return validateRepositorySnapshot(collectRepositorySnapshot(root), options);
}
const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
  const result = checkRepositoryPolicy(root, parsePolicyArgs(process.argv.slice(2)));
  process.stdout.write(
    `repository policy PASS source_entries=${result.source_entries} visual_goldens=${result.visual_goldens} design_references=${result.design_references} governance_files=${result.governance_files}\n`,
  );
}
