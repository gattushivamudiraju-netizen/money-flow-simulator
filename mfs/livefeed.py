"""Live prices from the Upstox Market Data Feed V3 (WebSocket), like a broker app.

One connection runs in a background thread. It subscribes to the watchlist in "ltpc" mode (last traded
price, time, quantity and previous close) and keeps the latest price of every stock in memory. Prices
arrive within about a second of each trade.

  market hours (Mon-Fri 9:00-15:40)  stays connected, reconnects by itself if the connection drops
  market closed                      fetches the last prices once, then disconnects

Works with the read-only Upstox Analytics Token. Upstox allows 2 feed connections per user, so the
dashboard keeps a single shared connection (the Telegram bot doesn't use one).

The messages are Protobuf. Only a few fields are needed, so they are decoded here directly from the
wire format (field numbers from Upstox's MarketDataFeedV3.proto), with no generated code:
  FeedResponse: type=1 (0 initial, 1 live, 2 market_info), feeds=2 (map key -> Feed), currentTs=3
  Feed:         ltpc=1, fullFeed=2 (marketFF=1 / indexFF=2, each with ltpc=1)
  LTPC:         ltp=1 (double), ltt=2 (int64 ms), ltq=3 (int64), cp=4 (double)
"""
from __future__ import annotations

import asyncio
import collections
import json
import struct
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import time as dtime

import pandas as pd

IST = "Asia/Kolkata"
AUTHORIZE_URL = "https://api.upstox.com/v3/feed/market-data-feed/authorize"
USER_AGENT = "money-flow-simulator"          # Upstox's firewall rejects the default Python user agent
FEED_TYPES = {0: "initial_feed", 1: "live_feed", 2: "market_info"}


