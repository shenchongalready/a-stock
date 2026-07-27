from __future__ import annotations

from contextlib import contextmanager
from typing import Any

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.auth_dependencies import current_user
from src.api.trade_journal_routes import router as trade_journal_router
from src.services.account import trade_journal_service
from src.services.ops.auth_service import CurrentUser
from src.services.research_portfolio import cloning
from src.services.research_portfolio import mutations


pytestmark = pytest.mark.unit


class _RowsResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def mappings(self) -> _RowsResult:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self.rows


class _TransactionHarness:
    def __init__(self, *, query_rows: list[dict[str, Any]] | None = None) -> None:
        self.query_rows = query_rows or []
        self.committed: list[tuple[str, Any]] = []
        self.rollbacks = 0
        self.entries = 0

    @contextmanager
    def scope(self):
        self.entries += 1
        session = _TransactionSession(self.query_rows)
        try:
            yield session
        except Exception:
            self.rollbacks += 1
            raise
        else:
            self.committed.extend(session.staged)


class _TransactionSession:
    def __init__(self, query_rows: list[dict[str, Any]]) -> None:
        self.query_rows = query_rows
        self.staged: list[tuple[str, Any]] = []

    def execute(self, _statement: Any, _params: Any = None) -> _RowsResult:
        return _RowsResult(self.query_rows)


def _source_portfolio() -> dict[str, Any]:
    return {
        "id": 5,
        "user_id": 7,
        "name": "source",
        "portfolio_type": "TARGET",
        "currency": "CNY",
        "constraints": {},
        "metadata": {},
    }


