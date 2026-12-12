"""Turn signals into a list of 'calls' (your own trade ideas) with entry, stop-loss, targets,
exit rule, live result and the latest news for each stock.

For your personal study only. Sharing buy/sell calls with other people in India needs SEBI
research-analyst registration.
"""
from __future__ import annotations

from datetime import time as dtime

import pandas as pd

from . import trade_plan
from .news import fresh

RANGE_FACTOR = 2.0   # a stock qualifies if its usual day range is at least this many times the minimum target


def day_range(ind: pd.DataFrame, sessions: int = 5) -> float:
    """Median high-low range (₹) of the stock's recent full sessions; inf when it can't be measured."""
    if ind is None or not len(ind) or "high" not in ind or "low" not in ind:
        return float("inf")
    days = pd.Series([t.date() for t in ind.index], index=ind.index)
    rng = (ind["high"].groupby(days.values).max() - ind["low"].groupby(days.values).min()).tail(sessions)
    return float(rng.median()) if len(rng) else float("inf")


def can_reach(ind: pd.DataFrame, min_target: float | None = None) -> bool:
    """True if the stock usually moves enough in a day to reach a target of min_target rupees."""
    t = trade_plan.MIN_TARGET_RS if min_target is None else float(min_target)
    return t <= 0 or day_range(ind) >= RANGE_FACTOR * t

CALL_COLS = ["time", "symbol", "side", "strength", "entry", "stop", "target1", "target2", "risk_pct",
             "status", "exit_price", "result_r", "reasons", "news_count", "headline", "headline_time",
             "headline_link", "last_price", "move_r", "entry_state", "day_range"]

# When is an open call still worth entering?
READY_MAX_AGE_MIN = 45      # signal is at most this old
READY_MAX_MOVE_R = 0.3      # price has not run more than 0.3R past the entry
READY_MIN_MOVE_R = -0.6     # and is not too close to the stop-loss
LAST_ENTRY = dtime(15, 20)

ENTRY_STATES = {
    "ready": "🟢 Ready to enter",
    "moved": "🏃 Moved away, don't chase",
    "near_stop": "⚠️ Near stop-loss, skip",
    "stale": "⌛ Signal is old",
    "market_closed": "🌙 Market closed",
    "running": "▶️ Running",
    "done": "",
}


def entry_state(status: str, side: str, entry: float, stop: float, last_price: float,
                signal_time: pd.Timestamp, now: pd.Timestamp | None) -> tuple[str, float | None]:
    """(state, move_r): is this call still a good entry at last_price?

    move_r is how far the price has moved from the entry, in R, in the trade's favour (+) or against it (-).
    """
    risk = abs(float(entry) - float(stop))
    move = None
    if risk > 0 and last_price is not None and not pd.isna(last_price):
        move = round((float(last_price) - float(entry)) / risk * (1 if side == "BUY" else -1), 2)
    status = str(status)
    if status == "T1 hit":
        return "running", move
    if status != "open":
        return "done", move
    if now is None:
        return "market_closed", move
    local = now.tz_convert("Asia/Kolkata") if now.tzinfo else now
    sig_local = signal_time.tz_convert("Asia/Kolkata") if signal_time.tzinfo else signal_time
    live = (local.weekday() < 5 and local.date() == sig_local.date()
            and dtime(9, 15) <= local.time() <= LAST_ENTRY)
    if not live:
        return "market_closed", move
    if (local - sig_local) > pd.Timedelta(minutes=READY_MAX_AGE_MIN):
        return "stale", move
    if move is None:
        return "stale", move
    if move > READY_MAX_MOVE_R:
        return "moved", move
    if move < READY_MIN_MOVE_R:
        return "near_stop", move
    return "ready", move


