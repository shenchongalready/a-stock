from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from src.config import data_quality_gate_config as dq_config
from src.infrastructure.postgres import fetch_all
from src.infrastructure.sql_identifiers import require_column, require_table
from src.services.data_sync.data_freshness import (
    dataset_specs,
    expected_open_trade_dates,
    lag_status,
    latest_closed_trade_date,
    latest_open_trade_date,
    latest_table_date,
    table_exists,
)


DATA_QUALITY_STATUSES = {"fresh", "stale", "missing"}


def assess_data_quality(
    dataset: str,
    as_of: date | str | None = None,
    *,
    required_window_days: int | None = None,
    check_anomaly: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    specs = dataset_specs()
    if dataset not in specs:
        raise ValueError(f"unsupported data quality dataset: {dataset}")
    spec = specs[dataset]
    as_of_date = _date_value(as_of) or date.today()
    required_days = int(required_window_days or dq_config.DATA_QUALITY_DEFAULT_REQUIRED_WINDOW_DAYS)
    warn_after_days = (
        dq_config.DATA_QUALITY_FINANCIAL_WARN_TOLERANCE
        if spec.get("target_kind") == "financial"
        else dq_config.DATA_QUALITY_TRADE_WARN_TOLERANCE
    )
    target = _target_date(spec, as_of_date, now=now)
    exists = table_exists(str(spec["table"]))
    latest = latest_table_date(str(spec["table"]), str(spec["date_col"])) if exists else None
    coverage = _coverage_for_spec(spec, target=target, required_window_days=required_days) if exists else _empty_coverage()
    verdict = classify_data_quality(
        dataset=dataset,
        latest=latest,
        target=target,
        table_exists=exists,
        coverage=coverage,
        warn_after_days=warn_after_days,
        min_coverage_ratio=dq_config.DATA_QUALITY_MIN_COVERAGE_RATIO,
        thresholds={
            "warn_after_days": warn_after_days,
            "required_window_days": required_days,
            "min_coverage_ratio": dq_config.DATA_QUALITY_MIN_COVERAGE_RATIO,
            "financial_freshness_window_days": dq_config.DATA_QUALITY_FINANCIAL_FRESHNESS_WINDOW_DAYS,
        },
        meta={
            "label": spec.get("label"),
            "table": spec.get("table"),
            "date_col": spec.get("date_col"),
            "target_kind": spec.get("target_kind"),
            "next_action": spec.get("next_action"),
        },
    )
    if check_anomaly:
        # anomaly flag-only、**正交命门**：在 classify(已定 status/grade)之后挂,绝不参与 status/grade。
        anomaly = _assess_physical_anomaly(dataset, spec, latest=latest)  # P1-a 单表物理约束
        if dataset == "daily":
            # P1-b 板块感知:close 出涨跌停区间(ts_daily_limits JOIN)→ 并进同一 verdict.anomaly。
            anomaly = _merge_anomaly(anomaly, _assess_limit_breach_anomaly(spec, latest=latest))
        verdict["anomaly"] = anomaly
    return verdict


def assess_data_quality_batch(
    datasets: list[str] | tuple[str, ...],
    *,
    check_anomaly: bool = False,
    now: datetime | None = None,
    required_window_days: int | None = None,
    prefetched: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """B-P0-4(2026-07-16):dashboard 冷重算收敛——逐数据集 assess_data_quality 每个
    ~12 条 SQL(exists/latest/日历×4/coverage×3/anomaly×2),5 数据集 ~62 条;批量入口
    共享跨数据集不变量(同一 now 下 trade target 恒同 → expected 日历恒同)+ 三类批查询
    (exists 批 unnest/latest 批 UNION MAX/present 批 UNION)。anomaly 走「批 count 判零
    →仅 >0 的数据集回落原函数」(零逻辑复制·常态零异常=1 条)。
    ★等价门:输出 == [assess_data_quality(d, check_anomaly=..., now=...) for d in datasets]
    同序同 shape 同值(对拍单测钉);单数据集入口零动(save gate/premarket 消费面不变)。
    ★语义边界:batch 只支持评「现在」(as_of=today·dashboard 用法);历史回看走单入口。
    prefetched(调用方注入·省重复查询,键全可选缺项自查):exists {table:bool} /
    latest {table:date|None} / trade_target date|None / expected_dates list[date]
    (必须按同 trade_target+同窗生成·调用方自证对齐)。"""
    specs_all = dataset_specs()
    chosen: list[dict[str, Any]] = []
    for dataset in datasets:
        if dataset not in specs_all:
            raise ValueError(f"unsupported data quality dataset: {dataset}")
        chosen.append(specs_all[dataset])
    pre = prefetched or {}
    as_of_date = date.today()
    required_days = int(required_window_days or dq_config.DATA_QUALITY_DEFAULT_REQUIRED_WINDOW_DAYS)
    current = now or datetime.now()

    tables = list(dict.fromkeys(str(spec["table"]) for spec in chosen))
    exists_map: dict[str, bool] = dict(pre.get("exists") or {})
    missing_exists = [t for t in tables if t not in exists_map]
    if missing_exists:
        exists_map.update(tables_exist_batch(missing_exists))

    latest_map: dict[str, date | None] = dict(pre.get("latest") or {})
    missing_latest = [
        str(spec["table"])
        for spec in chosen
        if str(spec["table"]) not in latest_map and exists_map.get(str(spec["table"]))
    ]
    if missing_latest:
        latest_map.update(max_dates_batch([(t, _spec_date_col(chosen, t)) for t in dict.fromkeys(missing_latest)]))

    has_trade = any(spec.get("target_kind") == "trade" for spec in chosen)
    if "trade_target" in pre:
        trade_target = pre.get("trade_target")
    else:
        trade_target = latest_closed_trade_date(current) if has_trade else None
    if "expected_dates" in pre:
        expected = list(pre.get("expected_dates") or [])
    else:
        expected = expected_open_trade_dates(end=trade_target, window_days=required_days) if has_trade else []

    present_map = _present_dates_batch(
        [
            (str(spec["dataset"]), str(spec["table"]), str(spec["date_col"]))
            for spec in chosen
            if spec.get("target_kind") == "trade" and exists_map.get(str(spec["table"]))
        ],
        dates=expected,
    )

    anomaly_totals: dict[str, int] = {}
    if check_anomaly:
        anomaly_totals = _anomaly_totals_batch(chosen, latest_map)

    verdicts: list[dict[str, Any]] = []
    for spec in chosen:
        dataset = str(spec["dataset"])
        table = str(spec["table"])
        exists = bool(exists_map.get(table))
        latest = latest_map.get(table) if exists else None
        warn_after_days = (
            dq_config.DATA_QUALITY_FINANCIAL_WARN_TOLERANCE
            if spec.get("target_kind") == "financial"
            else dq_config.DATA_QUALITY_TRADE_WARN_TOLERANCE
        )
        if spec.get("target_kind") == "financial":
            target = as_of_date - timedelta(days=dq_config.DATA_QUALITY_FINANCIAL_FRESHNESS_WINDOW_DAYS)
        else:
            target = trade_target
        if not exists or spec.get("target_kind") != "trade":
            coverage = _empty_coverage()
        else:
            expected_set = set(expected)
            present_set = set(present_map.get(dataset) or [])
            missing = sorted(expected_set - present_set)
            ratio = (len(present_set) / len(expected_set)) if expected_set else None
            coverage = {
                "expected": len(expected_set),
                "present": len(present_set),
                "ratio": round(ratio, 6) if ratio is not None else None,
                "missing_dates_sample": [item.isoformat() for item in missing[:10]],
            }
        verdict = classify_data_quality(
            dataset=dataset,
            latest=latest,
            target=target,
            table_exists=exists,
            coverage=coverage,
            warn_after_days=warn_after_days,
            min_coverage_ratio=dq_config.DATA_QUALITY_MIN_COVERAGE_RATIO,
            thresholds={
                "warn_after_days": warn_after_days,
                "required_window_days": required_days,
                "min_coverage_ratio": dq_config.DATA_QUALITY_MIN_COVERAGE_RATIO,
                "financial_freshness_window_days": dq_config.DATA_QUALITY_FINANCIAL_FRESHNESS_WINDOW_DAYS,
            },
            meta={
                "label": spec.get("label"),
                "table": spec.get("table"),
                "date_col": spec.get("date_col"),
                "target_kind": spec.get("target_kind"),
                "next_action": spec.get("next_action"),
            },
        )
        if check_anomaly:
            if anomaly_totals.get(dataset, 0) > 0:
                # 批 count 判非零 → 回落原函数(count+samples 逐字同旧·仅异常数据集多 1-2 条)
                anomaly = _assess_physical_anomaly(dataset, spec, latest=latest)
                if dataset == "daily":
                    anomaly = _merge_anomaly(anomaly, _assess_limit_breach_anomaly(spec, latest=latest))
            else:
                anomaly = {"count": 0, "by_column": {}, "samples": []}
            verdict["anomaly"] = anomaly
        verdicts.append(verdict)
    return verdicts


def _spec_date_col(specs: list[dict[str, Any]], table: str) -> str:
    for spec in specs:
        if str(spec["table"]) == table:
            return str(spec["date_col"])
    raise ValueError(f"no spec for table {table}")


def tables_exist_batch(tables: list[str]) -> dict[str, bool]:
    """to_regclass 批查(等价:逐表 table_exists 同判)。dashboard/batch 共用。"""
    rows = fetch_all(
        "SELECT t.tbl AS table_name, to_regclass('public.' || t.tbl) IS NOT NULL AS present FROM unnest(CAST(:tables AS text[])) AS t(tbl)",
        {"tables": [str(t) for t in tables]},
    )
    return {str(row["table_name"]): bool(row.get("present")) for row in rows}


def max_dates_batch(pairs: list[tuple[str, str]]) -> dict[str, date | None]:
    """各表 MAX(date_col) 一条 UNION ALL(等价:逐表 SELECT MAX 同值)。调用方保证表存在。"""
    if not pairs:
        return {}
    segments = []
    for table_name, date_col in pairs:
        table = require_table(table_name)
        column = require_column(table, date_col)
        segments.append(f"SELECT '{table}' AS table_name, MAX({column}) AS latest FROM {table}")
    rows = fetch_all(" UNION ALL ".join(segments), {})
    out: dict[str, date | None] = {}
    for row in rows:
        value = row.get("latest")
        out[str(row["table_name"])] = value if isinstance(value, date) else None
    return out


def _present_dates_batch(
    entries: list[tuple[str, str, str]], *, dates: list[date]
) -> dict[str, list[date]]:
    """各 trade 数据集 present 日期一条 UNION ALL(等价:逐表 _present_dates 同集)。"""
    if not entries or not dates:
        return {key: [] for key, _, _ in entries}
    segments = []
    for key, table_name, date_col in entries:
        table = require_table(table_name)
        column = require_column(table, date_col)
        segments.append(
            f"SELECT '{key}' AS ds, {column} AS data_date FROM {table} WHERE {column} = ANY(:dates) GROUP BY {column}"
        )
    rows = fetch_all(" UNION ALL ".join(segments), {"dates": dates})
    out: dict[str, list[date]] = {key: [] for key, _, _ in entries}
    for row in rows:
        value = row.get("data_date")
        key = str(row.get("ds"))
        if key in out and isinstance(value, date):
            out[key].append(value)
    return {key: sorted(values) for key, values in out.items()}


def _anomaly_totals_batch(specs: list[dict[str, Any]], latest_map: dict[str, date | None]) -> dict[str, int]:
    """anomaly 违例总数批查(判零用):每数据集段 = 原 _assess_physical_anomaly 的 any_pred
    FILTER 同谓词(daily 另加 limit-breach 段·同 _assess_limit_breach_anomaly 谓词)→
    total==0 判定与原函数一致;>0 的调用方回落原函数拿 by_column/samples。"""
    segments: list[str] = []
    params: dict[str, Any] = {}
    for spec in specs:
        dataset = str(spec["dataset"])
        latest = latest_map.get(str(spec["table"]))
        bounds = dq_config.DATA_QUALITY_PHYSICAL_BOUNDS.get(dataset)
        if bounds and latest is not None:
            table = require_table(str(spec["table"]))
            date_col = require_column(table, str(spec["date_col"]))
            any_pred = " OR ".join(f"({b['predicate']})" for b in bounds)
            key = f"latest_{dataset}"
            params[key] = latest
            segments.append(
                f"SELECT '{dataset}' AS ds, COUNT(*) FILTER (WHERE {any_pred}) AS total_rows "
                f"FROM {table} WHERE {date_col} = :{key}"
            )
        if dataset == "daily" and latest is not None and dq_config.DATA_QUALITY_LIMIT_BREACH_BOUNDS:
            q_table = require_table(str(spec["table"]))
            date_col = require_column(q_table, str(spec["date_col"]))
            l_table = require_table(dq_config.DATA_QUALITY_LIMIT_TABLE)
            breach_pred = " OR ".join(f"({b['predicate']})" for b in dq_config.DATA_QUALITY_LIMIT_BREACH_BOUNDS)
            key = f"latest_{dataset}"
            params[key] = latest
            segments.append(
                f"SELECT '{dataset}' AS ds, COUNT(*) FILTER (WHERE {breach_pred}) AS total_rows "
                f"FROM {q_table} q JOIN {l_table} l ON l.ts_code = q.ts_code AND l.{date_col} = q.{date_col} "
                f"WHERE q.{date_col} = :{key}"
            )
    if not segments:
        return {}
    rows = fetch_all(" UNION ALL ".join(segments), params)
    totals: dict[str, int] = {}
    for row in rows:
        totals[str(row["ds"])] = totals.get(str(row["ds"]), 0) + int(row.get("total_rows") or 0)
    return totals


def assess_required_datasets(
    datasets: list[str] | tuple[str, ...],
    as_of: date | str | None = None,
    *,
    required_window_days: int | None = None,
) -> dict[str, Any]:
    verdicts = [
        assess_data_quality(dataset, as_of=as_of, required_window_days=required_window_days)
        for dataset in datasets
    ]
    missing = [item for item in verdicts if item.get("status") == "missing"]
    stale = [item for item in verdicts if item.get("status") == "stale"]
    status = "missing" if missing else ("stale" if stale else "fresh")
    reasons: list[str] = []
    for item in missing + stale:
        dataset = item.get("dataset")
        for reason in item.get("reasons") or []:
            reasons.append(f"{dataset}:{reason}")
    return {
        "status": status,
        "grade": "DEGRADED" if status in {"stale", "missing"} else "OK",
        "as_of": (_date_value(as_of) or date.today()).isoformat(),
        "datasets": verdicts,
        "reasons": reasons,
        "stale_count": len(stale),
        "missing_count": len(missing),
    }


def classify_data_quality(
    *,
    dataset: str,
    latest: date | None,
    target: date | None,
    table_exists: bool,
    coverage: dict[str, Any],
    warn_after_days: int,
    min_coverage_ratio: float,
    thresholds: dict[str, Any] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw_lag_status, severity, lag_days = lag_status(latest=latest, target=target, warn_after_days=warn_after_days)
    coverage_ratio = coverage.get("ratio")
    reasons: list[str] = []
    if not table_exists:
        reasons.append("table_missing")
    if latest is None:
        reasons.append("latest_missing")
    if target is None:
        reasons.append("target_missing")
    if raw_lag_status in {"slightly_lagging", "lagging"} and lag_days is not None:
        reasons.append(f"lag_days={lag_days}")
    if coverage_ratio is not None and coverage_ratio < float(min_coverage_ratio):
        reasons.append(f"coverage_ratio={coverage_ratio}")
    if coverage.get("missing_dates_sample"):
        reasons.append("coverage_missing_dates")

    if not table_exists or latest is None:
        status = "missing"
    elif severity == "ok" and not any(reason.startswith("coverage_ratio=") for reason in reasons):
        status = "fresh"
    else:
        status = "stale"

    return {
        "dataset": dataset,
        "status": status,
        "latest_trade_date": latest.isoformat() if latest else None,
        "target_trade_date": target.isoformat() if target else None,
        "lag_days": lag_days,
        "coverage": coverage,
        "reasons": reasons,
        "thresholds": thresholds or {},
        "lag_status": raw_lag_status,
        "severity": severity,
        **(meta or {}),
    }


def _target_date(spec: dict[str, Any], as_of: date, *, now: datetime | None = None) -> date | None:
    if spec.get("target_kind") == "financial":
        return as_of - timedelta(days=dq_config.DATA_QUALITY_FINANCIAL_FRESHNESS_WINDOW_DAYS)
    # PREMARKET-DATE-SEMANTICS ①(2026-07-16):评「现在」的新鲜度(as_of≥今天)→ target=
    # 最新**已收盘**交易日——盘前 07:30 拿报告日当 target 会要求当日未收盘数据=假 DEGRADED
    # (根因实锤:07:30 查 07-16·按 07-15 查=fresh/OK)。历史回看(as_of<今天)该日收盘
    # 已完成·维持 latest_open 语义。
    current = now or datetime.now()
    if as_of >= current.date():
        return latest_closed_trade_date(current)
    return latest_open_trade_date(as_of)


def _coverage_for_spec(spec: dict[str, Any], *, target: date | None, required_window_days: int) -> dict[str, Any]:
    if spec.get("target_kind") != "trade":
        return _empty_coverage()
    expected = expected_open_trade_dates(end=target, window_days=required_window_days)
    present = _present_dates(
        table_name=str(spec["table"]),
        date_col=str(spec["date_col"]),
        dates=expected,
    )
    expected_set = set(expected)
    present_set = set(present)
    missing = sorted(expected_set - present_set)
    ratio = (len(present_set) / len(expected_set)) if expected_set else None
    return {
        "expected": len(expected_set),
        "present": len(present_set),
        "ratio": round(ratio, 6) if ratio is not None else None,
        "missing_dates_sample": [item.isoformat() for item in missing[:10]],
    }


def _present_dates(*, table_name: str, date_col: str, dates: list[date]) -> list[date]:
    if not dates:
        return []
    table = require_table(table_name)
    column = require_column(table, date_col)
    rows = fetch_all(
        f"""
        SELECT DISTINCT {column} AS data_date
        FROM {table}
        WHERE {column} = ANY(:dates)
        ORDER BY {column}
        """,
        {"dates": dates},
    )
    return [row["data_date"] for row in rows if isinstance(row.get("data_date"), date)]


def _empty_coverage() -> dict[str, Any]:
    return {"expected": 0, "present": 0, "ratio": None, "missing_dates_sample": []}


def _assess_physical_anomaly(dataset: str, spec: dict[str, Any], *, latest: date | None) -> dict[str, Any]:
    """物理约束 anomaly(flag-only、**正交 grade/status**、不改值):扫 latest day,COUNT 违例行 + 前 N 样本。
    谓词/value_expr 取自 DATA_QUALITY_PHYSICAL_BOUNDS(config 常量、非外部输入);NULL 谓词求值非 TRUE → NULL 自动不计。
    table/date_col 过 require_table/require_column 白名单;谓词列是 config 常量(同仓内 gate 固定 SQL 范式)。
    """
    bounds = dq_config.DATA_QUALITY_PHYSICAL_BOUNDS.get(dataset)
    if not bounds or latest is None:
        return {"count": 0, "by_column": {}, "samples": []}
    table = require_table(str(spec["table"]))
    date_col = require_column(table, str(spec["date_col"]))
    any_pred = " OR ".join(f"({b['predicate']})" for b in bounds)
    per_label = ", ".join(f'COUNT(*) FILTER (WHERE {b["predicate"]}) AS "{b["label"]}"' for b in bounds)
    count_rows = fetch_all(
        f"""
        SELECT COUNT(*) FILTER (WHERE {any_pred}) AS total_rows, {per_label}
        FROM {table}
        WHERE {date_col} = :latest
        """,
        {"latest": latest},
    )
    count_row = count_rows[0] if count_rows else {}
    total = int(count_row.get("total_rows") or 0)
    if total == 0:
        return {"count": 0, "by_column": {}, "samples": []}
    by_column = {
        b["label"]: int(count_row.get(b["label"]) or 0)
        for b in bounds
        if int(count_row.get(b["label"]) or 0) > 0
    }
    sample_n = int(dq_config.DATA_QUALITY_ANOMALY_SAMPLE_LIMIT)
    unions = " UNION ALL ".join(
        f"(SELECT '{b['label']}' AS label, ts_code, {date_col}::text AS trade_date, "
        f"({b['value_expr']}) AS value FROM {table} WHERE {date_col} = :latest AND {b['predicate']} LIMIT {sample_n})"
        for b in bounds
    )
    samples = fetch_all(
        f"SELECT label, ts_code, trade_date, value FROM ({unions}) s LIMIT {sample_n}",
        {"latest": latest},
    )
    return {"count": total, "by_column": by_column, "samples": [dict(s) for s in samples]}


def _assess_limit_breach_anomaly(spec: dict[str, Any], *, latest: date | None) -> dict[str, Any]:
    """P1-b 板块感知:close 出涨跌停区间 = anomaly(flag-only、正交、仅 daily)。
    q=ts_daily_quotes JOIN l=ts_daily_limits ON (ts_code, trade_date)——**INNER JOIN** → 无 limit 行
    (停牌/次新无限)自动不参与=skip;谓词带 IS NOT NULL → NULL limit 也 skip;连板真极端在区间内 → 不 flag。
    谓词/value_expr 取自 DATA_QUALITY_LIMIT_BREACH_BOUNDS(config 常量);table/date_col 过白名单。
    """
    bounds = dq_config.DATA_QUALITY_LIMIT_BREACH_BOUNDS
    if latest is None or not bounds:
        return {"count": 0, "by_column": {}, "samples": []}
    q_table = require_table(str(spec["table"]))
    date_col = require_column(q_table, str(spec["date_col"]))
    l_table = require_table(dq_config.DATA_QUALITY_LIMIT_TABLE)
    join = (
        f"FROM {q_table} q JOIN {l_table} l ON l.ts_code = q.ts_code AND l.{date_col} = q.{date_col} "
        f"WHERE q.{date_col} = :latest"
    )
    any_pred = " OR ".join(f"({b['predicate']})" for b in bounds)
    per_label = ", ".join(f'COUNT(*) FILTER (WHERE {b["predicate"]}) AS "{b["label"]}"' for b in bounds)
    count_rows = fetch_all(
        f"SELECT COUNT(*) FILTER (WHERE {any_pred}) AS total_rows, {per_label} {join}",
        {"latest": latest},
    )
    count_row = count_rows[0] if count_rows else {}
    total = int(count_row.get("total_rows") or 0)
    if total == 0:
        return {"count": 0, "by_column": {}, "samples": []}
    by_column = {
        b["label"]: int(count_row.get(b["label"]) or 0)
        for b in bounds
        if int(count_row.get(b["label"]) or 0) > 0
    }
    sample_n = int(dq_config.DATA_QUALITY_ANOMALY_SAMPLE_LIMIT)
    unions = " UNION ALL ".join(
        f"(SELECT '{b['label']}' AS label, q.ts_code, q.{date_col}::text AS trade_date, "
        f"({b['value_expr']}) AS value {join} AND {b['predicate']} LIMIT {sample_n})"
        for b in bounds
    )
    samples = fetch_all(
        f"SELECT label, ts_code, trade_date, value FROM ({unions}) s LIMIT {sample_n}",
        {"latest": latest},
    )
    return {"count": total, "by_column": by_column, "samples": [dict(s) for s in samples]}


def _merge_anomaly(*parts: dict[str, Any]) -> dict[str, Any]:
    """并多个 anomaly 结果到同一 {count, by_column, samples}(label 互斥;count 相加、样本封顶)。"""
    sample_n = int(dq_config.DATA_QUALITY_ANOMALY_SAMPLE_LIMIT)
    count = 0
    by_column: dict[str, int] = {}
    samples: list[dict[str, Any]] = []
    for part in parts:
        count += int(part.get("count") or 0)
        by_column.update(part.get("by_column") or {})
        samples.extend(part.get("samples") or [])
    return {"count": count, "by_column": by_column, "samples": samples[:sample_n]}


def _date_value(value: date | str | None) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(str(value), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"invalid as_of date: {value}")
