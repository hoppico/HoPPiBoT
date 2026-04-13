#!/usr/bin/env python3
"""Entrypoint for the llm_bot project.

This file wires the refactored modules under `src/` and starts the Telegram
application. The refactored implementation lives in `src/` modules; keep this
file minimal so auto-update/backups are straightforward.
"""
import os
from telegram.ext import ApplicationBuilder

from src import config
from src.telegram_comm import register_handlers
from src.logging_utils import log_admin_event


def main():
    token = config.TELEGRAM_TOKEN
    if not token:
        log_admin_event("error", "TELEGRAM_TOKEN not set in environment.")
        raise SystemExit("TELEGRAM_TOKEN not configured")

    app = ApplicationBuilder().token(token).build()

    current_script_path = os.path.abspath(__file__)
    register_handlers(app, current_script_path)

    log_admin_event("info", "Bot is starting...")
    app.run_polling()


if __name__ == '__main__':
    main()