#!/usr/bin/env python3
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
from typing import Any


REGISTRY_REPOSITORY = (
    "crpi-m2vxznzfd8t47jx5-vpc.cn-hangzhou.personal.cr.aliyuncs.com/"
    "a_stock/astockcc_backend"
)
IMAGE_PATTERN = re.compile(
    rf"^{re.escape(REGISTRY_REPOSITORY)}@sha256:[0-9a-f]{{64}}$"
)
REVISION_PATTERN = re.compile(r"^[0-9a-f]{40}$")
REVISION_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,160}$")
REQUIRED_KEYS = {
    "schema_version",
    "component",
    "repository",
    "image",
    "architecture",
    "revision",
    "alembic_head",
}


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(2)


def _literal_assignment(tree: ast.Module, name: str) -> Any:
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)):
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(target, ast.Name) and target.id == name for target in targets):
            continue
        try:
            return ast.literal_eval(node.value)
        except (TypeError, ValueError):
            fail(f"Alembic {name} must be a literal")
    fail(f"Alembic migration is missing {name}")


def current_alembic_head(repo_root: Path) -> str:
    versions = repo_root / "alembic/versions"
    if versions.is_symlink() or not versions.is_dir():
        fail("Alembic versions directory is unavailable")
    revisions: set[str] = set()
    parents: set[str] = set()
    for candidate in sorted(versions.glob("*.py")):
        if candidate.is_symlink() or not candidate.is_file():
            fail("Alembic migration must be a regular non-symlink file")
        try:
            tree = ast.parse(candidate.read_text(encoding="utf-8"), filename=str(candidate))
        except (OSError, UnicodeError, SyntaxError):
            fail("Alembic migration could not be parsed")
        revision = _literal_assignment(tree, "revision")
        down_revision = _literal_assignment(tree, "down_revision")
        if not isinstance(revision, str) or not REVISION_VALUE_PATTERN.fullmatch(revision):
            fail("Alembic revision is invalid")
        if revision in revisions:
            fail("Alembic revisions must be unique")
        revisions.add(revision)
        if down_revision is None:
            continue
        values = down_revision if isinstance(down_revision, tuple) else (down_revision,)
        if not values or not all(
            isinstance(value, str) and REVISION_VALUE_PATTERN.fullmatch(value)
            for value in values
        ):
            fail("Alembic down_revision is invalid")
        parents.update(values)
    heads = revisions - parents
    if len(heads) != 1:
        fail("repository must have exactly one Alembic head")
    return next(iter(heads))


def validate_document(document: object) -> dict[str, object]:
    if not isinstance(document, dict) or set(document) != REQUIRED_KEYS:
        fail("backend release manifest must contain exactly the required fields")
    if document["schema_version"] != 1:
        fail("backend release manifest schema_version must be 1")
    if document["component"] != "backend":
        fail("backend release manifest component must be backend")
    if document["repository"] != "a-stock-backend":
        fail("backend release manifest repository is invalid")
    image = document["image"]
    if not isinstance(image, str) or not IMAGE_PATTERN.fullmatch(image):
        fail("backend release manifest image must be the VPC repository digest")
    if document["architecture"] != "amd64":
        fail("backend release manifest architecture must be amd64")
    revision = document["revision"]
    if not isinstance(revision, str) or not REVISION_PATTERN.fullmatch(revision):
        fail("backend release manifest revision must be a full lowercase commit SHA")
    alembic_head = document["alembic_head"]
    if not isinstance(alembic_head, str) or not REVISION_VALUE_PATTERN.fullmatch(
        alembic_head
    ):
        fail("backend release manifest Alembic head is invalid")
    return {key: document[key] for key in sorted(REQUIRED_KEYS)}


def _contains_parent_reference(path: Path) -> bool:
    return any(part in {".", ".."} for part in path.parts[1:])


def _require_no_symlink_ancestor(path: Path, *, label: str) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        if current.is_symlink():
            fail(f"{label} must not contain a symlink ancestor")


