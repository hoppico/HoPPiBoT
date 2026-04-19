"""Telegram communication layer.

This module contains all Telegram handler logic: admin-only commands,
user-facing commands, message processing (images, voice notes), and the
integration points with the LLM, transcription, and update subsystems.

Keeping the Telegram-specific code here keeps the rest of the project
focused on pure functionality and makes testing the bot easier.
"""

import os
import datetime
import subprocess
import shutil
import html
import asyncio
import time
import json
import sys
import re
from types import SimpleNamespace

from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

from . import config, llm, speech, update_manager
from . import tasks
import copy
from .periodic_tests import periodic_test_job
from .logging_utils import log_admin_event, log_to_file, get_user_dir, get_folder_size, enforce_folder_size_limit
from .html_utils import sanitize_for_telegram_html
from .pdf_utils import extract_text_from_pdf_inline, render_pdf_pages_to_images_inline
from .docx_utils import extract_text_from_docx, extract_images_from_docx


# In-memory conversation tracking (kept in this module)
# - `user_conversations[user_id]` stores recent exchanges for context
# - `user_highest_msg_id[user_id]` tracks the last-seen message id so
#   the bot can delete messages sent after an edited message (sequential nuke)
user_conversations = {}
user_highest_msg_id = {}  # Tracks the absolute highest message ID per chat
# Per-user send throttling to avoid flooding a single chat with
# concurrent messages. Tests and operators can tune the minimum
# interval via the `USER_MSG_MIN_INTERVAL` env var (seconds).
user_send_locks = {}
user_last_send = {}
MIN_USER_MSG_INTERVAL = float(os.environ.get('USER_MSG_MIN_INTERVAL', '0.5'))


def _get_user_lock(user_id: int):
    lock = user_send_locks.get(user_id)
    if not lock:
        lock = asyncio.Lock()
        user_send_locks[user_id] = lock
    return lock


async def send_rate_limited(user_id: int, send_callable):
    """Run `send_callable()` (an async callable) while ensuring at least
    MIN_USER_MSG_INTERVAL seconds elapse between sends to the same user.

    `send_callable` should be a zero-arg callable that returns an awaitable
    (for example: `lambda: message.reply_text("hi")`).
    """
    lock = _get_user_lock(user_id)
    async with lock:
        now = time.monotonic()
        last = user_last_send.get(user_id, 0)
        wait = MIN_USER_MSG_INTERVAL - (now - last)
        if wait > 0:
            try:
                await asyncio.sleep(wait)
            except Exception:
                # Sleep failures are non-fatal; continue to send
                pass
        result = await send_callable()
        user_last_send[user_id] = time.monotonic()
        return result


def _read_version_info():
    """Read the repository version info from a simple `version.data` file
    placed next to this module (src/version.data). The file is expected to be
    JSON like: {"version": "1.0.0", "date": "2026-04-13"} but a simple
    fallback parsing is attempted for other formats.
    Returns a tuple: (version or None, date or None).
    """
    version_path = os.path.join(os.path.dirname(__file__), 'version.data')
    try:
        if not os.path.exists(version_path):
            return None, None

        with open(version_path, 'r', encoding='utf-8') as vf:
            raw = vf.read().strip()
            if not raw:
                return None, None
            try:
                obj = json.loads(raw)
                version = obj.get('version') or obj.get('ver')
                date = obj.get('date') or obj.get('released') or obj.get('release_date')
                return version, date
            except Exception:
                # Fallback: try a simple whitespace-separated line: "1.0.0 2026-04-13"
                parts = raw.split()
                if len(parts) >= 2:
                    return parts[0], parts[1]
                return raw, None
    except Exception:
        return None, None


def _build_llm_messages(system_content: str, conversation_snapshot, current_msg: dict):
    messages = [{"role": "system", "content": system_content}]

    for msg in conversation_snapshot:
        clean_msg = {"role": msg.get("role"), "content": msg.get("content")}
        if "images" in msg:
            clean_msg["images"] = msg["images"]
        messages.append(clean_msg)

    messages.append(current_msg)
    return messages


def _run_pdf_analysis_job(job: dict) -> dict:
    prompt_text = job.get("prompt_text", "") or ""
    document_caption = job.get("document_caption", "") or ""
    attachment_label = job.get("attachment_label", "Attached PDF")

    extracted_text, has_text = extract_text_from_pdf_inline(job["doc_path"])
    if has_text and extracted_text.strip():
        header = f"\n\n--- {attachment_label} (extracted text) ---\n"
        header += f"{job.get('caption_label', 'PDF caption')}:\n{document_caption}\n\nPDF extracted text:\n{extracted_text}"
        content = header
        if job.get("prefix_prompt") and prompt_text:
            content = f"{prompt_text}\n\n{header}"
        current_msg = {"role": "user", "content": content}
    else:
        images = render_pdf_pages_to_images_inline(job["doc_path"], job["user_dir"], zoom=1.0, image_format='jpg')
        # Include the user's prompt and, when available, the original
        # document caption so the LLM sees the caption alongside the images.
        header = ""
        document_caption = job.get("document_caption", "") or ""
        caption_label = job.get("caption_label", "PDF caption")
        if document_caption:
            header = f"\n\n--- {attachment_label} (no extractable text) ---\n"
            header += f"{caption_label}:\n{document_caption}\n\n"

        content = prompt_text or job.get("default_image_prompt") or "Please analyze the attached PDF pages."
        if header:
            content = f"{content}\n\n{header}"
        content += "\n\n[Attached PDF pages included as images below — please visually inspect each image and answer the user's request.]"
        current_msg = {"role": "user", "content": content, "images": images}

    response_text = llm.chat(
        _build_llm_messages(job["system_content"], job["conversation_snapshot"], current_msg)
    )
    return {"current_message": current_msg, "response_text": response_text}


