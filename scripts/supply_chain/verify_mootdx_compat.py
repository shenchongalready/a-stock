#!/usr/bin/env python3
"""Verify the A-stock mootdx compatibility wheel in an isolated uv project."""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


COMPAT_VERSION = "0.11.7+astock.1"
COMPAT_FILENAME = "mootdx-0.11.7+astock.1-py3-none-any.whl"
COMPAT_SHA256 = "6d57d5e86a526e33f85a12cbb9a4e078c56aa3de9c2057981771916968863810"
UV_VERSION = "0.11.16"


def run(command: list[str], *, cwd: Path | None = None, env: dict[str, str]) -> None:
    subprocess.run(command, cwd=cwd, env=env, check=True)


def verify(wheel: Path, *, require_machine: str | None) -> None:
    if wheel.is_symlink() or not wheel.is_file():
        raise ValueError("compat wheel must be a regular non-symlink file")
    if wheel.name != COMPAT_FILENAME:
        raise ValueError(f"unexpected compat wheel filename: {wheel.name}")
    actual_sha256 = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if actual_sha256 != COMPAT_SHA256:
        raise ValueError(
            f"compat wheel SHA256 mismatch: expected {COMPAT_SHA256}, "
            f"got {actual_sha256}"
        )

    machine = platform.machine()
    if require_machine is not None and machine != require_machine:
        raise ValueError(
            f"machine mismatch: expected {require_machine}, got {machine}"
        )

    with tempfile.TemporaryDirectory(prefix="mootdx-compat-verify-") as raw:
        root = Path(raw)
        tools_venv = root / "tools"
        project = root / "project"
        project.mkdir()

        base_env = os.environ.copy()
        base_env.pop("PYTHONPATH", None)
        run(
            [sys.executable, "-m", "venv", str(tools_venv)],
            env=base_env,
        )
        tools_python = tools_venv / "bin" / "python"
        run(
            [
                str(tools_python),
                "-m",
                "pip",
                "install",
                "--quiet",
                f"uv=={UV_VERSION}",
            ],
            env=base_env,
        )
        uv = tools_venv / "bin" / "uv"

        pyproject = f"""[project]
name = "mootdx-compat-verification"
version = "0.0.0"
requires-python = ">=3.11,<3.12"
dependencies = [
  "mootdx=={COMPAT_VERSION}",
  "httpx>=0.28,<0.29",
  "tenacity>=9,<10",
]

[tool.uv.sources]
mootdx = {{ path = "{wheel.as_posix()}" }}
"""
        (project / "pyproject.toml").write_text(pyproject, encoding="utf-8")

        uv_env = base_env.copy()
        uv_env["UV_PYTHON"] = sys.executable
        uv_env["UV_PYTHON_DOWNLOADS"] = "never"
        run([str(uv), "--version"], cwd=project, env=uv_env)
        run([str(uv), "lock"], cwd=project, env=uv_env)
        run([str(uv), "lock", "--check"], cwd=project, env=uv_env)
        run([str(uv), "sync", "--locked"], cwd=project, env=uv_env)
        project_python = project / ".venv" / "bin" / "python"
        run(
            [str(uv), "pip", "check", "--python", str(project_python)],
            cwd=project,
            env=uv_env,
        )
        run(
            [
                str(uv),
                "run",
                "--locked",
                "python",
                "-c",
                (
                    "from importlib.metadata import version; "
                    "from mootdx.quotes import Quotes; "
                    f"assert version('mootdx') == '{COMPAT_VERSION}'; "
                    "assert Quotes.__module__.startswith('mootdx.quotes')"
                ),
            ],
            cwd=project,
            env=uv_env,
        )
        lock = (project / "uv.lock").read_text(encoding="utf-8")
        if COMPAT_FILENAME not in lock or COMPAT_VERSION not in lock:
            raise ValueError("uv.lock did not retain the exact local wheel source")

    print(f"machine={machine}")
    print(f"python={platform.python_version()}")
    print(f"uv={UV_VERSION}")
    print(f"artifact_sha256={actual_sha256}")
    print("uv_lock_check=PASS")
    print("uv_sync_locked=PASS")
    print("uv_pip_check=PASS")
    print("mootdx_quotes_import=PASS")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--require-machine")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        verify(args.wheel.resolve(), require_machine=args.require_machine)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"mootdx compatibility verification failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
