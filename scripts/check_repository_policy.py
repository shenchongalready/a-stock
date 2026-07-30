#!/usr/bin/env python3
"""Fail-closed repository boundary and frozen-source verification."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Iterable


CANONICAL_MANIFEST_SHA256 = (
    "57a3a0a57fc665c8fdea4ccbc937e38927358cf505675a838152be19312cefc5"
)
CANONICAL_SOURCE_SHA = "58aaafca6c33b667b2fd2c4e2e187a33e7b634e6"
CANONICAL_ENTRY_COUNT = 1502
IMMUTABLE_IMPORT_BASELINE = "4cd278c2c88019f90495effc0dd635b254dce8a3"

ROLE_SPECS = {
    "agents/architect.md": {
        "role_id": "backend-architect",
        "worktree": "/Users/shen/project/a-stock-backend-architect",
        "permissions": "specification-docs, exact-sha-review, integration-order",
        "git_write": "architecture-docs-and-approved-integration",
        "business_code_write": "false",
        "realdb_write": "false",
    },
    "agents/developer-a.md": {
        "role_id": "backend-developer-a",
        "worktree": "/Users/shen/project/a-stock-backend-developer-a",
        "permissions": "backend-code, unit-tests, task-branch, pull-request",
        "git_write": "assigned-task-branch-only",
        "business_code_write": "true",
        "realdb_write": "false",
    },
    "agents/developer-b.md": {
        "role_id": "backend-developer-b",
        "worktree": "/Users/shen/project/a-stock-backend-developer-b",
        "permissions": "backend-code, unit-tests, task-branch, pull-request",
        "git_write": "assigned-task-branch-only",
        "business_code_write": "true",
        "realdb_write": "false",
    },
    "agents/realdb-verifier.md": {
        "role_id": "backend-realdb-verifier",
        "worktree": "/Users/shen/project/a-stock-backend",
        "permissions": (
            "reviewed-master-nonproduction-realdb-verification, evidence-reporting, "
            "exact-test-teardown"
        ),
        "git_write": "false",
        "business_code_write": "false",
        "realdb_write": "local-disposable-or-explicit-nonproduction-only",
    },
}

STATIC_GOVERNANCE_PATHS = {
    "AGENTS.md",
    "agents/COMMON.md",
    *ROLE_SPECS,
    "README.md",
    "docs/README.md",
    "docs/TASKS.md",
    "docs/ARCHITECTURE.md",
    "docs/CODE-STANDARDS.md",
    "docs/API-ENDPOINT-GUIDE.md",
    "docs/CONTRACT-FINAL.md",
    ".gitea/pull_request_template.md",
    "Makefile",
    "scripts/check_repository_policy.py",
    "tests/unit/test_repository_policy.py",
}
APPROVED_WORKFLOW_PATHS = {
    ".gitea/workflows/backend-ci.yml",
    ".gitea/workflows/backend-contract-handoff.yml",
    ".gitea/workflows/backend-publish.yml",
}

CHINESE_FIRST_PATHS = {
    "AGENTS.md",
    "agents/COMMON.md",
    *ROLE_SPECS,
    "README.md",
    "docs/README.md",
    "docs/TASKS.md",
    "docs/ARCHITECTURE.md",
    "docs/CODE-STANDARDS.md",
    "docs/API-ENDPOINT-GUIDE.md",
    ".gitea/issue_template/task.md",
    ".gitea/issue_template/bug.md",
    ".gitea/pull_request_template.md",
}

ROLE_REQUIRED_METADATA = {
    "role_id",
    "worktree",
    "permissions",
    "git_write",
    "business_code_write",
    "realdb_write",
}
ROLE_REQUIRED_HEADINGS = {
    "## 权限边界",
    "## 首次接入",
    "## 日常流程",
    "## 验收接口",
    "## 禁止事项",
}

CODE_STANDARDS_PATH = "docs/CODE-STANDARDS.md"
SHARED_CODE_STANDARDS_URL = (
    "https://git.a-stock.cc/a-stock/a-stock-"
    "deploy/src/commit/"
    "b46e1f45494d56b274041a1c6f0d99656fdb605f/docs/CODE-STANDARDS.md"
)
BACKEND_STANDARD_REQUIRED_SECTIONS = (
    "## 1. 继承、规范词与真相层级",
    "## 2. 开工前设计门",
    "## 3. Python、SQL 与 API 契约",
    "## 4. 数据真实性、PIT 与前复权",
    "## 5. 状态写入与任务生命周期",
    "### Dramatiq 六队列与 scheduler",
    "## 6. Migration、索引与统计",
    "### RealDB 与生产迁移权限边界",
    "## 7. 依赖、资源与外部系统",
    "## 8. 简洁性与唯一真相",
    "## 9. Backend 全链路性能",
    "## 10. 测试、证据与 Review",
    "## 11. 文档、工具采用与豁免",
)
CODE_STANDARDS_LOCAL_LINKS = {
    "AGENTS.md": "docs/CODE-STANDARDS.md",
    "README.md": "docs/CODE-STANDARDS.md",
    "agents/COMMON.md": "../docs/CODE-STANDARDS.md",
    **{
        role_path: "../docs/CODE-STANDARDS.md"
        for role_path in ROLE_SPECS
    },
}

DOCUMENTATION_REQUIRED_PATHS = {
    "docs/README.md",
    "docs/TASKS.md",
    "docs/ARCHITECTURE.md",
    "docs/CODE-STANDARDS.md",
    "docs/API-ENDPOINT-GUIDE.md",
    "docs/CONTRACT-FINAL.md",
}
DOCUMENTATION_REQUIRED_DIRECTORIES = {
    "docs/licenses",
}
DOCUMENTATION_REQUIRED_SECTIONS = {
    "docs/README.md": (
        "## 文档唯一入口",
        "## 模块与 Owner",
        "## 变更规则",
    ),
    "docs/TASKS.md": (
        "## API 与契约",
        "## 数据与迁移",
        "## Worker 与 scheduler",
        "## 研究与量化",
        "## 账户与核算",
        "## 新闻与外部 Provider",
        "## 工程治理",
    ),
    "docs/ARCHITECTURE.md": (
        "## 1. 系统边界",
        "## 2. 分层与依赖方向",
        "## 3. HTTP 与契约",
        "## 4. 数据与迁移",
        "## 5. Worker、scheduler 与 TaskRun",
        "## 6. 领域模块",
        "## 7. 派生数据与 last-good",
        "## 8. 外部资源与安全",
        "## 9. 验证与发布交接",
    ),
}
DOCUMENTATION_FORBIDDEN_PATHS = {
    "docs/BACKEND_TODO.md",
    "docs/BACKEND_BUGS.md",
    "docs/BACKEND_MASTER.md",
    "docs/BACKEND-MASTER.md",
    "docs/ROADMAP.md",
    "docs/FRONTEND_BACKEND_HANDOFF.md",
    "docs/FE-HANDOFF-026-contract-snapshot.md",
}
DOCUMENTATION_FORBIDDEN_PREFIXES = (
    "docs/plans/",
    "docs/archive/",
    "docs/audits/",
)
DOCUMENTATION_LEGACY_REFERENCES = (
    "docs/plans",
    "docs/archive",
    "docs/audits",
    "BACKEND_TODO.md",
    "BACKEND_BUGS.md",
    "BACKEND_MASTER.md",
    "BACKEND-MASTER.md",
    "ROADMAP.md",
    "FRONTEND_BACKEND_HANDOFF.md",
    "FE-HANDOFF-026-contract-snapshot.md",
)
DOCUMENTATION_LEGACY_WORKFLOW_MARKERS = (
    "本地 master 是权威",
    "origin 严重过期",
    "一时一个 git 操作者",
    "最后裸推 master",
)
TASK_HEADING_RE = re.compile(r"(?m)^### ([A-Z][A-Z0-9-]+)\s*$")
TASK_STATUS_RE = re.compile(r"(?m)^- 状态：([A-Z][A-Z0-9_-]+)\s*$")
MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]\n]*\]\(([^)\n]+)\)")
FENCED_CODE_RE = re.compile(r"(?ms)^```.*?^```[ \t]*$")
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
CONTRACT_SECTION_RE = re.compile(r"(?m)^## ([^\n]+)$")
CONTRACT_TARGET_MARKERS = ("待上线", "目标契约", "未上线")
CONTRACT_TASK_REFERENCE_RE = re.compile(
    r"(?m)^> 未完成任务：`([A-Z][A-Z0-9-]+)`；"
)
TASK_TERMINAL_STATUSES = {
    "PASS",
    "CLOSED",
    "CANCELLED",
    "DONE",
    "COMPLETED",
}

TRANSIENT_DIRS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "node_modules",
}
TRACKED_FORBIDDEN_COMPONENTS = {
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "node_modules",
    "pycache",
}

# Kept split in source so the governance implementation itself does not look
# like a role file bearing a provider/model name.
MODEL_MARKERS = ("clau" "de", "co" "dex")
LOCAL_PATH_RE = re.compile(r"/(?:Users|home)/[^\s`|'\"<>]+")
ROLE_ID_RE = re.compile(r"^[a-z][a-z0-9-]*$")
SECRET_FILE_RE = re.compile(
    r"(^\.env(?:\.|$)|.*\.(?:key|pem|p12|pfx)$|"
    r"(?:^|[._-])(?:credential|password|private[._-]?key|secret|token|id_rsa)"
    r"(?:$|[._-]))",
    re.IGNORECASE,
)
SECRET_PATH_EXEMPTIONS = {".env.example"}
DANGEROUS_NEW_PATH_RE = re.compile(
    r"(^|/)(?:\\.ua|backup|backups|logs?|screenshots?|deploy|deployment)"
    r"(?:/|$)",
    re.IGNORECASE,
)
PRODUCTION_CONTROL_PATH_RE = re.compile(
    r"(^|/)(?:"
    r"(?:acr|cloud|prod(?:uction)?|ssh)[._-]?(?:deploy|push|switch|rollback|recovery)"
    r"|(?:deploy|push|switch|rollback|recovery)[._-]?(?:acr|cloud|prod(?:uction)?|ssh)"
    r")(?:$|[./_-])",
    re.IGNORECASE,
)
APPROVED_ROOT_FILES = {
    ".dockerignore",
    ".env.example",
    ".gitattributes",
    ".gitignore",
    ".python-version",
    "AGENTS.md",
    "LICENSE",
    "Makefile",
    "NOTICE",
    "README.md",
    "SOURCE-MANIFEST.json",
    "alembic.ini",
    "compose.dev.yml",
    "pyproject.toml",
    "pytest.ini",
    "uv.lock",
}
APPROVED_DIRECTORY_PREFIXES = (
    "alembic/",
    "ci/",
    "contracts/",
    "data/",
    "docker/",
    "docs/",
    "release/schema-verification/",
    "resources/governance/",
    "scripts/",
    "src/",
    "tests/",
    "third_party/",
)
FORBIDDEN_BOUNDARY_PREFIXES = (
    "docs/plans/",
    "docs/archive/",
    "docs/audits/",
    "web/",
    "web-next/",
)
PRODUCTION_CONTROL_SCAN_PREFIXES = (
    "ci/",
    "scripts/",
    ".gitea/workflows/",
)
PRODUCTION_CONTROL_SCAN_FILES = {"Makefile"}
PRODUCTION_CONTROL_CONTENT_PATTERNS = (
    (
        "docker_registry_publish",
        re.compile(
            r"\bdocker\b[^\n]{0,80}\b(?:login|push)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "remote_production_control",
        re.compile(r"\b(?:ssh|scp|rsync)\b", re.IGNORECASE),
    ),
    (
        "kubernetes_control",
        re.compile(r"\bkubectl\b", re.IGNORECASE),
    ),
    (
        "production_compose_control",
        re.compile(
            r"(?im)^(?=[^\n]*\bdocker\s+compose\b)"
            r"(?=[^\n]*\bprod(?:uction)?\b)[^\n]+$",
        ),
    ),
    (
        "trusted_release_control",
        re.compile(
            r"\b(?:"
            r"trusted[\s_-]+(?:release|rollback|deploy)"
            r"|prod(?:uction)?[\s_-]+(?:release|rollback|deploy)"
            r"|(?:release|rollback|deploy)[\s_-]+prod(?:uction)?"
            r")\b",
            re.IGNORECASE,
        ),
    ),
    (
        "acr_control",
        re.compile(
            r"\b(?:az\s+acr|acr\s+(?:login|push)|"
            r"(?:login|push)\s+[^\n]*\.azurecr\.io)\b",
            re.IGNORECASE,
        ),
    ),
)
PRODUCTION_CONTROL_EXCEPTIONS = {
    "ci/ci_publish_backend_image.sh": {
        "docker_registry_publish",
        "acr_control",
    },
    ".gitea/workflows/backend-publish.yml": {"docker_registry_publish"},
}
CROSS_REPOSITORY_WRITE_ALLOWED_PATHS = {
    "ci/ci_create_" + "handoff_pr.py",
    ".gitea/workflows/backend-contract-handoff.yml",
    ".gitea/workflows/backend-publish.yml",
}
CROSS_REPOSITORY_WRITE_MARKERS = (
    "a-stock/" + "a-stock-deploy",
    "a-stock/" + "a-stock-frontend",
    "ci/ci_create_" + "handoff_pr.py",
)
RUNTIME_READ_ROOTS = ("src", "scripts", "tests")
RUNTIME_READ_METHODS = {"open", "read_bytes", "read_text"}
RUNTIME_READ_CONSTRUCTORS = {"Path", "pathlib.Path", "os.path.join"}
RUNTIME_READ_FIXTURE_EXEMPTIONS = {
    (
        "tests/unit/test_backend_repository_boundaries.py",
        "_negative_runtime_read_fixtures",
    ),
}
PRODUCTION_COMMAND_CALLS = {
    "asyncio.create_subprocess_exec",
    "asyncio.create_subprocess_shell",
    "call",
    "check_call",
    "check_output",
    "create_subprocess_exec",
    "create_subprocess_shell",
    "os.popen",
    "os.system",
    "Popen",
    "run",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.Popen",
    "subprocess.run",
}


def _error(code: str, detail: str) -> str:
    return f"{code}: {detail}"


def _safe_relative_path(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw:
        return None
    if any(ord(character) <= 0x1F or ord(character) == 0x7F for character in raw):
        return None
    path = PurePosixPath(raw)
    if path.is_absolute() or ".." in path.parts or "." in path.parts:
        return None
    return path.as_posix()


def _blob_bytes(path: Path, expected_mode: str) -> bytes:
    if expected_mode == "120000":
        return os.readlink(path).encode("utf-8")
    return path.read_bytes()


def _git_blob_id(payload: bytes) -> str:
    header = f"blob {len(payload)}\0".encode("ascii")
    return hashlib.sha1(header + payload).hexdigest()


def _actual_mode(path: Path) -> str:
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return "120000"
    if not stat.S_ISREG(mode):
        return "unsupported"
    return "100755" if mode & stat.S_IXUSR else "100644"


def load_manifest(root: Path) -> tuple[dict[str, Any] | None, list[str]]:
    path = root / "SOURCE-MANIFEST.json"
    errors: list[str] = []
    if not path.is_file() or path.is_symlink():
        return None, [_error("manifest.missing", "SOURCE-MANIFEST.json 不存在或不是普通文件")]
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if digest != CANONICAL_MANIFEST_SHA256:
        errors.append(
            _error(
                "manifest.sha256",
                f"期望 {CANONICAL_MANIFEST_SHA256}，实际 {digest}",
            )
        )
    try:
        manifest = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(_error("manifest.json", str(exc)))
        return None, errors
    if not isinstance(manifest, dict):
        errors.append(_error("manifest.type", "顶层必须是 object"))
        return None, errors
    return manifest, errors


def _git_output(
    root: Path,
    args: list[str],
    *,
    input_bytes: bytes | None = None,
) -> tuple[bytes | None, str | None]:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), *args],
            check=False,
            capture_output=True,
            input=input_bytes,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, str(exc)
    if completed.returncode != 0:
        detail = os.fsdecode(completed.stderr).strip() or "git 查询失败"
        return None, detail
    return completed.stdout, None


def _baseline_tree(
    root: Path,
    baseline_ref: str,
) -> tuple[dict[str, tuple[str, str]], list[str]]:
    errors: list[str] = []
    _verified, error = _git_output(
        root,
        ["rev-parse", "--verify", f"{baseline_ref}^{{commit}}"],
    )
    if error:
        return {}, [_error("baseline.missing", error)]
    try:
        ancestor = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "merge-base",
                "--is-ancestor",
                baseline_ref,
                "HEAD",
            ],
            check=False,
            capture_output=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {}, [_error("baseline.ancestor_query", str(exc))]
    if ancestor.returncode == 1:
        return {}, [
            _error(
                "baseline.not_ancestor",
                f"{baseline_ref} 不是 HEAD 的祖先",
            )
        ]
    if ancestor.returncode != 0:
        detail = os.fsdecode(ancestor.stderr).strip() or "git merge-base 失败"
        return {}, [_error("baseline.ancestor_query", detail)]

    output, error = _git_output(
        root,
        ["ls-tree", "-r", "-z", "--full-tree", baseline_ref],
    )
    if error:
        return {}, [_error("baseline.tree_query", error)]
    tree: dict[str, tuple[str, str]] = {}
    for record in (output or b"").split(b"\0"):
        if not record:
            continue
        try:
            metadata, raw_path = record.split(b"\t", 1)
            mode, kind, object_id = metadata.decode("ascii").split()
            path = os.fsdecode(raw_path)
        except (ValueError, UnicodeDecodeError) as exc:
            errors.append(_error("baseline.tree_record", str(exc)))
            continue
        safe_path = _safe_relative_path(path)
        if safe_path is None or kind != "blob" or safe_path in tree:
            errors.append(_error("baseline.tree_record", repr(path)))
            continue
        tree[safe_path] = (mode, object_id)
    return tree, errors


def _baseline_blob_payloads(
    root: Path,
    object_ids: set[str],
) -> tuple[dict[str, bytes], list[str]]:
    ordered = sorted(object_ids)
    request = b"".join(object_id.encode("ascii") + b"\n" for object_id in ordered)
    output, error = _git_output(root, ["cat-file", "--batch"], input_bytes=request)
    if error:
        return {}, [_error("baseline.blob_query", error)]
    payload = output or b""
    offset = 0
    blobs: dict[str, bytes] = {}
    errors: list[str] = []
    for expected_id in ordered:
        line_end = payload.find(b"\n", offset)
        if line_end < 0:
            errors.append(_error("baseline.blob_record", expected_id))
            break
        header = payload[offset:line_end].decode("ascii", errors="replace").split()
        offset = line_end + 1
        if len(header) != 3 or header[0] != expected_id or header[1] != "blob":
            errors.append(
                _error(
                    "baseline.blob_record",
                    f"{expected_id}: {' '.join(header)}",
                )
            )
            break
        try:
            size = int(header[2])
        except ValueError:
            errors.append(_error("baseline.blob_record", expected_id))
            break
        blob = payload[offset : offset + size]
        terminator = payload[offset + size : offset + size + 1]
        if len(blob) != size or terminator != b"\n":
            errors.append(_error("baseline.blob_record", expected_id))
            break
        blobs[expected_id] = blob
        offset += size + 1
    if offset != len(payload):
        errors.append(_error("baseline.blob_record", "batch 输出存在尾随字节"))
    return blobs, errors


def validate_manifest_entries(
    root: Path,
    manifest: dict[str, Any],
    *,
    baseline_ref: str = IMMUTABLE_IMPORT_BASELINE,
) -> list[str]:
    """Validate the immutable import commit instead of freezing the live tree."""

    errors: list[str] = []
    entries = manifest.get("entries")
    if manifest.get("repository") != "a-stock-backend":
        errors.append(_error("manifest.repository", "repository 必须为 a-stock-backend"))
    if manifest.get("source_sha") != CANONICAL_SOURCE_SHA:
        errors.append(_error("manifest.source_sha", "来源提交身份漂移"))
    if manifest.get("entry_count") != CANONICAL_ENTRY_COUNT:
        errors.append(
            _error(
                "manifest.entry_count",
                f"期望 {CANONICAL_ENTRY_COUNT}，实际 {manifest.get('entry_count')!r}",
            )
        )
    if not isinstance(entries, list):
        return errors + [_error("manifest.entries", "entries 必须是 array")]
    if len(entries) != CANONICAL_ENTRY_COUNT:
        errors.append(
            _error(
                "manifest.entries.length",
                f"期望 {CANONICAL_ENTRY_COUNT}，实际 {len(entries)}",
            )
        )

    tree, tree_errors = _baseline_tree(root, baseline_ref)
    errors.extend(tree_errors)
    seen_targets: set[str] = set()
    seen_sources: set[str] = set()
    required_keys = {
        "mode",
        "object_id",
        "rule_id",
        "sha256",
        "size",
        "source_path",
        "target_path",
    }
    for index, entry in enumerate(entries):
        label = f"entries[{index}]"
        if not isinstance(entry, dict):
            errors.append(_error("manifest.entry.type", f"{label} 必须是 object"))
            continue
        missing = required_keys - entry.keys()
        if missing:
            errors.append(
                _error("manifest.entry.keys", f"{label} 缺少 {sorted(missing)}")
            )
            continue
        target = _safe_relative_path(entry.get("target_path"))
        source = _safe_relative_path(entry.get("source_path"))
        if target is None or source is None:
            errors.append(_error("manifest.entry.path", f"{label} 路径不安全"))
            continue
        if target in seen_targets:
            errors.append(_error("manifest.entry.duplicate_target", target))
            continue
        if source in seen_sources:
            errors.append(_error("manifest.entry.duplicate_source", source))
        seen_targets.add(target)
        seen_sources.add(source)

        expected_mode = entry.get("mode")
        if expected_mode not in {"100644", "100755", "120000"}:
            errors.append(_error("source.mode.expected", f"{target}: {expected_mode!r}"))
            continue
        actual = tree.get(target)
        if actual is None:
            errors.append(_error("baseline.source_missing", target))
            continue
        actual_mode, actual_object = actual
        if actual_mode != expected_mode:
            errors.append(
                _error(
                    "baseline.source_mode",
                    f"{target}: 期望 {expected_mode}，实际 {actual_mode}",
                )
            )
        if actual_object != entry.get("object_id"):
            errors.append(_error("baseline.source_object_id", target))

    expected_tree = seen_targets | {"SOURCE-MANIFEST.json"}
    missing = sorted(expected_tree - tree.keys())
    unexpected = sorted(tree.keys() - expected_tree)
    if missing:
        errors.append(_error("baseline.tree_missing", repr(missing)))
    if unexpected:
        errors.append(_error("baseline.tree_unexpected", repr(unexpected)))

    object_ids = {
        str(entry["object_id"])
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("object_id"), str)
    }
    blobs, blob_errors = _baseline_blob_payloads(root, object_ids)
    errors.extend(blob_errors)
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        target = _safe_relative_path(entry.get("target_path"))
        object_id = entry.get("object_id")
        if target is None or not isinstance(object_id, str):
            continue
        payload = blobs.get(object_id)
        if payload is None:
            errors.append(_error("baseline.source_blob_missing", target))
            continue
        actual_size = len(payload)
        actual_sha = hashlib.sha256(payload).hexdigest()
        if actual_size != entry.get("size"):
            errors.append(
                _error(
                    "baseline.source_size",
                    f"{target}: 期望 {entry.get('size')!r}，实际 {actual_size}",
                )
            )
        if actual_sha != entry.get("sha256"):
            errors.append(_error("baseline.source_sha256", target))
        if _git_blob_id(payload) != object_id:
            errors.append(_error("baseline.source_object_id", target))
    return errors


def validate_manifest(root: Path) -> tuple[set[str], list[str]]:
    manifest, errors = load_manifest(root)
    if manifest is None:
        return set(), errors
    errors.extend(validate_manifest_entries(root, manifest))
    targets = {
        target
        for item in manifest.get("entries", [])
        if isinstance(item, dict)
        and (target := _safe_relative_path(item.get("target_path"))) is not None
    }
    return targets, errors


def _iter_repository_paths(root: Path) -> Iterable[str]:
    def visit(directory: Path, prefix: PurePosixPath) -> Iterable[str]:
        try:
            entries = sorted(os.scandir(directory), key=lambda item: item.name)
        except OSError:
            return
        for entry in entries:
            if entry.name == ".git":
                if not prefix.parts:
                    continue
                yield (prefix / entry.name).as_posix()
                continue
            if entry.name in TRANSIENT_DIRS:
                continue
            rel = (prefix / entry.name).as_posix()
            if entry.is_symlink():
                yield rel
            elif entry.is_dir(follow_symlinks=False):
                yield from visit(Path(entry.path), prefix / entry.name)
            else:
                yield rel

    yield from visit(root, PurePosixPath())


def _is_allowed_governance_path(path: str) -> bool:
    if path in STATIC_GOVERNANCE_PATHS or path in APPROVED_WORKFLOW_PATHS:
        return True
    if path.startswith(".gitea/issue_template/"):
        suffix = Path(path).suffix.lower()
        return suffix in {".md", ".yml", ".yaml"}
    return False


def _is_approved_backend_path(path: str) -> bool:
    if path in APPROVED_ROOT_FILES or _is_allowed_governance_path(path):
        return True
    return any(path.startswith(prefix) for prefix in APPROVED_DIRECTORY_PREFIXES)


def list_tracked_paths(root: Path) -> tuple[list[str], list[str]]:
    """Return the Git index paths without shell or newline-delimited parsing."""

    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached"],
            check=False,
            capture_output=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [], [_error("repository.tracked_query", str(exc))]
    if completed.returncode != 0:
        stderr = os.fsdecode(completed.stderr).strip() or "git ls-files 失败"
        return [], [_error("repository.tracked_query", stderr)]
    payload = completed.stdout
    if payload and not payload.endswith(b"\0"):
        return [], [_error("repository.tracked_query", "NUL 终止输出不完整")]
    paths: list[str] = []
    seen: set[str] = set()
    for raw_path in payload.split(b"\0"):
        if not raw_path:
            continue
        path = os.fsdecode(raw_path)
        safe_path = _safe_relative_path(path)
        if safe_path is None:
            return [], [_error("repository.tracked_path", repr(path))]
        if safe_path in seen:
            return [], [_error("repository.tracked_duplicate", repr(path))]
        seen.add(safe_path)
        paths.append(safe_path)
    return paths, []


def validate_tracked_paths(root: Path) -> list[str]:
    paths, errors = list_tracked_paths(root)
    if errors:
        return errors
    for path in paths:
        components = {component.casefold() for component in PurePosixPath(path).parts}
        forbidden = sorted(components & TRACKED_FORBIDDEN_COMPONENTS)
        if forbidden:
            errors.append(
                _error(
                    "repository.tracked_transient",
                    f"{path}: 禁止组件 {forbidden}",
                )
            )
        filename = PurePosixPath(path).name
        if path not in SECRET_PATH_EXEMPTIONS and SECRET_FILE_RE.search(filename):
            errors.append(_error("repository.tracked_secret_like_path", path))
        lowered = path.casefold()
        if any(marker in lowered for marker in MODEL_MARKERS):
            errors.append(_error("repository.tracked_model_specific_path", path))
    return errors


def validate_current_branch(root: Path, *, allow_detached: bool = False) -> list[str]:
    """Reject model-specific branches; detached HEAD is opt-in and read-only-safe."""

    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "symbolic-ref", "--quiet", "--short", "HEAD"],
            check=False,
            capture_output=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [_error("repository.branch_query", str(exc))]
    if completed.returncode == 1:
        if not allow_detached:
            return [
                _error(
                    "repository.branch_detached",
                    "默认拒绝 detached HEAD；CI 须显式传 --allow-detached-head",
                )
            ]
        try:
            verified = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "--verify", "HEAD^{commit}"],
                check=False,
                capture_output=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return [_error("repository.branch_query", str(exc))]
        if verified.returncode != 0:
            return [_error("repository.branch_detached", "HEAD 不是可验证 commit")]
        return []
    if completed.returncode != 0:
        stderr = os.fsdecode(completed.stderr).strip() or "git symbolic-ref 失败"
        return [_error("repository.branch_query", stderr)]
    try:
        branch = completed.stdout.decode("utf-8").rstrip("\n")
    except UnicodeDecodeError as exc:
        return [_error("repository.branch_query", str(exc))]
    if not branch or "\n" in branch or "\0" in branch:
        return [_error("repository.branch_name", repr(branch))]
    lowered = branch.casefold()
    if any(marker in lowered for marker in MODEL_MARKERS):
        return [_error("repository.branch_model_specific", branch)]
    return []


def _production_control_content_errors(
    candidate: Path,
    path: str,
) -> list[str]:
    if (
        path not in PRODUCTION_CONTROL_SCAN_FILES
        and not path.startswith(PRODUCTION_CONTROL_SCAN_PREFIXES)
    ):
        return []
    try:
        text = candidate.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [_error("repository.production_control_read", f"{path}: {exc}")]
    fragments = [text]
    if candidate.suffix.casefold() == ".py":
        try:
            tree = ast.parse(text, filename=path)
        except (SyntaxError, ValueError) as exc:
            return [_error("repository.production_control_parse", f"{path}: {exc}")]
        fragments = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fragments.append(node.name)
            elif isinstance(node, ast.Call):
                name = _qualified_name(node.func)
                if name in PRODUCTION_COMMAND_CALLS:
                    segment = ast.get_source_segment(text, node)
                    fragments.append(segment or name or "")
    searchable = "\n".join(fragments)
    errors: list[str] = []
    allowed_labels = PRODUCTION_CONTROL_EXCEPTIONS.get(path, set())
    for label, pattern in PRODUCTION_CONTROL_CONTENT_PATTERNS:
        if pattern.search(searchable) and label not in allowed_labels:
            errors.append(
                _error(
                    "repository.production_control_content",
                    f"{path}: {label}",
                )
            )
    return errors


def _repository_path_safety_errors(
    root: Path,
    path: str,
) -> list[str]:
    errors: list[str] = []
    lower_path = path.casefold()
    if path not in SECRET_PATH_EXEMPTIONS and SECRET_FILE_RE.search(
        PurePosixPath(path).name
    ):
        errors.append(_error("repository.secret_like_path", path))
    if DANGEROUS_NEW_PATH_RE.search(lower_path):
        errors.append(_error("repository.dangerous_path", path))
    if PRODUCTION_CONTROL_PATH_RE.search(lower_path):
        errors.append(_error("repository.production_control_path", path))
    if any(marker in lower_path for marker in MODEL_MARKERS):
        errors.append(_error("repository.model_specific_path", path))
    if any(lower_path.startswith(prefix) for prefix in FORBIDDEN_BOUNDARY_PREFIXES):
        errors.append(_error("repository.boundary_path", path))

    candidate = root / path
    if candidate.is_symlink() or not candidate.is_file():
        errors.append(_error("repository.file_type", path))
        return errors
    errors.extend(_production_control_content_errors(candidate, path))
    if (
        path.startswith(PRODUCTION_CONTROL_SCAN_PREFIXES)
        or path in PRODUCTION_CONTROL_SCAN_FILES
    ):
        try:
            text = candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(
                _error("repository.cross_repository_write_read", f"{path}: {exc}")
            )
        else:
            if (
                any(marker in text for marker in CROSS_REPOSITORY_WRITE_MARKERS)
                and path not in CROSS_REPOSITORY_WRITE_ALLOWED_PATHS
            ):
                errors.append(
                    _error("repository.cross_repository_write", path)
                )
    return errors


def validate_repository_file_set(root: Path, imported: set[str]) -> list[str]:
    errors: list[str] = []
    for path in sorted(imported):
        safe_path = _safe_relative_path(path)
        if safe_path is None:
            errors.append(_error("repository.unsafe_path", repr(path)))
            continue
        candidate = root / safe_path
        if candidate.exists() and candidate.is_dir() and not candidate.is_symlink():
            errors.append(_error("repository.file_type", safe_path))

    for path in _iter_repository_paths(root):
        if _safe_relative_path(path) is None:
            errors.append(_error("repository.unsafe_path", repr(path)))
            continue
        errors.extend(_repository_path_safety_errors(root, path))
        if path in imported:
            continue
        if not _is_approved_backend_path(path):
            errors.append(_error("repository.unapproved_path", path))
    return errors


def _qualified_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        owner = _qualified_name(node.value)
        return f"{owner}.{node.attr}" if owner else node.attr
    return None


def _joined_string_value(node: ast.JoinedStr) -> str:
    fragments: list[str] = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            fragments.append(value.value)
        else:
            fragments.append("*")
    return "".join(fragments)


def _path_expression_values(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [_joined_string_value(node)]
    if isinstance(node, (ast.Name, ast.Attribute)):
        return [""]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left_values = _path_expression_values(node.left)
        right_values = _path_expression_values(node.right)
        return [
            "/".join(
                part
                for part in (
                    left.rstrip("/"),
                    right.lstrip("/"),
                )
                if part
            )
            for left in left_values
            for right in right_values
        ]
    if isinstance(node, ast.Call):
        name = _qualified_name(node.func)
        if name in {"Path", "pathlib.Path", "os.path.join"}:
            values = [""]
            for argument in node.args:
                fragments = _path_expression_values(argument)
                if not fragments:
                    return []
                values = [
                    "/".join(
                        part
                        for part in (
                            prefix.rstrip("/"),
                            fragment.lstrip("/"),
                        )
                        if part
                    )
                    for prefix in values
                    for fragment in fragments
                ]
            return values
    return []


def _forbidden_runtime_root(value: str) -> str | None:
    normalized = value.replace("\\", "/")
    normalized = re.sub(r"/+", "/", normalized).lstrip("./")
    padded = f"/{normalized.strip('/')}/"
    for prefix in FORBIDDEN_BOUNDARY_PREFIXES:
        marker = prefix.strip("/")
        if f"/{marker}/" in padded:
            return prefix
    return None


class _RuntimeReadVisitor(ast.NodeVisitor):
    def __init__(self, relative_path: str) -> None:
        self.relative_path = relative_path
        self.function_stack: list[str] = []
        self.violations: set[str] = set()

    def _is_exempt(self) -> bool:
        return bool(
            self.function_stack
            and (self.relative_path, self.function_stack[-1])
            in RUNTIME_READ_FIXTURE_EXEMPTIONS
        )

    def _check(self, node: ast.AST, values: Iterable[str]) -> None:
        if self._is_exempt():
            return
        for value in values:
            forbidden = _forbidden_runtime_root(value)
            if forbidden:
                self.violations.add(
                    _error(
                        "repository.runtime_boundary_read",
                        f"{self.relative_path}:{getattr(node, 'lineno', 0)}: "
                        f"{forbidden}",
                    )
                )

    def _visit_function(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> None:
        self.function_stack.append(node.name)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = _qualified_name(node.func)
        if name in RUNTIME_READ_CONSTRUCTORS and node.args:
            self._check(node, _path_expression_values(node))
        elif name in {"open", "io.open"} and node.args:
            self._check(node, _path_expression_values(node.args[0]))
        elif (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in RUNTIME_READ_METHODS
        ):
            self._check(node, _path_expression_values(node.func.value))
        self.generic_visit(node)


def runtime_read_boundary_violations(
    source: str,
    relative_path: str,
) -> list[str]:
    try:
        tree = ast.parse(source, filename=relative_path)
    except (SyntaxError, ValueError) as exc:
        return [_error("repository.runtime_boundary_parse", f"{relative_path}: {exc}")]
    visitor = _RuntimeReadVisitor(relative_path)
    visitor.visit(tree)
    return sorted(visitor.violations)


def validate_runtime_read_boundaries(root: Path) -> list[str]:
    errors: list[str] = []
    for prefix in RUNTIME_READ_ROOTS:
        base = root / prefix
        if not base.is_dir() or base.is_symlink():
            continue
        for candidate in sorted(base.rglob("*.py")):
            relative = candidate.relative_to(root).as_posix()
            if candidate.is_symlink() or not candidate.is_file():
                errors.append(_error("repository.runtime_boundary_file", relative))
                continue
            try:
                source = candidate.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as exc:
                errors.append(
                    _error("repository.runtime_boundary_read_error", f"{relative}: {exc}")
                )
                continue
            errors.extend(runtime_read_boundary_violations(source, relative))
    return errors


def _parse_front_matter(text: str, path: str) -> tuple[dict[str, str], list[str]]:
    errors: list[str] = []
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        return {}, [_error("role.metadata", f"{path}: 缺少 YAML 权限头")]
    try:
        end = lines.index("---", 1)
    except ValueError:
        return {}, [_error("role.metadata", f"{path}: 权限头未闭合")]
    metadata: dict[str, str] = {}
    for line in lines[1:end]:
        if not line.strip():
            continue
        if ":" not in line:
            errors.append(_error("role.metadata.line", f"{path}: {line!r}"))
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if key in metadata:
            errors.append(_error("role.metadata.duplicate", f"{path}: {key}"))
        metadata[key] = value
    return metadata, errors


def validate_role_documents(root: Path) -> list[str]:
    errors: list[str] = []
    role_ids: dict[str, str] = {}
    worktrees: dict[str, str] = {}
    for path, expected in ROLE_SPECS.items():
        candidate = root / path
        if not candidate.is_file() or candidate.is_symlink():
            errors.append(_error("role.missing", path))
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(_error("role.read", f"{path}: {exc}"))
            continue
        metadata, parse_errors = _parse_front_matter(text, path)
        errors.extend(parse_errors)
        missing = ROLE_REQUIRED_METADATA - metadata.keys()
        if missing:
            errors.append(_error("role.metadata.required", f"{path}: {sorted(missing)}"))
        role_id = metadata.get("role_id", "")
        worktree = metadata.get("worktree", "")
        for key, expected_value in expected.items():
            if metadata.get(key) != expected_value:
                errors.append(
                    _error(
                        f"role.{key}.expected",
                        f"{path}: 期望 {expected_value!r}，实际 {metadata.get(key)!r}",
                    )
                )
        if not ROLE_ID_RE.fullmatch(role_id):
            errors.append(_error("role.id.format", f"{path}: {role_id!r}"))
        if worktree != expected["worktree"]:
            errors.append(
                _error(
                    "role.worktree.expected",
                    f"{path}: 期望 {expected['worktree']}，实际 {worktree!r}",
                )
            )
        if role_id in role_ids:
            errors.append(
                _error("role.id.duplicate", f"{role_id}: {role_ids[role_id]}, {path}")
            )
        else:
            role_ids[role_id] = path
        if worktree in worktrees:
            errors.append(
                _error(
                    "role.worktree.duplicate",
                    f"{worktree}: {worktrees[worktree]}, {path}",
                )
            )
        else:
            worktrees[worktree] = path
        for key in ROLE_REQUIRED_METADATA - {"role_id", "worktree"}:
            if not metadata.get(key):
                errors.append(_error("role.permission.empty", f"{path}: {key}"))
        for heading in ROLE_REQUIRED_HEADINGS:
            if heading not in text:
                errors.append(_error("role.section", f"{path}: 缺少 {heading}"))
        for heading in BACKEND_STANDARD_REQUIRED_SECTIONS:
            if heading in text:
                errors.append(
                    _error("role.standard_body", f"{path}: 重复工程规范段 {heading}")
                )
    return errors


def validate_code_standards(root: Path) -> list[str]:
    errors: list[str] = []
    candidate = root / CODE_STANDARDS_PATH
    if not candidate.is_file() or candidate.is_symlink():
        return [_error("standards.missing", CODE_STANDARDS_PATH)]
    try:
        text = candidate.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [_error("standards.read", f"{CODE_STANDARDS_PATH}: {exc}")]

    if text.count(SHARED_CODE_STANDARDS_URL) != 1:
        errors.append(
            _error(
                "standards.shared_link",
                "共同规范 exact-SHA 链接必须且只能出现一次",
            )
        )
    for heading in BACKEND_STANDARD_REQUIRED_SECTIONS:
        if text.count(f"{heading}\n") != 1:
            errors.append(
                _error("standards.section", f"{CODE_STANDARDS_PATH}: 缺少或重复 {heading}")
            )

    for path, link in CODE_STANDARDS_LOCAL_LINKS.items():
        linked_file = root / path
        if not linked_file.is_file() or linked_file.is_symlink():
            errors.append(_error("standards.local_link_file", path))
            continue
        try:
            linked_text = linked_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(_error("standards.local_link_read", f"{path}: {exc}"))
            continue
        if linked_text.count(link) != 1:
            errors.append(
                _error(
                    "standards.local_link",
                    f"{path}: {link} 必须且只能出现一次",
                )
            )
    return errors


def validate_documentation_structure(root: Path) -> list[str]:
    """Keep current documentation singular, modular and free of legacy ledgers."""

    errors: list[str] = []
    texts: dict[str, str] = {}
    for path in sorted(DOCUMENTATION_REQUIRED_PATHS):
        candidate = root / path
        if not candidate.is_file() or candidate.is_symlink():
            errors.append(_error("documentation.required", path))
            continue
        try:
            texts[path] = candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(_error("documentation.read", f"{path}: {exc}"))

    for path in sorted(DOCUMENTATION_REQUIRED_DIRECTORIES):
        candidate = root / path
        if (
            not candidate.is_dir()
            or candidate.is_symlink()
            or not any(
                item.is_file() and not item.is_symlink()
                for item in candidate.iterdir()
            )
        ):
            errors.append(_error("documentation.required_directory", path))

    for path, sections in DOCUMENTATION_REQUIRED_SECTIONS.items():
        text = texts.get(path)
        if text is None:
            continue
        for section in sections:
            if text.count(f"{section}\n") != 1:
                errors.append(
                    _error(
                        "documentation.section",
                        f"{path}: 缺少或重复 {section}",
                    )
                )

    for path in sorted(DOCUMENTATION_FORBIDDEN_PATHS):
        candidate = root / path
        if candidate.exists() or candidate.is_symlink():
            errors.append(_error("documentation.legacy_path", path))

    docs_root = root / "docs"
    if docs_root.is_dir() and not docs_root.is_symlink():
        for candidate in docs_root.rglob("*"):
            if candidate.is_dir() and not candidate.is_symlink():
                continue
            path = candidate.relative_to(root).as_posix()
            lowered = path.casefold()
            if any(
                lowered.startswith(prefix.casefold())
                for prefix in DOCUMENTATION_FORBIDDEN_PREFIXES
            ):
                errors.append(_error("documentation.legacy_path", path))
            name = candidate.name.casefold()
            if re.search(r"(?:^|[-_])(?:todo|bugs|master)(?:[-_.]|$)", name):
                errors.append(_error("documentation.legacy_ledger", path))

    scan_paths = {
        "README.md",
        "AGENTS.md",
        "agents/COMMON.md",
        *ROLE_SPECS,
        *(DOCUMENTATION_REQUIRED_PATHS - {"docs/CONTRACT-FINAL.md"}),
    }
    for path in sorted(scan_paths):
        text = texts.get(path)
        if text is None:
            candidate = root / path
            if not candidate.is_file() or candidate.is_symlink():
                continue
            try:
                text = candidate.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                errors.append(_error("documentation.read", f"{path}: {exc}"))
                continue
        for marker in DOCUMENTATION_LEGACY_REFERENCES:
            if marker in text:
                errors.append(
                    _error("documentation.legacy_reference", f"{path}: {marker}")
                )
        for marker in DOCUMENTATION_LEGACY_WORKFLOW_MARKERS:
            if marker in text:
                errors.append(
                    _error("documentation.legacy_workflow", f"{path}: {marker}")
                )

    root_resolved = root.resolve()
    for path, text in sorted(texts.items()):
        without_code = INLINE_CODE_RE.sub("", FENCED_CODE_RE.sub("", text))
        for match in MARKDOWN_LINK_RE.finditer(without_code):
            raw_destination = match.group(1).strip()
            if raw_destination.startswith("<"):
                close = raw_destination.find(">")
                destination = (
                    raw_destination[1:close] if close > 0 else raw_destination
                )
            else:
                destination = raw_destination.split(maxsplit=1)[0]
            if (
                not destination
                or destination.startswith("#")
                or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", destination)
            ):
                continue
            local_path = destination.split("#", 1)[0].split("?", 1)[0]
            if not local_path:
                continue
            if local_path.startswith("/") or "\\" in local_path:
                errors.append(
                    _error(
                        "documentation.local_link_path",
                        f"{path}: {destination}",
                    )
                )
                continue
            candidate = root / PurePosixPath(path).parent / local_path
            try:
                resolved = candidate.resolve()
                resolved.relative_to(root_resolved)
            except (OSError, ValueError):
                errors.append(
                    _error(
                        "documentation.local_link_path",
                        f"{path}: {destination}",
                    )
                )
                continue
            if not candidate.exists() or candidate.is_symlink():
                errors.append(
                    _error(
                        "documentation.local_link_missing",
                        f"{path}: {destination}",
                    )
                )

    tasks_text = texts.get("docs/TASKS.md")
    task_paths: dict[str, int] = {}
    if tasks_text is not None:
        matches = list(TASK_HEADING_RE.finditer(tasks_text))
        for index, match in enumerate(matches):
            task_id = match.group(1)
            task_paths[task_id] = task_paths.get(task_id, 0) + 1
            end = matches[index + 1].start() if index + 1 < len(matches) else len(
                tasks_text
            )
            body = tasks_text[match.end() : end]
            statuses = TASK_STATUS_RE.findall(body)
            if len(statuses) != 1:
                errors.append(
                    _error(
                        "documentation.task_status",
                        f"{task_id}: 状态行数量 {len(statuses)}",
                    )
                )
            elif statuses[0] in TASK_TERMINAL_STATUSES:
                errors.append(
                    _error(
                        "documentation.terminal_task",
                        f"{task_id}: {statuses[0]}",
                    )
                )
        for task_id, count in sorted(task_paths.items()):
            if count != 1:
                errors.append(
                    _error(
                        "documentation.task_duplicate",
                        f"{task_id}: {count}",
                    )
                )

        for path, text in texts.items():
            if path != "docs/TASKS.md" and TASK_STATUS_RE.search(text):
                errors.append(_error("documentation.task_state_outside", path))

    contract_text = texts.get("docs/CONTRACT-FINAL.md")
    if contract_text is not None:
        sections = list(CONTRACT_SECTION_RE.finditer(contract_text))
        for index, section in enumerate(sections):
            heading = section.group(1)
            if not any(marker in heading for marker in CONTRACT_TARGET_MARKERS):
                continue
            end = sections[index + 1].start() if index + 1 < len(sections) else len(
                contract_text
            )
            body = contract_text[section.end() : end]
            references = CONTRACT_TASK_REFERENCE_RE.findall(body)
            if len(references) != 1:
                errors.append(
                    _error(
                        "documentation.contract_task_reference",
                        f"{heading}: 引用数量 {len(references)}",
                    )
                )
                continue
            task_id = references[0]
            if task_paths.get(task_id) != 1:
                errors.append(
                    _error(
                        "documentation.contract_task_missing",
                        f"{heading}: {task_id}",
                    )
                )

    readme = texts.get("docs/README.md", "")
    for link in (
        "TASKS.md",
        "ARCHITECTURE.md",
        "CODE-STANDARDS.md",
        "API-ENDPOINT-GUIDE.md",
        "CONTRACT-FINAL.md",
        "licenses/",
    ):
        if link not in readme:
            errors.append(
                _error(
                    "documentation.entry_link",
                    f"docs/README.md: 缺少 {link}",
                )
            )
    return errors


def validate_agents_router(root: Path) -> list[str]:
    path = root / "AGENTS.md"
    if not path.is_file() or path.is_symlink():
        return [_error("agents.missing", "AGENTS.md")]
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []
    if len(text.encode("utf-8")) > 4096:
        errors.append(_error("agents.router_size", "AGENTS.md 超过 4096 bytes"))
    if "只负责" not in text or "路由" not in text:
        errors.append(_error("agents.router_purpose", "缺少仅路由声明"))
    for role_path in ("agents/COMMON.md", CODE_STANDARDS_PATH, *ROLE_SPECS):
        if role_path not in text:
            errors.append(_error("agents.router_link", f"缺少 {role_path}"))
    forbidden_sections = ROLE_REQUIRED_HEADINGS | {"## 日常权限", "## Review 流程"}
    for heading in forbidden_sections:
        if heading in text:
            errors.append(_error("agents.role_body", f"根路由包含角色正文段 {heading}"))
    return errors


def _allowed_local_paths_for(path: str) -> set[str]:
    if path == "AGENTS.md":
        return {spec["worktree"] for spec in ROLE_SPECS.values()}
    if path in ROLE_SPECS:
        return {ROLE_SPECS[path]["worktree"]}
    return set()


def validate_member_facing_text(root: Path) -> list[str]:
    errors: list[str] = []
    paths = set(CHINESE_FIRST_PATHS)
    template_root = root / ".gitea/issue_template"
    if template_root.is_dir():
        paths.update(
            candidate.relative_to(root).as_posix()
            for candidate in template_root.rglob("*.md")
            if candidate.is_file()
        )
    for path in sorted(paths):
        candidate = root / path
        if not candidate.is_file() or candidate.is_symlink():
            errors.append(_error("docs.missing", path))
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(_error("docs.read", f"{path}: {exc}"))
            continue
        han_count = sum("\u4e00" <= char <= "\u9fff" for char in text)
        if han_count < 20:
            errors.append(_error("docs.chinese_first", f"{path}: 中文内容不足"))
        lowered = text.lower()
        for marker in MODEL_MARKERS:
            if marker in lowered:
                errors.append(_error("docs.model_name", f"{path}: 命中模型专属名称"))
        allowed_local = _allowed_local_paths_for(path)
        for match in LOCAL_PATH_RE.findall(text):
            if match not in allowed_local:
                errors.append(_error("docs.local_absolute_path", f"{path}: {match}"))
    return errors


def validate_makefile(root: Path) -> list[str]:
    path = root / "Makefile"
    if not path.is_file() or path.is_symlink():
        return [_error("makefile.missing", "Makefile")]
    text = path.read_text(encoding="utf-8")
    targets: set[str] = set()
    for line in text.splitlines():
        match = re.match(r"^([A-Za-z0-9_.-]+):(?:\s|$)", line)
        if match and not line.startswith(".PHONY:"):
            targets.add(match.group(1))
    allowed = {"repository-policy", "test-governance", "governance"}
    errors: list[str] = []
    unexpected = targets - allowed
    missing = allowed - targets
    if unexpected:
        errors.append(_error("makefile.target.unapproved", str(sorted(unexpected))))
    if missing:
        errors.append(_error("makefile.target.missing", str(sorted(missing))))
    command_re = re.compile(
        r"(?m)^\s*(alembic\s+upgrade|docker\s+push|kubectl|rsync|scp|ssh)\b",
        re.IGNORECASE,
    )
    for match in command_re.finditer(text):
        errors.append(
            _error("makefile.production_capability", match.group(1).lower())
        )
    return errors


def validate_templates(root: Path) -> list[str]:
    requirements = {
        ".gitea/issue_template/task.md": {
            "精确基线",
            "允许范围",
            "明确禁止",
            "证据分类",
            "RealDB",
            "Teardown",
            "回滚",
        },
        ".gitea/issue_template/bug.md": {
            "精确现场",
            "复现步骤",
            "证据分类",
            "Teardown",
            "回滚",
        },
        ".gitea/pull_request_template.md": {
            "基线 SHA",
            "HEAD SHA",
            "证据",
            "RealDB",
            "运行态",
            "Teardown",
            "回滚",
        },
    }
    errors: list[str] = []
    for path, tokens in requirements.items():
        candidate = root / path
        if not candidate.is_file() or candidate.is_symlink():
            errors.append(_error("template.missing", path))
            continue
        text = candidate.read_text(encoding="utf-8")
        for token in tokens:
            if token not in text:
                errors.append(_error("template.required", f"{path}: 缺少 {token}"))
    config = root / ".gitea/issue_template/config.yml"
    if not config.is_file() or config.is_symlink():
        errors.append(_error("template.missing", ".gitea/issue_template/config.yml"))
    elif "blank_issues_enabled: false" not in config.read_text(encoding="utf-8"):
        errors.append(_error("template.blank_issue", "必须关闭空白 Issue"))
    return errors


def collect_violations(
    root: Path,
    *,
    allow_detached_head: bool = False,
) -> list[str]:
    root = root.resolve()
    errors: list[str] = []
    imported, manifest_errors = validate_manifest(root)
    errors.extend(manifest_errors)
    errors.extend(validate_tracked_paths(root))
    errors.extend(
        validate_current_branch(root, allow_detached=allow_detached_head)
    )
    errors.extend(validate_repository_file_set(root, imported))
    errors.extend(validate_runtime_read_boundaries(root))
    errors.extend(validate_agents_router(root))
    errors.extend(validate_role_documents(root))
    errors.extend(validate_code_standards(root))
    errors.extend(validate_documentation_structure(root))
    errors.extend(validate_member_facing_text(root))
    errors.extend(validate_templates(root))
    errors.extend(validate_makefile(root))
    return sorted(set(errors))


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="验证后端仓边界、角色治理与冻结来源身份"
    )
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="仓库根目录")
    parser.add_argument(
        "--allow-detached-head",
        action="store_true",
        help="仅供已绑定 commit 的 CI 显式允许 detached HEAD",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    violations = collect_violations(
        args.root,
        allow_detached_head=args.allow_detached_head,
    )
    if violations:
        print(f"repository_policy=FAIL violations={len(violations)}")
        for violation in violations:
            print(f"- {violation}")
        return 1
    print(
        "repository_policy=PASS "
        f"manifest_sha256={CANONICAL_MANIFEST_SHA256} "
        f"source_entries={CANONICAL_ENTRY_COUNT} roles={len(ROLE_SPECS)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
