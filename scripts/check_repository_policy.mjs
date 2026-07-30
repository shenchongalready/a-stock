import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import { Buffer } from "node:buffer";
import { lstatSync, readFileSync } from "node:fs";
import path from "node:path";
import { TextDecoder } from "node:util";
import { fileURLToPath } from "node:url";

export const EXPECTED_MANIFEST_SHA256 =
  "d337367bd68b735d042bb2a8d665a285095733a5a3c31d0e44e91301efaa7c0d";
const EXPECTED_MANIFEST_OBJECT_ID = "6962413c41fca3650570eb0284c514c612d379b7";
export const IMPORT_BASELINE_SHA = "066d29cd27ee4ae2ec6489469b6a1bf5da343513";
const EXPECTED_IMPORT_BASELINE_TREE = "fe4a4ebd330e8f12525a539d170396b2e91fd203";
const EXPECTED_SOURCE_SHA = "58aaafca6c33b667b2fd2c4e2e187a33e7b634e6";
const EXPECTED_SOURCE_ENTRIES = 765;
const EXPECTED_VISUAL_GOLDENS = 163;
const EXPECTED_NODE_VERSION = "22.17.0";
const EXPECTED_NPM_VERSION = "11.16.0";
const EXPECTED_DESIGN_REFERENCES = Object.freeze(
  ["design/reference/support.js", "design/reference/投研终端-重构.dc.html"],
);
const SAFE_NON_SECRET_PATHS = Object.freeze(["src/styles/tokens.css"]);
const APPROVED_FRONTEND_CI_PATHS = Object.freeze([
  ".gitea/workflows/frontend-ci.yml",
  ".gitea/workflows/frontend-publish.yml",
  "ci/ci_build_frontend_image.sh",
  "ci/ci_cleanup_frontend_image.sh",
  "ci/ci_create_handoff_pr.py",
  "ci/ci_frontend_gate.sh",
  "ci/ci_frontend_governance_gate.sh",
  "ci/ci_publish_frontend_image.sh",
  "ci/ci_select_frontend_changes.sh",
  "ci/frontend_handoff_manifest.py",
  "ci/frontend_release_manifest.py",
]);
const PRODUCTION_CONTROL_EXCEPTIONS = Object.freeze({
  "ci/ci_publish_frontend_image.sh": Object.freeze(["container registry write"]),
  "scripts/check_frontend_ci_artifacts.test.mjs": Object.freeze([
    "cluster control",
    "container registry write",
    "cross-repository write",
    "package or release publish",
    "production compose",
    "release control",
    "remote shell or copy",
    "repository remote write",
  ]),
});
const PRODUCTION_CONTROL_RULES = Object.freeze([
  ["container registry write", /\bdocker\s+(?:(?:--config(?:=|\s+)\S+)\s+)*(?:image\s+)?(?:login|push)\b/iu],
  ["container registry write", /\bcapture_docker(?:_input)?\s+(?:registry-login|image-push)\b/u],
  ["container registry write", /\bdocker\s+buildx\s+build\b[^\r\n]*\s--push(?:=(?:true|1))?(?:\s|$)/iu],
  ["remote shell or copy", /\b(?:ssh|scp|rsync)\s+[^\r\n]+/iu],
  ["remote shell or copy", /\b(?:execFile|spawn)(?:Sync)?\s*\(\s*["'](?:ssh|scp|rsync)["']/u],
  ["cluster control", /\bkubectl\s+[^\r\n]+/iu],
  ["cluster control", /\b(?:execFile|spawn)(?:Sync)?\s*\(\s*["']kubectl["']/u],
  ["production compose", /\bdocker(?:-|\s+)compose\b[^\r\n]*(?:prod|production)[^\r\n]*\b(?:up|down|restart|pull|push)\b/iu],
  ["package or release publish", /\b(?:npm|pnpm|yarn|gh|gitea)\s+[^\r\n]*\b(?:publish|release)\b/iu],
  ["repository remote write", /\bgit\s+[^\r\n]*\bpush\b/iu],
  ["release control", /(?:^|[\n\r;&|])\s*(?:deploy|release|rollback|cutover|switch[-_]?traffic)\s+[^\r\n]+/iu],
  ["release control", /\b(?:exec|execFile|spawn)(?:Sync)?\s*\(\s*["'][^"']*\b(?:deploy|release|rollback|cutover|switch[-_]?traffic)\s+/iu],
  ["cross-repository write", /\b(?:cp|mv)\s+[^\r\n]*(?:\.\.\/|\/(?:opt|srv|var\/www)\/)/iu],
]);
const NODE_CALL_PATTERN =
  /\b(exec(?:File)?(?:Sync)?|spawn(?:Sync)?)\s*\(\s*("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)\s*(?:,\s*\[([\s\S]*?)\])?/gu;
const STRING_LITERAL_PATTERN = /^(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)$/u;
const PROD_TOKEN = /(?:^|[._/-])prod(?:uction)?(?:[._/-]|$)/iu;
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
  "docs/FRONTEND_ARCHITECTURE.md",
  "docs/PAGESPEC.md",
  "docs/README.md",
  "docs/TASKS.md",
  "scripts/check_repository_policy.mjs",
  "scripts/check_repository_policy.test.mjs",
]);
const APPROVED_EVOLUTION_ROOTS = Object.freeze([
  "contracts/backend/",
  "docs/",
  "e2e/",
  "public/",
  "scripts/",
  "src/",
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
const FRONTEND_STANDARDS_PATH = "docs/CODE-STANDARDS.md";
const SHARED_STANDARDS_URL =
  "https://git.a-stock.cc/a-stock/a-stock-deploy/src/commit/"
  + "b46e1f45494d56b274041a1c6f0d99656fdb605f/docs/CODE-STANDARDS.md";
const FRONTEND_STANDARDS_SECTIONS = Object.freeze([
  "## 1. 固定工具链与可重复构建",
  "## 2. TypeScript 与 API 边界",
  "## 3. 依赖方向与模块边界",
  "## 4. 数据请求、缓存与异步所有权",
  "## 5. 完整用户流程、五态与数据诚实",
  "## 6. 视觉一致性",
  "## 8. 组件、hook、抽象与文件规模",
  "## 9. 可访问性与交互",
  "## 11. 简洁与全链路性能",
  "## 12. 测试规范",
  "## 13. Git、Issue 与 PR",
  "## 14. Review 清单",
]);
const STABLE_FRONTEND_DOCUMENTS = Object.freeze([
  "docs/README.md",
  "docs/TASKS.md",
  "docs/FRONTEND_ARCHITECTURE.md",
  "docs/CODE-STANDARDS.md",
  "docs/PAGESPEC.md",
]);
const TASK_MODULE_SECTIONS = Object.freeze([
  "## 应用壳与导航",
  "## Today",
  "## 个股",
  "## 决策",
  "## 组合",
  "## 市场",
  "## 发现",
  "## 研究",
  "## 设置",
  "## Ops",
  "## 设计系统与工程治理",
]);
const LEGACY_DOCUMENT_BASENAMES = new Set([
  "frontendcliprompt.md",
  "frontenddevguide.md",
  "frontendspecs.md",
  "frontendtechnical.md",
  "frontendtodo.md",
  "frontendbugs.md",
  "roadmap.md",
  "todo.md",
  "bugs.md",
]);
const LEGACY_DOCUMENT_LITERALS = Object.freeze([
  "web-next",
  ".dc.html",
  "docs/plans",
  "docs/archive",
  "本地合批",
  "冻结 origin",
  "裸推 master",
]);
const STANDARDS_CONSUMERS = Object.freeze([
  "AGENTS.md",
  "README.md",
  "agents/COMMON.md",
  ...Object.keys(ROLE_FILES),
]);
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
function isProductionControlPath(filePath) {
  return filePath === "Makefile"
    || filePath.startsWith("scripts/")
    || filePath.startsWith("ci/")
    || filePath.startsWith(".gitea/workflows/");
}
export function decodePolicyText(filePath, bytes) {
  invariant(bytes instanceof Uint8Array, `current file content unreadable: ${filePath}`);
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    throw new Error(`repository policy: non-UTF-8 current file: ${filePath}`);
  }
}
function readCurrentFile(root, filePath) {
  try {
    return readFileSync(path.join(root, filePath));
  } catch {
    throw new Error(`repository policy: current file read failed: ${filePath}`);
  }
}
function validateProductionControlContent(filePath, content) {
  invariant(typeof content === "string", `current file content unreadable: ${filePath}`);
  invariant(!hasControl(content, true), `control character in production control file: ${filePath}`);
  const allowed = new Set(PRODUCTION_CONTROL_EXCEPTIONS[filePath] ?? []);
  for (const [label, pattern] of PRODUCTION_CONTROL_RULES) {
    invariant(allowed.has(label) || !pattern.test(content), `production control forbidden (${label}): ${filePath}`);
  }
  for (const command of extractLiteralCommands(content)) {
    const label = classifyProductionCommand(command);
    invariant(!label || allowed.has(label), `production control forbidden (${label}): ${filePath}`);
  }
  for (const command of extractShellCommands(filePath, content)) {
    const label = classifyProductionCommand(command);
    invariant(!label || allowed.has(label), `production control forbidden (${label}): ${filePath}`);
  }
}
function decodeLiteral(literal) {
  const body = literal.slice(1, -1);
  if (literal.startsWith("`") && body.includes("${")) return null;
  return body.replace(/\\(["'`\\])/gu, "$1");
}
function splitArguments(text) {
  if (typeof text !== "string") return null;
  const result = [];
  let start = 0;
  let depth = 0;
  let quote = null;
  let escaped = false;
  for (let index = 0; index <= text.length; index += 1) {
    const character = text[index];
    if (quote) {
      if (escaped) escaped = false;
      else if (character === "\\") escaped = true;
      else if (character === quote) quote = null;
      continue;
    }
    if (["\"", "'", "`"].includes(character)) quote = character;
    else if (["(", "{", "["].includes(character)) depth += 1;
    else if ([")", "}", "]"].includes(character)) depth -= 1;
    else if ((character === "," && depth === 0) || index === text.length) {
      result.push(text.slice(start, index).trim());
      start = index + 1;
    }
  }
  return result.filter(Boolean);
}
function outerClosingParen(expression) {
  let depth = 0;
  let quote = null;
  let escaped = false;
  for (let index = 0; index < expression.length; index += 1) {
    const character = expression[index];
    if (quote) {
      if (escaped) escaped = false;
      else if (character === "\\") escaped = true;
      else if (character === quote) quote = null;
      continue;
    }
    if (["\"", "'", "`"].includes(character)) quote = character;
    else if (character === "(") depth += 1;
    else if (character === ")" && (depth -= 1) === 0) return index;
  }
  return -1;
}
function stripBalancedOuterParens(expression) {
  let result = expression.trim();
  while (result.startsWith("(") && outerClosingParen(result) === result.length - 1) {
    result = result.slice(1, -1).trim();
  }
  return result;
}
function parseDynamicConcatenation(argument) {
  const expression = stripBalancedOuterParens(argument);
  const match = /^("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')\s*\+\s*[\s\S]+\s*$/u.exec(expression);
  if (!match) return null;
  const prefix = decodeLiteral(match[1]);
  return prefix === null ? null : normalizeDynamicArgument(prefix);
}
function parseArgumentArray(text) {
  const argumentsList = splitArguments(text);
  if (!argumentsList) return null;
  return argumentsList.flatMap((argument) => {
    if (!STRING_LITERAL_PATTERN.test(argument)) {
      return parseDynamicConcatenation(argument) ?? [null];
    }
    const decoded = decodeLiteral(argument);
    return decoded === null ? normalizeDynamicArgument(argument.slice(1, -1)) : [decoded];
  });
}
function extractLiteralCommands(content) {
  return [...content.matchAll(NODE_CALL_PATTERN)].flatMap((match) => {
    const executable = decodeLiteral(match[2]);
    if (!executable) return [];
    if (match[1] === "exec" || match[1] === "execSync") {
      return [executable.trim().split(/\s+/u)];
    }
    const args = parseArgumentArray(match[3]);
    return args ? [[executable, ...args]] : [];
  });
}
function normalizeDynamicArgument(text) {
  const inline = /^(-f|--file|--profile|--push)=/iu.exec(text);
  return inline ? [inline[1], null] : [null];
}
function pushShellToken(tokens, text, dynamic) {
  if (!text && !dynamic) return;
  if (dynamic) {
    tokens.push(...normalizeDynamicArgument(text));
    return;
  }
  tokens.push(text);
}
function parseShellLine(line) {
  const commands = [];
  let tokens = [];
  let text = "";
  let quote = null;
  let escaped = false;
  let dynamic = false;
  const finishToken = () => {
    pushShellToken(tokens, text, dynamic);
    text = "";
    dynamic = false;
  };
  const finishCommand = () => {
    finishToken();
    if (tokens.length) commands.push(tokens);
    tokens = [];
  };
  for (let index = 0; index < line.length; index += 1) {
    const character = line[index];
    if (escaped) {
      text += character;
      escaped = false;
      continue;
    }
    if (character === "\\") {
      escaped = true;
      continue;
    }
    if (quote) {
      if (character === quote) quote = null;
      else {
        text += character;
        if (character === "$" || quote === "`") dynamic = true;
      }
      continue;
    }
    if (["\"", "'", "`"].includes(character)) {
      quote = character;
      if (character === "`") dynamic = true;
    } else if (/\s/u.test(character)) {
      finishToken();
    } else if ([";", "&", "|"].includes(character)) {
      finishCommand();
    } else if (character === "#" && !text) {
      break;
    } else {
      text += character;
      if (character === "$") dynamic = true;
    }
  }
  finishCommand();
  return commands;
}
function extractShellCommands(filePath, content) {
  const isMakefile = filePath === "Makefile";
  const isWorkflow = filePath.startsWith(".gitea/workflows/") && /\.ya?ml$/iu.test(filePath);
  const isShell = /\.(?:ba|z|k)?sh$/iu.test(filePath) || /^#![^\r\n]*\bsh\b/u.test(content);
  if (!isMakefile && !isWorkflow && !isShell) return [];
  return content.split(/\r?\n/u).flatMap((sourceLine) => {
    if (isMakefile && !sourceLine.startsWith("\t")) return [];
    let line = sourceLine.trim().replace(/^[@+-]\s*/u, "");
    if (isWorkflow) line = line.replace(/^(?:-\s*)?(?:run|script)\s*:\s*/iu, "");
    if (!line || ["|", ">", "|-", ">-"].includes(line)) return [];
    return parseShellLine(line);
  });
}
function commandName(value) {
  return typeof value === "string" ? path.posix.basename(value).toLowerCase() : "";
}
function dockerOperation(args) {
  let index = 0;
  while (typeof args[index] === "string" && args[index].startsWith("-")) {
    const option = args[index];
    index += 1;
    if (["--config", "--context", "--host", "-H"].includes(option)) index += 1;
  }
  return args.slice(index);
}
function productionCompose(args) {
  const action = args.some((value) =>
    typeof value === "string"
    && ["up", "down", "restart", "pull", "push"].includes(value.toLowerCase()));
  if (!action) return false;
  return args.some((value, index) => {
    if (typeof value !== "string") return false;
    if (["-f", "--file", "--profile"].includes(value.toLowerCase())) {
      const target = args[index + 1];
      return target === null || (typeof target === "string" && PROD_TOKEN.test(target));
    }
    const inline = /^(?:-f|--file|--profile)=(.*)$/iu.exec(value);
    return inline ? PROD_TOKEN.test(inline[1]) : false;
  });
}
function gitOperation(args) {
  let index = 0;
  while (typeof args[index] === "string" && args[index].startsWith("-")) {
    const option = args[index];
    index += 1;
    if (["-C", "-c", "--config-env", "--git-dir", "--work-tree"].includes(option)) index += 1;
  }
  return typeof args[index] === "string" ? args[index].toLowerCase() : null;
}
function unsafeCopy(args) {
  const operands = args.filter((value) => typeof value !== "string" || !value.startsWith("-"));
  if (operands.length < 2) return false;
  return operands.some((value) => {
    if (typeof value !== "string" || !value) return true;
    const normalized = path.posix.normalize(value);
    return path.posix.isAbsolute(value)
      || normalized === ".."
      || normalized.startsWith("../")
      || normalized !== value;
  });
}
function classifyProductionCommand(tokens) {
  if (!tokens.length) return null;
  let executable = commandName(tokens[0]);
  let args = tokens.slice(1);
  if (executable === "sudo") {
    executable = commandName(args[0] ?? "");
    args = args.slice(1);
  }
  if (["ssh", "scp", "rsync"].includes(executable)) return "remote shell or copy";
  if (executable === "kubectl") return "cluster control";
  if (executable === "git" && gitOperation(args) === "push") return "repository remote write";
  if (["npm", "pnpm", "yarn", "gh", "gitea"].includes(executable)
    && args.some((value) =>
      typeof value === "string" && ["publish", "release"].includes(value.toLowerCase()))) {
    return "package or release publish";
  }
  if (["cp", "mv"].includes(executable) && unsafeCopy(args)) {
    return "cross-repository write";
  }
  if (["deploy", "release", "rollback", "cutover", "switch-traffic", "switch_traffic"].includes(executable)) {
    return "release control";
  }
  if (executable === "docker-compose") {
    return productionCompose(args) ? "production compose" : null;
  }
  if (executable !== "docker") return null;
  const operation = dockerOperation(args);
  if (["login", "push"].includes(operation[0]?.toLowerCase())) return "container registry write";
  if (operation[0]?.toLowerCase() === "image" && operation[1]?.toLowerCase() === "push") {
    return "container registry write";
  }
  if (operation[0]?.toLowerCase() === "buildx"
    && operation[1]?.toLowerCase() === "build"
    && operation.some((value) => typeof value === "string" && /^--push(?:=|$)/u.test(value))) {
    return "container registry write";
  }
  return operation[0]?.toLowerCase() === "compose" && productionCompose(operation.slice(1))
    ? "production compose"
    : null;
}
function git(root, args, encoding = "utf8") {
  try {
    return execFileSync("git", args, { cwd: root, encoding });
  } catch (error) {
    const detail = error instanceof Error ? error.message.split("\n")[0] : "unknown";
    throw new Error(`repository policy: Git query failed (${args.join(" ")}): ${detail}`);
  }
}
function gitWithInput(root, args, input) {
  try {
    return execFileSync("git", args, {
      cwd: root,
      encoding: "buffer",
      input,
      maxBuffer: 256 * 1024 * 1024,
    });
  } catch (error) {
    const detail = error instanceof Error ? error.message.split("\n")[0] : "unknown";
    throw new Error(`repository policy: Git query failed (${args.join(" ")}): ${detail}`);
  }
}
function parseBaselineTree(root) {
  const output = git(
    root,
    ["ls-tree", "-r", "-l", "-z", "--full-tree", IMPORT_BASELINE_SHA],
    "buffer",
  ).toString("utf8");
  return output.split("\0").filter(Boolean).map((record) => {
    const match = /^(\d{6}) (blob|tree) ([0-9a-f]{40}) +(\d+|-)\t([\s\S]+)$/u.exec(record);
    invariant(match, "unexpected baseline ls-tree output");
    return {
      path: match[5],
      kind: match[2],
      mode: match[1],
      object_id: match[3],
      size: match[4] === "-" ? null : Number(match[4]),
    };
  });
}
function hydrateBaselineBlobs(root, records) {
  const blobs = records.filter(({ kind }) => kind === "blob");
  const output = gitWithInput(
    root,
    ["cat-file", "--batch"],
    Buffer.from(`${blobs.map(({ object_id }) => object_id).join("\n")}\n`),
  );
  let offset = 0;
  return blobs.map((record) => {
    const lineEnd = output.indexOf(10, offset);
    invariant(lineEnd >= 0, "baseline blob header missing");
    const header = output.subarray(offset, lineEnd).toString("utf8");
    const match = /^([0-9a-f]{40}) blob (\d+)$/u.exec(header);
    invariant(match, `baseline blob header invalid: ${record.path}`);
    const size = Number(match[2]);
    const start = lineEnd + 1;
    const end = start + size;
    invariant(end < output.length && output[end] === 10, `baseline blob truncated: ${record.path}`);
    offset = end + 1;
    return {
      ...record,
      blob_object_id: match[1],
      blob_size: size,
      sha256: sha256(output.subarray(start, end)),
    };
  });
}
function collectImportBaseline(root) {
  git(root, ["cat-file", "-e", `${IMPORT_BASELINE_SHA}^{commit}`]);
  const treeId = git(root, ["rev-parse", `${IMPORT_BASELINE_SHA}^{tree}`]).trim();
  const mergeBase = git(root, ["merge-base", IMPORT_BASELINE_SHA, "HEAD"]).trim();
  return {
    sha: IMPORT_BASELINE_SHA,
    exists: true,
    is_ancestor: mergeBase === IMPORT_BASELINE_SHA,
    tree_id: treeId,
    files: hydrateBaselineBlobs(root, parseBaselineTree(root)),
  };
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
  const bytes = readCurrentFile(root, filePath);
  const gitEntry = index.get(filePath);
  const needsText = APPROVED_GOVERNANCE_PATHS.includes(filePath)
    || isProductionControlPath(filePath);
  return {
    path: filePath,
    kind: "file",
    mode: gitEntry?.mode ?? (stat.mode & 0o111 ? "100755" : "100644"),
    object_id: gitEntry?.object_id ?? null,
    size: bytes.length,
    sha256: sha256(bytes),
    content: needsText ? decodePolicyText(filePath, bytes) : null,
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
    import_baseline: collectImportBaseline(root),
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
    (
      !SAFE_NON_SECRET_PATHS.includes(lower) &&
      /(?:^|[._-])(?:credentials?|passwords?|private[._-]?keys?|secrets?|tokens?|access[._-]?tokens?|id_rsa|id_ed25519)(?:[._-]|$)/u.test(base)
    );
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
function isCompetingStandardsPath(filePath) {
  if (!filePath.startsWith("docs/") || !filePath.endsWith(".md")) return false;
  const normalized = path.posix.basename(filePath).normalize("NFKC").toLowerCase()
    .replace(/[-_ ]/gu, "");
  return normalized.includes("codestandards")
    || normalized.includes("frontendstandards")
    || /(?:代码|工程)规范/u.test(normalized);
}
function countLiteral(content, literal) {
  return content.split(literal).length - 1;
}
function normalizedDocumentBasename(filePath) {
  return path.posix.basename(filePath).normalize("NFKC").toLowerCase().replace(/[-_ ]/gu, "");
}
function validateLocalDocumentLinks(fileMap, filePath, content) {
  for (const match of content.matchAll(/\[[^\]]+\]\(([^)]+)\)/gu)) {
    const target = match[1].trim();
    if (/^[a-z][a-z0-9+.-]*:/iu.test(target)) continue;
    const relativePath = target.split("#", 1)[0];
    const resolved = relativePath
      ? path.posix.normalize(path.posix.join(path.posix.dirname(filePath), relativePath))
      : filePath;
    invariant(fileMap.has(resolved), `documentation link target missing (${target}): ${filePath}`);
  }
}
function validateDocumentation(fileMap) {
  for (const filePath of STABLE_FRONTEND_DOCUMENTS) {
    invariant(typeof fileMap.get(filePath)?.content === "string", `stable document missing: ${filePath}`);
  }
  for (const filePath of fileMap.keys()) {
    if (!filePath.startsWith("docs/")) continue;
    invariant(!filePath.split("/").includes("archive"), `documentation archive forbidden: ${filePath}`);
    invariant(
      !LEGACY_DOCUMENT_BASENAMES.has(normalizedDocumentBasename(filePath)),
      `legacy document forbidden: ${filePath}`,
    );
  }

  const activeDocuments = [
    "README.md",
    "AGENTS.md",
    "agents/COMMON.md",
    ...Object.keys(ROLE_FILES),
    ...STABLE_FRONTEND_DOCUMENTS,
  ];
  for (const filePath of activeDocuments) {
    const content = fileMap.get(filePath)?.content;
    invariant(typeof content === "string", `active document missing: ${filePath}`);
    for (const literal of LEGACY_DOCUMENT_LITERALS) {
      invariant(!content.includes(literal), `legacy documentation literal (${literal}): ${filePath}`);
    }
    for (const match of content.matchAll(/\b(Node|npm)\s+`?(\d+(?:\.\d+){0,2})`?/gu)) {
      const expected = match[1] === "Node" ? EXPECTED_NODE_VERSION : EXPECTED_NPM_VERSION;
      invariant(match[2] === expected, `${match[1]} documentation version drift: ${filePath}`);
    }
    validateLocalDocumentLinks(fileMap, filePath, content);
  }

  const tasks = fileMap.get("docs/TASKS.md").content;
  invariant(countLiteral(tasks, "# 前端开放任务") === 1, "task index title drift");
  for (const section of TASK_MODULE_SECTIONS) {
    invariant(
      countLiteral(tasks, section) === 1,
      `task module section count drift (${section}): ${countLiteral(tasks, section)}`,
    );
  }
  const moduleSectionPositions = TASK_MODULE_SECTIONS.map((section) => tasks.indexOf(section));
  invariant(
    moduleSectionPositions.every(
      (position, index) => index === 0 || position > moduleSectionPositions[index - 1],
    ),
    "task module section order drift",
  );
  const issueNumbers = [...tasks.matchAll(/(?<![A-Za-z0-9])#([1-9]\d*)\b/gu)].map((match) => match[1]);
  const issueLinks = [...tasks.matchAll(
    /https:\/\/git\.a-stock\.cc\/a-stock\/a-stock-frontend\/issues\/([1-9]\d*)/gu,
  )].map((match) => match[1]);
  invariant(
    issueNumbers.length === issueLinks.length
      && issueNumbers.every((number, index) => number === issueLinks[index]),
    "task index issue identity drift",
  );
  invariant(
    new Set(issueNumbers).size === issueNumbers.length,
    "duplicate open task status",
  );
}
function validateFrontendStandards(fileMap) {
  const standards = fileMap.get(FRONTEND_STANDARDS_PATH)?.content;
  invariant(typeof standards === "string", `standards entry missing: ${FRONTEND_STANDARDS_PATH}`);
  const sharedLinkCount = [...fileMap.values()].reduce(
    (count, file) => count + (
      typeof file.content === "string" ? countLiteral(file.content, SHARED_STANDARDS_URL) : 0
    ),
    0,
  );
  invariant(sharedLinkCount === 1, `shared standards exact-SHA link count drift: ${sharedLinkCount}`);
  for (const section of FRONTEND_STANDARDS_SECTIONS) {
    const count = countLiteral(standards, section);
    invariant(count === 1, `frontend standards section count drift (${section}): ${count}`);
  }
  const hanCount = standards.match(/\p{Script=Han}/gu)?.length ?? 0;
  const latinWordCount = standards.match(/[A-Za-z][A-Za-z0-9_-]*/gu)?.length ?? 0;
  invariant(hanCount > latinWordCount, "frontend standards must remain Chinese-first");
  invariant(
    !/新抽象[^\n]{0,80}(?:必须|仅限)[^\n]{0,40}两个以上真实消费者/u.test(standards),
    "single-consumer boundary abstraction forbidden",
  );
  for (const filePath of STANDARDS_CONSUMERS) {
    const content = fileMap.get(filePath)?.content;
    const routeCount = typeof content === "string"
      ? countLiteral(content, FRONTEND_STANDARDS_PATH)
      : 0;
    invariant(
      routeCount === 1,
      `standards route count drift (${filePath}): ${routeCount}`,
    );
    for (const section of FRONTEND_STANDARDS_SECTIONS) {
      invariant(!content.includes(section), `frontend standards body duplicated: ${filePath}`);
    }
  }
  for (const filePath of fileMap.keys()) {
    invariant(
      filePath === FRONTEND_STANDARDS_PATH || !isCompetingStandardsPath(filePath),
      `competing frontend standards document: ${filePath}`,
    );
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
  validateDocumentation(fileMap);
  validateFrontendStandards(fileMap);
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
  invariant(manifestFile?.kind === "file", "SOURCE-MANIFEST.json missing");
  invariant(manifestFile?.object_id === EXPECTED_MANIFEST_OBJECT_ID, "manifest Git object drift");

  const baseline = snapshot.import_baseline;
  invariant(baseline?.sha === IMPORT_BASELINE_SHA, "import baseline SHA drift");
  invariant(baseline.exists === true, "import baseline missing");
  invariant(baseline.is_ancestor === true, "import baseline is not an ancestor");
  invariant(baseline.tree_id === EXPECTED_IMPORT_BASELINE_TREE, "import baseline tree drift");
  const baselineFiles = new Map(baseline.files.map((file) => [file.path, file]));
  const targets = new Set();
  const sources = new Set();
  for (const entry of manifest.entries) {
    validatePath(entry.target_path);
    invariant(!targets.has(entry.target_path), `duplicate manifest target: ${entry.target_path}`);
    invariant(!sources.has(entry.source_path), `duplicate manifest source: ${entry.source_path}`);
    targets.add(entry.target_path);
    sources.add(entry.source_path);
    const imported = baselineFiles.get(entry.target_path);
    invariant(imported?.kind === "blob", `import baseline source missing: ${entry.target_path}`);
    invariant(imported.mode === entry.mode, `import baseline mode drift: ${entry.target_path}`);
    invariant(imported.object_id === entry.object_id, `import baseline tree object drift: ${entry.target_path}`);
    invariant(imported.blob_object_id === entry.object_id, `import baseline blob object drift: ${entry.target_path}`);
    invariant(imported.size === entry.size, `import baseline size drift: ${entry.target_path}`);
    invariant(imported.blob_size === entry.size, `import baseline blob size drift: ${entry.target_path}`);
    invariant(imported.sha256 === entry.sha256, `import baseline content hash drift: ${entry.target_path}`);
  }
  return targets;
}
function isApprovedCurrentPath(filePath, targets) {
  return filePath === "SOURCE-MANIFEST.json"
    || targets.has(filePath)
    || APPROVED_GOVERNANCE_PATHS.includes(filePath)
    || APPROVED_FRONTEND_CI_PATHS.includes(filePath)
    || APPROVED_EVOLUTION_ROOTS.some((root) => filePath.startsWith(root));
}
function validateProductionControls(fileMap) {
  for (const [filePath, file] of fileMap) {
    if (isProductionControlPath(filePath)) {
      validateProductionControlContent(filePath, file.content);
    }
  }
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
  validateProductionControls(fileMap);
  const targets = validateManifest(snapshot, fileMap);
  for (const filePath of fileMap.keys())
    invariant(isApprovedCurrentPath(filePath, targets), `unapproved repository file: ${filePath}`);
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
    import_baseline_entries: EXPECTED_SOURCE_ENTRIES,
    current_files: snapshot.files.length,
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
    `repository policy PASS import_baseline_entries=${result.import_baseline_entries} `
    + `current_files=${result.current_files} visual_goldens=${result.visual_goldens} `
    + `design_references=${result.design_references} governance_files=${result.governance_files}\n`,
  );
}
