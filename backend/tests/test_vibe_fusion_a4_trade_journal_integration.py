from __future__ import annotations

import csv
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text as sql_text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.account import trade_journal_service


@pytest.mark.integration
def test_vibe_fusion_a4_trade_journal_persists_import_records_and_reviews(tmp_path: Path, monkeypatch) -> None:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    marker = uuid.uuid4().hex[:10]
    user_id = 880_000 + int(marker[:4], 16)
    upload_root = tmp_path / "uploads"
    monkeypatch.setattr(trade_journal_service, "TRADE_JOURNAL_UPLOAD_ROOT", upload_root)
    path = upload_root / str(user_id) / f"a4_journal_{marker}.csv"
    path.parent.mkdir(parents=True)
    _write_csv(path)
    batch_id: int | None = None
    review_ids: list[int] = []
    try:
        result = trade_journal_service.run_trade_journal_analysis(
            {
                "user_id": user_id,
                "family_id": user_id,
                "file_path": str(path),
                "persist_reviews": True,
            }
        )
        batch_id = int(result["import_batch_id"])
        review_ids = [int(value) for value in result["trade_review_ids"]]

        assert result["ok"] is True
        assert len(result["biases"]) == 4
        assert len(review_ids) == 4
        with session_scope() as session:
            batch_count = session.execute(
                sql_text("SELECT COUNT(*) FROM import_batches WHERE id = :batch_id AND user_id = :user_id"),
                {"batch_id": batch_id, "user_id": user_id},
            ).scalar_one()
            raw_count = session.execute(
                sql_text("SELECT COUNT(*) FROM raw_import_records WHERE batch_id = :batch_id"),
                {"batch_id": batch_id},
            ).scalar_one()
            # trade_reviews 先迁后 drop 车(2026-07-11):复盘 canonical 表 = account_trade_reviews
            # (DM-4 P1-① 起写口即此表;legacy trade_reviews 已迁移 097 迁数据、098 drop)
            review_count = session.execute(
                sql_text("SELECT COUNT(*) FROM account_trade_reviews WHERE id = ANY(:review_ids) AND user_id = :user_id"),
                {"review_ids": review_ids, "user_id": user_id},
            ).scalar_one()
        assert batch_count == 1
        assert raw_count == result["provenance"]["row_count"]
        assert review_count == 4
    finally:
        with session_scope() as session:
            if review_ids:
                session.execute(sql_text("DELETE FROM account_trade_reviews WHERE id = ANY(:review_ids)"), {"review_ids": review_ids})
            if batch_id is not None:
                session.execute(sql_text("DELETE FROM raw_import_records WHERE batch_id = :batch_id"), {"batch_id": batch_id})
                session.execute(sql_text("DELETE FROM import_batches WHERE id = :batch_id"), {"batch_id": batch_id})


def _write_csv(path: Path) -> None:
    rows = [
        {"datetime": "2026-02-01 09:30:00", "symbol": "000001.SZ", "side": "buy", "quantity": 100, "price": 10.0, "amount": 1000, "fee": 1},
        {"datetime": "2026-02-02 10:00:00", "symbol": "000001.SZ", "side": "sell", "quantity": 100, "price": 11.0, "amount": 1100, "fee": 1},
        {"datetime": "2026-02-01 09:31:00", "symbol": "000002.SZ", "side": "buy", "quantity": 100, "price": 20.0, "amount": 2000, "fee": 1},
        {"datetime": "2026-02-12 10:00:00", "symbol": "000002.SZ", "side": "sell", "quantity": 100, "price": 18.0, "amount": 1800, "fee": 1},
        {"datetime": "2026-02-03 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.00, "amount": 100, "fee": 0},
        {"datetime": "2026-02-04 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.10, "amount": 101, "fee": 0},
        {"datetime": "2026-02-05 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.20, "amount": 102, "fee": 0},
        {"datetime": "2026-02-06 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.50, "amount": 105, "fee": 0},
        {"datetime": "2026-02-07 09:30:00", "symbol": "000003.SZ", "side": "buy", "quantity": 10, "price": 10.70, "amount": 107, "fee": 0},
        {"datetime": "2026-02-08 09:30:00", "symbol": "000003.SZ", "side": "sell", "quantity": 50, "price": 10.90, "amount": 545, "fee": 0},
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
