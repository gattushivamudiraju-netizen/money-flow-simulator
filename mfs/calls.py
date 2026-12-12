"""Turn signals into a list of 'calls' (your own trade ideas) with entry, stop-loss, targets,
exit rule, live result and the latest news for each stock.

For your personal study only. Sharing buy/sell calls with other people in India needs SEBI
research-analyst registration.
"""
from __future__ import annotations

import pandas as pd

from .news import fresh

CALL_COLS = ["time", "symbol", "side", "strength", "entry", "stop", "target1", "target2", "risk_pct",
             "status", "exit_price", "result_r", "reasons", "news_count", "headline", "headline_time",
             "headline_link"]


def build_calls(analysed: dict[str, dict], session_date=None, max_price: float | None = 1000.0,
                strong_only: bool = True, news: dict[str, list[dict]] | None = None,
                now: pd.Timestamp | None = None) -> pd.DataFrame:
    """analysed: {symbol: {"ind": DataFrame, "signals": signals-with-plans DataFrame}}."""
    if not analysed:
        return pd.DataFrame(columns=CALL_COLS)
    if session_date is None:
        session_date = max(d["ind"].index[-1].date() for d in analysed.values())
    rows = []
    for sym, d in analysed.items():
        sigs = d.get("signals")
        if sigs is None or sigs.empty:
            continue
        price = float(d["ind"]["close"].iloc[-1])
        if max_price and price >= max_price:
            continue
        today = sigs[[t.date() == session_date for t in sigs["time"]]]
        if strong_only:
            today = today[today["strength"] == "Strong"]
        items = (news or {}).get(sym, [])
        recent = fresh(items, hours=48, now=now) if items else []
        top = items[0] if items else None
        for _, r in today.iterrows():
            rows.append({
                "time": r["time"], "symbol": sym, "side": r["side"], "strength": r["strength"],
                "entry": r["entry"], "stop": r["stop"], "target1": r["target1"], "target2": r["target2"],
                "risk_pct": r["risk_pct"], "status": r["status"], "exit_price": r.get("exit_price"),
                "result_r": r.get("result_r"), "reasons": r["reasons"],
                "news_count": len(recent),
                "headline": top["heading"] if top else "",
                "headline_time": top["time"] if top else None,
                "headline_link": top["link"] if top else "",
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
                   strong_only: bool = True) -> pd.DataFrame:
    """Every call in every loaded session (same rules as the live calls), oldest first.

    Adds a `date` column. Brokerage, taxes and slippage are not included.
    """
    if not analysed:
        return pd.DataFrame(columns=["date"] + CALL_COLS)
    days = sorted({t.date() for d in analysed.values() for t in d["ind"].index})
    parts = []
    for day in days:
        c = build_calls(analysed, session_date=day, max_price=max_price, strong_only=strong_only)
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
