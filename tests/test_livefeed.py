import json
import struct
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs.livefeed import LiveFeed, decode_feed_response, market_window  # noqa: E402

IST = "Asia/Kolkata"


# --- a tiny Protobuf encoder, enough to build Upstox-style messages
def varint(n: int) -> bytes:
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def fld(num: int, wt: int, payload) -> bytes:
    key = varint((num << 3) | wt)
    if wt == 0:
        return key + varint(payload)
    if wt == 1:
        return key + struct.pack("<d", payload)
    return key + varint(len(payload)) + payload            # wt 2


def ltpc(ltp, ltt, ltq, cp, iep=None) -> bytes:
    msg = fld(1, 1, ltp) + fld(2, 0, ltt) + fld(3, 0, ltq) + fld(4, 1, cp)
    if iep is not None:                                     # google.protobuf.DoubleValue wrapper
        msg += fld(5, 2, fld(1, 1, iep))
    return msg


def response(kind: int, feeds: dict, ts=1765446300000, full=False) -> bytes:
    msg = fld(1, 0, kind)
    for key, lt in feeds.items():
        feed = fld(2, 2, fld(1, 2, fld(1, 2, lt))) if full else fld(1, 2, lt)   # full: FullFeed.marketFF.ltpc
        msg += fld(2, 2, fld(1, 2, key.encode()) + fld(2, 2, feed))
    return msg + fld(3, 0, ts)


def test_decode_ltpc_and_full_feeds():
    buf = response(1, {"NSE_EQ|INE062A01020": ltpc(1141.5, 1765446300000, 25, 1130.0, iep=1141.0),
                       "NSE_EQ|INE002A01018": ltpc(1284.7, 1765446299000, 3, 1279.0)})
    out = decode_feed_response(buf)
    assert out["type"] == "live_feed" and out["ts"] == 1765446300000
    sbin = out["feeds"]["NSE_EQ|INE062A01020"]
    assert sbin == {"ltp": 1141.5, "ltt": 1765446300000, "ltq": 25, "cp": 1130.0}
    full = decode_feed_response(response(0, {"NSE_EQ|X": ltpc(10.5, 1, 1, 10.0)}, full=True))
    assert full["type"] == "initial_feed" and full["feeds"]["NSE_EQ|X"]["ltp"] == 10.5
    info = decode_feed_response(fld(1, 0, 2) + fld(4, 2, b"\x0a\x00") + fld(3, 0, 5))   # market_info, no feeds
    assert info["type"] == "market_info" and info["feeds"] == {}


def test_feed_keeps_latest_price_previous_and_change():
    feed = LiveFeed("tok", {"SBIN": "NSE_EQ|INE062A01020", "RELIANCE": "NSE_EQ|INE002A01018"},
                    clock=lambda: pd.Timestamp("2026-12-14 10:00", tz=IST))
    assert feed.handle(response(0, {"NSE_EQ|INE062A01020": ltpc(1140.0, 1765446300000, 1, 1130.0)})) == 1
    assert feed.handle(response(1, {"NSE_EQ|INE062A01020": ltpc(1141.5, 1765446301000, 5, 1130.0),
                                    "NSE_EQ|UNKNOWN": ltpc(1.0, 1, 1, 1.0)})) == 1          # unknown key ignored
    p = feed.prices()["SBIN"]
    assert p["ltp"] == 1141.5 and p["prev"] == 1140.0 and round(p["chg_pct"], 3) == round(11.5 / 1130 * 100, 3)
    assert p["ltt"].tz is not None and p["age_s"] >= 0
    assert feed.ltp() == {"SBIN": 1141.5} and feed.ticks == 2
    assert feed.handle("text frame") == 0 and feed.handle(b"\xff\xff") == 0                  # junk is ignored
    st = feed.status()
    assert st["stocks"] == 1 and st["subscribed"] == 2 and st["snapshot_at"] is not None


def test_subscription_is_binary_json_ltpc():
    feed = LiveFeed("tok", {"SBIN": "NSE_EQ|INE062A01020"})
    msg = feed.subscribe_message()
    assert isinstance(msg, bytes)
    body = json.loads(msg)
    assert body["method"] == "sub" and body["data"] == {"mode": "ltpc", "instrumentKeys": ["NSE_EQ|INE062A01020"]}


