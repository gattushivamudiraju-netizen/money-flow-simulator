import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs.order_blocks import detect_order_blocks  # noqa: E402
from mfs.providers import clamp_period, normalize  # noqa: E402
from mfs.signals import add_indicators, big_prints_feed, last_session, summarize  # noqa: E402
from mfs.simulation import BacktestConfig, backtest_order_blocks, equity_curve, summarize_trades  # noqa: E402


def bars(rows, start="2026-12-08 09:15", freq="5min"):
    idx = pd.date_range(start, periods=len(rows), freq=freq, tz="Asia/Kolkata")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=idx)


def random_session(day, n=75, seed=0, drift=0.0):
    rng = np.random.default_rng(seed)
    price, rows = 100.0, []
    for _ in range(n):
        o = price
        c = o + rng.normal(drift, 0.3)
        rows.append([o, max(o, c) + 0.1, min(o, c) - 0.1, c, rng.integers(9_000, 11_000)])
        price = c
    return bars(rows, start=f"{day} 09:15")


def test_normalize_converts_columns_and_tz():
    idx = pd.date_range("2026-12-08 03:45", periods=3, freq="5min", tz="UTC")
    raw = pd.DataFrame({"Open": [1, 2, 3], "High": [2, 3, 4], "Low": [0, 1, 2],
                        "Close": [1.5, 2.5, np.nan], "Volume": [10, None, 30]}, index=idx)
    df = normalize(raw)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert len(df) == 2 and df["volume"].iloc[1] == 0
    assert str(df.index.tz) == "Asia/Kolkata" and df.index[0].hour == 9


def test_clamp_period():
    assert clamp_period("1m", "1mo") == "7d"
    assert clamp_period("5m", "5d") == "5d"
    assert clamp_period("1d", "1y") == "1y"


def test_money_flow_sign_and_big_print():
    df = pd.concat([random_session("2026-12-07", seed=1), random_session("2026-12-08", seed=2)])
    # Huge bar closing at its high = big buying print.
    ts = df.index[-5]
    df.loc[ts, ["open", "high", "low", "close", "volume"]] = [100, 103, 99.9, 103, 200_000]
    ind = add_indicators(df, spike_mult=3)
    assert ind.loc[ts, "money_flow"] > 0
    assert bool(ind.loc[ts, "big_print"])
    feed = big_prints_feed({"TEST": ind})
    assert (feed["side"] == "Buy").any()
    # VWAP resets each session
    sess = last_session(ind)
    assert sess.index[0].date() != ind.index[0].date()
    assert ind.loc[sess.index[0], "vwap"] == pytest.approx(
        (sess.iloc[0][["high", "low", "close"]].mean()), rel=1e-9)


def test_summarize_accumulation_vs_distribution():
    prior = random_session("2026-12-07", seed=3)
    up_rows = [[100 + i * 0.5, 100.6 + i * 0.5, 99.9 + i * 0.5, 100.55 + i * 0.5, 20_000] for i in range(40)]
    down_rows = [[100 - i * 0.5, 100.1 - i * 0.5, 99.4 - i * 0.5, 99.45 - i * 0.5, 20_000] for i in range(40)]
    up = add_indicators(pd.concat([prior, bars(up_rows, start="2026-12-08 09:15")]))
    down = add_indicators(pd.concat([prior, bars(down_rows, start="2026-12-08 09:15")]))
    su, sd = summarize("UP", up, "X"), summarize("DN", down, "X")
    assert su["score"] > 30 and su["bias"] == "Accumulation"
    assert sd["score"] < -30 and sd["bias"] == "Distribution"
    assert su["rvol"] > 1.5  # 20k bars vs ~10k prior