async def _queue_pdf_analysis(
    *,
    message,
    context,
    user_id: int,
    user_msg_id: int,
    user_dir: str,
    doc_path: str,
    prompt_text: str,
    document_caption: str,
    attachment_label: str,
    caption_label: str,
    prefix_prompt: bool,
    default_image_prompt: str,
    system_content: str,
):
    log_admin_event(
        "info",
        f"Queued heavy PDF task for user {user_id}: {os.path.basename(doc_path)} ({attachment_label.lower()}).",
    )

    queued_status = None
    try:
        queued_status = await message.reply_text(
            "📥 Queued document for processing — I'll notify you when ready.",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        queued_status = None

    conversation_snapshot = copy.deepcopy(user_conversations.get(user_id, []))
    job_payload = {
        "doc_path": doc_path,
        "prompt_text": prompt_text,
        "document_caption": document_caption,
        "attachment_label": attachment_label,
        "caption_label": caption_label,
        "prefix_prompt": prefix_prompt,
        "default_image_prompt": default_image_prompt,
        "system_content": system_content,
        "conversation_snapshot": conversation_snapshot,
        "user_dir": user_dir,
    }

    async def _cleanup_status():
        try:
            if queued_status and getattr(queued_status, 'message_id', None):
                await context.bot.delete_message(chat_id=user_id, message_id=queued_status.message_id)
        except Exception:
            pass

    async def _on_done(task_result):
        try:
            duration_seconds = float(task_result.get('duration_seconds', 0.0) or 0.0)
            payload = task_result.get('result') or {}
            response_text = payload.get('response_text', '')
            current_msg = payload.get('current_message') or {
                "role": "user",
                "content": prompt_text or default_image_prompt,
            }

            log_admin_event(
                "info",
                f"Heavy PDF task completed for user {user_id} in {duration_seconds:.3f}s.",
            )
            log_to_file(user_id, "assistant", response_text)

            send_text = response_text
            try:
                if getattr(config, 'LLM_ENGINE', '').lower() == 'local':
                    send_text = sanitize_for_telegram_html(response_text)
            except Exception as exc:
                log_admin_event('warning', f'HTML sanitizer failed during PDF response for user {user_id}: {exc}')

            reply_markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton(text="🔊 Speak", callback_data="tts")]]
            )

            try:
                sent_msg = await send_rate_limited(
                    user_id,
                    lambda: message.reply_text(send_text, parse_mode=ParseMode.HTML, reply_markup=reply_markup),
                )
            except BadRequest as exc:
                log_admin_event(
                    "warning",
                    f"HTML Parse Error for user {user_id}: {exc}. Falling back to raw text.",
                )
                sent_msg = await send_rate_limited(
                    user_id,
                    lambda: message.reply_text(response_text, reply_markup=reply_markup),
                )

            if sent_msg:
                user_highest_msg_id[user_id] = max(user_highest_msg_id[user_id], sent_msg.message_id)

            user_entry = {
                "role": "user",
                "content": current_msg.get("content", prompt_text or default_image_prompt),
                "msg_id": user_msg_id,
            }
            if "images" in current_msg:
                user_entry["images"] = current_msg["images"]

            user_conversations[user_id].append(user_entry)
            if sent_msg:
                user_conversations[user_id].append(
                    {"role": "assistant", "content": response_text, "msg_id": sent_msg.message_id}
                )

            if len(user_conversations[user_id]) > 10:
                user_conversations[user_id] = user_conversations[user_id][-10:]
            # After the assistant reply has been sent and the conversation
            # updated, remove any temporary images generated for the PDF.
            # This keeps per-user storage tidy and prevents orphaned JPGs
            # from accumulating in the user's folder.
            try:
                if "images" in current_msg:
                    for img_path in current_msg.get("images", []) or []:
                        try:
                            if img_path and os.path.exists(img_path):
                                os.remove(img_path)
                        except Exception as img_exc:
                            log_admin_event(
                                "warning",
                                f"Failed to remove PDF-rendered image for user {user_id}: {img_path} ({img_exc})",
                            )
                # Remove references to any deleted image files from the
                # in-memory conversation buffer so future LLM calls do not
                # attempt to serialize non-existent files (which can cause
                # local engine errors like missing file paths during upload).
                try:
                    conv = user_conversations.get(user_id, [])
                    for entry in conv:
                        if not isinstance(entry, dict):
                            continue
                        if "images" in entry:
                            filtered = [p for p in (entry.get("images") or []) if p and os.path.exists(p)]
                            if filtered:
                                entry["images"] = filtered
                            else:
                                entry.pop("images", None)
                except Exception:
                    # Non-fatal: ensure cleanup doesn't break the main flow
                    pass
            except Exception:
                # Protect the main flow from any cleanup failures.
                pass
        except Exception as exc:
            log_admin_event("error", f"Failed to deliver background PDF result for user {user_id}: {exc}")
        finally:
            await _cleanup_status()

    async def _on_timeout(task_result):
        duration_seconds = float(task_result.get('duration_seconds', 0.0) or 0.0)
        log_admin_event(
            "warning",
            f"Heavy PDF task timed out for user {user_id} after {duration_seconds:.3f}s.",
        )
        try:
            timeout_msg = await send_rate_limited(
                user_id,
                lambda: message.reply_text(
                    "❌ This PDF was heavier than the bot's background processing budget, so it was dismissed. Try a smaller file or split it into parts."
                ),
            )
            if timeout_msg:
                user_highest_msg_id[user_id] = max(user_highest_msg_id[user_id], timeout_msg.message_id)
        except Exception:
            pass
        finally:
            await _cleanup_status()

    async def _on_error(task_result):
        duration_seconds = float(task_result.get('duration_seconds', 0.0) or 0.0)
        error_text = task_result.get('error', 'Unknown PDF processing failure')
        tb_text = task_result.get('traceback')
        if tb_text:
            log_admin_event(
                "error",
                f"Heavy PDF task failed for user {user_id} after {duration_seconds:.3f}s: {error_text}\n{tb_text}",
            )
        else:
            log_admin_event(
                "error",
                f"Heavy PDF task failed for user {user_id} after {duration_seconds:.3f}s: {error_text}",
            )

        try:
            error_msg = await send_rate_limited(
                user_id,
                lambda: message.reply_text("❌ Failed to process your PDF."),
            )
            if error_msg:
                user_highest_msg_id[user_id] = max(user_highest_msg_id[user_id], error_msg.message_id)
        except Exception:
            pass
        finally:
            await _cleanup_status()

    task = tasks.submit_low_priority_process(
        _run_pdf_analysis_job,
        job_payload,
        timeout=tasks.HEAVY_TASK_MAX_SECONDS,
        niceness=tasks.HEAVY_TASK_NICENESS,
        on_done=_on_done,
        on_error=_on_error,
        on_timeout=_on_timeout,
    )

    # Yield once to the event loop so test harnesses that stub
    # `submit_low_priority_process` by running the job inline and
    # scheduling `on_done` via `create_task` have a chance to execute
    # the scheduled callbacks before this coroutine returns. This
    # improves determinism in unit tests without introducing a real
    # delay in production.
    try:
        await asyncio.sleep(0)
    except Exception:
        pass


# Admin command: show available admin operations and inline buttons
async def admin_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    help_msg = (
        "🛡️ <b>Admin Commands</b>\n\n"
        "/adminlog - View hardware status and fetch daily error log\n"
        "/users - List all active users and storage consumption\n"
        "/getchat &lt;user_id&gt; - Download the chat log of a specific user\n"
        "/update - Upload a ZIP archive (bot.py + src/) or reply to a .zip to hot-swap code\n"
        "/llmmodel &lt;model_name&gt; - Update the configured LLM model and restart\n"
        "/ollamaaccount &lt;account&gt; - Update the Ollama account used and restart\n"
        "/memfree &lt;user_id&gt; &lt;ext&gt; - Delete saved files of the given extension for a user\n"
        "/restart - Restart the llmbot service on the host machine\n"
        "/test - Run the project's unit tests and report a concise summary\n"
        "/help - Display this command list"
    )

    keyboard = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(text="/adminlog", callback_data="adminlog"), InlineKeyboardButton(text="/users", callback_data="users")],
            [InlineKeyboardButton(text="/restart", callback_data="restart"), InlineKeyboardButton(text="/help", callback_data="help")],
            [InlineKeyboardButton(text="/test", callback_data="test")]
        ]
    )

    await message.reply_text(help_msg, parse_mode=ParseMode.HTML, reply_markup=keyboard)


