import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mfs.calls import build_calls, scorecard  # noqa: E402

IST = "Asia/Kolkata"


def sig(t, side="BUY", strength="Strong", status="open", r=None):
    return {"time": pd.Timestamp(t, tz=IST), "side": side, "strength": strength, "price": 100.0, "reasons": "x",
            "entry": 100.0, "stop": 99.0, "target1": 101.0, "target2": 102.0, "risk_pct": 1.0, "status": status,
            "exit_price": None, "result_r": r, "idx": 1}


def analysed(price, sigs):
    ind = pd.DataFrame({"close": [price]}, index=[pd.Timestamp("2026-12-11 15:25", tz=IST)])
    return {"ind": ind, "signals": pd.DataFrame(sigs)}


def test_build_calls_filters_and_news():
    data = {
        "A": analysed(100, [sig("2026-12-11 10:00"), sig("2026-12-11 11:00", strength="Normal"),
                            sig("2026-12-10 11:00")]),
        "B": analysed(2000, [sig("2026-12-11 10:00")]),                          # too expensive
        "C": analysed(50, [sig("2026-12-11 12:00", side="SELL", status="T2 hit", r=2.0)]),
    }
    news = {"A": [{"heading": "A news", "link": "l", "time": pd.Timestamp("2026-12-11 09:00", tz=IST)}]}
    calls = build_calls(data, news=news, now=pd.Timestamp("2026-12-11 13:00", tz=IST))
    assert list(calls["symbol"]) == ["C", "A"]                                 # newest first
    assert calls.loc[calls.symbol == "A", "headline"].iloc[0] == "A news"
    assert calls.loc[calls.symbol == "A", "news_count"].iloc[0] == 1
    assert len(build_calls(data, strong_only=False)) == 3
    sc = scorecard(calls)
    assert sc["calls"] == 2 and sc["open"] == 1 and sc["targets"] == 1 and sc["total_r"] == 2.0


def test_empty_inputs():
    assert build_calls({}).empty
    assert scorecard(pd.DataFrame())["calls"] == 0


def test_backtest_over_sessions():
    from mfs.calls import backtest_by_day, backtest_calls, backtest_stats, sparkline
    import pandas as pd
    t = lambda d, h: pd.Timestamp(f"{d} {h}", tz="Asia/Kolkata")  # noqa: E731
    bt = pd.DataFrame({
        "date": [t("2026-12-10", "10:00").date()] * 2 + [t("2026-12-11", "10:00").date()],
        "time": [t("2026-12-10", "10:00"), t("2026-12-10", "11:00"), t("2026-12-11", "10:00")],
        "side": ["BUY", "SELL", "BUY"], "status": ["T2 hit", "stop hit", "T2 hit"],
        "result_r": [2.0, -1.0, 2.0]})
    days = backtest_by_day(bt)
    assert list(days["total_r"]) == [1.0, 2.0] and list(days["cum_r"]) == [1.0, 3.0]
    st = backtest_stats(bt)
    assert st["sessions"] == 2 and st["total_r"] == 3.0 and round(st["win_rate"]) == 67
    assert st["max_dd_r"] == 1.0 and st["by_side"]["BUY"]["total_r"] == 4.0
    assert st["best_day"][1] == 2.0 and st["worst_day"][1] == 1.0
    assert sparkline([0, 1, 2]) == "▁▄█" and sparkline([]) == ""
    assert backtest_calls({}).empty and backtest_stats(None)["calls"] == 0


def test_entry_state_rules():
    from mfs.calls import entry_state
    t = lambda h: pd.Timestamp(f"2026-12-11 {h}", tz=IST)  # noqa: E731  (a Friday)
    # BUY entry 100, stop 99 -> 1R = ₹1
    assert entry_state("open", "BUY", 100, 99, 100.2, t("10:00"), t("10:20")) == ("ready", 0.2)
    assert entry_state("open", "BUY", 100, 99, 99.6, t("10:00"), t("10:20"))[0] == "ready"     # better price
    assert entry_state("open", "BUY", 100, 99, 100.5, t("10:00"), t("10:20"))[0] == "moved"
    assert entry_state("open", "BUY", 100, 99, 99.2, t("10:00"), t("10:20"))[0] == "near_stop"
    assert entry_state("open", "BUY", 100, 99, 100, t("10:00"), t("11:00"))[0] == "stale"       # > 45 min
    assert entry_state("open", "BUY", 100, 99, 100, t("15:15"), t("15:25"))[0] == "market_closed"
    assert entry_state("open", "BUY", 100, 99, 100, t("10:00"), pd.Timestamp("2026-12-13 10:20", tz=IST))[0] \
        == "market_closed"                                                                       # Sunday
    # SELL entry 100, stop 101: price falling is in the trade's favour
    assert entry_state("open", "SELL", 100, 101, 99.8, t("10:00"), t("10:10")) == ("ready", 0.2)
    assert entry_state("open", "SELL", 100, 101, 99.5, t("10:00"), t("10:10"))[0] == "moved"
    assert entry_state("T1 hit", "BUY", 100, 99, 101.2, t("10:00"), t("10:20"))[0] == "running"
    assert entry_state("stop hit", "BUY", 100, 99, 98, t("10:00"), t("10:20"))[0] == "done"


