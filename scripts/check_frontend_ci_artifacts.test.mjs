import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { spawn, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import {
  chmodSync,
  existsSync,
  mkdtempSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  realpathSync,
  rmSync,
  statSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SHA = "1".repeat(40);
const DIGEST = `sha256:${"2".repeat(64)}`;
const REPOSITORY =
  "crpi-m2vxznzfd8t47jx5-vpc.cn-hangzhou.personal.cr.aliyuncs.com/a_stock/astockcc_web";
const SOURCE = `https://git.a-stock.cc/a-stock/a-stock-frontend/commit/${SHA}`;
const TARGET_PATHS = [
  "releases/frontend/current.json",
  "releases/frontend/handoff.json",
];
const CHECKOUT_SHA = "11d5960a326750d5838078e36cf38b85af677262";
const created = new Set();

function temporary(name) {
  const directory = realpathSync(mkdtempSync(path.join(tmpdir(), `astock-${name}-`)));
  created.add(directory);
  return directory;
}

test.after(() => {
  for (const directory of created) rmSync(directory, { recursive: true, force: true });
});

function run(command, args, options = {}) {
  return spawnSync(command, args, {
    cwd: options.cwd ?? ROOT,
    env: { ...process.env, ...options.env },
    encoding: "utf8",
    input: options.input,
  });
}

function expectPass(result) {
  assert.equal(result.status, 0, result.stderr || result.stdout);
}

function expectFail(result, pattern) {
  assert.notEqual(result.status, 0);
  assert.match(result.stderr, pattern);
}

function makeRelease(directory, revision = SHA) {
  const release = path.join(directory, "release.json");
  const handoff = path.join(directory, "handoff.json");
  expectPass(run("python3", [
    "ci/frontend_release_manifest.py",
    "--revision", revision,
    "--image", `${REPOSITORY}@${DIGEST}`,
    "--output", release,
  ]));
  expectPass(run("python3", [
    "ci/frontend_handoff_manifest.py",
    "--release-manifest", release,
    "--revision", revision,
    "--output", handoff,
  ]));
  return { release, handoff };
}

test("两个 workflow 是可解析 JSON/YAML 且 checkout 固定本地完整 SHA", () => {
  for (const file of ["frontend-ci.yml", "frontend-publish.yml"]) {
    const workflow = JSON.parse(readFileSync(path.join(ROOT, ".gitea/workflows", file), "utf8"));
    assert.equal(typeof workflow.jobs, "object");
    const serialized = JSON.stringify(workflow);
    assert.match(serialized, new RegExp(`actions-checkout@${CHECKOUT_SHA}`));
    assert.doesNotMatch(serialized, /persist-credentials":"true/u);
  }
});

test("PR workflow 三类门共用 selector 且只有 application 可构建镜像", () => {
  const workflow = JSON.parse(readFileSync(path.join(ROOT, ".gitea/workflows/frontend-ci.yml"), "utf8"));
  const serialized = JSON.stringify(workflow);
  assert.deepEqual(Object.keys(workflow.on), ["pull_request", "workflow_dispatch"]);
  assert.doesNotMatch(serialized, /secrets\.|docker login|docker push|handoff_pr/u);
  assert.match(workflow.jobs.changes.steps[1].run, /ci_select_frontend_changes\.sh/u);
  assert.match(workflow.jobs.changes.steps[1].run, /--workflow-dispatch/u);
  assert.deepEqual(
    Object.keys(workflow.jobs.changes.outputs).sort(),
    ["base_sha", "impact", "source_sha"],
  );
  for (const impact of ["docs", "governance"]) {
    const job = workflow.jobs[impact];
    assert.match(job.if, new RegExp(`impact == '${impact}'`, "u"));
    assert.match(JSON.stringify(job), /ci_frontend_governance_gate\.sh/u);
    assert.doesNotMatch(JSON.stringify(job), /npm ci|ci_frontend_gate|ci_build_frontend_image|docker/u);
  }
  assert.equal(
    workflow.jobs.frontend.steps[0].with.ref,
    "${{ needs.changes.outputs.source_sha }}",
  );
  assert.match(workflow.jobs.frontend.if, /impact == 'application'/u);
  const cleanup = workflow.jobs.frontend.steps.find((step) => step.name === "清理本轮镜像");
  assert.equal(
    cleanup.run,
    "ci/ci_cleanup_frontend_image.sh '${{ needs.changes.outputs.source_sha }}'",
  );
  assert.doesNotMatch(cleanup.run, /docker image rm|\|\| true|\/dev\/null/u);
  assert.equal(workflow.jobs["frontend-required"].if, "${{ always() }}");
  assert.deepEqual(
    workflow.jobs["frontend-required"].needs,
    ["changes", "docs", "governance", "frontend"],
  );
});

test("publish workflow 与 PR 共用 selector，轻量级别零发布入口", () => {
  const workflow = JSON.parse(readFileSync(path.join(ROOT, ".gitea/workflows/frontend-publish.yml"), "utf8"));
  assert.deepEqual(workflow.on.push.branches, ["master"]);
  assert.equal(workflow.concurrency.group, "frontend-publish-${{ github.sha }}");
  assert.equal(workflow.concurrency["cancel-in-progress"], false);
  assert.match(workflow.jobs.publish.if, /refs\/heads\/master/u);
  assert.equal(workflow.jobs.changes.steps[0].with["fetch-depth"], 0);
  assert.equal(workflow.jobs.changes.steps[0].with.ref, "${{ github.sha }}");
  assert.equal(workflow.jobs.publish.steps[0].with.ref, "${{ github.sha }}");
  assert.match(workflow.jobs.changes.steps[1].run, /github\.event\.before/u);
  assert.match(workflow.jobs.changes.steps[1].run, /ci_select_frontend_changes\.sh/u);
  assert.match(workflow.jobs.changes.steps[1].run, /--workflow-dispatch/u);
  for (const impact of ["docs", "governance"]) {
    const job = workflow.jobs[impact];
    assert.match(job.if, new RegExp(`impact == '${impact}'`, "u"));
    assert.match(JSON.stringify(job), /ci_frontend_governance_gate\.sh/u);
    assert.doesNotMatch(JSON.stringify(job), /npm ci|ci_frontend_gate|ci_build_frontend_image|secrets\.|handoff/u);
  }
  assert.match(workflow.jobs.publish.if, /impact == 'application'/u);
  const steps = workflow.jobs.publish.steps;
  const secretSteps = steps.filter((step) => JSON.stringify(step).includes("secrets."));
  assert.deepEqual(secretSteps.map((step) => step.name), [
    "发布 VPC ACR 前端镜像",
    "创建 Deploy digest PR",
  ]);
  const cleanup = steps.find((step) => step.name === "精确清理本轮资源");
  assert.match(cleanup.run, /ci_publish_frontend_image\.sh --cleanup/u);
  assert.doesNotMatch(cleanup.run, /docker image rm/u);
});

function requiredResult({ impact, changes = "success", docs = "skipped",
  governance = "skipped", application = "skipped" }) {
  const workflow = JSON.parse(readFileSync(path.join(ROOT, ".gitea/workflows/frontend-ci.yml"), "utf8"));
  let script = workflow.jobs["frontend-required"].steps[0].run;
  for (const [expression, value] of [
    ["${{ needs.changes.outputs.impact }}", impact],
    ["${{ needs.changes.result }}", changes],
    ["${{ needs.docs.result }}", docs],
    ["${{ needs.governance.result }}", governance],
    ["${{ needs.frontend.result }}", application],
  ]) {
    script = script.split(expression).join(value);
  }
  return run("bash", ["-c", script]);
}

test("frontend-required 仅接受 selector 与对应门完整成功", () => {
  for (const state of [
    { impact: "docs", docs: "success" },
    { impact: "governance", governance: "success" },
    { impact: "application", application: "success" },
  ]) {
    expectPass(requiredResult(state));
  }
  for (const status of ["skipped", "failure", "cancelled", "pending", ""]) {
    assert.notEqual(requiredResult({ impact: "docs", docs: status }).status, 0);
    assert.notEqual(requiredResult({ impact: "governance", governance: status }).status, 0);
    assert.notEqual(requiredResult({ impact: "application", application: status }).status, 0);
  }
  assert.notEqual(requiredResult({ impact: "docs", changes: "failure", docs: "success" }).status, 0);
  assert.notEqual(requiredResult({ impact: "unknown" }).status, 0);
  assert.notEqual(requiredResult({ impact: "docs", docs: "success", governance: "success" }).status, 0);
});

function initFixtureRepo(initialFiles = new Map()) {
  const directory = temporary("changes");
  expectPass(run("git", ["init", "-q"], { cwd: directory }));
  expectPass(run("git", ["config", "user.name", "fixture"], { cwd: directory }));
  expectPass(run("git", ["config", "user.email", "fixture@example.invalid"], { cwd: directory }));
  writeFileSync(path.join(directory, "README.md"), "one\n");
  for (const [file, content] of initialFiles) {
    const target = path.join(directory, file);
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, content);
  }
  expectPass(run("git", ["add", "-A"], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", "base"], { cwd: directory }));
  const base = run("git", ["rev-parse", "HEAD"], { cwd: directory }).stdout.trim();
  return { directory, base };
}

function selectRange(directory, base, head, options = {}) {
  return run("bash", [path.join(ROOT, "ci/ci_select_frontend_changes.sh"), base, head], {
    cwd: directory,
    env: options.env,
  });
}

function selectionFor(file, action = "add") {
  const initial = action === "add" ? new Map() : new Map([[file, "before\n"]]);
  const { directory, base } = initFixtureRepo(initial);
  const target = path.join(directory, file);
  if (action === "delete") rmSync(target);
  else {
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, "changed\n");
  }
  expectPass(run("git", ["add", "-A", "--", file], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", "head"], { cwd: directory }));
  const head = run("git", ["rev-parse", "HEAD"], { cwd: directory }).stdout.trim();
  const result = selectRange(directory, base, head);
  expectPass(result);
  return result.stdout;
}

function selectionForFiles(files) {
  const { directory, base } = initFixtureRepo();
  for (const file of files) {
    const target = path.join(directory, file);
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, "changed\n");
  }
  expectPass(run("git", ["add", "-A"], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", "head"], { cwd: directory }));
  const head = run("git", ["rev-parse", "HEAD"], { cwd: directory }).stdout.trim();
  const result = selectRange(directory, base, head);
  expectPass(result);
  return result.stdout;
}

for (const [impact, files] of [
  ["docs", ["docs/note.md", "LICENSE", "NOTICE"]],
  ["governance", [
    "AGENTS.md",
    "agents/developer-b.md",
    "README.md",
    ".gitea/issue_template/feature.md",
    ".gitea/pull_request_template.md",
    "docs/CODE-STANDARDS.md",
    "scripts/check_repository_policy.mjs",
    "scripts/check_repository_policy.test.mjs",
  ]],
  ["application", [
    "src/main.tsx",
    "contracts/backend/api-route-manifest.json",
    "package.json",
    "package-lock.json",
    "Dockerfile",
    "Makefile",
    "ci/ci_select_frontend_changes.sh",
    ".gitea/workflows/frontend-ci.yml",
    "e2e/check.spec.ts",
    "public/icon.svg",
    "unknown/new-surface.txt",
  ]],
]) {
  test(`${impact} 路径矩阵精确分类`, () => {
    for (const file of files) assert.match(selectionFor(file), new RegExp(`impact=${impact}\\n`, "u"));
  });
}

test("三类混合范围按 application > governance > docs 提升", () => {
  assert.match(selectionForFiles(["docs/note.md", "AGENTS.md"]), /impact=governance/u);
  assert.match(selectionForFiles(["AGENTS.md", "src/main.tsx"]), /impact=application/u);
  assert.match(selectionForFiles(["docs/note.md", "unknown/new.txt"]), /impact=application/u);
});

test("A/M/D 与空格 Unicode 控制字符路径保持 NUL-safe", () => {
  assert.match(selectionFor("docs/新增 文件.md", "add"), /impact=docs/u);
  assert.match(selectionFor(".gitea/issue_template/规范\t模板\n一.md", "modify"), /impact=governance/u);
  assert.match(selectionFor("src/删除 文件.ts", "delete"), /impact=application/u);
});

test("rename 同时分类新旧路径且取较高影响级别", () => {
  const oldFile = "docs/old note.md";
  const newFile = "agents/新 规则.md";
  const { directory, base } = initFixtureRepo(new Map([[oldFile, "same\n"]]));
  mkdirSync(path.join(directory, "agents"), { recursive: true });
  expectPass(run("git", ["mv", "--", oldFile, newFile], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", "rename"], { cwd: directory }));
  const head = run("git", ["rev-parse", "HEAD"], { cwd: directory }).stdout.trim();
  const result = selectRange(directory, base, head);
  expectPass(result);
  assert.match(result.stdout, /impact=governance/u);
  assert.match(result.stdout, /changed_count=2/u);
});

test("change selector 对坏 SHA fail closed", () => {
  const result = run("bash", ["ci/ci_select_frontend_changes.sh", "bad", SHA]);
  expectFail(result, /invalid base SHA/u);
});

test("change selector 对缺提交与非祖先范围 fail closed", () => {
  const { directory, base } = initFixtureRepo();
  writeFileSync(path.join(directory, "src.ts"), "source\n");
  expectPass(run("git", ["add", "src.ts"], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", "source"], { cwd: directory }));
  const head = run("git", ["rev-parse", "HEAD"], { cwd: directory }).stdout.trim();
  expectFail(
    run("bash", [path.join(ROOT, "ci/ci_select_frontend_changes.sh"), "f".repeat(40), head], {
      cwd: directory,
    }),
    /base commit missing/u,
  );
  expectFail(
    run("bash", [path.join(ROOT, "ci/ci_select_frontend_changes.sh"), head, base], {
      cwd: directory,
    }),
    /not an ancestor/u,
  );
});

test("空范围与 Git diff 查询失败均 fail closed", () => {
  const { directory, base } = initFixtureRepo();
  expectFail(selectRange(directory, base, base), /empty change range/u);
  const fakeBin = temporary("selector-git-failure");
  const executable = path.join(fakeBin, "git");
  writeFileSync(executable, `#!/usr/bin/env bash
if [[ "\${1:-}" == diff ]]; then exit 77; fi
exec /usr/bin/git "$@"
`);
  chmodSync(executable, 0o755);
  mkdirSync(path.join(directory, "docs"), { recursive: true });
  writeFileSync(path.join(directory, "docs/note.md"), "changed\n");
  expectPass(run("git", ["add", "docs/note.md"], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", "head"], { cwd: directory }));
  const head = run("git", ["rev-parse", "HEAD"], { cwd: directory }).stdout.trim();
  expectFail(
    selectRange(directory, base, head, { env: { PATH: `${fakeBin}:${process.env.PATH}` } }),
    /Git diff query failed/u,
  );
});

test("workflow_dispatch 通过同一 selector 固定为 application", () => {
  const { directory, base } = initFixtureRepo();
  const result = run("bash", [
    path.join(ROOT, "ci/ci_select_frontend_changes.sh"),
    "--workflow-dispatch",
    base,
  ], { cwd: directory });
  expectPass(result);
  assert.match(result.stdout, /impact=application/u);
  assert.match(result.stdout, /base_sha=.*\nsource_sha=/u);
});

test("push 整段范围含应用时即使末提交仅文档仍选择 application", () => {
  const { directory, base } = initFixtureRepo();
  writeFileSync(path.join(directory, "src.ts"), "source\n");
  expectPass(run("git", ["add", "src.ts"], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", "source"], { cwd: directory }));
  mkdirSync(path.join(directory, "docs"));
  writeFileSync(path.join(directory, "docs/final.md"), "docs\n");
  expectPass(run("git", ["add", "docs/final.md"], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", "docs"], { cwd: directory }));
  const head = run("git", ["rev-parse", "HEAD"], { cwd: directory }).stdout.trim();
  const result = run(
    "bash",
    [path.join(ROOT, "ci/ci_select_frontend_changes.sh"), base, head],
    { cwd: directory },
  );
  expectPass(result);
  assert.match(result.stdout, /impact=application/u);
});

function installRecordedTool(directory, name, body = "exit 0") {
  const executable = path.join(directory, name);
  writeFileSync(executable, `#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' '${name} '"$*" >>"$CI_IMPACT_CALL_LOG"
${body}
`);
  chmodSync(executable, 0o755);
}

function lightGateFor(impact, detached = false) {
  const file = impact === "docs" ? "docs/note.md" : "AGENTS.md";
  const { directory, base } = initFixtureRepo();
  const target = path.join(directory, file);
  mkdirSync(path.dirname(target), { recursive: true });
  writeFileSync(target, "changed\n");
  expectPass(run("git", ["add", file], { cwd: directory }));
  expectPass(run("git", ["commit", "-qm", impact], { cwd: directory }));
  const head = run("git", ["rev-parse", "HEAD"], { cwd: directory }).stdout.trim();
  if (detached) expectPass(run("git", ["checkout", "-q", "--detach", head], { cwd: directory }));

  const fakeBin = temporary(`impact-${impact}`);
  const log = path.join(fakeBin, "calls");
  writeFileSync(log, "");
  installRecordedTool(
    fakeBin,
    "node",
    'if [[ "${1:-}" == -p ]]; then printf "22.17.0\\n"; fi',
  );
  installRecordedTool(
    fakeBin,
    "npm",
    'if [[ "${1:-}" == --version ]]; then printf "11.16.0\\n"; fi',
  );
  for (const name of ["make", "docker", "curl", "ssh", "python3"]) {
    installRecordedTool(fakeBin, name);
  }
  const result = run("bash", [
    path.join(ROOT, "ci/ci_frontend_governance_gate.sh"),
    impact,
    base,
    head,
  ], {
    cwd: directory,
    env: {
      CI_IMPACT_CALL_LOG: log,
      PATH: `${fakeBin}:${process.env.PATH}`,
    },
  });
  return { calls: readFileSync(log, "utf8"), result };
}

test("docs 门只执行 snapshot/path policy 与 diff check，零发布副作用", () => {
  const { calls, result } = lightGateFor("docs", true);
  expectPass(result);
  assert.match(calls, /node scripts\/check_repository_policy\.mjs --allow-detached-head/u);
  assert.doesNotMatch(calls, /make |npm ci|docker |curl |ssh |python3 /u);
});

test("governance 门执行完整 policy 且禁止 npm ci 与发布副作用", () => {
  const { calls, result } = lightGateFor("governance", true);
  expectPass(result);
  assert.match(calls, /make policy POLICY_ARGS=--allow-detached-head/u);
  assert.doesNotMatch(calls, /npm ci|docker |curl |ssh |python3 /u);
});

test("release/handoff manifest canonical、精确且绑定 digest", () => {
  const directory = temporary("manifest");
  const { release, handoff } = makeRelease(directory);
  const releaseValue = JSON.parse(readFileSync(release, "utf8"));
  const handoffValue = JSON.parse(readFileSync(handoff, "utf8"));
  assert.deepEqual(Object.keys(releaseValue).sort(), [
    "architecture", "component", "image", "repository", "revision", "schema_version",
  ]);
  assert.deepEqual(releaseValue, {
    architecture: "amd64",
    component: "frontend",
    image: `${REPOSITORY}@${DIGEST}`,
    repository: "a-stock-frontend",
    revision: SHA,
    schema_version: 1,
  });
  assert.equal(
    handoffValue.release_manifest_sha256,
    createHash("sha256").update(readFileSync(release)).digest("hex"),
  );
  assert.equal(handoffValue.target_path, "releases/frontend/current.json");
});

for (const [name, image, revision] of [
  ["普通 tag", `${REPOSITORY}:latest`, SHA],
  ["坏 digest", `${REPOSITORY}@sha256:bad`, SHA],
  ["错误 repo", `registry.invalid/frontend@${DIGEST}`, SHA],
  ["坏 revision", `${REPOSITORY}@${DIGEST}`, "short"],
]) {
  test(`release manifest 拒绝${name}`, () => {
    const output = path.join(temporary("bad-release"), "release.json");
    expectFail(run("python3", [
      "ci/frontend_release_manifest.py",
      "--revision", revision,
      "--image", image,
      "--output", output,
    ]), /frontend release manifest/u);
  });
}

function installFakeDocker(directory) {
  const executable = path.join(directory, "docker");
  writeFileSync(executable, `#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >>"$FAKE_DOCKER_LOG"
state_file="$FAKE_DOCKER_STATE/refs"
mkdir -p "$FAKE_DOCKER_STATE"
touch "$state_file"
add_ref() {
  grep -Fxq -- "$1" "$state_file" || printf '%s\\n' "$1" >>"$state_file"
}
remove_ref() {
  local ref="$1" next="\${state_file}.next.$$"
  awk -v ref="$ref" '$0 != ref' "$state_file" >"$next"
  mv "$next" "$state_file"
}
hostile_fail() {
  [[ -z "\${FAKE_HOSTILE_STDOUT:-}" ]] || printf '%s\\n' "$FAKE_HOSTILE_STDOUT"
  [[ -z "\${FAKE_HOSTILE_STDERR:-}" ]] || printf '%s\\n' "$FAKE_HOSTILE_STDERR" >&2
  exit "\${FAKE_HOSTILE_STATUS:-88}"
}
if [[ "\${FAKE_REQUIRE_SECRET_ENV_CLEARED:-0}" == 1 ]] \
  && [[ -n "\${ASTOCK_ACR_PUSH_USERNAME:-}\${ASTOCK_ACR_PUSH_PASSWORD:-}" ]]; then
  printf 'ambient credential leaked\\n' >&2
  exit 91
fi
cmd="$1"; shift
if [[ "$cmd" == image && "$1" == inspect ]]; then
  shift
  if [[ "\${1:-}" != --format ]]; then
    image="$1"
    [[ "\${FAKE_FAIL_ON:-}" != cleanup-inspect ]] || hostile_fail
    if grep -Fxq -- "$image" "$state_file"; then
      printf '[]\\n'
    else
      case "\${FAKE_MISSING_REF_OUTPUT:-empty}" in
        array) printf '[]\\n' ;;
        array-whitespace) printf ' \\t[]\\r\\n' ;;
        array-inner-whitespace) printf '[ ]\\n' ;;
        json) printf '{}\\n' ;;
        nonempty-json) printf '[{"Id":"unsafe"}]\\n' ;;
      esac
      case "\${FAKE_MISSING_REF_STYLE:-daemon-image}" in
        error-image) printf 'Error: No such image: %s\\n' "$image" >&2 ;;
        bare-image) printf 'No such image: %s\\n' "$image" >&2 ;;
        error-object) printf 'Error: No such object: %s\\n' "$image" >&2 ;;
        daemon-object) printf 'Error response from daemon: No such object: %s\\n' "$image" >&2 ;;
        bare-object) printf 'No such object: %s\\n' "$image" >&2 ;;
        wrong-ref) printf 'Error response from daemon: No such image: %s\\n' "other/ref:tag" >&2 ;;
        network) printf 'network denied\\n' >&2 ;;
        unauthorized) printf 'unauthorized\\n' >&2 ;;
        *) printf 'Error response from daemon: No such image: %s\\n' "$image" >&2 ;;
      esac
      exit 1
    fi
    exit 0
  fi
  format="$2"; image="$3"
  if [[ "\${FAKE_FAIL_ON:-}" == local-inspect && "$image" == astock-frontend-ci:* ]]; then
    hostile_fail
  fi
  if [[ "$image" == *@sha256:* && "$format" == *'.Os}}/{{.Architecture'* ]]; then
    printf 'linux/amd64 %s\\n' "$image"
  elif [[ "$format" == *'.Id'* ]]; then
    if [[ "$image" == '${REPOSITORY}'* && "\${FAKE_REMOTE_MODE:-missing}" == conflict ]]; then
      printf 'sha256:%064d\\n' 9
    else
      printf 'sha256:%064d\\n' 8
    fi
  elif [[ "$format" == *'.RepoDigests'* ]]; then
    printf '%s@sha256:%064d\\n' '${REPOSITORY}' 7
  else
    printf '%s\\n' "\${FAKE_LOCAL_IDENTITY:-linux|amd64|$GITHUB_SHA|${SOURCE.slice(0, -SHA.length - 1)}/$GITHUB_SHA}"
  fi
elif [[ "$cmd" == buildx ]]; then
  [[ "$1" == build ]]
elif [[ "$cmd" == manifest ]]; then
  [[ "\${FAKE_FAIL_ON:-}" != manifest ]] || hostile_fail
  if [[ "\${FAKE_REMOTE_MODE:-missing}" == missing ]]; then
    case "\${FAKE_MANIFEST_STDOUT_MODE:-empty}" in
      array) printf '[]\\n' ;;
      json) printf '{}\\n' ;;
    esac
    printf '%s\\n' "\${FAKE_MANIFEST_ERROR:-manifest unknown}" >&2
    exit 1
  elif [[ "\${FAKE_REMOTE_MODE:-missing}" == error ]]; then
    case "\${FAKE_MANIFEST_STDOUT_MODE:-empty}" in
      array) printf '[]\\n' ;;
      json) printf '{}\\n' ;;
    esac
    printf '%s\\n' "\${FAKE_MANIFEST_ERROR:-network denied}" >&2
    exit 1
  else
    printf '{}\\n'
  fi
elif [[ "$cmd" == login ]]; then
  IFS= read -r password || [[ -n "$password" ]]
  [[ "$password" == "$FAKE_EXPECTED_PASSWORD" ]]
  [[ "\${FAKE_FAIL_ON:-}" != login ]] || hostile_fail
  printf '%s' "$password" >"$DOCKER_CONFIG/config.json"
elif [[ "$cmd" == logout ]]; then
  [[ "\${FAKE_FAIL_ON:-}" != logout ]] || hostile_fail
  rm -f -- "$DOCKER_CONFIG/config.json"
elif [[ "$cmd" == pull ]]; then
  if [[ "$1" == *@sha256:* ]]; then
    [[ "\${FAKE_FAIL_ON:-}" != pull-digest ]] || hostile_fail
  else
    [[ "\${FAKE_FAIL_ON:-}" != pull-tag ]] || hostile_fail
  fi
  add_ref "$1"
elif [[ "$cmd" == tag ]]; then
  add_ref "$2"
elif [[ "$cmd" == push ]]; then
  [[ "\${FAKE_FAIL_ON:-}" != push ]] || hostile_fail
  add_ref "$1"
elif [[ "$cmd" == image && "$1" == rm ]]; then
  shift
  if [[ "\${FAKE_IMAGE_RM_FAIL:-0}" == 1 || "\${FAKE_FAIL_ON:-}" == image-rm ]]; then
    hostile_fail
  fi
  for ref in "$@"; do
    [[ "$ref" == -f || "$ref" == -- ]] || remove_ref "$ref"
  done
else
  printf 'unsupported fake docker call\\n' >&2; exit 90
fi
`);
  chmodSync(executable, 0o755);
  return executable;
}

function dockerEnvironment(directory, overrides = {}) {
  const bin = path.join(directory, "bin");
  mkdirSync(bin);
  installFakeDocker(bin);
  const runner = path.join(directory, "runner");
  mkdirSync(runner);
  const output = path.join(runner, "output");
  writeFileSync(output, "");
  const log = path.join(directory, "docker.log");
  writeFileSync(log, "");
  const state = path.join(directory, "docker-state");
  mkdirSync(state);
  writeFileSync(
    path.join(state, "refs"),
    `astock-frontend-ci:${overrides.GITHUB_SHA ?? SHA}-${overrides.ASTOCK_CI_RUN_KEY ?? "test-run"}\n`,
  );
  return {
    PATH: `${bin}:${process.env.PATH}`,
    FAKE_DOCKER_LOG: log,
    FAKE_DOCKER_STATE: state,
    FAKE_EXPECTED_PASSWORD: ["credential", "marker"].join("-"),
    ASTOCK_CI_RUN_KEY: "test-run",
    GITHUB_EVENT_NAME: "push",
    GITHUB_REF: "refs/heads/master",
    GITHUB_REPOSITORY: "a-stock/a-stock-frontend",
    GITHUB_SHA: SHA,
    GITHUB_OUTPUT: output,
    RUNNER_TEMP: runner,
    ASTOCK_ACR_PUSH_USERNAME: "fixture-user",
    ASTOCK_ACR_PUSH_PASSWORD: ["credential", "marker"].join("-"),
    FAKE_REQUIRE_SECRET_ENV_CLEARED: "1",
    ...overrides,
  };
}

function cleanupPublish(env) {
  return run("bash", [
    "ci/ci_publish_frontend_image.sh",
    "--cleanup",
    `astock-frontend-ci:${env.GITHUB_SHA}-${env.ASTOCK_CI_RUN_KEY}`,
  ], {
    env: {
      ...env,
      ASTOCK_ACR_PUSH_USERNAME: "",
      ASTOCK_ACR_PUSH_PASSWORD: "",
    },
  });
}

function dockerRefs(env) {
  return new Set(
    readFileSync(path.join(env.FAKE_DOCKER_STATE, "refs"), "utf8")
      .split("\n")
      .filter(Boolean),
  );
}

function assertSafeDockerFailure(result, marker, directory) {
  assert.notEqual(result.status, 0);
  const output = `${result.stdout}${result.stderr}`;
  assert.doesNotMatch(output, new RegExp(marker));
  assert.equal(output.includes(directory), false);
}

function assertNoRawDockerLogs(runDirectory) {
  assert.equal(
    readdirSync(runDirectory).some((name) => /\.(?:stdout|stderr|log)$/u.test(name)),
    false,
  );
}

function cleanBuildCheckout(directory) {
  expectPass(run("git", ["clone", "-q", ROOT, "repo"], { cwd: directory }));
  const repo = path.join(directory, "repo");
  expectPass(run("git", [
    "remote",
    "set-url",
    "origin",
    "ssh://git@git.a-stock.cc:2222/a-stock/a-stock-frontend.git",
  ], { cwd: repo }));
  return {
    repo,
    revision: run("git", ["rev-parse", "HEAD"], { cwd: repo }).stdout.trim(),
  };
}

function prCleanupEnvironment(directory, revision) {
  return dockerEnvironment(directory, {
    ASTOCK_CI_RUN_KEY: "pr-168-1",
    FAKE_REQUIRE_SECRET_ENV_CLEARED: "0",
    GITHUB_EVENT_NAME: "pull_request",
    GITHUB_REF: "refs/pull/6/merge",
    GITHUB_SHA: revision,
  });
}

function cleanupPrImage(repo, revision, env) {
  return run("bash", [
    path.join(ROOT, "ci/ci_cleanup_frontend_image.sh"),
    revision,
  ], { cwd: repo, env });
}

test("PR cleanup 删除失败安全报错、保留重试证据并精确重试", () => {
  const directory = temporary("pr-cleanup-failure");
  const { repo, revision } = cleanBuildCheckout(directory);
  const marker = ["cleanup", "credential", "marker"].join("-");
  const env = prCleanupEnvironment(directory, revision);
  const localRef = `astock-frontend-ci:${revision}-${env.ASTOCK_CI_RUN_KEY}`;
  const otherRef = "astock-frontend-ci:other-run";
  writeFileSync(path.join(env.FAKE_DOCKER_STATE, "refs"), `${localRef}\n${otherRef}\n`);
  const failed = cleanupPrImage(repo, revision, {
    ...env,
    FAKE_FAIL_ON: "image-rm",
    FAKE_HOSTILE_STDOUT: marker,
    FAKE_HOSTILE_STDERR: `${marker} ${directory}/docker-config/config.json`,
  });
  expectFail(failed, /IMAGE_REMOVE_FAILED/u);
  assert.doesNotMatch(`${failed.stdout}${failed.stderr}`, new RegExp(marker));
  assert.equal(`${failed.stdout}${failed.stderr}`.includes(directory), false);
  assert.deepEqual(dockerRefs(env), new Set([localRef, otherRef]));
  const runDirectory = path.join(
    env.RUNNER_TEMP,
    `astock-frontend-pr-cleanup-${env.ASTOCK_CI_RUN_KEY}`,
  );
  const evidence = path.join(runDirectory, "retry-evidence");
  assert.equal(statSync(runDirectory).mode & 0o777, 0o700);
  assert.equal(statSync(evidence).mode & 0o777, 0o600);
  assert.match(readFileSync(evidence, "utf8"), /status=IMAGE_REMOVE_FAILED/u);
  assert.doesNotMatch(readFileSync(evidence, "utf8"), new RegExp(marker));
  assert.deepEqual(readdirSync(runDirectory), ["retry-evidence"]);

  expectPass(cleanupPrImage(repo, revision, env));
  assert.deepEqual(dockerRefs(env), new Set([otherRef]));
  assert.equal(existsSync(runDirectory), false);
});

test("PR cleanup 对未创建镜像幂等且非法身份在 Docker 前失败", () => {
  const directory = temporary("pr-cleanup-guards");
  const { repo, revision } = cleanBuildCheckout(directory);
  const env = prCleanupEnvironment(directory, revision);
  const otherRef = "astock-frontend-ci:other-run";
  writeFileSync(path.join(env.FAKE_DOCKER_STATE, "refs"), `${otherRef}\n`);
  expectPass(cleanupPrImage(repo, revision, env));
  assert.deepEqual(dockerRefs(env), new Set([otherRef]));

  for (const [candidate, overrides, pattern] of [
    ["bad", {}, /INVALID_REVISION/u],
    [revision, { ASTOCK_CI_RUN_KEY: "publish-168-1" }, /INVALID_RUN_KEY/u],
    [revision, { GITHUB_REF: "refs/heads/feature" }, /INVALID_WORKFLOW_CONTEXT/u],
    ["f".repeat(40), {}, /SOURCE_CHECK_FAILED/u],
  ]) {
    writeFileSync(env.FAKE_DOCKER_LOG, "");
    const result = cleanupPrImage(repo, candidate, { ...env, ...overrides });
    expectFail(result, pattern);
    assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");
  }
});

test("PR cleanup helper 只拥有本轮 local image 删除能力", () => {
  const source = readFileSync(path.join(ROOT, "ci/ci_cleanup_frontend_image.sh"), "utf8");
  assert.match(source, /astock-frontend-ci:\$\{revision\}-\$\{run_key\}/u);
  assert.doesNotMatch(source, /\bdocker\s+(?:login|push|pull|manifest)\b/u);
  assert.doesNotMatch(source, /ssh|scp|rsync|GITHUB_OUTPUT|\|\| true/u);
});

test("amd64 build 使用两份固定 digest 并核 revision/source", () => {
  const directory = temporary("docker-build");
  const { repo, revision } = cleanBuildCheckout(directory);
  const env = dockerEnvironment(directory, {
    FAKE_REQUIRE_SECRET_ENV_CLEARED: "0",
    GITHUB_SHA: revision,
  });
  const result = run("bash", [path.join(ROOT, "ci/ci_build_frontend_image.sh"), revision], {
    cwd: repo,
    env,
  });
  expectPass(result);
  assert.match(result.stdout, /architecture=amd64/u);
  const calls = readFileSync(env.FAKE_DOCKER_LOG, "utf8");
  assert.match(calls, /bebb136d00598e6b11c09fb24277f48dce36d6f7511c43e89d929f9e206fa71c/u);
  assert.match(calls, /c02101f3513885d1f1980f73fdbe1b00ba47d4f19bd8883c44f5864eff5d704c/u);
  assert.match(calls, /buildx build --platform linux\/amd64 --load/u);
  assert.match(calls, new RegExp(`ASTOCK_RELEASE_ID=${revision}`));
  assert.match(calls, new RegExp(`${SOURCE.slice(0, -SHA.length)}${revision}`));
});

test("基础镜像缺失时构建前失败且零 build/network 回退", () => {
  const directory = temporary("docker-missing");
  const { repo, revision } = cleanBuildCheckout(directory);
  const env = dockerEnvironment(directory, {
    FAKE_REQUIRE_SECRET_ENV_CLEARED: "0",
    GITHUB_SHA: revision,
  });
  writeFileSync(path.join(directory, "bin/docker"), "#!/usr/bin/env bash\nexit 1\n");
  chmodSync(path.join(directory, "bin/docker"), 0o755);
  const result = run("bash", [path.join(ROOT, "ci/ci_build_frontend_image.sh"), revision], {
    cwd: repo,
    env,
  });
  expectFail(result, /required base image missing/u);
});

test("build 在首个 Docker 前拒绝 checkout、origin 与 tracked dirty 漂移", () => {
  const directory = temporary("build-source-proof");
  const { repo, revision } = cleanBuildCheckout(directory);
  const env = dockerEnvironment(directory, {
    FAKE_REQUIRE_SECRET_ENV_CLEARED: "0",
    GITHUB_SHA: revision,
  });
  const helper = path.join(ROOT, "ci/ci_build_frontend_image.sh");

  let result = run("bash", [helper, "f".repeat(40)], { cwd: repo, env });
  expectFail(result, /source revision drift/u);
  assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");

  expectPass(run("git", ["remote", "set-url", "origin", "https://example.invalid/repo.git"], {
    cwd: repo,
  }));
  result = run("bash", [helper, revision], { cwd: repo, env });
  expectFail(result, /source origin invalid/u);
  assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");

  expectPass(run("git", [
    "remote",
    "set-url",
    "origin",
    "ssh://git@git.a-stock.cc:2222/a-stock/a-stock-frontend.git",
  ], { cwd: repo }));
  writeFileSync(path.join(repo, "README.md"), "dirty\n");
  result = run("bash", [helper, revision], { cwd: repo, env });
  expectFail(result, /tracked source worktree dirty/u);
  assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");
});

for (const file of ["src/untracked-source.ts", "scripts/untracked-helper.sh", "untracked-root.txt"]) {
  test(`build 在首个 Docker 前拒绝未跟踪输入 ${file} 且不自动清理`, () => {
    const directory = temporary("build-untracked");
    const { repo, revision } = cleanBuildCheckout(directory);
    const env = dockerEnvironment(directory, {
      FAKE_REQUIRE_SECRET_ENV_CLEARED: "0",
      GITHUB_SHA: revision,
    });
    const target = path.join(repo, file);
    mkdirSync(path.dirname(target), { recursive: true });
    writeFileSync(target, "untracked\n");
    const result = run(
      "bash",
      [path.join(ROOT, "ci/ci_build_frontend_image.sh"), revision],
      { cwd: repo, env },
    );
    expectFail(result, /untracked source input present/u);
    assert.match(result.stderr, new RegExp(`untracked path=${file.replaceAll(".", "\\.")}`, "u"));
    assert.equal(result.stderr.includes(directory), false);
    assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");
    assert.equal(existsSync(target), true);
  });
}

test("build 在首个 Docker 前对 git ls-files 查询失败 fail closed", () => {
  const directory = temporary("build-untracked-query");
  const { repo, revision } = cleanBuildCheckout(directory);
  const env = dockerEnvironment(directory, {
    FAKE_REQUIRE_SECRET_ENV_CLEARED: "0",
    GITHUB_SHA: revision,
  });
  const executable = path.join(directory, "bin/git");
  writeFileSync(executable, `#!/usr/bin/env bash
set -euo pipefail
if [[ "\${1:-}" == ls-files ]]; then
  exit 73
fi
PATH="\${PATH#*:}" exec git "$@"
`);
  chmodSync(executable, 0o755);
  const result = run(
    "bash",
    [path.join(ROOT, "ci/ci_build_frontend_image.sh"), revision],
    { cwd: repo, env },
  );
  expectFail(result, /untracked source query failed/u);
  assert.equal(result.stderr.includes(directory), false);
  assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");
});

test("master 首发只经 fake Docker login/push 并产出 digest manifest", () => {
  const directory = temporary("publish");
  const env = dockerEnvironment(directory);
  const localRef = `astock-frontend-ci:${SHA}-test-run`;
  const otherRef = "astock-frontend-ci:other-run";
  writeFileSync(
    path.join(env.FAKE_DOCKER_STATE, "refs"),
    `${localRef}\n${otherRef}\n`,
  );
  const otherRun = path.join(env.RUNNER_TEMP, "astock-frontend-other-run");
  mkdirSync(otherRun);
  writeFileSync(path.join(otherRun, "evidence"), "preserve\n");
  const result = run("bash", [
    "ci/ci_publish_frontend_image.sh",
    localRef,
  ], { env });
  expectPass(result);
  assert.match(result.stdout, /publish_state=published/u);
  const digestRef = result.stdout.match(new RegExp(`image=(${REPOSITORY}@sha256:[0-9a-f]{64})`, "u"))?.[1];
  assert.ok(digestRef);
  const calls = readFileSync(env.FAKE_DOCKER_LOG, "utf8");
  assert.equal((calls.match(/^login /gmu) ?? []).length, 1);
  assert.equal((calls.match(/^push /gmu) ?? []).length, 1);
  assert.equal((calls.match(/^pull /gmu) ?? []).length, 2);
  assert.match(calls, new RegExp(`pull ${REPOSITORY}:sha-${SHA}`));
  assert.match(calls, new RegExp(`pull ${REPOSITORY}@sha256:`));
  assert.doesNotMatch(`${result.stdout}${result.stderr}${calls}`, new RegExp(env.FAKE_EXPECTED_PASSWORD));
  const runDirectory = path.join(env.RUNNER_TEMP, `astock-frontend-${env.ASTOCK_CI_RUN_KEY}`);
  assert.equal(readFileSync(path.join(runDirectory, "frontend-release.json"), "utf8").length > 0, true);
  const digestEvidence = path.join(runDirectory, "verified-repo-digest");
  assert.equal(readFileSync(digestEvidence, "utf8"), `${digestRef}\n`);
  assert.equal(statSync(digestEvidence).mode & 0o777, 0o600);
  const cleanupEvidence = path.join(runDirectory, "cleanup-repo-digest");
  assert.equal(readFileSync(cleanupEvidence, "utf8"), `${digestRef}\n`);
  assert.equal(statSync(cleanupEvidence).mode & 0o777, 0o600);
  assert.deepEqual(
    dockerRefs(env),
    new Set([localRef, otherRef, `${REPOSITORY}:sha-${SHA}`, digestRef]),
  );
  expectPass(cleanupPublish(env));
  expectPass(cleanupPublish(env));
  assert.equal(run("test", ["!", "-e", runDirectory]).status, 0);
  assert.equal(readFileSync(path.join(otherRun, "evidence"), "utf8"), "preserve\n");
  assert.deepEqual(dockerRefs(env), new Set([otherRef]));
  const cleanedCalls = readFileSync(env.FAKE_DOCKER_LOG, "utf8");
  assert.match(cleanedCalls, /^logout /mu);
  assert.match(
    cleanedCalls,
    new RegExp(`image rm -f -- ${localRef} ${REPOSITORY}:sha-${SHA} ${digestRef}`),
  );
  assert.doesNotMatch(cleanedCalls, new RegExp(`image rm[^\\n]*${otherRef}`));
});

for (const [operation, code] of [
  ["local-inspect", "LOCAL_IMAGE_INSPECT_FAILED"],
  ["login", "REGISTRY_LOGIN_FAILED"],
  ["manifest", "REMOTE_MANIFEST_PROBE_FAILED"],
  ["push", "IMAGE_PUSH_FAILED"],
  ["pull-tag", "IMAGE_TAG_PULL_FAILED"],
  ["pull-digest", "IMAGE_DIGEST_PULL_FAILED"],
]) {
  test(`发布 ${operation} 原始 Docker 错误只落受控日志并安全投影`, () => {
    const directory = temporary(`publish-hostile-${operation}`);
    const marker = [`${operation}`, "credential", "marker"].join("-");
    const env = dockerEnvironment(directory, {
      FAKE_FAIL_ON: operation,
      FAKE_HOSTILE_STDOUT: marker,
      FAKE_HOSTILE_STDERR: `${marker} ${directory}/docker-config/config.json`,
    });
    const localRef = `astock-frontend-ci:${SHA}-test-run`;
    const otherRef = "astock-frontend-ci:other-run";
    writeFileSync(
      path.join(env.FAKE_DOCKER_STATE, "refs"),
      `${localRef}\n${otherRef}\n`,
    );
    const result = run("bash", [
      "ci/ci_publish_frontend_image.sh",
      localRef,
    ], { env });
    assert.match(result.stderr, new RegExp(code));
    assertSafeDockerFailure(result, marker, directory);
    const runDirectory = path.join(env.RUNNER_TEMP, "astock-frontend-test-run");
    const evidence = path.join(runDirectory, "retry-evidence");
    assert.equal(statSync(evidence).mode & 0o777, 0o600);
    assert.doesNotMatch(readFileSync(evidence, "utf8"), new RegExp(marker));
    assertNoRawDockerLogs(runDirectory);
    assert.equal(existsSync(path.join(runDirectory, "docker-config")), false);
    expectPass(cleanupPublish({
      ...env,
      FAKE_FAIL_ON: "",
      FAKE_HOSTILE_STDOUT: "",
      FAKE_HOSTILE_STDERR: "",
    }));
    assert.deepEqual(dockerRefs(env), new Set([otherRef]));
    assert.equal(existsSync(runDirectory), false);
  });
}

test("远端 fingerprint 漂移后仍精确清理本轮引用", () => {
  const directory = temporary("publish-fingerprint-drift");
  const env = dockerEnvironment(directory, { FAKE_REMOTE_MODE: "conflict" });
  const localRef = `astock-frontend-ci:${SHA}-test-run`;
  const otherRef = "astock-frontend-ci:other-run";
  writeFileSync(
    path.join(env.FAKE_DOCKER_STATE, "refs"),
    `${localRef}\n${otherRef}\n`,
  );
  const result = run("bash", [
    "ci/ci_publish_frontend_image.sh",
    localRef,
  ], { env });
  expectFail(result, /PUBLISHED_IMAGE_CONTENT_DRIFT/u);
  assert.deepEqual(dockerRefs(env), new Set([otherRef]));
  const runDirectory = path.join(env.RUNNER_TEMP, "astock-frontend-test-run");
  assert.equal(
    existsSync(path.join(runDirectory, "retry-evidence")),
    true,
  );
  expectPass(cleanupPublish(env));
  assert.equal(existsSync(runDirectory), false);
  const calls = readFileSync(env.FAKE_DOCKER_LOG, "utf8");
  assert.match(calls, new RegExp(`image rm -f -- ${localRef} ${REPOSITORY}:sha-${SHA} ${REPOSITORY}@sha256:`));
  assert.doesNotMatch(calls, new RegExp(`image rm[^\\n]*${otherRef}`));
});

test("显式 cleanup 的 image rm 失败必须返回失败且可重试", () => {
  const directory = temporary("publish-cleanup-failure");
  const env = dockerEnvironment(directory);
  const marker = ["image-rm", "credential", "marker"].join("-");
  const localRef = `astock-frontend-ci:${SHA}-test-run`;
  const otherRef = "astock-frontend-ci:other-run";
  writeFileSync(
    path.join(env.FAKE_DOCKER_STATE, "refs"),
    `${localRef}\n${otherRef}\n`,
  );
  const publish = run("bash", [
    "ci/ci_publish_frontend_image.sh",
    localRef,
  ], { env });
  expectPass(publish);
  const beforeCleanup = dockerRefs(env);
  const failed = cleanupPublish({
    ...env,
    FAKE_IMAGE_RM_FAIL: "1",
    FAKE_HOSTILE_STDOUT: marker,
    FAKE_HOSTILE_STDERR: `${marker} ${directory}/docker-config/config.json`,
  });
  expectFail(failed, /CLEANUP_IMAGE_REMOVE_FAILED/u);
  assert.doesNotMatch(failed.stderr, /\bCLEANUP_FAILED\b/u);
  assertSafeDockerFailure(failed, marker, directory);
  assert.deepEqual(dockerRefs(env), beforeCleanup);
  assert.equal(
    existsSync(path.join(env.RUNNER_TEMP, "astock-frontend-test-run")),
    true,
  );
  const runDirectory = path.join(env.RUNNER_TEMP, "astock-frontend-test-run");
  const evidence = path.join(runDirectory, "retry-evidence");
  assert.equal(statSync(evidence).mode & 0o777, 0o600);
  assert.match(readFileSync(evidence, "utf8"), /status=CLEANUP_IMAGE_REMOVE_FAILED/u);
  assertNoRawDockerLogs(runDirectory);
  assert.equal(
    existsSync(path.join(runDirectory, "docker-config")),
    false,
  );
  expectPass(cleanupPublish(env));
  assert.deepEqual(dockerRefs(env), new Set([otherRef]));
  assert.equal(
    existsSync(path.join(env.RUNNER_TEMP, "astock-frontend-test-run")),
    false,
  );
});

test("显式 cleanup 的 logout 失败安全投影且重试不伤其他 run", () => {
  const directory = temporary("publish-logout-failure");
  const env = dockerEnvironment(directory);
  const marker = ["logout", "credential", "marker"].join("-");
  const localRef = `astock-frontend-ci:${SHA}-test-run`;
  const otherRef = "astock-frontend-ci:other-run";
  writeFileSync(
    path.join(env.FAKE_DOCKER_STATE, "refs"),
    `${localRef}\n${otherRef}\n`,
  );
  expectPass(run("bash", [
    "ci/ci_publish_frontend_image.sh",
    localRef,
  ], { env }));
  const failed = cleanupPublish({
    ...env,
    FAKE_FAIL_ON: "logout",
    FAKE_HOSTILE_STDOUT: marker,
    FAKE_HOSTILE_STDERR: `${marker} ${directory}/docker-config/config.json`,
  });
  expectFail(failed, /CLEANUP_LOGOUT_FAILED/u);
  assert.doesNotMatch(failed.stderr, /\bCLEANUP_FAILED\b/u);
  assertSafeDockerFailure(failed, marker, directory);
  const runDirectory = path.join(env.RUNNER_TEMP, "astock-frontend-test-run");
  const evidence = path.join(runDirectory, "retry-evidence");
  assert.equal(statSync(evidence).mode & 0o777, 0o600);
  assert.match(readFileSync(evidence, "utf8"), /status=CLEANUP_LOGOUT_FAILED/u);
  assertNoRawDockerLogs(runDirectory);
  assert.equal(existsSync(path.join(runDirectory, "docker-config")), false);
  assert.deepEqual(dockerRefs(env), new Set([otherRef]));
  expectPass(cleanupPublish(env));
  assert.deepEqual(dockerRefs(env), new Set([otherRef]));
  assert.equal(existsSync(runDirectory), false);
});

test("显式 cleanup inspect 失败输出具体安全状态并可精确重试", () => {
  const directory = temporary("publish-cleanup-inspect-failure");
  const env = dockerEnvironment(directory);
  const marker = ["inspect", "credential", "marker"].join("-");
  const localRef = `astock-frontend-ci:${SHA}-test-run`;
  const otherRef = "astock-frontend-ci:other-run";
  writeFileSync(
    path.join(env.FAKE_DOCKER_STATE, "refs"),
    `${localRef}\n${otherRef}\n`,
  );
  expectPass(run("bash", [
    "ci/ci_publish_frontend_image.sh",
    localRef,
  ], { env }));
  const failed = cleanupPublish({
    ...env,
    FAKE_FAIL_ON: "cleanup-inspect",
    FAKE_HOSTILE_STDOUT: marker,
    FAKE_HOSTILE_STDERR: `${marker} unsafe-path`,
  });
  expectFail(failed, /CLEANUP_INSPECT_FAILED/u);
  assert.doesNotMatch(failed.stderr, /\bCLEANUP_FAILED\b/u);
  assertSafeDockerFailure(failed, marker, directory);
  const runDirectory = path.join(env.RUNNER_TEMP, "astock-frontend-test-run");
  const evidence = path.join(runDirectory, "retry-evidence");
  assert.equal(statSync(evidence).mode & 0o777, 0o600);
  assert.match(readFileSync(evidence, "utf8"), /status=CLEANUP_INSPECT_FAILED/u);
  assertNoRawDockerLogs(runDirectory);
  expectPass(cleanupPublish({
    ...env,
    FAKE_FAIL_ON: "",
    FAKE_HOSTILE_STDOUT: "",
    FAKE_HOSTILE_STDERR: "",
  }));
  assert.deepEqual(dockerRefs(env), new Set([otherRef]));
  assert.equal(existsSync(runDirectory), false);
});

for (const style of [
  "daemon-image",
  "error-image",
  "bare-image",
  "daemon-object",
  "error-object",
  "bare-object",
]) {
  test(`cleanup 将 Docker 缺失引用 ${style} 视为幂等成功`, () => {
    const directory = temporary(`publish-cleanup-missing-${style}`);
    const env = dockerEnvironment(directory, { FAKE_MISSING_REF_STYLE: style });
    writeFileSync(path.join(env.FAKE_DOCKER_STATE, "refs"), "");
    const result = cleanupPublish(env);
    expectPass(result);
    assert.doesNotMatch(result.stderr, /CLEANUP_/u);
    assert.equal(
      existsSync(path.join(env.RUNNER_TEMP, "astock-frontend-test-run")),
      false,
    );
  });
}

for (const output of ["array", "array-whitespace"]) {
  test(`cleanup 接受 Docker 29 缺失引用 stdout ${output}`, () => {
    const directory = temporary(`publish-cleanup-docker29-${output}`);
    const env = dockerEnvironment(directory, {
      FAKE_MISSING_REF_OUTPUT: output,
      FAKE_MISSING_REF_STYLE: "daemon-image",
    });
    writeFileSync(path.join(env.FAKE_DOCKER_STATE, "refs"), "");
    const result = cleanupPublish(env);
    expectPass(result);
    assert.doesNotMatch(result.stderr, /CLEANUP_/u);
    assert.equal(
      existsSync(path.join(env.RUNNER_TEMP, "astock-frontend-test-run")),
      false,
    );
  });
}

test("cleanup 对 Docker 29 非精确缺失输出 fail closed", () => {
  for (const [style, output] of [
    ["network", "array"],
    ["unauthorized", "array"],
    ["wrong-ref", "array"],
    ["daemon-image", "array-inner-whitespace"],
    ["daemon-image", "json"],
    ["daemon-image", "nonempty-json"],
  ]) {
    const directory = temporary(`publish-cleanup-docker29-reject-${style}-${output}`);
    const env = dockerEnvironment(directory, {
      FAKE_MISSING_REF_OUTPUT: output,
      FAKE_MISSING_REF_STYLE: style,
    });
    writeFileSync(path.join(env.FAKE_DOCKER_STATE, "refs"), "");
    const result = cleanupPublish(env);
    expectFail(result, /CLEANUP_INSPECT_FAILED/u);
    assert.equal(
      (readFileSync(env.FAKE_DOCKER_LOG, "utf8").match(/^image rm /gmu) ?? []).length,
      0,
    );
    const runDirectory = path.join(env.RUNNER_TEMP, "astock-frontend-test-run");
    assert.match(
      readFileSync(path.join(runDirectory, "retry-evidence"), "utf8"),
      /status=CLEANUP_INSPECT_FAILED/u,
    );
    expectPass(cleanupPublish({
      ...env,
      FAKE_MISSING_REF_OUTPUT: "empty",
      FAKE_MISSING_REF_STYLE: "daemon-image",
    }));
    assert.equal(existsSync(runDirectory), false);
  }
});

test("远端同 SHA 内容一致时零覆盖，冲突时 fail closed", () => {
  for (const [mode, expected, pushes] of [["same", 0, 0], ["conflict", 1, 0]]) {
    const directory = temporary(`publish-${mode}`);
    const env = dockerEnvironment(directory, { FAKE_REMOTE_MODE: mode });
    const result = run("bash", [
      "ci/ci_publish_frontend_image.sh",
      `astock-frontend-ci:${SHA}-test-run`,
    ], { env });
    assert.equal(result.status, expected, result.stderr);
    const calls = readFileSync(env.FAKE_DOCKER_LOG, "utf8");
    assert.equal((calls.match(/^push /gmu) ?? []).length, pushes);
    if (result.status === 0) {
      expectPass(cleanupPublish(env));
    } else {
      assert.match(result.stderr, /PUBLISHED_IMAGE_CONTENT_DRIFT/u);
      expectPass(cleanupPublish(env));
    }
    const runDirectory = path.join(env.RUNNER_TEMP, `astock-frontend-${env.ASTOCK_CI_RUN_KEY}`);
    assert.equal(run("test", ["!", "-e", runDirectory]).status, 0);
  }
});

test("远端存在性探测异常时 fail closed 且零 push", () => {
  const directory = temporary("publish-error");
  const env = dockerEnvironment(directory, { FAKE_REMOTE_MODE: "error" });
  const result = run("bash", [
    "ci/ci_publish_frontend_image.sh",
    `astock-frontend-ci:${SHA}-test-run`,
  ], { env });
  expectFail(result, /REMOTE_MANIFEST_PROBE_FAILED/u);
  const calls = readFileSync(env.FAKE_DOCKER_LOG, "utf8");
  assert.equal((calls.match(/^push /gmu) ?? []).length, 0);
  assert.match(calls, /^logout /mu);
  assert.equal(
    existsSync(path.join(env.RUNNER_TEMP, "astock-frontend-test-run", "retry-evidence")),
    true,
  );
  expectPass(cleanupPublish(env));
  assert.equal(
    run("test", ["!", "-e", path.join(env.RUNNER_TEMP, "astock-frontend-test-run")]).status,
    0,
  );
});

test("ACR 精确 no such manifest 进入首发且只 push 一次", () => {
  const directory = temporary("publish-acr-no-such-manifest");
  const remoteTag = `${REPOSITORY}:sha-${SHA}`;
  const env = dockerEnvironment(directory, {
    FAKE_MANIFEST_ERROR: `no such manifest: ${remoteTag}`,
  });
  const result = run("bash", [
    "ci/ci_publish_frontend_image.sh",
    `astock-frontend-ci:${SHA}-test-run`,
  ], { env });
  expectPass(result);
  assert.match(result.stdout, /publish_state=published/u);
  const calls = readFileSync(env.FAKE_DOCKER_LOG, "utf8");
  assert.equal((calls.match(/^push /gmu) ?? []).length, 1);
  assert.match(calls, new RegExp(`^push ${remoteTag.replaceAll(".", "\\.")}$`, "mu"));
  expectPass(cleanupPublish(env));
});

test("权限与网络错误不能伪装 manifest-not-found 进入 push", () => {
  const remoteTag = `${REPOSITORY}:sha-${SHA}`;
  for (const [message, stdoutMode] of [
    ["name unknown", "empty"],
    ["not found", "empty"],
    ["unauthorized", "empty"],
    ["network denied", "empty"],
    [`no such manifest: ${REPOSITORY}:sha-${"f".repeat(40)}`, "empty"],
    [`registry says no such manifest: ${remoteTag}`, "empty"],
    [`no such manifest: ${remoteTag} extra`, "empty"],
    [`no such manifest: ${remoteTag}`, "array"],
  ]) {
    const directory = temporary("publish-probe-error");
    const env = dockerEnvironment(directory, {
      FAKE_REMOTE_MODE: "error",
      FAKE_MANIFEST_ERROR: message,
      FAKE_MANIFEST_STDOUT_MODE: stdoutMode,
    });
    const result = run("bash", [
      "ci/ci_publish_frontend_image.sh",
      `astock-frontend-ci:${SHA}-test-run`,
    ], { env });
    expectFail(result, /REMOTE_MANIFEST_PROBE_FAILED/u);
    assert.doesNotMatch(`${result.stdout}${result.stderr}`, new RegExp(message));
    assert.equal((readFileSync(env.FAKE_DOCKER_LOG, "utf8").match(/^push /gmu) ?? []).length, 0);
    expectPass(cleanupPublish(env));
  }
});

for (const [name, identity] of [
  ["arm64", `linux|arm64|${SHA}|${SOURCE}`],
  ["revision 漂移", `linux|amd64|${"4".repeat(40)}|${SOURCE}`],
  ["source 漂移", `linux|amd64|${SHA}|https://example.invalid/source`],
]) {
  test(`发布前拒绝本地镜像 ${name}`, () => {
    const directory = temporary("publish-identity");
    const env = dockerEnvironment(directory, { FAKE_LOCAL_IDENTITY: identity });
    const result = run("bash", [
      "ci/ci_publish_frontend_image.sh",
      `astock-frontend-ci:${SHA}-test-run`,
    ], { env });
    expectFail(result, /LOCAL_IMAGE_METADATA_INVALID/u);
    assert.equal((readFileSync(env.FAKE_DOCKER_LOG, "utf8").match(/^login /gmu) ?? []).length, 0);
    assert.equal(
      existsSync(path.join(env.RUNNER_TEMP, "astock-frontend-test-run", "retry-evidence")),
      true,
    );
    expectPass(cleanupPublish(env));
  });
}

test("普通分支/PR 在首个 Docker 调用前 fail closed", () => {
  const directory = temporary("publish-branch");
  const env = dockerEnvironment(directory, { GITHUB_REF: "refs/heads/feature" });
  const result = run("bash", [
    "ci/ci_publish_frontend_image.sh",
    `astock-frontend-ci:${SHA}-test-run`,
  ], { env });
  expectFail(result, /master-only/u);
  assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");
});

test("发布前拒绝不安全 RUNNER_TEMP/GITHUB_OUTPUT，零 Docker", () => {
  const directory = temporary("publish-paths");
  const env = dockerEnvironment(directory);
  const linkedOutput = path.join(directory, "output-link");
  const targetOutput = path.join(directory, "target-output");
  writeFileSync(targetOutput, "");
  expectPass(run("ln", ["-s", targetOutput, linkedOutput]));
  const result = run("bash", [
    "ci/ci_publish_frontend_image.sh",
    `astock-frontend-ci:${SHA}-test-run`,
  ], { env: { ...env, GITHUB_OUTPUT: linkedOutput } });
  expectFail(result, /GITHUB_OUTPUT invalid/u);
  assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");
});

test("Gitea Runner /var/run 到 /run 的 root-owned 等价映射允许 output leaf", () => {
  const directory = temporary("publish-runner-output");
  const trustedAlias = path.join(directory, "var-run");
  const trustedTarget = path.join(directory, "run");
  const workflowDirectory = path.join(trustedTarget, "act/workflow");
  const runnerTemp = path.join(directory, "runner");
  const bin = path.join(directory, "bin");
  mkdirSync(workflowDirectory, { recursive: true });
  mkdirSync(runnerTemp);
  mkdirSync(bin);
  symlinkSync(trustedTarget, trustedAlias);
  const output = path.join(workflowDirectory, "output");
  writeFileSync(output, "");
  const script = path.join(directory, "ci-publish.sh");
  writeFileSync(
    script,
    readFileSync(path.join(ROOT, "ci/ci_publish_frontend_image.sh"), "utf8")
      .replace('readonly trusted_run_alias="/var/run"', `readonly trusted_run_alias="${trustedAlias}"`)
      .replace('readonly trusted_run_target="/run"', `readonly trusted_run_target="${trustedTarget}"`),
  );
  chmodSync(script, 0o755);
  const stat = path.join(bin, "stat");
writeFileSync(stat, `#!/usr/bin/env bash
last="\${!#}"
if [[ "$last" == "$TRUSTED_RUN_ALIAS" ]]; then
  printf '%s\\n' "\${TRUSTED_RUN_ALIAS_UID:-0}"
  exit 0
fi
exec /usr/bin/stat "$@"
`);
  chmodSync(stat, 0o755);
  const dockerLog = path.join(directory, "docker.log");
  writeFileSync(dockerLog, "");
  writeFileSync(path.join(bin, "docker"), `#!/usr/bin/env bash
printf '%s\\n' "$*" >>"$FAKE_DOCKER_LOG"
exit 99
`);
  chmodSync(path.join(bin, "docker"), 0o755);
  const baseEnv = {
    PATH: `${bin}:${process.env.PATH}`,
    TRUSTED_RUN_ALIAS: trustedAlias,
    FAKE_DOCKER_LOG: dockerLog,
    ASTOCK_CI_RUN_KEY: "runner-output",
    GITHUB_EVENT_NAME: "push",
    GITHUB_REF: "refs/heads/master",
    GITHUB_REPOSITORY: "a-stock/a-stock-frontend",
    GITHUB_SHA: SHA,
    GITHUB_OUTPUT: path.join(trustedAlias, "act/workflow/output"),
    RUNNER_TEMP: runnerTemp,
  };
  const accepted = run("bash", [
    script,
    `astock-frontend-ci:${SHA}-runner-output`,
  ], { env: baseEnv });
  expectFail(accepted, /ACR credentials missing/u);
  assert.doesNotMatch(accepted.stderr, /GITHUB_OUTPUT/u);
  assert.equal(readFileSync(dockerLog, "utf8"), "");

  const rejected = run("bash", [
    script,
    `astock-frontend-ci:${SHA}-runner-output`,
  ], {
    env: {
      ...baseEnv,
      TRUSTED_RUN_ALIAS_UID: "99999",
    },
  });
  expectFail(rejected, /GITHUB_OUTPUT ancestry invalid/u);
  assert.equal(readFileSync(dockerLog, "utf8"), "");
});

test("GITHUB_OUTPUT 相对、越界、目录、FIFO 与用户 symlink ancestor 全部 fail closed", () => {
  const directory = temporary("publish-output-guards");
  const env = dockerEnvironment(directory);
  const outside = path.join(directory, "outside-output");
  const outputDirectory = path.join(env.RUNNER_TEMP, "output-directory");
  const fifo = path.join(env.RUNNER_TEMP, "output-fifo");
  const linkedDirectory = path.join(env.RUNNER_TEMP, "linked-directory");
  const linkedTarget = path.join(directory, "linked-target");
  writeFileSync(outside, "");
  mkdirSync(outputDirectory);
  expectPass(run("mkfifo", [fifo]));
  mkdirSync(linkedTarget);
  writeFileSync(path.join(linkedTarget, "output"), "");
  symlinkSync(linkedTarget, linkedDirectory);
  for (const output of [
    "relative-output",
    outside,
    outputDirectory,
    fifo,
    path.join(linkedDirectory, "output"),
  ]) {
    const result = run("bash", [
      "ci/ci_publish_frontend_image.sh",
      `astock-frontend-ci:${SHA}-test-run`,
    ], { env: { ...env, GITHUB_OUTPUT: output } });
    expectFail(result, /GITHUB_OUTPUT (?:invalid|ancestry invalid)/u);
  }
  assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");
});

test("GITHUB_OUTPUT 错误 owner 在首个 Docker 前 fail closed", () => {
  const directory = temporary("publish-output-owner");
  const env = dockerEnvironment(directory);
  const stat = path.join(directory, "bin/stat");
  writeFileSync(stat, `#!/usr/bin/env bash
last="\${!#}"
if [[ "$last" == "$GITHUB_OUTPUT" ]]; then printf '99999\\n'; exit 0; fi
exec /usr/bin/stat "$@"
`);
  chmodSync(stat, 0o755);
  const result = run("bash", [
    "ci/ci_publish_frontend_image.sh",
    `astock-frontend-ci:${SHA}-test-run`,
  ], { env });
  expectFail(result, /GITHUB_OUTPUT owner invalid/u);
  assert.equal(readFileSync(env.FAKE_DOCKER_LOG, "utf8"), "");
});

function branchRow(name, sha) {
  return {
    name,
    commit: { id: sha },
    protected: false,
    required_approvals: 0,
    enable_status_check: false,
    status_check_contexts: [],
    user_can_push: true,
    user_can_merge: true,
    effective_branch_protection_name: "",
  };
}

function contentRow(filePath, bytes) {
  return {
    name: path.posix.basename(filePath),
    path: filePath,
    sha: createHash("sha1")
      .update(Buffer.from(`blob ${bytes.length}\0`))
      .update(bytes)
      .digest("hex"),
    type: "file",
    content: bytes.toString("base64"),
    encoding: "base64",
    size: bytes.length,
    submodule_git_url: null,
    target: null,
    last_commit_sha: "4".repeat(40),
    last_author_date: "2026-07-29T03:00:00Z",
    last_committer_date: "2026-07-29T03:00:00Z",
    url: "safe",
    html_url: "safe",
    git_url: "safe",
    download_url: null,
    _links: {},
  };
}

async function requestBody(request) {
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  return chunks.length ? JSON.parse(Buffer.concat(chunks).toString()) : null;
}

async function startFakeGitea(options = {}) {
  const master = "a".repeat(40);
  const state = {
    branches: new Map([["master", master]]),
    parents: new Map(),
    filesByCommit: new Map([[master, new Map()]]),
    filesChangedByCommit: new Map(),
    pulls: [],
    writes: [],
    requests: [],
    compareTotals: [],
    compareOrders: [],
    compareChains: [],
    commitIndex: 11,
    pullCreated: false,
    finalPullObserved: false,
  };
  const snapshot = (sha) => new Map(state.filesByCommit.get(sha) ?? []);
  const fileAt = (ref, filePath) => {
    const sha = state.branches.get(ref);
    return sha ? state.filesByCommit.get(sha)?.get(filePath) : undefined;
  };
  const contentResponse = (filePath, bytes) => {
    if (options.contentFault === "array") return [];
    const row = contentRow(filePath, bytes);
    if (options.contentFault?.startsWith("missing-")) {
      delete row[options.contentFault.slice("missing-".length)];
    }
    if (options.contentFault === "wrong-path") row.path = `unsafe/${filePath}`;
    if (options.contentFault === "wrong-name") row.name = "wrong.json";
    if (options.contentFault === "wrong-type") row.type = "symlink";
    if (options.contentFault === "wrong-encoding") row.encoding = "utf-8";
    if (options.contentFault === "content-non-string") row.content = 123;
    if (options.contentFault === "invalid-base64") row.content = "%%%";
    if (options.contentFault === "bad-sha-format") row.sha = "bad-sha";
    if (options.contentFault === "sha-mismatch") row.sha = "f".repeat(40);
    if (options.contentFault === "submodule") row.submodule_git_url = "ssh://unsafe/repo";
    if (options.contentFault === "target") row.target = "../unsafe";
    return row;
  };
  const compareRows = (base, head) => {
    if (options.selfParent) {
      const cycleSha = head === base ? "c".repeat(40) : head;
      return [{ sha: cycleSha, parents: [{ sha: cycleSha }] }];
    }
    const headToBase = [];
    const seen = new Set();
    let cursor = head;
    while (cursor !== base) {
      if (!cursor || seen.has(cursor)) break;
      seen.add(cursor);
      const parent = state.parents.get(cursor);
      headToBase.push({ sha: cursor, parents: [{ sha: parent }] });
      cursor = parent;
    }
    let rows = options.compactCompare ? headToBase : [...headToBase].reverse();
    if (options.brokenChain && rows.length) {
      rows[0] = { ...rows[0], parents: [{ sha: "d".repeat(40) }] };
    }
    if (options.closedLoop && rows.length > 1) {
      rows = [
        { ...rows[0], parents: [{ sha: rows[1].sha }] },
        { ...rows[1], parents: [{ sha: rows[0].sha }] },
      ];
    }
    if (options.threeNodeLoop && rows.length > 2) {
      rows = [
        { ...rows[0], parents: [{ sha: rows[2].sha }] },
        { ...rows[1], parents: [{ sha: rows[0].sha }] },
        { ...rows[2], parents: [{ sha: rows[1].sha }] },
      ];
    }
    if (options.multiParent && rows.length) {
      rows[0] = {
        ...rows[0],
        parents: [...rows[0].parents, { sha: "d".repeat(40) }],
      };
    }
    if (options.baseInCommits && rows.length) rows[0] = { ...rows[0], sha: base };
    if (options.wrongOrder) rows = [...rows].reverse();
    if (options.duplicateCommit && rows.length) rows.push({ ...rows[0] });
    return rows;
  };
  const server = http.createServer(async (request, response) => {
    const url = new URL(request.url, "http://127.0.0.1");
    state.requests.push(`${request.method} ${url.pathname}`);
    const body = await requestBody(request);
    const branchMatch = /^\/api\/v1\/repos\/a-stock\/a-stock-deploy\/branches\/(.+)$/u.exec(url.pathname);
    const contentMatch = /^\/api\/v1\/repos\/a-stock\/a-stock-deploy\/contents\/(.+)$/u.exec(url.pathname);
    response.setHeader("content-type", "application/json");
    if (branchMatch && request.method === "GET") {
      const branch = decodeURIComponent(branchMatch[1]);
      if (!state.branches.has(branch)) response.writeHead(404).end("{}");
      else {
        let sha = state.branches.get(branch);
        if (branch === "master" && options.masterDriftAfterWrite && state.writes.length > 0) {
          sha = "e".repeat(40);
        }
        if (branch === "master" && options.masterDriftAfterPull && state.finalPullObserved) {
          sha = "e".repeat(40);
        }
        if (branch !== "master" && options.branchDriftAfterPull && state.finalPullObserved) {
          sha = "f".repeat(40);
        }
        response.end(JSON.stringify(branchRow(branch, sha)));
      }
      return;
    }
    if (url.pathname.endsWith("/branches") && request.method === "POST") {
      const base = state.branches.get(body.old_branch_name);
      state.branches.set(body.new_branch_name, base);
      response.end(JSON.stringify(branchRow(body.new_branch_name, base)));
      return;
    }
    if (contentMatch && request.method === "GET") {
      const filePath = decodeURIComponent(contentMatch[1]);
      const data = fileAt(url.searchParams.get("ref"), filePath);
      if (data === undefined) response.writeHead(404).end("{}");
      else response.end(JSON.stringify(contentResponse(filePath, data)));
      return;
    }
    if (contentMatch && ["POST", "PUT"].includes(request.method)) {
      const filePath = decodeURIComponent(contentMatch[1]);
      const data = Buffer.from(body.content, "base64");
      const parent = state.branches.get(body.branch);
      const next = state.commitIndex.toString(16).padStart(40, "0");
      state.commitIndex += 1;
      const files = snapshot(parent);
      const status = files.has(filePath) ? "modified" : "added";
      files.set(filePath, data);
      state.filesByCommit.set(next, files);
      state.filesChangedByCommit.set(next, [{ filename: filePath, status }]);
      state.parents.set(next, parent);
      state.branches.set(body.branch, next);
      state.writes.push(`${request.method} ${filePath}`);
      response.end(JSON.stringify({ content: contentRow(filePath, data), commit: { sha: next } }));
      return;
    }
    if (url.pathname.includes("/compare/") && request.method === "GET") {
      const branch = decodeURIComponent(url.pathname.split("...").at(-1));
      const baseSha = state.branches.get("master");
      const headSha = state.branches.get(branch);
      const baseFiles = snapshot(baseSha);
      const headFiles = snapshot(headSha);
      const paths = new Set([...baseFiles.keys(), ...headFiles.keys()]);
      const files = [...paths]
        .filter((filePath) => !Buffer.from(baseFiles.get(filePath) ?? "").equals(
          Buffer.from(headFiles.get(filePath) ?? ""),
        ))
        .sort()
        .map((filename) => ({
          filename,
          status: baseFiles.has(filename) ? "modified" : "added",
        }));
      if (options.unauthorizedPath) files.push({ filename: "deploy/escape.yml", status: "added" });
      if (options.malformedFile) files.push({ filename: TARGET_PATHS[0] });
      if (options.duplicatePath) {
        const duplicate = files[0] ?? { filename: TARGET_PATHS[0], status: "added" };
        files.push({ ...duplicate }, { ...duplicate });
      }
      const commits = compareRows(baseSha, headSha);
      if (options.compactCompare) {
        const compactCommits = commits.map((row) => ({
          ...row,
          files: (state.filesChangedByCommit.get(row.sha) ?? []).map((file) => ({ ...file })),
        }));
        if (options.compactMissingCommitSha && compactCommits.length) {
          delete compactCommits[0].sha;
        }
        if (options.compactMissingCommitParents && compactCommits.length) {
          delete compactCommits[0].parents;
        }
        if (options.compactUnauthorizedPath && compactCommits.length) {
          compactCommits[0].files.push({ filename: "deploy/escape.yml", status: "added" });
        }
        if (options.compactDuplicatePath && compactCommits.length) {
          const duplicate = compactCommits[0].files[0]
            ?? { filename: TARGET_PATHS[0], status: "added" };
          compactCommits[0].files.push({ ...duplicate });
        }
        if (options.compactMalformedFile && compactCommits.length) {
          compactCommits[0].files.push({ filename: TARGET_PATHS[0] });
        }
        if (options.compactDangerousPreviousPath && compactCommits[0]?.files.length) {
          compactCommits[0].files[0] = {
            ...compactCommits[0].files[0],
            status: "renamed",
            previous_filename: "../deploy/escape.yml",
          };
        }
        if (options.compactMissingFiles && compactCommits.length) {
          delete compactCommits[0].files;
        }
        state.compareOrders.push(compactCommits.map((row) => row.sha));
        state.compareChains.push(compactCommits.map((row) => ({
          sha: row.sha,
          parent: row.parents?.[0]?.sha,
        })));
        const compact = {
          commits: compactCommits,
          total_commits: compactCommits.length + (options.compactTotalDelta ?? 0),
        };
        if (options.compactTotalString) compact.total_commits = String(compactCommits.length);
        state.compareTotals.push(compactCommits.length);
        if (options.compactTopShape === "missing-total") delete compact.total_commits;
        if (options.compactTopShape === "missing-commits") delete compact.commits;
        if (options.compactTopShape === "extra") compact.files = [];
        response.end(JSON.stringify(compact));
        return;
      }
      response.end(JSON.stringify({
        base_commit: { sha: options.badBase ? "c".repeat(40) : master },
        commits,
        files,
      }));
      return;
    }
    if (url.pathname.endsWith("/pulls") && request.method === "GET") {
      if (state.pullCreated) state.finalPullObserved = true;
      response.end(JSON.stringify(state.pulls.map((pull) => ({
        ...pull,
        head: {
          ...pull.head,
          sha: state.branches.get(pull.head.ref),
        },
      }))));
      return;
    }
    if (url.pathname.endsWith("/pulls") && request.method === "POST") {
      const pull = {
        state: "open",
        html_url: "https://git.a-stock.cc/a-stock/a-stock-deploy/pulls/99",
        head: { ref: body.head, sha: state.branches.get(body.head) },
        base: { ref: body.base },
      };
      state.pulls.push(pull);
      state.pullCreated = true;
      response.end(JSON.stringify(pull));
      return;
    }
    response.writeHead(options.errorStatus ?? 404).end(JSON.stringify({ detail: options.errorBody ?? "not found" }));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  return {
    server,
    state,
    port: server.address().port,
    seedMaster(filePath, data) {
      state.filesByCommit.get(master).set(filePath, data);
    },
    seedBranch(branch, files = new Map()) {
      const parent = state.branches.get(branch) ?? master;
      const sha = state.commitIndex.toString(16).padStart(40, "0");
      state.commitIndex += 1;
      const snapshotFiles = snapshot(parent);
      const changedFiles = [];
      for (const [filePath, data] of files) {
        changedFiles.push({
          filename: filePath,
          status: snapshotFiles.has(filePath) ? "modified" : "added",
        });
        snapshotFiles.set(filePath, data);
      }
      state.filesByCommit.set(sha, snapshotFiles);
      state.filesChangedByCommit.set(sha, changedFiles);
      state.parents.set(sha, parent);
      state.branches.set(branch, sha);
      return sha;
    },
  };
}

function runAsync(command, args, options) {
  return new Promise((resolve) => {
    const child = spawn(command, args, {
      cwd: options.cwd ?? ROOT,
      env: { ...process.env, ...options.env },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk) => { stdout += chunk; });
    child.stderr.setEncoding("utf8").on("data", (chunk) => { stderr += chunk; });
    child.on("close", (status) => resolve({ status, stdout, stderr }));
  });
}

function botEnvironment(port, marker) {
  return {
    ASTOCK_CI_FAKE_GITEA: "1",
    ASTOCK_GITEA_API_URL: `http://127.0.0.1:${port}/api/v1`,
    ASTOCK_FRONTEND_RELEASE_BOT_TOKEN: marker,
    GITHUB_EVENT_NAME: "push",
    GITHUB_REPOSITORY: "a-stock/a-stock-frontend",
    GITHUB_REF: "refs/heads/master",
    GITHUB_SHA: SHA,
  };
}

function desiredReleaseFiles(files) {
  return new Map([
    [TARGET_PATHS[0], readFileSync(files.release)],
    [TARGET_PATHS[1], readFileSync(files.handoff)],
  ]);
}

test("fake Gitea compact compare 零差异与写后多提交链均严格通过", async () => {
  const fixture = await startFakeGitea({ compactCompare: true });
  const directory = temporary("bot-compact-zero-multi");
  const files = makeRelease(directory);
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stdout, /handoff_status=CREATED/u);
    assert.deepEqual(fixture.state.compareTotals, [0, 2]);
    assert.equal(fixture.state.writes.length, 2);
    assert.equal(fixture.state.pulls.length, 1);

    const second = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.equal(second.status, 0, second.stderr);
    assert.match(second.stdout, /handoff_status=REUSED/u);
    assert.match(second.stdout, /handoff_writes=0/u);
    assert.deepEqual(fixture.state.compareTotals, [0, 2, 2, 2]);
    assert.equal(fixture.state.writes.length, 2);
    assert.equal(fixture.state.pulls.length, 1);
  } finally {
    fixture.server.close();
  }
});

test("fake Gitea compact compare 合法单提交链可零写复用", async () => {
  const fixture = await startFakeGitea({ compactCompare: true });
  const directory = temporary("bot-compact-single");
  const files = makeRelease(directory);
  const branch = `bot/frontend-release/${SHA}`;
  fixture.seedBranch(branch, desiredReleaseFiles(files));
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stdout, /handoff_writes=0/u);
    assert.deepEqual(fixture.state.compareTotals, [1, 1]);
    assert.equal(fixture.state.writes.length, 0);
    assert.equal(fixture.state.pulls.length, 1);
  } finally {
    fixture.server.close();
  }
});

test("fake Gitea 1.27 contents additive 元数据通过严格内容绑定", async () => {
  const fixture = await startFakeGitea({ compactCompare: true });
  const directory = temporary("bot-content-gitea-127");
  const files = makeRelease(directory);
  const branch = `bot/frontend-release/${SHA}`;
  fixture.seedBranch(branch, desiredReleaseFiles(files));
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stdout, /handoff_writes=0/u);
    assert.equal(fixture.state.writes.length, 0);
    assert.equal(fixture.state.pulls.length, 1);
  } finally {
    fixture.server.close();
  }
});

test("fake Gitea 半完成分支只续写 handoff 并在二次执行零写复用 PR", async () => {
  const fixture = await startFakeGitea({ compactCompare: true });
  const directory = temporary("bot-content-partial-recovery");
  const files = makeRelease(directory);
  const branch = `bot/frontend-release/${SHA}`;
  const currentHead = fixture.seedBranch(
    branch,
    new Map([[TARGET_PATHS[0], readFileSync(files.release)]]),
  );
  try {
    const first = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.equal(first.status, 0, first.stderr);
    assert.match(first.stdout, /handoff_status=CREATED/u);
    assert.match(first.stdout, /handoff_writes=1/u);
    assert.deepEqual(fixture.state.writes, [`POST ${TARGET_PATHS[1]}`]);
    const finalHead = fixture.state.branches.get(branch);
    assert.deepEqual(fixture.state.compareOrders.slice(0, 2), [
      [currentHead],
      [finalHead, currentHead],
    ]);
    assert.deepEqual(fixture.state.compareTotals.slice(0, 2), [1, 2]);
    assert.equal(fixture.state.pulls.length, 1);

    const second = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.equal(second.status, 0, second.stderr);
    assert.match(second.stdout, /handoff_status=REUSED/u);
    assert.match(second.stdout, /handoff_writes=0/u);
    assert.deepEqual(fixture.state.writes, [`POST ${TARGET_PATHS[1]}`]);
    assert.equal(fixture.state.pulls.length, 1);
    assert.equal(fixture.state.branches.get(branch), finalHead);
  } finally {
    fixture.server.close();
  }
});

for (const [name, contentFault, pattern] of [
  ...["name", "path", "sha", "type", "content", "encoding"].map((field) => [
    `缺关键字段 ${field}`,
    `missing-${field}`,
    /content response shape invalid/u,
  ]),
  ["错误 path", "wrong-path", /content identity invalid/u],
  ["错误 name", "wrong-name", /content identity invalid/u],
  ["危险对象 type", "wrong-type", /content identity invalid/u],
  ["错误 encoding", "wrong-encoding", /content identity invalid/u],
  ["content 非字符串", "content-non-string", /content encoding invalid/u],
  ["非法 Base64", "invalid-base64", /content encoding invalid/u],
  ["非法 blob SHA", "bad-sha-format", /content blob invalid/u],
  ["blob SHA 与内容不匹配", "sha-mismatch", /content blob invalid/u],
  ["非空 submodule_git_url", "submodule", /content identity invalid/u],
  ["非空 target", "target", /content identity invalid/u],
  ["危险响应对象类型", "array", /content response shape invalid/u],
]) {
  test(`fake Gitea contents ${name}时写前 fail closed`, async () => {
    const fixture = await startFakeGitea({ compactCompare: true, contentFault });
    const directory = temporary("bot-content-invalid");
    const files = makeRelease(directory);
    const branch = `bot/frontend-release/${SHA}`;
    fixture.seedBranch(branch, desiredReleaseFiles(files));
    try {
      const result = await runAsync("python3", [
        "ci/ci_create_handoff_pr.py",
        "--release-manifest", files.release,
        "--handoff-manifest", files.handoff,
      ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, pattern);
      assert.equal(fixture.state.writes.length, 0);
      assert.equal(fixture.state.pulls.length, 0);
    } finally {
      fixture.server.close();
    }
  });
}

test("fake Gitea compact compare 严格接受真实三提交 head 到 base 顺序", async () => {
  const fixture = await startFakeGitea({ compactCompare: true });
  const directory = temporary("bot-compact-three");
  const files = makeRelease(directory);
  const branch = `bot/frontend-release/${SHA}`;
  const grandparent = fixture.seedBranch(
    branch,
    new Map([[TARGET_PATHS[0], readFileSync(files.release)]]),
  );
  const parent = fixture.seedBranch(
    branch,
    new Map([[TARGET_PATHS[1], readFileSync(files.handoff)]]),
  );
  const head = fixture.seedBranch(branch);
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.equal(result.status, 0, result.stderr);
    assert.match(result.stdout, /handoff_writes=0/u);
    assert.deepEqual(fixture.state.compareOrders, [
      [head, parent, grandparent],
      [head, parent, grandparent],
    ]);
    const realShape = [
      { sha: head, parent },
      { sha: parent, parent: grandparent },
      { sha: grandparent, parent: "a".repeat(40) },
    ];
    assert.deepEqual(fixture.state.compareChains, [realShape, realShape]);
    assert.deepEqual(fixture.state.compareTotals, [3, 3]);
    assert.equal(fixture.state.writes.length, 0);
    assert.equal(fixture.state.pulls.length, 1);
  } finally {
    fixture.server.close();
  }
});

for (const [name, options] of [
  ["缺 total_commits", { compactTopShape: "missing-total" }],
  ["缺 commits", { compactTopShape: "missing-commits" }],
  ["额外顶层字段", { compactTopShape: "extra" }],
  ["total 数量不符", { compactTotalDelta: 1 }],
  ["total 类型错误", { compactTotalString: true }],
]) {
  test(`fake Gitea compact compare ${name}时写前 fail closed`, async () => {
    const fixture = await startFakeGitea({ compactCompare: true, ...options });
    const directory = temporary("bot-compact-shape");
    const files = makeRelease(directory);
    try {
      const result = await runAsync("python3", [
        "ci/ci_create_handoff_pr.py",
        "--release-manifest", files.release,
        "--handoff-manifest", files.handoff,
      ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, /branch comparison drift/u);
      assert.equal(fixture.state.writes.length, 0);
      assert.equal(fixture.state.pulls.length, 0);
    } finally {
      fixture.server.close();
    }
  });
}

for (const [name, options, pattern, commits] of [
  ["多父", { multiParent: true }, /commit row invalid/u, 2],
  ["self-parent", { selfParent: true }, /commit chain invalid/u, 2],
  ["二节点闭环", { closedLoop: true }, /commit chain invalid/u, 2],
  ["三节点闭环", { threeNodeLoop: true }, /commit chain invalid/u, 3],
  ["base 进入提交集", { baseInCommits: true }, /commit chain invalid/u, 2],
  ["断链", { brokenChain: true }, /commit chain invalid/u, 2],
  ["乱序", { wrongOrder: true }, /commit chain invalid/u, 2],
  ["重复 SHA", { duplicateCommit: true }, /commit chain invalid/u, 2],
  ["缺提交 SHA", { compactMissingCommitSha: true }, /commit row invalid/u, 2],
  ["缺提交 parents", { compactMissingCommitParents: true }, /commit row invalid/u, 2],
  ["缺逐提交 files", { compactMissingFiles: true }, /commit row invalid/u, 2],
  ["重复路径", { compactDuplicatePath: true }, /file row invalid/u, 2],
  ["畸形路径行", { compactMalformedFile: true }, /file row invalid/u, 2],
  ["越权危险路径", { compactUnauthorizedPath: true }, /changed paths invalid/u, 2],
  ["危险 previous path", { compactDangerousPreviousPath: true }, /changed paths invalid/u, 2],
]) {
  test(`fake Gitea compact compare ${name}证明 fail closed`, async () => {
    const fixture = await startFakeGitea({ compactCompare: true, ...options });
    const directory = temporary("bot-compact-proof");
    const files = makeRelease(directory);
    const branch = `bot/frontend-release/${SHA}`;
    fixture.seedBranch(branch, new Map([[TARGET_PATHS[0], readFileSync(files.release)]]));
    fixture.seedBranch(branch, new Map([[TARGET_PATHS[1], readFileSync(files.handoff)]]));
    if (commits === 3) fixture.seedBranch(branch);
    try {
      const result = await runAsync("python3", [
        "ci/ci_create_handoff_pr.py",
        "--release-manifest", files.release,
        "--handoff-manifest", files.handoff,
      ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, pattern);
      assert.equal(fixture.state.writes.length, 0);
      assert.equal(fixture.state.pulls.length, 0);
    } finally {
      fixture.server.close();
    }
  });
}

test("fake Gitea compact compare 写后 master 漂移阻断 PR", async () => {
  const fixture = await startFakeGitea({
    compactCompare: true,
    masterDriftAfterWrite: true,
  });
  const directory = temporary("bot-compact-master-drift");
  const files = makeRelease(directory);
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /target master drift/u);
    assert.equal(fixture.state.pulls.length, 0);
  } finally {
    fixture.server.close();
  }
});

test("fake Gitea 首次 POST、同 SHA 零写并复用中文 PR", async () => {
  const fixture = await startFakeGitea();
  const directory = temporary("bot");
  const files = makeRelease(directory);
  const marker = ["bot", "credential", "marker"].join("-");
  try {
    const first = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, marker) });
    assert.equal(first.status, 0, first.stderr);
    assert.match(first.stdout, /handoff_status=CREATED/u);
    assert.equal(fixture.state.writes.length, 2);
    assert.equal(fixture.state.pulls.length, 1);
    assert.match(fixture.state.pulls[0].head.ref, /^bot\/frontend-release\//u);
    assert.doesNotMatch(JSON.stringify(fixture.state), new RegExp(marker));

    const second = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, marker) });
    assert.equal(second.status, 0, second.stderr);
    assert.match(second.stdout, /handoff_status=REUSED/u);
    assert.match(second.stdout, /handoff_writes=0/u);
    assert.equal(fixture.state.writes.length, 2);
    assert.equal(fixture.state.pulls.length, 1);
  } finally {
    fixture.server.close();
  }
});

test("fake Gitea 已有变化内容使用 PUT 且只写两个精确路径", async () => {
  const fixture = await startFakeGitea();
  const directory = temporary("bot-put");
  const files = makeRelease(directory);
  const branch = `bot/frontend-release/${SHA}`;
  for (const target of TARGET_PATHS) fixture.seedMaster(target, Buffer.from("{}\n"));
  fixture.state.branches.set(branch, fixture.state.branches.get("master"));
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(fixture.state.writes.sort(), [
      "PUT releases/frontend/current.json",
      "PUT releases/frontend/handoff.json",
    ]);
    assert.equal(fixture.state.pulls.length, 1);
  } finally {
    fixture.server.close();
  }
});

test("fake Gitea 重复开放 PR fail closed 且零新增写", async () => {
  const fixture = await startFakeGitea();
  const directory = temporary("bot-duplicate");
  const files = makeRelease(directory);
  const branch = `bot/frontend-release/${SHA}`;
  fixture.seedBranch(branch, new Map([
    [TARGET_PATHS[0], readFileSync(files.release)],
    [TARGET_PATHS[1], readFileSync(files.handoff)],
  ]));
  const pull = {
    state: "open",
    html_url: "https://git.a-stock.cc/a-stock/a-stock-deploy/pulls/88",
    head: { ref: branch },
    base: { ref: "master" },
  };
  fixture.state.pulls.push(pull, { ...pull });
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /duplicate handoff pull requests/u);
    assert.equal(fixture.state.writes.length, 0);
  } finally {
    fixture.server.close();
  }
});

test("fake Gitea master compare 漂移 fail closed 且原始响应/凭据不泄漏", async () => {
  const fixture = await startFakeGitea({ badBase: true });
  const directory = temporary("bot-drift");
  const files = makeRelease(directory);
  const marker = ["private", "credential", "marker"].join("-");
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, marker) });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /branch comparison drift/u);
    assert.doesNotMatch(`${result.stdout}${result.stderr}`, new RegExp(marker));
    assert.equal(fixture.state.pulls.length, 0);
  } finally {
    fixture.server.close();
  }
});

