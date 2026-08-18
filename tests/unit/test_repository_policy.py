from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
BASELINE = "4cd278c2c88019f90495effc0dd635b254dce8a3"
POLICY_PATH = ROOT / "scripts/check_repository_policy.py"
IMPACT_SELECTOR_PATH = ROOT / "ci/ci_select_backend_changes.sh"


def _load_policy():
    spec = importlib.util.spec_from_file_location("repository_policy", POLICY_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy = _load_policy()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )


def _init_git_repo(tmp_path: Path, branch: str = "master") -> Path:
    repo = tmp_path / "git-repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", branch)
    _git(repo, "config", "user.name", "Repository Policy Test")
    _git(repo, "config", "user.email", "repository-policy@example.invalid")
    (repo / "seed.txt").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "--", "seed.txt")
    _git(repo, "commit", "-q", "-m", "seed")
    return repo


def _copy_governance(tmp_path: Path) -> Path:
    copied = tmp_path / "repo"
    copied.mkdir()
    paths = (
        policy.CHINESE_FIRST_PATHS
        | set(policy.ROLE_SPECS)
        | set(policy.DOCUMENTATION_REQUIRED_PATHS)
        | {
            "agents/COMMON.md",
            ".gitea/issue_template/config.yml",
        }
    )
    for relative in paths:
        source = ROOT / relative
        target = copied / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    shutil.copytree(ROOT / "docs/licenses", copied / "docs/licenses")
    return copied


def _copy_frozen_repository(tmp_path: Path) -> Path:
    target = tmp_path / "frozen"

    def ignore(_directory: str, names: list[str]) -> set[str]:
        return {
            name
            for name in names
            if name
            in {
                ".git",
                ".pytest_cache",
                "__pycache__",
                ".venv",
            }
        }

    shutil.copytree(ROOT, target, symlinks=True, ignore=ignore)
    return target


def test_repository_policy_accepts_current_tree() -> None:
    assert policy.collect_violations(
        ROOT,
        allow_detached_head=True,
    ) == []


def test_codeowners_contract_and_root_allowance_are_exact(tmp_path: Path) -> None:
    assert (ROOT / "CODEOWNERS").read_text(encoding="utf-8") == (
        "[Owner Decisions]\n"
        "/CODEOWNERS                    @sparrow @root\n"
        "/docs/programs/**/PRD.md       @sparrow @root\n"
        "/docs/programs/**/decisions/** @sparrow @root\n"
    )
    assert "CODEOWNERS" in policy.STATIC_GOVERNANCE_PATHS

    fake_root_file = tmp_path / "CODEOWNERS.backup"
    fake_root_file.write_text("@sparrow @root\n", encoding="utf-8")
    errors = policy.validate_repository_file_set(tmp_path, set())

    assert "repository.unapproved_path: CODEOWNERS.backup" in errors


