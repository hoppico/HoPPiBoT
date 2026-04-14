"""Safe update helper for replacing the running bot script.

This module encapsulates the steps required to download a replacement
Python file sent via Telegram, back up the currently running script, and
atomically replace it. Keep this logic isolated to make future updates
and safety checks easier to reason about.
"""

import os
import datetime
import shutil
import html
import zipfile
import tempfile
import json
import asyncio
import sys
from . import config
from .logging_utils import log_admin_event


async def perform_update(document, context, current_script_path: str, run_tests: bool = False) -> str:
    """Download the provided Telegram `document` and atomically replace the running script.

    Steps:
    1. Download to a temporary file inside the script directory.
    2. Move the current script to a timestamped backup filename.
    3. Move the downloaded file into place.

    By default this function will NOT run any test runner found in the
    extracted archive; callers may opt-in to a preflight test-run by
    passing `run_tests=True` (for example when the admin invokes
    `/update test`). This avoids surprising CI-style runs when the
    admin simply wants to hot-swap code.

    Returns the backup filename on success. Raises on error so the caller
    can surface the problem to the admin user.
    """
    try:
        script_dir = os.path.dirname(current_script_path)

        # 1. Download to a temporary file first to avoid partial writes
        new_file = await context.bot.get_file(document.file_id)
        filename = getattr(document, 'file_name', '') or ''
        if not filename.lower().endswith('.zip'):
            raise RuntimeError("Only .zip updates are supported. Please upload a .zip containing bot.py and src/")

        temp_path = os.path.join(script_dir, "temp_downloaded_update.zip")
        await new_file.download_to_drive(temp_path)

        # Validate zip layout and basic integrity before touching filesystem
        with zipfile.ZipFile(temp_path, 'r') as zf:
            members = [m.lstrip('./') for m in zf.namelist()]
            if 'bot.py' not in members:
                raise RuntimeError('Uploaded zip must contain a top-level bot.py')
            if not any(m == 'src/' or m.startswith('src/') for m in members):
                raise RuntimeError('Uploaded zip must contain a src/ directory')

            # Reject unsafe member names (ZipSlip)
            for member in members:
                norm = os.path.normpath(member)
                if os.path.isabs(member) or norm.startswith('..'):
                    raise RuntimeError(f"Unsafe path in uploaded zip: {member}")

            # Test CRCs and compressed data before extraction
            bad = zf.testzip()
            if bad:
                raise RuntimeError(f"Corrupt archive; first bad file: {bad}")

            # 2. Extract to a temporary directory (not into script_dir)
            temp_extract_dir = tempfile.mkdtemp(prefix="update_extract_")
            try:
                zf.extractall(temp_extract_dir)
            except Exception as e:
                shutil.rmtree(temp_extract_dir, ignore_errors=True)
                raise RuntimeError(f"Failed to extract update archive: {e}")

        # 3. Run safety-checks (if present) in the extracted temp copy
        #    This allows the uploaded update to include a small test
        #    harness (e.g. `tests/run_tests.py`) that will be executed
        #    inside the extracted tree before we touch the live files.
        #    If the safety-check fails, abort the update and report
        #    the test output to the configured admin (when available).
        # By default the extracted archive's test runner is not executed
        # unless the caller explicitly asked for a preflight run (see
        # `run_tests` parameter). This gives administrators control over
        # whether an uploaded archive should be verified via tests or
        # simply installed.
        test_runner = os.path.join(temp_extract_dir, 'tests', 'run_tests.py')
        if run_tests and os.path.exists(test_runner):
            try:
                # Spawn the project's test runner using the same Python
                # interpreter running this process. Capture combined
                # stdout/stderr so we can relay a concise report to admins.
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, 'tests/run_tests.py',
                    cwd=temp_extract_dir,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT
                )
                stdout_bytes, _ = await proc.communicate()
                out_text = stdout_bytes.decode('utf-8', errors='replace') if stdout_bytes else ''

                # Notify admin with a truncated but readable output when
                # available via the bot context. Do not fail if notifying
                # the admin is not possible (tests use a DummyContext).
                try:
                    admin_id = getattr(config, 'ADMIN_USER_ID', None)
                    if admin_id and hasattr(context, 'bot') and hasattr(context.bot, 'send_message'):
                        # Limit message size to avoid Telegram limits
                        max_len = 3500
                        snippet = html.escape(out_text)[:max_len]
                        if proc.returncode == 0:
                            msg = f"✅ Test suite passed on extracted update.\n\n<pre>{snippet}</pre>"
                        else:
                            msg = f"⚠️ Test suite failed on extracted update. Aborting update.\n\n<pre>{snippet}</pre>"
                        try:
                            await context.bot.send_message(chat_id=admin_id, text=msg, parse_mode='HTML')
                        except Exception:
                            # Non-fatal: continue to raise below if tests failed
                            pass
                except Exception:
                    pass

                if proc.returncode != 0:
                    log_admin_event('error', f'Test suite failed for uploaded update: exit={proc.returncode}')
                    # Raise including the full output so callers can display
                    # a helpful message to the admin user.
                    raise RuntimeError(f"Test suite failed during update:\n{out_text}")
            except Exception as e:
                # If running the test harness itself errored, abort the
                # update to avoid installing potentially broken code.
                log_admin_event('error', f'Failed to run update safety-check: {e}')
                raise

        # 4. Create a backup of the current tree (so we can rollback)
        older_dir = os.path.join(script_dir, "Older_versions")
        os.makedirs(older_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d-%H-%M-%S")

        # Attempt to read the current version from src/version.data so we
        # can include it in the backup filename. This makes it easier for
        # operators to identify which release the backup corresponds to.
        version_str = None
        try:
            version_path = os.path.join(script_dir, 'src', 'version.data')
            if os.path.exists(version_path):
                with open(version_path, 'r', encoding='utf-8') as vf:
                    raw = vf.read().strip()
                    try:
                        obj = json.loads(raw)
                        version_str = obj.get('version') or obj.get('ver')
                    except Exception:
                        parts = raw.split()
                        if parts:
                            version_str = parts[0]
        except Exception:
            version_str = None

        if version_str:
            # Sanitize the version string to avoid problematic characters
            safe_version = ''.join([c for c in str(version_str) if c.isalnum() or c in '._-'])
            backup_filename = f"{timestamp}-bot_backup_{safe_version}.zip"
        else:
            backup_filename = f"{timestamp}-bot_backup.zip"
        backup_filepath = os.path.join(older_dir, backup_filename)

        with zipfile.ZipFile(backup_filepath, 'w', zipfile.ZIP_DEFLATED) as zf:
            if os.path.exists(current_script_path):
                zf.write(current_script_path, arcname='bot.py')

            def _add_tree(root_dir):
                for root, _, files in os.walk(root_dir):
                    for f in files:
                        full = os.path.join(root, f)
                        arcname = os.path.relpath(full, script_dir)
                        zf.write(full, arcname=arcname)

            src_dir = os.path.join(script_dir, 'src')
            if os.path.exists(src_dir):
                _add_tree(src_dir)

            docs_dir = os.path.join(script_dir, 'docs')
            if os.path.exists(docs_dir):
                _add_tree(docs_dir)

            tests_dir = os.path.join(script_dir, 'tests')
            if os.path.exists(tests_dir):
                _add_tree(tests_dir)

        # 4. Install extracted files into place, recording what changed so
        #    we can rollback on error.
        pre_update_files = set()
        for root, _, files in os.walk(script_dir):
            for f in files:
                full = os.path.join(root, f)
                rel = os.path.relpath(full, script_dir)
                # Skip the backup directory itself
                if rel.startswith(os.path.basename(older_dir)):
                    continue
                pre_update_files.add(rel)

        moved_files = []
        new_files = set()
        replaced_files = set()

        try:
            for root, _, files in os.walk(temp_extract_dir):
                for f in files:
                    src_full = os.path.join(root, f)
                    rel_path = os.path.relpath(src_full, temp_extract_dir)
                    dest_full = os.path.join(script_dir, rel_path)
                    dest_dir = os.path.dirname(dest_full)
                    os.makedirs(dest_dir, exist_ok=True)

                    if os.path.exists(dest_full):
                        replaced_files.add(rel_path)
                    else:
                        new_files.add(rel_path)

                    # Move into place (works across filesystems)
                    shutil.move(src_full, dest_full)
                    moved_files.append(rel_path)

            # Successful install: remove the now-empty temp_extract_dir
            shutil.rmtree(temp_extract_dir, ignore_errors=True)

            # Cleanup the temp uploaded zip
            try:
                os.remove(temp_path)
            except Exception:
                pass

            log_admin_event("info", f"Update successful, backup created: {backup_filename}")
            return backup_filename

        except Exception as e:
            # Attempt rollback: remove any new files and restore replaced files
            log_admin_event("error", f"Update failed during install: {e}; attempting rollback")
            try:
                # Remove any files that were new in this update
                for rel in moved_files:
                    dest = os.path.join(script_dir, rel)
                    if rel not in pre_update_files and os.path.exists(dest):
                        try:
                            os.remove(dest)
                        except Exception:
                            pass

                # Restore replaced files from backup zip
                if os.path.exists(backup_filepath):
                    with zipfile.ZipFile(backup_filepath, 'r') as bz:
                        bz.extractall(script_dir)
            except Exception as rb_err:
                log_admin_event("error", f"Rollback failed: {rb_err}")
            finally:
                # Ensure temp extraction dir is removed
                shutil.rmtree(temp_extract_dir, ignore_errors=True)
                try:
                    os.remove(temp_path)
                except Exception:
                    pass

            # Re-raise original installation error so callers can notify admin
            log_admin_event("error", f"Failed to update bot: {e}")
            raise

    except Exception as e:
        # Log and re-raise so callers can notify the admin user
        log_admin_event("error", f"Failed to update bot: {e}")
        raise
