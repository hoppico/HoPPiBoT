# HoPPiBoT

HoPPiBoT is a Telegram-based conversational assistant that integrates with
local or remote LLMs and media-processing tools to provide rich, multi-modal
responses in Telegram chats. It supports document processing, speech
transcription, text-to-speech, and safe admin-driven updates.

Key features
- Conversational AI via configurable LLM backends (local or Ollama/cloud)
- Image handling (photo uploads), PDF/DOCX processing (text extraction or
  page rendering), and OGG/voice audio transcription
- Text-to-speech (TTS) and speech-to-text (STT) helpers with edge-tts/Groq
- Admin commands: diagnostics, per-user storage cleanup, and safe ZIP-based
  hot-updates with backups and optional preflight tests

Requirements
- Python 3.10+ (or newer)
- `ffmpeg` available on PATH for audio conversion
- Optional extras depending on features used:
  - `PyMuPDF` (fitz) for PDF text extraction and rendering
  - `python-docx` for DOCX text extraction
  - `edge-tts` for Microsoft Edge TTS
  - `groq` and `tavily` clients when using Groq/Tavily services

Quick start (development)
1. Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

2. Install dependencies (use `environment.yml` for conda/micromamba or
   create a `requirements.txt` if you prefer `pip`). Example (pip):

```bash
# Example: populate requirements.txt from environment.yml or install manually
# pip install -r requirements.txt
```

3. Configure environment variables (see `src/config.py` for details). At
   minimum you will want to set `TELEGRAM_TOKEN` to run the bot.

4. Start the bot locally:

```bash
python bot.py
```

Configuration (important environment variables)
- `TELEGRAM_TOKEN` — required. Your bot token from BotFather.
- `ADMIN_USER_ID` — Telegram user id allowed to run admin commands (default: 204088595).
- `LLM_MODEL` — Model identifier used for inference (for example `gemini-3-flash-preview:cloud`).
- `ENGINE` — Engine selector used by runtime to adjust behavior (values: `ollama` or `local`, default `ollama`).
- `OLLAMA_ACCOUNT` / `OLLAMA_ALTERNATIVE_API_KEY` — optional alternate Ollama account configuration.
- `TAVILY_API_KEY`, `GROQ_API_KEY` — optional keys for web-search and transcription/tts backends.
- `GROQ_TTS_MODEL`, `GROQ_TTS_VOICE` — override text-to-speech model/voice.
- `BASE_CHAT_DIR`, `BASE_LOG_DIR` — directories for per-user data and admin logs.

Running tests
- The repository contains a self-contained test runner at `tests/run_tests.py`.
  Run it with the same Python interpreter you use for development:

```bash
python3 tests/run_tests.py
# or use pytest directly
pytest -q
```

Updates & deployment
- Administrators can hot-swap code by uploading a ZIP archive containing a
  top-level `bot.py` and the `src/` directory, then invoking the `/update`
  admin command (or uploading the ZIP with caption `/update`). The update
  manager validates the archive, creates a timestamped backup in
  `Older_versions/`, and installs the update. Optional preflight tests can
  be requested with `/update test`.

Where to find more documentation
- Module-level documentation is available in the `docs/` directory (for
  example `docs/bot_map.md`, `docs/telegram_comm.md`, and `docs/config.md`).

Version
- Current package version is recorded in `src/version.data`.
- Current release: 1.5.18 (2026-05-03) — Telegram HTML formatting hardening (llmbot-0044).

Contributing
- Please run tests before opening PRs. Keep `bot.py` minimal — the update
  manager expects a stable top-level entrypoint so hot-swaps and backups
  remain reliable.

For more details see the documentation files under `docs/`.