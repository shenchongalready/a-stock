from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import text

from src.services.shared.ts_code import code_to_ts_code
from src.config.settings import settings
from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_one_returning, fetch_page, fetch_val, session_scope
from src.infrastructure.sql_identifiers import require_column
from src.services.account.account_workspace_service import assert_account_owned
from src.services.providers.mootdx_quote_service import PRICE_BASIS_INTRADAY_1M, fetch_latest_intraday_price
from src.services.ops.notification_service import notify
from src.services.stock.stock_metadata_service import get_stock_name


logger = logging.getLogger(__name__)

PRICE_BASIS = PRICE_BASIS_INTRADAY_1M

ALERT_RULE_TYPES = {
    "PRICE_REACH_BUY",
    "PRICE_REACH_SELL",
    "DROP_BELOW_COST_PCT",
    "STOP_LOSS",
    "TAKE_PROFIT",
    "VALUATION_LOW_PCTL",
    "MAJOR_NEGATIVE_EVENT",
}
COMPARATORS = {"LTE", "GTE", "LT", "GT", "EQ"}
ALERT_RULE_STATUSES = {"ACTIVE", "PAUSED", "TRIGGERED", "EXPIRED"}
ACTION_QUEUE_STATUSES = {"PENDING", "ACKED", "DONE", "DISMISSED"}
PRICE_THRESHOLD_RULE_TYPES = {"PRICE_REACH_BUY", "PRICE_REACH_SELL", "STOP_LOSS", "TAKE_PROFIT"}
WIRED_RULE_TYPES = PRICE_THRESHOLD_RULE_TYPES | {"DROP_BELOW_COST_PCT", "VALUATION_LOW_PCTL", "MAJOR_NEGATIVE_EVENT"}
MODELED_NOT_WIRED_RULE_TYPES: set[str] = set()
UNSUPPORTED_ACTIVE_RULE_TYPES: dict[str, str] = {}
_ALERT_DISTANCE_UNITS = {
    **{rule_type: "relative_ratio" for rule_type in PRICE_THRESHOLD_RULE_TYPES},
    "DROP_BELOW_COST_PCT": "ratio_delta",
    "VALUATION_LOW_PCTL": "percentile_delta",
    "MAJOR_NEGATIVE_EVENT": "score_delta",
}
ALERT_RULE_PATCH_COLUMNS = {
    "status",
    "comparator",
    "threshold_value",
    "params",
    "cooldown_seconds",
    "notify_channels",
    "valid_until",
}
NEGATIVE_EVENT_DIRECTIONS = {"NEGATIVE", "BEARISH", "RISK", "DOWN", "BAD", "利空", "负面"}
MAJOR_NEGATIVE_DEFAULT_UNKNOWN_LEVEL_WEIGHT = Decimal("0.3")
MAJOR_NEGATIVE_MAX_LOOKBACK_DAYS = 60
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")



__all__ = [
    'json',
    'logging',
    'datetime',
    'Decimal',
    'Any',
    'text',
    'settings',
    'execute',
    'fetch_all',
    'fetch_one',
    'fetch_one_returning',
    'fetch_page',
    'fetch_val',
    'session_scope',
    'require_column',
    'assert_account_owned',
    'PRICE_BASIS_INTRADAY_1M',
    'fetch_latest_intraday_price',
    'notify',
    'get_stock_name',
    'logger',
    'PRICE_BASIS',
    'ALERT_RULE_TYPES',
    'COMPARATORS',
    'ALERT_RULE_STATUSES',
    'ACTION_QUEUE_STATUSES',
    'PRICE_THRESHOLD_RULE_TYPES',
    'WIRED_RULE_TYPES',
    'MODELED_NOT_WIRED_RULE_TYPES',
    'UNSUPPORTED_ACTIVE_RULE_TYPES',
    'ALERT_RULE_PATCH_COLUMNS',
    'NEGATIVE_EVENT_DIRECTIONS',
    'MAJOR_NEGATIVE_DEFAULT_UNKNOWN_LEVEL_WEIGHT',
    'MAJOR_NEGATIVE_MAX_LOOKBACK_DAYS',
    'SHANGHAI_TZ',
    '_normalize_ts_code',
    '_upper',
    '_json_param',
    '_channels',
    '_evaluation_status',
    '_table_exists',
    '_with_price_basis',
    '_page_with_price_basis',
    '_latest_price',
    '_distance_pct',
    '_rule_hit',
    '_rule_params',
    '_decimal_or_none',
    '_validate_active_rule',
    '_aware_utc_now',
    '_shanghai_wall_clock',
    '_ratio_from_percentish',
    '_int_param',
    '_clamped_ratio',
    '_major_negative_level_weights',
    '_major_negative_threshold',
    '_major_negative_lookback_days',
    '_event_type_filter',
    '_impact_table_name',
    '_event_record_table_name',
    '_is_negative_direction',
    '_valuation_metric',
]


