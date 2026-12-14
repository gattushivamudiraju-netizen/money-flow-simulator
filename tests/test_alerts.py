import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mfs.alerting import (AlertConfig, TelegramBot, closed_bars, format_alert, load_state, mark_sent,  # noqa: E402
                          save_state, select_alerts, signal_key)

IST = "Asia/Kolkata"
NOW = pd.Timestamp("2026-12-11 11:00", tz=IST)


def cand(symbol, side, minutes_ago, price=500.0, strength="Strong", rvol=3.0):
    return {"symbol": symbol, "side": side, "time": NOW - pd.Timedelta(minutes=minutes_ago), "price": price,
            "strength": strength, "reasons": "Order block retest + Big buyer print", "rvol": rvol}


def fresh_state():
    return {"date": "2026-12-11", "sent": [], "count": {"BUY": 0, "SELL": 0}}


def test_filters_strong_price_and_age():
    cfg = AlertConfig()
    cands = [
        cand("A", "BUY", 10),                      # ok
        cand("B", "BUY", 10, strength="Normal"),   # not strong
        cand("C", "BUY", 10, price=1500),          # too expensive
        cand("D", "BUY", 90),                      # too old
        cand("E", "SELL", 5),                      # ok
    ]
    got = select_alerts(cands, fresh_state(), NOW, cfg)
    assert sorted(a["symbol"] for a in got) == ["A", "E"]


def test_daily_caps_two_buy_two_sell():
    cfg = AlertConfig()
    cands = [cand(s, "BUY", 20 - i) for i, s in enumerate("ABCD")] + \
            [cand(s, "SELL", 20 - i) for i, s in enumerate("WXYZ")]
    state = fresh_state()
    first = select_alerts(cands, state, NOW, cfg)
    assert [a["symbol"] for a in first if a["side"] == "BUY"] == ["A", "B"]  # earliest first
    assert [a["symbol"] for a in first if a["side"] == "SELL"] == ["W", "X"]
    mark_sent(state, first)
    assert state["count"] == {"BUY": 2, "SELL": 2}
    # caps reached: nothing more today
    assert select_alerts(cands, state, NOW, cfg) == []


def test_no_repeats_and_partial_cap():
    cfg = AlertConfig()
    state = fresh_state()
    a = [cand("A", "BUY", 10)]
    sent = select_alerts(a, state, NOW, cfg)
    mark_sent(state, sent)
    assert select_alerts(a, state, NOW, cfg) == []          # same signal not resent
    more = select_alerts([cand("B", "BUY", 5), cand("C", "BUY", 4)], state, NOW, cfg)
    assert [x["symbol"] for x in more] == ["B"]              # only one BUY slot left


def test_same_candle_prefers_bigger_volume():
    cfg = AlertConfig(max_buy=1)
    got = select_alerts([cand("LOW", "BUY", 10, rvol=2), cand("HIGH", "BUY", 10, rvol=6)], fresh_state(), NOW, cfg)
    assert [g["symbol"] for g in got] == ["HIGH"]


def test_strong_only_off_allows_normal():
    cfg = AlertConfig(strong_only=False)
    got = select_alerts([cand("B", "BUY", 10, strength="Normal")], fresh_state(), NOW, cfg)
    assert len(got) == 1


def test_state_resets_each_day(tmp_path):
    p = tmp_path / "s.json"
    st = fresh_state()
    mark_sent(st, [cand("A", "BUY", 5)])
    save_state(p, st)
    assert load_state(p, date(2026, 12, 11))["count"]["BUY"] == 1
    assert load_state(p, date(2026, 12, 12))["count"] == {"BUY": 0, "SELL": 0}
    (tmp_path / "bad.json").write_text("not json")
    assert load_state(tmp_path / "bad.json", date(2026, 12, 11))["sent"] == []


def test_closed_bars_drops_forming_candle():
    idx = pd.date_range("2026-12-11 10:40", periods=4, freq="5min", tz=IST)  # 10:40..10:55
    df = pd.DataFrame({"close": [1, 2, 3, 4]}, index=idx)
    out = closed_bars(df, pd.Timestamp("2026-12-11 10:58", tz=IST), 5)
    assert list(out["close"]) == [1, 2, 3]  # 10:55 bar ends 11:00, still forming


