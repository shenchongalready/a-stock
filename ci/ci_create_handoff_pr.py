#!/usr/bin/env python3
"""Create or reuse a fixed cross-repository backend handoff pull request."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import socket
import sys
from typing import Any, Protocol
from urllib import error, parse, request

import backend_handoff_manifest as handoff_manifest


API_ORIGIN = "https://git.a-stock.cc"
API_PREFIX = "/api/v1"
TOKEN_ENV = "ASTOCK_BACKEND_RELEASE_BOT_TOKEN"
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9._-]{20,256}$")
REVISION_PATTERN = re.compile(r"^[0-9a-f]{40}$")
MAX_RESPONSE_BYTES = 1_048_576


class HandoffError(RuntimeError):
    """Safe fixed diagnostic for a failed handoff."""


@dataclass(frozen=True)
class CompactComparisonCommit:
    """Unproven commit metadata from Gitea's compact compare response."""

    sha: str
    parent_sha: str
    paths: frozenset[str]


@dataclass(frozen=True)
class CompactComparison:
    """Compact comparison that still requires independent branch SHA proof."""

    commits: tuple[CompactComparisonCommit, ...]


ComparisonResult = tuple[str, set[str]] | CompactComparison


class HandoffApi(Protocol):
    def branch_sha(self, repository: str, branch: str) -> str | None: ...

    def create_branch(
        self, repository: str, branch: str, *, old_branch: str
    ) -> str: ...

    def read_file(
        self,
        repository: str,
        ref: str,
        path: str,
    ) -> RemoteFile | None: ...

    def write_file(
        self,
        repository: str,
        branch: str,
        path: str,
        content: bytes,
        *,
        message: str,
        previous_sha: str | None,
    ) -> None: ...

    def compare(
        self, repository: str, base: str, head: str
    ) -> ComparisonResult: ...

    def open_pulls(
        self, repository: str, *, base: str, head: str
    ) -> list[dict[str, object]]: ...

    def create_pull(
        self,
        repository: str,
        *,
        base: str,
        head: str,
        title: str,
        body: str,
    ) -> dict[str, object]: ...


@dataclass(frozen=True)
class Target:
    repository: str
    branch_prefix: str
    title: str


@dataclass(frozen=True)
class RemoteFile:
    content: bytes
    blob_sha: str


TARGETS = {
    "deploy": Target(
        repository="a-stock/a-stock-deploy",
        branch_prefix="bot/backend-release",
        title="后端发布交接",
    ),
    "frontend": Target(
        repository="a-stock/a-stock-frontend",
        branch_prefix="bot/backend-contract",
        title="后端契约同步",
    ),
}


def fail(message: str) -> None:
    raise HandoffError(message)


def _exact_sha(value: object, label: str) -> str:
    if not isinstance(value, str) or not REVISION_PATTERN.fullmatch(value):
        fail(f"{label} is not a full lowercase commit SHA")
    return value


def _compact_object_sha(document: dict[str, object], label: str) -> str:
    present = [
        document[key]
        for key in ("sha", "id")
        if key in document
    ]
    if not present:
        fail(f"{label} is missing")
    normalized = [_exact_sha(value, label) for value in present]
    if len(set(normalized)) != 1:
        fail(f"{label} fields disagree")
    return normalized[0]


def _comparison_path(value: object) -> str:
    if not isinstance(value, str) or not value or "\\" in value:
        fail("handoff comparison file list is invalid")
    path = PurePosixPath(value)
    if path.is_absolute() or value.startswith("/") or any(
        part in {"", ".", ".."} for part in path.parts
    ):
        fail("handoff comparison file path is unsafe")
    return value


