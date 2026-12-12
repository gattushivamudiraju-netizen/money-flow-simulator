"""Entry, stop-loss, targets and exit rule for each BUY / SELL signal.

Rules (BUY; SELL is the mirror image):
  Entry    close of the signal candle
  Stop     just below the nearest support:
             - order block retest: below the order block's low
             - otherwise: below the lowest low of the signal candle and the 3 before it
           minus a small ATR buffer. The stop is kept between 0.5 and 3 ATR from entry
           so it is neither too tight nor too wide.
  Targets  T1 = entry + the larger of (1 x risk) and the minimum target (₹, default 5)
           T2 = entry + 2 x that distance                      (risk = entry - stop)
           The stop-loss does not move, so a bigger minimum target means bigger wins that are
           reached less often. Set TARGET_MIN_RS (or the dashboard sidebar) to 0 for plain 1R / 2R.
  Exit     at the stop, at T2, or at the time exit (15:20 IST) if neither is hit.
           After T1 is hit, the plan suggests moving the stop to entry (break-even).

Status (from the candles after the signal, never before it):
  open, T1 hit, T2 hit, stop hit, break-even (after T1), time exit

These are simulation levels for study, not trading advice.
"""
from __future__ import annotations

import os
from datetime import time as dtime

import numpy as np
import pandas as pd

from .order_blocks import OrderBlock, atr

TIME_EXIT = dtime(15, 20)


def _env_min_target() -> float:
    try:
        return max(0.0, float(os.environ.get("TARGET_MIN_RS", "5")))
    except ValueError:
        return 5.0


MIN_TARGET_RS = _env_min_target()      # smallest T1 distance in rupees; the dashboard may change it
PLAN_COLS = ["entry", "stop", "target1", "target2", "risk_pct", "status", "exit_price", "exit_time", "result_r"]


def _swing(low: np.ndarray, high: np.ndarray, k: int, side: str, lookback: int = 3) -> float:
    lo = max(0, k - lookback)
    return float(low[lo:k + 1].min()) if side == "BUY" else float(high[lo:k + 1].max())


def _ob_level(blocks: list[OrderBlock], times, k: int, side: str) -> float | None:
    """Far edge of the order block that this candle retested, if any."""
    kind = "bullish" if side == "BUY" else "bearish"
    t = times[k]
    for b in blocks or []:
        if b.kind == kind and b.confirm_idx < k and b.mitigated_at is not None and b.mitigated_at == t:
            return b.bottom if side == "BUY" else b.top
    return None


def plan_for(ind: pd.DataFrame, k: int, side: str, blocks: list[OrderBlock] | None = None,
             buffer_atr: float = 0.1, min_atr: float = 0.5, max_atr: float = 3.0,
             min_target: float | None = None) -> dict:
    """Trade plan for a signal on bar k (index position in ind)."""
    o, h, low, c = (ind[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    a = atr(ind).to_numpy(float)
    times = ind.index
    entry = float(c[k])
    unit = float(a[k]) if a[k] > 0 else max(entry * 0.002, 0.01)

    base = _ob_level(blocks, times, k, side)
    if base is None:
        base = _swing(low, h, k, side)
    stop = base - buffer_atr * unit if side == "BUY" else base + buffer_atr * unit
    risk = entry - stop if side == "BUY" else stop - entry
    risk = min(max(risk, min_atr * unit), max_atr * unit)
    stop = entry - risk if side == "BUY" else entry + risk
    sign = 1 if side == "BUY" else -1
    reach = max(risk, MIN_TARGET_RS if min_target is None else max(0.0, float(min_target)))
    t1, t2 = entry + sign * reach, entry + sign * 2 * reach

    status, exit_price, exit_time, result_r = "open", None, None, None
    day = times[k].date()
    hit_t1 = False
    late = times[k].time() >= TIME_EXIT                  # no time left to trade it intraday
    if late:
        status = "too late (after 15:20)"
    for m in range(k + 1, len(ind)) if not late else ():
        if times[m].date() != day:                       # intraday plan: closes with the session
            prev = m - 1
            status, exit_price, exit_time = "time exit", float(c[prev]), times[prev]
            break
        cur_stop = entry if hit_t1 else stop             # after T1: stop moves to entry
        stop_hit = low[m] <= cur_stop if side == "BUY" else h[m] >= cur_stop
        t2_hit = h[m] >= t2 if side == "BUY" else low[m] <= t2
        t1_now = h[m] >= t1 if side == "BUY" else low[m] <= t1
        if stop_hit:                                     # assume the worse case first
            status = "break-even" if hit_t1 else "stop hit"
            exit_price, exit_time = float(cur_stop), times[m]
            break
        if t2_hit:
            status, exit_price, exit_time = "T2 hit", float(t2), times[m]
            break
        if t1_now and not hit_t1:
            hit_t1 = True
            status = "T1 hit"
        if times[m].time() >= TIME_EXIT:
            status, exit_price, exit_time = "time exit", float(c[m]), times[m]
            break
    if exit_price is not None:
        result_r = round(sign * (exit_price - entry) / risk, 2)
    return {
        "entry": round(entry, 2), "stop": round(stop, 2), "target1": round(t1, 2), "target2": round(t2, 2),
        "risk_pct": round(risk / entry * 100, 2), "status": status,
        "exit_price": None if exit_price is None else round(exit_price, 2), "exit_time": exit_time,
        "result_r": result_r,
    }


def add_plans(ind: pd.DataFrame, signals: pd.DataFrame, blocks: list[OrderBlock] | None = None,
              min_target: float | None = None) -> pd.DataFrame:
    """Return signals with plan columns added."""
    if signals is None or signals.empty:
        out = signals.copy() if signals is not None else pd.DataFrame()
        for col in PLAN_COLS:
            out[col] = pd.Series(dtype=object)
        return out
    plans = [plan_for(ind, int(r["idx"]), r["side"], blocks, min_target=min_target) for _, r in signals.iterrows()]
    return pd.concat([signals.reset_index(drop=True), pd.DataFrame(plans)], axis=1)


STATUS_ICON = {"open": "⏳", "T1 hit": "🎯", "T2 hit": "🎯🎯", "stop hit": "🛑", "break-even": "➖",
               "time exit": "⏰", "too late (after 15:20)": "⌛"}


def plan_text(p: dict, html_bold: bool = True) -> str:
    """One compact line, e.g. 'Entry ₹147.25 · SL ₹145.90 · T1 ₹148.60 · T2 ₹149.95 (risk 0.9%)'."""
    b = (lambda s: f"<b>{s}</b>") if html_bold else (lambda s: s)
    entry_txt = b("₹{:,.2f}".format(p["entry"]))
    line = (f"Entry {entry_txt} · SL ₹{p['stop']:,.2f} · "
            f"T1 ₹{p['target1']:,.2f} · T2 ₹{p['target2']:,.2f} (risk {p['risk_pct']:.1f}%)")
    status = p.get("status") or "open"
    icon = STATUS_ICON.get(status, "")
    extra = ""
    if p.get("result_r") is not None and status != "open":
        extra = f" · {p['result_r']:+.1f}R"
    return f"{line}\n{icon} {status}{extra}"
