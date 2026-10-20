"""Persistence and owner-token fencing for attribution snapshot V1."""

from __future__ import annotations

import json
from datetime import date
from typing import Any, Mapping

from sqlalchemy import text

from src.infrastructure.postgres import session_scope


class _StaleSnapshotClaim(RuntimeError):
    pass


def ensure_snapshot_identity(identity: Mapping[str, Any]) -> dict[str, Any]:
    params = {
        "user_id": int(identity["user_id"]),
        "account_id": int(identity["account_id"]),
        "canonical_start_date": identity["canonical_start_date"],
        "canonical_end_date": identity["canonical_end_date"],
        "benchmark_index_code": str(identity["benchmark_index_code"]),
        "methodology_version": str(identity["methodology_version"]),
        "is_default": bool(identity.get("is_default", False)),
    }
    with session_scope() as session:
        row = session.execute(
            text(
                """
                INSERT INTO attribution_snapshot_identities (
                    user_id, account_id, canonical_start_date, canonical_end_date,
                    benchmark_index_code, methodology_version, is_default,
                    created_at, updated_at
                )
                VALUES (
                    :user_id, :account_id, :canonical_start_date, :canonical_end_date,
                    :benchmark_index_code, :methodology_version, :is_default,
                    now(), now()
                )
                ON CONFLICT (
                    user_id, account_id, canonical_start_date, canonical_end_date,
                    benchmark_index_code, methodology_version
                )
                DO UPDATE SET
                    is_default = attribution_snapshot_identities.is_default
                                 OR EXCLUDED.is_default,
                    updated_at = now()
                RETURNING *
                """
            ),
            params,
        ).mappings().one()
        return dict(row)


def claim_snapshot_attempt(
    *,
    identity_id: int,
    input_version: str,
    task_run_id: int,
    owner_token: str,
    lease_seconds: int,
) -> dict[str, Any]:
    """Claim one identity or return its immutable same-input version."""

    with session_scope() as session:
        existing = session.execute(
            text(
                """
                SELECT *
                FROM attribution_snapshot_versions
                WHERE identity_id = :identity_id
                  AND input_version = :input_version
                LIMIT 1
                """
            ),
            {"identity_id": int(identity_id), "input_version": str(input_version)},
        ).mappings().one_or_none()
        if existing is not None:
            return {"claimed": False, "version": dict(existing)}
        session.execute(
            text(
                """
                INSERT INTO attribution_snapshot_states (
                    identity_id, claim_generation, updated_at
                )
                VALUES (:identity_id, 0, now())
                ON CONFLICT (identity_id) DO NOTHING
                """
            ),
            {"identity_id": int(identity_id)},
        )
        state = session.execute(
            text(
                """
                UPDATE attribution_snapshot_states
                SET claim_generation = claim_generation + 1,
                    owner_token = :owner_token,
                    lease_expires_at = now()
                        + (CAST(:lease_seconds AS integer) * INTERVAL '1 second'),
                    updated_at = now()
                WHERE identity_id = :identity_id
                  AND (
                      owner_token IS NULL
                      OR lease_expires_at IS NULL
                      OR lease_expires_at <= now()
                  )
                RETURNING claim_generation, lease_expires_at
                """
            ),
            {
                "identity_id": int(identity_id),
                "owner_token": str(owner_token),
                "lease_seconds": max(int(lease_seconds), 1),
            },
        ).mappings().one_or_none()
        if state is None:
            return {"claimed": False, "active": True}
        session.execute(
            text(
                """
                UPDATE attribution_snapshot_attempts
                SET status = 'lease_lost',
                    error_code = COALESCE(
                        error_code, 'ATTRIBUTION_SNAPSHOT_LEASE_EXPIRED'
                    ),
                    lease_expires_at = NULL,
                    finished_at = now(),
                    updated_at = now()
                WHERE identity_id = :identity_id
                  AND status = 'running'
                  AND (
                      lease_expires_at IS NULL
                      OR lease_expires_at <= now()
                  )
                """
            ),
            {"identity_id": int(identity_id)},
        )
        # The state UPDATE can wait behind another owner.  Recheck after
        # acquiring the claim so a version published during that wait is
        # reused instead of computing the same immutable input twice.
        existing = session.execute(
            text(
                """
                SELECT *
                FROM attribution_snapshot_versions
                WHERE identity_id = :identity_id
                  AND input_version = :input_version
                LIMIT 1
                """
            ),
            {"identity_id": int(identity_id), "input_version": str(input_version)},
        ).mappings().one_or_none()
        if existing is not None:
            session.execute(
                text(
                    """
                    UPDATE attribution_snapshot_states
                    SET owner_token = NULL,
                        lease_expires_at = NULL,
                        updated_at = now()
                    WHERE identity_id = :identity_id
                      AND claim_generation = :generation
                      AND owner_token = :owner_token
                    """
                ),
                {
                    "identity_id": int(identity_id),
                    "generation": int(state["claim_generation"]),
                    "owner_token": str(owner_token),
                },
            )
            return {"claimed": False, "version": dict(existing)}
        attempt = session.execute(
            text(
                """
                INSERT INTO attribution_snapshot_attempts (
                    identity_id, task_run_id, input_version, run_generation,
                    owner_token, status, lease_expires_at, started_at,
                    created_at, updated_at
                )
                VALUES (
                    :identity_id, :task_run_id, :input_version, :run_generation,
                    :owner_token, 'running', :lease_expires_at, now(),
                    now(), now()
                )
                RETURNING *
                """
            ),
            {
                "identity_id": int(identity_id),
                "task_run_id": int(task_run_id),
                "input_version": str(input_version),
                "run_generation": int(state["claim_generation"]),
                "owner_token": str(owner_token),
                "lease_expires_at": state["lease_expires_at"],
            },
        ).mappings().one()
        return {
            "claimed": True,
            "generation": int(state["claim_generation"]),
            "lease_expires_at": state["lease_expires_at"],
            "attempt": dict(attempt),
        }


