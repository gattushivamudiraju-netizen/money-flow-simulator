import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs import news as newsmod  # noqa: E402
from mfs.news import NewsFeed, age_text, fresh, parse_upstox  # noqa: E402

IST = "Asia/Kolkata"
MS = int(pd.Timestamp("2026-12-11 09:00", tz=IST).timestamp() * 1000)


def payload(key="NSE_EQ|INE062A01020"):
    return {"status": "success", "data": {key: [
        {"heading": "Older headline", "summary": "s1", "article_link": "https://x/1", "published_time": MS},
        {"heading": "Newer headline", "summary": "s2", "article_link": "https://x/2", "published_time": MS + 3_600_000},
        {"summary": "no heading - skipped"},
    ]}, "metadata": {"page": {"page_number": 1}}}


def test_parse_upstox_newest_first_and_ist():
    out = parse_upstox(payload(), {"NSE_EQ|INE062A01020": "SBIN"})
    items = out["SBIN"]
    assert [i["heading"] for i in items] == ["Newer headline", "Older headline"]
    assert items[0]["link"] == "https://x/2" and str(items[0]["time"].tz) == IST
    assert items[0]["time"].hour == 10
    assert parse_upstox({"data": {"UNKNOWN": []}}, {}) == {}


def test_parse_tolerates_list_shape():
    data = payload()
    data["data"] = [data["data"]]
    assert "SBIN" in parse_upstox(data, {"NSE_EQ|INE062A01020": "SBIN"})


def test_newsfeed_batches_30_and_caches(monkeypatch):
    newsmod._CACHE.clear()
    smap = {f"S{i}": f"NSE_EQ|K{i}" for i in range(65)}
    calls = []

    class Feed(NewsFeed):
        def _get(self, params):
            keys = params["instrument_keys"].split(",")
            calls.append(len(keys))
            return {"data": {k: [{"heading": f"h {k}", "published_time": MS}] for k in keys}}

    f = Feed(token="tok", symbol_map=lambda: smap)
    out = f.get(list(smap))
    assert calls == [30, 30, 5] and len(out) == 65 and out["S7"][0]["heading"] == "h NSE_EQ|K7"
    f.get(list(smap))
    assert calls == [30, 30, 5]                         # second call served from cache
    assert f.source == "Upstox"


def test_fresh_and_age_text():
    now = pd.Timestamp("2026-12-11 12:00", tz=IST)
    items = [{"time": now - pd.Timedelta(hours=2)}, {"time": now - pd.Timedelta(days=3)}, {"time": None}]
    assert len(fresh(items, 24, now)) == 1
    assert age_text(now - pd.Timedelta(minutes=5), now) == "5m ago"
    assert age_text(now - pd.Timedelta(hours=5), now) == "5h ago"
    assert age_text(now - pd.Timedelta(days=3), now) == "08 Dec"
