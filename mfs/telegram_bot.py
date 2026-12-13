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
from .calls import (ENTRY_STATES, can_reach, READY_MAX_AGE_MIN, backtest_by_day, backtest_calls, backtest_stats,
                    build_calls, scorecard, sparkline)
from .news import NewsFeed, age_text
from .order_blocks import detect_order_blocks
from .providers import get_provider
from .signals import add_indicators, summarize
from . import trade_plan
from .trade_plan import STATUS_ICON, add_plans, plan_text
from .trade_signals import SignalConfig, generate_signals
from .universe import ALERT_SYMBOLS, sector_of

IST = "Asia/Kolkata"
OPEN, CLOSE = dtime(9, 15), dtime(15, 30)
OHLCV = ["open", "high", "low", "close", "volume"]

HELP = (
    "🤖 <b>Money Flow bot</b>\n\n"
    "/scan - Strong BUY / SELL signals right now (stocks under ₹{max_price:,.0f})\n"
    "/scan SBIN - details for one stock (or just type IOC, SBIN...)\n"
    "/top - top money inflows and outflows\n"
    "/ready - calls you can still enter right now\n"
    "/calls - today's calls: entry, stop-loss, targets, result + news\n"
    "/backtest - how the calls did over the last month\n"
    "/news SBIN - latest news for a stock\n"
    "/help - this message\n\n"
    "Or use the buttons below the chat box 👇\n\n"
    "<i>Indications for study only, not investment advice.</i>"
)

# Buttons that stay under the chat box
MAIN_KEYBOARD = {
    "keyboard": [[{"text": "🟢 Ready"}, {"text": "📋 Calls"}, {"text": "📊 Backtest"}],
                 [{"text": "🔍 Scan"}, {"text": "💰 Top"}],
                 [{"text": "📰 News"}, {"text": "❓ Help"}]],
    "resize_keyboard": True,
    "is_persistent": True,
    "input_field_placeholder": "Tap a button or type a stock, e.g. IOC",
}


class Reply(str):
    """Reply text that can carry Telegram buttons (reply_markup)."""

    def __new__(cls, text: str, markup: dict | None = None):
        obj = str.__new__(cls, text)
        obj.markup = markup
        return obj


def _btn(text: str, data: str) -> dict:
    return {"text": text, "callback_data": data}


def call_card(c: dict, now: pd.Timestamp, live: bool = False) -> str:
    """One call as a small card: header, aligned price block, result, headline."""
    icon = "🟢" if c["side"] == "BUY" else "🔴"
    star = " · ⭐ Strong" if c.get("strength") == "Strong" else ""
    status = c.get("status") or "open"
    res = c.get("result_r")
    res_txt = f" · <b>{res:+.1f}R</b>" if res is not None and not pd.isna(res) and status != "open" else ""
    lines = [f"{icon} <b>{c['side']} {html.escape(c['symbol'])}</b> · {c['time']:%H:%M}{star}",
             "<pre>"
             f"Entry ₹{c['entry']:,.2f}\n"
             f"SL    ₹{c['stop']:,.2f}  risk {c['risk_pct']:.1f}%\n"
             f"T1    ₹{c['target1']:,.2f}\n"
             f"T2    ₹{c['target2']:,.2f}"
             "</pre>",
             f"{STATUS_ICON.get(status, '')} {html.escape(status)}{res_txt}"]
    lp, mv = c.get("last_price"), c.get("move_r")
    if lp is not None and not pd.isna(lp):
        mv_txt = "" if mv is None or pd.isna(mv) else f" ({mv:+.1f}R {'in favour' if mv >= 0 else 'against'})"
        lines.insert(1, f"{'🔴 LIVE' if live else '💹 Now'} <b>₹{lp:,.2f}</b>{mv_txt}")
    state = c.get("entry_state") or ""
    if state == "ready":
        lines.insert(1, f"🟢 <b>READY TO ENTER</b> near ₹{c['entry']:,.2f}")
    elif state in ("moved", "near_stop", "stale", "running"):
        lines.insert(1, html.escape(ENTRY_STATES[state]))
    if c.get("headline"):
        link = f' <a href="{html.escape(c["headline_link"])}">read</a>' if c.get("headline_link") else ""
        lines.append(f"📰 {html.escape(c['headline'])} <i>({age_text(c['headline_time'], now)})</i>{link}")
    return "\n".join(lines)


