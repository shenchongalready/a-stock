from __future__ import annotations

import csv
import hashlib
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import text

from src.infrastructure.postgres import postgres_health, session_scope
from src.services.account import account_trade_import_service, account_workspace_service
from src.services.ops.auth_service import _password_hash


pytestmark = pytest.mark.slow


@dataclass(frozen=True)
class ImportWorkspace:
    marker: str
    user_id: int
    account_id: int


@pytest.fixture()
def import_workspace() -> Iterator[ImportWorkspace]:
    health = postgres_health()
    if health.get("status") != "ok":
        pytest.skip(f"PostgreSQL unavailable: {health}")

    marker = f"test003_import_{uuid.uuid4().hex[:10]}"
    password_hash = _password_hash("Test003Pass1")
    with session_scope() as session:
        user_id = int(
            session.execute(
                text(
                    """
                    INSERT INTO app_users (username, display_name, email, role, status, password_hash, password_changed_at)
                    VALUES (:username, :display_name, :email, 'USER', 'ACTIVE', :password_hash, now())
                    RETURNING id
                    """
                ),
                {
                    "username": marker,
                    "display_name": marker,
                    "email": f"{marker}@example.test",
                    "password_hash": password_hash,
                },
            ).scalar_one()
        )

    account = account_workspace_service.create_account(
        user_id,
        {
            "broker_name": "TEST",
            "account_name": f"{marker} account",
            "account_no_masked": "***003",
            "account_type": "SECURITIES",
            "currency": "CNY",
            "metadata": '{"source":"test003"}',
        },
    )
    account_id = int(account["id"])
    try:
        yield ImportWorkspace(marker=marker, user_id=user_id, account_id=account_id)
    finally:
        with session_scope() as session:
            params = {"user_id": user_id}
            session.execute(
                text(
                    """
                    DELETE FROM account_import_rows
                    WHERE batch_id IN (
                        SELECT id FROM account_import_batches WHERE user_id = :user_id
                    )
                    """
                ),
                params,
            )
            for statement in (
                "DELETE FROM account_import_batches WHERE user_id = :user_id",
                "DELETE FROM account_trade_reviews WHERE user_id = :user_id",
                "DELETE FROM account_trades WHERE user_id = :user_id",
                "DELETE FROM account_positions WHERE user_id = :user_id",
                "DELETE FROM account_cash_flows WHERE user_id = :user_id",
                "DELETE FROM investment_accounts WHERE user_id = :user_id",
                "DELETE FROM auth_audit_logs WHERE actor_user_id = :user_id OR target_user_id = :user_id",
                "DELETE FROM auth_sessions WHERE user_id = :user_id",
                "DELETE FROM auth_api_tokens WHERE user_id = :user_id",
                "DELETE FROM password_reset_codes WHERE user_id = :user_id",
                "DELETE FROM app_users WHERE id = :user_id",
            ):
                session.execute(text(statement), params)


