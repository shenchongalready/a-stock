#!/usr/bin/env python3
"""Build the audited A-stock mootdx compatibility wheel.

The input must be the exact upstream mootdx 0.11.7 wheel published on PyPI.
Runtime package files are copied byte-for-byte. Only distribution metadata is
changed: the version gains an A-stock local-version suffix and the unused
httpx/tenacity requirements are removed for the raw-TCP ``mootdx.quotes`` use
case. The output wheel and attestations are deterministic.
"""

from __future__ import annotations

import argparse
import base64
import csv
import difflib
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import sys
import zipfile


UPSTREAM_VERSION = "0.11.7"
COMPAT_VERSION = "0.11.7+astock.1"
UPSTREAM_FILENAME = "mootdx-0.11.7-py3-none-any.whl"
COMPAT_FILENAME = "mootdx-0.11.7+astock.1-py3-none-any.whl"
UPSTREAM_URL = (
    "https://files.pythonhosted.org/packages/bd/7c/"
    "dff7de8e9d29d49a22ffcb03f765cf829be5097019a760319d908009da54/"
    + UPSTREAM_FILENAME
)
UPSTREAM_SHA256 = "eab475f1d08b1c71ea51212c8b1b1038c4739798f7d95ad1a6fb7bb26e348ef2"
UPSTREAM_CORE_METADATA_SHA256 = (
    "9f2b25aaf1f2021bf2e5a25ceb1a78f55c502c1a54fc7fb23707af333e618b06"
)
UPSTREAM_DIST_INFO = "mootdx-0.11.7.dist-info"
COMPAT_DIST_INFO = "mootdx-0.11.7+astock.1.dist-info"
FIXED_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
FIXED_CREATED_AT = "2026-07-23T00:00:00Z"
REMOVED_REQUIREMENTS = (
    "Requires-Dist: httpx (>=0.25.0,<0.26.0)",
    "Requires-Dist: tenacity (>=8.1.0,<9.0.0)",
)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha1_bytes(payload: bytes) -> str:
    return hashlib.sha1(payload, usedforsecurity=False).hexdigest()


def package_verification_code(payloads: list[bytes]) -> str:
    file_sha1s = sorted(sha1_bytes(payload) for payload in payloads)
    verification_input = "".join(file_sha1s).encode("ascii")
    return sha1_bytes(verification_input)


def stable_json(payload: object) -> bytes:
    return (
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def safe_wheel_name(name: str) -> None:
    path = PurePosixPath(name)
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or any(part in {"", ".", ".."} for part in path.parts)
    ):
        raise ValueError(f"unsafe wheel member: {name!r}")


def rewrite_metadata(upstream: bytes) -> tuple[bytes, bytes]:
    text = upstream.decode("utf-8")
    lines = text.splitlines(keepends=True)
    rewritten: list[str] = []
    version_replacements = 0
    removed: list[str] = []

    for line in lines:
        normalized = line.rstrip("\r\n")
        if normalized == f"Version: {UPSTREAM_VERSION}":
            newline = line[len(normalized) :]
            rewritten.append(f"Version: {COMPAT_VERSION}{newline}")
            version_replacements += 1
            continue
        if normalized in REMOVED_REQUIREMENTS:
            removed.append(normalized)
            continue
        rewritten.append(line)

    if version_replacements != 1:
        raise ValueError(
            f"expected one Version header, found {version_replacements}"
        )
    if tuple(removed) != REMOVED_REQUIREMENTS:
        raise ValueError(
            "upstream dependency metadata changed; refusing an unreviewed rewrite"
        )

    compat = "".join(rewritten).encode("utf-8")
    diff = "".join(
        difflib.unified_diff(
            text.splitlines(keepends=True),
            compat.decode("utf-8").splitlines(keepends=True),
            fromfile=f"{UPSTREAM_DIST_INFO}/METADATA",
            tofile=f"{COMPAT_DIST_INFO}/METADATA",
        )
    ).encode("utf-8")
    return compat, diff


def source_manifest(payloads: dict[str, bytes]) -> bytes:
    lines = [
        f"{sha256_bytes(payloads[name])}  {name}\n"
        for name in sorted(payloads)
        if not name.startswith(f"{COMPAT_DIST_INFO}/")
    ]
    if not lines:
        raise ValueError("wheel contains no runtime package files")
    return "".join(lines).encode("utf-8")


