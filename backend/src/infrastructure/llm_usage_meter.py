from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from src.config import llm_cost_config as cfg
from src.infrastructure.postgres import fetch_all, fetch_one, fetch_one_returning
from src.infrastructure.tenant_context import DB_ROLE_BYPASS, db_role_context


STATUS_OK = "OK"
STATUS_FAILED = "FAILED"
STATUS_BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
TOKEN_STATUS_KNOWN = "KNOWN"
TOKEN_STATUS_UNKNOWN = "UNKNOWN"
COST_STATUS_ESTIMATED = "ESTIMATED"
COST_STATUS_UNKNOWN = "UNKNOWN"


def estimate_llm_cost(
    *,
    model: str | None,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    price_table: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    if prompt_tokens is None or completion_tokens is None:
        return {"token_status": TOKEN_STATUS_UNKNOWN, "cost_status": COST_STATUS_UNKNOWN, "cost_est": None}
    prices = price_table if price_table is not None else cfg.LLM_COST_MODEL_PRICES
    price = prices.get(str(model or "").lower())
    if price is None:
        return {"token_status": TOKEN_STATUS_KNOWN, "cost_status": COST_STATUS_UNKNOWN, "cost_est": None}
    prompt_cost = Decimal(str(prompt_tokens)) * Decimal(str(price["per_1k_prompt"])) / Decimal("1000")
    completion_cost = Decimal(str(completion_tokens)) * Decimal(str(price["per_1k_completion"])) / Decimal("1000")
    return {
        "token_status": TOKEN_STATUS_KNOWN,
        "cost_status": COST_STATUS_ESTIMATED,
        "cost_est": prompt_cost + completion_cost,
    }


def check_llm_budget(
    *,
    feature: str | None,
    user_id: int | None,
) -> dict[str, Any]:
    limits = {
        "per_day": Decimal(str(cfg.LLM_COST_BUDGET_PER_DAY)),
        "per_user_day": Decimal(str(cfg.LLM_COST_BUDGET_PER_USER_DAY)),
        "per_feature_day": Decimal(str(cfg.LLM_COST_BUDGET_PER_FEATURE_DAY)),
    }
    if all(value <= 0 for value in limits.values()):
        return {"allowed": True, "reason": None, "limits": limits, "usage": {}}
    usage = _today_usage(feature=feature, user_id=user_id)
    checks = (
        ("per_day", usage["total_cost"], limits["per_day"]),
        ("per_user_day", usage["user_cost"], limits["per_user_day"]),
        ("per_feature_day", usage["feature_cost"], limits["per_feature_day"]),
    )
    for scope, used, limit in checks:
        if limit > 0 and used >= limit:
            return {
                "allowed": False,
                "reason": f"LLM budget exceeded: {scope} used={used} limit={limit}",
                "scope": scope,
                "limits": limits,
                "usage": usage,
            }
    return {"allowed": True, "reason": None, "limits": limits, "usage": usage}


def record_llm_usage(
    *,
    feature: str | None,
    provider: str | None,
    model: str | None,
    usage: dict[str, Any] | None,
    status: str,
    latency_ms: int | None = None,
    context: dict[str, Any] | None = None,
    error: Exception | None = None,
) -> dict[str, Any] | None:
    usage = usage or {}
    context = context or {}
    prompt_tokens = _int_or_none(usage.get("prompt_tokens"))
    completion_tokens = _int_or_none(usage.get("completion_tokens"))
    total_tokens = _int_or_none(usage.get("total_tokens"))
    estimate = estimate_llm_cost(
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )
    return fetch_one_returning(
        """
        INSERT INTO llm_usage_records (
            occurred_at, feature, provider, model, prompt_tokens, completion_tokens, total_tokens,
            token_status, cost_est, cost_currency, cost_status, ts_code, user_id, task_type,
            task_id, status, latency_ms, error_class, error_message, metadata
        )
        VALUES (
            now(), :feature, :provider, :model, :prompt_tokens, :completion_tokens, :total_tokens,
            :token_status, :cost_est, :cost_currency, :cost_status, :ts_code, :user_id, :task_type,
            :task_id, :status, :latency_ms, :error_class, :error_message, CAST(:metadata AS jsonb)
        )
        RETURNING *
        """,
        {
            "feature": _bounded_text(feature or context.get("feature") or context.get("task_type") or "unknown", 128),
            "provider": _bounded_text(provider, 128),
            "model": _bounded_text(model, 128),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "token_status": estimate["token_status"],
            "cost_est": estimate["cost_est"],
            "cost_currency": cfg.LLM_COST_CURRENCY,
            "cost_status": estimate["cost_status"],
            "ts_code": _bounded_text(context.get("ts_code"), 24),
            "user_id": _int_or_none(context.get("user_id")),
            "task_type": _bounded_text(context.get("task_type") or feature, 128),
            "task_id": _bounded_text(context.get("task_id"), 128),
            "status": _bounded_text(status, 32),
            "latency_ms": latency_ms,
            "error_class": type(error).__name__ if error else None,
            "error_message": _bounded_text(str(error), 500) if error else None,
            "metadata": _json(
                {
                    key: value
                    for key, value in (context.get("metadata") or {}).items()
                    if key not in {"api_key", "token", "secret", "password"}
                }
            ),
        },
    )


def llm_usage_budget_summary(*, hours: int = 24) -> dict[str, Any]:
    summary, _, _ = llm_usage_budget_summary_with_rawcap(hours=hours, rawcap_task_types=None)
    return summary


def llm_usage_budget_summary_with_rawcap(
    *, hours: int = 24, rawcap_task_types: list[str] | None = None, include_latency_agg: bool = False
) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, Any]] | None]:
    """⑥收尾(a2):rawcap 健康双计数(llm_calls 承重 24h/llm_raw_captures 24h)可选并进
    llm 打包(dashboard 传 task_types → 加 'rawcap' 臂=省 raw_capture_health_signal 独立
    1 条);None(其余调用方/RAWCAP 关闭)→ SQL 该臂不在。
    B-P1-8 ①d:include_latency_agg → 加 'latency_agg' 臂(llm_calls 已有 latency_ms·
    按 task_type percentile_cont p50/p95/p99+count·窗随 hours)——metrics 段读口·不重复采;
    两开关全关=SQL 逐字原形零变(其余调用方)。返回 (summary 原 shape, rawcap_counts, latency_agg)。
    rawcap 窗口固定 24h(与 raw_capture_health_signal 语义同·不随 hours)。"""
    bounded_hours = max(1, min(int(hours), 168))
    with_rawcap = rawcap_task_types is not None
    # 附加列/臂全显式 CAST(UNION 类型统一纪律·哨兵扫描覆盖本 SQL 全部变体)
    extra_cols = ""
    if with_rawcap:
        extra_cols += ",\n                   NULL::bigint AS weighted_calls, NULL::bigint AS captures"
    if include_latency_agg:
        extra_cols += (
            ",\n                   NULL::double precision AS lat_p50, NULL::double precision AS lat_p95,"
            " NULL::double precision AS lat_p99"
        )
    rawcap_arm = (
        f"""
            UNION ALL
            SELECT 'rawcap', NULL::bigint, NULL::text, NULL::integer, NULL::bigint, NULL::bigint,
                   NULL::bigint, NULL::numeric,
                   NULL::timestamptz, NULL::text, NULL::bigint, NULL::text, NULL::numeric, NULL::text,
                   NULL::text,
                   (SELECT COUNT(*) FROM llm_calls
                    WHERE task_type = ANY(:rawcap_task_types) AND status = 'OK'
                      AND created_at >= now() - INTERVAL '24 hours'),
                   (SELECT COUNT(*) FROM llm_raw_captures
                    WHERE captured_at >= now() - INTERVAL '24 hours')
                   {", NULL::double precision, NULL::double precision, NULL::double precision" if include_latency_agg else ""}
            """
        if with_rawcap
        else ""
    )
    latency_arm = (
        f"""
            UNION ALL
            SELECT 'latency_agg', row_number() OVER (ORDER BY task_type), task_type,
                   NULL::integer, COUNT(*), NULL::bigint, NULL::bigint, NULL::numeric,
                   NULL::timestamptz, NULL::text, NULL::bigint, NULL::text, NULL::numeric, NULL::text,
                   NULL::text
                   {", NULL::bigint, NULL::bigint" if with_rawcap else ""},
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms),
                   percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms),
                   percentile_cont(0.99) WITHIN GROUP (ORDER BY latency_ms)
            FROM llm_calls
            WHERE created_at >= now() - (:hours * INTERVAL '1 hour')
              AND latency_ms IS NOT NULL
            GROUP BY task_type
            """
        if include_latency_agg
        else ""
    )
    params: dict[str, Any] = {"hours": bounded_hours}
    if with_rawcap:
        params["rawcap_task_types"] = [str(t) for t in rawcap_task_types]
    with db_role_context(DB_ROLE_BYPASS):
        # B-P0-4(2026-07-16):原 3 条(today 全局聚合/features 按 feature 聚合/recent 明细)
        # 同表 → 1 条:聚合两组走 GROUPING SETS(GROUPING(feature)=1 为全局行;feature 值域=
        # 任务类型十几个·有限,排序截断挪 Python,键同旧 ORDER BY cost_est DESC NULLS LAST,
        # call_count DESC LIMIT 20)+ recent 明细段 UNION ALL(段内 ORDER/LIMIT 进子查询·
        # ord 保序;跨段列裸 NULL 由真列钉类型=行值类型与旧逐条查询完全同)。
        bundle = fetch_all(
            f"""
            SELECT 'agg' AS section, NULL::bigint AS ord, feature,
                   GROUPING(feature) AS is_total,
                   COUNT(*) AS call_count,
                   COUNT(*) FILTER (WHERE status = 'BUDGET_EXCEEDED') AS budget_exceeded_count,
                   COUNT(*) FILTER (WHERE cost_status = 'UNKNOWN') AS unknown_cost_count,
                   COALESCE(SUM(cost_est), 0) AS cost_est_sum,
                   NULL::timestamptz AS occurred_at, NULL::text AS model, NULL::bigint AS user_id,
                   NULL::text AS status, NULL::numeric AS cost_est, NULL::text AS cost_status,
                   NULL::text AS error_class{extra_cols}
            FROM llm_usage_records
            WHERE occurred_at >= date_trunc('day', now())
              AND occurred_at < date_trunc('day', now()) + INTERVAL '1 day'
            GROUP BY GROUPING SETS ((), (feature))
            UNION ALL
            SELECT 'recent', r.ord, r.feature, NULL::integer, NULL::bigint, NULL::bigint,
                   NULL::bigint, NULL::numeric,
                   r.occurred_at, r.model, r.user_id, r.status, r.cost_est, r.cost_status, r.error_class{extra_cols}
            FROM (
                SELECT occurred_at, feature, model, user_id, status, cost_est, cost_status, error_class,
                       row_number() OVER (ORDER BY occurred_at DESC) AS ord
                FROM llm_usage_records
                WHERE occurred_at >= now() - (:hours * INTERVAL '1 hour')
                  AND status = 'BUDGET_EXCEEDED'
                ORDER BY occurred_at DESC
                LIMIT 20
            ) r{rawcap_arm}{latency_arm}
            """,
            params,
        )
        rawcap_counts: dict[str, Any] | None = None
        if with_rawcap:
            rawcap_row = next((row for row in bundle if row.get("section") == "rawcap"), None)
            rawcap_counts = {
                "weighted_calls": int((rawcap_row or {}).get("weighted_calls") or 0),
                "captures": int((rawcap_row or {}).get("captures") or 0),
            }
        latency_agg: list[dict[str, Any]] | None = None
        if include_latency_agg:
            latency_agg = [
                {
                    "task_type": row.get("feature"),
                    "count": int(row.get("call_count") or 0),
                    "p50_ms": round(float(row["lat_p50"]), 3) if row.get("lat_p50") is not None else None,
                    "p95_ms": round(float(row["lat_p95"]), 3) if row.get("lat_p95") is not None else None,
                    "p99_ms": round(float(row["lat_p99"]), 3) if row.get("lat_p99") is not None else None,
                }
                for row in sorted(
                    (row for row in bundle if row.get("section") == "latency_agg"),
                    key=lambda r: int(r.get("ord") or 0),
                )
            ]
        bundle = [row for row in bundle if row.get("section") in ("agg", "recent")]
        agg_rows = [row for row in bundle if row.get("section") == "agg"]
        today = next(
            (
                {"call_count": row["call_count"], "budget_exceeded_count": row["budget_exceeded_count"], "unknown_cost_count": row["unknown_cost_count"], "cost_est": row["cost_est_sum"]}
                for row in agg_rows
                if int(row.get("is_total") or 0) == 1
            ),
            # 空表时 GROUPING SETS 的 () 组仍返 1 行(COUNT=0);此回退仅防御驱动异常形
            {"call_count": 0, "budget_exceeded_count": 0, "unknown_cost_count": 0, "cost_est": 0},
        )
        features = sorted(
            (
                {"feature": row["feature"], "call_count": row["call_count"], "budget_exceeded_count": row["budget_exceeded_count"], "unknown_cost_count": row["unknown_cost_count"], "cost_est": row["cost_est_sum"]}
                for row in agg_rows
                if int(row.get("is_total") or 0) == 0
            ),
            key=lambda row: (
                row.get("cost_est") is None,  # NULLS LAST(COALESCE 后实际恒非 None·保形)
                -float(row.get("cost_est") or 0),
                -int(row.get("call_count") or 0),
            ),
        )[:20]
        recent = [
            {k: row.get(k) for k in ("occurred_at", "feature", "model", "user_id", "status", "cost_est", "cost_status", "error_class")}
            for row in sorted(
                (row for row in bundle if row.get("section") == "recent"),
                key=lambda row: int(row.get("ord") or 0),
            )
        ]
    limits = {
        "per_day": float(cfg.LLM_COST_BUDGET_PER_DAY),
        "per_user_day": float(cfg.LLM_COST_BUDGET_PER_USER_DAY),
        "per_feature_day": float(cfg.LLM_COST_BUDGET_PER_FEATURE_DAY),
    }
    exceeded = int(today.get("budget_exceeded_count") or 0)
    budget_touched = _budget_touched(Decimal(str(today.get("cost_est") or 0)), limits["per_day"])
    # O-B(观测性维·2026-07-14):治理态显式三态——修前预算全未配时 status 显空洞 OK,把
    # 「未配置」伪装成「受控」(诚实红线)。字段 additive(status 原值域/触顶逻辑不动·前端 passthrough):
    # ① 价表未配(cost 全 UNKNOWN)→ 计量未启用·成本不可见;② 价表配了但三档预算全 ≤0 →
    # 成本可见·无硬拦预算(纯本地预期态);③ 任一预算 >0 → 受控(现有 OK/WARN 生效)。
    if not cfg.LLM_COST_MODEL_PRICES:
        governance_state = "COST_INVISIBLE"
        governance_label = "计量未启用·成本不可见(价表未配·cost 全 UNKNOWN)"
    elif all(value <= 0 for value in limits.values()):
        governance_state = "NO_ENFORCEMENT"
        governance_label = "成本可见·无硬拦预算(三档预算未配)"
    else:
        governance_state = "ENFORCED"
        governance_label = "预算受控(触顶 WARN/拦截生效)"
    # O-B 增补(2026-07-14):cost 精度诚实面——价表估算是「官方基础价」量级参考,
    # 不是账单实值;COST_INVISIBLE 无成本可标 → null。additive,不动 status/触顶。
    cost_precision = None if governance_state == "COST_INVISIBLE" else "estimate_base"
    cost_precision_note = (
        None
        if cost_precision is None
        else "基准估算·官方基础价·未含中转倍率(gpt-5.5 经 PackyAPI 分组倍率未知)·未区分缓存命中·量级参考非账单实值"
    )
    summary = {
        "status": "WARN" if exceeded > 0 or budget_touched else "OK",
        "governance_state": governance_state,
        "governance_label": governance_label,
        "cost_precision": cost_precision,
        "cost_precision_note": cost_precision_note,
        "currency": cfg.LLM_COST_CURRENCY,
        "limits": limits,
        "today": _usage_row(today),
        "features": [_usage_row(row) for row in features],
        "recent_budget_exceeded": recent,
        "budget_touched": budget_touched,
    }
    return summary, rawcap_counts, latency_agg


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bounded_text(value: Any, limit: int) -> str | None:
    if value in (None, ""):
        return None
    return str(value)[:limit]


