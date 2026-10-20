#!/usr/bin/env python3
"""Export deterministic backend dependency and runtime resolution evidence."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any, Sequence


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = REPOSITORY_ROOT / "uv.lock"
MOOTDX_WHEEL = (
    REPOSITORY_ROOT
    / "third_party"
    / "mootdx"
    / "mootdx-0.11.7+astock.1-py3-none-any.whl"
)
MOOTDX_WHEEL_SHA256 = (
    "6d57d5e86a526e33f85a12cbb9a4e078c56aa3de9c2057981771916968863810"
)
GOVERNED_PACKAGES = (
    "fastapi",
    "mootdx",
    "pydantic",
    "pytest",
    "redis",
    "starlette",
)
UV_VERSION_PATTERN = re.compile(r"^uv (?P<version>[0-9]+\.[0-9]+\.[0-9]+)\b")


class ResolutionEvidenceError(RuntimeError):
    """Raised when lock or runtime evidence is incomplete or inconsistent."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _lock_versions() -> dict[str, str | list[str]]:
    document = tomllib.loads(LOCK_PATH.read_text(encoding="utf-8"))
    versions: dict[str, set[str]] = {}
    for package in document.get("package", []):
        name = str(package["name"]).lower()
        versions.setdefault(name, set()).add(str(package["version"]))
    return {
        name: values[0] if len(values) == 1 else values
        for name, values in (
            (name, sorted(found))
            for name, found in sorted(versions.items())
        )
    }


def _uv_version() -> str:
    adjacent = Path(sys.executable).with_name("uv")
    executable = adjacent if adjacent.is_file() else shutil.which("uv")
    if executable is None:
        raise ResolutionEvidenceError("uv executable is unavailable")
    completed = subprocess.run(
        [executable, "--version"],
        check=True,
        capture_output=True,
        text=True,
    )
    match = UV_VERSION_PATTERN.match(completed.stdout.strip())
    if match is None:
        raise ResolutionEvidenceError("uv version output is invalid")
    return match.group("version")


def _installed_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _canonical_distribution_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _installed_versions() -> dict[str, str]:
    distributions = sorted(
        importlib.metadata.distributions(),
        key=lambda item: _canonical_distribution_name(
            str(item.metadata["Name"])
        ),
    )
    return {
        _canonical_distribution_name(
            str(distribution.metadata["Name"])
        ): distribution.version
        for distribution in distributions
    }


def build_evidence(profile: str) -> dict[str, Any]:
    wheel_sha256 = _sha256(MOOTDX_WHEEL)
    if wheel_sha256 != MOOTDX_WHEEL_SHA256:
        raise ResolutionEvidenceError("mootdx compatibility wheel checksum mismatch")

    locked = _lock_versions()
    installed = {
        name: _installed_version(name)
        for name in GOVERNED_PACKAGES
    }
    for name, version in installed.items():
        if version is None:
            continue
        locked_version = locked.get(name)
        if locked_version != version:
            raise ResolutionEvidenceError(
                f"installed {name}={version} differs from lock={locked_version}"
            )

    return {
        "schema_version": 1,
        "profile": profile,
        "lock_sha256": _sha256(LOCK_PATH),
        "mootdx_wheel_sha256": wheel_sha256,
        "locked": locked,
        "resolved": _installed_versions(),
        "runtime": {
            "implementation": platform.python_implementation(),
            "installed": installed,
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "uv": _uv_version(),
        },
    }


def render_evidence(profile: str) -> bytes:
    return (
        json.dumps(
            build_evidence(profile),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile",
        required=True,
        choices=("development", "ci", "production"),
    )
    parser.add_argument("--output", type=Path)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        rendered = render_evidence(args.profile)
        if args.output is None:
            sys.stdout.buffer.write(rendered)
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_bytes(rendered)
    except (OSError, ResolutionEvidenceError, subprocess.SubprocessError) as exc:
        print(f"backend resolution evidence failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
