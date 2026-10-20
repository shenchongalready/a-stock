"""Account trade import preview/confirm/revert workflow."""
from __future__ import annotations

import csv
import hashlib
import json
import logging
import re
from collections.abc import Iterable, Iterator
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from itertools import chain
from pathlib import Path
from typing import Any

from sqlalchemy import text

from src.config.settings import resolve_project_path
from src.infrastructure.postgres import session_scope
from src.services.account.account_workspace_service import (
    owned_account_in_session,
    recalculate_account_in_session,
)
from src.services.account.trade_write import (
    fingerprint_ts_code,
    insert_account_trade,
    insert_account_trades_bulk,
    normalized_trade_fingerprint,
    revert_import_trade,
)
from src.utils.dates import shanghai_business_date
from src.utils.upload_limits import ensure_upload_path_size

logger = logging.getLogger(__name__)


SUPPORTED_TEMPLATES = {"STANDARD", "CITIC", "GUOTAI_HAITONG", "HUATAI"}
SUPPORTED_SUFFIXES = frozenset({".csv", ".xlsx", ".xls"})
ACCOUNT_IMPORT_UPLOAD_ROOT = resolve_project_path("data/import_uploads/account_import")
MAX_IMPORT_ROWS = 100_000
_CONTENT_ADDRESSED_NAME = re.compile(
    r"^(?P<sha256>[0-9a-f]{64})(?P<suffix>\.csv|\.xlsx|\.xls)$"
)
STANDARD_FIELDS = {
    "ts_code",
    "stock_name",
    "trade_date",
    "trade_time",
    "side",
    "price",
    "quantity",
    "amount",
    "fee",
    "tax",
    "external_id",
    "reason",
}

FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "ts_code": ("ts_code", "证券代码", "股票代码", "代码", "证券编号", "证券代码/symbol", "证券代码 Securities Code"),
    "stock_name": ("stock_name", "证券名称", "股票名称", "名称", "证券简称", "证券名称 Security Name"),
    "trade_date": ("trade_date", "成交日期", "交易日期", "日期", "业务日期", "委托日期", "成交日期 Trade Date"),
    "trade_time": ("trade_time", "成交时间", "交易时间", "时间", "业务时间", "成交时间 Trade Time"),
    "side": ("side", "买卖方向", "买卖类别", "买卖标志", "方向", "买卖", "业务名称", "操作", "交易类型"),
    "price": ("price", "成交价格", "成交均价", "成交价", "价格", "成交价格 Price"),
    "quantity": ("quantity", "成交数量", "成交股数", "数量", "股数", "发生数量", "成交数量 Quantity"),
    "amount": ("amount", "成交金额", "发生金额", "清算金额", "成交金额 Amount"),
    "fee": ("fee", "手续费", "佣金", "交易佣金", "净佣金", "费用"),
    "tax": ("tax", "印花税", "交易税", "税费"),
    "external_id": ("external_id", "合同编号", "成交编号", "委托编号", "流水号", "成交序号", "编号"),
    "reason": ("reason", "备注", "摘要", "说明"),
}