def _move_note() -> str:
    m = trade_plan.MIN_TARGET_RS
    return f" · targets ≥ ₹{m:,.0f}, only stocks that move ≥ ₹{2 * m:,.0f}/day" if m > 0 else ""


def market_open(now: pd.Timestamp) -> bool:
    local = now.tz_convert(IST)
    return local.weekday() < 5 and OPEN <= local.time() <= CLOSE


class Scanner:
    """Fetches and analyses the watchlist, with a short cache."""

    def __init__(self, provider=None, interval_min: int = 5, max_price: float = 1000.0,
                 lookback_min: int = 60, cache_ttl: float = 120.0,
                 clock: Callable[[], pd.Timestamp] | None = None, news=None, live=None):
        self._provider = provider
        self.interval_min = interval_min
        self.max_price = max_price
        self.lookback_min = lookback_min
        self.cache_ttl = cache_ttl
        self.clock = clock or (lambda: pd.Timestamp.now(tz=IST))
        self._cache: dict[tuple, tuple[float, dict]] = {}
        self._lock = threading.Lock()
        self._news = news
        self.live = live            # the dashboard's live price stream (LiveFeed), when the bot runs inside it

    @property
    def provider(self):
        if self._provider is None:
            self._provider = get_provider(os.environ.get("DATA_PROVIDER", "auto"))
        return self._provider

    # ------------------------------------------------------------ data
    def analyse(self, symbols: list[str], period: str = "5d") -> dict[str, dict]:
        """symbol -> {ind, blocks, signals, summary}, cached for cache_ttl seconds."""
        key = (tuple(symbols), period)
        with self._lock:
            hit = self._cache.get(key)
            if hit and time.monotonic() - hit[0] < self.cache_ttl:
                return hit[1]
            now = self.clock()
            raw = self.provider.get_bars(list(symbols), f"{self.interval_min}m", period)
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
                    "signals": add_plans(ind, generate_signals(ind, blocks, SignalConfig()), blocks),
                    "summary": summarize(sym, ind, sector_of(sym)),
                }
            self._cache[key] = (time.monotonic(), out)
            return out

    def live_prices(self) -> dict[str, dict]:
        """{symbol: {"ltp", "chg_pct", ...}} from the live stream while it is streaming, else {}."""
        lf = self.live
        try:
            if lf is None or not lf.is_live:
                return {}
            return {s: p for s, p in lf.prices().items() if p.get("ltp")}
        except Exception:                # the bot must keep working without live prices
            return {}

    def _ltp(self) -> dict[str, float]:
        return {s: float(p["ltp"]) for s, p in self.live_prices().items()}

    @property
    def news(self):
        if self._news is None:
            self._news = NewsFeed()
        return self._news

    def headlines(self, symbol: str, n: int = 3) -> list[str]:
        try:
            items = self.news.get([symbol]).get(symbol, [])[:n]
        except Exception:
            return []
        now = self.clock()
        out = []
        for it in items:
            when = age_text(it["time"], now)
            link = f' <a href="{html.escape(it["link"])}">read</a>' if it.get("link") else ""
            out.append(f"📰 {html.escape(it['heading'])} <i>({when})</i>{link}")
        return out

    def calls(self, limit: int = 8, side: str = "ALL") -> Reply:
        data = self.analyse(ALERT_SYMBOLS)
        if not data:
            return Reply("⚠️ Couldn't load market data right now. Try again in a minute.")
        syms = [s for s, d in data.items() if not d["signals"].empty]
        try:
            news = self.news.get(syms) if syms else {}
        except Exception:
            news = {}
        now = self.clock()
        side = (side or "ALL").upper()
        ltp = self._ltp()
        full = build_calls(data, max_price=self.max_price, strong_only=True, news=news, now=now,
                           live_prices=ltp or None)
        tbl = full if side == "ALL" else full[full["side"] == side]
        day = max(d["ind"].index[-1].date() for d in data.values())
        sc = scorecard(tbl)
        which = {"BUY": "BUY calls", "SELL": "SELL calls"}.get(side, "Calls")
        wr = "—" if sc["win_rate"] is None else f"{sc['win_rate']:.0f}%"
        lines = [f"📋 <b>{which}</b> · {day:%a %d %b}",
                 f"<i>Strong signals · stocks under ₹{self.max_price:,.0f}{_move_note()} · updated {now:%H:%M:%S}"
                 f"{' · 🔴 live prices' if ltp else ''}</i>",
                 "",
                 f"<b>{sc['calls']} calls</b> · ⏳ {sc['open']} open · 🎯 {sc['targets']} target · "
                 f"🛑 {sc['stops']} stop",
                 f"Win rate {wr} · total <b>{sc['total_r']:+.1f}R</b>",
                 "━━━━━━━━━━━━━━━"]
        if tbl.empty:
            lines.append("No Strong calls in this session yet.")
        for _, c in tbl.head(limit).iterrows():
            lines.append(call_card(c.to_dict(), now, live=c["symbol"] in ltp))
            lines.append("")
        if len(tbl) > limit:
            lines.append(f"<i>+{len(tbl) - limit} more on the dashboard.</i>")
        lines.append("<i>Exit: at SL, at T2, or 15:20 IST. After T1, move SL to entry.</i>")
        lines.append("<i>Personal simulation only, not investment advice.</i>")

        nb, ns = int((full["side"] == "BUY").sum()), int((full["side"] == "SELL").sum())
        tick = lambda k: "✅ " if side == k else ""          # noqa: E731
        rows = [[_btn(f"{tick('BUY')}🟢 BUY ({nb})", "c:BUY"), _btn(f"{tick('SELL')}🔴 SELL ({ns})", "c:SELL"),
                 _btn(f"{tick('ALL')}📋 All", "c:ALL")]]
        news_syms = list(dict.fromkeys(tbl.head(limit)["symbol"]))[:6]
        for i in range(0, len(news_syms), 3):
            rows.append([_btn(f"📰 {x}", f"n:{x}") for x in news_syms[i:i + 3]])
        rows.append([_btn("🟢 Ready", "rd"), _btn("📊 Backtest", "bt"), _btn("🔄 Refresh", f"c:{side}")])
        return Reply("\n".join(lines).strip(), {"inline_keyboard": rows})

    def ready(self) -> Reply:
        """Only the calls that are still worth entering at the current price."""
        data = self.analyse(ALERT_SYMBOLS)
        if not data:
            return Reply("⚠️ Couldn't load market data right now. Try again in a minute.")
        now = self.clock()
        ltp = self._ltp()
        full = build_calls(data, max_price=self.max_price, strong_only=True, now=now, live_prices=ltp or None)
        ready = full[full["entry_state"] == "ready"] if not full.empty else full
        live = market_open(now) and now.time() <= dtime(15, 20)
        buttons = {"inline_keyboard": [[_btn("🔄 Refresh", "rd"), _btn("📋 All calls", "c:ALL")]]}
        lines = [f"🟢 <b>Ready to enter</b> · {now:%a %d %b %H:%M:%S}" + (" · 🔴 live prices" if ltp else ""),
                 f"<i>Strong calls from the last {READY_MAX_AGE_MIN} min, price still near the entry, "
                 f"stocks under ₹{self.max_price:,.0f}{_move_note()}</i>", ""]
        if not live:
            lines.append("🌙 Market closed. Ready calls show here between 9:15 and 15:20 IST.")
            lines.append("Tap 📋 All calls to see the last session.")
            return Reply("\n".join(lines), buttons)
        if ready.empty:
            lines.append("Nothing ready to enter right now. Tap 🔄 Refresh in a few minutes.")
        else:
            try:
                news = self.news.get(list(ready["symbol"]))
            except Exception:
                news = {}
            ready = build_calls({s: data[s] for s in ready["symbol"]}, max_price=self.max_price,
                                strong_only=True, news=news, now=now, live_prices=ltp or None)
            ready = ready[ready["entry_state"] == "ready"]
            for _, c in ready.head(8).iterrows():
                lines.append(call_card(c.to_dict(), now, live=c["symbol"] in ltp))
                lines.append("")
        others = int(full["entry_state"].isin(["moved", "near_stop", "stale"]).sum()) if not full.empty else 0
        if others:
            lines.append(f"<i>{others} other open call(s) moved too far or are old. Don't chase them.</i>")
        lines.append("<i>Exit: at SL, at T2, or 15:20 IST. After T1, move SL to entry. Not investment advice.</i>")
        return Reply("\n".join(lines).strip(), buttons)

    def backtest(self, period: str = "1mo") -> Reply:
        """How the Strong calls did, session by session, over the loaded history."""
        data = self.analyse(ALERT_SYMBOLS, period=period)
        if not data:
            return Reply("⚠️ Couldn't load market data right now. Try again in a minute.")
        bt = backtest_calls(data, max_price=self.max_price, strong_only=True)
        days = backtest_by_day(bt)
        st = backtest_stats(bt)
        lines = [f"📊 <b>Backtest</b> · last {st['sessions']} session{'s' if st['sessions'] != 1 else ''}",
                 f"<i>Strong calls · stocks under ₹{self.max_price:,.0f} · same rules as /calls</i>", ""]
        if bt.empty:
            lines.append("No Strong calls in the loaded history.")
            return Reply("\n".join(lines), {"inline_keyboard": [[_btn("📋 Calls", "c:ALL")]]})
        wr = "—" if st["win_rate"] is None else f"{st['win_rate']:.0f}%"
        avg = "—" if st["avg_r"] is None else f"{st['avg_r']:+.2f}R"
        lines += [f"<b>Total {st['total_r']:+.1f}R</b> · {st['calls']} calls · win rate {wr}",
                  f"Avg per call {avg} · biggest drop {st['max_dd_r']:.1f}R",
                  f"Equity {sparkline(days['cum_r'])}", ""]
        table = ["Day        Calls Tgt Stp     R"]
        for _, d in days.tail(15).iterrows():
            table.append(f"{d['date']:%a %d %b} {d['calls']:>5} {d['targets']:>3} {d['stops']:>3} "
                         f"{d['total_r']:>+6.1f}")
        table.append(f"{'Total':<10} {st['calls']:>5} {int(days['targets'].sum()):>3} "
                     f"{int(days['stops'].sum()):>3} {st['total_r']:>+6.1f}")
        lines.append("<pre>" + html.escape("\n".join(table)) + "</pre>")
        for side_ in ("BUY", "SELL"):
            b = st["by_side"].get(side_)
            if b:
                w = "—" if b["win_rate"] is None else f"{b['win_rate']:.0f}%"
                icon = "🟢" if side_ == "BUY" else "🔴"
                lines.append(f"{icon} {side_}: {b['calls']} calls · {b['total_r']:+.1f}R · win {w}")
        if st["best_day"] and st["worst_day"]:
            lines.append(f"Best day {st['best_day'][0]:%a %d %b} {st['best_day'][1]:+.1f}R · "
                         f"worst {st['worst_day'][0]:%a %d %b} {st['worst_day'][1]:+.1f}R")
        lines += ["", "<i>R = the amount risked per trade (entry to stop-loss). Brokerage, taxes and "
                      "slippage are not included. Past results don't promise future ones.</i>"]
        return Reply("\n".join(lines), {"inline_keyboard": [[_btn("📋 Calls", "c:ALL"),
                                                               _btn("🔄 Refresh", "bt")]]})

    def news_overview(self) -> Reply:
        """Latest headline for each stock that has a call today."""
        data = self.analyse(ALERT_SYMBOLS)
        tbl = build_calls(data, max_price=self.max_price, strong_only=True) if data else pd.DataFrame()
        syms = list(dict.fromkeys(tbl["symbol"]))[:9] if not tbl.empty else []
        if not syms:
            return Reply("Send /news and a stock name, e.g. /news SBIN")
        lines = ["📰 <b>News for today's call stocks</b>", ""]
        for sym in syms:
            h = self.headlines(sym, n=1)
            lines.append(f"<b>{html.escape(sym)}</b>: " + (h[0][2:] if h else "<i>no recent news</i>"))
        lines += ["", "<i>Tap a stock for more headlines, or send /news SBIN.</i>"]
        rows = [[_btn(f"📰 {x}", f"n:{x}") for x in syms[i:i + 3]] for i in range(0, len(syms), 3)]
        return Reply("\n".join(lines), {"inline_keyboard": rows})

    def news_for(self, symbol: str) -> str:
        symbol = symbol.upper().replace(".NS", "")
        items = self.headlines(symbol, n=6)
        if not items:
            return f"No recent news found for <b>{html.escape(symbol)}</b>."
        src = getattr(self.news, "source", "news")
        return f"📰 <b>{html.escape(symbol)} news</b> · {src}\n\n" + "\n\n".join(items)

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
            if price >= self.max_price or not can_reach(d["ind"]):
                continue
            s = s[[t.date() == last_day for t in s["time"]]]
            if since is not None:
                s = s[s["time"] >= since]
            if s.empty:
                continue
            row = s.iloc[-1]
            item = {"symbol": sym, "side": row["side"], "time": row["time"], "price": float(row["price"]),
                    "reasons": row["reasons"], "strength": row["strength"],
                    "rvol": float(d["ind"]["rvol"].iloc[int(row["idx"])]),
                    "plan": {c: row[c] for c in ("entry", "stop", "target1", "target2", "risk_pct",
                                                 "status", "result_r")}}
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
                             f"{x['time']:%H:%M} · vol {x['rvol']:.1f}x\n    <i>{html.escape(x['reasons'])}</i>\n"
                             f"    {plan_text(x['plan']).replace(chr(10), chr(10) + '    ')}")
            lines.append("")

        block("⭐ <b>Strong BUY</b>", [x for x in strong if x["side"] == "BUY"])
        block("⭐ <b>Strong SELL</b>", [x for x in strong if x["side"] == "SELL"])
        if not strong:
            lines.append("No <b>Strong</b> signals right now." if live else "No Strong signals in that session.")
            if normal:
                lines.append("")
                block("Other recent signals", normal, limit=3)
        if strong or normal:
            lines.append("<i>Exit: at SL, at T2, or 15:20 IST. After T1, move SL to entry.</i>")
        lines.append("<i>Simulation levels, not investment advice.</i>")
        return "\n".join(lines).strip()

    def stock(self, symbol: str) -> str:
        symbol = symbol.upper().replace(".NS", "")
        data = self.analyse(ALERT_SYMBOLS) if symbol in ALERT_SYMBOLS else self.analyse([symbol])
        d = data.get(symbol)
        if not d:
            return f"⚠️ No data for <b>{html.escape(symbol)}</b>. Check the NSE symbol (e.g. SBIN, TATAPOWER)."
        s = dict(d["summary"])
        lp = self.live_prices().get(symbol)
        if lp:                                           # live price instead of the last candle close
            s["price"] = float(lp["ltp"])
            if lp.get("chg_pct") is not None:
                s["change_pct"] = float(lp["chg_pct"])
        bias_icon = {"Accumulation": "🟢", "Distribution": "🔴"}.get(s["bias"], "⚪")
        lines = [
            f"📊 <b>{html.escape(symbol)}</b> · {'🔴 LIVE ' if lp else ''}₹{s['price']:,.2f} ({s['change_pct']:+.2f}%)",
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
                         f"<i>{html.escape(last['reasons'])}</i>\n"
                         f"{plan_text(last.to_dict())}")
        else:
            lines.append("\nNo BUY / SELL signal in the loaded days.")
        news_lines = self.headlines(symbol, n=2)
        if news_lines:
            lines.append("\nLatest news:")
            lines += news_lines
        price = s["price"]
        active = [b for b in d["blocks"] if b.invalidated_at is None]
        active.sort(key=lambda b: abs((b.top + b.bottom) / 2 - price))
        if active:
            lines.append("\nNearest order blocks:")
            for b in active[:3]:
                kind = "🟩 demand" if b.kind == "bullish" else "🟥 supply"
                lines.append(f"{kind} ₹{b.bottom:,.2f}–{b.top:,.2f} ({b.status})")
        lines.append("\n<i>Exit: at SL, at T2, or 15:20 IST. After T1, move SL to entry.</i>")
        lines.append(f"<i>{html.escape(self.source)} · simulation levels, not investment advice</i>")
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
    if len(parts) > 1 and not any(ch.isalnum() for ch in parts[0]):
        parts = parts[1:]                          # button text like "📋 Calls"
    if not parts:
        return Reply(HELP.format(max_price=scanner.max_price), MAIN_KEYBOARD)
    cmd = parts[0].lower().split("@")[0]
    if cmd in ("/start", "/help", "help", "/menu", "menu"):
        return Reply(HELP.format(max_price=scanner.max_price), MAIN_KEYBOARD)
    if cmd in ("/backtest", "backtest", "/bt"):
        return scanner.backtest()
    if cmd in ("/ready", "ready", "/enter"):
        return scanner.ready()
    if cmd in ("/scan", "scan"):
        return scanner.stock(parts[1]) if len(parts) > 1 else scanner.scan()
    if cmd in ("/top", "top"):
        return scanner.top()
    if cmd in ("/calls", "calls", "/call", "call"):
        side = parts[1].upper() if len(parts) > 1 and parts[1].upper() in ("BUY", "SELL") else "ALL"
        return scanner.calls(side=side)
    if cmd in ("/news", "news"):
        return scanner.news_for(parts[1]) if len(parts) > 1 else scanner.news_overview()
    words = " ".join(parts).lower()
    # plain-language requests
    if any(w in words for w in ("ready", "enter now", "can i enter", "what to buy now")):
        return scanner.ready()
    if any(w in words for w in ("backtest", "back test", "performance", "how did", "past result")):
        return scanner.backtest()
    if any(w in words for w in ("call", "entry", "target", "stop loss", "stoploss", "exit")):
        return scanner.calls()
    if len(parts) == 2 and "news" in words:
        other = parts[0] if parts[1].lower() == "news" else parts[1]
        return scanner.news_for(other)
    if any(w in words for w in ("flow", "money", "inflow", "outflow", "top")):
        return scanner.top()
    generic = {"stock", "stocks", "signal", "signals", "now", "today", "all", "me", "opportunity", "opportunities"}
    if len(parts) == 2 and cmd in ("show", "check", "buy", "sell", "about") and parts[1].lower() not in generic:
        return scanner.stock(parts[1])          # "show SBIN", "check ioc"
    if any(w in words for w in ("scan", "signal", "buy", "sell", "stocks", "opportunit", "trade", "show")):
        return scanner.scan()
    # a stock symbol, with or without "/": SBIN, /ioc, m&m
    if len(parts) == 1:
        sym = cmd.lstrip("/")
        if sym and sym.replace("&", "").replace("-", "").isalnum():
            return scanner.stock(sym)
    return "I didn't understand that. Send /help for the commands, or just type a stock name like IOC."


