"""Shared plan-doc reader for golden tests.

A plan markdown moves docs/plans/active/ → docs/plans/completed/ when the work
finishes, so golden tests that read a plan must try active first then completed
(else read_text raises FileNotFoundError after the move). Collapses the
copy-pasted active-or-completed idiom (test_quant_correctness_001 / test_vibe_fusion_b1_b2).
"""
from __future__ import annotations

from pathlib import Path


_ARCHIVES = (
    Path("docs/archive/plans/ARCHIVE-PLANS-BACKEND-2026H2.md"),
    Path("docs/archive/plans/ARCHIVE-PLANS-FRONTEND-2026H2.md"),
)
_ARCHIVE_MARKER = "<!-- ══════ 归档源: "


def read_plan(name: str) -> str:
    """Return a plan markdown's text.

    ``name`` is the bare filename, e.g. "QUANT-CORRECTNESS-001-quant-validity.md".
    Tries docs/plans/active/ then completed/ (pre-2026-07-08 layout); after the
    2026-07-08 doc consolidation those files live verbatim as sections of the
    two ARCHIVE-PLANS-*.md files, delimited by 归档源 markers — extract there.
    """
    for path in (Path("docs/plans/active") / name, Path("docs/plans/completed") / name):
        if path.exists():
            return path.read_text(encoding="utf-8")
    for archive in _ARCHIVES:
        if not archive.exists():
            continue
        for chunk in archive.read_text(encoding="utf-8").split(_ARCHIVE_MARKER)[1:]:
            header, _, body = chunk.partition("-->")
            if f"/{name} " in header:
                return body.lstrip("\n")
    raise FileNotFoundError(name)
