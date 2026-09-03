"""Canonical input generations for owned attribution snapshots.

Every fact-table trigger makes its domain incomplete first.  A central writer
may clear that guard only inside the same transaction that published the fact
rows.  Snapshot workers therefore never compensate for an untracked write by
scanning source tables.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from typing import Any, Mapping

from sqlalchemy import text

from src.infrastructure.postgres import session_scope


INPUT_VERSION_SCHEMA = "attribution-input-version:v1"
METHODOLOGY_VERSION = "attribution_snapshot_v1"
GLOBAL_SCOPE = "global"

ACCOUNT_TRADES_DOMAIN = "account_trades"
ACCOUNT_CASH_FLOWS_DOMAIN = "account_cash_flows"
TRADE_CALENDAR_DOMAIN = "trade_calendar"
DAILY_QUOTES_DOMAIN = "ts_daily_quotes"
ADJ_FACTORS_DOMAIN = "ts_adj_factors"
INDEX_CONSTITUENTS_DOMAIN = "index_constituents"
ATTRIBUTION_MARKET_RETURNS_DOMAIN = "attribution_market_returns"
FACTOR_EXPOSURES_DOMAIN = "factor_exposures"
FACTOR_RETURNS_DOMAIN = "factor_returns"
SPECIFIC_RETURNS_DOMAIN = "specific_returns"
FACTOR_COVARIANCE_DOMAIN = "factor_covariance"
SPECIFIC_RISK_DOMAIN = "specific_risk"
MARKET_BATCH_DOMAIN = "market_batch"
RISK_BATCH_DOMAIN = "risk_batch"

ACCOUNT_DOMAINS = (ACCOUNT_TRADES_DOMAIN, ACCOUNT_CASH_FLOWS_DOMAIN)
MARKET_BATCH_MEMBERS = (
    TRADE_CALENDAR_DOMAIN,
    DAILY_QUOTES_DOMAIN,
    ADJ_FACTORS_DOMAIN,
    INDEX_CONSTITUENTS_DOMAIN,
    ATTRIBUTION_MARKET_RETURNS_DOMAIN,
)
RISK_BATCH_MEMBERS = (
    FACTOR_EXPOSURES_DOMAIN,
    FACTOR_RETURNS_DOMAIN,
    SPECIFIC_RETURNS_DOMAIN,
    FACTOR_COVARIANCE_DOMAIN,
    SPECIFIC_RISK_DOMAIN,
)
SOURCE_GLOBAL_DOMAINS = (
    TRADE_CALENDAR_DOMAIN,
    DAILY_QUOTES_DOMAIN,
    ADJ_FACTORS_DOMAIN,
    INDEX_CONSTITUENTS_DOMAIN,
    ATTRIBUTION_MARKET_RETURNS_DOMAIN,
    FACTOR_EXPOSURES_DOMAIN,
    FACTOR_RETURNS_DOMAIN,
    SPECIFIC_RETURNS_DOMAIN,
    FACTOR_COVARIANCE_DOMAIN,
    SPECIFIC_RISK_DOMAIN,
)
GLOBAL_DOMAINS = (*SOURCE_GLOBAL_DOMAINS, MARKET_BATCH_DOMAIN, RISK_BATCH_DOMAIN)
_BATCH_MEMBERS = {
    MARKET_BATCH_DOMAIN: MARKET_BATCH_MEMBERS,
    RISK_BATCH_DOMAIN: RISK_BATCH_MEMBERS,
}
_DOMAIN_BATCH = {
    member: batch
    for batch, members in _BATCH_MEMBERS.items()
    for member in members
}
if (
    sum(len(members) for members in _BATCH_MEMBERS.values()) != len(_DOMAIN_BATCH)
    or set(_DOMAIN_BATCH) != set(SOURCE_GLOBAL_DOMAINS)
):
    raise RuntimeError(
        "attribution input batch membership must partition source global domains"
    )


class AttributionInputsUnavailable(RuntimeError):
    """One or more source domains are dirty or incomplete."""


def account_input_scope(user_id: int, account_id: int) -> str:
    return f"user:{int(user_id)}:account:{int(account_id)}"


def normalize_snapshot_identity(identity: Mapping[str, Any]) -> dict[str, Any]:
    start = _date_value(identity.get("canonical_start_date") or identity.get("start_date"))
    end = _date_value(identity.get("canonical_end_date") or identity.get("end_date"))
    if start is None or end is None:
        raise ValueError("attribution snapshot start_date and end_date are required")
    if end < start:
        raise ValueError("attribution snapshot end_date must not precede start_date")
    benchmark = str(identity.get("benchmark_index_code") or "000300.SH").strip().upper()
    methodology = str(identity.get("methodology_version") or METHODOLOGY_VERSION).strip()
    if not benchmark or not methodology:
        raise ValueError("attribution snapshot benchmark and methodology are required")
    return {
        "user_id": int(identity["user_id"]),
        "account_id": int(identity["account_id"]),
        "canonical_start_date": start.isoformat(),
        "canonical_end_date": end.isoformat(),
        "benchmark_index_code": benchmark,
        "methodology_version": methodology,
        "is_default": bool(identity.get("is_default", False)),
    }


def resolve_attribution_input_version(identity: Mapping[str, Any]) -> dict[str, Any]:
    normalized = normalize_snapshot_identity(identity)
    account_scope = account_input_scope(normalized["user_id"], normalized["account_id"])
    requirements = [
        *({"domain": domain, "scope_key": account_scope} for domain in ACCOUNT_DOMAINS),
        *({"domain": domain, "scope_key": GLOBAL_SCOPE} for domain in GLOBAL_DOMAINS),
    ]
    encoded_requirements = json.dumps(requirements, separators=(",", ":"), sort_keys=True)
    with session_scope() as session:
        # A missing row means that no post-115 write has touched the domain.
        # Generation zero is the immutable migration baseline.  An unfinalized
        # direct write would already have created an incomplete row via trigger
        # and cannot be overwritten by this DO NOTHING bootstrap.
        session.execute(
            text(
                """
                WITH required AS (
                    SELECT domain, scope_key
                    FROM jsonb_to_recordset(CAST(:requirements AS jsonb))
                        AS item(domain text, scope_key text)
                )
                INSERT INTO attribution_input_generations (
                    domain, scope_key, generation, writer_epoch, complete, updated_at
                )
                SELECT domain, scope_key, 0, 'migration-115-baseline', TRUE, now()
                FROM required
                ON CONFLICT (domain, scope_key) DO NOTHING
                """
            ),
            {"requirements": encoded_requirements},
        )
        rows = session.execute(
            text(
                """
                WITH required AS (
                    SELECT domain, scope_key
                    FROM jsonb_to_recordset(CAST(:requirements AS jsonb))
                        AS item(domain text, scope_key text)
                )
                SELECT
                    required.domain,
                    required.scope_key,
                    generation.generation,
                    generation.data_as_of,
                    generation.writer_epoch,
                    generation.complete,
                    (guard.cleared_at IS NULL AND guard.domain IS NOT NULL) AS dirty
                FROM required
                LEFT JOIN attribution_input_generations generation
                  ON generation.domain = required.domain
                 AND generation.scope_key = required.scope_key
                LEFT JOIN attribution_input_dirty_guards guard
                  ON guard.domain = required.domain
                 AND guard.scope_key = required.scope_key
                ORDER BY required.domain, required.scope_key
                """
            ),
            {"requirements": encoded_requirements},
        ).mappings().all()
    evidence = [
        {
            "domain": str(row["domain"]),
            "scope_key": str(row["scope_key"]),
            "generation": int(row["generation"]) if row.get("generation") is not None else None,
            "data_as_of": _iso_date(row.get("data_as_of")),
            "writer_epoch": str(row["writer_epoch"]) if row.get("writer_epoch") is not None else None,
            "complete": bool(row.get("complete")),
            "dirty": bool(row.get("dirty")),
        }
        for row in rows
    ]
    ready = len(evidence) == len(requirements) and all(
        item["generation"] is not None and item["complete"] and not item["dirty"]
        for item in evidence
    )
    input_version = encode_attribution_input_version(normalized, evidence)
    data_dates = [_date_value(item["data_as_of"]) for item in evidence if item.get("data_as_of")]
    return {
        "identity": normalized,
        "ready": ready,
        "input_version": input_version,
        "data_as_of": min(data_dates).isoformat() if data_dates else None,
        "inputs": evidence,
    }


def require_attribution_input_version(identity: Mapping[str, Any]) -> dict[str, Any]:
    resolved = resolve_attribution_input_version(identity)
    if not resolved["ready"]:
        incomplete = [
            f"{row['domain']}:{row['scope_key']}"
            for row in resolved["inputs"]
            if row["generation"] is None or not row["complete"] or row["dirty"]
        ]
        raise AttributionInputsUnavailable(
            "attribution inputs are incomplete: " + ",".join(incomplete)
        )
    return resolved


def encode_attribution_input_version(
    identity: Mapping[str, Any],
    evidence: list[Mapping[str, Any]],
) -> str:
    """Domain-separated, order-independent digest of identity and generations."""

    normalized = normalize_snapshot_identity(identity)
    inputs = sorted(
        (
            {
                "domain": str(item["domain"]),
                "scope_key": str(item["scope_key"]),
                "generation": (
                    int(item["generation"])
                    if item.get("generation") is not None
                    else None
                ),
                "data_as_of": _iso_date(item.get("data_as_of")),
                "writer_epoch": (
                    str(item["writer_epoch"])
                    if item.get("writer_epoch") is not None
                    else None
                ),
                "complete": bool(item.get("complete")),
            }
            for item in evidence
        ),
        key=lambda item: (item["domain"], item["scope_key"]),
    )
    version_payload = {
        "schema": INPUT_VERSION_SCHEMA,
        "identity": {
            key: normalized[key]
            for key in (
                "user_id",
                "account_id",
                "canonical_start_date",
                "canonical_end_date",
                "benchmark_index_code",
                "methodology_version",
            )
        },
        "inputs": inputs,
    }
    return hashlib.sha256(_canonical_json(version_payload).encode("utf-8")).hexdigest()


def new_writer_epoch() -> str:
    return uuid.uuid4().hex


def finalize_input_generation_in_session(
    session: Any,
    *,
    domain: str,
    scope_key: str = GLOBAL_SCOPE,
    data_as_of: date | str | None,
    writer_epoch: str | None = None,
) -> str:
    """Publish one source domain complete in the caller's fact transaction."""

    epoch = str(writer_epoch or new_writer_epoch())
    batch_domain = _DOMAIN_BATCH.get(str(domain))
    if batch_domain is not None:
        _finalize_batch_member_in_session(
            session,
            domain=str(domain),
            scope_key=str(scope_key),
            data_as_of=_date_value(data_as_of),
            batch_domain=batch_domain,
            members=_BATCH_MEMBERS[batch_domain],
        )
        return epoch
    session.execute(
        text(
            """
            INSERT INTO attribution_input_generations (
                domain, scope_key, generation, data_as_of,
                writer_epoch, complete, updated_at
            )
            VALUES (
                :domain, :scope_key, 1, :data_as_of,
                :writer_epoch, TRUE, now()
            )
            ON CONFLICT (domain, scope_key) DO UPDATE SET
                data_as_of = CASE
                    WHEN EXCLUDED.data_as_of IS NULL
                        THEN attribution_input_generations.data_as_of
                    WHEN attribution_input_generations.data_as_of IS NULL
                        THEN EXCLUDED.data_as_of
                    ELSE GREATEST(
                        attribution_input_generations.data_as_of,
                        EXCLUDED.data_as_of
                    )
                END,
                writer_epoch = EXCLUDED.writer_epoch,
                complete = TRUE,
                updated_at = now()
            """
        ),
        {
            "domain": str(domain),
            "scope_key": str(scope_key),
            "data_as_of": _date_value(data_as_of),
            "writer_epoch": epoch,
        },
    )
    session.execute(
        text(
            """
            UPDATE attribution_input_dirty_guards
            SET cleared_at = now(), updated_at = now()
            WHERE domain = :domain
              AND scope_key = :scope_key
              AND cleared_at IS NULL
            """
        ),
        {"domain": str(domain), "scope_key": str(scope_key)},
    )
    return epoch