for (const [name, options, pattern] of [
  ["未授权路径", { unauthorizedPath: true }, /changed paths invalid/u],
  ["畸形 compare file row", { malformedFile: true }, /file row invalid/u],
  ["重复 compare path", { duplicatePath: true }, /file row invalid/u],
  ["commit self-parent", { selfParent: true }, /commit chain invalid/u],
]) {
  test(`fake Gitea ${name}在写入前 fail closed`, async () => {
    const fixture = await startFakeGitea(options);
    const directory = temporary("bot-proof");
    const files = makeRelease(directory);
    try {
      const result = await runAsync("python3", [
        "ci/ci_create_handoff_pr.py",
        "--release-manifest", files.release,
        "--handoff-manifest", files.handoff,
      ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, pattern);
      assert.equal(fixture.state.writes.length, 0);
      assert.equal(fixture.state.pulls.length, 0);
    } finally {
      fixture.server.close();
    }
  });
}

for (const [name, options] of [
  ["闭环", { closedLoop: true }],
  ["base 进入 commit 集", { baseInCommits: true }],
  ["断链", { brokenChain: true }],
  ["乱序", { wrongOrder: true }],
  ["重复 SHA", { duplicateCommit: true }],
]) {
  test(`fake Gitea commit ${name}证明 fail closed`, async () => {
    const fixture = await startFakeGitea(options);
    const directory = temporary("bot-chain");
    const files = makeRelease(directory);
    const branch = `bot/frontend-release/${SHA}`;
    fixture.seedBranch(branch, new Map([[TARGET_PATHS[0], readFileSync(files.release)]]));
    fixture.seedBranch(branch, new Map([[TARGET_PATHS[1], readFileSync(files.handoff)]]));
    try {
      const result = await runAsync("python3", [
        "ci/ci_create_handoff_pr.py",
        "--release-manifest", files.release,
        "--handoff-manifest", files.handoff,
      ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, /commit chain invalid/u);
      assert.equal(fixture.state.writes.length, 0);
      assert.equal(fixture.state.pulls.length, 0);
    } finally {
      fixture.server.close();
    }
  });
}

test("fake Gitea 同路径漂移在写入前 fail closed", async () => {
  const fixture = await startFakeGitea();
  const directory = temporary("bot-content-drift");
  const files = makeRelease(directory);
  const branch = `bot/frontend-release/${SHA}`;
  fixture.seedBranch(branch, new Map([
    [TARGET_PATHS[0], Buffer.from('{"unexpected":true}\n')],
  ]));
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /branch content drift/u);
    assert.equal(fixture.state.writes.length, 0);
    assert.equal(fixture.state.pulls.length, 0);
  } finally {
    fixture.server.close();
  }
});

