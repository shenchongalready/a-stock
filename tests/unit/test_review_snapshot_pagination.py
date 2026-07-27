from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api import account_workspace_routes
from src.api.auth_dependencies import current_user
from src.api.response_models import AccountReviewPage
from src.infrastructure import schema as schema_module
from src.infrastructure.responses import success_response
from src.services.account import account_workspace_service as service
from src.services.account import review_pagination_cursor as cursor_service
from src.services.account.review_pagination_cursor import (
    decode_review_cursor,
    encode_review_cursor,
)


pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def mappings(self) -> _Result:
        return self

    def one(self) -> dict[str, Any]:
        assert len(self.rows) == 1
        return self.rows[0]

    def one_or_none(self) -> dict[str, Any] | None:
        assert len(self.rows) <= 1
        return self.rows[0] if self.rows else None

    def all(self) -> list[dict[str, Any]]:
        return self.rows


class _ReviewStore:
    def __init__(self, rows: list[dict[str, Any]], *, accounts: dict[int, int] | None = None) -> None:
        self.rows = rows
        self.accounts = accounts or {10: 7, 11: 7, 20: 8}
        self.queries: list[tuple[str, dict[str, Any]]] = []

    def execute(self, statement: Any, params: dict[str, Any]) -> _Result:
        sql = str(statement)
        bound = dict(params)
        self.queries.append((sql, bound))
        if "COUNT(*) AS snapshot_total" in sql:
            candidates = self._filtered(bound)
            return _Result(
                [
                    {
                        "snapshot_max_id": max((row["id"] for row in candidates), default=0),
                        "snapshot_total": len(candidates),
                    }
                ]
            )
        if "WITH page_reviews AS MATERIALIZED" in sql:
            candidates = [
                row
                for row in self._filtered(bound)
                if int(row["id"]) <= int(bound["snapshot_max_id"])
            ]
            if "last_review_date" in bound:
                last_date = date.fromisoformat(str(bound["last_review_date"]))
                last_id = int(bound["last_id"])
                candidates = [
                    row
                    for row in candidates
                    if row["review_date"] < last_date
                    or (row["review_date"] == last_date and int(row["id"]) < last_id)
                ]
            candidates.sort(key=lambda row: (row["review_date"], int(row["id"])), reverse=True)
            page = []
            for row in candidates[: int(bound["page_limit"])]:
                page.append(
                    {
                        **row,
                        "account_name": f"account-{row['account_id']}",
                        "side": "BUY",
                        "price": 10.0,
                        "quantity": 100.0,
                        "reason": None,
                        "confidence_score": None,
                        "emotion_score": None,
                    }
                )
            return _Result(page)
        if "FROM investment_accounts" in sql:
            account_id = int(bound["account_id"])
            owner = self.accounts.get(account_id)
            if owner != int(bound["user_id"]):
                return _Result([])
            now = datetime(2026, 7, 21, tzinfo=timezone.utc)
            return _Result(
                [
                    {
                        "id": account_id,
                        "legacy_account_id": None,
                        "user_id": owner,
                        "broker_name": "broker",
                        "account_name": f"account-{account_id}",
                        "account_no_masked": None,
                        "account_type": "SECURITIES",
                        "currency": "CNY",
                        "status": "ACTIVE",
                        "metadata": {},
                        "created_at": now,
                        "updated_at": now,
                    }
                ]
            )
        raise AssertionError(f"unexpected SQL: {sql}")

    def _filtered(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            row
            for row in self.rows
            if int(row["user_id"]) == int(params["user_id"])
            and (params.get("account_id") is None or int(row["account_id"]) == int(params["account_id"]))
        ]


def _rows(
    count: int,
    *,
    user_id: int = 7,
    account_id: int = 10,
    review_date: date = date(2026, 7, 20),
) -> list[dict[str, Any]]:
    return [
        {
            "id": index,
            "account_id": account_id,
            "user_id": user_id,
            "trade_id": index,
            "ts_code": f"{index:06d}.SZ",
            "review_date": review_date,
            "mistake_tags": None,
            "lesson": None,
            "next_action": None,
            "score": None,
            "llm_summary": None,
        }
        for index in range(1, count + 1)
    ]


