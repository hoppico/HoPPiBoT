# src/telegram_comm.py — Telegram Communication Layer

Purpose
- Contain all Telegram handler logic and glue code: admin-only operations, user-facing commands, message processing (images, voice), and integration points with the LLM, transcription, and update subsystems.

Module-level State
- `user_conversations: dict[int, list]` — in-memory conversation buffers keyed by user id; keeps the recent user/assistant exchanges used to build prompts for the LLM.
- `user_highest_msg_id: dict[int, int]` — tracks the highest message ID seen per chat so the bot can delete messages that were sent after an edited message (the "sequential nuke").

Admin Handlers
- `admin_help(update, context)`:
  - Shows an admin help message and an inline keyboard with common admin actions. Only accessible to `config.ADMIN_USER_ID`.
  - The inline keyboard now includes a `/test` button so admins can trigger a test run from the menu.
- `admin_restart(update, context)`:
  - Initiates a `systemctl restart llmbot` via `subprocess.Popen`. Only accessible to admin. Logs the restart event.
  - `admin_update(update, context, current_script_path)`:
  - Controller for `/update` — accepts a `.zip` upload (or a reply to one) and delegates to `update_manager.perform_update(...)`. Only accessible to admin. On success, notifies admin and calls `admin_restart`.
  - Note: The update process now also backs up and can replace the `docs/` and `tests/` directories when present, preserving maintenance artifacts and CI test files during updates.
  - New behavior: the admin may also send the `.zip` file and set its caption to `/update` (for example `/update test`) in the same message. When invoking `/update test` the handler will perform a preflight test-run using any `tests/run_tests.py` found in the archive; otherwise the archive is validated and installed without running tests. The caption-based upload preserves optional args by copying them into `context.args` so `test` is honored.

- `admin_test(update, context, current_script_path)`:
  - `/test` — Admin-only command that runs the repository's unit tests from the project root and replies with a concise summary: total tests, passed, failures, and errors. When failures or errors occur the reply includes a short list of the failing test names (method/function names only) to aid triage.

- `admin_llmmodel(update, context)`:
  - `/llmmodel <model_name>` — Atomically updates the `LLM_MODEL` entry in the project's `.env` file (one directory above `src/`) to `LLM_MODEL=<model_name>`, verifies the change was written, replies to the admin showing only the updated line, and then triggers a restart via the existing `/restart` flow. Only accessible to `config.ADMIN_USER_ID`.

- `admin_ollamaaccount(update, context)`:
  - `/ollamaaccount <account>` — Atomically updates the `OLLAMA_ACCOUNT` entry in the project's `.env` file (one directory above `src/`) to `OLLAMA_ACCOUNT=<account>`, verifies the change was written, replies to the admin showing only the updated line, and then triggers a restart via the existing `/restart` flow. Only accessible to `config.ADMIN_USER_ID`.

- `🔊 Speak` (TTS button available to all users):
  - Every assistant response includes an inline button labeled "🔊 Speak" beneath the message.
  - When a user presses the button the bot:
    1. Reads the assistant message text (from `query.message.text` / `caption`).
    2. Calls `speech.synthesize_text_to_ogg(...)` to create an OGG voice file.
    3. Sends the resulting OGG as a Telegram voice note back to the pressing user (`send_voice`).
  - Implementation details:
    - TTS is run in a threadpool (`run_in_executor`) to avoid blocking the event loop.
    - Generated OGG files are stored in the pressing user's per-user folder (via `get_user_dir`) and cleaned up by `enforce_folder_size_limit`.
    - Under the hood, `src.speech` synthesizes WAV audio with Groq Orpheus and converts it to Telegram-compatible OGG/OPUS before `send_voice` is called.
    - Admin-only actions (hardware status, user listing, updates) remain gated to `config.ADMIN_USER_ID`.
- `admin_log(update, context)`:
  - Replies with hardware status (disk/free, memory) and attaches today's admin log file if present.
  - The reply also includes the current bot `Version` and the `release date` read from `src/version.data` when present so admins can quickly see which release is running.
  - Additionally includes the current configured `LLM_MODEL` and `OLLAMA_ACCOUNT` values read from the project `.env` file (one directory above `src/`) so admins can verify runtime configuration quickly.

