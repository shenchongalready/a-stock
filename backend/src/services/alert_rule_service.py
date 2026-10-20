from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from src.infrastructure.postgres import execute, fetch_all, fetch_one, fetch_one_returning, fetch_page, fetch_val, session_scope
from src.infrastructure.sql_identifiers import require_column
from src.services.account.account_workspace_service import assert_account_owned
from src.services.alert_rule import action_state as _action_state
from src.services.alert_rule import crud as _crud
from src.services.alert_rule import evaluation as _evaluation
from src.services.alert_rule import helpers as _helpers
from src.services.alert_rule import legacy as _legacy
from src.services.alert_rule import queue as _queue
from src.services.alert_rule.helpers import *  # noqa: F403
from src.services.providers.mootdx_quote_service import fetch_latest_intraday_price
from src.services.ops.notification_service import notify
from src.services.stock.stock_metadata_service import get_stock_name


# shim 块车(2026-07-10):原源码审计注释靶(51 行族)已删——审计测试改读
# facade + services/alert_rule/*.py 拼接真源。


def _sync_facade_overrides() -> None:
    bindings = {
        "execute": execute,
        "fetch_all": fetch_all,
        "fetch_one": fetch_one,
        "fetch_one_returning": fetch_one_returning,
        "fetch_page": fetch_page,
        "fetch_val": fetch_val,
        "session_scope": session_scope,
        "require_column": require_column,
        "assert_account_owned": assert_account_owned,
        "fetch_latest_intraday_price": fetch_latest_intraday_price,
        "notify": notify,
        "get_stock_name": get_stock_name,
        "_latest_price": _latest_price,
        "_impact_table_name": _impact_table_name,
        "_event_record_table_name": _event_record_table_name,
        "_major_negative_event_rows": _major_negative_event_rows,
        "_load_event_citations": _load_event_citations,
        "_persist_alert_trigger_transaction": _persist_alert_trigger_transaction,
    }
    for module in (_helpers, _crud, _queue, _action_state, _evaluation, _legacy):
        for name, value in bindings.items():
            if globals().get("_FACADE_SYNC_WRAPPERS", {}).get(name) is value:
                continue
            if hasattr(module, name):
                setattr(module, name, value)