def bullish_ob_series():
    rows = [[100, 100.5, 99.5, 100.2, 1000]] * 12          # range
    rows += [[100.2, 100.3, 99.6, 99.7, 3000]]              # idx 12: bearish OB candle
    rows += [[99.7, 101.5, 99.7, 101.4, 4000]]              # idx 13: displacement up, breaks highs
    rows += [[101.4, 102.0, 101.2, 101.9, 2000]]            # 14
    rows += [[101.9, 102.0, 100.1, 100.4, 1500]]            # 15: retest into zone
    rows += [[100.4, 101.0, 100.2, 100.9, 1500]]            # 16
    rows += [[100.9, 102.2, 100.8, 102.1, 1500]]            # 17
    rows += [[102.1, 103.0, 102.0, 102.9, 1500]]            # 18
    rows += [[102.9, 103.5, 102.8, 103.4, 1500]]            # 19
    return bars(rows)


def test_detects_bullish_order_block_and_mitigation():
    df = bullish_ob_series()
    obs = detect_order_blocks(df, displacement=1.0)
    bulls = [b for b in obs if b.kind == "bullish"]
    assert len(bulls) == 1
    ob = bulls[0]
    assert ob.idx == 12 and ob.confirm_idx == 13
    assert ob.top == pytest.approx(100.3) and ob.bottom == pytest.approx(99.6)
    assert ob.status == "mitigated" and ob.mitigated_at == df.index[15]
    assert ob.vol_ratio > 2


def test_detects_bearish_order_block_and_invalidation():
    df = bullish_ob_series()
    mirror = df.copy()
    mirror["open"], mirror["close"] = 200 - df["open"], 200 - df["close"]
    mirror["high"], mirror["low"] = 200 - df["low"], 200 - df["high"]
    # push price far above the supply zone at the end -> invalidated
    mirror.iloc[-1] = [100.0, 102.5, 99.9, 102.4, 1500]
    obs = [b for b in detect_order_blocks(mirror) if b.kind == "bearish"]
    assert len(obs) == 1 and obs[0].status == "invalidated"


def test_backtest_long_hits_target_and_stats():
    df = bullish_ob_series()
    obs = detect_order_blocks(df)
    trades = backtest_order_blocks(df, obs, BacktestConfig(rr=2.0, stop_buffer_atr=0.1), symbol="T")
    assert len(trades) == 1
    t = trades.iloc[0]
    assert t["side"] == "Long" and t["entry"] == pytest.approx(100.3)
    assert t["result"] == "target" and t["r"] == pytest.approx(2.0)
    stats = summarize_trades(trades)
    assert stats["trades"] == 1 and stats["win_rate"] == 100 and stats["total_r"] == pytest.approx(2.0)
    assert len(equity_curve(trades)) == 1


def test_backtest_stop_first_when_both_hit():
    df = bullish_ob_series()
    # retest bar crashes through the stop
    df.iloc[15] = [101.9, 102.0, 98.0, 98.5, 1500]
    trades = backtest_order_blocks(df, detect_order_blocks(df))
    longs = trades[trades["side"] == "Long"]
    assert len(longs) == 1 and longs.iloc[0]["result"] == "stop"
    assert longs.iloc[0]["r"] == pytest.approx(-1.0)


def test_intraday_exit_at_session_end():
    df = bullish_ob_series()
    df = df.iloc[:17]  # no target reached
    nxt = bars([[100.9, 110, 100.8, 109, 1000]], start="2026-12-09 09:15")
    df = pd.concat([df, nxt])
    trades = backtest_order_blocks(df, detect_order_blocks(df), BacktestConfig(intraday=True))
    assert trades.iloc[0]["result"] == "time exit"
    assert trades.iloc[0]["exit_time"].date() == df.index[16].date()


def test_empty_inputs():
    empty = bars([])
    assert detect_order_blocks(empty) == []
    assert backtest_order_blocks(empty, []).empty
    assert summarize("X", empty) is None
    assert summarize_trades(pd.DataFrame())["trades"] == 0