# Admin command: restart the system service running the bot
async def admin_restart(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    await message.reply_text("🔄 Restarting bot service via systemctl...", parse_mode=ParseMode.HTML)
    log_admin_event("info", "Admin initiated a bot restart.")

    try:
        subprocess.Popen(["sudo", "systemctl", "restart", "llmbot"])
    except Exception as e:
        error_str = html.escape(str(e))
        log_admin_event("error", f"Failed to restart service: {e}")
        await message.reply_text(f"❌ <b>Restart failed:</b>\n<pre>{error_str}</pre>", parse_mode=ParseMode.HTML)


# Admin command: update the running bot by replacing the script file
async def admin_update(update: Update, context: ContextTypes.DEFAULT_TYPE, current_script_path: str):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    document = message.document
    if not document and message.reply_to_message:
        document = message.reply_to_message.document

    if not document:
        await message.reply_text(
            "⚠️ Please attach a `.zip` archive containing `bot.py` and `src/`, or reply to an uploaded `.zip` with `/update`.",
            parse_mode=ParseMode.MARKDOWN
        )
        return

    # Only accept ZIP archives for updates
    filename = getattr(document, 'file_name', '') or ''
    if not filename.lower().endswith('.zip'):
        await message.reply_text("❌ The uploaded file must be a ZIP archive (.zip).", parse_mode=ParseMode.HTML)
        return

    await message.reply_text("📥 Downloading update archive...", parse_mode=ParseMode.HTML)
    log_admin_event("info", "Admin initiated a bot update via /update.")

    # Determine whether the admin requested a preflight test-run by
    # passing an explicit `test` argument to the command (for example:
    # `/update test`). When invoked via a caption-based upload the
    # caption handler will populate `context.args` accordingly so the
    # same flag is honored.
    try:
        args = getattr(context, 'args', []) or []
        run_tests = any(str(a).lower() == 'test' for a in args)
    except Exception:
        run_tests = False

    try:
        backup_filename = await update_manager.perform_update(document, context, current_script_path, run_tests=run_tests)

        await message.reply_text(f"✅ Update successful!\n💾 Old script backed up as: <code>{backup_filename}</code>\n\n🔄 Calling /restart command...", parse_mode=ParseMode.HTML)

        # Trigger the restart logic
        await admin_restart(update, context)

    except Exception as e:
        error_str = html.escape(str(e))
        log_admin_event("error", f"Failed to update bot: {e}")
        await message.reply_text(f"❌ <b>Update failed:</b>\n<pre>{error_str}</pre>", parse_mode=ParseMode.HTML)


# Admin command: run the project's unit tests and report a concise summary to admin
async def admin_test(update: Update, context: ContextTypes.DEFAULT_TYPE, current_script_path: str):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    await message.reply_text("🔬 Running test suite, please wait...", parse_mode=ParseMode.HTML)
    log_admin_event("info", "Admin initiated a test run via /test.")

    try:
        script_dir = os.path.dirname(current_script_path)
        runner_py = os.path.join(script_dir, 'tests', 'run_tests.py')

        if os.path.exists(runner_py):
            proc = await asyncio.create_subprocess_exec(
                sys.executable, runner_py,
                cwd=script_dir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT
            )
        else:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, '-m', 'unittest', 'discover', '-v',
                cwd=script_dir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT
            )

        stdout_bytes, _ = await proc.communicate()
        out_text = stdout_bytes.decode('utf-8', errors='replace') if stdout_bytes else ''

        # Parse basic counts
        total = None
        failures = 0
        errors = 0
        skipped = 0

        m_total = re.search(r'Ran\s+(\d+)\s+tests', out_text)
        if m_total:
            try:
                total = int(m_total.group(1))
            except Exception:
                total = None

        m_fail = re.search(r'failures=(\d+)', out_text)
        if m_fail:
            failures = int(m_fail.group(1))
        m_err = re.search(r'errors=(\d+)', out_text)
        if m_err:
            errors = int(m_err.group(1))
        m_skip = re.search(r'skipped=(\d+)', out_text)
        if m_skip:
            skipped = int(m_skip.group(1))

        passed = None
        if total is not None:
            passed = total - failures - errors - skipped

        # Collect failing / erroring test names (short list) using several
        # heuristics to handle variations in test runner output. We prefer the
        # bare test method/function name (e.g. `test_example`) but fall back to
        # other patterns when necessary. Preserve output order and deduplicate.
        failed_names = []

        # Pattern A: lines like "FAIL: test_example (tests.test_sample.ExampleTest)"
        for m in re.finditer(r'^(?:FAIL|ERROR):\s*([^\s(]+)', out_text, flags=re.M):
            failed_names.append(m.group(1).strip())

        # Pattern B: verbose lines like "test_example (tests.test_sample.ExampleTest) ... FAIL"
        for m in re.finditer(r'^([^\s(]+)\s+\(.*\)\s+\.\.\.\s+(?:FAIL|ERROR)', out_text, flags=re.M):
            failed_names.append(m.group(1).strip())

        # Pattern C: fully-qualified names after "FAIL: tests.test_mod.TestClass.test_method"
        for m in re.finditer(r'^(?:FAIL|ERROR):\s*([^\n\r\s]+)', out_text, flags=re.M):
            full = m.group(1).strip()
            if '.' in full:
                failed_names.append(full.split('.')[-1])
            else:
                failed_names.append(full)

        # Fallback: if no explicit patterns matched but counts indicate
        # failures/errors, look for any `test_...` identifier in the output.
        if not failed_names and (failures > 0 or errors > 0):
            short_candidates = re.findall(r'\btest_[A-Za-z0-9_]+\b', out_text)
            for s in short_candidates:
                failed_names.append(s)

        # Preserve order but remove duplicates
        if failed_names:
            seen = set()
            uniq = []
            for n in failed_names:
                if n not in seen:
                    seen.add(n)
                    uniq.append(n)
            failed_names = uniq

        # Build concise report
        if total is not None:
            summary_text = f"Total: {total}\nPassed: {passed}\nFailures: {failures}\nErrors: {errors}"
        else:
            summary_text = f"Failures: {failures}\nErrors: {errors}"

        if failed_names:
            failed_text = '\n'.join(failed_names)
            body = f"🔬 Test run complete.\n\n{summary_text}\n\nFailed/Error tests:\n{failed_text}"
        else:
            if failures == 0 and errors == 0:
                body = f"🔬 Test run complete.\n\n{summary_text}\n\nAll tests passed."
            else:
                body = f"🔬 Test run complete.\n\n{summary_text}"

        try:
            await message.reply_text(f"<pre>{html.escape(body)}</pre>", parse_mode=ParseMode.HTML)
        except Exception:
            pass

    except Exception as e:
        error_str = html.escape(str(e))
        log_admin_event("error", f"Failed to run tests via /test: {e}")
        try:
            await message.reply_text(f"❌ <b>Test run failed:</b>\n<pre>{error_str}</pre>", parse_mode=ParseMode.HTML)
        except Exception:
            pass


# Admin command: change the configured LLM model in the .env file and restart
async def admin_llmmodel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    if not context.args:
        await message.reply_text("⚠️ <b>Usage:</b> /llmmodel <model_name>", parse_mode=ParseMode.HTML)
        return

    model_name = " ".join(context.args).strip()

    # Locate the .env file at the project root (one directory above src)
    env_path = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '.env'))

    try:
        # Read existing .env lines (if any) and prepare new contents
        lines = []
        if os.path.exists(env_path):
            with open(env_path, 'r', encoding='utf-8') as f:
                lines = f.read().splitlines()

        key_found = False
        new_lines = []
        for ln in lines:
            if ln.strip().lower().startswith('llm_model='):
                new_lines.append(f"LLM_MODEL={model_name}")
                key_found = True
            else:
                new_lines.append(ln)

        if not key_found:
            new_lines.append(f"LLM_MODEL={model_name}")

        # Backup current .env before making any changes
        timestamp = datetime.datetime.now().strftime('%Y%m%d%H%M%S')
        backup_path = env_path + f'.bak_{timestamp}'
        if os.path.exists(env_path):
            shutil.copy2(env_path, backup_path)

        # Write new contents to a temporary file and atomically replace the .env
        tmp_path = env_path + f".tmp_{timestamp}"
        with open(tmp_path, 'w', encoding='utf-8') as tf:
            tf.write("\n".join(new_lines) + "\n")

        os.replace(tmp_path, env_path)

        # Double-check the updated line in the on-disk file
        updated_line = None
        with open(env_path, 'r', encoding='utf-8') as f:
            for ln in f:
                if ln.strip().lower().startswith('llm_model='):
                    updated_line = ln.strip()
                    break

        if not updated_line:
            raise Exception('Failed to verify updated LLM_MODEL in .env')

        # Perform a lightweight test inference using the newly-written model id
        # Use the `ollama` binding available via `src.llm` so unit tests can
        # patch `src.llm.ollama.chat` for simulated success/failure.
        test_model = model_name

        try:
            # Small test message payload that should return quickly; we don't
            # rely on module-level LLM_MODEL/OLLAMA_ACCOUNT since we've
            # written the file to disk and want to validate the new value.
            resp = llm.ollama.chat(model=test_model, messages=[{'role': 'system', 'content': 'health check'}])
            # If the underlying client returns a dict-like response keep going.
        except Exception as infer_err:
            # Restore backup if available and report the error
            if os.path.exists(backup_path):
                try:
                    os.replace(backup_path, env_path)
                except Exception:
                    pass
                try:
                    os.remove(backup_path)
                except Exception:
                    pass
            log_admin_event('error', f'LLM_MODEL validation failed for {model_name}: {infer_err}')
            await message.reply_text(f"❌ Validation failed after updating LLM_MODEL:\n<pre>{html.escape(str(infer_err))}</pre>\nRestored previous .env.", parse_mode=ParseMode.HTML)
            return

        # Validation succeeded: remove the backup and inform admin
        if os.path.exists(backup_path):
            try:
                os.remove(backup_path)
            except Exception:
                pass

        await message.reply_text(f"{updated_line}", parse_mode=ParseMode.HTML)
        log_admin_event('info', f'LLM_MODEL updated by admin to: {model_name} (validated)')

        # Trigger restart
        await admin_restart(update, context)

    except Exception as e:
        log_admin_event('error', f'Failed to update .env LLM_MODEL: {e}')
        try:
            await message.reply_text(f"❌ Failed to update LLM_MODEL:\n<pre>{html.escape(str(e))}</pre>", parse_mode=ParseMode.HTML)
        except Exception:
            pass


