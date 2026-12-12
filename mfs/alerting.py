"""Choose which signals become Telegram alerts, and send them.

Rules (all set in AlertConfig / environment variables):
  * only signals from today's session, on candles that have CLOSED
  * Strong signals only (two or more rules agree), unless strong_only=False
  * price below max_price
  * at most max_buy BUY and max_sell SELL alerts per day
  * never the same signal twice (remembered in a small JSON state file)
  * signals older than lookback_minutes are ignored, so a late first run
    does not send stale morning signals
"""
from __future__ import annotations

import json
import os
import html
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

IST = "Asia/Kolkata"


@dataclass
class AlertConfig:
    max_price: float = 1000.0
    max_buy: int = 2
    max_sell: int = 2
    strong_only: bool = True
    lookback_minutes: int = 30
    interval_minutes: int = 5

    @classmethod
    def from_env(cls) -> "AlertConfig":
        def f(name, default, cast):
            raw = os.environ.get(name, "").strip()
            return cast(raw) if raw else default
        return cls(
            max_price=f("ALERT_MAX_PRICE", 1000.0, float),
            max_buy=f("ALERT_MAX_BUY", 2, int),
            max_sell=f("ALERT_MAX_SELL", 2, int),
            strong_only=f("ALERT_STRONG_ONLY", True, lambda s: s.lower() not in ("0", "false", "no")),
            lookback_minutes=f("ALERT_LOOKBACK_MIN", 30, int),
            interval_minutes=f("ALERT_INTERVAL_MIN", 5, int),
        )


# ---------------------------------------------------------------- state
def load_state(path: str | Path, today: date) -> dict:
    p = Path(path)
    state = {}
    if p.exists():
        try:
            state = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            state = {}
    if state.get("date") != today.isoformat():
        state = {"date": today.isoformat(), "sent": [], "count": {"BUY": 0, "SELL": 0}}
    state.setdefault("sent", [])
    state.setdefault("count", {"BUY": 0, "SELL": 0})
    return state


def save_state(path: str | Path, state: dict) -> None:
    Path(path).write_text(json.dumps(state, indent=2), encoding="utf-8")


def signal_key(symbol: str, side: str, ts: pd.Timestamp) -> str:
    return f"{symbol}|{side}|{pd.Timestamp(ts).tz_convert(IST):%Y-%m-%d %H:%M}"


# ---------------------------------------------------------------- selection
def closed_bars(df: pd.DataFrame, now: pd.Timestamp, interval_minutes: int) -> pd.DataFrame:
    """Drop the candle that is still forming (Yahoo stamps bars with their start time)."""
    if df.empty:
        return df
    ends = df.index + pd.Timedelta(minutes=interval_minutes)
    return df[ends <= now]


def select_alerts(candidates: list[dict], state: dict, now: pd.Timestamp, cfg: AlertConfig) -> list[dict]:
    """candidates: dicts with symbol, side, time, price, strength, reasons, rvol.

    Returns the alerts to send now (and does not modify state).
    """
    today = now.tz_convert(IST).date()
    oldest = now - pd.Timedelta(minutes=cfg.lookback_minutes)
    sent = set(state.get("sent", []))
    pool = []
    for c in candidates:
        ts = pd.Timestamp(c["time"])
        if ts.tz_convert(IST).date() != today or ts < oldest:
            continue
        if cfg.strong_only and c["strength"] != "Strong":
            continue
        if c["price"] >= cfg.max_price:
            continue
        if signal_key(c["symbol"], c["side"], ts) in sent:
            continue
        pool.append(c)

    chosen = []
    for side, cap in (("BUY", cfg.max_buy), ("SELL", cfg.max_sell)):
        room = cap - int(state.get("count", {}).get(side, 0))
        if room <= 0:
            continue
        side_pool = [c for c in pool if c["side"] == side]
        # earliest first; within the same candle, the bigger volume surge wins
        side_pool.sort(key=lambda c: (pd.Timestamp(c["time"]), -float(c.get("rvol", 0.0))))
        seen_symbols = set()
        for c in side_pool:
            if len([x for x in chosen if x["side"] == side]) >= room:
                break
            if c["symbol"] in seen_symbols:
                continue
            seen_symbols.add(c["symbol"])
            chosen.append(c)
    return chosen


