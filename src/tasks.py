"""Background task queue helpers.

This module provides a tiny wrapper around an executor so the Telegram
handlers can enqueue CPU- or I/O-heavy synchronous work without blocking
the asyncio event loop. By default it uses a thread pool (to avoid
ProcessPool pickling pitfalls in tests), but can be configured to use a
process pool via the `TASK_EXECUTOR` env var (set to "process").

Public API:
- `submit(fn, *args, on_done=None, on_error=None)` - schedules `fn(*args)`
  in the configured executor and, when the call completes, invokes the
  optional coroutine `on_done(result)` on the event loop. Returns an
  `asyncio.Task` representing the background watcher.

The wrapper is intentionally small and focused on the needs of the
telegram handlers in this project.
"""
from __future__ import annotations

import os
import asyncio
import logging
import multiprocessing
import time
import traceback
from functools import partial
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from typing import Callable, Optional

_executor = None
_heavy_process_supervisor = None

HEAVY_TASK_MAX_SECONDS = int(os.environ.get('HEAVY_TASK_MAX_SECONDS', '120'))
HEAVY_TASK_NICENESS = int(os.environ.get('HEAVY_TASK_NICENESS', '15'))
HEAVY_TASK_MAX_CONCURRENT = max(1, int(os.environ.get('HEAVY_TASK_MAX_CONCURRENT', '1')))


def _get_executor():
    global _executor
    if _executor is not None:
        return _executor

    exectype = os.environ.get('TASK_EXECUTOR', 'thread').lower()
    max_workers = int(os.environ.get('TASK_WORKERS', '2'))
    if exectype == 'process':
        _executor = ProcessPoolExecutor(max_workers=max_workers)
    else:
        _executor = ThreadPoolExecutor(max_workers=max_workers)
    return _executor


def _get_heavy_process_supervisor():
    global _heavy_process_supervisor
    if _heavy_process_supervisor is not None:
        return _heavy_process_supervisor

    # Only a small number of supervisor threads are needed because each
    # one simply waits on a dedicated child process and forwards the result.
    _heavy_process_supervisor = ThreadPoolExecutor(max_workers=HEAVY_TASK_MAX_CONCURRENT)
    return _heavy_process_supervisor


def _heavy_process_entry(result_queue: multiprocessing.Queue, fn: Callable, args: tuple, niceness: int) -> None:
    try:
        try:
            if niceness > 0:
                os.nice(niceness)
        except Exception:
            # Priority lowering is best-effort because some platforms or
            # service users may not expose scheduler tuning APIs.
            pass

        result_queue.put({"status": "ok", "result": fn(*args)})
    except Exception as exc:
        result_queue.put(
            {
                "status": "error",
                "error": str(exc),
                "traceback": traceback.format_exc(),
            }
        )


def _terminate_process(process: multiprocessing.Process) -> None:
    try:
        process.terminate()
        process.join(5)
    except Exception:
        pass

    if process.is_alive():
        try:
            process.kill()
            process.join(5)
        except Exception:
            pass


