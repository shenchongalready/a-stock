from __future__ import annotations

from src.services.alert_rule.helpers import *

__all__ = [
    '_action_queue_payload',
    '_action_queue_insert_params',
    '_enqueue_alert_action',
    '_create_action_queue_for_trigger',
    '_persist_alert_trigger_transaction',
    'list_action_queue',
    'list_action_queue_grouped',
]


def _action_queue_payload(rule: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    payload = dict(snapshot)
    params = _rule_params(rule)
    source_report_id = params.get("source_report_id")
    trade_plan_id = rule.get("trade_plan_id") or params.get("trade_plan_id")
    if source_report_id:
        payload["source_report_id"] = source_report_id
    if trade_plan_id:
        payload["trade_plan_id"] = trade_plan_id
    return payload


def _action_queue_insert_params(rule: dict[str, Any], trigger: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    action_payload = _action_queue_payload(rule, snapshot)
    return {
        "family_id": rule.get("family_id"),
        "user_id": rule.get("user_id"),
        "account_id": rule.get("account_id"),
        "portfolio_id": rule.get("portfolio_id"),
        "ts_code": rule["ts_code"],
        "stock_name": rule.get("stock_name"),
        "source_id": trigger.get("id"),
        "action": "BUY" if rule.get("rule_type") == "PRICE_REACH_BUY" else "REVIEW",
        "priority": 10,
        "payload": action_payload,  # 修复车D ST-3:改传 dict·序列化归 enqueue_action 统一
    }


def _enqueue_alert_action(params: dict[str, Any], *, session: Any | None = None) -> dict[str, Any] | None:
    # 修复车D ST-3:alert 域两写点并入 enqueue_action 统一入队(portfolio_id/session 扩参·
    # INSERT 语句/幂等键单一真相在 action_queue_producers);冲突 → None,调用方按需回读既有行
    from src.services.action_queue_producers import enqueue_action

    return enqueue_action(
        user_id=int(params["user_id"]),
        source_type="ALERT",
        source_id=int(params["source_id"]),
        ts_code=str(params["ts_code"] or ""),
        action=str(params["action"]),
        priority=int(params["priority"]),
        payload=params["payload"],
        stock_name=params.get("stock_name"),
        family_id=params.get("family_id"),
        account_id=params.get("account_id"),
        portfolio_id=params.get("portfolio_id"),
        session=session,
    )


def _create_action_queue_for_trigger(
    rule: dict[str, Any],
    trigger: dict[str, Any],
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    action = _enqueue_alert_action(_action_queue_insert_params(rule, trigger, snapshot))
    if action is None:
        action = fetch_one(
            # tenant-ok: source_id is alert_triggers.id created from the current user-owned rule.
            """
            SELECT *
            FROM action_queue
            WHERE source_type = 'ALERT'
              AND source_id = :source_id
            LIMIT 1
            """,
            {"source_id": trigger.get("id")},
        )
    return _with_price_basis(action) or {}


def _persist_alert_trigger_transaction(
    rule: dict[str, Any],
    *,
    price: Decimal | None,
    distance: Decimal | None,
    snapshot: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    with session_scope() as session:
        trigger = dict(
            session.execute(
                # tenant-ok: trigger is created from the in-memory user-owned alert rule.
                text(
                    """
                    INSERT INTO alert_triggers (
                        rule_id, ts_code, trigger_price, distance_pct, snapshot, notify_status
                    )
                    VALUES (:rule_id, :ts_code, :price, :distance, CAST(:snapshot AS json), 'SKIPPED')
                    RETURNING *
                    """
                ),
                {
                    "rule_id": int(rule["id"]),
                    "ts_code": rule["ts_code"],
                    "price": price,
                    "distance": distance,
                    "snapshot": _json_param(snapshot),
                },
            ).mappings().one()
        )
        # 修复车D ST-3:同事务入队走 enqueue_action(session=)——trigger+action 原子性保持
        action = _enqueue_alert_action(_action_queue_insert_params(rule, trigger, snapshot), session=session)
        if action is None:
            action = session.execute(
                # tenant-ok: source_id is alert_triggers.id created in this transaction.
                text(
                    """
                    SELECT *
                    FROM action_queue
                    WHERE source_type = 'ALERT'
                      AND source_id = :source_id
                    LIMIT 1
                    """
                ),
                {"source_id": trigger.get("id")},
            ).mappings().one()
        action = dict(action)
        session.execute(
            # tenant-ok: trigger id was created in this transaction from a user-owned rule.
            text(
                """
                UPDATE alert_triggers
                SET action_queue_id = :action_queue_id, notify_status = 'SKIPPED'
                WHERE id = :trigger_id
                """
            ),
            {"action_queue_id": action.get("id"), "trigger_id": trigger.get("id")},
        )
        session.execute(
            # tenant-ok: rule id is the user-owned rule currently being evaluated.
            text(
                """
                UPDATE alert_rules
                SET last_triggered_at = now(), updated_at = now()
                WHERE id = :rule_id
                """
            ),
            {"rule_id": int(rule["id"])},
        )
    return _with_price_basis(trigger) or {}, _with_price_basis(action) or {}


def list_action_queue(user_id: int, *, status: str | None = None, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    where = ["user_id = :user_id"]
    params: dict[str, Any] = {"user_id": int(user_id)}
    if status:
        where.append("status = :status")
        params["status"] = _upper(status)
    where_sql = " AND ".join(where)
    return fetch_page(
        f"SELECT * FROM action_queue WHERE {where_sql} ORDER BY priority ASC, created_at DESC, id DESC LIMIT :limit OFFSET :offset",
        f"SELECT COUNT(*) FROM action_queue WHERE {where_sql}",
        params,
        limit=limit,
        offset=offset,
        max_limit=200,
    )


_GROUP_KEYS = ("VERIFY", "REPORT", "EVENT", "REVIEW", "ALERT")


def _group_key_for(source_type: str) -> str | None:
    st = str(source_type or "")
    if st == "REPORT_DONE":
        return "REPORT"
    if st == "EVENT_HIT":
        return "EVENT"
    if st.startswith("REVIEW_"):  # ① trigger_kind 折进 source_type → REVIEW 组=前缀匹配
        return "REVIEW"
    if st == "ALERT":
        return "ALERT"
    return None


def _action_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "ts_code": row.get("ts_code"),
        "stock_name": row.get("stock_name"),
        "source_type": row.get("source_type"),
        "source_id": row.get("source_id"),
        "action": row.get("action"),
        "priority": row.get("priority"),
        "status": row.get("status"),
        "payload": row.get("payload"),
        "due_at": str(row["due_at"]) if row.get("due_at") else None,
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
        "actionable": True,
    }


def list_action_queue_grouped(user_id: int) -> dict[str, Any]:
    """K-3:今日工作台五组(VERIFY 虚拟组来自 watchlist·其余四组来自 action_queue 未完结项)。

    每组 {key, count, top:[ActionItem×3]};VERIFY top=伪 item(id=null·actionable=false·
    action='GO_VERIFY')。open 口径=status IN (PENDING, ACKED)(未完结待办)。
    """
    rows = fetch_all(
        """
        SELECT aq.*, COALESCE(aq.stock_name, m.name) AS stock_name
        FROM action_queue aq
        LEFT JOIN stock_metadata m ON m.ts_code = aq.ts_code
        WHERE aq.user_id = :user_id AND aq.status IN ('PENDING', 'ACKED')
        ORDER BY aq.priority ASC, aq.created_at DESC, aq.id DESC
        LIMIT 500
        """,
        {"user_id": int(user_id)},
    )
    grouped: dict[str, list[dict[str, Any]]] = {key: [] for key in _GROUP_KEYS}
    for row in rows:
        key = _group_key_for(str(row.get("source_type") or ""))
        if key:
            grouped[key].append(dict(row))

    # VERIFY 虚拟组:watchlist stage='CANDIDATE'(status ACTIVE)计数+top3——非队列、无 queue id(④)
    verify_rows = fetch_all(
        """
        SELECT w.id, w.ts_code, COALESCE(w.stock_name, m.name) AS stock_name, w.updated_at
        FROM watchlist w
        LEFT JOIN stock_metadata m ON m.ts_code = w.ts_code
        WHERE w.user_id = :user_id AND w.status = 'ACTIVE' AND w.stage = 'CANDIDATE'
        ORDER BY w.updated_at DESC, w.id DESC
        """,
        {"user_id": int(user_id)},
    )
    groups: list[dict[str, Any]] = []
    for key in _GROUP_KEYS:
        if key == "VERIFY":
            top = [
                {
                    "id": None,  # ④ 伪 item:无 queue id、前端不渲 ack/resolve、点击直达个股页
                    "ts_code": row.get("ts_code"),
                    "stock_name": row.get("stock_name"),
                    "source_type": None,
                    "source_id": None,
                    "action": "GO_VERIFY",
                    "priority": None,
                    "status": None,
                    "payload": {"ts_code": row.get("ts_code")},
                    "due_at": None,
                    "created_at": str(row["updated_at"]) if row.get("updated_at") else None,
                    "actionable": False,
                }
                for row in verify_rows[:3]
            ]
            groups.append({"key": key, "count": len(verify_rows), "top": top})
        else:
            items = grouped[key]
            groups.append({"key": key, "count": len(items), "top": [_action_item(r) for r in items[:3]]})
    return {"groups": groups}