def test_build_calls_has_live_price_and_state():
    data = {"A": analysed(100.1, [sig("2026-12-11 15:00")])}
    c = build_calls(data, now=pd.Timestamp("2026-12-11 15:10", tz=IST))
    assert c["last_price"].iloc[0] == 100.1 and round(c["move_r"].iloc[0], 2) == 0.1
    assert c["entry_state"].iloc[0] == "ready"


def test_only_stocks_that_can_reach_the_target():
    from mfs.calls import can_reach, day_range
    idx = pd.date_range("2026-12-10 09:15", periods=4, freq="5min", tz=IST).append(
        pd.date_range("2026-12-11 09:15", periods=4, freq="5min", tz=IST))
    mover = pd.DataFrame({"high": [110, 112, 111, 109, 120, 121, 119, 118], "low": [100] * 4 + [108] * 4,
                          "close": [105] * 8}, index=idx)
    small = mover.assign(high=mover["high"] - mover["high"] + 101, low=100.0)
    assert day_range(mover) == 12.5 and day_range(small) == 1.0
    assert can_reach(mover, 5) and not can_reach(small, 5) and can_reach(small, 0)
    sig_ = dict(sig("2026-12-11 09:25"), idx=2)
    data = {"MOVER": {"ind": mover, "signals": pd.DataFrame([sig_])},
            "SMALL": {"ind": small, "signals": pd.DataFrame([sig_])}}
    c = build_calls(data, min_target=5)
    assert list(c["symbol"]) == ["MOVER"] and c["day_range"].iloc[0] == 12.5
    assert set(build_calls(data, min_target=0)["symbol"]) == {"MOVER", "SMALL"}


def test_rupees_per_share_and_compare_targets():
    from mfs.calls import compare_targets, rupees_per_share
    bt = pd.DataFrame({"side": ["BUY", "SELL", "BUY"], "entry": [100.0, 50.0, 10.0],
                       "exit_price": [105.0, 47.0, None]})
    assert rupees_per_share(bt) == 8.0                     # +5 on the buy, +3 on the sell, open one ignored
    idx = pd.date_range("2026-12-11 09:15", periods=40, freq="5min", tz=IST)
    close = [100 + i * 0.5 for i in range(40)]              # steady rise: ₹20 range, the BUY reaches its targets
    ind = pd.DataFrame({"open": close, "high": [c + 0.3 for c in close], "low": [c - 0.3 for c in close],
                        "close": close, "volume": 1000}, index=idx)
    raw = pd.DataFrame([{"time": idx[10], "idx": 10, "side": "BUY", "strength": "Strong", "price": close[10],
                         "reasons": "x"}])
    cmp_ = compare_targets({"A": {"ind": ind, "blocks": [], "raw": raw}}, [0, 5, 50], max_price=None)
    assert list(cmp_["target"]) == [0.0, 5.0, 50.0]
    assert list(cmp_["calls"]) == [1, 1, 0]                 # a ₹50 target is too big for a ₹20-a-day stock
    assert cmp_.loc[1, "rupees"] == 10.0                    # ₹5 min -> T2 at +₹10, hit


def test_live_price_replaces_candle_close():
    data = {"A": analysed(100.1, [sig("2026-12-11 15:00")])}
    now = pd.Timestamp("2026-12-11 15:10", tz=IST)
    assert build_calls(data, now=now)["entry_state"].iloc[0] == "ready"
    moved = build_calls(data, now=now, live_prices={"A": 100.9})                # ran 0.9R past the entry
    assert moved["last_price"].iloc[0] == 100.9 and moved["entry_state"].iloc[0] == "moved"