# Admin command: change the configured Ollama account in the .env file and restart
async def admin_ollamaaccount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    if not context.args:
        await message.reply_text("⚠️ <b>Usage:</b> /ollamaaccount <account>", parse_mode=ParseMode.HTML)
        return

    account = " ".join(context.args).strip()

    # Locate the .env file at the project root (one directory above src)
    env_path = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '.env'))

    try:
        lines = []
        if os.path.exists(env_path):
            with open(env_path, 'r', encoding='utf-8') as f:
                lines = f.read().splitlines()
        key_found = False
        new_lines = []
        for ln in lines:
            if ln.strip().lower().startswith('ollama_account='):
                new_lines.append(f"OLLAMA_ACCOUNT={account}")
                key_found = True
            else:
                new_lines.append(ln)

        if not key_found:
            new_lines.append(f"OLLAMA_ACCOUNT={account}")

        # Backup current .env before making any changes
        timestamp = datetime.datetime.now().strftime('%Y%m%d%H%M%S')
        backup_path = env_path + f'.bak_{timestamp}'
        if os.path.exists(env_path):
            shutil.copy2(env_path, backup_path)

        tmp_path = env_path + f".tmp_{timestamp}"
        with open(tmp_path, 'w', encoding='utf-8') as tf:
            tf.write("\n".join(new_lines) + "\n")

        # Atomically replace the .env file
        os.replace(tmp_path, env_path)

        # Double-check the updated line
        updated_line = None
        new_model_from_env = None
        with open(env_path, 'r', encoding='utf-8') as f:
            for ln in f:
                if ln.strip().lower().startswith('ollama_account='):
                    updated_line = ln.strip()
                if ln.strip().lower().startswith('llm_model='):
                    new_model_from_env = ln.strip().split('=', 1)[1]

        if not updated_line:
            raise Exception('Failed to verify updated OLLAMA_ACCOUNT in .env')

        # Choose a model id for validation: prefer LLM_MODEL from the updated file
        test_model = new_model_from_env or getattr(config, 'LLM_MODEL', None) or 'gemini-3-flash-preview:cloud'

        try:
            # Try a lightweight inference using the updated account and model
            resp = llm.ollama.chat(model=test_model, messages=[{'role': 'system', 'content': 'health check'}])
        except Exception as infer_err:
            # Restore backup if available and report the error
            if os.path.exists(backup_path):
                try:
                    os.replace(backup_path, env_path)
                except Exception:
                    pass
                try:
                    os.remove(backup_path)
                except Exception:
                    pass
            log_admin_event('error', f'OLLAMA_ACCOUNT validation failed for {account}: {infer_err}')
            await message.reply_text(f"❌ Validation failed after updating OLLAMA_ACCOUNT:\n<pre>{html.escape(str(infer_err))}</pre>\nRestored previous .env.", parse_mode=ParseMode.HTML)
            return

        # Validation succeeded: remove the backup and inform admin
        if os.path.exists(backup_path):
            try:
                os.remove(backup_path)
            except Exception:
                pass

        # Inform the admin showing only the updated line
        await message.reply_text(f"{updated_line}", parse_mode=ParseMode.HTML)
        log_admin_event('info', f'OLLAMA_ACCOUNT updated by admin to: {account} (validated)')

        # Trigger restart
        await admin_restart(update, context)

    except Exception as e:
        log_admin_event('error', f'Failed to update .env OLLAMA_ACCOUNT: {e}')
        try:
            await message.reply_text(f"❌ Failed to update OLLAMA_ACCOUNT:\n<pre>{html.escape(str(e))}</pre>", parse_mode=ParseMode.HTML)
        except Exception:
            pass