BROKER_TEMPLATE_ALIASES: dict[str, dict[str, tuple[str, ...]]] = {
    "CITIC": {
        "side": ("买卖方向", "业务名称", "成交类别"),
        "fee": ("佣金", "手续费", "过户费"),
        "external_id": ("合同编号", "成交编号"),
    },
    "GUOTAI_HAITONG": {
        "side": ("买卖标志", "业务名称", "买卖"),
        "price": ("成交均价", "成交价格"),
        "quantity": ("成交数量", "发生数量"),
        "external_id": ("合同编号", "流水号", "委托编号"),
    },
    "HUATAI": {
        "trade_date": ("成交日期", "业务日期"),
        "trade_time": ("成交时间", "委托时间"),
        "side": ("买卖方向", "操作", "业务名称"),
        "fee": ("佣金", "手续费"),
        "external_id": ("成交编号", "合同编号", "流水号"),
    },
}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _file_hash(path: Path, *, broker_template: str, column_mapping: dict[str, str] | None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    digest.update(b"|template=" + broker_template.encode("utf-8"))
    mapping = json.dumps(column_mapping or {}, ensure_ascii=False, sort_keys=True)
    digest.update(b"|mapping=" + mapping.encode("utf-8"))
    return digest.hexdigest()


def _content_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_ts_code(value: Any) -> str:
    # ST-2(修复车D):wrapper 收编 trade_write.fingerprint_ts_code 单一实现(段位化法=案 B 委托 shared)
    return fingerprint_ts_code(value)


def _parse_trade_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raw = str(value or "").strip()
    if not raw:
        return ""
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(raw[:10] if fmt != "%Y%m%d" else raw[:8], fmt).date().isoformat()
        except ValueError:
            continue
    return raw


def _parse_trade_time(value: Any) -> str | None:
    if isinstance(value, time):
        return value.isoformat()
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(raw, fmt).time().isoformat()
        except ValueError:
            continue
    return raw


def _decimal(value: Any) -> Decimal | None:
    """缺失(None/空串/纯空白)→ 0(费用类缺省语义);**坏形(非空但不可解析)→ None**——
    结构收敛车 RC-2:调用方(_normalize)须把 None 记 error reject 行,不再伪 0 落库。"""
    if value in (None, ""):
        return Decimal("0")
    text = str(value).replace(",", "").strip()
    if not text:
        return Decimal("0")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def _fingerprint(user_id: int, account_id: int, normalized: dict[str, Any]) -> str:
    # ST-1:委托 trade_write 唯一指纹实现;ST-2(修复车D):同走归一化门(对已归一 dict 幂等·
    # 与 workspace 径同一口径 → 同笔交易两径指纹一致)
    return normalized_trade_fingerprint(user_id, account_id, normalized)


def _side(value: Any) -> str | None:
    raw = str(value or "").strip().upper()
    if raw in {"BUY", "B", "买", "买入", "证券买入"} or raw.startswith("BUY"):
        return "BUY"
    if raw in {"SELL", "S", "卖", "卖出", "证券卖出"} or raw.startswith("SELL"):
        return "SELL"
    return None


def resolve_account_import_path(
    user_id: int,
    file_path: str | Path,
    *,
    allow_absolute: bool = False,
) -> Path:
    """Resolve and verify one published content-addressed user artifact."""

    supplied = Path(file_path)
    if supplied.is_absolute() and not allow_absolute:
        raise ValueError("absolute file_path is not allowed")
    root = (ACCOUNT_IMPORT_UPLOAD_ROOT / str(int(user_id))).resolve()
    unresolved = supplied if supplied.is_absolute() else resolve_project_path(supplied)
    candidate = unresolved.resolve()
    try:
        relative = candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError("file_path must be inside the current user import sandbox") from exc
    if unresolved.absolute().parent != root or unresolved.is_symlink():
        raise ValueError("symlink file_path is not allowed")
    if len(relative.parts) != 1:
        raise ValueError("file_path must name a published import artifact")
    match = _CONTENT_ADDRESSED_NAME.fullmatch(candidate.name)
    if match is None:
        raise ValueError("file_path must be a content-addressed import artifact")
    if not candidate.is_file():
        raise FileNotFoundError("import file not found")
    ensure_upload_path_size(candidate)
    if _content_sha256(candidate) != match.group("sha256"):
        raise ValueError("import artifact checksum mismatch")
    return candidate


def _source_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return "CSV"
    if suffix in {".xlsx", ".xls"}:
        return "EXCEL"
    raise ValueError("unsupported file extension: expected .csv/.xlsx/.xls")


def _append_bounded(rows: list[dict[str, Any]], row: dict[str, Any]) -> None:
    if len(rows) >= MAX_IMPORT_ROWS:
        raise ValueError(f"import row limit exceeded: limit={MAX_IMPORT_ROWS}")
    rows.append(row)


def _csv_encoding(path: Path) -> str:
    with path.open("rb") as handle:
        sample = handle.read(64 * 1024)
    try:
        sample.decode("utf-8-sig")
        return "utf-8-sig"
    except UnicodeDecodeError:
        try:
            sample.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise ValueError("CSV encoding must be UTF-8 or GBK") from exc
        return "gb18030"


def _parse_raw_rows(file_path: str | Path, source_type: str | None = None) -> list[dict[str, Any]]:
    path = resolve_project_path(file_path)
    if not path.exists():
        raise FileNotFoundError("import file not found")
    derived_source = _source_type(path)
    if source_type is not None and str(source_type).strip().upper() not in {"", derived_source}:
        raise ValueError("source_type does not match file extension")
    parsed: list[dict[str, Any]] = []
    if derived_source == "CSV":
        with path.open("r", encoding=_csv_encoding(path), newline="") as handle:
            for row in csv.DictReader(handle):
                _append_bounded(parsed, dict(row))
        if not parsed:
            raise ValueError("import file contains no trade rows")
        return parsed
    if path.suffix.lower() == ".xlsx":
        try:
            from openpyxl import load_workbook  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise NotImplementedError("Excel import requires openpyxl") from exc
        workbook = load_workbook(filename=str(path), data_only=True, read_only=True)
        try:
            for sheet in workbook.worksheets:
                for row in _parse_excel_sheet_rows(sheet.iter_rows(values_only=True)):
                    _append_bounded(parsed, row)
        finally:
            workbook.close()
    else:
        try:
            import xlrd  # type: ignore
        except ImportError as exc:  # pragma: no cover
            raise NotImplementedError("legacy Excel import requires xlrd") from exc
        workbook = xlrd.open_workbook(filename=str(path), on_demand=True)
        try:
            for sheet in workbook.sheets():
                rows = (
                    _xlrd_row_values(
                        sheet,
                        index,
                        datemode=int(workbook.datemode),
                        xlrd_module=xlrd,
                    )
                    for index in range(sheet.nrows)
                )
                for row in _parse_excel_sheet_rows(rows):
                    _append_bounded(parsed, row)
        finally:
            workbook.release_resources()
    if not parsed:
        raise ValueError("import file contains no trade rows")
    return parsed


def _xlrd_row_values(
    sheet: Any,
    row_index: int,
    *,
    datemode: int,
    xlrd_module: Any,
) -> tuple[Any, ...]:
    values: list[Any] = []
    for cell in sheet.row(row_index):
        if int(cell.ctype) == int(xlrd_module.XL_CELL_DATE):
            try:
                values.append(
                    xlrd_module.xldate.xldate_as_datetime(cell.value, datemode)
                )
            except (OverflowError, TypeError, ValueError) as exc:
                raise ValueError("invalid Excel date") from exc
        else:
            values.append(cell.value)
    return tuple(values)


def _known_header_names() -> set[str]:
    names: set[str] = set()
    for aliases in FIELD_ALIASES.values():
        names.update(str(alias).strip().lower() for alias in aliases)
    for template_aliases in BROKER_TEMPLATE_ALIASES.values():
        for aliases in template_aliases.values():
            names.update(str(alias).strip().lower() for alias in aliases)
    return names


def _parse_excel_sheet_rows(rows: Iterable[tuple[Any, ...]]) -> Iterator[dict[str, Any]]:
    iterator = iter(rows)
    known = _known_header_names()
    headers: list[str] = []
    buffered: list[tuple[Any, ...]] = []
    header_index: int | None = None
    for index in range(10):
        try:
            row = next(iterator)
        except StopIteration:
            break
        buffered.append(row)
        current = [str(value).strip() if value is not None else "" for value in row]
        matches = sum(1 for value in current if value.strip().lower() in known)
        if matches >= 4:
            header_index = index
            headers = current
            break
    if header_index is None:
        return
    for row in chain(buffered[header_index + 1 :], iterator):
        if any(value not in (None, "") for value in row):
            yield {
                headers[index]: value
                for index, value in enumerate(row)
                if index < len(headers) and headers[index]
            }


def _value_by_alias(row: dict[str, Any], field: str, template: str, column_mapping: dict[str, str] | None) -> Any:
    if column_mapping and field in column_mapping:
        return row.get(column_mapping[field])
    aliases = [
        *(BROKER_TEMPLATE_ALIASES.get(template, {}).get(field) or ()),
        *FIELD_ALIASES.get(field, (field,)),
    ]
    normalized = {str(key).strip().lower(): value for key, value in row.items()}
    for alias in aliases:
        direct = row.get(alias)
        if direct not in (None, ""):
            return direct
        lowered = str(alias).strip().lower()
        if normalized.get(lowered) not in (None, ""):
            return normalized[lowered]
    return None


def _canonicalize_row(row: dict[str, Any], *, template: str, column_mapping: dict[str, str] | None) -> dict[str, Any]:
    unknown_mapping = sorted(set(column_mapping or {}) - STANDARD_FIELDS)
    if unknown_mapping:
        raise ValueError(f"unknown mapping fields: {', '.join(unknown_mapping)}")
    return {
        field: _value_by_alias(row, field, template, column_mapping)
        for field in STANDARD_FIELDS
    }


def _normalize(
    parsed: dict[str, Any],
    *,
    as_of_date: date | None = None,
) -> tuple[dict[str, Any], str | None]:
    # RC-2:坏形数值(解析 None)直接记 error reject——旧版伪 0 中 price/quantity 恰被正数校验拦,
    # 但 amount/fee/tax 伪 0 会静默落库(费率/金额失真)
    price = _decimal(parsed.get("price"))
    quantity = _decimal(parsed.get("quantity"))
    amount = _decimal(parsed.get("amount")) if parsed.get("amount") not in (None, "") else None
    fee = _decimal(parsed.get("fee"))
    tax = _decimal(parsed.get("tax"))
    normalized = {
        "ts_code": _normalize_ts_code(parsed.get("ts_code")),
        "stock_name": parsed.get("stock_name"),
        "trade_date": _parse_trade_date(parsed.get("trade_date")),
        "trade_time": _parse_trade_time(parsed.get("trade_time")),
        "side": _side(parsed.get("side")),
        "price": str(price) if price is not None else None,
        "quantity": str(quantity) if quantity is not None else None,
        "amount": str(amount) if amount is not None else None,
        "fee": str(fee) if fee is not None else None,
        "tax": str(tax) if tax is not None else None,
        "external_id": parsed.get("external_id"),
        "reason": parsed.get("reason"),
        "source": "IMPORT",
    }
    errors: list[str] = []
    if not normalized["ts_code"]:
        errors.append("missing ts_code")
    if normalized["side"] is None:
        errors.append("invalid side")
    for field, value in (("price", price), ("quantity", quantity), ("fee", fee), ("tax", tax)):
        if value is None:
            errors.append(f"invalid {field}")
    if parsed.get("amount") not in (None, "") and amount is None:
        errors.append("invalid amount")
    if price is not None and price <= 0:
        errors.append("price must be positive")
    if quantity is not None and quantity <= 0:
        errors.append("quantity must be positive")
    for field, value in (("amount", amount), ("fee", fee), ("tax", tax)):
        if value is not None and value < 0:
            errors.append(f"{field} must be non-negative")
    try:
        parsed_date = datetime.strptime(str(normalized["trade_date"]), "%Y-%m-%d").date()
        if parsed_date > (as_of_date or shanghai_business_date()):
            errors.append("future trade_date")
    except ValueError:
        errors.append("invalid trade_date")
    return normalized, "; ".join(errors) if errors else None


def _existing_batch(session: Any, *, account_id: int, file_hash: str) -> dict[str, Any] | None:
    row = session.execute(
        # tenant-ok: caller runs assert_account_owned before account_id-scoped import lookup.
        text(
            """
            SELECT * FROM account_import_batches
            WHERE account_id = :account_id AND file_hash = :file_hash
            ORDER BY id DESC LIMIT 1
            """
        ),
        {"account_id": account_id, "file_hash": file_hash},
    ).mappings().one_or_none()
    return dict(row) if row else None


def _rows_for_batch(session: Any, batch_id: int) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            """
            SELECT * FROM account_import_rows
            WHERE batch_id = :batch_id
            ORDER BY row_number
            """
        ),
        {"batch_id": batch_id},
    ).mappings().all()
    return [dict(row) for row in rows]


