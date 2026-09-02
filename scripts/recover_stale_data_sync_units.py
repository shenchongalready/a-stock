#!/usr/bin/env python3
"""Mark an explicit list of abandoned data-sync units STALE."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from src.services.data_sync.data_sync_unit_service import mark_running_units_stale


def _safe_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _safe_state(row: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "id",
        "group_key",
        "task_run_id",
        "window_start",
        "window_end",
        "status",
        "attempt_count",
        "max_attempts",
        "error_code",
        "error_summary",
        "locked_at",
        "heartbeat_at",
        "started_at",
        "finished_at",
        "updated_at",
    )
    return {field: _safe_value(row.get(field)) for field in fields}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Atomically mark only the listed RUNNING units STALE."
    )
    parser.add_argument(
        "--unit-id",
        action="append",
        required=True,
        type=int,
        dest="unit_ids",
        help="Exact data_sync_units.id; repeat for every approved unit.",
    )
    parser.add_argument(
        "--group-key",
        default="risk-model:daily",
        help="Expected group key; mismatches fail the entire transaction.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    changes = mark_running_units_stale(args.unit_ids, group_key=args.group_key)
    for change in changes:
        print(
            json.dumps(
                {
                    "unit_id": change["unit_id"],
                    "before": _safe_state(change["before"]),
                    "after": _safe_state(change["after"]),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    print(
        json.dumps(
            {
                "group_key": args.group_key,
                "requested_unit_ids": args.unit_ids,
                "updated": len(changes),
                "verdict": "PASS",
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
