import assert from "node:assert/strict";
import { Buffer } from "node:buffer";
import { createHash } from "node:crypto";
import { test } from "node:test";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  collectRepositorySnapshot,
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

function clone() {
  return JSON.parse(JSON.stringify(BASE));
}

function findFile(snapshot, filePath) {
  const file = snapshot.files.find(({ path: candidate }) => candidate === filePath);
  assert.ok(file, `fixture missing ${filePath}`);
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
    content: null,
  });
}

function expectFailure(name, mutate, message) {
  test(name, () => {
    const snapshot = clone();
    mutate(snapshot);
    assert.throws(() => validateRepositorySnapshot(snapshot), message);
  });
}

test("当前独立仓满足完整 repository policy", () => {
  assert.deepEqual(validateRepositorySnapshot(clone()), {
    source_entries: 765,
    visual_goldens: 163,
    design_references: 2,
    governance_files: 16,
  });
});

test("受控 architecture 任务分支通过", () => {
  const snapshot = clone();
  snapshot.branch = "architecture/workbench";
  assert.equal(validateRepositorySnapshot(snapshot).source_entries, 765);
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
    validateRepositorySnapshot(snapshot, { allow_detached_head: true }).source_entries,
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

expectFailure(
  "拒绝非批准来源内容漂移",
  (snapshot) => {
    findFile(snapshot, "src/main.tsx").sha256 = "0".repeat(64);
  },
  /source content drift/u,
);

expectFailure(
  "拒绝非批准来源大小漂移",
  (snapshot) => {
    findFile(snapshot, "src/main.tsx").size += 1;
  },
  /source size drift/u,
);

expectFailure(
  "拒绝非批准来源权限漂移",
  (snapshot) => {
    findFile(snapshot, "src/main.tsx").mode = "100755";
  },
  /source mode drift/u,
);

expectFailure(
  "拒绝非批准来源 Git blob 漂移",
  (snapshot) => {
    findFile(snapshot, "src/main.tsx").object_id = "0".repeat(40);
  },
  /source Git object drift/u,
);

expectFailure(
  "拒绝未批准仓库文件",
  (snapshot) => addFile(snapshot, "notes.txt"),
  /unapproved repository file/u,
);

for (const filePath of [
  ".env.local",
  "private.pem",
  "credentials",
  "tokens",
]) {
  expectFailure(
    `拒绝 secret-like 文件 ${filePath}`,
    (snapshot) => addFile(snapshot, filePath),
    /secret-like file forbidden/u,
  );
}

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
    snapshot.files = snapshot.files.filter(({ path: filePath }) => filePath !== "docs/ROADMAP.md");
  },
  /approved governance file missing/u,
);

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
  "拒绝视觉 golden 数量漂移",
  (snapshot) => {
    const index = snapshot.files.findIndex(({ path: filePath }) =>
      filePath.startsWith("e2e/ladle-visual.spec.ts-snapshots/"),
    );
    snapshot.files.splice(index, 1);
  },
  /manifest source missing|visual golden count drift/u,
);

expectFailure(
  "拒绝设计参考漂移",
  (snapshot) => {
    findFile(snapshot, "design/reference/support.js").path = "design/reference/renamed.js";
  },
  /manifest source missing|design reference drift/u,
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