def mark_sent(state: dict, alerts: list[dict]) -> None:
    for a in alerts:
        state["sent"].append(signal_key(a["symbol"], a["side"], a["time"]))
        state["count"][a["side"]] = int(state["count"].get(a["side"], 0)) + 1


def format_alert(a: dict, cfg: AlertConfig) -> str:
    """Telegram HTML message."""
    icon = "🟢" if a["side"] == "BUY" else "🔴"
    ts = pd.Timestamp(a["time"]).tz_convert(IST)
    esc = html.escape
    lines = [
        f"{icon} <b>{a['side']} ⭐ {esc(a['strength'])}</b> · <b>{esc(a['symbol'])}</b>",
        f"₹{a['price']:,.2f} · {ts:%H:%M} IST ({cfg.interval_minutes}m candle)",
        f"Why: {esc(a['reasons'])}",
    ]
    if a.get("rvol"):
        lines.append(f"Volume: {a['rvol']:.1f}x normal")
    lines.append("<i>Money Flow Simulator · not investment advice</i>")
    return "\n".join(lines)


# ---------------------------------------------------------------- sending
class TelegramBot:
    """Send messages through your own Telegram bot (official Bot API, free).

    token:   from @BotFather when you create the bot
    chat_id: your chat with the bot; find_chat_id() reads it after you send the bot a message
    """

    API = "https://api.telegram.org/bot{token}/{method}"

    def __init__(self, token: str, chat_id: str = "", timeout: float = 20.0):
        if not token:
            raise ValueError("TELEGRAM_BOT_TOKEN must be set")
        self.token = token.strip()
        self.chat_id = (chat_id or "").strip()
        self.timeout = timeout

    def _call(self, method: str, payload: dict | None = None) -> dict:
        url = self.API.format(token=self.token, method=method)
        data = json.dumps(payload or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:  # Telegram explains errors in the JSON body
            try:
                body = json.loads(exc.read().decode("utf-8"))
            except ValueError:
                raise RuntimeError(f"Telegram HTTP {exc.code}") from None
        return self.check_response(body)

    @staticmethod
    def check_response(body: dict) -> dict:
        if not body.get("ok"):
            desc = body.get("description", "unknown error")
            hint = ""
            if "unauthorized" in desc.lower():
                hint = " - check TELEGRAM_BOT_TOKEN"
            elif "chat not found" in desc.lower():
                hint = " - check TELEGRAM_CHAT_ID and send your bot a message first"
            raise RuntimeError(f"Telegram refused: {desc}{hint}")
        return body

    def find_chat_id(self) -> str:
        """Chat id of the most recent private message sent to the bot ('' if none yet)."""
        updates = self._call("getUpdates").get("result", [])
        for upd in reversed(updates):
            msg = upd.get("message") or upd.get("edited_message") or {}
            chat = msg.get("chat", {})
            if chat.get("type") == "private" and "id" in chat:
                return str(chat["id"])
        return ""

    def send(self, text: str, reply_markup: dict | None = None) -> str:
        if not self.chat_id:
            raise ValueError("TELEGRAM_CHAT_ID must be set")
        payload = {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        self._call("sendMessage", payload)
        return "Sent to Telegram"

    def edit(self, message_id: int, text: str, reply_markup: dict | None = None) -> None:
        """Replace the text (and buttons) of a message the bot sent earlier."""
        payload = {"chat_id": self.chat_id, "message_id": message_id, "text": text, "parse_mode": "HTML",
                   "disable_web_page_preview": True}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        self._call("editMessageText", payload)

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        """Stop the loading spinner on a tapped button."""
        self._call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})
