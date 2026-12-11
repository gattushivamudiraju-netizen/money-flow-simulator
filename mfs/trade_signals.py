"""Buy / sell indications built from the money-flow footprints.

Each rule only looks at bars up to the current one (no look-ahead):

BUY rules                                  SELL rules (mirror)
  Order block retest: price dips into a      Price pokes into a bearish order
  fresh bullish order block and closes       block and closes back below it
  back above it with a green candle          with a red candle
  VWAP reclaim + inflow: close crosses       Close crosses below VWAP while
  above VWAP while session money flow is     session money flow is negative
  positive and volume is above normal        and volume is above normal
  Big buyer print: a big-print bar that      Big-print bar closing near its
  closes near its high, above VWAP           low, below VWAP

When two or more rules agree on the same bar the signal is marked Strong.
A cooldown stops the same side repeating every few bars.

These are indications for study, not trading advice.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .order_blocks import OrderBlock

SIGNAL_COLS = ["time", "idx", "side", "price", "strength", "reasons"]


@dataclass
class SignalConfig:
    min_rvol: float = 1.5        # volume needed for the VWAP rule
    cooldown: int = 5            # bars before the same side can fire again
    use_order_blocks: bool = True
    use_vwap: bool = True
    use_big_prints: bool = True


def generate_signals(ind: pd.DataFrame, blocks: list[OrderBlock] | None = None,
                     cfg: SignalConfig | None = None) -> pd.DataFrame:
    """`ind` must come from signals.add_indicators()."""
    cfg = cfg or SignalConfig()
    n = len(ind)
    if n < 2:
        return pd.DataFrame(columns=SIGNAL_COLS)

    o = ind["open"].to_numpy(float)
    h = ind["high"].to_numpy(float)
    low = ind["low"].to_numpy(float)
    c = ind["close"].to_numpy(float)
    vwap = ind["vwap"].to_numpy(float)
    flow = ind["cum_flow"].to_numpy(float)
    mf = ind["money_flow"].to_numpy(float)
    rvol = ind["rvol"].to_numpy(float)
    big = ind["big_print"].to_numpy(bool)
    dates = np.asarray(ind.index.date)
    times = ind.index

    buy_reasons: list[list[str]] = [[] for _ in range(n)]
    sell_reasons: list[list[str]] = [[] for _ in range(n)]

    # Rule 1: first retest of each order block that holds.
    if cfg.use_order_blocks and blocks:
        for ob in blocks:
            for k in range(ob.confirm_idx + 1, n):
                if ob.invalidated_at is not None and times[k] >= ob.invalidated_at:
                    break
                if ob.kind == "bullish":
                    if low[k] <= ob.top:
                        if c[k] > ob.top and c[k] > o[k]:
                            buy_reasons[k].append("Order block retest")
                        break
                else:
                    if h[k] >= ob.bottom:
                        if c[k] < ob.bottom and c[k] < o[k]:
                            sell_reasons[k].append("Order block retest")
                        break

    for k in range(1, n):
        same_day = dates[k] == dates[k - 1]
        # Rule 2: VWAP cross confirmed by session flow and volume.
        if cfg.use_vwap and same_day and not np.isnan(vwap[k]) and not np.isnan(vwap[k - 1]):
            if c[k - 1] <= vwap[k - 1] and c[k] > vwap[k]:
                if flow[k] > 0 and rvol[k] >= cfg.min_rvol:
                    buy_reasons[k].append("VWAP reclaim + inflow")
            if c[k - 1] >= vwap[k - 1] and c[k] < vwap[k]:
                if flow[k] < 0 and rvol[k] >= cfg.min_rvol:
                    sell_reasons[k].append("VWAP loss + outflow")
        # Rule 3: big print in the direction of the VWAP side.
        if cfg.use_big_prints and big[k] and not np.isnan(vwap[k]):
            if mf[k] > 0 and c[k] > vwap[k]:
                buy_reasons[k].append("Big buyer print")
            elif mf[k] < 0 and c[k] < vwap[k]:
                sell_reasons[k].append("Big seller print")

    rows = []
    last_fire = {"BUY": -10**9, "SELL": -10**9}
    for k in range(n):
        for side, reasons in (("BUY", buy_reasons[k]), ("SELL", sell_reasons[k])):
            if not reasons:
                continue
            # a bar with both sides firing is ambiguous: skip it
            other = sell_reasons[k] if side == "BUY" else buy_reasons[k]
            if other:
                continue
            if k - last_fire[side] < cfg.cooldown:
                continue
            last_fire[side] = k
            rows.append({
                "time": times[k], "idx": k, "side": side, "price": float(c[k]),
                "strength": "Strong" if len(reasons) >= 2 else "Normal",
                "reasons": " + ".join(reasons),
            })
    if not rows:
        return pd.DataFrame(columns=SIGNAL_COLS)
    return pd.DataFrame(rows, columns=SIGNAL_COLS)


def latest_signal(signals: pd.DataFrame, session_date=None) -> dict | None:
    """Most recent signal, optionally only from one session."""
    if signals is None or signals.empty:
        return None
    s = signals
    if session_date is not None:
        s = s[[t.date() == session_date for t in s["time"]]]
        if s.empty:
            return None
    return s.iloc[-1].to_dict()
