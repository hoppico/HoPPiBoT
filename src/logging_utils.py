"""Utilities for logging and simple per-user file management.

This module provides small helpers used throughout the bot for writing
administrative logs, maintaining per-user chat folders, and enforcing simple
storage quotas to avoid disk exhaustion.
"""

import os
import datetime
from typing import Optional
from .config import BASE_CHAT_DIR, BASE_LOG_DIR
import traceback
import inspect


def log_admin_event(level: str, message: str) -> None:
    """Append an admin-level message to the daily log file and stdout.

    The log file is rotated by date (a new file per day) so administrators
    can quickly inspect recent issues. This function is safe to call from
    multiple places in the codebase.
    """
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    date_str = datetime.datetime.now().strftime("%Y-%m-%d")
    log_file = os.path.join(BASE_LOG_DIR, f"admin_log_{date_str}.txt")

    # Ensure the log directory exists before attempting to write. Tests may
    # patch or remove the directory during teardown; creating it here is
    # idempotent and avoids FileNotFoundError when logging errors.
    os.makedirs(BASE_LOG_DIR, exist_ok=True)

    with open(log_file, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] [{level.upper()}] {message}\n")
    print(f"[{level.upper()}] {message}")


def log_exception(message: str, exc: Exception = None) -> None:
    """Log an exception with traceback and caller location info.

    This writes a detailed error entry to the admin log including the
    exception type/message, the calling function and line number, and the
    full traceback. It is intended for use when catching exceptions that
    should be inspected by administrators.
    """
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    date_str = datetime.datetime.now().strftime("%Y-%m-%d")
    log_file = os.path.join(BASE_LOG_DIR, f"admin_log_{date_str}.txt")

    # Gather traceback text. If an exception instance was provided use its
    # traceback; otherwise use the current exception context.
    if exc is not None:
        tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    else:
        tb_text = traceback.format_exc()

    # Determine caller frame (one level up the stack) for file/func/line
    try:
        caller = inspect.stack()[1]
        location = f"{caller.filename}:{caller.function}:{caller.lineno}"
    except Exception:
        location = "<unknown>"

    full_message = (
        f"[{timestamp}] [ERROR] {message} | location={location} | exception={repr(exc)}\n"
        f"Traceback:\n{tb_text}\n"
    )

    # Ensure log directory exists in case it was removed
    os.makedirs(BASE_LOG_DIR, exist_ok=True)

    # Append to daily log and echo to stdout so it's visible in process
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(full_message)
    print(full_message)


def get_user_dir(user_id: int) -> str:
    """Return the per-user directory, creating it if necessary.

    All user-specific files (images, voice notes, chat_log.txt) live under
    this directory. Using one helper centralizes the `os.makedirs` call.
    """
    user_dir = os.path.join(BASE_CHAT_DIR, f"user_{user_id}")
    os.makedirs(user_dir, exist_ok=True)
    return user_dir


def log_to_file(user_id: int, role: str, content: str) -> None:
    """Append a chat event to the user's `chat_log.txt`.

    Each entry includes a timestamp and the role (USER/ASSISTANT/SYSTEM) so
    logs are human readable for debugging and auditing.
    """
    user_dir = get_user_dir(user_id)
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    file_path = os.path.join(user_dir, "chat_log.txt")

    with open(file_path, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] {role.upper()}: {content}\n")
        f.write("-" * 20 + "\n")


def get_folder_size(folder_path: str) -> int:
    """Return the total size (in bytes) of files under `folder_path`.

    Files that disappear during iteration are skipped; symbolic links are
    ignored to avoid double-counting external data.
    """
    total_size = 0
    for dirpath, _, filenames in os.walk(folder_path):
        for f in filenames:
            fp = os.path.join(dirpath, f)
            if not os.path.islink(fp):
                try:
                    total_size += os.path.getsize(fp)
                except Exception:
                    # If a file disappears mid-iteration just skip it
                    pass
    return total_size


def enforce_folder_size_limit(user_dir: str) -> None:
    """Ensure a user's folder stays below `MAX_SIZE` by deleting old files.

    This is a simple LRU-style cleanup: when the folder exceeds `MAX_SIZE`
    we delete the oldest non-log files until the total size drops under
    `TARGET_SIZE`. The function intentionally preserves `chat_log.txt`.
    """
    MAX_SIZE = 100 * 1024 * 1024  # 100 MB
    TARGET_SIZE = 70 * 1024 * 1024  # 70 MB

    current_size = get_folder_size(user_dir)
    if current_size <= MAX_SIZE:
        return

    log_admin_event("info", f"User folder {user_dir} exceeded 100MB. Starting cleanup...")

    files = []
    for filename in os.listdir(user_dir):
        if filename != "chat_log.txt":
            full_path = os.path.join(user_dir, filename)
            if os.path.isfile(full_path):
                try:
                    files.append((full_path, os.path.getmtime(full_path), os.path.getsize(full_path)))
                except Exception:
                    # Skip files we cannot stat
                    pass

    # Sort by modification time (oldest first) so we delete stale files first
    files.sort(key=lambda x: x[1])

    for file_path, _, file_size in files:
        try:
            os.remove(file_path)
            current_size -= file_size
            if current_size <= TARGET_SIZE:
                log_admin_event("info", "Cleanup successful. Folder is now under 70MB.")
                break
        except Exception as e:
            log_admin_event("error", f"Failed to delete {file_path} during cleanup: {e}")
