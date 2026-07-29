#!/usr/bin/env python3
"""Create or reuse the exact frontend digest PR in a-stock-deploy."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from frontend_handoff_manifest import validate_handoff
from frontend_release_manifest import validate_manifest

TARGET_REPO = "a-stock/a-stock-deploy"
SOURCE_REPO = "a-stock/a-stock-frontend"
TARGETS = ("releases/frontend/current.json", "releases/frontend/handoff.json")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
FILE_KEYS = {
    "filename",
    "status",
    "additions",
    "deletions",
    "changes",
    "html_url",
    "blob_url",
    "contents_url",
    "raw_url",
    "previous_filename",
}
FILE_STATUSES = {"added", "modified", "deleted", "renamed"}


class SafeFailure(Exception):
    pass


def strict_object(value: Any, keys: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise SafeFailure(f"{label} response shape invalid")
    return value


class Gitea:
    def __init__(self, api: str, token: str) -> None:
        self.api = api.rstrip("/")
        self.token = token

    def request(self, method: str, path: str, payload: Any | None = None) -> Any:
        body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        request = urllib.request.Request(
            f"{self.api}{path}",
            data=body,
            method=method,
            headers={
                "Authorization": f"token {self.token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                raw = response.read(1_000_001)
                if len(raw) > 1_000_000:
                    raise SafeFailure("Gitea response too large")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise SafeFailure(f"Gitea request failed with status {error.code}") from None
        except (OSError, ValueError):
            raise SafeFailure("Gitea request failed safely") from None


def content_payload(data: bytes, message: str, branch: str, blob_sha: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "branch": branch,
        "content": base64.b64encode(data).decode(),
        "message": message,
    }
    if blob_sha is not None:
        payload["sha"] = blob_sha
    return payload


def decode_remote_content(value: Any, path: str) -> tuple[bytes, str] | None:
    if value is None:
        return None
    required = {"name", "path", "sha", "type", "content", "encoding"}
    if not isinstance(value, dict) or not required <= set(value):
        raise SafeFailure("content response shape invalid")
    row = value
    if (
        row["name"] != pathlib.PurePosixPath(path).name
        or row["path"] != path
        or row["type"] != "file"
        or row["encoding"] != "base64"
        or row.get("submodule_git_url") is not None
        or row.get("target") is not None
    ):
        raise SafeFailure("content identity invalid")
    if not isinstance(row["sha"], str) or not SHA_RE.fullmatch(row["sha"]):
        raise SafeFailure("content blob invalid")
    try:
        content = base64.b64decode(row["content"], validate=True)
    except (ValueError, TypeError):
        raise SafeFailure("content encoding invalid") from None
    header = f"blob {len(content)}\0".encode()
    if hashlib.sha1(header + content).hexdigest() != row["sha"]:
        raise SafeFailure("content blob invalid")
    return content, row["sha"]


def branch_sha(api: Gitea, branch: str) -> str | None:
    value = api.request("GET", f"/repos/{TARGET_REPO}/branches/{urllib.parse.quote(branch, safe='')}")
    if value is None:
        return None
    row = strict_object(
        value,
        {
            "name",
            "commit",
            "protected",
            "required_approvals",
            "enable_status_check",
            "status_check_contexts",
            "user_can_push",
            "user_can_merge",
            "effective_branch_protection_name",
        },
        "branch",
    )
    commit = row["commit"]
    if row["name"] != branch or not isinstance(commit, dict):
        raise SafeFailure("branch identity invalid")
    sha = commit.get("id")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise SafeFailure("branch identity invalid")
    return sha


def remote_content(api: Gitea, ref: str, path: str) -> tuple[bytes, str] | None:
    encoded_path = urllib.parse.quote(path, safe="/")
    encoded_ref = urllib.parse.quote(ref, safe="")
    return decode_remote_content(
        api.request("GET", f"/repos/{TARGET_REPO}/contents/{encoded_path}?ref={encoded_ref}"),
        path,
    )


def parent_sha(value: Any) -> str:
    if not isinstance(value, dict):
        raise SafeFailure("branch commit parent invalid")
    sha = value.get("sha", value.get("id"))
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise SafeFailure("branch commit parent invalid")
    return sha


def validate_file_rows(rows: Any, seen_paths: set[str]) -> None:
    if not isinstance(rows, list):
        raise SafeFailure("branch comparison file row invalid")
    for row in rows:
        if not isinstance(row, dict) or not {"filename", "status"} <= set(row):
            raise SafeFailure("branch comparison file row invalid")
        if not set(row) <= FILE_KEYS:
            raise SafeFailure("branch comparison file row invalid")
        filename = row["filename"]
        status = row["status"]
        if not isinstance(filename, str) or status not in FILE_STATUSES or filename in seen_paths:
            raise SafeFailure("branch comparison file row invalid")
        for field in ("additions", "deletions", "changes"):
            if field in row and (not isinstance(row[field], int) or row[field] < 0):
                raise SafeFailure("branch comparison file row invalid")
        if "previous_filename" in row:
            previous_filename = row["previous_filename"]
            if status != "renamed" or not isinstance(previous_filename, str):
                raise SafeFailure("branch comparison file row invalid")
            if previous_filename not in TARGETS:
                raise SafeFailure("branch changed paths invalid")
        if filename not in TARGETS:
            raise SafeFailure("branch changed paths invalid")
        seen_paths.add(filename)


def validate_commit_chain(
    commits: Any,
    base_sha: str,
    head_sha: str,
    *,
    collect_files: bool,
) -> set[str]:
    if not isinstance(commits, list):
        raise SafeFailure("branch comparison drift")
    previous = base_sha
    seen_commits: set[str] = set()
    seen_paths: set[str] = set()
    for row in commits:
        if not isinstance(row, dict):
            raise SafeFailure("branch commit row invalid")
        sha = row.get("sha")
        parents = row.get("parents")
        if (
            not isinstance(sha, str)
            or not SHA_RE.fullmatch(sha)
            or not isinstance(parents, list)
            or len(parents) != 1
        ):
            raise SafeFailure("branch commit row invalid")
        parent = parent_sha(parents[0])
        if sha == parent or sha == base_sha or sha in seen_commits or parent != previous:
            raise SafeFailure("branch commit chain invalid")
        if collect_files:
            if "files" not in row:
                raise SafeFailure("branch commit row invalid")
            validate_file_rows(row["files"], seen_paths)
        seen_commits.add(sha)
        previous = sha
    if (head_sha == base_sha and commits) or (head_sha != base_sha and previous != head_sha):
        raise SafeFailure("branch commit chain invalid")
    return seen_paths


def validate_compact_compare(
    value: dict[str, Any],
    base_sha: str,
    head_sha: str,
    expected_paths: set[str],
) -> None:
    if set(value) != {"commits", "total_commits"}:
        raise SafeFailure("branch comparison drift")
    commits = value["commits"]
    total_commits = value["total_commits"]
    if type(total_commits) is not int or not isinstance(commits, list):
        raise SafeFailure("branch comparison drift")
    if total_commits != len(commits):
        raise SafeFailure("branch comparison drift")
    if total_commits == 0:
        if commits or head_sha != base_sha or expected_paths:
            raise SafeFailure("branch comparison drift")
        return
    if head_sha == base_sha:
        raise SafeFailure("branch comparison drift")
    commit_by_sha: dict[str, str] = {}
    response_order: list[str] = []
    seen_paths: set[str] = set()
    for row in commits:
        if not isinstance(row, dict):
            raise SafeFailure("branch commit row invalid")
        sha = row.get("sha")
        parents = row.get("parents")
        if (
            not isinstance(sha, str)
            or not SHA_RE.fullmatch(sha)
            or not isinstance(parents, list)
            or len(parents) != 1
            or "files" not in row
        ):
            raise SafeFailure("branch commit row invalid")
        parent = parent_sha(parents[0])
        if sha == parent or sha == base_sha or sha in commit_by_sha:
            raise SafeFailure("branch commit chain invalid")
        validate_file_rows(row["files"], seen_paths)
        commit_by_sha[sha] = parent
        response_order.append(sha)
    if not response_order or response_order[0] != head_sha:
        raise SafeFailure("branch commit chain invalid")
    traversal: list[str] = []
    visited: set[str] = set()
    cursor = head_sha
    while cursor != base_sha:
        if cursor in visited or cursor not in commit_by_sha:
            raise SafeFailure("branch commit chain invalid")
        visited.add(cursor)
        traversal.append(cursor)
        cursor = commit_by_sha[cursor]
    if len(visited) != total_commits or traversal != response_order:
        raise SafeFailure("branch commit chain invalid")
    if seen_paths != expected_paths:
        raise SafeFailure("branch changed paths invalid")


def validate_compare(
    value: Any,
    base_sha: str,
    head_sha: str,
    expected_paths: set[str],
) -> None:
    if not isinstance(value, dict):
        raise SafeFailure("branch comparison invalid")
    if "base_commit" not in value and "files" not in value:
        validate_compact_compare(value, base_sha, head_sha, expected_paths)
        return
    base_commit = value.get("base_commit")
    commits = value.get("commits")
    files = value.get("files")
    if (
        not isinstance(base_commit, dict)
        or base_commit.get("sha") != base_sha
        or not isinstance(commits, list)
        or not isinstance(files, list)
    ):
        raise SafeFailure("branch comparison drift")
    validate_commit_chain(commits, base_sha, head_sha, collect_files=False)
    seen_paths: set[str] = set()
    validate_file_rows(files, seen_paths)
    if seen_paths != expected_paths:
        raise SafeFailure("branch changed paths invalid")


def compare_branch(
    api: Gitea,
    branch: str,
    base_sha: str,
    head_sha: str,
    expected_paths: set[str],
) -> None:
    comparison = api.request(
        "GET",
        f"/repos/{TARGET_REPO}/compare/master...{urllib.parse.quote(branch, safe='')}",
    )
    validate_compare(comparison, base_sha, head_sha, expected_paths)


def validate_pull(value: Any, branch: str, head_sha: str) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("state") != "open":
        raise SafeFailure("pull request identity invalid")
    head = value.get("head")
    base = value.get("base")
    if (
        not isinstance(head, dict)
        or not isinstance(base, dict)
        or head.get("ref") != branch
        or head.get("sha") != head_sha
        or base.get("ref") != "master"
    ):
        raise SafeFailure("pull request branch identity invalid")
    url = value.get("html_url")
    if not isinstance(url, str) or not url.startswith(
        "https://git.a-stock.cc/a-stock/a-stock-deploy/pulls/"
    ):
        raise SafeFailure("pull request URL invalid")
    return value


def matching_pulls(value: Any, branch: str, head_sha: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise SafeFailure("pull request response invalid")
    matches: list[dict[str, Any]] = []
    for row in value:
        if not isinstance(row, dict):
            raise SafeFailure("pull request response invalid")
        head = row.get("head")
        base = row.get("base")
        if isinstance(head, dict) and isinstance(base, dict):
            if head.get("ref") == branch and base.get("ref") == "master":
                matches.append(validate_pull(row, branch, head_sha))
    if len(matches) > 1:
        raise SafeFailure("duplicate handoff pull requests")
    return matches


def read_json(path: pathlib.Path) -> tuple[bytes, dict[str, Any]]:
    if path.is_symlink() or not path.is_file():
        raise SafeFailure("manifest input invalid")
    data = path.read_bytes()
    try:
        value = json.loads(data)
    except (ValueError, OSError):
        raise SafeFailure("manifest input invalid") from None
    if not isinstance(value, dict):
        raise SafeFailure("manifest input invalid")
    canonical = (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()
    if data != canonical:
        raise SafeFailure("manifest input is not canonical")
    return data, value


def verify_inputs(args: argparse.Namespace) -> tuple[bytes, bytes, dict[str, Any], str]:
    release_bytes, release = read_json(args.release_manifest)
    handoff_bytes, handoff = read_json(args.handoff_manifest)
    try:
        validate_manifest(release)
        validate_handoff(handoff)
    except ValueError as error:
        raise SafeFailure(str(error)) from None
    revision = handoff.get("source_revision")
    if (
        handoff.get("source_repository") != SOURCE_REPO
        or not isinstance(revision, str)
        or not SHA_RE.fullmatch(revision)
        or release.get("revision") != revision
    ):
        raise SafeFailure("handoff source invalid")
    if handoff.get("release_manifest_sha256") != hashlib.sha256(release_bytes).hexdigest():
        raise SafeFailure("manifest digest binding invalid")
    return release_bytes, handoff_bytes, handoff, revision


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--release-manifest", type=pathlib.Path, required=True)
    parser.add_argument("--handoff-manifest", type=pathlib.Path, required=True)
    args = parser.parse_args()
    release_bytes, handoff_bytes, handoff, revision = verify_inputs(args)

    event = os.environ.get("GITHUB_EVENT_NAME")
    if os.environ.get("GITHUB_REPOSITORY") != SOURCE_REPO or os.environ.get("GITHUB_REF") != "refs/heads/master":
        raise SafeFailure("source workflow identity invalid")
    if event not in {"push", "workflow_dispatch"} or os.environ.get("GITHUB_SHA") != revision:
        raise SafeFailure("source workflow revision invalid")
    token = os.environ.pop("ASTOCK_FRONTEND_RELEASE_BOT_TOKEN", "")
    if not token:
        raise SafeFailure("release bot credential missing")

    api_url = os.environ.get("ASTOCK_GITEA_API_URL", "https://git.a-stock.cc/api/v1")
    if api_url != "https://git.a-stock.cc/api/v1":
        parsed = urllib.parse.urlparse(api_url)
        if os.environ.get("ASTOCK_CI_FAKE_GITEA") != "1" or parsed.hostname not in {"127.0.0.1", "localhost"}:
            raise SafeFailure("Gitea API endpoint invalid")
    api = Gitea(api_url, token)

    # Freeze target master before any branch or content write.
    master_sha = branch_sha(api, "master")
    if master_sha is None:
        raise SafeFailure("target master missing")
    branch = f"bot/frontend-release/{revision}"
    branch_head = branch_sha(api, branch)
    if branch_head is None:
        if branch_sha(api, "master") != master_sha:
            raise SafeFailure("target master drift")
        created = api.request(
            "POST",
            f"/repos/{TARGET_REPO}/branches",
            {"new_branch_name": branch, "old_branch_name": "master"},
        )
        if created is None:
            raise SafeFailure("handoff branch creation drift")
        branch_head = branch_sha(api, branch)
        if branch_head != master_sha:
            raise SafeFailure("handoff branch creation drift")

    desired = dict(zip(TARGETS, (release_bytes, handoff_bytes)))
    master_content = {target: remote_content(api, "master", target) for target in TARGETS}
    branch_content = {target: remote_content(api, branch, target) for target in TARGETS}
    expected_before: set[str] = set()
    for target in TARGETS:
        master_bytes = None if master_content[target] is None else master_content[target][0]
        branch_bytes = None if branch_content[target] is None else branch_content[target][0]
        if branch_bytes not in {master_bytes, desired[target]}:
            raise SafeFailure("handoff branch content drift")
        if branch_bytes != master_bytes:
            expected_before.add(target)
    compare_branch(api, branch, master_sha, branch_head, expected_before)
    if branch_sha(api, "master") != master_sha or branch_sha(api, branch) != branch_head:
        raise SafeFailure("handoff branch prewrite drift")

    pulls_path = (
        f"/repos/{TARGET_REPO}/pulls?state=open&base=master&head="
        f"{urllib.parse.quote('a-stock:' + branch, safe='')}"
    )
    existing_pulls = matching_pulls(api.request("GET", pulls_path), branch, branch_head)

    writes = 0
    for target, content in desired.items():
        remote = remote_content(api, branch, target)
        if remote is not None and remote[0] == content:
            continue
        method = "POST" if remote is None else "PUT"
        encoded_path = urllib.parse.quote(target, safe="/")
        response = api.request(
            method,
            f"/repos/{TARGET_REPO}/contents/{encoded_path}",
            content_payload(
                content,
                f"更新前端发布 {revision}",
                branch,
                None if remote is None else remote[1],
            ),
        )
        if not isinstance(response, dict) or not isinstance(response.get("commit"), dict):
            raise SafeFailure("content write response invalid")
        write_sha = response["commit"].get("sha")
        if not isinstance(write_sha, str) or not SHA_RE.fullmatch(write_sha):
            raise SafeFailure("content write response invalid")
        branch_head = branch_sha(api, branch)
        if branch_head != write_sha:
            raise SafeFailure("content write head drift")
        refreshed = remote_content(api, branch, target)
        if refreshed is None or refreshed[0] != content:
            raise SafeFailure("written content verification failed")
        writes += 1

    # Re-prove immutable master, final branch head, exact files and contents.
    if branch_sha(api, "master") != master_sha:
        raise SafeFailure("target master drift")
    branch_head = branch_sha(api, branch)
    if branch_head is None:
        raise SafeFailure("handoff branch missing")
    expected_after = {
        target
        for target in TARGETS
        if (None if master_content[target] is None else master_content[target][0]) != desired[target]
    }
    compare_branch(api, branch, master_sha, branch_head, expected_after)
    for target, content in desired.items():
        refreshed = remote_content(api, branch, target)
        if refreshed is None or refreshed[0] != content:
            raise SafeFailure("final content verification failed")

    if existing_pulls:
        refreshed_pulls = matching_pulls(api.request("GET", pulls_path), branch, branch_head)
        if len(refreshed_pulls) != 1:
            raise SafeFailure("handoff pull request verification failed")
        pr = refreshed_pulls[0]
    else:
        pr = validate_pull(
            api.request(
                "POST",
                f"/repos/{TARGET_REPO}/pulls",
                {
                    "base": "master",
                    "head": branch,
                    "title": f"发布：前端镜像 {revision[:12]}",
                    "body": (
                        f"来源提交：`{revision}`\n\n"
                        f"发布清单 SHA256：`{handoff['release_manifest_sha256']}`\n\n"
                        f"写入路径：`{TARGETS[0]}`、`{TARGETS[1]}`\n\n"
                        "等待 Deploy Review，禁止自动合并或部署。"
                    ),
                },
            ),
            branch,
            branch_head,
        )

    final_pulls = matching_pulls(api.request("GET", pulls_path), branch, branch_head)
    if len(final_pulls) != 1 or final_pulls[0].get("html_url") != pr.get("html_url"):
        raise SafeFailure("handoff pull request verification failed")
    if branch_sha(api, "master") != master_sha:
        raise SafeFailure("target master drift after pull request")
    if branch_sha(api, branch) != branch_head:
        raise SafeFailure("handoff branch drift after pull request")
    print(f"handoff_status={'REUSED' if existing_pulls and writes == 0 else 'CREATED'}")
    print(f"handoff_pr_url={pr['html_url']}")
    print(f"handoff_writes={writes}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SafeFailure as error:
        print(f"frontend handoff bot: {error}", file=sys.stderr)
        raise SystemExit(1)
    except Exception:
        print("frontend handoff bot: unexpected safe failure", file=sys.stderr)
        raise SystemExit(1)