BROKER_CSV_CASES = [
    (
        "CITIC",
        [
            {
                "成交日期": "2026-06-05",
                "成交时间": "09:35:21",
                "证券代码": "000001",
                "证券名称": "平安银行",
                "买卖方向": "买入",
                "成交价格": "10.00",
                "成交数量": "100",
                "成交金额": "1000.00",
                "佣金": "1.00",
                "印花税": "0",
                "合同编号": "CITIC-001",
            },
            {
                "成交日期": "2026-06-05",
                "成交时间": "10:15:00",
                "证券代码": "000001",
                "证券名称": "平安银行",
                "买卖方向": "卖出",
                "成交价格": "11.00",
                "成交数量": "40",
                "成交金额": "440.00",
                "佣金": "1.00",
                "印花税": "0.44",
                "合同编号": "CITIC-002",
            },
        ],
    ),
    (
        "GUOTAI_HAITONG",
        [
            {
                "交易日期": "2026/06/05",
                "交易时间": "09:35",
                "证券代码": "600000",
                "证券名称": "浦发银行",
                "买卖标志": "买入",
                "成交均价": "8.00",
                "发生数量": "100",
                "发生金额": "800.00",
                "手续费": "0.80",
                "交易税": "0",
                "流水号": "GTH-001",
            },
            {
                "交易日期": "2026/06/05",
                "交易时间": "10:15",
                "证券代码": "600000",
                "证券名称": "浦发银行",
                "买卖标志": "卖出",
                "成交均价": "8.50",
                "发生数量": "40",
                "发生金额": "340.00",
                "手续费": "0.80",
                "交易税": "0.34",
                "流水号": "GTH-002",
            },
        ],
    ),
    (
        "HUATAI",
        [
            {
                "业务日期": "20260605",
                "委托时间": "09:35:21",
                "证券代码": "300750",
                "证券名称": "宁德时代",
                "操作": "证券买入",
                "成交价格": "200.00",
                "成交数量": "100",
                "成交金额": "20000.00",
                "手续费": "5.00",
                "印花税": "0",
                "流水号": "HT-001",
            },
            {
                "业务日期": "20260605",
                "委托时间": "10:15:00",
                "证券代码": "300750",
                "证券名称": "宁德时代",
                "操作": "证券卖出",
                "成交价格": "210.00",
                "成交数量": "40",
                "成交金额": "8400.00",
                "手续费": "5.00",
                "印花税": "8.40",
                "流水号": "HT-002",
            },
        ],
    ),
]


def _write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def _publish_import_artifact(
    source: Path,
    *,
    root: Path,
    user_id: int,
) -> Path:
    content = source.read_bytes()
    user_root = root / str(user_id)
    user_root.mkdir(parents=True, exist_ok=True)
    target = user_root / f"{hashlib.sha256(content).hexdigest()}{source.suffix.lower()}"
    target.write_bytes(content)
    return target