def _finalize_batch_member_in_session(
    session: Any,
    *,
    domain: str,
    scope_key: str,
    data_as_of: date | None,
    batch_domain: str,
    members: tuple[str, ...],
) -> None:
    """A member commit can make its batch READY only after every peer joins it.

    The table trigger binds the source statement to the current pending batch
    epoch before this finalizer runs.  A crash after any member commit leaves
    the batch row incomplete and dirty; the last successful peer clears it in
    the same transaction as that peer's source rows.
    """

    encoded_members = json.dumps(
        [{"domain": member} for member in members],
        separators=(",", ":"),
        sort_keys=True,
    )
    common_params = {
        "domain": domain,
        "scope_key": scope_key,
        "data_as_of": data_as_of,
        "batch_domain": batch_domain,
        "members": encoded_members,
    }
    session.execute(
        text(
            """
            WITH locked_batch AS MATERIALIZED (
                SELECT writer_epoch
                FROM attribution_input_generations
                WHERE domain = :batch_domain
                  AND scope_key = 'global'
                  AND NOT complete
                FOR UPDATE
            ),
            updated_member AS (
                UPDATE attribution_input_generations member
                SET data_as_of = CASE
                        WHEN CAST(:data_as_of AS date) IS NULL THEN member.data_as_of
                        WHEN member.data_as_of IS NULL THEN CAST(:data_as_of AS date)
                        ELSE GREATEST(member.data_as_of, CAST(:data_as_of AS date))
                    END,
                    complete = TRUE,
                    updated_at = now()
                FROM locked_batch
                WHERE member.domain = :domain
                  AND member.scope_key = :scope_key
                  AND member.writer_epoch = locked_batch.writer_epoch
                RETURNING member.writer_epoch
            ),
            cleared_member AS (
                UPDATE attribution_input_dirty_guards
                SET cleared_at = now(), updated_at = now()
                WHERE domain = :domain
                  AND scope_key = :scope_key
                  AND cleared_at IS NULL
                  AND EXISTS (SELECT 1 FROM updated_member)
                RETURNING 1
            )
            SELECT updated_member.writer_epoch,
                   EXISTS (SELECT 1 FROM cleared_member) AS guard_cleared
            FROM updated_member
            """
        ),
        common_params,
    )
    # PostgreSQL data-modifying CTEs share one statement snapshot.  Keep the
    # readiness read in a second statement so it observes the member UPDATE
    # and guard clear above while remaining in the caller's fact transaction.
    session.execute(
        text(
            """
            WITH locked_batch AS MATERIALIZED (
                SELECT writer_epoch
                FROM attribution_input_generations
                WHERE domain = :batch_domain
                  AND scope_key = 'global'
                  AND NOT complete
                FOR UPDATE
            ),
            required AS (
                SELECT domain
                FROM jsonb_to_recordset(CAST(:members AS jsonb))
                    AS item(domain text)
            ),
            ready AS (
                SELECT MIN(generation.data_as_of) AS data_as_of
                FROM required
                JOIN attribution_input_generations generation
                  ON generation.domain = required.domain
                 AND generation.scope_key = 'global'
                CROSS JOIN locked_batch
                LEFT JOIN attribution_input_dirty_guards guard
                  ON guard.domain = generation.domain
                 AND guard.scope_key = generation.scope_key
                 AND guard.cleared_at IS NULL
                WHERE generation.complete
                  AND generation.writer_epoch = locked_batch.writer_epoch
                  AND guard.domain IS NULL
                HAVING COUNT(*) = (SELECT COUNT(*) FROM required)
            ),
            completed AS (
                UPDATE attribution_input_generations batch
                SET data_as_of = ready.data_as_of,
                    complete = TRUE,
                    updated_at = now()
                FROM ready, locked_batch
                WHERE batch.domain = :batch_domain
                  AND batch.scope_key = 'global'
                  AND NOT batch.complete
                  AND batch.writer_epoch = locked_batch.writer_epoch
                RETURNING 1
            )
            UPDATE attribution_input_dirty_guards
            SET cleared_at = now(), updated_at = now()
            WHERE domain = :batch_domain
              AND scope_key = 'global'
              AND cleared_at IS NULL
              AND EXISTS (SELECT 1 FROM completed)
            """
        ),
        common_params,
    )


