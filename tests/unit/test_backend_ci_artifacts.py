from __future__ import annotations

import importlib.util
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
SELECTOR = ROOT / "ci/ci_select_backend_changes.sh"
GOVERNANCE_GATE = ROOT / "ci/ci_backend_governance_gate.sh"
BUILD = ROOT / "ci/ci_build_backend_image.sh"
PUBLISH = ROOT / "ci/ci_publish_backend_image.sh"
MANIFEST = ROOT / "ci/backend_release_manifest.py"
CI_WORKFLOW = ROOT / ".gitea/workflows/backend-ci.yml"
CONTRACT_WORKFLOW = ROOT / ".gitea/workflows/backend-contract-handoff.yml"
PUBLISH_WORKFLOW = ROOT / ".gitea/workflows/backend-publish.yml"
WORKFLOW_NAMES = {
    CI_WORKFLOW: "backend-ci",
    PUBLISH_WORKFLOW: "backend-publish",
}
CHECKOUT = (
    "https://git.a-stock.cc/a-stock/actions-checkout"
    "@11bd71901bbe5b1630ceea73d27597364c9af683"
)
REGISTRY = "crpi-m2vxznzfd8t47jx5-vpc.cn-hangzhou.personal.cr.aliyuncs.com"
REPOSITORY = f"{REGISTRY}/a_stock/astockcc_backend"
SHA = "a" * 40
DIGEST = "b" * 64
RUN_KEY = "run-test-1"
MANIFEST_DIR_PREFIX = "a-stock-backend-release-"
RETIRED_HANDOFFS = (
    "docs/FE-HANDOFF-026-contract-snapshot.md",
    "docs/FRONTEND_BACKEND_HANDOFF.md",
)


def _run(
    *args: str | Path,
    cwd: Path = ROOT,
    env: dict[str, str] | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(item) for item in args],
        cwd=cwd,
        env=env,
        input=input_text,
        check=False,
        capture_output=True,
        text=True,
    )


def _git(repo: Path, *args: str) -> str:
    completed = _run("git", *args, cwd=repo)
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def _selector_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "config", "user.name", "Backend CI Test")
    _git(repo, "config", "user.email", "backend-ci@example.invalid")
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "seed")
    return repo, _git(repo, "rev-parse", "HEAD")


def _commit(repo: Path, path: str, body: str) -> str:
    candidate = repo / path
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text(body, encoding="utf-8")
    _git(repo, "add", "--", path)
    _git(repo, "commit", "-q", "-m", path)
    return _git(repo, "rev-parse", "HEAD")


