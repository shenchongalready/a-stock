from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol


@dataclass(frozen=True)
class MigrationContract:
    source_table: str
    target_table: str | None
    target_store: str
    category: str
    action: str
    migration_phase: str = "DB-002C"
    authority: str = "legacy_source"
    write_mode: str = "shadow_readonly"
    schema_version: int = 1
    notes: dict[str, Any] = field(default_factory=dict)


class RelationalRepository(Protocol):
    def table_exists(self, table_name: str) -> bool:
        ...

    def row_count(self, table_name: str) -> int | None:
        ...


class HistoricalStore(Protocol):
    def quote_table(self) -> str:
        ...

    def count_quotes(self, *, ts_code: str | None = None, start: date | None = None, end: date | None = None) -> int:
        ...


class AnalyticsStore(Protocol):
    def factor_table(self) -> str:
        ...

    def event_return_table(self) -> str:
        ...