def _active_trade_ids_by_fingerprint(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    fingerprints: Iterable[str],
) -> dict[str, int]:
    unique = list(dict.fromkeys(str(value) for value in fingerprints if value))
    if not unique:
        return {}
    rows = session.execute(
        text(
            """
            SELECT trade_fingerprint, id
            FROM account_trades
            WHERE user_id = :user_id
              AND account_id = :account_id
              AND trade_fingerprint = ANY(CAST(:fingerprints AS varchar[]))
              AND status = 'ACTIVE'
            """
        ),
        {
            "user_id": user_id,
            "account_id": account_id,
            "fingerprints": unique,
        },
    ).mappings().all()
    return {
        str(row["trade_fingerprint"]): int(row["id"])
        for row in rows
        if row.get("trade_fingerprint") is not None
    }


def _insert_import_rows_bulk(
    session: Any,
    *,
    batch_id: int,
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not rows:
        return []
    inserted = session.execute(
        text(
            """
            INSERT INTO account_import_rows (
                batch_id, row_number, status, fingerprint, raw_data,
                normalized_data, error_message, trade_id
            )
            SELECT
                :batch_id, item.row_number, item.status, item.fingerprint,
                item.raw_data, item.normalized_data, item.error_message,
                item.trade_id
            FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS item(
                row_number integer,
                status text,
                fingerprint text,
                raw_data jsonb,
                normalized_data jsonb,
                error_message text,
                trade_id bigint
            )
            RETURNING *
            """
        ),
        {"batch_id": batch_id, "rows": _json(rows)},
    ).mappings().all()
    return sorted((dict(row) for row in inserted), key=lambda row: int(row["row_number"]))


def _normalized_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _insert_import_trade(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    batch_id: int,
    normalized: dict[str, Any],
    fingerprint: str,
) -> dict[str, Any]:
    values = _import_trade_values(normalized)
    # ST-1 compatibility entry remains the canonical single-row writer. The
    # confirm path below uses the set-based equivalent for bounded SQL count.
    return insert_account_trade(
        session,
        user_id=user_id,
        account_id=account_id,
        values=values,
        source=normalized.get("source") or "IMPORT",
        fingerprint=fingerprint,
        import_batch_id=batch_id,
    )


def _import_trade_values(normalized: dict[str, Any]) -> dict[str, Any]:
    side = _side(normalized.get("side"))
    price = _decimal(normalized.get("price"))
    quantity = _decimal(normalized.get("quantity"))
    if side is None or price is None or quantity is None:
        raise ValueError("import row is not ready")
    amount_value = normalized.get("amount")
    amount = (
        price * quantity
        if amount_value in (None, "")
        else _decimal(amount_value)
    )
    if amount is None:
        raise ValueError("import row is not ready")
    return {
        "ts_code": normalized.get("ts_code"),
        "stock_name": normalized.get("stock_name"),
        "trade_date": normalized.get("trade_date"),
        "trade_time": normalized.get("trade_time"),
        "side": side,
        "price": price,
        "quantity": quantity,
        "amount": amount,
        "fee": _decimal(normalized.get("fee")),
        "tax": _decimal(normalized.get("tax")),
        "external_id": normalized.get("external_id"),
        "reason": normalized.get("reason"),
    }


def _insert_import_trades_bulk(
    session: Any,
    *,
    user_id: int,
    account_id: int,
    batch_id: int,
    candidates: list[tuple[str, dict[str, Any]]],
) -> dict[str, int]:
    if not candidates:
        return {}
    payload: list[dict[str, Any]] = []
    for fingerprint, normalized in candidates:
        values = _import_trade_values(normalized)
        payload.append(
            {
                **values,
                "price": str(values["price"]),
                "quantity": str(values["quantity"]),
                "amount": str(values["amount"]),
                "fee": str(values["fee"]),
                "tax": str(values["tax"]),
                "source": normalized.get("source") or "IMPORT",
                "trade_fingerprint": fingerprint,
            }
        )
    rows = insert_account_trades_bulk(
        session,
        user_id=user_id,
        account_id=account_id,
        import_batch_id=batch_id,
        rows=payload,
    )
    return {
        str(row["trade_fingerprint"]): int(row["id"])
        for row in rows
        if row.get("trade_fingerprint") is not None
    }


def _update_import_rows_bulk(
    session: Any,
    *,
    batch_id: int,
    updates: list[dict[str, Any]],
) -> None:
    if not updates:
        return
    session.execute(
        text(
            """
            UPDATE account_import_rows AS target
            SET status = item.status,
                trade_id = item.trade_id,
                error_message = item.error_message
            FROM jsonb_to_recordset(CAST(:updates AS jsonb)) AS item(
                id bigint,
                status text,
                trade_id bigint,
                error_message text
            )
            WHERE target.id = item.id
              AND target.batch_id = :batch_id
            """
        ),
        {"batch_id": batch_id, "updates": _json(updates)},
    )


def create_account_import_preview(
    *,
    user_id: int,
    account_id: int,
    file_path: str,
    source_type: str | None = None,
    broker_template: str = "STANDARD",
    column_mapping: dict[str, str] | None = None,
) -> dict[str, Any]:
    template = broker_template.strip().upper() or "STANDARD"
    if template not in SUPPORTED_TEMPLATES:
        raise ValueError("unsupported broker_template")

    resolved = resolve_account_import_path(
        user_id,
        file_path,
        allow_absolute=True,
    )
    file_hash = _file_hash(resolved, broker_template=template, column_mapping=column_mapping)
    raw_rows = _parse_raw_rows(resolved, source_type)
    as_of_date = shanghai_business_date()

    with session_scope() as session:
        owned_account_in_session(
            session,
            user_id=user_id,
            account_id=account_id,
            for_update=True,
        )
        batch = session.execute(
            text(
                """
                INSERT INTO account_import_batches (
                    user_id, account_id, broker_template, file_name, file_hash,
                    status, total_rows, new_rows, duplicate_rows, conflict_rows, invalid_rows
                )
                VALUES (
                    :user_id, :account_id, :broker_template, :file_name, :file_hash,
                    'PREVIEW', :total_rows, 0, 0, 0, 0
                )
                ON CONFLICT (account_id, file_hash) DO NOTHING
                RETURNING *
                """
            ),
            {
                "user_id": user_id,
                "account_id": account_id,
                "broker_template": template,
                "file_name": resolved.name,
                "file_hash": file_hash,
                "total_rows": len(raw_rows),
            },
        ).mappings().one_or_none()
        if batch is None:
            existing = _existing_batch(session, account_id=account_id, file_hash=file_hash)
            if existing is None:
                raise RuntimeError("import batch conflict could not be resolved")
            return {
                "batch": existing,
                "rows": _rows_for_batch(session, int(existing["id"])),
                "deduped": True,
            }

        prepared: list[dict[str, Any]] = []
        for index, raw in enumerate(raw_rows, start=1):
            parsed = _canonicalize_row(raw, template=template, column_mapping=column_mapping)
            normalized, error = _normalize(parsed, as_of_date=as_of_date)
            fingerprint = _fingerprint(user_id, account_id, normalized)
            prepared.append(
                {
                    "row_number": index,
                    "fingerprint": fingerprint,
                    "raw_data": {
                        "source": raw,
                        "canonical": parsed,
                        "column_mapping": column_mapping or {},
                    },
                    "normalized_data": normalized,
                    "validation_error": error,
                }
            )
        existing_trade_ids = _active_trade_ids_by_fingerprint(
            session,
            user_id=user_id,
            account_id=account_id,
            fingerprints=(
                str(row["fingerprint"])
                for row in prepared
                if row["validation_error"] is None
            ),
        )
        counters = {"READY": 0, "DUPLICATE": 0, "INVALID": 0}
        insert_rows: list[dict[str, Any]] = []
        for row in prepared:
            fingerprint = str(row["fingerprint"])
            error = row.pop("validation_error")
            duplicate_id = existing_trade_ids.get(fingerprint)
            status = "INVALID" if error else "DUPLICATE" if duplicate_id is not None else "READY"
            if status == "DUPLICATE":
                error = "duplicate trade"
            counters[status] += 1
            insert_rows.append(
                {
                    **row,
                    "status": status,
                    "error_message": error,
                    "trade_id": duplicate_id,
                }
            )
        rows = _insert_import_rows_bulk(
            session,
            batch_id=int(batch["id"]),
            rows=insert_rows,
        )

        # tenant-ok: batch id is created after the owned account row is locked.
        updated_batch = session.execute(
            text(
                """
                UPDATE account_import_batches
                SET new_rows = :new_rows,
                    duplicate_rows = :duplicate_rows,
                    invalid_rows = :invalid_rows,
                    updated_at = now()
                WHERE id = :batch_id
                RETURNING *
                """
            ),
            {
                "batch_id": int(batch["id"]),
                "new_rows": counters["READY"],
                "duplicate_rows": counters["DUPLICATE"],
                "invalid_rows": counters["INVALID"],
            },
        ).mappings().one()
        return {"batch": dict(updated_batch), "rows": rows, "deduped": False}


def list_account_import_batches(user_id: int, account_id: int | None = None) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"user_id": user_id}
    clause = ""
    with session_scope() as session:
        if account_id is not None:
            owned_account_in_session(session, user_id=user_id, account_id=account_id)
            params["account_id"] = account_id
            clause = "AND account_id = :account_id"
        rows = session.execute(
            text(
                f"""
                SELECT * FROM account_import_batches
                WHERE user_id = :user_id {clause}
                ORDER BY id DESC
                """
            ),
            params,
        ).mappings().all()
    return [dict(row) for row in rows]


