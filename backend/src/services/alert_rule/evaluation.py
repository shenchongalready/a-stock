from __future__ import annotations

from datetime import date

from src.services.alert_rule.helpers import *
from src.services.alert_rule.queue import _persist_alert_trigger_transaction
from src.services.ops.notification_service import notification_delivery_status

__all__ = [
    '_load_event_citations',
    '_latest_account_position',
    '_evaluate_drop_below_cost_rule',
    '_evaluate_valuation_low_percentile_rule',
    '_major_negative_event_rows',
    '_evaluate_major_negative_event_rule',
    '_evaluate_rule_condition',
    '_expire_active_rules',
    'evaluate_alert_rules',
    'evaluate_alert_rule',
]


def _load_event_citations(event_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    ids = [str(item) for item in event_ids if item]
    if not ids or not _table_exists("event_source_links"):
        return {}
    rows = fetch_all(
        """
        SELECT l.event_id, l.news_id, l.legacy_news_id, l.source_role,
               l.similarity_score, l.source, l.source_type,
               a.title, a.url, a.published_at
        FROM event_source_links l
        LEFT JOIN news_articles a ON a.id = l.news_id
        WHERE l.event_id = ANY(:event_ids)
        ORDER BY COALESCE(l.similarity_score, 0) DESC, l.id DESC
        """,
        {"event_ids": ids},
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(str(row["event_id"]), []).append(
            {
                "news_id": row.get("news_id"),
                "legacy_news_id": row.get("legacy_news_id"),
                "source_role": row.get("source_role"),
                "similarity_score": str(row.get("similarity_score")) if row.get("similarity_score") is not None else None,
                "source": row.get("source"),
                "source_type": row.get("source_type"),
                "title": row.get("title"),
                "url": row.get("url"),
                "published_at": str(row.get("published_at")) if row.get("published_at") is not None else None,
            }
        )
    return grouped


def _latest_account_position(rule: dict[str, Any]) -> dict[str, Any] | None:
    if rule.get("account_id") is None:
        return None
    return fetch_one(
        """
        SELECT avg_cost
        FROM account_positions
        WHERE user_id = :user_id
          AND ts_code = :ts_code
          AND status = 'ACTIVE'
          AND account_id = :account_id
        LIMIT 1
        """,
        {
            "user_id": int(rule["user_id"]),
            "account_id": rule.get("account_id"),
            "ts_code": rule["ts_code"],
        },
    )


def _evaluate_drop_below_cost_rule(rule: dict[str, Any], price: Decimal | None) -> dict[str, Any]:
    params = _rule_params(rule)
    threshold = _ratio_from_percentish(
        params.get("cost_pct") if params.get("cost_pct") is not None else rule.get("threshold_value"),
        default=Decimal("0"),
    )
    position = _latest_account_position(rule)
    if position is None:
        return {
            "hit": False,
            "threshold": threshold,
            "distance": None,
            "fail_closed": True,
            "evidence": {
                "metric": "cost_drop_pct",
                "reason": "active_account_position_not_found",
                "current_price": str(price) if price is not None else None,
                "cost_pct_threshold": str(threshold) if threshold is not None else None,
            },
        }
    avg_cost = _decimal_or_none(position.get("avg_cost") if position else None)
    drop_pct = (avg_cost - price) / avg_cost if price is not None and avg_cost and avg_cost > 0 else None
    distance = drop_pct - threshold if drop_pct is not None and threshold is not None else None
    return {
        "hit": bool(drop_pct is not None and threshold is not None and drop_pct >= threshold),
        "threshold": threshold,
        "distance": distance,
        "evidence": {
            "metric": "cost_drop_pct",
            "avg_cost": str(avg_cost) if avg_cost is not None else None,
            "current_price": str(price) if price is not None else None,
            "cost_pct_threshold": str(threshold) if threshold is not None else None,
            "cost_drop_pct": str(drop_pct) if drop_pct is not None else None,
        },
    }


def _evaluate_valuation_low_percentile_rule(rule: dict[str, Any]) -> dict[str, Any]:
    params = _rule_params(rule)
    metric = _valuation_metric(params)
    window = _int_param(params.get("pctl_window") or params.get("window"), default=252, minimum=5, maximum=2000)
    threshold_value = params.get("pctl_threshold")
    if threshold_value is None:
        threshold_value = params.get("threshold")
    if threshold_value is None:
        threshold_value = rule.get("threshold_value")
    threshold = _ratio_from_percentish(threshold_value, default=Decimal("0.2"))
    rows = fetch_all(
        """
        SELECT trade_date, pe_ttm, pe, pb
        FROM ts_daily_basic
        WHERE ts_code = :ts_code
        ORDER BY trade_date DESC
        LIMIT :window
        """,
        {"ts_code": rule["ts_code"], "window": window},
    )
    values: list[Decimal] = []
    current_date = None
    for row in rows:
        value = _decimal_or_none(row.get(metric))
        if value is None:
            continue
        if current_date is None:
            current_date = row.get("trade_date")
        values.append(value)
    current_value = values[0] if values else None
    percentile = (
        Decimal(sum(1 for value in values if current_value is not None and value <= current_value)) / Decimal(len(values))
        if current_value is not None and values
        else None
    )
    distance = percentile - threshold if percentile is not None and threshold is not None else None
    return {
        "hit": bool(percentile is not None and threshold is not None and percentile <= threshold),
        "threshold": threshold,
        "distance": distance,
        "evidence": {
            "metric": metric,
            "trade_date": str(current_date) if current_date is not None else None,
            "current_value": str(current_value) if current_value is not None else None,
            "pctl_window": window,
            "sample_size": len(values),
            "pctl_threshold": str(threshold) if threshold is not None else None,
            "current_percentile": str(percentile) if percentile is not None else None,
        },
    }


def _major_negative_event_rows(
    rule: dict[str, Any],
    *,
    lookback_days: int,
    event_types: list[str],
    now: datetime | None,
) -> list[dict[str, Any]]:
    impact_table = _impact_table_name()
    event_table = _event_record_table_name()
    if impact_table is None or event_table is None:
        return []
    params: dict[str, Any] = {
        "ts_code": rule["ts_code"],
        "lookback_days": int(lookback_days),
        "now": _shanghai_wall_clock(now),
    }
    where = [
        "i.ts_code = :ts_code",
        "(e.event_time AT TIME ZONE 'Asia/Shanghai') >= "
        "CAST(:now AS timestamp) - (CAST(:lookback_days AS integer) * INTERVAL '1 day')",
        "(e.event_time AT TIME ZONE 'Asia/Shanghai') <= CAST(:now AS timestamp)",
        # C-0f ① 泄露堵(用户告警):PROPOSED mapping 的影子影响不触发告警规则
        "(i.metadata->>'mapping_status') IS DISTINCT FROM 'PROPOSED'",
    ]
    if event_types:
        where.append("e.event_type = ANY(:event_types)")
        params["event_types"] = event_types
    return fetch_all(
        f"""
        SELECT i.id AS impact_id, i.event_id, i.ts_code, i.stock_name,
               i.impact_direction, i.impact_level, i.mapping_confidence,
               i.final_confidence, i.reasoning, i.risks,
               e.event_title, e.event_level, e.event_type, e.event_time,
               e.final_confidence AS event_final_confidence
        FROM {impact_table} i
        JOIN {event_table} e ON e.event_id = i.event_id
        WHERE {" AND ".join(where)}
        ORDER BY COALESCE(i.final_confidence, 0) DESC,
                 COALESCE(e.event_time, i.created_at) DESC,
                 i.id DESC
        LIMIT 50
        """,
        params,
    )


def _evaluate_major_negative_event_rule(rule: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    params = _rule_params(rule)
    threshold = _major_negative_threshold(params, rule)
    lookback_days = _major_negative_lookback_days(params)
    event_types = _event_type_filter(params)
    weights = _major_negative_level_weights(params)
    candidates: list[dict[str, Any]] = []
    for row in _major_negative_event_rows(rule, lookback_days=lookback_days, event_types=event_types, now=now):
        direction_gate = Decimal("1") if _is_negative_direction(row.get("impact_direction")) else Decimal("0")
        level_key = _upper(row.get("impact_level") or "UNKNOWN") or "UNKNOWN"
        level_weight = weights.get(level_key, weights.get("UNKNOWN", MAJOR_NEGATIVE_DEFAULT_UNKNOWN_LEVEL_WEIGHT))
        confidence = _clamped_ratio(
            row.get("final_confidence") if row.get("final_confidence") is not None else row.get("event_final_confidence"),
            default=Decimal("0"),
        )
        severity = direction_gate * level_weight * confidence
        item = {
            "event_id": row.get("event_id"),
            "event_title": row.get("event_title"),
            "event_type": row.get("event_type"),
            "event_level": row.get("event_level"),
            "event_time": str(row.get("event_time")) if row.get("event_time") is not None else None,
            "impact_id": row.get("impact_id"),
            "impact_direction": row.get("impact_direction"),
            "impact_level": row.get("impact_level"),
            "level_weight": str(level_weight),
            "final_confidence": str(confidence),
            "direction_gate": str(direction_gate),
            "severity_score": str(severity),
            "reasoning": row.get("reasoning"),
            "risks": row.get("risks"),
        }
        candidates.append(item)
    citations = _load_event_citations([str(item["event_id"]) for item in candidates if item.get("event_id")])
    for item in candidates:
        item["citations"] = citations.get(str(item.get("event_id")), [])
    candidates.sort(key=lambda item: Decimal(str(item["severity_score"])), reverse=True)
    hit_event = next((item for item in candidates if Decimal(str(item["severity_score"])) >= threshold), None)
    severity_score = Decimal(str(hit_event["severity_score"])) if hit_event is not None else (Decimal(str(candidates[0]["severity_score"])) if candidates else None)
    distance = severity_score - threshold if severity_score is not None else None
    return {
        "hit": hit_event is not None,
        "threshold": threshold,
        "distance": distance,
        "evidence": {
            "metric": "major_negative_event_severity",
            "severity_threshold": str(threshold),
            "lookback_days": lookback_days,
            "event_types": event_types,
            "level_weights": {key: str(value) for key, value in weights.items()},
            "matched_event": hit_event,
            "candidate_count": len(candidates),
            "candidates": candidates[:10],
            "calibration": {
                "threshold_basis": "event_factor strong-negative line T+5<-1%; default 0.6 lets DIRECT/HIGH+>=0.6 confidence cross",
                "lookback_basis": "T+5 event-study reaction window",
                "unknown_level_policy": "LOW/0.3 fail-safe",
            },
        },
    }


def _evaluate_rule_condition(
    rule: dict[str, Any],
    *,
    price: Decimal | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    rule_type = _upper(rule.get("rule_type"))
    if rule_type == "DROP_BELOW_COST_PCT":
        return _evaluate_drop_below_cost_rule(rule, price)
    if rule_type == "VALUATION_LOW_PCTL":
        return _evaluate_valuation_low_percentile_rule(rule)
    if rule_type == "MAJOR_NEGATIVE_EVENT":
        return _evaluate_major_negative_event_rule(rule, now=now)
    if rule_type in MODELED_NOT_WIRED_RULE_TYPES:
        return {
            "hit": False,
            "threshold": None,
            "distance": None,
            "evidence": {"metric": "modeled_not_wired", "reason": UNSUPPORTED_ACTIVE_RULE_TYPES.get(rule_type)},
        }
    threshold = _decimal_or_none(rule.get("threshold_value"))
    distance = _distance_pct(price, threshold)
    return {
        "hit": _rule_hit(str(rule.get("comparator") or ""), price, threshold),
        "threshold": threshold,
        "distance": distance,
        "evidence": {
            "metric": "price_threshold",
            "current_price": str(price) if price is not None else None,
            "threshold_value": str(threshold) if threshold is not None else None,
        },
    }


def _expire_active_rules(*, as_of_date: date, limit: int, rule_id: int | None = None) -> int:
    return int(
        execute(
            # tenant-ok: internal scheduler closes expired rules across owners; single-rule calls use its loaded id.
            """
            WITH candidates AS MATERIALIZED (
                SELECT id
                FROM alert_rules
                WHERE status = 'ACTIVE'
                  AND valid_until < :as_of_date
                  AND (
                    CAST(:rule_id AS BIGINT) IS NULL
                    OR id = CAST(:rule_id AS BIGINT)
                  )
                ORDER BY id
                LIMIT :limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE alert_rules rule
            SET status = 'EXPIRED', updated_at = now()
            FROM candidates
            WHERE rule.id = candidates.id
              AND rule.status = 'ACTIVE'
            """,
            {"as_of_date": as_of_date, "limit": max(1, min(int(limit), 5000)), "rule_id": rule_id},
        )
        or 0
    )


def _skipped_rule_result(rule: dict[str, Any], *, reason: str) -> dict[str, Any]:
    return {
        "rule_id": rule.get("id"),
        "triggered": False,
        "price": None,
        "distance_pct": None,
        "price_basis": PRICE_BASIS,
        "evaluation_status": _evaluation_status(rule.get("rule_type")),
        "evidence": {"metric": "rule_not_evaluated", "reason": reason},
    }


def evaluate_alert_rules(*, limit: int = 500, now: datetime | None = None) -> dict[str, Any]:
    as_of_wall = _shanghai_wall_clock(now)
    expired = _expire_active_rules(as_of_date=as_of_wall.date(), limit=limit)
    rows = fetch_all(
        # tenant-ok: internal scheduler evaluates all active alert_rules; not user-facing row read.
        """
        SELECT *
        FROM alert_rules
        WHERE status = 'ACTIVE'
          AND (valid_until IS NULL OR valid_until >= :as_of_date)
          AND (
            last_triggered_at IS NULL
            OR last_triggered_at <= now() - (cooldown_seconds || ' seconds')::interval
          )
        ORDER BY last_evaluated_at NULLS FIRST, id
        LIMIT :limit
        """,
        {"limit": int(limit), "as_of_date": as_of_wall.date()},
    )
    evaluated = 0
    triggered = 0
    errors: list[dict[str, Any]] = []
    for rule in rows:
        try:
            result = evaluate_alert_rule(rule, now=as_of_wall, _expiry_checked=True)
            evaluated += 1
            if result.get("triggered"):
                triggered += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("alert rule evaluation failed rule_id=%s error=%s", rule.get("id"), exc)
            errors.append({"rule_id": rule.get("id"), "error": str(exc)[:300]})
    return {"evaluated": evaluated, "triggered": triggered, "expired": expired, "errors": errors}


def evaluate_alert_rule(
    rule: dict[str, Any],
    *,
    now: datetime | None = None,
    _expiry_checked: bool = False,
) -> dict[str, Any]:
    as_of_wall = _shanghai_wall_clock(now)
    if not _expiry_checked and _expire_active_rules(
        as_of_date=as_of_wall.date(),
        limit=1,
        rule_id=int(rule["id"]),
    ):
        return _skipped_rule_result(rule, reason="expired")
    if rule.get("status") is not None and _upper(rule.get("status")) != "ACTIVE":
        return _skipped_rule_result(rule, reason="inactive")
    try:
        _validate_active_rule(int(rule["user_id"]), rule, verify_account=False)
    except (KeyError, ValueError) as exc:
        logger.warning("invalid ACTIVE alert rule skipped rule_id=%s error=%s", rule.get("id"), exc)
        return _skipped_rule_result(rule, reason="invalid_active_rule")
    rule_type = _upper(rule.get("rule_type"))
    quote = None if rule_type == "MAJOR_NEGATIVE_EVENT" else _latest_price(str(rule["ts_code"]))
    price = Decimal(str(quote["price"])) if quote and quote.get("price") is not None else None
    evaluation = _evaluate_rule_condition(rule, price=price, now=as_of_wall)
    threshold = evaluation.get("threshold")
    distance = evaluation.get("distance")
    evaluation_status = _evaluation_status(rule.get("rule_type"))
    if evaluation.get("fail_closed"):
        result = _skipped_rule_result(rule, reason="invalid_active_rule")
        result["evidence"] = evaluation.get("evidence")
        return result
    updated = execute(
        # tenant-ok: internal evaluator updates the rule object it just loaded by primary key.
        """
        UPDATE alert_rules
        SET last_evaluated_at = now(),
            last_eval_price = :price,
            last_distance_pct = :distance,
            updated_at = now()
        WHERE id = :rule_id
          AND status = 'ACTIVE'
          AND (valid_until IS NULL OR valid_until >= :as_of_date)
        """,
        {
            "rule_id": int(rule["id"]),
            "price": price,
            "distance": distance,
            "as_of_date": as_of_wall.date(),
        },
    )
    if updated == 0:
        return _skipped_rule_result(rule, reason="inactive_or_expired")
    if not evaluation.get("hit"):
        return {
            "rule_id": rule["id"],
            "triggered": False,
            "price": price,
            "distance_pct": distance,
            "price_basis": PRICE_BASIS,
            "evaluation_status": evaluation_status,
            "evidence": evaluation.get("evidence"),
        }
    snapshot = {
        "quote": quote,
        "price_basis": PRICE_BASIS,
        "evaluation_status": evaluation_status,
        "rule_type": rule.get("rule_type"),
        "comparator": rule.get("comparator"),
        "threshold_value": str(threshold) if threshold is not None else None,
        "evaluation": evaluation.get("evidence"),
        "evaluated_at": as_of_wall.isoformat(),
    }
    trigger, action = _persist_alert_trigger_transaction(
        rule,
        price=price,
        distance=distance,
        snapshot=snapshot,
    )
    notify_status = "SKIPPED"
    try:
        if rule.get("notify_channels"):
            notify_title = f"价格预警触发 {rule.get('ts_code')}"
            notify_content = f"{rule.get('stock_name') or rule.get('ts_code')} 触发 {rule.get('rule_type')}，当前价 {price}，阈值 {threshold}"
            if rule_type == "MAJOR_NEGATIVE_EVENT":
                matched_event = (evaluation.get("evidence") or {}).get("matched_event") or {}
                event_title = matched_event.get("event_title") or matched_event.get("event_id") or "未知事件"
                severity_score = matched_event.get("severity_score")
                notify_title = f"重大利空预警 {rule.get('ts_code')}"
                notify_content = (
                    f"{rule.get('stock_name') or rule.get('ts_code')} 触发 MAJOR_NEGATIVE_EVENT，"
                    f"严重度 {severity_score}，阈值 {threshold}，事件 {event_title}"
                )
            results = notify(
                title=notify_title,
                content=notify_content,
                channels=_channels(rule.get("notify_channels")),
                payload={"alert_rule_id": rule.get("id"), "alert_trigger_id": trigger.get("id"), "action_queue_id": action.get("id")},
                family_id=rule.get("family_id"),
                user_id=rule.get("user_id"),
                account_id=rule.get("account_id"),
            )
            notify_status = notification_delivery_status(results)
    except Exception as exc:  # noqa: BLE001
        logger.warning("alert notify failed rule_id=%s error=%s", rule.get("id"), exc)
        notify_status = "FAILED"
    execute(
        # tenant-ok: internal evaluator updates the trigger it just created by primary key.
        """
        UPDATE alert_triggers
        SET notify_status = :notify_status
        WHERE id = :trigger_id
        """,
        {"notify_status": notify_status, "trigger_id": trigger.get("id")},
    )
    trigger = {**trigger, "notify_status": notify_status}
    return {
        "rule_id": rule["id"],
        "triggered": True,
        "trigger": trigger,
        "action": action,
        "notify_status": notify_status,
        "price_basis": PRICE_BASIS,
        "evaluation_status": evaluation_status,
        "evidence": evaluation.get("evidence"),
    }
