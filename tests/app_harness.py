"""Runs app.py with made-up candles (no network) for page tests. MFS_TEST_SCENARIO picks the data:
ok, raise (every fetch fails), empty (no candles), short (two candles), flat (no movement, no volume).
MFS_TEST_NOW freezes the clock (e.g. "2026-12-14 11:00"), and MFS_TEST_LIVE=1 adds a made-up live price stream."""
import os
import sys
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
if not os.environ.get("MFS_TEST_LIVE"):
    os.environ.pop("UPSTOX_ANALYTICS_TOKEN", None)

import mfs.providers as providers  # noqa: E402
from mfs.providers.base import normalize  # noqa: E402
from mfs.providers.yahoo import YahooProvider  # noqa: E402

SCENARIO = os.environ.get("MFS_TEST_SCENARIO", "ok")
IST = "Asia/Kolkata"
NOW = os.environ.get("MFS_TEST_NOW")
if NOW:                                      # the test puts the real pd.Timestamp back afterwards
    _T = pd.Timestamp

    class _FrozenTimestamp(_T):
        @classmethod
        def now(cls, tz=None):
            t = _T(NOW, tz=IST)
            return t.tz_convert(tz) if tz else t.tz_localize(None)

    pd.Timestamp = _FrozenTimestamp


def fake_bars(self, symbols, interval="5m", period="5d"):
    if SCENARIO == "raise":
        raise ConnectionError("simulated outage")
    if SCENARIO == "empty":
        return {}
    end = pd.Timestamp(NOW or "2026-12-14").normalize()
    step = interval.replace("m", "min")
    idx = pd.DatetimeIndex([t for d in pd.bdate_range(end=end, periods=3)
                            for t in pd.date_range(f"{d.date()} 09:15", f"{d.date()} 15:25", freq=step, tz=IST)])
    if NOW:
        idx = idx[idx <= pd.Timestamp(NOW, tz=IST) - pd.Timedelta(minutes=int(step[:-3]))]
    if SCENARIO == "short":
        idx = idx[-2:]
    out = {}
    for s in symbols:
        rng = np.random.default_rng(zlib.crc32(s.encode()))
        c = 100 + rng.normal(0, 1, len(idx)).cumsum()
        v = rng.integers(5e4, 3e5, len(idx)).astype(float)
        if SCENARIO == "flat":
            c, v = np.full(len(idx), 100.0), np.zeros(len(idx))
        df = pd.DataFrame({"Open": c, "High": c + 1, "Low": c - 1, "Close": c + rng.normal(0, .3, len(idx)),
                           "Volume": v}, index=idx)
        out[s] = normalize(df)
    return out


if os.environ.get("MFS_TEST_LIVE"):
    import time

    import mfs.livefeed as livefeed
    from mfs.providers.upstox import UpstoxProvider

    class FakeFeed:
        is_live = True

        def __init__(self, token, key_map, clock=None):
            self.key_map = dict(key_map)

        def start(self):
            return self

        def prices(self):
            n = time.monotonic()
            return {s: {"ltp": 101.5 + (n % 3), "prev": 101.0, "cp": 100.0, "chg_pct": 1.5, "age_s": 0.5,
                        "ltt": 0} for s in self.key_map}

        def ltp(self):
            return {s: p["ltp"] for s, p in self.prices().items()}

        def tick_history(self, symbol):
            t = int(pd.Timestamp.now(tz=IST).timestamp() * 1000)
            return [(t - 4000, 101.2, 50), (t - 1000, 101.6, 80)]

        def ensure(self, key_map):
            self.key_map.update(key_map)

        def status(self):
            return {"state": "connected", "stocks": len(self.key_map), "last_tick_age": 0.5, "error": ""}

    livefeed.LiveFeed = FakeFeed
    UpstoxProvider.symbol_map = lambda self: {s: f"NSE_EQ|{s}" for s in
                                              ["RELIANCE", "TCS", "HDFCBANK", "INFY", "SBIN", "ICICIBANK"]
                                              + [x for sec in __import__("mfs.universe").universe.SECTORS.values()
                                                 for x in sec]}

YahooProvider.get_bars = fake_bars
providers.get_provider = lambda name="auto": YahooProvider()
exec(compile((ROOT / "app.py").read_text(encoding="utf-8"), "app.py", "exec"), {"__name__": "__main__"})