def _selection(
    repo: Path,
    tmp_path: Path,
    event: str,
    base: str,
    head: str,
    *,
    env: dict[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess[str], dict[str, str]]:
    output = tmp_path / f"output-{event}-{len(list(tmp_path.iterdir()))}.txt"
    completed = _run(SELECTOR, event, base, head, output, cwd=repo, env=env)
    values: dict[str, str] = {}
    if output.exists():
        values = dict(
            line.split("=", 1)
            for line in output.read_text(encoding="utf-8").splitlines()
        )
    return completed, values


@pytest.mark.parametrize(
    ("path", "impact"),
    [
        ("docs/guide with 空格.md", "docs"),
        ("docs/说明/指南.md", "docs"),
        ("LICENSE", "docs"),
        ("LICENSE.third-party", "docs"),
        ("NOTICE", "docs"),
        ("README.md", "governance"),
        ("AGENTS.md", "governance"),
        ("agents/COMMON.md", "governance"),
        (".gitea/issue_template/task.md", "governance"),
        (".gitea/pull_request_template.md", "governance"),
        ("docs/CODE-STANDARDS.md", "governance"),
        ("scripts/check_repository_policy.py", "governance"),
        ("tests/unit/test_repository_policy.py", "governance"),
        ("docs/CONTRACT-FINAL.md", "application"),
        ("docs/FRONTEND_BACKEND_HANDOFF.md", "application"),
        ("contracts/contract.md", "application"),
        ("contracts/api-route-manifest.json", "application"),
        ("src/guide.md", "application"),
        (".gitea/workflows/readme.md", "application"),
        (".gitea/issue_template/hook.sh", "application"),
        ("ci/ci_select_backend_changes.sh", "application"),
        ("tests/unit/test_x.py", "application"),
        ("docker/Dockerfile", "application"),
        ("uv.lock", "application"),
        ("Makefile", "application"),
        ("unknown-root.conf", "application"),
    ],
)
def test_selector_uses_the_exact_three_level_matrix(
    tmp_path: Path,
    path: str,
    impact: str,
) -> None:
    repo, base = _selector_repo(tmp_path)
    head = _commit(repo, path, "changed\n")
    completed, values = _selection(repo, tmp_path, "pull_request", base, head)
    assert completed.returncode == 0, completed.stderr
    assert values == {"impact": impact}
    assert completed.stdout == f"backend_impact={impact}\n"


def test_selector_priority_and_manual_dispatch(tmp_path: Path) -> None:
    repo, base = _selector_repo(tmp_path)
    manual, values = _selection(repo, tmp_path, "workflow_dispatch", "", base)
    assert manual.returncode == 0
    assert values == {"impact": "application"}

    _commit(repo, "docs/guide.md", "docs\n")
    governance = _commit(repo, "AGENTS.md", "governance\n")
    selected, values = _selection(
        repo, tmp_path, "pull_request", base, governance
    )
    assert selected.returncode == 0
    assert values == {"impact": "governance"}

    application = _commit(repo, "src/main.py", "application\n")
    selected, values = _selection(
        repo, tmp_path, "pull_request", base, application
    )
    assert selected.returncode == 0
    assert values == {"impact": "application"}


@pytest.mark.parametrize("path", RETIRED_HANDOFFS)
def test_selector_classifies_only_exact_retired_handoff_deletion_as_governance(
    tmp_path: Path,
    path: str,
) -> None:
    repo, _initial = _selector_repo(tmp_path)
    base = _commit(repo, path, "retired handoff\n")
    (repo / path).unlink()
    _git(repo, "add", "-u", "--", path)
    _git(repo, "commit", "-q", "-m", f"delete {path}")
    head = _git(repo, "rev-parse", "HEAD")

    selected, values = _selection(
        repo, tmp_path, "pull_request", base, head
    )
    assert selected.returncode == 0, selected.stderr
    assert values == {"impact": "governance"}


def test_selector_classifies_both_retired_handoff_deletions_as_governance(
    tmp_path: Path,
) -> None:
    repo, _initial = _selector_repo(tmp_path)
    for path in RETIRED_HANDOFFS:
        _commit(repo, path, f"{path}\n")
    base = _git(repo, "rev-parse", "HEAD")
    for path in RETIRED_HANDOFFS:
        (repo / path).unlink()
    _git(repo, "add", "-u", "--", *RETIRED_HANDOFFS)
    _git(repo, "commit", "-q", "-m", "delete retired handoffs")
    head = _git(repo, "rev-parse", "HEAD")

    selected, values = _selection(repo, tmp_path, "push", base, head)
    assert selected.returncode == 0, selected.stderr
    assert values == {"impact": "governance"}


@pytest.mark.parametrize("path", RETIRED_HANDOFFS)
@pytest.mark.parametrize("status", ["A", "M", "R", "C", "T"])
def test_selector_keeps_non_delete_retired_handoff_statuses_application(
    tmp_path: Path,
    path: str,
    status: str,
) -> None:
    repo, initial = _selector_repo(tmp_path)
    base = initial
    if status == "A":
        head = _commit(repo, path, "handoff\n")
    else:
        base = _commit(repo, path, "handoff\n")
        candidate = repo / path
        if status == "M":
            candidate.write_text("modified handoff\n", encoding="utf-8")
            _git(repo, "add", "--", path)
        elif status == "R":
            destination = f"docs/renamed-{Path(path).name}"
            _git(repo, "mv", path, destination)
        elif status == "C":
            destination = f"docs/copied-{Path(path).name}"
            shutil.copyfile(candidate, repo / destination)
            _git(repo, "add", "--", destination)
        else:
            candidate.unlink()
            candidate.symlink_to("../README.md")
            _git(repo, "add", "--", path)
        _git(repo, "commit", "-q", "-m", f"{status} {path}")
        head = _git(repo, "rev-parse", "HEAD")

    name_status = _git(
        repo,
        "diff",
        "--name-status",
        "--find-renames",
        "--find-copies-harder",
        base,
        head,
    )
    assert name_status.startswith(status)
    selected, values = _selection(
        repo, tmp_path, "pull_request", base, head
    )
    assert selected.returncode == 0, selected.stderr
    assert values == {"impact": "application"}


@pytest.mark.parametrize(
    "path",
    [
        "archive/FRONTEND_BACKEND_HANDOFF.md",
        "docs/ANOTHER-HANDOFF.md",
    ],
)
def test_selector_keeps_other_handoff_deletions_application(
    tmp_path: Path,
    path: str,
) -> None:
    repo, _initial = _selector_repo(tmp_path)
    base = _commit(repo, path, "not an exact retired path\n")
    (repo / path).unlink()
    _git(repo, "add", "-u", "--", path)
    _git(repo, "commit", "-q", "-m", f"delete {path}")
    head = _git(repo, "rev-parse", "HEAD")

    selected, values = _selection(repo, tmp_path, "push", base, head)
    assert selected.returncode == 0, selected.stderr
    assert values == {"impact": "application"}


@pytest.mark.parametrize("operation", ["modify", "delete"])
def test_selector_keeps_contract_final_changes_application(
    tmp_path: Path,
    operation: str,
) -> None:
    repo, _initial = _selector_repo(tmp_path)
    path = "docs/CONTRACT-FINAL.md"
    base = _commit(repo, path, "contract\n")
    if operation == "modify":
        (repo / path).write_text("modified contract\n", encoding="utf-8")
        _git(repo, "add", "--", path)
    else:
        (repo / path).unlink()
        _git(repo, "add", "-u", "--", path)
    _git(repo, "commit", "-q", "-m", f"{operation} contract")
    head = _git(repo, "rev-parse", "HEAD")

    selected, values = _selection(repo, tmp_path, "push", base, head)
    assert selected.returncode == 0, selected.stderr
    assert values == {"impact": "application"}


def test_selector_application_dominates_retired_handoff_deletion(
    tmp_path: Path,
) -> None:
    repo, _initial = _selector_repo(tmp_path)
    retired = RETIRED_HANDOFFS[0]
    base = _commit(repo, retired, "retired\n")
    (repo / retired).unlink()
    (repo / "src").mkdir()
    (repo / "src/main.py").write_text("changed = True\n", encoding="utf-8")
    _git(repo, "add", "-A", "--", retired, "src/main.py")
    _git(repo, "commit", "-q", "-m", "mixed application change")
    head = _git(repo, "rev-parse", "HEAD")

    selected, values = _selection(repo, tmp_path, "push", base, head)
    assert selected.returncode == 0, selected.stderr
    assert values == {"impact": "application"}


def test_selector_change_itself_remains_application(tmp_path: Path) -> None:
    repo, _initial = _selector_repo(tmp_path)
    path = "ci/ci_select_backend_changes.sh"
    base = _commit(repo, path, "#!/bin/sh\n")
    head = _commit(repo, path, "#!/bin/sh\nexit 0\n")

    selected, values = _selection(repo, tmp_path, "push", base, head)
    assert selected.returncode == 0, selected.stderr
    assert values == {"impact": "application"}


def test_selector_covers_add_modify_delete_and_both_rename_paths(
    tmp_path: Path,
) -> None:
    repo, _initial = _selector_repo(tmp_path)
    added = _commit(repo, "docs/guide.md", "first\n")
    modified = _commit(repo, "docs/guide.md", "second\n")
    selected, values = _selection(
        repo, tmp_path, "pull_request", added, modified
    )
    assert selected.returncode == 0
    assert values == {"impact": "docs"}

    (repo / "docs/guide.md").unlink()
    _git(repo, "add", "-u", "--", "docs/guide.md")
    _git(repo, "commit", "-q", "-m", "delete docs")
    deleted = _git(repo, "rev-parse", "HEAD")
    selected, values = _selection(
        repo, tmp_path, "pull_request", modified, deleted
    )
    assert selected.returncode == 0
    assert values == {"impact": "docs"}

    source = _commit(repo, "docs/rename.md", "same content\n")
    (repo / "src").mkdir(exist_ok=True)
    _git(repo, "mv", "docs/rename.md", "src/rename.md")
    _git(repo, "commit", "-q", "-m", "rename into application")
    renamed = _git(repo, "rev-parse", "HEAD")
    selected, values = _selection(
        repo, tmp_path, "pull_request", source, renamed
    )
    assert selected.returncode == 0
    assert values == {"impact": "application"}


def test_selector_treats_type_change_as_application_in_mixed_docs_range(
    tmp_path: Path,
) -> None:
    repo, _initial = _selector_repo(tmp_path)
    _commit(repo, "docs/guide.md", "before\n")
    base = _commit(repo, "src/main.py", "main-target.py")
    (repo / "docs/guide.md").write_text("after\n", encoding="utf-8")
    (repo / "src/main.py").unlink()
    (repo / "src/main.py").symlink_to("main-target.py")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs plus application type change")
    head = _git(repo, "rev-parse", "HEAD")

    name_status = _git(repo, "diff", "--name-status", base, head)
    assert "M\tdocs/guide.md" in name_status
    assert "T\tsrc/main.py" in name_status
    selected, values = _selection(
        repo, tmp_path, "pull_request", base, head
    )
    assert selected.returncode == 0, selected.stderr
    assert values == {"impact": "application"}


def test_selector_rejects_control_character_path(tmp_path: Path) -> None:
    repo, base = _selector_repo(tmp_path)
    head = _commit(repo, "docs/bad\nname.md", "unsafe\n")
    completed, values = _selection(
        repo, tmp_path, "pull_request", base, head
    )
    assert completed.returncode != 0
    assert values == {}


@pytest.mark.parametrize(
    "case",
    [
        "unsupported-event",
        "bad-head",
        "bad-base",
        "missing-head",
        "missing-base",
        "empty-range",
        "zero-before",
        "non-ancestor",
    ],
)
def test_selector_rejects_invalid_identity(
    tmp_path: Path,
    case: str,
) -> None:
    repo, initial = _selector_repo(tmp_path)
    head = _commit(repo, "src/main.py", "application\n")
    event = "pull_request"
    base = initial
    if case == "unsupported-event":
        event = "schedule"
    elif case == "bad-head":
        head = "bad"
    elif case == "bad-base":
        base = "bad"
    elif case == "missing-head":
        head = "a" * 40
    elif case == "missing-base":
        base = "b" * 40
    elif case == "empty-range":
        base = head
    elif case == "zero-before":
        event = "push"
        base = "0" * 40
    elif case == "non-ancestor":
        original_head = head
        _git(repo, "switch", "-q", "-c", "side", initial)
        base = _commit(repo, "docs/side.md", "side\n")
        head = original_head
    completed, values = _selection(repo, tmp_path, event, base, head)
    assert completed.returncode != 0
    assert values == {}


def test_selector_preserves_git_diff_failure_status(tmp_path: Path) -> None:
    repo, base = _selector_repo(tmp_path)
    head = _commit(repo, "src/main.py", "application\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_git = bin_dir / "git"
    fake_git.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = diff ]; then exit 73; fi\n'
        'exec "$REAL_GIT" "$@"\n',
        encoding="utf-8",
    )
    fake_git.chmod(0o755)
    env = os.environ.copy()
    real_git = shutil.which("git")
    assert real_git is not None
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "REAL_GIT": real_git,
        }
    )
    completed, values = _selection(
        repo,
        tmp_path,
        "pull_request",
        base,
        head,
        env=env,
    )
    assert completed.returncode != 0
    assert "diff query failed" in completed.stderr
    assert values == {}


