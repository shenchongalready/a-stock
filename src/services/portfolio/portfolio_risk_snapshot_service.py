from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone
from typing import Any

from src.infrastructure.cache import cache_key, get_or_set_json, set_json
from src.infrastructure.postgres import execute, fetch_one, fetch_val
from src.services.account import account_workspace_service
from src.services.portfolio.portfolio_risk_service import analyze_portfolio_risk_exposure
from src.services.portfolio.position_sizing_service import generate_position_suggestions


PORTFOLIO_RISK_QUERY_VERSION = "risk_honesty_v2"
PORTFOLIO_RISK_INPUT_VERSION_SCHEMA = "portfolio_risk_input_v2"
PORTFOLIO_RISK_REDIS_TTL_SECONDS = 60


def get_portfolio_risk_snapshot(
    *,
    user_id: int | None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    realtime: bool = True,
    force_refresh: bool = False,
    overview: dict[str, Any] | None = None,
    max_single_weight: float = 0.20,
    max_industry_weight: float = 0.35,
    max_drawdown_budget: float = 0.12,
) -> dict[str, Any]:
    normalized_user_id = int(user_id or 0)
    normalized_account_id = int(account_id or 0)
    normalized_portfolio_id = int(portfolio_id or 0)
    resolved_overview = _resolve_overview(
        user_id=normalized_user_id,
        account_id=normalized_account_id,
        realtime=realtime,
        overview=overview,
    )
    input_version, cacheable = _resolve_input_version(
        user_id=normalized_user_id,
        account_id=normalized_account_id,
        portfolio_id=normalized_portfolio_id,
        overview=resolved_overview,
    )
    latest_trade_date = _latest_trade_date()
    if force_refresh:
        return refresh_portfolio_risk_snapshot(
            user_id=normalized_user_id,
            account_id=normalized_account_id,
            portfolio_id=normalized_portfolio_id,
            realtime=realtime,
            overview=resolved_overview,
            latest_trade_date=latest_trade_date,
            input_version=input_version,
            input_version_cacheable=cacheable,
            max_single_weight=max_single_weight,
            max_industry_weight=max_industry_weight,
            max_drawdown_budget=max_drawdown_budget,
        )
    if not cacheable:
        return refresh_portfolio_risk_snapshot(
            user_id=normalized_user_id,
            account_id=normalized_account_id,
            portfolio_id=normalized_portfolio_id,
            realtime=realtime,
            overview=resolved_overview,
            latest_trade_date=latest_trade_date,
            input_version=input_version,
            input_version_cacheable=False,
            max_single_weight=max_single_weight,
            max_industry_weight=max_industry_weight,
            max_drawdown_budget=max_drawdown_budget,
        )
    return get_or_set_json(
        _redis_key(
            user_id=normalized_user_id,
            account_id=normalized_account_id,
            portfolio_id=normalized_portfolio_id,
            latest_trade_date=latest_trade_date,
            input_version=input_version,
            realtime=realtime,
            max_single_weight=max_single_weight,
            max_industry_weight=max_industry_weight,
            max_drawdown_budget=max_drawdown_budget,
        ),
        lambda: _load_snapshot(
            user_id=normalized_user_id,
            account_id=normalized_account_id,
            portfolio_id=normalized_portfolio_id,
            latest_trade_date=latest_trade_date,
            realtime=realtime,
            policy_key=_policy_key(max_single_weight, max_industry_weight, max_drawdown_budget),
            input_version=input_version,
        )
        or refresh_portfolio_risk_snapshot(
            user_id=normalized_user_id,
            account_id=normalized_account_id,
            portfolio_id=normalized_portfolio_id,
            realtime=realtime,
            overview=resolved_overview,
            latest_trade_date=latest_trade_date,
            input_version=input_version,
            input_version_cacheable=True,
            max_single_weight=max_single_weight,
            max_industry_weight=max_industry_weight,
            max_drawdown_budget=max_drawdown_budget,
        ),
        ttl_seconds=PORTFOLIO_RISK_REDIS_TTL_SECONDS,
    )


