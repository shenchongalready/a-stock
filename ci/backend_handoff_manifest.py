#!/usr/bin/env python3
"""Build and verify the deterministic backend release handoff manifest."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
from typing import Any

import backend_release_manifest as release_manifest


SCHEMA_VERSION = 1
SOURCE_REPOSITORY = "a-stock-backend"
CONTRACT_FINAL_PATH = "docs/CONTRACT-FINAL.md"
ROUTE_MANIFEST_PATH = "contracts/api-route-manifest.json"
SCHEMA_VERIFICATION_PREFIX = "release/schema-verification"
DEPLOY_CURRENT_PATH = "releases/backend/current.json"
DEPLOY_HANDOFF_PATH = "releases/backend/handoff.json"
DEPLOY_SCHEMA_PREFIX = "releases/backend/schema-verification"
REVISION_PATTERN = re.compile(r"^[0-9a-f]{40}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

TOP_LEVEL_KEYS = {
    "schema_version",
    "source",
    "release",
    "contracts",
    "migration",
    "deploy",
}
SOURCE_KEYS = {"repository", "revision"}
CONTRACT_KEYS = {"contract_final", "route_manifest"}
ARTIFACT_KEYS = {"path", "sha256"}
MIGRATION_KEYS = {"alembic_head", "schema_verification"}
DEPLOY_KEYS = {"release_manifest", "handoff_manifest", "schema_verification"}


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(2)


def _exact_dict(value: object, keys: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        fail(f"{label} must contain exactly the required fields")
    return value


def _current_revision(repo_root: Path) -> str:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError):
        fail("backend source revision is unavailable")
    revision = completed.stdout.strip()
    if not REVISION_PATTERN.fullmatch(revision):
        fail("backend source revision must be a full lowercase commit SHA")
    return revision


def _require_fixed_regular_file(repo_root: Path, relative: str) -> Path:
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or "." in pure.parts:
        fail("backend handoff source path is unsafe")
    root = repo_root.resolve(strict=True)
    current = root
    for part in pure.parts:
        current /= part
        if current.is_symlink():
            fail(f"backend handoff source must not be a symlink: {relative}")
    if not current.is_file():
        fail(f"backend handoff source must be a regular file: {relative}")
    try:
        current.resolve(strict=True).relative_to(root)
    except (OSError, ValueError):
        fail(f"backend handoff source escapes repository: {relative}")
    return current


def _read_fixed_bytes(repo_root: Path, relative: str) -> bytes:
    candidate = _require_fixed_regular_file(repo_root, relative)
    try:
        return candidate.read_bytes()
    except OSError:
        fail(f"backend handoff source could not be read: {relative}")


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _artifact(repo_root: Path, relative: str) -> dict[str, str]:
    return {"path": relative, "sha256": _sha256(_read_fixed_bytes(repo_root, relative))}


def _schema_source_path(head: str) -> str:
    if not release_manifest.REVISION_VALUE_PATTERN.fullmatch(head):
        fail("backend handoff Alembic head is invalid")
    return f"{SCHEMA_VERIFICATION_PREFIX}/{head}.sql"


def _schema_deploy_path(head: str) -> str:
    if not release_manifest.REVISION_VALUE_PATTERN.fullmatch(head):
        fail("backend handoff Alembic head is invalid")
    return f"{DEPLOY_SCHEMA_PREFIX}/{head}.sql"


def _canonical_bytes(document: dict[str, object]) -> bytes:
    return (
        json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")


def build_document(
    release: dict[str, object],
    *,
    repo_root: Path,
) -> dict[str, object]:
    validated_release = release_manifest.validate_document(release)
    revision = _current_revision(repo_root)
    if validated_release["revision"] != revision:
        fail("backend release revision does not match checked-out source")
    head = str(validated_release["alembic_head"])
    if head != release_manifest.current_alembic_head(repo_root):
        fail("backend release Alembic head is stale")
    schema_source = _schema_source_path(head)
    document: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "source": {
            "repository": SOURCE_REPOSITORY,
            "revision": revision,
        },
        "release": validated_release,
        "contracts": {
            "contract_final": _artifact(repo_root, CONTRACT_FINAL_PATH),
            "route_manifest": _artifact(repo_root, ROUTE_MANIFEST_PATH),
        },
        "migration": {
            "alembic_head": head,
            "schema_verification": _artifact(repo_root, schema_source),
        },
        "deploy": {
            "release_manifest": DEPLOY_CURRENT_PATH,
            "handoff_manifest": DEPLOY_HANDOFF_PATH,
            "schema_verification": _schema_deploy_path(head),
        },
    }
    return validate_document(document, repo_root=repo_root)


def _validate_artifact(
    value: object,
    *,
    expected_path: str,
    repo_root: Path,
    label: str,
) -> dict[str, str]:
    artifact = _exact_dict(value, ARTIFACT_KEYS, label)
    if artifact["path"] != expected_path:
        fail(f"{label} path is invalid")
    digest = artifact["sha256"]
    if not isinstance(digest, str) or not SHA256_PATTERN.fullmatch(digest):
        fail(f"{label} SHA256 is invalid")
    if digest != _sha256(_read_fixed_bytes(repo_root, expected_path)):
        fail(f"{label} SHA256 is stale")
    return {"path": expected_path, "sha256": digest}


def validate_document(
    value: object,
    *,
    repo_root: Path,
) -> dict[str, object]:
    document = _exact_dict(value, TOP_LEVEL_KEYS, "backend handoff manifest")
    if document["schema_version"] != SCHEMA_VERSION:
        fail("backend handoff schema_version must be 1")

    source = _exact_dict(document["source"], SOURCE_KEYS, "backend handoff source")
    if source["repository"] != SOURCE_REPOSITORY:
        fail("backend handoff source repository is invalid")
    revision = source["revision"]
    if not isinstance(revision, str) or not REVISION_PATTERN.fullmatch(revision):
        fail("backend handoff source revision is invalid")
    if revision != _current_revision(repo_root):
        fail("backend handoff source revision is stale")

    release = release_manifest.validate_document(document["release"])
    if release["revision"] != revision:
        fail("backend handoff release revision does not match source")
    head = str(release["alembic_head"])
    if head != release_manifest.current_alembic_head(repo_root):
        fail("backend handoff Alembic head is stale")

    contracts = _exact_dict(
        document["contracts"], CONTRACT_KEYS, "backend handoff contracts"
    )
    validated_contracts = {
        "contract_final": _validate_artifact(
            contracts["contract_final"],
            expected_path=CONTRACT_FINAL_PATH,
            repo_root=repo_root,
            label="backend handoff contract",
        ),
        "route_manifest": _validate_artifact(
            contracts["route_manifest"],
            expected_path=ROUTE_MANIFEST_PATH,
            repo_root=repo_root,
            label="backend handoff route manifest",
        ),
    }

    migration = _exact_dict(
        document["migration"], MIGRATION_KEYS, "backend handoff migration"
    )
    if migration["alembic_head"] != head:
        fail("backend handoff migration head does not match release")
    schema_source = _schema_source_path(head)
    validated_migration = {
        "alembic_head": head,
        "schema_verification": _validate_artifact(
            migration["schema_verification"],
            expected_path=schema_source,
            repo_root=repo_root,
            label="backend handoff schema verification",
        ),
    }

    deploy = _exact_dict(document["deploy"], DEPLOY_KEYS, "backend handoff deploy")
    expected_deploy = {
        "release_manifest": DEPLOY_CURRENT_PATH,
        "handoff_manifest": DEPLOY_HANDOFF_PATH,
        "schema_verification": _schema_deploy_path(head),
    }
    if deploy != expected_deploy:
        fail("backend handoff deploy paths are invalid")

    return {
        "contracts": validated_contracts,
        "deploy": expected_deploy,
        "migration": validated_migration,
        "release": release,
        "schema_version": SCHEMA_VERSION,
        "source": {
            "repository": SOURCE_REPOSITORY,
            "revision": revision,
        },
    }


def load_and_validate(
    path: Path,
    output_root: Path,
    *,
    repo_root: Path,
) -> dict[str, object]:
    release_manifest.validate_target(path, output_root, repo_root=repo_root)
    if path.is_symlink() or not path.is_file():
        fail("backend handoff manifest must be a regular non-symlink file")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        fail("backend handoff manifest is unreadable or invalid JSON")
    validated = validate_document(document, repo_root=repo_root)
    if path.read_bytes() != _canonical_bytes(validated):
        fail("backend handoff manifest is not canonical deterministic JSON")
    return validated


def write_manifest(
    path: Path,
    *,
    output_root: Path,
    release_path: Path,
    repo_root: Path,
) -> dict[str, object]:
    release = release_manifest.load_and_validate(
        release_path,
        output_root,
        repo_root=repo_root,
    )
    document = build_document(release, repo_root=repo_root)
    release_manifest.validate_target(path, output_root, repo_root=repo_root)
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=".backend-handoff-manifest.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(_canonical_bytes(document))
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
        fail("backend handoff manifest could not be written")
    return load_and_validate(path, output_root, repo_root=repo_root)


def main(argv: list[str]) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    if len(argv) != 5 or argv[1] not in {"write", "validate"}:
        fail(
            "usage: backend_handoff_manifest.py "
            "write|validate ROOT RELEASE_MANIFEST HANDOFF_MANIFEST"
        )
    output_root = Path(argv[2])
    release_path = Path(argv[3])
    handoff_path = Path(argv[4])
    if argv[1] == "write":
        document = write_manifest(
            handoff_path,
            output_root=output_root,
            release_path=release_path,
            repo_root=repo_root,
        )
    else:
        release = release_manifest.load_and_validate(
            release_path,
            output_root,
            repo_root=repo_root,
        )
        document = load_and_validate(
            handoff_path,
            output_root,
            repo_root=repo_root,
        )
        if document["release"] != release:
            fail("backend handoff release content does not match release manifest")
    print(f"backend_handoff_manifest=PASS sha256={_sha256(_canonical_bytes(document))}")


if __name__ == "__main__":
    main(sys.argv)