def renew_snapshot_claim(
    *,
    identity_id: int,
    attempt_id: int,
    generation: int,
    owner_token: str,
    lease_seconds: int,
) -> bool:
    with session_scope() as session:
        state = session.execute(
            text(
                """
                UPDATE attribution_snapshot_states
                SET lease_expires_at = now()
                        + (CAST(:lease_seconds AS integer) * INTERVAL '1 second'),
                    updated_at = now()
                WHERE identity_id = :identity_id
                  AND claim_generation = :generation
                  AND owner_token = :owner_token
                  AND lease_expires_at > now()
                RETURNING lease_expires_at
                """
            ),
            _claim_params(
                identity_id=identity_id,
                generation=generation,
                owner_token=owner_token,
                lease_seconds=lease_seconds,
            ),
        ).mappings().one_or_none()
        if state is None:
            return False
        attempt = session.execute(
            text(
                """
                UPDATE attribution_snapshot_attempts
                SET lease_expires_at = :lease_expires_at,
                    updated_at = now()
                WHERE id = :attempt_id
                  AND identity_id = :identity_id
                  AND run_generation = :generation
                  AND owner_token = :owner_token
                  AND status = 'running'
                RETURNING id
                """
            ),
            {
                "attempt_id": int(attempt_id),
                "identity_id": int(identity_id),
                "generation": int(generation),
                "owner_token": str(owner_token),
                "lease_expires_at": state["lease_expires_at"],
            },
        ).scalar_one_or_none()
        if attempt is None:
            raise RuntimeError("snapshot attempt lost while renewing its state claim")
        return True


