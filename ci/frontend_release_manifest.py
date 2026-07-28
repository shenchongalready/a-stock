#!/usr/bin/env python3
"""Create and validate the exact public frontend release manifest."""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from typing import Any

REPOSITORY = "a-stock-frontend"
IMAGE_RE = re.compile(
    r"^crpi-m2vxznzfd8t47jx5-vpc\.cn-hangzhou\.personal\.cr\.aliyuncs\.com/"
    r"a_stock/astockcc_web@sha256:[0-9a-f]{64}$"
)
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
KEYS = {
    "schema_version",
    "component",
    "repository",
    "image",
    "architecture",
    "revision",
}


def validate_manifest(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != KEYS:
        raise ValueError("release manifest fields invalid")
    if value["schema_version"] != 1:
        raise ValueError("release manifest schema invalid")
    if value["component"] != "frontend" or value["repository"] != REPOSITORY:
        raise ValueError("release manifest identity invalid")
    if value["architecture"] != "amd64":
        raise ValueError("release manifest architecture invalid")
    if not isinstance(value["revision"], str) or not SHA_RE.fullmatch(value["revision"]):
        raise ValueError("release manifest revision invalid")
    if not isinstance(value["image"], str) or not IMAGE_RE.fullmatch(value["image"]):
        raise ValueError("release manifest image invalid")
    return value


def canonical_bytes(value: dict[str, Any]) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n").encode()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    manifest = validate_manifest(
        {
            "schema_version": 1,
            "component": "frontend",
            "repository": REPOSITORY,
            "image": args.image,
            "architecture": "amd64",
            "revision": args.revision,
        }
    )
    if args.output.is_symlink():
        raise ValueError("release manifest output must not be a symlink")
    args.output.write_bytes(canonical_bytes(manifest))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ValueError as error:
        print(f"frontend release manifest: {error}", file=sys.stderr)
        raise SystemExit(1)
    except OSError:
        print("frontend release manifest: filesystem operation failed", file=sys.stderr)
        raise SystemExit(1)
    except Exception:
        print("frontend release manifest: unexpected safe failure", file=sys.stderr)
        raise SystemExit(1)
