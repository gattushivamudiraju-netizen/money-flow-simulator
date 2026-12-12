"""On-demand Telegram bot: you send a command, it scans the market and replies.

Commands (only the owner's chat id gets answers):
  /scan          Strong BUY / SELL signals right now (stocks under the price limit)
  /scan SBIN     details for one stock
  /top           where money is flowing: top inflows and outflows
  /help          list of commands

Data is cached for a couple of minutes so repeated commands don't use up
the Upstox request limit. Indications for study only - not investment advice.
"""
from __future__ import annotations

import html
import os
import threading
import time
from datetime import time as dtime
from typing import Callable

import pandas as pd

from .alerting import closed_bars
from .order_blocks import detect_order_blocks
from .providers import get_provider
from .signals import add_indicators, summarize
from .trade_signals import SignalConfig, generate_signals
from .universe import ALERT_SYMBOLS, sector_of

IST = "Asia/Kolkata"
OPEN, CLOSE = dtime(9, 15), dtime(15, 30)
OHLCV = ["open", "high", "low", "close", "volume"]

HELP = (
    "🤖 <b>Money Flow bot</b>\n\n"
    "/scan - Strong BUY / SELL signals right now (stocks under ₹{max_price:,.0f})\n"
    "/scan SBIN - details for one stock\n"
    "/top - top money inflows and outflows\n"
    "/help - this message\n\n"
    "<i>Indications for study only, not investment advice.</i>"
)


def market_open(now: pd.Timestamp) -> bool:
    local = now.tz_convert(IST)
    return local.weekday() < 5 and OPEN <= local.time() <= CLOSE


