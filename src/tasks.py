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
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from typing import Callable, Optional

_executor = None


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
