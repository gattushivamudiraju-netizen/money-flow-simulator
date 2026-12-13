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
        self.markups = []
        self.edits = []
        self.answers = []

    def send(self, text, reply_markup=None):
        self.sent.append((self.chat_id, text))
        self.markups.append(reply_markup)
        return "Sent"

    def edit(self, message_id, text, reply_markup=None):
        self.edits.append((message_id, text, reply_markup))

    def answer_callback(self, cb_id, text=""):
        self.answers.append(cb_id)


LIVE = pd.Timestamp("2026-12-11 10:40", tz=IST)        # 30 min after the big bar (10:20)
CLOSED = pd.Timestamp("2026-12-12 19:00", tz=IST)      # Saturday evening


class FakeNews:
    source = "FakeNews"

    def get(self, symbols):
        t = pd.Timestamp("2026-12-11 08:30", tz=IST)
        return {s: [{"heading": f"{s} wins big order", "summary": "", "link": "https://example.com/n",
                     "time": t}] for s in symbols if s != "TATAPOWER"}


def scanner(clock=LIVE, **kw):
    kw.setdefault("news", FakeNews())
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
    assert "didn't understand" in reply_for("/xyz abc", s)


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
    hook = [p for m, p, _ in calls if m == "setWebhook"][0]
    assert hook["url"] == "https://example.onrender.com/telegram" and hook["secret_token"] == "s3cret"
    assert any(m == "setMyCommands" for m, _, _ in calls)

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


def test_friendlier_messages():
    s = scanner()
    assert "<b>SBIN</b>" in reply_for("/sbin", s)              # slash + symbol
    assert "<b>SBIN</b>" in reply_for("/SBIN@Hishiva_bot", s)
    assert "<b>SBIN</b>" in reply_for("show SBIN", s)
    assert "<b>SBIN</b>" in reply_for("check sbin", s)
    assert "Strong BUY" in reply_for("Show stocks", s)
    assert "Strong BUY" in reply_for("any buy signals now?", s)
    assert "Top inflows" in reply_for("where is money flowing", s)
    assert "didn't understand" in reply_for("hello there friend", s)


def test_register_commands_menu():
    from mfs.telegram_bot import COMMANDS, register_commands
    calls = []

    class B:
        def _call(self, m, p=None):
            calls.append((m, p))
    register_commands(B())
    assert calls == [("setMyCommands", {"commands": COMMANDS})]



def test_calls_command_lists_plan_and_news():
    text = reply_for("/calls", scanner())
    assert "Calls" in text and "BUY SBIN" in text and "BUY TATAPOWER" in text
    assert "Entry" in text and "SL" in text and "T1" in text and "T2" in text
    assert "SBIN wins big order" in text and "HDFCBANK" not in text        # over ₹1,000
    assert "2 calls" in text
    assert "Calls" in reply_for("show me entry and targets", scanner())


def test_news_command_and_stock_headlines():
    s = scanner()
    text = reply_for("/news sbin", s)
    assert "SBIN news" in text and "wins big order" in text and "read</a>" in text
    assert "No recent news" in reply_for("/news TATAPOWER", s)
    assert "send /news SBIN" in reply_for("/news", s)
    assert "Latest news" in s.stock("SBIN")
    assert "SBIN news" in reply_for("sbin news", s)


def test_calls_card_buttons_and_side_filter():
    r = reply_for("📋 Calls", scanner())
    assert "<pre>" in r and "Entry ₹" in r and "risk" in r
    rows = r.markup["inline_keyboard"]
    assert rows[0][0]["callback_data"] == "c:BUY" and "BUY (2)" in rows[0][0]["text"]
    assert any(b["callback_data"] == "n:SBIN" for row in rows for b in row)
    assert any(b["callback_data"] == "bt" for row in rows for b in row)
    sell = reply_for("/calls sell", scanner())
    assert "SELL calls" in sell and "0 calls" in sell


def test_help_has_keyboard_and_buttons_route():
    s = scanner()
    h = reply_for("/start", s)
    assert h.markup["keyboard"][0][0]["text"] == "🟢 Ready" and h.markup["keyboard"][0][1]["text"] == "📋 Calls"
    assert "Backtest" in reply_for("📊 Backtest", s)
    assert "Top inflows" in reply_for("💰 Top", s)
    assert "Strong BUY" in reply_for("🔍 Scan", s)
    assert "/scan" in reply_for("❓ Help", s)
    assert "call stocks" in reply_for("📰 News", s) and "wins big order" in reply_for("📰 News", s)


def test_backtest_reply():
    r = reply_for("/backtest", scanner())
    assert "Backtest" in r and "session" in r and "Total" in r and "<pre>" in r
    assert "Brokerage" in r and r.markup["inline_keyboard"][0][0]["callback_data"] == "c:ALL"


