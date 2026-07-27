from __future__ import annotations

from src.services.alert_rule.helpers import *

__all__ = [
    'create_alert_rule',
    'list_alert_rules',
    'get_alert_rule',
    'update_alert_rule',
    'delete_alert_rule',
    'list_alert_triggers',
]


def create_alert_rule(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    ts_code = _normalize_ts_code(str(payload.get("ts_code") or ""))
    rule_type = _upper(payload.get("rule_type"))
    if rule_type not in ALERT_RULE_TYPES:
        raise ValueError(f"unsupported alert rule type: {rule_type}")
    comparator = _upper(payload.get("comparator") or ("LTE" if rule_type in {"PRICE_REACH_BUY", "DROP_BELOW_COST_PCT", "STOP_LOSS", "VALUATION_LOW_PCTL"} else "GTE"))
    if comparator not in COMPARATORS:
        raise ValueError(f"unsupported comparator: {comparator}")
    status = _upper(payload.get("status") or "ACTIVE")
    if status not in ALERT_RULE_STATUSES:
        raise ValueError(f"unsupported alert rule status: {status}")
    params = dict(payload.get("params") or {})
    unsupported_reason = UNSUPPORTED_ACTIVE_RULE_TYPES.get(rule_type)
    if unsupported_reason and status == "ACTIVE":
        status = "PAUSED"
        params["unsupported_reason"] = unsupported_reason
        params["requested_status"] = "ACTIVE"
        params["paused_by"] = "backend_guard"
    raw_account_id = payload.get("account_id")
    try:
        account_id = int(raw_account_id) if raw_account_id is not None else None
    except (TypeError, ValueError) as exc:
        raise ValueError("account_id must be an integer") from exc
    threshold_value = _decimal_or_none(payload.get("threshold_value"))
    terminal = {
        **payload,
        "user_id": int(user_id),
        "account_id": account_id,
        "rule_type": rule_type,
        "threshold_value": threshold_value,
        "params": params,
        "status": status,
    }
    _validate_active_rule(int(user_id), terminal)
    if account_id is not None and not (status == "ACTIVE" and rule_type == "DROP_BELOW_COST_PCT"):
        assert_account_owned(user_id=int(user_id), account_id=account_id)
    cooldown_seconds = payload.get("cooldown_seconds")
    if cooldown_seconds is None:
        cooldown_seconds = 3600
    row = fetch_one_returning(
        """
        INSERT INTO alert_rules (
            family_id, user_id, account_id, portfolio_id, ts_code, stock_name, rule_type,
            comparator, threshold_value, params, trade_plan_id, cooldown_seconds,
            notify_channels, valid_until, status
        )
        VALUES (
            :family_id, :user_id, :account_id, :portfolio_id, :ts_code, :stock_name, :rule_type,
            :comparator, :threshold_value, CAST(:params AS json), :trade_plan_id, :cooldown_seconds,
            :notify_channels, :valid_until, :status
        )
        RETURNING *
        """,
        {
            "family_id": payload.get("family_id"),
            "user_id": int(user_id),
            "account_id": account_id,
            "portfolio_id": payload.get("portfolio_id"),
            "ts_code": ts_code,
            "stock_name": payload.get("stock_name") or get_stock_name(ts_code),
            "rule_type": rule_type,
            "comparator": comparator,
            "threshold_value": threshold_value,
            "params": _json_param(params),
            "trade_plan_id": payload.get("trade_plan_id"),
            "cooldown_seconds": int(cooldown_seconds),
            "notify_channels": payload.get("notify_channels"),
            "valid_until": payload.get("valid_until"),
            "status": status,
        },
    )
    return _with_price_basis(row) or {}


def list_alert_rules(
    user_id: int,
    *,
    status: str | None = None,
    ts_code: str | None = None,
    portfolio_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    where = ["user_id = :user_id"]
    params: dict[str, Any] = {"user_id": int(user_id)}
    if status:
        where.append("status = :status")
        params["status"] = _upper(status)
    if ts_code:
        where.append("ts_code = :ts_code")
        params["ts_code"] = _normalize_ts_code(ts_code)
    if portfolio_id is not None:
        where.append("portfolio_id = :portfolio_id")
        params["portfolio_id"] = int(portfolio_id)
    where_sql = " AND ".join(where)
    page = fetch_page(
        f"SELECT * FROM alert_rules WHERE {where_sql} ORDER BY id DESC LIMIT :limit OFFSET :offset",
        f"SELECT COUNT(*) FROM alert_rules WHERE {where_sql}",
        params,
        limit=limit,
        offset=offset,
        max_limit=500,
    )
    return _page_with_price_basis(page)


def get_alert_rule(user_id: int, rule_id: int) -> dict[str, Any]:
    row = fetch_one(
        "SELECT * FROM alert_rules WHERE id = :rule_id AND user_id = :user_id LIMIT 1",
        {"rule_id": int(rule_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError(f"alert rule {rule_id} not found")
    return _with_price_basis(row) or {}


def update_alert_rule(user_id: int, rule_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    updates = {key: value for key, value in patch.items() if key in ALERT_RULE_PATCH_COLUMNS and value is not None}
    if not updates:
        return get_alert_rule(user_id, rule_id)
    if "status" in updates:
        updates["status"] = _upper(updates["status"])
        if updates["status"] not in ALERT_RULE_STATUSES:
            raise ValueError(f"unsupported alert rule status: {updates['status']}")
    if "comparator" in updates:
        updates["comparator"] = _upper(updates["comparator"])
        if updates["comparator"] not in COMPARATORS:
            raise ValueError(f"unsupported comparator: {updates['comparator']}")
    if "threshold_value" in updates:
        updates["threshold_value"] = _decimal_or_none(updates["threshold_value"])
    current = fetch_one(
        "SELECT * FROM alert_rules WHERE id = :rule_id AND user_id = :user_id LIMIT 1",
        {"rule_id": int(rule_id), "user_id": int(user_id)},
    )
    if current is None:
        raise LookupError(f"alert rule {rule_id} not found")
    terminal = {**current, **updates}
    _validate_active_rule(int(user_id), terminal)
    set_parts: list[str] = []
    params: dict[str, Any] = {"rule_id": int(rule_id), "user_id": int(user_id)}
    for idx, (column, value) in enumerate(updates.items()):
        safe_column = require_column("alert_rules", column)
        key = f"value_{idx}"
        if column == "params":
            set_parts.append(f"{safe_column} = CAST(:{key} AS json)")
            params[key] = _json_param(value)
        else:
            set_parts.append(f"{safe_column} = :{key}")
            params[key] = value
    set_parts.append("updated_at = now()")
    row = fetch_one_returning(
        f"""
        UPDATE alert_rules
        SET {", ".join(set_parts)}
        WHERE id = :rule_id AND user_id = :user_id
        RETURNING *
        """,
        params,
    )
    if row is None:
        raise LookupError(f"alert rule {rule_id} not found")
    return _with_price_basis(row) or {}


def delete_alert_rule(user_id: int, rule_id: int) -> dict[str, Any]:
    row = fetch_one_returning(
        """
        UPDATE alert_rules
        SET status = 'EXPIRED', updated_at = now()
        WHERE id = :rule_id AND user_id = :user_id
        RETURNING *
        """,
        {"rule_id": int(rule_id), "user_id": int(user_id)},
    )
    if row is None:
        raise LookupError(f"alert rule {rule_id} not found")
    return _with_price_basis(row) or {}


def list_alert_triggers(user_id: int, rule_id: int, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    get_alert_rule(user_id, rule_id)
    page = fetch_page(
        # tenant-ok: get_alert_rule above verifies parent alert_rules.user_id before child trigger lookup.
        """
        SELECT *
        FROM alert_triggers
        WHERE rule_id = :rule_id
        ORDER BY triggered_at DESC, id DESC
        LIMIT :limit OFFSET :offset
        """,
        # tenant-ok: get_alert_rule above verifies parent alert_rules.user_id before child trigger count.
        "SELECT COUNT(*) FROM alert_triggers WHERE rule_id = :rule_id",
        {"rule_id": int(rule_id)},
        limit=limit,
        offset=offset,
        max_limit=200,
    )
    return _page_with_price_basis(page)