def _install_store(monkeypatch: pytest.MonkeyPatch, store: _ReviewStore) -> None:
    @contextmanager
    def scope():
        yield store

    monkeypatch.setattr(service, "session_scope", scope)


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(account_workspace_routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    return TestClient(app)


def _decode_payload_segment(token: str) -> dict[str, Any]:
    payload_segment = token.split(".", 1)[0]
    padding = "=" * (-len(payload_segment) % 4)
    raw = base64.urlsafe_b64decode((payload_segment + padding).encode("ascii"))
    return json.loads(raw.decode("utf-8"))


def _tamper_payload(token: str, **updates: Any) -> str:
    _old_payload, signature = token.split(".")
    payload = _decode_payload_segment(token)
    payload.update(updates)
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    payload_segment = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{payload_segment}.{signature}"


def test_legacy_default_keeps_original_list_path_and_exact_json_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [{"id": 3, "account_id": 10, "account_name": "legacy", "ts_code": "000001.SZ"}]
    calls: list[tuple[int, int | None]] = []
    monkeypatch.setattr(
        account_workspace_routes.service,
        "list_reviews",
        lambda user_id, account_id: calls.append((user_id, account_id)) or rows,
    )
    monkeypatch.setattr(
        account_workspace_routes.service,
        "list_reviews_page",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("legacy path must not paginate")),
    )

    response = _client().get("/investment-accounts/reviews")

    expected = json.dumps(success_response(rows), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    assert response.status_code == 200
    assert response.content == expected
    assert calls == [(7, None)]


def test_paginated_route_uses_page_service_and_preserves_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = {"items": [], "total": 0, "limit": 25, "has_more": False, "next_cursor": None}
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        account_workspace_routes.service,
        "list_reviews",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("paginated path must not use legacy")),
    )
    monkeypatch.setattr(
        account_workspace_routes.service,
        "list_reviews_page",
        lambda user_id, account_id, **kwargs: captured.update(
            user_id=user_id,
            account_id=account_id,
            **kwargs,
        )
        or page,
    )

    response = _client().get("/investment-accounts/reviews?paginated=true&limit=25")

    assert response.status_code == 200
    assert response.json() == success_response(page)
    assert captured == {"user_id": 7, "account_id": None, "limit": 25, "cursor": None}


@pytest.mark.parametrize(
    ("count", "item_count", "has_more"),
    [(0, 0, False), (1, 1, False), (50, 50, False), (51, 50, True), (101, 50, True)],
)
def test_page_cardinality_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    count: int,
    item_count: int,
    has_more: bool,
) -> None:
    store = _ReviewStore(_rows(count))
    _install_store(monkeypatch, store)

    page = service.list_reviews_page(7)

    assert len(page["items"]) == item_count
    assert page["total"] == count
    assert page["limit"] == 50
    assert page["has_more"] is has_more
    assert (page["next_cursor"] is not None) is has_more
    assert len(store.queries) == 2


def test_three_pages_are_stable_by_date_and_id_and_exclude_concurrent_insert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _ReviewStore(_rows(101))
    _install_store(monkeypatch, store)

    first = service.list_reviews_page(7, limit=50)
    store.rows.append(
        _rows(1, review_date=date(2026, 7, 21))[0] | {"id": 102, "trade_id": 102}
    )
    second = service.list_reviews_page(7, limit=50, cursor=first["next_cursor"])
    third = service.list_reviews_page(7, limit=50, cursor=second["next_cursor"])

    assert [len(first["items"]), len(second["items"]), len(third["items"])] == [50, 50, 1]
    ids = [row["id"] for page in (first, second, third) for row in page["items"]]
    assert ids == list(range(101, 0, -1))
    assert len(ids) == len(set(ids)) == 101
    assert 102 not in ids
    assert {page["total"] for page in (first, second, third)} == {101}
    assert third["has_more"] is False and third["next_cursor"] is None
    assert len(store.queries) == 4


