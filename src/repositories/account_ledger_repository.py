"""Typed repository for the account-ledger subdomain (DOMAIN-MODEL-001 DM-2).

Base ``investment_accounts`` reads return typed entities
(``src.domain.account_ledger``) instead of ``list[dict[str, Any]]``, each with a
thin ``*_as_dicts`` facade returning the legacy column-keyed dict shape, so
existing consumers can adopt the repo without changing their dict contract.

Position / trade / cash-flow reads live in ``account_workspace_service`` (the hot
path — account-name joins, stock metadata, realtime quotes, computed P&L); this
repo owns the canonical ``investment_accounts`` reads only.
"""

from __future__ import annotations

from typing import Any

from src.domain.account_ledger import Account
from src.infrastructure.postgres import fetch_all, fetch_one


# ---- investment_accounts -------------------------------------------------

def fetch_account(user_id: int, account_id: int) -> Account | None:
    row = fetch_one(
        "SELECT * FROM investment_accounts WHERE id = :account_id AND user_id = :user_id",
        {"account_id": account_id, "user_id": user_id},
    )
    return Account.from_row(row) if row else None


def list_accounts(user_id: int) -> list[Account]:
    """Base account rows (no position/cash aggregates — those stay in the service)."""
    rows = fetch_all(
        """
        SELECT * FROM investment_accounts
        WHERE user_id = :user_id AND status <> 'DELETED'
        ORDER BY id
        """,
        {"user_id": user_id},
    )
    return [Account.from_row(row) for row in rows]


# ---- thin dict facades (legacy shape for un-migrated consumers) ----------

def fetch_account_as_dict(user_id: int, account_id: int) -> dict[str, Any] | None:
    account = fetch_account(user_id, account_id)
    return account.to_dict() if account else None


def list_accounts_as_dicts(user_id: int) -> list[dict[str, Any]]:
    return [account.to_dict() for account in list_accounts(user_id)]