def test_selector_rejects_docs_mixed_with_unknown_git_status(
    tmp_path: Path,
) -> None:
    repo, base = _selector_repo(tmp_path)
    head = _commit(repo, "docs/guide.md", "docs\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_git = bin_dir / "git"
    fake_git.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = diff ]; then\n'
        '  for arg in "$@"; do\n'
        '    case "$arg" in\n'
        "      --diff-filter*)\n"
        '        echo "selector must not pre-filter Git statuses" >&2\n'
        "        exit 74\n"
        "        ;;\n"
        "    esac\n"
        "  done\n"
        "  printf 'M\\000docs/guide.md\\000Z\\000docs/unknown.md\\000'\n"
        "  exit 0\n"
        "fi\n"
        'exec "$REAL_GIT" "$@"\n',
        encoding="utf-8",
    )
    fake_git.chmod(0o755)
    env = os.environ.copy()
    real_git = shutil.which("git")
    assert real_git is not None
    env.update({"PATH": f"{bin_dir}:{env['PATH']}", "REAL_GIT": real_git})

    completed, values = _selection(
        repo,
        tmp_path,
        "pull_request",
        base,
        head,
        env=env,
    )
    assert completed.returncode != 0
    assert "unsupported status" in completed.stderr
    assert values == {}


def _load_manifest_module():
    spec = importlib.util.spec_from_file_location("backend_release_manifest", MANIFEST)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_release_manifest_is_exact_deterministic_and_current(tmp_path: Path) -> None:
    module = _load_manifest_module()
    controlled = tmp_path / "controlled"
    controlled.mkdir(mode=0o700)
    target = controlled / "backend-release.json"
    image = f"{REPOSITORY}@sha256:{DIGEST}"
    head = module.current_alembic_head(ROOT)
    assert head == "20260725_115"

    module.write_manifest(
        target,
        output_root=controlled,
        image=image,
        revision=SHA,
        repo_root=ROOT,
    )
    first = target.read_bytes()
    module.write_manifest(
        target,
        output_root=controlled,
        image=image,
        revision=SHA,
        repo_root=ROOT,
    )
    assert target.read_bytes() == first
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert json.loads(first) == {
        "schema_version": 1,
        "component": "backend",
        "repository": "a-stock-backend",
        "image": image,
        "architecture": "amd64",
        "revision": SHA,
        "alembic_head": head,
    }


@pytest.mark.parametrize(
    "mutation",
    [
        {"unknown": "field"},
        {"component": "web"},
        {"repository": "a-stock"},
        {"architecture": "arm64"},
        {"revision": "short"},
        {"alembic_head": ""},
        {"image": f"{REPOSITORY}:latest@sha256:{DIGEST}"},
        {"image": f"docker.io/a-stock/backend@sha256:{DIGEST}"},
    ],
)
def test_release_manifest_rejects_wrong_or_unknown_identity(
    mutation: dict[str, object],
) -> None:
    module = _load_manifest_module()
    document: dict[str, object] = {
        "schema_version": 1,
        "component": "backend",
        "repository": "a-stock-backend",
        "image": f"{REPOSITORY}@sha256:{DIGEST}",
        "architecture": "amd64",
        "revision": SHA,
        "alembic_head": "20260725_115",
    }
    document.update(mutation)
    with pytest.raises(SystemExit):
        module.validate_document(document)