def test_global_and_account_scopes_and_cross_owner_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = _rows(2, account_id=10) + [
        _rows(1, account_id=11)[0] | {"id": 3, "trade_id": 3},
        _rows(1, user_id=8, account_id=20)[0] | {"id": 4, "trade_id": 4},
    ]
    store = _ReviewStore(rows)
    _install_store(monkeypatch, store)

    global_page = service.list_reviews_page(7)
    account_page = service.list_reviews_page(7, 10)
    before_cross_owner = len(store.queries)
    with pytest.raises(LookupError, match="investment account not found"):
        service.list_reviews_page(7, 20)

    assert {row["id"] for row in global_page["items"]} == {1, 2, 3}
    assert {row["account_id"] for row in account_page["items"]} == {10}
    assert len(store.queries) == before_cross_owner + 1
    assert "FROM investment_accounts" in store.queries[-1][0]

    monkeypatch.setattr(
        account_workspace_routes.service,
        "list_reviews_page",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(LookupError("investment account not found")),
    )
    response = _client().get("/investment-accounts/reviews?paginated=true&account_id=20")
    assert response.status_code == 404


def test_cursor_scope_mismatch_and_bad_shapes_are_fixed_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _ReviewStore(_rows(2, account_id=10) + [_rows(1, account_id=11)[0] | {"id": 3}])
    _install_store(monkeypatch, store)
    first = service.list_reviews_page(7, 10, limit=1)

    with pytest.raises(ValueError, match="invalid review cursor"):
        service.list_reviews_page(7, 11, limit=1, cursor=first["next_cursor"])
    with pytest.raises(ValueError, match="invalid review cursor"):
        decode_review_cursor(first["next_cursor"], user_id=8, account_id=10)
    with pytest.raises(ValueError, match="invalid review cursor"):
        decode_review_cursor("not-base64!", user_id=7, account_id=None)
    wrong_version = _tamper_payload(first["next_cursor"], version=999)
    with pytest.raises(ValueError, match="invalid review cursor"):
        decode_review_cursor(wrong_version, user_id=7, account_id=10)

    monkeypatch.setattr(
        account_workspace_routes.service,
        "list_reviews_page",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("invalid review cursor")),
    )
    response = _client().get("/investment-accounts/reviews?paginated=true&cursor=bad")
    assert response.status_code == 400
    assert response.json()["detail"] == "invalid review cursor"


@pytest.mark.parametrize(
    "updates",
    [
        {"snapshot_max_id": 999_999},
        {"snapshot_total": 999_999},
        {"last_review_date": "2026-07-19"},
        {"last_id": 1},
        {"user_id": 8},
        {"account_id": 11},
        {"version": 2},
    ],
)
def test_cursor_hmac_rejects_every_payload_field_tamper(updates: dict[str, Any]) -> None:
    token = encode_review_cursor(
        user_id=7,
        account_id=10,
        snapshot_max_id=101,
        snapshot_total=101,
        last_review_date=date(2026, 7, 20),
        last_id=52,
    )

    with pytest.raises(ValueError, match="invalid review cursor"):
        decode_review_cursor(_tamper_payload(token, **updates), user_id=7, account_id=10)


@pytest.mark.parametrize("kind", ["payload_byte", "signature", "truncated", "extra_segment"])
def test_cursor_hmac_rejects_damaged_or_noncanonical_token(kind: str) -> None:
    token = encode_review_cursor(
        user_id=7,
        account_id=None,
        snapshot_max_id=101,
        snapshot_total=101,
        last_review_date=date(2026, 7, 20),
        last_id=52,
    )
    payload, signature = token.split(".")
    if kind == "payload_byte":
        damaged = f"{'A' if payload[0] != 'A' else 'B'}{payload[1:]}.{signature}"
    elif kind == "signature":
        damaged = f"{payload}.{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"
    elif kind == "truncated":
        damaged = token[:-1]
    else:
        damaged = f"{token}.extra"

    with pytest.raises(ValueError, match="invalid review cursor"):
        decode_review_cursor(damaged, user_id=7, account_id=None)


