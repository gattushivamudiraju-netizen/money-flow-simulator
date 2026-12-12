import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs.river import money_river_html, river_items  # noqa: E402


def test_river_items_split_and_order():
    df = pd.DataFrame({"sector": ["Banks", "IT", "Auto", "FMCG", "Flat"],
                       "net_flow_cr": [682.0, -206.0, -84.0, 53.0, 0.0]})
    outs, ins = river_items(df, "sector")
    assert outs == [["IT", 206.0], ["Auto", 84.0]]          # biggest outflow first, as positive crores
    assert ins == [["Banks", 682.0], ["FMCG", 53.0]]
    assert river_items(df, "sector", top=1) == ([["IT", 206.0]], [["Banks", 682.0]])


def test_river_html_is_self_contained():
    html = money_river_html([["IT", 206.0]], [["Banks", 682.0], ["A&B <x>", 1.0]], 477.0)
    assert html.startswith("<!DOCTYPE html>") and "requestAnimationFrame" in html
    assert "http" not in html.replace("http://www.w3.org/2000/svg", "")   # no outside downloads
    payload = html.split("const D = ", 1)[1].split(";\n", 1)[0]
    assert json.loads(payload)["ins"][1][0] == "A&B <x>"                # names passed as data, not markup