- `memfree(update, context)`:
  - `/memfree <user_id> <ext>` — Admin-only command to delete files matching the given extension
    from the per-user `chats/user_<user_id>/` directory. Replies with a summary
    of how many files were removed and logs the action to the admin log.
  - Replies with hardware status (disk/free, memory) and attaches today's admin log file if present. The reply now also includes a short "tail" (last 5 lines) of the most recent admin log file so admins can quickly inspect recent errors inline.
- `admin_users(update, context)`:
  - Lists `BASE_CHAT_DIR` subfolders along with storage usage computed via `get_folder_size()`.
- `admin_getchat(update, context)`:
  - /getchat <user_id> — attaches the user's `chat_log.txt` as a document.
- `admin_button_callback(update, context)`:
  - Handles inline keyboard callback presses from the admin menu and delegates to the corresponding admin handler. Verifies `from_user.id` equals `config.ADMIN_USER_ID`.

User-facing Handlers
- `start(update, context)`:
  - Welcome message; records initial message id into `user_highest_msg_id` and logs start in the user's `chat_log.txt`.
- `handle_message(update, context)`:
  - Single handler for regular messages and edited messages. Accepts `TEXT`, `PHOTO`, `VOICE`, and Python documents (the latter are used only for updates but are now restricted to `.zip` at the handler level). Excludes commands.

Key Message Processing Flow (handle_message)
1. Determine `message` from `update.message` or `update.edited_message` and compute `is_edit`.
2. Update and maintain `user_highest_msg_id`.
3. Sequential Nuke (on edit):
   - If `is_edit` is True, delete messages with IDs between the edited message's `message_id + 1` and the highest seen ID for that user.
   - Trim `user_conversations[user_id]` to remove any entries whose `msg_id` is >= the edited `message_id` so conversation memory matches visible chat.
  - The temporary status message "⌛ Processing the referenced document..." is only shown when the edited message is a reply to a message that contains a document. Simple text edits that are not replying to a document will not produce this status message. When present, the hourglass status is removed during processing (the sequential-nuke and subsequent cleanup delete the temporary message); tests verify this flow.
4. Image handling:
   - If `message.photo`, download the largest version (last in `message.photo` array) and store it in the user's folder. Call `enforce_folder_size_limit(user_dir)` after the download.
   - If no caption/text was provided, set `user_message = "Please describe this image in detail."` so the LLM knows to comment on it.
4.5 PDF handling:
    - The bot accepts PDF documents sent as attachments.
    - All Telegram-triggered PDF work now runs behind `tasks.submit_low_priority_process(...)` so the main handler does not block while probing or rendering the document.
    - Before queueing PDF work, the bot logs that a heavy task has started. When the work completes, fails, or times out, it logs the total duration.
    - The low-priority subprocess queue is tuned with environment variables:
      - `HEAVY_TASK_MAX_SECONDS` — end-to-end wall-clock timeout for a PDF job. Default: `120` seconds.
      - `HEAVY_TASK_NICENESS` — positive nice increment applied to the PDF worker process so regular bot work keeps scheduler priority. Default: `15`.
      - `HEAVY_TASK_MAX_CONCURRENT` — number of heavy PDF jobs allowed at once. Default: `1` to avoid driving CPU usage to 100%.
    - Two PDF processing modes still exist inside that worker:
      - Text PDFs: When the PDF contains machine-selectable text (no OCR required), the text is extracted and appended to the LLM prompt as an explicit block labeled `Referenced PDF` or `Attached PDF`.
      - Scanned/Locked PDFs: If no extractable text is found, every PDF page is rendered to high-quality JPEG (jpg) images (zoom=1.0) and attached to the LLM message as images. The LLM is instructed to visually inspect the images and answer the user's prompt. When images are attached the bot also includes the original document caption (if present) in the text prompt so the LLM sees the caption alongside the images.
    - If a PDF job exceeds the heavy-task timeout, the bot kills the worker process and tells the user the document was dismissed to preserve responsiveness.
    - Prompt sources for PDFs:
      - If the user uploads a PDF with a caption, the caption is used as the user's prompt and the PDF content is appended.
      - If the user replies to a previous message that contains a PDF (i.e., uploads a PDF and then sends a follow-up reply asking a question), the reply text is used as the primary prompt and the referenced PDF is downloaded and appended (either as extracted text or images).
    - Implementation notes:
      - Uses `PyMuPDF` (imported as `fitz`) to extract text and render pages. Add `PyMuPDF` to your environment to enable this feature.
      - No OCR is performed by default; add a Tesseract-based fallback if you need OCR for low-quality scans.