def refresh_portfolio_risk_snapshot(
    *,
    user_id: int | None,
    account_id: int | None = None,
    portfolio_id: int | None = None,
    realtime: bool = True,
    overview: dict[str, Any] | None = None,
    latest_trade_date: date | None = None,
    input_version: str | None = None,
    input_version_cacheable: bool = True,
    max_single_weight: float = 0.20,
    max_industry_weight: float = 0.35,
    max_drawdown_budget: float = 0.12,
) -> dict[str, Any]:
    normalized_user_id = int(user_id or 0)
    normalized_account_id = int(account_id or 0)
    normalized_portfolio_id = int(portfolio_id or 0)
    overview = _resolve_overview(
        user_id=normalized_user_id,
        account_id=normalized_account_id,
        realtime=realtime,
        overview=overview,
    )
    if input_version is None:
        input_version, input_version_cacheable = _resolve_input_version(
            user_id=normalized_user_id,
            account_id=normalized_account_id,
            portfolio_id=normalized_portfolio_id,
            overview=overview,
        )
    trade_date = latest_trade_date or _latest_trade_date()
    exposure = analyze_portfolio_risk_exposure(
        portfolio_id=normalized_portfolio_id if normalized_portfolio_id > 0 else None,
        realtime=realtime,
        overview=overview,
    )
    suggestions = generate_position_suggestions(
        portfolio_id=normalized_portfolio_id if normalized_portfolio_id > 0 else None,
        realtime=realtime,
        exposure=exposure,
        max_single_weight=max_single_weight,
        max_industry_weight=max_industry_weight,
        max_drawdown_budget=max_drawdown_budget,
    )
    scope = _scope(exposure=exposure, account_id=normalized_account_id, portfolio_id=normalized_portfolio_id)
    summary = _summary(exposure, suggestions)
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "query_version": PORTFOLIO_RISK_QUERY_VERSION,
        "snapshot_scope": scope,
        "user_id": normalized_user_id if normalized_user_id > 0 else None,
        "account_id": normalized_account_id if normalized_account_id > 0 else None,
        "portfolio_id": normalized_portfolio_id if normalized_portfolio_id > 0 else None,
        "latest_trade_date": trade_date.isoformat(),
        "realtime": bool(realtime),
        "policy_key": _policy_key(max_single_weight, max_industry_weight, max_drawdown_budget),
        "input_version": input_version,
        "summary": summary,
        "risk_exposure": exposure,
        "position_suggestions": suggestions,
    }
    result = _json_safe(result)
    _save_snapshot(
        result,
        scope=scope,
        user_id=normalized_user_id,
        account_id=normalized_account_id,
        portfolio_id=normalized_portfolio_id,
        latest_trade_date=trade_date,
        policy_key=result["policy_key"],
    )
    response = {
        **result,
        "query_mode": "portfolio_risk_live_snapshot",
        "snapshot": _snapshot_meta(
            hit=False,
            scope=scope,
            user_id=normalized_user_id,
            account_id=normalized_account_id,
            portfolio_id=normalized_portfolio_id,
            latest_trade_date=trade_date,
            generated_at=result["generated_at"],
            input_version=input_version,
        ),
    }
    if input_version_cacheable:
        set_json(
            _redis_key(
                user_id=normalized_user_id,
                account_id=normalized_account_id,
                portfolio_id=normalized_portfolio_id,
                latest_trade_date=trade_date,
                input_version=input_version,
                realtime=realtime,
                max_single_weight=max_single_weight,
                max_industry_weight=max_industry_weight,
                max_drawdown_budget=max_drawdown_budget,
            ),
            response,
            ttl_seconds=PORTFOLIO_RISK_REDIS_TTL_SECONDS,
        )
    return response


