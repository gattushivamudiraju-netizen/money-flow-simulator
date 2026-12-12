import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs.river import money_river_html, river_items  # noqa: E402


def test_river_items_split_and_order():
    df = pd.DataFrame({"sector": ["Banks", "IT", "Auto", "FMCG", "Flat"],
                       "net_flow_cr": [682.0, -206.0, -84.0, 53.0, 0.0]})
    outs, ins = river_items(df, "sector", recent={"IT": -12.0, "Banks": 30.0, "FMCG": -2.0})
    # [name, today's crores (positive), last-30-min crores in the stream's own direction]
    assert outs == [["IT", 206.0, 12.0], ["Auto", 84.0, 0.0]]     # IT is still losing money
    assert ins == [["Banks", 682.0, 30.0], ["FMCG", 53.0, -2.0]]  # FMCG has turned around
    assert river_items(df, "sector", top=1) == ([["IT", 206.0, 0.0]], [["Banks", 682.0, 0.0]])


def test_river_html_is_self_contained():
    html = money_river_html([["IT", 206.0, 1.0]], [["Banks", 682.0, 5.0], ["A&B <x>", 1.0, 0.0]], 477.0)
    assert html.startswith("<!DOCTYPE html>") and "requestAnimationFrame" in html
    assert "http" not in html.replace("http://www.w3.org/2000/svg", "")   # no outside downloads
    payload = html.split("const D = ", 1)[1].split(";\n", 1)[0]
    assert json.loads(payload)["ins"][1][0] == "A&B <x>"                # names passed as data, not markup


def test_river_live_and_paused():
    live = money_river_html([["IT", 1.0, 1.0]], [], 1.0, live=True)
    shut = money_river_html([["IT", 1.0, 1.0]], [], 1.0, live=False, paused_note="Market closed")
    assert '"live": true' in live and '"live": false' in shut and '"note": "Market closed"' in shut


def test_river_frames_for_replay():
    from mfs.river import river_frames
    IST = "Asia/Kolkata"
    idx = pd.date_range("2026-12-11 09:15", periods=8, freq="5min", tz=IST)
    a = pd.DataFrame({"money_flow": [1e7] * 8}, index=idx)            # +1 Cr every bar
    b = pd.DataFrame({"money_flow": [-2e7] * 4 + [3e7] * 4}, index=idx)  # sold first, bought later
    fr = river_frames({"A": a, "B": b})
    assert [f["t"] for f in fr][:2] == ["09:15", "09:20"] and len(fr) == 8
    assert fr[0]["outs"] == [["B", 2.0, 2.0]] and fr[0]["ins"] == [["A", 1.0, 1.0]]
    assert fr[-1]["ins"][0] == ["A", 8.0, 6.0] and fr[-1]["ins"][1][0] == "B"     # B crossed to the inflow side
    assert fr[-1]["net"] == 12.0
    grouped = river_frames({"A": a, "B": b}, label_of=lambda s: "Banks")
    assert grouped[-1]["ins"] == [["Banks", 12.0, 14.0]]        # last 30 min: A +6, B -4 +12
    page = money_river_html([], [], 0, live=False, frames=fr)
    assert '"frames": [{"t": "09:15"' in page and money_river_html([], [], 0, live=True, frames=fr).count('"frames": []') == 1
