from __future__ import annotations

from datetime import date
from typing import Any


_RESERVED_MESSAGE = (
    "ClickHouse adapter is reserved for future OLAP workloads; "
    "runtime reads and writes still use PostgreSQL/TimescaleDB."
)


class ClickHouseHistoricalStore:
    """Reserved adapter boundary for future historical OLAP reads."""

    backend = "clickhouse"
    reads_enabled = False
    writes_enabled = False

    def __init__(self, dsn: str = "") -> None:
        self.dsn = dsn

    def quote_table(self) -> str:
        return "daily_quotes"

    def count_quotes(
        self,
        *,
        ts_code: str | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> int:
        raise NotImplementedError(_RESERVED_MESSAGE)

    def status(self) -> dict[str, Any]:
        return _adapter_status(self.dsn, role="historical_store")


class ClickHouseAnalyticsStore:
    """Reserved adapter boundary for future factor/event OLAP reads."""

    backend = "clickhouse"
    reads_enabled = False
    writes_enabled = False

    def __init__(self, dsn: str = "") -> None:
        self.dsn = dsn

    def factor_table(self) -> str:
        return "factor_snapshots"

    def event_return_table(self) -> str:
        return "event_returns"

    def status(self) -> dict[str, Any]:
        return _adapter_status(self.dsn, role="analytics_store")


def _adapter_status(dsn: str, *, role: str) -> dict[str, Any]:
    configured = bool((dsn or "").strip())
    return {
        "backend": "clickhouse",
        "role": role,
        "status": "configured_reserved" if configured else "reserved",
        "configured": configured,
        "reads_enabled": False,
        "writes_enabled": False,
        "dsn_configured": configured,
        "activation_gate": "100-300GB+ analytical facts or TimescaleDB bottleneck after optimization",
        "note": _RESERVED_MESSAGE,
    }


def clickhouse_adapter_status(dsn: str = "") -> dict[str, Any]:
    return {
        "backend": "clickhouse",
        "status": "configured_reserved" if (dsn or "").strip() else "reserved",
        "configured": bool((dsn or "").strip()),
        "reads_enabled": False,
        "writes_enabled": False,
        "historical_store": ClickHouseHistoricalStore(dsn).status(),
        "analytics_store": ClickHouseAnalyticsStore(dsn).status(),
    }
