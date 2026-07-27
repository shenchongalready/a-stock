from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

IS_END = date(2023, 12, 31)
OOS_START = date(2024, 1, 1)
AUDIT_DIR = ROOT / "docs" / "audits"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build FACTOR-SCIENCE-001 FS-PREP-1 full evidence report from transient calibration audit.")
    parser.add_argument("audit_json")
    parser.add_argument("--label", default=None)
    args = parser.parse_args()
    result = build_report(Path(args.audit_json), label=args.label)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


def build_report(audit_json: Path, *, label: str | None = None) -> dict[str, str]:
    payload = json.loads(audit_json.read_text(encoding="utf-8"))
    rows = [dict(row) for row in payload.get("evidence", [])]
    if not rows:
        raise ValueError("audit contains no evidence rows")
    directions = _locked_directions(rows)
    enriched = [_enrich_row(row, directions) for row in rows]
    stamp = label or datetime.now().strftime("%Y%m%d%H%M%S")
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    json_path = AUDIT_DIR / f"factor-science-001-fs-prep-1-full-evidence-{stamp}.json"
    csv_path = AUDIT_DIR / f"factor-science-001-fs-prep-1-full-evidence-{stamp}.csv"
    md_path = AUDIT_DIR / f"factor-science-001-fs-prep-1-full-distribution-{stamp}.md"
    summary = _summary(enriched, payload)
    json_path.write_text(json.dumps({"summary": summary, "evidence": enriched}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    _write_csv(csv_path, enriched)
    md_path.write_text(_markdown(summary), encoding="utf-8")
    return {"json": str(json_path), "csv": str(csv_path), "markdown": str(md_path)}


def _locked_directions(rows: list[dict[str, Any]]) -> dict[str, int | None]:
    values: dict[str, list[tuple[float, int]]] = defaultdict(list)
    for row in rows:
        split = _split_for_row(row)
        if split != "IS":
            continue
        rank_ic = _to_float(row.get("rank_ic"))
        samples = int(row.get("samples") or 0)
        if rank_ic is not None and samples > 0:
            values[str(row.get("factor_id"))].append((rank_ic, samples))
    out: dict[str, int | None] = {}
    for factor_id in {str(row.get("factor_id")) for row in rows}:
        weighted = values.get(factor_id) or []
        if not weighted:
            out[factor_id] = None
            continue
        numerator = sum(value * samples for value, samples in weighted)
        denominator = sum(samples for _, samples in weighted)
        out[factor_id] = 1 if denominator <= 0 or numerator / denominator >= 0 else -1
    return out


def _enrich_row(row: dict[str, Any], directions: dict[str, int | None]) -> dict[str, Any]:
    factor_id = str(row.get("factor_id"))
    sign = directions.get(factor_id)
    split = _split_for_row(row)
    enriched = dict(row)
    enriched["split"] = split
    enriched["locked_direction"] = (
        "higher_is_better" if sign == 1 else "lower_is_better" if sign == -1 else "insufficient_is_direction"
    )
    for key in ("rank_ic", "icir", "t_stat_monthly_nonoverlap", "top_bottom_spread", "raw_rank_ic"):
        value = _to_float(row.get(key))
        enriched[f"direction_adjusted_{key}"] = value * sign if value is not None and sign in (-1, 1) else None
    return enriched


def _split_for_row(row: dict[str, Any]) -> str:
    window_start = _date_value(row.get("window_start"))
    window_end = _date_value(row.get("window_end"))
    if window_end is not None and window_end <= IS_END:
        return "IS"
    if window_start is not None and window_start >= OOS_START:
        return "OOS"
    return "ROLLING_CROSS_SPLIT"


def _summary(rows: list[dict[str, Any]], source: dict[str, Any]) -> dict[str, Any]:
    by_split: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_split[str(row.get("split"))].append(row)
    split_summary = {}
    for split, split_rows in sorted(by_split.items()):
        measured = [row for row in split_rows if row.get("status") == "measured"]
        split_summary[split] = {
            "rows": len(split_rows),
            "measured_rows": len(measured),
            "factors": len({row.get("factor_id") for row in split_rows}),
            "windows": sorted({f"{row.get('window_start')}..{row.get('window_end')}" for row in split_rows}),
            "direction_adjusted_icir": _distribution(row.get("direction_adjusted_icir") for row in measured),
            "direction_adjusted_t_stat": _distribution(row.get("direction_adjusted_t_stat_monthly_nonoverlap") for row in measured),
            "turnover": _distribution(row.get("avg_monthly_turnover_top_quintile") for row in measured),
            "samples": _distribution(row.get("samples") for row in measured),
        }
    return {
        "source_audit": str(source.get("audit_path") or ""),
        "source_config": source.get("config") or {},
        "row_count": len(rows),
        "factor_count": len({row.get("factor_id") for row in rows}),
        "split_summary": split_summary,
        "direction_policy": "locked from weighted IS Rank IC; OOS/rolling report direction-adjusted metrics additively without admit/reject decisions",
        "scope": "transient full evidence only; no factor warehouse writes and no scoring weight changes",
    }


def _distribution(values: Any) -> dict[str, Any]:
    parsed = sorted(value for value in (_to_float(item) for item in values) if value is not None)
    if not parsed:
        return {"count": 0}
    return {
        "count": len(parsed),
        "min": parsed[0],
        "p25": _percentile(parsed, 0.25),
        "median": _percentile(parsed, 0.5),
        "p75": _percentile(parsed, 0.75),
        "max": parsed[-1],
    }


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return math.nan
    pos = (len(values) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return values[lo]
    return values[lo] * (hi - pos) + values[hi] * (pos - lo)


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def _markdown(summary: dict[str, Any]) -> str:
    lines = [
        "# FACTOR-SCIENCE-001 FS-PREP-1 Full Evidence Distribution",
        "",
        "Scope: full transient evidence table only. No factor admission/rejection threshold is applied, no factor warehouse is written, and production scoring is unchanged.",
        "",
        f"- Evidence rows: {summary['row_count']}",
        f"- Factors: {summary['factor_count']}",
        f"- Direction policy: {summary['direction_policy']}",
        "",
        "## Split Distribution",
        "",
    ]
    for split, item in (summary.get("split_summary") or {}).items():
        lines.extend(
            [
                f"### {split}",
                "",
                f"- rows: {item['rows']}; measured_rows: {item['measured_rows']}; factors: {item['factors']}",
                f"- windows: {len(item['windows'])}",
                f"- direction_adjusted_icir: `{json.dumps(item['direction_adjusted_icir'], ensure_ascii=False)}`",
                f"- direction_adjusted_t_stat: `{json.dumps(item['direction_adjusted_t_stat'], ensure_ascii=False)}`",
                f"- turnover: `{json.dumps(item['turnover'], ensure_ascii=False)}`",
                f"- samples: `{json.dumps(item['samples'], ensure_ascii=False)}`",
                "",
            ]
        )
    return "\n".join(lines) + "\n"


def _date_value(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        return date.fromisoformat(value[:10])
    return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


if __name__ == "__main__":
    main()
