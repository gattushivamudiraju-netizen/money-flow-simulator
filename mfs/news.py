"""Latest news per stock.

Source: Upstox News API (works with the read-only Analytics Token, no static IP needed),
up to 30 instruments per request. Without an Upstox token, Yahoo Finance news is used.
Results are cached for 10 minutes.

Headlines are shown for context only; the tool does not judge whether news is good or bad.
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd

IST = "Asia/Kolkata"
NEWS_URL = "https://api.upstox.com/v2/news"
_CACHE: dict[tuple, tuple[float, dict]] = {}
_LOCK = threading.Lock()
TTL = 600.0


def _ts(ms) -> pd.Timestamp | None:
    try:
        return pd.Timestamp(int(ms), unit="ms", tz="UTC").tz_convert(IST)
    except (TypeError, ValueError):
        return None


def parse_upstox(payload: dict, key_to_symbol: dict[str, str]) -> dict[str, list[dict]]:
    """Upstox /v2/news JSON -> {symbol: [news items, newest first]}."""
    out: dict[str, list[dict]] = {}
    data = (payload or {}).get("data") or {}
    if isinstance(data, list):                        # tolerate a list of {instrument_key: [...]}
        merged = {}
        for part in data:
            if isinstance(part, dict):
                merged.update(part)
        data = merged
    for key, items in data.items():
        sym = key_to_symbol.get(key)
        if not sym or not isinstance(items, list):
            continue
        rows = []
        for it in items:
            if not isinstance(it, dict) or not it.get("heading"):
                continue
            rows.append({"heading": str(it.get("heading", "")).strip(),
                         "summary": str(it.get("summary") or "").strip(),
                         "link": it.get("article_link") or "",
                         "time": _ts(it.get("published_time"))})
        rows.sort(key=lambda r: r["time"] or pd.Timestamp(0, tz=IST), reverse=True)
        out[sym] = rows
    return out


class NewsFeed:
    def __init__(self, token: str | None = None, symbol_map=None, timeout: float = 15.0):
        self.token = (token if token is not None else os.environ.get("UPSTOX_ANALYTICS_TOKEN", "")).strip()
        self._symbol_map = symbol_map            # callable -> {symbol: instrument_key}
        self.timeout = timeout
        self.last_error = ""                     # short reason when the Upstox call failed

    @property
    def source(self) -> str:
        return "Upstox" if self.token else "Yahoo Finance"

    def _key_map(self) -> dict[str, str]:
        if self._symbol_map is None:
            from .providers.upstox import UpstoxProvider
            self._symbol_map = UpstoxProvider(self.token).symbol_map
        return self._symbol_map()

    def _get(self, params: dict) -> dict:
        url = NEWS_URL + "?" + urllib.parse.urlencode(params, safe="|,")
        req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                   "Authorization": f"Bearer {self.token}",
                                                   "User-Agent": "money-flow-simulator"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _upstox(self, symbols: list[str]) -> dict[str, list[dict]]:
        smap = self._key_map()
        keys = {smap[s.upper()]: s for s in symbols if s.upper() in smap}
        out: dict[str, list[dict]] = {}
        items = list(keys.items())
        for i in range(0, len(items), 30):
            chunk = dict(items[i:i + 30])
            try:
                payload = self._get({"category": "instrument_keys", "instrument_keys": ",".join(chunk),
                                     "page_size": 100})
                out.update(parse_upstox(payload, chunk))
            except urllib.error.HTTPError as e:
                self.last_error = f"Upstox news HTTP {e.code}"
            except Exception as e:  # network or parsing problem
                self.last_error = f"Upstox news: {type(e).__name__}"
        return out

    @staticmethod
    def _yahoo(symbols: list[str]) -> dict[str, list[dict]]:
        out = {}
        try:
            import yfinance as yf
        except ImportError:
            return out
        for s in symbols:
            try:
                raw = yf.Ticker(f"{s}.NS").news or []
            except Exception:
                continue
            rows = []
            for it in raw[:10]:
                c = it.get("content", it) if isinstance(it, dict) else {}
                title = c.get("title") or ""
                if not title:
                    continue
                link = (c.get("canonicalUrl") or {}).get("url") if isinstance(c.get("canonicalUrl"), dict) \
                    else c.get("link", "")
                when = c.get("pubDate") or c.get("providerPublishTime")
                try:
                    t = pd.Timestamp(when, unit="s", tz="UTC") if isinstance(when, (int, float)) \
                        else pd.Timestamp(when)
                    t = (t.tz_localize("UTC") if t.tzinfo is None else t).tz_convert(IST)
                except Exception:
                    t = None
                rows.append({"heading": title, "summary": c.get("summary") or "", "link": link or "", "time": t})
            out[s] = rows
        return out

    def get(self, symbols: list[str]) -> dict[str, list[dict]]:
        """{symbol: [{heading, summary, link, time}, ...]} - newest first, cached 10 minutes."""
        key = (self.source, tuple(sorted(set(symbols))))
        with _LOCK:
            hit = _CACHE.get(key)
            if hit and time.monotonic() - hit[0] < TTL:
                return hit[1]
        if self.token:
            try:
                data = self._upstox(symbols)
            except Exception as e:  # e.g. the instrument list could not load
                self.last_error, data = f"Upstox news: {type(e).__name__}", {}
            missing = [s for s in symbols if not data.get(s)]
            if missing:                              # Yahoo fills stocks Upstox had nothing for
                for s, rows in self._yahoo(missing).items():
                    if rows:
                        data[s] = rows
        else:
            data = self._yahoo(symbols)
        with _LOCK:
            _CACHE[key] = (time.monotonic(), data)
        return data


def fresh(items: list[dict], hours: float = 24, now: pd.Timestamp | None = None) -> list[dict]:
    now = now or pd.Timestamp.now(tz=IST)
    return [n for n in items if n.get("time") is not None and now - n["time"] <= pd.Timedelta(hours=hours)]


def age_text(t: pd.Timestamp | None, now: pd.Timestamp | None = None) -> str:
    if t is None:
        return ""
    now = now or pd.Timestamp.now(tz=IST)
    mins = int((now - t).total_seconds() // 60)
    if mins < 60:
        return f"{max(mins, 0)}m ago"
    if mins < 24 * 60:
        return f"{mins // 60}h ago"
    return f"{t:%d %b}"
