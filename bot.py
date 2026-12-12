"""Run the on-demand Telegram bot.

    python bot.py          # web server mode (Render): Telegram sends messages to this server
    python bot.py --poll   # PC mode: the bot asks Telegram for new messages itself

Settings (environment variables, or .env on your PC):
    TELEGRAM_BOT_TOKEN      from @BotFather
    TELEGRAM_CHAT_ID        your chat id - the bot ignores everyone else
    UPSTOX_ANALYTICS_TOKEN  optional; without it Yahoo Finance is used
    TELEGRAM_WEBHOOK_SECRET any random text; protects the web server address
    PUBLIC_URL              optional; Render provides RENDER_EXTERNAL_URL automatically
    ALERT_MAX_PRICE         price limit for /scan (default 1000)
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mfs import config
from mfs.alerting import TelegramBot
from mfs.telegram_bot import Scanner, handle_update, register_commands

WEBHOOK_PATH = "/telegram"


def make_bot_and_scanner():
    config.load_env()
    token = config.get("TELEGRAM_BOT_TOKEN")
    owner = config.get("TELEGRAM_CHAT_ID")
    if not token or not owner:
        sys.exit("ERROR: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set")
    max_price = float(config.get("ALERT_MAX_PRICE") or 1000)
    return TelegramBot(token, owner), Scanner(max_price=max_price), owner


# ---------------------------------------------------------------- web server (Render)
def serve() -> None:
    bot, scanner, owner = make_bot_and_scanner()
    secret = config.get("TELEGRAM_WEBHOOK_SECRET")
    public = (config.get("PUBLIC_URL") or config.get("RENDER_EXTERNAL_URL")).rstrip("/")
    port = int(os.environ.get("PORT", "10000"))

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes = b"ok") -> None:
            self.send_response(code)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):                     # health check / wake-up
            self._send(200, b"Money Flow bot is running")

        def do_HEAD(self):
            self._send(200, b"")

        def do_POST(self):
            if self.path != WEBHOOK_PATH:
                return self._send(404, b"not found")
            if secret and self.headers.get("X-Telegram-Bot-Api-Secret-Token") != secret:
                return self._send(403, b"forbidden")
            length = int(self.headers.get("Content-Length") or 0)
            try:
                update = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, b"bad json")
            self._send(200)                   # answer Telegram at once, then work
            threading.Thread(target=handle_update, args=(update, bot, scanner, owner), daemon=True).start()

        def log_message(self, fmt, *args):    # keep logs short, never print tokens
            sys.stderr.write("%s %s\n" % (self.command, self.path.split("?")[0]))

    register_commands(bot)
    if public:
        payload = {"url": public + WEBHOOK_PATH, "allowed_updates": ["message", "callback_query"]}
        if secret:
            payload["secret_token"] = secret
        try:
            bot._call("setWebhook", payload)
            print(f"Webhook set to {public}{WEBHOOK_PATH}")
        except Exception as exc:
            print(f"WARNING: could not set webhook: {exc}")
    else:
        print("WARNING: no PUBLIC_URL / RENDER_EXTERNAL_URL - Telegram can't reach this server")
    print(f"Listening on port {port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


# ---------------------------------------------------------------- polling (PC)
LOCK_PORT = 47653          # a local port used only to stop two bots running at once
_lock_socket = None


def single_instance() -> bool:
    """True if no other copy of the bot is running on this PC."""
    global _lock_socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        s.close()
        return False
    _lock_socket = s                      # keep it open for as long as the bot runs
    return True


def log_to_file(path: str, max_bytes: int = 1_000_000) -> None:
    """Send all output to a log file (used when the bot runs hidden)."""
    try:
        if os.path.exists(path) and os.path.getsize(path) > max_bytes:
            os.replace(path, path + ".old")
    except OSError:
        pass
    f = open(path, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = f


def poll() -> None:
    if not single_instance():
        print("The bot is already running on this PC. Not starting a second copy.")
        return
    print(time.strftime("%Y-%m-%d %H:%M:%S"), "starting")
    bot, scanner, owner = make_bot_and_scanner()
    bot._call("deleteWebhook", {"drop_pending_updates": False})
    register_commands(bot)
    print("Bot is running on this PC. Message it in Telegram. Press Ctrl+C to stop.")
    offset = None
    while True:
        try:
            payload = {"timeout": 15, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                payload["offset"] = offset
            updates = bot._call("getUpdates", payload).get("result", [])
            for upd in updates:
                offset = upd["update_id"] + 1
                handle_update(upd, bot, scanner, owner)
        except KeyboardInterrupt:
            break
        except Exception as exc:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), f"Connection problem ({exc}); retrying in 5 s")
            time.sleep(5)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--poll", action="store_true", help="run on a PC without a public address")
    ap.add_argument("--log", help="write output to this file instead of the screen")
    args = ap.parse_args()
    if args.log:
        log_to_file(args.log)
    poll() if args.poll else serve()
