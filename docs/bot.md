# bot.py — Entrypoint

Purpose
- Minimal application entrypoint for the llm_bot project. Keeps startup logic separate from business logic so the project can be updated and restarted atomically.

Public Symbols
- `main()` — Build the Telegram `Application`, register handlers, and start polling.

Behavior / Flow
- Reads `TELEGRAM_TOKEN` from `src.config`. If missing, logs an error and exits with `SystemExit`.
- Calls `ApplicationBuilder().token(token).build()` to create the `telegram` application.
- Computes `current_script_path = os.path.abspath(__file__)` and passes this path to `src.telegram_comm.register_handlers()` so the update manager has a reliable path to back up and replace.
- Logs startup and calls `app.run_polling()` to start the bot loop.

Important Notes for Maintenance
- Keep this file minimal: complex logic here complicates the update/backup process. The update manager expects a top-level `bot.py` with a stable path.
- When performing ZIP-based updates, this file will be replaced from the uploaded archive. Avoid adding runtime state in module-level variables that must persist across an update.

Testing / CI
- Unit-test by mocking `ApplicationBuilder` and asserting `register_handlers` is called with the expected `current_script_path`.
- Short integration/smoke test can start the app with `ApplicationBuilder().token('FAKE').build()` and ensure no exceptions during `register_handlers` (mock external dependencies).

Recommended Next Steps
- Keep `bot.py` free of side effects so hot-swap and backup logic are reliable.