def _action_queue_payload(rule: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    _sync_facade_overrides()
    return _queue._action_queue_payload(rule, snapshot)


def _action_queue_insert_params(rule: dict[str, Any], trigger: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    _sync_facade_overrides()
    return _queue._action_queue_insert_params(rule, trigger, snapshot)


def _create_action_queue_for_trigger(
    rule: dict[str, Any],
    trigger: dict[str, Any],
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    _sync_facade_overrides()
    return _queue._create_action_queue_for_trigger(rule, trigger, snapshot)


def _persist_alert_trigger_transaction(
    rule: dict[str, Any],
    *,
    price: Decimal | None,
    distance: Decimal | None,
    snapshot: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    _sync_facade_overrides()
    return _queue._persist_alert_trigger_transaction(rule, price=price, distance=distance, snapshot=snapshot)


def list_action_queue(user_id: int, *, status: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    _sync_facade_overrides()
    return _queue.list_action_queue(user_id, status=status, limit=limit, offset=offset)


def list_action_queue_grouped(user_id: int) -> dict[str, Any]:
    _sync_facade_overrides()
    return _queue.list_action_queue_grouped(user_id)


def ack_action_queue(user_id: int, action_id: int) -> dict[str, Any]:
    _sync_facade_overrides()
    return _action_state.ack_action_queue(user_id, action_id)


def resolve_action_queue(user_id: int, action_id: int, status: str) -> dict[str, Any]:
    _sync_facade_overrides()
    return _action_state.resolve_action_queue(user_id, action_id, status)


def _update_action_status(user_id: int, action_id: int, status: str) -> dict[str, Any]:
    _sync_facade_overrides()
    return _action_state._update_action_status(user_id, action_id, status)


def _load_event_citations(event_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    _sync_facade_overrides()
    return _evaluation._load_event_citations(event_ids)


def _latest_account_position(rule: dict[str, Any]) -> dict[str, Any] | None:
    _sync_facade_overrides()
    return _evaluation._latest_account_position(rule)


def _evaluate_drop_below_cost_rule(rule: dict[str, Any], price: Decimal | None) -> dict[str, Any]:
    _sync_facade_overrides()
    return _evaluation._evaluate_drop_below_cost_rule(rule, price)


def _evaluate_valuation_low_percentile_rule(rule: dict[str, Any]) -> dict[str, Any]:
    _sync_facade_overrides()
    return _evaluation._evaluate_valuation_low_percentile_rule(rule)


def _major_negative_event_rows(rule: dict[str, Any], *, now: datetime) -> list[dict[str, Any]]:
    _sync_facade_overrides()
    return _evaluation._major_negative_event_rows(rule, now=now)


def _evaluate_major_negative_event_rule(rule: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    _sync_facade_overrides()
    return _evaluation._evaluate_major_negative_event_rule(rule, now=now)


def _evaluate_rule_condition(rule: dict[str, Any], *, price: Decimal | None, now: datetime | None = None) -> dict[str, Any]:
    _sync_facade_overrides()
    return _evaluation._evaluate_rule_condition(rule, price=price, now=now)


def evaluate_alert_rules(*, limit: int = 200, now: datetime | None = None) -> dict[str, Any]:
    _sync_facade_overrides()
    return _evaluation.evaluate_alert_rules(limit=limit, now=now)


def evaluate_alert_rule(rule: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    _sync_facade_overrides()
    return _evaluation.evaluate_alert_rule(rule, now=now)


def create_alert_rule(user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    _sync_facade_overrides()
    return _crud.create_alert_rule(user_id, payload)


def list_alert_rules(
    user_id: int,
    *,
    status: str | None = None,
    ts_code: str | None = None,
    portfolio_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    _sync_facade_overrides()
    return _crud.list_alert_rules(user_id, status=status, ts_code=ts_code, portfolio_id=portfolio_id, limit=limit, offset=offset)


def get_alert_rule(user_id: int, rule_id: int) -> dict[str, Any]:
    _sync_facade_overrides()
    return _crud.get_alert_rule(user_id, rule_id)


def update_alert_rule(user_id: int, rule_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    _sync_facade_overrides()
    return _crud.update_alert_rule(user_id, rule_id, payload)


def delete_alert_rule(user_id: int, rule_id: int) -> dict[str, Any]:
    # BE-024 ③(2026-07-17):facade 原丢弃 crud 返回(-> None)→ DELETE 违 route 声明
    # ApiEnvelope[AlertRule] 返 data:null;crud 本就 RETURNING 实体·透传即契约。
    _sync_facade_overrides()
    return _crud.delete_alert_rule(user_id, rule_id)


def list_alert_triggers(user_id: int, rule_id: int | None = None, *, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    _sync_facade_overrides()
    return _crud.list_alert_triggers(user_id, rule_id, limit=limit, offset=offset)


def backfill_legacy_watch_conditions(*, limit: int = 500) -> dict[str, Any]:
    _sync_facade_overrides()
    return _legacy.backfill_legacy_watch_conditions(limit=limit)


_FACADE_SYNC_WRAPPERS = {
    "_load_event_citations": _load_event_citations,
    "_major_negative_event_rows": _major_negative_event_rows,
    "_persist_alert_trigger_transaction": _persist_alert_trigger_transaction,
}


__all__ = [
    *_helpers.__all__,
    "_action_queue_insert_params",
    "_action_queue_payload",
    "_create_action_queue_for_trigger",
    "_evaluate_drop_below_cost_rule",
    "_evaluate_major_negative_event_rule",
    "_evaluate_rule_condition",
    "_evaluate_valuation_low_percentile_rule",
    "_latest_account_position",
    "_load_event_citations",
    "_major_negative_event_rows",
    "_persist_alert_trigger_transaction",
    "_sync_facade_overrides",
    "_update_action_status",
    "ack_action_queue",
    "assert_account_owned",
    "backfill_legacy_watch_conditions",
    "create_alert_rule",
    "delete_alert_rule",
    "evaluate_alert_rule",
    "evaluate_alert_rules",
    "execute",
    "fetch_all",
    "fetch_latest_intraday_price",
    "fetch_one",
    "fetch_one_returning",
    "fetch_page",
    "fetch_val",
    "get_alert_rule",
    "get_stock_name",
    "list_action_queue",
    "list_alert_rules",
    "list_alert_triggers",
    "notify",
    "require_column",
    "resolve_action_queue",
    "session_scope",
    "update_alert_rule",
]
