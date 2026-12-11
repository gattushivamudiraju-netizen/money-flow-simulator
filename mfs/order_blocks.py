"""Order block detection.

Bullish order block: the last bearish candle before a strong up move that
breaks the recent high (a "displacement"). Its high-low range becomes a
demand zone where big buyers are assumed to have left unfilled orders.
Bearish order block is the mirror image (supply zone).

Status of each block:
  fresh       - price has not come back to the zone yet
  mitigated   - price returned into the zone (retest)
  invalidated - a candle closed through the far side of the zone
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional

import numpy as np
import pandas as pd


@dataclass
class OrderBlock:
    kind: str                 # "bullish" or "bearish"
    idx: int                  # bar index of the order-block candle
    confirm_idx: int          # bar index where the displacement confirmed it
    start: pd.Timestamp
    confirmed: pd.Timestamp
    top: float
    bottom: float
    strength: float           # displacement size in ATRs
    vol_ratio: float          # OB candle volume vs recent median
    mitigated_at: Optional[pd.Timestamp] = None
    invalidated_at: Optional[pd.Timestamp] = None

    @property
    def status(self) -> str:
        if self.invalidated_at is not None:
            return "invalidated"
        if self.mitigated_at is not None:
            return "mitigated"
        return "fresh"


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = df["close"].shift(1)
    tr = pd.concat(
        [df["high"] - df["low"], (df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()],
        axis=1,
    ).max(axis=1)
    return tr.rolling(period, min_periods=1).mean()


def detect_order_blocks(
    df: pd.DataFrame,
    lookback: int = 10,
    max_wait: int = 3,
    displacement: float = 1.0,
    atr_period: int = 14,
) -> list[OrderBlock]:
    n = len(df)
    if n < 3:
        return []
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    v = df["volume"].to_numpy(float)
    a = atr(df, atr_period).to_numpy(float)
    times = df.index
    blocks: list[OrderBlock] = []

    for i in range(1, n - 1):
        w0 = max(0, i - lookback)
        vol_base = np.median(v[max(0, i - 20):i]) if i > 0 else 0.0
        vol_ratio = float(v[i] / vol_base) if vol_base > 0 else 0.0
        if a[i] <= 0:
            continue

        # Bullish: last bearish candle, next candle bullish, then a break of the recent high.
        if c[i] < o[i] and c[i + 1] > o[i + 1]:
            prior_high = h[w0:i + 1].max()
            for j in range(i + 1, min(n, i + 1 + max_wait)):
                if c[j] > prior_high and (c[j] - h[i]) >= displacement * a[i]:
                    blocks.append(OrderBlock("bullish", i, j, times[i], times[j], h[i], low[i],
                                             float((c[j] - h[i]) / a[i]), vol_ratio))
                    break

        # Bearish: last bullish candle, next candle bearish, then a break of the recent low.
        if c[i] > o[i] and c[i + 1] < o[i + 1]:
            prior_low = low[w0:i + 1].min()
            for j in range(i + 1, min(n, i + 1 + max_wait)):
                if c[j] < prior_low and (low[i] - c[j]) >= displacement * a[i]:
                    blocks.append(OrderBlock("bearish", i, j, times[i], times[j], h[i], low[i],
                                             float((low[i] - c[j]) / a[i]), vol_ratio))
                    break

    for ob in blocks:
        for k in range(ob.confirm_idx + 1, n):
            if ob.kind == "bullish":
                if ob.mitigated_at is None and low[k] <= ob.top:
                    ob.mitigated_at = times[k]
                if c[k] < ob.bottom:
                    ob.invalidated_at = times[k]
                    break
            else:
                if ob.mitigated_at is None and h[k] >= ob.bottom:
                    ob.mitigated_at = times[k]
                if c[k] > ob.top:
                    ob.invalidated_at = times[k]
                    break
    return blocks


def blocks_to_frame(blocks: list[OrderBlock]) -> pd.DataFrame:
    cols = ["kind", "status", "start", "confirmed", "top", "bottom", "strength", "vol_ratio",
            "mitigated_at", "invalidated_at"]
    if not blocks:
        return pd.DataFrame(columns=cols)
    rows = []
    for b in blocks:
        d = asdict(b)
        d["status"] = b.status
        rows.append(d)
    return pd.DataFrame(rows)[cols]
