# src/logging_utils.py — Logging and Per-User Storage Helpers

Purpose
- Provide small helper utilities used throughout the bot for admin logging, per-user directories and chat logs, folder-size calculations and simple LRU-style cleanup to avoid disk exhaustion.

Public Functions
- `log_admin_event(level: str, message: str) -> None`:
  - Appends a line to the daily admin log file `admin_log_YYYY-MM-DD.txt` in `BASE_LOG_DIR`.
  - Also prints the message to stdout for convenience when running locally.

- `get_user_dir(user_id: int) -> str`:
  - Returns the per-user directory path `BASE_CHAT_DIR/user_<id>` and creates it if necessary.

- `log_to_file(user_id: int, role: str, content: str) -> None`:
  - Appends a timestamped chat entry to the user's `chat_log.txt` (role is USER/ASSISTANT/SYSTEM).
  - If `chat_log.txt` grows beyond 500KB the file is rotated: the old
    log is renamed with a timestamp suffix (e.g. `chat_log-20260414_153001.txt`)
    and added into `archive.zip` inside the same user directory. The dated
    temporary file is removed after archiving and a fresh `chat_log.txt` is
    recreated so further writes continue normally.

- `get_folder_size(folder_path: str) -> int`:
  - Walks a folder to compute the total size of files in bytes; ignores symbolic links and tolerates files that vanish mid-iteration.

- `enforce_folder_size_limit(user_dir: str) -> None`:
  - If the user's folder exceeds `MAX_SIZE` (100 MB), deletes oldest non-`chat_log.txt` files until the total size falls under `TARGET_SIZE` (70 MB).
  - Preserves `chat_log.txt` intentionally and logs cleanup actions.

Important Constants
- `MAX_SIZE` = 100 * 1024 * 1024 (100 MB)
- `TARGET_SIZE` = 70 * 1024 * 1024 (70 MB)

Maintenance Notes
- The LRU cleanup is implemented by sorting files by modification time. If your workload writes many small files rapidly, consider switching to a more explicit LRU tracking file or a SQLite index.
- This module performs disk writes synchronously and assumes the process has permission to remove files under `user_dir` — handle permission/ownership when deploying under a service user.
- If you want to preserve additional metadata (user avatar files, attachments), update `enforce_folder_size_limit` to ignore those filenames or to selectively prune media types first.

Testing
- Tests can replace `BASE_CHAT_DIR` with a temporary directory and exercise `get_user_dir`, `log_to_file`, `get_folder_size`, and `enforce_folder_size_limit` (current test coverage exists in `tests/test_logging_utils.py`).
- Added/verified tests:
  - `tests/test_logging_utils.py` covers `enforce_folder_size_limit` cleanup behavior.
  - `tests/test_pdf_utils_security.py` includes an oversize PDF rejection test (forces `PDF_MAX_BYTES` low to assert rejection).

Security
- This module does not accept external paths from users; path construction uses `os.path.join` with controlled values. Continue to avoid taking arbitrary user-supplied filesystem paths.
