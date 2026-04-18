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
import re


async def perform_update(document, context, current_script_path: str, run_tests: bool = False) -> str:
    """Download a .zip update via Telegram, optionally run tests, and atomically install.

    This implementation focuses on the behaviors the unit tests expect:
    - download the uploaded zip to the current script directory
    - validate the archive layout (must contain bot.py and src/)
    - extract to a temp dir
    - if `run_tests=True`, run `tests/run_tests.py` when present else fall
      back to `python -m unittest discover -v`
    - abort the update on failing tests (raise RuntimeError)
    - on success, create a timestamped backup in `Older_versions/` and move
      extracted files into place
    """
    try:
        script_dir = os.path.dirname(current_script_path)

        # Download
        new_file = await context.bot.get_file(document.file_id)
        filename = getattr(document, 'file_name', '') or ''
        if not filename.lower().endswith('.zip'):
            raise RuntimeError("Only .zip updates are supported. Please upload a .zip containing bot.py and src/")

        temp_path = os.path.join(script_dir, 'temp_downloaded_update.zip')
        await new_file.download_to_drive(temp_path)

        # Validate and extract
        with zipfile.ZipFile(temp_path, 'r') as zf:
            members = [m.lstrip('./') for m in zf.namelist()]
            if 'bot.py' not in members:
                raise RuntimeError('Uploaded zip must contain a top-level bot.py')
            if not any(m == 'src/' or m.startswith('src/') for m in members):
                raise RuntimeError('Uploaded zip must contain a src/ directory')

            for member in members:
                norm = os.path.normpath(member)
                if os.path.isabs(member) or norm.startswith('..'):
                    raise RuntimeError(f'Unsafe path in uploaded zip: {member}')

            bad = zf.testzip()
            if bad:
                raise RuntimeError(f'Corrupt archive; first bad file: {bad}')

            temp_extract_dir = tempfile.mkdtemp(prefix='update_extract_')
            try:
                zf.extractall(temp_extract_dir)
            except Exception as e:
                shutil.rmtree(temp_extract_dir, ignore_errors=True)
                raise RuntimeError(f'Failed to extract update archive: {e}')

        # Helper: parse output and notify admin (or raise when no admin)
        async def _process_test_output(out_text: str, returncode: int):
            admin_id = getattr(config, 'ADMIN_USER_ID', None)
            # If there is no admin or the bot has no send_message, only
            # raise on non-zero returncode so tests can exercise failure.
            if not (admin_id and hasattr(context, 'bot') and hasattr(context.bot, 'send_message')):
                if returncode != 0:
                    raise RuntimeError(f"Test suite failed during update:\n{out_text}")
                return

            max_len = 3500

            # Try simple structured parsing first
            total = None
            failures = 0
            errors = 0
            skipped = 0

            m_total = re.search(r'^\s*Total:\s*(\d+)', out_text, flags=re.M)
            if m_total:
                try:
                    total = int(m_total.group(1))
                except Exception:
                    total = None

            m_fail = re.search(r'^\s*Failures:\s*(\d+)', out_text, flags=re.M)
            if m_fail:
                failures = int(m_fail.group(1))
            m_err = re.search(r'^\s*Errors:\s*(\d+)', out_text, flags=re.M)
            if m_err:
                errors = int(m_err.group(1))
            m_skip = re.search(r'^\s*Skipped:\s*(\d+)', out_text, flags=re.M)
            if m_skip:
                skipped = int(m_skip.group(1))

            if total is None:
                ran = re.search(r'Ran\s+(\d+)\s+tests', out_text)
                if ran:
                    try:
                        total = int(ran.group(1))
                    except Exception:
                        total = None

                summary_matches = list(re.finditer(r'^(FAILED.*|OK.*)$', out_text, flags=re.M))
                summary = summary_matches[-1].group(1).strip() if summary_matches else ''
                fm = re.search(r'failures=(\d+)', summary)
                em = re.search(r'errors=(\d+)', summary)
                sm = re.search(r'skipped=(\d+)', summary)
                if fm:
                    failures = int(fm.group(1))
                if em:
                    errors = int(em.group(1))
                if sm:
                    skipped = int(sm.group(1))

            passed = None
            if total is not None:
                passed = total - failures - errors - skipped

            if failures > 0 or errors > 0 or skipped > 0 or returncode != 0:
                # Try to extract human-readable failure blocks
                failed_blocks = []
                for m in re.finditer(r'^(FAIL|ERROR):\s+(.+)$', out_text, flags=re.M):
                    start = m.start()
                    sep_before = out_text.rfind('\n' + '=' * 10 + '\n', 0, start)
                    chunk_start = sep_before + 1 if sep_before != -1 else max(0, start - 200)
                    sep_after = out_text.find('\n' + '=' * 10 + '\n', start)
                    chunk_end = sep_after if sep_after != -1 else min(len(out_text), start + 2000)
                    failed_blocks.append(out_text[chunk_start:chunk_end].strip())

                for m in re.finditer(r'^[ \t]*(\S+)\s+\(([^\)]+)\)\s+\.\.\.\s+FAIL', out_text, flags=re.M):
                    start = m.start()
                    tb_idx = out_text.find('\nTraceback', start)
                    if tb_idx != -1:
                        sep_after = out_text.find('\n' + '=' * 10 + '\n', tb_idx)
                        tb_end = sep_after if sep_after != -1 else tb_idx + 2000
                        failed_blocks.append(out_text[start:tb_end].strip())
                    else:
                        failed_blocks.append(m.group(0).strip())

                skipped_entries = []
                for m in re.finditer(r'^[ \t]*(\S+)\s+\(([^\)]+)\)\s+\.\.\.\s+skipped\s+(.*)$', out_text, flags=re.M):
                    name = m.group(1)
                    loc = m.group(2)
                    reason = m.group(3).strip()
                    skipped_entries.append(f"{name} ({loc}) skipped {reason}")

                combined = []
                if failed_blocks:
                    seen = set()
                    for b in failed_blocks:
                        key = b.split('\n', 1)[0]
                        if key not in seen:
                            seen.add(key)
                            combined.append(b)
                if skipped_entries:
                    combined.append('Skipped tests:')
                    combined.extend(skipped_entries)

                failed_text = '\n\n'.join(combined) if combined else out_text[-1000:]
                if total is not None:
                    summary_text = f'Summary: total={total}, passed={passed}, failures={failures}, errors={errors}, skipped={skipped}'
                else:
                    summary_text = f'Summary: failures={failures}, errors={errors}, skipped={skipped}'

                snippet = html.escape(failed_text + "\n\n" + summary_text)[:max_len]
                msg = f"⚠️ Test suite had non-passing tests. Aborting update.\n\n<pre>{snippet}</pre>"
                try:
                    await context.bot.send_message(chat_id=admin_id, text=msg, parse_mode='HTML')
                except Exception:
                    pass

                log_admin_event('error', f'Test suite failed for uploaded update: failures={failures} errors={errors} skipped={skipped} returncode={returncode}')
                raise RuntimeError(f"Test suite failed during update:\n{out_text}")

            # success: short summary
            if total is not None:
                body = f"✅ Test suite passed on extracted update.\n\nRan {total} tests; Passed: {passed}."
            else:
                body = "✅ Test suite passed on extracted update."
            try:
                await context.bot.send_message(chat_id=admin_id, text=html.escape(body), parse_mode='HTML')
            except Exception:
                pass

        # Run tests if requested
        if run_tests:
            runner_py = os.path.join(temp_extract_dir, 'tests', 'run_tests.py')
            if os.path.exists(runner_py):
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, runner_py,
                    cwd=temp_extract_dir,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT
                )
                stdout_bytes, _ = await proc.communicate()
                out_text = stdout_bytes.decode('utf-8', errors='replace') if stdout_bytes else ''
                await _process_test_output(out_text, proc.returncode)
            else:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, '-m', 'unittest', 'discover', '-v',
                    cwd=temp_extract_dir,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT
                )
                stdout_bytes, _ = await proc.communicate()
                out_text = stdout_bytes.decode('utf-8', errors='replace') if stdout_bytes else ''
                await _process_test_output(out_text, proc.returncode)

        # Create backup
        older_dir = os.path.join(script_dir, 'Older_versions')
        os.makedirs(older_dir, exist_ok=True)
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d-%H-%M-%S')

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

        # Install extracted files

        # Determine which top-level directories were included in the
        # uploaded archive. For any of those directories that already
        # exist in the current project layout we remove the old
        # contents before installing the new files. This ensures
        # leftover files from previous versions do not persist after
        # an update when the archive replaces an entire directory
        # (for example: `src/`, `docs/`, `tests/`). The backup above
        # preserves the previous state so we can rollback if needed.
        top_dirs_in_archive = set()
        try:
            for member in members:
                if '/' in member:
                    top = member.split('/', 1)[0]
                    if top:
                        top_dirs_in_archive.add(top)
        except Exception:
            top_dirs_in_archive = set()

        pre_update_files = set()
        for root, _, files in os.walk(script_dir):
            for f in files:
                full = os.path.join(root, f)
                rel = os.path.relpath(full, script_dir)
                if rel.startswith(os.path.basename(older_dir)):
                    continue
                pre_update_files.add(rel)

        # Remove existing top-level directories that are present in
        # the archive (skip the `Older_versions` backup folder).
        for top in sorted(top_dirs_in_archive):
            try:
                if top == os.path.basename(older_dir):
                    # Never delete the backup directory
                    continue
                target = os.path.join(script_dir, top)
                if os.path.exists(target) and os.path.isdir(target):
                    # Remove the entire directory tree so the archive's
                    # contents can be installed cleanly in its place.
                    shutil.rmtree(target)
                    log_admin_event('info', f'Removed existing directory during update: {target}')
            except Exception as e:
                # Non-fatal: log and continue; installation may still
                # proceed and overwrite individual files.
                log_admin_event('warning', f'Failed to remove directory {top} during update: {e}')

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

                    shutil.move(src_full, dest_full)
                    moved_files.append(rel_path)

            shutil.rmtree(temp_extract_dir, ignore_errors=True)
            try:
                os.remove(temp_path)
            except Exception:
                pass

            log_admin_event('info', f'Update successful, backup created: {backup_filename}')
            return backup_filename

        except Exception as e:
            log_admin_event('error', f'Update failed during install: {e}; attempting rollback')
            try:
                for rel in moved_files:
                    dest = os.path.join(script_dir, rel)
                    if rel not in pre_update_files and os.path.exists(dest):
                        try:
                            os.remove(dest)
                        except Exception:
                            pass
                if os.path.exists(backup_filepath):
                    with zipfile.ZipFile(backup_filepath, 'r') as bz:
                        bz.extractall(script_dir)
            except Exception as rb_err:
                log_admin_event('error', f'Rollback failed: {rb_err}')
            finally:
                shutil.rmtree(temp_extract_dir, ignore_errors=True)
                try:
                    os.remove(temp_path)
                except Exception:
                    pass

            log_admin_event('error', f'Failed to update bot: {e}')
            raise

    except Exception as e:
        log_admin_event('error', f'Failed to update bot: {e}')
        raise
