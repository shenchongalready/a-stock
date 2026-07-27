"""ST-1 结构第二批(2026-07-10):成交指纹单一实现 + account_trades 写口 facade。
等价钉:指纹逐字节不变 / INSERT 两路径参数与旧 SQL 终态一致 / 回撤 UPDATE 语义一致 /
写口唯一闭集。真核无需(等价 refactor·无数据行为变更)。"""
from __future__ import annotations

import hashlib
import inspect
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]

_SAMPLE = {
    "trade_date": "2026-07-10", "trade_time": "09:31:00", "ts_code": "000001.SZ",
    "side": "BUY", "price": "10.5", "quantity": "100", "external_id": "EXT1",
}


# ─────────────── 指纹:逐字节等价 ───────────────

def test_fingerprint_byte_identical_to_legacy_formula():
    from src.services.account.trade_write import trade_fingerprint

    # 金标:按原双实现公式手算(字段序/or ""/|/sha256)
    golden = hashlib.sha256(
        "|".join(str(v or "") for v in (
            7, 3, "2026-07-10", "09:31:00", "000001.SZ", "BUY", "10.5", "100", "EXT1",
        )).encode("utf-8")
    ).hexdigest()
    assert trade_fingerprint(7, 3, _SAMPLE) == golden
    # 空值口径:None/缺键 → ""(与原 str(value or "") 同)
    golden_empty = hashlib.sha256("|".join(["7", "3"] + [""] * 7).encode("utf-8")).hexdigest()
    assert trade_fingerprint(7, 3, {}) == golden_empty


def test_both_services_delegate_fingerprint():
    import src.services.account.account_trade_import_service as ati
    import src.services.account.account_workspace_service as aws
    from src.services.account.trade_write import trade_fingerprint

    assert aws._fingerprint(7, 3, _SAMPLE) == ati._fingerprint(7, 3, _SAMPLE) == trade_fingerprint(7, 3, _SAMPLE)
    for fn in (aws._fingerprint, ati._fingerprint):
        src = inspect.getsource(fn)
        assert "trade_fingerprint(" in src and "sha256" not in src  # 本地实现复活即红


# ─────────────── INSERT facade:两路径参数终态等价 ───────────────

class _FakeSession:
    def __init__(self, row=None, rowcount=1):
        self.calls: list[tuple[str, dict]] = []
        self._row = row or {"id": 1}
        self.rowcount = rowcount

    def execute(self, sql, params=None):
        self.calls.append((str(sql), params or {}))
        fake = self

        class _R:
            rowcount = fake.rowcount

            def mappings(self):
                return self

            def one(self):
                return fake._row

        return _R()


def test_insert_facade_manual_vs_import_param_shape():
    from src.services.account.trade_write import insert_account_trade

    s = _FakeSession()
    insert_account_trade(s, user_id=7, account_id=3,
                         values={**_SAMPLE, "amount": "1050", "fee": "5", "tax": "0"},
                         source="MANUAL", fingerprint="fp")
    sql, params = s.calls[0]
    assert "INSERT INTO account_trades" in sql and "'ACTIVE'" in sql
    assert params["import_batch_id"] is None  # 手工路径=原省列默认 NULL 终态
    assert params["plan"] is None and params["source"] == "MANUAL" and params["trade_fingerprint"] == "fp"

    s2 = _FakeSession()
    insert_account_trade(s2, user_id=7, account_id=3, values=_SAMPLE,
                         source="IMPORT", fingerprint="fp2", import_batch_id=42)
    _, p2 = s2.calls[0]
    # 导入路径:plan/market_context/emotion/confidence=None(原 SQL 字面 NULL 终态同)+ batch 携带
    assert p2["import_batch_id"] == 42
    assert p2["plan"] is None and p2["market_context"] is None and p2["emotion_score"] is None


def test_revert_facade_semantics():
    from src.services.account.trade_write import revert_import_trade

    s = _FakeSession(rowcount=1)
    hit = revert_import_trade(s, trade_id=9, user_id=7, account_id=3, batch_id=42)
    sql, params = s.calls[0]
    assert "SET status = 'REVERTED'" in sql and "AND status = 'ACTIVE'" in sql  # 状态机守卫保留
    assert hit == 1 and params["trade_id"] == 9
    assert revert_import_trade(_FakeSession(rowcount=0), trade_id=9, user_id=7, account_id=3, batch_id=42) == 0


# ─────────────── 写口唯一闭集 ───────────────

def test_account_trades_write_closed_set():
    # INSERT/UPDATE account_trades 全库唯一落点 = trade_write.py
    # (account_import_rows/batches 的 REVERTED 状态更新属导入暂存簿记·不在 trades 写口面)
    ins_hits, upd_hits = [], []
    for p in (_REPO_ROOT / "src").rglob("*.py"):
        t = p.read_text(encoding="utf-8", errors="replace")
        rel = str(p.relative_to(_REPO_ROOT))
        if "INSERT INTO account_trades" in t:
            ins_hits.append(rel)
        if "UPDATE account_trades" in t:
            upd_hits.append(rel)
    assert ins_hits == ["src/services/account/trade_write.py"], ins_hits
    assert upd_hits == ["src/services/account/trade_write.py"], upd_hits


def test_callers_delegate_to_facade():
    import src.services.account.account_trade_import_service as ati
    import src.services.account.account_workspace_service as aws

    assert "insert_account_trade(" in inspect.getsource(aws.create_trade)
    assert "insert_account_trade(" in inspect.getsource(ati._insert_import_trade)
    assert "revert_import_trade(" in inspect.getsource(ati.revert_account_import_batch)