def _normalize_ts_code(ts_code: str) -> str:
    value = (ts_code or "").strip().upper()
    if not value:
        raise ValueError("ts_code is required")
    return code_to_ts_code(value)  # ST-2 R5(案 B):用户 API 裸码补后缀


def _upper(value: Any) -> str:
    return str(value or "").strip().upper()


def _json_param(value: Any) -> str | None:
    if value in (None, ""):
        return None
    return json.dumps(value, ensure_ascii=False, default=str)


def _channels(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


def _evaluation_status(rule_type: Any) -> str:
    normalized = _upper(rule_type)
    if normalized in WIRED_RULE_TYPES:
        return "WIRED"
    if normalized in MODELED_NOT_WIRED_RULE_TYPES:
        return "MODELED_NOT_WIRED"
    return "MODELED_NOT_WIRED"


def _table_exists(table_name: str) -> bool:
    return bool(fetch_val("SELECT to_regclass(:table_name)", {"table_name": f"public.{table_name}"}))


def _with_price_basis(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    projected = {
        **row,
        "price_basis": PRICE_BASIS,
        "evaluation_status": _evaluation_status(row.get("rule_type")),
    }
    if "rule_type" in row:
        projected["last_distance"] = row.get("last_distance_pct")
        projected["last_distance_unit"] = _ALERT_DISTANCE_UNITS.get(_upper(row.get("rule_type")))
    return projected


def _page_with_price_basis(page: dict[str, Any]) -> dict[str, Any]:
    return {**page, "price_basis": PRICE_BASIS, "rows": [_with_price_basis(row) for row in page.get("rows", [])]}


def _latest_price(ts_code: str) -> dict[str, Any] | None:
    return _with_price_basis(fetch_latest_intraday_price(ts_code))


def _distance_pct(price: Decimal | None, threshold: Decimal | None) -> Decimal | None:
    if price is None or threshold in (None, Decimal("0")):
        return None
    return (price - threshold) / threshold


def _rule_hit(comparator: str, price: Decimal | None, threshold: Decimal | None) -> bool:
    if price is None or threshold is None:
        return False
    if comparator == "LTE":
        return price <= threshold
    if comparator == "GTE":
        return price >= threshold
    if comparator == "LT":
        return price < threshold
    if comparator == "GT":
        return price > threshold
    if comparator == "EQ":
        return price == threshold
    return False


def _rule_params(rule: dict[str, Any]) -> dict[str, Any]:
    params = rule.get("params")
    if isinstance(params, dict):
        return params
    if isinstance(params, str) and params.strip():
        try:
            loaded = json.loads(params)
        except json.JSONDecodeError:
            return {}
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _decimal_or_none(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("numeric value is invalid") from exc
    if not parsed.is_finite():
        raise ValueError("numeric value must be finite")
    return parsed


def _validate_active_rule(
    user_id: int,
    rule: dict[str, Any],
    *,
    verify_account: bool = True,
) -> None:
    """Validate the final persisted shape of an ACTIVE rule before any write/side effect."""
    if _upper(rule.get("status") or "ACTIVE") != "ACTIVE":
        return
    rule_type = _upper(rule.get("rule_type"))
    threshold = _decimal_or_none(rule.get("threshold_value"))
    if rule_type in PRICE_THRESHOLD_RULE_TYPES and (threshold is None or threshold <= 0):
        raise ValueError(f"{rule_type} ACTIVE threshold_value must be positive")
    if rule_type != "DROP_BELOW_COST_PCT":
        return
    raw_account_id = rule.get("account_id")
    try:
        account_id = int(raw_account_id) if raw_account_id is not None else None
    except (TypeError, ValueError) as exc:
        raise ValueError("DROP_BELOW_COST_PCT ACTIVE requires a valid account_id") from exc
    if account_id is None or account_id <= 0:
        raise ValueError("DROP_BELOW_COST_PCT ACTIVE requires an owned account_id")
    params = _rule_params(rule)
    raw_cost_threshold = params.get("cost_pct") if params.get("cost_pct") is not None else threshold
    try:
        _ratio_from_percentish(raw_cost_threshold, default=Decimal("0"))
    except ValueError as exc:
        raise ValueError("DROP_BELOW_COST_PCT cost threshold must be a non-negative number") from exc
    if threshold is not None and threshold < 0:
        raise ValueError("DROP_BELOW_COST_PCT threshold_value must be non-negative")
    if not verify_account:
        return
    try:
        assert_account_owned(user_id=int(user_id), account_id=account_id)
    except (LookupError, TypeError, ValueError) as exc:
        raise ValueError("DROP_BELOW_COST_PCT account_id is not owned by current user") from exc


def _aware_utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _shanghai_wall_clock(value: datetime | None = None) -> datetime:
    observed = value if value is not None else _aware_utc_now()
    if observed.tzinfo is None:
        return observed
    return observed.astimezone(SHANGHAI_TZ).replace(tzinfo=None)


def _ratio_from_percentish(value: Any, *, default: Decimal | None = None) -> Decimal | None:
    ratio = _decimal_or_none(value)
    if ratio is None:
        return default
    if ratio < 0:
        raise ValueError("ratio threshold must be non-negative")
    if ratio > 1:
        ratio = ratio / Decimal("100")
    return ratio


def _int_param(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return min(max(parsed, minimum), maximum)


def _clamped_ratio(value: Any, *, default: Decimal) -> Decimal:
    parsed = _decimal_or_none(value)
    if parsed is None:
        return default
    if parsed < 0:
        return Decimal("0")
    if parsed > 1:
        return Decimal("1")
    return parsed


def _major_negative_level_weights(params: dict[str, Any]) -> dict[str, Decimal]:
    raw = params.get("level_weights") or params.get("impact_level_weights") or settings.alert_major_negative_level_weights
    parsed: Any = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {}
    weights: dict[str, Decimal] = {}
    if isinstance(parsed, dict):
        for key, value in parsed.items():
            weights[_upper(key)] = _clamped_ratio(value, default=MAJOR_NEGATIVE_DEFAULT_UNKNOWN_LEVEL_WEIGHT)
    defaults = {
        # EVENT-SEVERITY-001 calibration: DIRECT negative impacts have validated T+5 avg -1.0456%,
        # matching event_factor_service's strong-negative line (T+5 < -1%).
        "CRITICAL": Decimal("1.0"),
        "HIGH": Decimal("1.0"),
        "DIRECT": Decimal("1.0"),
        # SECONDARY/MEDIUM stay below DIRECT; sample count is thin, so this remains a documented
        # heuristic fallback until enough validated T+5 rows accumulate.
        "MEDIUM": Decimal("0.6"),
        "SECONDARY": Decimal("0.6"),
        # LOW/WEAK/UNKNOWN are fail-safe: unknown levels must not masquerade as major events.
        "LOW": Decimal("0.3"),
        "WEAK": Decimal("0.3"),
        "UNKNOWN": MAJOR_NEGATIVE_DEFAULT_UNKNOWN_LEVEL_WEIGHT,
    }
    return {**defaults, **weights}


def _major_negative_threshold(params: dict[str, Any], rule: dict[str, Any]) -> Decimal:
    raw = params.get("severity_threshold")
    if raw is None:
        raw = params.get("threshold")
    if raw is None:
        raw = rule.get("threshold_value")
    if raw is None:
        raw = settings.alert_major_negative_severity_threshold
    # Default 0.6 is calibrated to event_factor's T+5<-1% strong-negative line:
    # DIRECT/HIGH + >=0.6 confidence crosses; SECONDARY/MEDIUM needs max confidence.
    return _clamped_ratio(raw, default=Decimal("0.6"))


def _major_negative_lookback_days(params: dict[str, Any]) -> int:
    # Default 5 anchors the existing event-study T+5 reaction window.
    return _int_param(
        params.get("lookback_days"),
        default=int(settings.alert_major_negative_lookback_days),
        minimum=1,
        maximum=MAJOR_NEGATIVE_MAX_LOOKBACK_DAYS,
    )


def _event_type_filter(params: dict[str, Any]) -> list[str]:
    raw = params.get("event_types") or params.get("event_type")
    if raw is None:
        return []
    if isinstance(raw, str):
        return [item.strip() for item in raw.split(",") if item.strip()]
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def _impact_table_name() -> str | None:
    if _table_exists("event_stock_impacts"):
        return "event_stock_impacts"
    return None


def _event_record_table_name() -> str | None:
    if _table_exists("event_records"):
        return "event_records"
    if _table_exists("events"):
        return "events"
    return None


def _is_negative_direction(value: Any) -> bool:
    normalized = _upper(value)
    return normalized in NEGATIVE_EVENT_DIRECTIONS or "NEGATIVE" in normalized or "利空" in normalized or "负面" in normalized


def _valuation_metric(params: dict[str, Any]) -> str:
    metric = str(params.get("metric") or params.get("valuation_metric") or "pe_ttm").strip().lower()
    if metric not in {"pe_ttm", "pe", "pb"}:
        raise ValueError("valuation metric must be one of pe_ttm, pe, pb")
    return metric