test("fake Gitea 写后 master 漂移阻断 PR", async () => {
  const fixture = await startFakeGitea({ masterDriftAfterWrite: true });
  const directory = temporary("bot-master-drift");
  const files = makeRelease(directory);
  try {
    const result = await runAsync("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /target master drift/u);
    assert.equal(fixture.state.pulls.length, 0);
  } finally {
    fixture.server.close();
  }
});

for (const [name, options, pattern] of [
  ["master", { masterDriftAfterPull: true }, /target master drift after pull request/u],
  ["branch", { branchDriftAfterPull: true }, /handoff branch drift after pull request/u],
]) {
  test(`fake Gitea PR 最终查询后 ${name} 漂移不得输出成功`, async () => {
    const fixture = await startFakeGitea(options);
    const directory = temporary("bot-post-pull-drift");
    const files = makeRelease(directory);
    try {
      const result = await runAsync("python3", [
        "ci/ci_create_handoff_pr.py",
        "--release-manifest", files.release,
        "--handoff-manifest", files.handoff,
      ], { env: botEnvironment(fixture.port, ["bot", "marker"].join("-")) });
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, pattern);
      assert.doesNotMatch(result.stdout, /handoff_status=/u);
      assert.equal(fixture.state.pulls.length, 1);
      assert.equal(fixture.state.finalPullObserved, true);
    } finally {
      fixture.server.close();
    }
  });
}