def _load_snapshot(
    *,
    user_id: int,
    account_id: int,
    portfolio_id: int,
    latest_trade_date: date,
    realtime: bool,
    policy_key: str,
    input_version: str,
) -> dict[str, Any] | None:
    if not _snapshot_table_exists():
        return None
    scope = _scope(account_id=account_id, portfolio_id=portfolio_id)
    row = fetch_one(
        """
        SELECT snapshot, generated_at
        FROM portfolio_risk_snapshots
        WHERE snapshot_scope = :scope
          AND query_version = :query_version
          AND user_id = :user_id
          AND account_id = :account_id
          AND portfolio_id = :portfolio_id
          AND latest_trade_date = :latest_trade_date
          AND realtime = :realtime
          AND policy_key = :policy_key
        """,
        {
            "scope": scope,
            "query_version": PORTFOLIO_RISK_QUERY_VERSION,
            "user_id": int(user_id or 0),
            "account_id": int(account_id or 0),
            "portfolio_id": int(portfolio_id or 0),
            "latest_trade_date": latest_trade_date,
            "realtime": bool(realtime),
            "policy_key": policy_key,
        },
    )
    if not row or not isinstance(row.get("snapshot"), dict):
        return None
    snapshot = dict(row["snapshot"])
    if snapshot.get("input_version") != input_version:
        return None
    snapshot.update(
        {
            "query_mode": "portfolio_risk_snapshot",
            "snapshot": _snapshot_meta(
                hit=True,
                scope=scope,
                user_id=user_id,
                account_id=account_id,
                portfolio_id=portfolio_id,
                latest_trade_date=latest_trade_date,
                generated_at=_iso(row.get("generated_at")),
                input_version=input_version,
            ),
        }
    )
    return snapshot


def _save_snapshot(
    result: dict[str, Any],
    *,
    scope: str,
    user_id: int,
    account_id: int,
    portfolio_id: int,
    latest_trade_date: date,
    policy_key: str,
) -> None:
    if not _snapshot_table_exists():
        return
    exposure = result.get("risk_exposure") or {}
    suggestions = result.get("position_suggestions") or {}
    execute(
        """
        INSERT INTO portfolio_risk_snapshots (
            snapshot_scope, query_version, user_id, account_id, portfolio_id,
            latest_trade_date, realtime, policy_key, position_count, risk_level,
            risk_summary, risk_exposure, position_suggestions, snapshot, generated_at
        )
        VALUES (
            :scope, :query_version, :user_id, :account_id, :portfolio_id,
            :latest_trade_date, :realtime, :policy_key, :position_count, :risk_level,
            CAST(:risk_summary AS jsonb), CAST(:risk_exposure AS jsonb),
            CAST(:position_suggestions AS jsonb), CAST(:snapshot AS jsonb), now()
        )
        ON CONFLICT (
            snapshot_scope, query_version, user_id, account_id, portfolio_id,
            latest_trade_date, realtime, policy_key
        )
        DO UPDATE SET
            position_count = EXCLUDED.position_count,
            risk_level = EXCLUDED.risk_level,
            risk_summary = EXCLUDED.risk_summary,
            risk_exposure = EXCLUDED.risk_exposure,
            position_suggestions = EXCLUDED.position_suggestions,
            snapshot = EXCLUDED.snapshot,
            generated_at = now()
        """,
        {
            "scope": scope,
            "query_version": PORTFOLIO_RISK_QUERY_VERSION,
            "user_id": int(user_id or 0),
            "account_id": int(account_id or 0),
            "portfolio_id": int(portfolio_id or 0),
            "latest_trade_date": latest_trade_date,
            "realtime": bool(result.get("realtime")),
            "policy_key": policy_key,
            "position_count": int(exposure.get("position_count") or 0),
            "risk_level": exposure.get("risk_level"),
            "risk_summary": json.dumps(result.get("summary") or {}, ensure_ascii=False, default=str),
            "risk_exposure": json.dumps(exposure, ensure_ascii=False, default=str),
            "position_suggestions": json.dumps(suggestions, ensure_ascii=False, default=str),
            "snapshot": json.dumps(result, ensure_ascii=False, default=str),
        },
    )


