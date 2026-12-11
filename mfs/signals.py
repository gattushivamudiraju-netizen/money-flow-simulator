"""Money-flow signals that hint at large-player activity.

None of these reveal who is trading. They measure footprints:
  money_flow  - rupee turnover weighted by where the bar closed in its range
                (+1 at the high = buying pressure, -1 at the low = selling)
  vwap        - session volume-weighted average price
  rvol        - bar volume / median of recent bars (spikes = unusual size)
  big_print   - bar with rvol >= spike multiple ("big player" footprint)
  score       - composite -100 (distribution) .. +100 (accumulation)
"""
from __future__ import annotations

import numpy as np
import pandas as pd

CRORE = 1e7


def _dates(index: pd.DatetimeIndex) -> np.ndarray:
    return np.asarray(index.date)


def last_session(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    d = _dates(df.index)
    return df[d == d[-1]]


def add_indicators(df: pd.DataFrame, vol_window: int = 20, spike_mult: float = 3.0) -> pd.DataFrame:
    df = df.copy()
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(float)
    rng = (df["high"] - df["low"]).replace(0, np.nan)
    clv = (((df["close"] - df["low"]) - (df["high"] - df["close"])) / rng).fillna(0.0)
    typical = (df["high"] + df["low"] + df["close"]) / 3
    df["turnover"] = typical * df["volume"]
    df["money_flow"] = clv * df["turnover"]

    day = _dates(df.index)
    grouped = df.groupby(day)
    df["cum_flow"] = grouped["money_flow"].cumsum()
    cum_vol = grouped["volume"].cumsum().replace(0, np.nan)
    df["vwap"] = grouped["turnover"].cumsum() / cum_vol

    base = df["volume"].rolling(vol_window, min_periods=5).median().shift(1)
    df["rvol"] = (df["volume"] / base.replace(0, np.nan)).fillna(0.0)
    df["big_print"] = df["rvol"] >= spike_mult

    direction = np.sign(df["close"].diff().fillna(0.0))
    df["obv"] = (direction * df["volume"]).cumsum()
    return df


def session_rvol(ind: pd.DataFrame) -> float:
    """Today's volume vs the average volume of prior sessions over the same number of bars."""
    sess = last_session(ind)
    if sess.empty:
        return 0.0
    n = len(sess)
    day = _dates(ind.index)
    prior = ind[day < day[-1]]
    if prior.empty:
        return 0.0
    same_time = prior.groupby(_dates(prior.index))["volume"].apply(lambda v: v.iloc[:n].sum())
    avg = same_time.mean()
    return float(sess["volume"].sum() / avg) if avg > 0 else 0.0


def _clip(x: float) -> float:
    return float(max(-1.0, min(1.0, x)))


def summarize(symbol: str, ind: pd.DataFrame, sector: str = "") -> dict | None:
    """One row of latest-session stats for the money-flow table."""
    if ind is None or ind.empty:
        return None
    sess = last_session(ind)
    day = _dates(ind.index)
    prev = ind[day < day[-1]]
    last = sess.iloc[-1]
    prev_close = float(prev["close"].iloc[-1]) if len(prev) else float(sess["open"].iloc[0])

    turnover = float(sess["turnover"].sum())
    net = float(sess["money_flow"].sum())
    flow_ratio = net / turnover if turnover > 0 else 0.0

    vwap = float(last["vwap"]) if pd.notna(last["vwap"]) else float(last["close"])
    vwap_pos = (float(last["close"]) / vwap - 1) * 100 if vwap else 0.0

    bp = sess[sess["big_print"]]
    bp_total = float(bp["turnover"].sum())
    bp_net = float(bp["money_flow"].sum())
    bp_bias = bp_net / bp_total if bp_total > 0 else 0.0

    score = 100 * (0.5 * _clip(flow_ratio * 3) + 0.25 * _clip(vwap_pos) + 0.25 * _clip(bp_bias * 2))
    if score >= 30:
        bias = "Accumulation"
    elif score <= -30:
        bias = "Distribution"
    else:
        bias = "Neutral"

    return {
        "symbol": symbol,
        "sector": sector,
        "price": float(last["close"]),
        "change_pct": (float(last["close"]) / prev_close - 1) * 100 if prev_close else 0.0,
        "net_flow_cr": net / CRORE,
        "turnover_cr": turnover / CRORE,
        "flow_ratio": flow_ratio,
        "vwap_pos_pct": vwap_pos,
        "big_prints": int(len(bp)),
        "big_print_flow_cr": bp_net / CRORE,
        "rvol": session_rvol(ind),
        "score": round(score, 1),
        "bias": bias,
        "last_time": sess.index[-1],
    }


def big_prints_feed(indicators: dict[str, pd.DataFrame], limit: int = 50) -> pd.DataFrame:
    """Latest-session big prints across all symbols, newest first."""
    rows = []
    for sym, ind in indicators.items():
        sess = last_session(ind)
        for ts, r in sess[sess["big_print"]].iterrows():
            rows.append(
                {
                    "time": ts,
                    "symbol": sym,
                    "side": "Buy" if r["money_flow"] > 0 else ("Sell" if r["money_flow"] < 0 else "Flat"),
                    "price": float(r["close"]),
                    "volume": int(r["volume"]),
                    "value_cr": float(r["turnover"]) / CRORE,
                    "rvol": float(r["rvol"]),
                }
            )
    if not rows:
        return pd.DataFrame(columns=["time", "symbol", "side", "price", "volume", "value_cr", "rvol"])
    return pd.DataFrame(rows).sort_values("time", ascending=False).head(limit).reset_index(drop=True)
