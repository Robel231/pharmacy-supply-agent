"""`python -m app.telegram` runs the bot (long polling); `link --email` prints a deep link."""

from __future__ import annotations

import argparse
import contextlib
import logging
import sys

from app.config import get_settings
from app.telegram import linking
from app.telegram.bot import Bot
from app.telegram.runner import run_poller
from app.telegram.transport import BotApiTransport, TelegramError


def cmd_link(email: str) -> int:
    username = get_settings().telegram_bot_username
    if not username:
        sys.stderr.write("TELEGRAM_BOT_USERNAME is not set; cannot build the link.\n")
        return 2
    try:
        token = linking.create_link_token(email)
    except linking.LinkError as e:
        sys.stderr.write(f"{e}\n")
        return 1
    sys.stdout.write(f"{linking.deep_link(username, token)}\n")
    sys.stderr.write("Open it in Telegram and press Start. It works once, for 30 minutes.\n")
    return 0


def cmd_run() -> int:
    token = get_settings().telegram_bot_token
    if not token:
        sys.stderr.write("TELEGRAM_BOT_TOKEN is not set; the bot will not start.\n")
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    transport = BotApiTransport(token)
    try:
        me = transport.get_me()
    except TelegramError as e:
        sys.stderr.write(f"Cannot reach Telegram: {e}\n")
        return 1
    logging.getLogger("app.telegram").info("bot @%s polling", me.get("username"))
    with contextlib.suppress(KeyboardInterrupt):
        run_poller(Bot(transport), transport)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.telegram")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("run", help="poll Telegram for updates (the default)")
    link = sub.add_parser("link", help="print a one-time deep link for a user")
    link.add_argument("--email", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "link":
        return cmd_link(args.email)
    return cmd_run()


if __name__ == "__main__":
    sys.exit(main())
