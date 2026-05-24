# Bot Map & Architecture

This document maps the key Python modules in `src/` to their responsibilities
and describes the core algorithm flow of the bot (how an incoming Telegram
update is processed end-to-end).

## File Map (module → responsibilities)

- `src/config.py` — Central configuration and client creation.
  - Reads environment variables, creates `tavily` and `groq_client` instances,
    exposes constants like `BASE_CHAT_DIR`, `ADMIN_USER_ID`, `LLM_MODEL`, and `OLLAMA_ACCOUNT` (and `LLM_ENGINE` for engine selection).

- `deploy.py` — Small helper script to package the repository's deployable
  files into `update.zip`. By default the script includes `bot.py`, `src/`,
  `docs/` and `tests/` (preserves relative paths inside the archive).

- `src/telegram_comm.py` — Telegram integration and message handling.
  - Registers CommandHandlers, CallbackQueryHandlers and a single
    MessageHandler (`handle_message`).
  - Admin handlers: `admin_help`, `admin_restart`, `admin_update`, `admin_log`,
    `admin_users`, `admin_getchat`, `admin_llmmodel`, `admin_ollamaaccount`, `admin_button_callback`, `admin_test`.
    - `/test` - Run the project's unit test suite and report a concise summary (total, passed, failures, errors) to the admin. Lists failing test names only when failures/errors are present.
    Note: `admin_llmmodel` and `admin_ollamaaccount` perform safe on-disk `.env`
    updates: a timestamped backup is created, the file is updated atomically,
    and a lightweight test inference is run to validate the new configuration
    before the backup is removed and the service restarted. On validation
    failure the previous `.env` is restored.
  - User handlers: `start`, `handle_message` (the main workhorse).
  - Implements per-user in-memory state: `user_conversations` and
    `user_highest_msg_id` and the "sequential nuke" behavior on edits.
  - Responsible for downloading media, calling PDF/DOCX/text/image/audio
    helpers, building the prompt, calling `llm.chat`, and sending replies.
  - Assistant replies are sanitized through `sanitize_for_telegram_html()` before they are sent so Telegram only sees supported tags.
  - Implements a per-user send throttle to avoid flooding a single chat
    with concurrent messages. The minimum interval is configurable via
    the `USER_MSG_MIN_INTERVAL` environment variable (default: 0.5 seconds).

- `src/llm.py` — LLM wrapper and web search helper.
  - `chat(messages)` forwards message lists to Ollama (or local engine) and
    returns the assistant text. The wrapper now injects a shared Telegram HTML
    style instruction for every configured model so the allowlist and nesting
    rules stay consistent between the LLM wrapper and Telegram handler.
  - `get_web_search(query)` uses Tavily when configured and returns a
    textual search context block.

- `src/speech.py` — Speech-to-text and text-to-speech helpers.
  - `transcribe_audio(path)` uses configured Groq client to transcribe audio.
  - TTS functions synthesize WAVs using `edge-tts` and convert to OGG/OPUS
    (helpers to chunk text, find `ffmpeg`, convert formats, and choose
    voices/models).
  - `detect_language()` for simple language heuristics.

- `src/pdf_utils.py` — PDF processing helpers.
  - `extract_text_from_pdf(path) -> (text, has_text)` and
    `render_pdf_pages_to_images(pdf_path, out_dir, ...)`.
  - Also exposes `extract_text_from_pdf_inline(...)` and
    `render_pdf_pages_to_images_inline(...)` for callers that already run
    inside a dedicated worker process and therefore must avoid nested PDF
    subprocesses.
  - Uses PyMuPDF (fitz) when available. The standalone extraction and render
    wrappers keep their 60-second helper timeouts (`PDF_EXTRACT_MAX_SECONDS`
    and `PDF_RENDER_MAX_SECONDS`), while Telegram-triggered PDF analysis is
    governed by the heavy-task queue timeout.

