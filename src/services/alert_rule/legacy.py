from __future__ import annotations

from src.services.alert_rule.helpers import *

__all__ = [
    'backfill_legacy_watch_conditions',
]


def backfill_legacy_watch_conditions(*, limit: int = 1000) -> dict[str, Any]:
    # tenant-ok: legacy migration scans all account_positions to create paused alert_rules for each owner.
    rows = fetch_all(
        """
        SELECT p.user_id, p.account_id, p.ts_code, p.stock_name, p.watch_conditions
        FROM account_positions p
        WHERE p.watch_conditions IS NOT NULL
          AND btrim(p.watch_conditions) <> ''
          AND NOT EXISTS (
            SELECT 1
            FROM alert_rules r
            WHERE r.user_id = p.user_id
              AND COALESCE(r.account_id, -1) = COALESCE(p.account_id, -1)
              AND r.ts_code = p.ts_code
              AND r.rule_type = 'MAJOR_NEGATIVE_EVENT'
              AND r.params ->> 'legacy_watch_conditions' = p.watch_conditions
          )
        ORDER BY p.updated_at DESC, p.id DESC
        LIMIT :limit
        """,
        {"limit": int(limit)},
    )
    created = 0
    for row in rows:
        payload = {
            "legacy_watch_conditions": row.get("watch_conditions"),
            "migration_source": "account_positions.watch_conditions",
            "migration_note": "legacy free-text condition preserved as paused structured alert rule",
        }
        inserted = fetch_one_returning(
            """
            INSERT INTO alert_rules (
                user_id, account_id, ts_code, stock_name, rule_type, comparator,
                threshold_value, params, cooldown_seconds, status
            )
            VALUES (
                :user_id, :account_id, :ts_code, :stock_name, 'MAJOR_NEGATIVE_EVENT', NULL,
                NULL, CAST(:params AS json), 3600, 'PAUSED'
            )
            RETURNING id
            """,
            {
                "user_id": row.get("user_id"),
                "account_id": row.get("account_id"),
                "ts_code": row.get("ts_code"),
                "stock_name": row.get("stock_name"),
                "params": _json_param(payload),
            },
        )
        if inserted:
            created += 1
    return {"scanned": len(rows), "created": created, "status": "ok"}