def test_bad_signature_is_rejected_before_json_payload_is_consumed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = encode_review_cursor(
        user_id=7,
        account_id=None,
        snapshot_max_id=101,
        snapshot_total=101,
        last_review_date=date(2026, 7, 20),
        last_id=52,
    )
    payload, signature = token.split(".")
    damaged = f"{payload}.{'A' if signature[0] != 'A' else 'B'}{signature[1:]}"
    json_calls = 0

    def forbidden_loads(_value: Any) -> Any:
        nonlocal json_calls
        json_calls += 1
        raise AssertionError("unverified payload must not be parsed")

    monkeypatch.setattr(cursor_service.json, "loads", forbidden_loads)
    with pytest.raises(ValueError, match="invalid review cursor"):
        decode_review_cursor(damaged, user_id=7, account_id=None)
    assert json_calls == 0


def test_cursor_key_rotation_invalidates_old_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cursor_service,
        "get_settings",
        lambda: SimpleNamespace(config_secret_key="review-cursor-key-one"),
    )
    token = encode_review_cursor(
        user_id=7,
        account_id=None,
        snapshot_max_id=101,
        snapshot_total=101,
        last_review_date=date(2026, 7, 20),
        last_id=52,
    )
    monkeypatch.setattr(
        cursor_service,
        "get_settings",
        lambda: SimpleNamespace(config_secret_key="review-cursor-key-two"),
    )

    with pytest.raises(ValueError, match="invalid review cursor"):
        decode_review_cursor(token, user_id=7, account_id=None)


