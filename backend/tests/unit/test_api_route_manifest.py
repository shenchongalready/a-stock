from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import APIRouter

from scripts import export_api_route_manifest as manifest
from src.api.router import router as application_router


pytestmark = pytest.mark.unit


def _endpoint() -> dict[str, bool]:
    return {"ok": True}


def _router_with(*routes: tuple[str, str]) -> APIRouter:
    api_router = APIRouter()
    for path, method in routes:
        api_router.add_api_route(path, _endpoint, methods=[method])
    return api_router


def _make_cli_repository(tmp_path: Path, router_source: str) -> tuple[Path, Path]:
    repository = tmp_path / "repository"
    scripts = repository / "scripts"
    api = repository / "src" / "api"
    scripts.mkdir(parents=True)
    api.mkdir(parents=True)
    shutil.copy2(Path(manifest.__file__), scripts / "export_api_route_manifest.py")
    (repository / "src" / "__init__.py").write_text("", encoding="utf-8")
    (api / "__init__.py").write_text("", encoding="utf-8")
    (api / "router.py").write_text(router_source, encoding="utf-8")
    return repository, scripts / "export_api_route_manifest.py"


def _run_cli(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )


def test_application_manifest_is_exact_sorted_unique_and_parameterized() -> None:
    document = manifest.build_manifest(application_router)
    rows = document["routes"]

    assert set(document) == {"schema_version", "routes"}
    assert document["schema_version"] == 1
    assert rows == sorted(rows, key=lambda row: (row["path"], row["method"]))
    assert len({(row["method"], row["path"]) for row in rows}) == len(rows)
    assert all(set(row) == {"method", "path"} for row in rows)
    assert all(row["method"] in manifest.ALLOWED_METHODS for row in rows)
    assert {row["path"] for row in rows if "{" in row["path"]}
    assert {"method": "GET", "path": "/tasks/{task_id}"} in rows


def test_exporter_imports_only_the_router_facade_from_application_code() -> None:
    tree = ast.parse(Path(manifest.__file__).read_text(encoding="utf-8"))
    application_imports = [
        (node.module, tuple(alias.name for alias in node.names))
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("src")
    ]

    assert application_imports == [("src.api.router", ("router",))]


def test_manifest_excludes_ignored_routes_and_rejects_duplicates_and_invalid_routes() -> None:
    api_router = _router_with(
        ("/z/{item_id}", "GET"),
        ("/a", "POST"),
        ("/docs", "GET"),
        ("/options", "OPTIONS"),
        ("/head", "HEAD"),
    )
    assert manifest.build_manifest(api_router)["routes"] == [
        {"method": "POST", "path": "/a"},
        {"method": "GET", "path": "/z/{item_id}"},
    ]

    duplicate_router = _router_with(("/same", "GET"), ("/same", "GET"))
    with pytest.raises(manifest.RouteManifestError, match="duplicate API route"):
        manifest.build_manifest(duplicate_router)

    unsupported_router = _router_with(("/trace", "TRACE"))
    with pytest.raises(manifest.RouteManifestError, match="unsupported API route method"):
        manifest.build_manifest(unsupported_router)

    invalid_path_router = _router_with(("/valid", "GET"))
    invalid_path_router.routes[0].path = "relative"
    with pytest.raises(manifest.RouteManifestError, match="absolute application path"):
        manifest.build_manifest(invalid_path_router)


def test_manifest_recurses_included_router_containers_with_cycle_protection() -> None:
    leaf_router = _router_with(("/nested/{item_id}", "GET"))
    root = SimpleNamespace(routes=[])
    included = SimpleNamespace(
        routes=[
            *leaf_router.routes,
            SimpleNamespace(app=root),
        ]
    )
    root.routes.append(included)

    assert manifest.build_manifest(root)["routes"] == [
        {"method": "GET", "path": "/nested/{item_id}"}
    ]