4.6 DOCX handling:
    - The bot accepts Microsoft Word `.docx` files sent as attachments. Two processing modes exist:
      - Text DOCX: When the `.docx` contains selectable text, the text is extracted and appended to the LLM prompt as an explicit block labeled "Attached DOCX (extracted text)".
      - Image-heavy DOCX: If no meaningful text is present (for example, the document contains only images), embedded media from `word/media/` are extracted and attached to the LLM message as images so the assistant can visually inspect them.
    - Prompt sources for DOCX files:
      - If the user uploads a DOCX with a caption, the caption is used as the user's prompt and the DOCX content is appended.
      - If the user replies to a previous message that contains a DOCX, the reply text is used as the primary prompt and the referenced DOCX is downloaded and appended (text or embedded images).
    - Implementation notes:
      - Uses `python-docx` for text extraction when available. Use `pip install python-docx` to enable text extraction.
      - Embedded images are extracted from the DOCX package (zip) `word/media/` directory and saved to the user's folder for the LLM to consume.
4.7 Unsupported / Unknown Documents:
    - When a user uploads a document type that the bot does not explicitly support, the bot will reply with a short, friendly message informing the user of the supported formats and will NOT invoke the LLM. This prevents wasteful model calls on arbitrary or potentially large binary attachments.
    - Supported document/attachment types: images (photo uploads), PDF (`.pdf`), Microsoft Word (`.docx`), and OGG audio files (`.ogg`).
    - Example behavior: uploading `archive.zip` or an unknown binary will produce a reply like "❌ Unknown file format. I can only process images, PDF, DOCX, and OGG audio files." and the handler will return early.
5. Voice handling:
   - Send a temporary status message like "Listening..." and store its `message_id` in `user_highest_msg_id`.
   - Download the voice file to disk and call `speech.transcribe_audio(voice_path)`. On success, edit the status message to show the transcribed text and proceed.
   - On failure (e.g., no Groq client), edit the status message to a friendly failure message and return.
6. Reply context:
   - If the user replied to a previous message, append a short context marker to `user_message` so the LLM sees the referenced text.
7. Logging:
   - Append the user message to the per-user `chat_log.txt` (via `log_to_file`).
8. Web-search integration:
   - If `user_message` contains any keyword from a small list (e.g., `search`, `find`, `look up`), call `llm.get_web_search(user_message)` and append the returned context to the system prompt.
9. Build system prompt and messages list:
  - The `system` role includes the current date and a strict Telegram HTML allowlist (`<b>`, `<strong>`, `<i>`, `<em>`, `<u>`, `<ins>`, `<s>`, `<strike>`, `<del>`, `<span class="tg-spoiler">`, `<tg-spoiler>`, `<a href="http(s)://...">`, `<a href="tg://user?id=...">`, `<a href="mailto:...">`, `<tg-emoji emoji-id="...">fallback emoji</tg-emoji>`, `<tg-time>`, `<code>`, `<pre>`, `<pre><code class="language-...">`, `<blockquote>`, and `<blockquote expandable>`). The prompt treats Telegram HTML as a strict grammar, tells the LLM to avoid unsupported tags and malformed nesting, and instructs it to fall back to plain text when unsure. Recent messages from `user_conversations` are appended, followed by the current user message. Local image file paths are included in the message payload when available.