COMMANDS = [
    {"command": "scan", "description": "Strong BUY / SELL signals right now"},
    {"command": "top", "description": "Top money inflows and outflows"},
    {"command": "ready", "description": "Calls you can still enter right now"},
    {"command": "calls", "description": "Today's calls: entry, SL, targets, result, news"},
    {"command": "backtest", "description": "How the calls did over the last month"},
    {"command": "news", "description": "Latest news: /news SBIN"},
    {"command": "help", "description": "How to use this bot"},
]


def register_commands(bot) -> None:
    """Show the tappable command menu in Telegram."""
    try:
        bot._call("setMyCommands", {"commands": COMMANDS})
    except Exception:
        pass


def _is_scan_like(text: str) -> bool:
    t = text.strip().lower()
    return not t.startswith(("/help", "/start", "help", "❓", "/menu", "menu"))


def _send(bot, text: str, markup: dict | None = None) -> None:
    if markup:
        bot.send(text, reply_markup=markup)
    else:
        bot.send(text)


def _send_reply(bot, reply) -> None:
    chunks = _chunks(str(reply))
    for i, chunk in enumerate(chunks):
        _send(bot, chunk, getattr(reply, "markup", None) if i == len(chunks) - 1 else None)


def handle_update(update: dict, bot, scanner: Scanner, owner_chat_id: str) -> bool:
    """Process one Telegram update (a message or a button tap). Returns True if it was answered."""
    if update.get("callback_query"):
        return handle_button(update["callback_query"], bot, scanner, owner_chat_id)
    msg = update.get("message") or update.get("edited_message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text = msg.get("text")
    if not text or not chat_id or chat_id != str(owner_chat_id):
        return False                            # ignore everyone except the owner
    original = bot.chat_id
    bot.chat_id = chat_id
    try:
        if _is_scan_like(text):
            slow = "backtest" in text.lower() or text.lower().startswith("/bt")
            _send(bot, "⏳ Running backtest… the first one takes about 30 s" if slow else "⏳ Scanning…",
                  MAIN_KEYBOARD)
        try:
            reply = reply_for(text, scanner)
        except Exception as exc:                # never leave the user without an answer
            reply = f"⚠️ Something went wrong: {html.escape(str(exc))[:200]}"
        _send_reply(bot, reply)
        return True
    finally:
        bot.chat_id = original


def handle_button(cb: dict, bot, scanner: Scanner, owner_chat_id: str) -> bool:
    """A tap on one of the buttons under a message."""
    msg = cb.get("message") or {}
    chat_id = str(msg.get("chat", {}).get("id", ""))
    if not chat_id or chat_id != str(owner_chat_id):
        return False
    data = cb.get("data") or ""
    answer = getattr(bot, "answer_callback", None)
    if answer:
        try:
            answer(cb.get("id", ""), "Loading…")
        except Exception:
            pass
    original = bot.chat_id
    bot.chat_id = chat_id
    try:
        try:
            if data.startswith("c:"):
                reply = scanner.calls(side=data[2:])
                edit = getattr(bot, "edit", None)
                if edit and msg.get("message_id") and len(reply) <= 4000:
                    try:
                        edit(msg["message_id"], str(reply), reply.markup)    # update the same message
                        return True
                    except Exception as exc:
                        if "not modified" in str(exc):
                            return True
                _send_reply(bot, reply)
            elif data.startswith("n:"):
                _send_reply(bot, scanner.news_for(data[2:]))
            elif data == "rd":
                _send_reply(bot, scanner.ready())
            elif data == "bt":
                _send(bot, "⏳ Running backtest… the first one takes about 30 s")
                _send_reply(bot, scanner.backtest())
            else:
                return False
        except Exception as exc:
            _send(bot, f"⚠️ Something went wrong: {html.escape(str(exc))[:200]}")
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


def poll_forever(bot, scanner: Scanner, owner_chat_id: str, stop: threading.Event | None = None,
                 status: dict | None = None, log: Callable[[str], None] = print) -> None:
    """Ask Telegram for new messages and answer them, until stop is set.

    Used by bot.py on a PC and by the online dashboard (a background thread). Only one copy may poll
    a bot at a time: if Telegram reports a conflict, this copy waits a minute and tries again.
    """
    status = status if status is not None else {}
    stop = stop or threading.Event()
    try:
        bot._call("deleteWebhook", {"drop_pending_updates": False})
    except Exception as exc:
        log(f"Could not clear the webhook ({exc})")
    register_commands(bot)
    offset = None
    while not stop.is_set():
        try:
            payload = {"timeout": 15, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                payload["offset"] = offset
            updates = bot._call("getUpdates", payload).get("result", [])
            status.update(state="running", last_poll=time.time(), error="")
            for upd in updates:
                offset = upd["update_id"] + 1
                handle_update(upd, bot, scanner, owner_chat_id)
                status["answered"] = status.get("answered", 0) + 1
        except Exception as exc:
            text = str(exc)
            conflict = "conflict" in text.lower() or "409" in text
            status.update(state="other-copy" if conflict else "retrying", error=text[:160])
            log(time.strftime("%Y-%m-%d %H:%M:%S") +
                (" Another copy of the bot is running; waiting 60 s" if conflict
                 else f" Connection problem ({text[:120]}); retrying in 5 s"))
            stop.wait(60 if conflict else 5)