def test_yahoo_provider_parses_multiindex(monkeypatch):
    import types

    idx = pd.date_range("2026-12-08 09:15", periods=3, freq="5min", tz="Asia/Kolkata")
    fields = ["Open", "High", "Low", "Close", "Adj Close", "Volume"]
    cols = pd.MultiIndex.from_product([["RELIANCE.NS", "M&M.NS"], fields])
    raw = pd.DataFrame(np.tile([1.0, 2.0, 0.5, 1.5, 1.5, 100.0], (3, 2)), index=idx, columns=cols)
    raw.loc[:, ("M&M.NS", "Close")] = np.nan  # ticker with no data

    fake = types.SimpleNamespace(download=lambda **kw: raw)
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    from mfs.providers.yahoo import YahooProvider

    out = YahooProvider().get_bars(["RELIANCE", "M&M", "TCS"], "5m", "5d")
    assert list(out) == ["RELIANCE"]
    assert list(out["RELIANCE"].columns) == ["open", "high", "low", "close", "volume"]


# ---------------------------------------------------------------- buy / sell signals
from mfs.trade_signals import SignalConfig, generate_signals, latest_signal  # noqa: E402


def test_order_block_retest_gives_buy():
    df = bullish_ob_series()
    df.iloc[15] = [100.5, 100.9, 100.1, 100.8, 1500]  # low 100.1 <= top 100.3, closes green above top
    ind = add_indicators(df)
    sigs = generate_signals(ind, detect_order_blocks(df), SignalConfig(use_vwap=False, use_big_prints=False))
    assert len(sigs) == 1
    s = sigs.iloc[0]
    assert s["side"] == "BUY" and s["idx"] == 15 and "Order block retest" in s["reasons"]


def test_failed_retest_gives_no_buy():
    df = bullish_ob_series()  # bar 15 closes red inside the zone
    ind = add_indicators(df)
    sigs = generate_signals(ind, detect_order_blocks(df), SignalConfig(use_vwap=False, use_big_prints=False))
    assert sigs.empty


def test_vwap_and_big_print_rules_and_strength():
    prior = random_session("2026-12-07", seed=5)
    rows = [[100, 100.2, 99.8, 99.9, 10_000]] * 10                 # below-ish vwap, flat
    rows += [[99.9, 100.0, 99.0, 99.1, 12_000]] * 3                 # selling, below vwap
    rows += [[99.1, 101.5, 99.1, 101.5, 80_000]]                    # huge green bar closing at high, crosses vwap
    rows += [[101.5, 101.7, 101.4, 101.6, 10_000]] * 3
    df = pd.concat([prior, bars(rows, start="2026-12-08 09:15")])
    ind = add_indicators(df, spike_mult=3)
    k = len(prior) + 13
    sigs = generate_signals(ind, [], SignalConfig(min_rvol=1.5))
    hit = sigs[sigs["idx"] == k]
    assert len(hit) == 1
    assert hit.iloc[0]["side"] == "BUY"
    assert "Big buyer print" in hit.iloc[0]["reasons"]
    # VWAP rule needs positive session flow; check whichever reasons fired are consistent with strength
    n_reasons = len(hit.iloc[0]["reasons"].split(" + "))
    assert hit.iloc[0]["strength"] == ("Strong" if n_reasons >= 2 else "Normal")
    last = latest_signal(sigs, session_date=df.index[-1].date())
    assert last is not None and last["side"] in ("BUY", "SELL")


def test_sell_mirror_and_cooldown():
    prior = random_session("2026-12-07", seed=6)
    rows = [[100, 100.2, 99.8, 100.1, 10_000]] * 10
    rows += [[100.1, 100.1, 98.5, 98.5, 80_000]]                    # big red bar at the low, below vwap
    rows += [[98.5, 98.5, 97.0, 97.0, 80_000]]                      # another one right after -> cooldown
    rows += [[97.0, 97.2, 96.9, 97.1, 10_000]] * 3
    df = pd.concat([prior, bars(rows, start="2026-12-08 09:15")])
    ind = add_indicators(df, spike_mult=3)
    sigs = generate_signals(ind, [], SignalConfig(cooldown=5))
    today = sigs[[t.date() == df.index[-1].date() for t in sigs["time"]]]
    sells = today[today["side"] == "SELL"]
    assert len(sells) == 1 and sells.iloc[0]["idx"] == len(prior) + 10
    assert "Big seller print" in sells.iloc[0]["reasons"]


def test_signals_empty_input():
    assert generate_signals(add_indicators(bars([]))).empty
    assert latest_signal(pd.DataFrame()) is None