@pytest.mark.parametrize("broker_template,rows", BROKER_CSV_CASES)
def test_realistic_broker_csv_import_confirm_duplicate_and_revert(
    tmp_path: Path,
    import_workspace: ImportWorkspace,
    broker_template: str,
    rows: list[dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact_root = tmp_path / "account-import"
    monkeypatch.setattr(
        account_trade_import_service,
        "ACCOUNT_IMPORT_UPLOAD_ROOT",
        artifact_root,
    )
    sample_path = tmp_path / f"{broker_template.lower()}_trades.csv"
    _write_csv(sample_path, rows)
    sample_path = _publish_import_artifact(
        sample_path,
        root=artifact_root,
        user_id=import_workspace.user_id,
    )

    preview = account_trade_import_service.create_account_import_preview(
        user_id=import_workspace.user_id,
        account_id=import_workspace.account_id,
        file_path=str(sample_path),
        source_type="CSV",
        broker_template=broker_template,
    )

    assert preview["deduped"] is False
    assert preview["batch"]["broker_template"] == broker_template
    assert preview["batch"]["new_rows"] == 2
    assert preview["batch"]["duplicate_rows"] == 0
    assert {row["status"] for row in preview["rows"]} == {"READY"}

    confirm = account_trade_import_service.confirm_account_import_batch(
        import_workspace.user_id,
        int(preview["batch"]["id"]),
    )

    assert confirm["confirmed"] == 2
    assert confirm["batch"]["status"] == "CONFIRMED"
    assert {row["status"] for row in confirm["rows"]} == {"CONFIRMED"}

    positions = account_workspace_service.list_positions(
        import_workspace.user_id,
        import_workspace.account_id,
        realtime=False,
    )
    assert len(positions) == 1
    assert Decimal(str(positions[0]["quantity"])) == Decimal("60.0000")
    assert str(positions[0]["ts_code"]).endswith((".SZ", ".SH"))

    duplicate_rows = [{**row, "备注": "same trade, different file hash"} for row in rows]
    duplicate_path = tmp_path / f"{broker_template.lower()}_trades_duplicate.csv"
    _write_csv(duplicate_path, duplicate_rows)
    duplicate_path = _publish_import_artifact(
        duplicate_path,
        root=artifact_root,
        user_id=import_workspace.user_id,
    )
    duplicate_preview = account_trade_import_service.create_account_import_preview(
        user_id=import_workspace.user_id,
        account_id=import_workspace.account_id,
        file_path=str(duplicate_path),
        source_type="CSV",
        broker_template=broker_template,
    )

    assert duplicate_preview["deduped"] is False
    assert duplicate_preview["batch"]["new_rows"] == 0
    assert duplicate_preview["batch"]["duplicate_rows"] == 2
    assert {row["status"] for row in duplicate_preview["rows"]} == {"DUPLICATE"}

    revert = account_trade_import_service.revert_account_import_batch(
        import_workspace.user_id,
        int(preview["batch"]["id"]),
    )

    assert revert["reverted"] == 2
    assert revert["batch"]["status"] == "REVERTED"
    assert {row["status"] for row in revert["rows"]} == {"REVERTED"}
    assert (
        account_workspace_service.list_positions(
            import_workspace.user_id,
            import_workspace.account_id,
            realtime=False,
        )
        == []
    )


def test_huatai_excel_import_finds_trade_sheet_when_summary_sheet_is_first(
    tmp_path: Path,
    import_workspace: ImportWorkspace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact_root = tmp_path / "account-import"
    monkeypatch.setattr(
        account_trade_import_service,
        "ACCOUNT_IMPORT_UPLOAD_ROOT",
        artifact_root,
    )
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    summary = workbook.active
    summary.title = "汇总"
    summary.append(["账户", "资产", "说明"])
    summary.append(["测试账户", "100000", "第一页不是成交明细"])
    trades = workbook.create_sheet("成交明细")
    trades.append(["导出时间", "2026-06-05"])
    trades.append(
        [
            "业务日期",
            "委托时间",
            "证券代码",
            "证券名称",
            "操作",
            "成交价格",
            "成交数量",
            "成交金额",
            "手续费",
            "印花税",
            "流水号",
        ]
    )
    trades.append(["20260605", "09:35:21", "300750", "宁德时代", "证券买入", "200.00", "100", "20000.00", "5.00", "0", "HT-XLSX-001"])
    trades.append(["20260605", "10:15:00", "300750", "宁德时代", "证券卖出", "210.00", "40", "8400.00", "5.00", "8.40", "HT-XLSX-002"])
    path = tmp_path / "huatai_multi_sheet.xlsx"
    workbook.save(path)
    path = _publish_import_artifact(
        path,
        root=artifact_root,
        user_id=import_workspace.user_id,
    )

    preview = account_trade_import_service.create_account_import_preview(
        user_id=import_workspace.user_id,
        account_id=import_workspace.account_id,
        file_path=str(path),
        source_type="EXCEL",
        broker_template="HUATAI",
    )

    assert preview["batch"]["total_rows"] == 2
    assert preview["batch"]["new_rows"] == 2
    assert preview["batch"]["invalid_rows"] == 0
    assert [row["status"] for row in preview["rows"]] == ["READY", "READY"]
    assert [row["normalized_data"]["side"] for row in preview["rows"]] == ["BUY", "SELL"]
    assert {row["normalized_data"]["ts_code"] for row in preview["rows"]} == {"300750.SZ"}

    confirm = account_trade_import_service.confirm_account_import_batch(
        import_workspace.user_id,
        int(preview["batch"]["id"]),
    )
    assert confirm["confirmed"] == 2
    assert [row["status"] for row in confirm["rows"]] == ["CONFIRMED", "CONFIRMED"]
    positions = account_workspace_service.list_positions(
        import_workspace.user_id,
        import_workspace.account_id,
        realtime=False,
    )
    assert len(positions) == 1
    assert Decimal(str(positions[0]["quantity"])) == Decimal("60.0000")