def execute_generation_write(
    *,
    sql: str,
    params: dict[str, Any],
    domain: str,
    data_as_of: date | str | None,
    scope_key: str = GLOBAL_SCOPE,
    disable_timescale_dml_limit: bool = False,
) -> int:
    """Execute a RETURNING writer and finalize its generation atomically."""

    with session_scope() as session:
        if disable_timescale_dml_limit:
            session.execute(
                text(
                    "SET LOCAL timescaledb.max_tuples_decompressed_per_dml_transaction = 0"
                )
            )
        rows = session.execute(text(sql), params).fetchall()
        finalize_input_generation_in_session(
            session,
            domain=domain,
            scope_key=scope_key,
            data_as_of=data_as_of,
        )
        return len(rows)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        allow_nan=False,
    )


def _date_value(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    if value in (None, ""):
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _iso_date(value: Any) -> str | None:
    parsed = _date_value(value)
    return parsed.isoformat() if parsed is not None else None


__all__ = [
    "ACCOUNT_CASH_FLOWS_DOMAIN",
    "ACCOUNT_TRADES_DOMAIN",
    "ADJ_FACTORS_DOMAIN",
    "ATTRIBUTION_MARKET_RETURNS_DOMAIN",
    "AttributionInputsUnavailable",
    "DAILY_QUOTES_DOMAIN",
    "FACTOR_COVARIANCE_DOMAIN",
    "FACTOR_EXPOSURES_DOMAIN",
    "FACTOR_RETURNS_DOMAIN",
    "GLOBAL_SCOPE",
    "INDEX_CONSTITUENTS_DOMAIN",
    "MARKET_BATCH_DOMAIN",
    "MARKET_BATCH_MEMBERS",
    "METHODOLOGY_VERSION",
    "RISK_BATCH_DOMAIN",
    "RISK_BATCH_MEMBERS",
    "SOURCE_GLOBAL_DOMAINS",
    "SPECIFIC_RETURNS_DOMAIN",
    "SPECIFIC_RISK_DOMAIN",
    "TRADE_CALENDAR_DOMAIN",
    "account_input_scope",
    "execute_generation_write",
    "encode_attribution_input_version",
    "finalize_input_generation_in_session",
    "new_writer_epoch",
    "normalize_snapshot_identity",
    "require_attribution_input_version",
    "resolve_attribution_input_version",
]
