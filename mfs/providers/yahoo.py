"""Yahoo Finance data via yfinance (free, no key; NSE quotes may be delayed)."""
from __future__ import annotations

import pandas as pd

from ..universe import to_yahoo
from .base import DataProvider, normalize


class YahooProvider(DataProvider):
    name = "Yahoo Finance"

    def get_bars(self, symbols: list[str], interval: str = "5m", period: str = "5d") -> dict[str, pd.DataFrame]:
        import yfinance as yf

        if not symbols:
            return {}
        tickers = [to_yahoo(s) for s in symbols]
        raw = yf.download(
            tickers=tickers,
            period=period,
            interval=interval,
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
        out: dict[str, pd.DataFrame] = {}
        if raw is None or raw.empty:
            return out
        multi = isinstance(raw.columns, pd.MultiIndex)
        level0 = set(raw.columns.get_level_values(0)) if multi else set()
        for sym, tic in zip(symbols, tickers):
            try:
                if multi:
                    if tic not in level0:
                        continue
                    df = raw[tic]
                else:
                    df = raw
                df = normalize(df)
                if not df.empty:
                    out[sym] = df
            except Exception:  # one bad ticker should not break the rest
                continue
        return out