def build_sbom(payloads: dict[str, bytes], manifest_sha256: str) -> bytes:
    runtime_names = sorted(
        name
        for name in payloads
        if not name.startswith(f"{COMPAT_DIST_INFO}/")
    )
    files = []
    relationships = [
        {
            "spdxElementId": "SPDXRef-DOCUMENT",
            "relationshipType": "DESCRIBES",
            "relatedSpdxElement": "SPDXRef-Package-mootdx",
        }
    ]
    for index, name in enumerate(runtime_names, start=1):
        identifier = f"SPDXRef-File-{index:03d}"
        files.append(
            {
                "SPDXID": identifier,
                "checksums": [
                    {
                        "algorithm": "SHA1",
                        "checksumValue": sha1_bytes(payloads[name]),
                    },
                    {
                        "algorithm": "SHA256",
                        "checksumValue": sha256_bytes(payloads[name]),
                    }
                ],
                "copyrightText": "NOASSERTION",
                "fileName": name,
                "licenseConcluded": "NOASSERTION",
            }
        )
        relationships.append(
            {
                "spdxElementId": "SPDXRef-Package-mootdx",
                "relationshipType": "CONTAINS",
                "relatedSpdxElement": identifier,
            }
        )

    return stable_json(
        {
            "SPDXID": "SPDXRef-DOCUMENT",
            "creationInfo": {
                "created": FIXED_CREATED_AT,
                "creators": [
                    "Organization: A-stock",
                    "Tool: deploy/supply_chain/build_mootdx_compat.py",
                ],
            },
            "dataLicense": "CC0-1.0",
            "documentNamespace": (
                "https://a-stock.cc/sbom/mootdx/"
                f"{COMPAT_VERSION}/{manifest_sha256}"
            ),
            "files": files,
            "name": f"mootdx-{COMPAT_VERSION}-astock-compat",
            "packages": [
                {
                    "SPDXID": "SPDXRef-Package-mootdx",
                    "copyrightText": "NOASSERTION",
                    "downloadLocation": "NOASSERTION",
                    "externalRefs": [
                        {
                            "referenceCategory": "PACKAGE-MANAGER",
                            "referenceLocator": f"pkg:pypi/mootdx@{UPSTREAM_VERSION}",
                            "referenceType": "purl",
                        }
                    ],
                    "filesAnalyzed": True,
                    "licenseConcluded": "MIT",
                    "licenseDeclared": "MIT",
                    "name": "mootdx",
                    "packageVerificationCode": {
                        "packageVerificationCodeValue": package_verification_code(
                            [payloads[name] for name in runtime_names]
                        )
                    },
                    "supplier": "Organization: A-stock",
                    "versionInfo": COMPAT_VERSION,
                }
            ],
            "relationships": relationships,
            "spdxVersion": "SPDX-2.3",
        }
    )


def build_core_provenance(
    *, source_count: int, manifest_sha256: str, metadata_diff_sha256: str
) -> bytes:
    return stable_json(
        {
            "artifact": {
                "distribution": "mootdx",
                "filename": COMPAT_FILENAME,
                "version": COMPAT_VERSION,
            },
            "build": {
                "created_at": FIXED_CREATED_AT,
                "deterministic_timestamp": "1980-01-01T00:00:00Z",
                "tool": "deploy/supply_chain/build_mootdx_compat.py",
            },
            "license": "MIT",
            "metadata_changes": {
                "diff_sha256": metadata_diff_sha256,
                "removed_requires_dist": list(REMOVED_REQUIREMENTS),
                "version": {
                    "from": UPSTREAM_VERSION,
                    "to": COMPAT_VERSION,
                },
            },
            "policy": {
                "allowed_import_surface": "mootdx.quotes raw-TCP provider path",
                "runtime_files_byte_identical_to_upstream": True,
                "warning": (
                    "This internal compatibility distribution is not an "
                    "upstream mootdx release and must not be published to PyPI."
                ),
            },
            "schema": "a-stock.compat-wheel-provenance.v1",
            "source": {
                "core_metadata_sha256": UPSTREAM_CORE_METADATA_SHA256,
                "filename": UPSTREAM_FILENAME,
                "runtime_file_count": source_count,
                "runtime_manifest_sha256": manifest_sha256,
                "sha256": UPSTREAM_SHA256,
                "url": UPSTREAM_URL,
            },
        }
    )