def _json(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, default=str)


def _today_usage(*, feature: str | None, user_id: int | None) -> dict[str, Decimal]:
    with db_role_context(DB_ROLE_BYPASS):
        row = fetch_one(
            """
            SELECT
                COALESCE(SUM(cost_est), 0) AS total_cost,
                COALESCE(SUM(CASE WHEN user_id = :user_id THEN cost_est ELSE 0 END), 0) AS user_cost,
                COALESCE(SUM(CASE WHEN feature = :feature THEN cost_est ELSE 0 END), 0) AS feature_cost
            FROM llm_usage_records
            WHERE occurred_at >= date_trunc('day', now())
              AND occurred_at < date_trunc('day', now()) + INTERVAL '1 day'
              AND cost_est IS NOT NULL
            """,
            {"feature": feature, "user_id": user_id},
        ) or {}
    return {
        "total_cost": Decimal(str(row.get("total_cost") or 0)),
        "user_cost": Decimal(str(row.get("user_cost") or 0)),
        "feature_cost": Decimal(str(row.get("feature_cost") or 0)),
    }


def _usage_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        **({"feature": row.get("feature")} if row.get("feature") is not None else {}),
        "call_count": int(row.get("call_count") or 0),
        "budget_exceeded_count": int(row.get("budget_exceeded_count") or 0),
        "unknown_cost_count": int(row.get("unknown_cost_count") or 0),
        "cost_est": float(row.get("cost_est") or 0),
    }


def _budget_touched(cost: Decimal, limit: float) -> bool:
    return limit > 0 and cost >= Decimal(str(limit))