def test_release_manifest_rejects_symlink_and_multiple_heads(tmp_path: Path) -> None:
    module = _load_manifest_module()
    controlled = tmp_path / "controlled"
    controlled.mkdir(mode=0o700)
    real = controlled / "real.json"
    real.write_text("{}\n", encoding="utf-8")
    link = controlled / "link.json"
    link.symlink_to(real)
    with pytest.raises(SystemExit):
        module.load_and_validate(link, controlled, repo_root=ROOT)

    repo = tmp_path / "multi-head"
    versions = repo / "alembic/versions"
    versions.mkdir(parents=True)
    (versions / "one.py").write_text(
        'revision = "one"\ndown_revision = None\n',
        encoding="utf-8",
    )
    (versions / "two.py").write_text(
        'revision = "two"\ndown_revision = None\n',
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        module.current_alembic_head(repo)


def test_release_manifest_output_root_rejects_escape_symlink_and_permissions(
    tmp_path: Path,
) -> None:
    module = _load_manifest_module()
    controlled = tmp_path / "controlled"
    controlled.mkdir(mode=0o700)
    safe_target = controlled / "backend-release.json"

    module.validate_target(safe_target, controlled, repo_root=ROOT)
    for root, target in (
        (Path("relative"), Path("relative/manifest.json")),
        (controlled, controlled),
        (controlled, Path("/private/etc/passwd")),
        (ROOT, ROOT / "backend-release.json"),
    ):
        with pytest.raises(SystemExit):
            module.validate_target(target, root, repo_root=ROOT)

    real_root = tmp_path / "real-root"
    real_root.mkdir(mode=0o700)
    symlink_root = tmp_path / "symlink-root"
    symlink_root.symlink_to(real_root, target_is_directory=True)
    with pytest.raises(SystemExit):
        module.validate_target(
            symlink_root / "manifest.json",
            symlink_root,
            repo_root=ROOT,
        )

    for mode in (0o755, 0o777):
        unsafe_root = tmp_path / f"unsafe-root-{mode:o}"
        unsafe_root.mkdir(mode=mode)
        unsafe_root.chmod(mode)
        with pytest.raises(SystemExit):
            module.validate_target(
                unsafe_root / "manifest.json",
                unsafe_root,
                repo_root=ROOT,
            )


def _assert_workflow_name(source: str, expected: str) -> dict[str, object]:
    payload = yaml.safe_load(source)
    assert isinstance(payload, dict)
    assert payload.get("name") == expected
    return payload


def _workflow_payload(path: Path) -> dict[str, object]:
    return _assert_workflow_name(
        path.read_text(encoding="utf-8"),
        WORKFLOW_NAMES[path],
    )


def _workflow_jobs(path: Path) -> dict[str, object]:
    payload = _workflow_payload(path)
    jobs = payload.get("jobs")
    assert isinstance(jobs, dict)
    return jobs


def _job_source(job: object) -> str:
    return json.dumps(job, ensure_ascii=False, sort_keys=True)


def test_workflow_context_names_are_exact_and_stable() -> None:
    assert _workflow_payload(CI_WORKFLOW)["name"] == "backend-ci"
    assert _workflow_payload(PUBLISH_WORKFLOW)["name"] == "backend-publish"


@pytest.mark.parametrize(
    ("path", "invalid_name"),
    [
        (CI_WORKFLOW, "A-stock backend untrusted CI"),
        (PUBLISH_WORKFLOW, "A-stock backend VPC ACR publish"),
        (CI_WORKFLOW, "Backend-ci"),
        (PUBLISH_WORKFLOW, "BACKEND-PUBLISH"),
        (CI_WORKFLOW, " backend-ci"),
        (CI_WORKFLOW, "backend-ci "),
        (PUBLISH_WORKFLOW, " backend-publish "),
        (CI_WORKFLOW, ""),
        (PUBLISH_WORKFLOW, ""),
        (CI_WORKFLOW, "backend workflow"),
        (PUBLISH_WORKFLOW, "publish backend image"),
        (CI_WORKFLOW, "backend-publish"),
        (PUBLISH_WORKFLOW, "backend-ci"),
    ],
)
def test_workflow_context_name_policy_rejects_every_noncanonical_value(
    path: Path,
    invalid_name: str,
) -> None:
    expected = WORKFLOW_NAMES[path]
    source = path.read_text(encoding="utf-8")
    mutated = re.sub(
        r"(?m)^name:[^\n]*$",
        f"name: {json.dumps(invalid_name)}",
        source,
        count=1,
    )
    with pytest.raises(AssertionError):
        _assert_workflow_name(mutated, expected)


@pytest.mark.parametrize("path", [CI_WORKFLOW, PUBLISH_WORKFLOW])
def test_workflow_context_name_policy_rejects_missing_root_name(
    path: Path,
) -> None:
    source = path.read_text(encoding="utf-8")
    mutated, replacements = re.subn(
        r"(?m)^name:[^\n]*\n",
        "",
        source,
        count=1,
    )
    assert replacements == 1
    with pytest.raises(AssertionError):
        _assert_workflow_name(mutated, WORKFLOW_NAMES[path])


def test_workflows_share_selector_and_split_three_trust_boundaries() -> None:
    ci = CI_WORKFLOW.read_text(encoding="utf-8")
    publish = PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    ci_jobs = _workflow_jobs(CI_WORKFLOW)
    publish_jobs = _workflow_jobs(PUBLISH_WORKFLOW)
    for text, jobs, application_name in (
        (ci, ci_jobs, "backend"),
        (publish, publish_jobs, "publish"),
    ):
        assert text.count(f"uses: {CHECKOUT}") == 4
        assert text.count("persist-credentials: false") == 4
        assert text.count("ci/ci_select_backend_changes.sh") == 1
        assert "outputs:\n      impact:" in text
        assert "runs-on: a-stock-ci" in text
        assert "web/" not in text
        assert not re.search(r"\b(?:ssh|scp|rsync|kubectl)\b", text)
        assert "compose.production" not in text
        assert "group: backend-image-${{ gitea.sha }}" in text
        assert "cancel-in-progress: false" in text
        assert "ASTOCK_CI_RUN_KEY: run-${{ gitea.run_id }}-${{ gitea.run_attempt }}" in text
        assert set(jobs) == {
            "changes",
            "docs",
            "governance",
            application_name,
            "backend-required",
        }
        assert (
            jobs["docs"]["if"]
            == "${{ needs.changes.outputs.impact == 'docs' }}"
        )
        assert (
            jobs["governance"]["if"]
            == "${{ needs.changes.outputs.impact == 'governance' }}"
        )
        assert (
            jobs[application_name]["if"]
            == "${{ needs.changes.outputs.impact == 'application' }}"
        )
        assert jobs["backend-required"]["if"] == "${{ always() }}"

        docs_source = _job_source(jobs["docs"])
        governance_source = _job_source(jobs["governance"])
        application_source = _job_source(jobs[application_name])
        for source in (docs_source, governance_source):
            assert "ci_backend_governance_gate.sh" in source
            for forbidden in (
                "docker",
                "ASTOCK_ACR",
                "backend_release_manifest",
                "backend_handoff_manifest",
                "ci_create_handoff_pr",
            ):
                assert forbidden not in source
        assert "docker buildx version" in application_source
        assert "ci_backend_gate.sh" in application_source
        assert "ci_backend_governance_gate.sh" not in application_source

    assert "pull_request:" in ci
    assert "push:" not in ci
    assert "secrets." not in ci
    assert "ci_publish_backend_image" not in ci
    assert not re.search(r"\bdocker\s+(?:login|push)\b", ci)
    assert "push:" in publish
    assert "pull_request:" not in publish
    assert set(re.findall(r"secrets\.([A-Z0-9_]+)", publish)) == {
        "ASTOCK_ACR_PUSH_USERNAME",
        "ASTOCK_ACR_PUSH_PASSWORD",
        "ASTOCK_BACKEND_RELEASE_BOT_TOKEN",
    }
    assert "refs/heads/master" in publish
    assert "needs.changes.outputs.impact == 'application'" in publish
    assert "backend_release_manifest.py validate" in publish
    assert "backend_handoff_manifest.py write" in publish
    assert "backend_handoff_manifest.py validate" in publish
    assert "ci_create_handoff_pr.py deploy" in publish
    assert 'acr_username="$ASTOCK_ACR_PUSH_USERNAME"' in publish
    assert 'acr_password="$ASTOCK_ACR_PUSH_PASSWORD"' in publish
    assert "unset ASTOCK_ACR_PUSH_USERNAME ASTOCK_ACR_PUSH_PASSWORD" in publish
    assert "unset acr_username acr_password" in publish
    assert (
        'manifest_root="$RUNNER_TEMP/a-stock-backend-release-$ASTOCK_CI_RUN_KEY"'
        in publish
    )
    assert 'manifest="$manifest_root/backend-release.json"' in publish
    assert 'mkdir -m 0700 -- "$manifest_root"' in publish
    assert 'rm -rf -- "$manifest_root"' in publish
    assert 'rm -rf -- "$RUNNER_TEMP"' not in publish
    assert 'rm -f "$RUNNER_TEMP/backend-release.json"' not in publish
    assert publish.index("unset ASTOCK_ACR_PUSH_USERNAME") < publish.index(
        "ci/ci_publish_backend_image.sh"
    )
    assert publish.index("unset acr_username acr_password") < publish.index(
        "backend_release_manifest.py validate"
    )


@pytest.mark.parametrize(
    ("impact", "docs", "governance", "application"),
    [
        ("docs", "success", "skipped", "skipped"),
        ("governance", "skipped", "success", "skipped"),
        ("application", "skipped", "skipped", "success"),
    ],
)
def test_backend_required_accepts_only_the_selected_success(
    impact: str,
    docs: str,
    governance: str,
    application: str,
) -> None:
    ci_jobs = _workflow_jobs(CI_WORKFLOW)
    publish_jobs = _workflow_jobs(PUBLISH_WORKFLOW)
    ci_script = ci_jobs["backend-required"]["steps"][0]["run"]
    publish_script = publish_jobs["backend-required"]["steps"][0]["run"]
    assert ci_script == publish_script
    env = os.environ.copy()
    env.update(
        {
            "IMPACT": impact,
            "CHANGES_RESULT": "success",
            "DOCS_RESULT": docs,
            "GOVERNANCE_RESULT": governance,
            "APPLICATION_RESULT": application,
        }
    )
    completed = _run("bash", "-euo", "pipefail", "-c", ci_script, env=env)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == f"backend_required=PASS impact={impact}\n"


@pytest.mark.parametrize(
    ("impact", "changes", "docs", "governance", "application"),
    [
        ("docs", "failure", "success", "skipped", "skipped"),
        ("docs", "cancelled", "success", "skipped", "skipped"),
        ("docs", "pending", "success", "skipped", "skipped"),
        ("docs", "", "success", "skipped", "skipped"),
        ("docs", "success", "failure", "skipped", "skipped"),
        ("docs", "success", "cancelled", "skipped", "skipped"),
        ("docs", "success", "pending", "skipped", "skipped"),
        ("docs", "success", "", "skipped", "skipped"),
        ("governance", "success", "skipped", "skipped", "skipped"),
        ("application", "success", "skipped", "skipped", "failure"),
        ("application", "success", "skipped", "skipped", "cancelled"),
        ("application", "success", "skipped", "skipped", "pending"),
        ("application", "success", "skipped", "skipped", ""),
        ("unknown", "success", "skipped", "skipped", "success"),
        ("", "success", "skipped", "skipped", "success"),
    ],
)
def test_backend_required_fails_closed_for_every_non_success_or_missing_state(
    impact: str,
    changes: str,
    docs: str,
    governance: str,
    application: str,
) -> None:
    jobs = _workflow_jobs(CI_WORKFLOW)
    script = jobs["backend-required"]["steps"][0]["run"]
    env = os.environ.copy()
    env.update(
        {
            "IMPACT": impact,
            "CHANGES_RESULT": changes,
            "DOCS_RESULT": docs,
            "GOVERNANCE_RESULT": governance,
            "APPLICATION_RESULT": application,
        }
    )
    completed = _run("bash", "-euo", "pipefail", "-c", script, env=env)
    assert completed.returncode != 0


@pytest.mark.parametrize("mode", ["docs", "governance"])
def test_non_application_gates_make_zero_publish_or_network_calls(
    tmp_path: Path,
    mode: str,
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "forbidden.log"
    python3 = bin_dir / "python3"
    python3.write_text(
        "#!/bin/sh\n"
        'exec "$TEST_PYTHON" "$@"\n',
        encoding="utf-8",
    )
    python3.chmod(0o755)
    for name in ("docker", "curl", "a-stock-pr"):
        command = bin_dir / name
        command.write_text(
            "#!/bin/sh\n"
            'printf "%s\\n" "$0 $*" >>"$FORBIDDEN_LOG"\n'
            "exit 97\n",
            encoding="utf-8",
        )
        command.chmod(0o755)
    head = _git(ROOT, "rev-parse", "HEAD")
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "TEST_PYTHON": sys.executable,
            "FORBIDDEN_LOG": str(log),
        }
    )
    completed = _run(
        GOVERNANCE_GATE,
        mode,
        head,
        head,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    assert not log.exists()


def _isolated_governance_repo(
    tmp_path: Path,
    *,
    policy_test: str,
) -> tuple[Path, str, dict[str, str], Path, Path]:
    repo = tmp_path / "governance-repo"
    repo.mkdir()
    gate = repo / "ci/ci_backend_governance_gate.sh"
    gate.parent.mkdir()
    shutil.copy2(GOVERNANCE_GATE, gate)

    policy = repo / "scripts/check_repository_policy.py"
    policy.parent.mkdir()
    policy.write_text(
        "from pathlib import Path\n"
        "import os\n"
        "Path(os.environ['POLICY_SCRIPT_MARKER']).write_text(\n"
        "    'executed\\n', encoding='utf-8'\n"
        ")\n",
        encoding="utf-8",
    )
    test_path = repo / "tests/unit/test_repository_policy.py"
    test_path.parent.mkdir(parents=True)
    test_path.write_text(policy_test, encoding="utf-8")

    hostile = "import pydantic\nraise RuntimeError('hostile conftest loaded')\n"
    (repo / "conftest.py").write_text(hostile, encoding="utf-8")
    (repo / "tests/conftest.py").write_text(hostile, encoding="utf-8")
    (repo / "tests/unit/conftest.py").write_text(hostile, encoding="utf-8")

    blocker = tmp_path / "pythonpath"
    blocker.mkdir()
    (blocker / "sitecustomize.py").write_text(
        "import builtins\n"
        "import os\n"
        "from pathlib import Path\n"
        "_original_import = builtins.__import__\n"
        "def _blocked_import(name, *args, **kwargs):\n"
        "    if name == 'pydantic' or name.startswith('pydantic.'):\n"
        "        Path(os.environ['PYDANTIC_IMPORT_MARKER']).write_text(\n"
        "            name, encoding='utf-8'\n"
        "        )\n"
        "        raise ModuleNotFoundError(\"No module named 'pydantic'\")\n"
        "    return _original_import(name, *args, **kwargs)\n"
        "builtins.__import__ = _blocked_import\n",
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    python3 = bin_dir / "python3"
    python3.write_text(
        "#!/bin/sh\n"
        'exec "$TEST_PYTHON" "$@"\n',
        encoding="utf-8",
    )
    python3.chmod(0o755)

    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "config", "user.name", "Governance Gate Test")
    _git(repo, "config", "user.email", "governance@example.invalid")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "governance fixture")
    head = _git(repo, "rev-parse", "HEAD")

    test_marker = tmp_path / "policy-test.marker"
    policy_marker = tmp_path / "policy-script.marker"
    import_marker = tmp_path / "pydantic-import.marker"
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "PYTHONPATH": str(blocker),
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "TEST_PYTHON": sys.executable,
            "POLICY_TEST_MARKER": str(test_marker),
            "POLICY_SCRIPT_MARKER": str(policy_marker),
            "PYDANTIC_IMPORT_MARKER": str(import_marker),
        }
    )
    return repo, head, env, test_marker, policy_marker