def record_digest(payload: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(payload).digest())
    return f"sha256={digest.rstrip(b'=').decode('ascii')}"


def build_record(payloads: dict[str, bytes], record_name: str) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    for name in sorted(payloads):
        writer.writerow((name, record_digest(payloads[name]), len(payloads[name])))
    writer.writerow((record_name, "", ""))
    return output.getvalue().encode("utf-8")


def read_upstream_wheel(
    upstream_wheel: Path,
) -> tuple[dict[str, bytes], dict[str, int], bytes]:
    upstream_bytes = upstream_wheel.read_bytes()
    actual_sha256 = sha256_bytes(upstream_bytes)
    if actual_sha256 != UPSTREAM_SHA256:
        raise ValueError(
            "upstream wheel SHA256 mismatch: "
            f"expected {UPSTREAM_SHA256}, got {actual_sha256}"
        )

    payloads: dict[str, bytes] = {}
    permissions: dict[str, int] = {}
    upstream_metadata: bytes | None = None
    with zipfile.ZipFile(io.BytesIO(upstream_bytes), "r") as archive:
        bad_member = archive.testzip()
        if bad_member is not None:
            raise ValueError(f"upstream wheel failed CRC at {bad_member}")
        for info in archive.infolist():
            safe_wheel_name(info.filename)
            if info.is_dir():
                continue
            if info.filename in payloads:
                raise ValueError(f"duplicate wheel member: {info.filename}")
            if info.filename == f"{UPSTREAM_DIST_INFO}/RECORD":
                continue

            output_name = info.filename
            if output_name.startswith(f"{UPSTREAM_DIST_INFO}/"):
                output_name = (
                    f"{COMPAT_DIST_INFO}/"
                    + output_name.removeprefix(f"{UPSTREAM_DIST_INFO}/")
                )
            payload = archive.read(info)
            if info.filename == f"{UPSTREAM_DIST_INFO}/METADATA":
                upstream_metadata = payload
            payloads[output_name] = payload
            permissions[output_name] = info.external_attr

    if upstream_metadata is None:
        raise ValueError("upstream wheel is missing METADATA")
    return payloads, permissions, upstream_metadata