def build_calls(analysed: dict[str, dict], session_date=None, max_price: float | None = 1000.0,
                strong_only: bool = True, news: dict[str, list[dict]] | None = None,
                now: pd.Timestamp | None = None, min_target: float | None = None,
                live_prices: dict[str, float] | None = None) -> pd.DataFrame:
    """analysed: {symbol: {"ind": DataFrame, "signals": signals-with-plans DataFrame}}.

    Only stocks that usually move enough in a day to reach the minimum target are included.
    live_prices ({symbol: last traded price}) replaces the last candle close when given.
    """
    if not analysed:
        return pd.DataFrame(columns=CALL_COLS)
    if session_date is None:
        session_date = max(d["ind"].index[-1].date() for d in analysed.values())
    rows = []
    for sym, d in analysed.items():
        sigs = d.get("signals")
        if sigs is None or sigs.empty:
            continue
        price = float((live_prices or {}).get(sym) or d["ind"]["close"].iloc[-1])
        if max_price and price >= max_price:
            continue
        if not can_reach(d["ind"], min_target):
            continue
        rng = day_range(d["ind"])
        today = sigs[[t.date() == session_date for t in sigs["time"]]]
        if strong_only:
            today = today[today["strength"] == "Strong"]
        items = (news or {}).get(sym, [])
        recent = fresh(items, hours=48, now=now) if items else []
        top = items[0] if items else None
        for _, r in today.iterrows():
            state, move = entry_state(r["status"], r["side"], r["entry"], r["stop"], price, r["time"], now)
            rows.append({
                "time": r["time"], "symbol": sym, "side": r["side"], "strength": r["strength"],
                "entry": r["entry"], "stop": r["stop"], "target1": r["target1"], "target2": r["target2"],
                "risk_pct": r["risk_pct"], "status": r["status"], "exit_price": r.get("exit_price"),
                "result_r": r.get("result_r"), "reasons": r["reasons"],
                "news_count": len(recent),
                "headline": top["heading"] if top else "",
                "headline_time": top["time"] if top else None,
                "headline_link": top["link"] if top else "",
                "last_price": price, "move_r": move, "entry_state": state,
                "day_range": None if rng == float("inf") else round(rng, 2),
            })
    if not rows:
        return pd.DataFrame(columns=CALL_COLS)
    return pd.DataFrame(rows, columns=CALL_COLS).sort_values("time", ascending=False).reset_index(drop=True)


def scorecard(calls: pd.DataFrame) -> dict:
    """Counts and R totals for the calls list."""
    if calls is None or calls.empty:
        return {"calls": 0, "open": 0, "targets": 0, "stops": 0, "other": 0, "total_r": 0.0, "win_rate": None}
    st = calls["status"].astype(str)
    done = calls.dropna(subset=["result_r"])
    win_rate = float((done["result_r"] > 0).mean() * 100) if len(done) else None
    return {
        "calls": int(len(calls)),
        "open": int(st.isin(["open", "T1 hit"]).sum()),
        "targets": int(st.str.startswith("T").sum()),
        "stops": int((st == "stop hit").sum()),
        "other": int(st.isin(["break-even", "time exit"]).sum() + st.str.startswith("too late").sum()),
        "total_r": float(done["result_r"].sum()) if len(done) else 0.0,
        "win_rate": win_rate,
    }


# ---------------------------------------------------------------- backtest
def backtest_calls(analysed: dict[str, dict], max_price: float | None = 1000.0,
                   strong_only: bool = True, min_target: float | None = None) -> pd.DataFrame:
    """Every call in every loaded session (same rules as the live calls), oldest first.

    Adds a `date` column. Brokerage, taxes and slippage are not included.
    """
    if not analysed:
        return pd.DataFrame(columns=["date"] + CALL_COLS)
    days = sorted({t.date() for d in analysed.values() for t in d["ind"].index})
    parts = []
    for day in days:
        c = build_calls(analysed, session_date=day, max_price=max_price, strong_only=strong_only,
                        min_target=min_target)
        if not c.empty:
            parts.append(c.assign(date=day))
    if not parts:
        return pd.DataFrame(columns=["date"] + CALL_COLS)
    out = pd.concat(parts, ignore_index=True).sort_values("time").reset_index(drop=True)
    return out[["date"] + CALL_COLS]


def backtest_by_day(bt: pd.DataFrame) -> pd.DataFrame:
    """One row per session: calls, targets, stops, other, R, win rate, cumulative R."""
    cols = ["date", "calls", "targets", "stops", "other", "total_r", "win_rate", "cum_r"]
    if bt is None or bt.empty:
        return pd.DataFrame(columns=cols)
    rows = []
    for day, g in bt.groupby("date", sort=True):
        sc = scorecard(g)
        rows.append({"date": day, "calls": sc["calls"], "targets": sc["targets"], "stops": sc["stops"],
                     "other": sc["other"], "total_r": sc["total_r"], "win_rate": sc["win_rate"]})
    out = pd.DataFrame(rows)
    out["cum_r"] = out["total_r"].cumsum()
    return out[cols]


