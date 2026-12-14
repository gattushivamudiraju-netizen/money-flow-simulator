"""Upstox market data using the read-only Analytics Token (free, 1-year validity).

Generate the token at account.upstox.com/developer/apps -> Analytics tab and put it in
.env (UPSTOX_ANALYTICS_TOKEN=...) or as a GitHub / Streamlit secret.
The token is read-only: it cannot place or change orders.

Upstox allows this data for your own private use only. Keep any online copy of
the dashboard private.
"""
from __future__ import annotations

import gzip
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from .base import IST, DataProvider, normalize

API = "https://api.upstox.com/v3/historical-candle"
INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
CACHE = Path(".cache") / "upstox_nse_eq.json"
_PERIOD_DAYS = {"1d": 1, "5d": 5, "7d": 7, "1mo": 30, "59d": 59, "3mo": 90}


def _interval(interval: str) -> tuple[str, int]:
    m = re.fullmatch(r"(\d+)(m|h|d)", interval.strip())
    if not m:
        raise ValueError(f"Unsupported interval {interval!r}")
    n, u = int(m.group(1)), m.group(2)
    return {"m": "minutes", "h": "hours", "d": "days"}[u], n


def parse_candles(payload: dict) -> pd.DataFrame:
    """Upstox candle JSON -> DataFrame (timestamp, open, high, low, close, volume, oi)."""
    candles = (payload or {}).get("data", {}).get("candles", []) or []
    if not candles:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df = pd.DataFrame([c[:6] for c in candles], columns=["time", "open", "high", "low", "close", "volume"])
    df.index = pd.to_datetime(df.pop("time"), utc=True)
    return df


def build_symbol_map(instruments: list[dict]) -> dict[str, str]:
    """trading_symbol -> instrument_key for NSE cash-market equities."""
    out = {}
    for ins in instruments:
        if ins.get("segment") == "NSE_EQ" and ins.get("instrument_type") == "EQ":
            sym, key = ins.get("trading_symbol"), ins.get("instrument_key")
            if sym and key:
                out[sym.upper()] = key
    return out