def test_format_and_key():
    cfg = AlertConfig()
    a = cand("HDFCBANK", "BUY", 10, price=862.4)
    msg = format_alert(a, cfg)
    assert "BUY" in msg and "HDFCBANK" in msg and "₹862.40" in msg and "10:50 IST" in msg
    assert signal_key("X", "SELL", a["time"]) == "X|SELL|2026-12-11 10:50"


def test_config_from_env(monkeypatch):
    monkeypatch.setenv("ALERT_MAX_PRICE", "750")
    monkeypatch.setenv("ALERT_MAX_BUY", "3")
    monkeypatch.setenv("ALERT_STRONG_ONLY", "false")
    cfg = AlertConfig.from_env()
    assert cfg.max_price == 750 and cfg.max_buy == 3 and cfg.max_sell == 2 and cfg.strong_only is False


def test_telegram_requires_token_and_chat():
    import pytest
    with pytest.raises(ValueError):
        TelegramBot("")
    with pytest.raises(ValueError):
        TelegramBot("123:abc").send("hi")   # no chat id yet


def test_telegram_response_check():
    import pytest
    assert TelegramBot.check_response({"ok": True, "result": {}})["ok"]
    with pytest.raises(RuntimeError, match="TELEGRAM_BOT_TOKEN"):
        TelegramBot.check_response({"ok": False, "description": "Unauthorized"})
    with pytest.raises(RuntimeError, match="TELEGRAM_CHAT_ID"):
        TelegramBot.check_response({"ok": False, "description": "Bad Request: chat not found"})


def test_find_chat_id_and_send(monkeypatch):
    bot = TelegramBot("123:abc")
    calls = []

    def fake_call(method, payload=None):
        calls.append((method, payload))
        if method == "getUpdates":
            return {"ok": True, "result": [
                {"message": {"chat": {"id": -100, "type": "group"}}},
                {"message": {"chat": {"id": 555, "type": "private"}}},
            ]}
        return {"ok": True}

    monkeypatch.setattr(bot, "_call", fake_call)
    assert bot.find_chat_id() == "555"
    bot.chat_id = "555"
    assert bot.send("<b>x</b>") == "Sent to Telegram"
    assert calls[-1][0] == "sendMessage" and calls[-1][1]["chat_id"] == "555"
    assert calls[-1][1]["parse_mode"] == "HTML"


def test_alert_message_is_safe_html():
    a = cand("M&M", "SELL", 5)
    a["reasons"] = "VWAP loss + outflow <test>"
    msg = format_alert(a, AlertConfig())
    assert "M&amp;M" in msg and "&lt;test&gt;" in msg and "<b>SELL" in msg


def test_scan_skips_a_bad_stock(monkeypatch):
    """One stock with broken candles is skipped; the others are still scanned."""
    import numpy as np
    import pandas as pd

    import alerts
    from mfs.alerting import AlertConfig

    idx = pd.date_range("2026-12-15 09:15", periods=60, freq="5min", tz="Asia/Kolkata")
    c = 100 + np.random.default_rng(3).normal(0, 1, len(idx)).cumsum()
    good = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1e5}, index=idx)
    bad = good.copy()
    bad["close"] = "x"                                   # nonsense values

    class Fake:
        name = "fake"
        last_note = ""

        def get_bars(self, symbols, interval="5m", period="5d"):
            return {"BAD": bad, "GOOD": good}

    seen = []
    real = alerts.add_indicators
    monkeypatch.setattr(alerts, "get_provider", lambda name="auto": Fake())
    monkeypatch.setattr(alerts, "add_indicators", lambda df: seen.append(len(df)) or real(df))
    alerts.scan(AlertConfig.from_env(), pd.Timestamp("2026-12-15 15:00", tz="Asia/Kolkata"))
    assert seen                                         # GOOD was analysed although BAD failed
