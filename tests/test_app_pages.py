"""Open every page with made-up data (good and broken) and check that nothing breaks."""
from pathlib import Path

import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
HARNESS = str(Path(__file__).with_name("app_harness.py"))
PAGES = ["🌊 Live flow", "📋 Trade calls", "🔍 Deep dive", "🎬 Replay"]


def _open(scenario, monkeypatch, now=None, live=False):
    import pandas as pd
    import streamlit as st
    st.cache_resource.clear()                                          # no candles kept from another test
    st.cache_data.clear()
    monkeypatch.setenv("MFS_TEST_SCENARIO", scenario)
    import mfs.providers as providers
    from mfs.providers.yahoo import YahooProvider
    monkeypatch.setattr(YahooProvider, "get_bars", YahooProvider.get_bars)    # the harness swaps these:
    monkeypatch.setattr(providers, "get_provider", providers.get_provider)    # put them back afterwards
    monkeypatch.setattr(pd, "Timestamp", pd.Timestamp)
    import mfs.livefeed as livefeed
    from mfs.providers.upstox import UpstoxProvider
    monkeypatch.setattr(livefeed, "LiveFeed", livefeed.LiveFeed)
    monkeypatch.setattr(UpstoxProvider, "symbol_map", UpstoxProvider.symbol_map)
    monkeypatch.delenv("MFS_TEST_NOW", raising=False)
    monkeypatch.delenv("MFS_TEST_LIVE", raising=False)
    if now:
        monkeypatch.setenv("MFS_TEST_NOW", now)
    if live:
        monkeypatch.setenv("MFS_TEST_LIVE", "1")
        monkeypatch.setenv("UPSTOX_ANALYTICS_TOKEN", "test-token")
    at = AppTest.from_file(HARNESS, default_timeout=180)
    at.run()
    return at


def _errors(at):
    """Red boxes, apart from the latest-SELL-signal banner (that one is red on purpose)."""
    return [e.value for e in at.error if "**SELL" not in e.value]


def _broken(at):
    return [e.value for e in at.exception] + [w.value for w in at.warning if "couldn't be shown" in w.value]


@pytest.mark.parametrize("scenario", ["ok", "raise", "empty", "short", "flat"])
def test_every_page_opens(scenario, monkeypatch):
    at = _open(scenario, monkeypatch)
    for page in PAGES:
        at.session_state["mode_nav"] = page
        at.run()
        assert not _broken(at), (scenario, page, _broken(at))
        assert not _errors(at), (scenario, page, _errors(at))


def test_page_switcher_keeps_a_page(monkeypatch):
    at = _open("ok", monkeypatch)
    assert at.session_state["mode_nav"] == PAGES[0]
    at.session_state["mode_nav"] = PAGES[2]
    at.run()
    assert at.session_state["_mode_last"] == PAGES[2]
    at.session_state["mode_nav"] = None                                # tapping the selected page again
    at.run()
    assert at.session_state["_mode_last"] == PAGES[2] and not _broken(at)


def test_data_outage_shows_a_note(monkeypatch):
    at = _open("raise", monkeypatch)
    assert any("tries again" in c.value for c in at.caption)


@pytest.mark.parametrize("now", ["2026-12-14 09:16", "2026-12-14 11:00", "2026-12-14 15:28"])
@pytest.mark.parametrize("scenario", ["ok", "short", "flat"])
def test_every_page_in_market_hours_with_live_prices(now, scenario, monkeypatch):
    at = _open(scenario, monkeypatch, now=now, live=True)
    assert any("Live prices" in c.value for c in at.sidebar.caption)
    for page in PAGES:
        at.session_state["mode_nav"] = page
        at.run()
        assert not _broken(at), (now, scenario, page, _broken(at))
        assert not _errors(at), (now, scenario, page, _errors(at))


def test_live_prices_glow_in_market_hours(monkeypatch):
    at = _open("ok", monkeypatch, now="2026-12-14 11:00", live=True)
    html = " ".join(m.value for m in at.markdown)
    assert 'class="ltp-sm live' in html or 'class="ltp live' in html
    at.session_state["mode_nav"] = "🔍 Deep dive"
    at.run()
    assert any('class="ap-hero"' in m.value for m in at.markdown)


def test_no_glow_while_closed(monkeypatch):
    at = _open("ok", monkeypatch, now="2026-12-14 20:00")
    html = " ".join(m.value for m in at.markdown)
    assert 'class="ltp live' not in html and 'class="ltp-sm live' not in html and "ltp-sm" in html