def test_checked_in_artifact_is_byte_identical_to_live_router() -> None:
    assert manifest.ARTIFACT_PATH.read_bytes() == manifest.render_manifest(application_router)


def test_cli_write_is_deterministic_check_is_read_only_and_cwd_independent(tmp_path: Path) -> None:
    repository, script = _make_cli_repository(
        tmp_path,
        "from fastapi import APIRouter\n"
        "router = APIRouter()\n"
        "async def endpoint(): return {}\n"
        "router.add_api_route('/items/{item_id}', endpoint, methods=['GET'])\n",
    )
    artifact = repository / "contracts" / "api-route-manifest.json"
    outside = tmp_path / "unrelated-cwd"
    outside.mkdir()

    missing = _run_cli(script, "--check", cwd=outside)
    assert missing.returncode != 0
    assert not artifact.exists()

    first_write = _run_cli(script, "--write", cwd=outside)
    assert first_write.returncode == 0, first_write.stderr
    first_bytes = artifact.read_bytes()
    second_write = _run_cli(script, "--write", cwd=tmp_path)
    assert second_write.returncode == 0, second_write.stderr
    assert artifact.read_bytes() == first_bytes

    before_check = artifact.stat().st_mtime_ns
    checked = _run_cli(script, "--check", cwd=outside)
    assert checked.returncode == 0, checked.stderr
    assert artifact.stat().st_mtime_ns == before_check

    both_modes = _run_cli(script, "--write", "--check", cwd=outside)
    assert both_modes.returncode != 0


@pytest.mark.parametrize(
    "router_source",
    [
        "from fastapi import APIRouter\nrouter = APIRouter()\n",
        "from fastapi import APIRouter\n"
        "router = APIRouter()\n"
        "async def endpoint(): return {}\n"
        "router.add_api_route('/items/{item_id}', endpoint, methods=['POST'])\n",
        "from fastapi import APIRouter\n"
        "router = APIRouter()\n"
        "async def endpoint(): return {}\n"
        "router.add_api_route('/items/{item_id}', endpoint, methods=['GET'])\n"
        "router.add_api_route('/extra', endpoint, methods=['GET'])\n",
    ],
    ids=["removed-route", "method-drift", "added-route"],
)
def test_cli_check_detects_router_add_remove_and_method_drift(
    tmp_path: Path,
    router_source: str,
) -> None:
    baseline_source = (
        "from fastapi import APIRouter\n"
        "router = APIRouter()\n"
        "async def endpoint(): return {}\n"
        "router.add_api_route('/items/{item_id}', endpoint, methods=['GET'])\n"
    )
    repository, script = _make_cli_repository(tmp_path, baseline_source)
    artifact = repository / "contracts" / "api-route-manifest.json"
    assert _run_cli(script, "--write", cwd=tmp_path).returncode == 0
    original = artifact.read_bytes()

    (repository / "src" / "api" / "router.py").write_text(router_source, encoding="utf-8")
    drifted = _run_cli(script, "--check", cwd=tmp_path)

    assert drifted.returncode != 0
    assert artifact.read_bytes() == original


def test_cli_check_detects_artifact_tampering_without_rewriting(tmp_path: Path) -> None:
    repository, script = _make_cli_repository(
        tmp_path,
        "from fastapi import APIRouter\nrouter = APIRouter()\n",
    )
    artifact = repository / "contracts" / "api-route-manifest.json"
    assert _run_cli(script, "--write", cwd=tmp_path).returncode == 0
    tampered = json.loads(artifact.read_text(encoding="utf-8"))
    tampered["routes"].append({"method": "GET", "path": "/invented"})
    tampered_bytes = json.dumps(tampered).encode("utf-8")
    artifact.write_bytes(tampered_bytes)

    checked = _run_cli(script, "--check", cwd=tmp_path)

    assert checked.returncode != 0
    assert artifact.read_bytes() == tampered_bytes