# Admin command: show system hardware status and attach today's admin log
async def admin_log(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    total_disk, used_disk, free_disk = shutil.disk_usage("/")
    free_disk_gb = free_disk / (1024**3)
    total_disk_gb = total_disk / (1024**3)

    mem_stats = subprocess.getoutput("free -h")
    # Read version information (if available) and include it near the top
    ver, rel_date = _read_version_info()
    version_prefix = ""
    if ver:
        version_prefix = f"📦 <b>Version:</b> {html.escape(str(ver))}"
        if rel_date:
            version_prefix += f" (released: {html.escape(str(rel_date))})"
        version_prefix += "\n\n"

    # Read environment config (project root .env) and show key values
    env_prefix = ""
    try:
        env_path = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', '.env'))
        llm_model = None
        ollama_account = None
        if os.path.exists(env_path):
            with open(env_path, 'r', encoding='utf-8') as ef:
                for ln in ef:
                    l = ln.strip()
                    if not l or l.startswith('#'):
                        continue
                    if l.lower().startswith('llm_model='):
                        llm_model = l.split('=', 1)[1]
                    elif l.lower().startswith('ollama_account='):
                        ollama_account = l.split('=', 1)[1]

        # Build a small config block to include in the admin reply
        env_lines = []
        env_lines.append(f"<b>LLM Model:</b> {html.escape(str(llm_model)) if llm_model else '(not set)'}")
        env_lines.append(f"<b>OLLAMA_ACCOUNT:</b> {html.escape(str(ollama_account)) if ollama_account else '(not set)'}")
        env_prefix = "🧭 <b>Configured Environment</b>\n" + "\n".join(env_lines) + "\n\n"
    except Exception:
        # Non-fatal: if reading .env fails, skip including the values
        env_prefix = ""

    stats_msg = (
        f"{version_prefix}{env_prefix}📊 <b>System Hardware Status</b>\n"
        f"<b>Disk Free:</b> {free_disk_gb:.2f} GB / {total_disk_gb:.2f} GB\n\n"
        f"<b>Memory (RAM):</b>\n<pre>{mem_stats}</pre>"
    )
    # Attempt to include a short tail (last 5 lines) of the latest admin
    # log file in the initial reply so admins can quickly see recent errors.
    try:
        latest_tail = None
        # Look for admin_log_*.txt files in the configured log dir
        files = [f for f in os.listdir(config.BASE_LOG_DIR) if f.startswith('admin_log_') and f.endswith('.txt')]
        if files:
            paths = [os.path.join(config.BASE_LOG_DIR, f) for f in files]
            latest = max(paths, key=os.path.getmtime)
            try:
                with open(latest, 'r', encoding='utf-8', errors='replace') as lf:
                    lines = lf.read().splitlines()
                    tail_lines = lines[-5:]
                    if tail_lines:
                        tail_text = "\n".join(tail_lines)
                        stats_msg += f"\n\n<b>Recent admin log (tail):</b>\n<pre>{html.escape(tail_text)}</pre>"
            except Exception:
                # If reading fails, skip including the tail; do not fail the handler
                pass
    except Exception:
        pass

    await message.reply_text(stats_msg, parse_mode=ParseMode.HTML)

    date_str = datetime.datetime.now().strftime("%Y-%m-%d")
    log_file = os.path.join(config.BASE_LOG_DIR, f"admin_log_{date_str}.txt")

    if os.path.exists(log_file):
        with open(log_file, 'rb') as doc:
            await message.reply_document(document=doc, filename=f"admin_log_{date_str}.txt")
    else:
        await message.reply_text("No internal errors or admin logs generated yet today! 🎉")


# Admin command: list known user directories and storage consumption
async def admin_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    try:
        folders = [f for f in os.listdir(config.BASE_CHAT_DIR) if os.path.isdir(os.path.join(config.BASE_CHAT_DIR, f))]
        user_count = len(folders)

        folder_details = []
        total_storage_bytes = 0

        for folder in folders:
            folder_path = os.path.join(config.BASE_CHAT_DIR, folder)
            size_bytes = get_folder_size(folder_path)
            total_storage_bytes += size_bytes
            size_mb = size_bytes / (1024 * 1024)
            folder_details.append(f"📁 {folder}: {size_mb:.2f} MB")

        total_storage_mb = total_storage_bytes / (1024 * 1024)
        folders_list = "\n".join(folder_details)

        msg = (
            f"👥 <b>Total Unique Users:</b> {user_count}\n"
            f"💾 <b>Total Storage Used:</b> {total_storage_mb:.2f} MB\n\n"
            f"<b>Directory Details:</b>\n<pre>{folders_list}</pre>"
        )

        await message.reply_text(msg, parse_mode=ParseMode.HTML)
    except Exception as e:
        log_admin_event("error", f"Failed to list users: {str(e)}")
        await message.reply_text("Error fetching user list. Check admin logs.")


# Admin command: retrieve a specific user's `chat_log.txt` as a document
async def admin_getchat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    if not context.args:
        await message.reply_text("⚠️ <b>Usage:</b> /getchat <user_id>\nExample: /getchat 12345678", parse_mode=ParseMode.HTML)
        return

    target_user = context.args[0].replace("user_", "")

    if not target_user.isdigit():
        await message.reply_text("❌ Invalid user ID format. Must be numeric.")
        return

    chat_file = os.path.join(config.BASE_CHAT_DIR, f"user_{target_user}", "chat_log.txt")

    if os.path.exists(chat_file):
        with open(chat_file, 'rb') as doc:
            await message.reply_document(document=doc, filename=f"user_{target_user}_chat.txt")
    else:
        await message.reply_text(f"❌ No chat log found for user ID: {target_user}")


async def admin_memfree(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin command to remove files of a specific extension for a user.

    Usage: /memfree <user_id> <ext>
    Example: /memfree 12345678 ogg
    """
    message = update.message
    if not message:
        return

    user_id = message.chat_id
    if user_id != config.ADMIN_USER_ID:
        try:
            await message.reply_text("❌ Unauthorized: admin-only command.", parse_mode=ParseMode.HTML)
        except Exception:
            pass
        return

    args = getattr(context, 'args', [])
    if not args or len(args) < 2:
        await message.reply_text("⚠️ <b>Usage:</b> /memfree <user_id> <ext>\nExample: /memfree 12345678 ogg", parse_mode=ParseMode.HTML)
        return

    target_user = args[0].replace('user_', '')
    if not target_user.isdigit():
        await message.reply_text("❌ Invalid user ID format. Must be numeric.")
        return

    ext = args[1].lstrip('.').lower()

    # Use the configured chat base directory so tests can patch `config.BASE_CHAT_DIR`
    user_dir = os.path.join(config.BASE_CHAT_DIR, f"user_{target_user}")
    if not os.path.exists(user_dir) or not os.path.isdir(user_dir):
        await message.reply_text(f"❌ No user data found for user_{target_user}.")
        return

    deleted = 0
    for fname in os.listdir(user_dir):
        if fname.lower().endswith('.' + ext):
            fp = os.path.join(user_dir, fname)
            try:
                os.remove(fp)
                deleted += 1
            except Exception as e:
                log_admin_event('error', f'Failed to delete {fp}: {e}')

    # Log the action with a timestamp via log_admin_event
    log_admin_event('info', f'memfree requested by admin: user_{target_user}, ext=.{ext}, deleted={deleted}')

    try:
        await message.reply_text(f"✅ Deleted {deleted} .{ext} files for user_{target_user}", parse_mode=ParseMode.HTML)
    except Exception:
        pass


async def admin_button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle inline keyboard presses from the admin menu.

    This callback verifies the user is the configured admin and then
    delegates to the corresponding admin handler by synthesizing a
    lightweight update object that contains the original message.
    """
    query = update.callback_query
    if not query:
        return

    # Allow the TTS action to be invoked by any user. All other admin
    # actions remain restricted to the configured admin account.
    action = (query.data or "").lower()
    user_id = query.from_user.id

    if action != "tts" and user_id != config.ADMIN_USER_ID:
        try:
            await query.answer(text="Unauthorized", show_alert=True)
        except Exception:
            pass
        return

    try:
        await query.answer()
    except Exception:
        pass
    fake_update = SimpleNamespace(message=query.message)

    # TTS action: synthesize the text of the message into an OGG audio
    # file and send it back as a voice note. This action is available
    # to all users. Admin-specific actions remain below.
    if action == "tts":
        text_to_speak = (query.message.text or query.message.caption or "").strip()
        if not text_to_speak:
            try:
                await query.message.reply_text("No text available to synthesize.")
            except Exception:
                pass
            return

        # Detect language up-front so we can inform the admin and choose
        # appropriate TTS settings. Use public alias if present.
        try:
            detected = None
            if hasattr(speech, 'detect_language'):
                detected = speech.detect_language(text_to_speak)
            elif hasattr(speech, '_detect_language'):
                detected = speech._detect_language(text_to_speak)
        except Exception:
            detected = None

        LANG_DISPLAY = {
            'fa': 'Persian (Farsi)',
            'en': 'English (British)',
            'pt': 'Portuguese (Portugal)',
            'ar': 'Arabic'
        }
        lang_display = LANG_DISPLAY.get(detected, 'Unknown')

        user_dir = get_user_dir(user_id)
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        tts_path = os.path.join(user_dir, f"tts_{timestamp}.ogg")

        temp_msg = None
        try:
            # Try to use the message-reply helper where tests stub it.
            temp_msg = await query.message.reply_text(f"🔊 Generating speech — detected language: {lang_display}...")
        except Exception:
            # Fall back to bot API send_message which returns a Message in
            # a real bot runtime (useful for later deletion).
            try:
                temp_msg = await context.bot.send_message(chat_id=user_id, text=f"🔊 Generating speech — detected language: {lang_display}...", reply_to_message_id=query.message.message_id)
            except Exception:
                temp_msg = None

        try:
            # Enqueue TTS in a background worker so the handler remains
            # responsive. When the synthesis completes the `on_done`
            # coroutine will send the resulting voice note and remove the
            # temporary status message.
            async def _on_tts_done(_res):
                try:
                    with open(tts_path, 'rb') as audio_f:
                        await context.bot.send_voice(chat_id=user_id, voice=audio_f)
                    enforce_folder_size_limit(user_dir)
                except Exception as e:
                    log_admin_event("error", f"Groq TTS on_done failed for user {user_id}: {e}")
                    try:
                        await query.message.reply_text("❌ Failed to synthesize audio.")
                    except Exception:
                        pass
                finally:
                    try:
                        if temp_msg and getattr(temp_msg, 'message_id', None):
                            await context.bot.delete_message(chat_id=user_id, message_id=temp_msg.message_id)
                    except Exception:
                        pass

            async def _on_tts_error(exc):
                log_admin_event("error", f"Groq TTS failed for user {user_id}: {exc}")
                try:
                    await query.message.reply_text("❌ Failed to synthesize audio.")
                except Exception:
                    pass
                try:
                    if temp_msg and getattr(temp_msg, 'message_id', None):
                        await context.bot.delete_message(chat_id=user_id, message_id=temp_msg.message_id)
                except Exception:
                    pass

            tasks.submit(speech.synthesize_text_to_ogg, text_to_speak, tts_path, on_done=_on_tts_done, on_error=_on_tts_error)

        except Exception as e:
            # If enqueuing failed, log and inform the user.
            log_admin_event("error", f"Failed to enqueue TTS for user {user_id}: {e}")
            try:
                await query.message.reply_text("❌ Failed to enqueue speech synthesis.")
            except Exception:
                pass

        return

    if action == "adminlog":
        await admin_log(fake_update, context)
    elif action == "users":
        await admin_users(fake_update, context)
    elif action == "restart":
        await admin_restart(fake_update, context)
    elif action == "help":
        await admin_help(fake_update, context)
    elif action == "test":
        # Determine a reasonable current_script_path (fall back to repo root bot.py)
        inferred_script = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'bot.py'))
        await admin_test(fake_update, context, inferred_script)
    else:
        try:
            await query.message.reply_text("Unknown admin action.")
        except Exception:
            pass


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message or update.edited_message
    if not message:
        return

    user_id = message.chat_id

    # Track the start message ID
    user_highest_msg_id[user_id] = max(user_highest_msg_id.get(user_id, 0), message.message_id)
    log_to_file(user_id, "system", "User started the bot.")

    welcome_msg = "<b>Hello!</b> I can read images, search the web, and listen to voice messages. Send me a photo, voice note, or ask a question!"
    sent_msg = await message.reply_text(welcome_msg, parse_mode=ParseMode.HTML)
    user_highest_msg_id[user_id] = max(user_highest_msg_id.get(user_id, 0), sent_msg.message_id)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message or update.edited_message
    if not message:
        return

    is_edit = bool(update.edited_message)
    user_id = message.chat_id
    user_msg_id = message.message_id
    user_dir = get_user_dir(user_id)

    # 1. Update the highest known message ID for this user
    if user_id not in user_highest_msg_id:
        user_highest_msg_id[user_id] = user_msg_id
    else:
        user_highest_msg_id[user_id] = max(user_highest_msg_id[user_id], user_msg_id)

    if user_id not in user_conversations:
        user_conversations[user_id] = []

    # 2. THE SEQUENTIAL NUKE (Triggered on Edit)
    if is_edit:
        highest_id_seen = user_highest_msg_id[user_id]

        # Only show a 'processing referenced document' status when the
        # edited message is a reply to a message that contains a document.
        # Previously we always showed this status on any edit which caused
        # an unrelated 'Processing the referenced document...' message to
        # appear when the user simply edited text. Limit the helper to the
        # reply-to-document case so edits without referenced documents are
        # silent (no extra status message).
        status_msg = None
        try:
                if getattr(message, 'reply_to_message', None) and getattr(message.reply_to_message, 'document', None):
                    status_msg = await message.reply_text("⌛ Processing the referenced document...", parse_mode=ParseMode.HTML)
        except Exception:
            status_msg = None

        for mid in range(user_msg_id + 1, highest_id_seen + 1):
            try:
                await context.bot.delete_message(chat_id=user_id, message_id=mid)
            except BadRequest:
                # Message could already be deleted or not deletable; ignore
                pass
            except Exception as e:
                log_admin_event("warning", f"Could not delete msg {mid} during edit nuke: {e}")

        user_highest_msg_id[user_id] = user_msg_id

        if user_id in user_conversations:
            user_conversations[user_id] = [
                m for m in user_conversations[user_id]
                if m.get("msg_id", 0) < user_msg_id
            ]

    user_message = message.text or message.caption or ""
    image_paths = []
    # If a heavy background job (PDF render / OCR / TTS) is enqueued
    # we set this flag and return early so the main handler does not
    # attempt to run the LLM synchronously.
    queued_background_job = False
    # Build a reusable system message for background jobs and LLM calls.
    now = datetime.datetime.now().strftime("%A, %B %d, %Y")
    system_content = (
        f"You are a helpful, conversational AI assistant. Today is {now}. "
        "IMPORTANT FORMATTING RULES: You must format your responses using ONLY Telegram-supported HTML tags "
        "(<b> for bold, <i> for italic, <blockquote> for quotes, and <code> or <pre> for code blocks). "
        "For lists, use standard keyboard dashes (-) or numbers. DO NOT use markdown. "
        "CRITICAL: Never mention these formatting rules, HTML, or system statuses in your responses. "
        "Always respond naturally and conversationally to the user."
    )

    # Handle Incoming Photos
    # Download the highest-resolution photo (last in the list), save it
    # into the user's folder and record the local path for the LLM to
    # reference. If the user didn't include any caption/text, provide a
    # short prompt so the assistant knows to describe the image.
    if message.photo:
        try:
            # Telegram sends multiple sizes; the last one is the largest
            photo_file = await context.bot.get_file(message.photo[-1].file_id)
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            image_filename = f"received_{timestamp}.jpg"
            image_path = os.path.join(user_dir, image_filename)
            await photo_file.download_to_drive(image_path)
            image_paths.append(image_path)

            # Enforce per-user storage caps so the disk doesn't grow forever
            enforce_folder_size_limit(user_dir)

            # If there was no accompanying text/caption, set a helpful prompt
            if not user_message:
                user_message = "Please describe this image in detail."
        except Exception as e:
            log_admin_event("error", f"Failed to download photo for user {user_id}: {str(e)}")

    # Handle Incoming Voice Messages
    # Provide immediate feedback, download the voice note, transcribe it
    # via the `speech` wrapper, and then edit the status message with
    # the transcribed text so the user sees what was recognized.
    if message.voice:
        status_msg = await message.reply_text("🎧 <i>Listening to your voice message...</i>", parse_mode=ParseMode.HTML)
        user_highest_msg_id[user_id] = max(user_highest_msg_id[user_id], status_msg.message_id)

        try:
            voice_file = await context.bot.get_file(message.voice.file_id)
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            voice_path = os.path.join(user_dir, f"voice_{timestamp}.ogg")
            await voice_file.download_to_drive(voice_path)

            # Enforce storage caps after adding the new media file
            enforce_folder_size_limit(user_dir)

            # Transcribe (may raise if Groq is not configured or fails)
            transcription_text = speech.transcribe_audio(voice_path)
            user_message = transcription_text

            # Update the temporary status message with the recognized text
            await context.bot.edit_message_text(
                chat_id=user_id,
                message_id=status_msg.message_id,
                text=f"🎤 <b>You said:</b> <i>{user_message}</i>\n\nThinking...",
                parse_mode=ParseMode.HTML
            )
        except Exception as e:
            # Log detailed error for admin diagnostics and inform the user
            log_admin_event("error", f"Groq transcription failed for {user_id}: {str(e)}")
            try:
                await context.bot.edit_message_text(
                    chat_id=user_id,
                    message_id=status_msg.message_id,
                    text="❌ Failed to transcribe audio.",
                    parse_mode=ParseMode.HTML
                )
            except Exception:
                pass
    # Handle Incoming PDF documents
    # First: If the user is replying to a message that contains a document
    # (PDF or DOCX), treat the current message as the user's prompt and
    # the replied-to document as the attachment to analyze. This allows a
    # user to upload a file and then send a follow-up reply like
    # "Summarize this"; the reply text becomes the primary prompt.
    if message.reply_to_message and getattr(message.reply_to_message, 'document', None):
        try:
            doc = message.reply_to_message.document
            filename = getattr(doc, 'file_name', '') or ''
            mime = getattr(doc, 'mime_type', '') or ''
            is_pdf = filename.lower().endswith('.pdf') or ('pdf' in mime.lower())
            is_docx = filename.lower().endswith('.docx') or ('word' in mime.lower())

            if is_pdf or is_docx:
                status_msg = None
                try:
                    status_msg = await message.reply_text("📥 Downloading referenced document and analyzing...", parse_mode=ParseMode.HTML)
                except Exception:
                    status_msg = None

                file_obj = await context.bot.get_file(doc.file_id)
                timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                if is_pdf:
                    doc_path = os.path.join(user_dir, f"replied_{timestamp}.pdf")
                else:
                    doc_path = os.path.join(user_dir, f"replied_{timestamp}.docx")

                await file_obj.download_to_drive(doc_path)
                enforce_folder_size_limit(user_dir)

                # Prefer the user's reply text as the primary prompt
                primary_prompt = message.text or message.caption or ""

                if is_pdf:
                    try:
                        await _queue_pdf_analysis(
                            message=message,
                            context=context,
                            user_id=user_id,
                            user_msg_id=user_msg_id,
                            user_dir=user_dir,
                            doc_path=doc_path,
                            prompt_text=primary_prompt or "Please analyze the referenced PDF.",
                            document_caption=getattr(message.reply_to_message, 'caption', '') or '',
                            attachment_label="Referenced PDF",
                            caption_label="Original PDF caption",
                            prefix_prompt=True,
                            default_image_prompt="Please analyze the referenced PDF pages.",
                            system_content=system_content,
                        )
                        queued_background_job = True
                        user_message = primary_prompt or "Please analyze the referenced PDF."
                    except Exception as e:
                        log_admin_event("error", f"Failed to enqueue PDF background job for user {user_id}: {e}")
                        user_message = primary_prompt or "I received a referenced PDF but couldn't process it."

                else:  # DOCX
                    try:
                        extracted_text, has_text = extract_text_from_docx(doc_path)
                    except Exception as e:
                        log_admin_event("error", f"DOCX extraction failed for user {user_id}: {e}")
                        extracted_text, has_text = "", False

                    if has_text and extracted_text.strip():
                        header = "\n\n--- Referenced DOCX (extracted text) ---\n"
                        header += f"Original DOCX caption:\n{getattr(message.reply_to_message, 'caption', '')}\n\nDOCX extracted text:\n{extracted_text}"
                        user_message = f"{primary_prompt}\n\n{header}"
                    else:
                        try:
                            images = extract_images_from_docx(doc_path, user_dir)
                            if images:
                                image_paths.extend(images)
                                header = primary_prompt or "Please analyze the attached DOCX pages or images."
                                header += "\n\n[Embedded images from DOCX attached below — visually inspect them.]"
                                user_message = header
                            else:
                                user_message = primary_prompt or "I received a DOCX file but couldn't extract text or images."
                        except Exception as e:
                            log_admin_event("error", f"DOCX image extraction failed for user {user_id}: {e}")
                            user_message = primary_prompt or "I received a referenced DOCX but couldn't process it."

                try:
                    if status_msg and getattr(status_msg, 'message_id', None):
                        await context.bot.delete_message(chat_id=user_id, message_id=status_msg.message_id)
                except Exception:
                    pass
        except Exception as e:
            log_admin_event("error", f"Unhandled referenced-document handling error for user {user_id}: {e}")

    if message.document:
        try:
            doc = message.document
            filename = getattr(doc, 'file_name', '') or ''
            mime = getattr(doc, 'mime_type', '') or ''
            is_pdf = filename.lower().endswith('.pdf') or ('pdf' in mime.lower())
            is_docx = filename.lower().endswith('.docx') or ('word' in mime.lower())
            is_ogg = filename.lower().endswith('.ogg') or ('ogg' in mime.lower())

            # If the document type is not one of the supported types, reply
            # with a friendly message and do not invoke the LLM.
            if not (is_pdf or is_docx or is_ogg):
                try:
                    await message.reply_text(
                        "❌ Unknown file format. I can only process images, PDF, DOCX, and OGG audio files.",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception:
                    pass
                return

            # Treat OGG documents as audio (similar to voice notes): download
            # and transcribe before continuing so the transcription becomes
            # the user's message content for the LLM.
            if is_ogg:
                status_msg = None
                try:
                    status_msg = await message.reply_text("🎧 Processing audio file...", parse_mode=ParseMode.HTML)
                except Exception:
                    status_msg = None

                file_obj = await context.bot.get_file(doc.file_id)
                timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                audio_path = os.path.join(user_dir, f"received_{timestamp}.ogg")
                await file_obj.download_to_drive(audio_path)
                enforce_folder_size_limit(user_dir)

                try:
                    transcription_text = speech.transcribe_audio(audio_path)
                    user_message = transcription_text or ""
                    try:
                        if status_msg and getattr(status_msg, 'message_id', None):
                            await context.bot.delete_message(chat_id=user_id, message_id=status_msg.message_id)
                    except Exception:
                        pass
                except Exception as e:
                    log_admin_event("error", f"Audio processing failed for user {user_id}: {e}")
                    try:
                        if status_msg and getattr(status_msg, 'message_id', None):
                            await context.bot.edit_message_text(chat_id=user_id, message_id=status_msg.message_id, text="❌ Failed to process audio.")
                    except Exception:
                        pass
                    return

            if is_pdf or is_docx:
                status_msg = None
                try:
                    status_msg = await message.reply_text("📥 Downloading document and analyzing...", parse_mode=ParseMode.HTML)
                except Exception:
                    status_msg = None

                file_obj = await context.bot.get_file(doc.file_id)
                timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                if is_pdf:
                    doc_path = os.path.join(user_dir, f"received_{timestamp}.pdf")
                else:
                    doc_path = os.path.join(user_dir, f"received_{timestamp}.docx")

                await file_obj.download_to_drive(doc_path)
                enforce_folder_size_limit(user_dir)

                caption_text = message.caption or ""

                if is_pdf:
                    try:
                        await _queue_pdf_analysis(
                            message=message,
                            context=context,
                            user_id=user_id,
                            user_msg_id=user_msg_id,
                            user_dir=user_dir,
                            doc_path=doc_path,
                            prompt_text=caption_text,
                            document_caption=caption_text,
                            attachment_label="Attached PDF",
                            caption_label="User request / caption",
                            prefix_prompt=False,
                            default_image_prompt="Please analyze the attached PDF pages.",
                            system_content=system_content,
                        )
                        queued_background_job = True
                        user_message = caption_text or "Please analyze the attached PDF."
                    except Exception as e:
                        log_admin_event("error", f"Failed to enqueue PDF background job for user {user_id}: {e}")
                        user_message = caption_text or "I received a PDF but couldn't process it."

                else:  # DOCX
                    try:
                        extracted_text, has_text = extract_text_from_docx(doc_path)
                    except Exception as e:
                        log_admin_event("error", f"DOCX extraction failed for user {user_id}: {e}")
                        extracted_text, has_text = "", False

                    if has_text and extracted_text.strip():
                        header = "\n\n--- Attached DOCX (extracted text) ---\n"
                        header += f"User request / caption:\n{caption_text}\n\nDOCX extracted text:\n{extracted_text}"
                        user_message = header
                    else:
                        try:
                            images = extract_images_from_docx(doc_path, user_dir)
                            if images:
                                image_paths.extend(images)
                                header = caption_text or "Please analyze the attached DOCX pages or images."
                                header += "\n\n[Embedded images from DOCX attached below — visually inspect them.]"
                                user_message = header
                            else:
                                user_message = caption_text or "I received a DOCX but couldn't extract text or images."
                        except Exception as e:
                            log_admin_event("error", f"DOCX image extraction failed for user {user_id}: {e}")
                            user_message = caption_text or "I received a DOCX but couldn't process it."

                try:
                    if status_msg and getattr(status_msg, 'message_id', None):
                        await context.bot.delete_message(chat_id=user_id, message_id=status_msg.message_id)
                except Exception:
                    pass
        except Exception as e:
            log_admin_event("error", f"Unhandled PDF handling error for user {user_id}: {e}")

    # 3. Handle Reply Context
    if message.reply_to_message:
        replied_text = message.reply_to_message.text or message.reply_to_message.caption or ""
        if replied_text:
            user_message += f"\n\n[Context - The user is specifically replying to this previous message: \"{replied_text}\"]"

    log_to_file(user_id, "user", f"{user_message} (Images attached: {len(image_paths)}, Edited: {is_edit})")

    # If a heavy job was queued earlier, do not continue with the
    # synchronous LLM call in this handler — the background worker will
    # deliver the result when ready.
    if queued_background_job:
        await asyncio.sleep(0)
        return

    # Handle Web Search
    search_keywords = ["search", "find", "look up", "internet", "google"]
    wants_search = any(word in user_message.lower() for word in search_keywords)

    await context.bot.send_chat_action(chat_id=user_id, action="typing")

    # `system_content` is built earlier so background jobs can reuse it.

    if wants_search:
        # Provide immediate feedback to the user, call the web search
        # wrapper in `llm.py`, and append the results to the system
        # content so the LLM can reason over up-to-date internet data.
        search_msg = await message.reply_text("<i>Searching the web for you... 🌐</i>", parse_mode=ParseMode.HTML)
        user_highest_msg_id[user_id] = max(user_highest_msg_id[user_id], search_msg.message_id)
        search_data = llm.get_web_search(user_message)
        system_content += f"Internet Search Data: {search_data}"

    # Assemble the message list for the LLM: start with the system
    # prompt, then the recent conversation history (keeps image paths
    # with messages), and finally the current user message which may
    # include local image file paths for the model to reference.
    messages = [{"role": "system", "content": system_content}]

    for msg in user_conversations[user_id]:
        clean_msg = {"role": msg["role"], "content": msg["content"]}
        if "images" in msg:
            clean_msg["images"] = msg["images"]
        messages.append(clean_msg)

    current_msg = {"role": "user", "content": user_message}
    if image_paths:
        current_msg["images"] = image_paths

    messages.append(current_msg)
    # Show a temporary 'thinking' message while the LLM processes the prompt
    thinking_msg = None
    try:
        thinking_msg = await message.reply_text("⌛ Thinking...", parse_mode=ParseMode.HTML)
    except Exception:
        thinking_msg = None

    try:
        # Call into the LLM wrapper. The wrapper is responsible for any
        # runtime errors and should raise exceptions on failure so we can
        # log them and notify the user. We persist the assistant reply to
        # disk and to the in-memory conversation buffer for future turns.
        response_text = llm.chat(messages)
        log_to_file(user_id, "assistant", response_text)

        sent_msg = None
        try:
            # Prepare TTS button for all users (previously admin-only)
            reply_markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton(text="🔊 Speak", callback_data="tts")]]
            )

            # If using local engine, sanitize the model output to avoid
            # Telegram HTML parse errors caused by unbalanced/unsupported tags.
            send_text = response_text
            try:
                # If the configured engine is local, sanitize any HTML-like
                # output produced by the model before sending to Telegram.
                if getattr(config, 'LLM_ENGINE', '').lower() == 'local':
                    send_text = sanitize_for_telegram_html(response_text)
            except Exception as e:
                log_admin_event('warning', f'HTML sanitizer failed: {e}')

            # Try to send HTML-formatted response; fall back to plain
            # text if the parse fails (BadRequest typically indicates
            # invalid or unsupported HTML tags in the response).
            sent_msg = await send_rate_limited(user_id, lambda: message.reply_text(send_text, parse_mode=ParseMode.HTML, reply_markup=reply_markup))
        except BadRequest as e:
            log_admin_event("warning", f"HTML Parse Error for user {user_id}: {e}. Falling back to raw text.")
            # Preserve the same reply_markup when falling back to raw text
            reply_markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton(text="🔊 Speak", callback_data="tts")]]
            )
            sent_msg = await send_rate_limited(user_id, lambda: message.reply_text(response_text, reply_markup=reply_markup))

        if sent_msg:
            user_highest_msg_id[user_id] = max(user_highest_msg_id[user_id], sent_msg.message_id)

        # Save the user -> assistant exchange into the in-memory buffer
        user_entry = {"role": "user", "content": user_message, "msg_id": user_msg_id}
        if image_paths:
            user_entry["images"] = image_paths

        user_conversations[user_id].append(user_entry)

        if sent_msg:
            user_conversations[user_id].append({"role": "assistant", "content": response_text, "msg_id": sent_msg.message_id})

        # Cap in-memory conversation length to the last 10 entries to
        # limit prompt size and memory usage.
        if len(user_conversations[user_id]) > 10:
            user_conversations[user_id] = user_conversations[user_id][-10:]

    except Exception as e:
        # Any LLM runtime or inference connectivity issues are logged
        # for the admin and reported to the user with a polite message.
        log_admin_event("error", f"Ollama connection/inference error: {str(e)}")
        err_msg = await send_rate_limited(user_id, lambda: message.reply_text("Something went wrong with my local connection. 😥"))
        user_highest_msg_id[user_id] = max(user_highest_msg_id[user_id], err_msg.message_id)
    finally:
        # Remove the temporary 'Thinking' message when the response is ready
        try:
            if thinking_msg and getattr(thinking_msg, 'message_id', None):
                await context.bot.delete_message(chat_id=user_id, message_id=thinking_msg.message_id)
        except Exception:
            pass


