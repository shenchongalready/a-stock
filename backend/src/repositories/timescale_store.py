from __future__ import annotations

from src.repositories.timescale_analytics_store import TimescaleAnalyticsStore
from src.repositories.timescale_historical_capital_mixin import TimescaleHistoricalCapitalMixin
from src.repositories.timescale_historical_market_mixin import TimescaleHistoricalMarketMixin
from src.repositories.timescale_historical_quote_write_mixin import TimescaleHistoricalQuoteWriteMixin
from src.repositories.timescale_historical_validation_mixin import TimescaleHistoricalValidationMixin


class TimescaleHistoricalStore(
    TimescaleHistoricalMarketMixin,
    TimescaleHistoricalCapitalMixin,
    TimescaleHistoricalValidationMixin,
    TimescaleHistoricalQuoteWriteMixin,
):
    pass


__all__ = ["TimescaleHistoricalStore", "TimescaleAnalyticsStore"]
