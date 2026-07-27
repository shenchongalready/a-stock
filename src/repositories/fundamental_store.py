from __future__ import annotations

from datetime import date
from typing import Any

from src.infrastructure.postgres import fetch_all, session_scope
from src.infrastructure.sql_identifiers import require_column, require_columns, require_table
from src.utils.dates import flexible_date_value as _date_value


def _sql(statement: str) -> Any:
    try:
        from sqlalchemy import text
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("PostgreSQL fundamental store requires installing the infra extra") from exc
    return text(statement)


class FundamentalStore:
    _TABLES = {"financial_indicators", "income_statements", "balance_sheets", "cashflow_statements"}

    def upsert_financial_indicators(self, rows: list[dict[str, Any]]) -> int:
        payload = _vintage_payload(rows)
        if not payload:
            return 0
        with session_scope() as session:
            session.execute(
                _sql(
                    """
                    INSERT INTO financial_indicators (
                        ts_code, end_date, ann_date, report_type, update_flag, roe, grossprofit_margin,
                        netprofit_margin, debt_to_assets, current_ratio, quick_ratio,
                        eps, bps, ocfps, updated_at
                    )
                    VALUES (
                        :ts_code, :end_date, :ann_date, :report_type, :update_flag, :roe,
                        :grossprofit_margin, :netprofit_margin, :debt_to_assets,
                        :current_ratio, :quick_ratio, :eps, :bps, :ocfps, now()
                    )
                    ON CONFLICT (ts_code, end_date, ann_date, report_type) DO UPDATE SET
                        update_flag = EXCLUDED.update_flag,
                        roe = EXCLUDED.roe,
                        grossprofit_margin = EXCLUDED.grossprofit_margin,
                        netprofit_margin = EXCLUDED.netprofit_margin,
                        debt_to_assets = EXCLUDED.debt_to_assets,
                        current_ratio = EXCLUDED.current_ratio,
                        quick_ratio = EXCLUDED.quick_ratio,
                        eps = EXCLUDED.eps,
                        bps = EXCLUDED.bps,
                        ocfps = EXCLUDED.ocfps,
                        updated_at = now()
                    """
                ),
                payload,
            )
        return len(payload)

    def upsert_income_statements(self, rows: list[dict[str, Any]]) -> int:
        return self._upsert_statement(
            table="income_statements",
            value_columns=[
                "total_revenue",
                "revenue",
                "oper_cost",
                "operate_profit",
                "total_profit",
                "n_income",
                "n_income_attr_p",
                "sell_exp",
                "admin_exp",
            ],
            rows=rows,
        )

    def upsert_balance_sheets(self, rows: list[dict[str, Any]]) -> int:
        return self._upsert_statement(
            table="balance_sheets",
            value_columns=[
                "total_assets",
                "total_liab",
                "total_hldr_eqy_inc_min_int",
                "money_cap",
                "accounts_receiv",
                "inventories",
                "total_cur_assets",
                "total_cur_liab",
                "undistr_porfit",
                "surplus_rese",
                "fix_assets",
            ],
            rows=rows,
        )

    def upsert_cashflow_statements(self, rows: list[dict[str, Any]]) -> int:
        return self._upsert_statement(
            table="cashflow_statements",
            value_columns=[
                "n_cashflow_act",
                "n_cashflow_inv_act",
                "n_cash_flows_fnc_act",
                "c_fr_sale_sg",
                "free_cashflow",
                "depr_fa_coga_dpba",
            ],
            rows=rows,
        )

    def _upsert_statement(self, *, table: str, value_columns: list[str], rows: list[dict[str, Any]]) -> int:
        if table not in {"income_statements", "balance_sheets", "cashflow_statements"}:
            raise ValueError(f"unsupported fundamental table: {table}")
        table = require_table(table, allowed=self._TABLES)
        value_columns = require_columns(
            table,
            value_columns,
            allowed={
                "total_revenue",
                "revenue",
                "oper_cost",
                "operate_profit",
                "total_profit",
                "n_income",
                "n_income_attr_p",
                "sell_exp",
                "admin_exp",
                "total_assets",
                "total_liab",
                "total_hldr_eqy_inc_min_int",
                "money_cap",
                "accounts_receiv",
                "inventories",
                "total_cur_assets",
                "total_cur_liab",
                "undistr_porfit",
                "surplus_rese",
                "fix_assets",
                "n_cashflow_act",
                "n_cashflow_inv_act",
                "n_cash_flows_fnc_act",
                "c_fr_sale_sg",
                "free_cashflow",
                "depr_fa_coga_dpba",
            },
        )
        payload = _vintage_payload(rows, value_columns=value_columns)
        if not payload:
            return 0
        columns = ["ts_code", "end_date", "ann_date", "report_type", "update_flag", *value_columns]
        insert_columns = ", ".join([*columns, "updated_at"])
        values = ", ".join([f":{column}" for column in columns] + ["now()"])
        # 财报 value 列用 COALESCE 保值:legacy/gap 路径的 None 不覆盖 VIP 已填满的值(财报字段不会合法地改回 NULL)。
        # update_flag 仍 EXCLUDED(在 _vintage_payload 已 coerce 为非 NULL 字符串、COALESCE 对其为 no-op)。
        updates = ", ".join(
            ["update_flag = EXCLUDED.update_flag"]
            + [f"{column} = COALESCE(EXCLUDED.{column}, {table}.{column})" for column in value_columns]
            + ["updated_at = now()"]
        )
        statement = f"""
            INSERT INTO {table} ({insert_columns})
            VALUES ({values})
            ON CONFLICT (ts_code, end_date, ann_date, report_type) DO UPDATE SET {updates}
        """
        with session_scope() as session:
            session.execute(_sql(statement), payload)
        return len(payload)

    def list_financial_indicators(
        self,
        *,
        ts_code: str,
        limit: int = 12,
        as_of_date: date | str | None = None,
    ) -> list[dict[str, Any]]:
        return self._list_rows("financial_indicators", ts_code=ts_code, limit=limit, as_of_date=as_of_date)

    def list_income_statements(
        self,
        *,
        ts_code: str,
        limit: int = 12,
        as_of_date: date | str | None = None,
    ) -> list[dict[str, Any]]:
        return self._list_rows("income_statements", ts_code=ts_code, limit=limit, as_of_date=as_of_date)

    def list_balance_sheets(
        self,
        *,
        ts_code: str,
        limit: int = 12,
        as_of_date: date | str | None = None,
    ) -> list[dict[str, Any]]:
        return self._list_rows("balance_sheets", ts_code=ts_code, limit=limit, as_of_date=as_of_date)

    def list_cashflow_statements(
        self,
        *,
        ts_code: str,
        limit: int = 12,
        as_of_date: date | str | None = None,
    ) -> list[dict[str, Any]]:
        return self._list_rows("cashflow_statements", ts_code=ts_code, limit=limit, as_of_date=as_of_date)

    def latest_date(self, *, table: str, ts_code: str, date_col: str = "end_date") -> date | None:
        if table not in self._TABLES:
            raise ValueError(f"unsupported fundamental table: {table}")
        if date_col != "end_date":
            raise ValueError(f"unsupported fundamental date column: {date_col}")
        table = require_table(table, allowed=self._TABLES)
        date_col = require_column(table, date_col)
        with session_scope() as session:
            value = session.execute(
                _sql(f"SELECT MAX({date_col}) FROM {table} WHERE ts_code = :ts_code"),
                {"ts_code": ts_code.upper()},
            ).scalar_one_or_none()
        return _date_value(value)

    def _list_rows(
        self,
        table: str,
        *,
        ts_code: str,
        limit: int = 12,
        as_of_date: date | str | None = None,
    ) -> list[dict[str, Any]]:
        if table not in self._TABLES:
            raise ValueError(f"unsupported fundamental table: {table}")
        table = require_table(table, allowed=self._TABLES)
        as_of = _date_value(as_of_date)
        where_as_of = "AND ann_date <= :as_of_date" if as_of is not None else ""
        order_by = (
            "end_date DESC, ann_date DESC, COALESCE(update_flag, '') DESC, COALESCE(report_type, '') DESC"
            if as_of is not None
            else "end_date DESC, COALESCE(update_flag, '') DESC, ann_date DESC, COALESCE(report_type, '') DESC"
        )
        params: dict[str, Any] = {"ts_code": ts_code.upper(), "limit": int(limit)}
        if as_of is not None:
            params["as_of_date"] = as_of
        return fetch_all(
            f"""
            WITH vintage AS (
                SELECT DISTINCT ON (end_date) *
                FROM {table}
                WHERE ts_code = :ts_code
                  AND ann_date IS NOT NULL
                  {where_as_of}
                ORDER BY {order_by}
            )
            SELECT *
            FROM vintage
            ORDER BY end_date DESC
            LIMIT :limit
            """,
            params,
        )


def _vintage_payload(rows: list[dict[str, Any]], *, value_columns: list[str] | None = None) -> list[dict[str, Any]]:
    # value_columns 给出时,为缺失键补 None(降级为写 NULL)——防 builder 漏跟新列时 `:col` 缺绑定崩;
    # 配合 _upsert_statement 的 COALESCE 保值,None 不会覆盖已填值。
    defaults = {column: None for column in value_columns} if value_columns else {}
    payload: list[dict[str, Any]] = []
    for row in rows:
        code = str(row.get("ts_code") or "").strip().upper()
        end_date = _date_value(row.get("end_date"))
        ann_date = _date_value(row.get("ann_date"))
        if not code or end_date is None or ann_date is None:
            continue
        payload.append(
            {
                **defaults,
                **row,
                "ts_code": code,
                "end_date": end_date,
                "ann_date": ann_date,
                "report_type": str(row.get("report_type") or ""),
                "update_flag": str(row.get("update_flag") or ""),
            }
        )
    return payload
