import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs.providers import get_provider  # noqa: E402
from mfs.providers.base import DataProvider  # noqa: E402
from mfs.providers.upstox import (FallbackProvider, UpstoxProvider, _interval, build_symbol_map,  # noqa: E402
                                  parse_candles)


def candle(ts, o=100.0, v=1000):
    return [ts, o, o + 1, o - 1, o + 0.5, v, 0]


def test_interval_parsing():
    assert _interval("5m") == ("minutes", 5)
    assert _interval("1h") == ("hours", 1)
    with pytest.raises(ValueError):
        _interval("weekly")


def test_parse_candles_order_and_tz():
    payload = {"status": "success", "data": {"candles": [
        candle("2026-12-11T09:20:00+05:30", 101), candle("2026-12-11T09:15:00+05:30", 100)]}}
    df = parse_candles(payload)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert df.loc[pd.Timestamp("2026-12-11 09:15", tz="Asia/Kolkata"), "open"] == 100
    assert parse_candles({"data": {"candles": []}}).empty


def test_symbol_map_only_nse_equities():
    m = build_symbol_map([
        {"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "SBIN", "instrument_key": "NSE_EQ|INE062A01020"},
        {"segment": "NSE_EQ", "instrument_type": "EQ", "trading_symbol": "M&M", "instrument_key": "NSE_EQ|INE101A01026"},
        {"segment": "NSE_FO", "instrument_type": "FUT", "trading_symbol": "SBIN FUT", "instrument_key": "NSE_FO|1"},
        {"segment": "NSE_EQ", "instrument_type": "BE", "trading_symbol": "XYZ", "instrument_key": "NSE_EQ|2"},
    ])
    assert m == {"SBIN": "NSE_EQ|INE062A01020", "M&M": "NSE_EQ|INE101A01026"}


class FakeUpstox(UpstoxProvider):
    """Upstox provider with canned HTTP answers."""

    def __init__(self, fail_token=False):
        super().__init__("token-123")
        self._symbols = {"SBIN": "NSE_EQ|INE062A01020", "M&M": "NSE_EQ|INE101A01026"}
        self.urls = []
        self.fail_token = fail_token

    def _get_json(self, url, auth=True):
        self.urls.append(url)
        if self.fail_token:
            raise RuntimeError("Upstox rejected the token (check UPSTOX_ANALYTICS_TOKEN)")
        if "/intraday/" in url:
            return {"data": {"candles": [candle("2026-12-11T09:20:00+05:30", 102),
                                         candle("2026-12-11T09:15:00+05:30", 101)]}}
        # historical: three past sessions, newest first, with a duplicate of today
        return {"data": {"candles": [
            candle("2026-12-10T15:25:00+05:30", 99), candle("2026-12-09T15:25:00+05:30", 98),
            candle("2026-12-08T15:25:00+05:30", 97)]}}


def test_get_bars_combines_history_and_today_and_trims_sessions(monkeypatch):
    p = FakeUpstox()
    out = p.get_bars(["SBIN", "UNKNOWN"], "5m", "5d")
    assert list(out) == ["SBIN"]                       # unknown symbol skipped
    df = out["SBIN"]
    assert df.index.is_monotonic_increasing
    assert str(df.index.tz) == "Asia/Kolkata"
    assert df.index[-1] == pd.Timestamp("2026-12-11 09:20", tz="Asia/Kolkata")
    assert len(set(df.index.date)) == 4                 # 3 past sessions + today
    assert any("%7C" in u and "/minutes/5/" in u for u in p.urls)   # pipe is URL-encoded

    one_day = p._bars_for("NSE_EQ|INE062A01020", "minutes", 5, 1)
    assert set(one_day.index.date) == {pd.Timestamp("2026-12-11").date()}


def test_bad_token_raises_and_fallback_uses_backup():
    class Backup(DataProvider):
        name = "Yahoo"

        def get_bars(self, symbols, interval="5m", period="5d"):
            idx = pd.date_range("2026-12-11 09:15", periods=2, freq="5min", tz="Asia/Kolkata")
            return {s: pd.DataFrame({"open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}, index=idx)
                    for s in symbols}

    with pytest.raises(RuntimeError):
        FakeUpstox(fail_token=True).get_bars(["SBIN"])
    fb = FallbackProvider(FakeUpstox(fail_token=True), Backup())
    out = fb.get_bars(["SBIN", "M&M"])
    assert set(out) == {"SBIN", "M&M"} and "failed" in fb.last_note
    # healthy primary: only the missing symbol goes to the backup
    fb2 = FallbackProvider(FakeUpstox(), Backup())
    out2 = fb2.get_bars(["SBIN", "NOTONUPSTOX"])
    assert out2["SBIN"]["open"].iloc[-1] == 102 and "NOTONUPSTOX" in out2


def test_provider_selection(monkeypatch):
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    assert get_provider("auto").name == "Yahoo Finance"
    assert get_provider("yahoo").name == "Yahoo Finance"
    with pytest.raises(RuntimeError):
        get_provider("upstox")
    monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "abc")
    assert get_provider("yahoo").name.startswith("Upstox")       # old .env value still switches
    assert get_provider("auto").name.startswith("Upstox")
    assert get_provider("yahoo-only").name == "Yahoo Finance"


def test_history_is_cached_and_only_today_refetched():
    from datetime import timedelta
    last_wd = pd.Timestamp.now(tz="Asia/Kolkata").normalize() - timedelta(days=1)
    while last_wd.weekday() >= 5:
        last_wd -= timedelta(days=1)

    class Full(FakeUpstox):                              # history that reaches the last weekday
        def _get_json(self, url, auth=True):
            if "/intraday/" in url:
                return super()._get_json(url, auth)
            self.urls.append(url)
            return {"data": {"candles": [candle((last_wd + timedelta(hours=15, minutes=25)).isoformat(), 99)]}}

    p = Full()
    p.get_bars(["SBIN", "M&M"], "5m", "5d")
    first = len(p.urls)
    p.get_bars(["SBIN", "M&M"], "5m", "5d")
    second = len(p.urls) - first
    assert first == 4 and second == 2                       # 2nd refresh: intraday only
    assert all("/intraday/" in u for u in p.urls[first:])


def test_expected_session():
    from mfs.providers.upstox import expected_session
    ist = "Asia/Kolkata"
    assert str(expected_session(pd.Timestamp("2026-12-15 04:11", tz=ist))) == "2026-12-14"   # Tue night -> Mon
    assert str(expected_session(pd.Timestamp("2026-12-14 08:00", tz=ist))) == "2026-12-11"   # Mon early -> Fri
    assert str(expected_session(pd.Timestamp("2026-12-14 10:00", tz=ist))) == "2026-12-14"
    assert str(expected_session(pd.Timestamp("2026-12-13 12:00", tz=ist))) == "2026-12-11"   # Sunday -> Fri


def test_fallback_replaces_old_session_with_newer_backup():
    class Stale(DataProvider):
        name = "Upstox"

        def get_bars(self, symbols, interval="5m", period="5d"):
            idx = pd.date_range("2020-01-03 15:00", periods=2, freq="5min", tz="Asia/Kolkata")
            return {s: pd.DataFrame({"open": 1.0, "high": 1, "low": 1, "close": 1, "volume": 1}, index=idx)
                    for s in symbols}

    class Fresh(DataProvider):
        name = "Yahoo"

        def get_bars(self, symbols, interval="5m", period="5d"):
            idx = pd.date_range(pd.Timestamp.now(tz="Asia/Kolkata").floor("5min"), periods=2, freq="5min")
            return {s: pd.DataFrame({"open": 2.0, "high": 2, "low": 2, "close": 2, "volume": 1}, index=idx)
                    for s in symbols if s != "OLDONLY"}

    fb = FallbackProvider(Stale(), Fresh())
    out = fb.get_bars(["SBIN", "OLDONLY"])
    assert out["SBIN"]["open"].iloc[-1] == 2.0           # newer session from the backup
    assert out["OLDONLY"]["open"].iloc[-1] == 1.0        # backup had nothing: keep what Upstox gave
    assert "didn't return" in fb.last_info and fb.last_note == ""


def test_incomplete_history_is_asked_again():
    """If Upstox's history doesn't reach the last weekday yet (just after midnight), don't remember it."""
    from datetime import timedelta
    today = pd.Timestamp.now(tz="Asia/Kolkata").normalize()
    last_wd = today - timedelta(days=1)
    while last_wd.weekday() >= 5:
        last_wd -= timedelta(days=1)

    class Hist(FakeUpstox):
        newest = last_wd - timedelta(days=7)

        def _get_json(self, url, auth=True):
            self.urls.append(url)
            if "/intraday/" in url:
                return {"data": {"candles": []}}
            return {"data": {"candles": [candle((self.newest + timedelta(hours=15, minutes=25)).isoformat(), 99)]}}

    p = Hist()
    p._bars_for("NSE_EQ|X", "minutes", 5, 5)
    p._bars_for("NSE_EQ|X", "minutes", 5, 5)
    hist_urls = [u for u in p.urls if "/intraday/" not in u]
    assert len(hist_urls) == 2                                       # short: asked once more up to today,
    assert f"/{today:%Y-%m-%d}/" in hist_urls[1]                     # then not again for 15 minutes
    p._hist_short = {k: (0, v[1]) for k, v in p._hist_short.items()}  # 15 minutes later
    p._bars_for("NSE_EQ|X", "minutes", 5, 5)
    assert len([u for u in p.urls if "/intraday/" not in u]) == 4    # asked again

    class EndExclusive(Hist):                                        # Monday only when asked up to today
        def _get_json(self, url, auth=True):
            if "/intraday/" not in url and f"/{today:%Y-%m-%d}/" in url:
                self.urls.append(url)
                return {"data": {"candles": [candle((last_wd + timedelta(hours=15, minutes=25)).isoformat(), 98)]}}
            return super()._get_json(url, auth)

    df = EndExclusive()._bars_for("NSE_EQ|X", "minutes", 5, 5)
    assert df.index[-1].date() == last_wd.date()
    p.newest, p.urls, p._hist_short = last_wd, [], {}
    p._bars_for("NSE_EQ|X", "minutes", 5, 5)
    df = p._bars_for("NSE_EQ|X", "minutes", 5, 5)
    assert sum("/intraday/" not in u for u in p.urls) == 1          # complete: remembered
    assert df.index[-1].date() == last_wd.date()