class UpstoxProvider(DataProvider):
    name = "Upstox"

    def __init__(self, token: str, timeout: float = 20.0, workers: int = 6):
        if not token:
            raise ValueError("UPSTOX_ANALYTICS_TOKEN is not set")
        self.token = token.strip()
        self.timeout = timeout
        self.workers = workers
        self._symbols: dict[str, str] | None = None
        # past sessions never change, so they are downloaded once per day and reused;
        # each refresh then only fetches today's candles (halves the Upstox requests)
        self._hist_cache: dict[tuple, pd.DataFrame] = {}
        self._hist_short: dict[tuple, tuple[float, pd.DataFrame]] = {}   # missing the last session: retry later

    # ------------------------------------------------------------ http
    def _get_json(self, url: str, auth: bool = True) -> dict:
        headers = {"Accept": "application/json", "User-Agent": "money-flow-simulator"}
        if auth:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(url, headers=headers)
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                if raw[:2] == b"\x1f\x8b":
                    raw = gzip.decompress(raw)
                return json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < 2:      # rate limited: back off and retry
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if exc.code in (401, 403):
                    raise RuntimeError("Upstox rejected the token (check UPSTOX_ANALYTICS_TOKEN)") from None
                raise
        raise RuntimeError("Upstox: too many retries")

    # ------------------------------------------------------------ instruments
    def symbol_map(self) -> dict[str, str]:
        if self._symbols is not None:
            return self._symbols
        if CACHE.exists() and time.time() - CACHE.stat().st_mtime < 24 * 3600:
            try:
                self._symbols = json.loads(CACHE.read_text(encoding="utf-8"))
                return self._symbols
            except ValueError:
                pass
        data = self._get_json(INSTRUMENTS_URL, auth=False)
        self._symbols = build_symbol_map(data if isinstance(data, list) else [])
        try:
            CACHE.parent.mkdir(exist_ok=True)
            CACHE.write_text(json.dumps(self._symbols), encoding="utf-8")
        except OSError:
            pass
        return self._symbols

    # ------------------------------------------------------------ candles
    def _bars_for(self, key: str, unit: str, n: int, days: int) -> pd.DataFrame:
        enc = urllib.parse.quote(key, safe="")
        today = pd.Timestamp.now(tz=IST).date()
        frames = []
        # past sessions (historical endpoint), then today's session (intraday endpoint)
        if days > 1 or unit == "days":
            cal_days = max(int(days * 1.6) + 3, 5)
            start = today - timedelta(days=min(cal_days, 31 if unit == "minutes" and n <= 15 else 90))
            end = today - timedelta(days=1)
            ck = (key, unit, n, start, end)
            hist = self._hist_cache.get(ck)
            short = self._hist_short.get(ck)
            if hist is None and short is not None and time.time() < short[0]:
                hist = short[1]                  # asked recently and still short: don't ask again yet
            if hist is None:
                hist = parse_candles(self._get_json(f"{API}/{enc}/{unit}/{n}/{end:%Y-%m-%d}/{start:%Y-%m-%d}"))
                # Remember the answer only once it reaches the last weekday asked for. Right after midnight
                # Upstox may not have the previous session yet; caching that would hide it until the next day.
                last_wd = end
                while last_wd.weekday() >= 5:
                    last_wd -= timedelta(days=1)
                if hist.empty or hist.index[-1].tz_convert(IST).date() < last_wd:
                    # still short: ask once more up to today (in case the end date isn't counted), all IST dates
                    try:
                        more = parse_candles(self._get_json(
                            f"{API}/{enc}/{unit}/{n}/{today:%Y-%m-%d}/{start:%Y-%m-%d}"))
                        if not more.empty:
                            hist = more[more.index.tz_convert(IST).date < today]   # today comes from intraday
                    except RuntimeError:
                        raise
                    except Exception:
                        pass
                if not hist.empty and hist.index[-1].tz_convert(IST).date() >= last_wd:
                    if len(self._hist_cache) > 2000:
                        self._hist_cache.clear()
                    self._hist_cache[ck] = hist
                    self._hist_short.pop(ck, None)
                else:                            # ask again in 15 minutes (keeps within Upstox's request limits)
                    if len(self._hist_short) > 2000:
                        self._hist_short.clear()
                    self._hist_short[ck] = (time.time() + 15 * 60, hist)
            frames.append(hist)
        frames.append(parse_candles(self._get_json(f"{API}/intraday/{enc}/{unit}/{n}")))
        frames = [f for f in frames if not f.empty]
        if not frames:
            return pd.DataFrame()
        df = normalize(pd.concat(frames))
        # keep only the last `days` trading sessions
        sessions = sorted(set(df.index.date))[-days:]
        return df[[d in sessions for d in df.index.date]]

    def get_bars(self, symbols: list[str], interval: str = "5m", period: str = "5d") -> dict[str, pd.DataFrame]:
        unit, n = _interval(interval)
        days = _PERIOD_DAYS.get(period) or int(re.sub(r"\D", "", period) or 5)
        smap = self.symbol_map()
        jobs = {s: smap.get(s.upper()) for s in symbols}

        def fetch(item):
            sym, key = item
            if not key:
                return sym, None
            try:
                return sym, self._bars_for(key, unit, n, days)
            except RuntimeError:
                raise                      # bad token: stop everything
            except Exception:
                return sym, None

        out: dict[str, pd.DataFrame] = {}
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            for sym, df in pool.map(fetch, jobs.items()):
                if df is not None and not df.empty:
                    out[sym] = df
        return out


class FallbackProvider(DataProvider):
    """Try the primary source; fill any missing symbols from the backup."""

    def __init__(self, primary: DataProvider, backup: DataProvider):
        self.primary, self.backup = primary, backup
        self.name = f"{primary.name} (backup: {backup.name})"
        self.last_note = ""
        self.last_info = ""          # small grey note: the backup filled in a session

    def get_bars(self, symbols, interval="5m", period="5d"):
        try:
            out = self.primary.get_bars(symbols, interval, period)
            self.last_note = ""
        except Exception as exc:
            out, self.last_note = {}, f"{self.primary.name} failed ({exc}); used {self.backup.name}"
        # Upstox publishes the previous session's candles late (overnight its intraday endpoint is already
        # empty for the new day), so it can still end on an older session. Ask the backup for those too.
        latest = expected_session()
        self.last_info = ""
        missing = [s for s in symbols if s not in out]
        stale = [s for s in symbols if s in out and out[s].index[-1].tz_convert(IST).date() < latest]
        if missing or stale:
            try:
                extra = self.backup.get_bars(missing + stale, interval, period)
            except Exception:
                extra = {}
            newer = 0
            for s, df in (extra or {}).items():
                if df is None or df.empty:
                    continue
                if s not in out:
                    out[s] = df
                elif df.index[-1] > out[s].index[-1]:
                    out[s], newer = df, newer + 1
            if newer:
                self.last_info = (f"{newer} stock{'s' if newer != 1 else ''}: {latest:%a %d %b} candles from "
                                  f"{self.backup.name}, as {self.primary.name} didn't return that session")
        return out


def expected_session(now: pd.Timestamp | None = None) -> date:
    """The newest trading session that should have candles by now: today from 9:15 IST on a weekday,
    otherwise the weekday before (exchange holidays aren't known here)."""
    now = (now or pd.Timestamp.now(tz=IST)).tz_convert(IST)
    d = now.date()
    if now.weekday() >= 5 or now.hour * 60 + now.minute < 9 * 60 + 15:
        d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d
