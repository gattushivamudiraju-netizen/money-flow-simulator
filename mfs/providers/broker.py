"""Placeholder for a live broker feed (Zerodha, Upstox, Angel One, Dhan, Fyers...).

To switch from Yahoo to your broker later:
  1. Put your keys in .env (see .env.example). Never commit .env.
  2. Fill in get_bars() below using your broker's SDK: fetch historical
     candles for each symbol and return them through normalize().
  3. Set DATA_PROVIDER=broker in .env and restart the app.

Live tick streaming and market depth (order book imbalance) can be added
on top of this once the broker SDK is installed.
"""
from __future__ import annotations

import pandas as pd

from .. import config
from .base import DataProvider


class BrokerProvider(DataProvider):
    name = "Broker API"

    def __init__(self) -> None:
        self.api_key = config.get("BROKER_API_KEY")
        self.api_secret = config.get("BROKER_API_SECRET")
        self.access_token = config.get("BROKER_ACCESS_TOKEN")

    def get_bars(self, symbols: list[str], interval: str = "5m", period: str = "5d") -> dict[str, pd.DataFrame]:
        if not self.api_key:
            raise RuntimeError("BROKER_API_KEY is not set in .env")
        raise NotImplementedError(
            "Broker data is not wired up yet. Fill in mfs/providers/broker.py with your broker's SDK."
        )
