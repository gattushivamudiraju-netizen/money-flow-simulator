"""Open the deep-dive page with made-up data and check that bad data never breaks it."""
import os
from pathlib import Path

import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
HARNESS = str(Path(__file__).with_name("app_harness.py"))


def _deep_dive(scenario, monkeypatch):
    import streamlit as st
    st.cache_resource.clear()                                          # no candles kept from another test
    monkeypatch.setenv("MFS_TEST_SCENARIO", scenario)
    import mfs.providers as providers
    from mfs.providers.yahoo import YahooProvider
    monkeypatch.setattr(YahooProvider, "get_bars", YahooProvider.get_bars)    # the harness swaps these:
    monkeypatch.setattr(providers, "get_provider", providers.get_provider)    # put them back afterwards
    at = AppTest.from_file(HARNESS, default_timeout=120)
    at.run()
    at.sidebar.radio[0].set_value("Stock deep dive").run()
    return at


def _picker(at):
    found = [r for r in at.radio if r.label == "Candles"]
    return found[0] if found else None


def _broken(at):
    return [e.value for e in at.exception] + [w.value for w in at.warning if "couldn't be shown" in w.value]


def test_day_week_month_candles_and_back(monkeypatch):
    at = _deep_dive("ok", monkeypatch)
    for size in ["1d", "1wk", "1mo", "15m"]:
        _picker(at).set_value(size).run()
        assert not _broken(at), size
    assert at.sidebar.selectbox[0].value == "15m"                   # minute sizes follow the sidebar


def test_failed_day_candles_keep_the_picker(monkeypatch):
    at = _deep_dive("long_raise", monkeypatch)
    _picker(at).set_value("1d").run()
    assert not _broken(at) and not at.error                           # a small note, not a red error
    assert _picker(at) is not None                                     # can still go back to minutes
    _picker(at).set_value("5m").run()
    assert not _broken(at)


def test_data_outage_shows_a_note(monkeypatch):
    at = _deep_dive("raise", monkeypatch)
    assert not _broken(at) and not at.error
    assert any("tries again" in c.value for c in at.caption)