def _summary(exposure: dict[str, Any], suggestions: dict[str, Any]) -> dict[str, Any]:
    flags = list(exposure.get("risk_flags") or [])
    explanations = list(exposure.get("risk_explanations") or [])
    actions = list(suggestions.get("suggestions") or [])
    confidence = exposure.get("confidence") or {}
    top_industries = sorted(
        list(exposure.get("industry_exposure") or []),
        key=lambda row: float(row.get("weight") or 0),
        reverse=True,
    )[:5]
    top_positions = sorted(
        list(exposure.get("position_factor_details") or []),
        key=lambda row: float(row.get("weight") or 0),
        reverse=True,
    )[:5]
    action_counts: dict[str, int] = {}
    for row in actions:
        action = str(row.get("action") or "UNKNOWN")
        action_counts[action] = action_counts.get(action, 0) + 1
    factor_budget = exposure.get("factor_budget") or {}
    stress_tests = exposure.get("stress_tests") or {}
    worst_stress = stress_tests.get("worst_case") or {}
    return {
        "position_count": exposure.get("position_count") or 0,
        "risk_level": exposure.get("risk_level"),
        "confidence_score": confidence.get("score"),
        "factor_budget_status": factor_budget.get("status"),
        "factor_budget_breach_count": factor_budget.get("breach_count"),
        "worst_stress_scenario": worst_stress.get("label"),
        "worst_stress_loss_pct": worst_stress.get("loss_pct_of_assets"),
        "risk_drivers": exposure.get("risk_drivers") or [],
        "risk_flag_count": len(flags),
        "high_or_medium_flag_count": sum(1 for flag in flags if str(flag.get("level") or "").upper() in {"HIGH", "MEDIUM"}),
        "explanation_levels": {str(row.get("type") or row.get("label") or ""): row.get("level") for row in explanations},
        "target_equity_exposure": suggestions.get("target_equity_exposure"),
        "suggested_cash_ratio": suggestions.get("suggested_cash_ratio"),
        "gross_target_upper": suggestions.get("gross_target_upper"),
        "action_counts": action_counts,
        "top_industries": top_industries,
        "top_positions": top_positions,
        "price_source": exposure.get("price_source"),
        "quote_time": exposure.get("quote_time"),
    }


def _scope(
    *,
    exposure: dict[str, Any] | None = None,
    account_id: int = 0,
    portfolio_id: int = 0,
) -> str:
    raw = str((exposure or {}).get("scope") or "")
    if raw:
        return raw
    if int(portfolio_id or 0) > 0:
        return "research_portfolio"
    if int(account_id or 0) > 0:
        return "account"
    return "all_accounts"


def _latest_trade_date() -> date:
    if _table_exists("ts_daily_quotes"):
        value = fetch_val("SELECT MAX(trade_date) FROM ts_daily_quotes")
        if isinstance(value, date):
            return value
    return date.today()


def _redis_key(
    *,
    user_id: int,
    account_id: int,
    portfolio_id: int,
    latest_trade_date: date,
    input_version: str,
    realtime: bool,
    max_single_weight: float,
    max_industry_weight: float,
    max_drawdown_budget: float,
) -> str:
    return cache_key(
        "portfolio_risk_snapshot",
        PORTFOLIO_RISK_QUERY_VERSION,
        f"user={int(user_id or 0)}",
        f"account={int(account_id or 0)}",
        f"portfolio={int(portfolio_id or 0)}",
        latest_trade_date.isoformat(),
        f"input={input_version}",
        f"realtime={int(bool(realtime))}",
        f"single={float(max_single_weight):.4f}",
        f"industry={float(max_industry_weight):.4f}",
        f"drawdown={float(max_drawdown_budget):.4f}",
    )


def _policy_key(max_single_weight: float, max_industry_weight: float, max_drawdown_budget: float) -> str:
    return f"single={float(max_single_weight):.4f}|industry={float(max_industry_weight):.4f}|drawdown={float(max_drawdown_budget):.4f}"


def _snapshot_meta(
    *,
    hit: bool,
    scope: str,
    user_id: int,
    account_id: int,
    portfolio_id: int,
    latest_trade_date: date,
    generated_at: Any,
    input_version: str,
) -> dict[str, Any]:
    return {
        "snapshot_hit": bool(hit),
        "scope": scope,
        "query_version": PORTFOLIO_RISK_QUERY_VERSION,
        "user_id": user_id if user_id > 0 else None,
        "account_id": account_id if account_id > 0 else None,
        "portfolio_id": portfolio_id if portfolio_id > 0 else None,
        "latest_trade_date": latest_trade_date.isoformat(),
        "input_version": input_version,
        "generated_at": _iso(generated_at),
    }


def _resolve_overview(
    *,
    user_id: int,
    account_id: int,
    realtime: bool,
    overview: dict[str, Any] | None,
) -> dict[str, Any]:
    if overview is not None:
        return overview
    if user_id <= 0:
        raise ValueError("user_id or account-scoped overview is required")
    return account_workspace_service.account_analysis_overview(
        user_id,
        account_id if account_id > 0 else None,
        realtime=realtime,
    )


