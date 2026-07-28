#!/usr/bin/env python3
"""Create the exact Deploy handoff binding for a frontend release."""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
from typing import Any

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
TARGET = "releases/frontend/current.json"
KEYS = {
    "schema_version",
    "source_repository",
    "source_revision",
    "release_manifest_sha256",
    "target_path",
}


def validate_handoff(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != KEYS:
        raise ValueError("handoff manifest fields invalid")
    if value["schema_version"] != 1:
        raise ValueError("handoff manifest schema invalid")
    if value["source_repository"] != "a-stock/a-stock-frontend":
        raise ValueError("handoff source repository invalid")
    if not isinstance(value["source_revision"], str) or not SHA_RE.fullmatch(value["source_revision"]):
        raise ValueError("handoff source revision invalid")
    digest = value["release_manifest_sha256"]
    if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
        raise ValueError("handoff manifest digest invalid")
    if value["target_path"] != TARGET:
        raise ValueError("handoff target path invalid")
    return value


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--release-manifest", type=pathlib.Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    release_bytes = args.release_manifest.read_bytes()
    json.loads(release_bytes)
    manifest = validate_handoff(
        {
            "schema_version": 1,
            "source_repository": "a-stock/a-stock-frontend",
            "source_revision": args.revision,
            "release_manifest_sha256": hashlib.sha256(release_bytes).hexdigest(),
            "target_path": TARGET,
        }
    )
    if args.output.is_symlink():
        raise ValueError("handoff manifest output must not be a symlink")
    data = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    args.output.write_text(data, encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, json.JSONDecodeError) as error:
        print(f"frontend handoff manifest: {error}", file=sys.stderr)
        raise SystemExit(1)
    except OSError:
        print("frontend handoff manifest: filesystem operation failed", file=sys.stderr)
        raise SystemExit(1)
    except Exception:
        print("frontend handoff manifest: unexpected safe failure", file=sys.stderr)
        raise SystemExit(1)