def test_governance_gate_runs_policy_without_pydantic_or_conftests(
    tmp_path: Path,
) -> None:
    repo, head, env, test_marker, policy_marker = _isolated_governance_repo(
        tmp_path,
        policy_test=(
            "from pathlib import Path\n"
            "import os\n"
            "def test_repository_policy_was_collected():\n"
            "    Path(os.environ['POLICY_TEST_MARKER']).write_text(\n"
            "        'executed\\n', encoding='utf-8'\n"
            "    )\n"
        ),
    )
    missing = _run(
        "python3",
        "-c",
        "import pydantic",
        cwd=repo,
        env=env,
    )
    assert missing.returncode != 0
    import_marker = tmp_path / "pydantic-import.marker"
    assert import_marker.exists()
    import_marker.unlink()

    completed = _run(
        repo / "ci/ci_backend_governance_gate.sh",
        "governance",
        head,
        head,
        cwd=repo,
        env=env,
    )
    assert completed.returncode == 0, completed.stderr
    assert "1 passed" in completed.stdout
    assert "backend_governance_gate=PASS" in completed.stdout
    assert test_marker.read_text(encoding="utf-8") == "executed\n"
    assert policy_marker.read_text(encoding="utf-8") == "executed\n"
    assert not import_marker.exists()


@pytest.mark.parametrize(
    ("policy_test", "expected"),
    [
        ("def test_repository_policy_failure():\n    assert False\n", "1 failed"),
        ('"""No tests are defined."""\n', "no tests ran"),
    ],
)
def test_governance_gate_fails_for_policy_failure_or_zero_collection(
    tmp_path: Path,
    policy_test: str,
    expected: str,
) -> None:
    repo, head, env, test_marker, policy_marker = _isolated_governance_repo(
        tmp_path,
        policy_test=policy_test,
    )
    completed = _run(
        repo / "ci/ci_backend_governance_gate.sh",
        "governance",
        head,
        head,
        cwd=repo,
        env=env,
    )
    assert completed.returncode != 0
    assert expected in completed.stdout
    assert not test_marker.exists()
    assert policy_marker.read_text(encoding="utf-8") == "executed\n"


def test_governance_conftest_isolation_does_not_weaken_application_gate() -> None:
    governance = GOVERNANCE_GATE.read_text(encoding="utf-8")
    application = (ROOT / "ci/ci_backend_gate.sh").read_text(encoding="utf-8")
    assert (
        "python3 -m pytest -q --noconftest "
        "tests/unit/test_repository_policy.py" in governance
    )
    assert "python -m pytest -m unit -q -p no:cacheprovider" in application
    assert "--noconftest" not in application