# ---------------------------------------------------------------- protobuf wire decoding
def _varint(buf: bytes, i: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        b = buf[i]
        i += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, i
        shift += 7


def _fields(buf: bytes):
    """Yield (field number, wire type, value) for one Protobuf message."""
    i, n = 0, len(buf)
    while i < n:
        key, i = _varint(buf, i)
        field, wt = key >> 3, key & 7
        if wt == 0:
            val, i = _varint(buf, i)
        elif wt == 1:
            val, i = buf[i:i + 8], i + 8
        elif wt == 2:
            ln, i = _varint(buf, i)
            val, i = buf[i:i + ln], i + ln
        elif wt == 5:
            val, i = buf[i:i + 4], i + 4
        else:                                     # groups (3/4) are not used by this feed
            raise ValueError(f"unsupported wire type {wt}")
        yield field, wt, val


def _ltpc(buf: bytes) -> dict:
    out = {}
    for f, wt, v in _fields(buf):
        if f == 1 and wt == 1:
            out["ltp"] = struct.unpack("<d", v)[0]
        elif f == 2 and wt == 0:
            out["ltt"] = v
        elif f == 3 and wt == 0:
            out["ltq"] = v
        elif f == 4 and wt == 1:
            out["cp"] = struct.unpack("<d", v)[0]
    return out


def _feed(buf: bytes) -> dict:
    for f, wt, v in _fields(buf):
        if f == 1 and wt == 2:                    # ltpc mode
            return _ltpc(v)
        if f == 2 and wt == 2:                    # full mode: FullFeed -> marketFF / indexFF -> ltpc
            for f2, wt2, v2 in _fields(v):
                if f2 in (1, 2) and wt2 == 2:
                    for f3, wt3, v3 in _fields(v2):
                        if f3 == 1 and wt3 == 2:
                            return _ltpc(v3)
    return {}


def decode_feed_response(buf: bytes) -> dict:
    """{"type": "live_feed" | ..., "ts": ms, "feeds": {instrument_key: {"ltp", "ltt", "ltq", "cp"}}}."""
    out = {"type": "initial_feed", "ts": None, "feeds": {}}
    for f, wt, v in _fields(buf):
        if f == 1 and wt == 0:
            out["type"] = FEED_TYPES.get(v, str(v))
        elif f == 2 and wt == 2:                  # map entry: key=1 (string), value=2 (Feed)
            key, feed = None, {}
            for f2, wt2, v2 in _fields(v):
                if f2 == 1 and wt2 == 2:
                    key = v2.decode("utf-8", "replace")
                elif f2 == 2 and wt2 == 2:
                    feed = _feed(v2)
            if key and feed:
                out["feeds"][key] = feed
        elif f == 3 and wt == 0:
            out["ts"] = v
    return out


# ---------------------------------------------------------------- market hours
def market_window(now: pd.Timestamp | None = None) -> bool:
    """Mon-Fri 9:00-15:40 IST: keep the live connection open."""
    now = (now or pd.Timestamp.now(tz=IST)).tz_convert(IST)
    return now.weekday() < 5 and dtime(9, 0) <= now.time() <= dtime(15, 40)


# ---------------------------------------------------------------- the feed
class LiveFeed:
    def __init__(self, token: str, key_map: dict[str, str], clock=None):
        """key_map: {symbol: instrument_key} for the stocks to stream."""
        self.token = (token or "").strip()
        self.key_map = dict(key_map)
        self.sym_of = {k: s for s, k in self.key_map.items()}
        self.clock = clock or (lambda: pd.Timestamp.now(tz=IST))
        self._prices: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.state = "starting"                   # connected | closed-market | reconnecting | error | no-token
        self.error = ""
        self.ticks = 0
        self.last_tick = 0.0                      # time.monotonic() of the newest price
        self.snapshot_at: pd.Timestamp | None = None
        self._ticks: dict[str, collections.deque] = {}   # recent (time ms, price, qty) per stock, for live candles
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws = None

    # ---------------------------------------------------- public
    def start(self) -> "LiveFeed":
        if not self.token or not self.key_map:
            self.state = "no-token" if not self.token else "error"
            self.error = "" if self.token else "No Upstox token"
            return self
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True,
                                            name="upstox-live-feed")
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def prices(self) -> dict[str, dict]:
        """{symbol: {"ltp", "cp", "prev", "chg_pct", "ltt", "age_s"}} - a copy, safe to use anywhere."""
        now = time.monotonic()
        with self._lock:
            return {s: {**p, "age_s": now - p["rx"]} for s, p in self._prices.items()}

    def ltp(self) -> dict[str, float]:
        with self._lock:
            return {s: p["ltp"] for s, p in self._prices.items()}

    def tick_history(self, symbol: str) -> list[tuple[int, float, int]]:
        """Recent ticks of one stock: [(time in ms, price, quantity), ...], oldest first."""
        with self._lock:
            return list(self._ticks.get(symbol, ()))

    def ensure(self, key_map: dict[str, str]) -> None:
        """Start streaming more stocks (e.g. the one open in the deep dive) without reconnecting."""
        new = {s: k for s, k in key_map.items() if s not in self.key_map and k}
        if not new:
            return
        self.key_map.update(new)
        self.sym_of.update({k: s for s, k in new.items()})
        ws, loop = self._ws, self._loop
        if ws is not None and loop is not None and loop.is_running():
            msg = json.dumps({"guid": uuid.uuid4().hex, "method": "sub",
                              "data": {"mode": "ltpc", "instrumentKeys": list(new.values())}}).encode()
            try:
                asyncio.run_coroutine_threadsafe(ws.send(msg), loop)
            except RuntimeError:
                pass                              # the loop is closing; the next connection subscribes to all

    def status(self) -> dict:
        age = time.monotonic() - self.last_tick if self.last_tick else None
        return {"state": self.state, "error": self.error, "stocks": len(self._prices), "ticks": self.ticks,
                "last_tick_age": age, "subscribed": len(self.key_map), "snapshot_at": self.snapshot_at}

    @property
    def is_live(self) -> bool:
        """Connected during market hours and receiving prices."""
        return self.state == "connected" and market_window(self.clock())

    # ---------------------------------------------------- message handling (also used by tests)
    def handle(self, message: bytes) -> int:
        """Apply one WebSocket message. Returns how many prices changed."""
        if not isinstance(message, (bytes, bytearray)):
            return 0
        try:
            msg = decode_feed_response(bytes(message))
        except (ValueError, IndexError, struct.error):
            return 0
        changed = 0
        rx = time.monotonic()
        with self._lock:
            for key, f in msg["feeds"].items():
                sym = self.sym_of.get(key)
                if not sym or not f.get("ltp"):
                    continue
                old = self._prices.get(sym)
                cp = f.get("cp") or (old or {}).get("cp")
                ltt = pd.Timestamp(int(f["ltt"]), unit="ms", tz="UTC").tz_convert(IST) if f.get("ltt") else None
                self._prices[sym] = {
                    "ltp": float(f["ltp"]), "cp": cp, "prev": old["ltp"] if old else None,
                    "chg_pct": (f["ltp"] - cp) / cp * 100 if cp else None, "ltt": ltt, "rx": rx}
                if msg["type"] == "live_feed" and f.get("ltt"):
                    dq = self._ticks.setdefault(sym, collections.deque(maxlen=3000))
                    if not dq or dq[-1][0] != int(f["ltt"]) or dq[-1][1] != float(f["ltp"]):
                        dq.append((int(f["ltt"]), float(f["ltp"]), int(f.get("ltq") or 0)))
                changed += 1
        if changed:
            self.ticks += changed
            self.last_tick = rx
            if self.snapshot_at is None or msg["type"] != "live_feed":
                self.snapshot_at = self.clock()
        return changed

    def subscribe_message(self) -> bytes:
        """Upstox wants the subscription as a binary frame holding JSON."""
        return json.dumps({"guid": uuid.uuid4().hex, "method": "sub",
                           "data": {"mode": "ltpc", "instrumentKeys": list(self.key_map.values())}}).encode()

    # ---------------------------------------------------- connection loop
    def _authorize(self) -> str:
        req = urllib.request.Request(AUTHORIZE_URL, headers={"Authorization": f"Bearer {self.token}",
                                                             "Accept": "application/json",
                                                             "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:                 # show Upstox's own reason, never the token
            try:
                detail = json.loads(exc.read().decode("utf-8"))
                errs = detail.get("errors") or [{}]
                reason = errs[0].get("message") or errs[0].get("errorCode") or ""
            except Exception:
                reason = ""
            raise RuntimeError(f"Upstox feed sign-in refused (HTTP {exc.code}{': ' + reason if reason else ''})") \
                from None
        uri = ((body or {}).get("data") or {}).get("authorized_redirect_uri") or \
              ((body or {}).get("data") or {}).get("authorizedRedirectUri")
        if not uri:
            raise RuntimeError("Upstox did not return a feed address")
        return uri

    async def _run(self) -> None:
        try:
            from websockets.asyncio.client import connect
        except ImportError:                                   # older websockets
            from websockets import connect  # type: ignore
        backoff = 3.0
        last_closed_fetch = 0.0
        while not self._stop.is_set():
            live_hours = market_window(self.clock())
            if not live_hours and self.snapshot_at is not None and time.monotonic() - last_closed_fetch < 1800:
                self.state = "closed-market"                  # last prices already fetched; check again later
                await asyncio.sleep(30)
                continue
            try:
                self.state = "connecting"
                uri = await asyncio.to_thread(self._authorize)
                async with connect(uri, max_size=None, open_timeout=20, ping_interval=20,
                                   user_agent_header=USER_AGENT) as ws:
                    self._loop, self._ws = asyncio.get_running_loop(), ws
                    await ws.send(self.subscribe_message())
                    self.state, self.error, backoff = "connected", "", 3.0
                    started = time.monotonic()
                    while not self._stop.is_set():
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=30)
                        except asyncio.TimeoutError:
                            msg = None
                        if msg is not None:
                            self.handle(msg)
                        if not market_window(self.clock()):
                            # market closed: keep the snapshot of last prices, then disconnect
                            if self._prices or time.monotonic() - started > 20:
                                last_closed_fetch = time.monotonic()
                                self.state = "closed-market"
                                break
                self._ws = None
            except Exception as exc:                          # network, token or server problem
                self._ws = None
                self.state = "reconnecting"
                self.error = f"{type(exc).__name__}: {str(exc)[:120]}"
                await asyncio.sleep(backoff)
                backoff = min(60.0, backoff * 2)


# ---------------------------------------------------------------- live candles
def live_bars(df: pd.DataFrame, ticks: list[tuple[int, float, int]], minutes: int,
              now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Update the chart's candles with live ticks, like a broker chart.

    Ticks inside the newest candle move its high, low and close. Ticks after it build the forming
    candle(s) of the current interval. Candle volume from the API is kept as it is (the feed's
    quantities are per message, so only the new candle's volume comes from ticks).
    """
    if df is None or df.empty or not ticks or minutes <= 0:
        return df
    out = df.copy()
    tz = out.index.tz or IST
    step = pd.Timedelta(minutes=minutes)
    tk = pd.DataFrame(ticks, columns=["ms", "price", "qty"])
    tk["t"] = pd.to_datetime(tk["ms"], unit="ms", utc=True).dt.tz_convert(tz)
    tk = tk[tk["t"] >= out.index[-1]]
    if now is not None:
        tk = tk[tk["t"] <= now.tz_convert(tz) + pd.Timedelta(seconds=5)]
    if tk.empty:
        return out
    tk["bar"] = tk["t"].dt.floor(f"{minutes}min")
    last = out.index[-1]
    for bar, g in tk.groupby("bar", sort=True):
        hi, lo, close = float(g["price"].max()), float(g["price"].min()), float(g["price"].iloc[-1])
        if bar <= last:                                   # still inside the newest candle
            row = out.index[-1]
            out.at[row, "high"] = max(float(out.at[row, "high"]), hi)
            out.at[row, "low"] = min(float(out.at[row, "low"]), lo)
            out.at[row, "close"] = close
        elif bar < last + 400 * step:                     # a new forming candle
            new = pd.DataFrame({"open": [float(g["price"].iloc[0])], "high": [hi], "low": [lo], "close": [close],
                                "volume": [float(g["qty"].sum())]}, index=pd.DatetimeIndex([bar]))
            out = pd.concat([out, new[out.columns.intersection(new.columns)]])
            last = bar
    return out


def live_long_bar(df: pd.DataFrame, ticks: list[tuple[int, float, int]], freq: str,
                  now: pd.Timestamp | None = None) -> pd.DataFrame:
    """Day, week or month candles (freq "1d", "1wk", "1mo", indexed at the period's first day, IST midnight)
    updated with today's live ticks: they move the current candle's high, low and close, or start it when
    the data source hasn't published it yet."""
    if df is None or df.empty or not ticks:
        return df
    now = (now or pd.Timestamp.now(tz=IST)).tz_convert(IST)
    start = now.normalize()
    if freq == "1wk":
        start -= pd.Timedelta(days=now.weekday())
    elif freq == "1mo":
        start = start.replace(day=1)
    out = df.copy()
    tk = pd.DataFrame(ticks, columns=["ms", "price", "qty"])
    tk["t"] = pd.to_datetime(tk["ms"], unit="ms", utc=True).dt.tz_convert(IST)
    tk = tk[(tk["t"] >= now.normalize()) & (tk["t"] <= now + pd.Timedelta(seconds=5))]
    last = out.index[-1].tz_convert(IST)
    if tk.empty or last > start:
        return out
    hi, lo, close = float(tk["price"].max()), float(tk["price"].min()), float(tk["price"].iloc[-1])
    if last == start:                                     # the current candle: extend it
        row = out.index[-1]
        out.at[row, "high"] = max(float(out.at[row, "high"]), hi)
        out.at[row, "low"] = min(float(out.at[row, "low"]), lo)
        out.at[row, "close"] = close
        return out
    new = pd.DataFrame({"open": [float(tk["price"].iloc[0])], "high": [hi], "low": [lo], "close": [close],
                        "volume": [float(tk["qty"].sum())]}, index=pd.DatetimeIndex([start]))
    return pd.concat([out, new[out.columns.intersection(new.columns)]])


def fetch_bucket(minutes: int, now: pd.Timestamp | None = None, settle_s: int = 20, min_every: int = 3) -> str:
    """Label that changes once per candle, used to decide when to fetch candles again.

    During market hours candles are fetched again only after each candle closes (plus a few seconds for the
    API to publish it), and at most every `min_every` minutes. In between, the live price stream keeps the
    newest candle up to date, so data stays fresh without using up the Upstox request limit.
    Outside market hours the label changes every 10 minutes.
    """
    now = (now or pd.Timestamp.now(tz=IST)).tz_convert(IST)
    if not market_window(now):
        return "closed-" + now.floor("10min").isoformat()
    every = max(int(minutes), int(min_every))
    return (now - pd.Timedelta(seconds=settle_s)).floor(f"{every}min").isoformat()
