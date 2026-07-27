from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import zipfile


REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = REPO_ROOT / "third_party" / "mootdx"
WHEEL_NAME = "mootdx-0.11.7+astock.1-py3-none-any.whl"
WHEEL_PATH = ARTIFACT_DIR / WHEEL_NAME
DIST_INFO = "mootdx-0.11.7+astock.1.dist-info"
UPSTREAM_SHA256 = "eab475f1d08b1c71ea51212c8b1b1038c4739798f7d95ad1a6fb7bb26e348ef2"


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _sha1(payload: bytes) -> str:
    return hashlib.sha1(payload, usedforsecurity=False).hexdigest()


def _wheel_members() -> dict[str, bytes]:
    with zipfile.ZipFile(WHEEL_PATH, "r") as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert len(names) == len(set(names))
        return {name: archive.read(name) for name in names}


def test_artifact_hash_matches_provenance_and_sums() -> None:
    wheel_bytes = WHEEL_PATH.read_bytes()
    provenance = json.loads((ARTIFACT_DIR / "PROVENANCE.json").read_text())
    sums = (ARTIFACT_DIR / "SHA256SUMS").read_text().splitlines()

    assert provenance["artifact_file"] == WHEEL_NAME
    assert provenance["artifact_sha256"] == _sha256(wheel_bytes)
    assert provenance["artifact_size"] == len(wheel_bytes)
    assert provenance["core"]["source"]["sha256"] == UPSTREAM_SHA256
    assert f"{_sha256(wheel_bytes)}  {WHEEL_NAME}" in sums
    assert any(line.startswith(f"{UPSTREAM_SHA256}  ") for line in sums)


def test_metadata_has_only_the_approved_compatibility_requirements() -> None:
    members = _wheel_members()
    metadata = members[f"{DIST_INFO}/METADATA"].decode("utf-8")
    requirement_lines = [
        line for line in metadata.splitlines() if line.startswith("Requires-Dist:")
    ]

    assert "Version: 0.11.7+astock.1" in metadata
    assert all("httpx" not in line.lower() for line in requirement_lines)
    assert all("tenacity" not in line.lower() for line in requirement_lines)
    assert "Requires-Dist: tdxpy (>=0.2.5,<0.3.0)" in requirement_lines
    assert "Requires-Dist: tqdm" in requirement_lines

    metadata_diff = (ARTIFACT_DIR / "METADATA.diff").read_bytes()
    assert members[f"{DIST_INFO}/METADATA.diff"] == metadata_diff
    diff_text = metadata_diff.decode("utf-8")
    assert "-Version: 0.11.7" in diff_text
    assert "+Version: 0.11.7+astock.1" in diff_text
    assert "-Requires-Dist: httpx (>=0.25.0,<0.26.0)" in diff_text
    assert "-Requires-Dist: tenacity (>=8.1.0,<9.0.0)" in diff_text


def test_runtime_manifest_and_embedded_attestations_match_sidecars() -> None:
    members = _wheel_members()
    manifest = (ARTIFACT_DIR / "UPSTREAM-SOURCE.sha256").read_bytes()
    sbom = (ARTIFACT_DIR / "SBOM.spdx.json").read_bytes()
    provenance = json.loads((ARTIFACT_DIR / "PROVENANCE.json").read_text())

    assert members[f"{DIST_INFO}/UPSTREAM-SOURCE.sha256"] == manifest
    assert members[f"{DIST_INFO}/SBOM.spdx.json"] == sbom
    assert json.loads(members[f"{DIST_INFO}/ASTOCK_PROVENANCE.json"]) == provenance[
        "core"
    ]

    expected_lines = []
    for name in sorted(members):
        if name.startswith(f"{DIST_INFO}/"):
            continue
        expected_lines.append(f"{_sha256(members[name])}  {name}\n")
    expected_manifest = "".join(expected_lines).encode("utf-8")
    assert manifest == expected_manifest
    assert provenance["core"]["source"]["runtime_manifest_sha256"] == _sha256(
        manifest
    )
    assert provenance["core"]["source"]["runtime_file_count"] == len(expected_lines)

    sbom_payload = json.loads(sbom)
    runtime_members = {
        name: members[name]
        for name in members
        if not name.startswith(f"{DIST_INFO}/")
    }
    sbom_files = {
        entry["fileName"]: {
            checksum["algorithm"]: checksum["checksumValue"]
            for checksum in entry["checksums"]
        }
        for entry in sbom_payload["files"]
    }
    assert sbom_files == {
        name: {
            "SHA1": _sha1(payload),
            "SHA256": _sha256(payload),
        }
        for name, payload in runtime_members.items()
    }

    package = sbom_payload["packages"][0]
    assert package["filesAnalyzed"] is True
    assert "checksums" not in package
    expected_verification_code = _sha1(
        "".join(sorted(_sha1(payload) for payload in runtime_members.values())).encode(
            "ascii"
        )
    )
    assert package["packageVerificationCode"] == {
        "packageVerificationCodeValue": expected_verification_code
    }


def test_wheel_record_covers_every_member_with_valid_hashes() -> None:
    members = _wheel_members()
    record_name = f"{DIST_INFO}/RECORD"
    rows = list(csv.reader(io.StringIO(members[record_name].decode("utf-8"))))
    assert {row[0] for row in rows} == set(members)

    for name, digest, size in rows:
        if name == record_name:
            assert digest == ""
            assert size == ""
            continue
        algorithm, encoded = digest.split("=", 1)
        assert algorithm == "sha256"
        actual_digest = base64.urlsafe_b64encode(
            hashlib.sha256(members[name]).digest()
        ).rstrip(b"=")
        assert encoded.encode("ascii") == actual_digest
        assert int(size) == len(members[name])


def test_artifact_policy_scopes_usage_to_raw_tcp_quotes() -> None:
    members = _wheel_members()
    provenance = json.loads((ARTIFACT_DIR / "PROVENANCE.json").read_text())
    policy = provenance["core"]["policy"]
    assert policy["runtime_files_byte_identical_to_upstream"] is True
    assert policy["allowed_import_surface"] == "mootdx.quotes raw-TCP provider path"
    assert "must not be published to PyPI" in policy["warning"]
    assert b"MIT License" in members[f"{DIST_INFO}/LICENSE"]


def test_builder_rejects_an_untrusted_upstream_wheel(tmp_path: Path) -> None:
    fake_upstream = tmp_path / "mootdx-0.11.7-py3-none-any.whl"
    fake_upstream.write_bytes(b"not the reviewed upstream wheel")
    output_dir = tmp_path / "output"
    builder = REPO_ROOT / "deploy" / "supply_chain" / "build_mootdx_compat.py"

    result = subprocess.run(
        [
            sys.executable,
            str(builder),
            "--upstream-wheel",
            str(fake_upstream),
            "--output-dir",
            str(output_dir),
        ],
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 2
    assert "upstream wheel SHA256 mismatch" in result.stderr
    assert output_dir.is_dir()
    assert list(output_dir.iterdir()) == []