def test_docs_gate_rejects_live_unsafe_paths_and_file_types(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", "--shared", str(ROOT), str(repo))
    shutil.copy2(GOVERNANCE_GATE, repo / "ci/ci_backend_governance_gate.sh")
    head = _git(repo, "rev-parse", "HEAD")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    python3 = bin_dir / "python3"
    python3.write_text(
        "#!/bin/sh\n"
        'exec "$TEST_PYTHON" "$@"\n',
        encoding="utf-8",
    )
    python3.chmod(0o755)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "TEST_PYTHON": sys.executable,
        }
    )

    docs_link = repo / "docs/review-link.md"
    docs_link.symlink_to("../README.md")
    completed = _run(
        repo / "ci/ci_backend_governance_gate.sh",
        "docs",
        head,
        head,
        cwd=repo,
        env=env,
    )
    assert completed.returncode != 0
    assert "repository.file_type" in completed.stdout
    docs_link.unlink()

    license_path = repo / "LICENSE"
    license_path.symlink_to("README.md")
    completed = _run(
        repo / "ci/ci_backend_governance_gate.sh",
        "docs",
        head,
        head,
        cwd=repo,
        env=env,
    )
    assert completed.returncode != 0
    assert "repository.file_type" in completed.stdout
    license_path.unlink()

    fifo_path = repo / "docs/review-pipe.md"
    os.mkfifo(fifo_path)
    completed = _run(
        repo / "ci/ci_backend_governance_gate.sh",
        "docs",
        head,
        head,
        cwd=repo,
        env=env,
    )
    assert completed.returncode != 0
    assert "repository.file_type" in completed.stdout
    fifo_path.unlink()

    dangerous_path = repo / "docs/logs/review.md"
    dangerous_path.parent.mkdir()
    dangerous_path.write_text("unsafe location\n", encoding="utf-8")
    completed = _run(
        repo / "ci/ci_backend_governance_gate.sh",
        "docs",
        head,
        head,
        cwd=repo,
        env=env,
    )
    assert completed.returncode != 0
    assert "repository.dangerous_path" in completed.stdout


def test_docs_gate_wires_live_repository_file_safety() -> None:
    source = GOVERNANCE_GATE.read_text(encoding="utf-8")
    assert "policy.validate_repository_file_set(root, targets)" in source


def test_scripts_pin_backend_registry_platform_and_offline_inputs() -> None:
    build = BUILD.read_text(encoding="utf-8")
    publish = PUBLISH.read_text(encoding="utf-8")
    gate = (ROOT / "ci/ci_backend_gate.sh").read_text(encoding="utf-8")
    assert "--platform \"linux/$expected_architecture\"" in build
    assert "--file docker/Dockerfile" in build
    assert "--target ci-test" in build
    assert "--pull" not in build
    assert "ASTOCK_UV_OFFLINE=1" in build
    assert "6d57d5e86a526e33f85a12cbb9a4e078c56aa3de9c2057981771916968863810" in build
    assert "ci/ci_verify_uv_cache.sh" in build
    assert "deploy/" not in gate
    assert REGISTRY in publish
    assert 'repository="$registry/a_stock/astockcc_backend"' in publish
    assert ":latest" not in publish
    assert "ASTOCK_ACR_PUSH_USERNAME" in publish
    assert publish.count("ASTOCK_ACR_PUSH_PASSWORD") == 1
    assert "--password-stdin" in publish
    assert "DOCKER_CONFIG" in publish
    credential_capture = publish.index('acr_username="${ASTOCK_ACR_PUSH_USERNAME:-}"')
    credential_unset = publish.index(
        "unset ASTOCK_ACR_PUSH_USERNAME ASTOCK_ACR_PUSH_PASSWORD"
    )
    first_child = min(publish.index("python3 "), publish.index("docker image inspect"))
    assert credential_capture < credential_unset < first_child
    assert (
        'expected_manifest_root="$RUNNER_TEMP/'
        'a-stock-backend-release-$resource_key"' in publish
    )
    assert '"$manifest_root" != "$expected_manifest_root"' in publish
    assert "ASTOCK_CI_RUN_KEY" in build
    assert "ASTOCK_CI_RUN_KEY" in gate
    assert "ASTOCK_CI_RUN_KEY" in publish


def _fake_docker(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    script = bin_dir / "docker"
    script.write_text(
        """#!/usr/bin/env python3
import os
from pathlib import Path
import sys

args = sys.argv[1:]
if any(
    name in os.environ
    for name in ("ASTOCK_ACR_PUSH_USERNAME", "ASTOCK_ACR_PUSH_PASSWORD")
):
    print("credential-env-leak", file=sys.stderr)
    raise SystemExit(97)
log = Path(os.environ["FAKE_DOCKER_LOG"])
with log.open("a", encoding="utf-8") as handle:
    handle.write(" ".join(args) + "\\n")
release = os.environ.get("FAKE_RELEASE", "a" * 40)
run_key = os.environ.get("ASTOCK_CI_RUN_KEY", "")
repo = os.environ.get("FAKE_REPOSITORY", "")
digest = os.environ.get("FAKE_DIGEST", "b" * 64)
source = f"https://git.a-stock.cc/a-stock/a-stock-backend/commit/{release}"
fmt = args[args.index("--format") + 1] if "--format" in args else ""
image = args[2] if len(args) > 2 and args[:2] == ["image", "inspect"] else ""
if args[:2] == ["manifest", "inspect"]:
    if os.environ.get("FAKE_REMOTE_EXISTS") == "1":
        raise SystemExit(0)
    print("manifest unknown", file=sys.stderr)
    raise SystemExit(1)
if args and args[0] == "login":
    if not sys.stdin.read():
        raise SystemExit(1)
    raise SystemExit(0)
if args[:2] == ["image", "inspect"]:
    if fmt == "{{.Architecture}}":
        print("amd64")
    elif fmt == "{{.Os}}":
        print("linux")
    elif "revision" in fmt:
        print(release)
    elif "source" in fmt:
        print(source)
    elif "RepoDigests" in fmt:
        print(f"{repo}@sha256:{digest}")
    elif "json .Architecture" in fmt:
        marker = "remote" if os.environ.get("FAKE_CONFLICT") == "1" and image != f"astock-ci-backend:{release}-{run_key}" else "same"
        print(f'"amd64"|"linux"|{{"marker":"{marker}"}}|{{}}')
    raise SystemExit(0)
raise SystemExit(0)
""",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return bin_dir, log


def _install_hostile_python(bin_dir: Path, log: Path) -> None:
    wrapper = bin_dir / "python3"
    wrapper.write_text(
        f"""#!/bin/sh
if env | grep -Eq '^ASTOCK_ACR_PUSH_(USERNAME|PASSWORD)='; then
  echo credential-env-leak >&2
  exit 97
fi
printf 'python_env=clean\\n' >>'{log}'
exec '{os.sys.executable}' "$@"
""",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)


def _manifest_root(tmp_path: Path, *, run_key: str = RUN_KEY) -> Path:
    return tmp_path / f"{MANIFEST_DIR_PREFIX}{run_key}"


def _publish_env(
    tmp_path: Path,
    *,
    create_manifest_root: bool = True,
) -> tuple[dict[str, str], Path]:
    bin_dir, log = _fake_docker(tmp_path)
    if create_manifest_root:
        _manifest_root(tmp_path).mkdir(mode=0o700)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "FAKE_DOCKER_LOG": str(log),
            "FAKE_RELEASE": SHA,
            "FAKE_REPOSITORY": REPOSITORY,
            "FAKE_DIGEST": DIGEST,
            "ASTOCK_ACR_PUSH_USERNAME": "backend-publisher",
            "ASTOCK_CI_RUN_KEY": RUN_KEY,
            "RUNNER_TEMP": str(tmp_path),
        }
    )
    return env, log


