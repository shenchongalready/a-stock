from __future__ import annotations

from typing import Any

from src.infrastructure.postgres import fetch_one, fetch_one_returning


ACTION_QUEUE_STATE_CONFLICT = "ACTION_QUEUE_STATE_CONFLICT"
_RESOLVED_STATUSES = {"DONE", "DISMISSED"}
_TARGET_STATUSES = {"ACKED", *_RESOLVED_STATUSES}


class ActionQueueStateConflict(Exception):
    """A user-owned action exists, but its monotonic state rejects the request."""

    def __init__(
        self,
        *,
        action_id: int,
        current_status: str,
        requested_status: str,
    ) -> None:
        self.action_id = int(action_id)
        self.current_status = str(current_status)
        self.requested_status = str(requested_status)
        super().__init__(
            f"action queue item {self.action_id} is {self.current_status}, "
            f"cannot transition to {self.requested_status}"
        )

    def detail(self) -> dict[str, Any]:
        return {
            "code": ACTION_QUEUE_STATE_CONFLICT,
            "action_id": self.action_id,
            "current_status": self.current_status,
            "requested_status": self.requested_status,
        }


def ack_action_queue(user_id: int, action_id: int) -> dict[str, Any]:
    return _update_action_status(user_id, action_id, "ACKED")


def resolve_action_queue(user_id: int, action_id: int, status: str) -> dict[str, Any]:
    normalized = str(status or "").strip().upper()
    if normalized not in _RESOLVED_STATUSES:
        raise ValueError("status must be DONE or DISMISSED")
    return _update_action_status(user_id, action_id, normalized)


def _update_action_status(user_id: int, action_id: int, status: str) -> dict[str, Any]:
    requested_status = str(status or "").strip().upper()
    if requested_status not in _TARGET_STATUSES:
        raise ValueError(f"unsupported action queue status: {requested_status}")

    if requested_status == "ACKED":
        transition_sql = """
            UPDATE action_queue
            SET status = :status, acked_at = now(), updated_at = now()
            WHERE id = :action_id
              AND user_id = :user_id
              AND status = 'PENDING'
            RETURNING *
        """
    else:
        transition_sql = """
            UPDATE action_queue
            SET status = :status, resolved_at = now(), updated_at = now()
            WHERE id = :action_id
              AND user_id = :user_id
              AND status IN ('PENDING', 'ACKED')
            RETURNING *
        """

    params = {
        "status": requested_status,
        "action_id": int(action_id),
        "user_id": int(user_id),
    }
    transitioned = fetch_one_returning(transition_sql, params)
    if transitioned is not None:
        return transitioned

    current = fetch_one(
        """
        SELECT *
        FROM action_queue
        WHERE id = :action_id AND user_id = :user_id
        LIMIT 1
        """,
        {"action_id": int(action_id), "user_id": int(user_id)},
    )
    if current is None:
        # Deliberately identical for a missing id and an id owned by another user.
        raise LookupError(f"action queue item {action_id} not found")

    current_status = str(current.get("status") or "").strip().upper()
    if current_status == requested_status:
        return current
    raise ActionQueueStateConflict(
        action_id=action_id,
        current_status=current_status,
        requested_status=requested_status,
    )


__all__ = [
    "ACTION_QUEUE_STATE_CONFLICT",
    "ActionQueueStateConflict",
    "_update_action_status",
    "ack_action_queue",
    "resolve_action_queue",
]