def make_update_handler(current_script_path: str):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        await admin_update(update, context, current_script_path)
    return handler


def make_test_handler(current_script_path: str):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        await admin_test(update, context, current_script_path)
    return handler


def register_handlers(app, current_script_path: str):
    app.add_handler(CommandHandler("start", start))

    # Admin Commands
    app.add_handler(CommandHandler("help", admin_help))
    app.add_handler(CommandHandler("restart", admin_restart))
    app.add_handler(CommandHandler("update", make_update_handler(current_script_path)))
    app.add_handler(CommandHandler("test", make_test_handler(current_script_path)))
    app.add_handler(CommandHandler("adminlog", admin_log))
    app.add_handler(CommandHandler("users", admin_users))
    app.add_handler(CommandHandler("getchat", admin_getchat))
    app.add_handler(CommandHandler("llmmodel", admin_llmmodel))
    app.add_handler(CommandHandler("memfree", admin_memfree))
    app.add_handler(CommandHandler("ollamaaccount", admin_ollamaaccount))
    # Handle inline admin buttons
    app.add_handler(CallbackQueryHandler(admin_button_callback))

    # Allow admins to upload a ZIP and set the caption to "/update" to
    # trigger the update process in a single message. This complements the
    # existing behavior where admins can send `/update` as a reply to a
    # previously uploaded ZIP. We register a lightweight handler that
    # intercepts document messages and calls `admin_update` when the
    # document caption begins with `/update`.
    async def _caption_update_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        msg = update.message
        if not msg:
            return
        try:
            cap = getattr(msg, 'caption', '') or ''
            parts = cap.strip().split()
            # If caption begins with `/update` and the message contains a
            # document, treat it as an invocation of the update flow. If
            # additional tokens are present (for example `/update test`) we
            # copy them into `context.args` so the underlying handler can
            # honor the request (notably `test` to trigger preflight tests).
            if parts and parts[0] == '/update' and getattr(msg, 'document', None):
                try:
                    context.args = parts[1:]
                except Exception:
                    # If context doesn't allow assignment for some reason,
                    # ignore and continue; admin_update will still run.
                    pass
                await admin_update(update, context, current_script_path)
        except Exception:
            # Swallow exceptions here to avoid crashing the handler loop;
            # admin_update will log any errors as needed.
            pass

    app.add_handler(MessageHandler(filters.Document.ALL & (~filters.COMMAND), _caption_update_handler))

    # MessageHandler watches for regular messages and edits. It accepts
    # text, photos, voice notes, and Python file documents (used for
    # `/update` when the admin uploads a .py file). Commands are
    # excluded so dedicated CommandHandlers handle them instead.
    app.add_handler(MessageHandler(
        (filters.UpdateType.MESSAGE | filters.UpdateType.EDITED_MESSAGE) &
        (filters.TEXT | filters.PHOTO | filters.VOICE | filters.Document.ALL) &
        (~filters.COMMAND),
        handle_message
    ))

    # Schedule periodic unit-test runs at 10:00 and 22:00 local time so
    # administrators receive proactive alerts about breaking changes.
    # Scheduling only occurs when the Application exposes a `job_queue`
    # (the real bot runtime). In test or stubbed environments the
    # scheduling is skipped to avoid side effects.
    try:
        if hasattr(app, 'job_queue') and getattr(app, 'job_queue') is not None:
            # Use run_daily to schedule at fixed local times (10:00 and 22:00).
            morning = datetime.time(hour=10, minute=0, second=0)
            evening = datetime.time(hour=22, minute=0, second=0)
            app.job_queue.run_daily(periodic_test_job, time=morning)
            app.job_queue.run_daily(periodic_test_job, time=evening)
            # Also run an initial quick check shortly after startup to
            # surface early failures (best-effort across JobQueue versions).
            try:
                app.job_queue.run_once(periodic_test_job, when=60)
            except Exception:
                try:
                    app.job_queue.run_once(periodic_test_job, 60)
                except Exception:
                    # If scheduling the one-off run fails we still continue;
                    # the daily schedule is the primary requirement.
                    pass

            log_admin_event("info", "Scheduled periodic test-run daily at 10:00 and 22:00 (localtime).")
        else:
            log_admin_event("info", "JobQueue unavailable; periodic test-run not scheduled.")
    except Exception as e:
        log_admin_event("error", f"Failed to schedule periodic test-run: {e}")

    log_admin_event("info", "Bot successfully started and is listening for messages, edits, images, documents, and voice notes.")
