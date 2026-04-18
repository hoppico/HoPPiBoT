"""Periodic test runner that executes the project's test suite on a schedule.

This module provides a small async test-runner that invokes
`tests/run_tests.py` inside the project root and logs the output. When the
runner detects a non-zero exit code it reports the failure to the configured
admin user (via the bot instance available on the `Job.application` object).

The code is intentionally small and defensive so it is safe to import in
test environments: when no bot/job is provided the runner will still write
results to the admin log but skip Telegram notifications.
"""

import os
import sys
import asyncio
import html
import re
from typing import Optional, Tuple

from .config import ADMIN_USER_ID
from .logging_utils import log_admin_event


async def run_tests_once(project_root: Optional[str] = None) -> Tuple[int, str]:
    """Run `tests/run_tests.py` inside `project_root` (or repo root) and
    return a tuple `(returncode, output_text)` containing the combined
    stdout/stderr output.
    """
    if project_root is None:
        project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))

    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, 'tests/run_tests.py',
            cwd=project_root,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout_bytes, _ = await proc.communicate()
        out_text = stdout_bytes.decode('utf-8', errors='replace') if stdout_bytes else ''
        return proc.returncode, out_text
    except Exception as e:
        # Convert unexpected runner errors into a captured output so callers
        # can log and surface the problem.
        tb = f"Exception while running tests: {e}"
        return 1, tb


def _extract_failed_tests(output_text: str) -> str:
    """Attempt to extract a concise failed-test summary from the test output.

    We look for lines that end with `FAIL` or `ERROR` (the verbosity=2
    unittest runner prints per-test status in that format). If none are
    found we return a short placeholder.
    """
    # We try several heuristics to extract the bare test method/function name
    # (for example `test_example`) from typical unittest runner output.
    lines = output_text.splitlines()
    candidates = []

    for ln in lines:
        s = ln.strip()
        # Look for lines that end with FAIL or ERROR (verbosity=2 style)
        if s.endswith('FAIL') or s.endswith('ERROR'):
            # Pattern A: "FAIL: test_example (module.Class)"
            m = re.search(r'^(?:FAIL|ERROR):\s*([^\s(]+)', s)
            if m:
                candidates.append(m.group(1))
                continue

            # Pattern B: "test_example (module.Class) ... FAIL"
            m = re.search(r'^([^\s(]+)\s*\(.*\)\s*\.\.\.\s*(?:FAIL|ERROR)$', s)
            if m:
                candidates.append(m.group(1))
                continue

            # Fallback: record the full line if we couldn't parse a name
            candidates.append(s)

    # If we found candidate names, dedupe while preserving order and return
    if candidates:
        seen = set()
        uniq = []
        for c in candidates:
            if c not in seen:
                seen.add(c)
                uniq.append(c)
        return '; '.join(uniq[:5])

    # Fallback: try to find the FINAL 'FAILED (' summary line (e.g. "FAILED (failures=1)")
    for ln in lines:
        if ln.strip().startswith('FAILED ('):
            return ln.strip()

    return 'No specific failed-test line found; see full log.'


async def process_test_result(returncode: int, output_text: str, job=None) -> None:
    """Log the test output and notify the admin via Telegram if tests failed.

    The `job` parameter is optional and when present should be the
    `telegram.ext.Job` object passed to job callbacks; it provides access to
    `job.application.bot` for sending messages. When `job` is None the
    function will only write to the admin log.
    """
    # Log the entire output to the admin daily log so operators can inspect
    # the full run without requiring Telegram message history.
    log_admin_event('info', f'Periodic test-run exit={returncode} output:\n{output_text}')

    if returncode == 0:
        return

    # Build a short summary for the admin message
    failed_summary = _extract_failed_tests(output_text)
    snippet = html.escape(output_text)[:3500]
    msg = (
        f"⚠️ Periodic unit tests FAILED on host.\n\n"
        f"<b>Summary:</b> {html.escape(failed_summary)}\n\n"
        f"<pre>{snippet}</pre>"
    )

    # Try to send via Telegram if we were given a job/application context
    try:
        if job is not None and hasattr(job, 'application') and getattr(job.application, 'bot', None):
            try:
                await job.application.bot.send_message(chat_id=ADMIN_USER_ID, text=msg, parse_mode='HTML')
                return
            except Exception:
                # Fall through to a logged fallback message
                pass
    except Exception:
        # Non-fatal; continue to log the failure
        pass

    # If we couldn't send a Telegram message, ensure the admin log contains
    # a short pointer so operators still see the issue in daily logs.
    log_admin_event('error', f'Periodic tests failed; admin notification via Telegram unavailable. Summary: {failed_summary}')


async def periodic_test_job(job) -> None:
    """JobQueue callback that runs the tests and processes the result.

    Intended to be scheduled with the application's `JobQueue` (for example
    via `run_daily` at fixed times or `run_repeating`).
    """
    rc, out = await run_tests_once()
    await process_test_result(rc, out, job=job)