- `src/docx_utils.py` — DOCX helpers.
  - `extract_text_from_docx(path) -> (text, has_text)` using `python-docx`.
  - `extract_images_from_docx(path, out_dir)` to extract `word/media/` files.

- `src/html_utils.py` — Defensive HTML sanitization and Telegram formatting helpers.
  - `sanitize_for_telegram_html(text)` ensures only Telegram-supported tags
    are kept, repairs misnested supported closers, and drops orphan supported
    closing tags to avoid Telegram `BadRequest`.
  - `build_telegram_html_system_prompt(now)` and `build_telegram_html_style_instruction()` provide the shared Telegram HTML allowlist prompt used by `src.telegram_comm` and `src.llm`.

- `src/tasks.py` — Background task queue wrapper.
  - `submit(fn, *args, on_done=...)` offloads blocking synchronous work
    (for example TTS synthesis) to the configured executor.
  - `submit_low_priority_process(fn, *args, ...)` runs especially heavy user
    work inside a dedicated low-priority subprocess with a hard timeout and a
    small supervisor queue. This is the path used for PDF analysis so the bot
    keeps answering other users and admin commands while a document is being
    processed.
  - Heavy-task tuning is controlled with `HEAVY_TASK_MAX_SECONDS`
    (default `120`), `HEAVY_TASK_NICENESS` (default `15`) and
    `HEAVY_TASK_MAX_CONCURRENT` (default `1`).

- `src/logging_utils.py` — Logging and per-user storage management.
  - `admin_log` now also reports configured `LLM_MODEL` and `OLLAMA_ACCOUNT` read from the project's `.env` file to aid quick admin inspection.
  - `log_admin_event`, `log_exception`, `get_user_dir`, `log_to_file`,
    `get_folder_size`, `enforce_folder_size_limit` (LRU-like cleanup).

- `src/update_manager.py` — Safe update deployment helper.
  - `perform_update(document, context, current_script_path)` downloads a
    .zip, validates required structure (top-level `bot.py` and `src/`), creates a
    timestamped backup (including `bot.py`, the `src/` tree and, when present,
    `docs/` and `tests/`), extracts the uploaded archive into a temporary
    directory for validation, and then moves the new files into place.
    - New behavior: when a top-level directory (for example `src/`, `docs/`, or `tests/`) is present in the uploaded archive the update manager will remove the existing directory contents before installing the archive's files. A backup is created first so rollback remains possible.
  - As an additional safety step, the update manager can execute a
    test runner at `tests/run_tests.py` if one is present in the extracted
    archive. To avoid surprise CI runs during simple hot-swaps this
    preflight test-run is only performed when the admin explicitly
    requests it (for example by invoking the command as `/update test` or
    uploading a zip with the caption `/update test`). If the tests fail
    the update is aborted and the output is reported back to the
    configured admin account for inspection.

## Algorithm Flow (high-level)

The following flow shows the main path for a user update that reaches the
primary message handler and how the pieces interact.