def _json_bytes(document: object) -> bytes:
    return (
        json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")


def _git_blob_sha(content: bytes) -> str:
    header = f"blob {len(content)}\0".encode("ascii")
    return hashlib.sha1(header + content).hexdigest()


def _read_handoff_source(repo_root: Path, relative: str) -> bytes:
    return handoff_manifest._read_fixed_bytes(repo_root, relative)


def _frontend_source_document(
    handoff: dict[str, object],
) -> dict[str, object]:
    contracts = handoff["contracts"]
    assert isinstance(contracts, dict)
    return {
        "artifacts": {
            "contract_final": {
                "path": "contracts/backend/CONTRACT-FINAL.md",
                "sha256": contracts["contract_final"]["sha256"],
            },
            "route_manifest": {
                "path": "contracts/backend/api-route-manifest.json",
                "sha256": contracts["route_manifest"]["sha256"],
            },
        },
        "handoff_schema_version": handoff["schema_version"],
        "schema_version": 1,
        "source": handoff["source"],
    }


def target_files(
    mode: str,
    handoff: dict[str, object],
    *,
    repo_root: Path,
    handoff_bytes: bytes,
) -> dict[str, bytes]:
    if mode == "deploy":
        migration = handoff["migration"]
        deploy = handoff["deploy"]
        assert isinstance(migration, dict) and isinstance(deploy, dict)
        schema = migration["schema_verification"]
        assert isinstance(schema, dict)
        files = {
            str(deploy["release_manifest"]): _json_bytes(handoff["release"]),
            str(deploy["handoff_manifest"]): handoff_bytes,
            str(deploy["schema_verification"]): _read_handoff_source(
                repo_root, str(schema["path"])
            ),
        }
    elif mode == "frontend":
        contracts = handoff["contracts"]
        assert isinstance(contracts, dict)
        contract = contracts["contract_final"]
        route = contracts["route_manifest"]
        assert isinstance(contract, dict) and isinstance(route, dict)
        files = {
            "contracts/backend/CONTRACT-FINAL.md": _read_handoff_source(
                repo_root, str(contract["path"])
            ),
            "contracts/backend/api-route-manifest.json": _read_handoff_source(
                repo_root, str(route["path"])
            ),
            "contracts/backend/SOURCE.json": _json_bytes(
                _frontend_source_document(handoff)
            ),
        }
    else:
        fail("unsupported handoff target")
    expected_prefix = (
        "releases/backend/" if mode == "deploy" else "contracts/backend/"
    )
    if not files or any(
        not path.startswith(expected_prefix)
        or path.startswith("/")
        or ".." in Path(path).parts
        for path in files
    ):
        fail("handoff target file set is unsafe")
    return dict(sorted(files.items()))


class UrlTransport:
    def __init__(self, token: str) -> None:
        self._token = token

    def request(
        self,
        method: str,
        path: str,
        payload: object | None = None,
    ) -> tuple[int, object]:
        if not path.startswith("/repos/") or "://" in path:
            fail("handoff API path is invalid")
        data = None
        headers = {
            "Accept": "application/json",
            "Authorization": f"token {self._token}",
            "Content-Type": "application/json",
            "User-Agent": "a-stock-backend-release-handoff/1",
        }
        if payload is not None:
            data = _json_bytes(payload).rstrip(b"\n")
        api_request = request.Request(
            f"{API_ORIGIN}{API_PREFIX}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with request.urlopen(api_request, timeout=15.0) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                status = int(response.status)
        except error.HTTPError as exc:
            raw = exc.read(MAX_RESPONSE_BYTES + 1)
            status = int(exc.code)
        except (error.URLError, TimeoutError, socket.timeout, OSError):
            fail("handoff API request failed")
        if len(raw) > MAX_RESPONSE_BYTES:
            fail("handoff API response is too large")
        if not raw:
            return status, None
        try:
            return status, json.loads(raw)
        except (UnicodeError, json.JSONDecodeError):
            fail("handoff API response is invalid")


class GiteaApi:
    def __init__(self, token: str, *, transport: UrlTransport | None = None) -> None:
        self._transport = transport or UrlTransport(token)

    @staticmethod
    def _repo(repository: str) -> str:
        if repository not in {
            "a-stock/a-stock-deploy",
            "a-stock/a-stock-frontend",
        }:
            fail("handoff target repository is invalid")
        return "/".join(parse.quote(part, safe="") for part in repository.split("/"))

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: object | None = None,
        expected: set[int],
    ) -> tuple[int, object]:
        status, document = self._transport.request(method, path, payload)
        if status not in expected:
            fail("handoff API rejected the request")
        return status, document

    def branch_sha(self, repository: str, branch: str) -> str | None:
        repo = self._repo(repository)
        encoded = parse.quote(branch, safe="")
        status, document = self._request(
            "GET",
            f"/repos/{repo}/branches/{encoded}",
            expected={200, 404},
        )
        if status == 404:
            return None
        if not isinstance(document, dict):
            fail("handoff branch response is invalid")
        commit = document.get("commit")
        if not isinstance(commit, dict):
            fail("handoff branch response is invalid")
        return _exact_sha(commit.get("id") or commit.get("sha"), "branch revision")

    def create_branch(
        self, repository: str, branch: str, *, old_branch: str
    ) -> str:
        repo = self._repo(repository)
        _status, document = self._request(
            "POST",
            f"/repos/{repo}/branches",
            payload={"new_branch_name": branch, "old_branch_name": old_branch},
            expected={201},
        )
        if not isinstance(document, dict) or not isinstance(
            document.get("commit"), dict
        ):
            fail("handoff branch creation response is invalid")
        commit = document["commit"]
        return _exact_sha(commit.get("id") or commit.get("sha"), "created branch")

    def read_file(
        self,
        repository: str,
        ref: str,
        path: str,
    ) -> RemoteFile | None:
        repo = self._repo(repository)
        encoded_path = parse.quote(path, safe="/")
        query = parse.urlencode({"ref": ref})
        status, document = self._request(
            "GET",
            f"/repos/{repo}/contents/{encoded_path}?{query}",
            expected={200, 404},
        )
        if status == 404:
            return None
        if not isinstance(document, dict) or document.get("encoding") != "base64":
            fail("handoff file response is invalid")
        content = document.get("content")
        blob_sha = document.get("sha")
        if not isinstance(content, str):
            fail("handoff file response is invalid")
        try:
            decoded = base64.b64decode(content, validate=True)
        except (ValueError, TypeError):
            fail("handoff file response is invalid")
        if (
            not isinstance(blob_sha, str)
            or not REVISION_PATTERN.fullmatch(blob_sha)
            or blob_sha != _git_blob_sha(decoded)
        ):
            fail("handoff file blob SHA is invalid")
        return RemoteFile(content=decoded, blob_sha=blob_sha)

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
        repo = self._repo(repository)
        encoded_path = parse.quote(path, safe="/")
        payload = {
            "branch": branch,
            "content": base64.b64encode(content).decode("ascii"),
            "message": message,
        }
        method = "POST"
        expected = {201}
        if previous_sha is not None:
            payload["sha"] = _exact_sha(previous_sha, "handoff previous blob SHA")
            method = "PUT"
            expected = {200}
        self._request(
            method,
            f"/repos/{repo}/contents/{encoded_path}",
            payload=payload,
            expected=expected,
        )

    def compare(
        self, repository: str, base: str, head: str
    ) -> ComparisonResult:
        repo = self._repo(repository)
        comparison = parse.quote(f"{base}...{head}", safe="")
        _status, document = self._request(
            "GET",
            f"/repos/{repo}/compare/{comparison}",
            expected={200},
        )
        if not isinstance(document, dict):
            fail("handoff comparison response is invalid")
        if set(document) == {"commits", "total_commits"}:
            total_commits = document["total_commits"]
            commits = document["commits"]
            if (
                type(total_commits) is not int
                or total_commits < 0
                or not isinstance(commits, list)
                or total_commits != len(commits)
            ):
                fail("handoff compact comparison response is invalid")
            parsed: list[CompactComparisonCommit] = []
            seen_commits: set[str] = set()
            seen_paths: set[str] = set()
            for commit in commits:
                if not isinstance(commit, dict):
                    fail("handoff compact comparison commit is invalid")
                sha = _compact_object_sha(
                    commit,
                    "handoff compact comparison commit",
                )
                parents = commit.get("parents")
                files = commit.get("files")
                if (
                    sha in seen_commits
                    or not isinstance(parents, list)
                    or len(parents) != 1
                    or not isinstance(parents[0], dict)
                    or not isinstance(files, list)
                    or not files
                ):
                    fail("handoff compact comparison commit is invalid")
                parent_sha = _compact_object_sha(
                    parents[0],
                    "handoff compact comparison parent",
                )
                if parent_sha == sha:
                    fail("handoff compact comparison commit is self-parented")
                paths: set[str] = set()
                for item in files:
                    if not isinstance(item, dict):
                        fail("handoff compact comparison file list is invalid")
                    path = _comparison_path(item.get("filename"))
                    if path in paths or path in seen_paths:
                        fail("handoff comparison contains duplicate paths")
                    paths.add(path)
                seen_commits.add(sha)
                seen_paths.update(paths)
                parsed.append(
                    CompactComparisonCommit(
                        sha=sha,
                        parent_sha=parent_sha,
                        paths=frozenset(paths),
                    )
                )
            return CompactComparison(tuple(parsed))
        merge_base = document.get("merge_base_commit")
        files = document.get("files")
        if not isinstance(merge_base, dict) or not isinstance(files, list):
            fail("handoff comparison response is invalid")
        merge_base_sha = _exact_sha(
            merge_base.get("sha") or merge_base.get("id"),
            "handoff merge base",
        )
        changed: set[str] = set()
        for item in files:
            if not isinstance(item, dict):
                fail("handoff comparison file list is invalid")
            changed.add(_comparison_path(item.get("filename")))
        if len(changed) != len(files):
            fail("handoff comparison contains duplicate paths")
        return merge_base_sha, changed

    def open_pulls(
        self, repository: str, *, base: str, head: str
    ) -> list[dict[str, object]]:
        repo = self._repo(repository)
        owner = repository.split("/", 1)[0]
        query = parse.urlencode(
            {"state": "open", "base": base, "head": f"{owner}:{head}", "limit": 50}
        )
        _status, document = self._request(
            "GET",
            f"/repos/{repo}/pulls?{query}",
            expected={200},
        )
        if not isinstance(document, list) or not all(
            isinstance(item, dict) for item in document
        ):
            fail("handoff pull request list is invalid")
        normalized: list[dict[str, object]] = []
        for item in document:
            base_value = item.get("base")
            head_value = item.get("head")
            if not isinstance(base_value, dict) or not isinstance(head_value, dict):
                fail("handoff pull request identity is invalid")
            base_ref = base_value.get("ref")
            head_ref = head_value.get("ref")
            if not isinstance(base_ref, str) or not isinstance(head_ref, str):
                fail("handoff pull request identity is invalid")
            if base_ref == base and head_ref == head:
                normalized.append(
                    {
                        "base": base_ref,
                        "head": head_ref,
                        "html_url": item.get("html_url"),
                        "repository": repository,
                    }
                )
        return normalized

    def create_pull(
        self,
        repository: str,
        *,
        base: str,
        head: str,
        title: str,
        body: str,
    ) -> dict[str, object]:
        repo = self._repo(repository)
        _status, document = self._request(
            "POST",
            f"/repos/{repo}/pulls",
            payload={
                "base": base,
                "body": body,
                "head": head,
                "title": title,
            },
            expected={201},
        )
        if not isinstance(document, dict):
            fail("handoff pull request response is invalid")
        return document


def _pull_url(pull: dict[str, object], repository: str) -> str:
    value = pull.get("html_url")
    prefix = f"{API_ORIGIN}/{repository}/pulls/"
    if not isinstance(value, str) or not value.startswith(prefix):
        fail("handoff pull request URL is invalid")
    suffix = value.removeprefix(prefix)
    if not suffix.isdigit() or int(suffix) <= 0:
        fail("handoff pull request URL is invalid")
    return value


def _validate_remote_branch(
    api: HandoffApi,
    *,
    repository: str,
    base_sha: str,
    branch: str,
    files: dict[str, bytes],
    expected_changed: set[str],
) -> None:
    current_base_sha = api.branch_sha(repository, "master")
    current_branch_sha = api.branch_sha(repository, branch)
    if current_base_sha != base_sha or current_branch_sha is None:
        fail("handoff target master or branch changed during validation")
    merge_base, changed = _compare_with_sha_proof(
        api,
        repository=repository,
        base_sha=base_sha,
        branch=branch,
        branch_sha=current_branch_sha,
    )
    if merge_base != base_sha:
        fail("handoff target master baseline drifted")
    if changed != expected_changed:
        fail("handoff branch contains an unapproved or missing path")
    for path, expected in files.items():
        remote = api.read_file(repository, branch, path)
        if remote is None or remote.content != expected:
            fail("handoff branch content conflicts with expected artifacts")


def _read_files(
    api: HandoffApi,
    *,
    repository: str,
    ref: str,
    paths: set[str],
) -> dict[str, RemoteFile | None]:
    return {
        path: api.read_file(repository, ref, path)
        for path in sorted(paths)
    }


def _same_remote_file(
    left: RemoteFile | None,
    right: RemoteFile | None,
) -> bool:
    return left == right


def _compare_with_sha_proof(
    api: HandoffApi,
    *,
    repository: str,
    base_sha: str,
    branch: str,
    branch_sha: str,
) -> tuple[str, set[str]]:
    comparison = api.compare(repository, "master", branch)
    if isinstance(comparison, CompactComparison):
        commits = comparison.commits
        if not commits:
            if branch_sha != base_sha:
                fail("handoff empty comparison SHA proof failed")
            return base_sha, set()
        commit_by_sha = {commit.sha: commit for commit in commits}
        if len(commit_by_sha) != len(commits):
            fail("handoff compact comparison contains a repeated commit")
        if base_sha in commit_by_sha:
            fail("handoff compact comparison contains its base commit")
        if any(commit.sha == commit.parent_sha for commit in commits):
            fail("handoff compact comparison commit is self-parented")
        if commits[0].sha != branch_sha:
            fail("handoff compact comparison head SHA proof failed")
        visited: list[str] = []
        visited_set: set[str] = set()
        cursor = branch_sha
        while cursor != base_sha:
            if cursor in visited_set:
                fail("handoff compact comparison commit chain contains a cycle")
            commit = commit_by_sha.get(cursor)
            if commit is None:
                fail("handoff compact comparison commit chain is incomplete")
            visited.append(cursor)
            visited_set.add(cursor)
            cursor = commit.parent_sha
        if len(visited) != len(commits):
            fail("handoff compact comparison commit chain is incomplete")
        if visited != [commit.sha for commit in commits]:
            fail("handoff compact comparison commit order is invalid")
        changed = {
            path
            for commit in commits
            for path in commit.paths
        }
        return base_sha, changed
    merge_base, changed = comparison
    if not merge_base:
        if changed or branch_sha != base_sha:
            fail("handoff empty comparison SHA proof failed")
        return base_sha, set()
    return merge_base, changed


def create_or_reuse_handoff(
    mode: str,
    handoff_path: Path,
    output_root: Path,
    *,
    repo_root: Path,
    api: HandoffApi,
) -> dict[str, object]:
    target = TARGETS.get(mode)
    if target is None:
        fail("unsupported handoff target")
    handoff = handoff_manifest.load_and_validate(
        handoff_path,
        output_root,
        repo_root=repo_root,
    )
    handoff_bytes = handoff_path.read_bytes()
    revision = _exact_sha(handoff["source"]["revision"], "handoff source revision")
    branch = f"{target.branch_prefix}/{revision}"
    files = target_files(
        mode,
        handoff,
        repo_root=repo_root,
        handoff_bytes=handoff_bytes,
    )

    base_sha = api.branch_sha(target.repository, "master")
    if base_sha is None:
        fail("handoff target master is unavailable")
    _exact_sha(base_sha, "handoff target master")
    master_files = _read_files(
        api,
        repository=target.repository,
        ref="master",
        paths=set(files),
    )
    expected_changed = {
        path
        for path, content in files.items()
        if master_files[path] is None or master_files[path].content != content
    }
    if not expected_changed:
        fail("handoff contains no changes relative to target master")
    if api.branch_sha(target.repository, "master") != base_sha:
        fail("handoff target master changed during inspection")

    branch_sha = api.branch_sha(target.repository, branch)
    if branch_sha is None:
        created_from = api.create_branch(
            target.repository,
            branch,
            old_branch="master",
        )
        if created_from != base_sha:
            fail("handoff branch was not created from the observed master")
        branch_sha = api.branch_sha(target.repository, branch)
        if branch_sha is None:
            fail("handoff target branch is unavailable after creation")
    _exact_sha(branch_sha, "handoff target branch")
    if api.branch_sha(target.repository, "master") != base_sha:
        fail("handoff target master changed before branch comparison")

    merge_base, current_changed = _compare_with_sha_proof(
        api,
        repository=target.repository,
        base_sha=base_sha,
        branch=branch,
        branch_sha=branch_sha,
    )
    if merge_base != base_sha:
        fail("handoff target master baseline drifted")
    if not current_changed.issubset(expected_changed):
        fail("handoff branch contains an unapproved path")

    branch_files = _read_files(
        api,
        repository=target.repository,
        ref=branch,
        paths=set(files),
    )
    for path, content in files.items():
        branch_file = branch_files[path]
        if branch_file is not None and branch_file.content == content:
            continue
        if not _same_remote_file(branch_file, master_files[path]):
            fail("handoff branch content drifted")
        api.write_file(
            target.repository,
            branch,
            path,
            content,
            message=f"同步后端制品 {revision}",
            previous_sha=(
                branch_file.blob_sha if branch_file is not None else None
            ),
        )
    _validate_remote_branch(
        api,
        repository=target.repository,
        base_sha=base_sha,
        branch=branch,
        files=files,
        expected_changed=expected_changed,
    )
    if api.branch_sha(target.repository, "master") != base_sha:
        fail("handoff target master changed during publication")

    pulls = api.open_pulls(target.repository, base="master", head=branch)
    if len(pulls) > 1:
        fail("multiple open handoff pull requests exist")
    status = "reused"
    if pulls:
        pull = pulls[0]
    else:
        paths = "\n".join(f"- `{path}`" for path in files)
        pull = api.create_pull(
            target.repository,
            base="master",
            head=branch,
            title=f"{target.title}：{revision[:12]}",
            body=(
                f"来源：`a-stock/a-stock-backend@{revision}`\n\n"
                f"交接清单 SHA256："
                f"`{handoff_manifest._sha256(handoff_bytes)}`\n\n"
                f"写入路径：\n{paths}\n\n"
                "本 PR 仅交接已验证制品，不自动合并或部署。"
            ),
        )
        status = "created"
    url = _pull_url(pull, target.repository)
    return {
        "branch": branch,
        "pr_status": status,
        "pr_url": url,
        "repository": target.repository,
        "source_revision": revision,
    }


def _token_from_environment() -> str:
    token = os.environ.pop(TOKEN_ENV, "")
    if not TOKEN_PATTERN.fullmatch(token):
        fail("handoff bot token is missing or invalid")
    return token


def main(argv: list[str]) -> None:
    token = _token_from_environment()
    try:
        if len(argv) != 4:
            fail("usage: ci_create_handoff_pr.py deploy|frontend ROOT HANDOFF")
        mode = argv[1]
        repo_root = Path(__file__).resolve().parents[1]
        result = create_or_reuse_handoff(
            mode,
            Path(argv[3]),
            Path(argv[2]),
            repo_root=repo_root,
            api=GiteaApi(token),
        )
    finally:
        token = ""
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main(sys.argv)
    except HandoffError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from None
