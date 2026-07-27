#!/usr/bin/env python3
"""Fail-closed repository boundary and frozen-source verification."""

from __future__ import annotations

import argparse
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
            "reviewed-master-realdb-verification, evidence-reporting, "
            "exact-test-teardown"
        ),
        "git_write": "false",
        "business_code_write": "false",
        "realdb_write": "authorized-gates-only",
    },
}

STATIC_GOVERNANCE_PATHS = {
    "AGENTS.md",
    "agents/COMMON.md",
    *ROLE_SPECS,
    "README.md",
    "docs/ROADMAP.md",
    ".gitea/pull_request_template.md",
    "Makefile",
    "scripts/check_repository_policy.py",
    "tests/unit/test_repository_policy.py",
}

CHINESE_FIRST_PATHS = {
    "AGENTS.md",
    "agents/COMMON.md",
    *ROLE_SPECS,
    "README.md",
    "docs/ROADMAP.md",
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
    r"(?:$|[./_-])",
    re.IGNORECASE,
)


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


def validate_manifest_entries(root: Path, manifest: dict[str, Any]) -> list[str]:
    """Validate content, mode, symlink identity and Git blob identity."""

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

        path = root / target
        if not os.path.lexists(path):
            errors.append(_error("source.missing", target))
            continue
        expected_mode = entry.get("mode")
        if expected_mode not in {"100644", "100755", "120000"}:
            errors.append(_error("source.mode.expected", f"{target}: {expected_mode!r}"))
            continue
        actual_mode = _actual_mode(path)
        if actual_mode != expected_mode:
            errors.append(
                _error(
                    "source.mode",
                    f"{target}: 期望 {expected_mode}，实际 {actual_mode}",
                )
            )
            continue
        try:
            payload = _blob_bytes(path, expected_mode)
        except OSError as exc:
            errors.append(_error("source.read", f"{target}: {exc}"))
            continue
        actual_size = len(payload)
        actual_sha = hashlib.sha256(payload).hexdigest()
        actual_object = _git_blob_id(payload)
        if actual_size != entry.get("size"):
            errors.append(
                _error(
                    "source.size",
                    f"{target}: 期望 {entry.get('size')!r}，实际 {actual_size}",
                )
            )
        if actual_sha != entry.get("sha256"):
            errors.append(_error("source.sha256", target))
        if actual_object != entry.get("object_id"):
            errors.append(_error("source.object_id", target))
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
    if path in STATIC_GOVERNANCE_PATHS:
        return True
    if path.startswith(".gitea/issue_template/"):
        suffix = Path(path).suffix.lower()
        return suffix in {".md", ".yml", ".yaml"}
    return False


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


def validate_repository_file_set(root: Path, imported: set[str]) -> list[str]:
    errors: list[str] = []
    allowed = imported | {"SOURCE-MANIFEST.json"}
    for path in _iter_repository_paths(root):
        if _safe_relative_path(path) is None:
            errors.append(_error("repository.unsafe_path", repr(path)))
            continue
        if path in allowed:
            continue
        lower_path = path.lower()
        if path not in SECRET_PATH_EXEMPTIONS and SECRET_FILE_RE.search(
            Path(path).name
        ):
            errors.append(_error("repository.secret_like_path", path))
        if DANGEROUS_NEW_PATH_RE.search(lower_path):
            errors.append(_error("repository.dangerous_path", path))
        if any(marker in lower_path for marker in MODEL_MARKERS):
            errors.append(_error("repository.model_specific_path", path))
        if not _is_allowed_governance_path(path):
            errors.append(_error("repository.unapproved_path", path))
            continue
        candidate = root / path
        if candidate.is_symlink() or not candidate.is_file():
            errors.append(_error("repository.governance_file_type", path))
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
    for role_path in ("agents/COMMON.md", *ROLE_SPECS):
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
    errors.extend(validate_agents_router(root))
    errors.extend(validate_role_documents(root))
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