test("Bot 拒绝错误仓库、普通分支与不可信 API 地址且零 API", () => {
  const directory = temporary("bot-guard");
  const files = makeRelease(directory);
  for (const env of [
    { GITHUB_REPOSITORY: "other/repo" },
    { GITHUB_REF: "refs/heads/feature" },
    { ASTOCK_GITEA_API_URL: "https://example.invalid/api/v1" },
  ]) {
    const result = run("python3", [
      "ci/ci_create_handoff_pr.py",
      "--release-manifest", files.release,
      "--handoff-manifest", files.handoff,
    ], {
      env: {
        ...botEnvironment(9, ["fixture", "token"].join("-")),
        ...env,
      },
    });
    assert.notEqual(result.status, 0);
  }
});

test("全部 shell/Python 语法通过且工具链常量精确", () => {
  for (const script of [
    "ci/ci_select_frontend_changes.sh",
    "ci/ci_frontend_gate.sh",
    "ci/ci_frontend_governance_gate.sh",
    "ci/ci_build_frontend_image.sh",
    "ci/ci_cleanup_frontend_image.sh",
    "ci/ci_publish_frontend_image.sh",
  ]) {
    expectPass(run("bash", ["-n", script]));
  }
  for (const script of [
    "ci/frontend_release_manifest.py",
    "ci/frontend_handoff_manifest.py",
    "ci/ci_create_handoff_pr.py",
  ]) {
    expectPass(run("python3", ["-m", "py_compile", script], {
      env: { PYTHONPYCACHEPREFIX: path.join(temporary("pycache"), "cache") },
    }));
  }
  const combined = [
    readFileSync(path.join(ROOT, "ci/ci_build_frontend_image.sh"), "utf8"),
    readFileSync(path.join(ROOT, "ci/ci_frontend_gate.sh"), "utf8"),
  ].join("\n");
  const gate = readFileSync(path.join(ROOT, "ci/ci_frontend_gate.sh"), "utf8");
  const governanceGate = readFileSync(
    path.join(ROOT, "ci/ci_frontend_governance_gate.sh"),
    "utf8",
  );
  assert.ok(gate.indexOf("export PYTHONDONTWRITEBYTECODE=1") < gate.indexOf("npm ci"));
  assert.ok(gate.indexOf("npm ci") < gate.indexOf("make policy"));
  assert.ok(gate.indexOf("make policy") < gate.indexOf("npm run gate"));
  assert.match(gate, /git branch --show-current[\s\S]*POLICY_ARGS=--allow-detached-head/u);
  assert.doesNotMatch(governanceGate, /npm ci|docker|curl|ssh|ci_create_handoff/u);
  assert.match(governanceGate, /node scripts\/check_repository_policy\.mjs/u);
  assert.match(governanceGate, /make policy/u);
  assert.match(governanceGate, /git diff --check/u);
  assert.match(combined, /22\.17\.0/u);
  assert.match(combined, /11\.16\.0/u);
  assert.match(readFileSync(path.join(ROOT, "Dockerfile"), "utf8"), /caddy:2\.10\.0-alpine/u);
});
