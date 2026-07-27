from __future__ import annotations

import importlib.util
import inspect
import os
import pathlib
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / "scripts/check_repository_policy.py"
GOVERNANCE_RESOURCES = (
    "beneish-ashare-validation-20260623140953.md",
    "factor-direction-monitor-fd2-beta-momentum-20260619.md",
    "factor-science-001-fs-prep-1-calibration-20260621230830.json",
    "factor-science-001-increment-1a-dedup-admission-20260622100218.json",
    "factor-science-001-increment-1a-value-confirmation-20260622100302.json",
)
FORBIDDEN_RUNTIME_ROOTS = (
    "web/",
    "web-next/",
    "docs/archive/",
    "docs/audits/",
)


def _load_policy():
    spec = importlib.util.spec_from_file_location(
        "repository_boundary_policy",
        POLICY_PATH,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy = _load_policy()


def _negative_runtime_read_fixtures(name: str = "App.tsx") -> None:
    Path("web/src/App.tsx").read_text(encoding="utf-8")
    pathlib.Path("docs/audits/evidence.json").read_text(encoding="utf-8")
    (ROOT / "web/src/App.tsx").read_text(encoding="utf-8")
    (ROOT / "docs" / "archive" / "plan.md").read_text(encoding="utf-8")
    open("web/src/App.tsx", encoding="utf-8")
    open(f"web/{name}", encoding="utf-8")
    os.path.join("web", "src", "App.tsx")


def _python_files() -> list[Path]:
    files: list[Path] = []
    for root in ("src", "scripts", "tests"):
        files.extend((ROOT / root).rglob("*.py"))
    return sorted(files)


def _docker_logical_lines(source: str) -> list[str]:
    return re.sub(r"\\\n\\s*", " ", source).splitlines()


def test_backend_python_does_not_read_frontend_or_retired_document_roots() -> None:
    assert policy.validate_runtime_read_boundaries(ROOT) == []
    assert not (ROOT / "tests/_plan_doc.py").exists()
    for path in _python_files():
        source = path.read_text(encoding="utf-8")
        assert "from tests." "_plan_doc import" not in source
        assert "read_" "plan(" not in source


def test_runtime_boundary_detector_covers_common_path_expressions() -> None:
    source = inspect.getsource(_negative_runtime_read_fixtures)
    violations = policy.runtime_read_boundary_violations(
        source,
        "tests/unit/non_exempt_negative_fixture.py",
    )
    assert len(violations) == 7
    assert any(item.endswith("web/") for item in violations)
    assert any(item.endswith("docs/audits/") for item in violations)
    assert any(item.endswith("docs/archive/") for item in violations)


def test_runtime_boundary_fixture_exemption_is_exact_not_tests_wide() -> None:
    exempt_source = inspect.getsource(_negative_runtime_read_fixtures)
    exempt = policy.runtime_read_boundary_violations(
        exempt_source,
        "tests/unit/test_backend_repository_boundaries.py",
    )
    assert exempt == []

    non_exempt = policy.runtime_read_boundary_violations(
        """
from pathlib import Path

def test_unapproved_runtime_read():
    return Path("web/src/App.tsx").read_text()
""",
        "tests/unit/test_unapproved_runtime_read.py",
    )
    assert len(non_exempt) == 1
    assert non_exempt[0].startswith("repository.runtime_boundary_read:")


def test_docker_build_inputs_exclude_frontend_archive_and_old_audits() -> None:
    dockerfile = (ROOT / "docker/Dockerfile").read_text(encoding="utf-8")
    copies = [
        line
        for line in _docker_logical_lines(dockerfile)
        if line.strip().upper().startswith(("COPY ", "ADD "))
    ]
    for line in copies:
        normalized = line.replace("\\", "/")
        assert " web/" not in normalized
        assert " web-next/" not in normalized
        assert " docs/archive/" not in normalized
        assert " docs/audits/" not in normalized

    dockerignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "web/" in dockerignore
    assert "web-next/" in dockerignore
    assert "docs/" in dockerignore
    assert not any(line.startswith("!docs/") for line in dockerignore)


def test_static_governance_resources_are_closed_and_copied_read_only() -> None:
    dockerfile = (ROOT / "docker/Dockerfile").read_text(encoding="utf-8")
    for filename in GOVERNANCE_RESOURCES:
        relative = f"resources/governance/{filename}"
        candidate = ROOT / relative
        assert candidate.is_file()
        assert not candidate.is_symlink()
        assert relative in dockerfile

    assert "/app/resources/governance/" in dockerfile
    assert "find /app/resources/governance -type d -exec chmod 0555" in dockerfile
    assert "find /app/resources/governance -type f -exec chmod 0444" in dockerfile
    assert "/app/reports/governance" in dockerfile


def test_runtime_provenance_and_generated_reports_use_separate_roots() -> None:
    runtime_sources = "\n".join(
        (ROOT / relative).read_text(encoding="utf-8")
        for relative in (
            "src/config/scoring_constants.py",
            "src/services/factor/factor_direction_monitor_service.py",
            "src/services/factor/factor_science_admission_service.py",
            "src/services/fundamental/fundamental_score_service.py",
            "src/services/task_handler_parts/quant.py",
        )
    )
    for filename in GOVERNANCE_RESOURCES:
        assert filename in runtime_sources

    generated_sources = "\n".join(
        (ROOT / relative).read_text(encoding="utf-8")
        for relative in (
            "scripts/factor_science_fs1a_evidence.py",
            "src/services/factor/factor_science_prep_parts/_shared.py",
            "src/services/factor/factor_science_research_service.py",
        )
    )
    assert generated_sources.count('Path("reports/governance")') == 3
    assert "resources/governance" not in generated_sources