def test_tracked_ignored_venv_credential_fails_closed(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    (repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    credential = repo / ".venv/credential.pem"
    credential.parent.mkdir()
    credential.write_text("not-a-real-credential\n", encoding="utf-8")
    _git(repo, "add", "-f", "--", ".venv/credential.pem")

    errors = policy.validate_tracked_paths(repo)
    assert any(item.startswith("repository.tracked_transient:") for item in errors)
    assert any(
        item.startswith("repository.tracked_secret_like_path:") for item in errors
    )


def test_tracked_node_modules_file_fails_closed(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    candidate = repo / "node_modules/unexpected.js"
    candidate.parent.mkdir()
    candidate.write_text("unexpected\n", encoding="utf-8")
    _git(repo, "add", "-f", "--", "node_modules/unexpected.js")

    errors = policy.validate_tracked_paths(repo)
    assert any(
        item.startswith("repository.tracked_transient:")
        and "node_modules/unexpected.js" in item
        for item in errors
    )


def test_untracked_ignored_cache_is_not_a_repository_artifact(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path)
    (repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    cache = repo / ".venv/cache.pyc"
    cache.parent.mkdir()
    cache.write_bytes(b"local cache")
    assert _git(repo, "check-ignore", ".venv/cache.pyc").stdout.strip()
    paths, errors = policy.list_tracked_paths(repo)
    assert errors == []
    assert ".venv/cache.pyc" not in paths
    assert policy.validate_tracked_paths(repo) == []


def test_tracked_control_character_is_nul_safely_enumerated_then_rejected(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path)
    unusual = repo / "safe\nname.txt"
    unusual.write_text("safe\n", encoding="utf-8")
    _git(repo, "add", "--", "safe\nname.txt")
    paths, errors = policy.list_tracked_paths(repo)
    assert paths == []
    assert errors == ["repository.tracked_path: 'safe\\nname.txt'"]


def test_nul_safe_tracked_query_preserves_safe_unicode_and_spaces(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path)
    unusual = repo / "安全 文件.txt"
    unusual.write_text("safe\n", encoding="utf-8")
    _git(repo, "add", "--", "安全 文件.txt")
    paths, errors = policy.list_tracked_paths(repo)
    assert errors == []
    assert "安全 文件.txt" in paths


def test_tracked_path_query_error_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_args, **_kwargs):
        raise OSError("git unavailable")

    monkeypatch.setattr(policy.subprocess, "run", fail)
    errors = policy.validate_tracked_paths(ROOT)
    assert errors == ["repository.tracked_query: git unavailable"]


def test_safe_relative_path_rejects_all_ascii_control_characters() -> None:
    for codepoint in [*range(0x20), 0x7F]:
        assert policy._safe_relative_path(f"safe/{chr(codepoint)}name.md") is None
    assert policy._safe_relative_path("safe/名称 with spaces.md") == (
        "safe/名称 with spaces.md"
    )


def test_neutral_and_master_branches_pass_model_specific_branch_fails(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path, branch="backend/be-split-001-skeleton")
    assert policy.validate_current_branch(repo) == []
    _git(repo, "switch", "-q", "-c", "master")
    assert policy.validate_current_branch(repo) == []

    marker = "clau" + "de"
    _git(repo, "switch", "-q", "-c", f"feature/{marker}-task")
    errors = policy.validate_current_branch(repo)
    assert len(errors) == 1
    assert errors[0].startswith("repository.branch_model_specific:")


def test_detached_head_is_default_deny_and_explicitly_testable(
    tmp_path: Path,
) -> None:
    repo = _init_git_repo(tmp_path)
    _git(repo, "switch", "-q", "--detach", "HEAD")
    errors = policy.validate_current_branch(repo)
    assert len(errors) == 1
    assert errors[0].startswith("repository.branch_detached:")
    assert policy.validate_current_branch(repo, allow_detached=True) == []


def test_source_manifest_identity_and_entry_count() -> None:
    payload = (ROOT / "SOURCE-MANIFEST.json").read_bytes()
    manifest = json.loads(payload)
    assert hashlib.sha256(payload).hexdigest() == policy.CANONICAL_MANIFEST_SHA256
    assert manifest["entry_count"] == 1502
    assert len(manifest["entries"]) == 1502
    assert manifest["source_sha"] == policy.CANONICAL_SOURCE_SHA
    targets, errors = policy.validate_manifest(ROOT)
    assert errors == []
    assert len(targets) == 1502


def test_imported_tree_matches_baseline_objects_modes_and_symlinks() -> None:
    manifest = json.loads((ROOT / "SOURCE-MANIFEST.json").read_text(encoding="utf-8"))
    output = subprocess.check_output(
        ["git", "ls-tree", "-rz", "--full-tree", BASELINE],
        cwd=ROOT,
    )
    tree: dict[str, tuple[str, str]] = {}
    for record in output.split(b"\0"):
        if not record:
            continue
        metadata, raw_path = record.split(b"\t", 1)
        mode, _kind, object_id = metadata.decode("ascii").split()
        tree[raw_path.decode("utf-8")] = (mode, object_id)

    expected = {
        item["target_path"]: (item["mode"], item["object_id"])
        for item in manifest["entries"]
    }
    assert set(tree) - {"SOURCE-MANIFEST.json"} == set(expected)
    assert {path: tree[path] for path in expected} == expected
    assert [path for path, (mode, _oid) in expected.items() if mode == "120000"] == []


def test_live_source_changes_do_not_redefine_immutable_import_baseline(
    tmp_path: Path,
) -> None:
    copied = tmp_path / "later-version"
    subprocess.run(
        ["git", "clone", "-q", "--shared", str(ROOT), str(copied)],
        check=True,
    )
    manifest = json.loads(
        (copied / "SOURCE-MANIFEST.json").read_text(encoding="utf-8")
    )
    source = copied / manifest["entries"][0]["target_path"]
    source.write_bytes(source.read_bytes() + b"\n")

    _targets, errors = policy.validate_manifest(copied)
    assert errors == []


def test_tampered_manifest_is_rejected_before_baseline_use(tmp_path: Path) -> None:
    payload = (ROOT / "SOURCE-MANIFEST.json").read_bytes()
    (tmp_path / "SOURCE-MANIFEST.json").write_bytes(payload + b"\n")

    _manifest, errors = policy.load_manifest(tmp_path)
    assert any(item.startswith("manifest.sha256:") for item in errors)


def test_baseline_tree_and_blob_mismatch_fail_closed() -> None:
    manifest = json.loads((ROOT / "SOURCE-MANIFEST.json").read_text(encoding="utf-8"))

    wrong_tree = deepcopy(manifest)
    wrong_tree["entries"][0]["mode"] = "100755"
    wrong_tree["entries"][1]["object_id"] = "0" * 40
    tree_errors = policy.validate_manifest_entries(ROOT, wrong_tree)
    assert any(item.startswith("baseline.source_mode:") for item in tree_errors)
    assert any(
        item.startswith(("baseline.source_object_id:", "baseline.blob_record:"))
        for item in tree_errors
    )

    wrong_blob = deepcopy(manifest)
    wrong_blob["entries"][0]["size"] += 1
    wrong_blob["entries"][1]["sha256"] = "0" * 64
    blob_errors = policy.validate_manifest_entries(ROOT, wrong_blob)
    assert any(item.startswith("baseline.source_size:") for item in blob_errors)
    assert any(item.startswith("baseline.source_sha256:") for item in blob_errors)


def test_baseline_must_be_ancestor_of_head(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path)
    baseline = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "switch", "-q", "--orphan", "unrelated")
    (repo / "seed.txt").unlink(missing_ok=True)
    (repo / "other.txt").write_text("other\n", encoding="utf-8")
    _git(repo, "add", "--", "other.txt")
    _git(repo, "commit", "-q", "-m", "unrelated")

    _tree, errors = policy._baseline_tree(repo, baseline)
    assert errors == [
        f"baseline.not_ancestor: {baseline} 不是 HEAD 的祖先"
    ]


def test_symlink_identity_uses_link_text_without_following_target(tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to("../outside")
    payload = policy._blob_bytes(link, "120000")
    assert payload == b"../outside"
    assert policy._actual_mode(link) == "120000"
    assert policy._git_blob_id(payload) == hashlib.sha1(
        b"blob 10\0../outside"
    ).hexdigest()


def test_role_matrix_is_unique_and_complete() -> None:
    assert policy.validate_role_documents(ROOT) == []
    assert len({item["role_id"] for item in policy.ROLE_SPECS.values()}) == 4
    assert len({item["worktree"] for item in policy.ROLE_SPECS.values()}) == 4


def test_backend_code_standards_are_unique_and_complete() -> None:
    assert policy.validate_code_standards(ROOT) == []
    standards = (ROOT / policy.CODE_STANDARDS_PATH).read_text(encoding="utf-8")
    assert standards.count(policy.SHARED_CODE_STANDARDS_URL) == 1
    for heading in policy.BACKEND_STANDARD_REQUIRED_SECTIONS:
        assert standards.count(f"{heading}\n") == 1


def test_backend_documentation_structure_is_current_and_singular() -> None:
    assert policy.validate_documentation_structure(ROOT) == []
    assert set(policy.DOCUMENTATION_REQUIRED_PATHS) <= {
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize(
    ("relative", "expected_code"),
    [
        ("docs/TASKS.md", "documentation.required:"),
        ("docs/ARCHITECTURE.md", "documentation.required:"),
        ("docs/CODE-STANDARDS.md", "documentation.required:"),
        ("docs/CONTRACT-FINAL.md", "documentation.required:"),
    ],
)
def test_backend_documentation_stable_entries_fail_closed(
    tmp_path: Path,
    relative: str,
    expected_code: str,
) -> None:
    copied = _copy_governance(tmp_path)
    (copied / relative).unlink()

    errors = policy.validate_documentation_structure(copied)
    assert any(item.startswith(expected_code) and relative in item for item in errors)


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        ("docs/BACKEND_TODO.md", "# 旧任务台账\n"),
        ("docs/BACKEND-MASTER.md", "# 旧主台账\n"),
        ("docs/archive/history.md", "# 历史归档\n"),
        ("docs/audits/evidence.md", "# 旧审计快照\n"),
    ],
)
def test_backend_documentation_legacy_ledgers_fail_closed(
    tmp_path: Path,
    relative: str,
    content: str,
) -> None:
    copied = _copy_governance(tmp_path)
    candidate = copied / relative
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text(content, encoding="utf-8")

    errors = policy.validate_documentation_structure(copied)
    assert any(item.startswith("documentation.legacy_") for item in errors)


@pytest.mark.parametrize(
    "section",
    [
        "## API 与契约",
        "## 数据与迁移",
        "## Worker 与 scheduler",
        "## 研究与量化",
        "## 账户与核算",
        "## 新闻与外部 Provider",
        "## 工程治理",
    ],
)
def test_backend_task_modules_fail_closed(
    tmp_path: Path,
    section: str,
) -> None:
    copied = _copy_governance(tmp_path)
    tasks = copied / "docs/TASKS.md"
    tasks.write_text(
        tasks.read_text(encoding="utf-8").replace(f"{section}\n", "", 1),
        encoding="utf-8",
    )

    errors = policy.validate_documentation_structure(copied)
    assert any(
        item.startswith("documentation.section:") and section in item
        for item in errors
    )


def test_backend_task_id_and_status_are_unique_and_nonterminal(
    tmp_path: Path,
) -> None:
    copied = _copy_governance(tmp_path)
    tasks = copied / "docs/TASKS.md"
    original = tasks.read_text(encoding="utf-8")
    tasks.write_text(
        original
        + "\n### DOCS-RESET-BE-001\n\n"
        + "- 状态：PASS\n"
        + "- 状态：IN_PROGRESS\n",
        encoding="utf-8",
    )

    errors = policy.validate_documentation_structure(copied)
    assert any(item.startswith("documentation.task_duplicate:") for item in errors)
    assert any(item.startswith("documentation.task_status:") for item in errors)


def test_backend_task_state_cannot_move_to_parallel_document(
    tmp_path: Path,
) -> None:
    copied = _copy_governance(tmp_path)
    architecture = copied / "docs/ARCHITECTURE.md"
    architecture.write_text(
        architecture.read_text(encoding="utf-8")
        + "\n### PARALLEL-TASK\n\n- 状态：BACKLOG\n",
        encoding="utf-8",
    )

    errors = policy.validate_documentation_structure(copied)
    assert "documentation.task_state_outside: docs/ARCHITECTURE.md" in errors


def test_backend_documentation_rejects_legacy_reference_and_workflow(
    tmp_path: Path,
) -> None:
    copied = _copy_governance(tmp_path)
    readme = copied / "docs/README.md"
    readme.write_text(
        readme.read_text(encoding="utf-8")
        + "\n旧入口 docs/archive 与本地 master 是权威。\n",
        encoding="utf-8",
    )

    errors = policy.validate_documentation_structure(copied)
    assert any(
        item.startswith("documentation.legacy_reference:") for item in errors
    )
    assert any(
        item.startswith("documentation.legacy_workflow:") for item in errors
    )


def test_retired_contract_snapshot_has_no_backend_runtime_consumer() -> None:
    retired_name = "FE-HANDOFF-026-" + "contract-snapshot.md"
    backend_consumer_roots = [
        ROOT / ".gitea",
        ROOT / "ci",
        ROOT / "scripts",
        ROOT / "src",
        ROOT / "contracts",
        ROOT / "README.md",
        ROOT / "docs/README.md",
        ROOT / "docs/ARCHITECTURE.md",
        ROOT / "docs/API-ENDPOINT-GUIDE.md",
    ]
    matches: list[str] = []
    for root in backend_consumer_roots:
        candidates = [root] if root.is_file() else root.rglob("*")
        for candidate in candidates:
            if not candidate.is_file() or candidate.is_symlink():
                continue
            if candidate in {POLICY_PATH, IMPACT_SELECTOR_PATH}:
                continue
            try:
                text = candidate.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if retired_name in text:
                matches.append(candidate.relative_to(ROOT).as_posix())
    assert matches == []


def test_backend_documentation_local_links_fail_closed(tmp_path: Path) -> None:
    copied = _copy_governance(tmp_path)
    guide = copied / "docs/API-ENDPOINT-GUIDE.md"
    guide.write_text(
        guide.read_text(encoding="utf-8")
        + "\n[不存在的稳定入口](missing-document.md)\n",
        encoding="utf-8",
    )

    errors = policy.validate_documentation_structure(copied)
    assert any(
        item.startswith("documentation.local_link_missing:")
        and "missing-document.md" in item
        for item in errors
    )


@pytest.mark.parametrize("mutation", ["missing", "unknown"])
def test_contract_target_task_reference_fails_closed(
    tmp_path: Path,
    mutation: str,
) -> None:
    copied = _copy_governance(tmp_path)
    contract = copied / "docs/CONTRACT-FINAL.md"
    text = contract.read_text(encoding="utf-8")
    reference = policy.CONTRACT_TASK_REFERENCE_RE.search(text)
    assert reference is not None
    task_id = reference.group(1)
    if mutation == "missing":
        text = text.replace(
            f"> 未完成任务：`{task_id}`；",
            "> 未完成事项尚未登记；",
            1,
        )
        expected_code = "documentation.contract_task_reference:"
    else:
        text = text.replace(
            f"`{task_id}`；",
            "`UNREGISTERED-CONTRACT-TASK`；",
            1,
        )
        expected_code = "documentation.contract_task_missing:"
    contract.write_text(text, encoding="utf-8")

    errors = policy.validate_documentation_structure(copied)
    assert any(item.startswith(expected_code) for item in errors)


def test_contract_target_task_reference_is_generic(tmp_path: Path) -> None:
    copied = _copy_governance(tmp_path)
    task_id = "FUTURE-CONTRACT-CAPABILITY"
    tasks = copied / "docs/TASKS.md"
    tasks.write_text(
        tasks.read_text(encoding="utf-8")
        + f"\n### {task_id}\n\n- 状态：HOLD\n",
        encoding="utf-8",
    )
    contract = copied / "docs/CONTRACT-FINAL.md"
    contract.write_text(
        contract.read_text(encoding="utf-8")
        + "\n## 通用未来能力【目标契约】\n\n"
        + f"> 未完成任务：`{task_id}`；唯一状态登记见 TASKS。\n",
        encoding="utf-8",
    )

    errors = policy.validate_documentation_structure(copied)
    assert not any(
        item.startswith("documentation.contract_task_") for item in errors
    )


@pytest.mark.parametrize(
    "required_heading",
    [
        "## 4. 数据真实性、PIT 与前复权",
        "### Dramatiq 六队列与 scheduler",
        "### RealDB 与生产迁移权限边界",
        "## 9. Backend 全链路性能",
    ],
)
def test_backend_code_standards_critical_sections_fail_closed(
    tmp_path: Path,
    required_heading: str,
) -> None:
    copied = _copy_governance(tmp_path)
    standards = copied / policy.CODE_STANDARDS_PATH
    standards.write_text(
        standards.read_text(encoding="utf-8").replace(
            f"{required_heading}\n",
            "",
            1,
        ),
        encoding="utf-8",
    )

    errors = policy.validate_code_standards(copied)
    assert any(
        item.startswith("standards.section:") and required_heading in item
        for item in errors
    )


def test_backend_code_standards_links_fail_closed(tmp_path: Path) -> None:
    copied = _copy_governance(tmp_path)
    common = copied / "agents/COMMON.md"
    common.write_text(
        common.read_text(encoding="utf-8").replace(
            "../docs/CODE-STANDARDS.md",
            "../docs/MISSING-STANDARDS.md",
            1,
        ),
        encoding="utf-8",
    )
    standards = copied / policy.CODE_STANDARDS_PATH
    standards.write_text(
        standards.read_text(encoding="utf-8").replace(
            policy.SHARED_CODE_STANDARDS_URL,
            "https://example.invalid/unpinned",
            1,
        ),
        encoding="utf-8",
    )

    errors = policy.validate_code_standards(copied)
    assert any(item.startswith("standards.local_link:") for item in errors)
    assert any(item.startswith("standards.shared_link:") for item in errors)


def test_role_document_cannot_duplicate_backend_standard_body(
    tmp_path: Path,
) -> None:
    copied = _copy_governance(tmp_path)
    developer = copied / "agents/developer-a.md"
    developer.write_text(
        developer.read_text(encoding="utf-8")
        + "\n## 4. 数据真实性、PIT 与前复权\n重复正文\n",
        encoding="utf-8",
    )

    errors = policy.validate_role_documents(copied)
    assert any(item.startswith("role.standard_body:") for item in errors)


def test_role_permission_header_is_exact(tmp_path: Path) -> None:
    copied = _copy_governance(tmp_path)
    developer = copied / "agents/developer-a.md"
    developer.write_text(
        developer.read_text(encoding="utf-8").replace(
            "realdb_write: false",
            "realdb_write: true",
        ),
        encoding="utf-8",
    )
    errors = policy.validate_role_documents(copied)
    assert any(item.startswith("role.realdb_write.expected:") for item in errors)


def test_role_duplicate_and_missing_permission_fail_closed(tmp_path: Path) -> None:
    copied = _copy_governance(tmp_path)
    developer_a = (copied / "agents/developer-a.md").read_text(encoding="utf-8")
    developer_b = copied / "agents/developer-b.md"
    text = developer_b.read_text(encoding="utf-8")
    text = text.replace(
        "role_id: backend-developer-b",
        "role_id: backend-developer-a",
    ).replace(
        "worktree: /Users/shen/project/a-stock-backend-developer-b",
        "worktree: /Users/shen/project/a-stock-backend-developer-a",
    )
    developer_b.write_text(text, encoding="utf-8")
    errors = policy.validate_role_documents(copied)
    assert any(item.startswith("role.id.duplicate:") for item in errors)
    assert any(item.startswith("role.worktree.duplicate:") for item in errors)

    developer_b.write_text(
        developer_a.replace("permissions:", "removed_permissions:"),
        encoding="utf-8",
    )
    errors = policy.validate_role_documents(copied)
    assert any(item.startswith("role.metadata.required:") for item in errors)


def test_agents_rejects_embedded_role_body(tmp_path: Path) -> None:
    copied = _copy_governance(tmp_path)
    agents = copied / "AGENTS.md"
    agents.write_text(
        agents.read_text(encoding="utf-8") + "\n## 权限边界\n越界正文\n",
        encoding="utf-8",
    )
    errors = policy.validate_agents_router(copied)
    assert any(item.startswith("agents.role_body:") for item in errors)


def test_nested_git_history_is_not_ignored(tmp_path: Path) -> None:
    candidate = tmp_path / "legacy/.git"
    candidate.mkdir(parents=True)
    errors = policy.validate_repository_file_set(tmp_path, set())
    assert any(
        item == "repository.unapproved_path: legacy/.git" for item in errors
    )


def test_imported_regular_file_still_passes_current_tree_safety(
    tmp_path: Path,
) -> None:
    candidate = tmp_path / "src/current.py"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("VALUE = 1\n", encoding="utf-8")

    assert policy.validate_repository_file_set(
        tmp_path,
        {"src/current.py"},
    ) == []


def test_imported_external_symlink_fails_current_tree_safety(
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.py"
    outside.write_text("VALUE = 1\n", encoding="utf-8")
    candidate = tmp_path / "src/current.py"
    candidate.parent.mkdir(parents=True)
    candidate.symlink_to(outside)

    errors = policy.validate_repository_file_set(
        tmp_path,
        {"src/current.py"},
    )
    assert "repository.file_type: src/current.py" in errors


@pytest.mark.parametrize("kind", ["fifo", "directory"])
def test_imported_non_regular_file_fails_current_tree_safety(
    tmp_path: Path,
    kind: str,
) -> None:
    candidate = tmp_path / "src/current.py"
    candidate.parent.mkdir(parents=True)
    if kind == "fifo":
        os.mkfifo(candidate)
    else:
        candidate.mkdir()

    errors = policy.validate_repository_file_set(
        tmp_path,
        {"src/current.py"},
    )
    assert "repository.file_type: src/current.py" in errors


@pytest.mark.parametrize(
    ("relative", "expected_code"),
    [
        (".env.production", "repository.secret_like_path:"),
        ("deploy/release.sh", "repository.dangerous_path:"),
        ("web/src/App.tsx", "repository.boundary_path:"),
        ("src/clau" + "de_adapter.py", "repository.model_specific_path:"),
    ],
)
def test_imported_paths_do_not_bypass_current_tree_boundary_checks(
    tmp_path: Path,
    relative: str,
    expected_code: str,
) -> None:
    candidate = tmp_path / relative
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text("fixture\n", encoding="utf-8")

    errors = policy.validate_repository_file_set(tmp_path, {relative})
    assert any(item.startswith(expected_code) for item in errors)


def test_member_docs_reject_model_marker_and_unapproved_local_path(
    tmp_path: Path,
) -> None:
    copied = _copy_governance(tmp_path)
    readme = copied / "README.md"
    marker = "clau" + "de"
    readme.write_text(
        readme.read_text(encoding="utf-8")
        + f"\n{marker}\n/Users/another/private/worktree\n",
        encoding="utf-8",
    )
    errors = policy.validate_member_facing_text(copied)
    assert any(item.startswith("docs.model_name:") for item in errors)
    assert any(item.startswith("docs.local_absolute_path:") for item in errors)


@pytest.mark.parametrize(
    ("relative", "expected_code"),
    [
        ("web/src/App.tsx", "repository.unapproved_path:"),
        (".ua/private.json", "repository.unapproved_path:"),
        ("deploy/release.sh", "repository.unapproved_path:"),
        ("credentials.pem", "repository.unapproved_path:"),
        ("agents/extra.md", "repository.unapproved_path:"),
        ("scripts/acr-push-production.sh", "repository.production_control_path:"),
        ("scripts/ssh-recovery.sh", "repository.production_control_path:"),
    ],
)
def test_unapproved_or_dangerous_new_paths_fail_closed(
    tmp_path: Path,
    relative: str,
    expected_code: str,
) -> None:
    candidate = tmp_path / relative
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text("x", encoding="utf-8")
    errors = policy.validate_repository_file_set(tmp_path, set())
    assert any(item.startswith(expected_code) for item in errors)


@pytest.mark.parametrize(
    ("relative", "source", "label"),
    [
        (
            "scripts/release.sh",
            "#!/bin/sh\ndocker push registry.example/backend && ssh prod deploy\n",
            "docker_registry_publish",
        ),
        (
            "scripts/run.py",
            'import subprocess\nsubprocess.run(["docker", "login", "registry"])\n',
            "docker_registry_publish",
        ),
        (
            "scripts/run.py",
            'import subprocess\nsubprocess.run(["scp", "app", "prod:/srv"])\n',
            "remote_production_control",
        ),
        (
            "scripts/run.py",
            'import os\nos.system("rsync app/ prod:/srv/")\n',
            "remote_production_control",
        ),
        (
            "scripts/run.py",
            'import subprocess\nsubprocess.run(["kubectl", "rollout", "restart"])\n',
            "kubernetes_control",
        ),
        (
            "scripts/run.py",
            'import os\nos.system("docker compose -f compose.production.yml up")\n',
            "production_compose_control",
        ),
        (
            "scripts/run.py",
            "def trusted_release():\n    return True\n",
            "trusted_release_control",
        ),
        (
            ".gitea/workflows/build.yml",
            "steps:\n  - run: docker push registry.example/backend\n",
            "docker_registry_publish",
        ),
    ],
)
def test_generic_named_production_controls_fail_by_content(
    tmp_path: Path,
    relative: str,
    source: str,
    label: str,
) -> None:
    candidate = tmp_path / relative
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text(source, encoding="utf-8")

    errors = policy.validate_repository_file_set(tmp_path, set())
    assert (
        f"repository.production_control_content: {relative}: {label}" in errors
    )


def test_imported_script_does_not_bypass_production_content_gate(
    tmp_path: Path,
) -> None:
    relative = "scripts/release.sh"
    candidate = tmp_path / relative
    candidate.parent.mkdir(parents=True)
    candidate.write_text(
        "#!/bin/sh\ndocker push registry.example/backend\n",
        encoding="utf-8",
    )

    errors = policy.validate_repository_file_set(tmp_path, {relative})
    assert (
        "repository.production_control_content: "
        "scripts/release.sh: docker_registry_publish"
    ) in errors


def test_backend_gate_and_schema_verification_remain_allowed() -> None:
    gate = ROOT / "ci/ci_backend_gate.sh"
    schema_root = ROOT / "release/schema-verification"
    assert gate.is_file() and not gate.is_symlink()
    assert schema_root.is_dir() and not schema_root.is_symlink()
    assert policy._production_control_content_errors(
        gate,
        "ci/ci_backend_gate.sh",
    ) == []
    errors = policy.validate_repository_file_set(
        ROOT,
        set(policy.validate_manifest(ROOT)[0]),
    )
    assert not any(
        item.startswith("repository.production_control_") for item in errors
    )


def test_only_exact_backend_publish_controls_are_allowed() -> None:
    expected = {
        "ci/ci_publish_backend_image.sh",
    }
    assert set(policy.PRODUCTION_CONTROL_EXCEPTIONS) == expected
    for relative in expected:
        candidate = ROOT / relative
        assert candidate.is_file() and not candidate.is_symlink()
        assert policy._production_control_content_errors(candidate, relative) == []


@pytest.mark.parametrize(
    "relative",
    [
        "ci/ci_publish_backend_image_copy.sh",
        ".gitea/workflows/backend-publish-copy.yml",
    ],
)
def test_backend_publish_allowance_does_not_expand_to_copy(
    tmp_path: Path,
    relative: str,
) -> None:
    candidate = tmp_path / relative
    candidate.parent.mkdir(parents=True)
    candidate.write_text(
        "#!/bin/sh\ndocker push registry.example/backend\n",
        encoding="utf-8",
    )
    errors = policy.validate_repository_file_set(tmp_path, set())
    assert any(
        item
        == f"repository.production_control_content: {relative}: "
        "docker_registry_publish"
        for item in errors
    )


def test_only_exact_cross_repository_handoff_controls_are_allowed() -> None:
    expected = {
        "ci/ci_create_handoff_pr.py",
    }
    assert set(policy.CROSS_REPOSITORY_WRITE_ALLOWED_PATHS) == expected
    for relative in expected:
        candidate = ROOT / relative
        assert candidate.is_file() and not candidate.is_symlink()
    errors = policy.validate_repository_file_set(
        ROOT,
        set(policy.validate_manifest(ROOT)[0]),
    )
    assert not any(
        item.startswith("repository.cross_repository_write") for item in errors
    )


@pytest.mark.parametrize(
    "source,relative,expected_error",
    [
        (
            ROOT / "ci/ci_create_handoff_pr.py",
            "ci/ci_create_handoff_pr_copy.py",
            "repository.cross_repository_write: ci/ci_create_handoff_pr_copy.py",
        ),
        (
            ROOT / "ci/ci_publish_backend_image.sh",
            "ci/ci_publish_backend_image_copy.sh",
            "repository.production_control_content: "
            "ci/ci_publish_backend_image_copy.sh: docker_registry_publish",
        ),
    ],
)
def test_control_allowance_does_not_expand_to_copy(
    tmp_path: Path,
    source: Path,
    relative: str,
    expected_error: str,
) -> None:
    candidate = tmp_path / relative
    candidate.parent.mkdir(parents=True)
    candidate.write_bytes(source.read_bytes())

    errors = policy.validate_repository_file_set(tmp_path, set())
    assert expected_error in errors


def test_secret_like_name_is_rejected_even_beneath_template_allowlist(
    tmp_path: Path,
) -> None:
    candidate = tmp_path / ".gitea/issue_template/access-token.md"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("# 示例", encoding="utf-8")
    errors = policy.validate_repository_file_set(tmp_path, set())
    assert any(item.startswith("repository.secret_like_path:") for item in errors)


@pytest.mark.parametrize(
    "relative",
    [
        ".env",
        ".env.production",
        "server.key",
        "cert.pem",
        "client.p12",
        "bundle.pfx",
        "id_rsa",
        ".gitea/issue_template/access-token.md",
    ],
)
def test_sensitive_file_matrix_fails_closed(
    tmp_path: Path,
    relative: str,
) -> None:
    candidate = tmp_path / relative
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text("not-a-real-secret\n", encoding="utf-8")
    errors = policy.validate_repository_file_set(tmp_path, set())
    assert any(
        item.startswith("repository.secret_like_path:") and relative in item
        for item in errors
    )


def test_exact_root_env_example_exemption_remains_controlled() -> None:
    tracked, query_errors = policy.list_tracked_paths(ROOT)
    assert query_errors == []
    assert ".env.example" in tracked
    errors = policy.validate_tracked_paths(ROOT)
    assert not any(".env.example" in item for item in errors)


def test_env_example_exemption_does_not_expand_to_other_env_files(
    tmp_path: Path,
) -> None:
    exact = tmp_path / ".env.example"
    exact.write_text("safe example\n", encoding="utf-8")
    assert policy.validate_repository_file_set(
        tmp_path,
        {".env.example"},
    ) == []

    production = tmp_path / ".env.production"
    production.write_text("not-a-real-secret\n", encoding="utf-8")
    errors = policy.validate_repository_file_set(
        tmp_path,
        {".env.example"},
    )
    assert any(
        item == "repository.secret_like_path: .env.production" for item in errors
    )


@pytest.mark.parametrize("control", ["\n", "\t"])
def test_issue_template_control_character_path_fails_closed(
    tmp_path: Path,
    control: str,
) -> None:
    relative = f".gitea/issue_template/bad{control}name.md"
    candidate = tmp_path / relative
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text("# 中文模板\n", encoding="utf-8")
    errors = policy.validate_repository_file_set(tmp_path, set())
    assert errors == [f"repository.unsafe_path: {relative!r}"]


def test_templates_require_exact_sha_evidence_realdb_and_rollback() -> None:
    assert policy.validate_templates(ROOT) == []


def test_makefile_rejects_production_entrypoints(tmp_path: Path) -> None:
    makefile = tmp_path / "Makefile"
    makefile.write_text(
        (ROOT / "Makefile").read_text(encoding="utf-8")
        + "\ndeploy-production:\n\tssh host deploy\n",
        encoding="utf-8",
    )
    errors = policy.validate_makefile(tmp_path)
    assert any(item.startswith("makefile.target.unapproved:") for item in errors)
    assert any(
        item.startswith("makefile.production_capability:") for item in errors
    )


def test_cli_reports_pass() -> None:
    completed = subprocess.run(
        [
            "python3",
            str(POLICY_PATH),
            "--root",
            str(ROOT),
            "--allow-detached-head",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "repository_policy=PASS" in completed.stdout
    assert "source_entries=1502" in completed.stdout