def validate_output_root(output_root: Path, *, repo_root: Path) -> None:
    if (
        not output_root.is_absolute()
        or output_root == Path(output_root.anchor)
        or _contains_parent_reference(output_root)
    ):
        fail("backend release manifest root must be a controlled absolute directory")
    _require_no_symlink_ancestor(output_root, label="backend release manifest root")
    if not output_root.is_dir():
        fail("backend release manifest root must be an existing directory")
    root_stat = output_root.stat()
    if (
        root_stat.st_uid != os.geteuid()
        or stat.S_IMODE(root_stat.st_mode) != 0o700
    ):
        fail("backend release manifest root ownership or permissions are unsafe")

    canonical_root = output_root.resolve(strict=True)
    canonical_repo = repo_root.resolve(strict=True)
    if canonical_root == canonical_repo or canonical_repo in canonical_root.parents:
        fail("backend release manifest root must not be inside the repository")
    if canonical_root in canonical_repo.parents:
        fail("backend release manifest root must not contain the repository")


def validate_target(path: Path, output_root: Path, *, repo_root: Path) -> None:
    validate_output_root(output_root, repo_root=repo_root)
    if not path.is_absolute() or _contains_parent_reference(path):
        fail("backend release manifest path must be absolute and traversal-free")
    if path == output_root or path.parent != output_root:
        fail("backend release manifest must be a direct child of its controlled root")
    _require_no_symlink_ancestor(path.parent, label="backend release manifest path")
    if path.exists():
        if path.is_symlink() or not path.is_file():
            fail("backend release manifest target must be a regular non-symlink file")
        target_stat = path.stat()
        if target_stat.st_uid != os.geteuid() or target_stat.st_mode & (
            stat.S_IWGRP | stat.S_IWOTH
        ):
            fail("backend release manifest target ownership or permissions are unsafe")


def load_and_validate(
    path: Path,
    output_root: Path,
    *,
    repo_root: Path,
) -> dict[str, object]:
    validate_target(path, output_root, repo_root=repo_root)
    if path.is_symlink() or not path.is_file():
        fail("backend release manifest must be a regular non-symlink file")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        fail("backend release manifest is unreadable or invalid JSON")
    return validate_document(document)


def write_manifest(
    path: Path,
    *,
    output_root: Path,
    image: str,
    revision: str,
    repo_root: Path,
) -> None:
    document = validate_document(
        {
            "schema_version": 1,
            "component": "backend",
            "repository": "a-stock-backend",
            "image": image,
            "architecture": "amd64",
            "revision": revision,
            "alembic_head": current_alembic_head(repo_root),
        }
    )
    validate_target(path, output_root, repo_root=repo_root)
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".backend-release-manifest.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            json.dump(document, handle, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o644)
        os.replace(temp_name, path)
    except OSError:
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
        fail("backend release manifest could not be written")
    load_and_validate(path, output_root, repo_root=repo_root)


def main(argv: list[str]) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    if len(argv) == 4 and argv[1] == "validate":
        output_root = Path(argv[2])
        document = load_and_validate(
            Path(argv[3]),
            output_root,
            repo_root=repo_root,
        )
        if document["alembic_head"] != current_alembic_head(repo_root):
            fail("backend release manifest Alembic head is stale")
    elif len(argv) == 4 and argv[1] == "check-target":
        validate_target(Path(argv[3]), Path(argv[2]), repo_root=repo_root)
    elif len(argv) == 6 and argv[1] == "write":
        write_manifest(
            Path(argv[5]),
            output_root=Path(argv[4]),
            image=argv[2],
            revision=argv[3],
            repo_root=repo_root,
        )
    else:
        fail(
            "usage: backend_release_manifest.py validate ROOT PATH | "
            "check-target ROOT PATH | write IMAGE REVISION ROOT PATH"
        )
    print("backend_release_manifest=PASS")


if __name__ == "__main__":
    main(sys.argv)
