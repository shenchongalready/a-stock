from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path

import pytest

from scripts import export_backend_resolved_versions as resolved


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = ROOT / "pyproject.toml"
LOCK = ROOT / "uv.lock"
DOCKERFILE = ROOT / "docker/Dockerfile"


def test_backend_uses_internal_digest_python_base_without_apt() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert (
        "FROM registry.a-stock.cc/a-stock/a-stock-deploy/python-base@sha256:"
        "f2b969d0e5be512a802bf81d7fa90cd7b48e6601b33363a5a895672098e29bfc AS runtime"
    ) in text
    assert "apt-get" not in text
    assert "python:3.11.15-slim-bookworm" not in text
MOOTDX_WHEEL = (
    ROOT
    / "third_party"
    / "mootdx"
    / "mootdx-0.11.7+astock.1-py3-none-any.whl"
)


def _package_versions() -> dict[str, set[str]]:
    document = tomllib.loads(LOCK.read_text(encoding="utf-8"))
    found: dict[str, set[str]] = {}
    for package in document["package"]:
        found.setdefault(package["name"], set()).add(package["version"])
    return found


def test_pyproject_declares_single_locked_profiles_and_compatibility_bounds() -> None:
    document = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    project = document["project"]
    extras = project["optional-dependencies"]

    assert project["requires-python"] == ">=3.11,<3.12"
    for requirement in (
        "fastapi>=0.136.3,<0.137",
        "starlette>=0.52.1,<0.53",
        "pydantic>=2.13.4,<2.14",
    ):
        assert requirement in project["dependencies"]
    assert "pytest>=9.1.1,<9.2" in extras["test"]
    assert "uv==0.11.16" in extras["test"]
    assert "redis>=7.4.1,<7.5" in extras["infra"]
    assert "mootdx==0.11.7+astock.1" in extras["data"]
    for command_line_dependency in (
        "polars",
        "openpyxl",
        "akshare",
        "prettytable",
        "py-mini-racer",
        "tdxpy",
        "tqdm",
        "mootdx",
    ):
        assert any(
            re.split(r"[<>=!~]", requirement, maxsplit=1)[0]
            == command_line_dependency
            for requirement in extras["data"]
        )

    assert document["tool"]["uv"]["required-version"] == "==0.11.16"
    assert document["tool"]["uv"]["sources"]["mootdx"] == {
        "path": "third_party/mootdx/mootdx-0.11.7+astock.1-py3-none-any.whl"
    }


def test_lock_pins_framework_redis_pytest_uv_and_compatibility_wheel() -> None:
    versions = _package_versions()
    assert versions["fastapi"] == {"0.136.3"}
    assert versions["starlette"] == {"0.52.1"}
    assert versions["pydantic"] == {"2.13.4"}
    assert versions["pytest"] == {"9.1.1"}
    assert versions["redis"] == {"7.4.1"}
    assert versions["uv"] == {"0.11.16"}
    assert versions["mootdx"] == {"0.11.7+astock.1"}

    wheel_hash = hashlib.sha256(MOOTDX_WHEEL.read_bytes()).hexdigest()
    assert wheel_hash == resolved.MOOTDX_WHEEL_SHA256
    lock_source = next(
        package["source"]
        for package in tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]
        if package["name"] == "mootdx"
    )
    assert lock_source == {
        "path": "third_party/mootdx/mootdx-0.11.7+astock.1-py3-none-any.whl"
    }


def test_backend_dockerfile_uses_locked_production_profile_and_layer_order() -> None:
    source = DOCKERFILE.read_text(encoding="utf-8")
    dependency_copy = source.index("COPY pyproject.toml uv.lock README.md")
    dependency_sync = source.index("uv sync --locked --no-install-project")
    application_copy = source.index("COPY src ./src")
    project_sync = source.index("uv sync --locked --no-editable", dependency_sync)

    assert (
        "ghcr.io/astral-sh/uv@sha256:"
        "265d074d08ed8080bc578087ca68a8e94611f9c7be671d40e18b3d3b1ad0dad4"
    ) in source
    assert dependency_copy < dependency_sync < application_copy < project_sync
    assert source.count("--extra ai --extra data --extra infra --extra opt") == 2
    assert "--extra test" not in source
    assert "uv pip check" in source
    assert "pip install" not in source
    assert "PIP_" not in source


def test_resolved_version_evidence_is_stable_and_matches_installed_lock() -> None:
    first = resolved.render_evidence("ci")
    second = resolved.render_evidence("ci")
    assert first == second

    document = json.loads(first)
    assert document["profile"] == "ci"
    assert document["runtime"]["uv"] == "0.11.16"
    assert document["runtime"]["python"].startswith("3.11.")
    assert document["runtime"]["installed"] == {
        "fastapi": "0.136.3",
        "mootdx": "0.11.7+astock.1",
        "pydantic": "2.13.4",
        "pytest": "9.1.1",
        "redis": "7.4.1",
        "starlette": "0.52.1",
    }
    assert document["locked"]["pytest"] == "9.1.1"
    assert document["resolved"]["fastapi"] == "0.136.3"
    assert document["resolved"]["pytest"] == "9.1.1"
    assert document["mootdx_wheel_sha256"] == resolved.MOOTDX_WHEEL_SHA256


def test_resolved_distribution_names_are_cross_platform_canonical() -> None:
    assert (
        resolved._canonical_distribution_name("Py_Mini.Racer")
        == "py-mini-racer"
    )
