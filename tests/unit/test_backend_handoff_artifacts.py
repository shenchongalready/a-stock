from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
from typing import Any

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / "ci"
if str(CI) not in sys.path:
    sys.path.insert(0, str(CI))

import backend_handoff_manifest as handoff  # noqa: E402
import backend_release_manifest as release  # noqa: E402
import ci_create_handoff_pr as bot  # noqa: E402


HEAD = subprocess.check_output(
    ["git", "rev-parse", "HEAD"],
    cwd=ROOT,
    text=True,
).strip()
IMAGE = (
    "crpi-m2vxznzfd8t47jx5-vpc.cn-hangzhou.personal.cr.aliyuncs.com/"
    f"a_stock/astockcc_backend@sha256:{'b' * 64}"
)
TARGET_MASTER = "c" * 40
TOKEN_MARKER = "R2_HANDOFF_TOKEN_MARKER_1234567890"
CONTRACT_WORKFLOW = ROOT / ".gitea/workflows/backend-contract-handoff.yml"
PUBLISH_WORKFLOW = ROOT / ".gitea/workflows/backend-publish.yml"


def _canonical(document: object) -> bytes:
    return (
        json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")


@pytest.fixture
def artifacts(tmp_path: Path) -> dict[str, Any]:
    output_root = tmp_path / "run-owned"
    output_root.mkdir(mode=0o700)
    release_path = output_root / "backend-release.json"
    handoff_path = output_root / "backend-handoff.json"
    release.write_manifest(
        release_path,
        output_root=output_root,
        image=IMAGE,
        revision=HEAD,
        repo_root=ROOT,
    )
    document = handoff.write_manifest(
        handoff_path,
        output_root=output_root,
        release_path=release_path,
        repo_root=ROOT,
    )
    return {
        "document": document,
        "handoff_path": handoff_path,
        "output_root": output_root,
        "release_path": release_path,
    }


def _write_document(path: Path, document: object) -> None:
    path.write_bytes(_canonical(document))


def test_handoff_manifest_is_exact_deterministic_and_binds_all_sources(
    artifacts: dict[str, Any],
) -> None:
    output_root = artifacts["output_root"]
    release_path = artifacts["release_path"]
    handoff_path = artifacts["handoff_path"]
    first = handoff_path.read_bytes()
    first_sha = hashlib.sha256(first).hexdigest()
    document = handoff.write_manifest(
        handoff_path,
        output_root=output_root,
        release_path=release_path,
        repo_root=ROOT,
    )
    second = handoff_path.read_bytes()

    assert first == second == _canonical(document)
    assert first_sha == hashlib.sha256(second).hexdigest()
    assert set(document) == handoff.TOP_LEVEL_KEYS
    assert document["source"] == {
        "repository": "a-stock-backend",
        "revision": HEAD,
    }
    assert document["release"]["image"] == IMAGE
    assert document["release"]["architecture"] == "amd64"
    assert document["release"]["revision"] == HEAD
    assert document["release"]["alembic_head"] == "20260725_115"
    expected_sources = {
        "contract_final": ROOT / "docs/CONTRACT-FINAL.md",
        "route_manifest": ROOT / "contracts/api-route-manifest.json",
    }
    for name, source in expected_sources.items():
        item = document["contracts"][name]
        assert item["sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    schema = ROOT / "release/schema-verification/20260725_115.sql"
    assert document["migration"]["schema_verification"] == {
        "path": "release/schema-verification/20260725_115.sql",
        "sha256": hashlib.sha256(schema.read_bytes()).hexdigest(),
    }
    assert document["deploy"] == {
        "release_manifest": "releases/backend/current.json",
        "handoff_manifest": "releases/backend/handoff.json",
        "schema_verification": (
            "releases/backend/schema-verification/20260725_115.sql"
        ),
    }


@pytest.mark.parametrize(
    "mutation",
    [
        "source-sha",
        "release-sha",
        "image",
        "architecture",
        "head",
        "contract-sha",
        "route-sha",
        "schema-path",
        "schema-sha",
        "deploy-path",
        "unknown-field",
        "secret-like-field",
    ],
)
def test_handoff_manifest_drift_and_unknown_fields_fail_closed(
    artifacts: dict[str, Any],
    mutation: str,
) -> None:
    document = copy.deepcopy(artifacts["document"])
    if mutation == "source-sha":
        document["source"]["revision"] = "0" * 40
    elif mutation == "release-sha":
        document["release"]["revision"] = "0" * 40
    elif mutation == "image":
        document["release"]["image"] = "registry.invalid/backend@sha256:" + "b" * 64
    elif mutation == "architecture":
        document["release"]["architecture"] = "arm64"
    elif mutation == "head":
        document["migration"]["alembic_head"] = "20260723_114"
    elif mutation == "contract-sha":
        document["contracts"]["contract_final"]["sha256"] = "0" * 64
    elif mutation == "route-sha":
        document["contracts"]["route_manifest"]["sha256"] = "0" * 64
    elif mutation == "schema-path":
        document["migration"]["schema_verification"]["path"] = (
            "release/schema-verification/20260723_114.sql"
        )
    elif mutation == "schema-sha":
        document["migration"]["schema_verification"]["sha256"] = "0" * 64
    elif mutation == "deploy-path":
        document["deploy"]["release_manifest"] = "/tmp/release.json"
    elif mutation == "unknown-field":
        document["unexpected"] = True
    else:
        document["bot_token"] = TOKEN_MARKER
    _write_document(artifacts["handoff_path"], document)

    with pytest.raises(SystemExit):
        handoff.load_and_validate(
            artifacts["handoff_path"],
            artifacts["output_root"],
            repo_root=ROOT,
        )


def test_handoff_sources_reject_symlink_fifo_directory_and_escape(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    real = repo / "real.txt"
    real.write_text("safe\n", encoding="utf-8")
    link = repo / "link.txt"
    link.symlink_to(real)
    directory = repo / "directory"
    directory.mkdir()
    fifo = repo / "fifo"
    os.mkfifo(fifo)

    for relative in ("link.txt", "directory", "fifo", "../escape", "/etc/passwd"):
        with pytest.raises(SystemExit):
            handoff._require_fixed_regular_file(repo, relative)
    assert handoff._require_fixed_regular_file(repo, "real.txt") == real


def test_handoff_output_rejects_symlink_and_unsafe_target(
    artifacts: dict[str, Any],
    tmp_path: Path,
) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("{}\n", encoding="utf-8")
    artifacts["handoff_path"].unlink()
    artifacts["handoff_path"].symlink_to(outside)
    with pytest.raises(SystemExit):
        handoff.load_and_validate(
            artifacts["handoff_path"],
            artifacts["output_root"],
            repo_root=ROOT,
        )
    with pytest.raises(SystemExit):
        handoff.write_manifest(
            Path("/private/etc/passwd"),
            output_root=artifacts["output_root"],
            release_path=artifacts["release_path"],
            repo_root=ROOT,
        )


def test_frontend_artifacts_are_fixed_deterministic_and_source_bound(
    artifacts: dict[str, Any],
) -> None:
    files = bot.target_files(
        "frontend",
        artifacts["document"],
        repo_root=ROOT,
        handoff_bytes=artifacts["handoff_path"].read_bytes(),
    )
    assert list(files) == [
        "contracts/backend/CONTRACT-FINAL.md",
        "contracts/backend/SOURCE.json",
        "contracts/backend/api-route-manifest.json",
    ]
    assert files["contracts/backend/CONTRACT-FINAL.md"] == (
        ROOT / "docs/CONTRACT-FINAL.md"
    ).read_bytes()
    assert files["contracts/backend/api-route-manifest.json"] == (
        ROOT / "contracts/api-route-manifest.json"
    ).read_bytes()
    source = json.loads(files["contracts/backend/SOURCE.json"])
    assert source == {
        "artifacts": {
            "contract_final": {
                "path": "contracts/backend/CONTRACT-FINAL.md",
                "sha256": artifacts["document"]["contracts"]["contract_final"][
                    "sha256"
                ],
            },
            "route_manifest": {
                "path": "contracts/backend/api-route-manifest.json",
                "sha256": artifacts["document"]["contracts"]["route_manifest"][
                    "sha256"
                ],
            },
        },
        "handoff_schema_version": 1,
        "schema_version": 1,
        "source": {
            "repository": "a-stock-backend",
            "revision": HEAD,
        },
    }
    assert files == bot.target_files(
        "frontend",
        artifacts["document"],
        repo_root=ROOT,
        handoff_bytes=artifacts["handoff_path"].read_bytes(),
    )


class FakeApi:
    def __init__(self) -> None:
        self.master_sha = TARGET_MASTER
        self.branches = {"master": TARGET_MASTER}
        self.branch_bases: dict[str, str] = {}
        self.files: dict[str, dict[str, bytes]] = {"master": {}}
        self.pulls: list[dict[str, object]] = []
        self.file_writes: list[tuple[str, str, str | None]] = []
        self.branch_commits: dict[str, list[bot.CompactComparisonCommit]] = {}
        self.remote_writes = 0
        self.fail_method: str | None = None
        self.drift_after_write = False
        self.drift_blob_before_write: tuple[str, str] | None = None
        self.empty_compare_for_unchanged = True
        self.compact_compare = True
        self.drift_blank_branch_sha = False

    def _fail(self, method: str) -> None:
        if self.fail_method == method:
            raise bot.HandoffError("handoff API request failed")

    def set_master_files(self, files: dict[str, bytes]) -> None:
        self.files["master"] = dict(files)

    def branch_sha(self, repository: str, branch: str) -> str | None:
        self._fail("branch_sha")
        assert repository in {
            "a-stock/a-stock-deploy",
            "a-stock/a-stock-frontend",
        }
        if branch == "master":
            if self.drift_after_write and self.remote_writes:
                return "d" * 40
            return self.master_sha
        return self.branches.get(branch)

    def create_branch(
        self, repository: str, branch: str, *, old_branch: str
    ) -> str:
        self._fail("create_branch")
        assert old_branch == "master"
        assert branch not in self.branches
        self.remote_writes += 1
        self.branches[branch] = self.master_sha
        if self.drift_blank_branch_sha:
            self.branches[branch] = "e" * 40
        self.branch_bases[branch] = self.master_sha
        self.branch_commits[branch] = []
        self.files[branch] = dict(self.files["master"])
        return self.master_sha

    def read_file(
        self,
        repository: str,
        ref: str,
        path: str,
    ) -> bot.RemoteFile | None:
        self._fail("read_file")
        content = self.files[ref].get(path)
        if content is None:
            return None
        return bot.RemoteFile(
            content=content,
            blob_sha=bot._git_blob_sha(content),
        )

    def write_file(
        self,
        repository: str,
        branch: str,
        path: str,
        content: bytes,
        *,
        message: str,
        previous_sha: str | None,
    ) -> None:
        self._fail("write_file")
        assert message.startswith("同步后端制品 ")
        current = self.files[branch].get(path)
        if self.drift_blob_before_write == (branch, path):
            self.files[branch][path] = b"concurrent drift\n"
            current = self.files[branch][path]
        if current is None:
            if previous_sha is not None:
                raise bot.HandoffError("handoff API rejected the request")
            method = "POST"
        else:
            if previous_sha != bot._git_blob_sha(current):
                raise bot.HandoffError("handoff API rejected the request")
            method = "PUT"
        self.remote_writes += 1
        self.file_writes.append((method, path, previous_sha))
        self.files[branch][path] = content
        parent_sha = self.branches[branch]
        commit_sha = hashlib.sha1(
            f"{branch}:{self.remote_writes}".encode("utf-8")
        ).hexdigest()
        self.branches[branch] = commit_sha
        self.branch_commits[branch].insert(
            0,
            bot.CompactComparisonCommit(
                sha=commit_sha,
                parent_sha=parent_sha,
                paths=frozenset({path}),
            ),
        )

    def compare(
        self, repository: str, base: str, head: str
    ) -> bot.ComparisonResult:
        self._fail("compare")
        assert base == "master"
        base_files = self.files["master"]
        head_files = self.files[head]
        paths = set(base_files) | set(head_files)
        changed = {
            path
            for path in paths
            if base_files.get(path) != head_files.get(path)
        }
        if not changed and self.empty_compare_for_unchanged:
            return bot.CompactComparison(())
        commit_paths = {
            path
            for commit in self.branch_commits.get(head, [])
            for path in commit.paths
        }
        if (
            self.compact_compare
            and self.branch_bases[head] == self.master_sha
            and commit_paths == changed
        ):
            return bot.CompactComparison(tuple(self.branch_commits[head]))
        return self.branch_bases[head], changed

    def open_pulls(
        self, repository: str, *, base: str, head: str
    ) -> list[dict[str, object]]:
        self._fail("open_pulls")
        return [
            pull
            for pull in self.pulls
            if pull["repository"] == repository
            and pull["base"] == base
            and pull["head"] == head
        ]

    def create_pull(
        self,
        repository: str,
        *,
        base: str,
        head: str,
        title: str,
        body: str,
    ) -> dict[str, object]:
        self._fail("create_pull")
        assert title.startswith(("后端发布交接：", "后端契约同步："))
        assert TOKEN_MARKER not in body
        self.remote_writes += 1
        pull = {
            "base": base,
            "head": head,
            "html_url": (
                f"https://git.a-stock.cc/{repository}/pulls/{len(self.pulls) + 1}"
            ),
            "repository": repository,
        }
        self.pulls.append(pull)
        return pull


@pytest.mark.parametrize(
    ("mode", "repository", "prefix"),
    [
        ("deploy", "a-stock/a-stock-deploy", "bot/backend-release/"),
        ("frontend", "a-stock/a-stock-frontend", "bot/backend-contract/"),
    ],
)
def test_fake_api_first_create_and_same_sha_idempotent_reuse(
    artifacts: dict[str, Any],
    mode: str,
    repository: str,
    prefix: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        bot.request,
        "urlopen",
        lambda *_args, **_kwargs: pytest.fail("real network must remain unused"),
    )
    api = FakeApi()
    created = bot.create_or_reuse_handoff(
        mode,
        artifacts["handoff_path"],
        artifacts["output_root"],
        repo_root=ROOT,
        api=api,
    )
    write_count = api.remote_writes
    reused = bot.create_or_reuse_handoff(
        mode,
        artifacts["handoff_path"],
        artifacts["output_root"],
        repo_root=ROOT,
        api=api,
    )

    assert created["pr_status"] == "created"
    assert reused == {**created, "pr_status": "reused"}
    assert created["repository"] == repository
    assert created["branch"] == f"{prefix}{HEAD}"
    assert created["source_revision"] == HEAD
    assert api.remote_writes == write_count
    assert len(api.pulls) == 1


def test_completed_compact_branch_creates_missing_pr_without_new_file_writes(
    artifacts: dict[str, Any],
) -> None:
    api, first = _created_deploy(artifacts)
    api.pulls.clear()
    writes_before = list(api.file_writes)
    remote_writes_before = api.remote_writes

    recreated = bot.create_or_reuse_handoff(
        "deploy",
        artifacts["handoff_path"],
        artifacts["output_root"],
        repo_root=ROOT,
        api=api,
    )

    assert recreated == {**first, "pr_status": "created"}
    assert api.file_writes == writes_before
    assert api.remote_writes == remote_writes_before + 1
    assert len(api.pulls) == 1


def _created_deploy(
    artifacts: dict[str, Any],
) -> tuple[FakeApi, dict[str, object]]:
    api = FakeApi()
    result = bot.create_or_reuse_handoff(
        "deploy",
        artifacts["handoff_path"],
        artifacts["output_root"],
        repo_root=ROOT,
        api=api,
    )
    return api, result


def _deploy_target_files(artifacts: dict[str, Any]) -> dict[str, bytes]:
    return bot.target_files(
        "deploy",
        artifacts["document"],
        repo_root=ROOT,
        handoff_bytes=artifacts["handoff_path"].read_bytes(),
    )


def test_existing_deploy_artifacts_update_only_real_master_differences(
    artifacts: dict[str, Any],
) -> None:
    expected = _deploy_target_files(artifacts)
    current_path = "releases/backend/current.json"
    handoff_path = "releases/backend/handoff.json"
    schema_path = "releases/backend/schema-verification/20260725_115.sql"
    api = FakeApi()
    api.set_master_files(
        {
            current_path: b'{"revision":"old"}\n',
            handoff_path: b'{"source":"old"}\n',
            schema_path: expected[schema_path],
        }
    )

    created = bot.create_or_reuse_handoff(
        "deploy",
        artifacts["handoff_path"],
        artifacts["output_root"],
        repo_root=ROOT,
        api=api,
    )
    branch = str(created["branch"])

    assert created["pr_status"] == "created"
    assert [(method, path) for method, path, _sha in api.file_writes] == [
        ("PUT", current_path),
        ("PUT", handoff_path),
    ]
    assert [sha for _method, _path, sha in api.file_writes] == [
        bot._git_blob_sha(api.files["master"][current_path]),
        bot._git_blob_sha(api.files["master"][handoff_path]),
    ]
    comparison = api.compare("a-stock/a-stock-deploy", "master", branch)
    assert isinstance(comparison, bot.CompactComparison)
    assert {
        path for commit in comparison.commits for path in commit.paths
    } == {
        current_path,
        handoff_path,
    }
    assert api.files[branch] == expected

    before = api.remote_writes
    reused = bot.create_or_reuse_handoff(
        "deploy",
        artifacts["handoff_path"],
        artifacts["output_root"],
        repo_root=ROOT,
        api=api,
    )
    assert reused == {**created, "pr_status": "reused"}
    assert api.remote_writes == before
    assert len(api.pulls) == 1


def test_missing_file_posts_existing_file_puts_and_unchanged_file_is_inherited(
    artifacts: dict[str, Any],
) -> None:
    expected = _deploy_target_files(artifacts)
    current_path = "releases/backend/current.json"
    handoff_path = "releases/backend/handoff.json"
    schema_path = "releases/backend/schema-verification/20260725_115.sql"
    api = FakeApi()
    api.set_master_files(
        {
            handoff_path: b'{"source":"old"}\n',
            schema_path: expected[schema_path],
        }
    )

    result = bot.create_or_reuse_handoff(
        "deploy",
        artifacts["handoff_path"],
        artifacts["output_root"],
        repo_root=ROOT,
        api=api,
    )

    assert [(method, path) for method, path, _sha in api.file_writes] == [
        ("POST", current_path),
        ("PUT", handoff_path),
    ]
    assert api.file_writes[0][2] is None
    assert api.file_writes[1][2] == bot._git_blob_sha(
        api.files["master"][handoff_path]
    )
    assert not any(path == schema_path for _method, path, _sha in api.file_writes)
    assert api.files[str(result["branch"])] == expected


def test_branch_blob_drift_between_read_and_update_fails_closed(
    artifacts: dict[str, Any],
) -> None:
    expected = _deploy_target_files(artifacts)
    current_path = "releases/backend/current.json"
    handoff_path = "releases/backend/handoff.json"
    schema_path = "releases/backend/schema-verification/20260725_115.sql"
    branch = f"bot/backend-release/{HEAD}"
    api = FakeApi()
    api.set_master_files(
        {
            current_path: b'{"revision":"old"}\n',
            handoff_path: expected[handoff_path],
            schema_path: expected[schema_path],
        }
    )
    api.drift_blob_before_write = (branch, current_path)

    with pytest.raises(bot.HandoffError, match="rejected"):
        bot.create_or_reuse_handoff(
            "deploy",
            artifacts["handoff_path"],
            artifacts["output_root"],
            repo_root=ROOT,
            api=api,
        )
    assert api.file_writes == []
    assert api.pulls == []


@pytest.mark.parametrize(
    "failure",
    [
        "content-conflict",
        "extra-path",
        "duplicate-pr",
        "baseline-drift",
        "api-error",
    ],
)
def test_fake_api_conflicts_duplicates_drift_and_errors_fail_closed(
    artifacts: dict[str, Any],
    failure: str,
) -> None:
    api, result = _created_deploy(artifacts)
    branch = str(result["branch"])
    before = api.remote_writes
    if failure == "content-conflict":
        path = next(iter(api.files[branch]))
        api.files[branch][path] += b"drift"
    elif failure == "extra-path":
        api.files[branch]["releases/backend/extra.json"] = b"{}\n"
    elif failure == "duplicate-pr":
        api.pulls.append(dict(api.pulls[0], html_url=api.pulls[0]["html_url"] + "0"))
    elif failure == "baseline-drift":
        api.branch_bases[branch] = "f" * 40
    else:
        api.fail_method = "compare"

    with pytest.raises(bot.HandoffError):
        bot.create_or_reuse_handoff(
            "deploy",
            artifacts["handoff_path"],
            artifacts["output_root"],
            repo_root=ROOT,
            api=api,
        )
    assert api.remote_writes == before


def test_target_master_drift_after_branch_write_prevents_pull(
    artifacts: dict[str, Any],
) -> None:
    api = FakeApi()
    api.drift_after_write = True
    with pytest.raises(bot.HandoffError, match="master changed"):
        bot.create_or_reuse_handoff(
            "deploy",
            artifacts["handoff_path"],
            artifacts["output_root"],
            repo_root=ROOT,
            api=api,
        )
    assert api.pulls == []


class FixedTransport:
    def __init__(self, status: int, payload: object) -> None:
        self.status = status
        self.payload = payload

    def request(
        self, method: str, path: str, payload: object | None = None
    ) -> tuple[int, object]:
        return self.status, self.payload


class SequenceTransport:
    def __init__(self, responses: list[tuple[int, object]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str, object | None]] = []

    def request(
        self, method: str, path: str, payload: object | None = None
    ) -> tuple[int, object]:
        self.calls.append((method, path, payload))
        return self.responses.pop(0)


class CompareOnlyApi:
    def __init__(self, comparison: bot.ComparisonResult) -> None:
        self.comparison = comparison

    def compare(
        self,
        repository: str,
        base: str,
        head: str,
    ) -> bot.ComparisonResult:
        assert repository == "a-stock/a-stock-deploy"
        assert base == "master"
        assert head.startswith("bot/backend-release/")
        return self.comparison


def _compact_commit_document(
    sha: str,
    parent_sha: str,
    *paths: str,
) -> dict[str, object]:
    return {
        "files": [{"filename": path} for path in paths],
        "parents": [{"sha": parent_sha}],
        "sha": sha,
    }


def test_gitea_file_api_uses_404_post_and_blob_guarded_put() -> None:
    content = b"existing\n"
    blob_sha = bot._git_blob_sha(content)
    transport = SequenceTransport(
        [
            (
                200,
                {
                    "content": base64.b64encode(content).decode("ascii"),
                    "encoding": "base64",
                    "sha": blob_sha,
                },
            ),
            (404, {"message": "not found"}),
            (201, {"content": {"sha": "a" * 40}}),
            (200, {"content": {"sha": "b" * 40}}),
        ]
    )
    api = bot.GiteaApi("x" * 24, transport=transport)

    assert api.read_file(
        "a-stock/a-stock-deploy",
        "master",
        "releases/backend/current.json",
    ) == bot.RemoteFile(content=content, blob_sha=blob_sha)
    assert (
        api.read_file(
            "a-stock/a-stock-deploy",
            "master",
            "releases/backend/missing.json",
        )
        is None
    )
    api.write_file(
        "a-stock/a-stock-deploy",
        "bot/backend-release/" + HEAD,
        "releases/backend/current.json",
        b"new\n",
        message="同步后端制品 " + HEAD,
        previous_sha=None,
    )
    api.write_file(
        "a-stock/a-stock-deploy",
        "bot/backend-release/" + HEAD,
        "releases/backend/handoff.json",
        b"new\n",
        message="同步后端制品 " + HEAD,
        previous_sha=blob_sha,
    )

    assert [method for method, _path, _payload in transport.calls] == [
        "GET",
        "GET",
        "POST",
        "PUT",
    ]
    assert "sha" not in transport.calls[2][2]
    assert transport.calls[3][2]["sha"] == blob_sha


def test_gitea_file_blob_sha_mismatch_fails_closed() -> None:
    content = b"existing\n"
    api = bot.GiteaApi(
        "x" * 24,
        transport=FixedTransport(
            200,
            {
                "content": base64.b64encode(content).decode("ascii"),
                "encoding": "base64",
                "sha": "0" * 40,
            },
        ),
    )
    with pytest.raises(bot.HandoffError, match="blob SHA"):
        api.read_file(
            "a-stock/a-stock-deploy",
            "master",
            "releases/backend/current.json",
        )


def test_gitea_127_exact_empty_compare_returns_unproven_sentinel() -> None:
    api = bot.GiteaApi(
        "x" * 24,
        transport=FixedTransport(
            200,
            {"commits": [], "total_commits": 0},
        ),
    )
    assert api.compare(
        "a-stock/a-stock-deploy",
        "master",
        f"bot/backend-release/{HEAD}",
    ) == bot.CompactComparison(())


@pytest.mark.parametrize(
    "payload",
    [
        {"commits": [], "total_commits": 1},
        {"commits": [{}], "total_commits": 0},
        {"commits": {}, "total_commits": 0},
        {"commits": [], "total_commits": "0"},
        {"commits": [], "total_commits": False},
        {"commits": [], "files": [], "total_commits": 0},
        {
            "commits": [],
            "merge_base_commit": {"sha": TARGET_MASTER},
            "total_commits": 0,
        },
        {"commits": [], "total_commits": 0, "unexpected": None},
    ],
)
def test_gitea_empty_compare_inconsistent_partial_and_wrong_types_fail_closed(
    payload: object,
) -> None:
    api = bot.GiteaApi("x" * 24, transport=FixedTransport(200, payload))
    with pytest.raises(bot.HandoffError, match="comparison response"):
        api.compare(
            "a-stock/a-stock-deploy",
            "master",
            f"bot/backend-release/{HEAD}",
        )


def test_gitea_full_nonempty_compare_still_requires_merge_base_and_files() -> None:
    path = "releases/backend/current.json"
    api = bot.GiteaApi(
        "x" * 24,
        transport=FixedTransport(
            200,
            {
                "commits": [{"sha": "d" * 40}],
                "files": [{"filename": path}],
                "merge_base_commit": {"sha": TARGET_MASTER},
                "total_commits": 1,
            },
        ),
    )
    assert api.compare(
        "a-stock/a-stock-deploy",
        "master",
        f"bot/backend-release/{HEAD}",
    ) == (TARGET_MASTER, {path})


def test_gitea_127_nonempty_compact_compare_is_parsed_but_unproven() -> None:
    current_path = "releases/backend/current.json"
    handoff_path = "releases/backend/handoff.json"
    schema_path = "releases/backend/schema-verification/20260725_115.sql"
    newest = "e" * 40
    middle = "d" * 40
    oldest = "9" * 40
    api = bot.GiteaApi(
        "x" * 24,
        transport=FixedTransport(
            200,
            {
                "commits": [
                    _compact_commit_document(newest, middle, schema_path),
                    _compact_commit_document(middle, oldest, handoff_path),
                    _compact_commit_document(oldest, TARGET_MASTER, current_path),
                ],
                "total_commits": 3,
            },
        ),
    )

    comparison = api.compare(
        "a-stock/a-stock-deploy",
        "master",
        f"bot/backend-release/{HEAD}",
    )

    assert comparison == bot.CompactComparison(
        (
            bot.CompactComparisonCommit(
                newest, middle, frozenset({schema_path})
            ),
            bot.CompactComparisonCommit(
                middle, oldest, frozenset({handoff_path})
            ),
            bot.CompactComparisonCommit(
                oldest, TARGET_MASTER, frozenset({current_path})
            ),
        )
    )
    assert bot._compare_with_sha_proof(
        CompareOnlyApi(comparison),
        repository="a-stock/a-stock-deploy",
        base_sha=TARGET_MASTER,
        branch=f"bot/backend-release/{HEAD}",
        branch_sha=newest,
    ) == (
        TARGET_MASTER,
        {current_path, handoff_path, schema_path},
    )


@pytest.mark.parametrize(
    "payload",
    [
        {
            "commits": [
                _compact_commit_document("e" * 40, TARGET_MASTER, "safe.json")
            ],
            "total_commits": 2,
        },
        {
            "commits": [
                {
                    **_compact_commit_document(
                        "e" * 40, TARGET_MASTER, "safe.json"
                    ),
                    "parents": [
                        {"sha": TARGET_MASTER},
                        {"sha": "d" * 40},
                    ],
                }
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                {
                    **_compact_commit_document(
                        "e" * 40, TARGET_MASTER, "safe.json"
                    ),
                    "files": [],
                }
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                {
                    "files": [{"filename": "safe.json"}],
                    "sha": "e" * 40,
                }
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                {
                    **_compact_commit_document(
                        "e" * 40, TARGET_MASTER, "safe.json"
                    ),
                    "id": "d" * 40,
                }
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                {
                    **_compact_commit_document(
                        "e" * 40, TARGET_MASTER, "safe.json"
                    ),
                    "parents": [
                        {
                            "id": "d" * 40,
                            "sha": TARGET_MASTER,
                        }
                    ],
                }
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                {
                    **_compact_commit_document(
                        "e" * 40, TARGET_MASTER, "safe.json"
                    ),
                    "files": "safe.json",
                }
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                _compact_commit_document(
                    "e" * 40,
                    TARGET_MASTER,
                    "safe.json",
                    "safe.json",
                )
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                _compact_commit_document(
                    "e" * 40, "d" * 40, "first.json"
                ),
                _compact_commit_document(
                    "d" * 40, TARGET_MASTER, "first.json"
                ),
            ],
            "total_commits": 2,
        },
        {
            "commits": [
                _compact_commit_document(
                    "e" * 40, "d" * 40, "first.json"
                ),
                _compact_commit_document(
                    "e" * 40, TARGET_MASTER, "second.json"
                ),
            ],
            "total_commits": 2,
        },
        {
            "commits": [
                _compact_commit_document(
                    "e" * 40, "e" * 40, "self-parent.json"
                )
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                _compact_commit_document(
                    "e" * 40, TARGET_MASTER, "../escape.json"
                )
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                _compact_commit_document(
                    "e" * 40, TARGET_MASTER, "/private/etc/passwd"
                )
            ],
            "total_commits": 1,
        },
        {
            "commits": [
                _compact_commit_document(
                    "e" * 40, TARGET_MASTER, "safe.json"
                )
            ],
            "total_commits": True,
        },
    ],
)
def test_gitea_nonempty_compact_compare_malformed_payload_fails_closed(
    payload: object,
) -> None:
    api = bot.GiteaApi("x" * 24, transport=FixedTransport(200, payload))
    with pytest.raises(bot.HandoffError):
        api.compare(
            "a-stock/a-stock-deploy",
            "master",
            f"bot/backend-release/{HEAD}",
        )


@pytest.mark.parametrize(
    ("comparison", "branch_sha", "message"),
    [
        (
            bot.CompactComparison(
                (
                    bot.CompactComparisonCommit(
                        "e" * 40,
                        TARGET_MASTER,
                        frozenset({"safe.json"}),
                    ),
                )
            ),
            "f" * 40,
            "head SHA proof",
        ),
        (
            bot.CompactComparison(
                (
                    bot.CompactComparisonCommit(
                        "e" * 40,
                        "c" * 40,
                        frozenset({"newer.json"}),
                    ),
                    bot.CompactComparisonCommit(
                        "d" * 40,
                        TARGET_MASTER,
                        frozenset({"older.json"}),
                    ),
                )
            ),
            "e" * 40,
            "commit chain is incomplete",
        ),
        (
            bot.CompactComparison(
                (
                    bot.CompactComparisonCommit(
                        "e" * 40,
                        "d" * 40,
                        frozenset({"newer.json"}),
                    ),
                    bot.CompactComparisonCommit(
                        "d" * 40,
                        "f" * 40,
                        frozenset({"older.json"}),
                    ),
                )
            ),
            "e" * 40,
            "commit chain is incomplete",
        ),
    ],
)
def test_compact_compare_wrong_head_chain_or_base_fails_closed(
    comparison: bot.CompactComparison,
    branch_sha: str,
    message: str,
) -> None:
    with pytest.raises(bot.HandoffError, match=message):
        bot._compare_with_sha_proof(
            CompareOnlyApi(comparison),
            repository="a-stock/a-stock-deploy",
            base_sha=TARGET_MASTER,
            branch=f"bot/backend-release/{HEAD}",
            branch_sha=branch_sha,
        )


@pytest.mark.parametrize(
    ("comparison", "base_sha", "branch_sha", "message"),
    [
        (
            bot.CompactComparison(
                (
                    bot.CompactComparisonCommit(
                        TARGET_MASTER,
                        TARGET_MASTER,
                        frozenset({"base-self.json"}),
                    ),
                )
            ),
            TARGET_MASTER,
            TARGET_MASTER,
            "contains its base commit",
        ),
        (
            bot.CompactComparison(
                (
                    bot.CompactComparisonCommit(
                        "a" * 40,
                        "b" * 40,
                        frozenset({"cycle-a.json"}),
                    ),
                    bot.CompactComparisonCommit(
                        "b" * 40,
                        "a" * 40,
                        frozenset({"cycle-b.json"}),
                    ),
                )
            ),
            "a" * 40,
            "a" * 40,
            "contains its base commit",
        ),
        (
            bot.CompactComparison(
                (
                    bot.CompactComparisonCommit(
                        "a" * 40,
                        "a" * 40,
                        frozenset({"ordinary-self.json"}),
                    ),
                )
            ),
            TARGET_MASTER,
            "a" * 40,
            "self-parented",
        ),
        (
            bot.CompactComparison(
                (
                    bot.CompactComparisonCommit(
                        "a" * 40,
                        "b" * 40,
                        frozenset({"cycle-a.json"}),
                    ),
                    bot.CompactComparisonCommit(
                        "b" * 40,
                        "d" * 40,
                        frozenset({"cycle-b.json"}),
                    ),
                    bot.CompactComparisonCommit(
                        "d" * 40,
                        "a" * 40,
                        frozenset({"cycle-c.json"}),
                    ),
                )
            ),
            TARGET_MASTER,
            "a" * 40,
            "contains a cycle",
        ),
        (
            bot.CompactComparison(
                (
                    bot.CompactComparisonCommit(
                        "a" * 40,
                        TARGET_MASTER,
                        frozenset({"head.json"}),
                    ),
                    bot.CompactComparisonCommit(
                        TARGET_MASTER,
                        "f" * 40,
                        frozenset({"base.json"}),
                    ),
                )
            ),
            TARGET_MASTER,
            "a" * 40,
            "contains its base commit",
        ),
    ],
)
def test_compact_compare_rejects_self_parent_cycles_and_embedded_base(
    comparison: bot.CompactComparison,
    base_sha: str,
    branch_sha: str,
    message: str,
) -> None:
    with pytest.raises(bot.HandoffError, match=message):
        bot._compare_with_sha_proof(
            CompareOnlyApi(comparison),
            repository="a-stock/a-stock-deploy",
            base_sha=base_sha,
            branch=f"bot/backend-release/{HEAD}",
            branch_sha=branch_sha,
        )


def test_empty_compare_requires_independently_equal_branch_and_master_sha(
    artifacts: dict[str, Any],
) -> None:
    api = FakeApi()
    api.drift_blank_branch_sha = True

    with pytest.raises(bot.HandoffError, match="SHA proof"):
        bot.create_or_reuse_handoff(
            "deploy",
            artifacts["handoff_path"],
            artifacts["output_root"],
            repo_root=ROOT,
            api=api,
        )
    assert api.file_writes == []
    assert api.pulls == []


def test_api_4xx_5xx_and_timeout_are_fixed_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for status in (400, 401, 403, 409, 500, 503):
        api = bot.GiteaApi(
            "x" * 24,
            transport=FixedTransport(status, {"message": TOKEN_MARKER}),
        )
        with pytest.raises(bot.HandoffError, match="rejected"):
            api.branch_sha("a-stock/a-stock-deploy", "master")

    def timeout(*_args, **_kwargs):
        raise socket.timeout("marker should remain internal")

    monkeypatch.setattr(bot.request, "urlopen", timeout)
    with pytest.raises(bot.HandoffError, match="request failed"):
        bot.UrlTransport("x" * 24).request(
            "GET",
            "/repos/a-stock/a-stock-deploy/branches/master",
        )


def test_api_open_pull_response_is_refiltered_to_exact_base_and_head() -> None:
    exact_head = f"bot/backend-release/{HEAD}"
    transport = FixedTransport(
        200,
        [
            {
                "base": {"ref": "master"},
                "head": {"ref": exact_head},
                "html_url": "https://git.a-stock.cc/a-stock/a-stock-deploy/pulls/7",
            },
            {
                "base": {"ref": "other"},
                "head": {"ref": exact_head},
                "html_url": "https://git.a-stock.cc/a-stock/a-stock-deploy/pulls/8",
            },
        ],
    )
    api = bot.GiteaApi("x" * 24, transport=transport)
    assert api.open_pulls(
        "a-stock/a-stock-deploy",
        base="master",
        head=exact_head,
    ) == [
        {
            "base": "master",
            "head": exact_head,
            "html_url": "https://git.a-stock.cc/a-stock/a-stock-deploy/pulls/7",
            "repository": "a-stock/a-stock-deploy",
        }
    ]


def test_token_is_removed_before_validation_and_never_logged_or_persisted(
    artifacts: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = FakeApi()
    original_run = handoff.subprocess.run

    def guarded_run(*args, **kwargs):
        assert bot.TOKEN_ENV not in os.environ
        return original_run(*args, **kwargs)

    def api_factory(token: str):
        assert token == TOKEN_MARKER
        assert bot.TOKEN_ENV not in os.environ
        return api

    monkeypatch.setattr(handoff.subprocess, "run", guarded_run)
    monkeypatch.setattr(bot, "GiteaApi", api_factory)
    monkeypatch.setenv(bot.TOKEN_ENV, TOKEN_MARKER)
    bot.main(
        [
            "ci_create_handoff_pr.py",
            "deploy",
            str(artifacts["output_root"]),
            str(artifacts["handoff_path"]),
        ]
    )
    captured = capsys.readouterr()
    assert TOKEN_MARKER not in captured.out + captured.err
    assert bot.TOKEN_ENV not in os.environ
    assert TOKEN_MARKER.encode() not in artifacts["handoff_path"].read_bytes()
    for files in api.files.values():
        for content in files.values():
            assert TOKEN_MARKER.encode() not in content


@pytest.mark.parametrize("token", ["", "short", "contains whitespace marker"])
def test_missing_or_invalid_token_fails_before_api(
    token: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def forbidden_api(_token: str):
        nonlocal calls
        calls += 1
        raise AssertionError

    monkeypatch.setattr(bot, "GiteaApi", forbidden_api)
    if token:
        monkeypatch.setenv(bot.TOKEN_ENV, token)
    else:
        monkeypatch.delenv(bot.TOKEN_ENV, raising=False)
    with pytest.raises(bot.HandoffError, match="missing or invalid"):
        bot.main(["ci_create_handoff_pr.py", "deploy", "/tmp/root", "/tmp/file"])
    assert calls == 0


def test_workflows_separate_untrusted_contract_gate_from_master_bot() -> None:
    contract = CONTRACT_WORKFLOW.read_text(encoding="utf-8")
    publish = PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    yaml.safe_load(contract)
    yaml.safe_load(publish)

    assert "pull_request:" in contract
    assert "push:" in contract
    assert "branches:\n      - master" in contract
    assert "docs/CONTRACT-FINAL.md" in contract
    assert "contracts/api-route-manifest.json" in contract
    assert "release/schema-verification/**" in contract
    assert "secrets." not in contract
    assert "python3 ci/ci_create_handoff_pr.py" not in contract
    assert "ci_publish_backend_image.sh" not in contract
    assert not any(
        marker in contract
        for marker in ("docker login", "docker push", "ssh ", "kubectl", "migration")
    )
    assert "persist-credentials: false" in contract
    assert "run-${{ gitea.run_id }}-${{ gitea.run_attempt }}" in contract

    assert "pull_request:" not in publish
    assert "push:" in publish
    assert publish.count("secrets.ASTOCK_BACKEND_RELEASE_BOT_TOKEN") == 1
    assert "test \"${{ gitea.ref }}\" = \"refs/heads/master\"" in publish
    assert publish.index("backend_handoff_manifest.py validate") < publish.index(
        "ci_create_handoff_pr.py deploy"
    )
    assert publish.index("ci_create_handoff_pr.py deploy") < publish.index(
        "rm -rf -- \"$manifest_root\""
    )
    assert "rm -rf -- \"$RUNNER_TEMP\"" not in publish


def test_bot_contract_has_no_caller_controlled_repository_base_or_branch() -> None:
    source = (ROOT / "ci/ci_create_handoff_pr.py").read_text(encoding="utf-8")
    assert 'repository="a-stock/a-stock-deploy"' in source
    assert 'repository="a-stock/a-stock-frontend"' in source
    assert 'branch_prefix="bot/backend-release"' in source
    assert 'branch_prefix="bot/backend-contract"' in source
    assert source.count('"master"') >= 4
    assert "force" not in source.casefold()
    assert not any(
        marker in source
        for marker in ("subprocess", "docker", "ssh", "migration upgrade", "merge_pull")
    )


def test_handoff_scripts_compile_and_are_regular_executables() -> None:
    for relative in (
        "ci/backend_handoff_manifest.py",
        "ci/ci_create_handoff_pr.py",
    ):
        path = ROOT / relative
        assert path.is_file() and not path.is_symlink()
        compile(path.read_text(encoding="utf-8"), relative, "exec")
        assert stat.S_IMODE(path.stat().st_mode) in {0o644, 0o755}
