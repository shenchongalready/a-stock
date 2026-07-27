from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.factor_science_prep_service import PrepCalibrationConfig, run_fs_prep1_calibration


def main() -> None:
    parser = argparse.ArgumentParser(description="Run FACTOR-SCIENCE-001 FS-PREP-1 calibration batch.")
    parser.add_argument("--start", default="2024-01-01")
    parser.add_argument("--end", default="2024-06-30")
    parser.add_argument("--factors", type=int, default=8)
    parser.add_argument("--factor-batch-size", type=int, default=40)
    parser.add_argument("--window-months", type=int, default=6)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--max-symbols", type=int, default=0, help="0 means full QC-4 tradable universe.")
    parser.add_argument("--horizons", default="20")
    parser.add_argument("--run-label", default=None)
    parser.add_argument("--architecture", choices=("full_history", "window"), default="full_history")
    args = parser.parse_args()
    horizons = tuple(int(item) for item in str(args.horizons).split(",") if item.strip())
    result = run_fs_prep1_calibration(
        PrepCalibrationConfig(
            window_start=date.fromisoformat(args.start),
            window_end=date.fromisoformat(args.end),
            factor_count=max(int(args.factors), 1),
            factor_batch_size=max(int(args.factor_batch_size), 1),
            window_months=max(int(args.window_months), 1),
            workers=max(int(args.workers), 1),
            max_symbols=max(int(args.max_symbols), 0),
            horizons=horizons or (20,),
            run_label=args.run_label,
            architecture=args.architecture,
        )
    )
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
