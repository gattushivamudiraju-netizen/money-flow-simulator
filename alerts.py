"""Scan for Strong BUY/SELL signals and send them to Telegram.

Runs on GitHub Actions every 5 minutes during market hours (see
.github/workflows/alerts.yml), or on your own computer:

    python alerts.py            # scan and send new alerts
    python alerts.py --dry-run  # scan and print, send nothing
    python alerts.py --test     # send one test message (also finds your chat id)

Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (GitHub Secrets, or .env locally).
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import time as dtime
from pathlib import Path

import pandas as pd

from mfs import config
from mfs.alerting import (AlertConfig, TelegramBot, closed_bars, format_alert, load_state, mark_sent,
                          save_state, select_alerts)
from mfs.order_blocks import detect_order_blocks
from mfs.providers import get_provider
from mfs.signals import add_indicators
from mfs.trade_signals import SignalConfig, generate_signals
from mfs.universe import ALERT_SYMBOLS

IST = "Asia/Kolkata"
STATE_FILE = "alerts_state.json"
OPEN, CLOSE = dtime(9, 15), dtime(15, 35)


def market_open(now: pd.Timestamp) -> bool:
    local = now.tz_convert(IST)
    return local.weekday() < 5 and OPEN <= local.time() <= CLOSE


def scan(cfg: AlertConfig, now: pd.Timestamp) -> list[dict]:
    provider = get_provider(config.get("DATA_PROVIDER", "auto"))
    print(f"Data source: {provider.name}")
    data = provider.get_bars(ALERT_SYMBOLS, f"{cfg.interval_minutes}m", "5d")
    print(f"Loaded {len(data)} of {len(ALERT_SYMBOLS)} symbols")
    if getattr(provider, "last_note", ""):
        print(provider.last_note)
    candidates = []
    for sym, df in data.items():
        try:                                   # one stock's odd data must not stop the whole scan
            df = closed_bars(df, now, cfg.interval_minutes)
            if len(df) < 30:
                continue
            if float(df["close"].iloc[-1]) >= cfg.max_price:
                continue
            ind = add_indicators(df)
            sigs = generate_signals(ind, detect_order_blocks(df), SignalConfig())
        except Exception as exc:
            print(f"Skipped {sym}: {type(exc).__name__}: {exc}")
            continue
        if sigs.empty:
            continue
        for _, s in sigs.iterrows():
            candidates.append({
                "symbol": sym, "side": s["side"], "time": s["time"], "price": float(s["price"]),
                "strength": s["strength"], "reasons": s["reasons"],
                "rvol": float(ind["rvol"].iloc[int(s["idx"])]),
            })
    return candidates


def send_test() -> int:
    """Check the bot token, find the chat id if needed (saving it to .env), and send a test message."""
    token = config.get("TELEGRAM_BOT_TOKEN")
    if not token:
        print("ERROR: put TELEGRAM_BOT_TOKEN=<token from @BotFather> in .env first")
        return 1
    bot = TelegramBot(token, config.get("TELEGRAM_CHAT_ID"))
    try:
        if not bot.chat_id:
            bot.chat_id = bot.find_chat_id()
            if not bot.chat_id:
                print("Token OK, but no chat found. Open your bot in Telegram, press START (or send it 'hi'),")
                print("then run this test again.")
                return 1
            env = Path(".env")
            if env.exists():
                text = env.read_text(encoding="utf-8")
                lines = [ln for ln in text.splitlines() if not ln.strip().startswith("TELEGRAM_CHAT_ID")]
                lines.append(f"TELEGRAM_CHAT_ID={bot.chat_id}")
                env.write_text("\n".join(lines) + "\n", encoding="utf-8")
                print(f"Found your chat id {bot.chat_id} and saved it to .env")
            else:
                print(f"Your chat id is {bot.chat_id} - add TELEGRAM_CHAT_ID={bot.chat_id} to .env")
        print(bot.send("✅ <b>Money Flow Simulator</b>: Telegram alerts are working."))
        print(f"Use this chat id for the GitHub secret TELEGRAM_CHAT_ID: {bot.chat_id}")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print alerts instead of sending")
    ap.add_argument("--test", action="store_true", help="send a single test message")
    ap.add_argument("--force", action="store_true", help="run even outside market hours")
    args = ap.parse_args()

    config.load_env()
    cfg = AlertConfig.from_env()
    now = pd.Timestamp.now(tz=IST)

    if args.test:
        return send_test()

    sender = None
    if not args.dry_run:
        token, chat = config.get("TELEGRAM_BOT_TOKEN"), config.get("TELEGRAM_CHAT_ID")
        if not token or not chat:
            print("ERROR: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set")
            return 1
        sender = TelegramBot(token, chat)

    if not args.force and not market_open(now):
        print(f"{now:%a %H:%M} IST: market closed, nothing to do.")
        return 0

    state = load_state(STATE_FILE, now.date())
    print(f"Today so far: {state['count']['BUY']} BUY, {state['count']['SELL']} SELL alerts sent")
    alerts = select_alerts(scan(cfg, now), state, now, cfg)
    if not alerts:
        print("No new alerts.")
    for a in alerts:
        msg = format_alert(a, cfg)
        print("-" * 40 + "\n" + msg)
        if sender:
            try:
                sender.send(msg)
                mark_sent(state, [a])
                time.sleep(1)
            except Exception as exc:  # keep going; it will retry next run
                print(f"Send failed for {a['symbol']}: {exc}")
        else:
            mark_sent(state, [a])
    if sender:
        save_state(STATE_FILE, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