10. LLM call and reply:
  - Call `llm.chat(messages)` and sanitize the assistant text before sending it to Telegram so malformed or unsupported tags are repaired, stripped, or escaped consistently. If sending the response with `parse_mode=HTML` still raises `BadRequest` (HTML parse failure), fall back to sending the sanitized text without `parse_mode` and log a warning.
  - New normalization: before HTML sanitization the handler now runs a short normalization pass that:
    - converts `<br>` tags to newlines and collapses `<br>` followed by dash-like characters into a clean newline + em-dash sequence (`\n— `) to avoid stray inline artifacts;
    - converts common LaTeX-style inline math tokens like `$\\rightarrow$` into their Unicode equivalents (for example `→`) and strips surrounding dollar delimiters so unsupported math markup doesn't break Telegram HTML parsing.
  - Tag validation and attribute rules:
    - Unknown or unsupported tags (for example `<hr>`, `<script>`, or custom tags) are not forwarded to Telegram; `<hr>` is converted to a plain-text separator (`\n—\n`) and other unknown tags are escaped so they appear literally instead of being parsed by Telegram.
    - Link tags `<a href="...">` are strictly validated: only `http://`, `https://`, `mailto:`, and `tg://user?id=...` links are permitted. Links with other schemes or missing `href` attributes are stripped so only their text content remains.
    - Supported closing tags are validated structurally: orphan closing tags (for example stray `</b>`) are dropped, while misnested supported tags are repaired by closing inner tags first.
    - `span` is only allowed when used as a spoiler (`<span class="tg-spoiler">`); `tg-emoji` requires a valid numeric `emoji-id`, while legacy malformed `emoji="..."` output is collapsed to visible emoji text where possible.
    - The sanitizer preserves valid `<pre><code class="language-...">...</code></pre>` blocks and strips unknown attributes from allowed tags to reduce the risk of malformed HTML reaching Telegram.
11. Memory capping:
   - Append the `user` and `assistant` messages to `user_conversations[user_id]` and keep only the most recent 10 entries to limit prompt size.

Other Helpers
- `make_update_handler(current_script_path)` — small helper to create an async handler that calls `admin_update` with the `current_script_path` captured at startup.
- `register_handlers(app, current_script_path)` — registers all CommandHandler, CallbackQueryHandler, and MessageHandler filters. The `MessageHandler` accepts edited messages and media and excludes commands.

Important Variables / Config
- `config.ADMIN_USER_ID` — the authoritative admin user id. All admin handlers check this value and respond with "Unauthorized" when the caller is not the admin.
- `config.BASE_CHAT_DIR` and `config.BASE_LOG_DIR` — used for per-user data and admin logs.

Security & Safety Notes
- The sequential nuke deletes messages by message id; Telegram privileges and failure modes (messages already deleted, lacking permissions) are handled by catching `BadRequest` and logging warnings for other exceptions.
 - To reduce message floods when several send operations occur concurrently for the same user, the module enforces a small per-user send interval. The minimum interval is configurable via the `USER_MSG_MIN_INTERVAL` environment variable (default: `0.5` seconds). This serializes sends to a single chat and reduces race conditions and Telegram API errors.
- `admin_update` now accepts only ZIP archives. The update manager validates the archive (presence of `bot.py` and `src/`) and performs ZipSlip checks before extracting.

Testing Recommendations
- Unit tests should stub `context.bot.get_file()` and `speech.transcribe_audio` calls; the test suite contains `DummyBot`/`DummyFile` patterns for this.
- Test the sequential nuke logic by simulating edited messages with `user_conversations` pre-filled and verifying entries and deletion behavior.
- Test admin gating by simulating `message.chat_id` values and asserting unauthorized replies are returned for non-admin users.

Maintenance Tips
- Keep heavy blocking work outside of handlers (or push to background workers) to avoid long-running handler tasks blocking other updates.
- Route future CPU-heavy user features through the same low-priority subprocess queue pattern used for PDFs if they can monopolize the event loop or CPU.
- When changing the `system` prompt rules or permitted HTML tags, update tests that assert the prompt allowlist and the HTML sanitizer behavior.