def test_button_taps():
    s, bot = scanner(), FakeBot()
    tap = lambda data, chat=555: {"callback_query": {"id": "q1", "data": data, "message": {  # noqa: E731
        "message_id": 42, "chat": {"id": chat}}}}
    assert handle_update(tap("c:BUY", chat=1), bot, s, "555") is False      # stranger
    assert handle_update(tap("c:BUY"), bot, s, "555") is True
    assert bot.answers == ["q1"] and bot.edits[0][0] == 42 and "BUY calls" in bot.edits[0][1]
    handle_update(tap("n:SBIN"), bot, s, "555")
    assert "SBIN news" in bot.sent[-1][1]
    handle_update(tap("bt"), bot, s, "555")
    assert "Backtest" in bot.sent[-1][1] and bot.markups[-1]["inline_keyboard"]
    assert bot.chat_id == "999"


def test_message_reply_sends_buttons():
    s, bot = scanner(), FakeBot()
    handle_update({"message": {"chat": {"id": 555}, "text": "/calls"}}, bot, s, "555")
    assert bot.markups[0]["keyboard"]                      # bottom buttons with "Scanning…"
    assert bot.markups[-1]["inline_keyboard"]              # filter / news buttons under the calls


def test_ready_command_live_and_closed():
    early = pd.Timestamp("2026-12-11 10:25", tz=IST)          # 5 min after the big BUY bar
    r = reply_for("🟢 Ready", scanner(clock=early))
    assert "Ready to enter" in r and "READY TO ENTER" in r and "Now <b>₹" in r
    assert r.markup["inline_keyboard"][0][0]["callback_data"] == "rd"
    closed = reply_for("/ready", scanner(clock=CLOSED))
    assert "Market closed" in closed and "READY TO ENTER" not in closed
    s, bot = scanner(clock=early), FakeBot()
    handle_update({"callback_query": {"id": "q", "data": "rd", "message": {"message_id": 1, "chat": {"id": 7}}}},
                  bot, s, "7")
    assert "Ready to enter" in bot.sent[-1][1]


def test_poll_forever_answers_and_waits_on_conflict():
    import threading as th
    from mfs.telegram_bot import poll_forever

    class PollBot(FakeBot):
        def __init__(self):
            super().__init__()
            self.calls = 0
            self.stop = th.Event()

        def _call(self, method, payload=None):
            if method != "getUpdates":
                return {"ok": True}
            self.calls += 1
            if self.calls == 1:
                return {"result": [{"update_id": 7, "message": {"chat": {"id": 555}, "text": "/help"}}]}
            if self.calls == 2:
                assert payload["offset"] == 8                   # moved past the answered message
                raise RuntimeError("Telegram refused: Conflict: terminated by other getUpdates request")
            self.stop.set()
            return {"result": []}

    bot, status = PollBot(), {}
    waits = []
    stop = bot.stop
    real_wait = stop.wait
    stop.wait = lambda t: waits.append(t) or real_wait(0)       # don't really sleep in the test
    poll_forever(bot, scanner(), "555", stop=stop, status=status, log=lambda m: None)
    assert "/scan" in bot.sent[-1][1] and status["answered"] == 1
    assert waits == [60] and status["state"] == "running"


class FakeLive:
    def __init__(self, prices, live=True):
        self._p, self.is_live = prices, live

    def prices(self):
        return {s: {"ltp": v, "chg_pct": 1.23} for s, v in self._p.items()}


def test_bot_uses_live_stream_prices():
    early = pd.Timestamp("2026-12-11 10:25", tz=IST)
    base = reply_for("/ready", scanner(clock=early))
    entry = float(base.split("READY TO ENTER</b> near ₹")[1].split()[0].replace(",", ""))
    live_px = round(entry + 0.05, 2)
    r = reply_for("/ready", scanner(clock=early, live=FakeLive({"SBIN": live_px})))
    assert "🔴 live prices" in r and f"🔴 LIVE <b>₹{live_px:,.2f}" in r
    c = reply_for("/calls", scanner(clock=early, live=FakeLive({"SBIN": live_px})))
    assert f"🔴 LIVE <b>₹{live_px:,.2f}" in c
    s = reply_for("SBIN", scanner(clock=early, live=FakeLive({"SBIN": 123.45})))
    assert "🔴 LIVE ₹123.45 (+1.23%)" in s


def test_bot_without_or_with_closed_stream_uses_candles():
    early = pd.Timestamp("2026-12-11 10:25", tz=IST)
    for lf in (None, FakeLive({"SBIN": 1.0}, live=False)):
        r = reply_for("/ready", scanner(clock=early, live=lf))
        assert "live prices" not in r and "Now <b>₹" in r

    class Broken:
        is_live = True

        def prices(self):
            raise RuntimeError("stream down")

    assert "Now <b>₹" in reply_for("/ready", scanner(clock=early, live=Broken()))