```mermaid
flowchart TD
  User[User action\n(message/photo/voice/document)] -->|Telegram Update| Bot[Bot (telegram_comm.register_handlers)]
  Bot --> Handle[handle_message]

  subgraph MediaHandling
    Handle -->|photo| Photo[Download photo -> save -> add to prompt]
    Handle -->|voice| Voice[Download voice -> transcribe via speech -> user_message]
    Handle -->|.ogg (document)| Ogg[Download .ogg -> transcribe -> user_message]
    Handle -->|document (pdf/docx)| Doc[Download -> PDF/DOCX processing]
    Doc -->|pdf| PdfQueue[Queue low-priority PDF worker]
    PdfQueue -->|pdf has text| PdfText[extract_text_from_pdf_inline -> include text]
    PdfQueue -->|pdf scanned| PdfImages[render_pdf_pages_to_images_inline -> attach images]
    Doc -->|docx text| DocxText[extract_text_from_docx -> include text]
    Doc -->|docx images| DocxImages[extract_images_from_docx -> attach images]
    Handle -->|unknown document| Unknown[Reply: unknown file format -> RETURN]
  end

  Handle --> BuildPrompt[Build system prompt + conversation context + user_message]
  BuildPrompt -->|optional| Search[get_web_search if requested]
  BuildPrompt --> LLM[llm.chat(messages)]
  LLM --> Sanitize[sanitize_for_telegram_html]
  Sanitize --> Send[Send reply (reply_markup: TTS button)]
  Send --> SaveMemory[Append user/assistant to user_conversations and chat_log]

  Send -->|user presses '🔊 Speak'| Callback[admin_button_callback]
  Callback -->|tts| TTS[speech.synthesize_text_to_ogg -> send_voice]

  subgraph AdminPaths
    Bot -->|/update| AdminUpdate[admin_update -> update_manager.perform_update]
    AdminUpdate --> Restart[admin_restart -> systemctl restart llmbot]
  end
```
```

## Key Behavior Notes

- Supported document types: images (photos), PDF, DOCX, and OGG audio files.
  - Unknown binary documents are replied to with a short message and the
    LLM is not invoked (this prevents wasteful model calls for arbitrary
    uploads).
- The handler prefers the user's reply text when a message is a reply to
  a previous document upload (allowing: upload PDF -> then reply "Summarize this").
- Transcription (voice/.ogg) is synchronous inside the handler but uses
  the configured `speech` backend which may raise; failures are reported
  to the user and logged for admins.
- PDF uploads are handled differently: the bot logs the heavy-task start,
  runs the entire PDF pipeline in a low-priority subprocess, and logs the
  total duration or timeout when the work completes.
  When scanned PDFs produce page images the bot includes the original
  document caption (if present) in the text prompt and passes all page
  images together as a list so the LLM can inspect or compare pages.
  The bot removes the generated page image files (e.g. JPGs) after it has
  replied to the user's prompt to avoid accumulating temporary files in
  per-user storage.
- The in-memory conversation buffer `user_conversations` is capped to the
  most recent 10 entries to limit prompt size.
- HTML sanitization is applied to assistant replies before send time to avoid
  Telegram parse errors; the sanitizer repairs misnested supported closers,
  drops orphan supported closing tags, and on `BadRequest` the bot falls back
  to sending raw text.

## Where to look for behavior to change

- To change which file types are accepted: modify the document handling
  branch in `src/telegram_comm.py` (and update `docs/telegram_comm.md`).
- To change transcription/TTS backends or voices: update `src/speech.py` and
  environment defaults in `src/config.py`.
- To tweak storage limits: adjust `MAX_SIZE` and `TARGET_SIZE` in
  `src/logging_utils.py::enforce_folder_size_limit`.

- To change the periodic health/test checks: see `src/periodic_tests.py` and
  the scheduling hook in `src/telegram_comm.py::register_handlers`. The bot
  schedules `periodic_test_job` via the application's `JobQueue` to run
  daily at 10:00 and 22:00 local time (with an initial run shortly after
  startup). The job runs `tests/run_tests.py` and reports failures to the
  configured admin account. Adjust schedule or disable scheduling in
  `register_handlers` if different behavior is desired.

## Versioning

- Repository version data is stored in `src/version.data` and should be
  updated on releases. The file contains the released `version` and the
  `date` of the release. Example JSON: `{"version": "1.0.0", "date": "2026-04-13"}`.
- Versioning rule for tickets: When implementing a ticket decide whether
  to increment the major (X), minor (Y) or patch (Z) component. For
  documentation-only changes and small fixes increment the patch (Z).
  Update the release date in `src/version.data` when publishing the change.

- Current release: `1.5.19` (patched 2026-05-24) — Telegram HTML prompt and sanitizer hardening for llmbot-0045.

---
---

This file is intended as a quick reference for maintainers to understand
how code modules interact and where to make focused changes. For handler
implementation details see `docs/telegram_comm.md` and the corresponding
source files in `src/`.
