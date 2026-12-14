"""Runs app.py with made-up candles (no network) for page tests. MFS_TEST_SCENARIO picks the data:
ok, raise (every fetch fails) or long_raise (day / week / month candles fail)."""
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.pop("UPSTOX_ANALYTICS_TOKEN", None)

import mfs.providers as providers  # noqa: E402
from mfs.providers.base import normalize  # noqa: E402
from mfs.providers.yahoo import YahooProvider  # noqa: E402

SCENARIO = os.environ.get("MFS_TEST_SCENARIO", "ok")
IST = "Asia/Kolkata"


def fake_bars(self, symbols, interval="5m", period="5d"):
    long = interval in ("1d", "1wk", "1mo")
    if SCENARIO == "raise" or (SCENARIO == "long_raise" and long):
        raise ConnectionError("simulated outage")
    end = pd.Timestamp("2026-12-14")
    if long:
        idx = pd.date_range(end=end, periods=60, freq={"1d": "B", "1wk": "W-MON", "1mo": "MS"}[interval], tz=IST)
    else:
        step = interval.replace("m", "min")
        idx = pd.DatetimeIndex([t for d in pd.bdate_range(end=end, periods=3)
                                for t in pd.date_range(f"{d.date()} 09:15", f"{d.date()} 15:25", freq=step, tz=IST)])
    c = 100 + np.random.default_rng(1).normal(0, 1, len(idx)).cumsum()
    df = pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c, "Volume": 1e5}, index=idx)
    return {s: normalize(df) for s in symbols}


YahooProvider.get_bars = fake_bars
providers.get_provider = lambda name="auto": YahooProvider()
exec(compile((ROOT / "app.py").read_text(encoding="utf-8"), "app.py", "exec"), {"__name__": "__main__"})
