from __future__ import annotations

from .base import DataProvider, normalize

# Yahoo limits how far back intraday bars go.
_MAX_DAYS = {"1m": 7, "2m": 59, "5m": 59, "15m": 59, "30m": 59, "60m": 729, "1h": 729}
_PERIOD_DAYS = {"1d": 1, "5d": 5, "7d": 7, "1mo": 30, "3mo": 90, "6mo": 180, "1y": 365}


def clamp_period(interval: str, period: str) -> str:
    """Shorten the period if Yahoo would refuse it for this interval."""
    limit = _MAX_DAYS.get(interval)
    days = _PERIOD_DAYS.get(period)
    if limit is None or days is None or days <= limit:
        return period
    return f"{limit}d"


def get_provider(name: str = "yahoo") -> DataProvider:
    name = (name or "yahoo").strip().lower()
    if name == "broker":
        from .broker import BrokerProvider

        return BrokerProvider()
    from .yahoo import YahooProvider

    return YahooProvider()


__all__ = ["DataProvider", "normalize", "clamp_period", "get_provider"]