def run_low_priority_process(
    fn: Callable,
    *args,
    timeout: Optional[int] = None,
    niceness: Optional[int] = None,
):
    """Run `fn(*args)` inside a dedicated low-priority child process.

    The caller blocks until the child finishes or `timeout` seconds elapse.
    The child result is marshalled through a multiprocessing queue so the
    parent can terminate runaway work safely.
    """
    timeout_seconds = timeout if timeout is not None else HEAVY_TASK_MAX_SECONDS
    process_niceness = HEAVY_TASK_NICENESS if niceness is None else niceness

    result_queue: multiprocessing.Queue = multiprocessing.Queue()
    process = multiprocessing.Process(
        target=_heavy_process_entry,
        args=(result_queue, fn, args, process_niceness),
    )

    started_at = time.monotonic()
    process.start()
    process.join(timeout_seconds)
    duration_seconds = round(time.monotonic() - started_at, 3)

    if process.is_alive():
        _terminate_process(process)
        return {
            "status": "timeout",
            "duration_seconds": duration_seconds,
            "timeout_seconds": timeout_seconds,
        }

    result = None
    try:
        if not result_queue.empty():
            result = result_queue.get_nowait()
    except Exception:
        result = None
    finally:
        try:
            result_queue.close()
        except Exception:
            pass

    if isinstance(result, dict):
        result.setdefault("duration_seconds", duration_seconds)
        result.setdefault("exit_code", process.exitcode)
        # Log error details (including traceback when available) so operators
        # can see why a heavy child process failed (e.g., PyMuPDF/fitz errors).
        if result.get("status") == "error":
            err = result.get("error")
            tb = result.get("traceback")
            if tb:
                logging.error("Low-priority child process failed: %s\n%s", err, tb)
            else:
                logging.error("Low-priority child process failed: %s", err)
        return result

    if process.exitcode == 0:
        return {
            "status": "error",
            "error": "Heavy process finished without returning a result.",
            "duration_seconds": duration_seconds,
            "exit_code": process.exitcode,
        }

    return {
        "status": "error",
        "error": f"Heavy process exited with code {process.exitcode}.",
        "duration_seconds": duration_seconds,
        "exit_code": process.exitcode,
    }


def submit(fn: Callable, *args, on_done: Optional[Callable] = None, on_error: Optional[Callable] = None):
    """Schedule a blocking `fn(*args)` to run in the executor.

    - `on_done(result)` should be an async callable and will be awaited
      on the main event loop after `fn` completes successfully.
    - `on_error(exc)` should be an async callable and will be awaited if
      the background call raises.

    Returns an `asyncio.Task` that watches the executor future.
    """
    loop = asyncio.get_running_loop()
    executor = _get_executor()
    future = loop.run_in_executor(executor, fn, *args)

    async def _watcher():
        try:
            result = await future
            if on_done:
                try:
                    await on_done(result)
                except Exception:
                    logging.exception('on_done callback failed')
        except Exception as exc:  # background function raised
            if on_error:
                try:
                    await on_error(exc)
                except Exception:
                    logging.exception('on_error callback failed')
            else:
                logging.exception('Background task failed: %s', exc)

    return asyncio.create_task(_watcher())


def submit_low_priority_process(
    fn: Callable,
    *args,
    timeout: Optional[int] = None,
    niceness: Optional[int] = None,
    on_done: Optional[Callable] = None,
    on_error: Optional[Callable] = None,
    on_timeout: Optional[Callable] = None,
):
    """Queue `fn(*args)` into a low-priority subprocess with a hard timeout.

    A small supervisor thread-pool serializes heavy tasks so user-submitted
    document analysis cannot consume all CPU cores and starve Telegram updates.
    Callback coroutines receive a result dictionary containing the task status,
    duration and, on success, the child return value under the `result` key.
    """
    loop = asyncio.get_running_loop()
    supervisor = _get_heavy_process_supervisor()
    run_job = partial(run_low_priority_process, fn, *args, timeout=timeout, niceness=niceness)
    future = loop.run_in_executor(supervisor, run_job)

    async def _watcher():
        try:
            result = await future
            status = result.get('status')

            if status == 'ok':
                if on_done:
                    try:
                        await on_done(result)
                    except Exception:
                        logging.exception('low-priority on_done callback failed')
                return

            if status == 'timeout':
                if on_timeout:
                    try:
                        await on_timeout(result)
                    except Exception:
                        logging.exception('low-priority on_timeout callback failed')
                else:
                    logging.warning('Low-priority process timed out after %.3fs', result.get('duration_seconds', 0.0))
                return

            if on_error:
                try:
                    await on_error(result)
                except Exception:
                    logging.exception('low-priority on_error callback failed')
            else:
                err = result.get('error')
                tb = result.get('traceback')
                if tb:
                    logging.error('Low-priority process failed: %s\n%s', err, tb)
                else:
                    logging.error('Low-priority process failed: %s', err)
        except Exception:
            logging.exception('Failed to supervise low-priority subprocess task')

    return asyncio.create_task(_watcher())
