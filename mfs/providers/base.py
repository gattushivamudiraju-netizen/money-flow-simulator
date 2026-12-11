"""Common interface for market data sources.

Every provider returns {symbol: DataFrame} with lowercase columns
open, high, low, close, volume and a tz-aware Asia/Kolkata index.
Swap Yahoo for a broker API by writing another class with the same method.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd

OHLCV = ["open", "high", "low", "close", "volume"]
IST = "Asia/Kolkata"


class DataProvider(ABC):
    name = "base"

    @abstractmethod
    def get_bars(self, symbols: list[str], interval: str = "5m", period: str = "5d") -> dict[str, pd.DataFrame]:
        """Return OHLCV bars for each symbol."""


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Lowercase columns, drop empty rows, convert the index to IST."""
    df = df.rename(columns=lambda c: str(c).lower())
    df = df[[c for c in OHLCV if c in df.columns]].copy()
    df = df.dropna(subset=["open", "high", "low", "close"])
    if "volume" not in df.columns:
        df["volume"] = 0.0
    df["volume"] = df["volume"].fillna(0).astype(float)
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    df.index = idx.tz_convert(IST)
    df = df[~df.index.duplicated(keep="last")]
    return df.sort_index()
