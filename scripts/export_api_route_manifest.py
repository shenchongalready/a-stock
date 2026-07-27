#!/usr/bin/env python3
"""Export the deterministic public method/path inventory from the API router."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Sequence


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from fastapi.routing import APIRoute  # noqa: E402

from src.api.router import router  # noqa: E402


SCHEMA_VERSION = 1
ARTIFACT_PATH = REPOSITORY_ROOT / "contracts" / "api-route-manifest.json"
ALLOWED_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
IGNORED_METHODS = frozenset({"HEAD", "OPTIONS"})
IGNORED_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})


class RouteManifestError(ValueError):
    """Raised when the registered route inventory cannot be exported safely."""


def _validate_path(path: object) -> str:
    if not isinstance(path, str) or not path.startswith("/"):
        raise RouteManifestError("API route path must be an absolute application path")
    if any(character.isspace() or ord(character) < 32 for character in path):
        raise RouteManifestError("API route path contains whitespace or control characters")
    if "?" in path or "#" in path:
        raise RouteManifestError("API route path must not contain a query or fragment")
    return path


def iter_api_routes(route_owner: object) -> Iterator[APIRoute]:
    """Yield registered API routes through direct or included-router containers."""

    pending = [route_owner]
    visited_containers: set[int] = set()
    while pending:
        container = pending.pop()
        identity = id(container)
        if identity in visited_containers:
            continue
        visited_containers.add(identity)

        for route in getattr(container, "routes", ()):
            if isinstance(route, APIRoute):
                yield route
                continue
            if hasattr(route, "routes"):
                pending.append(route)
                continue
            nested_app = getattr(route, "app", None)
            if nested_app is not None and hasattr(nested_app, "routes"):
                pending.append(nested_app)


def build_manifest(api_router: object = router) -> dict[str, Any]:
    """Build a validated manifest from registered FastAPI ``APIRoute`` objects."""

    rows: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for route in iter_api_routes(api_router):
        path = _validate_path(route.path)
        if path in IGNORED_PATHS:
            continue

        methods = route.methods or set()
        for raw_method in methods:
            if not isinstance(raw_method, str):
                raise RouteManifestError("API route method must be a string")
            method = raw_method.upper()
            if method in IGNORED_METHODS:
                continue
            if method not in ALLOWED_METHODS:
                raise RouteManifestError(f"unsupported API route method: {method}")

            key = (method, path)
            if key in seen:
                raise RouteManifestError(f"duplicate API route: {method} {path}")
            seen.add(key)
            rows.append({"method": method, "path": path})

    rows.sort(key=lambda row: (row["path"], row["method"]))
    return {"schema_version": SCHEMA_VERSION, "routes": rows}


def render_manifest(api_router: object = router) -> bytes:
    """Serialize a manifest with stable key order, indentation, and final newline."""

    document = build_manifest(api_router)
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_manifest(*, artifact_path: Path = ARTIFACT_PATH) -> None:
    expected = render_manifest()
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_bytes(expected)


def check_manifest(*, artifact_path: Path = ARTIFACT_PATH) -> bool:
    """Return whether the artifact exists and is byte-identical, without writing."""

    try:
        actual = artifact_path.read_bytes()
    except FileNotFoundError:
        return False
    return actual == render_manifest()


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="write the canonical manifest")
    mode.add_argument("--check", action="store_true", help="verify without modifying files")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        if args.write:
            write_manifest()
            return 0
        if check_manifest():
            return 0
        print("API route manifest is missing or out of date", file=sys.stderr)
        return 1
    except (OSError, RouteManifestError) as exc:
        print(f"API route manifest export failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