def test_no_token_does_not_start():
    feed = LiveFeed("", {"SBIN": "k"}).start()
    assert feed.state == "no-token" and feed._thread is None and not feed.is_live


def test_market_window():
    assert market_window(pd.Timestamp("2026-12-14 09:30", tz=IST))           # Monday
    assert not market_window(pd.Timestamp("2026-12-14 16:00", tz=IST))
    assert not market_window(pd.Timestamp("2026-12-13 10:00", tz=IST))       # Sunday


def test_connects_subscribes_streams_and_reconnects():
    """End to end against a fake Upstox server: snapshot, live ticks, dropped connection, reconnect."""
    import asyncio
    import threading
    import time

    import pytest
    pytest.importorskip("websockets")
    from websockets.asyncio.server import serve

    connections, subs = [], []

    async def handler(ws):
        connections.append(1)
        subs.append(json.loads(await ws.recv()))                       # the subscription frame
        await ws.send(fld(1, 0, 2) + fld(3, 0, 1))                      # market_info first
        await ws.send(response(0, {"NSE_EQ|S": ltpc(100.0, 1765446300000, 1, 99.0)}))
        for i in range(1, 4):
            await asyncio.sleep(0.05)
            await ws.send(response(1, {"NSE_EQ|S": ltpc(100.0 + i, 1765446300000 + i, 1, 99.0)}))
        if len(connections) == 1:
            return                                                      # drop the first connection
        await asyncio.sleep(5)

    ready, port = threading.Event(), []

    def run_server():
        async def main():
            async with serve(handler, "127.0.0.1", 0) as srv:
                port.append(srv.sockets[0].getsockname()[1])
                ready.set()
                await asyncio.sleep(8)
        asyncio.run(main())

    threading.Thread(target=run_server, daemon=True).start()
    assert ready.wait(5)
    feed = LiveFeed("tok", {"SBIN": "NSE_EQ|S"}, clock=lambda: pd.Timestamp("2026-12-14 10:00", tz=IST))
    feed._authorize = lambda: f"ws://127.0.0.1:{port[0]}"
    feed.start()
    deadline = time.time() + 12
    while time.time() < deadline and not (len(connections) >= 2 and feed.status()["ticks"] >= 8):
        time.sleep(0.1)
    feed.stop()
    assert subs[0]["method"] == "sub" and subs[0]["data"]["instrumentKeys"] == ["NSE_EQ|S"]
    assert len(connections) >= 2                                        # reconnected after the drop
    assert feed.ltp()["SBIN"] == 103.0 and feed.prices()["SBIN"]["prev"] == 102.0
    assert feed.is_live


def test_live_bars_update_and_start_candles():
    from mfs.livefeed import live_bars
    idx = pd.date_range("2026-12-14 09:15", periods=3, freq="5min", tz=IST)        # 9:15, 9:20, 9:25 candles
    df = pd.DataFrame({"open": [100, 101, 102.0], "high": [101, 102, 103.0], "low": [99, 100, 101.0],
                       "close": [101, 102, 102.5], "volume": [1000, 1000, 400.0]}, index=idx)
    ms = lambda hm: int(pd.Timestamp(f"2026-12-14 {hm}", tz=IST).timestamp() * 1000)  # noqa: E731
    ticks = [(ms("09:20:30"), 999.0, 5),                                            # older than the newest candle: ignored
             (ms("09:27:00"), 103.6, 10), (ms("09:28:00"), 100.9, 10), (ms("09:29:10"), 101.5, 10),
             (ms("09:30:05"), 101.7, 20), (ms("09:31:00"), 102.4, 30)]
    out = live_bars(df, ticks, 5, now=pd.Timestamp("2026-12-14 09:31:30", tz=IST))
    assert len(out) == 4 and out.index[-1] == pd.Timestamp("2026-12-14 09:30", tz=IST)
    assert out.loc[idx[-1], ["high", "low", "close"]].tolist() == [103.6, 100.9, 101.5]   # 9:25 candle updated
    assert out.loc[idx[-1], "volume"] == 400.0
    new = out.iloc[-1]
    assert [new["open"], new["high"], new["low"], new["close"], new["volume"]] == [101.7, 102.4, 101.7, 102.4, 50.0]
    assert live_bars(df, [], 5).equals(df)


