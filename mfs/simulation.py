"""Replay and backtest of an order-block retest strategy.

Rules (long side; short side is the mirror):
  * Wait until an order block is confirmed.
  * Enter on the first bar that trades back into the zone, at the zone top
    (or at the open if the bar opened inside the zone).
  * Stop just below the zone bottom (buffer in ATRs); target = entry + rr x risk.
  * If stop and target are both hit in one bar, the stop is assumed first.
  * Optional intraday mode exits at the last bar of the entry session.
  * One position per symbol at a time.

Results are in R (multiples of risk), so they compare across stocks.
This is an educational simulation, not trading advice.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .order_blocks import OrderBlock, atr


@dataclass
class BacktestConfig:
    rr: float = 2.0
    stop_buffer_atr: float = 0.1
    max_hold_bars: int = 60
    intraday: bool = True
    min_strength: float = 0.0


TRADE_COLS = ["symbol", "side", "ob_time", "entry_time", "entry", "stop", "target",
              "exit_time", "exit", "result", "r"]


def backtest_order_blocks(df: pd.DataFrame, blocks: list[OrderBlock], cfg: BacktestConfig | None = None,
                          symbol: str = "") -> pd.DataFrame:
    cfg = cfg or BacktestConfig()
    n = len(df)
    if n == 0 or not blocks:
        return pd.DataFrame(columns=TRADE_COLS)
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    a = atr(df).to_numpy(float)
    t = df.index
    dates = np.asarray(t.date)

    candidates = []
    for ob in blocks:
        if ob.strength < cfg.min_strength:
            continue
        long = ob.kind == "bullish"
        for k in range(ob.confirm_idx + 1, n):
            touched = low[k] <= ob.top if long else h[k] >= ob.bottom
            if not touched:
                continue
            if long:
                if o[k] < ob.bottom:      # gapped straight through the zone
                    break
                entry = min(o[k], ob.top)
                stop = ob.bottom - cfg.stop_buffer_atr * a[ob.idx]
                risk = entry - stop
            else:
                if o[k] > ob.top:
                    break
                entry = max(o[k], ob.bottom)
                stop = ob.top + cfg.stop_buffer_atr * a[ob.idx]
                risk = stop - entry
            if risk > 0:
                candidates.append((k, ob, entry, stop, risk))
            break

    candidates.sort(key=lambda x: x[0])
    trades = []
    busy_until = -1
    for k, ob, entry, stop, risk in candidates:
        if k <= busy_until:
            continue
        long = ob.kind == "bullish"
        target = entry + cfg.rr * risk if long else entry - cfg.rr * risk
        last_allowed = min(n - 1, k + cfg.max_hold_bars)
        if cfg.intraday:
            same_day = np.nonzero(dates == dates[k])[0]
            last_allowed = min(last_allowed, int(same_day[-1]))

        exit_idx, exit_px, result = last_allowed, c[last_allowed], "time exit"
        for m in range(k, last_allowed + 1):
            hit_stop = low[m] <= stop if long else h[m] >= stop
            hit_target = (h[m] >= target if long else low[m] <= target) and m > k
            if hit_stop:
                exit_idx, exit_px, result = m, stop, "stop"
                break
            if hit_target:
                exit_idx, exit_px, result = m, target, "target"
                break
        if result == "time exit" and exit_idx == n - 1 and not cfg.intraday:
            result = "open (marked)"
        r = (exit_px - entry) / risk if long else (entry - exit_px) / risk
        trades.append({
            "symbol": symbol, "side": "Long" if long else "Short", "ob_time": ob.start,
            "entry_time": t[k], "entry": entry, "stop": stop, "target": target,
            "exit_time": t[exit_idx], "exit": float(exit_px), "result": result, "r": float(r),
        })
        busy_until = exit_idx
    return pd.DataFrame(trades, columns=TRADE_COLS)


def summarize_trades(trades: pd.DataFrame) -> dict:
    if trades is None or trades.empty:
        return {"trades": 0, "win_rate": 0.0, "avg_r": 0.0, "total_r": 0.0,
                "profit_factor": 0.0, "max_drawdown_r": 0.0}
    r = trades["r"]
    gains = r[r > 0].sum()
    losses = -r[r < 0].sum()
    eq = r.cumsum()
    dd = (eq - eq.cummax()).min()
    return {
        "trades": int(len(r)),
        "win_rate": float((r > 0).mean() * 100),
        "avg_r": float(r.mean()),
        "total_r": float(r.sum()),
        "profit_factor": float(gains / losses) if losses > 0 else float("inf") if gains > 0 else 0.0,
        "max_drawdown_r": float(min(dd, 0.0)),
    }


def equity_curve(trades: pd.DataFrame) -> pd.Series:
    if trades is None or trades.empty:
        return pd.Series(dtype=float)
    ordered = trades.sort_values("exit_time")
    return pd.Series(ordered["r"].cumsum().to_numpy(), index=ordered["exit_time"], name="equity_r")
