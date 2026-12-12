import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs.visuals import (bubble_pond_html, bubble_rows, radar_rows, sector_race_frames,  # noqa: E402
                         sector_race_html, ticker_html, ticker_items, whale_radar_html)

IST = "Asia/Kolkata"


def ind(day, flows):
    idx = pd.date_range(f"{day} 09:15", periods=len(flows), freq="5min", tz=IST)
    return pd.DataFrame({"money_flow": [f * 1e7 for f in flows]}, index=idx)


def test_sector_race_running_totals_latest_session_only():
    inds = {"SBIN": pd.concat([ind("2026-12-10", [9, 9]), ind("2026-12-11", [1, 2, -1])]),
            "HDFCBANK": ind("2026-12-11", [3, 0, 0]),
            "TCS": ind("2026-12-11", [-2, -2, 1])}
    sec = {"SBIN": "Banks", "HDFCBANK": "Banks", "TCS": "IT"}.get
    f = sector_race_frames(inds, sec)
    assert f["times"] == ["09:15", "09:20", "09:25"]
    assert f["series"]["Banks"] == [4.0, 6.0, 5.0] and f["series"]["IT"] == [-2.0, -4.0, -3.0]
    assert sector_race_frames({}, sec) == {"times": [], "series": {}}


def test_ticker_items_newest_first():
    t = lambda h: pd.Timestamp(f"2026-12-11 {h}", tz=IST)  # noqa: E731
    sigs = pd.DataFrame([{"time": t("10:20"), "symbol": "SBIN", "side": "BUY", "entry": 101.5, "stop": 99.2,
                          "strength": "Strong"}])
    feed = pd.DataFrame([{"time": t("11:00"), "symbol": "TCS", "side": "Sell", "value_cr": 12.3, "rvol": 4.2,
                          "price": 3200.0}])
    items = ticker_items(sigs, feed)
    assert items[0]["t"].startswith("🐋 TCS sell ₹12.3 Cr") and items[0]["k"] == "s"
    assert items[1]["t"].startswith("⭐ ▲ BUY SBIN @ ₹101.50") and items[1]["k"] == "b"
    assert ticker_items(None, None) == []


def test_rows_and_pages_build():
    summ = pd.DataFrame([{"symbol": "SBIN", "sector": "Banks", "turnover_cr": 500.0, "net_flow_cr": 102.9,
                          "score": 61, "change_pct": 0.93, "price": 1141.0}])
    b = bubble_rows(summ)
    assert b == [{"s": "SBIN", "sec": "Banks", "t": 500.0, "f": 102.9, "sc": 61.0, "c": 0.93, "p": 1141.0}]
    feed = pd.DataFrame([{"time": pd.Timestamp("2026-12-11 14:05", tz=IST), "symbol": "ITC", "side": "Buy",
                          "value_cr": 25.0, "rvol": 6.0, "price": 302.0}])
    r = radar_rows(feed)
    assert r[0]["m"] == 14 * 60 + 5 and r[0]["hm"] == "14:05"
    for page in (sector_race_html({"times": ["09:15"], "series": {"Banks": [1.0]}}), bubble_pond_html(b),
                 whale_radar_html(r), ticker_html([{"k": "b", "t": "</script><b>x"}])):
        assert page.startswith("<!DOCTYPE html>") and "__DATA__" not in page and "__CSS__" not in page
        assert "</script><b>" not in page                       # data can't break out of the script
