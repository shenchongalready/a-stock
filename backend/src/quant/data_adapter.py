from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import pandas as pd

from src.utils.market_units import amount_to_yuan, vol_to_shares


PANEL_FIELDS = {
    "open",
    "high",
    "low",
    "close",
    "volume",
    "amount",
    "pre_close",
    "pct_chg",
    "vwap",
    "returns",
    "turnover_rate",
    "pe_ttm",
    "pb",
    "ps_ttm",
    "vwap_adjustment_ratio",
}


def market_rows_to_panel(rows: Iterable[dict[str, Any]] | pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Convert OHLCV rows to a `{field: DataFrame(index=date, columns=ts_code)}` panel.

    Pure adapter: no database access, no project service imports.
    """
    frame = rows.copy() if isinstance(rows, pd.DataFrame) else pd.DataFrame(list(rows))
    if frame.empty:
        return {field: pd.DataFrame() for field in sorted(PANEL_FIELDS)}
    if "ts_code" not in frame.columns or "trade_date" not in frame.columns:
        raise ValueError("rows must include ts_code and trade_date")

    frame = frame.copy()
    frame["ts_code"] = frame["ts_code"].astype(str).str.upper()
    frame["trade_date"] = pd.to_datetime(frame["trade_date"]).dt.date
    rename = {"vol": "volume", "adj_close": "close_adj"}
    frame = frame.rename(columns={key: value for key, value in rename.items() if key in frame.columns})
    if "volume" not in frame.columns and "vol" in frame.columns:
        frame["volume"] = frame["vol"]
    if "amount" in frame.columns and "volume" in frame.columns and "vwap" not in frame.columns:
        amount_yuan = amount_to_yuan(pd.to_numeric(frame["amount"], errors="coerce"), market="equity_cn")
        volume_shares = vol_to_shares(pd.to_numeric(frame["volume"], errors="coerce"), market="equity_cn")
        frame["vwap"] = amount_yuan / volume_shares.mask(volume_shares <= 0)

    panel: dict[str, pd.DataFrame] = {}
    for field in sorted(PANEL_FIELDS - {"returns"}):
        if field not in frame.columns:
            panel[field] = pd.DataFrame()
            continue
        panel[field] = _pivot(frame, field)
    close = panel.get("close", pd.DataFrame())
    # 口径=**简单**日收益(pct_change)。保留为 panel 契约便利字段(test_vibe_fusion_a2_factors 钉住);
    # 当前 factor_zoo/backtest 均不消费它(各自 close/pct_chg + forward_return 现算),Alpha101 因子本地重算。
    panel["returns"] = close.pct_change() if not close.empty else pd.DataFrame()
    return panel


def forward_return(close: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """h 日**前瞻简单收益** ``close[t+h]/close[t] - 1``——因子 IC 的标签口径。

    口径=**简单**(非对数),与回测 equity P&L 一致。IC 的 ``rank_ic`` 对口径**不变**
    (log 是 simple 的单调变换、保序),``ic``(Pearson)仅二阶敏感且链内自洽——
    **勿**与风险模型对数收益(``daily_returns.ret``)跨口径对比。horizon 预处理(钳制等)留调用方。
    """
    return close.shift(-int(horizon)) / close - 1.0


def panel_to_snapshot_rows(
    factor_values: pd.DataFrame,
    *,
    factor_name: str,
    source: str,
    metadata: dict[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if factor_values.empty:
        return rows
    stacked = factor_values.stack().dropna()
    for (factor_date, ts_code), value in stacked.items():
        rows.append(
            {
                "ts_code": str(ts_code).upper(),
                "factor_date": factor_date,
                "factor_name": factor_name,
                "factor_value": float(value),
                "source": source,
                "metadata": metadata,
            }
        )
    return rows


def _pivot(frame: pd.DataFrame, field: str) -> pd.DataFrame:
    values = frame[["trade_date", "ts_code", field]].copy()
    values[field] = pd.to_numeric(values[field], errors="coerce")
    pivoted = values.pivot_table(index="trade_date", columns="ts_code", values=field, aggfunc="last").sort_index()
    pivoted.index.name = "date"
    return pivoted