@pytest.mark.parametrize(
    ("event", "ref"),
    [("pull_request", "refs/heads/master"), ("push", "refs/heads/topic")],
)
def test_publish_rejects_untrusted_identity_before_docker(
    tmp_path: Path,
    event: str,
    ref: str,
) -> None:
    env, log = _publish_env(tmp_path)
    manifest_root = _manifest_root(tmp_path)
    manifest = manifest_root / "manifest.json"
    completed = _run(
        PUBLISH,
        SHA,
        event,
        ref,
        manifest_root,
        manifest,
        env=env,
        input_text="secret",
    )
    assert completed.returncode != 0
    assert not log.exists()


@pytest.mark.parametrize(
    ("remote_exists", "push_count"),
    [("0", 1), ("1", 0)],
)
def test_publish_is_immutable_and_existing_identity_is_idempotent(
    tmp_path: Path,
    remote_exists: str,
    push_count: int,
) -> None:
    env, log = _publish_env(tmp_path)
    env["FAKE_REMOTE_EXISTS"] = remote_exists
    manifest_root = _manifest_root(tmp_path)
    manifest = manifest_root / "manifest.json"
    completed = _run(
        PUBLISH,
        SHA,
        "push",
        "refs/heads/master",
        manifest_root,
        manifest,
        env=env,
        input_text="secret",
    )
    assert completed.returncode == 0, completed.stderr
    commands = log.read_text(encoding="utf-8").splitlines()
    assert sum(line.startswith("push ") for line in commands) == push_count
    assert sum(line.startswith("login ") for line in commands) == 1
    assert "--password-stdin" in next(line for line in commands if line.startswith("login "))
    assert json.loads(manifest.read_text(encoding="utf-8"))["image"] == (
        f"{REPOSITORY}@sha256:{DIGEST}"
    )


def test_publish_existing_conflict_fails_without_push_or_manifest(
    tmp_path: Path,
) -> None:
    env, log = _publish_env(tmp_path)
    env.update({"FAKE_REMOTE_EXISTS": "1", "FAKE_CONFLICT": "1"})
    manifest_root = _manifest_root(tmp_path)
    manifest = manifest_root / "manifest.json"
    completed = _run(
        PUBLISH,
        SHA,
        "push",
        "refs/heads/master",
        manifest_root,
        manifest,
        env=env,
        input_text="secret",
    )
    assert completed.returncode != 0
    assert not manifest.exists()
    commands = log.read_text(encoding="utf-8").splitlines()
    assert not any(line.startswith("push ") for line in commands)
    assert "secret" not in (completed.stdout + completed.stderr + "\n".join(commands))


def test_publish_children_never_inherit_credentials_or_emit_markers(
    tmp_path: Path,
) -> None:
    env, docker_log = _publish_env(tmp_path)
    python_log = tmp_path / "python.log"
    _install_hostile_python(Path(env["PATH"].split(":", 1)[0]), python_log)
    username_marker = "user-marker-123"
    password_marker = "password-marker-456"
    env.update(
        {
            "ASTOCK_ACR_PUSH_USERNAME": username_marker,
            "ASTOCK_ACR_PUSH_PASSWORD": password_marker,
            "FAKE_REMOTE_EXISTS": "1",
        }
    )
    manifest_root = _manifest_root(tmp_path)
    manifest = manifest_root / "manifest.json"

    completed = _run(
        PUBLISH,
        SHA,
        "push",
        "refs/heads/master",
        manifest_root,
        manifest,
        env=env,
        input_text=password_marker,
    )

    assert completed.returncode == 0, completed.stderr
    public_output = completed.stdout + completed.stderr
    assert username_marker not in public_output
    assert password_marker not in public_output
    assert "credential-env-leak" not in public_output
    assert "credential-env-leak" not in docker_log.read_text(encoding="utf-8")
    assert python_log.read_text(encoding="utf-8").splitlines()
    assert set(python_log.read_text(encoding="utf-8").splitlines()) == {
        "python_env=clean"
    }


def test_manifest_escape_fails_before_any_docker_or_login(tmp_path: Path) -> None:
    env, log = _publish_env(tmp_path)
    manifest_root = _manifest_root(tmp_path)
    completed = _run(
        PUBLISH,
        SHA,
        "push",
        "refs/heads/master",
        manifest_root,
        Path("/private/etc/passwd"),
        env=env,
        input_text="secret",
    )
    assert completed.returncode != 0
    assert not log.exists()


@pytest.mark.parametrize(
    "case",
    [
        "replacement-root",
        "other-run-root",
        "relative-root",
        "filesystem-root",
        "out-of-bounds-target",
        "relative-target",
        "root-as-target",
    ],
)
def test_publish_rejects_unsafe_manifest_root_or_target_before_docker(
    tmp_path: Path,
    case: str,
) -> None:
    env, log = _publish_env(tmp_path)
    manifest_root = _manifest_root(tmp_path)
    manifest = manifest_root / "manifest.json"
    if case == "replacement-root":
        manifest_root = tmp_path / "caller-root"
        manifest_root.mkdir(mode=0o700)
        manifest = manifest_root / "manifest.json"
    elif case == "other-run-root":
        manifest_root = _manifest_root(tmp_path, run_key="run-test-2")
        manifest_root.mkdir(mode=0o700)
        manifest = manifest_root / "manifest.json"
    elif case == "relative-root":
        manifest_root = Path(f"{MANIFEST_DIR_PREFIX}{RUN_KEY}")
        manifest = manifest_root / "manifest.json"
    elif case == "filesystem-root":
        manifest_root = Path("/")
        manifest = Path("/backend-release.json")
    elif case == "out-of-bounds-target":
        manifest = tmp_path / "escape.json"
    elif case == "relative-target":
        manifest = Path("relative-manifest.json")
    elif case == "root-as-target":
        manifest = manifest_root

    completed = _run(
        PUBLISH,
        SHA,
        "push",
        "refs/heads/master",
        manifest_root,
        manifest,
        env=env,
        input_text="secret",
    )
    assert completed.returncode != 0
    assert not log.exists()


@pytest.mark.parametrize("case", ["symlink", "mode-0755", "mode-0777"])
def test_publish_rejects_unsafe_run_directory_before_docker(
    tmp_path: Path,
    case: str,
) -> None:
    env, log = _publish_env(tmp_path, create_manifest_root=False)
    manifest_root = _manifest_root(tmp_path)
    if case == "symlink":
        target = tmp_path / "symlink-target"
        target.mkdir(mode=0o700)
        manifest_root.symlink_to(target, target_is_directory=True)
    else:
        manifest_root.mkdir(mode=0o700)
        manifest_root.chmod(int(case.removeprefix("mode-"), 8))

    completed = _run(
        PUBLISH,
        SHA,
        "push",
        "refs/heads/master",
        manifest_root,
        manifest_root / "manifest.json",
        env=env,
        input_text="secret",
    )
    assert completed.returncode != 0
    assert not log.exists()


def test_publish_rejects_symlink_runner_temp_ancestor_before_docker(
    tmp_path: Path,
) -> None:
    env, log = _publish_env(tmp_path, create_manifest_root=False)
    real_runner_temp = tmp_path / "real-runner-temp"
    real_runner_temp.mkdir(mode=0o700)
    real_manifest_root = _manifest_root(real_runner_temp)
    real_manifest_root.mkdir(mode=0o700)
    runner_temp_link = tmp_path / "runner-temp-link"
    runner_temp_link.symlink_to(real_runner_temp, target_is_directory=True)
    env["RUNNER_TEMP"] = str(runner_temp_link)
    manifest_root = _manifest_root(runner_temp_link)

    completed = _run(
        PUBLISH,
        SHA,
        "push",
        "refs/heads/master",
        manifest_root,
        manifest_root / "manifest.json",
        env=env,
        input_text="secret",
    )
    assert completed.returncode != 0
    assert not log.exists()


