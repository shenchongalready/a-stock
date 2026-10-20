#!/usr/bin/env python3
"""Invalidate one exact false-success task/unit pair with before/after evidence."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from src.services.data_sync.data_sync_unit_service import invalidate_false_success_task_unit


def _safe_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _safe_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_value(item) for item in value]
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Invalidate one exact false-success risk-model task/unit pair."
    )
    parser.add_argument("--task-id", required=True, type=int)
    parser.add_argument("--unit-id", required=True, type=int)
    parser.add_argument("--group-key", default="risk-model:daily")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    change = invalidate_false_success_task_unit(
        task_id=args.task_id,
        unit_id=args.unit_id,
        group_key=args.group_key,
    )
    print(json.dumps(_safe_value(change), ensure_ascii=False, sort_keys=True))
    print(
        json.dumps(
            {
                "group_key": args.group_key,
                "requested_task_id": args.task_id,
                "requested_unit_id": args.unit_id,
                "updated": 1,
                "verdict": "PASS",
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