def test_signed_cursor_is_reusable_across_processes() -> None:
    environment = {**os.environ, "CONFIG_SECRET_KEY": "review-cursor-cross-process-secret"}
    encoder = """
from datetime import date
from src.services.account.review_pagination_cursor import encode_review_cursor
print(encode_review_cursor(user_id=7, account_id=10, snapshot_max_id=101, snapshot_total=101, last_review_date=date(2026, 7, 20), last_id=52))
"""
    encoded = subprocess.run(
        [sys.executable, "-c", encoder],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    decoder = """
import json
import sys
from src.services.account.review_pagination_cursor import decode_review_cursor
print(json.dumps(decode_review_cursor(sys.argv[1], user_id=7, account_id=10), sort_keys=True))
"""
    decoded = subprocess.run(
        [sys.executable, "-c", decoder, encoded],
        cwd=ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    assert json.loads(decoded.stdout) == {
        "account_id": 10,
        "last_id": 52,
        "last_review_date": "2026-07-20",
        "snapshot_max_id": 101,
        "snapshot_total": 101,
        "user_id": 7,
        "version": 1,
    }


def test_tampered_cursor_runs_no_page_sql_but_account_ownership_stays_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _ReviewStore(_rows(3, account_id=10))
    _install_store(monkeypatch, store)
    first = service.list_reviews_page(7, 10, limit=1)
    damaged = _tamper_payload(first["next_cursor"], snapshot_max_id=999_999)

    store.queries.clear()
    with pytest.raises(ValueError, match="invalid review cursor"):
        service.list_reviews_page(7, cursor=damaged)
    assert store.queries == []

    with pytest.raises(ValueError, match="invalid review cursor"):
        service.list_reviews_page(7, 10, cursor=damaged)
    assert len(store.queries) == 1
    assert "FROM investment_accounts" in store.queries[0][0]
    assert "WITH page_reviews AS MATERIALIZED" not in store.queries[0][0]


def test_limit_boundaries_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _ReviewStore(_rows(101))
    _install_store(monkeypatch, store)

    one = service.list_reviews_page(7, limit=1)
    hundred = service.list_reviews_page(7, limit=100)

    assert len(one["items"]) == 1 and one["has_more"] is True
    assert len(hundred["items"]) == 100 and hundred["has_more"] is True
    assert len(store.queries) == 4
    client = _client()
    assert client.get("/investment-accounts/reviews?paginated=true&limit=0").status_code == 422
    assert client.get("/investment-accounts/reviews?paginated=true&limit=101").status_code == 422


def test_page_sql_is_keyset_bounded_and_joins_only_page_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _ReviewStore(_rows(51))
    _install_store(monkeypatch, store)

    first = service.list_reviews_page(7, limit=50)
    service.list_reviews_page(7, limit=50, cursor=first["next_cursor"])

    first_sql, first_params = store.queries[1]
    second_sql, second_params = store.queries[2]
    normalized = " ".join(first_sql.split())
    assert "WITH page_reviews AS MATERIALIZED" in normalized
    assert normalized.index("FROM account_trade_reviews") < normalized.index("JOIN investment_accounts")
    assert "r.id <= :snapshot_max_id" in normalized
    assert "ORDER BY r.review_date DESC, r.id DESC LIMIT :page_limit" in normalized
    assert "OFFSET" not in normalized.upper()
    assert first_params["page_limit"] == 51
    assert "r.review_date < CAST(:last_review_date AS date)" in second_sql
    assert "r.id < :last_id" in second_sql
    assert second_params["snapshot_max_id"] == 51
    assert len(store.queries) == 3


def test_page_response_model_accepts_additive_shape() -> None:
    page = AccountReviewPage.model_validate(
        {
            "items": [],
            "total": 0,
            "limit": 50,
            "has_more": False,
            "next_cursor": None,
        }
    )
    assert page.model_dump() == {
        "items": [],
        "total": 0,
        "limit": 50,
        "has_more": False,
        "next_cursor": None,
    }


def test_migration_109_is_unique_head_and_schema_snapshot_matches() -> None:
    migration = ROOT / "alembic/versions/20260721_109_account_review_pagination.py"
    source = migration.read_text(encoding="utf-8")
    schema = (ROOT / "src/infrastructure/schema.py").read_text(encoding="utf-8")
    upgrade = source.split("def upgrade()", 1)[1].split("def downgrade()", 1)[0].upper()
    downgrade = source.split("def downgrade()", 1)[1]

    assert 'revision: str = "20260721_109"' in source
    assert 'down_revision: str | None = "20260719_108"' in source
    for name, columns in (
        ("idx_account_trade_reviews_user_date_id", "user_id, review_date DESC, id DESC"),
        (
            "idx_account_trade_reviews_user_account_date_id",
            "user_id, account_id, review_date DESC, id DESC",
        ),
        ):
        assert name in source and name in schema
        assert columns in source and columns in schema
    table_marker = "CREATE TABLE IF NOT EXISTS account_trade_reviews ("
    table_position = schema.index(table_marker)
    table_block = schema[table_position : schema.index("\n);", table_position) + 3]
    for field in (
        "id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY",
        "legacy_review_id BIGINT",
        "user_id BIGINT NOT NULL",
        "account_id BIGINT NOT NULL",
        "trade_id BIGINT NOT NULL",
        "ts_code VARCHAR(24) NOT NULL",
        "review_date DATE NOT NULL",
        "mistake_tags TEXT",
        "lesson TEXT",
        "next_action TEXT",
        "score INTEGER",
        "llm_summary TEXT",
        "created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        "updated_at TIMESTAMPTZ NOT NULL DEFAULT now()",
    ):
        assert field in table_block
    for index_name in (
        "uq_account_trade_reviews_legacy",
        "idx_account_trade_reviews_account",
        "idx_account_trade_reviews_user_date_id",
        "idx_account_trade_reviews_user_account_date_id",
    ):
        assert table_position < schema.index(index_name)
    assert "WHERE legacy_review_id IS NOT NULL" in schema
    assert "account_trade_reviews" in schema_module.CORE_TABLES
    schema_tables = set(
        re.findall(
            r"CREATE TABLE IF NOT EXISTS\s+([A-Za-z_][\w]*)\s*\(",
            schema_module.CORE_SCHEMA_SQL,
            flags=re.IGNORECASE,
        )
    )
    assert schema_tables == set(schema_module.CORE_TABLES)
    assert "ANALYZE account_trade_reviews" in source
    assert not re.search(r"\b(INSERT|UPDATE|DELETE)\b", upgrade)
    assert downgrade.count("op.drop_index") == 2
    assert "drop_table" not in downgrade and "drop_column" not in downgrade

    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "heads"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert completed.stdout.strip() == "20260725_115 (head)"