def publish_snapshot_version(
    *,
    identity_id: int,
    attempt_id: int,
    generation: int,
    owner_token: str,
    input_version: str,
    availability: str,
    data_as_of: date | str | None,
    internal_result: Mapping[str, Any],
    public_result: Mapping[str, Any],
    internal_checksum: str,
    public_checksum: str,
    coverage: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Atomically publish version, terminal attempt and current pointer."""

    try:
        with session_scope() as session:
            version = session.execute(
                text(
                    """
                    INSERT INTO attribution_snapshot_versions (
                        identity_id, input_version, availability, data_as_of,
                        internal_result, public_result, internal_checksum,
                        public_checksum, coverage, generated_at
                    )
                    VALUES (
                        :identity_id, :input_version, :availability, :data_as_of,
                        CAST(:internal_result AS jsonb), CAST(:public_result AS jsonb),
                        :internal_checksum, :public_checksum, CAST(:coverage AS jsonb),
                        now()
                    )
                    ON CONFLICT (identity_id, input_version) DO NOTHING
                    RETURNING *
                    """
                ),
                {
                    "identity_id": int(identity_id),
                    "input_version": str(input_version),
                    "availability": str(availability),
                    "data_as_of": data_as_of,
                    "internal_result": _json(internal_result),
                    "public_result": _json(public_result),
                    "internal_checksum": str(internal_checksum),
                    "public_checksum": str(public_checksum),
                    "coverage": _json(coverage),
                },
            ).mappings().one_or_none()
            if version is None:
                version = session.execute(
                    text(
                        """
                        SELECT *
                        FROM attribution_snapshot_versions
                        WHERE identity_id = :identity_id
                          AND input_version = :input_version
                        """
                    ),
                    {"identity_id": int(identity_id), "input_version": str(input_version)},
                ).mappings().one()
                if (
                    str(version["internal_checksum"]) != str(internal_checksum)
                    or str(version["public_checksum"]) != str(public_checksum)
                ):
                    raise RuntimeError("immutable attribution snapshot checksum conflict")
            state = session.execute(
                text(
                    """
                    UPDATE attribution_snapshot_states
                    SET previous_version_id = CASE
                            WHEN current_version_id IS DISTINCT FROM :version_id
                             AND EXISTS (
                                SELECT 1
                                FROM attribution_snapshot_versions last_good
                                WHERE last_good.id = current_version_id
                                  AND last_good.identity_id = :identity_id
                                  AND last_good.availability
                                      IN ('complete', 'partial')
                             )
                                THEN current_version_id
                            ELSE previous_version_id
                        END,
                        current_version_id = :version_id,
                        owner_token = NULL,
                        lease_expires_at = NULL,
                        updated_at = now()
                    WHERE identity_id = :identity_id
                      AND claim_generation = :generation
                      AND owner_token = :owner_token
                      AND lease_expires_at > now()
                    RETURNING identity_id
                    """
                ),
                {
                    "version_id": int(version["id"]),
                    "identity_id": int(identity_id),
                    "generation": int(generation),
                    "owner_token": str(owner_token),
                },
            ).scalar_one_or_none()
            if state is None:
                # Roll back the immutable INSERT as well; returning from the
                # session_scope would otherwise commit a stale owner's orphan.
                raise _StaleSnapshotClaim
            attempt = session.execute(
                text(
                    """
                    UPDATE attribution_snapshot_attempts
                    SET status = 'succeeded',
                        version_id = :version_id,
                        lease_expires_at = NULL,
                        finished_at = now(),
                        updated_at = now()
                    WHERE id = :attempt_id
                      AND identity_id = :identity_id
                      AND run_generation = :generation
                      AND owner_token = :owner_token
                      AND status = 'running'
                    RETURNING id
                    """
                ),
                {
                    "attempt_id": int(attempt_id),
                    "identity_id": int(identity_id),
                    "generation": int(generation),
                    "owner_token": str(owner_token),
                    "version_id": int(version["id"]),
                },
            ).scalar_one_or_none()
            if attempt is None:
                raise RuntimeError("snapshot attempt lost during publish")
            return dict(version)
    except _StaleSnapshotClaim:
        return None


def finish_snapshot_attempt(
    *,
    identity_id: int,
    attempt_id: int,
    generation: int,
    owner_token: str,
    status: str,
    error_code: str | None = None,
    error_reference: str | None = None,
) -> bool:
    if status not in {"failed", "cancelled", "lease_lost"}:
        raise ValueError("invalid attribution snapshot attempt terminal status")
    with session_scope() as session:
        attempt = session.execute(
            text(
                """
                UPDATE attribution_snapshot_attempts
                SET status = :status,
                    error_code = :error_code,
                    error_reference = :error_reference,
                    lease_expires_at = NULL,
                    finished_at = now(),
                    updated_at = now()
                WHERE id = :attempt_id
                  AND identity_id = :identity_id
                  AND run_generation = :generation
                  AND owner_token = :owner_token
                  AND status = 'running'
                RETURNING id
                """
            ),
            {
                "attempt_id": int(attempt_id),
                "identity_id": int(identity_id),
                "generation": int(generation),
                "owner_token": str(owner_token),
                "status": status,
                "error_code": error_code,
                "error_reference": error_reference,
            },
        ).scalar_one_or_none()
        if attempt is None:
            return False
        released = session.execute(
            text(
                """
                UPDATE attribution_snapshot_states
                SET owner_token = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE identity_id = :identity_id
                  AND claim_generation = :generation
                  AND owner_token = :owner_token
                RETURNING identity_id
                """
            ),
            {
                "identity_id": int(identity_id),
                "generation": int(generation),
                "owner_token": str(owner_token),
            },
        ).scalar_one_or_none()
        return released is not None


def cleanup_attribution_snapshots(*, batch_limit: int = 1000) -> dict[str, int]:
    """Bounded, replayable retention that preserves all current ownership."""

    limit = max(1, min(int(batch_limit), 10_000))
    with session_scope() as session:
        attempts = session.execute(
            text(
                """
                WITH doomed AS MATERIALIZED (
                    SELECT attempt.id
                    FROM attribution_snapshot_attempts attempt
                    LEFT JOIN task_runs task ON task.id = attempt.task_run_id
                    WHERE attempt.created_at < now() - INTERVAL '90 days'
                      AND attempt.status <> 'running'
                      AND COALESCE(task.status, '') NOT IN ('queued', 'running')
                    ORDER BY attempt.created_at, attempt.id
                    LIMIT :limit
                    FOR UPDATE OF attempt SKIP LOCKED
                )
                DELETE FROM attribution_snapshot_attempts attempt
                USING doomed
                WHERE attempt.id = doomed.id
                """
            ),
            {"limit": limit},
        )
        versions = session.execute(
            text(
                """
                WITH doomed AS MATERIALIZED (
                    SELECT version.id
                    FROM attribution_snapshot_versions version
                    LEFT JOIN attribution_snapshot_states state
                      ON state.identity_id = version.identity_id
                    WHERE version.generated_at < now() - INTERVAL '90 days'
                      AND version.id IS DISTINCT FROM state.current_version_id
                      AND version.id IS DISTINCT FROM state.previous_version_id
                      AND NOT EXISTS (
                          SELECT 1
                          FROM attribution_snapshot_attempts attempt
                          WHERE attempt.version_id = version.id
                            AND attempt.status = 'running'
                      )
                    ORDER BY version.generated_at, version.id
                    LIMIT :limit
                    FOR UPDATE OF version SKIP LOCKED
                )
                DELETE FROM attribution_snapshot_versions version
                USING doomed
                WHERE version.id = doomed.id
                """
            ),
            {"limit": limit},
        )
        identities = session.execute(
            text(
                """
                WITH doomed AS MATERIALIZED (
                    SELECT identity.id
                    FROM attribution_snapshot_identities identity
                    LEFT JOIN attribution_snapshot_states state
                      ON state.identity_id = identity.id
                    WHERE identity.updated_at < now() - CASE
                              WHEN identity.is_default
                                  THEN INTERVAL '90 days'
                              ELSE INTERVAL '180 days'
                          END
                      AND state.current_version_id IS NULL
                      AND state.previous_version_id IS NULL
                      AND state.owner_token IS NULL
                      AND NOT EXISTS (
                          SELECT 1
                          FROM attribution_snapshot_attempts attempt
                          WHERE attempt.identity_id = identity.id
                      )
                      AND NOT EXISTS (
                          SELECT 1
                          FROM attribution_snapshot_versions version
                          WHERE version.identity_id = identity.id
                      )
                    ORDER BY identity.updated_at, identity.id
                    LIMIT :limit
                    FOR UPDATE OF identity SKIP LOCKED
                )
                DELETE FROM attribution_snapshot_identities identity
                USING doomed
                WHERE identity.id = doomed.id
                """
            ),
            {"limit": limit},
        )
    return {
        "attempts_deleted": int(attempts.rowcount or 0),
        "versions_deleted": int(versions.rowcount or 0),
        "identities_deleted": int(identities.rowcount or 0),
    }


def _claim_params(
    *,
    identity_id: int,
    generation: int,
    owner_token: str,
    lease_seconds: int,
) -> dict[str, Any]:
    return {
        "identity_id": int(identity_id),
        "generation": int(generation),
        "owner_token": str(owner_token),
        "lease_seconds": max(int(lease_seconds), 1),
    }


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        allow_nan=False,
    )


__all__ = [
    "claim_snapshot_attempt",
    "cleanup_attribution_snapshots",
    "ensure_snapshot_identity",
    "finish_snapshot_attempt",
    "publish_snapshot_version",
    "renew_snapshot_claim",
]