def test_live_long_bar_day_week_month():
    from mfs.livefeed import live_long_bar
    now = pd.Timestamp("2026-12-16 10:00", tz=IST)                                  # a Wednesday
    ms = lambda hm: int(pd.Timestamp(f"2026-12-16 {hm}", tz=IST).timestamp() * 1000)  # noqa: E731
    ticks = [(ms("09:15:00"), 105.0, 10), (ms("09:40:00"), 110.0, 10), (ms("09:59:00"), 104.0, 5)]

    def frame(days):
        idx = pd.DatetimeIndex([pd.Timestamp(d, tz=IST) for d in days])
        return pd.DataFrame({"open": 100.0, "high": 106.0, "low": 99.0, "close": 101.0, "volume": 1e6}, index=idx)

    day = live_long_bar(frame(["2026-12-15", "2026-12-16"]), ticks, "1d", now)       # today's candle extended
    assert len(day) == 2 and day.iloc[-1][["high", "low", "close", "volume"]].tolist() == [110.0, 99.0, 104.0, 1e6]
    new = live_long_bar(frame(["2026-12-14", "2026-12-15"]), ticks, "1d", now)       # today not published yet
    assert len(new) == 3 and new.index[-1] == pd.Timestamp("2026-12-16", tz=IST)
    assert new.iloc[-1][["open", "high", "low", "close"]].tolist() == [105.0, 110.0, 104.0, 104.0]
    wk = live_long_bar(frame(["2026-12-07", "2026-12-14"]), ticks, "1wk", now)       # Monday = this week
    assert len(wk) == 2 and wk.iloc[-1]["high"] == 110.0
    mo = live_long_bar(frame(["2026-11-01", "2026-12-01"]), ticks, "1mo", now)
    assert len(mo) == 2 and mo.iloc[-1]["close"] == 104.0
    assert live_long_bar(frame(["2026-12-16"]), [], "1d", now).equals(frame(["2026-12-16"]))


def test_feed_records_ticks_and_adds_stocks():
    feed = LiveFeed("tok", {"SBIN": "NSE_EQ|S"}, clock=lambda: pd.Timestamp("2026-12-14 10:00", tz=IST))
    feed.handle(response(0, {"NSE_EQ|S": ltpc(100.0, 1, 1, 99.0)}))                     # snapshot: not a tick
    feed.handle(response(1, {"NSE_EQ|S": ltpc(100.5, 2, 3, 99.0)}))
    feed.handle(response(1, {"NSE_EQ|S": ltpc(100.5, 2, 3, 99.0)}))                     # same tick again: kept once
    assert feed.tick_history("SBIN") == [(2, 100.5, 3)]
    feed.ensure({"SUZLON": "NSE_EQ|Z", "SBIN": "NSE_EQ|S"})
    assert feed.key_map["SUZLON"] == "NSE_EQ|Z" and json.loads(feed.subscribe_message())["data"]["instrumentKeys"] \
        == ["NSE_EQ|S", "NSE_EQ|Z"]
    feed.handle(response(1, {"NSE_EQ|Z": ltpc(55.2, 3, 1, 54.0)}))
    assert feed.ltp()["SUZLON"] == 55.2


def test_fetch_bucket_changes_once_per_candle():
    from mfs.livefeed import fetch_bucket
    t = lambda hms: pd.Timestamp(f"2026-12-14 {hms}", tz=IST)  # noqa: E731  (a Monday)
    assert fetch_bucket(5, t("10:05:10")) == fetch_bucket(5, t("10:04:00"))        # 10:05 candle not published yet
    assert fetch_bucket(5, t("10:05:25")) != fetch_bucket(5, t("10:05:10"))        # fetched again just after close
    assert fetch_bucket(5, t("10:09:59")) == fetch_bucket(5, t("10:05:25"))
    assert fetch_bucket(1, t("10:01:30")) == fetch_bucket(1, t("10:02:10"))        # 1m bars: at most every 3 min
    assert fetch_bucket(5, pd.Timestamp("2026-12-13 10:05", tz=IST)).startswith("closed-")   # Sunday