class Scanner:
    """Fetches and analyses the watchlist, with a short cache."""

    def __init__(self, provider=None, interval_min: int = 5, max_price: float = 1000.0,
                 lookback_min: int = 60, cache_ttl: float = 120.0,
                 clock: Callable[[], pd.Timestamp] | None = None):
        self._provider = provider
        self.interval_min = interval_min
        self.max_price = max_price
        self.lookback_min = lookback_min
        self.cache_ttl = cache_ttl
        self.clock = clock or (lambda: pd.Timestamp.now(tz=IST))
        self._cache: dict[tuple, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    @property
    def provider(self):
        if self._provider is None:
            self._provider = get_provider(os.environ.get("DATA_PROVIDER", "auto"))
        return self._provider

    # ------------------------------------------------------------ data
    def analyse(self, symbols: list[str]) -> dict[str, dict]:
        """symbol -> {ind, blocks, signals, summary}, cached for cache_ttl seconds."""
        key = tuple(symbols)
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < self.cache_ttl:
                return hit[1]
            now = self.clock()
            raw = self.provider.get_bars(list(symbols), f"{self.interval_min}m", "5d")
            out = {}
            for sym, df in raw.items():
                df = closed_bars(df, now, self.interval_min)
                if len(df) < 30:
                    continue
                ind = add_indicators(df)
                blocks = detect_order_blocks(df[OHLCV])
                out[sym] = {
                    "ind": ind,
                    "blocks": blocks,
                    "signals": generate_signals(ind, blocks, SignalConfig()),
                    "summary": summarize(sym, ind, sector_of(sym)),
                }
            self._cache[key] = (time.monotonic(), out)
            return out

    @property
    def source(self) -> str:
        return getattr(self.provider, "name", "data")

    # ------------------------------------------------------------ commands
    def scan(self) -> str:
        now = self.clock()
        data = self.analyse(ALERT_SYMBOLS)
        if not data:
            return "⚠️ Couldn't load market data right now. Try again in a minute."
        last_day = max(d["ind"].index[-1].date() for d in data.values())
        live = market_open(now) and last_day == now.date()
        since = now - pd.Timedelta(minutes=self.lookback_min) if live else None

        strong, normal = [], []
        for sym, d in data.items():
            s = d["signals"]
            if s.empty:
                continue
            price = float(d["ind"]["close"].iloc[-1])
            if price >= self.max_price:
                continue
            s = s[[t.date() == last_day for t in s["time"]]]
            if since is not None:
                s = s[s["time"] >= since]
            if s.empty:
                continue
            row = s.iloc[-1]
            item = {"symbol": sym, "side": row["side"], "time": row["time"], "price": float(row["price"]),
                    "reasons": row["reasons"], "strength": row["strength"],
                    "rvol": float(d["ind"]["rvol"].iloc[int(row["idx"])])}
            (strong if row["strength"] == "Strong" else normal).append(item)

        when = f"{now:%H:%M} IST" if live else f"market closed · last session {last_day:%a %d %b}"
        head = f"🔍 <b>Scan</b> · {when} · {html.escape(self.source)}"
        scope = f"stocks under ₹{self.max_price:,.0f}" + (f" · last {self.lookback_min} min" if live else "")
        lines = [head, f"<i>{scope}</i>", ""]

        def block(title, items, limit=5):
            items = sorted(items, key=lambda x: (x["time"], x["rvol"]), reverse=True)[:limit]
            if not items:
                return
            lines.append(title)
            for x in items:
                icon = "🟢" if x["side"] == "BUY" else "🔴"
                lines.append(f"{icon} <b>{x['side']}</b> {html.escape(x['symbol'])} ₹{x['price']:,.2f} · "
                             f"{x['time']:%H:%M} · vol {x['rvol']:.1f}x\n    <i>{html.escape(x['reasons'])}</i>")
            lines.append("")

        block("⭐ <b>Strong BUY</b>", [x for x in strong if x["side"] == "BUY"])
        block("⭐ <b>Strong SELL</b>", [x for x in strong if x["side"] == "SELL"])
        if not strong:
            lines.append("No <b>Strong</b> signals right now." if live else "No Strong signals in that session.")
            if normal:
                lines.append("")
                block("Other recent signals", normal, limit=3)
        lines.append("<i>Not investment advice.</i>")
        return "\n".join(lines).strip()

    def stock(self, symbol: str) -> str:
        symbol = symbol.upper().replace(".NS", "")
        data = self.analyse(ALERT_SYMBOLS) if symbol in ALERT_SYMBOLS else self.analyse([symbol])
        d = data.get(symbol)
        if not d:
            return f"⚠️ No data for <b>{html.escape(symbol)}</b>. Check the NSE symbol (e.g. SBIN, TATAPOWER)."
        s = d["summary"]
        bias_icon = {"Accumulation": "🟢", "Distribution": "🔴"}.get(s["bias"], "⚪")
        lines = [
            f"📊 <b>{html.escape(symbol)}</b> · ₹{s['price']:,.2f} ({s['change_pct']:+.2f}%)",
            f"{bias_icon} {s['bias']} · score {s['score']:+.0f}",
            f"Net flow today: ₹{s['net_flow_cr']:,.2f} Cr",
            f"vs VWAP: {s['vwap_pos_pct']:+.2f}% · Volume: {s['rvol']:.2f}x normal",
            f"Big prints today: {s['big_prints']}",
        ]
        sig = d["signals"]
        if not sig.empty:
            last = sig.iloc[-1]
            icon = "🟢" if last["side"] == "BUY" else "🔴"
            star = " ⭐ Strong" if last["strength"] == "Strong" else ""
            lines.append(f"\nLatest signal: {icon} <b>{last['side']}</b>{star} · "
                         f"{last['time']:%d %b %H:%M} · ₹{last['price']:,.2f}\n    "
                         f"<i>{html.escape(last['reasons'])}</i>")
        else:
            lines.append("\nNo BUY / SELL signal in the loaded days.")
        price = s["price"]
        active = [b for b in d["blocks"] if b.invalidated_at is None]
        active.sort(key=lambda b: abs((b.top + b.bottom) / 2 - price))
        if active:
            lines.append("\nNearest order blocks:")
            for b in active[:3]:
                kind = "🟩 demand" if b.kind == "bullish" else "🟥 supply"
                lines.append(f"{kind} ₹{b.bottom:,.2f}–{b.top:,.2f} ({b.status})")
        lines.append(f"\n<i>{html.escape(self.source)} · not investment advice</i>")
        return "\n".join(lines)

    def top(self, n: int = 5) -> str:
        data = self.analyse(ALERT_SYMBOLS)
        rows = [d["summary"] for d in data.values() if d["summary"]]
        if not rows:
            return "⚠️ Couldn't load market data right now. Try again in a minute."
        tbl = pd.DataFrame(rows).sort_values("net_flow_cr", ascending=False)
        last = max(r["last_time"] for r in rows)
        lines = [f"💰 <b>Money flow</b> · {last:%a %d %b %H:%M} · {html.escape(self.source)}", "",
                 "🟢 <b>Top inflows</b>"]
        def rows_of(part):
            if part.empty:
                lines.append("none")
            for _, r in part.iterrows():
                lines.append(f"{html.escape(r['symbol'])} ₹{r['net_flow_cr']:+,.1f} Cr · {r['change_pct']:+.2f}% · "
                             f"score {r['score']:+.0f}")

        rows_of(tbl[tbl["net_flow_cr"] > 0].head(n))
        lines += ["", "🔴 <b>Top outflows</b>"]
        rows_of(tbl[tbl["net_flow_cr"] < 0].sort_values("net_flow_cr").head(n))
        acc = int((tbl["bias"] == "Accumulation").sum())
        dist = int((tbl["bias"] == "Distribution").sum())
        lines += ["", f"Accumulation {acc} · Distribution {dist} · net ₹{tbl['net_flow_cr'].sum():+,.1f} Cr",
                  "<i>Not investment advice.</i>"]
        return "\n".join(lines)


def reply_for(text: str, scanner: Scanner) -> str:
    """Turn a message into the reply text."""
    parts = (text or "").strip().split()
    if not parts:
        return HELP.format(max_price=scanner.max_price)
    cmd = parts[0].lower().split("@")[0]
    if cmd in ("/start", "/help", "help"):
        return HELP.format(max_price=scanner.max_price)
    if cmd in ("/scan", "scan"):
        return scanner.stock(parts[1]) if len(parts) > 1 else scanner.scan()
    if cmd in ("/top", "top"):
        return scanner.top()
    if not cmd.startswith("/") and len(parts) == 1 and parts[0].replace("&", "").isalnum():
        return scanner.stock(parts[0])          # just typing "SBIN" works too
    return "I didn't understand that. Send /help for the commands."


def handle_update(update: dict, bot, scanner: Scanner, owner_chat_id: str) -> bool:
    """Process one Telegram update. Returns True if a reply was sent."""
    msg = update.get("message") or update.get("edited_message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = msg.get("text")
    if not text or not chat_id or chat_id != str(owner_chat_id):
        return False                            # ignore everyone except the owner
    original = bot.chat_id
    bot.chat_id = chat_id
    try:
        if text.strip().lower().split("@")[0].startswith(("/scan", "/top", "scan", "top")):
            bot.send("⏳ Scanning…")
        try:
            reply = reply_for(text, scanner)
        except Exception as exc:                # never leave the user without an answer
            reply = f"⚠️ Something went wrong: {html.escape(str(exc))[:200]}"
        for chunk in _chunks(reply):
            bot.send(chunk)
        return True
    finally:
        bot.chat_id = original


def _chunks(text: str, limit: int = 3900) -> list[str]:
    if len(text) <= limit:
        return [text]
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out