def write_wheel(
    output_path: Path,
    payloads: dict[str, bytes],
    permissions: dict[str, int],
) -> bytes:
    record_name = f"{COMPAT_DIST_INFO}/RECORD"
    payloads[record_name] = build_record(payloads, record_name)
    permissions[record_name] = 0o100644 << 16

    wheel_buffer = io.BytesIO()
    with zipfile.ZipFile(
        wheel_buffer,
        "w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
        strict_timestamps=True,
    ) as archive:
        for name in sorted(payloads):
            info = zipfile.ZipInfo(name, FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = permissions.get(name, 0o100644 << 16)
            archive.writestr(info, payloads[name], compresslevel=9)

    wheel_bytes = wheel_buffer.getvalue()
    with zipfile.ZipFile(io.BytesIO(wheel_bytes), "r") as archive:
        bad_member = archive.testzip()
        if bad_member is not None:
            raise ValueError(f"compat wheel failed CRC at {bad_member}")
    output_path.write_bytes(wheel_bytes)
    os.chmod(output_path, 0o644)
    return wheel_bytes


def write_sidecars(
    output_dir: Path,
    *,
    wheel_bytes: bytes,
    core_provenance: bytes,
    sbom: bytes,
    metadata_diff: bytes,
    manifest: bytes,
) -> None:
    artifact_sha256 = sha256_bytes(wheel_bytes)
    sidecar_provenance = stable_json(
        {
            "artifact_file": COMPAT_FILENAME,
            "artifact_sha256": artifact_sha256,
            "artifact_size": len(wheel_bytes),
            "core": json.loads(core_provenance),
        }
    )
    readme = f"""# mootdx A-stock compatibility artifact

This directory contains an internal, audited compatibility wheel for the
project's raw-TCP `mootdx.quotes` provider path.

- Upstream: `mootdx=={UPSTREAM_VERSION}`
- Upstream SHA256: `{UPSTREAM_SHA256}`
- Internal version: `{COMPAT_VERSION}`
- Artifact SHA256: `{artifact_sha256}`
- License: MIT

All runtime package files are byte-identical to the official upstream wheel.
Only distribution metadata changes: the local version suffix is added and the
unused `httpx` and `tenacity` requirements are removed. This artifact must not
be uploaded to public PyPI or used for other mootdx import surfaces.

Regenerate from the exact official wheel:

```bash
python deploy/supply_chain/build_mootdx_compat.py \\
  --upstream-wheel /path/to/{UPSTREAM_FILENAME} \\
  --output-dir /tmp/mootdx-compat
```

Verify `PROVENANCE.json`, `METADATA.diff`, `UPSTREAM-SOURCE.sha256`, the SPDX
SBOM, wheel `RECORD`, package import smoke, and `uv pip check` before release.
"""
    sidecars = {
        "METADATA.diff": metadata_diff,
        "PROVENANCE.json": sidecar_provenance,
        "README.md": readme.encode("utf-8"),
        "SBOM.spdx.json": sbom,
        "SHA256SUMS": (
            f"{artifact_sha256}  {COMPAT_FILENAME}\n"
            f"{UPSTREAM_SHA256}  {UPSTREAM_FILENAME}\n"
        ).encode("utf-8"),
        "UPSTREAM-SOURCE.sha256": manifest,
    }
    for name, payload in sidecars.items():
        path = output_dir / name
        path.write_bytes(payload)
        os.chmod(path, 0o644)


def build(upstream_wheel: Path, output_dir: Path) -> dict[str, str | int]:
    if upstream_wheel.is_symlink() or not upstream_wheel.is_file():
        raise ValueError("upstream wheel must be a regular non-symlink file")
    if output_dir.is_symlink():
        raise ValueError("output directory must not be a symlink")
    output_dir.mkdir(parents=True, exist_ok=True)

    expected_outputs = (
        COMPAT_FILENAME,
        "METADATA.diff",
        "PROVENANCE.json",
        "README.md",
        "SBOM.spdx.json",
        "SHA256SUMS",
        "UPSTREAM-SOURCE.sha256",
    )
    existing = [name for name in expected_outputs if (output_dir / name).exists()]
    if existing:
        raise FileExistsError(
            "refusing to overwrite existing outputs: " + ", ".join(existing)
        )

    payloads, permissions, upstream_metadata = read_upstream_wheel(upstream_wheel)
    compat_metadata, metadata_diff = rewrite_metadata(upstream_metadata)
    payloads[f"{COMPAT_DIST_INFO}/METADATA"] = compat_metadata

    manifest = source_manifest(payloads)
    manifest_sha256 = sha256_bytes(manifest)
    sbom = build_sbom(payloads, manifest_sha256)
    core_provenance = build_core_provenance(
        source_count=len(manifest.splitlines()),
        manifest_sha256=manifest_sha256,
        metadata_diff_sha256=sha256_bytes(metadata_diff),
    )
    attestations = {
        f"{COMPAT_DIST_INFO}/ASTOCK_PROVENANCE.json": core_provenance,
        f"{COMPAT_DIST_INFO}/METADATA.diff": metadata_diff,
        f"{COMPAT_DIST_INFO}/SBOM.spdx.json": sbom,
        f"{COMPAT_DIST_INFO}/UPSTREAM-SOURCE.sha256": manifest,
    }
    payloads.update(attestations)
    for name in attestations:
        permissions[name] = 0o100644 << 16

    output_path = output_dir / COMPAT_FILENAME
    wheel_bytes = write_wheel(output_path, payloads, permissions)
    write_sidecars(
        output_dir,
        wheel_bytes=wheel_bytes,
        core_provenance=core_provenance,
        sbom=sbom,
        metadata_diff=metadata_diff,
        manifest=manifest,
    )
    return {
        "artifact_sha256": sha256_bytes(wheel_bytes),
        "artifact_size": len(wheel_bytes),
        "runtime_file_count": len(manifest.splitlines()),
        "runtime_manifest_sha256": manifest_sha256,
        "upstream_sha256": UPSTREAM_SHA256,
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream-wheel", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        result = build(args.upstream_wheel.resolve(), args.output_dir.resolve())
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f"mootdx compatibility build failed: {exc}", file=sys.stderr)
        return 2
    for name in sorted(result):
        print(f"{name}={result[name]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
