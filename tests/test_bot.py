import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from mfs.telegram_bot import Scanner, _chunks, handle_update, market_open, reply_for  # noqa: E402
from test_engine import bars, random_session  # noqa: E402

IST = "Asia/Kolkata"


def session_with_big_buy(day, seed, base=100.0):
    """Quiet morning, then a huge green bar closing at its high (Strong BUY: VWAP reclaim + big print)."""
    prior = random_session("2026-12-10", seed=seed)
    rows = [[base, base + 0.2, base - 0.2, base - 0.1, 10_000]] * 10
    rows += [[base - 0.1, base, base - 1, base - 0.9, 12_000]] * 3
    rows += [[base - 0.9, base + 1.5, base - 0.9, base + 1.5, 80_000]]
    rows += [[base + 1.5, base + 1.7, base + 1.4, base + 1.6, 10_000]] * 3
    return pd.concat([prior * (base / 100), bars(rows, start=f"{day} 09:15")])


class FakeProvider:
    name = "FakeData"

    def __init__(self):
        self.calls = 0
        self.data = {
            "SBIN": session_with_big_buy("2026-12-11", 1, 100.0),
            "TATAPOWER": session_with_big_buy("2026-12-11", 2, 400.0),
            "HDFCBANK": session_with_big_buy("2026-12-11", 3, 1500.0),   # above ₹1,000 -> excluded from /scan
        }

    def get_bars(self, symbols, interval="5m", period="5d"):
        self.calls += 1
        return {s: self.data[s] for s in symbols if s in self.data}


class FakeBot:
    def __init__(self):
        self.chat_id = "999"
        self.sent = []

    def send(self, text):
        self.sent.append((self.chat_id, text))
        return "Sent"


LIVE = pd.Timestamp("2026-12-11 10:40", tz=IST)        # 30 min after the big bar (10:20)
CLOSED = pd.Timestamp("2026-12-12 19:00", tz=IST)      # Saturday evening


def scanner(clock=LIVE, **kw):
    return Scanner(provider=FakeProvider(), clock=lambda: clock, **kw)


def test_market_open():
    assert market_open(LIVE)
    assert not market_open(CLOSED)
    assert not market_open(pd.Timestamp("2026-12-11 08:00", tz=IST))


def test_scan_live_shows_strong_buys_under_price_limit():
    text = scanner().scan()
    assert "Strong BUY" in text and "SBIN" in text and "TATAPOWER" in text
    assert "HDFCBANK" not in text                     # over ₹1,000
    assert "last 60 min" in text and "FakeData" in text
    assert "not investment advice" in text.lower()


def test_scan_respects_lookback_and_market_closed():
    late = scanner(clock=pd.Timestamp("2026-12-11 14:00", tz=IST))
    assert "No <b>Strong</b> signals right now" in late.scan()   # signal is older than 60 min
    closed = scanner(clock=CLOSED).scan()
    assert "market closed" in closed and "Fri 11 Dec" in closed and "SBIN" in closed


def test_stock_details_and_unknown_symbol():
    s = scanner()
    text = s.stock("sbin")
    assert "<b>SBIN</b>" in text and "Latest signal" in text and "BUY" in text and "score" in text
    assert "No data for" in s.stock("NOTREAL")


def test_top_lists_inflows_and_outflows():
    text = scanner().top()
    assert "Top inflows" in text and "Top outflows" in text and "HDFCBANK" in text


def test_cache_avoids_repeat_fetches():
    s = scanner()
    s.scan()
    s.top()
    s.stock("SBIN")
    assert s.provider.calls == 1


def test_reply_for_commands():
    s = scanner()
    assert "/scan" in reply_for("/help", s) and "₹1,000" in reply_for("/start", s)
    assert "Strong BUY" in reply_for("/scan@Hishiva_bot", s)
    assert "<b>SBIN</b>" in reply_for("/scan SBIN", s)
    assert "<b>SBIN</b>" in reply_for("sbin", s)          # plain symbol works
    assert "Top inflows" in reply_for("/top", s)
    assert "didn't understand" in reply_for("/buyeverything now", s)


def test_handle_update_only_answers_owner():
    s, bot = scanner(), FakeBot()
    stranger = {"message": {"chat": {"id": 123}, "text": "/scan"}}
    assert handle_update(stranger, bot, s, "555") is False and bot.sent == []
    mine = {"message": {"chat": {"id": 555}, "text": "/scan"}}
    assert handle_update(mine, bot, s, "555") is True
    assert bot.sent[0] == ("555", "⏳ Scanning…")
    assert "Strong BUY" in bot.sent[-1][1]
    assert bot.chat_id == "999"                           # restored afterwards


def test_handle_update_reports_errors():
    class Broken(FakeProvider):
        def get_bars(self, *a, **k):
            raise RuntimeError("Upstox down")
    s, bot = Scanner(provider=Broken(), clock=lambda: LIVE), FakeBot()
    handle_update({"message": {"chat": {"id": 5}, "text": "/top"}}, bot, s, "5")
    assert "Something went wrong" in bot.sent[-1][1]


def test_chunks_split_long_messages():
    text = "\n".join(f"line {i} " + "x" * 50 for i in range(200))
    parts = _chunks(text, limit=1000)
    assert len(parts) > 1 and all(len(p) <= 1000 for p in parts)


def test_webhook_server_end_to_end(monkeypatch):
    import bot as botmod
    from mfs.alerting import TelegramBot

    calls = []
    monkeypatch.setattr(TelegramBot, "_call", lambda self, m, p=None: calls.append((m, p, self.chat_id)) or {"ok": True})
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "555")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s3cret")
    monkeypatch.setenv("PUBLIC_URL", "https://example.onrender.com")
    monkeypatch.setenv("PORT", "18765")
    monkeypatch.setattr(botmod, "Scanner", lambda **kw: scanner())
    threading.Thread(target=botmod.serve, daemon=True).start()
    for _ in range(50):
        try:
            urllib.request.urlopen("http://127.0.0.1:18765/", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    assert calls[0][0] == "setWebhook"
    assert calls[0][1]["url"] == "https://example.onrender.com/telegram" and calls[0][1]["secret_token"] == "s3cret"

    def post(secret):
        body = json.dumps({"message": {"chat": {"id": 555}, "text": "/top"}}).encode()
        req = urllib.request.Request("http://127.0.0.1:18765/telegram", data=body, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "X-Telegram-Bot-Api-Secret-Token": secret})
        try:
            return urllib.request.urlopen(req, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code

    assert post("wrong") == 403
    assert post("s3cret") == 200
    for _ in range(50):
        if any(m == "sendMessage" and "Top inflows" in p["text"] for m, p, _ in calls):
            break
        time.sleep(0.1)
    sends = [p for m, p, _ in calls if m == "sendMessage"]
    assert sends and sends[-1]["chat_id"] == "555" and "Top inflows" in sends[-1]["text"]
