import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mfs.order_blocks import detect_order_blocks  # noqa: E402
from mfs.signals import add_indicators  # noqa: E402
from mfs.trade_plan import add_plans, plan_for, plan_text  # noqa: E402
from mfs.trade_signals import SignalConfig, generate_signals  # noqa: E402
from test_engine import bars, bullish_ob_series  # noqa: E402


def flat(n, price=100.0, start="2026-12-11 09:15"):
    return bars([[price, price + 0.5, price - 0.5, price, 1000]] * n, start=start)


def test_buy_plan_levels_and_t2_hit():
    df = flat(10)
    df.iloc[9] = [100, 100.6, 99.4, 100.5, 1000]                         # signal bar k=9
    up = bars([[100.5 + i, 101.6 + i, 100.4 + i, 101.5 + i, 1000] for i in range(4)], start="2026-12-11 10:05")
    df = pd.concat([df, up])
    p = plan_for(df, 9, "BUY", min_target=0)
    assert p["entry"] == 100.5
    assert p["stop"] < 100 and p["target1"] > p["entry"] and p["target2"] > p["target1"]
    risk = p["entry"] - p["stop"]
    assert p["target2"] == pytest.approx(p["entry"] + 2 * risk, abs=0.02)
    assert p["status"] == "T2 hit" and p["result_r"] == pytest.approx(2.0, abs=0.01)


def test_sell_plan_stop_hit_is_worse_case_first():
    df = flat(10)
    df.iloc[9] = [100, 100.6, 99.4, 99.5, 1000]
    spike = bars([[99.5, 105, 95, 100, 1000]], start="2026-12-11 10:05")   # hits both stop and T2
    p = plan_for(pd.concat([df, spike]), 9, "SELL", min_target=0)
    assert p["stop"] > p["entry"] > p["target1"] > p["target2"]
    assert p["status"] == "stop hit" and p["result_r"] == pytest.approx(-1.0, abs=0.01)


def test_break_even_after_t1_and_time_exit():
    df = flat(10)
    df.iloc[9] = [100, 100.6, 99.4, 100.5, 1000]
    p0 = plan_for(df, 9, "BUY", min_target=0)
    t1 = p0["target1"]
    after = bars([[100.5, t1 + 0.01, 100.6, t1, 1000],                 # T1 touched
                  [t1, t1 + 0.01, 100.4, 100.6, 1000]], start="2026-12-11 10:05")  # falls back to entry
    p = plan_for(pd.concat([df, after]), 9, "BUY", min_target=0)
    assert p["status"] == "break-even" and p["result_r"] == pytest.approx(0.0, abs=0.01)

    nothing = flat(3, start="2026-12-11 15:15")                         # 15:15, 15:20 -> time exit
    late_day = pd.concat([flat(10, start="2026-12-11 14:25"), nothing])
    p2 = plan_for(late_day, 9, "BUY", min_target=0)
    assert p2["status"] == "time exit"


def test_signal_after_1520_is_too_late():
    df = flat(5, start="2026-12-11 15:05")                              # 15:05..15:25
    p = plan_for(df, 4, "BUY", min_target=0)
    assert p["status"].startswith("too late") and p["exit_price"] is None


def test_stop_uses_order_block_on_retest_and_is_clamped():
    df = bullish_ob_series()
    df.iloc[15] = [100.5, 100.9, 100.1, 100.8, 1500]                     # retest closes back above
    ind = add_indicators(df)
    blocks = detect_order_blocks(df)
    sigs = generate_signals(ind, blocks, SignalConfig(use_vwap=False, use_big_prints=False))
    plans = add_plans(ind, sigs, blocks)
    row = plans.iloc[0]
    assert row["idx"] == 15 and row["entry"] == 100.8
    assert row["stop"] < 99.6 + 0.01                                    # below the order block low (99.6)
    assert {"entry", "stop", "target1", "target2", "status"} <= set(plans.columns)


def test_add_plans_empty_and_text():
    empty = add_plans(flat(5), pd.DataFrame(columns=["time", "idx", "side"]))
    assert "entry" in empty.columns and empty.empty
    txt = plan_text({"entry": 147.25, "stop": 145.9, "target1": 148.6, "target2": 149.95, "risk_pct": 0.92,
                     "status": "T1 hit", "result_r": None})
    assert "Entry <b>₹147.25</b>" in txt and "SL ₹145.90" in txt and "T2 ₹149.95" in txt and "T1 hit" in txt


def test_minimum_target_in_rupees():
    df = flat(12)
    small = plan_for(df, 9, "BUY", min_target=0)
    big = plan_for(df, 9, "BUY", min_target=5)
    assert big["stop"] == small["stop"] and big["entry"] == small["entry"]          # stop-loss unchanged
    assert big["target1"] == pytest.approx(big["entry"] + 5, abs=0.01)
    assert big["target2"] == pytest.approx(big["entry"] + 10, abs=0.01)
    sell = plan_for(df, 9, "SELL", min_target=5)
    assert sell["target1"] == pytest.approx(sell["entry"] - 5, abs=0.01)
    wide = plan_for(df, 9, "BUY", min_target=0.0001)                                 # 1R already bigger
    assert wide["target1"] == small["target1"]
