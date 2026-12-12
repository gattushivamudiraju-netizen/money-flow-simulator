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


def get_provider(name: str = "auto") -> DataProvider:
    """Pick the data source.

    auto (default) - Upstox when UPSTOX_ANALYTICS_TOKEN is set (Yahoo fills any gaps), else Yahoo
    upstox         - same as auto, but complain if the token is missing
    yahoo-only     - always Yahoo
    ("yahoo" from older .env files behaves like auto, so adding a token is enough.)
    """
    import os

    from .yahoo import YahooProvider

    name = (name or "auto").strip().lower()
    token = os.environ.get("UPSTOX_ANALYTICS_TOKEN", "").strip()
    if name in ("yahoo-only", "yahoo_only"):
        return YahooProvider()
    if token:
        from .upstox import FallbackProvider, UpstoxProvider

        return FallbackProvider(UpstoxProvider(token), YahooProvider())
    if name in ("upstox", "broker"):
        raise RuntimeError("DATA_PROVIDER=upstox but UPSTOX_ANALYTICS_TOKEN is not set")
    return YahooProvider()


__all__ = ["DataProvider", "normalize", "clamp_period", "get_provider"]
