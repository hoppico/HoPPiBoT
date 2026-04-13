# HoPPiBoT

HoPPiBoT is a Telegram assistant that integrates with local LLMs and media
processing tools to provide conversational AI features inside Telegram chats.

High-level features
- Converse with users using a local or remote LLM backend
- Accept and process images, PDFs, DOCX, and OGG audio files
- Extract text from documents or render PDF pages to images for visual
  inspection when OCR isn't available
- Speech-to-text and text-to-speech support (configurable backends)
- Admin commands for safe updates, configuration, and diagnostics

Quick start (development)
1. Create and activate a Python environment (e.g. micromamba/conda or venv)
2. Install project dependencies (see `environment.yml` or create `requirements.txt`)
3. Configure runtime secrets in a `.env` file at the project root (this
   repository intentionally ignores `.env` from version control)
   - `TELEGRAM_TOKEN` — Bot token from BotFather
   - `ADMIN_USER_ID` — numeric Telegram admin user id
4. Run the bot locally:

```bash
python bot.py
```

Running tests
- Tests are provided under the `tests/` folder and can be run with `pytest`.

Notes
- This repository is under active development. See `docs/` for more module-level
  documentation and developer notes.