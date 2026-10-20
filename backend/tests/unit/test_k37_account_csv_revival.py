"""K-37 account import contract, parser, upload, and transaction gates."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import inspect
import zlib
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import src.api.account_workspace_routes as routes
import src.services.account.account_trade_import_service as imports
from src.api.auth_dependencies import current_user


pytestmark = pytest.mark.unit

_REAL_XLS_DATE_FIXTURE = (
    "eNrtF21oW1X03JeX9CXr2pdunTObXZxu7dp0dg5mNzfbrfuE2WpXq2jEpelrU5c0Ia3Q/lAz5365gXM/9MdABh0Igh8IDlGx+eV+KBNhPxSFbiIo80cUZQxsn+ecd1/6GlpIsjFQcx7n3XvPffeee8/3++ayf+b8h4GrUAAPgwvmTC94HDSBqNkDHUCRtDnTNG2yWYF/FczKlnSoov7ciKTzKqlXr2wr8N+EXkjiMw5B2Aej2KZhEkqBVWgxzv2KWTNX5HfFQoV/+fwpflMcdyEW+j/FevJ/H+IyxGrE5Yg1iLVWCgA/Yh3iCsSViPVsEwB3Ia5GvBsxgLgGcS3iPZL/OtkSrsf+fYj3S9pGbBsrceeOgFdDLXrc8Onyr0jlrPuraBEfqFm2i2uIYUiRbXRF4tHgnYI9fIaIoDNMo5Huwp6Ac0itgfeZ+hm/d7H1IXRCsF1a9FNKJ5/9NL/X87sGaP1FXvM9U7bAg/ADW/nr0gn84jCMYBR8ASYwHlJ/AAyMiONMNZB2AFcF4BL53Mu8ijxG7MZvRiAC8VucbVhwHgFVootn6Bz0VYNaDVPkmQeMUSMdiTeoAbhAHjeJEG5NJMKtg4PhYGxHIrFjbGyG/XEK/jKDDt+fDhKdGDD9z+LoSol0+N/Rp1B2i8m5xfo+V0jftAQ9tAS9eQm6d1G62z6PVki/YNHVefpZBQcZMKnVMy5u/RkPt3UZldsVmSpuV2bc5lH2oZOYCba72YbhSMwwxk/hnv34ZIWGCNB3WsB1eJoSRa6XWXlylBCItf3j4MStsCxHrvwFnlmD4wITjzYtOvHdCQ2/61bq0TAFaZhatBuYff6GHk5TVbypyL7W3vtTt5jArj4w1f2zsW4Yu6nu/iOfGP4+Sb3RvTMmuynj8hmMdtvaCBT60njcxFynwZeqleuiWj3ivE7rZatQQrQCp74gcFbjzQbxxhRq/HxLHbdr7Vp7/dq2QMdzTM/M6wQ2kOghJI7jTFZt5hUt/H6Fv7UT6gmmvcrvjfn1v3Q0OvpN+X6uY5Ojfx4DoBdPRVIWuENIhMTqas+J7NGZDrsV8ATOaPAiXxtE2lsrb1pjNVawouCk6LIfskKYqGWaKKDNctFglQkgRwJHIj9SWE72yIUjV36k4kiVI8EyIN4vKT6+wyrY/60i52gXkvznmAYE79LMXN8QtMtv8BhxyR20NJHTpK3R5sgv18bfqrkmpntz+iLFkgI+Xkdr6BSPKHXwscfKOAA7WbJU1ljntxkgDKOhDmvOjYRdoPmc/9Rzpstn1XC6Zgl62praTzXToyPRdHIsOTQe3DcRNeLB7Q+19kUGjHjc4HvvGRkaar+V2lHY2i0T5kxgNSyyL8ycfPuPmz0x/d0zGrQ0fvQdifst6bBCCpDUfFDWmWEpmpisN8dlzZmRdecpaYq/zgLmSmtNMmWMpiYn4sSzQc63yb1tKOxnLj77wDOBH4Wzf7vvTxTlytdXzm1eo599E+8fuvneXnKSAlpY1sl2GNQddzws63KCoJxvl/OdjtqdZLU7leo30mMjydGFMiL5bt28Zcnz387/Pz5/gQ0vtsbl8IEnkXsajmGFQ+c4VrL86/C2irynWcJ/1WSVbaddyDeBFW4PnuH5svi7HP9gxawhvRzK+0kPVnhG2f7nQ/6l/v8F5b+azN5Y7ybwibDuD6EVDLFOiEKVbxIpS0OT5O8uQf73Il7K89+LHKJ8BoMtsLTztJdx/w2I71T+/xn+AYywMCE="
)


def _batch() -> dict[str, Any]:
    return {
        "id": 11,
        "user_id": 7,
        "account_id": 3,
        "broker_template": "STANDARD",
        "file_name": "/Users/private.csv",
        "file_hash": "secret",
        "status": "PREVIEW",
        "total_rows": 1,
        "new_rows": 1,
        "duplicate_rows": 0,
        "conflict_rows": 0,
        "invalid_rows": 0,
        "reverted_at": None,
        "created_at": "2026-07-23T10:00:00+08:00",
        "updated_at": "2026-07-23T10:00:00+08:00",
        "traceback": "File /tmp/private.py, line 7",
    }


def _row() -> dict[str, Any]:
    return {
        "id": 21,
        "batch_id": 11,
        "row_number": 1,
        "status": "READY",
        "fingerprint": "internal",
        "raw_data": {"password": "secret", "path": r"C:\private.csv"},
        "normalized_data": {
            "ts_code": "600000.SH",
            "stock_name": "浦发银行",
            "trade_date": "2026-07-22",
            "trade_time": None,
            "side": "BUY",
            "price": "0.01",
            "quantity": "100",
            "amount": "0",
            "fee": "0",
            "tax": "0",
            "external_id": None,
            "reason": None,
            "sql": "SELECT password FROM users",
        },
        "error_message": None,
        "trade_id": None,
        "created_at": "2026-07-23T10:00:00+08:00",
    }


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[current_user] = lambda: SimpleNamespace(id=7)
    return TestClient(app)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("BUY", "BUY"),
        ("买入", "BUY"),
        ("证券买入", "BUY"),
        ("SELL", "SELL"),
        ("卖出", "SELL"),
        ("证券卖出", "SELL"),
        ("证券买", None),
        ("买入证券", None),
        ("证券买入撤单", None),
        ("证券卖", None),
        ("卖出证券", None),
        ("证券卖出撤单", None),
        ("", None),
        ("UNKNOWN", None),
    ],
)
def test_side_is_exact_and_unknown_never_defaults_to_buy(raw: str, expected: str | None) -> None:
    assert imports._side(raw) == expected


def test_normalize_rejects_missing_bad_future_and_preserves_legitimate_zero() -> None:
    missing, missing_error = imports._normalize(
        {
            "ts_code": "600000",
            "trade_date": "",
            "side": "",
            "price": "10",
            "quantity": "100",
            "amount": "0",
            "fee": "0",
            "tax": "0",
        },
        as_of_date=date(2026, 7, 23),
    )
    assert missing["side"] is None
    assert "invalid side" in str(missing_error)
    assert "invalid trade_date" in str(missing_error)

    future, future_error = imports._normalize(
        {
            "ts_code": "600000",
            "trade_date": "2026-07-24",
            "side": "BUY",
            "price": "10",
            "quantity": "100",
            "amount": "0",
            "fee": "0",
            "tax": "0",
        },
        as_of_date=date(2026, 7, 23),
    )
    assert future["amount"] == "0"
    assert future["fee"] == "0"
    assert future["tax"] == "0"
    assert future_error == "future trade_date"

    _bad, bad_error = imports._normalize(
        {
            "ts_code": "600000",
            "trade_date": "2026-07-23",
            "side": "BUY",
            "price": "bad",
            "quantity": "100",
            "amount": "bad",
            "fee": "bad",
            "tax": "bad",
        },
        as_of_date=date(2026, 7, 23),
    )
    assert "invalid price" in str(bad_error)
    assert "invalid amount" in str(bad_error)
    assert "invalid fee" in str(bad_error)
    assert "invalid tax" in str(bad_error)


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030"])
def test_csv_parser_supports_utf8_and_gbk(tmp_path: Path, encoding: str) -> None:
    path = tmp_path / "trades.csv"
    path.write_text(
        "证券代码,成交日期,买卖方向,成交价格,成交数量\n"
        "600000,2026-07-22,买入,10.5,100\n",
        encoding=encoding,
    )
    assert imports._parse_raw_rows(path) == [
        {
            "证券代码": "600000",
            "成交日期": "2026-07-22",
            "买卖方向": "买入",
            "成交价格": "10.5",
            "成交数量": "100",
        }
    ]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_huatai_real_csv_and_xlsx_preserve_exact_security_sides(
    tmp_path: Path,
    suffix: str,
) -> None:
    headers = ["业务日期", "委托时间", "证券代码", "证券名称", "操作", "成交价格", "成交数量", "成交金额", "手续费", "印花税", "流水号"]
    values = [
        ["20260722", "09:35:21", "300750", "宁德时代", "证券买入", "200.00", "100", "20000.00", "0", "0", "HT-R1-001"],
        ["20260722", "10:15:00", "300750", "宁德时代", "证券卖出", "210.00", "40", "8400.00", "0", "0", "HT-R1-002"],
    ]
    path = tmp_path / f"huatai{suffix}"
    if suffix == ".csv":
        path.write_text(
            ",".join(headers)
            + "\n"
            + "\n".join(",".join(row) for row in values)
            + "\n",
            encoding="utf-8-sig",
        )
    else:
        openpyxl = pytest.importorskip("openpyxl")
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.append(headers)
        for row in values:
            sheet.append(row)
        workbook.save(path)
        workbook.close()

    raw_rows = imports._parse_raw_rows(path)
    normalized_rows = [
        imports._normalize(
            imports._canonicalize_row(
                row,
                template="HUATAI",
                column_mapping=None,
            ),
            as_of_date=date(2026, 7, 23),
        )
        for row in raw_rows
    ]
    assert len(raw_rows) == 2
    assert [normalized["side"] for normalized, _error in normalized_rows] == [
        "BUY",
        "SELL",
    ]
    assert [error for _normalized, error in normalized_rows] == [None, None]
    assert [normalized["trade_date"] for normalized, _error in normalized_rows] == [
        "2026-07-22",
        "2026-07-22",
    ]
    assert [normalized["fee"] for normalized, _error in normalized_rows] == ["0", "0"]
    assert [normalized["tax"] for normalized, _error in normalized_rows] == ["0", "0"]


@pytest.mark.parametrize(
    "raw_side",
    ["证券买", "买入证券", "证券买入撤单", "证券卖", "卖出证券", "证券卖出撤单", "", "未知方向"],
)
def test_huatai_similar_but_unapproved_sides_stay_invalid(raw_side: str) -> None:
    normalized, error = imports._normalize(
        {
            "ts_code": "300750",
            "trade_date": "2026-07-22",
            "side": raw_side,
            "price": "200",
            "quantity": "100",
            "amount": "0",
            "fee": "0",
            "tax": "0",
        },
        as_of_date=date(2026, 7, 23),
    )
    assert normalized["side"] is None
    assert error == "invalid side"


def test_xlsx_parser_streams_rows_and_row_limit_is_hard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["证券代码", "成交日期", "买卖方向", "成交价格", "成交数量"])
    sheet.append(["600000", datetime(2026, 7, 22), "买入", 10, 100])
    path = tmp_path / "trades.xlsx"
    workbook.save(path)
    workbook.close()
    parsed = imports._parse_raw_rows(path)
    assert len(parsed) == 1
    normalized, error = imports._normalize(
        imports._canonicalize_row(
            parsed[0],
            template="STANDARD",
            column_mapping=None,
        ),
        as_of_date=date(2026, 7, 23),
    )
    assert error is None
    assert normalized["trade_date"] == "2026-07-22"

    monkeypatch.setattr(imports, "MAX_IMPORT_ROWS", 1)
    csv_path = tmp_path / "too-many.csv"
    csv_path.write_text(
        "ts_code,trade_date,side,price,quantity\n"
        "600000,2026-07-22,BUY,10,100\n"
        "600001,2026-07-22,BUY,10,100\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="row limit exceeded"):
        imports._parse_raw_rows(csv_path)


def test_real_xls_serial_date_uses_workbook_datemode(tmp_path: Path) -> None:
    xlrd = pytest.importorskip("xlrd")
    path = tmp_path / "serial.xls"
    path.write_bytes(zlib.decompress(base64.b64decode(_REAL_XLS_DATE_FIXTURE)))
    workbook = xlrd.open_workbook(filename=str(path), on_demand=True)
    try:
        assert workbook.sheet_by_index(0).cell(1, 1).ctype == xlrd.XL_CELL_DATE
    finally:
        workbook.release_resources()
    raw = imports._parse_raw_rows(path)
    normalized, error = imports._normalize(
        imports._canonicalize_row(
            raw[0],
            template="STANDARD",
            column_mapping=None,
        ),
        as_of_date=date(2026, 7, 23),
    )
    assert error is None
    assert normalized["trade_date"] == "2026-07-22"


def test_json_path_is_user_sandboxed_and_absolute_paths_are_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "data" / "account_import"
    user_dir = root / "7"
    user_dir.mkdir(parents=True)
    content = b"x"
    digest = hashlib.sha256(content).hexdigest()
    candidate = user_dir / f"{digest}.csv"
    candidate.write_bytes(content)
    monkeypatch.setattr(imports, "ACCOUNT_IMPORT_UPLOAD_ROOT", root)
    monkeypatch.setattr(
        imports,
        "resolve_project_path",
        lambda value: tmp_path / value,
    )
    relative = candidate.relative_to(tmp_path).as_posix()
    assert imports.resolve_account_import_path(7, relative) == candidate
    with pytest.raises(ValueError, match="absolute"):
        imports.resolve_account_import_path(7, candidate)
    arbitrary = user_dir / "safe.csv"
    arbitrary.write_bytes(content)
    with pytest.raises(ValueError, match="content-addressed"):
        imports.resolve_account_import_path(
            7,
            arbitrary.relative_to(tmp_path).as_posix(),
        )
    wrong_hash = user_dir / f"{'0' * 64}.csv"
    wrong_hash.write_bytes(content)
    with pytest.raises(ValueError, match="checksum"):
        imports.resolve_account_import_path(
            7,
            wrong_hash.relative_to(tmp_path).as_posix(),
        )
    other = root / "8" / f"{digest}.csv"
    other.parent.mkdir()
    other.write_bytes(content)
    with pytest.raises(ValueError, match="current user"):
        imports.resolve_account_import_path(7, other.relative_to(tmp_path).as_posix())
    outside = tmp_path / "outside" / f"{digest}.csv"
    outside.parent.mkdir()
    outside.write_bytes(content)
    symlink = user_dir / f"{hashlib.sha256(b'other').hexdigest()}.csv"
    symlink.symlink_to(outside)
    with pytest.raises(ValueError):
        imports.resolve_account_import_path(
            7,
            symlink.relative_to(tmp_path).as_posix(),
        )


def test_public_projection_is_closed_non_mutating_and_keeps_zero() -> None:
    raw = {"batch": _batch(), "rows": [_row()], "deduped": False}
    before = copy.deepcopy(raw)
    public = imports.project_account_import_result(raw)
    assert raw == before
    assert set(public["batch"]) == set(imports._PUBLIC_BATCH_FIELDS)
    assert set(public["rows"][0]) == {
        "id",
        "batch_id",
        "row_number",
        "status",
        "normalized_data",
        "error_message",
        "trade_id",
        "created_at",
    }
    assert public["rows"][0]["normalized_data"]["amount"] == "0"
    serialized = repr(public)
    for marker in (
        "/Users",
        "/tmp",
        r"C:\\",
        "SELECT password",
        "traceback",
        "file_hash",
        "fingerprint",
        "raw_data",
    ):
        assert marker not in serialized


def test_multipart_preview_uses_content_addressed_file_and_single_service_call(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "account-import"
    monkeypatch.setattr(imports, "ACCOUNT_IMPORT_UPLOAD_ROOT", root)
    monkeypatch.setattr(routes.service, "assert_account_owned", lambda *_args: {})
    calls: list[dict[str, Any]] = []

    def fake_preview(**kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        assert Path(kwargs["file_path"]).is_file()
        return {"batch": _batch(), "rows": [_row()], "deduped": False}

    monkeypatch.setattr(imports, "create_account_import_preview", fake_preview)
    with _client() as client:
        response = client.post(
            "/investment-accounts/3/imports",
            files={"file": ("broker.csv", b"ts_code,trade_date,side,price,quantity\n", "text/csv")},
            data={"broker_template": "CITIC"},
        )
    assert response.status_code == 200
    assert response.json()["data"]["batch"]["account_id"] == 3
    assert len(calls) == 1
    assert calls[0]["broker_template"] == "CITIC"
    assert len(list((root / "7").glob("*.csv"))) == 1
    assert not list((root / "7").glob("*.tmp"))


def test_multipart_rejects_duplicate_file_and_cleans_new_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "account-import"
    monkeypatch.setattr(imports, "ACCOUNT_IMPORT_UPLOAD_ROOT", root)
    monkeypatch.setattr(routes.service, "assert_account_owned", lambda *_args: {})
    with _client() as client:
        response = client.post(
            "/investment-accounts/3/imports",
            files=[
                ("file", ("a.csv", b"a", "text/csv")),
                ("file", ("b.csv", b"b", "text/csv")),
            ],
        )
    assert response.status_code == 400
    assert not list(root.rglob("*.csv"))
    assert not list(root.rglob("*.tmp"))


@pytest.mark.parametrize(
    "content_type",
    ["application/json", "multipart/form-data; boundary=k37"],
)
def test_non_owner_is_rejected_before_body_publish_hash_or_parse(
    monkeypatch: pytest.MonkeyPatch,
    content_type: str,
) -> None:
    calls = {"body": 0, "publish": 0, "preview": 0}

    class UnreadRequest:
        headers = {"content-type": content_type}

        async def json(self) -> dict[str, Any]:
            calls["body"] += 1
            return {}

        async def stream(self):
            calls["body"] += 1
            yield b"must-not-be-read"

    def missing(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise LookupError("investment account not found")

    async def forbidden_publish(*_args: Any, **_kwargs: Any) -> Any:
        calls["publish"] += 1
        raise AssertionError("upload publication must not run")

    def forbidden_preview(*_args: Any, **_kwargs: Any) -> Any:
        calls["preview"] += 1
        raise AssertionError("parser/preview must not run")

    monkeypatch.setattr(routes.service, "assert_account_owned", missing)
    monkeypatch.setattr(routes, "save_upload_file_stream", forbidden_publish)
    monkeypatch.setattr(imports, "create_account_import_preview", forbidden_preview)
    with pytest.raises(routes.HTTPException) as raised:
        asyncio.run(
            routes.create_account_import_api(
                99,
                UnreadRequest(),  # type: ignore[arg-type]
                SimpleNamespace(id=7),
            )
        )
    assert raised.value.status_code == 404
    assert calls == {"body": 0, "publish": 0, "preview": 0}


class _BulkResult:
    def mappings(self) -> "_BulkResult":
        return self

    def all(self) -> list[dict[str, Any]]:
        return []


class _BulkSession:
    def __init__(self) -> None:
        self.execute_calls = 0

    def execute(self, *_args: Any, **_kwargs: Any) -> _BulkResult:
        self.execute_calls += 1
        return _BulkResult()


@pytest.mark.parametrize("row_count", [1, 100, 100_000])
def test_preview_and_confirm_bulk_helpers_have_constant_sql_calls(
    monkeypatch: pytest.MonkeyPatch,
    row_count: int,
) -> None:
    session = _BulkSession()
    fingerprint = "a" * 64
    normalized = {
        "ts_code": "600000.SH",
        "stock_name": "浦发银行",
        "trade_date": "2026-07-22",
        "trade_time": None,
        "side": "BUY",
        "price": "10",
        "quantity": "100",
        "amount": "1000",
        "fee": "0",
        "tax": "0",
        "external_id": None,
        "reason": None,
        "source": "IMPORT",
    }
    monkeypatch.setattr(imports, "_json", lambda _value: "[]")
    imports._active_trade_ids_by_fingerprint(
        session,
        user_id=7,
        account_id=3,
        fingerprints=[fingerprint] * row_count,
    )
    imports._insert_import_rows_bulk(
        session,
        batch_id=11,
        rows=[
            {
                "row_number": 1,
                "status": "READY",
                "fingerprint": fingerprint,
                "raw_data": {},
                "normalized_data": normalized,
                "error_message": None,
                "trade_id": None,
            }
        ]
        * row_count,
    )
    imports._insert_import_trades_bulk(
        session,
        user_id=7,
        account_id=3,
        batch_id=11,
        candidates=[(fingerprint, normalized)] * row_count,
    )
    imports._update_import_rows_bulk(
        session,
        batch_id=11,
        updates=[
            {
                "id": 21,
                "status": "CONFIRMED",
                "trade_id": 31,
                "error_message": None,
            }
        ]
        * row_count,
    )
    # The account-trade bulk write adds two constant-cost statements in the
    # same transaction: publish generation complete, then clear its dirty guard.
    assert session.execute_calls == 6


def test_confirm_and_revert_use_one_locked_transaction_and_same_session_replay() -> None:
    confirm_source = inspect.getsource(imports.confirm_account_import_batch)
    revert_source = inspect.getsource(imports.revert_account_import_batch)
    assert confirm_source.count("with session_scope() as session:") == 1
    assert revert_source.count("with session_scope() as session:") == 1
    assert "FOR UPDATE" in confirm_source
    assert "FOR UPDATE" in revert_source
    assert "recalculate_account_in_session(" in confirm_source
    assert "recalculate_account_in_session(" in revert_source
    transaction_source = confirm_source.partition(
        "# Commit has succeeded before this best-effort derivative runs."
    )[0]
    assert "except Exception" not in transaction_source


def test_openapi_models_are_closed_and_manifest_has_five_routes() -> None:
    with _client() as client:
        schemas = client.get("/openapi.json").json()["components"]["schemas"]
    for name in (
        "AccountImportBatchRow",
        "AccountImportRow",
        "AccountImportPreviewResult",
        "AccountImportConfirmResult",
        "AccountImportRevertResult",
    ):
        assert schemas[name]["additionalProperties"] is False
    manifest = Path("contracts/api-route-manifest.json").read_text(encoding="utf-8")
    for path in (
        "/investment-accounts/{account_id}/imports",
        "/investment-accounts/imports",
        "/investment-accounts/imports/{batch_id}/rows",
        "/investment-accounts/imports/{batch_id}/confirm",
        "/investment-accounts/imports/{batch_id}/revert",
    ):
        assert path in manifest