def test_publish_accepts_owned_0700_run_directory_under_wide_runner_temp(
    tmp_path: Path,
) -> None:
    env, log = _publish_env(tmp_path)
    env["FAKE_REMOTE_EXISTS"] = "1"
    manifest_root = _manifest_root(tmp_path)
    tmp_path.chmod(0o777)
    try:
        completed = _run(
            PUBLISH,
            SHA,
            "push",
            "refs/heads/master",
            manifest_root,
            manifest_root / "manifest.json",
            env=env,
            input_text="secret",
        )
    finally:
        tmp_path.chmod(0o700)

    assert completed.returncode == 0, completed.stderr
    assert stat.S_IMODE(manifest_root.stat().st_mode) == 0o700
    assert sum(
        line.startswith("login ")
        for line in log.read_text(encoding="utf-8").splitlines()
    ) == 1


def test_bad_build_selectors_fail_before_any_docker_call(tmp_path: Path) -> None:
    bin_dir, log = _fake_docker(tmp_path)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "FAKE_DOCKER_LOG": str(log),
            "ASTOCK_CI_PYTHON_IMAGE": "python:latest",
            "ASTOCK_CI_UV_IMAGE": f"uv@sha256:{DIGEST}",
            "ASTOCK_CI_BACKEND_UV_CACHE_DIR": str(tmp_path),
            "ASTOCK_CI_BACKEND_UV_CACHE_MANIFEST_SHA256": DIGEST,
            "ASTOCK_CI_RUN_KEY": "run-test-1",
        }
    )
    completed = _run(BUILD, SHA, env=env)
    assert completed.returncode != 0
    assert not log.exists()


def test_public_digest_build_selector_fails_before_any_docker_call(
    tmp_path: Path,
) -> None:
    bin_dir, log = _fake_docker(tmp_path)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "FAKE_DOCKER_LOG": str(log),
            "ASTOCK_CI_PYTHON_IMAGE": f"docker.io/library/python@sha256:{DIGEST}",
            "ASTOCK_CI_UV_IMAGE": f"{REPOSITORY}@sha256:{DIGEST}",
            "ASTOCK_CI_BACKEND_UV_CACHE_DIR": str(tmp_path),
            "ASTOCK_CI_BACKEND_UV_CACHE_MANIFEST_SHA256": DIGEST,
            "ASTOCK_CI_RUN_KEY": "run-test-1",
        }
    )
    completed = _run(BUILD, SHA, env=env)
    assert completed.returncode != 0
    assert not log.exists()


def _locked_uv_cache(tmp_path: Path) -> tuple[Path, str]:
    cache = tmp_path / "uv-cache"
    archive = cache / "archive-v0"
    archive.mkdir(parents=True)
    (archive / "blob").write_bytes(b"locked wheel cache\n")
    (cache / "SYMLINKS.txt").write_text("", encoding="utf-8")
    inventory = []
    for relative in ("./archive-v0/blob", "./SYMLINKS.txt"):
        payload = (cache / relative.removeprefix("./")).read_bytes()
        inventory.append(f"{hashlib.sha256(payload).hexdigest()}  {relative}\n")
    (cache / "MANIFEST.sha256").write_text("".join(inventory), encoding="utf-8")
    manifest_sha = hashlib.sha256((cache / "MANIFEST.sha256").read_bytes()).hexdigest()
    return cache, manifest_sha


def test_build_uses_preloaded_digests_and_verifies_result_identity(
    tmp_path: Path,
) -> None:
    cache, manifest_sha = _locked_uv_cache(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "FAKE_DOCKER_LOG": str(log),
            "FAKE_RELEASE": SHA,
            "ASTOCK_CI_PYTHON_IMAGE": f"{REPOSITORY}@sha256:{'1' * 64}",
            "ASTOCK_CI_UV_IMAGE": f"{REPOSITORY}@sha256:{'2' * 64}",
            "ASTOCK_CI_BACKEND_UV_CACHE_DIR": str(cache),
            "ASTOCK_CI_BACKEND_UV_CACHE_MANIFEST_SHA256": manifest_sha,
            "ASTOCK_CI_RUN_KEY": "run-test-1",
        }
    )
    completed = _run(BUILD, SHA, env=env)
    assert completed.returncode == 0, completed.stderr
    commands = log.read_text(encoding="utf-8").splitlines()
    build = next(line for line in commands if line.startswith("buildx build "))
    assert "--platform linux/amd64" in build
    assert "--file docker/Dockerfile" in build
    assert "--target ci-test" in build
    assert f"ASTOCK_RELEASE_ID={SHA}" in build
    assert (
        f"ASTOCK_SOURCE_URL=https://git.a-stock.cc/a-stock/"
        f"a-stock-backend/commit/{SHA}"
    ) in build
    assert not any(line.startswith("pull ") for line in commands)
    assert sum(line.startswith("tag ") for line in commands) == 2
    assert f"astock-ci-backend:{SHA}-run-test-1" in build
    assert all(
        "run-test-1" in line
        for line in commands
        if line.startswith("tag ") or line.startswith("image rm astock-ci-base-")
    )


def test_two_runs_use_disjoint_images_aliases_and_teardown_names(
    tmp_path: Path,
) -> None:
    cache, manifest_sha = _locked_uv_cache(tmp_path)
    bin_dir, log = _fake_docker(tmp_path)
    base_env = os.environ.copy()
    base_env.update(
        {
            "PATH": f"{bin_dir}:{base_env['PATH']}",
            "FAKE_DOCKER_LOG": str(log),
            "FAKE_RELEASE": SHA,
            "ASTOCK_CI_PYTHON_IMAGE": f"{REPOSITORY}@sha256:{'1' * 64}",
            "ASTOCK_CI_UV_IMAGE": f"{REPOSITORY}@sha256:{'2' * 64}",
            "ASTOCK_CI_BACKEND_UV_CACHE_DIR": str(cache),
            "ASTOCK_CI_BACKEND_UV_CACHE_MANIFEST_SHA256": manifest_sha,
        }
    )
    processes: list[subprocess.Popen[str]] = []
    for run_key in ("run-interleave-1", "run-interleave-2"):
        env = dict(base_env, ASTOCK_CI_RUN_KEY=run_key)
        processes.append(
            subprocess.Popen(
                [str(BUILD), SHA],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        )
    results = [process.communicate(timeout=30) for process in processes]
    assert [process.returncode for process in processes] == [0, 0], results

    commands = log.read_text(encoding="utf-8").splitlines()
    builds = [line for line in commands if line.startswith("buildx build ")]
    assert len(builds) == 2
    for run_key in ("run-interleave-1", "run-interleave-2"):
        assert any(f"astock-ci-backend:{SHA}-{run_key}" in line for line in builds)
        aliases = [line for line in commands if line.startswith("tag ") and run_key in line]
        removals = [
            line
            for line in commands
            if line.startswith("image rm astock-ci-base-") and run_key in line
        ]
        assert len(aliases) == 2
        assert len(removals) == 2

    for workflow in (CI_WORKFLOW, CONTRACT_WORKFLOW, PUBLISH_WORKFLOW):
        source = workflow.read_text(encoding="utf-8")
        assert source.count("$ASTOCK_CI_RUN_KEY") >= 4
        assert f"astock-ci-backend:${{{{ gitea.sha }}}}-$ASTOCK_CI_RUN_KEY" in source