def _resolve_input_version(
    *,
    user_id: int,
    account_id: int,
    portfolio_id: int,
    overview: dict[str, Any],
) -> tuple[str, bool]:
    try:
        evidence = _load_input_version_evidence(
            user_id=user_id,
            account_id=account_id,
            ts_codes=[str(row.get("ts_code") or "") for row in overview.get("positions") or []],
        )
    except Exception:  # a failed version read must never authorize a stale cache hit
        evidence = {"status": "unavailable"}
        cacheable = False
    else:
        cacheable = True
    return (
        _build_input_version(
            user_id=user_id,
            account_id=account_id,
            portfolio_id=portfolio_id,
            overview=overview,
            evidence=evidence,
        ),
        cacheable,
    )


def _load_input_version_evidence(*, user_id: int, account_id: int, ts_codes: list[str]) -> dict[str, Any]:
    codes = sorted({code.upper() for code in ts_codes if code})
    row = fetch_one(
        """
        WITH trade_version AS (
            SELECT COUNT(*) AS row_count,
                   MAX(updated_at) AS latest_updated_at,
                   md5(COALESCE(string_agg(
                       concat_ws('|', id, account_id, ts_code, stock_name, trade_date, trade_time,
                                 side, price, quantity, amount, fee, tax, external_id, created_at,
                                 updated_at, reason, plan, market_context, emotion_score,
                                 confidence_score, source, status, import_batch_id, trade_fingerprint),
                       ',' ORDER BY id
                   ), '')) AS content_digest
            FROM account_trades
            WHERE user_id = :user_id
              AND status = 'ACTIVE'
              AND (:account_id = 0 OR account_id = :account_id)
        ),
        latest_factor_documents AS (
            SELECT DISTINCT ON (ts_code)
                   ts_code, factor_date, data_as_of, generated_at,
                   md5(document::text) AS document_digest
            FROM factor_snapshot_documents
            WHERE ts_code = ANY(:ts_codes)
            ORDER BY ts_code, factor_date DESC
        )
        SELECT jsonb_build_object(
                   'row_count', trade_version.row_count,
                   'latest_updated_at', trade_version.latest_updated_at,
                   'content_digest', trade_version.content_digest
               ) AS trades,
               COALESCE(
                   (SELECT jsonb_agg(
                       jsonb_build_object(
                           'ts_code', ts_code,
                           'factor_date', factor_date,
                           'data_as_of', data_as_of,
                           'generated_at', generated_at,
                           'document_digest', document_digest
                       ) ORDER BY ts_code
                   ) FROM latest_factor_documents),
                   '[]'::jsonb
               ) AS factor_documents
        FROM trade_version
        """,
        {"user_id": int(user_id or 0), "account_id": int(account_id or 0), "ts_codes": codes},
    )
    return {
        "trades": (row or {}).get("trades") or {},
        "factor_documents": (row or {}).get("factor_documents") or [],
    }


def _build_input_version(
    *,
    user_id: int,
    account_id: int,
    portfolio_id: int,
    overview: dict[str, Any],
    evidence: dict[str, Any],
) -> str:
    payload = {
        "schema": PORTFOLIO_RISK_INPUT_VERSION_SCHEMA,
        "identity": {
            "user_id": int(user_id or 0),
            "account_id": int(account_id or 0),
            "portfolio_id": int(portfolio_id or 0),
        },
        # The overview carries account/cash, complete positions and the exact quote/price
        # evidence consumed by this risk computation.
        "overview": overview,
        "trades": evidence.get("trades") or {},
        "factor_documents": evidence.get("factor_documents") or [],
        "evidence_status": evidence.get("status") or "ready",
    }
    encoded = json.dumps(_canonicalize(payload), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return f"{PORTFOLIO_RISK_INPUT_VERSION_SCHEMA}:{hashlib.sha256(encoded.encode('utf-8')).hexdigest()}"


def _canonicalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _canonicalize(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        items = [_canonicalize(item) for item in value]
        return sorted(items, key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True, default=str))
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _snapshot_table_exists() -> bool:
    return _table_exists("portfolio_risk_snapshots")


def _table_exists(table_name: str) -> bool:
    try:
        return bool(fetch_val("SELECT to_regclass(:table_name)", {"table_name": f"public.{table_name}"}))
    except Exception:
        return False


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else str(value) if value else None


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))