def backtest_stats(bt: pd.DataFrame) -> dict:
    """Headline numbers for the backtest."""
    empty = {"sessions": 0, "calls": 0, "closed": 0, "win_rate": None, "total_r": 0.0, "avg_r": None,
             "max_dd_r": 0.0, "best_day": None, "worst_day": None, "by_side": {}}
    if bt is None or bt.empty:
        return empty
    done = bt.dropna(subset=["result_r"]).sort_values("time")
    days = backtest_by_day(bt)
    cum = done["result_r"].cumsum()
    max_dd = float((cum.cummax().clip(lower=0) - cum).max()) if len(cum) else 0.0
    by_side = {}
    for side, g in bt.groupby("side"):
        sc = scorecard(g)
        by_side[side] = {"calls": sc["calls"], "total_r": sc["total_r"], "win_rate": sc["win_rate"]}
    best = days.loc[days["total_r"].idxmax()] if len(days) else None
    worst = days.loc[days["total_r"].idxmin()] if len(days) else None
    return {
        "sessions": int(bt["date"].nunique()),
        "calls": int(len(bt)),
        "closed": int(len(done)),
        "win_rate": float((done["result_r"] > 0).mean() * 100) if len(done) else None,
        "total_r": float(done["result_r"].sum()) if len(done) else 0.0,
        "avg_r": float(done["result_r"].mean()) if len(done) else None,
        "max_dd_r": max_dd,
        "best_day": (best["date"], float(best["total_r"])) if best is not None else None,
        "worst_day": (worst["date"], float(worst["total_r"])) if worst is not None else None,
        "by_side": by_side,
    }


def sparkline(values) -> str:
    """Tiny text chart, e.g. ▁▂▄▆█ (used in Telegram)."""
    vals = [float(v) for v in values]
    if not vals:
        return ""
    lo, hi = min(vals), max(vals)
    bars = "▁▂▃▄▅▆▇█"
    if hi == lo:
        return bars[3] * len(vals)
    return "".join(bars[int((v - lo) / (hi - lo) * (len(bars) - 1))] for v in vals)


def rupees_per_share(bt: pd.DataFrame) -> float:
    """Total profit or loss in ₹ if you traded 1 share on every closed call."""
    if bt is None or bt.empty:
        return 0.0
    done = bt.dropna(subset=["exit_price"])
    if done.empty:
        return 0.0
    sign = done["side"].map({"BUY": 1, "SELL": -1}).fillna(0)
    return float(((done["exit_price"].astype(float) - done["entry"].astype(float)) * sign).sum())


def compare_targets(analysed: dict[str, dict], targets, max_price: float | None = 1000.0,
                    strong_only: bool = True, side: str | None = None) -> pd.DataFrame:
    """Backtest the same signals with different minimum targets (₹) and line the results up.

    analysed[symbol] needs "ind", "blocks" and "raw" (signals before plans). Target 0 means plain
    1R / 2R targets on every stock; any other value also drops stocks that can't usually move 2x it.
    """
    rows = []
    for t in targets:
        replanned = {s: {**d, "signals": trade_plan.add_plans(d["ind"], d["raw"], d.get("blocks"), min_target=t)}
                     for s, d in analysed.items() if d.get("raw") is not None}
        bt = backtest_calls(replanned, max_price=max_price, strong_only=strong_only, min_target=t)
        if side in ("BUY", "SELL") and not bt.empty:
            bt = bt[bt["side"] == side]
        stt = backtest_stats(bt)
        rows.append({"target": float(t), "calls": stt["calls"], "win_rate": stt["win_rate"],
                     "total_r": stt["total_r"], "avg_r": stt["avg_r"], "max_dd_r": stt["max_dd_r"],
                     "worst_day": stt["worst_day"][1] if stt["worst_day"] else None,
                     "rupees": round(rupees_per_share(bt), 2)})
    return pd.DataFrame(rows)