def _install_portfolio_writers(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail_on_position: int | None = None,
) -> None:
    calls = 0

    def create(session: _TransactionSession, _user_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        session.staged.append(("portfolio", payload["name"]))
        return {"id": 99}

    def upsert(
        session: _TransactionSession,
        _user_id: int,
        _portfolio_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        session.staged.append(("position", payload["ts_code"]))
        if calls == fail_on_position:
            raise RuntimeError("injected position write failure")
        return {"id": calls}

    monkeypatch.setattr(cloning, "_create_research_portfolio_in_session", create)
    monkeypatch.setattr(cloning, "_upsert_research_position_in_session", upsert)


def test_research_portfolio_copy_commits_parent_and_positions_together(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    positions = [{"id": 1, "ts_code": "000001.SZ"}, {"id": 2, "ts_code": "000002.SZ"}]
    transaction = _TransactionHarness(query_rows=positions)
    monkeypatch.setattr(cloning, "session_scope", transaction.scope)
    monkeypatch.setattr(cloning, "_owned_portfolio", lambda *_args, **_kwargs: _source_portfolio())
    monkeypatch.setattr(
        cloning,
        "get_research_portfolio",
        lambda _user_id, portfolio_id: {"id": portfolio_id},
    )
    _install_portfolio_writers(monkeypatch)

    result = cloning.copy_research_portfolio(7, 5)

    assert result == {"id": 99, "copied_positions": 2}
    assert transaction.entries == 1
    assert transaction.committed == [
        ("portfolio", "source 副本"),
        ("position", "000001.SZ"),
        ("position", "000002.SZ"),
    ]


def test_research_portfolio_copy_rolls_back_parent_when_child_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    positions = [{"id": 1, "ts_code": "000001.SZ"}, {"id": 2, "ts_code": "000002.SZ"}]
    transaction = _TransactionHarness(query_rows=positions)
    monkeypatch.setattr(cloning, "session_scope", transaction.scope)
    monkeypatch.setattr(cloning, "_owned_portfolio", lambda *_args, **_kwargs: _source_portfolio())
    _install_portfolio_writers(monkeypatch, fail_on_position=2)

    with pytest.raises(RuntimeError, match="injected position write failure"):
        cloning.copy_research_portfolio(7, 5)

    assert transaction.rollbacks == 1
    assert transaction.committed == []


def test_account_snapshot_rolls_back_empty_parent_on_position_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transaction = _TransactionHarness()
    monkeypatch.setattr(cloning, "session_scope", transaction.scope)
    monkeypatch.setattr(
        cloning.account_workspace_service,
        "account_overview",
        lambda *_args, **_kwargs: {
            "positions": [{"ts_code": "000001.SZ", "market_value": 100}],
            "scope": "account",
            "total_assets": 100,
            "market_value": 100,
        },
    )
    _install_portfolio_writers(monkeypatch, fail_on_position=1)

    with pytest.raises(RuntimeError, match="injected position write failure"):
        cloning.create_snapshot_from_account(7, account_id=3, name="snapshot")

    assert transaction.rollbacks == 1
    assert transaction.committed == []


def test_bulk_research_position_upsert_is_atomic(monkeypatch: pytest.MonkeyPatch) -> None:
    transaction = _TransactionHarness()
    monkeypatch.setattr(mutations, "session_scope", transaction.scope)
    calls = 0

    def upsert(
        session: _TransactionSession,
        _user_id: int,
        _portfolio_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        session.staged.append(("position", payload["ts_code"]))
        if calls == 2:
            raise RuntimeError("injected bulk position failure")
        return {"id": calls}

    monkeypatch.setattr(mutations, "_upsert_research_position_in_session", upsert)

    with pytest.raises(RuntimeError, match="injected bulk position failure"):
        mutations.bulk_upsert_research_positions(
            7,
            99,
            [{"ts_code": "000001.SZ"}, {"ts_code": "000002.SZ"}],
        )

    assert transaction.rollbacks == 1
    assert transaction.committed == []


def _install_trade_analysis_stubs(monkeypatch: pytest.MonkeyPatch) -> None:
    frame = pd.DataFrame(
        [
            {
                "datetime": pd.Timestamp("2026-07-16 09:30:00"),
                "symbol": "000001.SZ",
                "side": "buy",
                "quantity": 100,
                "price": 10,
                "fee": 1,
                "source_row_number": 1,
            }
        ]
    )
    monkeypatch.setattr(
        trade_journal_service,
        "_analysis_payload",
        lambda _payload: {
            "user_id": 7,
            "family_id": 7,
            "account_id": 3,
            "file_path": "data/import_uploads/trade_journal/7/journal.csv",
            "source_type": "TRADE_JOURNAL",
            "analysis_type": "full",
            "filter_expr": "",
            "persist_reviews": True,
        },
    )
    monkeypatch.setattr(trade_journal_service, "parse_file", lambda _path: ("generic", [object()]))
    monkeypatch.setattr(trade_journal_service, "records_to_dataframe", lambda _records: frame)
    monkeypatch.setattr(trade_journal_service, "_valid_rows", lambda _frame: (frame, []))
    monkeypatch.setattr(trade_journal_service, "_apply_filter", lambda _frame, _expr: frame)
    monkeypatch.setattr(trade_journal_service, "_compute_profile", lambda _frame: {})
    monkeypatch.setattr(trade_journal_service, "pair_trades_fifo", lambda _frame: [])
    monkeypatch.setattr(
        trade_journal_service,
        "_compute_biases",
        lambda *_args: [{"type": "overtrading", "severity": "low", "score": 0.1}],
    )


@pytest.mark.parametrize("fail_reviews", [False, True])
def test_trade_journal_batch_rows_and_reviews_share_one_transaction(
    monkeypatch: pytest.MonkeyPatch,
    fail_reviews: bool,
) -> None:
    _install_trade_analysis_stubs(monkeypatch)
    transaction = _TransactionHarness()
    monkeypatch.setattr(trade_journal_service, "session_scope", transaction.scope)

    def persist_batch(*, session: _TransactionSession, **_kwargs: Any) -> dict[str, Any]:
        session.staged.extend([("batch", 44), ("raw", 1)])
        return {"id": 44}

    def persist_reviews(*, session: _TransactionSession, **_kwargs: Any) -> list[int]:
        session.staged.append(("review", 55))
        if fail_reviews:
            raise RuntimeError("injected review write failure")
        return [55]

    monkeypatch.setattr(trade_journal_service, "_persist_import_batch", persist_batch)
    monkeypatch.setattr(trade_journal_service, "_persist_trade_reviews", persist_reviews)

    if fail_reviews:
        with pytest.raises(RuntimeError, match="injected review write failure"):
            trade_journal_service.run_trade_journal_analysis({})
        assert transaction.rollbacks == 1
        assert transaction.committed == []
    else:
        result = trade_journal_service.run_trade_journal_analysis({})
        assert result["trade_review_ids"] == [55]
        assert transaction.committed == [("batch", 44), ("raw", 1), ("review", 55)]
    assert transaction.entries == 1


def test_trade_journal_route_requires_account_before_writing_review_upload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "src.api.trade_journal_routes._save_upload",
        lambda **_kwargs: pytest.fail("account validation must run before writing the upload"),
    )
    app = FastAPI()
    app.include_router(trade_journal_router)
    app.dependency_overrides[current_user] = lambda: CurrentUser(
        id=7,
        username="unit-user",
        display_name=None,
        email=None,
        role="USER",
        status="ACTIVE",
    )

    response = TestClient(app).post(
        "/trade-journal/analyze",
        json={"persist_reviews": True, "file_content_base64": "YWJj"},
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "account_id is required when persist_reviews is true"}