def list_account_import_rows(user_id: int, batch_id: int) -> list[dict[str, Any]]:
    with session_scope() as session:
        batch = session.execute(
            text(
                """
                SELECT * FROM account_import_batches
                WHERE id = :batch_id AND user_id = :user_id
                """
            ),
            {"batch_id": batch_id, "user_id": user_id},
        ).mappings().one_or_none()
        if batch is None:
            raise LookupError("import batch not found")
        return _rows_for_batch(session, batch_id)


def confirm_account_import_batch(user_id: int, batch_id: int) -> dict[str, Any]:
    confirmed = 0
    errors: list[dict[str, Any]] = []
    with session_scope() as session:
        batch = session.execute(
            text(
                """
                SELECT * FROM account_import_batches
                WHERE id = :batch_id AND user_id = :user_id
                FOR UPDATE
                """
            ),
            {"batch_id": batch_id, "user_id": user_id},
        ).mappings().one_or_none()
        if batch is None:
            raise LookupError("import batch not found")
        account_id = int(batch["account_id"])
        owned_account_in_session(
            session,
            user_id=user_id,
            account_id=account_id,
            for_update=True,
        )
        if str(batch["status"]) == "REVERTED":
            raise ValueError("reverted import batch cannot be confirmed again")
        if str(batch["status"]) in {"CONFIRMED", "PARTIAL_CONFIRMED"}:
            existing_rows = _rows_for_batch(session, batch_id)
            return {
                "batch": dict(batch),
                "rows": existing_rows,
                "confirmed": sum(row.get("status") == "CONFIRMED" for row in existing_rows),
                "errors": _public_errors(existing_rows),
                "recalculation": None,
            }
        rows = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT * FROM account_import_rows
                    WHERE batch_id = :batch_id AND status = 'READY'
                    ORDER BY row_number
                    FOR UPDATE
                    """
                ),
                {"batch_id": batch_id},
            ).mappings().all()
        ]
        candidates_by_fingerprint: dict[str, dict[str, Any]] = {}
        normalized_by_row: dict[int, tuple[str, dict[str, Any]]] = {}
        for row in rows:
            normalized = _normalized_dict(row.get("normalized_data"))
            fingerprint = str(row.get("fingerprint") or _fingerprint(user_id, account_id, normalized))
            normalized_by_row[int(row["id"])] = (fingerprint, normalized)
            candidates_by_fingerprint.setdefault(fingerprint, row)

        inserted_trade_ids = _insert_import_trades_bulk(
            session,
            user_id=user_id,
            account_id=account_id,
            batch_id=batch_id,
            candidates=[
                (fingerprint, normalized_by_row[int(row["id"])][1])
                for fingerprint, row in candidates_by_fingerprint.items()
            ],
        )
        active_trade_ids = _active_trade_ids_by_fingerprint(
            session,
            user_id=user_id,
            account_id=account_id,
            fingerprints=candidates_by_fingerprint,
        )
        updates: list[dict[str, Any]] = []
        for row in rows:
            row_id = int(row["id"])
            fingerprint, _normalized = normalized_by_row[row_id]
            trade_id = active_trade_ids.get(fingerprint)
            if trade_id is None:
                raise RuntimeError("confirmed import trade could not be resolved")
            first_row = candidates_by_fingerprint[fingerprint]
            is_confirmed = (
                int(first_row["id"]) == row_id
                and fingerprint in inserted_trade_ids
            )
            updates.append(
                {
                    "id": row_id,
                    "status": "CONFIRMED" if is_confirmed else "DUPLICATE",
                    "trade_id": trade_id,
                    "error_message": None if is_confirmed else "duplicate trade",
                }
            )
            if is_confirmed:
                confirmed += 1
            else:
                errors.append(
                    {
                        "row_id": row_id,
                        "code": "DUPLICATE",
                        "message": "duplicate trade",
                    }
                )
        _update_import_rows_bulk(
            session,
            batch_id=batch_id,
            updates=updates,
        )

        recalculation = recalculate_account_in_session(
            session,
            user_id=user_id,
            account_id=account_id,
        )
        final_status = (
            "CONFIRMED"
            if not errors
            and int(batch["invalid_rows"] or 0) == 0
            and int(batch["duplicate_rows"] or 0) == 0
            and int(batch["conflict_rows"] or 0) == 0
            else "PARTIAL_CONFIRMED"
        )
        final_batch = session.execute(
            text(
                """
                UPDATE account_import_batches
                SET status = :status,
                    duplicate_rows = duplicate_rows + :new_duplicates,
                    new_rows = :confirmed,
                    updated_at = now()
                WHERE id = :batch_id AND user_id = :user_id
                RETURNING *
                """
            ),
            {
                "batch_id": batch_id,
                "user_id": user_id,
                "status": final_status,
                "new_duplicates": len(errors),
                "confirmed": confirmed,
            },
        ).mappings().one()
        final_rows = _rows_for_batch(session, batch_id)
        errors = _public_errors(final_rows)

    # Commit has succeeded before this best-effort derivative runs.
    if confirmed:
        try:
            from src.services.watchlist_stage_service import sync_stages_from_positions

            sync_stages_from_positions(user_id=int(user_id))
        except Exception:  # noqa: BLE001
            logger.warning("stage sync after trade import failed user_id=%s", user_id, exc_info=True)
    return {
        "batch": dict(final_batch),
        "rows": final_rows,
        "confirmed": confirmed,
        "errors": errors,
        "recalculation": recalculation,
    }


def revert_account_import_batch(user_id: int, batch_id: int) -> dict[str, Any]:
    with session_scope() as session:
        batch = session.execute(
            text(
                """
                SELECT * FROM account_import_batches
                WHERE id = :batch_id AND user_id = :user_id
                FOR UPDATE
                """
            ),
            {"batch_id": batch_id, "user_id": user_id},
        ).mappings().one_or_none()
        if batch is None:
            raise LookupError("import batch not found")
        account_id = int(batch["account_id"])
        owned_account_in_session(
            session,
            user_id=user_id,
            account_id=account_id,
            for_update=True,
        )
        if str(batch["status"]) == "REVERTED":
            return {
                "batch": dict(batch),
                "rows": _rows_for_batch(session, batch_id),
                "reverted": 0,
                "recalculation": None,
            }
        if str(batch["status"]) not in {"CONFIRMED", "PARTIAL_CONFIRMED"}:
            raise ValueError("only confirmed import batches can be reverted")
        rows = [
            dict(row)
            for row in session.execute(
                text(
                    """
                    SELECT * FROM account_import_rows
                    WHERE batch_id = :batch_id
                      AND status = 'CONFIRMED'
                      AND trade_id IS NOT NULL
                    ORDER BY row_number
                    FOR UPDATE
                    """
                ),
                {"batch_id": batch_id},
            ).mappings().all()
        ]
        reverted = 0
        for row in rows:
            hit = revert_import_trade(
                session,
                trade_id=int(row["trade_id"]),
                user_id=user_id,
                account_id=account_id,
                batch_id=batch_id,
            )
            if hit != 1:
                raise RuntimeError("import trade revert conflict")
            reverted += 1
            session.execute(
                text(
                    """
                    UPDATE account_import_rows
                    SET status = 'REVERTED'
                    WHERE id = :row_id AND batch_id = :batch_id
                    """
                ),
                {"row_id": int(row["id"]), "batch_id": batch_id},
            )
        recalculation = recalculate_account_in_session(
            session,
            user_id=user_id,
            account_id=account_id,
        )
        final_batch = session.execute(
            text(
                """
                UPDATE account_import_batches
                SET status = 'REVERTED',
                    reverted_at = now(),
                    updated_at = now()
                WHERE id = :batch_id AND user_id = :user_id
                RETURNING *
                """
            ),
            {"batch_id": batch_id, "user_id": user_id},
        ).mappings().one()
        final_rows = _rows_for_batch(session, batch_id)
    return {
        "batch": dict(final_batch),
        "rows": final_rows,
        "reverted": reverted,
        "recalculation": recalculation,
    }


_PUBLIC_BATCH_FIELDS = (
    "id",
    "account_id",
    "broker_template",
    "status",
    "total_rows",
    "new_rows",
    "duplicate_rows",
    "conflict_rows",
    "invalid_rows",
    "reverted_at",
    "created_at",
    "updated_at",
)
_PUBLIC_NORMALIZED_FIELDS = (
    "ts_code",
    "stock_name",
    "trade_date",
    "trade_time",
    "side",
    "price",
    "quantity",
    "amount",
    "fee",
    "tax",
    "external_id",
    "reason",
)


def project_account_import_batch(row: dict[str, Any]) -> dict[str, Any]:
    return {field: row.get(field) for field in _PUBLIC_BATCH_FIELDS}


def _safe_row_error(row: dict[str, Any]) -> str | None:
    status = str(row.get("status") or "")
    if status == "DUPLICATE":
        return "duplicate trade"
    if status == "CONFLICT":
        return "trade conflict"
    if status != "INVALID":
        return None
    raw = str(row.get("error_message") or "")
    allowed = {
        "missing ts_code",
        "invalid side",
        "invalid price",
        "invalid quantity",
        "invalid amount",
        "invalid fee",
        "invalid tax",
        "price must be positive",
        "quantity must be positive",
        "amount must be non-negative",
        "fee must be non-negative",
        "tax must be non-negative",
        "invalid trade_date",
        "future trade_date",
    }
    parts = [part.strip() for part in raw.split(";") if part.strip()]
    if parts and all(part in allowed for part in parts):
        return "; ".join(parts)
    return "row validation failed"


def project_account_import_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized = _normalized_dict(row.get("normalized_data"))
    return {
        "id": row.get("id"),
        "batch_id": row.get("batch_id"),
        "row_number": row.get("row_number"),
        "status": row.get("status"),
        "normalized_data": {
            field: normalized.get(field)
            for field in _PUBLIC_NORMALIZED_FIELDS
        },
        "error_message": _safe_row_error(row),
        "trade_id": row.get("trade_id"),
        "created_at": row.get("created_at"),
    }


def _public_errors(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "row_id": int(row["id"]),
            "code": str(row.get("status") or "INVALID"),
            "message": _safe_row_error(row) or "row was not confirmed",
        }
        for row in rows
        if str(row.get("status") or "") in {"INVALID", "DUPLICATE", "CONFLICT"}
    ]


def project_account_import_result(result: dict[str, Any]) -> dict[str, Any]:
    projected: dict[str, Any] = {
        "batch": project_account_import_batch(dict(result["batch"])),
        "rows": [project_account_import_row(dict(row)) for row in result.get("rows") or []],
    }
    for field in ("deduped", "confirmed", "reverted", "recalculation"):
        if field in result:
            projected[field] = result[field]
    if "errors" in result:
        projected["errors"] = [
            {
                "row_id": int(item.get("row_id") or 0),
                "code": str(item.get("code") or "INVALID"),
                "message": str(item.get("message") or "row was not confirmed"),
            }
            for item in result.get("errors") or []
        ]
    return projected
